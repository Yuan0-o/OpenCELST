#!/usr/bin/env python3
"""Unit tests for server/part_a_video.py pure helpers, ranking, playlist assembly, and rotator."""
from __future__ import annotations

import asyncio
import os
import sys
import tempfile
import types
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from server import part_a_video as pav


class PartAVideoUnitTests(unittest.TestCase):
    def tearDown(self) -> None:
        pav.reset_stock_rotators()

    def test_voice_and_api_key_resolvers(self) -> None:
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("PARTA_VOICE", None)
            self.assertEqual(pav.resolve_part_a_voice(), pav.PARTA_VOICE_MALE)
            self.assertIn("edge_tts", pav.active_voice_engine())

        with mock.patch.dict(os.environ, {"PARTA_VOICE": "female"}):
            self.assertEqual(pav.resolve_part_a_voice(), pav.PARTA_VOICES["female"])

        with mock.patch.dict(os.environ, {"PARTA_VOICE": "en-AU-WilliamNeural"}):
            self.assertEqual(pav.resolve_part_a_voice(), "en-AU-WilliamNeural")

        self.assertEqual(pav._normalize_api_key("  Bearer abc123  "), "abc123")
        self.assertEqual(pav._normalize_coverr_key("bearer xyz"), "xyz")

        env = {
            "PEXELS_API_KEY": "Bearer k1",
            "PEXELS_API_KEY_10": "k10",
            "PEXELS_API_KEY_2": "k2",
            "PEXELS_API_KEYS": "k2, Bearer k3; k4\nk1",
        }
        self.assertEqual(pav.resolve_pexels_keys(env), ["k1", "k2", "k10", "k3", "k4"])
        self.assertEqual(pav.resolve_pixabay_keys({"PIXABAY_API_KEY": "px1"}), ["px1"])
        self.assertEqual(pav.resolve_coverr_keys({"COVERR_API_KEY": "cv1"}), ["cv1"])
        self.assertEqual(pav.resolve_europeana_keys({"EUROPEANA_API_KEY": "eu1"}), ["eu1"])
        self.assertEqual(
            pav.resolve_vimeo_tokens(
                {
                    "VIMEO_ACCESS_TOKEN": "t1",
                    "VIMEO_TOKEN": "t2",
                    "VIMEO_ACCESS_TOKEN_2": "t3",
                    "VIMEO_ACCESS_TOKENS": "t3, t4 t1",
                }
            ),
            ["t1", "t2", "t3", "t4"],
        )

    def test_min_clip_sec_provider_order_and_active_source(self) -> None:
        self.assertEqual(pav._resolve_min_long_clip_sec({}), pav.PARTA_MIN_LONG_CLIP_SEC)
        self.assertEqual(pav._resolve_min_long_clip_sec({"PARTA_MIN_CLIP_SEC": "bad"}), pav.PARTA_MIN_LONG_CLIP_SEC)
        self.assertEqual(pav._resolve_min_long_clip_sec({"PARTA_MIN_CLIP_SEC": "5"}), 15.0)
        self.assertEqual(pav._resolve_min_long_clip_sec({"PARTA_MIN_CLIP_SEC": "999"}), 120.0)
        self.assertEqual(pav._resolve_min_long_clip_sec({"PARTA_MIN_CLIP_SEC": "48"}), 48.0)

        self.assertEqual(pav._resolve_stock_provider_order({}), list(pav.DEFAULT_STOCK_PROVIDER_ORDER))
        self.assertEqual(
            pav._resolve_stock_provider_order({"PARTA_VIDEO_PROVIDER_ORDER": "coverr, unknown, pexels, coverr"}),
            ["coverr", "pexels"],
        )
        self.assertEqual(
            pav._resolve_stock_provider_order({"PARTA_VIDEO_PROVIDER_ORDER": "invalid_only"}),
            list(pav.DEFAULT_STOCK_PROVIDER_ORDER),
        )

        with mock.patch.dict(
            os.environ,
            {
                "PARTA_VIDEO_PROVIDER_ORDER": "pexels,coverr",
                "PEXELS_API_KEY": "p1",
                "PEXELS_API_KEY_2": "p2",
                "COVERR_API_KEY": "c1",
            },
            clear=True,
        ):
            src = pav.active_video_source()
        self.assertEqual(src, "pexels x2 -> coverr -> wikimedia_video_free")
        self.assertEqual(pav.DEFAULT_STOCK_PROVIDER_ORDER[-1], "coverr")
        self.assertEqual(
            pav.DEFAULT_STOCK_PROVIDER_ORDER,
            ("vimeo", "europeana", "pexels", "pixabay", "coverr"),
        )

    def test_numeric_url_rate_limit_and_stream_helpers(self) -> None:
        self.assertEqual(pav._safe_float("12.5"), 12.5)
        self.assertEqual(pav._safe_float("bad", 3.0), 3.0)
        self.assertEqual(pav._safe_float(float("nan"), 7.0), 7.0)
        self.assertEqual(pav._safe_float(float("inf"), 9.0), 9.0)
        self.assertEqual(pav._safe_int("12.6"), 13)
        self.assertEqual(pav._safe_int("nope", -1), -1)
        self.assertEqual(pav._normalize_media_url("//cdn.example.com/a.mp4"), "https://cdn.example.com/a.mp4")
        self.assertEqual(pav._normalize_media_url("https://a.test/v.mp4"), "https://a.test/v.mp4")

        resp_429 = SimpleNamespace(status_code=429, text="", headers={"Retry-After": "12"})
        resp_body_rl = SimpleNamespace(status_code=403, text="rate limit exceeded", headers={"retry-after": "0"})
        resp_ok = SimpleNamespace(status_code=200, text="ok", headers={})
        self.assertTrue(pav._is_coverr_rate_limit(429, resp_429))
        self.assertTrue(pav._is_coverr_rate_limit(403, resp_body_rl))
        self.assertFalse(pav._is_coverr_rate_limit(200, resp_ok))
        self.assertEqual(pav._parse_retry_after_sec(resp_429), 12.0)
        self.assertIsNone(pav._parse_retry_after_sec(resp_body_rl))
        self.assertEqual(pav._parse_retry_after_sec(SimpleNamespace(headers={"Retry-After": "99999"})), 3600.0)
        self.assertIsNone(pav._parse_retry_after_sec(SimpleNamespace(headers={"Retry-After": "not-a-num"})))

        self.assertTrue(pav._is_hd_landscape(1920, 1080))
        self.assertFalse(pav._is_hd_landscape(720, 1280))
        self.assertFalse(pav._is_hd_landscape(640, 360))
        self.assertLess(pav._hd_stream_rank(1080, 1920), pav._hd_stream_rank(720, 1280))
        self.assertLess(pav._hd_stream_rank(720, 1280), pav._hd_stream_rank(2160, 3840))

        fb = pav._pick_lower_fallback(
            hd_streams=[(0, 1920, 1080, "https://v/1080"), (1, 1280, 720, "https://v/720")],
            lower_streams=[(480, "https://v/480")],
            primary_url="https://v/1080",
            primary_w=1920,
            primary_h=1080,
        )
        self.assertEqual(fb, "https://v/720")
        fb_low = pav._pick_lower_fallback(
            hd_streams=[(0, 1280, 720, "https://v/720")],
            lower_streams=[(360, "https://v/360"), (480, "https://v/480")],
            primary_url="https://v/720",
            primary_w=1280,
            primary_h=720,
        )
        self.assertEqual(fb_low, "https://v/480")
        self.assertIsNone(
            pav._pick_lower_fallback([(0, 1280, 720, "https://v/720")], [], "https://v/720", 1280, 720)
        )

    def test_ranking_covering_text_and_timeline(self) -> None:
        cands = [
            {"source": "pexels", "asset_id": "1", "kind": "video", "url": "https://a/1", "duration_sec": 60},
            {"source": "pexels", "asset_id": "2", "kind": "video", "url": "https://a/2", "duration_sec": 48},
            {"source": "pexels", "asset_id": "3", "kind": "video", "url": "https://a/3", "duration_sec": 20},
            {"source": "pexels", "asset_id": "img", "kind": "image", "url": "https://a/img", "duration_sec": 60},
            {"source": "pexels", "asset_id": "short", "kind": "video", "url": "https://a/short", "duration_sec": 5},
        ]
        ranked = pav._rank_long_candidates(cands, min_duration=15.0, max_duration=180.0)
        self.assertEqual([c["asset_id"] for c in ranked], ["1", "2", "3"])

        covered = pav._select_cover_clips(cands, target_sec=60.0, max_clips=4)
        self.assertEqual(len(covered), 1)
        self.assertEqual(covered[0]["asset_id"], "1")

        # Duplicate assets should be deduplicated
        dups = [
            {"source": "pexels", "asset_id": "x", "kind": "video", "url": "https://a/x", "duration_sec": 30},
            {"source": "pexels", "asset_id": "x", "kind": "video", "url": "https://a/x", "duration_sec": 30},
            {"source": "pexels", "asset_id": "y", "kind": "video", "url": "https://a/y", "duration_sec": 35},
        ]
        picked_dups = pav._select_cover_clips(dups, target_sec=60.0, max_clips=4)
        self.assertEqual({c["asset_id"] for c in picked_dups}, {"x", "y"})

        self.assertEqual(pav.split_sentences(""), [])
        sents = pav.split_sentences("Hi! This is a peaceful morning by the lake. Birds sing softly.")
        self.assertTrue(len(sents) >= 2)
        self.assertEqual(pav.extract_scene_query("The sun shines on the green forest river."), "sun shines green")
        self.assertEqual(pav.extract_scene_query("the and for", fallback="city park"), "city park")

        empty_tl = pav.plan_timeline([])
        self.assertEqual(empty_tl["slots"], [])
        tl = pav.plan_timeline([10.0, 12.0, 11.0, 9.0, 10.0], target_sec=60.0, min_sec=58.0, max_sec=62.0)
        self.assertEqual(len(tl["slots"]), 5)
        self.assertGreaterEqual(tl["total_sec"], 50.0)
        self.assertLessEqual(tl["total_sec"], 65.0)

    def test_assemble_clip_playlist_source_gapless(self) -> None:
        empty = pav.assemble_clip_playlist_source([], [], 60.0)
        self.assertEqual(empty["clips"], [])
        self.assertEqual(empty["provider"], "stock_playlist")

        single = pav.assemble_clip_playlist_source(
            [],
            [
                {
                    "source": "pexels",
                    "asset_id": "p1",
                    "kind": "video",
                    "url": "https://v/p1.mp4",
                    "fallback_url": "https://v/p1_sd.mp4",
                    "poster_url": "https://v/p1.jpg",
                    "title": "Forest",
                    "duration_sec": 65.0,
                    "width": 1920,
                    "height": 1080,
                }
            ],
            60.0,
        )
        self.assertEqual(single["provider"], "pexels")
        self.assertEqual(len(single["clips"]), 1)
        self.assertEqual(single["clips"][0]["startMs"], 0)
        self.assertEqual(single["clips"][0]["endMs"], 60000)
        self.assertEqual(single["clips"][0]["fallbackUrl"], "https://v/p1_sd.mp4")

        multi = pav.assemble_clip_playlist_source(
            [],
            [
                {"source": "pexels", "asset_id": "m1", "kind": "video", "url": "https://v/1.mp4", "duration_sec": 20.0},
                {"source": "coverr", "asset_id": "m2", "kind": "video", "url": "https://v/2.mp4", "duration_sec": 25.0},
                {"source": "pixabay", "asset_id": "m3", "kind": "video", "url": "https://v/3.mp4", "duration_sec": 25.0},
            ],
            60.0,
        )
        self.assertEqual(multi["provider"], "stock_playlist")
        clips = multi["clips"]
        self.assertEqual(len(clips), 3)
        self.assertEqual(clips[0]["startMs"], 0)
        self.assertEqual(clips[-1]["endMs"], 60000)
        for a, b in zip(clips, clips[1:]):
            self.assertEqual(a["endMs"], b["startMs"])

    def test_rotator_cooldown_and_reset(self) -> None:
        rot = pav.CoverrKeyRotator(cooldown_sec=30.0)
        self.assertEqual(rot.ordered_keys([], now=100.0), [])
        self.assertEqual(rot.ordered_keys(["k1", "k2"], now=100.0), ["k1", "k2"])
        self.assertEqual(rot.ordered_keys(["k1", "k2"], now=101.0), ["k2", "k1"])
        rot.mark_cooldown("k1", cooldown_sec=10.0, now=100.0)
        self.assertTrue(rot.is_cooling_down("k1", now=105.0))
        self.assertFalse(rot.is_cooling_down("k1", now=111.0))
        self.assertEqual(rot.ordered_keys(["k1", "k2"], now=105.0), ["k2"])
        rot.reset()
        self.assertFalse(rot.is_cooling_down("k1", now=105.0))

    def test_assemble_clip_playlist_splices_48s_and_25s_and_allows_6_clips(self) -> None:
        two = pav.assemble_clip_playlist_source(
            [],
            [
                {"source": "pexels", "asset_id": "a1", "kind": "video", "url": "https://v/a1.mp4", "duration_sec": 48.0},
                {"source": "pexels", "asset_id": "a2", "kind": "video", "url": "https://v/a2.mp4", "duration_sec": 25.0},
            ],
            60.0,
        )
        self.assertEqual(len(two["clips"]), 2)
        self.assertEqual(two["clips"][0]["startMs"], 0)
        self.assertEqual(two["clips"][0]["endMs"], two["clips"][1]["startMs"])
        self.assertEqual(two["clips"][1]["endMs"], 60000)

        six_in = [
            {"source": "coverr", "asset_id": f"c{i}", "kind": "video", "url": f"https://v/{i}.mp4", "duration_sec": 11.0}
            for i in range(6)
        ]
        six = pav.assemble_clip_playlist_source([], six_in, 60.0)
        self.assertEqual(len(six["clips"]), 6)
        self.assertEqual(six["clips"][0]["startMs"], 0)
        self.assertEqual(six["clips"][-1]["endMs"], 60000)
        for a, b in zip(six["clips"], six["clips"][1:]):
            self.assertEqual(a["endMs"], b["startMs"])

    def test_prefetch_coverage_fill_reaches_target_duration(self) -> None:
        calls = {"n": 0}

        async def _fake_collect(provider, query, used, coverr_headers_by_asset, *, min_duration=0.0, max_duration=300.0):
            calls["n"] += 1
            idx = calls["n"]
            return [
                {
                    "url": f"https://cdn.coverr.co/videos/fill-{idx}/1080p.mp4",
                    "fallback_url": f"https://cdn.coverr.co/videos/fill-{idx}/360p.mp4",
                    "kind": "video",
                    "source": "coverr",
                    "asset_id": f"fill-{idx}",
                    "title": f"Clip {idx}",
                    "duration_sec": 24.0,
                    "width": 1920,
                    "height": 1080,
                }
            ]

        with (
            mock.patch.dict(os.environ, {"COVERR_API_KEY": "c-test"}, clear=True),
            mock.patch.object(pav, "_collect_provider_candidates", side_effect=_fake_collect),
            mock.patch.object(pav, "_fetch_wikimedia_video_candidates", new=mock.AsyncMock(return_value=[])),
            mock.patch.object(pav, "_report_coverr_stats_for_clips", new=mock.AsyncMock()),
        ):
            res = asyncio.run(pav.prefetch_random_part_a_clips(target_duration_sec=60.0))

        self.assertGreaterEqual(len(res["clips"]), 3)
        total_dur = sum(float(c.get("duration_sec") or 0.0) for c in res["clips"])
        self.assertGreaterEqual(total_dur, 60.0)

    def test_expand_search_queries_handles_multiword_and_two_word_queries(self) -> None:
        self.assertEqual(pav._expand_search_queries(""), [])
        self.assertEqual(pav._expand_search_queries("ocean"), ["ocean"])
        self.assertEqual(pav._expand_search_queries("morning park"), ["morning park", "morning", "park"])
        expanded = pav._expand_search_queries("cozy library books reading evening light", max_queries=5)
        self.assertEqual(expanded[0], "cozy library books reading evening light")
        self.assertIn("library books", expanded)
        self.assertIn("library", expanded)
        self.assertLessEqual(len(expanded), 5)

    def test_prefetch_uses_active_coverr_and_falls_back_to_wikimedia(self) -> None:
        coverr_called = {"n": 0}

        async def _fake_collect(provider, query, used, coverr_headers_by_asset, *, min_duration=0.0, max_duration=300.0):
            if provider == "coverr":
                coverr_called["n"] += 1
                return [{
                    "url": "https://cdn.coverr.co/videos/demo/1080p.mp4",
                    "kind": "video",
                    "source": "coverr",
                    "asset_id": "cov-1",
                    "title": "Ocean Waves",
                    "duration_sec": 60.0,
                    "width": 1920,
                    "height": 1080,
                }]
            return []

        wiki_long = [{
            "url": "https://upload.wikimedia.org/long.webm",
            "kind": "video",
            "source": "wikimedia",
            "asset_id": "w-1",
            "title": "Full Documentary",
            "duration_sec": 65.0,
            "width": 1920,
            "height": 1080,
        }]
        with (
            mock.patch.dict(os.environ, {"EUROPEANA_API_KEY": "eu-1", "COVERR_API_KEY": "c-1"}, clear=True),
            mock.patch.object(pav, "_collect_provider_candidates", side_effect=_fake_collect),
            mock.patch.object(pav, "_fetch_wikimedia_video_candidates", new=mock.AsyncMock(return_value=wiki_long)),
            mock.patch.object(pav, "_report_coverr_stats_for_clips", new=mock.AsyncMock()),
        ):
            res = asyncio.run(pav.prefetch_random_part_a_clips(target_duration_sec=60.0))

        self.assertEqual(res["video_source"], "coverr")
        self.assertGreaterEqual(coverr_called["n"], 1)

        with (
            mock.patch.dict(os.environ, {"EUROPEANA_API_KEY": "eu-1", "COVERR_API_KEY": "c-1"}, clear=True),
            mock.patch.object(pav, "_collect_provider_candidates", new=mock.AsyncMock(return_value=[])),
            mock.patch.object(pav, "_fetch_wikimedia_video_candidates", new=mock.AsyncMock(return_value=wiki_long)),
        ):
            res_wiki = asyncio.run(pav.prefetch_random_part_a_clips(target_duration_sec=60.0))

        self.assertEqual(res_wiki["video_source"], "wikimedia")

    def test_fetch_coverr_candidates_filters_images_and_deprioritizes_still_shots(self) -> None:
        hits = [
            {
                "id": "img-only",
                "is_vertical": False,
                "duration": 30.0,
                "title": "Thumbnail only",
                "urls": {"mp4": "https://cdn.coverr.co/videos/demo/thumbnail?width=640"},
            },
            {
                "id": "still-1",
                "is_vertical": False,
                "duration": 30.0,
                "title": "Sumatra at night",
                "description": "Still shot of Sumatra at night.",
                "urls": {"mp4": "https://cdn.coverr.co/videos/still/1080p.mp4"},
            },
            {
                "id": "motion-1",
                "is_vertical": False,
                "duration": 25.0,
                "title": "Waves rolling",
                "description": "Aerial tracking shot of ocean waves.",
                "urls": {"mp4": "https://cdn.coverr.co/videos/motion/1080p.mp4"},
            },
        ]

        class _Resp:
            status_code = 200
            text = ""
            headers: dict = {}

            def raise_for_status(self) -> None:
                return None

            def json(self):
                return {"hits": hits}

        class _Client:
            def __init__(self, **_kwargs):
                pass

            async def __aenter__(self):
                return self

            async def __aexit__(self, *_args):
                return False

            async def get(self, *_args, **_kwargs):
                return _Resp()

        with (
            mock.patch.dict(os.environ, {"COVERR_API_KEY": "c-1"}, clear=True),
            mock.patch.object(pav, "httpx", types.SimpleNamespace(AsyncClient=_Client)),
        ):
            cands, _hdrs = asyncio.run(pav._fetch_coverr_candidates("ocean", set()))

        self.assertEqual([c["asset_id"] for c in cands], ["motion-1"])

    def test_synth_edge_tts_stream_collects_word_boundaries(self) -> None:
        class _StreamCommunicate:
            def __init__(self, *_args, **_kwargs):
                pass

            async def stream(self):
                yield {"type": "WordBoundary", "offset": 1000000, "duration": 2500000, "text": "Hello"}
                yield {"type": "audio", "data": b"ID3"}
                yield {"type": "WordBoundary", "offset": 4000000, "duration": 3000000, "text": "world"}
                yield {"type": "audio", "data": b"DATA"}

        with (
            mock.patch.dict(sys.modules, {"edge_tts": types.SimpleNamespace(Communicate=_StreamCommunicate)}),
            tempfile.TemporaryDirectory() as td,
        ):
            out_mp3 = Path(td) / "wb.mp3"
            asyncio.run(pav._synth_edge_tts("Hello world.", out_mp3, "en-US-AndrewNeural", timeout=5.0))
            self.assertEqual(out_mp3.read_bytes(), b"ID3DATA")
            wb = pav._LAST_WORD_BOUNDARIES.pop(str(out_mp3), [])
            self.assertEqual(len(wb), 2)
            self.assertEqual(wb[0]["offset_ms"], 100)
            self.assertEqual(wb[1]["text"], "world")


if __name__ == "__main__":
    unittest.main(verbosity=2)
