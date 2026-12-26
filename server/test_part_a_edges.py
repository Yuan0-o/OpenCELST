"""part_a_video 纯函数边界测试。expectedFailure = 已发现、尚未修复的缺陷。"""
import os
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from server import part_a_video as pv  # noqa: E402


class TextTest(unittest.TestCase):
    def test_split_empty_and_unpunctuated(self):
        for raw in (None, "", " \n\t "):
            self.assertEqual(pv.split_sentences(raw), [])
        self.assertEqual(pv.split_sentences("no punctuation"), ["no punctuation"])

    def test_split_merges_short_fragments(self):
        self.assertEqual(len(pv.split_sentences("Hi. This is a much longer sentence.")), 1)

    @unittest.expectedFailure  # merged[:10] 静默丢弃第 11 句起的文本，旁白会缺句
    def test_split_keeps_all_text(self):
        text = " ".join(f"This is long sentence number {i}." for i in range(12))
        self.assertEqual(" ".join(pv.split_sentences(text)), text)

    def test_scene_query(self):
        self.assertEqual(pv.extract_scene_query(""), "nature park")
        self.assertEqual(pv.extract_scene_query("the and for 123 中文", "x"), "x")
        self.assertEqual(pv.extract_scene_query("Birds birds fly over green lakes"), "birds fly green")

    def test_voice_env(self):
        for raw, want in (("", pv.PARTA_VOICE_MALE), (" FEMALE ", pv.PARTA_VOICE_FEMALE), ("x-Y", "x-Y")):
            with mock.patch.dict(os.environ, {"PARTA_VOICE": raw}):
                self.assertEqual(pv.resolve_part_a_voice(), want)


class TimelineTest(unittest.TestCase):
    def test_empty(self):
        self.assertEqual(pv.plan_timeline([])["slots"], [])

    def test_speed_and_gap_limits(self):
        for durations in ([0.1], [5.0] * 6, [10.0] * 6, [30.0] * 10):
            with self.subTest(durations=durations):
                p = pv.plan_timeline(durations)
                self.assertTrue(1.0 <= p["speed"] <= 1.15)
                self.assertTrue(0.5 <= p["gap_sec"] <= 3.8)
                starts = [s["speech_start_ms"] for s in p["slots"]]
                self.assertEqual(starts, sorted(starts))

    @unittest.expectedFailure  # 分别取整导致片段间出现 1ms 缝隙/重叠
    def test_playlist_is_contiguous(self):
        for k in range(1, 400):
            plan = pv.plan_timeline([5 + k / 997] * 7)
            clips = pv.assemble_clip_playlist_source(plan["slots"], [{"url": "u"}], 60)["clips"]
            for a, b in zip(clips, clips[1:]):
                self.assertEqual(a["endMs"], b["startMs"], f"k={k}")


class PlaylistTest(unittest.TestCase):
    slots = [{"speech_start_ms": i * 1000, "slot_sec": 1.0} for i in range(3)]

    def test_no_usable_clips(self):
        for clips in ([], None, [{"url": ""}, {"url": "  "}, {}]):
            r = pv.assemble_clip_playlist_source(self.slots, clips, 3)
            self.assertEqual((r["clips"], r["provider"]), ([], "stock_playlist"))

    def test_cycling_and_provider(self):
        clips = [{"url": "a", "source": "coverr"}, {"url": "b", "source": "pixabay"}]
        r = pv.assemble_clip_playlist_source(self.slots, clips, 3)
        self.assertEqual([c["url"] for c in r["clips"]], ["a", "b", "a"])
        self.assertEqual(r["provider"], "stock_playlist")
        one = pv.assemble_clip_playlist_source(self.slots, clips[1:], 3)
        self.assertEqual(one["provider"], "pixabay")


if __name__ == "__main__":
    unittest.main()
