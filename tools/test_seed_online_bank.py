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

import ai_paper_generator as apg  # noqa: E402
import seed_online_bank as sob  # noqa: E402
import validate_pack  # noqa: E402


def _write_valid_full_zip(zip_path: Path, spec: dict, *, legacy: bool = False) -> None:
    manifest = sob._make_manifest(spec, section="full")
    manifest["partA"]["videoSource"] = {
        "provider": "pexels",
        "mode": "clip_playlist",
        "hasAudioTrack": False,
        "durationMs": 58000,
        "clips": [
            {
                "url": "https://videos.pexels.com/video-files/1/1-hd.mp4",
                "kind": "video",
                "startMs": 0,
                "endMs": 58000,
                "provider": "pexels",
                "durationSec": 60.0,
                "width": 1920,
                "height": 1080,
            }
        ],
    }
    manifest["partA"]["subtitles"] = [
        {"startMs": 0, "endMs": 4000, "text": "First sentence."}
    ]
    if legacy:
        manifest["schemaVersion"] = 2
        manifest["partB"]["dialoguePlayCount"] = 2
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
        z.writestr("media/partA/subtitles.srt", "1\n00:00:00,000 --> 00:00:04,000\nFirst sentence.\n")
        for rel in audio_files:
            z.writestr(rel, b"\x42" * 2048)


class SeedOnlineBankTests(unittest.TestCase):
    def test_seed_specs_invariants(self) -> None:
        from collections import Counter

        self.assertEqual(len(sob.SEED_SPECS), 20)
        ids = [s["id"] for s in sob.SEED_SPECS]
        self.assertEqual(len(ids), len(set(ids)))
        self.assertEqual(
            Counter(s["difficulty"] for s in sob.SEED_SPECS),
            {"basic": 5, "standard": 5, "advanced": 5, "challenge": 5},
        )
        topics = [s["topic"] for s in sob.SEED_SPECS]
        self.assertEqual(len(topics), len(set(topics)))
        queries = [s["video_query"] for s in sob.SEED_SPECS]
        self.assertEqual(len(queries), len(set(queries)))

        cov_bin = REPO_ROOT / "assets" / "fonts" / "core_coverage.bin"
        cps = None
        if cov_bin.is_file():
            import check_font_coverage as cfc

            cps = cfc.load_coverage_bitmap(cov_bin)

        for s in sob.SEED_SPECS:
            if cps is not None:
                missing_chars: list[str] = []

                def _walk(obj: object) -> None:
                    if isinstance(obj, str):
                        for ch in obj:
                            cp = ord(ch)
                            if cp > 0x7F and cp not in cps and ch not in ("\n", "\r", "\t"):
                                missing_chars.append(f"{ch}({hex(cp)})")
                    elif isinstance(obj, dict):
                        for v in obj.values():
                            _walk(v)
                    elif isinstance(obj, list):
                        for v in obj:
                            _walk(v)

                _walk(s)
                self.assertEqual(missing_chars, [], msg=f"{s['id']} missing glyphs: {missing_chars}")

            manifest = sob._make_manifest(s, section="full")
            dlg = sob._build_dialogue_lines(s)
            self.assertEqual(apg.check(manifest, dlg), [], msg=s["id"])
            self.assertNotIn("schemaVersion", manifest)
            self.assertNotIn("isModule", manifest)
            self.assertEqual(manifest["flow"], sob.DEFAULT_FLOW)
            self.assertEqual(len(manifest["flow"]), 19)

            pa = manifest["partA"]
            wc_a = sob._count_english_words(pa["text"])
            self.assertTrue(95 <= wc_a <= 110, msg=f"{s['id']} partA words={wc_a}")
            self.assertIn(pa["highlightSentence"], pa["text"])
            self.assertNotIn("videoAsset", pa)
            self.assertNotIn("videoUrl", pa)

            pb = manifest["partB"]
            self.assertEqual(pb["dialoguePlayCount"], 1)
            self.assertEqual(pb["vocabLabel"], "参考词汇")
            self.assertTrue(len(pb["vocabHints"]) >= 3)
            self.assertTrue(pb["dialogueTranscript"].strip())
            self.assertEqual(len(pb["threeQuestions"]), 3)
            self.assertEqual(len(pb["fiveAnswers"]), 5)
            for q in pb["threeQuestions"]:
                self.assertEqual(q["replyPlayCount"], 2)
                self.assertEqual(q["replyGapMs"], 5000)
                self.assertNotIn("referenceQuestions", q)
            for q in pb["fiveAnswers"]:
                self.assertEqual(q["questionPlayCount"], 2)
                self.assertEqual(q["questionGapMs"], 5000)
                self.assertFalse(q["includesLeadIn"])
                self.assertNotIn("referenceAnswers", q)

            pc = manifest["partC"]
            wc_c = sob._count_english_words(pc["storyTranscript"])
            self.assertTrue(185 <= wc_c <= 210, msg=f"{s['id']} partC words={wc_c}")
            self.assertEqual(len(pc["keywords"]), 5)
            self.assertTrue(
                all(isinstance(k, dict) and k.get("en") and k.get("zh") for k in pc["keywords"])
            )
            self.assertTrue(pc["sampleAnswer"].strip())
            self.assertNotIn("summaryZh", pc)
            self.assertNotIn("referencePoints", pc)

    def test_make_manifest_derive_keywords_and_dialogue_lines(self) -> None:
        spec = sob.SEED_SPECS[0]
        for sec in ("full", "part_a", "part_b", "part_c"):
            m = sob._make_manifest(spec, section=sec)
            self.assertNotIn("schemaVersion", m)
            self.assertNotIn("isModule", m)
            self.assertEqual(m["section"], sec)
            self.assertEqual(m["flow"], sob.DEFAULT_FLOW)
            self.assertEqual("partA" in m, sec in ("full", "part_a"))
            self.assertEqual("partB" in m, sec in ("full", "part_b"))
            self.assertEqual("partC" in m, sec in ("full", "part_c"))

        kws = sob._derive_keywords(
            "that this solar Solar greenhouse panels electricity water science",
            "fallback",
        )
        self.assertEqual(len(kws), 5)
        self.assertTrue(all(isinstance(k, dict) and "en" in k and "zh" in k for k in kws))
        self.assertEqual(len({k["en"].lower() for k in kws}), 5)
        self.assertNotIn("that", [k["en"].lower() for k in kws])
        self.assertEqual(sob._derive_keywords("to be or", "my-topic"), [{"en": "my-topic", "zh": ""}])
        self.assertEqual(sob._derive_keywords("", ""), [{"en": "story", "zh": ""}])

        dlg = sob._build_dialogue_lines(spec)
        self.assertEqual(len(dlg), len(spec["partB"]["dialogue"]))
        self.assertEqual(set(dlg[0].keys()), {"speaker", "text"})
        transcript = sob._build_dialogue_transcript(dlg)
        self.assertIn("M: ", transcript)
        self.assertIn("W: ", transcript)

    def test_pick_unique_video_dedup_greedily_and_wikimedia_fallback(self) -> None:
        used: set[str] = set()
        fake_res = {
            "source": "pexels",
            "clips": [
                {"url": "https://v.example/1.mp4", "provider": "pexels", "posterUrl": "https://p/1.jpg", "durationSec": 40, "width": 1920, "height": 1080},
                {"url": "https://v.example/2.mp4", "provider": "coverr", "posterUrl": "https://p/2.jpg", "durationSec": 45, "width": 1920, "height": 1080},
            ],
        }
        with (
            mock.patch.object(sob.video_resolver, "resolve_stock_clips", return_value=fake_res),
            mock.patch.object(sob.part_a_video, "_fetch_wikimedia_video_candidates", return_value=[]),
        ):
            r1 = asyncio.run(sob._pick_unique_video("trees", used))
            r2 = asyncio.run(sob._pick_unique_video("trees", used))
            r3 = asyncio.run(sob._pick_unique_video("trees", used))
        self.assertEqual(len(r1["clips"]), 1)
        self.assertEqual(r1["video_url"], "https://v.example/2.mp4")
        self.assertEqual(r1["video_source"], "coverr")
        self.assertEqual(len(r2["clips"]), 1)
        self.assertEqual(r2["video_url"], "https://v.example/1.mp4")
        self.assertEqual(r2["video_source"], "pexels")
        self.assertEqual(r3["video_source"], "gradient_fallback")

        # Wikimedia Tier 3 fallback triggers when stock resolver fails
        wiki_clips = [
            {
                "url": "https://upload.wikimedia.org/clip.webm",
                "source": "wikimedia",
                "duration_sec": 62.0,
                "width": 1280,
                "height": 720,
                "poster_url": "https://upload.wikimedia.org/thumb.jpg",
            }
        ]
        with (
            mock.patch.object(sob.video_resolver, "resolve_stock_clips", side_effect=RuntimeError("boom")),
            mock.patch.object(sob.part_a_video, "_fetch_wikimedia_video_candidates", return_value=wiki_clips),
        ):
            r_wiki = asyncio.run(sob._pick_unique_video("trees", used))
        self.assertEqual(r_wiki["video_source"], "wikimedia")
        self.assertEqual(r_wiki["video_url"], "https://upload.wikimedia.org/clip.webm")

    def test_extract_part_zip_and_staleness_detection(self) -> None:
        spec = sob.SEED_SPECS[0]
        with tempfile.TemporaryDirectory() as td:
            full_zip = Path(td) / "full.zip"
            legacy_zip = Path(td) / "legacy.zip"
            _write_valid_full_zip(full_zip, spec)
            _write_valid_full_zip(legacy_zip, spec, legacy=True)

            self.assertEqual(validate_pack.validate(str(full_zip)), [])
            self.assertTrue(sob._is_pack_up_to_date(full_zip, "full"))
            self.assertFalse(sob._is_pack_up_to_date(legacy_zip, "full"))

            # Coverr-only and empty-video packs must be treated as stale so they rebuild
            coverr_only_zip = Path(td) / "coverr_only.zip"
            _write_valid_full_zip(coverr_only_zip, spec)
            with zipfile.ZipFile(coverr_only_zip, "r") as zin:
                cm = json.loads(zin.read("manifest.json").decode("utf-8"))
                cm["partA"]["videoSource"]["provider"] = "coverr"
                cm["partA"]["videoSource"]["clips"][0]["provider"] = "coverr"
                cm["partA"]["videoSource"]["clips"][0]["url"] = "https://cdn.coverr.co/videos/demo/1080p.mp4"
                data_map = {n: zin.read(n) for n in zin.namelist()}
                data_map["manifest.json"] = json.dumps(cm, ensure_ascii=False).encode("utf-8")
            with zipfile.ZipFile(coverr_only_zip, "w", compression=zipfile.ZIP_DEFLATED) as zout:
                for k, v in data_map.items():
                    zout.writestr(k, v)
            # Coverr is retained as an active first-class video source alongside Vimeo and Europeana
            self.assertTrue(sob._is_pack_up_to_date(coverr_only_zip, "full"))

            empty_vid_zip = Path(td) / "empty_vid.zip"
            _write_valid_full_zip(empty_vid_zip, spec)
            with zipfile.ZipFile(empty_vid_zip, "r") as zin:
                em = json.loads(zin.read("manifest.json").decode("utf-8"))
                em["partA"]["videoSource"]["clips"] = []
                data_map = {n: zin.read(n) for n in zin.namelist()}
                data_map["manifest.json"] = json.dumps(em, ensure_ascii=False).encode("utf-8")
            with zipfile.ZipFile(empty_vid_zip, "w", compression=zipfile.ZIP_DEFLATED) as zout:
                for k, v in data_map.items():
                    zout.writestr(k, v)
            self.assertFalse(sob._is_pack_up_to_date(empty_vid_zip, "full"))

            for sec, prefix in (
                ("part_a", "media/partA/"),
                ("part_b", "media/partB/"),
                ("part_c", "media/partC/"),
            ):
                out_zip = Path(td) / f"{sec}.zip"
                sob._extract_part_zip(full_zip, sec, spec, out_zip)
                self.assertEqual(validate_pack.validate(str(out_zip)), [], msg=sec)
                self.assertTrue(sob._is_pack_up_to_date(out_zip, sec), msg=sec)
                with zipfile.ZipFile(out_zip, "r") as z:
                    media = [n for n in z.namelist() if n.startswith("media/")]
                    self.assertTrue(len(media) > 0)
                    self.assertTrue(all(n.startswith(prefix) for n in media), msg=media)
                    if sec == "part_a":
                        self.assertIn("media/partA/subtitles.srt", z.namelist())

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
                        "provider": "pexels",
                        "mode": "clip_playlist",
                        "hasAudioTrack": False,
                        "durationMs": 58000,
                        "clips": [
                            {
                                "url": "https://videos.example/1.mp4",
                                "kind": "video",
                                "startMs": 0,
                                "endMs": 58000,
                                "provider": "pexels",
                            }
                        ],
                    },
                    "subtitles": [{"startMs": 0, "endMs": 3000, "text": "Sample cue."}],
                    "duration_sec": 58.0,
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
                self.assertEqual(len(manifest1["items"]), 80)
                self.assertEqual(calls["tts"], 20)

                # Verify SRT was written into full & part_a ZIPs
                with zipfile.ZipFile(out_dir / "full" / "bank-001.zip", "r") as z:
                    self.assertIn("media/partA/subtitles.srt", z.namelist())
                with zipfile.ZipFile(out_dir / "part_a" / "bank-001-part_a.zip", "r") as z:
                    self.assertIn("media/partA/subtitles.srt", z.namelist())

                # Second run without force skips all existing up-to-date entries
                manifest2 = asyncio.run(sob.seed_bank(out_dir, force=False))
                self.assertEqual(len(manifest2["items"]), 80)
                self.assertEqual(calls["tts"], 20)

    def test_sync_bank_to_catalog_upgrades_local_to_r2_and_is_idempotent(self) -> None:
        class _FakeR2:
            def __init__(self, configured: bool) -> None:
                self._configured = configured
                self.uploaded: list[str] = []

            def is_configured(self) -> bool:
                return self._configured

            def upload_bytes(self, key: str, _data: bytes, **_kwargs):
                self.uploaded.append(key)
                return {"ok": True, "key": key, "publicUrl": f"https://dl.example.com/{key}"}

            def delete_object(self, _key: str, **_kwargs) -> bool:
                return True

        with tempfile.TemporaryDirectory() as td:
            data_dir = Path(td) / "data"
            out_dir = data_dir / "online_bank"
            bank = sob.online_bank.OnlineBankManager(out_dir)
            items = []
            for spec in sob.SEED_SPECS:
                sid = spec["id"]
                full_zip = out_dir / "full" / f"{sid}.zip"
                _write_valid_full_zip(full_zip, spec)
                items.append(
                    {
                        "id": sid,
                        "title": spec["title"],
                        "kind": "full",
                        "section": "all",
                        "filename": f"{sid}.zip",
                        "topic": spec["topic"],
                        "poster_url": f"https://img.example/{sid}.jpg",
                        "video_url": f"https://vid.example/{sid}.mp4",
                        "created_at": "2026-12-30",
                    }
                )
                for sec in ("part_a", "part_b", "part_c"):
                    pzip = out_dir / sec / f"{sid}-{sec}.zip"
                    sob._extract_part_zip(full_zip, sec, spec, pzip)
                    items.append(
                        {
                            "id": f"{sid}-{sec}",
                            "title": f"{spec['title']} · {sec}",
                            "kind": sec,
                            "section": sec,
                            "filename": f"{sid}-{sec}.zip",
                            "topic": spec["topic"],
                            "poster_url": f"https://img.example/{sid}.jpg" if sec == "part_a" else "",
                            "video_url": f"https://vid.example/{sid}.mp4" if sec == "part_a" else "",
                            "created_at": "2026-12-30",
                        }
                    )
            bank.save_manifest({"version": 1, "items": items})

            r2_off = _FakeR2(configured=False)
            s1 = sob.sync_bank_to_catalog(out_dir, data_dir, r2_client=r2_off)
            self.assertEqual(s1, {"total": 80, "synced": 80, "r2_count": 0, "local_count": 80, "r2_configured": False})

            r2_on = _FakeR2(configured=True)
            s2 = sob.sync_bank_to_catalog(out_dir, data_dir, r2_client=r2_on)
            self.assertEqual(s2, {"total": 80, "synced": 80, "r2_count": 80, "local_count": 0, "r2_configured": True})
            self.assertEqual(len(r2_on.uploaded), 80)
            self.assertTrue(any(k.endswith("bank-001.zip") for k in r2_on.uploaded))
            for sec in ("part_a", "part_b", "part_c"):
                self.assertTrue(any(k.endswith(f"bank-001-{sec}.zip") for k in r2_on.uploaded))

            # Repeat call without force is idempotent (0 re-uploads)
            s3 = sob.sync_bank_to_catalog(out_dir, data_dir, r2_client=r2_on)
            self.assertEqual(s3, {"total": 80, "synced": 0, "r2_count": 80, "local_count": 0, "r2_configured": True})
            self.assertEqual(len(r2_on.uploaded), 80)

    def test_seed_bank_rotates_preferred_provider_and_pick_falls_back(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            out_dir = Path(td) / "bank"
            seen_prefs: list[str | None] = []

            async def _fake_pick(query, used_urls, preferred_provider=None):
                seen_prefs.append(preferred_provider)
                u = f"https://videos.example/{preferred_provider}-{len(used_urls) + 1}.mp4"
                used_urls.add(u)
                return {
                    "clips": [],
                    "video_source": preferred_provider or "stock",
                    "video_url": u,
                    "poster_url": "",
                    "source_label": (preferred_provider or "stock").capitalize(),
                }

            async def _fake_part_a(part_a_text, out_dir, prefetched=None):
                Path(out_dir).mkdir(parents=True, exist_ok=True)
                audio = Path(out_dir) / "audio.mp3"
                audio.write_bytes(b"\x42" * 2048)
                return {
                    "audio_path": str(audio),
                    "video_source": {"provider": "stock_playlist", "mode": "clip_playlist", "hasAudioTrack": False, "durationMs": 58000, "clips": []},
                    "subtitles": [{"startMs": 0, "endMs": 3000, "text": "Sample cue."}],
                    "duration_sec": 58.0,
                }

            async def _fake_tts_pack(work_dir, staged_dir, topic):
                m = json.loads((Path(work_dir) / "manifest.json").read_text(encoding="utf-8"))
                zp = Path(staged_dir) / f"{m['id']}.zip"
                spec = next(s for s in sob.SEED_SPECS if s["id"] == m["id"])
                _write_valid_full_zip(zp, spec)
                return zp

            with (
                mock.patch.object(sob.part_a_video, "configured_stock_providers", return_value=["vimeo", "europeana", "coverr"]),
                mock.patch.object(sob, "_pick_unique_video", side_effect=_fake_pick),
                mock.patch.object(sob.part_a_video, "build_part_a_audio_and_playlist", side_effect=_fake_part_a),
                mock.patch.object(sob, "_run_tts_pack", side_effect=_fake_tts_pack),
            ):
                manifest_c = asyncio.run(sob.seed_bank(out_dir, force=True, concurrency=2))

            self.assertEqual(len(manifest_c["items"]), 80)
            self.assertEqual(seen_prefs, [["vimeo", "europeana", "coverr"][i % 3] for i in range(20)])
            full_video_urls = [it["video_url"] for it in manifest_c["items"] if it["kind"] == "full"]
            self.assertEqual(len(full_video_urls), 20)
            self.assertEqual(len(set(full_video_urls)), 20)

        calls: list[str | None] = []

        async def _fake_resolve(query, count=8, min_duration=20.0, preferred_provider=None):
            calls.append(preferred_provider)
            if preferred_provider == "coverr":
                return {
                    "source": "coverr",
                    "clips": [
                        {"url": "https://v.example/c1.mp4", "provider": "coverr", "durationSec": 20, "width": 1920, "height": 1080}
                    ],
                }
            return {
                "source": "vimeo",
                "clips": [
                    {"url": "https://v.example/v1.mp4", "provider": "vimeo", "durationSec": 45, "width": 1920, "height": 1080}
                ],
            }

        with (
            mock.patch.object(sob.video_resolver, "resolve_stock_clips", side_effect=_fake_resolve),
            mock.patch.object(sob.part_a_video, "_fetch_wikimedia_video_candidates", return_value=[]),
        ):
            picked = asyncio.run(sob._pick_unique_video("forest", set(), preferred_provider="coverr"))

        self.assertEqual(calls, ["coverr", None])
        self.assertEqual(picked["video_source"], "stock_playlist")
        self.assertEqual(len(picked["clips"]), 2)

    def test_pick_unique_video_skips_vimeo_embed_when_direct_mp4_available(self) -> None:
        async def _resolve_prefer_direct(query, count=8, min_duration=20.0, preferred_provider=None):
            if preferred_provider == "vimeo":
                return {
                    "source": "vimeo",
                    "clips": [
                        {
                            "url": "https://player.vimeo.com/video/555?dnt=1",
                            "embedUrl": "https://player.vimeo.com/video/555?dnt=1",
                            "kind": "vimeo_embed",
                            "provider": "vimeo",
                            "durationSec": 62,
                            "width": 1920,
                            "height": 1080,
                        }
                    ],
                }
            return {
                "source": "coverr",
                "clips": [
                    {
                        "url": "https://cdn.coverr.co/videos/direct-60/1080p.mp4",
                        "kind": "video",
                        "provider": "coverr",
                        "durationSec": 60,
                        "width": 1920,
                        "height": 1080,
                    }
                ],
            }

        with (
            mock.patch.object(sob.video_resolver, "resolve_stock_clips", side_effect=_resolve_prefer_direct),
            mock.patch.object(sob.part_a_video, "_fetch_wikimedia_video_candidates", return_value=[]),
        ):
            picked = asyncio.run(sob._pick_unique_video("ocean", set(), preferred_provider="vimeo"))
        self.assertEqual(picked["video_source"], "coverr")
        self.assertEqual(picked["clips"][0]["kind"], "video")

        async def _resolve_only_embed(query, count=8, min_duration=20.0, preferred_provider=None):
            return {
                "source": "vimeo",
                "clips": [
                    {
                        "url": "https://player.vimeo.com/video/777?dnt=1",
                        "embedUrl": "https://player.vimeo.com/video/777?dnt=1",
                        "kind": "vimeo_embed",
                        "provider": "vimeo",
                        "durationSec": 64,
                        "width": 1920,
                        "height": 1080,
                    }
                ],
            }

        with (
            mock.patch.object(sob.video_resolver, "resolve_stock_clips", side_effect=_resolve_only_embed),
            mock.patch.object(sob.part_a_video, "_fetch_wikimedia_video_candidates", return_value=[]),
        ):
            picked_emb = asyncio.run(sob._pick_unique_video("ocean", set(), preferred_provider="vimeo"))
        self.assertEqual(picked_emb["video_source"], "vimeo")
        self.assertEqual(picked_emb["clips"][0]["kind"], "vimeo_embed")

    def test_is_pack_up_to_date_rejects_old_partb_playcount(self) -> None:
        spec = sob.SEED_SPECS[0]
        with tempfile.TemporaryDirectory() as td:
            zp = Path(td) / "bank-001.zip"
            _write_valid_full_zip(zp, spec)
            self.assertTrue(sob._is_pack_up_to_date(zp, "full"))

            with zipfile.ZipFile(zp, "r") as zin:
                m = json.loads(zin.read("manifest.json").decode("utf-8"))
                files = {info.filename: zin.read(info.filename) for info in zin.infolist() if info.filename != "manifest.json"}
            m["partB"]["fiveAnswers"][0]["questionPlayCount"] = 1
            with zipfile.ZipFile(zp, "w", compression=zipfile.ZIP_DEFLATED) as zout:
                zout.writestr("manifest.json", json.dumps(m, ensure_ascii=False).encode("utf-8"))
                for name, data in files.items():
                    zout.writestr(name, data)
            self.assertFalse(sob._is_pack_up_to_date(zp, "full"))

    def test_seed_bank_upgrades_manifest_in_place_without_tts_rebuild(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            out_dir = Path(td) / "bank"
            bank = sob.online_bank.OnlineBankManager(out_dir)
            stale_items = []
            for spec in sob.SEED_SPECS:
                sid = spec["id"]
                full_zip = out_dir / "full" / f"{sid}.zip"
                _write_valid_full_zip(full_zip, spec, legacy=True)
                with zipfile.ZipFile(full_zip, "r") as zin:
                    m = json.loads(zin.read("manifest.json").decode("utf-8"))
                    files = {
                        info.filename: zin.read(info.filename)
                        for info in zin.infolist()
                        if info.filename != "manifest.json"
                    }
                m["flow"].pop("partBAnsGapMs", None)
                m["flow"]["partBAnsPlayCount"] = 1
                m["partB"]["fiveAnswers"][0]["questionPlayCount"] = 1
                with zipfile.ZipFile(full_zip, "w", compression=zipfile.ZIP_DEFLATED) as zout:
                    zout.writestr("manifest.json", json.dumps(m, ensure_ascii=False).encode("utf-8"))
                    for name, data in files.items():
                        zout.writestr(name, data)
                stale_items.append(
                    {
                        "id": sid,
                        "title": spec["title"],
                        "kind": "full",
                        "section": "all",
                        "filename": f"{sid}.zip",
                        "topic": spec["topic"],
                        "difficulty": spec["difficulty"],
                        "difficulty_label": spec["difficulty_label"],
                        "source_label": "Pexels",
                        "poster_url": f"https://img.example/{sid}.jpg",
                        "video_url": f"https://videos.pexels.com/video-files/1/{sid}-hd.mp4",
                        "created_at": "2026-12-30",
                    }
                )
            bank.save_manifest({"version": 1, "items": stale_items})

            calls = {"video": 0, "part_a": 0, "tts": 0}

            async def _fail_pick(*_args, **_kwargs):
                calls["video"] += 1
                raise AssertionError("_pick_unique_video should not be called on in-place upgrade")

            async def _fail_part_a(*_args, **_kwargs):
                calls["part_a"] += 1
                raise AssertionError("build_part_a_audio_and_playlist should not be called on in-place upgrade")

            async def _fail_tts(*_args, **_kwargs):
                calls["tts"] += 1
                raise AssertionError("_run_tts_pack should not be called on in-place upgrade")

            with (
                mock.patch.object(sob, "_pick_unique_video", side_effect=_fail_pick),
                mock.patch.object(sob.part_a_video, "build_part_a_audio_and_playlist", side_effect=_fail_part_a),
                mock.patch.object(sob, "_run_tts_pack", side_effect=_fail_tts),
            ):
                upgraded_m = asyncio.run(sob.seed_bank(out_dir, force=False))

            self.assertEqual(calls, {"video": 0, "part_a": 0, "tts": 0})
            self.assertEqual(len(upgraded_m["items"]), 80)
            for spec in sob.SEED_SPECS:
                sid = spec["id"]
                fzip = out_dir / "full" / f"{sid}.zip"
                self.assertEqual(validate_pack.validate(str(fzip)), [], msg=sid)
                self.assertTrue(sob._is_pack_up_to_date(fzip, "full"), msg=sid)
                for sec in ("part_a", "part_b", "part_c"):
                    pzip = out_dir / sec / f"{sid}-{sec}.zip"
                    self.assertEqual(validate_pack.validate(str(pzip)), [], msg=f"{sid}-{sec}")
                    self.assertTrue(sob._is_pack_up_to_date(pzip, sec), msg=f"{sid}-{sec}")

            # Mutating audio-driving text must force a real TTS+video rebuild for that exam only.
            b1_zip = out_dir / "full" / "bank-001.zip"
            with zipfile.ZipFile(b1_zip, "r") as zin:
                b1_m = json.loads(zin.read("manifest.json").decode("utf-8"))
                b1_files = {
                    info.filename: zin.read(info.filename)
                    for info in zin.infolist()
                    if info.filename != "manifest.json"
                }
            b1_m["schemaVersion"] = 2
            b1_m["partA"]["text"] = "Completely different passage text requiring fresh TTS audio."
            with zipfile.ZipFile(b1_zip, "w", compression=zipfile.ZIP_DEFLATED) as zout:
                zout.writestr("manifest.json", json.dumps(b1_m, ensure_ascii=False).encode("utf-8"))
                for name, data in b1_files.items():
                    zout.writestr(name, data)

            rebuild_calls = {"video": 0, "tts": 0}

            async def _fake_pick(query, used_urls, preferred_provider=None):
                rebuild_calls["video"] += 1
                u = f"https://videos.example/rebuilt-{rebuild_calls['video']}.mp4"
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
                        "provider": "pexels",
                        "mode": "clip_playlist",
                        "hasAudioTrack": False,
                        "durationMs": 58000,
                        "clips": [
                            {
                                "url": "https://videos.example/rebuilt-1.mp4",
                                "kind": "video",
                                "startMs": 0,
                                "endMs": 58000,
                                "provider": "pexels",
                            }
                        ],
                    },
                    "subtitles": [{"startMs": 0, "endMs": 3000, "text": "Sample cue."}],
                    "duration_sec": 58.0,
                }

            async def _fake_tts_pack(work_dir, staged_dir, topic):
                rebuild_calls["tts"] += 1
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
                rebuilt_m = asyncio.run(sob.seed_bank(out_dir, force=False))

            self.assertEqual(rebuild_calls, {"video": 1, "tts": 1})
            self.assertEqual(len(rebuilt_m["items"]), 80)

    def test_sync_prune_local_after_r2_skips_tts_rebuild_on_rescan(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            data_dir = root / "data"
            out_dir = data_dir / "online_bank"
            bank = sob.online_bank.OnlineBankManager(out_dir)
            items = []
            for spec in sob.SEED_SPECS:
                sid = spec["id"]
                fzip = out_dir / "full" / f"{sid}.zip"
                _write_valid_full_zip(fzip, spec)
                base_meta = {
                    "topic": spec["topic"],
                    "difficulty": spec["difficulty"],
                    "difficulty_label": spec["difficulty_label"],
                    "source_label": "Pexels",
                    "created_at": "2026-12-31",
                }
                items.append({"id": sid, "title": spec["title"], "kind": "full", "section": "all", "filename": f"{sid}.zip", **base_meta})
                for sec in ("part_a", "part_b", "part_c"):
                    pzip = out_dir / sec / f"{sid}-{sec}.zip"
                    sob._extract_part_zip(fzip, sec, spec, pzip)
                    items.append({"id": f"{sid}-{sec}", "title": f"{spec['topic']} · {sec}", "kind": sec, "section": sec, "filename": f"{sid}-{sec}.zip", **base_meta})
            bank.save_manifest({"version": 1, "items": items})

            class _FakeR2:
                def __init__(self):
                    self.uploaded = []

                def is_configured(self):
                    return True

                def upload_bytes(self, key, data, content_type="application/zip"):
                    self.uploaded.append((key, len(data)))
                    return {"ok": True, "key": key, "publicUrl": f"https://r2.example.com/{key}"}

                def delete_object(self, key):
                    return True

            fake_r2 = _FakeR2()
            summary = sob.sync_bank_to_catalog(
                out_dir,
                data_dir,
                r2_client=fake_r2,
                prune_local_after_r2=True,
            )
            self.assertEqual(summary["total"], 80)
            self.assertEqual(summary["r2_count"], 80)
            self.assertEqual(summary["local_count"], 0)
            self.assertEqual(len(fake_r2.uploaded), 80)
            # All local ZIPs must have been deleted
            remaining_zips = list(out_dir.rglob("*.zip"))
            self.assertEqual(remaining_zips, [])
            # Manifest records r2_key & schema_version
            m_after = bank._load_manifest_locked()
            self.assertTrue(all(x.get("r2_key") and int(x.get("schema_version") or 0) >= sob.BANK_PACK_SCHEMA_VERSION for x in m_after["items"]))

            # Repeat seed_bank must skip all 20 specs without calling TTS/video!
            with (
                mock.patch.object(sob, "_pick_unique_video", side_effect=AssertionError("must not rebuild video")),
                mock.patch.object(sob.part_a_video, "build_part_a_audio_and_playlist", side_effect=AssertionError("must not rebuild partA")),
                mock.patch.object(sob, "_run_tts_pack", side_effect=AssertionError("must not rebuild TTS")),
            ):
                res = asyncio.run(sob.seed_bank(out_dir, force=False, catalog_dir=data_dir))
            self.assertEqual(len(res["items"]), 80)

            # Repeat sync_bank_to_catalog stays accurate with zero local ZIPs
            summary2 = sob.sync_bank_to_catalog(
                out_dir,
                data_dir,
                r2_client=fake_r2,
                prune_local_after_r2=True,
            )
            self.assertEqual(summary2["total"], 80)
            self.assertEqual(summary2["r2_count"], 80)
            self.assertEqual(summary2["synced"], 0)

    def test_run_tts_pack_timeout_kills_subprocess_and_raises(self) -> None:
        class _HangingProc:
            def __init__(self) -> None:
                self.returncode = None
                self.terminated = False
                self.killed = False
                self.calls = 0

            async def communicate(self):
                self.calls += 1
                if self.calls == 1:
                    await asyncio.sleep(5.0)
                    return (b"", None)
                return (b"terminated", None)

            def terminate(self) -> None:
                self.terminated = True
                self.returncode = -15

            def kill(self) -> None:
                self.killed = True
                self.returncode = -9

        fake_proc = _HangingProc()

        async def _fake_exec(*_args, **_kwargs):
            return fake_proc

        with tempfile.TemporaryDirectory() as td:
            work_dir = Path(td) / "work"
            staged_dir = Path(td) / "staged"
            work_dir.mkdir()
            staged_dir.mkdir()
            with mock.patch.object(sob.asyncio, "create_subprocess_exec", side_effect=_fake_exec):
                with self.assertRaises(RuntimeError) as ctx:
                    asyncio.run(
                        sob._run_tts_pack(work_dir, staged_dir, "timeout-topic", timeout_sec=0.05)
                    )
        self.assertIn("timed out", str(ctx.exception))
        self.assertIn("timeout-topic", str(ctx.exception))
        self.assertTrue(fake_proc.terminated)

    def test_seed_bank_phase2_emits_built_progress_lines(self) -> None:
        import contextlib
        import io

        spec = sob.SEED_SPECS[0]
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            out_dir = root / "online_bank"
            buf = io.StringIO()

            async def _fake_pick(query, used_urls, preferred_provider=None):
                u = f"https://videos.example/{len(used_urls) + 1}.mp4"
                used_urls.add(u)
                return {
                    "clips": [],
                    "video_source": "pexels",
                    "video_url": u,
                    "poster_url": "",
                    "source_label": "Pexels",
                }

            async def _fake_part_a(part_a_text, out_dir, prefetched):
                out_dir.mkdir(parents=True, exist_ok=True)
                mp3 = out_dir / "audio.mp3"
                mp3.write_bytes(b"\x42" * 2048)
                return {
                    "audio_path": mp3,
                    "duration_sec": 58.0,
                    "video_source": {
                        "provider": "pexels",
                        "mode": "clip_playlist",
                        "hasAudioTrack": False,
                        "durationMs": 58000,
                        "clips": [
                            {
                                "url": prefetched["video_url"],
                                "kind": "video",
                                "startMs": 0,
                                "endMs": 58000,
                                "provider": "pexels",
                                "durationSec": 60.0,
                                "width": 1920,
                                "height": 1080,
                            }
                        ],
                    },
                    "subtitles": [{"startMs": 0, "endMs": 4000, "text": "First sentence."}],
                }

            async def _fake_tts_pack(work_dir, staged_dir, topic):
                m = json.loads((work_dir / "manifest.json").read_text(encoding="utf-8"))
                zp = staged_dir / f"{m['id']}.zip"
                _write_valid_full_zip(zp, spec)
                return zp

            with (
                mock.patch.object(sob, "SEED_SPECS", [spec]),
                mock.patch.object(sob, "_pick_unique_video", side_effect=_fake_pick),
                mock.patch.object(sob.part_a_video, "build_part_a_audio_and_playlist", side_effect=_fake_part_a),
                mock.patch.object(sob, "_run_tts_pack", side_effect=_fake_tts_pack),
                contextlib.redirect_stdout(buf),
            ):
                asyncio.run(sob.seed_bank(out_dir, force=True, concurrency=1))

            out = buf.getvalue()
            self.assertIn(f"[seed_online_bank] packaging {spec['id']} ({spec['topic']}) ...", out)
            self.assertIn(f"[seed_online_bank] built {spec['id']} (1/1) in ", out)


if __name__ == "__main__":
    unittest.main()
