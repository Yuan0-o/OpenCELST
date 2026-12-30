#!/usr/bin/env python3
"""Pure stdlib unit tests for Coverr multi-key rotation, cooldown & failover."""
from __future__ import annotations

import asyncio
import os
import re
import sys
import types
import unittest
from pathlib import Path
from unittest import mock

ROOT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT_DIR))

from server import part_a_video as pv  # noqa: E402


class _FakeResponse:
    def __init__(
        self,
        status_code: int = 200,
        body=None,
        *,
        text: str = "",
        headers: dict | None = None,
        json_error: Exception | None = None,
    ) -> None:
        self.status_code = status_code
        self._body = {} if body is None else body
        self.text = text
        self.headers = headers or {}
        self._json_error = json_error

    def raise_for_status(self) -> None:
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")

    def json(self):
        if self._json_error is not None:
            raise self._json_error
        return self._body


def _make_fake_httpx(handler):
    calls: list[dict] = []

    class _FakeAsyncClient:
        def __init__(self, **kwargs) -> None:
            self.kwargs = kwargs

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def get(self, url, params=None, headers=None):
            rec = {"method": "GET", "url": url, "params": params, "headers": dict(headers or {})}
            calls.append(rec)
            return handler("GET", url, params, dict(headers or {}))

        async def patch(self, url, headers=None):
            rec = {"method": "PATCH", "url": url, "params": None, "headers": dict(headers or {})}
            calls.append(rec)
            return _FakeResponse(200, {"ok": True})

    return types.SimpleNamespace(AsyncClient=_FakeAsyncClient), calls


def _sample_hit(vid_id: str = "vid-1", url: str = "https://storage.coverr.co/s/clip1.mp4") -> dict:
    return {
        "id": vid_id,
        "is_vertical": False,
        "title": "Morning Park",
        "description": "Sunlight through trees",
        "tags": ["park", "morning"],
        "thumbnail": "https://storage.coverr.co/t/clip1.jpg",
        "urls": {
            "mp4": url,
            "mp4_preview": "https://storage.coverr.co/p/clip1.mp4",
        },
    }


class ResolveCoverrKeysTests(unittest.TestCase):
    def test_order_dedup_normalization_and_indexing(self) -> None:
        env = {
            "COVERR_API_KEY": "  Bearer key-1  ",
            "COVERR_API_KEY_10": "key-10",
            "COVERR_API_KEY_2": "key-2",
            "COVERR_API_KEY_3": "key-2",  # duplicate
            "COVERR_API_KEY_BAD": "should-ignore",
            "COVERR_API_KEY_4": "   ",
            "COVERR_API_KEYS": "key-1, bearer key-extra ; key-3\nkey-extra",
        }
        self.assertEqual(
            pv.resolve_coverr_keys(env),
            ["key-1", "key-2", "key-10", "key-extra", "key-3"],
        )

    def test_only_second_key_configured(self) -> None:
        self.assertEqual(
            pv.resolve_coverr_keys({"COVERR_API_KEY_2": "only-second"}),
            ["only-second"],
        )

    def test_empty_env(self) -> None:
        self.assertEqual(pv.resolve_coverr_keys({}), [])

    def test_active_video_source_reflects_key_count(self) -> None:
        cases = [
            ({}, "wikimedia_video_free"),
            ({"COVERR_API_KEY_2": "k2"}, "coverr -> wikimedia_video_free"),
            ({"COVERR_API_KEY": "k1", "COVERR_API_KEY_2": "k2"}, "coverr x2 -> wikimedia_video_free"),
            (
                {"PEXELS_API_KEY": "px1", "COVERR_API_KEY": "k1", "COVERR_API_KEY_2": "k2", "PIXABAY_API_KEY": "pb"},
                "pexels -> pixabay -> coverr x2 -> wikimedia_video_free",
            ),
            (
                {"PEXELS_API_KEY": "px1", "PEXELS_API_KEY_2": "px2", "PIXABAY_API_KEY": "pb"},
                "pexels x2 -> pixabay -> wikimedia_video_free",
            ),
            (
                {"VIMEO_ACCESS_TOKEN": "vm1", "EUROPEANA_API_KEY": "eu1", "COVERR_API_KEY": "c1"},
                "vimeo -> europeana -> coverr -> wikimedia_video_free",
            ),
        ]
        for env, expected in cases:
            with self.subTest(env=env), mock.patch.dict(os.environ, env, clear=True):
                self.assertEqual(pv.active_video_source(), expected)


class CoverrKeyRotatorTests(unittest.TestCase):
    def test_round_robin_cooldown_and_recovery(self) -> None:
        rot = pv.CoverrKeyRotator(cooldown_sec=120.0)
        keys = ["k1", "k2", "k3"]

        self.assertEqual(rot.ordered_keys(keys, now=10.0), ["k1", "k2", "k3"])
        self.assertEqual(rot.ordered_keys(keys, now=10.0), ["k2", "k3", "k1"])

        rot.mark_cooldown("k2", now=10.0)
        self.assertTrue(rot.is_cooling_down("k2", now=129.9))
        self.assertFalse(rot.is_cooling_down("k2", now=130.0))
        self.assertEqual(rot.ordered_keys(keys, now=50.0), ["k1", "k3"])

        rot.mark_cooldown("k1", cooldown_sec=60.0, now=50.0)
        rot.mark_cooldown("k3", cooldown_sec=60.0, now=50.0)
        self.assertEqual(rot.ordered_keys(keys, now=60.0), [])
        self.assertEqual(rot.ordered_keys(keys, now=131.0), ["k1", "k2", "k3"])


class FetchCoverrMetaRotationTests(unittest.TestCase):
    def setUp(self) -> None:
        pv.reset_coverr_rotator()

    def _run_fetch(self, env: dict, handler, query: str = "morning park", rotator=None):
        fake_httpx, calls = _make_fake_httpx(handler)
        with mock.patch.dict(os.environ, env, clear=True), mock.patch.object(pv, "httpx", fake_httpx):
            result = asyncio.run(pv._fetch_coverr_meta(query, set(), rotator=rotator))
        return result, calls

    def test_429_with_retry_after_rotates_and_cools_down(self) -> None:
        env = {"COVERR_API_KEY": "k1", "COVERR_API_KEY_2": "k2"}
        rot = pv.CoverrKeyRotator(cooldown_sec=300.0)

        def handler(method, url, params, headers):
            if headers["Authorization"] == "Bearer k1":
                return _FakeResponse(429, text="Too Many Requests", headers={"Retry-After": "90"})
            return _FakeResponse(200, {"hits": [_sample_hit("v2")]})

        result, calls = self._run_fetch(env, handler, rotator=rot)
        self.assertIsNotNone(result)
        self.assertEqual(result["asset_id"], "v2")
        self.assertEqual([c["headers"]["Authorization"] for c in calls if c["method"] == "GET"], ["Bearer k1", "Bearer k2"])
        patch_calls = [c for c in calls if c["method"] == "PATCH"]
        self.assertEqual(len(patch_calls), 1)
        self.assertEqual(patch_calls[0]["headers"]["Authorization"], "Bearer k2")
        self.assertTrue(rot.is_cooling_down("k1"))
        self.assertFalse(rot.is_cooling_down("k2"))

        # Subsequent call skips cooled-down k1 directly
        def handler_second(method, url, params, headers):
            self.assertEqual(headers["Authorization"], "Bearer k2")
            return _FakeResponse(200, {"hits": [_sample_hit("v3", "https://storage.coverr.co/s/v3.mp4")]})

        res2, calls2 = self._run_fetch(env, handler_second, rotator=rot)
        self.assertIsNotNone(res2)
        self.assertEqual([c["headers"]["Authorization"] for c in calls2 if c["method"] == "GET"], ["Bearer k2"])

    def test_401_and_403_cool_down_and_rotate(self) -> None:
        for status in (401, 403):
            with self.subTest(status=status):
                env = {"COVERR_API_KEY": "bad", "COVERR_API_KEY_2": "good"}
                rot = pv.CoverrKeyRotator()

                def handler(method, url, params, headers, st=status):
                    if headers["Authorization"] == "Bearer bad":
                        return _FakeResponse(st, text="unauthorized")
                    return _FakeResponse(200, {"hits": [_sample_hit("ok")]})

                res, calls = self._run_fetch(env, handler, rotator=rot)
                self.assertIsNotNone(res)
                self.assertEqual(res["asset_id"], "ok")
                self.assertTrue(rot.is_cooling_down("bad"))
                self.assertEqual(
                    [c["headers"]["Authorization"] for c in calls if c["method"] == "GET"],
                    ["Bearer bad", "Bearer good"],
                )

    def test_502_and_network_exception_rotate_without_long_cooldown(self) -> None:
        for mode in ("http_502", "conn_error"):
            with self.subTest(mode=mode):
                env = {"COVERR_API_KEY": "k1", "COVERR_API_KEY_2": "k2"}
                rot = pv.CoverrKeyRotator()

                def handler(method, url, params, headers, cur=mode):
                    if headers["Authorization"] == "Bearer k1":
                        if cur == "http_502":
                            return _FakeResponse(502, text="Bad Gateway")
                        raise ConnectionError("network blip")
                    return _FakeResponse(200, {"hits": [_sample_hit("ok")]})

                res, calls = self._run_fetch(env, handler, rotator=rot)
                self.assertIsNotNone(res)
                self.assertEqual(res["asset_id"], "ok")
                self.assertFalse(rot.is_cooling_down("k1"))
                self.assertEqual(
                    [c["headers"]["Authorization"] for c in calls if c["method"] == "GET"],
                    ["Bearer k1", "Bearer k2"],
                )

    def test_200_empty_hits_advances_query_without_burning_second_key(self) -> None:
        env = {"COVERR_API_KEY": "k1", "COVERR_API_KEY_2": "k2"}
        rot = pv.CoverrKeyRotator()

        def handler(method, url, params, headers):
            if params["query"] == "morning park":
                return _FakeResponse(200, {"hits": []})
            return _FakeResponse(200, {"hits": [_sample_hit("fallback-q")]})

        res, calls = self._run_fetch(env, handler, query="morning park", rotator=rot)
        self.assertIsNotNone(res)
        self.assertEqual(res["asset_id"], "fallback-q")
        get_calls = [c for c in calls if c["method"] == "GET"]
        self.assertEqual(
            [(c["params"]["query"], c["headers"]["Authorization"]) for c in get_calls],
            [("morning park", "Bearer k1"), ("morning", "Bearer k1")],
        )

    def test_all_keys_429_returns_none_and_next_call_makes_zero_requests(self) -> None:
        env = {"COVERR_API_KEY": "k1", "COVERR_API_KEY_2": "k2"}
        rot = pv.CoverrKeyRotator()

        def handler(method, url, params, headers):
            return _FakeResponse(429, text="rate limit exceeded")

        res1, calls1 = self._run_fetch(env, handler, rotator=rot)
        self.assertIsNone(res1)
        self.assertEqual(len([c for c in calls1 if c["method"] == "GET"]), 2)

        res2, calls2 = self._run_fetch(env, handler, rotator=rot)
        self.assertIsNone(res2)
        self.assertEqual(calls2, [])


class LongHdStockProviderTests(unittest.TestCase):
    def setUp(self) -> None:
        pv.reset_stock_rotators()

    def test_resolve_pexels_and_pixabay_keys(self) -> None:
        env = {
            "PEXELS_API_KEY": "px-1",
            "PEXELS_API_KEY_2": "px-2",
            "PEXELS_API_KEYS": "px-1, px-3",
            "PIXABAY_API_KEY": "pb-1",
            "PIXABAY_API_KEY_3": "pb-3",
            "PIXABAY_API_KEY_2": "pb-2",
        }
        self.assertEqual(pv.resolve_pexels_keys(env), ["px-1", "px-2", "px-3"])
        self.assertEqual(pv.resolve_pixabay_keys(env), ["pb-1", "pb-2", "pb-3"])

    def test_pexels_long_hd_filtering_and_raw_auth_header(self) -> None:
        payload = {
            "videos": [
                {
                    "id": 101,
                    "duration": 62,
                    "url": "https://www.pexels.com/video/ocean-waves-sunset-101/",
                    "image": "https://images.pexels.com/videos/101/poster.jpg",
                    "video_files": [
                        {"file_type": "video/mp4", "width": 3840, "height": 2160, "link": "https://cdn.pexels.com/101-4k.mp4"},
                        {"file_type": "video/mp4", "width": 1920, "height": 1080, "link": "https://cdn.pexels.com/101-1080p.mp4"},
                        {"file_type": "video/mp4", "width": 640, "height": 360, "link": "https://cdn.pexels.com/101-360p.mp4"},
                    ],
                },
                {
                    "id": 102,
                    "duration": 65,
                    "url": "https://www.pexels.com/video/portrait-clip-102/",
                    "video_files": [
                        {"file_type": "video/mp4", "width": 1080, "height": 1920, "link": "https://cdn.pexels.com/102-vert.mp4"},
                    ],
                },
                {
                    "id": 103,
                    "duration": 18,
                    "url": "https://www.pexels.com/video/too-short-103/",
                    "video_files": [
                        {"file_type": "video/mp4", "width": 1920, "height": 1080, "link": "https://cdn.pexels.com/103-short.mp4"},
                    ],
                },
                {
                    "id": 104,
                    "duration": 70,
                    "url": "https://www.pexels.com/video/sd-only-104/",
                    "video_files": [
                        {"file_type": "video/mp4", "width": 640, "height": 360, "link": "https://cdn.pexels.com/104-sd.mp4"},
                    ],
                },
            ]
        }

        def handler(method, url, params, headers):
            if headers.get("Authorization") == "px-bad":
                return _FakeResponse(429, text="rate limit", headers={"Retry-After": "60"})
            self.assertEqual(headers.get("Authorization"), "px-good")
            self.assertFalse(headers["Authorization"].lower().startswith("bearer "))
            return _FakeResponse(200, payload)

        fake_httpx, calls = _make_fake_httpx(handler)
        env = {"PEXELS_API_KEY": "px-bad", "PEXELS_API_KEY_2": "px-good"}
        with mock.patch.dict(os.environ, env, clear=True), mock.patch.object(pv, "httpx", fake_httpx):
            res = asyncio.run(pv._fetch_pexels_meta("ocean waves", set(), min_duration=45.0))
        self.assertIsNotNone(res)
        assert res is not None
        self.assertEqual(res["asset_id"], "101")
        self.assertEqual(res["url"], "https://cdn.pexels.com/101-1080p.mp4")
        self.assertEqual(res["fallback_url"], "https://cdn.pexels.com/101-360p.mp4")
        self.assertEqual(res["title"], "ocean waves sunset")
        self.assertEqual(res["kind"], "video")
        self.assertEqual(res["duration_sec"], 62.0)
        self.assertEqual(res["width"], 1920)
        self.assertEqual(res["height"], 1080)
        self.assertTrue(pv._DEFAULT_PEXELS_ROTATOR.is_cooling_down("px-bad"))
        self.assertEqual(len(calls), 2)

    def test_pixabay_long_hd_filtering_prefers_hd_over_small(self) -> None:
        payload = {
            "hits": [
                {
                    "id": 201,
                    "duration": 58,
                    "tags": "forest, river, mist",
                    "videos": {
                        "large": {"url": "https://cdn.pixabay.com/201-1080.mp4", "width": 1920, "height": 1080, "thumbnail": "https://cdn.pixabay.com/201.jpg"},
                        "medium": {"url": "https://cdn.pixabay.com/201-720.mp4", "width": 1280, "height": 720},
                        "small": {"url": "https://cdn.pixabay.com/201-540.mp4", "width": 960, "height": 540},
                    },
                },
                {
                    "id": 202,
                    "duration": 15,
                    "tags": "short clip",
                    "videos": {
                        "large": {"url": "https://cdn.pixabay.com/202-1080.mp4", "width": 1920, "height": 1080},
                    },
                },
                {
                    "id": 203,
                    "duration": 70,
                    "tags": "vertical clip",
                    "videos": {
                        "large": {"url": "https://cdn.pixabay.com/203-vert.mp4", "width": 720, "height": 1280},
                    },
                },
            ]
        }

        def handler(method, url, params, headers):
            if params["key"] == "pb-1":
                return _FakeResponse(429, text="quota exceeded")
            self.assertEqual(params["key"], "pb-2")
            return _FakeResponse(200, payload)

        fake_httpx, calls = _make_fake_httpx(handler)
        env = {"PIXABAY_API_KEY": "pb-1", "PIXABAY_API_KEY_2": "pb-2"}
        with mock.patch.dict(os.environ, env, clear=True), mock.patch.object(pv, "httpx", fake_httpx):
            res = asyncio.run(pv._fetch_pixabay_meta("forest river", set(), min_duration=45.0))
        self.assertIsNotNone(res)
        assert res is not None
        self.assertEqual(res["asset_id"], "201")
        self.assertEqual(res["url"], "https://cdn.pixabay.com/201-1080.mp4")
        self.assertEqual(res["fallback_url"], "https://cdn.pixabay.com/201-720.mp4")
        self.assertEqual(res["duration_sec"], 58.0)
        self.assertTrue(pv._DEFAULT_PIXABAY_ROTATOR.is_cooling_down("pb-1"))
        self.assertEqual(len(calls), 2)

    def test_coverr_min_duration_and_hd_landscape_filter(self) -> None:
        short_hit = {
            "id": "cov-short",
            "is_vertical": False,
            "duration": 12.5,
            "max_width": 1920,
            "max_height": 1080,
            "urls": {"mp4": "https://storage.coverr.co/s/short.mp4", "mp4_preview": "https://storage.coverr.co/p/short.mp4"},
        }
        sd_hit = {
            "id": "cov-sd",
            "is_vertical": False,
            "duration": 60.0,
            "max_width": 854,
            "max_height": 480,
            "urls": {"mp4": "https://storage.coverr.co/s/sd.mp4"},
        }
        long_hit = {
            "id": "cov-long",
            "is_vertical": False,
            "duration": 55.0,
            "max_width": 1920,
            "max_height": 1080,
            "title": "Long Harbor View",
            "urls": {"mp4": "https://storage.coverr.co/s/long.mp4", "mp4_preview": "https://storage.coverr.co/p/long.mp4"},
        }
        fake_httpx, _ = _make_fake_httpx(lambda *_: _FakeResponse(200, {"hits": [short_hit, sd_hit, long_hit]}))
        env = {"COVERR_API_KEY": "c1"}
        with mock.patch.dict(os.environ, env, clear=True), mock.patch.object(pv, "httpx", fake_httpx):
            res = asyncio.run(pv._fetch_coverr_meta("harbor", set(), min_duration=45.0))
        self.assertIsNotNone(res)
        assert res is not None
        self.assertEqual(res["asset_id"], "cov-long")
        self.assertEqual(res["url"], "https://storage.coverr.co/s/long.mp4")
        self.assertEqual(res["fallback_url"], "https://storage.coverr.co/p/long.mp4")

    def test_wikimedia_video_fallback_normalizes_urls_and_rejects_ogv(self) -> None:
        payload = {
            "query": {
                "pages": {
                    "10": {
                        "pageid": 10,
                        "title": "File:Old_Ogg_Clip.ogv",
                        "videoinfo": [
                            {
                                "duration": 65.0,
                                "width": 1920,
                                "height": 1080,
                                "mime": "application/ogg",
                                "url": "https://upload.wikimedia.org/old.ogv",
                                "derivatives": [
                                    {"src": "//upload.wikimedia.org/old_480.webm", "type": "video/webm; codecs=\"vp9\"", "width": 854, "height": 480},
                                ],
                            }
                        ],
                    },
                    "20": {
                        "pageid": 20,
                        "title": "File:Ocean_In_Bloom.webm",
                        "videoinfo": [
                            {
                                "duration": 60.7,
                                "width": 3840,
                                "height": 2160,
                                "mime": "video/webm",
                                "url": "//upload.wikimedia.org/ocean_4k.webm",
                                "thumburl": "//upload.wikimedia.org/ocean_thumb.jpg",
                                "derivatives": [
                                    {"src": "//upload.wikimedia.org/ocean_1080.webm", "type": "video/webm; codecs=\"vp9\"", "width": 1920, "height": 1080},
                                    {"src": "//upload.wikimedia.org/ocean_720.webm", "type": "video/webm; codecs=\"vp9\"", "width": 1280, "height": 720},
                                ],
                            }
                        ],
                    },
                }
            }
        }
        fake_httpx, calls = _make_fake_httpx(lambda *_: _FakeResponse(200, payload))
        with mock.patch.object(pv, "httpx", fake_httpx):
            res = asyncio.run(pv._fetch_wikimedia_video_meta("ocean", set(), min_duration=45.0))
        self.assertIsNotNone(res)
        assert res is not None
        self.assertEqual(res["kind"], "video")
        self.assertEqual(res["source"], "wikimedia")
        self.assertEqual(res["url"], "https://upload.wikimedia.org/ocean_1080.webm")
        self.assertEqual(res["fallback_url"], "https://upload.wikimedia.org/ocean_720.webm")
        self.assertEqual(res["poster_url"], "https://upload.wikimedia.org/ocean_thumb.jpg")
        self.assertIn("filemime:video/webm", calls[0]["params"]["gsrsearch"])
        self.assertEqual(calls[0]["params"]["prop"], "videoinfo")

    def test_prefetch_collects_short_coverr_videos_instead_of_dropping(self) -> None:
        short_hits = [
            {
                "id": f"s{i}",
                "is_vertical": False,
                "duration": 7.5,
                "max_width": 1920,
                "max_height": 1080,
                "urls": {"mp4": f"https://storage.coverr.co/s/s{i}.mp4"},
            }
            for i in range(4)
        ]
        fake_httpx, _ = _make_fake_httpx(lambda *_: _FakeResponse(200, {"hits": short_hits}))
        env = {"COVERR_API_KEY": "c-key"}
        with mock.patch.dict(os.environ, env, clear=True), mock.patch.object(pv, "httpx", fake_httpx):
            res = asyncio.run(pv.prefetch_random_part_a_clips(target_duration_sec=60.0))
        self.assertEqual(res["video_source"], "coverr")
        self.assertEqual(len(res["clips"]), 4)
        self.assertTrue(all(c["kind"] == "video" for c in res["clips"]))
        playlist = pv.assemble_clip_playlist_source([], res["clips"], 60.0)
        self.assertEqual(len(playlist["clips"]), 4)
        self.assertEqual(playlist["clips"][0]["startMs"], 0)
        self.assertEqual(playlist["clips"][-1]["endMs"], 60000)
        for a, b in zip(playlist["clips"], playlist["clips"][1:]):
            self.assertEqual(a["endMs"], b["startMs"])

    def test_prefetch_stops_early_with_single_long_hd_clip(self) -> None:
        long_clip = {
            "id": 900,
            "duration": 61,
            "url": "https://www.pexels.com/video/quiet-park-morning-900/",
            "video_files": [
                {"file_type": "video/mp4", "width": 1920, "height": 1080, "link": "https://cdn.pexels.com/900-1080p.mp4"},
            ],
        }
        fake_httpx, calls = _make_fake_httpx(lambda *_: _FakeResponse(200, {"videos": [long_clip]}))
        env = {"PEXELS_API_KEY": "px-1", "PIXABAY_API_KEY": "pb-1", "COVERR_API_KEY": "c-1"}
        with mock.patch.dict(os.environ, env, clear=True), mock.patch.object(pv, "httpx", fake_httpx):
            res = asyncio.run(pv.prefetch_random_part_a_clips(target_duration_sec=60.0))
        self.assertEqual(res["video_source"], "pexels")
        self.assertEqual(len(res["clips"]), 1)
        self.assertEqual(res["clips"][0]["kind"], "video")
        self.assertEqual(res["clips"][0]["duration_sec"], 61.0)
        self.assertEqual(len(calls), 1)

    def test_prefetch_combines_minimal_hd_clips_when_only_medium_length_available(self) -> None:
        hits = [
            {
                "id": "c1",
                "is_vertical": False,
                "duration": 35.0,
                "max_width": 1920,
                "max_height": 1080,
                "urls": {"mp4": "https://storage.coverr.co/s/c1.mp4"},
            },
            {
                "id": "c2",
                "is_vertical": False,
                "duration": 30.0,
                "max_width": 1920,
                "max_height": 1080,
                "urls": {"mp4": "https://storage.coverr.co/s/c2.mp4"},
            },
            {
                "id": "c3",
                "is_vertical": False,
                "duration": 22.0,
                "max_width": 1920,
                "max_height": 1080,
                "urls": {"mp4": "https://storage.coverr.co/s/c3.mp4"},
            },
        ]
        fake_httpx, calls = _make_fake_httpx(lambda *_: _FakeResponse(200, {"hits": hits}))
        env = {"COVERR_API_KEY": "c-key"}
        with mock.patch.dict(os.environ, env, clear=True), mock.patch.object(pv, "httpx", fake_httpx):
            res = asyncio.run(pv.prefetch_random_part_a_clips(target_duration_sec=60.0))
        self.assertEqual(res["video_source"], "coverr")
        self.assertEqual(len(res["clips"]), 2)
        self.assertEqual([c["asset_id"] for c in res["clips"]], ["c1", "c2"])
        self.assertTrue(all(c["kind"] == "video" for c in res["clips"]))
        patch_calls = [c for c in calls if c["method"] == "PATCH"]
        self.assertEqual(len(patch_calls), 2)

    def test_prefetch_never_returns_images_when_all_apis_fail(self) -> None:
        fake_httpx, _ = _make_fake_httpx(lambda *_: _FakeResponse(503, text="down"))
        with mock.patch.dict(os.environ, {}, clear=True), mock.patch.object(pv, "httpx", fake_httpx):
            res = asyncio.run(pv.prefetch_random_part_a_clips(target_duration_sec=60.0))
        self.assertEqual(res["video_source"], "gradient_fallback")
        self.assertTrue(all(c["kind"] != "image" for c in res["clips"]))


class CoverrSecretHygieneTests(unittest.TestCase):
    def test_env_example_has_empty_coverr_keys(self) -> None:
        content = (ROOT_DIR / "server" / ".env.example").read_text(encoding="utf-8")
        self.assertRegex(content, re.compile(r"^PEXELS_API_KEY=$", re.MULTILINE))
        self.assertRegex(content, re.compile(r"^PIXABAY_API_KEY=$", re.MULTILINE))
        self.assertRegex(content, re.compile(r"^COVERR_API_KEY=$", re.MULTILINE))
        self.assertRegex(content, re.compile(r"^COVERR_API_KEY_2=$", re.MULTILINE))


if __name__ == "__main__":
    unittest.main()
