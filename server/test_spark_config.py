#!/usr/bin/env python3
"""Pure stdlib contract tests for Spark-X2.6-4B single pipeline & secret hygiene."""
from __future__ import annotations

import ast
import os
import re
import unittest
from pathlib import Path
from unittest import mock

ROOT_DIR = Path(__file__).resolve().parent.parent


def _load_spark_symbols() -> tuple[str, str, object, object]:
    app_path = ROOT_DIR / "server" / "app.py"
    source = app_path.read_text(encoding="utf-8")
    tree = ast.parse(source, filename=str(app_path))

    wanted_consts = {"DEFAULT_SPARK_BASE_URL", "DEFAULT_SPARK_MODEL"}
    wanted_funcs = {"_spark_config", "_active_providers"}
    snippets: list[ast.stmt] = []

    for node in tree.body:
        if isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name) and target.id in wanted_consts:
                    snippets.append(node)
        elif isinstance(node, ast.FunctionDef) and node.name in wanted_funcs:
            snippets.append(node)

    ns: dict = {"os": os}
    mod = ast.Module(body=snippets, type_ignores=[])
    exec(compile(mod, filename=str(app_path), mode="exec"), ns)
    return (
        ns["DEFAULT_SPARK_BASE_URL"],
        ns["DEFAULT_SPARK_MODEL"],
        ns["_spark_config"],
        ns["_active_providers"],
    )


class SparkConfigTests(unittest.TestCase):
    def test_backend_spark_defaults_and_active_providers(self) -> None:
        base_url, model, spark_config, active_providers = _load_spark_symbols()
        self.assertEqual(base_url, "https://maas-api.cn-huabei-1.xf-yun.com/v2")
        self.assertEqual(model, "spark-x2.6-4b")

        with mock.patch.dict(os.environ, {}, clear=True):
            self.assertEqual(spark_config(), ("", base_url, model))
            self.assertEqual(active_providers(), [])

        with mock.patch.dict(os.environ, {"SPARK_API_KEY": "ak-test-key"}, clear=True):
            self.assertEqual(spark_config(), ("ak-test-key", base_url, model))
            self.assertEqual(active_providers(), ["spark (spark-x2.6-4b)"])

        # XF_* ISE/IAT keys alone do NOT register retired Spark Lite LLM provider.
        with mock.patch.dict(
            os.environ,
            {
                "XF_APP_ID": "test-app-id",
                "XF_API_KEY": "test-api-key",
                "XF_API_SECRET": "test-api-secret",
            },
            clear=True,
        ):
            self.assertEqual(active_providers(), [])

        with mock.patch.dict(
            os.environ,
            {
                "SPARK_API_KEY": "pwd-custom",
                "SPARK_BASE_URL": "https://example.com/v1",
                "SPARK_MODEL": "Spark-Lite-Custom",
            },
            clear=True,
        ):
            self.assertEqual(
                spark_config(),
                ("pwd-custom", "https://example.com/v1", "Spark-Lite-Custom"),
            )
            self.assertEqual(active_providers(), ["spark (Spark-Lite-Custom)"])

        # Legacy GEMINI_API_KEY and COARENA_API_KEY must be ignored — Spark single pipeline only.
        with mock.patch.dict(
            os.environ,
            {
                "GEMINI_API_KEY": "gem-test",
                "SPARK_API_KEY": "ak-test",
                "COARENA_API_KEY": "coa_" + "test_secret_12345",
            },
            clear=True,
        ):
            self.assertEqual(
                active_providers(),
                ["spark (spark-x2.6-4b)"],
            )

        with mock.patch.dict(
            os.environ,
            {
                "GEMINI_API_KEY": "gem-test",
                "COARENA_API_KEY": "coa_" + "test_secret_12345",
            },
            clear=True,
        ):
            self.assertEqual(active_providers(), [])

    def test_backend_defaults_to_spark_x26_4b_without_lite(self) -> None:
        for rel in (
            "server/app.py",
            "server/llm_failover.py",
            "tools/ai_paper_generator.py",
            "lib/core/xfyun/xf_spark_grader.dart",
        ):
            src = (ROOT_DIR / rel).read_text(encoding="utf-8")
            self.assertIn("spark-x2.6-4b", src.lower(), f"Expected spark-x2.6-4b default in {rel}")
            self.assertIn("maas-api.cn-huabei-1.xf-yun.com", src, f"Expected Xingchen MaaS host in {rel}")
        # Spark Lite paths and dependencies must be completely removed.
        for rel in ("server/llm_failover.py", "tools/ai_paper_generator.py"):
            src = (ROOT_DIR / rel).read_text(encoding="utf-8")
            for removed in (
                "DEFAULT_SPARK_WS_DOMAIN",
                "DEFAULT_SPARK_LITE_BASE_URL",
                "spark-api-open.xf-yun.com",
                "wss://spark-api.xf-yun.com/v1.1/chat",
                "call_spark_ws",
                "SPARK_API_PASSWORD",
            ):
                self.assertNotIn(removed, src, f"Removed Spark Lite token {removed!r} still in {rel}")

    def test_ci_workflow_embeds_no_provider_secrets_in_client_builds(self) -> None:
        wf_dir = ROOT_DIR / ".github" / "workflows"
        wf_src = "\n".join(p.read_text(encoding="utf-8") for p in sorted(wf_dir.glob("*.yml")))
        build_count = len(
            re.findall(r"flutter build (?:web|apk|windows|linux|ios|macos)\b(?!.*--config-only)", wf_src)
        )
        self.assertEqual(build_count, 7)
        for allowed in ("AI_API_BASE_URL", "AI_API_TOKEN"):
            matches = re.findall(
                rf"--dart-define={allowed}=\"\$\{{\{{\s*secrets\.{allowed}\s*\}}\}}\"",
                wf_src,
            )
            self.assertEqual(
                len(matches),
                7,
                f"Expected {allowed} in all 7 flutter build commands, got {len(matches)}",
            )
        for forbidden in (
            "XF_KEY_POOL_B64",
            "XF_APP_ID",
            "XF_APPID",
            "XF_API_KEY",
            "XF_APIKEY",
            "XF_API_SECRET",
            "XF_APISECRET",
            "SPARK_API_KEY",
            "SPARK_BASE_URL",
            "SPARK_MODEL",
            "COARENA_API_KEY",
            "COARENA_BASE_URL",
            "COARENA_MODEL",
            "COARENA_MODELS",
            "GEMINI_API_KEY",
            "GEMINI_API_KEY_2",
            "GEMINI_API_KEY_3",
            "LLM_BASE_URL",
            "LLM_API_KEY",
            "LLM_MODEL",
            "AZURE_SPEECH_KEY",
            "AZURE_SPEECH_REGION",
        ):
            self.assertNotIn(
                f"--dart-define={forbidden}=",
                wf_src,
                f"Forbidden client secret {forbidden} found in build_release.yml",
            )
        self.assertIsNone(re.search(r"ak-[A-Za-z0-9]{12,}", wf_src))
        self.assertIsNone(re.search(r"AIza[A-Za-z0-9_-]{20,}", wf_src))
        self.assertNotIn("verify_xf_direct_live.dart", wf_src)
        self.assertFalse(
            (ROOT_DIR / "tools" / "verify_xf_direct_live.dart").exists(),
            "verify_xf_direct_live.dart must be removed",
        )

        for removed_wf in ("generate_paper.yml", "smoke_generate_paper.yml"):
            self.assertFalse(
                (ROOT_DIR / ".github" / "workflows" / removed_wf).exists(),
                f"{removed_wf} must be removed",
            )

    def test_dart_sources_default_to_spark_x26_4b(self) -> None:
        grader_src = (ROOT_DIR / "lib" / "core" / "xfyun" / "xf_spark_grader.dart").read_text(
            encoding="utf-8"
        )
        self.assertIn("https://maas-api.cn-huabei-1.xf-yun.com/v2", grader_src)
        self.assertIn("'spark-x2.6-4b'", grader_src)
        self.assertIn("enable_thinking", grader_src)
        self.assertIn("Authorization", grader_src)
        self.assertIn("Bearer", grader_src)

    def test_backend_parse_grade_payload_strips_think_and_clamps(self) -> None:
        app_path = ROOT_DIR / "server" / "app.py"
        source = app_path.read_text(encoding="utf-8")
        tree = ast.parse(source, filename=str(app_path))
        fn_node = next(
            n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "_parse_grade_payload"
        )
        import sys
        sys.path.insert(0, str(ROOT_DIR / "tools"))
        import ai_paper_generator as apg  # noqa: E402
        ns: dict = {"apg": apg}
        exec(compile(ast.Module(body=[fn_node], type_ignores=[]), str(app_path), "exec"), ns)
        parse_fn = ns["_parse_grade_payload"]

        parsed = parse_fn(
            '<think>{"score": 0}</think>\n```json\n{"score": 18.7, "hit": ["k1"], "missed": ["k2"], "feedback": "不错"}\n```',
            24.0,
            ["k1", "k2"],
        )
        self.assertEqual(parsed["score"], 18.5)
        self.assertEqual(parsed["hit"], ["k1"])
        self.assertEqual(parsed["missed"], ["k2"])
        self.assertEqual(parsed["feedback"], "不错")

        over = parse_fn('{"score": 99, "hit": ["a"], "missed": []}', 2.0, ["a"])
        self.assertEqual(over["score"], 2.0)

        under = parse_fn('{"score": -3}', 2.0, ["a"])
        self.assertEqual(under["score"], 0.0)
        self.assertEqual(under["missed"], ["a"])

    def test_evaluator_prioritizes_backend_proxy_and_no_plaintext_secrets(self) -> None:
        self.assertFalse(
            (ROOT_DIR / "lib" / "core" / "ai" / "gemini_client.dart").exists(),
            "gemini_client.dart must be removed",
        )
        self.assertTrue(
            (ROOT_DIR / "lib" / "core" / "ai" / "ai_provider_channel.dart").exists(),
            "ai_provider_channel.dart must exist for future multi-AI extensibility",
        )

        eval_src = (ROOT_DIR / "lib" / "core" / "xfyun" / "celst_evaluator.dart").read_text(
            encoding="utf-8"
        )
        pa_start = eval_src.index("Future<PartAResult> evaluatePartA(")
        pa_end = eval_src.index("Future<SparkGradeResult> gradeOpenTranscript(", pa_start)
        pa_body = eval_src[pa_start:pa_end]
        self.assertLess(
            pa_body.index("_evaluatePartAViaBackend("),
            pa_body.index("_evaluatePartADirect("),
        )
        open_start = eval_src.index("Future<OpenQuestionResult> evaluateOpenQuestion(")
        open_end = eval_src.index("PartAResult _failedPartA(", open_start)
        open_body = eval_src[open_start:open_end]
        self.assertLess(
            open_body.index("_transcribeViaBackend("),
            open_body.index("_transcribeDirect("),
        )
        fn_start = eval_src.index("Future<SparkGradeResult> gradeOpenTranscript(")
        fn_end = eval_src.index("String _sanitizeGradeError(", fn_start)
        fn_body = eval_src[fn_start:fn_end]
        proxy_idx = fn_body.index("/api/grade-open")
        spark_idx = fn_body.index("sparkGrader.gradeOpenAnswer(")
        openai_idx = fn_body.index("llmClient.gradeOpenAnswer(")
        extra_idx = fn_body.index("extraRegistry.allFor(AiCapability.openGrading)")
        self.assertLess(proxy_idx, spark_idx)
        self.assertLess(spark_idx, openai_idx)
        self.assertLess(openai_idx, extra_idx)
        self.assertNotIn("Gemini", eval_src)
        self.assertNotIn("gemini", eval_src)

        app_src = (ROOT_DIR / "server" / "app.py").read_text(encoding="utf-8")
        grade_start = app_src.index("async def grade_open(")
        grade_end = app_src.index("async def generate_paper(", grade_start)
        grade_body = app_src[grade_start:grade_end]
        gen_body = app_src[grade_end:]
        self.assertIn("llm_failover.grade_open_weighted(", grade_body)
        self.assertIn('"generation_strategy"', app_src)
        self.assertIn('"assistant_strategy"', app_src)
        self.assertIn('@app.post("/api/xf/ise")', app_src)
        self.assertIn('@app.post("/api/xf/iat")', app_src)
        self.assertIn("XF_LIMITER", app_src)
        self.assertIn("GRADE_OPEN_LIMITER", app_src)
        self.assertNotIn("/api/xf/sign", app_src)
        self.assertNotIn("prefer_spark=True", grade_body)
        self.assertNotIn("prefer_spark=True", gen_body)

        paper_svc_src = (ROOT_DIR / "lib" / "core" / "ai" / "ai_paper_service.dart").read_text(
            encoding="utf-8"
        )
        ps_start = paper_svc_src.index("Future<CelstPaper> generatePaper(")
        ps_end = paper_svc_src.index("String _sanitizeError(", ps_start)
        ps_body = paper_svc_src[ps_start:ps_end]
        ps_backend_idx = ps_body.index("_generateViaBackend(")
        ps_spark_idx = ps_body.index("spark.generateJsonText(")
        ps_openai_idx = ps_body.index("client.generateJsonText(")
        ps_extra_idx = ps_body.index("extraProvider.generateJsonText(")
        self.assertLess(ps_backend_idx, ps_spark_idx)
        self.assertLess(ps_spark_idx, ps_openai_idx)
        self.assertLess(ps_openai_idx, ps_extra_idx)
        self.assertNotIn("Gemini", paper_svc_src)
        self.assertNotIn("gemini", paper_svc_src)
        spark_call_slice = ps_body[ps_spark_idx : ps_spark_idx + 260]
        self.assertIn("maxTokens: 8192", spark_call_slice)

        secret_re = re.compile(r"ak-[A-Za-z0-9]{10,}|AIza[A-Za-z0-9_-]{20,}|coa_[A-Za-z0-9_-]{10,}")
        for rel in ("lib", "server", "tools", ".github", "test", "README.md"):
            target = ROOT_DIR / rel
            files = [target] if target.is_file() else list(target.rglob("*"))
            for f in files:
                if not f.is_file() or "__pycache__" in f.parts or f.suffix in (".png", ".jpg", ".ico", ".mp3", ".otf", ".zip"):
                    continue
                content = f.read_text(encoding="utf-8", errors="ignore")
                self.assertIsNone(secret_re.search(content), f"Plaintext secret found in {f}")


if __name__ == "__main__":
    unittest.main()
