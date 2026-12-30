#!/usr/bin/env python3
"""Unit tests for Vimeo integration, complete-video-first ranking, AI-gen routing, and secret isolation."""
from __future__ import annotations

import asyncio
import os
import re
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

from server import part_a_video as pav
from server import secret_vault as sv
from server import video_resolver as vr

ROOT_DIR = Path(__file__).resolve().parent.parent


class _FakeResponse:
    def __init__(
        self,
        status_code: int = 200,
        body=None,
        *,
        text: str = "",
        headers: dict | None = None,
    ) -> None:
        self.status_code = status_code
        self._body = {} if body is None else body
        self.text = text
        self.headers = headers or {}

    def raise_for_status(self) -> None:
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")

    def json(self):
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
            rec = {
                "method": "GET",
                "url": url,
                "params": dict(params or {}),
                "headers": dict(headers or {}),
            }
            calls.append(rec)
            return handler("GET", url, rec["params"], rec["headers"], json_body=None)

        async def post(self, url, headers=None, json=None):
            rec = {
                "method": "POST",
                "url": url,
                "params": {},
                "headers": dict(headers or {}),
                "json": json,
            }
            calls.append(rec)
            return handler("POST", url, {}, rec["headers"], json_body=json)

    return types.SimpleNamespace(AsyncClient=_FakeAsyncClient), calls


def _vimeo_item(
    vid_id: str,
    *,
    duration: float = 95.0,
    play_progressive=None,
    files=None,
    download=None,
    width: int = 1920,
    height: int = 1080,
    title: str = "Complete Film",
) -> dict:
    item: dict = {
        "uri": f"/videos/{vid_id}",
        "name": title,
        "description": "Public CC documentary clip.",
        "duration": duration,
        "width": width,
        "height": height,
        "pictures": {
            "sizes": [
                {"width": 640, "link": f"//i.vimeocdn.com/{vid_id}_640.jpg"},
                {"width": 1280, "link": f"//i.vimeocdn.com/{vid_id}_1280.jpg"},
            ]
        },
        "link": f"https://vimeo.com/{vid_id}",
    }
    if play_progressive is not None:
        item["play"] = {"progressive": play_progressive}
    if files is not None:
        item["files"] = files
    if download is not None:
        item["download"] = download
    return item


class VimeoCredentialsTests(unittest.TestCase):
    def tearDown(self) -> None:
        pav.reset_stock_rotators()

    def test_resolve_vimeo_tokens_dedup_strip_bearer_and_sparse_indexes(self) -> None:
        env = {
            "VIMEO_ACCESS_TOKEN": "  Bearer tok-1  ",
            "VIMEO_TOKEN": "tok-2",
            "VIMEO_API_KEY": "Bearer tok-api",
            "VIMEO_ACCESS_TOKEN_10": "tok-10",
            "VIMEO_ACCESS_TOKEN_3": "tok-3",
            "VIMEO_ACCESS_TOKENS": "tok-2, bearer tok-4; tok-5\ntok-1",
        }
        self.assertEqual(
            pav.resolve_vimeo_tokens(env),
            ["tok-1", "tok-2", "tok-api", "tok-3", "tok-10", "tok-4", "tok-5"],
        )

    def test_client_credentials_exchange_and_cache(self) -> None:
        def handler(method, url, params, headers, json_body=None):
            if method == "POST":
                self.assertIn("oauth/authorize/client", url)
                self.assertTrue(headers.get("Authorization", "").startswith("Basic "))
                self.assertEqual(json_body, {"grant_type": "client_credentials", "scope": "public"})
                return _FakeResponse(200, {"access_token": "oauth-tok-1"})
            self.assertEqual(headers.get("Authorization"), "Bearer oauth-tok-1")
            return _FakeResponse(
                200,
                {
                    "data": [
                        _vimeo_item(
                            "700",
                            duration=88,
                            play_progressive=[
                                {"type": "video/mp4", "width": 1920, "height": 1080, "link": "https://cdn.vimeo.com/700_1080.mp4"},
                            ],
                        )
                    ]
                },
            )

        fake_httpx, calls = _make_fake_httpx(handler)
        env = {"VIMEO_CLIENT_ID": "cid-1", "VIMEO_CLIENT_SECRET": "csec-1"}
        self.assertTrue(pav.has_vimeo_credentials(env))
        self.assertEqual(pav.resolve_vimeo_client_credentials(env), ("cid-1", "csec-1"))
        with mock.patch.dict(os.environ, env, clear=True), mock.patch.object(pav, "httpx", fake_httpx):
            c1 = asyncio.run(pav._fetch_vimeo_candidates("coast", set()))
            c2 = asyncio.run(pav._fetch_vimeo_candidates("coast", set()))
            self.assertEqual(pav.active_video_source(), "vimeo -> wikimedia_video_free")

        self.assertEqual(len(c1), 1)
        self.assertEqual(len(c2), 1)
        self.assertEqual(c1[0]["url"], "https://cdn.vimeo.com/700_1080.mp4")
        # OAuth endpoint must only be called once due to in-memory TTL cache
        self.assertEqual(sum(1 for c in calls if c["method"] == "POST"), 1)
        self.assertEqual(sum(1 for c in calls if c["method"] == "GET"), 2)


class VimeoFetcherTests(unittest.TestCase):
    def setUp(self) -> None:
        pav.reset_stock_rotators()
        vr._resolve_cache.clear()

    def tearDown(self) -> None:
        pav.reset_stock_rotators()
        vr._resolve_cache.clear()

    def test_extracts_progressive_files_download_ranks_hd_rejects_vertical_and_hls(self) -> None:
        items = [
            _vimeo_item(
                "vert",
                duration=90,
                width=1080,
                height=1920,
                play_progressive=[
                    {"type": "video/mp4", "width": 1080, "height": 1920, "link": "https://cdn.vimeo.com/vert.mp4"},
                ],
            ),
            _vimeo_item(
                "hls_only",
                duration=90,
                files=[
                    {"type": "application/vnd.apple.mpegurl", "width": 1920, "height": 1080, "link": "https://cdn.vimeo.com/a.m3u8"},
                ],
            ),
            _vimeo_item(
                "hero",
                duration=110,
                play_progressive=[
                    {"type": "video/mp4", "width": 3840, "height": 2160, "link": "https://cdn.vimeo.com/hero_4k.mp4"},
                ],
                files=[
                    {"type": "video/mp4", "width": 1920, "height": 1080, "link": "https://cdn.vimeo.com/hero_1080.mp4"},
                ],
                download=[
                    {"type": "video/mp4", "width": 1280, "height": 720, "link": "https://cdn.vimeo.com/hero_720.mp4"},
                ],
            ),
            _vimeo_item(
                "sd_fallback",
                duration=75,
                width=960,
                height=540,
                download=[
                    {"type": "video/mp4", "width": 960, "height": 540, "link": "https://cdn.vimeo.com/sd_540.mp4"},
                    {"type": "video/mp4", "width": 640, "height": 360, "link": "https://cdn.vimeo.com/sd_360.mp4"},
                ],
            ),
        ]
        fake_httpx, calls = _make_fake_httpx(lambda *args, **kwargs: _FakeResponse(200, {"data": items}))
        used: set[str] = set()
        with (
            mock.patch.dict(os.environ, {"VIMEO_ACCESS_TOKEN": "vt-1"}, clear=True),
            mock.patch.object(pav, "httpx", fake_httpx),
        ):
            cands = asyncio.run(pav._fetch_vimeo_candidates("mountain lake", used))

        self.assertEqual(used, set())
        self.assertEqual(len(calls), 1)
        self.assertIn("download", calls[0]["params"]["fields"])
        self.assertEqual(calls[0]["params"]["filter"], "CC")
        self.assertEqual(calls[0]["params"]["filter_playable"], "true")

        by_id = {c["asset_id"]: c for c in cands}
        self.assertEqual(set(by_id.keys()), {"hero", "sd_fallback"})

        hero = by_id["hero"]
        self.assertEqual(hero["source"], "vimeo")
        self.assertEqual(hero["url"], "https://cdn.vimeo.com/hero_1080.mp4")
        self.assertEqual(hero["fallback_url"], "https://cdn.vimeo.com/hero_720.mp4")
        self.assertEqual(hero["poster_url"], "https://i.vimeocdn.com/hero_1280.jpg")
        self.assertEqual(hero["duration_sec"], 110.0)
        self.assertTrue(hero["duration_verified"])

        sd = by_id["sd_fallback"]
        self.assertEqual(sd["url"], "https://cdn.vimeo.com/sd_540.mp4")
        self.assertEqual(sd["fallback_url"], "https://cdn.vimeo.com/sd_360.mp4")

    def test_rotation_cooldown_on_429_401_403_and_failover_on_502_and_empty_first_word(self) -> None:
        for status, extra_headers in ((429, {"Retry-After": "30"}), (401, {}), (403, {})):
            with self.subTest(status=status):
                rot = pav.CoverrKeyRotator(cooldown_sec=300.0)

                def handler(method, url, params, headers, json_body=None, st=status, eh=extra_headers):
                    if headers.get("Authorization") == "Bearer bad":
                        return _FakeResponse(st, text="rate limit" if st == 429 else "denied", headers=eh)
                    return _FakeResponse(
                        200,
                        {"data": [_vimeo_item("ok1", play_progressive=[{"type": "video/mp4", "width": 1280, "height": 720, "link": "https://cdn.vimeo.com/ok1.mp4"}])]},
                    )

                fake_httpx, calls = _make_fake_httpx(handler)
                with (
                    mock.patch.dict(os.environ, {"VIMEO_ACCESS_TOKEN": "bad", "VIMEO_ACCESS_TOKEN_2": "good"}, clear=True),
                    mock.patch.object(pav, "httpx", fake_httpx),
                ):
                    cands = asyncio.run(pav._fetch_vimeo_candidates("forest", set(), rotator=rot))

                self.assertEqual(len(cands), 1)
                self.assertEqual([c["headers"]["Authorization"] for c in calls], ["Bearer bad", "Bearer good"])
                self.assertTrue(rot.is_cooling_down("bad"))
                self.assertFalse(rot.is_cooling_down("good"))

        # 502 and network error failover without long cooldown
        for mode in ("http_502", "conn_error"):
            with self.subTest(mode=mode):
                rot = pav.CoverrKeyRotator()

                def handler_err(method, url, params, headers, json_body=None, cur=mode):
                    if headers.get("Authorization") == "Bearer t1":
                        if cur == "http_502":
                            return _FakeResponse(502, text="Bad Gateway")
                        raise ConnectionError("boom")
                    return _FakeResponse(
                        200,
                        {"data": [_vimeo_item("ok2", play_progressive=[{"type": "video/mp4", "width": 1280, "height": 720, "link": "https://cdn.vimeo.com/ok2.mp4"}])]},
                    )

                fake_httpx, _ = _make_fake_httpx(handler_err)
                with (
                    mock.patch.dict(os.environ, {"VIMEO_ACCESS_TOKEN": "t1", "VIMEO_ACCESS_TOKEN_2": "t2"}, clear=True),
                    mock.patch.object(pav, "httpx", fake_httpx),
                ):
                    cands = asyncio.run(pav._fetch_vimeo_candidates("river", set(), rotator=rot))
                self.assertEqual(len(cands), 1)
                self.assertFalse(rot.is_cooling_down("t1"))

        # Empty 200 falls back to first word without burning second token
        def handler_empty(method, url, params, headers, json_body=None):
            if params["query"] == "morning park":
                return _FakeResponse(200, {"data": []})
            return _FakeResponse(
                200,
                {"data": [_vimeo_item("fb1", play_progressive=[{"type": "video/mp4", "width": 1280, "height": 720, "link": "https://cdn.vimeo.com/fb1.mp4"}])]},
            )

        fake_httpx, calls = _make_fake_httpx(handler_empty)
        with (
            mock.patch.dict(os.environ, {"VIMEO_ACCESS_TOKEN": "t1", "VIMEO_ACCESS_TOKEN_2": "t2"}, clear=True),
            mock.patch.object(pav, "httpx", fake_httpx),
        ):
            cands = asyncio.run(pav._fetch_vimeo_candidates("morning park", set()))
        self.assertEqual(len(cands), 1)
        self.assertEqual(
            [(c["params"]["query"], c["headers"]["Authorization"]) for c in calls],
            [("morning park", "Bearer t1"), ("morning", "Bearer t1")],
        )


class CompleteVideoRankingAndRoutingTests(unittest.TestCase):
    def setUp(self) -> None:
        pav.reset_stock_rotators()
        vr._resolve_cache.clear()

    def tearDown(self) -> None:
        pav.reset_stock_rotators()
        vr._resolve_cache.clear()

    def test_rank_long_candidates_prefers_complete_verified_then_estimated_then_extended_then_near_full(self) -> None:
        cands = [
            {"source": "vimeo", "asset_id": "short", "kind": "video", "url": "https://v/short.mp4", "duration_sec": 30.0, "duration_verified": True},
            {"source": "vimeo", "asset_id": "near", "kind": "video", "url": "https://v/near.mp4", "duration_sec": 50.0, "duration_verified": True},
            {"source": "vimeo", "asset_id": "ext", "kind": "video", "url": "https://v/ext.mp4", "duration_sec": 320.0, "duration_verified": True},
            {"source": "europeana", "asset_id": "est", "kind": "video", "url": "https://e/est.mp4", "duration_sec": 60.0, "duration_verified": False},
            {"source": "vimeo", "asset_id": "ver", "kind": "video", "url": "https://v/ver.mp4", "duration_sec": 95.0, "duration_verified": True},
        ]
        ranked = pav._rank_long_candidates(cands, target_sec=60.0, min_duration=15.0, max_duration=600.0)
        self.assertEqual([c["asset_id"] for c in ranked], ["ver", "est", "ext", "near", "short"])

    def test_prefetch_prioritizes_three_primary_providers_without_touching_pexels(self) -> None:
        seen_providers: list[str] = []

        async def _fake_collect(provider, query, used, coverr_headers_by_asset, *, min_duration=0.0, max_duration=600.0):
            seen_providers.append(provider)
            if provider == "vimeo":
                return [{
                    "source": "vimeo",
                    "asset_id": "v-near",
                    "url": "https://cdn.vimeo.com/v-near.mp4",
                    "kind": "video",
                    "duration_sec": 48.0,
                    "duration_verified": True,
                }]
            if provider == "europeana":
                return [{
                    "source": "europeana",
                    "asset_id": "e-full",
                    "url": "https://cdn.europeana.eu/e-full.mp4",
                    "kind": "video",
                    "duration_sec": 92.0,
                    "duration_verified": True,
                }]
            if provider == "coverr":
                return [{
                    "source": "coverr",
                    "asset_id": "c-full",
                    "url": "https://cdn.coverr.co/c-full.mp4",
                    "kind": "video",
                    "duration_sec": 65.0,
                    "duration_verified": True,
                }]
            raise AssertionError(f"Should never call fallback provider {provider}")

        env = {
            "VIMEO_ACCESS_TOKEN": "vt-1",
            "EUROPEANA_API_KEY": "eu-1",
            "PEXELS_API_KEY": "px-1",
            "COVERR_API_KEY": "cv-1",
        }
        with (
            mock.patch.dict(os.environ, env, clear=True),
            mock.patch.object(pav, "_collect_provider_candidates", side_effect=_fake_collect),
            mock.patch.object(pav, "_report_coverr_stats_for_clips", new=mock.AsyncMock()),
        ):
            res = asyncio.run(pav.prefetch_random_part_a_clips(target_duration_sec=60.0))

        self.assertEqual(res["video_source"], "europeana")
        self.assertEqual(len(res["clips"]), 1)
        self.assertEqual(res["clips"][0]["asset_id"], "e-full")
        self.assertNotIn("pexels", seen_providers)

    def test_prefetch_rotates_vimeo_europeana_and_coverr_equally(self) -> None:
        async def _fake_collect(provider, query, used, coverr_headers_by_asset, *, min_duration=0.0, max_duration=600.0):
            if provider == "vimeo":
                return [{
                    "source": "vimeo",
                    "asset_id": "vm-60",
                    "url": "https://cdn.vimeo.com/vm-60.mp4",
                    "kind": "video",
                    "duration_sec": 62.0,
                    "duration_verified": True,
                }]
            if provider == "europeana":
                return [{
                    "source": "europeana",
                    "asset_id": "eu-60",
                    "url": "https://cdn.europeana.eu/eu-60.mp4",
                    "kind": "video",
                    "duration_sec": 60.0,
                    "duration_verified": True,
                }]
            if provider == "coverr":
                # Even with shorter 22s motion clips, Coverr wins its rotation turn when they cover >= 60s
                return [
                    {
                        "source": "coverr",
                        "asset_id": f"cv-{i}",
                        "url": f"https://cdn.coverr.co/cv-{i}.mp4",
                        "kind": "video",
                        "duration_sec": 22.0,
                        "duration_verified": True,
                    }
                    for i in range(3)
                ]
            return []

        env = {
            "VIMEO_ACCESS_TOKEN": "vt-1",
            "EUROPEANA_API_KEY": "eu-1",
            "COVERR_API_KEY": "cv-1",
        }
        seen_sources: list[str] = []
        with (
            mock.patch.dict(os.environ, env, clear=True),
            mock.patch.object(pav, "_collect_provider_candidates", side_effect=_fake_collect),
            mock.patch.object(pav, "_report_coverr_stats_for_clips", new=mock.AsyncMock()),
        ):
            for _ in range(3):
                res = asyncio.run(pav.prefetch_random_part_a_clips(target_duration_sec=60.0))
                seen_sources.append(res["video_source"])

        self.assertEqual(seen_sources, ["vimeo", "europeana", "coverr"])

    def test_prefetch_failover_across_all_three_surviving_providers(self) -> None:
        env = {
            "VIMEO_ACCESS_TOKEN": "vt-1",
            "EUROPEANA_API_KEY": "eu-1",
            "COVERR_API_KEY": "cv-1",
        }
        for surviving in ("vimeo", "europeana", "coverr"):
            with self.subTest(surviving=surviving):
                pav.reset_stock_rotators()

                async def _fake_collect(provider, query, used, coverr_headers_by_asset, *, min_duration=0.0, max_duration=600.0, keep=surviving):
                    if provider == keep:
                        return [{
                            "source": keep,
                            "asset_id": f"{keep}-full",
                            "url": f"https://cdn.example/{keep}-full.mp4",
                            "kind": "video",
                            "duration_sec": 70.0,
                            "duration_verified": True,
                        }]
                    return []

                with (
                    mock.patch.dict(os.environ, env, clear=True),
                    mock.patch.object(pav, "_collect_provider_candidates", side_effect=_fake_collect),
                    mock.patch.object(pav, "_fetch_wikimedia_video_candidates", new=mock.AsyncMock(return_value=[])),
                    mock.patch.object(pav, "_report_coverr_stats_for_clips", new=mock.AsyncMock()),
                ):
                    res = asyncio.run(pav.prefetch_random_part_a_clips(target_duration_sec=60.0))

                self.assertEqual(res["video_source"], surviving)

    def test_build_part_a_video_rotates_vimeo_europeana_and_coverr(self) -> None:
        async def _fake_collect(provider, query, used, coverr_headers_by_asset, *, min_duration=0.0, max_duration=600.0):
            return [{
                "source": provider,
                "asset_id": f"{provider}-80",
                "url": f"https://cdn.example/{provider}-80.mp4",
                "kind": "video",
                "duration_sec": 80.0,
                "duration_verified": True,
            }]

        captured_sources: list[str] = []

        async def _fake_build(part_a_text, out_dir, prefetched):
            captured_sources.append(prefetched["video_source"])
            return {"ok": True, "video_source_name": prefetched["video_source"]}

        env = {"VIMEO_ACCESS_TOKEN": "vt-1", "EUROPEANA_API_KEY": "eu-1", "COVERR_API_KEY": "cv-1"}
        with (
            mock.patch.dict(os.environ, env, clear=True),
            mock.patch.object(pav, "_collect_provider_candidates", side_effect=_fake_collect),
            mock.patch.object(pav, "_report_coverr_stats_for_clips", new=mock.AsyncMock()),
            mock.patch.object(pav, "build_part_a_audio_and_playlist", side_effect=_fake_build),
            tempfile.TemporaryDirectory() as td,
        ):
            for _ in range(3):
                res = asyncio.run(pav.build_part_a_video("Morning walks by the sea bring calm.", Path(td)))
                self.assertTrue(res["ok"])

        self.assertEqual(captured_sources, ["vimeo", "europeana", "coverr"])

    def test_video_resolver_preferred_providers_and_rotation(self) -> None:
        async def _fake_collect(provider, _q, _used, _hdrs, *, min_duration=0.0, max_duration=600.0):
            dur = 25.0 if provider == "coverr" else 60.0
            return [{
                "source": provider,
                "asset_id": f"{provider}-1",
                "url": f"https://cdn.example/{provider}.mp4",
                "kind": "video",
                "duration_sec": dur,
                "width": 1920,
                "height": 1080,
            }]

        env = {"VIMEO_ACCESS_TOKEN": "vt-1", "EUROPEANA_API_KEY": "eu-1", "COVERR_API_KEY": "cv-1"}
        with (
            mock.patch.dict(os.environ, env, clear=True),
            mock.patch.object(pav, "_collect_provider_candidates", side_effect=_fake_collect),
            mock.patch.object(pav, "_report_coverr_stats_for_clips", new=mock.AsyncMock()),
        ):
            for pref in ("vimeo", "europeana", "coverr"):
                res = asyncio.run(
                    vr.resolve_stock_clips("ocean", count=1, min_duration=45.0, preferred_provider=pref)
                )
                self.assertEqual(res["provider"], pref)
                self.assertEqual(res["clips"][0]["provider"], pref)

            general_sources: list[str] = []
            for q in ("alpha", "beta", "gamma"):
                res = asyncio.run(vr.resolve_stock_clips(q, count=1, min_duration=20.0))
                general_sources.append(res["provider"])
            self.assertEqual(general_sources, ["vimeo", "europeana", "coverr"])


class VimeoAndEuropeanaSecretIsolationTests(unittest.TestCase):
    def test_vault_section_and_denylist_and_env_example(self) -> None:
        env_example = (ROOT_DIR / "server" / ".env.example").read_text(encoding="utf-8")
        for key in ("VIMEO_ACCESS_TOKEN", "VIMEO_CLIENT_ID", "VIMEO_CLIENT_SECRET", "EUROPEANA_API_KEY", "COVERR_API_KEY"):
            self.assertRegex(env_example, re.compile(rf"^{key}=$", re.MULTILINE))
            self.assertTrue(sv._is_denied_output_key(key), f"{key} must be denied in CI vault output")
        section4 = dict(sv._SECTION_KEYS).get("[4] Stock Video & Media APIs", ())
        self.assertIn("PARTA_VIDEO_PROVIDER_ROTATION", section4)

        section4 = dict(sv._SECTION_KEYS).get("[4] Stock Video & Media APIs", ())
        for key in (
            "VIMEO_ACCESS_TOKEN",
            "VIMEO_ACCESS_TOKEN_2",
            "VIMEO_ACCESS_TOKENS",
            "VIMEO_CLIENT_ID",
            "VIMEO_CLIENT_SECRET",
            "EUROPEANA_API_KEY",
            "EUROPEANA_API_KEY_2",
            "EUROPEANA_API_KEYS",
        ):
            self.assertIn(key, section4)

        with tempfile.TemporaryDirectory() as tmp:
            vault = Path(tmp) / "secrets.env"
            vault.write_text(
                "VIMEO_ACCESS_TOKEN=vm_dummy\nVIMEO_CLIENT_ID=vcid\nVIMEO_CLIENT_SECRET=vcsec\nEUROPEANA_API_KEY=eu_dummy\n",
                encoding="utf-8",
            )
            with mock.patch.dict(os.environ, {}, clear=True):
                loaded = sv.load_runtime_env(vault)
                self.assertIn("VIMEO_ACCESS_TOKEN", loaded)
                self.assertIn("VIMEO_CLIENT_ID", loaded)
                self.assertIn("VIMEO_CLIENT_SECRET", loaded)
                self.assertIn("EUROPEANA_API_KEY", loaded)

    def test_no_vimeo_or_europeana_secrets_or_api_endpoints_in_client_or_landing(self) -> None:
        forbidden = (
            "VIMEO_ACCESS_TOKEN",
            "VIMEO_CLIENT_SECRET",
            "EUROPEANA_API_KEY",
            "api.vimeo.com",
            "api.europeana.eu",
        )
        for folder in ("lib", "landing"):
            base = ROOT_DIR / folder
            if not base.is_dir():
                continue
            for p in base.rglob("*"):
                if not p.is_file():
                    continue
                if p.suffix.lower() not in {".dart", ".html", ".css", ".js", ".json", ".yaml", ".yml"}:
                    continue
                text = p.read_text(encoding="utf-8", errors="ignore")
                for token in forbidden:
                    self.assertNotIn(token, text, msg=f"unexpected {token} in {p.relative_to(ROOT_DIR)}")


if __name__ == "__main__":
    unittest.main()
