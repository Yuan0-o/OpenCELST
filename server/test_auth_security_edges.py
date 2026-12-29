#!/usr/bin/env python3
"""Edge-case unit tests for server/auth_security.py."""
from __future__ import annotations

import json
import unittest
from unittest import mock

from server import auth_security as sec


class _FakeReplayGuard:
    def __init__(self) -> None:
        self._seen: dict[str, int] = {}

    def mark_if_unused(self, key: str, exp_ts: int, now_ts: int) -> bool:
        if key in self._seen and self._seen[key] > now_ts:
            return False
        self._seen[key] = exp_ts
        return True


class _FakeResp:
    def __init__(self, body: dict) -> None:
        self._raw = json.dumps(body).encode("utf-8")

    def read(self, n: int = -1) -> bytes:
        return self._raw

    def __enter__(self) -> _FakeResp:
        return self

    def __exit__(self, *args: object) -> None:
        return None


class AuthSecurityEdgeTests(unittest.TestCase):
    def setUp(self) -> None:
        with sec._EXT_IP_CACHE_LOCK:
            sec._EXT_IP_CACHE.clear()

    def test_header_png_and_captcha_code_helpers(self) -> None:
        self.assertEqual(sec._get_header_ci({"X-Test": " val "}, "x-test"), "val")
        self.assertEqual(sec._get_header_ci(None, "x-test"), "")
        self.assertEqual(sec._get_header_ci({"a": "1"}, "missing"), "")

        code = sec.generate_captcha_code(6)
        self.assertEqual(len(code), 6)
        png = sec.render_graphic_captcha_png(code, dark=True)
        self.assertEqual(png[:8], b"\x89PNG\r\n\x1a\n")
        self.assertIn(b"IHDR", png)
        self.assertIn(b"IDAT", png)
        self.assertIn(b"IEND", png)

    def test_captcha_proof_and_graphic_captcha_edges(self) -> None:
        secret = "unit-test-secret-key"
        now = 1700000000
        proof = sec.issue_captcha_proof(secret, "iphash1", purpose="register", ttl_sec=120, current_ts=now)
        self.assertTrue(
            sec.verify_captcha_proof(secret, "iphash1", proof, expected_purpose="register", current_ts=now + 60)
        )
        self.assertFalse(
            sec.verify_captcha_proof(secret, "iphash1", proof, expected_purpose="login", current_ts=now + 60)
        )
        self.assertFalse(
            sec.verify_captcha_proof(secret, "other-ip", proof, expected_purpose="register", current_ts=now + 60)
        )
        self.assertFalse(
            sec.verify_captcha_proof("wrong", "iphash1", proof, expected_purpose="register", current_ts=now + 60)
        )
        self.assertFalse(
            sec.verify_captcha_proof(secret, "iphash1", proof, expected_purpose="register", current_ts=now + 121)
        )
        self.assertFalse(sec.verify_captcha_proof(secret, "iphash1", "bad.token"))

        cap = sec.issue_graphic_captcha(secret, dark=False, current_ts=now)
        tok = cap["captcha_token"]
        info = sec.captcha_replay_info(secret, tok)
        self.assertIsNotNone(info)
        self.assertIsNone(sec.captcha_replay_info("wrong", tok))
        self.assertIsNone(sec.captcha_replay_info(secret, "cap.notint.rand.a.b"))

        guard = _FakeReplayGuard()
        self.assertFalse(sec.consume_graphic_captcha(secret, tok, None, current_ts=now))
        self.assertTrue(sec.consume_graphic_captcha(secret, tok, guard, current_ts=now))
        self.assertFalse(sec.consume_graphic_captcha(secret, tok, guard, current_ts=now))

        ok_bad, _ = sec.verify_graphic_captcha(secret, tok, "WRONG", current_ts=now)
        self.assertFalse(ok_bad)

    def test_ip_helpers_external_intel_and_risk_engine(self) -> None:
        self.assertIsNone(sec._parse_ip(""))
        self.assertIsNone(sec._parse_ip("unknown"))
        self.assertIsNone(sec._parse_ip("not-an-ip"))
        ipv4 = sec._parse_ip("203.0.113.5")
        ipv6 = sec._parse_ip("2001:db8::1")
        nets = sec._parse_networks("203.0.113.0/24, bad-cidr; 2001:db8::/32")
        self.assertTrue(sec._ip_in_networks(ipv4, nets))
        self.assertTrue(sec._ip_in_networks(ipv6, nets))
        self.assertFalse(sec._ip_in_networks(sec._parse_ip("198.51.100.1"), nets))
        self.assertFalse(sec._ip_in_networks(None, nets))

        self.assertEqual(sec._configured_risk_asns({"AUTH_RISK_ASN_LIST": "off"}), frozenset())
        self.assertEqual(sec._configured_risk_asns({"AUTH_RISK_ASN_LIST": "AS13335, 16509"}), frozenset({"13335", "16509"}))
        self.assertEqual(sec._safe_int("bad", 42), 42)
        self.assertEqual(sec._safe_int("7", 42), 7)

        # Private IP bypasses external API
        self.assertIsNone(sec.check_external_ip_intel("127.0.0.1", api_url="https://risk.test/{ip}"))

        # Public IP cached & fraud_score threshold
        with mock.patch("urllib.request.urlopen", return_value=_FakeResp({"fraud_score": 82})) as m_open:
            self.assertTrue(sec.check_external_ip_intel("8.8.8.8", api_url="https://risk.test/check?q={ip}"))
            self.assertTrue(sec.check_external_ip_intel("8.8.8.8", api_url="https://risk.test/check?q={ip}"))
            m_open.assert_called_once()

        # Network error fails open
        with mock.patch("urllib.request.urlopen", side_effect=OSError("timeout")):
            self.assertIsNone(sec.check_external_ip_intel("1.1.1.1", api_url="https://risk.test/check"))

        engine = sec.AuthRiskEngine(max_keys=100)
        engine.clear()
        self.assertIsInstance(engine._prune_dq(engine._login_fail_ip, "1.2.3.4", 60.0, 100.0), object)


if __name__ == "__main__":
    unittest.main(verbosity=2)
