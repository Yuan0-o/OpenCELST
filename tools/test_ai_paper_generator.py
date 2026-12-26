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
        ):
            with self.subTest(raw=raw):
                self.assertEqual(apg.extract_json(raw), {"a": 1})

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
    def test_gemini_429_falls_back_to_spark_x26_4b(self):
        env = {
            "GEMINI_API_KEY": "gem-cli-secret",
            "SPARK_API_KEY": "Bearer ak-cli-spark-secret",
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
                raise urllib.error.HTTPError(
                    req.full_url,
                    429,
                    "Too Many Requests",
                    hdrs=None,
                    fp=io.BytesIO(b'{"error":{"status":"RESOURCE_EXHAUSTED","message":"quota"}}'),
                )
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

        self.assertEqual(provider, "spark:Spark-X2.6-4B")
        self.assertEqual(parsed["manifest"]["id"], "t1")
        self.assertEqual(len(seen), 2)
        gem_url, gem_headers, _ = seen[0]
        spark_url, spark_headers, spark_body = seen[1]
        self.assertNotIn("?key=", gem_url)
        self.assertEqual(gem_headers.get("X-goog-api-key"), "gem-cli-secret")
        self.assertEqual(spark_url, "https://maas-api.cn-huabei-1.xf-yun.com/v2/chat/completions")
        self.assertEqual(spark_headers.get("Authorization"), "Bearer ak-cli-spark-secret")
        body_obj = json.loads(spark_body.decode("utf-8"))
        self.assertEqual(body_obj["model"], "Spark-X2.6-4B")
        self.assertIs(body_obj["stream"], False)

    def test_three_gemini_keys_rotate_then_fall_back_to_spark(self):
        env = {
            "GEMINI_API_KEY": "gk-1",
            "GEMINI_API_KEY_2": "gk-2",
            "GEMINI_API_KEY_3": "gk-3",
            "SPARK_API_KEY": "ak-spark-3k",
        }
        gem_keys_seen = []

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
            if "generativelanguage.googleapis.com" in req.full_url:
                gem_keys_seen.append(headers.get("X-goog-api-key"))
                raise urllib.error.HTTPError(
                    req.full_url,
                    429,
                    "Too Many Requests",
                    hdrs=None,
                    fp=io.BytesIO(b'{"error":{"status":"RESOURCE_EXHAUSTED","message":"quota"}}'),
                )
            return _Resp({
                "choices": [{
                    "message": {
                        "content": '{"manifest":{"id":"t3"},"dialogueLines":[{"speaker":"F","text":"Hi"}]}'
                    }
                }]
            })

        with mock.patch.object(apg.urllib.request, "urlopen", side_effect=fake_urlopen):
            parsed, provider = apg.generate_with_failover("校园环保", "t3", env=env)

        self.assertEqual(gem_keys_seen, ["gk-1", "gk-2", "gk-3"])
        self.assertEqual(provider, "spark:Spark-X2.6-4B")
        self.assertEqual(parsed["manifest"]["id"], "t3")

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


if __name__ == "__main__":
    unittest.main()
