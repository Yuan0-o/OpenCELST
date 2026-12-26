"""ai_paper_generator 的 extract_json / check 边界测试。"""
import json
import sys
import unittest
from pathlib import Path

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
        for raw in ('{"a":1}', '```json\n{"a":1}\n```', '```\n{"a":1}\n```', '好的：{"a":1} 完毕'):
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


if __name__ == "__main__":
    unittest.main()
