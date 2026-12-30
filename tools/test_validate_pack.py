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
        self.path = Path(self.tmp.name) / "p.zip"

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

    def test_array_manifest_reports_error(self):
        self.assertTrue(self.run_pack(None, raw="[]"))

    def test_null_part_a_text_reports_error(self):
        m = manifest()
        m["partA"]["text"] = None
        self.assertTrue(self.run_pack(m))

    def test_nan_timeline_rejected(self):
        m = manifest()
        nan = float("nan")
        m["partA"]["videoTimeline"] = dict.fromkeys(
            ("listenStartSec", "listenEndSec", "recStartSec", "recEndSec"), nan)
        self.assertTrue(self.run_pack(m))

    def test_media_paths_flow_and_prompts(self):
        m = {
            "id": "standard-pack",
            "title": "Standard Pack Test",
            "flow": {"partAPrepSec": 60, "partBReplyPlayCount": 2, "partBReplyGapMs": 5000, "partBAnsPlayCount": 2, "partBAnsGapMs": 5000},
            "prompts": {"partA_prep": "media/prompts/partA_prep.mp3"},
            "partA": {"text": "Hello world.", "modelAudio": "media/partA/audio.mp3"},
            "partB": {
                "scenarioZh": "场景",
                "dialogueAudio": "media/partB/dialogue.mp3",
                "dialoguePlayCount": 1,
                "threeQuestions": [
                    {
                        "promptZh": "问",
                        "computerReplyTranscript": "Yes.",
                        "computerReplyAudio": f"media/partB/reply{i}.mp3",
                        "replyPlayCount": 2,
                    }
                    for i in range(1, 4)
                ],
                "fiveAnswers": [
                    {
                        "questionEn": "Why?",
                        "questionAudio": f"media/partB/question{i}.mp3",
                        "questionPlayCount": 2,
                    }
                    for i in range(1, 6)
                ],
            },
            "partC": {
                "storyHintZh": "梗概",
                "storyAudio": "media/partC/story.mp3",
                "keywords": [{"en": "a", "zh": "甲"}],
                "storyTranscript": "Story.",
                "keyPoints": ["k"],
            },
        }
        with zipfile.ZipFile(self.path, "w") as z:
            z.writestr("manifest.json", json.dumps(m))
            for name in validate_pack.referenced_audio(m):
                z.writestr(name, b"x" * 1025)
        self.assertEqual(validate_pack.validate(str(self.path)), [])

        # Missing custom prompt audio must fail
        with zipfile.ZipFile(self.path, "w") as z:
            z.writestr("manifest.json", json.dumps(m))
            for name in validate_pack.referenced_audio(m):
                if "prompts/" in name:
                    continue
                z.writestr(name, b"x" * 1025)
        self.assertHas(validate_pack.validate(str(self.path)), "media/prompts/partA_prep.mp3")

    def test_video_only_part_a_and_invalid_flow(self):
        m = {
            "id": "vid-only",
            "title": "Video Only Part A",
            "partA": {"text": "Hello world.", "videoAsset": "media/partA/video.mp4"},
            "partB": {
                "scenarioZh": "场景",
                "dialogueAudio": "media/partB/dialogue.mp3",
                "threeQuestions": [
                    {
                        "promptZh": "问",
                        "computerReplyTranscript": "Yes.",
                        "computerReplyAudio": f"media/partB/reply{i}.mp3",
                    }
                    for i in range(1, 4)
                ],
                "fiveAnswers": [
                    {
                        "questionEn": "Why?",
                        "questionAudio": f"media/partB/question{i}.mp3",
                    }
                    for i in range(1, 6)
                ],
            },
            "partC": {
                "storyHintZh": "梗概",
                "storyAudio": "media/partC/story.mp3",
                "keywords": [{"en": "a", "zh": "甲"}],
                "storyTranscript": "Story.",
                "keyPoints": ["k"],
            },
        }
        with zipfile.ZipFile(self.path, "w") as z:
            z.writestr("manifest.json", json.dumps(m))
            for name in validate_pack.referenced_audio(m):
                z.writestr(name, b"x" * 1025)
            z.writestr("media/partA/video.mp4", b"v" * 10241)
        self.assertEqual(validate_pack.validate(str(self.path)), [])

        # NaN in flow rejected
        m["flow"] = {"partAPrepSec": float("nan")}
        with zipfile.ZipFile(self.path, "w") as z:
            z.writestr("manifest.json", json.dumps(m))
            for name in validate_pack.referenced_audio(m):
                z.writestr(name, b"x" * 1025)
            z.writestr("media/partA/video.mp4", b"v" * 10241)
        self.assertHas(validate_pack.validate(str(self.path)), "flow.partAPrepSec")

    def test_section_only_packs_validate_cleanly(self):
        # part_a only
        ma = {
            "section": "part_a",
            "id": "sec-a-1",
            "title": "Part A 专项",
            "partA": {"text": "Hello world.", "modelAudio": "media/partA/audio.mp3"},
        }
        with zipfile.ZipFile(self.path, "w") as z:
            z.writestr("manifest.json", json.dumps(ma))
            z.writestr("media/partA/audio.mp3", b"a" * 1025)
        self.assertEqual(validate_pack.validate(str(self.path)), [])

        # part_b only
        mb = {
            "section": "part_b",
            "id": "sec-b-1",
            "title": "Part B 专项",
            "partB": {
                "scenarioZh": "场景",
                "dialogueAudio": "media/partB/dialogue.mp3",
                "threeQuestions": [
                    {"promptZh": "问", "computerReplyTranscript": "Yes.", "computerReplyAudio": f"media/partB/reply{i}.mp3"}
                    for i in range(1, 4)
                ],
                "fiveAnswers": [
                    {"questionEn": "Why?", "questionAudio": f"media/partB/question{i}.mp3"}
                    for i in range(1, 6)
                ],
            },
        }
        with zipfile.ZipFile(self.path, "w") as z:
            z.writestr("manifest.json", json.dumps(mb))
            for name in validate_pack.referenced_audio(mb, section="part_b"):
                z.writestr(name, b"b" * 1025)
        self.assertEqual(validate_pack.validate(str(self.path)), [])

        # part_c only
        mc = {
            "section": "part_c",
            "id": "sec-c-1",
            "title": "Part C 专项",
            "partC": {
                "storyHintZh": "梗概",
                "storyAudio": "media/partC/story.mp3",
                "keywords": [{"en": "a", "zh": "甲"}],
                "storyTranscript": "Story happened yesterday.",
                "keyPoints": ["k1"],
            },
        }
        with zipfile.ZipFile(self.path, "w") as z:
            z.writestr("manifest.json", json.dumps(mc))
            z.writestr("media/partC/story.mp3", b"c" * 1025)
        self.assertEqual(validate_pack.validate(str(self.path)), [])

        # invalid section rejected
        mc["section"] = "part_z"
        with zipfile.ZipFile(self.path, "w") as z:
            z.writestr("manifest.json", json.dumps(mc))
            z.writestr("media/partC/story.mp3", b"c" * 1025)
        self.assertHas(validate_pack.validate(str(self.path)), "section")

    def test_partb_gap_and_lead_in_validation(self):
        mb = {
            "section": "part_b",
            "id": "sec-b-bad-gap",
            "title": "Part B 校验测试",
            "partB": {
                "scenarioZh": "场景",
                "dialogueAudio": "media/partB/dialogue.mp3",
                "threeQuestions": [
                    {
                        "promptZh": "问",
                        "computerReplyTranscript": "Yes.",
                        "computerReplyAudio": f"media/partB/reply{i}.mp3",
                        "replyPlayCount": 2,
                        "replyGapMs": -1 if i == 1 else (True if i == 2 else 5000),
                    }
                    for i in range(1, 4)
                ],
                "fiveAnswers": [
                    {
                        "questionEn": "Why?",
                        "questionAudio": f"media/partB/question{i}.mp3",
                        "questionPlayCount": 2,
                        "questionGapMs": -5 if i == 1 else (float("nan") if i == 2 else 5000),
                        "includesLeadIn": "no" if i == 1 else False,
                    }
                    for i in range(1, 6)
                ],
            },
        }
        with zipfile.ZipFile(self.path, "w") as z:
            z.writestr("manifest.json", json.dumps(mb))
            for name in validate_pack.referenced_audio(mb, section="part_b"):
                z.writestr(name, b"b" * 1025)
        errs = validate_pack.validate(str(self.path))
        self.assertHas(errs, "threeQuestions[1].replyGapMs")
        self.assertHas(errs, "threeQuestions[2].replyGapMs")
        self.assertHas(errs, "fiveAnswers[1].questionGapMs")
        self.assertHas(errs, "fiveAnswers[2].questionGapMs")
        self.assertHas(errs, "fiveAnswers[1].includesLeadIn")


if __name__ == "__main__":
    unittest.main()
