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

    def test_split_keeps_each_sentence_separate(self):
        self.assertEqual(
            pv.split_sentences("Hi. This is a much longer sentence."),
            ["Hi.", "This is a much longer sentence."],
        )

    def test_split_keeps_all_text(self):
        text = " ".join(f"This is long sentence number {i}." for i in range(12))
        sents = pv.split_sentences(text)
        self.assertEqual(len(sents), 12)
        self.assertEqual(" ".join(sents), text)

    def test_split_protects_abbreviations_and_decimals(self):
        text = "Dr. Smith visited the U.S. park at 7 a.m. It was calm."
        self.assertEqual(
            pv.split_sentences(text),
            ["Dr. Smith visited the U.S. park at 7 a.m.", "It was calm."],
        )
        dec = "The lake is 3.5 meters deep. Fish swim below."
        self.assertEqual(
            pv.split_sentences(dec),
            ["The lake is 3.5 meters deep.", "Fish swim below."],
        )

    def test_split_subtitle_segments_balanced_and_faithful(self):
        short = "A kind seller picks ripe onions into a basket."
        self.assertEqual(pv.split_subtitle_segments(short), [short])

        long_sent = (
            "Its wide, bright windows overlook the lively highway, where cars slowly pass by "
            "through the open road and the calm road scenery creates a peaceful feeling."
        )
        segs = pv.split_subtitle_segments(long_sent)
        self.assertGreaterEqual(len(segs), 2)
        self.assertTrue(all(len(s) <= pv.PARTA_SUBTITLE_MAX_CHARS for s in segs))
        self.assertEqual(" ".join(segs), long_sent)

        two_sent = "Life is calm. Workers pour fresh ingredients into glass jars with slow and careful motions today."
        chunks = pv.build_subtitle_chunks(two_sent)
        self.assertEqual(chunks[0], "Life is calm.")
        self.assertTrue(all(len(c) <= pv.PARTA_SUBTITLE_MAX_CHARS for c in chunks))
        self.assertEqual(" ".join(chunks), two_sent)

    def test_align_sub_cues_word_boundary_and_fallback(self):
        segs = ["When people walk along the shore,", "gentle waves roll over smooth stones."]
        wb = [
            {"offset_ms": i * 300, "duration_ms": 250, "text": f"w{i}"}
            for i in range(12)
        ]
        cues = pv.align_sub_cues(segs, 1000, 4600, word_boundaries=wb, speed=1.0)
        self.assertEqual(len(cues), 2)
        self.assertEqual(cues[0]["startMs"], 1000)
        self.assertEqual(cues[0]["endMs"], cues[1]["startMs"])
        self.assertEqual(cues[-1]["endMs"], 4600)
        self.assertEqual(cues[0]["text"], segs[0])

        fb = pv.align_sub_cues(segs, 500, 4100, word_boundaries=None)
        self.assertEqual(len(fb), 2)
        self.assertEqual(fb[0]["startMs"], 500)
        self.assertEqual(fb[0]["endMs"], fb[1]["startMs"])
        self.assertEqual(fb[-1]["endMs"], 4100)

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

    def test_playlist_is_contiguous(self):
        clips_in = [
            {"url": "u1", "source": "coverr", "duration_sec": 30.0},
            {"url": "u2", "source": "coverr", "duration_sec": 35.0},
        ]
        for k in range(1, 400):
            plan = pv.plan_timeline([5 + k / 997] * 7)
            clips = pv.assemble_clip_playlist_source(plan["slots"], clips_in, 60.0)["clips"]
            self.assertEqual(clips[0]["startMs"], 0, f"k={k}")
            self.assertEqual(clips[-1]["endMs"], 60000, f"k={k}")
            for a, b in zip(clips, clips[1:]):
                self.assertEqual(a["endMs"], b["startMs"], f"k={k}")


class PlaylistTest(unittest.TestCase):
    slots = [{"speech_start_ms": i * 1000, "slot_sec": 1.0} for i in range(6)]

    def test_no_usable_clips(self):
        for clips in ([], None, [{"url": ""}, {"url": "  "}, {}, {"url": "https://x.jpg", "kind": "image"}]):
            r = pv.assemble_clip_playlist_source(self.slots, clips, 60.0)
            self.assertEqual((r["clips"], r["provider"]), ([], "stock_playlist"))

    def test_single_long_clip_not_chopped_per_sentence(self):
        clips = [{"url": "https://cdn.example/long.mp4", "source": "pexels", "kind": "video", "duration_sec": 62.0}]
        r = pv.assemble_clip_playlist_source(self.slots, clips, 60.0)
        self.assertEqual(r["provider"], "pexels")
        self.assertEqual(len(r["clips"]), 1)
        self.assertEqual(r["clips"][0]["startMs"], 0)
        self.assertEqual(r["clips"][0]["endMs"], 60000)
        self.assertEqual(r["clips"][0]["durationSec"], 62.0)

    def test_multi_clip_contiguous_and_provider(self):
        clips = [
            {"url": "a", "source": "coverr", "kind": "video", "duration_sec": 30.0},
            {"url": "b", "source": "pixabay", "kind": "video", "duration_sec": 30.0},
            {"url": "img", "source": "wikimedia", "kind": "image"},
        ]
        r = pv.assemble_clip_playlist_source(self.slots, clips, 60.0)
        self.assertEqual([c["url"] for c in r["clips"]], ["a", "b"])
        self.assertEqual(r["provider"], "stock_playlist")
        self.assertEqual(r["clips"][0]["endMs"], r["clips"][1]["startMs"])
        self.assertEqual(r["clips"][0]["startMs"], 0)
        self.assertEqual(r["clips"][1]["endMs"], 60000)
        one = pv.assemble_clip_playlist_source(self.slots, [clips[1]], 60.0)
        self.assertEqual(one["provider"], "pixabay")
        self.assertEqual(len(one["clips"]), 1)


if __name__ == "__main__":
    unittest.main()
