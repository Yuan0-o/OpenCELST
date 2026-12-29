#!/usr/bin/env python3
"""Edge-case unit tests for server/xf_proxy.py."""
from __future__ import annotations

import base64
import datetime as dt
import json
import unittest
from urllib.parse import parse_qs, urlparse

from server import xf_proxy


class XfProxyEdgeTests(unittest.TestCase):
    def tearDown(self) -> None:
        xf_proxy.reset_xf_rotator()

    def test_key_pair_swap_detection_and_credential_resolution(self) -> None:
        hex_key = "a1b2c3d4e5f60718293a4b5c6d7e8f90"
        b64_secret = "MTIzNDU2Nzg5MDEyMzQ1Njc4OTAxMjM="
        self.assertTrue(xf_proxy._looks_like_swapped_xf_key_pair(b64_secret, hex_key))
        self.assertFalse(xf_proxy._looks_like_swapped_xf_key_pair(hex_key, b64_secret))
        self.assertFalse(xf_proxy._looks_like_swapped_xf_key_pair("short", "short"))

        k, s, swapped = xf_proxy.normalize_xf_key_pair(b64_secret, hex_key)
        self.assertTrue(swapped)
        self.assertEqual((k, s), (hex_key, b64_secret))

        self.assertEqual(xf_proxy._pick_first({"a": " ", "b": " ok "}, ("a", "b")), "ok")
        self.assertEqual(xf_proxy._pick_first({}, ("a",)), "")

        # Single dict in pool + malformed pool fallback + deduplication
        pool_dict = base64.b64encode(
            json.dumps({"name": "Pool1", "appId": "app1", "apiKey": hex_key, "apiSecret": b64_secret}).encode()
        ).decode()
        creds = xf_proxy.resolve_xf_credentials(
            {
                "XF_APP_ID": "app1",
                "XF_API_KEY": hex_key,
                "XF_API_SECRET": b64_secret,
                "XF_KEY_POOL_B64": pool_dict,
            }
        )
        self.assertEqual(len(creds), 1)
        self.assertEqual(creds[0].name, "default")

        creds_bad_pool = xf_proxy.resolve_xf_credentials(
            {
                "XF_APPID": "app2",
                "XF_APIKEY": "k2",
                "XF_APISECRET": "s2",
                "XF_KEY_POOL_B64": "!!!not-base64!!!",
            }
        )
        self.assertEqual(len(creds_bad_pool), 1)
        self.assertEqual(creds_bad_pool[0].app_id, "app2")

    def test_sanitize_xf_error_and_truncation(self) -> None:
        cred = xf_proxy.XfCredential(name="t", app_id="APPID123", api_key="KEYSECRET", api_secret="TOKSECRET")
        msg = "fail APPID123 KEYSECRET TOKSECRET wss://x?authorization=abc&signature=def&token=ghi " + ("z" * 400)
        clean = xf_proxy.sanitize_xf_error(msg, [cred])
        self.assertNotIn("APPID123", clean)
        self.assertNotIn("KEYSECRET", clean)
        self.assertNotIn("TOKSECRET", clean)
        self.assertNotIn("authorization=abc", clean)
        self.assertNotIn("signature=def", clean)
        self.assertLessEqual(len(clean), 300)
        self.assertTrue(clean.endswith("..."))

        class _WsErr(Exception):
            def __init__(self) -> None:
                super().__init__("server rejected WebSocket connection: HTTP 401")
                self.response = type(
                    "Resp",
                    (),
                    {
                        "status_code": 401,
                        "body": b'{"message":"HMAC failed for APPID123 KEYSECRET TOKSECRET"}',
                    },
                )()

        ws_err = _WsErr()
        self.assertEqual(xf_proxy._extract_ws_http_status(ws_err), 401)
        detail = xf_proxy._extract_ws_error_detail(ws_err, [cred])
        self.assertIn("HMAC failed", detail)
        self.assertNotIn("APPID123", detail)
        self.assertNotIn("KEYSECRET", detail)
        self.assertNotIn("TOKSECRET", detail)

    def test_rotator_empty_cooldown_and_recovery(self) -> None:
        rot = xf_proxy.XfKeyPoolRotator()
        with self.assertRaises(xf_proxy.NoXfCredentialsError):
            rot.next_available([])

        c1 = xf_proxy.XfCredential("k1", "a1", "ak1", "as1")
        c2 = xf_proxy.XfCredential("k2", "a2", "ak2", "as2")
        self.assertEqual(rot.next_available([c1, c2], now=100.0).app_id, "a1")
        self.assertEqual(rot.next_available([c1, c2], now=100.0).app_id, "a2")

        # Mark c1 cooling down -> always picks c2
        self.assertTrue(rot.mark_error(c1, 11200, now=100.0))
        self.assertEqual(rot.next_available([c1, c2], now=105.0).app_id, "a2")
        rot.reset()
        self.assertEqual(rot.next_available([c1, c2], now=105.0).app_id, "a1")

    def test_signed_url_ise_text_pcm_and_frames(self) -> None:
        fixed = dt.datetime(2026, 12, 29, 0, 0, 0, tzinfo=dt.timezone.utc)
        url = xf_proxy.build_xf_signed_url("ise-api.xfyun.cn", "/v2/open-ise", "ak", "sk", now_utc=fixed)
        parsed = urlparse(url)
        self.assertEqual(parsed.scheme, "wss")
        self.assertEqual(parsed.netloc, "ise-api.xfyun.cn")
        qs = parse_qs(parsed.query)
        self.assertIn("authorization", qs)
        self.assertIn("date", qs)
        self.assertEqual(qs["host"], ["ise-api.xfyun.cn"])

        word_txt = xf_proxy.format_english_ise_text("read_word", "Hello! (note) world’s?")
        self.assertTrue(word_txt.startswith("\ufeff[word]\n"))
        self.assertNotIn("note", word_txt)
        sent_txt = xf_proxy.format_english_ise_text("read_chapter", "“Hi”—there [x]")
        self.assertTrue(sent_txt.startswith("\ufeff[content]\n"))
        self.assertNotIn("[x]", sent_txt)

        self.assertEqual(xf_proxy._compute_rms_level(b""), 0.0)
        self.assertEqual(xf_proxy._compute_rms_level(b"\x00" * 320), 0.0)
        loud = (b"\x00\x40") * 160
        self.assertGreater(xf_proxy._compute_rms_level(loud), 0.5)

        short_pcm = b"\x00" * 1000
        self.assertEqual(xf_proxy.split_pcm_by_silence(short_pcm), [short_pcm])
        self.assertEqual(xf_proxy._chunk_pcm(b""), [])
        chunks = xf_proxy._chunk_pcm(b"x" * 10, chunk_size=4)
        self.assertEqual([len(c) for c in chunks], [4, 4, 2])

        start_frame = json.loads(xf_proxy.build_ise_start_frame("app1", "read_chapter", "Hello world"))
        self.assertEqual(start_frame["common"]["app_id"], "app1")
        self.assertEqual(start_frame["business"]["cmd"], "ssb")
        self.assertEqual(start_frame["data"]["status"], 0)

        audio_frame = json.loads(xf_proxy.build_ise_audio_frame(1, 1, b"\x01\x02"))
        self.assertEqual(audio_frame["business"]["aus"], 1)
        self.assertEqual(audio_frame["data"]["status"], 1)
        self.assertEqual(base64.b64decode(audio_frame["data"]["data"]), b"\x01\x02")


if __name__ == "__main__":
    unittest.main(verbosity=2)
