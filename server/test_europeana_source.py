#!/usr/bin/env python3
"""Unit tests for Europeana stock video integration, rotation, routing, and secret isolation."""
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


def _sample_item(
    item_id: str = "/123/abc",
    *,
    shown_by=None,
    has_view=None,
    title=None,
    desc=None,
    preview=None,
    duration=None,
) -> dict:
    item: dict = {
        "id": item_id,
        "title": title if title is not None else ["European Park Morning"],
        "dcDescription": desc if desc is not None else ["Calm park scenery."],
        "edmPreview": preview if preview is not None else ["https://api.europeana.eu/thumbnail/v2/url.json?uri=demo"],
    }
    if shown_by is not None:
        item["edmIsShownBy"] = shown_by
    if has_view is not None:
        item["edmHasView"] = has_view
    if duration is not None:
        item["edmDuration"] = duration
    return item


class EuropeanaKeyAndHealthTests(unittest.TestCase):
    def tearDown(self) -> None:
        pav.reset_stock_rotators()

    def test_resolve_europeana_keys_dedup_order_and_bearer_strip(self) -> None:
        env = {
            "EUROPEANA_API_KEY": "  Bearer eu-1  ",
            "EUROPEANA_API_KEY_10": "eu-10",
            "EUROPEANA_API_KEY_2": "eu-2",
            "EUROPEANA_API_KEY_3": "eu-2",
            "EUROPEANA_API_KEYS": "eu-1, bearer eu-3; eu-4\neu-2",
        }
        self.assertEqual(pav.resolve_europeana_keys(env), ["eu-1", "eu-2", "eu-10", "eu-3", "eu-4"])

    def test_active_video_source_reports_europeana_and_vimeo(self) -> None:
        with mock.patch.dict(
            os.environ,
            {
                "COVERR_API_KEY": "c1",
                "VIMEO_ACCESS_TOKEN": "v1",
                "EUROPEANA_API_KEY": "e1",
            },
            clear=True,
        ):
            self.assertEqual(
                pav.active_video_source(),
                "vimeo -> europeana -> coverr -> wikimedia_video_free",
            )

        with mock.patch.dict(
            os.environ,
            {
                "EUROPEANA_API_KEY": "e1",
                "EUROPEANA_API_KEY_2": "e2",
            },
            clear=True,
        ):
            self.assertEqual(
                pav.active_video_source(),
                "europeana x2 -> wikimedia_video_free",
            )


class EuropeanaFetcherTests(unittest.TestCase):
    def setUp(self) -> None:
        pav.reset_stock_rotators()
        vr._resolve_cache.clear()

    def tearDown(self) -> None:
        pav.reset_stock_rotators()
        vr._resolve_cache.clear()

    def test_request_uses_x_api_key_profile_rich_and_prefers_https_mp4_without_mutating_used(self) -> None:
        items = [
            _sample_item(
                "/1/html_and_ogv",
                shown_by=["https://archive.example/page.html", "https://archive.example/old.ogv"],
            ),
            _sample_item(
                "/2/mixed",
                shown_by=[
                    "http://cdn.example/clip.mp4",
                    "https://cdn.example/clip.webm",
                    "https://cdn.example/clip.mp4?dl=1",
                    "https://cdn.example/clip.ogv",
                ],
                has_view=["https://cdn.example/clip.m4v"],
                title="Historic Square",
                desc="Open cultural footage.",
                preview="//thumbs.example/preview.jpg",
                duration=75,
            ),
        ]
        fake_httpx, calls = _make_fake_httpx(lambda *_: _FakeResponse(200, {"items": items}))
        used: set[str] = set()
        with (
            mock.patch.dict(os.environ, {"EUROPEANA_API_KEY": "eu-secret-1"}, clear=True),
            mock.patch.object(pav, "httpx", fake_httpx),
        ):
            cands = asyncio.run(pav._fetch_europeana_candidates("old town", used))

        self.assertEqual(len(calls), 1)
        req = calls[0]
        self.assertEqual(req["url"], "https://api.europeana.eu/record/v2/search.json")
        self.assertEqual(req["headers"].get("X-Api-Key"), "eu-secret-1")
        self.assertNotIn("wskey", req["params"])
        self.assertEqual(req["params"]["qf"], "TYPE:VIDEO")
        self.assertEqual(req["params"]["reusability"], "open")
        self.assertEqual(req["params"]["media"], "true")
        self.assertEqual(req["params"]["profile"], "rich")

        # Must not mutate caller's used set
        self.assertEqual(used, set())

        self.assertEqual(len(cands), 1)
        picked = cands[0]
        self.assertEqual(picked["source"], "europeana")
        self.assertEqual(picked["asset_id"], "/2/mixed")
        self.assertEqual(picked["url"], "https://cdn.example/clip.mp4?dl=1")
        self.assertEqual(picked["fallback_url"], "https://cdn.example/clip.m4v")
        self.assertEqual(picked["poster_url"], "https://thumbs.example/preview.jpg")
        self.assertEqual(picked["duration_sec"], 75.0)
        self.assertTrue(picked["duration_verified"])
        self.assertEqual(picked["title"], "Historic Square")
        self.assertEqual(picked["description"], "Open cultural footage.")

    def test_duration_parsing_iso_clock_text_and_unverified_flag(self) -> None:
        self.assertEqual(pav._parse_duration_seconds(90), 90.0)
        self.assertEqual(pav._parse_duration_seconds("125.5"), 125.5)
        self.assertEqual(pav._parse_duration_seconds("PT1H2M3S"), 3723.0)
        self.assertEqual(pav._parse_duration_seconds("PT1M25S"), 85.0)
        self.assertEqual(pav._parse_duration_seconds("PT75S"), 75.0)
        self.assertEqual(pav._parse_duration_seconds("01:02:03"), 3723.0)
        self.assertEqual(pav._parse_duration_seconds("02:15"), 135.0)
        self.assertEqual(pav._parse_duration_seconds("1 min 20 sec"), 80.0)
        self.assertEqual(pav._parse_duration_seconds("75 s"), 75.0)
        self.assertIsNone(pav._parse_duration_seconds("unknown"))
        self.assertIsNone(pav._parse_duration_seconds(True))

        items = [
            _sample_item("/dur/iso", shown_by=["https://cdn.example/iso.mp4"], duration="PT2M5S"),
            _sample_item("/dur/missing", shown_by=["https://cdn.example/missing.mp4"]),
        ]
        items[0].pop("edmDuration", None)
        items[0]["ebucoreDuration"] = ["PT2M5S"]
        fake_httpx, _ = _make_fake_httpx(lambda *_: _FakeResponse(200, {"items": items}))
        with (
            mock.patch.dict(os.environ, {"EUROPEANA_API_KEY": "eu-dur"}, clear=True),
            mock.patch.object(pav, "httpx", fake_httpx),
        ):
            cands = asyncio.run(pav._fetch_europeana_candidates("history", set()))
        by_id = {c["asset_id"]: c for c in cands}
        self.assertEqual(by_id["/dur/iso"]["duration_sec"], 125.0)
        self.assertTrue(by_id["/dur/iso"]["duration_verified"])
        self.assertEqual(by_id["/dur/missing"]["duration_sec"], pav.PARTA_TARGET_CLIP_SEC)
        self.assertFalse(by_id["/dur/missing"]["duration_verified"])

    def test_429_and_401_403_cool_down_and_rotate(self) -> None:
        for status, extra_headers in ((429, {"Retry-After": "45"}), (401, {}), (403, {})):
            with self.subTest(status=status):
                rot = pav.CoverrKeyRotator(cooldown_sec=300.0)

                def handler(url, params, headers, st=status, eh=extra_headers):
                    if headers.get("X-Api-Key") == "bad":
                        return _FakeResponse(st, text="rate limit" if st == 429 else "denied", headers=eh)
                    return _FakeResponse(
                        200,
                        {"items": [_sample_item("/ok/1", shown_by=["https://cdn.example/ok.mp4"])]},
                    )

                fake_httpx, calls = _make_fake_httpx(handler)
                with (
                    mock.patch.dict(
                        os.environ,
                        {"EUROPEANA_API_KEY": "bad", "EUROPEANA_API_KEY_2": "good"},
                        clear=True,
                    ),
                    mock.patch.object(pav, "httpx", fake_httpx),
                ):
                    cands = asyncio.run(pav._fetch_europeana_candidates("forest", set(), rotator=rot))

                self.assertEqual(len(cands), 1)
                self.assertEqual([c["headers"]["X-Api-Key"] for c in calls], ["bad", "good"])
                self.assertTrue(rot.is_cooling_down("bad"))
                self.assertFalse(rot.is_cooling_down("good"))

    def test_502_and_network_error_rotate_without_long_cooldown(self) -> None:
        for mode in ("http_502", "conn_error"):
            with self.subTest(mode=mode):
                rot = pav.CoverrKeyRotator()

                def handler(url, params, headers, cur=mode):
                    if headers.get("X-Api-Key") == "k1":
                        if cur == "http_502":
                            return _FakeResponse(502, text="Bad Gateway")
                        raise ConnectionError("blip")
                    return _FakeResponse(
                        200,
                        {"items": [_sample_item("/ok/2", shown_by=["https://cdn.example/ok2.webm"])]},
                    )

                fake_httpx, calls = _make_fake_httpx(handler)
                with (
                    mock.patch.dict(
                        os.environ,
                        {"EUROPEANA_API_KEY": "k1", "EUROPEANA_API_KEY_2": "k2"},
                        clear=True,
                    ),
                    mock.patch.object(pav, "httpx", fake_httpx),
                ):
                    cands = asyncio.run(pav._fetch_europeana_candidates("river", set(), rotator=rot))

                self.assertEqual(len(cands), 1)
                self.assertFalse(rot.is_cooling_down("k1"))
                self.assertEqual([c["headers"]["X-Api-Key"] for c in calls], ["k1", "k2"])

    def test_empty_200_falls_back_to_first_word_without_burning_second_key(self) -> None:
        def handler(url, params, headers):
            if params["query"] == "morning park":
                return _FakeResponse(200, {"items": []})
            return _FakeResponse(
                200,
                {"items": [_sample_item("/fb/1", shown_by=["https://cdn.example/fb.mp4"])]},
            )

        fake_httpx, calls = _make_fake_httpx(handler)
        with (
            mock.patch.dict(
                os.environ,
                {"EUROPEANA_API_KEY": "k1", "EUROPEANA_API_KEY_2": "k2"},
                clear=True,
            ),
            mock.patch.object(pav, "httpx", fake_httpx),
        ):
            cands = asyncio.run(pav._fetch_europeana_candidates("morning park", set()))

        self.assertEqual(len(cands), 1)
        self.assertEqual(
            [(c["params"]["query"], c["headers"]["X-Api-Key"]) for c in calls],
            [("morning park", "k1"), ("morning", "k1")],
        )

    def test_resolve_stock_clips_preferred_europeana_and_prefetch_end_to_end(self) -> None:
        fake_httpx, calls = _make_fake_httpx(
            lambda *_: _FakeResponse(
                200,
                {
                    "items": [
                        _sample_item(
                            "/eu/10",
                            shown_by=["https://cdn.example/eu10.mp4"],
                            duration=62,
                        )
                    ]
                },
            )
        )
        with (
            mock.patch.dict(
                os.environ,
                {"COVERR_API_KEY": "cov-1", "EUROPEANA_API_KEY": "eu-1"},
                clear=True,
            ),
            mock.patch.object(pav, "httpx", fake_httpx),
        ):
            res = asyncio.run(
                vr.resolve_stock_clips(
                    "nature",
                    count=1,
                    min_duration=45.0,
                    preferred_provider="europeana",
                )
            )

        self.assertEqual(res["provider"], "europeana")
        self.assertEqual(res["clips"][0]["provider"], "europeana")
        self.assertEqual(res["clips"][0]["url"], "https://cdn.example/eu10.mp4")
        # Preferred Europeana answered immediately without calling Coverr
        self.assertEqual(len(calls), 1)
        self.assertIn("api.europeana.eu", calls[0]["url"])

        # End-to-end prefetch when ONLY EUROPEANA_API_KEY is configured
        with (
            mock.patch.dict(os.environ, {"EUROPEANA_API_KEY": "eu-only"}, clear=True),
            mock.patch.object(pav, "httpx", fake_httpx),
        ):
            pref = asyncio.run(pav.prefetch_random_part_a_clips(target_duration_sec=60.0))

        self.assertEqual(pref["video_source"], "europeana")
        self.assertEqual(pref["clips"][0]["source"], "europeana")
        self.assertEqual(pref["clips"][0]["url"], "https://cdn.example/eu10.mp4")


class EuropeanaSecretAndClientIsolationTests(unittest.TestCase):
    def test_env_example_and_vault_isolation(self) -> None:
        env_example = (ROOT_DIR / "server" / ".env.example").read_text(encoding="utf-8")
        self.assertRegex(env_example, re.compile(r"^EUROPEANA_API_KEY=$", re.MULTILINE))

        for key in ("EUROPEANA_API_KEY", "EUROPEANA_API_KEY_2", "EUROPEANA_API_KEYS"):
            self.assertTrue(sv._is_denied_output_key(key), f"{key} must never leak via CI vault")

        section4 = dict(sv._SECTION_KEYS).get("[4] Stock Video & Media APIs", ())
        self.assertIn("EUROPEANA_API_KEY", section4)
        self.assertIn("EUROPEANA_API_KEY_2", section4)
        self.assertIn("EUROPEANA_API_KEYS", section4)

        with tempfile.TemporaryDirectory() as tmp:
            vault = Path(tmp) / "secrets.env"
            vault.write_text("EUROPEANA_API_KEY=eu_runtime_dummy\n", encoding="utf-8")
            with mock.patch.dict(os.environ, {}, clear=True):
                loaded = sv.load_runtime_env(vault)
                self.assertIn("EUROPEANA_API_KEY", loaded)
                self.assertEqual(os.environ.get("EUROPEANA_API_KEY"), "eu_runtime_dummy")

    def test_no_europeana_key_or_endpoint_in_client_or_landing(self) -> None:
        forbidden = ("EUROPEANA_API_KEY", "api.europeana.eu")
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
