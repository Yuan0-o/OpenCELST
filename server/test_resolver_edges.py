"""video_resolver 边界测试（无网络、无第三方依赖）。"""
import asyncio
import sys
import types
import unittest
import urllib.parse
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from server import video_resolver as vr  # noqa: E402


class ValidationTest(unittest.TestCase):
    def test_bvid(self):
        self.assertEqual(vr.validate_bvid("  BV1xx411c7mD \n"), "BV1xx411c7mD")
        for bad in (None, "", "bv1xx411c7mD", "BV1xx411c7m", "BV1xx411c7mDD", "BV1xx411c7m/", "BV1xx411c7m中"):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                vr.validate_bvid(bad)

    def test_youtube_id(self):
        self.assertEqual(vr.validate_youtube_id("a_b-c_d-e_f"), "a_b-c_d-e_f")
        for bad in (None, "", "a" * 10, "a" * 12, "aaaaa?aaaaa", "../aaaaaaaa"):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                vr.validate_youtube_id(bad)


class CacheTest(unittest.TestCase):
    def test_lru_evicts_least_recently_read(self):
        c = vr.TTLCache(max_size=2)
        c.set("a", 1)
        c.set("b", 2)
        c.get("a")
        c.set("c", 3)
        self.assertEqual((c.get("a"), c.get("b"), c.get("c")), (1, None, 3))

    def test_expiry_boundary_and_minimum_ttl(self):
        c = vr.TTLCache()
        with mock.patch.object(vr.time, "monotonic", return_value=100.0):
            c.set("k", "v", ttl_sec=0)
        with mock.patch.object(vr.time, "monotonic", return_value=100.999):
            self.assertEqual(c.get("k"), "v")
        with mock.patch.object(vr.time, "monotonic", return_value=101.0):
            self.assertIsNone(c.get("k"))


class BuilderTest(unittest.TestCase):
    def test_deadline(self):
        self.assertEqual(vr.extract_deadline_iso("https://x/v?deadline=0"), "1970-01-01T00:00:00Z")
        for url in ("", "https://x/v", "https://x/v?deadline=abc", "https://x/v?deadline=" + "9" * 30):
            with self.subTest(url=url):
                self.assertTrue(vr.extract_deadline_iso(url).endswith("Z"))

    def test_wbi_known_vector(self):
        signed = vr.sign_wbi_params({"foo": "114", "bar": "514", "zab": 1919810},
                                    "7cd084941338484aae1ad9425b84077c",
                                    "4932caff0ff746eab6f01bf08b70ac45", wts=1702204169)
        self.assertEqual(signed["w_rid"], "8f6f2b5b3d485fe1886cec6a0be8c5d4")

    def test_wbi_strips_reserved_chars_and_short_keys(self):
        self.assertEqual(vr.sign_wbi_params({"k": "a!'()*b"}, "", "", wts=0)["k"], "ab")
        self.assertEqual(vr.get_mixin_key(""), "")

    def test_bilibili_result(self):
        kw = dict(bvid="BV1xx411c7mD", cid=1, page=1, duration_ms=0)
        for item in ({}, {"url": "  "}):
            with self.assertRaises(ValueError):
                vr.build_bilibili_result(durl_item=item, **kw)
        r = vr.build_bilibili_result(
            durl_item={"url": "u", "backupUrl": ["u", " ", "v"], "length": 7}, **kw)
        self.assertEqual((r["backupUrls"], r["durationMs"], r["sizeBytes"]), (["v"], 7, 0))

    def test_embed_urls(self):
        self.assertIn("page=1", vr.build_bilibili_embed_url("BV1", page=-3))
        for origin in (None, "", "javascript:alert(1)", "example.com"):
            self.assertNotIn("origin=", vr.build_youtube_embed_url("x" * 11, origin=origin))
        url = vr.build_youtube_embed_url("x" * 11, origin=" https://a.b/ ")
        self.assertEqual(urllib.parse.parse_qs(urllib.parse.urlparse(url).query)["origin"], ["https://a.b"])


class _Resp:
    def __init__(self, body, status=200):
        self.status_code, self._body = status, body

    def raise_for_status(self):
        pass

    def json(self):
        return self._body


def _fake_httpx(route):
    class Client:
        def __init__(self, **_):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_):
            return False

        async def get(self, url, **_):
            return route(url)

    return types.SimpleNamespace(AsyncClient=Client)


class ResolveBilibiliTest(unittest.TestCase):
    def setUp(self):
        vr._resolve_cache.clear()
        vr._wbi_key_cache.clear()

    def resolve(self, route, **kw):
        with mock.patch.dict(sys.modules, {"httpx": _fake_httpx(route)}):
            return asyncio.run(vr.resolve_bilibili("BV1xx411c7mD", **kw))

    def test_page_is_clamped_to_available_parts(self):
        def route(url):
            if "pagelist" in url:
                return _Resp({"code": 0, "data": [{"cid": 11}, {"cid": 22}]})
            return _Resp({"code": 0, "data": {"durl": [{"url": "https://v"}]}})

        self.assertEqual(self.resolve(route, page=99)["cid"], 22)

    def test_wbi_fallback(self):
        def route(url):
            if url.endswith("/nav"):
                return _Resp({"data": {"wbi_img": {"img_url": "h/a.png", "sub_url": "h/b.png"}}})
            if "wbi/playurl" in url:
                return _Resp({"code": 0, "data": {"durl": [{"url": "https://w"}]}})
            return _Resp({}, status=412)

        self.assertEqual(self.resolve(route, cid=5)["url"], "https://w")

    def test_total_failure_is_not_cached(self):
        with self.assertRaises(RuntimeError):
            self.resolve(lambda url: _Resp({"code": -404}), cid=5)
        self.assertIsNone(vr._resolve_cache.get("bili:BV1xx411c7mD:5:1:64"))

    def test_empty_pagelist(self):
        with self.assertRaises(RuntimeError):
            self.resolve(lambda url: _Resp({"code": 0, "data": []}))


if __name__ == "__main__":
    unittest.main()
