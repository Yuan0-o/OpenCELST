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

    def test_resolve_xf_credentials_demotes_malformed_32_char_pairs(self) -> None:
        valid_hex_key = "0123456789abcdef0123456789abcdef"
        valid_b64_sec = "YjM4Y2FhN2QxOWZkNDg2OWI4ZTFlMmI="
        bad_non_hex_a = "ZZZ456789abcdef0123456789abcdefZ"
        bad_non_hex_b = "YYY456789abcdef0123456789abcdefY"
        pool_b64 = base64.b64encode(
            json.dumps([
                {"name": "PoolKey", "appId": "poolApp1", "apiKey": valid_hex_key, "apiSecret": valid_b64_sec},
            ]).encode("utf-8")
        ).decode("ascii")

        # Malformed 32-char default credential is demoted behind valid pool entry.
        demoted = xp.resolve_xf_credentials({
            "XF_APP_ID": "badApp01",
            "XF_API_KEY": bad_non_hex_a,
            "XF_API_SECRET": bad_non_hex_b,
            "XF_KEY_POOL_B64": pool_b64,
        })
        self.assertEqual([c.name for c in demoted], ["PoolKey", "default"])
        self.assertEqual([c.app_id for c in demoted], ["poolApp1", "badApp01"])

        # Valid 32-char default credential remains ahead of valid pool entry.
        valid_hex_key_2 = "fedcba9876543210fedcba9876543210"
        valid_b64_sec_2 = "MTIzNDU2Nzg5MDEyMzQ1Njc4OTAxMjM="
        kept = xp.resolve_xf_credentials({
            "XF_APP_ID": "goodApp1",
            "XF_API_KEY": valid_hex_key_2,
            "XF_API_SECRET": valid_b64_sec_2,
            "XF_KEY_POOL_B64": pool_b64,
        })
        self.assertEqual([c.name for c in kept], ["default", "PoolKey"])

        # Equal 32-char key == secret is treated as malformed and demoted.
        equal_demoted = xp.resolve_xf_credentials({
            "XF_APP_ID": "eqApp001",
            "XF_API_KEY": valid_hex_key_2,
            "XF_API_SECRET": valid_hex_key_2,
            "XF_KEY_POOL_B64": pool_b64,
        })
        self.assertEqual([c.name for c in equal_demoted], ["PoolKey", "default"])

        # Rotator must never round-robin into a malformed fallback when a healthy credential exists.
        rot = xp.XfKeyPoolRotator()
        picked = [rot.next_available(demoted).name for _ in range(5)]
        self.assertEqual(picked, ["PoolKey"] * 5)

    def test_ws_http_401_failover_and_cooldown_ise_and_iat(self) -> None:
        class _FakeInvalidStatus(Exception):
            def __init__(self, status_code: int, body: bytes) -> None:
                super().__init__(f"server rejected WebSocket connection: HTTP {status_code}")
                self.response = types.SimpleNamespace(status_code=status_code, body=body)

        pool_b64 = base64.b64encode(
            json.dumps([
                {"name": "BadA", "appId": "appA", "apiKey": "0123456789abcdef0123456789abcdef", "apiSecret": "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA"},
                {"name": "GoodB", "appId": "appB", "apiKey": "fedcba9876543210fedcba9876543210", "apiSecret": "BBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBB"},
            ]).encode("utf-8")
        ).decode("ascii")
        expected_xml = '<xml_result><read_chapter total_score="88"/></xml_result>'
        xml_b64 = base64.b64encode(expected_xml.encode("utf-8")).decode("ascii")

        def make_ws(success_incoming: list[str]):
            recorded_urls: list[str] = []
            sent_messages: list[str] = []

            def connect(url, **kwargs):
                recorded_urls.append(url)
                if "appA" in url or "0123456789abcdef" in base64.b64decode(parse_qs(urlparse(url).query)["authorization"][0]).decode("utf-8") or "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA" in base64.b64decode(parse_qs(urlparse(url).query)["authorization"][0]).decode("utf-8"):
                    class _FailConnect:
                        async def __aenter__(self):
                            raise _FakeInvalidStatus(401, b'{"message":"HMAC signature cannot be verified"}')
                        async def __aexit__(self, *_):
                            return False
                    return _FailConnect()
                return _FakeWebSocket(success_incoming, sent_messages)

            return types.SimpleNamespace(connect=connect), recorded_urls

        rot_ise = xp.XfKeyPoolRotator()
        fake_ise_ws, ise_urls = make_ws([json.dumps({"code": 0, "data": {"status": 2, "data": xml_b64}})])
        with mock.patch.dict(sys.modules, {"websockets": fake_ise_ws}):
            out_xml = asyncio.run(
                xp.evaluate_ise_pcm(
                    b"\x01\x00" * 1000,
                    text="Hello.",
                    category="read_chapter",
                    env={"XF_KEY_POOL_B64": pool_b64},
                    rotator=rot_ise,
                )
            )
            self.assertEqual(out_xml, expected_xml)
            # 2 attempts for BadA (normal + swapped retry) + 1 attempt for GoodB
            self.assertEqual(len(ise_urls), 3)

            # Subsequent call must skip cooled-down BadA and go straight to GoodB.
            out_xml_2 = asyncio.run(
                xp.evaluate_ise_pcm(
                    b"\x01\x00" * 1000,
                    text="Hello.",
                    category="read_chapter",
                    env={"XF_KEY_POOL_B64": pool_b64},
                    rotator=rot_ise,
                )
            )
            self.assertEqual(out_xml_2, expected_xml)
            self.assertEqual(len(ise_urls), 4)

        rot_iat = xp.XfKeyPoolRotator()
        fake_iat_ws, iat_urls = make_ws([
            json.dumps({"code": 0, "data": {"status": 2, "result": {"ws": [{"cw": [{"w": "Good morning"}]}]}}})
        ])
        with mock.patch.dict(sys.modules, {"websockets": fake_iat_ws}):
            text = asyncio.run(
                xp.transcribe_iat_pcm(
                    b"\x01\x00" * 1000,
                    env={"XF_KEY_POOL_B64": pool_b64},
                    rotator=rot_iat,
                )
            )
        self.assertEqual(text, "Good morning")
        self.assertEqual(len(iat_urls), 3)

    def test_same_app_id_credentials_failover_without_poisoning_slot(self) -> None:
        class _FakeInvalidStatus(Exception):
            def __init__(self, status_code: int) -> None:
                super().__init__(f"server rejected WebSocket connection: HTTP {status_code}")
                self.response = types.SimpleNamespace(status_code=status_code, body=b"unauthorized")

        shared_app = "sameapp1"
        cred1_key = "11111111111111111111111111111111"
        cred1_sec = "CCCCCCCCCCCCCCCCCCCCCCCCCCCCCCCC"
        cred2_key = "22222222222222222222222222222222"
        cred2_sec = "DDDDDDDDDDDDDDDDDDDDDDDDDDDDDDDD"
        pool_b64 = base64.b64encode(
            json.dumps([
                {"name": "Same1", "appId": shared_app, "apiKey": cred1_key, "apiSecret": cred1_sec},
                {"name": "Same2", "appId": shared_app, "apiKey": cred2_key, "apiSecret": cred2_sec},
            ]).encode("utf-8")
        ).decode("ascii")
        expected_xml = '<xml_result><read_chapter total_score="91"/></xml_result>'
        xml_b64 = base64.b64encode(expected_xml.encode("utf-8")).decode("ascii")

        def connect(url, **kwargs):
            auth = base64.b64decode(parse_qs(urlparse(url).query)["authorization"][0]).decode("utf-8")
            if cred1_key in auth or cred1_sec in auth:
                class _FailConnect:
                    async def __aenter__(self):
                        raise _FakeInvalidStatus(401)
                    async def __aexit__(self, *_):
                        return False
                return _FailConnect()
            return _FakeWebSocket([json.dumps({"code": 0, "data": {"status": 2, "data": xml_b64}})], [])

        rot = xp.XfKeyPoolRotator()
        fake_ws = types.SimpleNamespace(connect=connect)
        with mock.patch.dict(sys.modules, {"websockets": fake_ws}):
            res = asyncio.run(
                xp.evaluate_ise_pcm(
                    b"\x01\x00" * 500,
                    text="Test.",
                    category="read_chapter",
                    env={"XF_KEY_POOL_B64": pool_b64},
                    rotator=rot,
                )
            )
            self.assertEqual(res, expected_xml)
            creds = xp.resolve_xf_credentials({"XF_KEY_POOL_B64": pool_b64})
            self.assertEqual(rot.next_available(creds).name, "Same2")

    def test_single_credential_swapped_key_secret_retry_on_http_401(self) -> None:
        class _FakeInvalidStatus(Exception):
            def __init__(self, status_code: int) -> None:
                super().__init__(f"server rejected WebSocket connection: HTTP {status_code}")
                self.response = types.SimpleNamespace(status_code=status_code, body=b"bad signature")

        env = {
            "XF_APP_ID": "swap1234",
            "XF_API_KEY": "keyA",
            "XF_API_SECRET": "secB",
        }
        expected_xml = '<xml_result><read_chapter total_score="95"/></xml_result>'
        xml_b64 = base64.b64encode(expected_xml.encode("utf-8")).decode("ascii")
        seen_api_keys: list[str] = []

        def connect(url, **kwargs):
            auth = base64.b64decode(parse_qs(urlparse(url).query)["authorization"][0]).decode("utf-8")
            if 'api_key="keyA"' in auth:
                seen_api_keys.append("keyA")
                class _FailConnect:
                    async def __aenter__(self):
                        raise _FakeInvalidStatus(401)
                    async def __aexit__(self, *_):
                        return False
                return _FailConnect()
            seen_api_keys.append("secB")
            return _FakeWebSocket([json.dumps({"code": 0, "data": {"status": 2, "data": xml_b64}})], [])

        fake_ws = types.SimpleNamespace(connect=connect)
        with mock.patch.dict(sys.modules, {"websockets": fake_ws}):
            res = asyncio.run(
                xp.evaluate_ise_pcm(
                    b"\x01\x00" * 500,
                    text="Test.",
                    category="read_chapter",
                    env=env,
                    rotator=xp.XfKeyPoolRotator(),
                )
            )
        self.assertEqual(res, expected_xml)
        self.assertEqual(seen_api_keys, ["keyA", "secB"])

    def test_bounded_concurrency_limiter_limits_queue_caller_and_cancel_safety(self) -> None:
        async def _run() -> None:
            limiter = xp.BoundedConcurrencyLimiter(
                name="test_xf",
                max_concurrent=2,
                max_queue=1,
                queue_wait_sec=0.15,
                per_caller_max_inflight=1,
                retry_after_sec=4,
            )
            order: list[str] = []
            max_seen_active = 0
            cur_active = 0
            gate1 = asyncio.Event()
            gate2 = asyncio.Event()

            async def worker(tag: str, gate: asyncio.Event, caller: str | None) -> None:
                nonlocal cur_active, max_seen_active
                async with limiter.acquire(caller_key=caller):
                    cur_active += 1
                    max_seen_active = max(max_seen_active, cur_active)
                    order.append(f"enter:{tag}")
                    try:
                        await gate.wait()
                    finally:
                        cur_active -= 1
                        order.append(f"exit:{tag}")

            # 1) Fill both active slots (user:1 and None)
            t1 = asyncio.create_task(worker("1", gate1, "user:1"))
            t2 = asyncio.create_task(worker("2", gate2, None))
            await asyncio.sleep(0.02)
            self.assertEqual(limiter.snapshot()["active"], 2)

            # 2) Same caller user:1 rejected immediately with caller_limit
            with self.assertRaises(xp.ConcurrencyLimitError) as ctx_caller:
                async with limiter.acquire(caller_key="user:1"):
                    pass
            self.assertEqual(ctx_caller.exception.reason, "caller_limit")
            self.assertEqual(ctx_caller.exception.retry_after, 4)

            # 3) Different caller user:2 queues (max_queue=1); anonymous caller hits queue_full
            gate3 = asyncio.Event()
            t3 = asyncio.create_task(worker("3", gate3, "user:2"))
            await asyncio.sleep(0.02)
            self.assertEqual(limiter.snapshot()["queued"], 1)

            with self.assertRaises(xp.ConcurrencyLimitError) as ctx_full:
                async with limiter.acquire(caller_key=None):
                    pass
            self.assertEqual(ctx_full.exception.reason, "queue_full")

            # 4) Release slot 1 -> waiter t3 enters seamlessly (FIFO handoff, max active stays 2)
            gate1.set()
            await t1
            await asyncio.sleep(0.02)
            self.assertIn("enter:3", order)
            self.assertEqual(max_seen_active, 2)
            self.assertEqual(limiter.snapshot()["active"], 2)
            self.assertEqual(limiter.snapshot()["queued"], 0)

            # 5) Queue timeout rejects without leaking slot
            t_timeout = asyncio.create_task(worker("timeout", asyncio.Event(), "user:3"))
            with self.assertRaises(xp.ConcurrencyLimitError) as ctx_to:
                await t_timeout
            self.assertEqual(ctx_to.exception.reason, "queue_timeout")

            # 6) Cancelled waiter leaves no leaked slot
            t_cancel = asyncio.create_task(worker("cancel", asyncio.Event(), "user:4"))
            await asyncio.sleep(0.02)
            t_cancel.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await t_cancel

            gate2.set()
            gate3.set()
            await asyncio.gather(t2, t3)
            snap = limiter.snapshot()
            self.assertEqual(snap["active"], 0)
            self.assertEqual(snap["queued"], 0)
            self.assertEqual(snap["total_accepted"], 3)
            self.assertEqual(snap["total_rejected"], 3)

        asyncio.run(_run())

    def test_evaluate_ise_pcm_28676_read_sentence_fallback_and_both_reject(self) -> None:
        env = {"XF_APP_ID": "appFB", "XF_API_KEY": "kFB", "XF_API_SECRET": "sFB"}
        rejected_xml = (
            '<xml_result><read_chapter accuracy_score="100" fluency_score="100" '
            'integrity_score="100" total_score="100" is_rejected="true" '
            'except_info="28676" reject_type="128"/></xml_result>'
        )
        ok_sentence_xml = (
            '<xml_result><read_sentence><rec_paper><read_chapter '
            'accuracy_score="95" fluency_score="93" integrity_score="100" '
            'total_score="95" is_rejected="false" except_info="0" reject_type="0"/>'
            '</rec_paper></read_sentence></xml_result>'
        )

        # Case 1: read_chapter 28676 -> read_sentence succeeds
        seen_cats_1: list[str] = []

        def make_ws(responses: list[str], seen_cats: list[str]):
            idx_box = {"i": 0}

            class _CatWS:
                def __init__(self, xml_payload: str) -> None:
                    self._b64 = base64.b64encode(xml_payload.encode("utf-8")).decode("ascii")

                async def __aenter__(self):
                    return self

                async def __aexit__(self, *_):
                    return False

                async def send(self, message: str) -> None:
                    obj = json.loads(message)
                    biz = obj.get("business") or {}
                    if biz.get("cmd") == "ssb":
                        seen_cats.append(str(biz.get("category") or ""))

                def __aiter__(self):
                    self._emitted = False
                    return self

                async def __anext__(self) -> str:
                    if self._emitted:
                        raise StopAsyncIteration
                    self._emitted = True
                    await asyncio.sleep(0.08)
                    return json.dumps({"code": 0, "data": {"status": 2, "data": self._b64}})

            def connect(url, **kwargs):
                i = idx_box["i"]
                idx_box["i"] += 1
                return _CatWS(responses[i])

            return types.SimpleNamespace(connect=connect)

        fake_ws_ok = make_ws([rejected_xml, ok_sentence_xml], seen_cats_1)
        with mock.patch.dict(sys.modules, {"websockets": fake_ws_ok}):
            out_ok = asyncio.run(
                xp.evaluate_ise_pcm(
                    b"\x01\x00" * 1000,
                    text="Good morning.",
                    category="read_chapter",
                    env=env,
                    rotator=xp.XfKeyPoolRotator(),
                )
            )
        self.assertEqual(seen_cats_1, ["read_chapter", "read_sentence"])
        self.assertEqual(out_ok, ok_sentence_xml)

        # Case 2: both reject -> preserve original read_chapter rejection XML
        seen_cats_2: list[str] = []
        fake_ws_rej = make_ws([rejected_xml, rejected_xml], seen_cats_2)
        with mock.patch.dict(sys.modules, {"websockets": fake_ws_rej}):
            out_rej = asyncio.run(
                xp.evaluate_ise_pcm(
                    b"\x01\x00" * 1000,
                    text="Good morning.",
                    category="read_chapter",
                    env=env,
                    rotator=xp.XfKeyPoolRotator(),
                )
            )
        self.assertEqual(seen_cats_2, ["read_chapter", "read_sentence"])
        self.assertEqual(out_rej, rejected_xml)

    def test_transcribe_iat_pcm_1280_framing_and_partial_timeout_recovery(self) -> None:
        env = {"XF_APP_ID": "appIAT", "XF_API_KEY": "kIAT", "XF_API_SECRET": "sIAT"}
        sent_frames: list[dict] = []

        class _PartialTimeoutWS:
            async def __aenter__(self):
                return self

            async def __aexit__(self, *_):
                return False

            async def send(self, message: str) -> None:
                sent_frames.append(json.loads(message))

            def __aiter__(self):
                self._step = 0
                return self

            async def __anext__(self) -> str:
                if self._step == 0:
                    self._step = 1
                    await asyncio.sleep(0.05)
                    return json.dumps({
                        "code": 0,
                        "data": {
                            "status": 1,
                            "result": {"ws": [{"cw": [{"w": "Partial transcript"}]}]},
                        },
                    })
                # Hang forever to trigger wait_for timeout
                await asyncio.sleep(5.0)
                return ""

        fake_ws = types.SimpleNamespace(connect=lambda url, **kwargs: _PartialTimeoutWS())
        # Stub wait_for timeout via short timeout + mock BYTES_PER_SEC math by passing small timeout
        with mock.patch.dict(sys.modules, {"websockets": fake_ws}), mock.patch.object(
            xp, "_get_rust", return_value=None
        ):
            orig_wait_for = asyncio.wait_for

            async def _fast_wait_for(coro, timeout):
                return await orig_wait_for(coro, timeout=0.15)

            with mock.patch.object(asyncio, "wait_for", side_effect=_fast_wait_for):
                text = asyncio.run(
                    xp.transcribe_iat_pcm(
                        b"\x01\x00" * 1500,  # 3000 bytes -> 1280, 1280, 440 + final empty frame
                        env=env,
                        rotator=xp.XfKeyPoolRotator(),
                    )
                )

        self.assertEqual(text, "Partial transcript")
        self.assertEqual(sent_frames[0]["business"]["vad_eos"], 5000)
        chunk_lens = [len(base64.b64decode(f["data"]["audio"])) for f in sent_frames]
        self.assertEqual(chunk_lens, [1280, 1280, 440, 0])

    def test_transcribe_iat_pcm_multi_segment_bounded_concurrency_order_and_fail_fast(self) -> None:
        env = {"XF_APP_ID": "appMulti", "XF_API_KEY": "kMulti", "XF_API_SECRET": "sMulti"}
        long_pcm = b"\x01\x00" * (130 * 16000)  # 130s -> 3 segments (>= 42s..55s each)

        async def _run_order_and_concurrency() -> str:
            active = 0
            max_active = 0
            call_count = 0

            async def fake_single(cred, all_creds, seg_bytes, timeout):
                nonlocal active, max_active, call_count
                call_count += 1
                idx = call_count
                active += 1
                max_active = max(max_active, active)
                try:
                    # Segment 2 finishes faster than segment 1 to verify order preservation.
                    await asyncio.sleep(0.08 if idx == 1 else (0.02 if idx == 2 else 0.03))
                    return f"seg{idx}"
                finally:
                    active -= 1

            with mock.patch.object(xp, "_iat_single_segment", side_effect=fake_single):
                result = await xp.transcribe_iat_pcm(
                    long_pcm,
                    env=env,
                    rotator=xp.XfKeyPoolRotator(),
                )
            self.assertEqual(call_count, 3)
            self.assertEqual(max_active, 2)
            return result

        out = asyncio.run(_run_order_and_concurrency())
        self.assertEqual(out, "seg1 seg2 seg3")

        async def _run_fail_fast() -> None:
            idx = 0

            async def fake_single_err(cred, all_creds, seg_bytes, timeout):
                nonlocal idx
                idx += 1
                cur = idx
                if cur == 2:
                    await asyncio.sleep(0.01)
                    raise xp.XfUpstreamError("bad segment", code=10105, key_name=cred.name)
                await asyncio.sleep(0.1)
                return f"seg{cur}"

            with mock.patch.object(xp, "_iat_single_segment", side_effect=fake_single_err):
                with self.assertRaises(xp.XfUpstreamError):
                    await xp.transcribe_iat_pcm(
                        long_pcm,
                        env=env,
                        rotator=xp.XfKeyPoolRotator(),
                    )

        asyncio.run(_run_fail_fast())


if __name__ == "__main__":
    unittest.main()
