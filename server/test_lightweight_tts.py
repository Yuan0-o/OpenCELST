#!/usr/bin/env python3
"""Unit tests for lightweight in-process Edge TTS synthesizer & ZIP_STORED packager."""
from __future__ import annotations

import asyncio
import json
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

_ROOT = Path(__file__).resolve().parent.parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))
if str(_ROOT / "tools") not in sys.path:
    sys.path.insert(0, str(_ROOT / "tools"))

from server import lightweight_tts as lw
import validate_pack


def _fake_mp3_bytes(size: int = 2400) -> bytes:
    frame = b"\xff\xf3\x64\xc0" + b"\x00" * 140
    reps = max(1, (size + len(frame) - 1) // len(frame))
    return (frame * reps)[:size]


class _FakeCommunicate:
    def __init__(self, text: str, voice: str, rate: str = "-10%", proxy=None) -> None:
        self.text = text
        self.voice = voice
        self.rate = rate
        self.proxy = proxy

    async def stream(self):
        yield {"type": "audio", "data": _fake_mp3_bytes(2048)}
        words = [w for w in self.text.split() if w]
        offset = 0
        for w in words[:40]:
            yield {
                "type": "WordBoundary",
                "text": w,
                "offset": offset,
                "duration": 3_000_000,  # 300ms in 100ns ticks
            }
            offset += 3_500_000


class LightweightTtsTests(unittest.TestCase):
    def test_silence_mp3_is_valid_24k_mono_mpeg2_l3(self) -> None:
        data = lw.SILENCE_500MS_MP3
        self.assertGreater(len(data), 1024)
        self.assertEqual(len(data) % 144, 0)
        for off in range(0, len(data), 144):
            self.assertEqual(data[off : off + 4], b"\xff\xf3\x64\xc0")

    def test_build_subtitles_from_word_boundaries_and_fallback(self) -> None:
        text = "Hello world. This is a test."
        bounds = [
            {"type": "WordBoundary", "text": "Hello", "offset_ms": 0, "duration_ms": 400},
            {"type": "WordBoundary", "text": "world", "offset_ms": 450, "duration_ms": 400},
            {"type": "WordBoundary", "text": "This", "offset_ms": 1000, "duration_ms": 200},
            {"type": "WordBoundary", "text": "is", "offset_ms": 1220, "duration_ms": 180},
            {"type": "WordBoundary", "text": "a", "offset_ms": 1420, "duration_ms": 100},
            {"type": "WordBoundary", "text": "test", "offset_ms": 1540, "duration_ms": 360},
        ]
        cues = lw.build_subtitles_from_boundaries(text, bounds, 2500)
        self.assertEqual(len(cues), 2)
        self.assertEqual(cues[0]["startMs"], 0)
        self.assertEqual(cues[0]["endMs"], 850)
        self.assertEqual(cues[1]["startMs"], 1000)
        self.assertGreaterEqual(cues[1]["endMs"], 1900)

        # Fallback estimation when no boundaries provided
        fb = lw.build_subtitles_from_boundaries(text, [], 6000)
        self.assertEqual(len(fb), 2)
        self.assertLess(fb[0]["startMs"], fb[0]["endMs"])
        self.assertLessEqual(fb[0]["endMs"], fb[1]["startMs"])

    def test_package_paper_lightweight_passes_validate_pack_without_ffmpeg(self) -> None:
        manifest = {
            "id": "lw-test-001",
            "title": "Lightweight Pack Test",
            "section": "full",
            "partA": {
                "title": "Part A",
                "fullScore": 20,
                "modelAudio": "media/partA/audio.mp3",
                "text": "Today we visit a quiet library. Students read books and share ideas together.",
            },
            "partB": {
                "title": "Part B",
                "fullScore": 16,
                "scenarioZh": "你和同学讨论图书馆活动。",
                "dialogueAudio": "media/partB/dialogue.mp3",
                "dialogueTranscript": "M: Hello!\nF: Hi there!",
                "threeQuestions": [
                    {
                        "promptZh": "提问1",
                        "computerReplyTranscript": "It opens at nine.",
                        "computerReplyAudio": "media/partB/reply1.mp3",
                    },
                    {
                        "promptZh": "提问2",
                        "computerReplyTranscript": "Yes, it is free.",
                        "computerReplyAudio": "media/partB/reply2.mp3",
                    },
                    {
                        "promptZh": "提问3",
                        "computerReplyTranscript": "On the second floor.",
                        "computerReplyAudio": "media/partB/reply3.mp3",
                    },
                ],
                "fiveAnswers": [
                    {"questionEn": f"Question {i}?", "questionAudio": f"media/partB/question{i}.mp3"}
                    for i in range(1, 6)
                ],
            },
            "partC": {
                "title": "Part C",
                "fullScore": 24,
                "storyHintZh": "故事梗概",
                "keywords": ["library"],
                "storyAudio": "media/partC/story.mp3",
                "storyTranscript": "Tom visited the library yesterday morning and borrowed two interesting books.",
                "keyPoints": ["Tom visited the library"],
            },
        }
        dialogue_lines = [
            {"speaker": "M", "text": "Hello, when does the library open?"},
            {"speaker": "F", "text": "It opens at nine o'clock every morning."},
        ]
        fake_edge = type("FakeEdge", (), {"Communicate": _FakeCommunicate})
        progress_events: list[tuple[float, str]] = []

        with tempfile.TemporaryDirectory() as td:
            out_zip = Path(td) / "lw-test-001.zip"
            with mock.patch.dict(sys.modules, {"edge_tts": fake_edge}):
                meta = asyncio.run(
                    lw.package_paper_lightweight(
                        manifest,
                        dialogue_lines,
                        out_zip,
                        section="full",
                        prefetched={"clips": [], "video_source": "gradient_fallback"},
                        on_progress=lambda f, m: progress_events.append((f, m)),
                    )
                )
            self.assertTrue(meta["lightweight"])
            self.assertTrue(out_zip.is_file())
            self.assertGreater(len(progress_events), 0)
            self.assertGreater(len(meta["subtitles"]), 0)

            errors = validate_pack.validate(str(out_zip))
            self.assertEqual(errors, [], f"validate_pack errors: {errors}")

            with zipfile.ZipFile(out_zip, "r") as zf:
                infos = {i.filename: i for i in zf.infolist()}
                self.assertIn("media/partA/subtitles.srt", infos)
                # MP3 audio stored uncompressed (ZIP_STORED) for zero zlib overhead
                self.assertEqual(infos["media/partA/audio.mp3"].compress_type, zipfile.ZIP_STORED)
                dl_bytes = zf.read("media/partB/dialogue.mp3")
                self.assertIn(lw.SILENCE_500MS_MP3, dl_bytes)
                for idx in range(1, 4):
                    self.assertTrue(zf.read(f"media/partB/reply{idx}.mp3").endswith(lw.SILENCE_500MS_MP3))
                for idx in range(1, 6):
                    self.assertTrue(zf.read(f"media/partB/question{idx}.mp3").endswith(lw.SILENCE_500MS_MP3))
                loaded_m = json.loads(zf.read("manifest.json").decode("utf-8"))
                self.assertGreaterEqual(len(loaded_m["partA"]["subtitles"]), 1)


if __name__ == "__main__":
    unittest.main()
