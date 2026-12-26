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
            ({}, "wikimedia_free"),
            ({"COVERR_API_KEY_2": "k2"}, "coverr -> wikimedia_free"),
            ({"COVERR_API_KEY": "k1", "COVERR_API_KEY_2": "k2"}, "coverr x2 -> wikimedia_free"),
            (
                {"COVERR_API_KEY": "k1", "COVERR_API_KEY_2": "k2", "PIXABAY_API_KEY": "px"},
                "coverr x2 -> pixabay -> wikimedia_free",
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


class CoverrSecretHygieneTests(unittest.TestCase):
    def test_env_example_has_empty_coverr_keys(self) -> None:
        content = (ROOT_DIR / "server" / ".env.example").read_text(encoding="utf-8")
        self.assertRegex(content, re.compile(r"^COVERR_API_KEY=$", re.MULTILINE))
        self.assertRegex(content, re.compile(r"^COVERR_API_KEY_2=$", re.MULTILINE))


if __name__ == "__main__":
    unittest.main()
