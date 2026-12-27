#!/usr/bin/env python3
"""Pure stdlib unit tests for server/llm_failover.py (Spark single pipeline + extensible multi-AI channels)."""
from __future__ import annotations

import asyncio
import json
import sys
import types
import unittest
from pathlib import Path
from unittest import mock

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from server import llm_failover as lf  # noqa: E402


class _FakeResponse:
    def __init__(self, status_code: int, payload=None, text: str = "", headers=None) -> None:
        self.status_code = status_code
        self._payload = payload
        self.text = text if text else (json.dumps(payload) if payload is not None else "")
        self.headers = dict(headers or {})

    def json(self):
        if self._payload is not None:
            return self._payload
        return json.loads(self.text)


def _install_fake_httpx(handler, get_handler=None):
    calls: list[dict] = []

    class _FakeAsyncClient:
        def __init__(self, timeout=None, **_kwargs) -> None:
            self.timeout = timeout

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_exc):
            return False

        async def post(self, url, json=None, headers=None):
            rec = {"method": "POST", "url": url, "json": json, "headers": dict(headers or {})}
            calls.append(rec)
            return await handler(url, json, headers or {})

        async def get(self, url, headers=None):
            rec = {"method": "GET", "url": url, "headers": dict(headers or {})}
            calls.append(rec)
            if get_handler is not None:
                return await get_handler(url, headers or {})
            return _FakeResponse(404, {"error": "no models"})

    fake_mod = types.ModuleType("httpx")
    fake_mod.AsyncClient = _FakeAsyncClient
    fake_mod.Timeout = lambda **kw: kw
    return fake_mod, calls


def _parse_json_obj(raw: str) -> dict:
    cleaned = lf.strip_thinking_tags(raw).strip()
    start, end = cleaned.find("{"), cleaned.rfind("}")
    if start < 0 or end <= start:
        raise ValueError("missing json object")
    return json.loads(cleaned[start : end + 1])


class LlmFailoverTests(unittest.TestCase):
    def setUp(self) -> None:
        lf.reset_provider_caches()

    def test_spark_single_pipeline_ignores_legacy_gemini_and_coarena(self) -> None:
        env = {
            "SPARK_API_KEY": "Bearer ak-spark-only-12345",
            "GEMINI_API_KEY": "legacy-gem-ignored",
            "COARENA_API_KEY": "legacy-coa-ignored",
        }
        self.assertEqual(lf.active_provider_labels(env), ["spark (spark-x2.6-4b)"])
        self.assertEqual(lf.describe_generation_strategy(env), "spark(spark-x2.6-4b)")
        self.assertEqual(lf.describe_grading_strategy(env), "spark(spark-x2.6-4b)")
        self.assertEqual(lf.describe_assistant_strategy(env), "spark(spark-x2.6-4b)")
        self.assertEqual([p.name for p in lf.resolve_providers(env)], ["spark:spark-x2.6-4b"])

        # Without Spark key, legacy keys alone yield zero active providers.
        legacy_only = {
            "GEMINI_API_KEY": "legacy-gem-ignored",
            "COARENA_API_KEY": "legacy-coa-ignored",
        }
        self.assertEqual(lf.active_provider_labels(legacy_only), [])
        self.assertEqual(lf.describe_generation_strategy(legacy_only), "none")
        self.assertEqual(lf.describe_grading_strategy(legacy_only), "none")
        self.assertEqual(lf.describe_assistant_strategy(legacy_only), "none")

    def test_spark_generation_and_grading_succeed(self) -> None:
        env = {"SPARK_API_KEY": "ak-spark-main-12345"}

        async def handler(url, body, headers):
            self.assertEqual(url, "https://maas-api.cn-huabei-1.xf-yun.com/v2/chat/completions")
            self.assertEqual(headers["Authorization"], "Bearer ak-spark-main-12345")
            self.assertEqual(body["model"], "spark-x2.6-4b")
            self.assertIs(body["enable_thinking"], False)
            return _FakeResponse(
                200,
                {
                    "choices": [
                        {
                            "message": {
                                "content": '<think>internal</think>{"score": 1.6, "hit": ["k1"], "missed": ["k2"], "feedback": "星火评分"}'
                            }
                        }
                    ]
                },
            )

        fake_httpx, calls = _install_fake_httpx(handler)
        with mock.patch.dict(sys.modules, {"httpx": fake_httpx}):
            gen_res = asyncio.run(
                lf.generate_with_failover(
                    prompt_text="make paper",
                    system_text="sys",
                    parse_fn=_parse_json_obj,
                    env=env,
                    log_fn=lambda _m: None,
                )
            )
            grade_res = asyncio.run(
                lf.grade_open_weighted(
                    prompt_text="grade",
                    system_text="sys",
                    parse_fn=_parse_json_obj,
                    full_score=2.0,
                    key_points=["k1", "k2"],
                    env=env,
                    log_fn=lambda _m: None,
                )
            )

        self.assertEqual(gen_res.provider, "spark:spark-x2.6-4b")
        self.assertEqual(grade_res.provider, "spark:spark-x2.6-4b")
        self.assertEqual(grade_res.strategy, "spark_primary")
        self.assertEqual(grade_res.score, 1.6)
        self.assertEqual(grade_res.weights, {"spark": 1.0})
        self.assertEqual(len(calls), 2)

    def test_extensible_providers_and_capability_filtering(self) -> None:
        env = {
            "SPARK_API_KEY": "ak-spark-cap",
            "LLM_EXTRA_PROVIDERS": "graderx",
            "GRADERX_BASE_URL": "https://graderx.example.com/v1",
            "GRADERX_API_KEY": "sk-graderx-12345",
            "GRADERX_MODEL": "gx-1",
            "GRADERX_CAPABILITIES": "grading",
            "GRADERX_WEIGHT": "0.6",
            "LLM_PROVIDERS_JSON": json.dumps(
                [
                    {
                        "id": "helperbot",
                        "base_url": "https://helper.example.com/v1",
                        "api_key": "sk-helper-12345",
                        "model": "hb-chat",
                        "capabilities": ["assistant"],
                    }
                ]
            ),
            "LLM_GRADING_ENSEMBLE": "true",
            "LLM_ASSISTANT_ORDER": "helperbot,spark",
        }
        self.assertEqual(lf.describe_generation_strategy(env), "spark(spark-x2.6-4b)")
        self.assertEqual(
            lf.describe_grading_strategy(env),
            "ensemble[spark(spark-x2.6-4b)+graderx(gx-1)]",
        )
        self.assertEqual(
            lf.describe_assistant_strategy(env),
            "helperbot(hb-chat) -> spark(spark-x2.6-4b)",
        )

    def test_multi_ai_weighted_grading_ensemble_and_graceful_degradation(self) -> None:
        env = {
            "SPARK_API_KEY": "ak-spark-ens",
            "LLM_EXTRA_PROVIDERS": "deepseek",
            "DEEPSEEK_BASE_URL": "https://api.deepseek.com/v1",
            "DEEPSEEK_API_KEY": "sk-deepseek-ens",
            "DEEPSEEK_MODEL": "deepseek-chat",
            "LLM_GRADING_ENSEMBLE": "true",
            "LLM_GRADING_WEIGHTS": "spark:0.4,deepseek:0.6",
        }

        async def handler(url, _body, _headers):
            if "xf-yun.com" in url:
                return _FakeResponse(
                    200,
                    {"choices": [{"message": {"content": '{"score": 1.0, "hit": ["a"], "missed": ["b"], "feedback": "spark fb"}'}}]},
                )
            return _FakeResponse(
                200,
                {"choices": [{"message": {"content": '{"score": 2.0, "hit": ["b"], "missed": ["a"], "feedback": "ds fb"}'}}]},
            )

        fake_httpx, _calls = _install_fake_httpx(handler)
        with mock.patch.dict(sys.modules, {"httpx": fake_httpx}):
            res = asyncio.run(
                lf.grade_open_weighted(
                    prompt_text="grade",
                    system_text="sys",
                    parse_fn=_parse_json_obj,
                    full_score=2.0,
                    key_points=["a", "b"],
                    env=env,
                    log_fn=lambda _m: None,
                )
            )
        # 1.0 * 0.4 + 2.0 * 0.6 = 1.6 -> rounded to nearest 0.5 = 1.5
        self.assertEqual(res.strategy, "weighted_ensemble")
        self.assertEqual(res.score, 1.5)
        self.assertEqual(res.hit, ["a", "b"])
        self.assertEqual(res.missed, [])
        self.assertEqual(res.weights, {"spark": 0.4, "deepseek": 0.6})

        # If one provider fails, gracefully degrades to the other.
        async def handler_partial(url, _body, _headers):
            if "xf-yun.com" in url:
                return _FakeResponse(503, {"error": {"message": "down"}})
            return _FakeResponse(
                200,
                {"choices": [{"message": {"content": '{"score": 2.0, "hit": ["a", "b"], "missed": [], "feedback": "ds only"}'}}]},
            )

        fake_httpx2, _ = _install_fake_httpx(handler_partial)
        with mock.patch.dict(sys.modules, {"httpx": fake_httpx2}):
            degraded = asyncio.run(
                lf.grade_open_weighted(
                    prompt_text="grade",
                    system_text="sys",
                    parse_fn=_parse_json_obj,
                    full_score=2.0,
                    key_points=["a", "b"],
                    env=env,
                    log_fn=lambda _m: None,
                )
            )
        self.assertEqual(degraded.strategy, "deepseek_fallback")
        self.assertEqual(degraded.score, 2.0)
        self.assertEqual(degraded.weights, {"deepseek": 1.0})

    def test_chat_assistant_channel_omits_json_mode(self) -> None:
        env = {"SPARK_API_KEY": "ak-spark-chat"}

        async def handler(_url, body, _headers):
            self.assertNotIn("response_format", body)
            return _FakeResponse(
                200,
                {"choices": [{"message": {"content": "你好，我是 OpenCELST 学习助手。"}}]},
            )

        fake_httpx, _ = _install_fake_httpx(handler)
        with mock.patch.dict(sys.modules, {"httpx": fake_httpx}):
            res = asyncio.run(
                lf.chat_assistant(
                    prompt_text="如何提高 Part A 流利度？",
                    env=env,
                    log_fn=lambda _m: None,
                )
            )
        self.assertEqual(res.provider, "spark:spark-x2.6-4b")
        self.assertIn("学习助手", res.raw_text)

    def test_call_openai_compat_lowercase_retry_and_thinking_fallbacks(self) -> None:
        spec = lf.ProviderSpec(
            name="spark:Spark-X2.6-4B",
            display="spark (Spark-X2.6-4B)",
            kind="openai_compat",
            api_key="ak-retry-test",
            model="Spark-X2.6-4B",
            base_url="https://maas-api.cn-huabei-1.xf-yun.com/v2",
            max_tokens=8192,
            provider_id="spark",
            lowercase_retry=True,
            disable_thinking=True,
        )
        seen_models: list[str] = []

        async def handler(_url, body, _headers):
            seen_models.append(body["model"])
            if body["model"] == "Spark-X2.6-4B":
                return _FakeResponse(400, {"error": {"code": 10404, "message": "no category route"}})
            if "enable_thinking" in body:
                return _FakeResponse(
                    200,
                    {"choices": [{"finish_reason": "length", "message": {"content": "<think>only reasoning", "reasoning_content": "abc"}}]},
                )
            return _FakeResponse(
                200,
                {"choices": [{"finish_reason": "stop", "message": {"content": '{"ok": true}'}}]},
            )

        fake_httpx, _ = _install_fake_httpx(handler)
        with mock.patch.dict(sys.modules, {"httpx": fake_httpx}):
            out = asyncio.run(
                lf.call_openai_compat(spec, prompt_text="p", system_text="s", timeout=60.0)
            )
        self.assertEqual(seen_models[0], "Spark-X2.6-4B")
        self.assertEqual(seen_models[1], "spark-x2.6-4b")
        self.assertEqual(out, '{"ok": true}')

    def test_spark_parse_error_retries_once_at_lower_temperature(self) -> None:
        env = {"SPARK_API_KEY": "ak-parse-retry"}
        temps: list[float] = []

        async def handler(_url, body, _headers):
            temps.append(body["temperature"])
            if len(temps) == 1:
                return _FakeResponse(200, {"choices": [{"message": {"content": "not json"}}]})
            return _FakeResponse(200, {"choices": [{"message": {"content": '{"ok": true}'}}]})

        fake_httpx, _ = _install_fake_httpx(handler)
        with mock.patch.dict(sys.modules, {"httpx": fake_httpx}):
            res = asyncio.run(
                lf.generate_with_failover(
                    prompt_text="make",
                    system_text="sys",
                    parse_fn=_parse_json_obj,
                    temperature=0.7,
                    env=env,
                    log_fn=lambda _m: None,
                )
            )
        self.assertEqual(temps, [0.7, 0.3])
        self.assertEqual(res.parsed, {"ok": True})

    def test_no_providers_and_secret_redaction(self) -> None:
        with self.assertRaises(lf.NoProvidersConfiguredError):
            asyncio.run(lf.generate_with_failover(prompt_text="p", system_text="s", env={}))

        secret = "ak-super-secret-value-12345"
        env = {"SPARK_API_KEY": secret}

        async def handler(_url, _body, _headers):
            return _FakeResponse(401, {"error": {"message": f"invalid key {secret} Bearer {secret}"}})

        fake_httpx, _ = _install_fake_httpx(handler)
        with mock.patch.dict(sys.modules, {"httpx": fake_httpx}):
            with self.assertRaises(lf.AllProvidersFailedError) as ctx:
                asyncio.run(
                    lf.generate_with_failover(
                        prompt_text="p",
                        system_text="s",
                        env=env,
                        log_fn=lambda _m: None,
                    )
                )
        self.assertNotIn(secret, str(ctx.exception))
        self.assertIn("***", str(ctx.exception))

    def test_probe_all_providers_includes_capabilities_and_redacts_keys(self) -> None:
        secret = "ak-probe-secret-98765"
        env = {"SPARK_API_KEY": secret}

        async def get_handler(_url, _headers):
            return _FakeResponse(404, {"error": {"message": f"no models {secret}"}})

        async def post_handler(_url, _body, _headers):
            return _FakeResponse(200, {"choices": [{"message": {"content": '{"ok":true}'}}]})

        fake_httpx, _ = _install_fake_httpx(post_handler, get_handler=get_handler)
        with mock.patch.dict(sys.modules, {"httpx": fake_httpx}):
            report = asyncio.run(lf.probe_all_providers(env=env, live_ping=True))
        self.assertEqual(len(report), 1)
        item = report[0]
        self.assertEqual(item["id"], "spark")
        self.assertTrue(item["ok"])
        self.assertTrue(item["ping_ok"])
        self.assertEqual(item["capabilities"], ["generation", "grading", "assistant"])
        self.assertEqual(item["error"], "")
        self.assertNotIn(secret, json.dumps(report))

    def test_strip_thinking_tags_handles_closed_and_unclosed_blocks(self) -> None:
        self.assertEqual(lf.strip_thinking_tags("<think>a</think>{\"ok\":1}").strip(), '{"ok":1}')
        self.assertEqual(lf.strip_thinking_tags("<think>unclosed {\"ok\":2}").strip(), '{"ok":2}')

    def test_key_rotator_rotates_and_skips_cooled_keys(self) -> None:
        rot = lf.KeyRotator(cooldown_sec=60.0)
        keys = ["k1", "k2", "k3"]
        self.assertEqual(rot.ordered_keys(keys, now=0.0), ["k1", "k2", "k3"])
        rot.mark_quota_cooldown("k2", now=0.0)
        self.assertTrue(rot.is_cooling_down("k2", now=10.0))
        self.assertNotIn("k2", rot.ordered_keys(keys, now=10.0))
        self.assertIn("k2", rot.ordered_keys(keys, now=61.0))

    def test_server_app_wires_strategies(self) -> None:
        app_src = (ROOT_DIR / "server" / "app.py").read_text(encoding="utf-8")
        self.assertIn("llm_failover.describe_generation_strategy()", app_src)
        self.assertIn("llm_failover.describe_grading_strategy()", app_src)
        self.assertIn("llm_failover.describe_assistant_strategy()", app_src)
        self.assertNotIn("x-goog-api-key", app_src)


if __name__ == "__main__":
    unittest.main()
