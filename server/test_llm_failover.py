#!/usr/bin/env python3
"""Pure stdlib unit tests for server.llm_failover (unified spark-x2.6-4b -> CoArena -> Gemini chain for generation and grading)."""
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
    def __init__(self, status_code: int, body=None, text: str = "", headers=None) -> None:
        self.status_code = status_code
        self._body = body
        self.text = text if text else (json.dumps(body) if isinstance(body, (dict, list)) else "")
        self.headers = dict(headers or {})

    def json(self):
        if self._body is None:
            raise ValueError("no json body")
        return self._body


def _make_fake_httpx(handler, get_handler=None):
    recorded: list[dict] = []

    class _FakeAsyncClient:
        def __init__(self, timeout=None):
            self.timeout = timeout

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_):
            return False

        async def post(self, url, json=None, headers=None):
            recorded.append({"method": "POST", "url": url, "json": json, "headers": dict(headers or {})})
            return handler(url, json, headers or {})

        async def get(self, url, headers=None):
            recorded.append({"method": "GET", "url": url, "headers": dict(headers or {})})
            if get_handler is not None:
                return get_handler(url, headers or {})
            return _FakeResponse(404, text="not found")

    return types.SimpleNamespace(AsyncClient=_FakeAsyncClient), recorded


class ResolveProvidersTests(unittest.TestCase):
    def test_resolve_providers_order_and_defaults(self) -> None:
        env = {
            "GEMINI_API_KEY": "gem-test-key",
            "SPARK_API_KEY": "Bearer ak-test-spark",
        }
        providers = lf.resolve_providers(env)
        self.assertEqual([p.name for p in providers], ["spark:spark-x2.6-4b", "gemini"])
        self.assertEqual(providers[0].base_url, "https://maas-api.cn-huabei-1.xf-yun.com/v2")
        self.assertEqual(providers[0].model, "spark-x2.6-4b")
        self.assertEqual(providers[0].api_key, "ak-test-spark")
        self.assertEqual(providers[0].max_tokens, 8192)
        self.assertEqual(providers[1].model, "gemini-2.5-flash")
        self.assertEqual(
            lf.active_provider_labels(env),
            ["spark (spark-x2.6-4b)", "gemini (gemini-2.5-flash)"],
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
            ["spark:Spark-Custom", "gemini", "openai:deepseek-chat"],
        )

        alias_env = {"SPARK_API_PASSWORD": "ak-alias-password"}
        alias_providers = lf.resolve_providers(alias_env)
        self.assertEqual(len(alias_providers), 1)
        self.assertEqual(alias_providers[0].name, "spark:spark-x2.6-4b")
        self.assertEqual(alias_providers[0].api_key, "ak-alias-password")

        src = (ROOT_DIR / "server" / "llm_failover.py").read_text(encoding="utf-8")
        self.assertNotIn("spark_lite", src)
        self.assertNotIn("spark-api-open.xf-yun.com", src)


class FailoverBehaviorTests(unittest.TestCase):
    def test_spark_primary_succeeds_without_calling_gemini(self) -> None:
        env = {
            "GEMINI_API_KEY": "gem-unused-key",
            "SPARK_API_KEY": "Bearer ak-spark-primary-secret",
        }

        def handler(url, payload, headers):
            if "generativelanguage.googleapis.com" in url:
                raise AssertionError("Gemini must not be called when Spark succeeds")
            return _FakeResponse(
                200,
                body={
                    "choices": [
                        {
                            "message": {
                                "content": '<think>plan</think>\n{"manifest":{"ok":true},"dialogueLines":["x"]}'
                            }
                        }
                    ]
                },
            )

        fake_httpx, calls = _make_fake_httpx(handler)
        with mock.patch.dict(sys.modules, {"httpx": fake_httpx}):
            res = asyncio.run(
                lf.generate_with_failover(
                    prompt_text="make paper",
                    system_text="sys",
                    parse_fn=json.loads,
                    env=env,
                    log_fn=lambda _: None,
                )
            )

        self.assertEqual(len(calls), 1)
        spark_call = calls[0]
        self.assertEqual(spark_call["url"], "https://maas-api.cn-huabei-1.xf-yun.com/v2/chat/completions")
        self.assertEqual(spark_call["headers"].get("Authorization"), "Bearer ak-spark-primary-secret")
        self.assertEqual(spark_call["json"]["model"], "spark-x2.6-4b")
        self.assertIs(spark_call["json"]["stream"], False)
        self.assertEqual(spark_call["json"]["max_tokens"], 8192)
        self.assertIs(spark_call["json"]["enable_thinking"], False)
        self.assertEqual(res.provider, "spark:spark-x2.6-4b")
        self.assertIsNone(res.fallback_from)
        self.assertIsNone(res.fallback_reason)
        self.assertNotIn("<think>", res.raw_text)
        self.assertEqual(res.parsed, {"manifest": {"ok": True}, "dialogueLines": ["x"]})

    def test_spark_429_quota_falls_back_to_gemini(self) -> None:
        env = {
            "GEMINI_API_KEY": "gem-secret-123456",
            "SPARK_API_KEY": "ak-spark-secret-654321",
        }

        def handler(url, payload, headers):
            if "generativelanguage.googleapis.com" in url:
                return _FakeResponse(
                    200,
                    body={
                        "candidates": [
                            {"content": {"parts": [{"text": '{"manifest":{"ok":true},"dialogueLines":["x"]}'}]}}
                        ]
                    },
                )
            return _FakeResponse(
                429,
                text='{"error":{"code":429,"status":"RESOURCE_EXHAUSTED","message":"Quota exceeded"}}',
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
        spark_call, gem_call = calls
        self.assertEqual(spark_call["url"], "https://maas-api.cn-huabei-1.xf-yun.com/v2/chat/completions")
        self.assertEqual(spark_call["headers"].get("Authorization"), "Bearer ak-spark-secret-654321")
        self.assertEqual(spark_call["json"]["model"], "spark-x2.6-4b")
        self.assertIs(spark_call["json"]["stream"], False)
        self.assertEqual(spark_call["json"]["max_tokens"], 8192)

        self.assertNotIn("?key=", gem_call["url"])
        self.assertEqual(gem_call["headers"].get("x-goog-api-key"), "gem-secret-123456")

        self.assertEqual(res.provider, "gemini")
        self.assertEqual(res.fallback_from, "spark:spark-x2.6-4b")
        self.assertEqual(res.fallback_reason, "quota_exceeded")
        self.assertEqual(res.parsed, {"manifest": {"ok": True}, "dialogueLines": ["x"]})
        self.assertTrue(any("quota_exceeded" in line for line in logs))
        for line in logs:
            self.assertNotIn("gem-secret-123456", line)
            self.assertNotIn("ak-spark-secret-654321", line)

    def test_spark_503_and_exception_fall_back_to_gemini(self) -> None:
        env = {
            "GEMINI_API_KEY": "gem-503-key",
            "SPARK_API_KEY": "ak-503-spark",
        }
        for mode in ("503", "exc"):
            with self.subTest(mode=mode):
                def handler(url, payload, headers):
                    if "generativelanguage.googleapis.com" in url:
                        return _FakeResponse(
                            200,
                            body={"candidates": [{"content": {"parts": [{"text": '{"ok":1}'}]}}]},
                        )
                    if mode == "503":
                        return _FakeResponse(503, text="service unavailable")
                    raise TimeoutError("connection timed out")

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
                self.assertEqual(res.provider, "gemini")
                self.assertEqual(res.fallback_from, "spark:spark-x2.6-4b")
                self.assertEqual(res.fallback_reason, "provider_error")

    def test_spark_malformed_json_falls_back_to_gemini(self) -> None:
        env = {
            "GEMINI_API_KEY": "gem-good-json",
            "SPARK_API_KEY": "ak-bad-spark",
        }

        def handler(url, payload, headers):
            if "generativelanguage.googleapis.com" in url:
                return _FakeResponse(
                    200,
                    body={"candidates": [{"content": {"parts": [{"text": '{"ok": true}'}]}}]},
                )
            return _FakeResponse(
                200,
                body={
                    "choices": [
                        {
                            "message": {
                                "content": "<think>draft</think>\n{not valid json"
                            }
                        }
                    ]
                },
            )

        fake_httpx, _ = _make_fake_httpx(handler)
        with mock.patch.dict(sys.modules, {"httpx": fake_httpx}):
            res = asyncio.run(
                lf.generate_with_failover(
                    prompt_text="p",
                    system_text="s",
                    parse_fn=json.loads,
                    env=env,
                    log_fn=lambda _: None,
                )
            )
        self.assertEqual(res.provider, "gemini")
        self.assertEqual(res.fallback_from, "spark:spark-x2.6-4b")
        self.assertEqual(res.fallback_reason, "provider_error")
        self.assertEqual(res.parsed, {"ok": True})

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
        self.assertIn("llm_failover.grade_open_weighted(", app_src)
        self.assertIn("X-LLM-Fallback-From", app_src)
        self.assertIn("X-LLM-Fallback-Reason", app_src)
        self.assertNotIn("?key=", app_src)


class MultiKeyRotationAndWeightedGradeTests(unittest.TestCase):
    def setUp(self) -> None:
        lf.reset_gemini_rotator()

    def tearDown(self) -> None:
        lf.reset_gemini_rotator()

    def test_resolve_gemini_keys_numeric_order_and_dedup(self) -> None:
        env = {
            "GEMINI_API_KEY": "k1",
            "GEMINI_API_KEY_3": "k3",
            "GEMINI_API_KEY_2": "k2",
            "GEMINI_API_KEYS": "k2, k4; k1\nk5",
        }
        self.assertEqual(lf.resolve_gemini_keys(env), ["k1", "k2", "k3", "k4", "k5"])

    def test_gemini_key_rotator_rotates_and_skips_cooled_keys(self) -> None:
        rot = lf.GeminiKeyRotator(cooldown_sec=60.0)
        keys = ["k1", "k2", "k3"]
        self.assertEqual(rot.ordered_keys(keys, now=0.0), ["k1", "k2", "k3"])
        self.assertEqual(rot.ordered_keys(keys, now=1.0), ["k2", "k3", "k1"])
        rot.mark_quota_cooldown("k2", now=2.0)
        self.assertEqual(rot.ordered_keys(keys, now=3.0), ["k1", "k3"])
        rot.mark_quota_cooldown("k1", now=4.0)
        rot.mark_quota_cooldown("k3", now=4.0)
        self.assertEqual(rot.ordered_keys(keys, now=5.0), [])
        # After cooldown expires, all keys become eligible again
        self.assertEqual(len(rot.ordered_keys(keys, now=100.0)), 3)

    def test_grade_open_unified_chain_spark_coarena_gemini(self) -> None:
        env = {
            "SPARK_API_KEY": "ak-spark-ok",
            "COARENA_API_KEY": "coa_" + "grade_chain_123456",
            "GEMINI_API_KEY": "gem-k1",
            "GEMINI_API_KEY_2": "gem-k2",
            "GEMINI_API_KEY_3": "gem-k3",
            "LLM_BASE_URL": "https://api.example.com/v1",
            "LLM_API_KEY": "oa-last",
            "LLM_MODEL": "deepseek-chat",
        }

        def parse_fn(raw: str):
            obj = json.loads(raw)
            return {
                "score": float(obj["score"]),
                "hit": list(obj.get("hit") or []),
                "missed": list(obj.get("missed") or []),
                "feedback": obj.get("feedback") or "",
            }

        def coarena_models(url, headers):
            return _FakeResponse(200, body={"data": [{"id": "claude-fable-5"}]})

        # Case 1: Spark succeeds -> spark_primary, neither CoArena nor Gemini is called
        def handler_spark_ok(url, payload, headers):
            if "xf-yun.com" in url:
                return _FakeResponse(
                    200,
                    body={"choices": [{"message": {"content": '{"score":18.5,"hit":["a"],"missed":["b"],"feedback":"S"}'}}]},
                )
            raise AssertionError(f"Unexpected call when Spark succeeds: {url}")

        fake_httpx, calls1 = _make_fake_httpx(handler_spark_ok, get_handler=coarena_models)
        with mock.patch.dict(sys.modules, {"httpx": fake_httpx}):
            res = asyncio.run(
                lf.grade_open_weighted(
                    prompt_text="p",
                    system_text="s",
                    parse_fn=parse_fn,
                    full_score=24.0,
                    key_points=["a", "b"],
                    env=env,
                    log_fn=lambda _: None,
                    rotator=lf.GeminiKeyRotator(),
                )
            )
        self.assertEqual(len(calls1), 1)
        self.assertEqual(calls1[0]["json"]["model"], "spark-x2.6-4b")
        self.assertEqual(res.strategy, "spark_primary")
        self.assertEqual(res.provider, "spark:spark-x2.6-4b")
        self.assertEqual(res.weights, {"spark": 1.0})
        self.assertEqual(res.score, 18.5)

        # Case 2: Spark fails (403) -> CoArena backup, Gemini is not called
        def handler_coarena_fb(url, payload, headers):
            if "xf-yun.com" in url:
                return _FakeResponse(403, body={"error": {"code": 11200, "message": "forbidden"}})
            if "coarena.ai" in url:
                return _FakeResponse(
                    200,
                    body={"choices": [{"message": {"content": '{"score":1.5,"hit":["k"],"missed":[],"feedback":"C"}'}}]},
                )
            raise AssertionError(f"Unexpected call when CoArena succeeds: {url}")

        fake_httpx, _ = _make_fake_httpx(handler_coarena_fb, get_handler=coarena_models)
        lf.reset_provider_caches()
        with mock.patch.dict(sys.modules, {"httpx": fake_httpx}):
            res2 = asyncio.run(
                lf.grade_open_weighted(
                    prompt_text="p",
                    system_text="s",
                    parse_fn=parse_fn,
                    full_score=2.0,
                    key_points=["k"],
                    env=env,
                    log_fn=lambda _: None,
                    rotator=lf.GeminiKeyRotator(),
                )
            )
        self.assertEqual(res2.strategy, "coarena_fallback")
        self.assertEqual(res2.provider, "coarena:claude-fable-5")
        self.assertEqual(res2.weights, {"coarena": 1.0})
        self.assertEqual(res2.score, 1.5)

        # Case 3: Spark fails & CoArena switched-off -> Gemini fallback with multi-key rotation
        seen_gem_keys: list[str] = []

        def coarena_off(url, headers):
            return _FakeResponse(
                200,
                body={"data": []},
                headers={"x-coarena-model-api": "switched-off"},
            )

        def handler_gemini_fb(url, payload, headers):
            if "xf-yun.com" in url:
                return _FakeResponse(503, text="spark busy")
            if "generativelanguage.googleapis.com" in url:
                gk = headers.get("x-goog-api-key", "")
                seen_gem_keys.append(gk)
                if gk == "gem-k1":
                    return _FakeResponse(429, text="RESOURCE_EXHAUSTED")
                return _FakeResponse(
                    200,
                    body={"candidates": [{"content": {"parts": [{"text": '{"score":2.0,"hit":["k"],"missed":[],"feedback":"G2"}'}]}}]},
                )
            raise AssertionError(f"Unexpected call when Gemini succeeds: {url}")

        fake_httpx, _ = _make_fake_httpx(handler_gemini_fb, get_handler=coarena_off)
        lf.reset_provider_caches()
        with mock.patch.dict(sys.modules, {"httpx": fake_httpx}):
            res3 = asyncio.run(
                lf.grade_open_weighted(
                    prompt_text="p",
                    system_text="s",
                    parse_fn=parse_fn,
                    full_score=2.0,
                    key_points=["k"],
                    env=env,
                    log_fn=lambda _: None,
                    rotator=lf.GeminiKeyRotator(),
                )
            )
        self.assertEqual(seen_gem_keys, ["gem-k1", "gem-k2"])
        self.assertEqual(res3.strategy, "gemini_fallback")
        self.assertEqual(res3.provider, "gemini#2")
        self.assertEqual(res3.weights, {"gemini": 1.0})
        self.assertEqual(res3.score, 2.0)

        # Case 4: Spark, CoArena, and Gemini all fail -> openai_last_resort
        def handler_all_fail_to_openai(url, payload, headers):
            if "xf-yun.com" in url:
                return _FakeResponse(503, text="spark busy")
            if "generativelanguage.googleapis.com" in url:
                return _FakeResponse(429, text="quota exceeded")
            return _FakeResponse(
                200,
                body={"choices": [{"message": {"content": '{"score":1.0,"hit":["k"],"missed":[],"feedback":"OA"}'}}]},
            )

        fake_httpx, _ = _make_fake_httpx(handler_all_fail_to_openai, get_handler=coarena_off)
        lf.reset_provider_caches()
        with mock.patch.dict(sys.modules, {"httpx": fake_httpx}):
            res4 = asyncio.run(
                lf.grade_open_weighted(
                    prompt_text="p",
                    system_text="s",
                    parse_fn=parse_fn,
                    full_score=2.0,
                    key_points=["k"],
                    env=env,
                    log_fn=lambda _: None,
                    rotator=lf.GeminiKeyRotator(),
                )
            )
        self.assertEqual(res4.strategy, "openai_last_resort")
        self.assertEqual(res4.provider, "openai:deepseek-chat")
        self.assertEqual(res4.weights, {"openai": 1.0})
        self.assertEqual(res4.score, 1.0)

    def test_generate_with_failover_spark_fails_then_rotates_3_gemini_keys_then_openai(self) -> None:
        env = {
            "SPARK_API_KEY": "ak-spark-fb",
            "GEMINI_API_KEY": "gk1",
            "GEMINI_API_KEY_2": "gk2",
            "GEMINI_API_KEY_3": "gk3",
            "LLM_BASE_URL": "https://api.example.com/v1",
            "LLM_API_KEY": "oa-last",
            "LLM_MODEL": "deepseek-chat",
        }
        order: list[str] = []

        def handler(url, payload, headers):
            if "xf-yun.com" in url:
                order.append("spark")
                return _FakeResponse(503, text="spark busy")
            if "generativelanguage.googleapis.com" in url:
                order.append(headers.get("x-goog-api-key", ""))
                return _FakeResponse(429, text="RESOURCE_EXHAUSTED")
            order.append("openai")
            return _FakeResponse(
                200,
                body={"choices": [{"message": {"content": '{"ok":true}'}}]},
            )

        fake_httpx, _ = _make_fake_httpx(handler)
        with mock.patch.dict(sys.modules, {"httpx": fake_httpx}):
            res = asyncio.run(
                lf.generate_with_failover(
                    prompt_text="p",
                    system_text="s",
                    parse_fn=json.loads,
                    env=env,
                    log_fn=lambda _: None,
                    rotator=lf.GeminiKeyRotator(),
                )
            )
        self.assertEqual(order, ["spark", "gk1", "gk2", "gk3", "openai"])
        self.assertEqual(res.provider, "openai:deepseek-chat")
        self.assertEqual(res.fallback_from, "spark:spark-x2.6-4b")

    def test_generate_with_failover_fast_aborts_on_timeout_or_404(self) -> None:
        env = {
            "SPARK_API_KEY": "ak-spark-fb",
            "GEMINI_API_KEY": "gk1",
            "GEMINI_API_KEY_2": "gk2",
            "GEMINI_API_KEY_3": "gk3",
            "LLM_BASE_URL": "https://api.example.com/v1",
            "LLM_API_KEY": "oa-last",
            "LLM_MODEL": "deepseek-chat",
        }
        for mode in ("timeout", "404"):
            with self.subTest(mode=mode):
                gem_attempts: list[str] = []

                def handler(url, payload, headers):
                    if "xf-yun.com" in url:
                        return _FakeResponse(503, text="spark down")
                    if "generativelanguage.googleapis.com" in url:
                        gem_attempts.append(headers.get("x-goog-api-key", ""))
                        if mode == "timeout":
                            raise TimeoutError("Read timed out")
                        return _FakeResponse(404, text='{"error":{"message":"model not found"}}')
                    return _FakeResponse(
                        200,
                        body={"choices": [{"message": {"content": '{"ok":true}'}}]},
                    )

                fake_httpx, _ = _make_fake_httpx(handler)
                with mock.patch.dict(sys.modules, {"httpx": fake_httpx}):
                    res = asyncio.run(
                        lf.generate_with_failover(
                            prompt_text="p",
                            system_text="s",
                            parse_fn=json.loads,
                            env=env,
                            log_fn=lambda _: None,
                            rotator=lf.GeminiKeyRotator(),
                        )
                    )
                self.assertEqual(gem_attempts, ["gk1"])
                self.assertEqual(res.provider, "openai:deepseek-chat")
                self.assertEqual(res.fallback_from, "spark:spark-x2.6-4b")

    def test_generate_with_failover_fast_aborts_after_two_consecutive_503(self) -> None:
        env = {
            "SPARK_API_KEY": "ak-spark-fb",
            "GEMINI_API_KEY": "gk1",
            "GEMINI_API_KEY_2": "gk2",
            "GEMINI_API_KEY_3": "gk3",
            "GEMINI_API_KEY_4": "gk4",
            "LLM_BASE_URL": "https://api.example.com/v1",
            "LLM_API_KEY": "oa-last",
            "LLM_MODEL": "deepseek-chat",
        }
        gem_attempts: list[str] = []

        def handler(url, payload, headers):
            if "xf-yun.com" in url:
                return _FakeResponse(503, text="spark down")
            if "generativelanguage.googleapis.com" in url:
                gem_attempts.append(headers.get("x-goog-api-key", ""))
                return _FakeResponse(
                    503,
                    body={
                        "error": {
                            "code": 503,
                            "status": "UNAVAILABLE",
                            "message": "This model is currently experiencing high demand.",
                        }
                    },
                )
            return _FakeResponse(
                200,
                body={"choices": [{"message": {"content": '{"ok":true}'}}]},
            )

        fake_httpx, _ = _make_fake_httpx(handler)
        with mock.patch.dict(sys.modules, {"httpx": fake_httpx}):
            res = asyncio.run(
                lf.generate_with_failover(
                    prompt_text="p",
                    system_text="s",
                    parse_fn=json.loads,
                    env=env,
                    log_fn=lambda _: None,
                    rotator=lf.GeminiKeyRotator(),
                )
            )
        self.assertEqual(gem_attempts, ["gk1", "gk2"])
        self.assertEqual(res.provider, "openai:deepseek-chat")
        self.assertEqual(res.fallback_from, "spark:spark-x2.6-4b")

    def test_call_openai_compat_retries_lowercase_model_on_10404_route_error(self) -> None:
        spec = lf.ProviderSpec(
            name="spark:Spark-X2.6-4B",
            display="spark (Spark-X2.6-4B)",
            kind="openai_compat",
            api_key="ak-test-spark",
            model="Spark-X2.6-4B",
            base_url="https://maas-api.cn-huabei-1.xf-yun.com/v2",
            max_tokens=8192,
        )
        seen_models: list[str] = []

        def handler(url, payload, headers):
            seen_models.append(payload["model"])
            if payload["model"] == "Spark-X2.6-4B":
                return _FakeResponse(
                    400,
                    body={
                        "error": {
                            "code": 10404,
                            "message": "no category route found",
                        }
                    },
                )
            return _FakeResponse(
                200,
                body={"choices": [{"message": {"content": '{"ok":true}'}}]},
            )

        fake_httpx, _ = _make_fake_httpx(handler)
        with mock.patch.dict(sys.modules, {"httpx": fake_httpx}):
            out = asyncio.run(
                lf.call_openai_compat(spec, prompt_text="p", system_text="s")
            )
        self.assertEqual(seen_models, ["Spark-X2.6-4B", "spark-x2.6-4b"])
        self.assertEqual(out, '{"ok":true}')

    def test_all_failed_error_keeps_spark_reason_visible_after_gemini_503s(self) -> None:
        from server import paper_job_store

        env = {
            "GEMINI_API_KEY": "gk1",
            "GEMINI_API_KEY_2": "gk2",
            "GEMINI_API_KEY_3": "gk3",
            "SPARK_API_KEY": "ak-spark-fail",
        }

        def handler(url, payload, headers):
            if "generativelanguage.googleapis.com" in url:
                return _FakeResponse(
                    503,
                    body={
                        "error": {
                            "code": 503,
                            "status": "UNAVAILABLE",
                            "message": "This model is currently experiencing high demand. Spikes in demand are usually temporary. Please try again later.",
                        }
                    },
                )
            return _FakeResponse(
                403,
                body={
                    "error": {
                        "code": 11200,
                        "message": "no valid authorization: insufficient quota",
                    }
                },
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
                        rotator=lf.GeminiKeyRotator(),
                    )
                )
        sanitized = paper_job_store.sanitize_error_text(str(ctx.exception))
        self.assertIn("gemini#1", sanitized)
        self.assertIn("UNAVAILABLE", sanitized)
        self.assertIn("spark:spark-x2.6-4b", sanitized)
        self.assertIn("11200", sanitized)
        self.assertNotIn("ak-spark-fail", sanitized)


class CoArenaAndMultiProviderTests(unittest.TestCase):
    def setUp(self) -> None:
        lf.reset_provider_caches()

    def tearDown(self) -> None:
        lf.reset_provider_caches()

    def test_coarena_defaults_and_multikey_resolution(self) -> None:
        env = {
            "SPARK_API_KEY": "ak-spark-test",
            "COARENA_API_KEY": "Bearer " + "coa_" + "test_primary_123456",
            "COARENA_API_KEY_2": "coa_" + "test_second_654321",
            "GEMINI_API_KEY": "gem-test",
        }
        providers = lf.resolve_providers(env)
        self.assertEqual(
            [p.name for p in providers],
            ["spark:spark-x2.6-4b", "coarena#1:auto", "coarena#2:auto", "gemini"],
        )
        self.assertEqual(providers[1].base_url, "https://coarena.ai/api/v1")
        self.assertEqual(providers[1].api_key, "coa_" + "test_primary_123456")
        self.assertTrue(providers[1].auto_discover_models)
        self.assertEqual(
            lf.active_provider_labels(env),
            ["spark (spark-x2.6-4b)", "coarena (auto) x2", "gemini (gemini-2.5-flash)"],
        )
        self.assertEqual(
            lf.describe_generation_strategy(env),
            "spark(spark-x2.6-4b) -> coarena(auto) -> gemini(gemini-2.5-flash)",
        )
        self.assertEqual(
            lf.describe_grading_strategy(env),
            "spark(spark-x2.6-4b) -> coarena(auto) -> gemini(gemini-2.5-flash)",
        )

    def test_spark_403_falls_back_to_coarena_auto_discovered_model(self) -> None:
        coa_key = "coa_" + "live_secret_12345678"
        env = {
            "SPARK_API_KEY": "ak-spark-403-secret",
            "COARENA_API_KEY": coa_key,
            "GEMINI_API_KEY": "gem-unused",
        }

        def get_handler(url, headers):
            self.assertEqual(url, "https://coarena.ai/api/v1/models")
            self.assertEqual(headers.get("Authorization"), f"Bearer {coa_key}")
            return _FakeResponse(
                200,
                body={
                    "object": "list",
                    "data": [
                        {"id": "paid-only", "pricing": {"prompt": "0.00001", "completion": "0.00002"}},
                        {"id": "claude-fable-5", "pricing": {"prompt": "0", "completion": "0"}},
                        {"id": "gemini-3.8-flash", "pricing": {"prompt": "0", "completion": "0"}},
                    ],
                },
            )

        def post_handler(url, payload, headers):
            if "xf-yun.com" in url:
                return _FakeResponse(
                    403,
                    body={"error": {"code": 11200, "message": "no valid authorization"}},
                )
            if "coarena.ai" in url:
                self.assertEqual(payload["model"], "claude-fable-5")
                return _FakeResponse(
                    200,
                    body={"choices": [{"message": {"content": '{"manifest":{"ok":true},"dialogueLines":["a"]}'}}]},
                )
            raise AssertionError(f"Unexpected call to {url}")

        fake_httpx, calls = _make_fake_httpx(post_handler, get_handler=get_handler)
        with mock.patch.dict(sys.modules, {"httpx": fake_httpx}):
            res = asyncio.run(
                lf.generate_with_failover(
                    prompt_text="make paper",
                    system_text="sys",
                    parse_fn=json.loads,
                    env=env,
                    log_fn=lambda _: None,
                )
            )
        self.assertEqual(res.provider, "coarena:claude-fable-5")
        self.assertEqual(res.fallback_from, "spark:spark-x2.6-4b")
        self.assertEqual(res.parsed, {"manifest": {"ok": True}, "dialogueLines": ["a"]})
        self.assertEqual([c["method"] for c in calls], ["POST", "GET", "POST"])

    def test_coarena_402_and_model_off_rotate_to_next_discovered_model(self) -> None:
        env = {"COARENA_API_KEY": "coa_" + "model_rotate_123456"}
        tried_models: list[str] = []

        def get_handler(url, headers):
            return _FakeResponse(
                200,
                body={
                    "object": "list",
                    "data": [
                        {"id": "claude-fable-5", "pricing": {"prompt": "0", "completion": "0"}},
                        {"id": "gemini-3.8-flash", "pricing": {"prompt": "0", "completion": "0"}},
                        {"id": "gpt-6-luna", "pricing": {"prompt": "0", "completion": "0"}},
                    ],
                },
            )

        def post_handler(url, payload, headers):
            m = payload["model"]
            tried_models.append(m)
            if m == "claude-fable-5":
                return _FakeResponse(402, body={"error": {"code": "payment_required", "message": "paid model"}})
            if m == "gemini-3.8-flash":
                return _FakeResponse(400, body={"error": {"code": "model_off", "message": "model switched off"}})
            return _FakeResponse(200, body={"choices": [{"message": {"content": '{"ok":true}'}}]})

        fake_httpx, _ = _make_fake_httpx(post_handler, get_handler=get_handler)
        with mock.patch.dict(sys.modules, {"httpx": fake_httpx}):
            res = asyncio.run(
                lf.generate_with_failover(
                    prompt_text="p",
                    system_text="s",
                    parse_fn=json.loads,
                    env=env,
                    log_fn=lambda _: None,
                )
            )
        self.assertEqual(tried_models, ["claude-fable-5", "gemini-3.8-flash", "gpt-6-luna"])
        self.assertEqual(res.provider, "coarena:gpt-6-luna")

    def test_coarena_switched_off_fast_aborts_to_gemini(self) -> None:
        env = {
            "COARENA_API_KEY": "coa_" + "off_secret_12345678",
            "GEMINI_API_KEY": "gem-fallback-ok",
        }

        def get_handler(url, headers):
            return _FakeResponse(
                200,
                body={"object": "list", "data": [], "has_more": False},
                headers={"x-coarena-model-api": "switched-off"},
            )

        def post_handler(url, payload, headers):
            if "coarena.ai" in url:
                raise AssertionError("Must not POST to CoArena when /models reports switched-off")
            return _FakeResponse(
                200,
                body={"candidates": [{"content": {"parts": [{"text": '{"ok":1}'}]}}]},
            )

        fake_httpx, calls = _make_fake_httpx(post_handler, get_handler=get_handler)
        with mock.patch.dict(sys.modules, {"httpx": fake_httpx}):
            res = asyncio.run(
                lf.generate_with_failover(
                    prompt_text="p",
                    system_text="s",
                    parse_fn=json.loads,
                    env=env,
                    log_fn=lambda _: None,
                )
            )
        self.assertEqual(res.provider, "gemini")
        self.assertEqual(res.fallback_from, "coarena:auto")
        self.assertEqual([c["method"] for c in calls], ["GET", "POST"])

    def test_extra_env_and_json_providers_and_custom_order(self) -> None:
        env = {
            "SPARK_API_KEY": "ak-spark-ext",
            "COARENA_API_KEY": "coa_" + "ext_12345678",
            "LLM_EXTRA_PROVIDERS": "openrouter, groq",
            "OPENROUTER_BASE_URL": "https://openrouter.ai/api/v1",
            "OPENROUTER_API_KEY": "sk-or-secret-123456",
            "OPENROUTER_MODEL": "openai/gpt-5-mini",
            "GROQ_BASE_URL": "https://api.groq.com/openai/v1",
            "GROQ_API_KEY": "gsk-secret",
            "GROQ_MODEL": "llama-3.3-70b",
            "LLM_PROVIDERS_JSON": json.dumps([
                {
                    "id": "customhub",
                    "base_url": "https://hub.example.com/v1",
                    "api_key": "Bearer hub-token-123",
                    "model": "hub-v1",
                }
            ]),
            "LLM_GENERATION_ORDER": "customhub,openrouter,spark",
        }
        chain = lf.resolve_provider_chain(env)
        ids = [grp[0].provider_id for grp in chain]
        self.assertEqual(ids, ["customhub", "openrouter", "spark", "coarena", "groq"])
        self.assertEqual(
            lf.describe_generation_strategy(env),
            "customhub(hub-v1) -> openrouter(openai/gpt-5-mini) -> spark(spark-x2.6-4b) -> coarena(auto) -> groq(llama-3.3-70b)",
        )

    def test_grade_open_weighted_falls_back_to_coarena_when_spark_and_gemini_fail(self) -> None:
        env = {
            "SPARK_API_KEY": "ak-spark-403",
            "GEMINI_API_KEY": "gem-timeout",
            "COARENA_API_KEY": "coa_" + "grade_secret_123456",
        }

        def get_handler(url, headers):
            return _FakeResponse(200, body={"data": [{"id": "claude-fable-5"}]})

        def post_handler(url, payload, headers):
            if "xf-yun.com" in url:
                return _FakeResponse(403, body={"error": {"code": 11200, "message": "no active order"}})
            if "generativelanguage.googleapis.com" in url:
                raise TimeoutError("Read timed out")
            return _FakeResponse(
                200,
                body={"choices": [{"message": {"content": '{"score":1.5,"hit":["k1"],"missed":["k2"],"feedback":"OK"}'}}]},
            )

        fake_httpx, _ = _make_fake_httpx(post_handler, get_handler=get_handler)
        with mock.patch.dict(sys.modules, {"httpx": fake_httpx}):
            res = asyncio.run(
                lf.grade_open_weighted(
                    prompt_text="p",
                    system_text="s",
                    parse_fn=json.loads,
                    full_score=2.0,
                    key_points=["k1", "k2"],
                    env=env,
                    log_fn=lambda _: None,
                    rotator=lf.GeminiKeyRotator(),
                )
            )
        self.assertEqual(res.strategy, "coarena_fallback")
        self.assertEqual(res.provider, "coarena:claude-fable-5")
        self.assertEqual(res.score, 1.5)
        self.assertEqual(res.weights, {"coarena": 1.0})

    def test_probe_all_providers_reports_switched_off_and_redacts_keys(self) -> None:
        secret = "coa_" + "super_secret_probe_9999"
        env = {"COARENA_API_KEY": secret}

        def get_handler(url, headers):
            return _FakeResponse(
                200,
                body={"data": []},
                headers={"x-coarena-model-api": "switched-off"},
            )

        fake_httpx, _ = _make_fake_httpx(lambda *_: _FakeResponse(500), get_handler=get_handler)
        with mock.patch.dict(sys.modules, {"httpx": fake_httpx}):
            report = asyncio.run(lf.probe_all_providers(env=env, live_ping=True))
        self.assertEqual(len(report), 1)
        self.assertEqual(report[0]["id"], "coarena")
        self.assertTrue(report[0]["switched_off"])
        self.assertFalse(report[0]["ok"])
        self.assertNotIn(secret, json.dumps(report))

        spark_fake = "ak-" + "abcdef" + "123456"
        redacted = lf.sanitize_error_text(f"err with {secret} and {spark_fake}")
        self.assertNotIn(secret, redacted)
        self.assertNotIn(spark_fake, redacted)
        self.assertIn("***", redacted)

    def test_probe_all_providers_clears_models_404_error_when_live_ping_succeeds(self) -> None:
        env = {"SPARK_API_KEY": "ak-spark-probe-ok"}

        def get_handler(url, headers):
            return _FakeResponse(404, text="models endpoint not supported")

        def post_handler(url, payload, headers):
            self.assertEqual(payload["model"], "spark-x2.6-4b")
            self.assertIs(payload["enable_thinking"], False)
            return _FakeResponse(200, body={"choices": [{"message": {"content": '{"ok":true}'}}]})

        fake_httpx, _ = _make_fake_httpx(post_handler, get_handler=get_handler)
        with mock.patch.dict(sys.modules, {"httpx": fake_httpx}):
            report = asyncio.run(lf.probe_all_providers(env=env, live_ping=True))
        self.assertEqual(len(report), 1)
        self.assertTrue(report[0]["ok"])
        self.assertTrue(report[0]["ping_ok"])
        self.assertEqual(report[0]["error"], "")
        self.assertEqual(report[0]["models"], ["spark-x2.6-4b"])
        self.assertEqual(report[0]["model_count"], 1)

    def test_call_openai_compat_retries_alt_disable_thinking_and_reports_diagnostics(self) -> None:
        spec = lf.ProviderSpec(
            name="spark:spark-x2.6-4b",
            display="spark (spark-x2.6-4b)",
            kind="openai_compat",
            api_key="ak-spark-think-test",
            model="spark-x2.6-4b",
            base_url="https://maas-api.cn-huabei-1.xf-yun.com/v2",
            max_tokens=8192,
            disable_thinking=True,
        )
        seen_payloads: list[dict] = []

        def handler_retry_ok(url, payload, headers):
            seen_payloads.append(dict(payload))
            if len(seen_payloads) == 1:
                self.assertIs(payload.get("enable_thinking"), False)
                return _FakeResponse(
                    200,
                    body={
                        "choices": [
                            {
                                "finish_reason": "length",
                                "message": {"content": "", "reasoning_content": "thinking..."},
                            }
                        ],
                        "usage": {"completion_tokens": 8192},
                    },
                )
            self.assertNotIn("enable_thinking", payload)
            self.assertEqual(payload.get("thinking"), {"type": "disabled"})
            self.assertEqual(payload.get("chat_template_kwargs"), {"enable_thinking": False})
            return _FakeResponse(
                200,
                body={"choices": [{"finish_reason": "stop", "message": {"content": '{"ok":true}'}}]},
            )

        fake_httpx, _ = _make_fake_httpx(handler_retry_ok)
        with mock.patch.dict(sys.modules, {"httpx": fake_httpx}):
            out = asyncio.run(lf.call_openai_compat(spec, prompt_text="p", system_text="s"))
        self.assertEqual(out, '{"ok":true}')
        self.assertEqual(len(seen_payloads), 2)

        def handler_still_empty(url, payload, headers):
            return _FakeResponse(
                200,
                body={
                    "choices": [
                        {
                            "finish_reason": "length",
                            "message": {"content": "", "reasoning_content": "x" * 123},
                        }
                    ],
                    "usage": {"completion_tokens": 8192},
                },
            )

        fake_httpx_empty, _ = _make_fake_httpx(handler_still_empty)
        with mock.patch.dict(sys.modules, {"httpx": fake_httpx_empty}):
            with self.assertRaises(lf.ProviderCallError) as ctx:
                asyncio.run(lf.call_openai_compat(spec, prompt_text="p", system_text="s"))
        err_msg = str(ctx.exception)
        self.assertIn("finish_reason=length", err_msg)
        self.assertIn("reasoning_len=123", err_msg)
        self.assertIn("completion_tokens=8192", err_msg)

    def test_probe_all_providers_reports_exception_type_when_str_is_empty(self) -> None:
        env = {"GEMINI_API_KEY": "gem-timeout-empty-str"}

        def post_handler(url, payload, headers):
            raise TimeoutError()

        fake_httpx, _ = _make_fake_httpx(post_handler)
        with mock.patch.dict(sys.modules, {"httpx": fake_httpx}):
            report = asyncio.run(lf.probe_all_providers(env=env, live_ping=True))
        self.assertEqual(len(report), 1)
        self.assertFalse(report[0]["ok"])
        self.assertFalse(report[0]["ping_ok"])
        self.assertEqual(report[0]["error"], "TimeoutError")

    def test_strip_thinking_tags_handles_closed_and_unclosed_blocks(self) -> None:
        self.assertEqual(lf.strip_thinking_tags('<think>plan</think>\n{"ok":true}').strip(), '{"ok":true}')
        self.assertEqual(lf.strip_thinking_tags("<think>truncated reasoning without close").strip(), "")
        self.assertEqual(lf.strip_thinking_tags('<think>draft {"ok":true}').strip(), '{"ok":true}')

    def test_call_openai_compat_alt_400_fallback_and_length_max_tokens_bump(self) -> None:
        spec = lf.ProviderSpec(
            name="spark:spark-x2.6-4b",
            display="spark (spark-x2.6-4b)",
            kind="openai_compat",
            api_key="ak-spark-len-test",
            model="spark-x2.6-4b",
            base_url="https://maas-api.cn-huabei-1.xf-yun.com/v2",
            max_tokens=8192,
            disable_thinking=True,
        )
        seen_payloads: list[dict] = []

        def handler(url, payload, headers):
            seen_payloads.append(dict(payload))
            idx = len(seen_payloads)
            if idx == 1:
                # enable_thinking: False -> still empty with reasoning_content
                return _FakeResponse(
                    200,
                    body={
                        "choices": [
                            {
                                "finish_reason": "length",
                                "message": {"content": "", "reasoning_content": "r1"},
                            }
                        ],
                        "usage": {"completion_tokens": 8192},
                    },
                )
            if idx == 2:
                # combined thinking + chat_template_kwargs rejected with 400
                return _FakeResponse(400, body={"error": {"message": "unknown param thinking"}})
            if idx == 3:
                # chat_template_kwargs alone accepted, still truncated by length
                self.assertEqual(payload.get("chat_template_kwargs"), {"enable_thinking": False})
                self.assertNotIn("thinking", payload)
                return _FakeResponse(
                    200,
                    body={
                        "choices": [
                            {
                                "finish_reason": "length",
                                "message": {"content": "<think>still thinking", "reasoning_content": "r2"},
                            }
                        ],
                        "usage": {"completion_tokens": 8192},
                    },
                )
            # Final bump: max_tokens=16384 + reasoning_effort="low"
            self.assertEqual(payload.get("max_tokens"), 16384)
            self.assertEqual(payload.get("reasoning_effort"), "low")
            self.assertEqual(payload.get("chat_template_kwargs"), {"enable_thinking": False})
            return _FakeResponse(
                200,
                body={"choices": [{"finish_reason": "stop", "message": {"content": '{"bumped":true}'}}]},
            )

        fake_httpx, _ = _make_fake_httpx(handler)
        with mock.patch.dict(sys.modules, {"httpx": fake_httpx}):
            out = asyncio.run(lf.call_openai_compat(spec, prompt_text="p", system_text="s"))
        self.assertEqual(out, '{"bumped":true}')
        self.assertEqual(len(seen_payloads), 4)

    def test_call_gemini_thinking_level_fallback_and_thought_parts(self) -> None:
        # Gemini 4 defaults to LOW
        gem4_specs = lf.resolve_gemini_providers({"GEMINI_API_KEY": "gem-k4", "GEMINI_MODEL": "gemini-4-hydrogen"})
        self.assertEqual(gem4_specs[0].thinking_level, "LOW")
        # Gemini 2.5 omits thinking_level by default
        gem25_specs = lf.resolve_gemini_providers({"GEMINI_API_KEY": "gem-k25", "GEMINI_MODEL": "gemini-2.5-flash"})
        self.assertEqual(gem25_specs[0].thinking_level, "")
        # Env override respected
        gem_med = lf.resolve_gemini_providers(
            {"GEMINI_API_KEY": "gem-km", "GEMINI_MODEL": "gemini-4-hydrogen", "GEMINI_THINKING_LEVEL": "medium"}
        )
        self.assertEqual(gem_med[0].thinking_level, "MEDIUM")
        gem_off = lf.resolve_gemini_providers(
            {"GEMINI_API_KEY": "gem-ko", "GEMINI_MODEL": "gemini-4-hydrogen", "GEMINI_THINKING_LEVEL": "off"}
        )
        self.assertEqual(gem_off[0].thinking_level, "")

        # Verify thinkingConfig sent and thought=True part skipped
        seen_payloads: list[dict] = []

        def handler_ok(url, payload, headers):
            seen_payloads.append(dict(payload))
            return _FakeResponse(
                200,
                body={
                    "candidates": [
                        {
                            "finishReason": "STOP",
                            "content": {
                                "parts": [
                                    {"thought": True, "text": "internal plan"},
                                    {"text": '{"manifest":{"ok":true}}'},
                                ]
                            },
                        }
                    ]
                },
            )

        fake_httpx, _ = _make_fake_httpx(handler_ok)
        with mock.patch.dict(sys.modules, {"httpx": fake_httpx}):
            out = asyncio.run(lf.call_gemini(gem4_specs[0], prompt_text="p", system_text="s"))
        self.assertEqual(out, '{"manifest":{"ok":true}}')
        self.assertEqual(
            seen_payloads[0]["generationConfig"].get("thinkingConfig"),
            {"thinkingLevel": "LOW"},
        )

        # Verify HTTP 400 mentioning thinking retries without thinkingConfig
        retry_payloads: list[dict] = []

        def handler_400_retry(url, payload, headers):
            retry_payloads.append(dict(payload))
            if len(retry_payloads) == 1:
                return _FakeResponse(
                    400,
                    body={"error": {"status": "INVALID_ARGUMENT", "message": "thinkingConfig not supported"}},
                )
            self.assertNotIn("thinkingConfig", payload["generationConfig"])
            return _FakeResponse(
                200,
                body={"candidates": [{"content": {"parts": [{"text": '{"fallback":true}'}]}}]},
            )

        fake_httpx_retry, _ = _make_fake_httpx(handler_400_retry)
        with mock.patch.dict(sys.modules, {"httpx": fake_httpx_retry}):
            out2 = asyncio.run(lf.call_gemini(gem4_specs[0], prompt_text="p", system_text="s"))
        self.assertEqual(out2, '{"fallback":true}')
        self.assertEqual(len(retry_payloads), 2)

        # Verify Gemini 2.5 defaults to thinkingBudget=0 to avoid ReadTimeout on long JSON outputs
        g25_payloads: list[dict] = []

        def handler_g25(url, payload, headers):
            g25_payloads.append(dict(payload))
            return _FakeResponse(
                200,
                body={"candidates": [{"content": {"parts": [{"text": '{"ok":25}'}]}}]},
            )

        fake_httpx_25, _ = _make_fake_httpx(handler_g25)
        with mock.patch.dict(sys.modules, {"httpx": fake_httpx_25}):
            out3 = asyncio.run(lf.call_gemini(gem25_specs[0], prompt_text="p", system_text="s"))
        self.assertEqual(out3, '{"ok":25}')
        self.assertEqual(
            g25_payloads[0]["generationConfig"].get("thinkingConfig"),
            {"thinkingBudget": 0},
        )

    def test_coarena_switched_off_from_chat_completions_is_cached(self) -> None:
        env = {
            "COARENA_API_KEY": "coa_" + "chat_off_123456",
            "COARENA_MODEL": "claude-fable-5",
            "GEMINI_API_KEY": "gem-after-cache",
        }
        post_counts = {"coarena": 0, "gemini": 0}

        def post_handler(url, payload, headers):
            if "coarena.ai" in url:
                post_counts["coarena"] += 1
                return _FakeResponse(
                    503,
                    body={"error": {"code": "model_api_off", "message": "turned off right now"}},
                    headers={"x-coarena-model-api": "switched-off"},
                )
            post_counts["gemini"] += 1
            return _FakeResponse(
                200,
                body={"candidates": [{"content": {"parts": [{"text": '{"ok":true}'}]}}]},
            )

        fake_httpx, _ = _make_fake_httpx(post_handler)
        with mock.patch.dict(sys.modules, {"httpx": fake_httpx}):
            r1 = asyncio.run(
                lf.generate_with_failover(prompt_text="p1", system_text="s", env=env, log_fn=lambda _: None)
            )
            r2 = asyncio.run(
                lf.generate_with_failover(prompt_text="p2", system_text="s", env=env, log_fn=lambda _: None)
            )
        self.assertEqual(r1.provider, "gemini")
        self.assertEqual(r2.provider, "gemini")
        self.assertEqual(post_counts["coarena"], 1)
        self.assertEqual(post_counts["gemini"], 2)

    def test_call_openai_compat_json_mode_strips_on_400(self) -> None:
        spec = lf.ProviderSpec(
            name="spark:spark-x2.6-4b",
            display="spark (spark-x2.6-4b)",
            kind="openai_compat",
            api_key="ak-spark-json-test",
            model="spark-x2.6-4b",
            base_url="https://maas-api.cn-huabei-1.xf-yun.com/v2",
            max_tokens=8192,
            disable_thinking=True,
        )
        seen_payloads: list[dict] = []

        def handler(url, payload, headers):
            seen_payloads.append(dict(payload))
            if len(seen_payloads) == 1:
                self.assertEqual(payload.get("response_format"), {"type": "json_object"})
                self.assertIs(payload.get("enable_thinking"), False)
                return _FakeResponse(400, body={"error": {"message": "enable_thinking unsupported"}})
            if len(seen_payloads) == 2:
                self.assertNotIn("enable_thinking", payload)
                self.assertEqual(payload.get("response_format"), {"type": "json_object"})
                return _FakeResponse(400, body={"error": {"message": "response_format unsupported"}})
            self.assertNotIn("response_format", payload)
            return _FakeResponse(200, body={"choices": [{"message": {"content": '{"ok":true}'}}]})

        fake_httpx, _ = _make_fake_httpx(handler)
        with mock.patch.dict(sys.modules, {"httpx": fake_httpx}):
            out = asyncio.run(lf.call_openai_compat(spec, prompt_text="p", system_text="s"))
        self.assertEqual(out, '{"ok":true}')
        self.assertEqual(len(seen_payloads), 3)

    def test_spark_parse_error_retries_once_at_lower_temperature(self) -> None:
        env = {
            "SPARK_API_KEY": "ak-spark-retry-json",
            "GEMINI_API_KEY": "gem-unused-key",
        }
        seen_temps: list[float] = []

        def handler(url, payload, headers):
            if "generativelanguage.googleapis.com" in url:
                raise AssertionError("Gemini must not be called when Spark retry succeeds")
            seen_temps.append(float(payload["temperature"]))
            if len(seen_temps) == 1:
                return _FakeResponse(200, body={"choices": [{"message": {"content": '{"bad": json'}}]})
            return _FakeResponse(200, body={"choices": [{"message": {"content": '{"fixed":true}'}}]})

        fake_httpx, _ = _make_fake_httpx(handler)
        with mock.patch.dict(sys.modules, {"httpx": fake_httpx}):
            res = asyncio.run(
                lf.generate_with_failover(
                    prompt_text="p",
                    system_text="s",
                    parse_fn=json.loads,
                    temperature=0.7,
                    env=env,
                    log_fn=lambda _: None,
                )
            )
        self.assertEqual(seen_temps, [0.7, 0.3])
        self.assertEqual(res.provider, "spark:spark-x2.6-4b")
        self.assertEqual(res.parsed, {"fixed": True})

    def test_probe_all_providers_caps_gemini_ping_max_output_tokens(self) -> None:
        env = {"GEMINI_API_KEY": "gem-ping-cap", "GEMINI_MODEL": "gemini-4-hydrogen"}
        seen_payloads: list[dict] = []

        def post_handler(url, payload, headers):
            seen_payloads.append(dict(payload))
            return _FakeResponse(
                200,
                body={"candidates": [{"content": {"parts": [{"text": '{"ok":true}'}]}}]},
            )

        fake_httpx, _ = _make_fake_httpx(post_handler)
        with mock.patch.dict(sys.modules, {"httpx": fake_httpx}):
            report = asyncio.run(lf.probe_all_providers(env=env, live_ping=True))
        self.assertTrue(report[0]["ping_ok"])
        self.assertEqual(seen_payloads[0]["generationConfig"].get("maxOutputTokens"), 128)
        self.assertEqual(
            seen_payloads[0]["generationConfig"].get("thinkingConfig"),
            {"thinkingLevel": "LOW"},
        )


if __name__ == "__main__":
    unittest.main()
