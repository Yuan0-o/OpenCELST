#!/usr/bin/env python3
"""Pure stdlib unit tests for server.xf_proxy (iFlytek ISE/IAT proxy)."""
from __future__ import annotations

import asyncio
import base64
import datetime
import json
import sys
import types
import unittest
from pathlib import Path
from unittest import mock
from urllib.parse import parse_qs, urlparse

ROOT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT_DIR))

from server import xf_proxy as xp  # noqa: E402


class _FakeWebSocket:
    def __init__(self, incoming: list[str], sent_out: list[str]) -> None:
        self._incoming = list(incoming)
        self._sent_out = sent_out

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_):
        return False

    async def send(self, message: str) -> None:
        self._sent_out.append(message)

    def __aiter__(self):
        return self

    async def __anext__(self) -> str:
        if not self._incoming:
            raise StopAsyncIteration
        # Yield briefly so the concurrent sender task transmits frames first.
        await asyncio.sleep(0.15)
        return self._incoming.pop(0)


def _make_fake_websockets(url_to_response_factory):
    recorded_urls: list[str] = []
    sent_messages: list[str] = []

    def connect(url, **kwargs):
        recorded_urls.append(url)
        incoming = url_to_response_factory(url, len(recorded_urls) - 1)
        return _FakeWebSocket(incoming, sent_messages)

    return types.SimpleNamespace(connect=connect), recorded_urls, sent_messages


class XfProxyUnitTests(unittest.TestCase):
    def test_resolve_xf_credentials_formats_and_fallback(self) -> None:
        # Array JSON with camelCase + multiline base64
        arr_b64 = base64.b64encode(
            json.dumps([
                {"name": "A", "appId": "appA", "apiKey": "kA", "apiSecret": "sA"},
                {"name": "B", "app_id": "appB", "api_key": "kB", "api_secret": "sB"},
            ]).encode("utf-8")
        ).decode("ascii")
        multiline = f"{arr_b64[:10]}\n  {arr_b64[10:]}\n"
        creds = xp.resolve_xf_credentials({"XF_KEY_POOL_B64": multiline})
        self.assertEqual([c.app_id for c in creds], ["appA", "appB"])
        self.assertEqual([c.name for c in creds], ["A", "B"])

        # Single object JSON
        single_b64 = base64.b64encode(
            json.dumps({"app_id": "solo", "api_key": "ks", "api_secret": "ss"}).encode("utf-8")
        ).decode("ascii")
        solo = xp.resolve_xf_credentials({"XF_KEY_POOL_B64": single_b64})
        self.assertEqual(len(solo), 1)
        self.assertEqual(solo[0].app_id, "solo")

        # Fallback to individual env vars when B64 is malformed
        fb = xp.resolve_xf_credentials({
            "XF_KEY_POOL_B64": "!!!not-base64!!!",
            "XF_APP_ID": "envApp",
            "XF_API_KEY": "envKey",
            "XF_API_SECRET": "envSec",
        })
        self.assertEqual(len(fb), 1)
        self.assertEqual(fb[0].app_id, "envApp")

        # Simultaneous XF_APP_ID/KEY/SECRET + XF_KEY_POOL_B64: single-env prepended & deduplicated
        both_new = xp.resolve_xf_credentials({
            "XF_KEY_POOL_B64": arr_b64,
            "XF_APP_ID": "newApp",
            "XF_API_KEY": "newKey",
            "XF_API_SECRET": "newSec",
        })
        self.assertEqual([c.app_id for c in both_new], ["newApp", "appA", "appB"])
        self.assertEqual(both_new[0].name, "default")

        both_dup = xp.resolve_xf_credentials({
            "XF_KEY_POOL_B64": arr_b64,
            "XF_APP_ID": "appA",
            "XF_API_KEY": "kA",
            "XF_API_SECRET": "sA",
        })
        self.assertEqual([c.app_id for c in both_dup], ["appA", "appB"])

        # No-underscore XF_APPID / XF_APIKEY / XF_APISECRET aliases work alone and ahead of pool
        alias_only = xp.resolve_xf_credentials({
            "XF_APPID": "87067154",
            "XF_APIKEY": "aliasKey",
            "XF_APISECRET": "aliasSec",
        })
        self.assertEqual(len(alias_only), 1)
        self.assertEqual(alias_only[0].app_id, "87067154")
        self.assertEqual(alias_only[0].api_key, "aliasKey")
        self.assertEqual(alias_only[0].api_secret, "aliasSec")

        alias_with_pool = xp.resolve_xf_credentials({
            "XF_KEY_POOL_B64": arr_b64,
            "XF_APPID": "87067154",
            "XF_API_KEY": "aliasKey",
            "XF_API_SECRET": "aliasSec",
        })
        self.assertEqual([c.app_id for c in alias_with_pool], ["87067154", "appA", "appB"])
        self.assertEqual(alias_with_pool[0].name, "default")

        both_distinct_apps = xp.resolve_xf_credentials({
            "XF_APP_ID": "canonApp",
            "XF_APPID": "87067154",
            "XF_API_KEY": "sharedKey",
            "XF_API_SECRET": "sharedSec",
        })
        self.assertEqual([c.app_id for c in both_distinct_apps], ["canonApp", "87067154"])
        self.assertEqual(xp.resolve_xf_credentials({}), [])

    def test_resolve_xf_credentials_auto_swaps_swapped_hex_and_b64_pair(self) -> None:
        real_key = "a1b2c3d4e5f60718293a4b5c6d7e8f90"  # 32-char lowercase hex APIKey
        real_secret = "YjM4Y2FhN2QxOWZkNDg2OWI4ZTFlMmI="  # 32-char Base64 APISecret

        # Swapped single-env -> auto-corrected
        swapped = xp.resolve_xf_credentials({
            "XF_APP_ID": "swapApp",
            "XF_API_KEY": real_secret,
            "XF_API_SECRET": real_key,
        })
        self.assertEqual(len(swapped), 1)
        self.assertEqual(swapped[0].api_key, real_key)
        self.assertEqual(swapped[0].api_secret, real_secret)
        self.assertEqual(xp.normalize_xf_key_pair(real_secret, real_key), (real_key, real_secret, True))

        # Swapped inside pool JSON -> auto-corrected
        pool_b64 = base64.b64encode(
            json.dumps([
                {"name": "PoolSwap", "appId": "poolApp", "apiKey": real_secret, "apiSecret": real_key},
            ]).encode("utf-8")
        ).decode("ascii")
        swapped_pool = xp.resolve_xf_credentials({"XF_KEY_POOL_B64": pool_b64})
        self.assertEqual(swapped_pool[0].api_key, real_key)
        self.assertEqual(swapped_pool[0].api_secret, real_secret)

        # Already correct order -> untouched
        normal = xp.resolve_xf_credentials({
            "XF_APP_ID": "okApp",
            "XF_API_KEY": real_key,
            "XF_API_SECRET": real_secret,
        })
        self.assertEqual(normal[0].api_key, real_key)
        self.assertEqual(normal[0].api_secret, real_secret)
        self.assertEqual(xp.normalize_xf_key_pair(real_key, real_secret), (real_key, real_secret, False))

        # Arbitrary short strings -> never swapped
        short = xp.resolve_xf_credentials({
            "XF_APP_ID": "shortApp",
            "XF_API_KEY": "SecretShort",
            "XF_API_SECRET": "keyshort",
        })
        self.assertEqual(short[0].api_key, "SecretShort")
        self.assertEqual(short[0].api_secret, "keyshort")
        self.assertEqual(xp.normalize_xf_key_pair("SecretShort", "keyshort"), ("SecretShort", "keyshort", False))

    def test_build_xf_signed_url_matches_dart_hmac_vector(self) -> None:
        url = xp.build_xf_signed_url(
            "ise-api.xfyun.cn",
            "/v2/open-ise",
            "key",
            "secret",
            now_utc=datetime.datetime(2026, 1, 1, 0, 0, 0, tzinfo=datetime.timezone.utc),
        )
        parsed = urlparse(url)
        self.assertEqual(parsed.scheme, "wss")
        self.assertEqual(parsed.netloc, "ise-api.xfyun.cn")
        self.assertEqual(parsed.path, "/v2/open-ise")
        qs = parse_qs(parsed.query)
        self.assertEqual(qs["date"][0], "Thu, 01 Jan 2026 00:00:00 GMT")
        auth_decoded = base64.b64decode(qs["authorization"][0]).decode("utf-8")
        self.assertIn('api_key="key"', auth_decoded)
        self.assertIn('signature="L7fuNjfQ5ojMV+OPnXeFRJJiCrC33/NwCSHa7yqeHkc="', auth_decoded)

    def test_format_english_ise_text_and_split_pcm(self) -> None:
        self.assertEqual(
            xp.format_english_ise_text("read_word", "apple, (fruit)"),
            "\uFEFF[word]\napple",
        )
        self.assertEqual(
            xp.format_english_ise_text("read_chapter", "Hello [Tom]—world!"),
            "\uFEFF[content]\nHello - world!",
        )

        exact_55s = b"\x00" * (55 * 32000)
        self.assertEqual(xp.split_pcm_by_silence(exact_55s), [exact_55s])

        long_pcm = b"\x00" * (130 * 32000)
        chunks = xp.split_pcm_by_silence(long_pcm)
        self.assertGreaterEqual(len(chunks), 3)
        self.assertEqual(sum(len(c) for c in chunks), len(long_pcm))
        for c in chunks:
            self.assertEqual(len(c) % 2, 0)
            self.assertLessEqual(len(c), 55 * 32000)

    def test_rotator_failover_on_quota_codes(self) -> None:
        creds = [
            xp.XfCredential("A", "appA", "kA", "sA"),
            xp.XfCredential("B", "appB", "kB", "sB"),
        ]
        for code in (11200, 11201, 10114):
            with self.subTest(code=code):
                rot = xp.XfKeyPoolRotator()
                seen: list[str] = []

                async def task(cred):
                    seen.append(cred.app_id)
                    if cred.app_id == "appA":
                        raise xp.XfUpstreamError("limit", code=code, key_name=cred.name)
                    return "ok"

                res = asyncio.run(rot.run_with_failover(creds, task))
                self.assertEqual(res, "ok")
                self.assertEqual(seen, ["appA", "appB"])

    def test_evaluate_ise_pcm_frames_and_failover(self) -> None:
        b64_pool = base64.b64encode(
            json.dumps([
                {"name": "A", "appId": "appA", "apiKey": "secretKeyA", "apiSecret": "secretSecA"},
                {"name": "B", "appId": "appB", "apiKey": "secretKeyB", "apiSecret": "secretSecB"},
            ]).encode("utf-8")
        ).decode("ascii")
        expected_xml = '<xml_result><read_chapter accuracy_score="90"/></xml_result>'
        xml_b64 = base64.b64encode(expected_xml.encode("utf-8")).decode("ascii")

        def factory(url, idx):
            if idx == 0:
                return [json.dumps({"code": 11201, "message": "quota secretKeyA secretSecA"})]
            return [json.dumps({"code": 0, "data": {"status": 2, "data": xml_b64}})]

        fake_ws, urls, sent = _make_fake_websockets(factory)
        with mock.patch.dict(sys.modules, {"websockets": fake_ws}):
            xml_out = asyncio.run(
                xp.evaluate_ise_pcm(
                    b"\x01\x00" * 2000,
                    text="Hello world.",
                    category="read_chapter",
                    env={"XF_KEY_POOL_B64": b64_pool},
                    rotator=xp.XfKeyPoolRotator(),
                )
            )
        self.assertEqual(xml_out, expected_xml)
        self.assertEqual(len(urls), 2)
        start_frames = [json.loads(m) for m in sent if '"cmd": "ssb"' in m]
        self.assertEqual(start_frames[-1]["common"]["app_id"], "appB")
        self.assertEqual(start_frames[-1]["business"]["ent"], "en_vip")
        self.assertTrue(start_frames[-1]["business"]["text"].startswith("\uFEFF[content]\n"))
        end_frame = json.loads(sent[-1])
        self.assertEqual(end_frame["business"]["aus"], 4)
        self.assertEqual(end_frame["data"]["status"], 2)

    def test_transcribe_iat_pcm_and_error_redaction(self) -> None:
        env = {
            "XF_APP_ID": "superAppId",
            "XF_API_KEY": "superApiKey",
            "XF_API_SECRET": "superApiSecret",
        }

        def factory_ok(url, idx):
            return [
                json.dumps({
                    "code": 0,
                    "data": {
                        "status": 1,
                        "result": {"ws": [{"cw": [{"w": "Hello "}]}]},
                    },
                }),
                json.dumps({
                    "code": 0,
                    "data": {
                        "status": 2,
                        "result": {"ws": [{"cw": [{"w": "world"}]}]},
                    },
                }),
            ]

        fake_ws, _, sent = _make_fake_websockets(factory_ok)
        with mock.patch.dict(sys.modules, {"websockets": fake_ws}):
            text = asyncio.run(
                xp.transcribe_iat_pcm(
                    b"\x01\x00" * 1000,
                    env=env,
                    rotator=xp.XfKeyPoolRotator(),
                )
            )
        self.assertEqual(text, "Hello world")
        first = json.loads(sent[0])
        self.assertEqual(first["common"]["app_id"], "superAppId")
        self.assertEqual(first["business"]["language"], "en_us")
        self.assertIn("audio", first["data"])

        def factory_err(url, idx):
            return [json.dumps({"code": 10105, "message": "bad superApiKey superApiSecret superAppId"})]

        fake_ws_err, _, _ = _make_fake_websockets(factory_err)
        with mock.patch.dict(sys.modules, {"websockets": fake_ws_err}):
            with self.assertRaises(xp.XfUpstreamError) as ctx:
                asyncio.run(
                    xp.transcribe_iat_pcm(
                        b"\x01\x00" * 100,
                        env=env,
                        rotator=xp.XfKeyPoolRotator(),
                    )
                )
        msg = str(ctx.exception)
        self.assertNotIn("superApiKey", msg)
        self.assertNotIn("superApiSecret", msg)
        self.assertNotIn("superAppId", msg)
        self.assertIn("***", msg)


if __name__ == "__main__":
    unittest.main()
