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

    def test_normalize_standard_part_b_manifest_enforces_2x_5s_and_strips_lead_in(self):
        m = manifest()
        m["partB"]["threeQuestions"] = [
            {"promptZh": f"p{i}", "computerReplyTranscript": f"r{i}"} for i in range(1, 4)
        ]
        m["partB"]["fiveAnswers"] = [{"questionEn": f"q{i}"} for i in range(1, 6)]
        m["flow"] = {"partAPrepSec": 60, "partBAnsPlayCount": 1, "partBReplyGapMs": 2700}
        m["partB"]["fiveAnswers"][0]["questionEn"] = (
            "Please get ready to answer the first question. When did Tom arrive?"
        )
        m["partB"]["fiveAnswers"][1]["questionEn"] = (
            "Now please get ready to answer the second question: Where did Mary go?"
        )
        m["partB"]["fiveAnswers"][1]["includesLeadIn"] = True
        m["partB"]["fiveAnswers"][1]["questionPlayCount"] = 1
        m["partB"]["threeQuestions"][0]["replyPlayCount"] = 1
        m["partB"]["threeQuestions"][0]["replyGapMs"] = 2700

        apg.normalize_standard_part_b_manifest(m, include_part_b=True)

        self.assertEqual(m["flow"], apg.CANONICAL_FLOW)
        self.assertEqual(m["partB"]["dialoguePlayCount"], 1)
        for i, q in enumerate(m["partB"]["threeQuestions"], 1):
            self.assertEqual(q["computerReplyAudio"], f"media/partB/reply{i}.mp3")
            self.assertEqual(q["prepareSec"], 20)
            self.assertEqual(q["recordSec"], 10)
            self.assertEqual(q["replyPlayCount"], 2)
            self.assertEqual(q["replyGapMs"], 2000)
        for i, q in enumerate(m["partB"]["fiveAnswers"], 1):
            self.assertEqual(q["questionAudio"], f"media/partB/question{i}.mp3")
            self.assertEqual(q["prepareSec"], 10)
            self.assertEqual(q["recordSec"], 10)
            self.assertEqual(q["questionPlayCount"], 2)
            self.assertEqual(q["questionGapMs"], 2000)
            self.assertIs(q["includesLeadIn"], False)
        self.assertEqual(m["partB"]["fiveAnswers"][0]["questionEn"], "When did Tom arrive?")
        self.assertEqual(m["partB"]["fiveAnswers"][1]["questionEn"], "Where did Mary go?")


class CliFailoverTest(unittest.TestCase):
    def test_spark_primary_ignores_legacy_gemini_and_coarena(self):
        env = {
            "GEMINI_API_KEY": "gem-ignored-secret",
            "COARENA_API_KEY": "legacy-coa-ignored",
            "SPARK_API_KEY": "Bearer ak-cli-spark-primary",
        }
        providers = apg.resolve_cli_providers(env)
        self.assertEqual([p["name"] for p in providers], ["spark:spark-x2.6-4b"])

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
        self.assertEqual(body_obj["max_tokens"], 8192)
        self.assertIs(body_obj["stream"], False)
        self.assertIs(body_obj["enable_thinking"], False)

    def test_cli_prioritizes_spark_x26_without_retired_ws_lite(self):
        env = {
            "XF_APP_ID": "cliApp",
            "XF_API_KEY": "cliKey",
            "XF_API_SECRET": "cliSec",
            "SPARK_API_KEY": "ak-vps-maas",
            "SPARK_BASE_URL": "https://maas-api.cn-huabei-1.xf-yun.com/v2",
            "SPARK_MODEL": "spark-x2.6-4b",
        }
        providers = apg.resolve_cli_providers(env)
        self.assertEqual(len(providers), 1)
        self.assertEqual(providers[0]["kind"], "spark")
        self.assertEqual(providers[0]["name"], "spark:spark-x2.6-4b")
        self.assertEqual(providers[0]["base_url"], "https://maas-api.cn-huabei-1.xf-yun.com/v2")

        ws_only = apg.resolve_cli_providers({
            "XF_APP_ID": "cliApp",
            "XF_API_KEY": "cliKey",
            "XF_API_SECRET": "cliSec",
        })
        self.assertEqual(ws_only, [])

    def test_cli_ignores_xf_appid_alias_for_retired_ws_lite(self):
        env = {
            "XF_APPID": "87067154",
            "XF_API_KEY": "cliAliasKey",
            "XF_API_SECRET": "cliAliasSec",
        }
        providers = apg.resolve_cli_providers(env)
        self.assertEqual(providers, [])

    def test_spark_429_falls_back_to_extensible_openai_provider(self):
        env = {
            "SPARK_API_KEY": "ak-spark-3k",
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
            if "xf-yun.com" in req.full_url:
                order.append("spark")
                raise urllib.error.HTTPError(
                    req.full_url,
                    429,
                    "Too Many Requests",
                    hdrs=None,
                    fp=io.BytesIO(b'{"error":{"message":"quota"}}'),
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

        self.assertEqual(order, ["spark", "openai"])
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
        spark_secret = "ak-leak-check"
        extra_secret = "sk-leak-check-12345"
        env = {
            "SPARK_API_KEY": spark_secret,
            "LLM_BASE_URL": "https://api.example.com/v1",
            "LLM_API_KEY": extra_secret,
        }

        def fake_urlopen(req, timeout=None):
            raise urllib.error.HTTPError(
                req.full_url,
                401,
                "Unauthorized",
                hdrs=None,
                fp=io.BytesIO(f"bad {extra_secret} Bearer {spark_secret}".encode("utf-8")),
            )

        with mock.patch.object(apg.urllib.request, "urlopen", side_effect=fake_urlopen):
            with self.assertRaises(RuntimeError) as ctx:
                apg.generate_with_failover("topic", "id", env=env)

        msg = str(ctx.exception)
        self.assertNotIn(extra_secret, msg)
        self.assertNotIn(spark_secret, msg)
        self.assertIn("***", msg)

    def test_extra_providers_and_custom_generation_order(self):
        env = {
            "SPARK_API_KEY": "ak-spark-403",
            "LLM_EXTRA_PROVIDERS": "openrouter",
            "OPENROUTER_BASE_URL": "https://openrouter.ai/api/v1",
            "OPENROUTER_API_KEY": "sk-or-test-12345",
            "OPENROUTER_MODEL": "openai/gpt-5-mini",
            "LLM_GENERATION_ORDER": "openrouter,spark",
        }
        providers = apg.resolve_cli_providers(env)
        self.assertEqual(
            [p["name"] for p in providers],
            ["openrouter:openai/gpt-5-mini", "spark:spark-x2.6-4b"],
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
            if req.full_url == "https://openrouter.ai/api/v1/chat/completions":
                return _Resp({"choices": [{"message": {"content": '{"manifest":{"id":"t-or"},"dialogueLines":[{"speaker":"F","text":"Hi"}]}'}}]})
            raise AssertionError(f"Unexpected URL: {req.full_url}")

        with mock.patch.object(apg.urllib.request, "urlopen", side_effect=fake_urlopen):
            parsed, provider = apg.generate_with_failover("校园环保", "t-or", env=env)

        self.assertEqual(provider, "openrouter:openai/gpt-5-mini")
        self.assertEqual(parsed["manifest"]["id"], "t-or")

    def test_spark_lite_ws_sync_removed(self):
        self.assertFalse(hasattr(apg, "call_spark_ws_sync"))
        self.assertFalse(hasattr(apg, "DEFAULT_SPARK_WS_URL"))
        self.assertFalse(hasattr(apg, "DEFAULT_SPARK_LITE_BASE_URL"))
        env = {
            "XF_APP_ID": "a",
            "XF_API_KEY": "k",
            "XF_API_SECRET": "s",
            "SPARK_API_PASSWORD": "legacy-password",
        }
        self.assertEqual(apg.resolve_cli_providers(env), [])


if __name__ == "__main__":
    unittest.main()
