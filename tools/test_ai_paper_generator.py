"""ai_paper_generator 的 extract_json / check 边界测试。"""
import io
import json
import sys
import unittest
import urllib.error
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import ai_paper_generator as apg  # noqa: E402


def words(n):
    return " ".join(["word"] * n)


def manifest(a=100, c=198):
    return {
        "partA": {"text": words(a)},
        "partB": {"threeQuestions": [{"promptZh": "p", "computerReplyTranscript": "r"}] * 3,
                  "fiveAnswers": [{"questionEn": "q"}] * 5},
        "partC": {"keywords": list("abcde"), "storyTranscript": words(c)},
    }


class ExtractJsonTest(unittest.TestCase):
    def test_accepts_wrappers(self):
        for raw in (
            '{"a":1}',
            '```json\n{"a":1}\n```',
            '```\n{"a":1}\n```',
            '好的：{"a":1} 完毕',
            '<think>draft {"a": 999}</think>\n```json\n{"a":1}\n```',
            '<think>unclosed draft {"a":1}',
        ):
            with self.subTest(raw=raw):
                self.assertEqual(apg.extract_json(raw), {"a": 1})
        self.assertEqual(apg.strip_thinking_tags("<think>truncated tail").strip(), "")

    def test_repairs_unescaped_quotes_and_newlines(self):
        # Raw newline inside JSON string value (strict=False)
        raw_nl = '{"text": "line1\nline2", "ok": true}'
        self.assertEqual(apg.extract_json(raw_nl), {"text": "line1\nline2", "ok": True})

        # Unescaped inner quotes inside dialogue/story strings
        q1 = '{"text": "Tom said "hello" to Mary", "ok": true}'
        self.assertEqual(apg.extract_json(q1), {"text": 'Tom said "hello" to Mary', "ok": True})

        q2 = '{"text": "She shouted "Wait!", then ran."}'
        self.assertEqual(apg.extract_json(q2), {"text": 'She shouted "Wait!", then ran.'})

    def test_rejects_garbage(self):
        for raw in ("", "   ", "no json", "}{", "{", '{"a":1,}', '{"a":1} {"b":2}'):
            with self.subTest(raw=raw), self.assertRaises(ValueError):
                apg.extract_json(raw)


class CheckTest(unittest.TestCase):
    def test_word_count_boundaries(self):
        for a, ok in ((93, False), (94, True), (115, True), (116, False)):
            with self.subTest(part_a=a):
                self.assertEqual(apg.check(manifest(a=a), ["x"]) == [], ok)
        for c, ok in ((159, False), (160, True), (240, True), (241, False)):
            with self.subTest(part_c=c):
                self.assertEqual(apg.check(manifest(c=c), ["x"]) == [], ok)

    def test_empty_everything(self):
        self.assertGreaterEqual(len(apg.check({}, [])), 5)

    def test_keywords_exactly_five(self):
        for n in (0, 4, 6):
            m = manifest()
            m["partC"]["keywords"] = ["k"] * n
            self.assertTrue(apg.check(m, ["x"]))


class CliFailoverTest(unittest.TestCase):
    def test_spark_primary_succeeds_without_calling_gemini(self):
        env = {
            "GEMINI_API_KEY": "gem-unused-secret",
            "SPARK_API_KEY": "Bearer ak-cli-spark-primary",
        }
        seen = []

        class _Resp:
            def __init__(self, payload):
                self._data = json.dumps(payload).encode("utf-8")

            def read(self):
                return self._data

            def __enter__(self):
                return self

            def __exit__(self, *_):
                return False

        def fake_urlopen(req, timeout=None):
            seen.append((req.full_url, dict(req.header_items()), req.data))
            if "generativelanguage.googleapis.com" in req.full_url:
                raise AssertionError("Gemini must not be called when Spark succeeds")
            return _Resp({
                "choices": [{
                    "message": {
                        "content": (
                            "<think>planning {broken</think>\n"
                            '```json\n{"manifest":{"id":"t1"},"dialogueLines":[{"speaker":"F","text":"Hi"}]}\n```'
                        )
                    }
                }]
            })

        with mock.patch.object(apg.urllib.request, "urlopen", side_effect=fake_urlopen):
            parsed, provider = apg.generate_with_failover("校园环保", "t1", env=env)

        self.assertEqual(provider, "spark:spark-x2.6-4b")
        self.assertEqual(parsed["manifest"]["id"], "t1")
        self.assertEqual(len(seen), 1)
        spark_url, spark_headers, spark_body = seen[0]
        self.assertEqual(spark_url, "https://maas-api.cn-huabei-1.xf-yun.com/v2/chat/completions")
        self.assertEqual(spark_headers.get("Authorization"), "Bearer ak-cli-spark-primary")
        body_obj = json.loads(spark_body.decode("utf-8"))
        self.assertEqual(body_obj["model"], "spark-x2.6-4b")
        self.assertIs(body_obj["stream"], False)
        self.assertIs(body_obj["enable_thinking"], False)

    def test_spark_429_falls_back_to_gemini_then_rotates_3_keys_then_openai(self):
        env = {
            "SPARK_API_KEY": "ak-spark-3k",
            "GEMINI_API_KEY": "gk-1",
            "GEMINI_API_KEY_2": "gk-2",
            "GEMINI_API_KEY_3": "gk-3",
            "LLM_BASE_URL": "https://api.example.com/v1",
            "LLM_API_KEY": "oa-last",
            "LLM_MODEL": "deepseek-chat",
        }
        order = []

        class _Resp:
            def __init__(self, payload):
                self._data = json.dumps(payload).encode("utf-8")

            def read(self):
                return self._data

            def __enter__(self):
                return self

            def __exit__(self, *_):
                return False

        def fake_urlopen(req, timeout=None):
            headers = dict(req.header_items())
            if "xf-yun.com" in req.full_url:
                order.append("spark")
                raise urllib.error.HTTPError(
                    req.full_url,
                    429,
                    "Too Many Requests",
                    hdrs=None,
                    fp=io.BytesIO(b'{"error":{"message":"quota"}}'),
                )
            if "generativelanguage.googleapis.com" in req.full_url:
                order.append(headers.get("X-goog-api-key"))
                raise urllib.error.HTTPError(
                    req.full_url,
                    429,
                    "Too Many Requests",
                    hdrs=None,
                    fp=io.BytesIO(b'{"error":{"status":"RESOURCE_EXHAUSTED","message":"quota"}}'),
                )
            order.append("openai")
            return _Resp({
                "choices": [{
                    "message": {
                        "content": '{"manifest":{"id":"t3"},"dialogueLines":[{"speaker":"F","text":"Hi"}]}'
                    }
                }]
            })

        with mock.patch.object(apg.urllib.request, "urlopen", side_effect=fake_urlopen):
            parsed, provider = apg.generate_with_failover("校园环保", "t3", env=env)

        self.assertEqual(order, ["spark", "gk-1", "gk-2", "gk-3", "openai"])
        self.assertEqual(provider, "openai:deepseek-chat")
        self.assertEqual(parsed["manifest"]["id"], "t3")

    def test_spark_retries_lowercase_model_on_10404_route_error(self):
        seen_models = []

        class _Resp:
            def __init__(self, payload):
                self._data = json.dumps(payload).encode("utf-8")

            def read(self):
                return self._data

            def __enter__(self):
                return self

            def __exit__(self, *_):
                return False

        def fake_urlopen(req, timeout=None):
            body = json.loads(req.data.decode("utf-8"))
            seen_models.append(body["model"])
            if body["model"] == "Spark-X2.6-4B":
                raise urllib.error.HTTPError(
                    req.full_url,
                    400,
                    "Bad Request",
                    hdrs=None,
                    fp=io.BytesIO(b'{"error":{"code":10404,"message":"no category route found"}}'),
                )
            return _Resp({
                "choices": [{
                    "message": {
                        "content": '{"manifest":{"id":"t-lc"},"dialogueLines":[{"speaker":"F","text":"Hi"}]}'
                    }
                }]
            })

        with mock.patch.object(apg.urllib.request, "urlopen", side_effect=fake_urlopen):
            out = apg.call_llm(
                "https://maas-api.cn-huabei-1.xf-yun.com/v2",
                "ak-test",
                "Spark-X2.6-4B",
                "校园环保",
                "t-lc",
                max_tokens=8192,
            )

        self.assertEqual(seen_models, ["Spark-X2.6-4B", "spark-x2.6-4b"])
        self.assertEqual(apg.extract_json(out)["manifest"]["id"], "t-lc")

    def test_all_failed_redacts_secrets(self):
        gem_secret = "gem-leak-check"
        spark_secret = "ak-leak-check"
        env = {"GEMINI_API_KEY": gem_secret, "SPARK_API_KEY": spark_secret}

        def fake_urlopen(req, timeout=None):
            raise urllib.error.HTTPError(
                req.full_url,
                401,
                "Unauthorized",
                hdrs=None,
                fp=io.BytesIO(f"bad {gem_secret} Bearer {spark_secret}".encode("utf-8")),
            )

        with mock.patch.object(apg.urllib.request, "urlopen", side_effect=fake_urlopen):
            with self.assertRaises(RuntimeError) as ctx:
                apg.generate_with_failover("topic", "id", env=env)

        msg = str(ctx.exception)
        self.assertNotIn(gem_secret, msg)
        self.assertNotIn(spark_secret, msg)
        self.assertIn("***", msg)

    def test_coarena_failover_with_discovery_and_extra_providers(self):
        coa_secret = "coa_" + "cli_secret_123456"
        env = {
            "SPARK_API_KEY": "ak-spark-403",
            "COARENA_API_KEY": coa_secret,
            "LLM_EXTRA_PROVIDERS": "openrouter",
            "OPENROUTER_BASE_URL": "https://openrouter.ai/api/v1",
            "OPENROUTER_API_KEY": "sk-or-test-12345",
            "OPENROUTER_MODEL": "openai/gpt-5-mini",
        }
        providers = apg.resolve_cli_providers(env)
        self.assertEqual(
            [p["name"] for p in providers],
            ["spark:spark-x2.6-4b", "coarena:auto", "openrouter:openai/gpt-5-mini"],
        )

        class _Resp:
            def __init__(self, payload, status=200):
                self.status = status
                self.headers = {}
                self._data = json.dumps(payload).encode("utf-8")

            def read(self):
                return self._data

            def __enter__(self):
                return self

            def __exit__(self, *_):
                return False

        def fake_urlopen(req, timeout=None):
            if "xf-yun.com" in req.full_url:
                raise urllib.error.HTTPError(
                    req.full_url, 403, "Forbidden", hdrs=None, fp=io.BytesIO(b'{"error":{"code":11200,"message":"no order"}}')
                )
            if req.full_url == "https://coarena.ai/api/v1/models":
                return _Resp({"data": [{"id": "claude-fable-5", "pricing": {"prompt": "0", "completion": "0"}}]})
            if req.full_url == "https://coarena.ai/api/v1/chat/completions":
                return _Resp({"choices": [{"message": {"content": '{"manifest":{"id":"t-coa"},"dialogueLines":[{"speaker":"F","text":"Hi"}]}'}}]})
            raise AssertionError(f"Unexpected URL: {req.full_url}")

        with mock.patch.object(apg.urllib.request, "urlopen", side_effect=fake_urlopen):
            parsed, provider = apg.generate_with_failover("校园环保", "t-coa", env=env)

        self.assertEqual(provider, "coarena:claude-fable-5")
        self.assertEqual(parsed["manifest"]["id"], "t-coa")
        self.assertNotIn(coa_secret, apg.sanitize_error(f"bad {coa_secret}"))

    def test_call_gemini_thinking_config_and_thought_parts(self):
        seen_payloads = []

        class _Resp:
            def __init__(self, payload):
                self._data = json.dumps(payload).encode("utf-8")

            def read(self):
                return self._data

            def __enter__(self):
                return self

            def __exit__(self, *_):
                return False

        def fake_urlopen(req, timeout=None):
            seen_payloads.append(json.loads(req.data.decode("utf-8")))
            return _Resp({
                "candidates": [{
                    "finishReason": "STOP",
                    "content": {
                        "parts": [
                            {"thought": True, "text": "thinking notes"},
                            {"text": '{"manifest":{"id":"g4"},"dialogueLines":[{"speaker":"F","text":"Hi"}]}'},
                        ]
                    },
                }]
            })

        with mock.patch.object(apg.urllib.request, "urlopen", side_effect=fake_urlopen):
            out = apg.call_gemini("gem-test", "gemini-4-hydrogen", "校园环保", "g4")
        self.assertEqual(seen_payloads[0]["generationConfig"]["thinkingConfig"], {"thinkingLevel": "LOW"})
        self.assertEqual(apg.extract_json(out)["manifest"]["id"], "g4")

        def fake_urlopen_400(req, timeout=None):
            seen_payloads.append(json.loads(req.data.decode("utf-8")))
            if len(seen_payloads) == 2:
                raise urllib.error.HTTPError(
                    req.full_url,
                    400,
                    "Bad Request",
                    hdrs=None,
                    fp=io.BytesIO(b'{"error":{"status":"INVALID_ARGUMENT","message":"thinkingConfig"}}'),
                )
            return _Resp({
                "candidates": [{"content": {"parts": [{"text": '{"ok":true}'}]}}]
            })

        with mock.patch.object(apg.urllib.request, "urlopen", side_effect=fake_urlopen_400):
            out2 = apg.call_gemini("gem-test", "gemini-4-hydrogen", "校园环保", "g4b")
        self.assertEqual(out2, '{"ok":true}')
        self.assertNotIn("thinkingConfig", seen_payloads[2]["generationConfig"])


if __name__ == "__main__":
    unittest.main()
