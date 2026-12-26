#!/usr/bin/env python3
"""Pure stdlib unit tests for server.llm_failover (Gemini -> Spark-X2.6-4B fallback)."""
from __future__ import annotations

import asyncio
import json
import sys
import types
import unittest
from pathlib import Path
from unittest import mock

ROOT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT_DIR))

from server import llm_failover as lf  # noqa: E402


class _FakeResponse:
    def __init__(self, status_code: int, body=None, text: str = "") -> None:
        self.status_code = status_code
        self._body = body
        self.text = text if text else (json.dumps(body) if isinstance(body, (dict, list)) else "")

    def json(self):
        if self._body is None:
            raise ValueError("no json body")
        return self._body


def _make_fake_httpx(handler):
    recorded: list[dict] = []

    class _FakeAsyncClient:
        def __init__(self, timeout=None):
            self.timeout = timeout

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_):
            return False

        async def post(self, url, json=None, headers=None):
            recorded.append({"url": url, "json": json, "headers": dict(headers or {})})
            return handler(url, json, headers or {})

    return types.SimpleNamespace(AsyncClient=_FakeAsyncClient), recorded


class ResolveProvidersTests(unittest.TestCase):
    def test_resolve_providers_order_and_defaults(self) -> None:
        env = {
            "GEMINI_API_KEY": "gem-test-key",
            "SPARK_API_KEY": "Bearer ak-test-spark",
        }
        providers = lf.resolve_providers(env)
        self.assertEqual([p.name for p in providers], ["gemini", "spark:Spark-X2.6-4B"])
        self.assertEqual(providers[0].model, "gemini-2.5-flash")
        self.assertEqual(providers[1].base_url, "https://maas-api.cn-huabei-1.xf-yun.com/v2")
        self.assertEqual(providers[1].model, "Spark-X2.6-4B")
        self.assertEqual(providers[1].api_key, "ak-test-spark")
        self.assertEqual(providers[1].max_tokens, 8192)
        self.assertEqual(
            lf.active_provider_labels(env),
            ["gemini (gemini-2.5-flash)", "spark (Spark-X2.6-4B)"],
        )

        all_env = {
            "GEMINI_API_KEY": "g",
            "LLM_BASE_URL": "https://api.example.com/v1",
            "LLM_API_KEY": "l",
            "LLM_MODEL": "deepseek-chat",
            "SPARK_API_KEY": "s",
            "SPARK_BASE_URL": "https://custom.spark/v2",
            "SPARK_MODEL": "Spark-Custom",
        }
        self.assertEqual(
            [p.name for p in lf.resolve_providers(all_env)],
            ["gemini", "openai:deepseek-chat", "spark:Spark-Custom"],
        )

        alias_env = {"SPARK_API_PASSWORD": "ak-alias-password"}
        alias_providers = lf.resolve_providers(alias_env)
        self.assertEqual(len(alias_providers), 1)
        self.assertEqual(alias_providers[0].name, "spark:Spark-X2.6-4B")
        self.assertEqual(alias_providers[0].api_key, "ak-alias-password")

        src = (ROOT_DIR / "server" / "llm_failover.py").read_text(encoding="utf-8")
        self.assertNotIn("spark_lite", src)
        self.assertNotIn("spark-api-open.xf-yun.com", src)


class FailoverBehaviorTests(unittest.TestCase):
    def test_gemini_429_quota_falls_back_to_spark_x26_4b(self) -> None:
        env = {
            "GEMINI_API_KEY": "gem-secret-123456",
            "SPARK_API_KEY": "ak-spark-secret-654321",
        }

        def handler(url, payload, headers):
            if "generativelanguage.googleapis.com" in url:
                return _FakeResponse(
                    429,
                    text='{"error":{"code":429,"status":"RESOURCE_EXHAUSTED","message":"Quota exceeded"}}',
                )
            return _FakeResponse(
                200,
                body={
                    "choices": [
                        {"message": {"content": '{"manifest":{"ok":true},"dialogueLines":["x"]}'}}
                    ]
                },
            )

        fake_httpx, calls = _make_fake_httpx(handler)
        logs: list[str] = []
        with mock.patch.dict(sys.modules, {"httpx": fake_httpx}):
            res = asyncio.run(
                lf.generate_with_failover(
                    prompt_text="make paper",
                    system_text="sys",
                    parse_fn=json.loads,
                    env=env,
                    log_fn=logs.append,
                )
            )

        self.assertEqual(len(calls), 2)
        gem_call, spark_call = calls
        self.assertNotIn("?key=", gem_call["url"])
        self.assertEqual(gem_call["headers"].get("x-goog-api-key"), "gem-secret-123456")

        self.assertEqual(spark_call["url"], "https://maas-api.cn-huabei-1.xf-yun.com/v2/chat/completions")
        self.assertEqual(spark_call["headers"].get("Authorization"), "Bearer ak-spark-secret-654321")
        self.assertEqual(spark_call["json"]["model"], "Spark-X2.6-4B")
        self.assertIs(spark_call["json"]["stream"], False)
        self.assertEqual(spark_call["json"]["max_tokens"], 8192)

        self.assertEqual(res.provider, "spark:Spark-X2.6-4B")
        self.assertEqual(res.fallback_from, "gemini")
        self.assertEqual(res.fallback_reason, "quota_exceeded")
        self.assertEqual(res.parsed, {"manifest": {"ok": True}, "dialogueLines": ["x"]})
        self.assertTrue(any("quota_exceeded" in line for line in logs))
        for line in logs:
            self.assertNotIn("gem-secret-123456", line)
            self.assertNotIn("ak-spark-secret-654321", line)

    def test_gemini_503_and_exception_fall_back_to_spark(self) -> None:
        env = {
            "GEMINI_API_KEY": "gem-503-key",
            "SPARK_API_KEY": "ak-503-spark",
        }
        for mode in ("503", "exc"):
            with self.subTest(mode=mode):
                def handler(url, payload, headers):
                    if "generativelanguage.googleapis.com" in url:
                        if mode == "503":
                            return _FakeResponse(503, text="service unavailable")
                        raise TimeoutError("connection timed out")
                    return _FakeResponse(200, body={"choices": [{"message": {"content": '{"ok":1}'}}]})

                fake_httpx, _ = _make_fake_httpx(handler)
                with mock.patch.dict(sys.modules, {"httpx": fake_httpx}):
                    res = asyncio.run(
                        lf.generate_with_failover(
                            prompt_text="p",
                            system_text="s",
                            env=env,
                            log_fn=lambda _: None,
                        )
                    )
                self.assertEqual(res.provider, "spark:Spark-X2.6-4B")
                self.assertEqual(res.fallback_from, "gemini")
                self.assertEqual(res.fallback_reason, "provider_error")

    def test_gemini_malformed_json_falls_back_to_spark_with_think_tags(self) -> None:
        env = {
            "GEMINI_API_KEY": "gem-bad-json",
            "SPARK_API_KEY": "ak-good-spark",
        }

        def handler(url, payload, headers):
            if "generativelanguage.googleapis.com" in url:
                return _FakeResponse(
                    200,
                    body={"candidates": [{"content": {"parts": [{"text": "{not valid json"}]}}]},
                )
            return _FakeResponse(
                200,
                body={
                    "choices": [
                        {
                            "message": {
                                "content": '<think>draft {broken</think>\n```json\n{"ok": true}\n```'
                            }
                        }
                    ]
                },
            )

        def parse_fn(raw: str):
            cleaned = raw.strip()
            if cleaned.startswith("```"):
                cleaned = cleaned.split("\n", 1)[1].rsplit("```", 1)[0].strip()
            return json.loads(cleaned)

        fake_httpx, _ = _make_fake_httpx(handler)
        with mock.patch.dict(sys.modules, {"httpx": fake_httpx}):
            res = asyncio.run(
                lf.generate_with_failover(
                    prompt_text="p",
                    system_text="s",
                    parse_fn=parse_fn,
                    env=env,
                    log_fn=lambda _: None,
                )
            )
        self.assertEqual(res.provider, "spark:Spark-X2.6-4B")
        self.assertEqual(res.fallback_from, "gemini")
        self.assertEqual(res.fallback_reason, "provider_error")
        self.assertEqual(res.parsed, {"ok": True})
        self.assertNotIn("<think>", res.raw_text)

    def test_no_providers_and_all_failed_redacts_secrets(self) -> None:
        with self.assertRaises(lf.NoProvidersConfiguredError):
            asyncio.run(
                lf.generate_with_failover(prompt_text="p", system_text="s", env={})
            )

        gem_secret = "gem-super-secret-value"
        spark_secret = "ak-super-secret-value"
        env = {"GEMINI_API_KEY": gem_secret, "SPARK_API_KEY": spark_secret}

        def handler(url, payload, headers):
            if "generativelanguage.googleapis.com" in url:
                return _FakeResponse(
                    401,
                    text=f"bad key {gem_secret} https://x?key={gem_secret}",
                )
            return _FakeResponse(
                401,
                text=f"invalid Authorization: Bearer {spark_secret}",
            )

        fake_httpx, _ = _make_fake_httpx(handler)
        with mock.patch.dict(sys.modules, {"httpx": fake_httpx}):
            with self.assertRaises(lf.AllProvidersFailedError) as ctx:
                asyncio.run(
                    lf.generate_with_failover(
                        prompt_text="p",
                        system_text="s",
                        env=env,
                        log_fn=lambda _: None,
                    )
                )
        msg = str(ctx.exception)
        self.assertNotIn(gem_secret, msg)
        self.assertNotIn(spark_secret, msg)
        self.assertIn("***", msg)

    def test_server_app_wires_failover_without_query_key(self) -> None:
        app_src = (ROOT_DIR / "server" / "app.py").read_text(encoding="utf-8")
        self.assertIn("from server import llm_failover", app_src)
        self.assertIn("llm_failover.generate_with_failover(", app_src)
        self.assertIn("X-LLM-Fallback-From", app_src)
        self.assertIn("X-LLM-Fallback-Reason", app_src)
        self.assertNotIn("?key=", app_src)


if __name__ == "__main__":
    unittest.main()
