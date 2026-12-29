#!/usr/bin/env python3
"""Edge-case unit tests for server/llm_failover.py pure helpers."""
from __future__ import annotations

import asyncio
import unittest
from unittest import mock

from server import llm_failover as lf


class LlmFailoverEdgeTests(unittest.TestCase):
    def tearDown(self) -> None:
        lf.reset_provider_caches()

    def test_error_classification_and_sanitization(self) -> None:
        self.assertEqual(lf._extract_error_code('{"error":{"code":"rate_limit_exceeded"}}'), "rate_limit_exceeded")
        self.assertEqual(lf._extract_error_code('{"code":"12345"}'), "12345")
        self.assertEqual(lf._extract_error_code("not json"), "")
        self.assertEqual(lf._extract_error_code("[]"), "")

        self.assertTrue(lf.is_quota_error(429, ""))
        self.assertTrue(lf.is_quota_error(403, "RESOURCE_EXHAUSTED"))
        self.assertFalse(lf.is_quota_error(500, "internal server error"))

        self.assertTrue(lf.is_model_api_off_error(400, "", headers={"X-Model-API": "switched-off"}))
        self.assertFalse(lf.is_model_api_off_error(500, "temporary error"))

        self.assertTrue(lf.is_model_unavailable_error(404, "not found"))
        self.assertTrue(lf.is_model_unavailable_error(402, "payment required"))
        self.assertFalse(lf.is_model_unavailable_error(500, "boom"))

        clean = lf.sanitize_error_text(
            "HTTP 401 Bearer secret123 ?api_key=abc mysecret " + ("x" * 400),
            secrets=["mysecret"],
        )
        self.assertNotIn("secret123", clean)
        self.assertNotIn("api_key=abc", clean)
        self.assertNotIn("mysecret", clean)
        self.assertLessEqual(len(clean), 300)

        comp = lf._compact_provider_error(
            400,
            '{"error":{"status":"INVALID_ARGUMENT","message":"bad prompt Bearer tok"}}',
        )
        self.assertIn("HTTP 400", comp)
        self.assertIn("INVALID_ARGUMENT", comp)
        self.assertNotIn("tok", comp)

    def test_cooldown_thinking_strip_and_parsers(self) -> None:
        self.assertFalse(lf._is_model_cooling_down("spark", "spark-x2.6-4b"))
        lf._mark_model_cooldown("spark", "spark-x2.6-4b", cooldown_sec=60.0)
        self.assertTrue(lf._is_model_cooling_down("SPARK", "spark-x2.6-4b"))
        lf.reset_provider_caches()
        self.assertFalse(lf._is_model_cooling_down("spark", "spark-x2.6-4b"))

        self.assertEqual(lf.normalize_bearer_token("  Bearer sk-abc  "), "sk-abc")
        self.assertEqual(lf.strip_thinking_tags("<think>secret</think>{\"ok\":true}"), '{"ok":true}')
        self.assertEqual(lf.strip_thinking_tags("hi <think>unclosed {\"ok\":true}"), 'hi {"ok":true}')

        self.assertIsNone(lf._parse_max_tokens("0"))
        self.assertEqual(lf._parse_max_tokens("2048"), 2048)
        self.assertEqual(lf._parse_max_tokens("bad", default=512), 512)
        self.assertTrue(lf._parse_bool("yes"))
        self.assertFalse(lf._parse_bool("off", default=True))
        self.assertEqual(lf._parse_bool("maybe", default=True), True)
        self.assertEqual(lf._parse_weight("2.5"), 2.5)
        self.assertEqual(lf._parse_weight("-1", default=1.0), 1.0)
        self.assertEqual(lf._parse_weight("nan", default=1.0), 1.0)

        self.assertEqual(lf._parse_capabilities("paper_generation, open_grading"), ("generation", "grading"))
        self.assertEqual(lf._parse_capabilities(""), lf.VALID_CAPABILITIES)
        self.assertEqual(lf._parse_grading_weights("spark:2.0, openai=0.5, bad"), {"spark": 2.0, "openai": 0.5})
        self.assertEqual(lf._parse_csv_list("a, b; a\nc"), ["a", "b", "c"])
        self.assertEqual(lf._normalize_provider_id("My_Prov!@#"), "my_prov")

    def test_model_discovery_ranking_and_url_helpers(self) -> None:
        self.assertEqual(lf._models_endpoint_url("https://api.example/v1/chat/completions"), "https://api.example/v1/models")
        self.assertEqual(lf._models_endpoint_url("https://api.example/v1/models/"), "https://api.example/v1/models")
        self.assertEqual(lf._models_endpoint_url("https://api.example/v1"), "https://api.example/v1/models")

        self.assertTrue(lf._is_model_free({"id": "foo/bar:free"}))
        self.assertTrue(lf._is_model_free({"id": "foo/bar", "pricing": {"prompt": "0", "completion": "0"}}))
        self.assertFalse(lf._is_model_free({"id": "foo/bar", "pricing": {"prompt": "0.01", "completion": "0.02"}}))
        self.assertFalse(lf._is_model_free({"id": "foo/bar"}))

        ranked = lf.rank_discovered_models(
            [
                {"id": "paid/model", "pricing": {"prompt": "0.01", "completion": "0.01"}},
                {"id": "vendor/free-a:free"},
                {"id": "vendor/free-a:free"},
                "not-a-dict",
                {"id": ""},
            ]
        )
        self.assertEqual(ranked[0], "vendor/free-a:free")
        self.assertEqual(len(ranked), 2)

        self.assertEqual(lf._lower_headers({"X-Test": 1}), {"x-test": "1"})
        self.assertEqual(lf._lower_headers(None), {})
        self.assertEqual(lf._dedupe_str_list(["a", " ", "a", "b"]), ["a", "b"])

    def test_parse_error_retry_feedback_and_temperature_schedule(self) -> None:
        calls: list[tuple[str, float]] = []
        raw_responses = ['{"n": 1}', '{"n": 2}', '{"n": 3}']

        async def fake_call_openai_compat(
            _spec,
            *,
            prompt_text: str,
            system_text: str,
            messages=None,
            temperature: float,
            timeout: float,
            json_mode: bool = True,
            on_progress=None,
        ) -> str:
            calls.append((prompt_text, temperature))
            return raw_responses[len(calls) - 1]

        def strict_parse(raw: str) -> dict:
            if '"n": 1' in raw:
                raise ValueError("partB.threeQuestions 必须正好 3 题（当前 1 题）")
            if '"n": 2' in raw:
                raise ValueError("partB.threeQuestions 必须正好 3 题（当前 2 题）")
            return {"ok": True}

        spec = lf.ProviderSpec(
            name="spark:spark-x2.6-4b",
            display="spark (spark-x2.6-4b)",
            kind="openai_compat",
            api_key="sk-test-secret",
            model="spark-x2.6-4b",
            base_url="https://example.invalid/v2/chat/completions",
            provider_id="spark",
        )
        logs: list[str] = []
        with mock.patch.object(lf, "call_openai_compat", side_effect=fake_call_openai_compat):
            res, errs, quota = asyncio.run(
                lf._try_openai_compat_group(
                    specs=[spec],
                    prompt_text="BASE PROMPT",
                    system_text="SYS",
                    parse_fn=strict_parse,
                    temperature=0.7,
                    all_secrets=("sk-test-secret",),
                    logger=logs.append,
                    json_mode=True,
                )
            )

        self.assertIsNotNone(res)
        self.assertEqual(res.parsed, {"ok": True})
        self.assertEqual(errs, [])
        self.assertFalse(quota)
        self.assertEqual(len(calls), 3)
        self.assertEqual([t for _, t in calls], [0.7, 0.3, 0.2])
        self.assertEqual(calls[0][0], "BASE PROMPT")
        self.assertIn("partB.threeQuestions 必须正好 3 题（当前 1 题）", calls[1][0])
        self.assertIn("threeQuestions 必须正好 3 题", calls[1][0])
        self.assertIn("partB.threeQuestions 必须正好 3 题（当前 2 题）", calls[2][0])
        self.assertTrue(any("retrying (1/2)" in m for m in logs))
        self.assertTrue(any("retrying (2/2)" in m for m in logs))


if __name__ == "__main__":
    unittest.main(verbosity=2)
