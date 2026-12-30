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
            self.assertEqual(body["max_tokens"], 8192)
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

    def test_resolve_spark_providers_only_uses_http_spark_x26(self) -> None:
        import base64

        self.assertFalse(hasattr(lf, "call_spark_ws"))
        self.assertFalse(hasattr(lf, "is_spark_lite_spec"))

        pool_b64 = base64.b64encode(
            json.dumps([
                {"name": "Pool1", "appId": "poolApp1", "apiKey": "poolKey1", "apiSecret": "poolSec1"},
            ]).encode("utf-8")
        ).decode("ascii")

        env_vps = {
            "XF_APP_ID": "newAppTest",
            "XF_API_KEY": "newKeyTest",
            "XF_API_SECRET": "newSecTest",
            "XF_KEY_POOL_B64": pool_b64,
            "SPARK_API_KEY": "ak-vps-active-key",
            "SPARK_API_PASSWORD": "legacy-password-ignored",
            "SPARK_WS_URL": "wss://spark-api.xf-yun.com/v1.1/chat",
            "SPARK_WS_DOMAIN": "lite",
            "SPARK_MODEL": "spark-x2.6-4b",
        }
        specs_vps = lf.resolve_spark_providers(env_vps)
        self.assertEqual(len(specs_vps), 1)
        self.assertEqual(specs_vps[0].kind, "openai_compat")
        self.assertEqual(specs_vps[0].api_key, "ak-vps-active-key")
        self.assertEqual(specs_vps[0].base_url, "https://maas-api.cn-huabei-1.xf-yun.com/v2")
        self.assertEqual(specs_vps[0].model, "spark-x2.6-4b")
        self.assertEqual(specs_vps[0].max_tokens, 8192)
        self.assertIs(specs_vps[0].disable_thinking, True)
        self.assertEqual(lf.describe_generation_strategy(env_vps), "spark(spark-x2.6-4b)")

        # XF_*, SPARK_API_PASSWORD, and SPARK_WS_* alone produce no LLM specs.
        for ignored_env in (
            {"XF_APP_ID": "a", "XF_API_KEY": "k", "XF_API_SECRET": "s"},
            {"XF_APPID": "a", "XF_APIKEY": "k", "XF_APISECRET": "s", "XF_KEY_POOL_B64": pool_b64},
            {"SPARK_API_PASSWORD": "legacy-password-only"},
            {"SPARK_APP_ID": "a", "SPARK_API_SECRET": "s"},
        ):
            self.assertEqual(lf.resolve_spark_providers(ignored_env), [])

    def test_uses_builtin_spark_policy_helper(self) -> None:
        env_spark_only = {"SPARK_API_KEY": "ak-spark"}
        self.assertTrue(lf.uses_builtin_spark(env_spark_only, capability="generation"))
        self.assertTrue(lf.uses_builtin_spark(env_spark_only, capability="grading"))
        self.assertTrue(lf.uses_builtin_spark(env_spark_only, capability="assistant"))
        self.assertTrue(lf.uses_builtin_spark(env_spark_only, model_id="spark"))
        self.assertTrue(lf.uses_builtin_spark(env_spark_only, model_id="spark-x2.6-4b"))
        self.assertFalse(lf.uses_builtin_spark(env_spark_only, custom_llm_active=True))
        self.assertFalse(lf.uses_builtin_spark(env_spark_only, model_id="custom:gpt-4o-mini"))
        self.assertFalse(lf.uses_builtin_spark(env_spark_only, model_id="deepseek"))
        # Grading weights: any positive spark weight requires built-in Spark access.
        self.assertFalse(
            lf.uses_builtin_spark(
                env_spark_only,
                model_weights={"custom:gpt-4o-mini": 1.0},
                capability="grading",
            )
        )
        self.assertTrue(
            lf.uses_builtin_spark(
                env_spark_only,
                model_weights={"custom:gpt-4o-mini": 0.5, "spark": 0.5},
                capability="grading",
            )
        )
        self.assertFalse(
            lf.uses_builtin_spark(
                env_spark_only,
                model_weights={"deepseek": 1.0},
                capability="grading",
            )
        )
        # Non-spark default chain returns False.
        env_ext_only = {
            "LLM_BASE_URL": "https://api.example.com/v1",
            "LLM_API_KEY": "sk-ext",
        }
        self.assertFalse(lf.uses_builtin_spark(env_ext_only, capability="generation"))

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

    def test_resolve_model_specs_and_list_available_models(self) -> None:
        env = {
            "SPARK_API_KEY": "ak-x2-test-key",
            "LLM_EXTRA_PROVIDERS": "deepseek",
            "DEEPSEEK_BASE_URL": "https://api.deepseek.com/v1",
            "DEEPSEEK_API_KEY": "sk-ds-test",
            "DEEPSEEK_MODEL": "deepseek-chat",
        }
        spark_specs = lf.resolve_model_specs("spark", env)
        ds_specs = lf.resolve_model_specs("deepseek", env)

        self.assertEqual(len(spark_specs), 1)
        self.assertEqual(spark_specs[0].provider_id, "spark")
        self.assertEqual(spark_specs[0].kind, "openai_compat")
        self.assertEqual(lf.resolve_model_specs("spark_lite", env), [])
        self.assertEqual(len(ds_specs), 1)
        self.assertEqual(ds_specs[0].provider_id, "deepseek")

        self.assertEqual(lf.normalize_model_id("spark-x2.6-4b"), "spark")
        self.assertEqual(lf.normalize_model_id("spark"), "spark")

        catalog = lf.list_available_models(env)
        ids = [item["id"] for item in catalog]
        self.assertEqual(ids, ["spark", "deepseek"])
        self.assertEqual(catalog[0]["status"], "ready")
        self.assertEqual(catalog[0]["badge"], "")
        self.assertEqual(catalog[1]["badge"], "扩展")

    def test_generate_with_failover_explicit_model_id(self) -> None:
        env_spark = {"SPARK_API_KEY": "ak-x2-key"}
        seen_urls: list[str] = []

        async def handler(url, body, headers):
            seen_urls.append(url)
            self.assertEqual(headers["Authorization"], "Bearer ak-x2-key")
            self.assertEqual(body["model"], "spark-x2.6-4b")
            return _FakeResponse(
                200,
                {"choices": [{"message": {"content": '{"ok": true, "model": "spark-x2.6-4b"}'}}]},
            )

        fake_httpx, _ = _install_fake_httpx(handler)
        lf.reset_provider_caches()
        with mock.patch.dict(sys.modules, {"httpx": fake_httpx}):
            res = asyncio.run(
                lf.generate_with_failover(
                    prompt_text="make paper",
                    system_text="sys",
                    parse_fn=_parse_json_obj,
                    env=env_spark,
                    model_id="spark",
                    log_fn=lambda _m: None,
                )
            )
        self.assertEqual(res.provider, "spark:spark-x2.6-4b")
        self.assertEqual(seen_urls, ["https://maas-api.cn-huabei-1.xf-yun.com/v2/chat/completions"])

        # Raises NoProvidersConfiguredError when explicitly selected model is not configured
        with self.assertRaises(lf.NoProvidersConfiguredError):
            asyncio.run(
                lf.generate_with_failover(
                    prompt_text="make paper",
                    system_text="sys",
                    parse_fn=_parse_json_obj,
                    env=env_spark,
                    model_id="deepseek",
                    log_fn=lambda _m: None,
                )
            )

    def test_grade_open_weighted_with_explicit_model_weights_and_fallback(self) -> None:
        env_both = {
            "SPARK_API_KEY": "ak-x2-key",
            "LLM_EXTRA_PROVIDERS": "deepseek",
            "DEEPSEEK_BASE_URL": "https://api.deepseek.com/v1",
            "DEEPSEEK_API_KEY": "sk-ds-key",
            "DEEPSEEK_MODEL": "deepseek-chat",
        }

        def parse_grade(raw: str) -> dict:
            return json.loads(raw)

        async def handler_both_ok(url, _body, _headers):
            if "api.deepseek.com" in url:
                return _FakeResponse(
                    200,
                    {"choices": [{"message": {"content": json.dumps({"score": 10.0, "hit": ["k2"], "missed": [], "feedback": "ds"})}}]},
                )
            return _FakeResponse(
                200,
                {"choices": [{"message": {"content": json.dumps({"score": 20.0, "hit": ["k1"], "missed": ["k2"], "feedback": "spark"})}}]},
            )

        fake_httpx, _ = _install_fake_httpx(handler_both_ok)
        lf.reset_provider_caches()
        with mock.patch.dict(sys.modules, {"httpx": fake_httpx}):
            weighted = asyncio.run(
                lf.grade_open_weighted(
                    prompt_text="grade",
                    system_text="sys",
                    parse_fn=parse_grade,
                    full_score=24.0,
                    key_points=["k1", "k2"],
                    env=env_both,
                    model_weights={"spark": 0.7, "deepseek": 0.3},
                    log_fn=lambda _m: None,
                )
            )
        # 20.0 * 0.7 + 10.0 * 0.3 = 17.0
        self.assertEqual(weighted.strategy, "weighted_ensemble")
        self.assertEqual(weighted.score, 17.0)
        self.assertEqual(weighted.weights, {"spark": 0.7, "deepseek": 0.3})
        self.assertIn("spark", weighted.components)
        self.assertIn("deepseek", weighted.components)
        self.assertEqual(weighted.components["spark"]["score"], 20.0)
        self.assertEqual(weighted.components["deepseek"]["score"], 10.0)
        self.assertEqual(weighted.hit, ["k1", "k2"])
        self.assertEqual(weighted.missed, [])

        # Graceful fallback when deepseek fails
        async def handler_ds_fail(url, _body, _headers):
            if "api.deepseek.com" in url:
                return _FakeResponse(503, {"error": {"message": "deepseek unavailable"}})
            return _FakeResponse(
                200,
                {"choices": [{"message": {"content": json.dumps({"score": 18.5, "hit": ["k1"], "missed": ["k2"], "feedback": "spark ok"})}}]},
            )

        fake_httpx_fb, _ = _install_fake_httpx(handler_ds_fail)
        lf.reset_provider_caches()
        with mock.patch.dict(sys.modules, {"httpx": fake_httpx_fb}):
            fb = asyncio.run(
                lf.grade_open_weighted(
                    prompt_text="grade",
                    system_text="sys",
                    parse_fn=parse_grade,
                    full_score=24.0,
                    key_points=["k1", "k2"],
                    env=env_both,
                    model_weights={"spark": 0.7, "deepseek": 0.3},
                    log_fn=lambda _m: None,
                )
            )
        self.assertEqual(fb.strategy, "spark_fallback")
        self.assertEqual(fb.score, 18.5)
        self.assertEqual(fb.weights, {"spark": 1.0})
        self.assertTrue(any("deepseek" in e for e in fb.errors))

    def test_custom_model_id_case_preservation_and_protocols(self) -> None:
        self.assertEqual(
            lf.normalize_model_id("custom:Claude-3.5-Sonnet"),
            "custom:Claude-3.5-Sonnet",
        )

        # Anthropic & Gemini mocked generation
        async def anth_handler(url, body, headers):
            self.assertIn("/v1/messages", url)
            self.assertEqual(headers["x-api-key"], "sk-anth")
            self.assertEqual(body["model"], "Claude-3.5-Sonnet")
            return _FakeResponse(
                200,
                {"content": [{"type": "text", "text": '{"ok": true, "via": "anthropic"}'}]},
            )

        fake_anth, _ = _install_fake_httpx(anth_handler)
        anth_spec = lf.ProviderSpec(
            name="custom:Claude-3.5-Sonnet",
            display="custom (Claude-3.5-Sonnet)",
            kind="anthropic",
            api_key="sk-anth",
            model="Claude-3.5-Sonnet",
            base_url="https://api.anthropic.com/v1",
            provider_id="custom:Claude-3.5-Sonnet",
        )
        with mock.patch.dict(sys.modules, {"httpx": fake_anth}):
            res_anth = asyncio.run(
                lf.generate_with_failover(
                    prompt_text="make paper",
                    system_text="sys",
                    parse_fn=_parse_json_obj,
                    custom_spec=anth_spec,
                    log_fn=lambda _m: None,
                )
            )
        self.assertEqual(res_anth.parsed["via"], "anthropic")

        async def gem_handler(url, body, _headers):
            self.assertIn(":generateContent?key=sk-gem", url)
            self.assertIn("gemini-2.0-flash", url)
            return _FakeResponse(
                200,
                {"candidates": [{"content": {"parts": [{"text": '{"ok": true, "via": "gemini"}'}]}}]},
            )

        fake_gem, _ = _install_fake_httpx(gem_handler)
        gem_spec = lf.ProviderSpec(
            name="custom:gemini-2.0-flash",
            display="custom (gemini-2.0-flash)",
            kind="gemini",
            api_key="sk-gem",
            model="gemini-2.0-flash",
            base_url="https://generativelanguage.googleapis.com/v1beta",
            provider_id="custom:gemini-2.0-flash",
        )
        with mock.patch.dict(sys.modules, {"httpx": fake_gem}):
            res_gem = asyncio.run(
                lf.generate_with_failover(
                    prompt_text="make paper",
                    system_text="sys",
                    parse_fn=_parse_json_obj,
                    custom_spec=gem_spec,
                    log_fn=lambda _m: None,
                )
            )
        self.assertEqual(res_gem.parsed["via"], "gemini")

        # Weighted grading mixing built-in spark + custom OpenAI model
        env_spark = {"SPARK_API_KEY": "ak-x2-key"}

        async def mix_handler(url, body, _headers):
            if "api.custom.example" in url:
                self.assertEqual(body["model"], "gpt-4o")
                return _FakeResponse(
                    200,
                    {"choices": [{"message": {"content": json.dumps({"score": 16.0, "hit": ["k2"], "missed": [], "feedback": "custom"})}}]},
                )
            return _FakeResponse(
                200,
                {"choices": [{"message": {"content": json.dumps({"score": 20.0, "hit": ["k1"], "missed": ["k2"], "feedback": "spark"})}}]},
            )

        fake_mix, _ = _install_fake_httpx(mix_handler)
        custom_spec = lf.ProviderSpec(
            name="custom:gpt-4o",
            display="custom (gpt-4o)",
            kind="openai_compat",
            api_key="sk-custom",
            model="gpt-4o",
            base_url="https://api.custom.example/v1",
            provider_id="custom:gpt-4o",
        )
        with mock.patch.dict(sys.modules, {"httpx": fake_mix}), mock.patch.object(
            lf, "build_custom_provider_spec", new=mock.AsyncMock(return_value=custom_spec)
        ):
            mixed = asyncio.run(
                lf.grade_open_weighted(
                    prompt_text="grade",
                    system_text="sys",
                    parse_fn=lambda raw: json.loads(raw),
                    full_score=24.0,
                    key_points=["k1", "k2"],
                    env=env_spark,
                    model_weights={"spark": 0.5, "custom:gpt-4o": 0.5},
                    custom_llm={"protocol": "openai", "base_url": "https://api.custom.example/v1", "api_key": "sk-custom"},
                    log_fn=lambda _m: None,
                )
            )
        self.assertEqual(mixed.strategy, "weighted_ensemble")
        self.assertEqual(mixed.score, 18.0)
        self.assertIn("spark", mixed.components)
        self.assertIn("custom:gpt-4o", mixed.components)


if __name__ == "__main__":
    unittest.main()
