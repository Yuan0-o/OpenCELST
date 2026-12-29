#!/usr/bin/env python3
"""Unit tests for tools/seed_online_bank.py (offline, zero TTS/network calls)."""
from __future__ import annotations

import asyncio
import json
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parent.parent
TOOLS_DIR = REPO_ROOT / "tools"
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

import seed_online_bank as sob  # noqa: E402
import validate_pack  # noqa: E402


def _write_valid_full_zip(zip_path: Path, spec: dict) -> None:
    manifest = sob._make_manifest(spec, section="full")
    audio_files = [
        "media/partA/audio.mp3",
        "media/partB/dialogue.mp3",
        "media/partB/reply1.mp3",
        "media/partB/reply2.mp3",
        "media/partB/reply3.mp3",
        "media/partB/question1.mp3",
        "media/partB/question2.mp3",
        "media/partB/question3.mp3",
        "media/partB/question4.mp3",
        "media/partB/question5.mp3",
        "media/partC/story.mp3",
    ]
    zip_path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as z:
        z.writestr("manifest.json", json.dumps(manifest, ensure_ascii=False).encode("utf-8"))
        for rel in audio_files:
            z.writestr(rel, b"\x42" * 2048)


class SeedOnlineBankTests(unittest.TestCase):
    def test_seed_specs_invariants(self) -> None:
        self.assertEqual(len(sob.SEED_SPECS), 4)
        ids = [s["id"] for s in sob.SEED_SPECS]
        self.assertEqual(len(ids), len(set(ids)))
        self.assertEqual(
            {s["difficulty"] for s in sob.SEED_SPECS},
            {"basic", "standard", "advanced", "challenge"},
        )
        for s in sob.SEED_SPECS:
            self.assertTrue(s["partA"]["text"].strip())
            self.assertEqual(len(s["partB"]["threeQuestions"]), 3)
            self.assertEqual(len(s["partB"]["fiveAnswers"]), 5)
            self.assertTrue(all(t["speaker"] in ("M", "F") for t in s["partB"]["dialogue"]))
            self.assertTrue(s["partC"]["storyTranscript"].strip())
            self.assertTrue(len(s["partC"]["referencePoints"]) > 0)

    def test_make_manifest_derive_keywords_and_dialogue_lines(self) -> None:
        spec = sob.SEED_SPECS[0]
        for sec in ("full", "part_a", "part_b", "part_c"):
            m = sob._make_manifest(spec, section=sec)
            self.assertEqual(m["schemaVersion"], 2)
            self.assertEqual(m["isModule"], sec != "full")
            self.assertEqual(m["section"], sec)
            self.assertEqual("partA" in m, sec in ("full", "part_a"))
            self.assertEqual("partB" in m, sec in ("full", "part_b"))
            self.assertEqual("partC" in m, sec in ("full", "part_c"))

        kws = sob._derive_keywords("that this solar Solar greenhouse panels electricity water science", "fallback")
        self.assertEqual(len(kws), 5)
        self.assertEqual(len({k.lower() for k in kws}), 5)
        self.assertNotIn("that", [k.lower() for k in kws])
        self.assertEqual(sob._derive_keywords("to be or", "my-topic"), ["my-topic"])
        self.assertEqual(sob._derive_keywords("", ""), ["story"])

        dlg = sob._build_dialogue_lines(spec)
        self.assertEqual(len(dlg), len(spec["partB"]["dialogue"]))
        self.assertEqual(set(dlg[0].keys()), {"speaker", "text"})

    def test_pick_unique_video_dedup_and_fallback(self) -> None:
        used: set[str] = set()
        fake_res = {
            "source": "pexels",
            "clips": [
                {"url": "https://v.example/1.mp4", "provider": "pexels", "posterUrl": "https://p/1.jpg", "durationSec": 40},
                {"url": "https://v.example/2.mp4", "provider": "coverr", "posterUrl": "https://p/2.jpg", "durationSec": 45},
            ],
        }
        with mock.patch.object(sob.video_resolver, "resolve_stock_clips", return_value=fake_res):
            r1 = asyncio.run(sob._pick_unique_video("trees", used))
            r2 = asyncio.run(sob._pick_unique_video("trees", used))
            r3 = asyncio.run(sob._pick_unique_video("trees", used))
        self.assertEqual(r1["video_url"], "https://v.example/1.mp4")
        self.assertEqual(r2["video_url"], "https://v.example/2.mp4")
        self.assertEqual(r3["video_source"], "gradient_fallback")

        with mock.patch.object(sob.video_resolver, "resolve_stock_clips", side_effect=RuntimeError("boom")):
            r_err = asyncio.run(sob._pick_unique_video("trees", used))
        self.assertEqual(r_err["video_source"], "gradient_fallback")
        self.assertEqual(r_err["video_url"], "")

    def test_extract_part_zip_produces_valid_isolated_modules(self) -> None:
        spec = sob.SEED_SPECS[0]
        with tempfile.TemporaryDirectory() as td:
            full_zip = Path(td) / "full.zip"
            _write_valid_full_zip(full_zip, spec)
            self.assertEqual(validate_pack.validate(str(full_zip)), [])

            for sec, prefix in (
                ("part_a", "media/partA/"),
                ("part_b", "media/partB/"),
                ("part_c", "media/partC/"),
            ):
                out_zip = Path(td) / f"{sec}.zip"
                sob._extract_part_zip(full_zip, sec, spec, out_zip)
                self.assertEqual(validate_pack.validate(str(out_zip)), [], msg=sec)
                with zipfile.ZipFile(out_zip, "r") as z:
                    media = [n for n in z.namelist() if n.startswith("media/")]
                    self.assertTrue(len(media) > 0)
                    self.assertTrue(all(n.startswith(prefix) for n in media), msg=media)

    def test_seed_bank_builds_16_entries_and_is_idempotent(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            out_dir = Path(td) / "bank"
            calls = {"tts": 0}

            async def _fake_pick(query, used_urls):
                u = f"https://videos.example/{len(used_urls) + 1}.mp4"
                used_urls.add(u)
                return {
                    "clips": [],
                    "video_source": "pexels",
                    "video_url": u,
                    "poster_url": "",
                    "source_label": "Pexels",
                }

            async def _fake_part_a(part_a_text, out_dir, prefetched=None):
                Path(out_dir).mkdir(parents=True, exist_ok=True)
                audio = Path(out_dir) / "audio.mp3"
                audio.write_bytes(b"\x42" * 2048)
                return {
                    "audio_path": str(audio),
                    "video_source": {
                        "provider": "gradient_fallback",
                        "mode": "gradient_fallback",
                        "clips": [],
                    },
                    "subtitles": [],
                    "duration_sec": 60.0,
                }

            async def _fake_tts_pack(work_dir, staged_dir, topic):
                calls["tts"] += 1
                m = json.loads((Path(work_dir) / "manifest.json").read_text(encoding="utf-8"))
                zp = Path(staged_dir) / f"{m['id']}.zip"
                spec = next(s for s in sob.SEED_SPECS if s["id"] == m["id"])
                _write_valid_full_zip(zp, spec)
                return zp

            with (
                mock.patch.object(sob, "_pick_unique_video", side_effect=_fake_pick),
                mock.patch.object(sob.part_a_video, "build_part_a_audio_and_playlist", side_effect=_fake_part_a),
                mock.patch.object(sob, "_run_tts_pack", side_effect=_fake_tts_pack),
            ):
                manifest1 = asyncio.run(sob.seed_bank(out_dir, force=False))
                self.assertEqual(len(manifest1["items"]), 16)
                self.assertEqual(calls["tts"], 4)

                # Second run without force skips all existing valid entries
                manifest2 = asyncio.run(sob.seed_bank(out_dir, force=False))
                self.assertEqual(len(manifest2["items"]), 16)
                self.assertEqual(calls["tts"], 4)


if __name__ == "__main__":
    unittest.main()
