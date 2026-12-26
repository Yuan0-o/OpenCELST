"""validate_pack 边界测试（仅标准库）。expectedFailure = 已发现、尚未修复的缺陷。"""
import copy
import json
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import validate_pack  # noqa: E402


def manifest():
    return {
        "id": "p1", "title": "t",
        "partA": {"text": "Hello world.", "modelAudio": "audio/a.mp3"},
        "partB": {
            "scenarioZh": "场景", "dialogueAudio": "audio/d.mp3",
            "threeQuestions": [{"promptZh": "问", "computerReplyTranscript": "Yes.",
                                "computerReplyAudio": f"audio/r{i}.mp3"} for i in range(3)],
            "fiveAnswers": [{"questionEn": "Why?", "questionAudio": f"audio/q{i}.mp3"} for i in range(5)],
        },
        "partC": {"storyHintZh": "梗概", "storyAudio": "audio/s.mp3", "keywords": ["a"],
                  "storyTranscript": "Story.", "keyPoints": ["k"]},
    }


class ValidatePackTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "p.celst.zip"

    def run_pack(self, m, sizes=None, extra=None, raw=None):
        sizes = sizes or {}
        with zipfile.ZipFile(self.path, "w") as z:
            z.writestr("manifest.json", raw if raw is not None else json.dumps(m))
            for name in validate_pack.referenced_audio(manifest()):
                size = sizes.get(name, 1025)
                if size is not None:
                    z.writestr(name, b"x" * size)
            for name, size in (extra or {}).items():
                z.writestr(name, b"x" * size)
        return validate_pack.validate(str(self.path))

    def assertHas(self, errors, needle):
        self.assertTrue(any(needle in e for e in errors), f"{needle!r} not in {errors}")

    def test_valid_pack(self):
        self.assertEqual(self.run_pack(manifest()), [])

    def test_unreadable_inputs(self):
        self.assertHas(validate_pack.validate(str(self.path)), "无法打开")
        self.path.write_bytes(b"")
        self.assertHas(validate_pack.validate(str(self.path)), "无法打开")
        with zipfile.ZipFile(self.path, "w") as z:
            z.writestr("sub/manifest.json", "{}")
        self.assertHas(validate_pack.validate(str(self.path)), "缺少 manifest.json")

    def test_bad_manifest_bytes(self):
        for raw in ("{", b"\xff\xfe\x00"):
            self.assertHas(self.run_pack(None, raw=raw), "解析失败")

    def test_audio_size_boundary_and_missing(self):
        self.assertHas(self.run_pack(manifest(), {"audio/a.mp3": 1024}), "过小")
        self.assertHas(self.run_pack(manifest(), {"audio/q4.mp3": None}), "缺少音频文件 audio/q4.mp3")

    def test_question_counts(self):
        for key, bad in (("threeQuestions", (0, 2, 4)), ("fiveAnswers", (0, 4, 6))):
            for n in bad:
                with self.subTest(key=key, n=n):
                    m = manifest()
                    m["partB"][key] = [copy.deepcopy(m["partB"][key][0]) for _ in range(n)]
                    self.assertHas(self.run_pack(m), key)

    def test_blank_strings_and_brackets(self):
        m = manifest()
        m["id"] = m["title"] = "  "
        m["partA"]["text"] = "a [b]"
        m["partC"]["storyTranscript"] = "(x)"
        errors = self.run_pack(m)
        for needle in ("缺少 id", "缺少 title", "partA.text 包含括号", "storyTranscript 包含括号"):
            self.assertHas(errors, needle)

    def test_video_asset_boundary(self):
        m = manifest()
        m["partA"]["videoAsset"] = "video/a.mp4"
        self.assertHas(self.run_pack(m), "缺少视频文件")
        self.assertHas(self.run_pack(m, extra={"video/a.mp4": 10240}), "过小")
        self.assertEqual(self.run_pack(m, extra={"video/a.mp4": 10241}), [])

    def test_subtitle_edges(self):
        m = manifest()
        m["partA"]["subtitles"] = [{"startMs": 0, "endMs": 0, "text": "ok"}]
        self.assertEqual(self.run_pack(m), [])
        for cue in ({"startMs": -1, "endMs": 1, "text": "x"}, {"startMs": 2, "endMs": 1, "text": "x"},
                    {"startMs": "0", "endMs": 1, "text": "x"}, {"startMs": 0, "endMs": 1, "text": " "}, "str"):
            with self.subTest(cue=cue):
                m["partA"]["subtitles"] = [cue]
                self.assertHas(self.run_pack(m), "subtitles[1]")

    def test_timeline_and_source_edges(self):
        m = manifest()
        m["partA"]["videoTimeline"] = {"listenStartSec": 5, "listenEndSec": 5, "recStartSec": -1}
        errors = self.run_pack(m)
        for needle in ("listenEndSec 须大于", "recStartSec 非法", "recEndSec 非法"):
            self.assertHas(errors, needle)
        m = manifest()
        m["partA"]["videoSource"] = {"clips": [{"url": "ftp://x"}, 1]}
        errors = self.run_pack(m)
        for needle in ("缺少 provider", "缺少 mode", "clips[1] url", "clips[2]"):
            self.assertHas(errors, needle)

    @unittest.expectedFailure  # 顶层为数组时抛 AttributeError，而非返回错误信息
    def test_array_manifest_reports_error(self):
        self.assertTrue(self.run_pack(None, raw="[]"))

    @unittest.expectedFailure  # text 为 null 时 re.search 抛 TypeError
    def test_null_part_a_text_reports_error(self):
        m = manifest()
        m["partA"]["text"] = None
        self.assertTrue(self.run_pack(m))

    @unittest.expectedFailure  # json 接受 NaN，且 NaN < 0 为 False，因此通过校验
    def test_nan_timeline_rejected(self):
        m = manifest()
        nan = float("nan")
        m["partA"]["videoTimeline"] = dict.fromkeys(
            ("listenStartSec", "listenEndSec", "recStartSec", "recEndSec"), nan)
        self.assertTrue(self.run_pack(m))


if __name__ == "__main__":
    unittest.main()
