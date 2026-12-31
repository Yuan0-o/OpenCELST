#!/usr/bin/env python3
"""OpenCELST 认证安全核心单元测试（纯标准库，覆盖图形验证码、滑块人机验证、风险 IP 与异常行为引擎）。"""
from __future__ import annotations

import base64
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SERVER_DIR = Path(__file__).resolve().parent
ROOT_DIR = SERVER_DIR.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from server import auth_core as ac  # noqa: E402
from server import auth_security as sec  # noqa: E402


def _human_trail(target: float, steps: int = 12, duration_ms: int = 480) -> list[list[float]]:
    pts: list[list[float]] = []
    for i in range(steps + 1):
        t = i / steps
        # ease-out 曲线模拟真实手指拖动
        x = target * (1.0 - (1.0 - t) ** 2)
        pts.append([round(t * duration_ms, 1), round(x, 4)])
    return pts


class GraphicCaptchaTests(unittest.TestCase):
    def test_code_alphabet_and_mix_guarantee(self) -> None:
        ambiguous = set("0O1Il")
        self.assertTrue(ambiguous.isdisjoint(set(sec.GRAPHIC_CAPTCHA_ALPHABET)))
        for _ in range(100):
            code = sec.generate_captcha_code()
            self.assertEqual(len(code), 4)
            self.assertTrue(any("A" <= c <= "Z" for c in code), code)
            self.assertTrue(any("2" <= c <= "9" for c in code), code)
            self.assertTrue(set(code).issubset(set(sec.GRAPHIC_CAPTCHA_ALPHABET)), code)

    def test_png_output_dimensions_and_theme_variants(self) -> None:
        light_png = sec.render_graphic_captcha_png("AB23", dark=False)
        dark_png = sec.render_graphic_captcha_png("AB23", dark=True)
        for blob in (light_png, dark_png):
            self.assertTrue(blob.startswith(b"\x89PNG\r\n\x1a\n"))
            self.assertEqual(blob[12:16], b"IHDR")
            width, height = struct.unpack(">II", blob[16:24])
            self.assertEqual((width, height), (156, 52))
            self.assertGreater(len(blob), 500)
        self.assertNotEqual(light_png, dark_png)

    def test_issue_and_verify_single_use_case_insensitive_expiry_and_tamper(self) -> None:
        secret = "cap-test-secret"
        guard = ac.ChallengeReplayGuard()
        t0 = 1_760_000_000
        cap = sec.issue_graphic_captcha(secret, dark=False, current_ts=t0)
        self.assertEqual(cap["length"], 4)
        self.assertEqual(cap["expires_in"], sec.GRAPHIC_CAPTCHA_TTL_SEC)
        self.assertTrue(cap["image_data_url"].startswith("data:image/png;base64,"))
        decoded = base64.b64decode(cap["image_b64"])
        self.assertTrue(decoded.startswith(b"\x89PNG\r\n\x1a\n"))

        # 找到与 ans_hash 匹配的 4 位码，模拟前端用户提交（不泄露明文到 token）
        parts = cap["captcha_token"].split(".")
        self.assertEqual(len(parts), 5)
        _, ts_s, rand, ans_hash, sig = parts

        # 错码会立即消耗 token，防止对同一张图暴力猜解
        ok, err = sec.verify_graphic_captcha(
            secret, cap["captcha_token"], "ZZZZ", replay_guard=guard, current_ts=t0 + 5
        )
        self.assertFalse(ok)
        self.assertIn("不正确", err)
        ok_replay, err_replay = sec.verify_graphic_captcha(
            secret, cap["captcha_token"], "ZZZZ", replay_guard=guard, current_ts=t0 + 6
        )
        self.assertFalse(ok_replay)
        self.assertIn("已使用", err_replay)

        # 篡改签名拒绝
        tampered = f"cap.{ts_s}.{rand}.{ans_hash}.{'0' * 24}"
        ok_t, _ = sec.verify_graphic_captcha(secret, tampered, "AB23", current_ts=t0 + 5)
        self.assertFalse(ok_t)

        # 过期拒绝
        ok_exp, err_exp = sec.verify_graphic_captcha(
            secret,
            cap["captcha_token"],
            "AB23",
            current_ts=t0 + sec.GRAPHIC_CAPTCHA_TTL_SEC + 5,
        )
        self.assertFalse(ok_exp)
        self.assertIn("过期", err_exp)

        # 构造已知明文 token 测试大小写不敏感通过 & 单次使用
        code = "K7M4"
        known_ans = sec._hmac_hex(secret, f"cap-ans:{t0}:deadbeef:{code}", 24)
        known_sig = sec._hmac_hex(secret, f"cap-tok:{t0}.deadbeef.{known_ans}", 24)
        known_tok = f"cap.{t0}.deadbeef.{known_ans}.{known_sig}"
        guard2 = ac.ChallengeReplayGuard()
        ok_pass, err_pass = sec.verify_graphic_captcha(
            secret, known_tok, "  k7m4 ", replay_guard=guard2, current_ts=t0 + 10
        )
        self.assertTrue(ok_pass, err_pass)
        self.assertEqual(err_pass, "")
        ok_twice, _ = sec.verify_graphic_captcha(
            secret, known_tok, "K7M4", replay_guard=guard2, current_ts=t0 + 11
        )
        self.assertFalse(ok_twice)

    def test_deferred_consume_keeps_token_on_valid_code_and_burns_on_wrong_code(self) -> None:
        secret = "cap-defer-secret"
        t0 = 1_760_000_000

        # 1) Correct captcha with consume_on_success=False stays valid until consumed.
        code_ok = "H5W8"
        ans_ok = sec._hmac_hex(secret, f"cap-ans:{t0}:a1b2c3d4:{code_ok}", 24)
        sig_ok = sec._hmac_hex(secret, f"cap-tok:{t0}.a1b2c3d4.{ans_ok}", 24)
        tok_ok = f"cap.{t0}.a1b2c3d4.{ans_ok}.{sig_ok}"
        guard_ok = ac.ChallengeReplayGuard()
        self.assertEqual(
            sec.verify_graphic_captcha(
                secret,
                tok_ok,
                "h5w8",
                replay_guard=guard_ok,
                current_ts=t0 + 5,
                consume_on_success=False,
            ),
            (True, ""),
        )
        # Re-submitting after wrong password still passes.
        self.assertEqual(
            sec.verify_graphic_captcha(
                secret,
                tok_ok,
                "H5W8",
                replay_guard=guard_ok,
                current_ts=t0 + 8,
                consume_on_success=False,
            ),
            (True, ""),
        )
        # After action succeeds, consume marks it used.
        self.assertTrue(sec.consume_graphic_captcha(secret, tok_ok, guard_ok, current_ts=t0 + 9))
        ok_after, err_after = sec.verify_graphic_captcha(
            secret,
            tok_ok,
            "H5W8",
            replay_guard=guard_ok,
            current_ts=t0 + 10,
            consume_on_success=False,
        )
        self.assertFalse(ok_after)
        self.assertIn("已使用", err_after)

        # 2) Wrong guess immediately burns token even when consume_on_success=False.
        code_bad = "R3N9"
        ans_bad = sec._hmac_hex(secret, f"cap-ans:{t0}:dead1234:{code_bad}", 24)
        sig_bad = sec._hmac_hex(secret, f"cap-tok:{t0}.dead1234.{ans_bad}", 24)
        tok_bad = f"cap.{t0}.dead1234.{ans_bad}.{sig_bad}"
        guard_bad = ac.ChallengeReplayGuard()
        ok_wrong, err_wrong = sec.verify_graphic_captcha(
            secret,
            tok_bad,
            "ZZZZ",
            replay_guard=guard_bad,
            current_ts=t0 + 5,
            consume_on_success=False,
        )
        self.assertFalse(ok_wrong)
        self.assertIn("不正确", err_wrong)
        ok_retry, err_retry = sec.verify_graphic_captcha(
            secret,
            tok_bad,
            code_bad,
            replay_guard=guard_bad,
            current_ts=t0 + 6,
            consume_on_success=False,
        )
        self.assertFalse(ok_retry)
        self.assertIn("已使用", err_retry)


class HumanSliderTests(unittest.TestCase):
    def test_valid_drag_issues_single_use_bound_token_and_rejects_bots(self) -> None:
        secret = "hv-test-secret"
        ip_a = "iphash-aaa"
        ip_b = "iphash-bbb"
        t0 = 1_760_000_000
        ch_guard = ac.ChallengeReplayGuard()
        tok_guard = ac.ChallengeReplayGuard()

        ch = sec.issue_human_challenge(secret, ip_a, purpose="login", current_ts=t0)
        self.assertGreaterEqual(ch["target_ratio"], 0.58)
        self.assertLessEqual(ch["target_ratio"], 0.86)

        # 合法拖动通过
        ok, err, hvpass = sec.verify_human_slider(
            secret,
            ip_a,
            ch["hv_token"],
            position=ch["target_ratio"],
            duration_ms=480,
            trail=_human_trail(ch["target_ratio"], steps=12, duration_ms=480),
            challenge_replay_guard=ch_guard,
            current_ts=t0 + 2,
        )
        self.assertTrue(ok, err)
        self.assertIsNotNone(hvpass)

        # 重放挑战失败
        ok_ch_replay, _, _ = sec.verify_human_slider(
            secret,
            ip_a,
            ch["hv_token"],
            position=ch["target_ratio"],
            duration_ms=480,
            trail=_human_trail(ch["target_ratio"], steps=12, duration_ms=480),
            challenge_replay_guard=ch_guard,
            current_ts=t0 + 3,
        )
        self.assertFalse(ok_ch_replay)

        # 错误用途 / 错误 IP 均拒绝
        self.assertFalse(
            sec.verify_human_token(
                secret, ip_a, hvpass or "", expected_purpose="register", replay_guard=tok_guard, current_ts=t0 + 4
            )
        )
        self.assertFalse(
            sec.verify_human_token(
                secret, ip_b, hvpass or "", expected_purpose="login", replay_guard=tok_guard, current_ts=t0 + 4
            )
        )

        # 合法 IP + 合法用途仅可通过一次
        self.assertTrue(
            sec.verify_human_token(
                secret, ip_a, hvpass or "", expected_purpose="login", replay_guard=tok_guard, current_ts=t0 + 4
            )
        )
        self.assertFalse(
            sec.verify_human_token(
                secret, ip_a, hvpass or "", expected_purpose="login", replay_guard=tok_guard, current_ts=t0 + 5
            )
        )

        # 机器人极速拖动 (< 180ms) 拒绝
        ch_fast = sec.issue_human_challenge(secret, ip_a, purpose="register", current_ts=t0)
        ok_fast, msg_fast, _ = sec.verify_human_slider(
            secret,
            ip_a,
            ch_fast["hv_token"],
            position=ch_fast["target_ratio"],
            duration_ms=60,
            trail=_human_trail(ch_fast["target_ratio"], steps=8, duration_ms=60),
            current_ts=t0 + 1,
        )
        self.assertFalse(ok_fast)
        self.assertIn("过快", msg_fast)

        # 点数不足拒绝
        ch_short = sec.issue_human_challenge(secret, ip_a, purpose="register", current_ts=t0)
        ok_short, _, _ = sec.verify_human_slider(
            secret,
            ip_a,
            ch_short["hv_token"],
            position=ch_short["target_ratio"],
            duration_ms=400,
            trail=[[0, 0.0], [400, ch_short["target_ratio"]]],
            current_ts=t0 + 1,
        )
        self.assertFalse(ok_short)

        # 未对齐缺口拒绝（拖动距离 >= 0.30 以专门命中对齐校验）
        ch_miss = sec.issue_human_challenge(secret, ip_a, purpose="register", current_ts=t0)
        miss_pos = 0.40
        ok_miss, msg_miss, _ = sec.verify_human_slider(
            secret,
            ip_a,
            ch_miss["hv_token"],
            position=miss_pos,
            duration_ms=500,
            trail=_human_trail(miss_pos, steps=10, duration_ms=500),
            current_ts=t0 + 1,
        )
        self.assertFalse(ok_miss)
        self.assertIn("未对齐", msg_miss)


class RiskEngineTests(unittest.TestCase):
    def setUp(self) -> None:
        self.engine = sec.AuthRiskEngine()
        self.browser_ua = "Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) AppleWebKit/605.1.15"

    def test_normal_and_loopback_ips_low_risk_but_register_always_required(self) -> None:
        r_pub = self.engine.evaluate(
            "203.0.113.10",
            "h-pub",
            {"user-agent": self.browser_ua},
            scene="login",
            env={},
            now=100.0,
        )
        self.assertFalse(r_pub.require_human_verify)
        self.assertEqual(r_pub.level, "low")

        r_local = self.engine.evaluate(
            "127.0.0.1",
            "h-local",
            {"user-agent": self.browser_ua},
            scene="login",
            env={},
            now=100.0,
        )
        self.assertFalse(r_local.require_human_verify)

        r_reg = self.engine.evaluate(
            "203.0.113.10",
            "h-pub",
            {"user-agent": self.browser_ua},
            scene="register",
            env={},
            now=100.0,
        )
        self.assertTrue(r_reg.require_human_verify)

    def test_ip_risk_signals_and_allowlist_behavior(self) -> None:
        # Blocklist
        r_blk = self.engine.evaluate(
            "198.51.100.9",
            "h1",
            {"user-agent": self.browser_ua},
            env={"AUTH_RISK_IP_BLOCKLIST": "198.51.100.0/24"},
            now=100.0,
        )
        self.assertTrue(r_blk.require_human_verify)
        self.assertTrue(r_blk.is_risk_ip)
        self.assertIn("ip_blocklist", r_blk.reasons)

        # Tor exit node
        r_tor = self.engine.evaluate(
            "198.51.100.1",
            "h2",
            {"user-agent": self.browser_ua, "CF-IPCountry": "T1"},
            env={},
            now=100.0,
        )
        self.assertTrue(r_tor.require_human_verify)
        self.assertIn("tor_exit_node", r_tor.reasons)

        # CF Threat Score
        r_cf = self.engine.evaluate(
            "198.51.100.2",
            "h3",
            {"user-agent": self.browser_ua, "CF-Threat-Score": "25"},
            env={},
            now=100.0,
        )
        self.assertTrue(r_cf.require_human_verify)
        self.assertIn("cf_threat_score", r_cf.reasons)

        # Datacenter ASN (DigitalOcean 14061)
        r_asn = self.engine.evaluate(
            "198.51.100.3",
            "h4",
            {"user-agent": self.browser_ua, "CF-IPASN": "14061"},
            env={},
            now=100.0,
        )
        self.assertTrue(r_asn.require_human_verify)
        self.assertIn("datacenter_asn", r_asn.reasons)

        # Disable ASN list
        r_asn_off = self.engine.evaluate(
            "198.51.100.3",
            "h4",
            {"user-agent": self.browser_ua, "CF-IPASN": "14061"},
            env={"AUTH_RISK_ASN_LIST": "none"},
            now=100.0,
        )
        self.assertFalse(r_asn_off.require_human_verify)

        # Proxy headers
        r_proxy = self.engine.evaluate(
            "198.51.100.4",
            "h5",
            {"user-agent": self.browser_ua, "Via": "1.1 squid", "CF-Threat-Score": "8"},
            env={},
            now=100.0,
        )
        self.assertTrue(r_proxy.require_human_verify)
        self.assertIn("proxy_headers", r_proxy.reasons)
        self.assertNotIn("检测到检测到", r_proxy.summary)

        # Suspicious script UA vs OpenCELST native client exemption
        r_bot = self.engine.evaluate(
            "198.51.100.5",
            "h6",
            {"user-agent": "python-requests/2.31.0"},
            env={},
            now=100.0,
        )
        self.assertTrue(r_bot.require_human_verify)
        self.assertIn("suspicious_ua", r_bot.reasons)
        self.assertNotIn("检测到检测到", r_bot.summary)

        r_native = self.engine.evaluate(
            "198.51.100.5",
            "h6",
            {"user-agent": "OpenCELST/0.0.1 (Android)"},
            env={},
            now=100.0,
        )
        self.assertFalse(r_native.require_human_verify)

        # CIDR file hot load (use routable public CIDR so is_global is True in Python 3.12)
        with tempfile.TemporaryDirectory() as td:
            cidr_path = Path(td) / "risk.cidr"
            cidr_path.write_text("# test proxy range\n93.184.216.0/24\n", encoding="utf-8")
            r_cidr = self.engine.evaluate(
                "93.184.216.34",
                "h7",
                {"user-agent": self.browser_ua},
                env={"AUTH_RISK_CIDR_FILE": str(cidr_path)},
                now=100.0,
            )
            self.assertTrue(r_cidr.require_human_verify)
            self.assertIn("risk_cidr_list", r_cidr.reasons)

        # External IP intel
        r_ext = self.engine.evaluate(
            "203.0.113.50",
            "h8",
            {"user-agent": self.browser_ua},
            env={},
            external_risk=True,
            now=100.0,
        )
        self.assertTrue(r_ext.require_human_verify)
        self.assertIn("external_ip_intel", r_ext.reasons)

        # Allowlist skips IP risk signals but still evaluates behavioral anomalies
        self.engine.record_logout("h-allow", user_id="10000001", now=100.0)
        self.engine.record_logout("h-allow", user_id="10000001", now=110.0)
        r_allow = self.engine.evaluate(
            "198.51.100.9",
            "h-allow",
            {"user-agent": "python-requests/2.31.0", "CF-IPCountry": "T1"},
            user_id="10000001",
            env={
                "AUTH_RISK_IP_ALLOWLIST": "198.51.100.0/24",
                "AUTH_RISK_IP_BLOCKLIST": "198.51.100.0/24",
            },
            now=120.0,
        )
        self.assertFalse(r_allow.is_risk_ip)
        self.assertTrue(r_allow.is_behavioral_anomaly)
        self.assertIn("frequent_logout", r_allow.reasons)
        self.assertTrue(r_allow.require_human_verify)

        # ASN allowlist & extra_block_asns/extra_allow_asns
        r_asn_blk = self.engine.evaluate(
            "203.0.113.50",
            "h-asn1",
            {"user-agent": self.browser_ua, "CF-IPAsn": "AS64500"},
            env={},
            extra_block_asns=["64500"],
            now=130.0,
        )
        self.assertIn("datacenter_asn", r_asn_blk.reasons)
        r_asn_allow = self.engine.evaluate(
            "203.0.113.50",
            "h-asn2",
            {"user-agent": self.browser_ua, "CF-IPAsn": "AS64500"},
            env={"AUTH_RISK_ALLOW_ASN_LIST": "AS64500"},
            extra_block_asns=["64500"],
            now=135.0,
        )
        self.assertNotIn("datacenter_asn", r_asn_allow.reasons)

        # Explicit DB ip_whitelisted=True skips both IP risk and behavioral anomalies (except register)
        self.engine.record_logout("h-dbwl", user_id="10000009", now=140.0)
        self.engine.record_logout("h-dbwl", user_id="10000009", now=145.0)
        r_dbwl = self.engine.evaluate(
            "198.51.100.99",
            "h-dbwl",
            {"user-agent": "python-requests/2.31.0", "CF-IPCountry": "T1"},
            user_id="10000009",
            env={"AUTH_RISK_IP_BLOCKLIST": "198.51.100.0/24"},
            ip_whitelisted=True,
            now=150.0,
        )
        self.assertFalse(r_dbwl.require_human_verify)
        self.assertEqual(r_dbwl.score, 0)

    def test_behavioral_anomalies_and_reset_after_verified_login(self) -> None:
        # 3 logouts from same IP triggers frequent_logout
        for i in range(3):
            self.engine.record_logout("h-lo", now=200.0 + i * 10)
        r_lo = self.engine.evaluate(
            "203.0.113.10", "h-lo", {"user-agent": self.browser_ua}, env={}, now=230.0
        )
        self.assertTrue(r_lo.require_human_verify)
        self.assertIn("frequent_logout", r_lo.reasons)

        # Passing human verification on login clears short-term anomalies
        self.engine.record_login_success("h-lo", "10000001", verified_human=True, now=240.0)
        r_cleared = self.engine.evaluate(
            "203.0.113.10", "h-lo", {"user-agent": self.browser_ua}, env={}, now=245.0
        )
        self.assertFalse(r_cleared.require_human_verify)

        # 3 login failures trigger login_failures
        for i in range(3):
            self.engine.record_login_failure("h-fail", "alice", now=300.0 + i)
        r_fail = self.engine.evaluate(
            "203.0.113.10", "h-fail", {"user-agent": self.browser_ua}, account_key="alice", env={}, now=310.0
        )
        self.assertTrue(r_fail.require_human_verify)
        self.assertIn("login_failures", r_fail.reasons)

        # 3 distinct accounts on same IP trigger multi_account_switch
        for idx, uid in enumerate(("10000001", "10000002", "10000003")):
            self.engine.record_login_success("h-sw", uid, now=400.0 + idx)
        r_sw = self.engine.evaluate(
            "203.0.113.10", "h-sw", {"user-agent": self.browser_ua}, env={}, now=410.0
        )
        self.assertTrue(r_sw.require_human_verify)
        self.assertIn("multi_account_switch", r_sw.reasons)

        # High auth velocity (>= 6 in 5m)
        for i in range(6):
            self.engine.record_auth_velocity("h-vel", now=500.0 + i)
        r_vel = self.engine.evaluate(
            "203.0.113.10", "h-vel", {"user-agent": self.browser_ua}, env={}, now=510.0
        )
        self.assertTrue(r_vel.require_human_verify)
        self.assertIn("high_auth_velocity", r_vel.reasons)


class SecurityRouteAndStaticContractsTests(unittest.TestCase):
    def test_auth_py_wires_captcha_slider_and_risk_endpoints(self) -> None:
        src = (SERVER_DIR / "auth.py").read_text(encoding="utf-8")
        for token in (
            "/api/auth/captcha",
            "/api/auth/captcha/",
            "/api/auth/human-verify/challenge",
            "/api/auth/human-verify/verify",
            "/api/auth/risk-status",
            '"require_graphic_captcha": True',
            '"graphic_captcha_always_enabled": True',
            "def _check_graphic_captcha(",
            "sec.verify_graphic_captcha",
            "_verify_human_proof",
            "verify_captcha_payload",
            "verify_human_payload",
            "RISK_ENGINE.record_logout",
            "RISK_ENGINE.record_login_failure",
            "RISK_ENGINE.record_login_success",
            "human_verification_required",
        ):
            self.assertIn(token, src, token)

        for fn_name in ("async def register(", "async def login(", "async def password_reset("):
            start = src.index(fn_name)
            end = src.index("\n\n@router.", start)
            body = src[start:end]
            self.assertIn("_check_graphic_captcha(payload, iph, ip=ip)", body, fn_name)

    def test_login_and_signup_html_include_security_ui_and_valid_js(self) -> None:
        login_html = (ROOT_DIR / "landing" / "login" / "index.html").read_text(encoding="utf-8")
        signup_html = (ROOT_DIR / "landing" / "signup" / "index.html").read_text(encoding="utf-8")

        for tok in (
            "/api/auth/risk-status?scene=login",
            "/api/auth/captcha?theme=",
            "loginCaptchaCode",
            "rsCaptchaCode",
            "captcha_token",
            "captcha_code",
            "/api/auth/human-verify/challenge",
            "/api/auth/human-verify/verify",
            "openHumanVerifyModal",
            "human_verification_required",
            "hvModal",
            "-webkit-tap-highlight-color:transparent",
        ):
            self.assertIn(tok, login_html, tok)

        for tok in (
            "/api/auth/captcha?theme=",
            "captchaCode",
            "captchaImg",
            "hvInline",
            "mountHumanSlider",
            "human_token",
            "captcha_token",
            "captcha_code",
            "hvModal",
        ):
            self.assertIn(tok, signup_html, tok)

        for forbidden in ("4 位数字或字母", "4位数字或字母", "点击图片刷新", "换一张", "cap-hint", "data-theme"):
            if forbidden == "data-theme":
                self.assertNotIn("attributeFilter: ['data-theme']", login_html)
                self.assertNotIn("attributeFilter: ['data-theme']", signup_html)
            else:
                self.assertNotIn(forbidden, login_html, forbidden)
                self.assertNotIn(forbidden, signup_html, forbidden)

        self.assertIn("isCaptchaError", login_html)
        self.assertIn("isCaptchaError", signup_html)
        self.assertNotIn("loginCaptchaBtn').addEventListener('click'", login_html)
        self.assertNotIn("rsCaptchaBtn').addEventListener('click'", login_html)
        self.assertNotIn("captchaBtn').addEventListener('click'", signup_html)
        self.assertIn("object-fit:contain", login_html)
        self.assertIn("object-fit:contain", signup_html)

        node = shutil.which("node")
        if node:
            for name, content in (("login", login_html), ("signup", signup_html)):
                m_script = re.search(r"<script>\n(\(function\(\)\{.*?\}\)\(\);)\n</script>", content, re.S)
                self.assertIsNotNone(m_script, name)
                proc = subprocess.run(
                    [node, "-e", f"new Function({m_script.group(1)!r});"],
                    capture_output=True,
                    text=True,
                    check=False,
                )
                self.assertEqual(proc.returncode, 0, f"{name} JS error: {proc.stderr}")


if __name__ == "__main__":
    unittest.main()
