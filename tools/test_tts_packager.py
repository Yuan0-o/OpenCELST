#!/usr/bin/env python3
"""Unit tests for tools/tts_packager.py (stubs edge_tts if absent)."""
from __future__ import annotations

import asyncio
import json
import os
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

TOOLS_DIR = Path(__file__).resolve().parent
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

# Safely stub edge_tts only while importing tts_packager if not installed
_INJECTED_STUB = False
if "edge_tts" not in sys.modules:
    try:
        __import__("edge_tts")
    except ImportError:
        _stub = types.ModuleType("edge_tts")

        class _StubCommunicate:
            def __init__(self, text, voice, rate=None, proxy=None):
                self.text = text
                self.voice = voice
                self.rate = rate
                self.proxy = proxy

            async def save(self, out_path):
                Path(out_path).write_bytes(b"stub-mp3")

        _stub.Communicate = _StubCommunicate  # type: ignore[attr-defined]
        sys.modules["edge_tts"] = _stub
        _INJECTED_STUB = True

import tts_packager as tp  # noqa: E402

if _INJECTED_STUB:
    # Keep module reference inside tp.edge_tts but avoid polluting global sys.modules
    sys.modules.pop("edge_tts", None)


class TtsPackagerTests(unittest.TestCase):
    def test_resolve_part_a_voice_and_proxy(self) -> None:
        with mock.patch.dict(os.environ, {}, clear=True):
            self.assertEqual(tp.resolve_part_a_voice(), tp.PARTA_VOICE_MALE)
            self.assertIsNone(tp.proxy())
        with mock.patch.dict(os.environ, {"PARTA_VOICE": "male"}, clear=True):
            self.assertEqual(tp.resolve_part_a_voice(), tp.PARTA_VOICE_MALE)
        with mock.patch.dict(os.environ, {"PARTA_VOICE": "FEMALE"}, clear=True):
            self.assertEqual(tp.resolve_part_a_voice(), tp.PARTA_VOICE_FEMALE)
        with mock.patch.dict(os.environ, {"PARTA_VOICE": "en-US-GuyNeural"}, clear=True):
            self.assertEqual(tp.resolve_part_a_voice(), "en-US-GuyNeural")
        with mock.patch.dict(os.environ, {"https_proxy": "http://127.0.0.1:7890"}, clear=True):
            self.assertEqual(tp.proxy(), "http://127.0.0.1:7890")
        with mock.patch.dict(os.environ, {"HTTPS_PROXY": "http://127.0.0.1:8888"}, clear=True):
            self.assertEqual(tp.proxy(), "http://127.0.0.1:8888")

    def test_synth_retries_fallback_and_rejects_empty(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            out = Path(td) / "a.mp3"
            calls: list[str] = []

            class _FakeComm:
                def __init__(self, text, voice, rate=None, proxy=None):
                    calls.append(voice)

                async def save(self, out_path):
                    if len(calls) == 1:
                        raise RuntimeError("transient error")
                    if len(calls) == 2:
                        Path(out_path).write_bytes(b"")  # empty file must retry
                        return
                    Path(out_path).write_bytes(b"ok-audio")

            async def _no_sleep(_d):
                return None

            with (
                mock.patch.object(tp.edge_tts, "Communicate", _FakeComm),
                mock.patch.object(tp.asyncio, "sleep", _no_sleep),
            ):
                asyncio.run(tp.synth("Hello", "en-US-AndrewNeural", str(out)))
            self.assertEqual(calls, ["en-US-AndrewNeural", "en-US-AndrewNeural", "en-US-AriaNeural"])
            self.assertEqual(out.read_bytes(), b"ok-audio")

            # Exhausting all attempts raises last error
            class _AlwaysFail:
                def __init__(self, *a, **kw):
                    pass

                async def save(self, _out_path):
                    raise RuntimeError("permanent failure")

            with (
                mock.patch.object(tp.edge_tts, "Communicate", _AlwaysFail),
                mock.patch.object(tp.asyncio, "sleep", _no_sleep),
            ):
                with self.assertRaisesRegex(RuntimeError, "permanent failure"):
                    asyncio.run(tp.synth("Hello", "en-US-AndrewNeural", str(out)))

    def test_probe_duration_and_normalize_part_c_audio(self) -> None:
        with mock.patch.object(tp.subprocess, "check_output", return_value="0.02\n"):
            self.assertEqual(tp.probe_duration("x.mp3"), 0.1)
        with mock.patch.object(tp.subprocess, "check_output", return_value="72.5\n"):
            self.assertEqual(tp.probe_duration("x.mp3"), 72.5)

        cmds: list[list[str]] = []

        def _cap(cmd):
            cmds.append(list(cmd))

        # > max_sec (105s) -> atempo capped at 1.22
        with (
            mock.patch.object(tp, "probe_duration", return_value=200.0),
            mock.patch.object(tp, "run", side_effect=_cap),
        ):
            tp.normalize_part_c_audio("in.mp3", "out.mp3")
        self.assertIn("atempo=1.2200", " ".join(cmds[-1]))
        self.assertIn(tp.LOUDNORM_FILTER, " ".join(cmds[-1]))

        # < min_sec (55s) -> apad + -t
        with (
            mock.patch.object(tp, "probe_duration", return_value=40.0),
            mock.patch.object(tp, "run", side_effect=_cap),
        ):
            tp.normalize_part_c_audio("in.mp3", "out.mp3")
        self.assertIn("apad=pad_dur=15.000", " ".join(cmds[-1]))
        self.assertIn("55.000", cmds[-1])

        # Normal range -> to_mono_64k
        with (
            mock.patch.object(tp, "probe_duration", return_value=80.0),
            mock.patch.object(tp, "to_mono_64k") as m_mono,
        ):
            tp.normalize_part_c_audio("in.mp3", "out.mp3")
        m_mono.assert_called_once_with("in.mp3", "out.mp3")

    def test_concat_with_silence_inserts_only_between_parts(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            p1 = os.path.join(td, "1.mp3")
            p2 = os.path.join(td, "2.mp3")
            p3 = os.path.join(td, "3.mp3")
            dst = os.path.join(td, "out.mp3")
            for p in (p1, p2, p3):
                Path(p).write_bytes(b"x")
            with mock.patch.object(tp, "run") as m_run:
                tp.concat_with_silence([p1, p2, p3], dst, td)
            concat_txt = Path(td, "concat.txt").read_text(encoding="utf-8").strip().splitlines()
            self.assertEqual(len(concat_txt), 5)
            self.assertTrue(concat_txt[0].endswith("1.mp3'"))
            self.assertTrue(concat_txt[1].endswith("silence.mp3'"))
            self.assertTrue(concat_txt[2].endswith("2.mp3'"))
            self.assertTrue(concat_txt[3].endswith("silence.mp3'"))
            self.assertTrue(concat_txt[4].endswith("3.mp3'"))
            self.assertEqual(m_run.call_count, 2)

    def test_build_audio_sections_and_update_index(self) -> None:
        manifest = {
            "id": "ai-test-001",
            "title": "AI Test",
            "partA": {"text": "Hello reading aloud.", "modelAudio": "media/partA/audio.mp3"},
            "partB": {
                "dialogueAudio": "media/partB/dialogue.mp3",
                "threeQuestions": [
                    {"computerReplyTranscript": f"r{i}", "computerReplyAudio": f"media/partB/reply{i}.mp3"}
                    for i in range(1, 4)
                ],
                "fiveAnswers": [
                    {"questionEn": f"Q{i}?", "questionAudio": f"media/partB/question{i}.mp3"}
                    for i in range(1, 6)
                ],
            },
            "partC": {"storyTranscript": "A short story.", "storyAudio": "media/partC/story.mp3"},
        }
        dialogue = [{"speaker": "M", "text": "Hi"}, {"speaker": "F", "text": "Hello"}]

        async def _fake_synth(text, voice, out_path, rate=tp.RATE, timeout=30.0):
            Path(out_path).write_bytes(f"{voice}:{text}".encode("utf-8"))

        def _fake_copy(src, dst, *_a, **_kw):
            Path(dst).write_bytes(Path(src).read_bytes())

        expected_counts = {"full": 11, "part_a": 1, "part_b": 9, "part_c": 1}
        for sec, exp_count in expected_counts.items():
            with tempfile.TemporaryDirectory() as td:
                out_root = Path(td) / "out"
                tmp_dir = Path(td) / "tmp"
                out_root.mkdir()
                tmp_dir.mkdir()
                with (
                    mock.patch.object(tp, "synth", side_effect=_fake_synth),
                    mock.patch.object(tp, "to_mono_64k", side_effect=_fake_copy),
                    mock.patch.object(tp, "to_mono_64k_raw", side_effect=_fake_copy),
                    mock.patch.object(tp, "normalize_part_c_audio", side_effect=_fake_copy),
                    mock.patch.object(tp, "concat_with_silence", side_effect=lambda parts, dst, _t: Path(dst).write_bytes(b"dlg")),
                ):
                    built, total_ops = asyncio.run(tp.build_audio(manifest, dialogue, str(out_root), str(tmp_dir), section=sec))
                self.assertEqual(len(built), exp_count, msg=sec)
                self.assertGreaterEqual(total_ops, 1)
                rels = {rel for _, rel in built}
                if sec == "part_a":
                    self.assertEqual(rels, {"media/partA/audio.mp3"})
                elif sec == "part_c":
                    self.assertEqual(rels, {"media/partC/story.mp3"})
                elif sec == "part_b":
                    self.assertIn("media/partB/dialogue.mp3", rels)
                    self.assertNotIn("media/partA/audio.mp3", rels)

        # update_index creates, updates in place without duplicates, and sorts by id
        with tempfile.TemporaryDirectory() as td:
            tp.update_index(td, {"id": "p-b", "title": "B1"}, "topic-b")
            tp.update_index(td, {"id": "p-a", "title": "A1"}, "topic-a")
            tp.update_index(td, {"id": "p-b", "title": "B2"}, "topic-b2")
            idx = json.loads(Path(td, "index.json").read_text(encoding="utf-8"))
            self.assertEqual([e["id"] for e in idx], ["p-a", "p-b"])
            self.assertEqual(idx[1]["title"], "B2")
            self.assertEqual(idx[1]["url"], "papers/p-b.zip")


if __name__ == "__main__":
    unittest.main()
