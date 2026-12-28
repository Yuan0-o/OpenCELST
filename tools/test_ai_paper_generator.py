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

    def test_cli_prioritizes_spark_x26_with_ws_lite_fallback(self):
        env = {
            "XF_APP_ID": "cliApp",
            "XF_API_KEY": "cliKey",
            "XF_API_SECRET": "cliSec",
            "SPARK_API_KEY": "ak-vps-maas",
            "SPARK_BASE_URL": "https://maas-api.cn-huabei-1.xf-yun.com/v2",
            "SPARK_MODEL": "spark-x2.6-4b",
        }
        providers = apg.resolve_cli_providers(env)
        self.assertEqual(len(providers), 2)
        self.assertEqual(providers[0]["kind"], "spark")
        self.assertEqual(providers[0]["name"], "spark#1:spark-x2.6-4b")
        self.assertEqual(providers[0]["base_url"], "https://maas-api.cn-huabei-1.xf-yun.com/v2")
        self.assertEqual(providers[1]["kind"], "spark_ws")
        self.assertEqual(providers[1]["name"], "spark#2:lite")
        self.assertEqual(providers[1]["app_id"], "cliApp")

        ws_only = apg.resolve_cli_providers({
            "XF_APP_ID": "cliApp",
            "XF_API_KEY": "cliKey",
            "XF_API_SECRET": "cliSec",
        })
        self.assertEqual(len(ws_only), 1)
        self.assertEqual(ws_only[0]["kind"], "spark_ws")
        self.assertEqual(ws_only[0]["name"], "spark:lite")

    def test_cli_supports_no_underscore_xf_appid_alias(self):
        env = {
            "XF_APPID": "87067154",
            "XF_API_KEY": "cliAliasKey",
            "XF_API_SECRET": "cliAliasSec",
        }
        providers = apg.resolve_cli_providers(env)
        self.assertEqual(len(providers), 1)
        self.assertEqual(providers[0]["kind"], "spark_ws")
        self.assertEqual(providers[0]["name"], "spark:lite")
        self.assertEqual(providers[0]["app_id"], "87067154")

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

    def test_call_spark_ws_sync_retries_swapped_key_secret_on_http_401(self):
        import base64
        import sys
        import types
        from urllib.parse import parse_qs, urlparse

        seen_keys = []

        class _InvalidStatus(Exception):
            def __init__(self, msg, status_code, body):
                super().__init__(msg)
                self.response = types.SimpleNamespace(status_code=status_code, body=body)

        class _OkWS:
            def __init__(self):
                self._frames = [
                    json.dumps({
                        "header": {"code": 0, "status": 2},
                        "payload": {"choices": {"status": 2, "text": [{"content": '{"ok": true}'}]}},
                    })
                ]

            async def __aenter__(self):
                return self

            async def __aexit__(self, *_):
                return False

            async def send(self, _msg):
                return None

            def __aiter__(self):
                return self

            async def __anext__(self):
                if not self._frames:
                    raise StopAsyncIteration
                return self._frames.pop(0)

        def _extract_ak(url):
            auth_b64 = parse_qs(urlparse(url).query)["authorization"][0]
            decoded = base64.b64decode(auth_b64).decode("utf-8")
            marker = 'api_key="'
            s = decoded.index(marker) + len(marker)
            return decoded[s:decoded.index('"', s)]

        def fake_connect(url, **_kwargs):
            ak = _extract_ak(url)
            seen_keys.append(ak)
            if ak == "firstWrongKey":
                raise _InvalidStatus(
                    "server rejected WebSocket connection: HTTP 401",
                    401,
                    b'{"message":"fail to retrieve credential"}',
                )
            return _OkWS()

        with mock.patch.dict(sys.modules, {"websockets": types.SimpleNamespace(connect=fake_connect)}):
            out = apg.call_spark_ws_sync(
                "wss://spark-api.xf-yun.com/v1.1/chat",
                "app1",
                "firstWrongKey",
                "secondRightKey",
                "lite",
                "校园环保",
                "t-swap",
                timeout=10,
            )

        self.assertEqual(out, '{"ok": true}')
        self.assertEqual(seen_keys, ["firstWrongKey", "secondRightKey"])


if __name__ == "__main__":
    unittest.main()
