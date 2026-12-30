#!/usr/bin/env python3
"""Edge-case unit tests for server/video_resolver.py."""
from __future__ import annotations

import asyncio
import unittest
from types import SimpleNamespace
from unittest import mock

from server import video_resolver as vr


class _FakeClient:
    def __init__(self, responses: dict[str, dict]) -> None:
        self._responses = responses
        self.calls: list[str] = []

    async def get(self, url: str, params: dict | None = None, headers: dict | None = None) -> SimpleNamespace:
        self.calls.append(url)
        for key, body in self._responses.items():
            if key in url:
                return SimpleNamespace(status_code=200, json=lambda b=body: b, raise_for_status=lambda: None)
        return SimpleNamespace(status_code=404, json=lambda: {}, raise_for_status=lambda: None)


class VideoResolverEdgeTests(unittest.TestCase):
    def setUp(self) -> None:
        vr._resolve_cache.clear()
        vr._wbi_key_cache.clear()

    def tearDown(self) -> None:
        vr._resolve_cache.clear()
        vr._wbi_key_cache.clear()

    def test_deadline_mixin_and_builders(self) -> None:
        iso = vr.extract_deadline_iso("https://cdn.example/v.mp4?deadline=1700000000")
        self.assertEqual(iso, "2023-11-14T22:13:20Z")
        fallback_iso = vr.extract_deadline_iso("https://cdn.example/v.mp4?deadline=notnum", fallback_ttl_sec=60)
        self.assertTrue(fallback_iso.endswith("Z"))

        self.assertEqual(len(vr.get_mixin_key("a" * 80)), 32)
        signed = vr.sign_wbi_params({"b": "2!", "a": "1*"}, "i" * 32, "s" * 32, wts=1700000000)
        self.assertEqual(signed["a"], "1")
        self.assertEqual(signed["b"], "2")
        self.assertEqual(signed["wts"], "1700000000")
        self.assertEqual(len(signed["w_rid"]), 32)

        b_embed = vr.build_bilibili_embed_url("BV1xx411c7mD", cid=12345, page=0)
        self.assertIn("bvid=BV1xx411c7mD", b_embed)
        self.assertIn("page=1", b_embed)
        self.assertIn("cid=12345", b_embed)

        with self.assertRaises(ValueError):
            vr.build_bilibili_result(bvid="BV1xx411c7mD", cid=1, page=1, durl_item={}, duration_ms=1000)

        b_res = vr.build_bilibili_result(
            bvid="BV1xx411c7mD",
            cid=99,
            page=1,
            durl_item={
                "url": "https://cdn/main.mp4?deadline=1700000000",
                "backup_url": ["https://cdn/main.mp4?deadline=1700000000", "https://cdn/bk.mp4"],
                "size": 1234,
            },
            duration_ms=5000,
        )
        self.assertEqual(b_res["backupUrls"], ["https://cdn/bk.mp4"])
        self.assertEqual(b_res["sizeBytes"], 1234)
        self.assertTrue(b_res["noReferrer"])

        yt_embed = vr.build_youtube_embed_url("dQw4w9WgXcQ", origin="https://opencelst.cv/")
        self.assertIn("origin=https%3A%2F%2Fopencelst.cv", yt_embed)
        yt_no_origin = vr.build_youtube_embed_url("dQw4w9WgXcQ", origin="ftp://ignored")
        self.assertNotIn("origin=", yt_no_origin)
        yt_res = vr.build_youtube_result("dQw4w9WgXcQ", title="Demo", thumbnail_url="https://img/t.jpg")
        self.assertEqual(yt_res["title"], "Demo")
        self.assertEqual(yt_res["posterUrl"], "https://img/t.jpg")
        self.assertFalse(yt_res["cacheAllowed"])

    def test_ttl_cache_clear_and_eviction(self) -> None:
        cache = vr.TTLCache(max_size=2, default_ttl_sec=60.0)
        cache.set("k1", {"v": 1})
        cache.set("k2", {"v": 2})
        self.assertEqual(cache.get("k1"), {"v": 1})
        cache.set("k3", {"v": 3})
        self.assertIsNone(cache.get("k2"))
        cache.clear()
        self.assertIsNone(cache.get("k1"))
        self.assertIsNone(cache.get("k3"))

    def test_async_fetch_wbi_keys_cid_and_resolve_youtube(self) -> None:
        client = _FakeClient(
            {
                "x/web-interface/nav": {
                    "data": {
                        "wbi_img": {
                            "img_url": "https://i0.hdslb.com/bfs/wbi/7cd084941338484aae1ad9425b84077c.png",
                            "sub_url": "https://i0.hdslb.com/bfs/wbi/4932caff0ff746eab6f01bf08b70ac45.png",
                        }
                    }
                },
                "x/player/pagelist": {"code": 0, "data": [{"cid": 111}, {"cid": 222}]},
            }
        )
        keys = asyncio.run(vr._fetch_wbi_keys(client))
        self.assertEqual(keys, ("7cd084941338484aae1ad9425b84077c", "4932caff0ff746eab6f01bf08b70ac45"))
        # Second call hits cache
        keys2 = asyncio.run(vr._fetch_wbi_keys(client))
        self.assertEqual(keys2, keys)
        self.assertEqual(len(client.calls), 1)

        cid = asyncio.run(vr._resolve_bilibili_cid(client, "BV1xx411c7mD", page=2))
        self.assertEqual(cid, 222)

        yt = asyncio.run(vr.resolve_youtube("dQw4w9WgXcQ", origin="https://opencelst.cv"))
        self.assertEqual(yt["provider"], "youtube")
        self.assertEqual(yt["youtubeId"], "dQw4w9WgXcQ")

    def test_resolve_stock_clips_uses_cache_and_normalizes_query(self) -> None:
        cached_payload = {"provider": "stock_playlist", "clips": [{"url": "https://v/cached.mp4"}]}
        vr._resolve_cache.set("stock:nature park:2:45", cached_payload)
        out = asyncio.run(vr.resolve_stock_clips("  Nature Park ", count=2, min_duration=45.0))
        self.assertEqual(out, cached_payload)

        fake_meta = {
            "source": "pexels",
            "url": "https://v/p1.mp4",
            "fallback_url": "https://v/p1_sd.mp4",
            "poster_url": "https://v/p1.jpg",
            "asset_id": "101",
            "title": "Park",
            "description": "Green park",
            "tags": ["park"],
            "duration_sec": 60.0,
            "width": 1920,
            "height": 1080,
        }
        with (
            mock.patch("server.part_a_video.resolve_pexels_keys", return_value=["pk1"]),
            mock.patch("server.part_a_video._resolve_stock_provider_order", return_value=["pexels"]),
            mock.patch("server.part_a_video._collect_provider_candidates", return_value=[fake_meta]),
            mock.patch("server.part_a_video._report_coverr_stats_for_clips", return_value=None),
        ):
            res = asyncio.run(vr.resolve_stock_clips("forest", count=1, min_duration=45.0))
        self.assertEqual(len(res["clips"]), 1)
        self.assertEqual(res["clips"][0]["url"], "https://v/p1.mp4")
        self.assertEqual(res["clips"][0]["provider"], "pexels")

    def test_resolve_stock_clips_uses_active_coverr_and_falls_back_to_wikimedia(self) -> None:
        calls: list[str] = []

        async def _fake_collect(provider, _q, _used, _hdrs, *, min_duration=0.0, max_duration=300.0):
            calls.append(provider)
            if provider == "coverr":
                return [{
                    "source": "coverr",
                    "asset_id": "cov-1",
                    "url": "https://cdn.coverr.co/fb/1080p.mp4",
                    "duration_sec": 30.0,
                    "width": 1920,
                    "height": 1080,
                }]
            return []

        wiki_meta = {
            "source": "wikimedia",
            "asset_id": "wm-1",
            "url": "https://upload.wikimedia.org/wm1.webm",
            "duration_sec": 62.0,
            "width": 1920,
            "height": 1080,
        }
        with (
            mock.patch("server.part_a_video.resolve_pexels_keys", return_value=[]),
            mock.patch("server.part_a_video.resolve_pixabay_keys", return_value=[]),
            mock.patch("server.part_a_video.resolve_vimeo_tokens", return_value=[]),
            mock.patch("server.part_a_video.resolve_europeana_keys", return_value=["eu1"]),
            mock.patch("server.part_a_video.resolve_coverr_keys", return_value=["c1"]),
            mock.patch("server.part_a_video._collect_provider_candidates", side_effect=_fake_collect),
            mock.patch("server.part_a_video._fetch_wikimedia_video_meta", return_value=wiki_meta),
            mock.patch("server.part_a_video._report_coverr_stats_for_clips", return_value=None),
        ):
            res_cov = asyncio.run(vr.resolve_stock_clips("ocean waves", count=1, min_duration=20.0))
        self.assertEqual(res_cov["provider"], "coverr")
        self.assertIn("coverr", calls)

        calls.clear()
        with (
            mock.patch("server.part_a_video.resolve_pexels_keys", return_value=[]),
            mock.patch("server.part_a_video.resolve_pixabay_keys", return_value=[]),
            mock.patch("server.part_a_video.resolve_vimeo_tokens", return_value=[]),
            mock.patch("server.part_a_video.resolve_europeana_keys", return_value=["eu1"]),
            mock.patch("server.part_a_video.resolve_coverr_keys", return_value=["c1"]),
            mock.patch("server.part_a_video._collect_provider_candidates", return_value=[]),
            mock.patch("server.part_a_video._fetch_wikimedia_video_meta", side_effect=[wiki_meta, None]),
            mock.patch("server.part_a_video._report_coverr_stats_for_clips", return_value=None),
        ):
            res_wiki = asyncio.run(vr.resolve_stock_clips("desert wind", count=1, min_duration=20.0))
        self.assertEqual(res_wiki["provider"], "wikimedia")

        with (
            mock.patch("server.part_a_video.resolve_coverr_keys", return_value=["c1"]),
            mock.patch("server.part_a_video._collect_provider_candidates", side_effect=AssertionError("should not call stock")),
            mock.patch("server.part_a_video._fetch_wikimedia_video_meta", side_effect=[wiki_meta, None]),
        ):
            res_direct_wiki = asyncio.run(
                vr.resolve_stock_clips("alpine lake", count=1, min_duration=20.0, preferred_provider="wikimedia")
            )
        self.assertEqual(res_direct_wiki["provider"], "wikimedia")


if __name__ == "__main__":
    unittest.main(verbosity=2)
