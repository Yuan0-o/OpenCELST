#!/usr/bin/env python3
"""Unit tests for Vimeo API 3.4 video source, embed fallback, cooldown rotation, and secret isolation."""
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
            rec = {
                "url": url,
                "params": dict(params or {}),
                "headers": dict(headers or {}),
            }
            calls.append(rec)
            return handler(url, rec["params"], rec["headers"])

    return types.SimpleNamespace(AsyncClient=_FakeAsyncClient), calls


def _sample_vimeo_embed_item(
    video_id: str = "123456789",
    *,
    width: int = 1920,
    height: int = 1080,
    duration: int = 62,
    is_playable: bool = True,
    privacy_view: str = "anybody",
    privacy_embed: str = "public",
    embed_url: str | None = None,
    license_val: str | None = "cc-by",
    tags: list[dict] | None = None,
) -> dict:
    return {
        "uri": f"/videos/{video_id}",
        "name": "Calm Ocean Coast",
        "description": "Gentle waves along a quiet shoreline.",
        "duration": duration,
        "width": width,
        "height": height,
        "is_playable": is_playable,
        "license": license_val,
        "privacy": {"view": privacy_view, "embed": privacy_embed},
        "player_embed_url": embed_url or f"https://player.vimeo.com/video/{video_id}?h=ab12cd34&title=0",
        "pictures": {
            "sizes": [
                {"width": 200, "height": 112, "link": f"https://i.vimeocdn.com/video/{video_id}_200.jpg"},
                {"width": 1280, "height": 720, "link": f"https://i.vimeocdn.com/video/{video_id}_1280.jpg"},
                {"width": 1920, "height": 1080, "link": f"https://i.vimeocdn.com/video/{video_id}_1920.jpg"},
            ]
        },
        "tags": tags if tags is not None else [{"name": "ocean"}, {"name": "coast"}],
        "link": f"https://vimeo.com/{video_id}",
    }


def _sample_vimeo_mp4_item(video_id: str = "987654321") -> dict:
    item = _sample_vimeo_embed_item(video_id)
    item["files"] = [
        {"type": "video/mp4", "width": 1920, "height": 1080, "link": "https://cdn.vimeo.example/1080p.mp4"},
        {"type": "video/mp4", "width": 1280, "height": 720, "link": "https://cdn.vimeo.example/720p.mp4"},
        {"type": "video/mp4", "width": 640, "height": 360, "link": "https://cdn.vimeo.example/360p.mp4"},
    ]
    return item


class VimeoTokenAndHealthTests(unittest.TestCase):
    def tearDown(self) -> None:
        pav.reset_stock_rotators()

    def test_resolve_vimeo_tokens_dedup_sparse_and_bearer_strip(self) -> None:
        env = {
            "VIMEO_ACCESS_TOKEN": "  Bearer tok-1  ",
            "VIMEO_TOKEN": "tok-alias",
            "VIMEO_ACCESS_TOKEN_10": "tok-10",
            "VIMEO_ACCESS_TOKEN_2": "tok-2",
            "VIMEO_ACCESS_TOKEN_3": "tok-2",
            "VIMEO_ACCESS_TOKENS": "tok-1, bearer tok-3; tok-4\ntok-alias",
        }
        self.assertEqual(
            pav.resolve_vimeo_tokens(env),
            ["tok-1", "tok-alias", "tok-2", "tok-10", "tok-3", "tok-4"],
        )

    def test_active_video_source_reports_vimeo_counts(self) -> None:
        with mock.patch.dict(os.environ, {"VIMEO_ACCESS_TOKEN": "t1"}, clear=True):
            self.assertEqual(pav.active_video_source(), "vimeo -> wikimedia_video_free")

        with mock.patch.dict(
            os.environ,
            {"VIMEO_ACCESS_TOKEN": "t1", "VIMEO_ACCESS_TOKEN_2": "t2"},
            clear=True,
        ):
            self.assertEqual(pav.active_video_source(), "vimeo x2 -> wikimedia_video_free")


class VimeoFetcherTests(unittest.TestCase):
    def setUp(self) -> None:
        pav.reset_stock_rotators()
        vr._resolve_cache.clear()

    def tearDown(self) -> None:
        pav.reset_stock_rotators()
        vr._resolve_cache.clear()

    def test_public_read_only_response_emits_vimeo_embed_and_headers(self) -> None:
        items = [
            _sample_vimeo_embed_item("100", is_playable=False),
            _sample_vimeo_embed_item("101", privacy_embed="whitelist"),
            _sample_vimeo_embed_item("102", width=720, height=1280),  # portrait
            _sample_vimeo_embed_item("103", width=640, height=360),   # sub-HD
            _sample_vimeo_embed_item("104", duration=0),
            _sample_vimeo_embed_item("105"),
        ]
        fake_httpx, calls = _make_fake_httpx(lambda *_: _FakeResponse(200, {"data": items}))
        used: set[str] = set()
        with (
            mock.patch.dict(os.environ, {"VIMEO_ACCESS_TOKEN": "vm-secret-tok"}, clear=True),
            mock.patch.object(pav, "httpx", fake_httpx),
        ):
            cands = asyncio.run(pav._fetch_vimeo_candidates("ocean coast", used))

        self.assertEqual(len(calls), 1)
        req = calls[0]
        self.assertEqual(req["url"], "https://api.vimeo.com/videos")
        self.assertEqual(req["headers"].get("Authorization"), "Bearer vm-secret-tok")
        self.assertEqual(req["headers"].get("Accept"), "application/vnd.vimeo.*+json;version=3.4")
        self.assertEqual(req["params"].get("filter"), "CC")
        self.assertEqual(req["params"].get("filter_playable"), "true")
        self.assertEqual(used, set())

        self.assertEqual(len(cands), 1)
        c = cands[0]
        self.assertEqual(c["source"], "vimeo")
        self.assertEqual(c["asset_id"], "105")
        self.assertEqual(c["kind"], "vimeo_embed")
        self.assertIn("https://player.vimeo.com/video/105?", c["url"])
        self.assertIn("h=ab12cd34", c["url"])
        self.assertIn("dnt=1", c["url"])
        self.assertNotIn("vm-secret-tok", c["url"])
        self.assertEqual(c["embed_url"], c["url"])
        self.assertIsNone(c["fallback_url"])
        self.assertEqual(c["poster_url"], "https://i.vimeocdn.com/video/105_1280.jpg")
        self.assertEqual(c["duration_sec"], 62.0)
        self.assertEqual(c["tags"], ["ocean", "coast"])

    def test_direct_mp4_preferred_over_embed_and_sets_fallback(self) -> None:
        items = [
            _sample_vimeo_embed_item("200"),
            _sample_vimeo_mp4_item("201"),
        ]
        fake_httpx, _calls = _make_fake_httpx(lambda *_: _FakeResponse(200, {"data": items}))
        with (
            mock.patch.dict(os.environ, {"VIMEO_ACCESS_TOKEN": "vm-tok"}, clear=True),
            mock.patch.object(pav, "httpx", fake_httpx),
        ):
            cands = asyncio.run(pav._fetch_vimeo_candidates("coast", set()))

        self.assertEqual(len(cands), 2)
        self.assertEqual(cands[0]["asset_id"], "201")
        self.assertEqual(cands[0]["kind"], "video")
        self.assertEqual(cands[0]["url"], "https://cdn.vimeo.example/1080p.mp4")
        self.assertEqual(cands[0]["fallback_url"], "https://cdn.vimeo.example/720p.mp4")
        self.assertEqual(cands[1]["asset_id"], "200")
        self.assertEqual(cands[1]["kind"], "vimeo_embed")

    def test_cc_400_falls_back_to_embeddable_filter(self) -> None:
        def handler(url, params, headers):
            if params.get("filter") == "CC":
                return _FakeResponse(400, text="Invalid filter")
            return _FakeResponse(200, {"data": [_sample_vimeo_embed_item("303")]})

        fake_httpx, calls = _make_fake_httpx(handler)
        with (
            mock.patch.dict(os.environ, {"VIMEO_ACCESS_TOKEN": "vm-tok"}, clear=True),
            mock.patch.object(pav, "httpx", fake_httpx),
        ):
            cands = asyncio.run(pav._fetch_vimeo_candidates("harbor", set()))

        self.assertEqual(len(cands), 1)
        self.assertEqual([c["params"].get("filter") for c in calls], ["CC", "CC", "embeddable"])
        self.assertEqual(calls[0]["params"].get("filter_playable"), "true")
        self.assertNotIn("filter_playable", calls[1]["params"])
        self.assertEqual(calls[2]["params"].get("filter_embeddable"), "true")

    def test_429_401_403_cooldown_and_rotate_and_502_no_long_cooldown(self) -> None:
        for status, extra_headers in ((429, {"Retry-After": "42"}), (401, {}), (403, {})):
            with self.subTest(status=status):
                rot = pav.CoverrKeyRotator(cooldown_sec=300.0)

                def handler(url, params, headers, st=status, eh=extra_headers):
                    if headers.get("Authorization") == "Bearer bad":
                        return _FakeResponse(st, text="rate limit" if st == 429 else "denied", headers=eh)
                    return _FakeResponse(200, {"data": [_sample_vimeo_embed_item("404")]})

                fake_httpx, calls = _make_fake_httpx(handler)
                with (
                    mock.patch.dict(
                        os.environ,
                        {"VIMEO_ACCESS_TOKEN": "bad", "VIMEO_ACCESS_TOKEN_2": "good"},
                        clear=True,
                    ),
                    mock.patch.object(pav, "httpx", fake_httpx),
                ):
                    cands = asyncio.run(pav._fetch_vimeo_candidates("forest", set(), rotator=rot))

                self.assertEqual(len(cands), 1)
                self.assertEqual([c["headers"]["Authorization"] for c in calls], ["Bearer bad", "Bearer good"])
                self.assertTrue(rot.is_cooling_down("bad"))
                self.assertFalse(rot.is_cooling_down("good"))

        # 502 / connection error rotates without cooling down
        for mode in ("http_502", "conn_error"):
            with self.subTest(mode=mode):
                rot = pav.CoverrKeyRotator()

                def handler(url, params, headers, cur=mode):
                    if headers.get("Authorization") == "Bearer t1":
                        if cur == "http_502":
                            return _FakeResponse(502, text="Bad Gateway")
                        raise ConnectionError("network blip")
                    return _FakeResponse(200, {"data": [_sample_vimeo_embed_item("505")]})

                fake_httpx, calls = _make_fake_httpx(handler)
                with (
                    mock.patch.dict(
                        os.environ,
                        {"VIMEO_ACCESS_TOKEN": "t1", "VIMEO_ACCESS_TOKEN_2": "t2"},
                        clear=True,
                    ),
                    mock.patch.object(pav, "httpx", fake_httpx),
                ):
                    cands = asyncio.run(pav._fetch_vimeo_candidates("river", set(), rotator=rot))

                self.assertEqual(len(cands), 1)
                self.assertFalse(rot.is_cooling_down("t1"))
                self.assertEqual([c["headers"]["Authorization"] for c in calls], ["Bearer t1", "Bearer t2"])

    def test_empty_200_falls_back_to_first_word_without_burning_second_token(self) -> None:
        def handler(url, params, headers):
            if params.get("query") == "morning":
                return _FakeResponse(200, {"data": [_sample_vimeo_embed_item("606")]})
            return _FakeResponse(200, {"data": []})

        fake_httpx, calls = _make_fake_httpx(handler)
        with (
            mock.patch.dict(
                os.environ,
                {"VIMEO_ACCESS_TOKEN": "t1", "VIMEO_ACCESS_TOKEN_2": "t2"},
                clear=True,
            ),
            mock.patch.object(pav, "httpx", fake_httpx),
        ):
            cands = asyncio.run(pav._fetch_vimeo_candidates("morning park", set()))

        self.assertEqual(len(cands), 1)
        self.assertTrue(all(c["headers"]["Authorization"] == "Bearer t1" for c in calls))

    def test_playlist_and_ranking_accept_vimeo_embed_and_reject_images(self) -> None:
        cands = [
            {"source": "wikimedia", "asset_id": "img", "kind": "image", "url": "https://img/a.jpg", "duration_sec": 60.0},
            {"source": "vimeo", "asset_id": "707", "kind": "vimeo_embed", "url": "https://player.vimeo.com/video/707?dnt=1", "embed_url": "https://player.vimeo.com/video/707?dnt=1", "duration_sec": 60.0},
        ]
        ranked = pav._rank_long_candidates(cands, min_duration=45.0)
        self.assertEqual([c["asset_id"] for c in ranked], ["707"])

        covered = pav._select_cover_clips(cands, target_sec=60.0)
        self.assertEqual([c["asset_id"] for c in covered], ["707"])

        pl = pav.assemble_clip_playlist_source([], cands, 60.0)
        self.assertEqual(pl["provider"], "vimeo")
        self.assertEqual(len(pl["clips"]), 1)
        self.assertEqual(pl["clips"][0]["kind"], "vimeo_embed")
        self.assertEqual(pl["clips"][0]["embedUrl"], "https://player.vimeo.com/video/707?dnt=1")

    def test_resolve_vimeo_and_stock_clips_and_prefetch_end_to_end(self) -> None:
        with self.assertRaises(ValueError):
            vr.validate_vimeo_id("../bad")

        fake_embed_httpx, calls = _make_fake_httpx(
            lambda *_: _FakeResponse(200, _sample_vimeo_embed_item("808"))
        )
        with (
            mock.patch.dict(os.environ, {"VIMEO_ACCESS_TOKEN": "vm-tok"}, clear=True),
            mock.patch.object(pav, "httpx", fake_embed_httpx),
        ):
            res_embed = asyncio.run(vr.resolve_vimeo("808"))

        self.assertEqual(res_embed["provider"], "vimeo")
        self.assertEqual(res_embed["mode"], "vimeo_embed")
        self.assertFalse(res_embed["cacheAllowed"])
        self.assertIn("https://player.vimeo.com/video/808?", res_embed["embedUrl"])
        self.assertEqual(res_embed["posterUrl"], "https://i.vimeocdn.com/video/808_1280.jpg")
        self.assertEqual(calls[0]["headers"]["Authorization"], "Bearer vm-tok")

        vr._resolve_cache.clear()
        fake_mp4_httpx, _calls2 = _make_fake_httpx(
            lambda *_: _FakeResponse(200, _sample_vimeo_mp4_item("909"))
        )
        with (
            mock.patch.dict(os.environ, {"VIMEO_ACCESS_TOKEN": "vm-tok"}, clear=True),
            mock.patch.object(pav, "httpx", fake_mp4_httpx),
        ):
            res_mp4 = asyncio.run(vr.resolve_vimeo("909"))

        self.assertEqual(res_mp4["mode"], "single_stream")
        self.assertEqual(res_mp4["url"], "https://cdn.vimeo.example/1080p.mp4")
        self.assertEqual(res_mp4["backupUrls"], ["https://cdn.vimeo.example/720p.mp4"])
        self.assertTrue(res_mp4["cacheAllowed"])

        # No-token graceful fallback
        vr._resolve_cache.clear()
        with mock.patch.dict(os.environ, {}, clear=True):
            res_fb = asyncio.run(vr.resolve_vimeo("777"))
        self.assertEqual(res_fb["mode"], "vimeo_embed")
        self.assertIn("https://player.vimeo.com/video/777?", res_fb["embedUrl"])

        # resolve_stock_clips with preferred_provider=vimeo preserves kind=vimeo_embed & embedUrl
        fake_search_httpx, search_calls = _make_fake_httpx(
            lambda *_: _FakeResponse(200, {"data": [_sample_vimeo_embed_item("1212")]})
        )
        with (
            mock.patch.dict(os.environ, {"COVERR_API_KEY": "c1", "VIMEO_ACCESS_TOKEN": "vm-only"}, clear=True),
            mock.patch.object(pav, "httpx", fake_search_httpx),
        ):
            stock = asyncio.run(
                vr.resolve_stock_clips("ocean", count=1, min_duration=45.0, preferred_provider="vimeo")
            )
        self.assertEqual(stock["provider"], "vimeo")
        self.assertEqual(stock["clips"][0]["kind"], "vimeo_embed")
        self.assertIn("embedUrl", stock["clips"][0])
        self.assertIn("api.vimeo.com", search_calls[0]["url"])

        # End-to-end prefetch when ONLY VIMEO_ACCESS_TOKEN is configured
        with (
            mock.patch.dict(os.environ, {"VIMEO_ACCESS_TOKEN": "vm-only"}, clear=True),
            mock.patch.object(pav, "httpx", fake_search_httpx),
        ):
            pref = asyncio.run(pav.prefetch_random_part_a_clips(target_duration_sec=60.0))
        self.assertEqual(pref["video_source"], "vimeo")
        self.assertEqual(pref["clips"][0]["kind"], "vimeo_embed")

    def test_direct_mp4_strictly_outranks_vimeo_embed_everywhere(self) -> None:
        embed_cand = {
            "source": "vimeo",
            "asset_id": "vm-emb-1",
            "kind": "vimeo_embed",
            "url": "https://player.vimeo.com/video/111?dnt=1",
            "embed_url": "https://player.vimeo.com/video/111?dnt=1",
            "duration_sec": 62.0,
            "duration_verified": True,
            "width": 1920,
            "height": 1080,
        }
        coverr_cand = {
            "source": "coverr",
            "asset_id": "cv-dir-1",
            "kind": "video",
            "url": "https://cdn.coverr.co/videos/demo/1080p.mp4",
            "duration_sec": 22.0,
            "duration_verified": True,
            "width": 1920,
            "height": 1080,
        }
        eu_cand = {
            "source": "europeana",
            "asset_id": "eu-dir-1",
            "kind": "video",
            "url": "https://cdn.europeana.example/full.mp4",
            "duration_sec": 65.0,
            "duration_verified": True,
            "width": 1280,
            "height": 720,
        }

        ranked = pav._rank_long_candidates([embed_cand, coverr_cand], target_sec=60.0, min_duration=10.0)
        self.assertEqual([c["asset_id"] for c in ranked], ["cv-dir-1", "vm-emb-1"])

        covered = pav._select_cover_clips([embed_cand, coverr_cand], target_sec=60.0)
        self.assertEqual([c["asset_id"] for c in covered], ["cv-dir-1"])

        async def _fake_collect(provider, _q, _used, _hdrs, *, min_duration=0.0, max_duration=600.0):
            if provider == "vimeo":
                return [dict(embed_cand)]
            if provider == "europeana":
                return [dict(eu_cand)]
            if provider == "coverr":
                return [dict(coverr_cand)]
            return []

        env = {"VIMEO_ACCESS_TOKEN": "vm-1", "EUROPEANA_API_KEY": "eu-1", "COVERR_API_KEY": "cv-1"}
        with (
            mock.patch.dict(os.environ, env, clear=True),
            mock.patch.object(pav, "_collect_provider_candidates", side_effect=_fake_collect),
            mock.patch.object(pav, "_report_coverr_stats_for_clips", new=mock.AsyncMock()),
            mock.patch.object(pav, "_fetch_wikimedia_video_candidates", new=mock.AsyncMock(return_value=[])),
            mock.patch.object(pav, "_fetch_wikimedia_video_meta", new=mock.AsyncMock(return_value=None)),
        ):
            pav.reset_stock_rotators()
            pref = asyncio.run(pav.prefetch_random_part_a_clips(target_duration_sec=60.0))
            self.assertEqual(pref["clips"][0]["kind"], "video")
            self.assertEqual(pref["video_source"], "europeana")

            pav.reset_stock_rotators()
            vr._resolve_cache.clear()
            stock = asyncio.run(vr.resolve_stock_clips("ocean", count=1, min_duration=20.0))
            self.assertEqual(stock["clips"][0]["kind"], "video")
            self.assertEqual(stock["provider"], "europeana")

            pav.reset_stock_rotators()
            with mock.patch.object(
                pav,
                "build_part_a_audio_and_playlist",
                new=mock.AsyncMock(side_effect=lambda _t, _d, pf: {"clips": pf["clips"], "source": pf["video_source"]}),
            ):
                built = asyncio.run(pav.build_part_a_video("Ocean waves roll calmly onto the beach.", Path("/tmp")))
            self.assertEqual(built["clips"][0]["kind"], "video")
            self.assertEqual(built["source"], "europeana")

            # When general search sees ONLY vimeo_embed and Wikimedia returns direct video, Wikimedia wins
            async def _only_embed(provider, _q, _used, _hdrs, *, min_duration=0.0, max_duration=600.0):
                return [dict(embed_cand)] if provider == "vimeo" else []

            wiki_direct = {
                "source": "wikimedia",
                "asset_id": "wm-1",
                "kind": "video",
                "url": "https://upload.wikimedia.org/sample.webm",
                "duration_sec": 60.0,
                "duration_verified": True,
                "width": 1280,
                "height": 720,
            }
            vr._resolve_cache.clear()
            pav.reset_stock_rotators()
            with (
                mock.patch.object(pav, "_collect_provider_candidates", side_effect=_only_embed),
                mock.patch.object(pav, "_fetch_wikimedia_video_meta", new=mock.AsyncMock(return_value=wiki_direct)),
            ):
                stock_wm = asyncio.run(vr.resolve_stock_clips("harbor", count=1, min_duration=20.0))
            self.assertEqual(stock_wm["provider"], "wikimedia")
            self.assertEqual(stock_wm["clips"][0]["kind"], "video")


class VimeoSecretAndClientIsolationTests(unittest.TestCase):
    def test_env_example_and_vault_isolation(self) -> None:
        env_example = (ROOT_DIR / "server" / ".env.example").read_text(encoding="utf-8")
        self.assertRegex(env_example, re.compile(r"^VIMEO_ACCESS_TOKEN=$", re.MULTILINE))

        for key in ("VIMEO_ACCESS_TOKEN", "VIMEO_TOKEN", "VIMEO_ACCESS_TOKEN_2", "VIMEO_ACCESS_TOKENS"):
            self.assertTrue(sv._is_denied_output_key(key), f"{key} must never leak via CI vault")

        section4 = dict(sv._SECTION_KEYS).get("[4] Stock Video & Media APIs", ())
        for key in ("VIMEO_ACCESS_TOKEN", "VIMEO_ACCESS_TOKEN_2", "VIMEO_ACCESS_TOKENS"):
            self.assertIn(key, section4)

        with tempfile.TemporaryDirectory() as tmp:
            vault = Path(tmp) / "secrets.env"
            vault.write_text("VIMEO_ACCESS_TOKEN=vm_runtime_dummy\n", encoding="utf-8")
            with mock.patch.dict(os.environ, {}, clear=True):
                loaded = sv.load_runtime_env(vault)
                self.assertIn("VIMEO_ACCESS_TOKEN", loaded)
                self.assertEqual(os.environ.get("VIMEO_ACCESS_TOKEN"), "vm_runtime_dummy")

    def test_no_vimeo_token_or_api_endpoint_in_client_landing_or_workflows(self) -> None:
        forbidden = (
            "VIMEO_ACCESS_TOKEN",
            "VIMEO_TOKEN",
            "VIMEO_ACCESS_TOKENS",
            "VIMEO_CLIENT_SECRET",
            "api.vimeo.com",
            "developer.vimeo.com",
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

        # Client/flutter build jobs in CI workflow must never touch VIMEO_ or api.vimeo.com;
        # only the server-side deploy-vps job may forward VPS secrets to /etc/opencelst/secrets.env.
        yml = (ROOT_DIR / ".github" / "workflows" / "build_release.yml").read_text(encoding="utf-8")
        deploy_marker = "\n  deploy-vps:"
        self.assertIn(deploy_marker, yml)
        before_deploy = yml.split(deploy_marker, 1)[0]
        for token in (*forbidden, "VIMEO_"):
            self.assertNotIn(token, before_deploy, msg=f"unexpected {token} outside deploy-vps job")


if __name__ == "__main__":
    unittest.main()
