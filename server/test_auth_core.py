#!/usr/bin/env python3
"""OpenCELST 统一账号系统单元测试（纯标准库，可在无 pip 依赖的 CI 环境直接运行）。"""
from __future__ import annotations

import base64
import os
import re
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

SERVER_DIR = Path(__file__).resolve().parent
ROOT_DIR = SERVER_DIR.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from server import auth_core as ac  # noqa: E402

# 最小 1x1 PNG
_TINY_PNG_B64 = (
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=="
)


class AuthCoreTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.db_path = Path(self._tmp.name) / "accounts.db"
        self.avatar_dir = Path(self._tmp.name) / "avatars"
        self.store = ac.AccountStore(self.db_path, avatar_dir=self.avatar_dir, secret="test-secret-xyz")

    def tearDown(self) -> None:
        self.store.close()
        self._tmp.cleanup()

    def test_register_generates_unique_8_digit_id_and_login_variants(self) -> None:
        r1 = self.store.register_user(username="ZZY", password="88888888")
        r2 = self.store.register_user(username="LZD", password="88888888")

        self.assertRegex(r1["user_id"], r"^\d{8}$")
        self.assertRegex(r2["user_id"], r"^\d{8}$")
        self.assertNotEqual(r1["user_id"], r2["user_id"])

        pub1 = self.store.public_user_dict(r1)
        pub2 = self.store.public_user_dict(r2)
        self.assertEqual(pub1["avatar_initial"], "Z")
        self.assertEqual(pub2["avatar_initial"], "L")
        self.assertIsNone(pub1["email"])
        self.assertIsNone(pub1["avatar_url"])

        # Login by username (case-sensitive) and 8-digit user_id
        self.assertEqual(self.store.verify_login("ZZY", "88888888")["user_id"], r1["user_id"])
        self.assertEqual(self.store.verify_login(r1["user_id"], "88888888")["user_id"], r1["user_id"])
        with self.assertRaises(ac.UnauthorizedError):
            self.store.verify_login("zzy", "88888888")
        with self.assertRaises(ac.UnauthorizedError):
            self.store.verify_login("ZZY", "wrongpass")

        # Reject exact-case duplicate username with specific message & field
        with self.assertRaises(ac.ConflictError) as dup_ctx:
            self.store.register_user(username="ZZY", password="88888888")
        self.assertEqual(str(dup_ctx.exception), "该用户名已被使用，请换一个昵称")
        self.assertEqual(dup_ctx.exception.extra.get("field"), "username")

        # Case-insensitive duplicate username is rejected to prevent login collisions
        with self.assertRaises(ac.ConflictError) as dup_lower_ctx:
            self.store.register_user(username="zzy", password="99999999")
        self.assertEqual(str(dup_lower_ctx.exception), "该用户名已被使用，请换一个昵称")
        self.assertEqual(dup_lower_ctx.exception.extra.get("field"), "username")

        # Reject pure 8-digit usernames to avoid colliding with user_id
        with self.assertRaises(ac.AuthError):
            self.store.register_user(username="12345678", password="88888888")

    def test_single_session_guarantee_and_logout(self) -> None:
        u1 = self.store.register_user(username="UserOne", password="password1")
        u2 = self.store.register_user(username="UserTwo", password="password2")

        tok1 = self.store.create_session(u1["user_id"])
        self.assertEqual(self.store.get_user_by_session(tok1)["user_id"], u1["user_id"])

        # Multi-session support preserves prior sessions (up to cap 10) across updates/devices
        tok1_new = self.store.create_session(u1["user_id"])
        self.assertEqual(self.store.get_user_by_session(tok1)["user_id"], u1["user_id"])
        self.assertEqual(self.store.get_user_by_session(tok1_new)["user_id"], u1["user_id"])

        # Switching account with revoke_token revokes the switched-from session when u2 logs in
        tok2 = self.store.create_session(u2["user_id"], revoke_token=tok1_new)
        self.assertIsNone(self.store.get_user_by_session(tok1_new))
        self.assertEqual(self.store.get_user_by_session(tok2)["user_id"], u2["user_id"])

        # Logout revokes session completely
        self.store.revoke_session(tok2)
        self.assertIsNone(self.store.get_user_by_session(tok2))

    def test_email_otp_30min_ttl_and_15day_rebind_cooldown(self) -> None:
        t0 = 1_760_000_000
        # Disposable email rejected
        with self.assertRaises(ac.AuthError):
            ac.validate_email("bot@mailinator.com")

        # Signup OTP expired after 30 min
        code_exp = self.store.create_email_code(email="a@example.com", purpose="bind_signup", current_ts=t0)
        self.assertRegex(code_exp, r"^\d{6}$")
        with self.assertRaises(ac.AuthError):
            self.store.register_user(
                username="ExpiredUser",
                password="password1",
                email="a@example.com",
                email_code=code_exp,
                current_ts=t0 + 1801,
            )

        # Valid signup with email binding
        code_ok = self.store.create_email_code(email="alice@example.com", purpose="bind_signup", current_ts=t0)
        u = self.store.register_user(
            username="Alice",
            password="password1",
            email="alice@example.com",
            email_code=code_ok,
            current_ts=t0 + 60,
        )
        self.assertEqual(u["email"], "alice@example.com")
        # Login by bound email works
        self.assertEqual(self.store.verify_login("ALICE@example.com", "password1")["user_id"], u["user_id"])

        # Registration day grants immediate 1st rebind opportunity (anchored to created_at)
        t_first = t0 + 120
        code_first = self.store.create_email_code(
            email="alice2@example.com", purpose="change_email", user_id=u["user_id"], current_ts=t_first
        )
        u2 = self.store.bind_email(user_id=u["user_id"], email="alice2@example.com", code=code_first, current_ts=t_first)
        self.assertEqual(u2["email"], "alice2@example.com")

        # Second rebind within the same 15-day registration cycle is locked
        with self.assertRaises(ac.CooldownError):
            self.store.check_email_bind_allowed(u["user_id"], "alice3@example.com", current_ts=t0 + 60 + 14 * 86400)

        # After the cycle rolls over (day 16), rebind is allowed again
        t_after = t0 + 60 + 15 * 86400 + 1
        code_rebind = self.store.create_email_code(
            email="alice3@example.com", purpose="change_email", user_id=u["user_id"], current_ts=t_after
        )
        u3 = self.store.bind_email(user_id=u["user_id"], email="alice3@example.com", code=code_rebind, current_ts=t_after)
        self.assertEqual(u3["email"], "alice3@example.com")

        # Unused cycle rolls over cleanly (never locks out on day 46 if cycle 2 was unused)
        self.assertIsNone(
            ac.compute_cycle_next_available(t0 + 60, t_after, 15 * 86400, t0 + 60 + 46 * 86400)
        )

    def test_password_change_rules_and_reset(self) -> None:
        t0 = 1_760_000_000
        code = self.store.create_email_code(email="bob@example.com", purpose="bind_signup", current_ts=t0)
        u = self.store.register_user(
            username="Bob",
            password="password1",
            email="bob@example.com",
            email_code=code,
            current_ts=t0,
        )

        # Wrong current password rejected
        with self.assertRaises(ac.AuthError):
            self.store.change_password(
                user_id=u["user_id"], current_password="wrong", new_password="password2", current_ts=t0 + 10
            )
        # Same password rejected
        with self.assertRaises(ac.AuthError):
            self.store.change_password(
                user_id=u["user_id"], current_password="password1", new_password="password1", current_ts=t0 + 10
            )
        # First 3 consecutive changes succeed immediately with no 7-day cooldown
        self.assertFalse(self.store.requires_password_change_human_verify(u["user_id"], current_ts=t0 + 10))
        self.store.change_password(
            user_id=u["user_id"], current_password="password1", new_password="password2", current_ts=t0 + 10
        )
        self.assertFalse(self.store.requires_password_change_human_verify(u["user_id"], current_ts=t0 + 20))
        self.store.change_password(
            user_id=u["user_id"], current_password="password2", new_password="password3", current_ts=t0 + 20
        )
        self.assertFalse(self.store.requires_password_change_human_verify(u["user_id"], current_ts=t0 + 30))
        self.store.change_password(
            user_id=u["user_id"], current_password="password3", new_password="password3b", current_ts=t0 + 30
        )
        # 4th consecutive change requires human verification, and passing it resets the streak
        self.assertTrue(self.store.requires_password_change_human_verify(u["user_id"], current_ts=t0 + 40))
        self.store.change_password(
            user_id=u["user_id"],
            current_password="password3b",
            new_password="password3c",
            human_verified=True,
            current_ts=t0 + 40,
        )
        self.assertFalse(self.store.requires_password_change_human_verify(u["user_id"], current_ts=t0 + 50))
        self.assertEqual(self.store.verify_login("Bob", "password3c")["user_id"], u["user_id"])

        # Email password reset revokes active sessions
        tok = self.store.create_session(u["user_id"], current_ts=t0 + 8 * 86400)
        r_code = self.store.create_email_code(
            email="bob@example.com", purpose="reset_password", user_id=u["user_id"], current_ts=t0 + 8 * 86400
        )
        self.store.reset_password_with_email(
            email="bob@example.com", code=r_code, new_password="password4", current_ts=t0 + 8 * 86400 + 5
        )
        self.assertIsNone(self.store.get_user_by_session(tok, current_ts=t0 + 8 * 86400 + 10))
        self.assertEqual(
            self.store.get_session_revocation(tok, current_ts=t0 + 8 * 86400 + 10),
            ac.SESSION_REVOKED_REASON_PASSWORD_RESET,
        )
        self.assertFalse(self.store.refresh_session_if_needed(tok, current_ts=t0 + 8 * 86400 + 10))
        self.assertEqual(self.store.verify_login("Bob", "password4")["user_id"], u["user_id"])

    def test_session_revocation_on_reset_change_cap_and_defense_in_depth(self) -> None:
        t0 = 1_760_100_000
        code = self.store.create_email_code(email="rev@example.com", purpose="bind_signup", current_ts=t0)
        u = self.store.register_user(
            username="RevUser", password="password1", email="rev@example.com", email_code=code, current_ts=t0
        )
        other = self.store.register_user(username="RevOther", password="password9", current_ts=t0)
        tok_other = self.store.create_session(other["user_id"], current_ts=t0)

        # 1. Fill up to SESSION_MAX_PER_USER, reset password -> tombstones don't consume active cap
        old_toks = [
            self.store.create_session(u["user_id"], ua=f"Device-{i}", current_ts=t0 + i)
            for i in range(ac.SESSION_MAX_PER_USER)
        ]
        r_code = self.store.create_email_code(
            email="rev@example.com", purpose="reset_password", user_id=u["user_id"], current_ts=t0 + 20
        )
        self.store.reset_password_with_email(
            email="rev@example.com", code=r_code, new_password="password2", current_ts=t0 + 25
        )
        for ot in old_toks:
            self.assertIsNone(self.store.get_user_by_session(ot, current_ts=t0 + 30))
            self.assertEqual(
                self.store.get_session_revocation(ot, current_ts=t0 + 30),
                ac.SESSION_REVOKED_REASON_PASSWORD_RESET,
            )
            self.assertFalse(self.store.refresh_session_if_needed(ot, current_ts=t0 + 30))
        self.assertEqual(self.store.get_user_by_session(tok_other, current_ts=t0 + 30)["user_id"], other["user_id"])

        new_toks = [
            self.store.create_session(u["user_id"], ua=f"NewDev-{i}", current_ts=t0 + 40 + i)
            for i in range(ac.SESSION_MAX_PER_USER)
        ]
        for nt in new_toks:
            self.assertEqual(self.store.get_user_by_session(nt, current_ts=t0 + 60)["user_id"], u["user_id"])

        # 2. Multi-device change_password revokes other devices with password_change; current device gets fresh session
        tok_a = new_toks[0]
        tok_b = new_toks[1]
        tok_c = new_toks[2]
        self.store.change_password(
            user_id=u["user_id"], current_password="password2", new_password="password3", current_ts=t0 + 100
        )
        tok_a_new = self.store.create_session(u["user_id"], revoke_token=tok_a, current_ts=t0 + 100)
        self.assertEqual(self.store.get_user_by_session(tok_a_new, current_ts=t0 + 105)["user_id"], u["user_id"])
        self.assertIsNone(self.store.get_session_revocation(tok_a_new, current_ts=t0 + 105))
        self.assertIsNone(self.store.get_user_by_session(tok_a, current_ts=t0 + 105))
        for other_dev_tok in (tok_b, tok_c):
            self.assertIsNone(self.store.get_user_by_session(other_dev_tok, current_ts=t0 + 105))
            self.assertEqual(
                self.store.get_session_revocation(other_dev_tok, current_ts=t0 + 105),
                ac.SESSION_REVOKED_REASON_PASSWORD_CHANGE,
            )
            self.assertFalse(self.store.refresh_session_if_needed(other_dev_tok, current_ts=t0 + 105))
        self.assertEqual(self.store.get_user_by_session(tok_other, current_ts=t0 + 105)["user_id"], other["user_id"])

        # 3. Defense-in-depth: session created_at < password_changed_at is rejected even if revoked_at is NULL
        stale_tok = "stale-pre-pw-change-token"
        with self.store._lock:
            self.store._conn.execute(
                """
                INSERT INTO sessions (token_hash, user_id, created_at, expires_at, ip_hash, ua, revoked_at, revoked_reason)
                VALUES (?, ?, ?, ?, '', 'legacy', NULL, NULL)
                """,
                (ac.hash_token(stale_tok), u["user_id"], t0 + 90, t0 + 86400),
            )
            self.store._conn.commit()
        self.assertIsNone(self.store.get_user_by_session(stale_tok, current_ts=t0 + 105))
        self.assertEqual(
            self.store.get_session_revocation(stale_tok, current_ts=t0 + 105),
            ac.SESSION_REVOKED_REASON_PASSWORD_RESET,
        )

    def test_pow_challenge_and_replay_protection(self) -> None:
        guard = ac.ChallengeReplayGuard()
        ch = ac.issue_challenge("secret-1", difficulty=10)
        nonce = ac.solve_challenge(ch["challenge"], ch["difficulty"])
        self.assertTrue(ac.verify_challenge("secret-1", ch["challenge"], nonce, replay_guard=guard))
        # Replay blocked
        self.assertFalse(ac.verify_challenge("secret-1", ch["challenge"], nonce, replay_guard=guard))
        # Wrong secret blocked
        self.assertFalse(ac.verify_challenge("other-secret", ch["challenge"], nonce))
        # Bad nonce blocked
        self.assertFalse(ac.verify_challenge("secret-1", ch["challenge"], "bad"))

    def test_email_templates_required_copy(self) -> None:
        cases = (
            ("bind_signup", "欢迎注册"),
            ("bind_account", "绑定"),
            ("unbind_email", "解绑"),
            ("reset_password", "重置"),
            ("delete_account", "注销"),
        )
        for purpose, keyword in cases:
            subj, html_b, txt = ac.render_verification_email("123456", nickname="ZZY", purpose=purpose)
            self.assertIn("OpenCELST", subj)
            for body in (html_b, txt):
                self.assertIn("你好", body)
                self.assertIn(keyword, body)
                self.assertIn("123456", body)
                self.assertIn("30 分钟", body)
                self.assertIn("泄露", body)
                self.assertIn("忽略", body)
                self.assertIn("OpenCELST, Shantou, Guangdong", body)
            self.assertIn("&copy; 2027 OpenCELST &middot; MIT License", html_b)
            self.assertNotIn("&copy; 2026 OpenCELST", html_b)

        _, xss_html, _ = ac.render_verification_email("654321", nickname="<script>alert(1)</script>", purpose="bind_signup")
        self.assertNotIn("<script>alert(1)</script>", xss_html)
        self.assertIn("&lt;script&gt;alert(1)&lt;/script&gt;", xss_html)

        w_subj, w_html, w_txt = ac.render_welcome_email("ZZY", "12345678")
        self.assertIn("OpenCELST", w_subj)
        self.assertIn("ZZY", w_subj)
        for body in (w_html, w_txt):
            self.assertIn("ZZY", body)
            self.assertIn("12345678", body)
            self.assertIn("开源", body)
            self.assertIn("非公益", body)
            self.assertIn("成本", body)
            self.assertNotIn("非" + "营利", body)
            self.assertNotIn("非" + "盈利", body)
            self.assertIn("广东高考英语听说", body)
            self.assertIn("Part A", body)
            self.assertIn("Part B", body)
            self.assertIn("Part C", body)
            self.assertIn("48 套", body)
            self.assertIn("AI", body)
            self.assertIn("全平台", body)
            self.assertIn("反馈", body)
            self.assertIn("support@opencelst.cv", body)
            self.assertIn("Evander Y. Zhao", body)
            self.assertNotIn("Evander Y. Zhao、Kevin Lin", body)
            self.assertNotIn("Evander Y.Zhao", body)
            self.assertNotIn("Evander Zhao", body)
            self.assertNotIn("Lucien Zhao", body)
            self.assertIn("Kevin Lin", body)
            self.assertIn("OpenCELST 创始人", body)
            self.assertIn("OpenCELST, Shantou, Guangdong", body)

        self.assertIn("Evander Y. Zhao · OpenCELST 创始人\nKevin Lin · OpenCELST 创始人", w_txt)
        self.assertIn("&copy; 2027 OpenCELST &middot; MIT License", w_html)
        self.assertNotIn("&copy; 2026 OpenCELST", w_html)
        self.assertEqual(w_html.count("OpenCELST 创始人"), 2)
        self.assertNotIn("margin-left:-8px", w_html)

        text_paragraphs = [p for p in w_txt.strip().split("\n\n") if p.strip()]
        self.assertGreaterEqual(len(text_paragraphs), 6)
        self.assertGreaterEqual(len(re.findall(r"<p\b", w_html)), 6)

    def test_verification_email_spaceship_sections_and_purposes(self) -> None:
        import datetime as _dt

        fixed_ts = int(_dt.datetime(2026, 12, 25, 13, 21, tzinfo=_dt.timezone.utc).timestamp())  # 2026-12-25 21:21 北京时间
        expected_when = "2026-12-25 21:21 (北京时间)"

        cases = (
            ("bind_signup", "确认你的注册邮箱", "注册账号验证", "访问 OpenCELST", "未经验证码确认"),
            ("bind_account", "确认你的绑定邮箱", "绑定邮箱", "管理账号安全", "可能有人正在尝试访问你的账号"),
            ("unbind_email", "确认解绑你的邮箱", "解绑邮箱", "管理账号安全", "未经本次验证码确认，你的邮箱不会被解绑"),
            ("reset_password", "重置你的账号密码", "重置登录密码", "管理账号安全", "可能有人正在尝试访问你的账号"),
            ("delete_account", "确认注销你的账号", "永久注销账号", "管理账号安全", "未经本次验证码确认，你的账号不会被注销"),
        )
        for purpose, headline, action_label, cta_label, alert_phrase in cases:
            subj, html_b, txt = ac.render_verification_email(
                "694572",
                nickname="Yuan123abc",
                purpose=purpose,
                email="yuan@example.com",
                user_id="10002026",
                ip="162.120.201.60",
                device="移动端 · Google Chrome · Android",
                location="JP, Shibuya City",
                request_ts=fixed_ts,
            )
            self.assertIn("OpenCELST", subj)
            for body in (html_b, txt):
                for required in (
                    headline,
                    "你好，Yuan123abc，",
                    "请在 OpenCELST 验证页面输入下方临时 6 位数字验证码",
                    "694572",
                    "30 分钟",
                    "账号信息",
                    action_label,
                    "Yuan123abc",
                    "10002026",
                    "yuan@example.com",
                    expected_when,
                    "移动端 · Google Chrome · Android",
                    "日本（JP） · Shibuya City",
                    "*位置信息基于本次请求的 IP 地址估算。",
                    "162.120.201.60",
                    "如果不是你本人操作",
                    alert_phrase,
                    "泄露",
                    "忽略",
                    "support@opencelst.cv",
                    cta_label,
                    "OpenCELST 团队绝不会以任何理由向你索要验证码或密码",
                    "OpenCELST, Shantou, Guangdong",
                ):
                    self.assertIn(required, body, msg=f"{purpose} missing {required!r}")

            # 浅/深色模式、禁止蓝色高亮框、禁止 SVG
            self.assertIn("@media (prefers-color-scheme: dark)", html_b)
            self.assertIn("-webkit-tap-highlight-color: transparent", html_b)
            self.assertIn("outline: none", html_b)
            self.assertNotIn("<svg", html_b.lower())

        # 可选字段为空或 ip='unknown' 时自动省略，且不输出位置估算脚注
        _, html_min, txt_min = ac.render_verification_email(
            "112233",
            nickname="",
            purpose="bind_signup",
            ip="unknown",
            device="",
            location="",
            request_ts=fixed_ts,
        )
        for body in (html_min, txt_min):
            self.assertIn("你好，", body)
            self.assertIn("112233", body)
            self.assertIn(expected_when, body)
            self.assertNotIn("IP 地址", body)
            self.assertNotIn("unknown", body.lower())
            self.assertNotIn("*位置信息基于本次请求的 IP 地址估算。", body)
            self.assertNotIn("设备", body)
            self.assertNotIn("位置", body)

        # XSS 转义检查
        _, html_xss, _ = ac.render_verification_email(
            "998877",
            nickname='<script>alert("x")</script>',
            purpose="reset_password",
            email='a"<b@example.com',
            device="<b>Dev</b>",
            location="<img src=x>",
            ip="1.2.3.4'\"<>",
            request_ts=fixed_ts,
        )
        self.assertNotIn("<script>", html_xss)
        self.assertNotIn("<b>Dev</b>", html_xss)
        self.assertNotIn("<img src=x>", html_xss)
        self.assertIn("&lt;script&gt;", html_xss)

    def test_email_redesign_tokens_dark_mode_size_and_subject_switch(self) -> None:
        import os

        # 1. 默认开启 MAIL_CODE_IN_SUBJECT：验证码直接放进主题且不带【】
        old_flag = os.environ.pop("MAIL_CODE_IN_SUBJECT", None)
        try:
            for purpose in ("bind_signup", "bind_account", "unbind_email", "reset_password", "delete_account"):
                subj, html_b, txt = ac.render_verification_email(
                    "694572",
                    nickname="ZZY",
                    purpose=purpose,
                    email="zzy@example.com",
                    user_id="12345678",
                    ip="162.120.201.60",
                    device="移动端 · Safari · iOS",
                    location="CN, Shantou",
                )
                self.assertEqual(subj, "OpenCELST 验证码：694572")
                self.assertNotIn("【", subj)
                self.assertLess(len(html_b.encode("utf-8")), 90 * 1024)
                self.assertNotIn("<svg", html_b.lower())
                self.assertNotIn("<script", html_b.lower())
                self.assertIn("prefers-reduced-motion: no-preference", html_b)
                self.assertIn("prefers-reduced-motion: reduce", html_b)
                self.assertIn("[data-ogsc]", html_b)
                self.assertIn("https://opencelst.cv/mail/logo@2x.png", html_b)
                self.assertIn("https://opencelst.cv/mail/noise.png", html_b)
                self.assertIn("694572", txt)
                self.assertIn("694572", html_b)
                self.assertNotIn("一键复制验证码", html_b)
                self.assertNotIn("双击数字或点击上方按钮一键复制", html_b)
                self.assertNotIn("copy.html", html_b)
                self.assertNotIn("copy.html", txt)
                self.assertNotIn("ondblclick=", html_b)
                self.assertNotIn("oc-banner", html_b)
                self.assertIn('valign="middle"', html_b)
                self.assertIn(">!</td>", html_b)

            # 非 6 位数字或含特殊字符时不生成一键复制按钮
            _, bad_html, bad_txt = ac.render_verification_email('12<34"56', nickname="ZZY", purpose="bind_signup")
            self.assertNotIn("copy.html", bad_html)
            self.assertNotIn("一键复制验证码", bad_html)
            self.assertNotIn("copy.html", bad_txt)
            self.assertEqual(ac._safe_mail_url("https://opencelst.cv/mail/copy.html?code=123456"), "https://opencelst.cv/mail/copy.html?code=123456")
            for invalid_url in (
                "https://opencelst.cv/mail/copy.html?code=12345",
                "https://opencelst.cv/mail/copy.html?code=abcdef",
                "https://opencelst.cv/mail/copy.html?code=123456&x=1",
                "https://evil.example/mail/copy.html?code=123456",
            ):
                with self.assertRaises(ValueError):
                    ac._safe_mail_url(invalid_url)

            # 2. 关闭 MAIL_CODE_IN_SUBJECT=0：使用保守主题，不含验证码和【】
            os.environ["MAIL_CODE_IN_SUBJECT"] = "0"
            expected_conservative = {
                "bind_signup": "完成 OpenCELST 注册 · 邮箱验证",
                "bind_account": "确认绑定 OpenCELST 邮箱",
                "unbind_email": "确认解绑你的 OpenCELST 邮箱",
                "reset_password": "重置你的 OpenCELST 密码",
                "delete_account": "确认注销你的 OpenCELST 账号",
            }
            seen_subjects: set[str] = set()
            seen_texts: set[str] = set()
            for purpose, expected_subj in expected_conservative.items():
                subj, _, txt = ac.render_verification_email("694572", nickname="ZZY", purpose=purpose)
                self.assertEqual(subj, expected_subj)
                self.assertNotIn("694572", subj)
                self.assertNotIn("【", subj)
                self.assertNotIn(subj, seen_subjects)
                self.assertNotIn(txt, seen_texts)
                seen_subjects.add(subj)
                seen_texts.add(txt)
        finally:
            if old_flag is None:
                os.environ.pop("MAIL_CODE_IN_SUBJECT", None)
            else:
                os.environ["MAIL_CODE_IN_SUBJECT"] = old_flag

        # 3. 欢迎邮件：深色模式、去点击蓝框、无 SVG/script、体积 < 90KB、双人维护与创始人来信
        w_subj, w_html, w_txt = ac.render_welcome_email("ZZY", "12345678")
        self.assertEqual(w_subj, "欢迎加入 OpenCELST，ZZY！")
        self.assertIn("欢迎加入，ZZY！</h1>", w_html)
        self.assertIn("欢迎加入，ZZY！\n", w_txt)
        self.assertNotIn("欢迎加入，ZZY。", w_html)
        self.assertNotIn("欢迎加入，ZZY。", w_txt)
        self.assertLess(len(w_html.encode("utf-8")), 90 * 1024)
        self.assertNotIn("<svg", w_html.lower())
        self.assertNotIn("<script", w_html.lower())
        self.assertIn("@media (prefers-color-scheme: dark)", w_html)
        self.assertIn("[data-ogsc]", w_html)
        self.assertIn("-webkit-tap-highlight-color: transparent", w_html)
        self.assertIn("outline: none", w_html)
        self.assertIn("由几位独立开发者发起并持续维护", w_html)
        self.assertIn("由几位独立开发者发起并持续维护", w_txt)
        self.assertIn("创始人来信", w_html)
        self.assertIn("founder1.jpg", w_html)
        self.assertIn("https://opencelst.cv/mail/founder1.jpg", w_html)
        self.assertIn("https://opencelst.cv/mail/founder2.jpg", w_html)
        self.assertIn('alt="Evander Y. Zhao"', w_html)
        self.assertIn('alt="Kevin Lin"', w_html)
        self.assertNotIn(">EZ<", w_html)
        self.assertNotIn(">KL<", w_html)
        self.assertIn("https://opencelst.cv/mail/logo@2x.png", w_html)
        self.assertIn("https://opencelst.cv/mail/noise.png", w_html)
        self.assertGreaterEqual(w_html.count("https://opencelst.cv/mail/logo@2x.png"), 2)
        for sec in ("01", "02", "03", "04", "05", "06"):
            self.assertIn(sec, w_html)
            self.assertIn(sec, w_txt)

        # 欢迎邮件 XSS 转义
        _, w_xss, _ = ac.render_welcome_email('<script>alert("x")</script>', "87654321")
        self.assertNotIn("<script>", w_xss)
        self.assertIn("&lt;script&gt;", w_xss)

        # 4. 静态资源存在且合法
        mail_dir = ROOT_DIR / "landing" / "mail"
        logo_path = mail_dir / "logo@2x.png"
        noise_path = mail_dir / "noise.png"
        founder1_path = mail_dir / "founder1.jpg"
        founder2_path = mail_dir / "founder2.jpg"
        support_avatar_path = mail_dir / "support-avatar.png"
        bimi_svg_path = mail_dir / "bimi-logo.svg"

        self.assertTrue(logo_path.is_file())
        self.assertTrue(noise_path.is_file())
        self.assertTrue(logo_path.read_bytes().startswith(b"\x89PNG\r\n\x1a\n"))
        self.assertTrue(noise_path.read_bytes().startswith(b"\x89PNG\r\n\x1a\n"))
        self.assertLess(noise_path.stat().st_size, 4096)

        for fp in (founder1_path, founder2_path):
            self.assertTrue(fp.is_file(), f"Missing {fp}")
            self.assertTrue(fp.read_bytes().startswith(b"\xff\xd8\xff"), f"Invalid JPEG: {fp}")
        try:
            from PIL import Image

            for fp in (founder1_path, founder2_path):
                with Image.open(fp) as im:
                    self.assertEqual(im.size[0], im.size[1], f"Expected square image for {fp}: {im.size}")
                    self.assertIn(im.size[0], (160, 320), f"Unexpected size for {fp}: {im.size}")
        except ImportError:
            pass

        self.assertTrue(support_avatar_path.is_file())
        self.assertTrue(support_avatar_path.read_bytes().startswith(b"\x89PNG\r\n\x1a\n"))

        import xml.etree.ElementTree as ET

        self.assertTrue(bimi_svg_path.is_file())
        bimi_bytes = bimi_svg_path.read_bytes()
        self.assertLess(len(bimi_bytes), 32768)
        bimi_text = bimi_bytes.decode("utf-8")
        self.assertNotIn("<script", bimi_text.lower())
        self.assertNotIn("<image", bimi_text.lower())
        bimi_root = ET.fromstring(bimi_text)
        self.assertEqual(bimi_root.attrib.get("version"), "1.2")
        self.assertEqual(bimi_root.attrib.get("baseProfile"), "tiny-ps")
        title_el = bimi_root.find("{http://www.w3.org/2000/svg}title")
        self.assertIsNotNone(title_el)

        # 5. 预览脚本可正常运行到临时目录
        from server.tools import preview_emails

        with tempfile.TemporaryDirectory() as td:
            out_dir = Path(td)
            manifest = preview_emails.generate_previews(out_dir, local_assets=True)
            self.assertEqual(len(manifest), 18)
            self.assertTrue((out_dir / "index.html").is_file())
            self.assertTrue((out_dir / "assets" / "logo@2x.png").is_file())
            self.assertTrue((out_dir / "assets" / "noise.png").is_file())
            self.assertTrue((out_dir / "assets" / "founder1.jpg").is_file())
            self.assertTrue((out_dir / "assets" / "founder2.jpg").is_file())
            self.assertTrue((out_dir / "assets" / "copy.html").is_file())
            welcome_light = (out_dir / "welcome.light.html").read_text(encoding="utf-8")
            self.assertIn("assets/founder1.jpg", welcome_light)
            self.assertIn("assets/founder2.jpg", welcome_light)
            self.assertNotIn("https://opencelst.cv/mail/founder1.jpg", welcome_light)
            self.assertNotIn("https://opencelst.cv/mail/founder2.jpg", welcome_light)
            verify_light = (out_dir / "verification_bind_signup.light.html").read_text(encoding="utf-8")
            self.assertNotIn("一键复制验证码", verify_light)
            self.assertNotIn("双击数字或点击上方按钮一键复制", verify_light)
            self.assertNotIn("copy.html", verify_light)
            self.assertTrue((out_dir / "verification_change_email.light.html").is_file())
            self.assertTrue((out_dir / "verification_email_login.light.html").is_file())
            self.assertTrue((out_dir / "email_changed.light.html").is_file())
            self.assertTrue((out_dir / "premium_thank_you.light.html").is_file())
            self.assertTrue((out_dir / "invite_reward_inviter.light.html").is_file())
            self.assertTrue((out_dir / "invite_reward_invitee.light.html").is_file())
            self.assertTrue((out_dir / "account_banned.light.html").is_file())
            self.assertTrue((out_dir / "account_unbanned.light.html").is_file())
            inv_light = (out_dir / "invite_reward_inviter.light.html").read_text(encoding="utf-8")
            ine_light = (out_dir / "invite_reward_invitee.light.html").read_text(encoding="utf-8")
            self.assertIn("Premium-K7M4-Q9W2-X8N5", inv_light)
            self.assertIn("Premium-P3R6-T8V4-Y2H9", ine_light)
            for item in manifest:
                self.assertTrue((out_dir / item["light"]).is_file())
                self.assertTrue((out_dir / item["dark"]).is_file())
                self.assertTrue((out_dir / item["text"]).is_file())

    def test_summarize_device_from_ua(self) -> None:
        # Web browsers
        self.assertEqual(
            ac.summarize_device_from_ua(
                "Mozilla/5.0 (Linux; Android 14; Pixel 8) AppleWebKit/537.36 Chrome/126.0.0.0 Mobile Safari/537.36"
            ),
            "Web · Android · Google Chrome",
        )
        self.assertEqual(
            ac.summarize_device_from_ua(
                "Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) AppleWebKit/605.1.15 Version/18.0 Mobile/15E148 Safari/604.1"
            ),
            "Web · iOS · Safari",
        )
        self.assertEqual(
            ac.summarize_device_from_ua(
                "Mozilla/5.0 (iPad; CPU OS 18_0 like Mac OS X) AppleWebKit/605.1.15 Version/18.0 Safari/604.1"
            ),
            "Web · iPadOS · Safari",
        )
        self.assertEqual(
            ac.summarize_device_from_ua(
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/126.0.0.0 Safari/537.36 Edg/126.0.0.0"
            ),
            "Web · Windows · Microsoft Edge",
        )
        self.assertEqual(
            ac.summarize_device_from_ua(
                "Mozilla/5.0 (Macintosh; Intel Mac OS X 14_5) AppleWebKit/537.36 Chrome/126.0.0.0 Safari/537.36"
            ),
            "Web · MacOS · Google Chrome",
        )
        self.assertEqual(
            ac.summarize_device_from_ua(
                "Mozilla/5.0 (X11; Linux x86_64; rv:128.0) Gecko/20100101 Firefox/128.0"
            ),
            "Web · Linux · Firefox",
        )
        self.assertEqual(
            ac.summarize_device_from_ua(
                "Mozilla/5.0 (Phone; OpenHarmony 5.0) AppleWebKit/537.36 Chrome/114.0.0.0 Mobile Safari/537.36"
            ),
            "Web · HarmonyOS · Google Chrome",
        )
        self.assertEqual(
            ac.summarize_device_from_ua(
                "Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) AppleWebKit/605.1.15 MicroMessenger/8.0.50 Mobile/15E148 Safari/604.1"
            ),
            "Web · iOS · 微信内置浏览器",
        )
        self.assertEqual(
            ac.summarize_device_from_ua(
                "Mozilla/5.0 Chrome/126.0.0.0 Safari/537.36",
                hints={"Sec-CH-UA-Platform": '"Windows"', "Sec-CH-UA-Mobile": "?0"},
            ),
            "Web · Windows · Google Chrome",
        )
        self.assertEqual(ac.summarize_device_from_ua("", client_platform="web"), "Web 浏览器")
        self.assertEqual(
            ac.summarize_device_from_ua("Dart/3.5 (dart:io)", client_platform="web"),
            "Web 浏览器",
        )

        # Native clients via client_platform / X-OpenCELST-Platform / User-Agent
        for raw_plat, expected in (
            ("android", "Android 客户端"),
            ("ios", "iOS 客户端"),
            ("ipados", "iPadOS 客户端"),
            ("macos", "MacOS 客户端"),
            ("windows", "Windows 客户端"),
            ("linux", "Linux 客户端"),
            ("harmonyos", "HarmonyOS 客户端"),
        ):
            self.assertEqual(
                ac.summarize_device_from_ua("Dart/3.5 (dart:io)", client_platform=raw_plat),
                expected,
            )
            self.assertEqual(
                ac.summarize_device_from_ua("Dart/3.5 (dart:io)", hints={"X-OpenCELST-Platform": raw_plat}),
                expected,
            )
        for ua, expected in (
            ("OpenCELST/0.0.1 (Android)", "Android 客户端"),
            ("OpenCELST/0.0.1 (iOS)", "iOS 客户端"),
            ("OpenCELST/0.0.1 (iPadOS)", "iPadOS 客户端"),
            ("OpenCELST/0.0.1 (MacOS)", "MacOS 客户端"),
            ("OpenCELST/0.0.1 (Windows)", "Windows 客户端"),
            ("OpenCELST/0.0.1 (Linux)", "Linux 客户端"),
        ):
            self.assertEqual(ac.summarize_device_from_ua(ua), expected)

        # Legacy native client fallback & invalid/empty handling (no injection)
        self.assertEqual(ac.summarize_device_from_ua("Dart/3.5 (dart:io)"), "OpenCELST 客户端")
        self.assertEqual(ac.summarize_device_from_ua("OpenCELST/0.0.1"), "OpenCELST 客户端")
        self.assertEqual(ac.summarize_device_from_ua("", client_platform="<script>alert(1)</script>"), "")
        self.assertEqual(ac.summarize_device_from_ua("curl/8.5.0", client_platform="evil-os"), "")
        self.assertEqual(ac.summarize_device_from_ua(""), "")

    def test_verification_email_device_icons_by_platform(self) -> None:
        cases = (
            ("Web · iOS · Safari", "🌐"),
            ("Web 浏览器", "🌐"),
            ("Android 客户端", "📱"),
            ("iOS 客户端", "📱"),
            ("iPadOS 客户端", "📱"),
            ("Windows 客户端", "💻"),
            ("MacOS 客户端", "💻"),
            ("Linux 客户端", "💻"),
            ("OpenCELST 客户端", "🖥"),
        )
        for device, icon in cases:
            _, html_b, _ = ac.render_verification_email(
                "123456",
                nickname="ZZY",
                purpose="bind_signup",
                device=device,
            )
            self.assertIn(f"{icon}&nbsp;{device}", html_b, msg=f"wrong icon for {device}")

    def test_auth_send_email_code_passes_metadata(self) -> None:
        auth_src = (SERVER_DIR / "auth.py").read_text(encoding="utf-8")
        fn_start = auth_src.index("async def send_email_code(")
        fn_end = auth_src.index("\n\n@router.", fn_start)
        fn_body = auth_src[fn_start:fn_end]
        for kw in (
            "email=email",
            "user_id=target_uid",
            "ip=ip",
            "device=device",
            "location=location",
            "client_platform=",
        ):
            self.assertIn(kw, fn_body, msg=f"send_email_code missing {kw}")

        login_html = (ROOT_DIR / "landing" / "login" / "index.html").read_text(encoding="utf-8")
        signup_html = (ROOT_DIR / "landing" / "signup" / "index.html").read_text(encoding="utf-8")
        ctrl_dart = (ROOT_DIR / "lib" / "core" / "auth" / "auth_controller.dart").read_text(encoding="utf-8")
        self.assertIn("client_platform:'web'", login_html)
        self.assertIn("client_platform:'web'", signup_html)
        self.assertIn("'client_platform': currentClientPlatform()", ctrl_dart)
        self.assertIn("X-OpenCELST-Platform", ctrl_dart)

    def test_email_location_formatting(self) -> None:
        from pathlib import Path

        # 常见国家/地区代码（全角括号）
        expected_cases = {
            "JP": "日本（JP）",
            "jp": "日本（JP）",
            "  CN  ": "中国（CN）",
            "US": "美国（US）",
            "GB": "英国（GB）",
            "HK": "中国香港（HK）",
            "MO": "中国澳门（MO）",
            "TW": "中国台湾（TW）",
            "SG": "新加坡（SG）",
        }
        for raw, expected in expected_cases.items():
            self.assertEqual(ac.format_country_code(raw), expected)

        # 特殊与未知代码
        self.assertEqual(ac.format_country_code(""), "")
        self.assertEqual(ac.format_country_code("XX"), "")
        self.assertEqual(ac.format_country_code("T1"), "")
        self.assertEqual(ac.format_country_code("ZZ"), "ZZ")

        # format_email_location 带/不带城市及 XX/T1 忽略
        self.assertEqual(ac.format_email_location("JP", ""), "日本（JP）")
        self.assertEqual(ac.format_email_location("JP", "Shibuya City"), "日本（JP） · Shibuya City")
        self.assertEqual(ac.format_email_location("CN", "Shantou, Guangdong"), "中国（CN） · Shantou, Guangdong")
        self.assertEqual(ac.format_email_location("XX", "Nowhere"), "")
        self.assertEqual(ac.format_email_location("T1", "Tor"), "")
        self.assertEqual(ac.format_email_location("", "Tokyo"), "")

        # normalize_email_location 兼容性与幂等性
        self.assertEqual(ac.normalize_email_location("JP"), "日本（JP）")
        self.assertEqual(ac.normalize_email_location("JP, Shibuya City"), "日本（JP） · Shibuya City")
        self.assertEqual(ac.normalize_email_location("CN, Shantou, Guangdong"), "中国（CN） · Shantou, Guangdong")
        self.assertEqual(ac.normalize_email_location("日本（JP）"), "日本（JP）")
        self.assertEqual(ac.normalize_email_location("日本（JP） · Shibuya City"), "日本（JP） · Shibuya City")
        self.assertEqual(ac.normalize_email_location("XX"), "")
        self.assertEqual(ac.normalize_email_location("T1, Tor"), "")
        self.assertEqual(ac.normalize_email_location("<img src=x>"), "<img src=x>")

        # 邮件渲染：裸缩写 JP -> 日本（JP）；XX -> 省略位置行和位置脚注
        _, html_jp, txt_jp = ac.render_verification_email(
            "694572", nickname="ZZY", purpose="bind_signup", location="JP"
        )
        for body in (html_jp, txt_jp):
            self.assertIn("日本（JP）", body)
            self.assertIn("*位置信息基于本次请求的 IP 地址估算。", body)

        _, html_xx, txt_xx = ac.render_verification_email(
            "694572", nickname="ZZY", purpose="bind_signup", location="XX"
        )
        for body in (html_xx, txt_xx):
            self.assertNotIn("位置", body)
            self.assertNotIn("*位置信息基于本次请求的 IP 地址估算。", body)

        # 覆盖系统 iso3166.tab 中的全部 ISO 3166-1 alpha-2 代码
        iso_tab = Path("/usr/share/zoneinfo/iso3166.tab")
        if iso_tab.is_file():
            codes: list[str] = []
            for line in iso_tab.read_text(encoding="utf-8").splitlines():
                if not line or line.startswith("#"):
                    continue
                code = line.split("\t", 1)[0].strip().upper()
                if len(code) == 2:
                    codes.append(code)
            self.assertGreaterEqual(len(codes), 240)
            missing = [c for c in codes if not ac._ISO_COUNTRY_NAMES_ZH.get(c)]
            self.assertEqual(missing, [], msg=f"Missing Chinese names for ISO codes: {missing}")

        # 源码检查：auth.py 中 _request_location 调用 core.format_email_location
        auth_src = (SERVER_DIR / "auth.py").read_text(encoding="utf-8")
        fn_start = auth_src.index("def _request_location(")
        fn_end = auth_src.index("\n\ndef ", fn_start)
        fn_body = auth_src[fn_start:fn_end]
        self.assertIn("core.format_email_location(", fn_body)

    def test_avatar_upload_replace_and_delete(self) -> None:
        u = self.store.register_user(username="Ava", password="password1")
        u1 = self.store.set_avatar(u["user_id"], f"data:image/png;base64,{_TINY_PNG_B64}")
        p1 = self.store.get_avatar_path(u["user_id"])
        self.assertIsNotNone(p1)
        self.assertTrue(p1.is_file())
        self.assertIn("v=1", self.store.public_user_dict(u1)["avatar_url"])

        # Replacing removes old file
        u2 = self.store.set_avatar(u["user_id"], _TINY_PNG_B64)
        p2 = self.store.get_avatar_path(u["user_id"])
        self.assertFalse(p1.exists())
        self.assertTrue(p2.is_file())
        self.assertIn("v=2", self.store.public_user_dict(u2)["avatar_url"])

        # Invalid bytes rejected
        with self.assertRaises(ac.AuthError):
            self.store.set_avatar(u["user_id"], base64.b64encode(b"not an image").decode())

        # Remove reverts to default initial
        u3 = self.store.remove_avatar(u["user_id"])
        self.assertIsNone(self.store.get_avatar_path(u["user_id"]))
        self.assertIsNone(self.store.public_user_dict(u3)["avatar_url"])

    def test_exam_history_user_isolation(self) -> None:
        u1 = self.store.register_user(username="ZZY", password="88888888")
        u2 = self.store.register_user(username="LZD", password="88888888")
        self.store.save_exam_record(
            u1["user_id"],
            {"id": "rec-1", "paper_id": "2026-A", "paper_title": "2026 模拟 A", "score_20": 18.0, "score_60": 54.0},
        )
        # User 2 cannot overwrite User 1's record
        self.store.save_exam_record(
            u2["user_id"],
            {"id": "rec-1", "paper_id": "2025-B", "paper_title": "2025 模拟 B", "score_20": 15.0, "score_60": 45.0},
        )
        r1 = self.store.list_exam_records(u1["user_id"])
        r2 = self.store.list_exam_records(u2["user_id"])
        self.assertEqual(len(r1), 1)
        self.assertEqual(len(r2), 1)
        self.assertEqual(r1[0]["paper_id"], "2026-A")
        self.assertEqual(r2[0]["paper_id"], "2025-B")

    def test_chinese_username_initial(self) -> None:
        self.assertEqual(ac.avatar_initial("张三"), "张")
        self.assertEqual(ac.avatar_initial("kevin"), "K")
        self.assertEqual(ac.avatar_initial("  zzy"), "Z")

    def test_test_accounts_zzy_and_lzd_are_permanent_pro_and_legacy_db_migrates(self) -> None:
        import sqlite3

        # 1. 新注册 ZZY / LZD 自动永久 Pro；大小写冲突昵称会被拒绝，普通账号正常注册
        u_zzy = self.store.register_user(username="ZZY", password="password1")
        u_lzd = self.store.register_user(username="LZD", password="password1")
        with self.assertRaises(ac.ConflictError):
            self.store.register_user(username="zzy", password="password1")
        with self.assertRaises(ac.ConflictError):
            self.store.register_user(username="lzd", password="password1")
        u_std = self.store.register_user(username="NormalUser", password="password1")

        pub_zzy = self.store.public_user_dict(u_zzy)
        pub_lzd = self.store.public_user_dict(u_lzd)
        pub_std = self.store.public_user_dict(u_std)

        self.assertTrue(pub_zzy["is_pro"])
        self.assertTrue(pub_zzy["pro_permanent"])
        self.assertIsNone(pub_zzy["pro_expires_at"])
        self.assertEqual(pub_zzy["pro_status"], "permanent")
        self.assertIsNone(pub_zzy["quota"]["ai_gen_limit"])
        self.assertIsNone(pub_zzy["quota"]["daily_exam_limit"])

        self.assertTrue(pub_lzd["is_pro"])
        self.assertTrue(pub_lzd["pro_permanent"])
        self.assertEqual(pub_lzd["pro_status"], "permanent")

        self.assertFalse(pub_std["is_pro"])
        self.assertFalse(pub_std["pro_permanent"])
        self.assertEqual(pub_std["pro_status"], "free")
        self.assertEqual(pub_std["quota"]["free_real_papers"], ["2026-A", "2026-B"])
        self.assertEqual(pub_std["quota"]["ai_gen_limit"], 1)
        self.assertEqual(pub_std["quota"]["ai_gen_remaining"], 1)
        self.assertEqual(pub_std["quota"]["daily_exam_limit"], 2)
        self.assertEqual(pub_std["quota"]["daily_exam_remaining"], 2)

        # 永久 Pro 尝试核销兑换码会被拒绝且不消耗兑换码
        code_item = self.store.create_redeem_codes(count=1, duration_days=30)[0]
        with self.assertRaises(ac.ConflictError):
            self.store.redeem_pro_code(user_id=u_zzy["user_id"], code=code_item["code"])
        unused_codes = self.store.list_redeem_codes(status="unused")
        self.assertEqual(len(unused_codes), 1)
        self.assertEqual(unused_codes[0]["code_hash_prefix"], code_item["code_hash_prefix"])

        # 2. 旧版表结构（缺少 pro_permanent / pro_expires_at）自动迁移并升级 ZZY / LZD
        with tempfile.TemporaryDirectory() as td:
            legacy_db = Path(td) / "legacy.db"
            conn = sqlite3.connect(str(legacy_db))
            conn.executescript(
                """
                CREATE TABLE users (
                    user_id TEXT PRIMARY KEY,
                    username TEXT NOT NULL,
                    username_lower TEXT NOT NULL UNIQUE,
                    password_hash TEXT NOT NULL,
                    email TEXT,
                    email_lower TEXT UNIQUE,
                    email_bound_at INTEGER,
                    password_changed_at INTEGER,
                    avatar_file TEXT,
                    avatar_version INTEGER NOT NULL DEFAULT 0,
                    created_at INTEGER NOT NULL,
                    updated_at INTEGER NOT NULL
                );
                INSERT INTO users VALUES ('10000001', 'ZZY', 'zzy', 'scrypt$dummy', NULL, NULL, NULL, NULL, NULL, 0, 1000, 1000);
                INSERT INTO users VALUES ('10000002', 'LZD', 'lzd', 'scrypt$dummy', NULL, NULL, NULL, NULL, NULL, 0, 1000, 1000);
                INSERT INTO users VALUES ('10000003', 'Alice', 'alice', 'scrypt$dummy', NULL, NULL, NULL, NULL, NULL, 0, 1000, 1000);
                INSERT INTO users VALUES ('10000004', 'SignupMail', 'signupmail', 'scrypt$dummy', 's@example.com', 's@example.com', 1000, NULL, NULL, 0, 1000, 1000);
                INSERT INTO users VALUES ('10000005', 'LaterMail', 'latermail', 'scrypt$dummy', 'l@example.com', 'l@example.com', 5000, NULL, NULL, 0, 1000, 5000);
                CREATE TABLE sessions (
                    token_hash TEXT PRIMARY KEY,
                    user_id TEXT NOT NULL,
                    created_at INTEGER NOT NULL,
                    expires_at INTEGER NOT NULL,
                    ip_hash TEXT,
                    ua TEXT,
                    FOREIGN KEY (user_id) REFERENCES users(user_id) ON DELETE CASCADE
                );
                CREATE TABLE exam_records (
                    id TEXT PRIMARY KEY,
                    user_id TEXT NOT NULL,
                    paper_id TEXT NOT NULL,
                    paper_title TEXT NOT NULL,
                    score_20 REAL NOT NULL DEFAULT 0,
                    score_60 REAL NOT NULL DEFAULT 0,
                    part_a REAL NOT NULL DEFAULT 0,
                    part_b REAL NOT NULL DEFAULT 0,
                    part_c REAL NOT NULL DEFAULT 0,
                    payload_json TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    FOREIGN KEY (user_id) REFERENCES users(user_id) ON DELETE CASCADE
                );
                CREATE TABLE ai_paper_generations (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id TEXT NOT NULL,
                    paper_id TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'running',
                    created_at INTEGER NOT NULL,
                    updated_at INTEGER NOT NULL,
                    FOREIGN KEY (user_id) REFERENCES users(user_id) ON DELETE CASCADE
                );
                CREATE TABLE exam_attempts (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id TEXT NOT NULL,
                    paper_id TEXT NOT NULL,
                    day_key TEXT NOT NULL,
                    created_at INTEGER NOT NULL,
                    FOREIGN KEY (user_id) REFERENCES users(user_id) ON DELETE CASCADE
                );
                INSERT INTO sessions VALUES ('tok-keep-1', '10000003', 1000, 9999999999, 'ip', 'ua');
                INSERT INTO exam_records VALUES ('rec-keep-1', '10000003', '2026-A', '2026 A', 18, 54, 18, 18, 18, '{}', '2026-12-01T00:00:00Z');
                INSERT INTO ai_paper_generations (user_id, paper_id, status, created_at, updated_at) VALUES ('10000003', 'ai-keep-1', 'succeeded', 1000, 1000);
                INSERT INTO exam_attempts (user_id, paper_id, day_key, created_at) VALUES ('10000003', '2026-A', '2026-12-01', 1000);
                """
            )
            conn.commit()
            conn.close()

            migrated = ac.AccountStore(legacy_db, secret="mig-secret")
            try:
                p_z = migrated.public_user_dict(migrated.get_user_row("10000001"))
                p_l = migrated.public_user_dict(migrated.get_user_row("10000002"))
                p_a = migrated.public_user_dict(migrated.get_user_row("10000003"))
                self.assertTrue(p_z["pro_permanent"])
                self.assertTrue(p_l["pro_permanent"])
                self.assertFalse(p_a["is_pro"])
                self.assertFalse(p_a["pro_permanent"])

                # Legacy email_bound_at_signup and email_rebound_at backfill
                row_s = migrated.get_user_row("10000004")
                row_later = migrated.get_user_row("10000005")
                self.assertEqual(int(row_s["email_bound_at_signup"]), 1)
                self.assertIsNone(row_s["email_rebound_at"])
                self.assertEqual(int(row_later["email_bound_at_signup"]), 0)
                self.assertEqual(int(row_later["email_rebound_at"]), 5000)

                # Child rows survive migration intact (no ON DELETE CASCADE wipe)
                with migrated._lock:
                    self.assertEqual(migrated._conn.execute("SELECT COUNT(*) FROM sessions").fetchone()[0], 1)
                    session_cols = {
                        str(r["name"])
                        for r in migrated._conn.execute("PRAGMA table_info(sessions)").fetchall()
                    }
                    self.assertIn("revoked_at", session_cols)
                    self.assertIn("revoked_reason", session_cols)
                    self.assertEqual(migrated._conn.execute("SELECT COUNT(*) FROM exam_records").fetchone()[0], 1)
                    self.assertEqual(migrated._conn.execute("SELECT COUNT(*) FROM ai_paper_generations").fetchone()[0], 1)
                    self.assertEqual(migrated._conn.execute("SELECT COUNT(*) FROM exam_attempts").fetchone()[0], 1)

                # Case-insensitive uniqueness is active after migration
                with self.assertRaises(ac.ConflictError):
                    migrated.register_user(username="zzy", password="password1")
                with self.assertRaises(ac.ConflictError):
                    migrated.register_user(username="alice", password="password1")
                with self.assertRaises(ac.ConflictError):
                    migrated.register_user(username="ZZY", password="password1")
            finally:
                migrated.close()

    def test_redeem_codes_single_use_stacking_expiry_and_revoke(self) -> None:
        t0 = 1_760_000_000
        c_alice = self.store.create_email_code(email="alice_redeem@example.com", purpose="bind_signup", current_ts=t0)
        c_bob = self.store.create_email_code(email="bob_redeem@example.com", purpose="bind_signup", current_ts=t0)
        u1 = self.store.register_user(
            username="Alice",
            password="password1",
            email="alice_redeem@example.com",
            email_code=c_alice,
            current_ts=t0,
        )
        u2 = self.store.register_user(
            username="Bob",
            password="password1",
            email="bob_redeem@example.com",
            email_code=c_bob,
            current_ts=t0,
        )

        c1, c2, c3 = self.store.create_redeem_codes(count=3, duration_days=30, note="test", current_ts=t0)
        self.assertRegex(c1["code"], r"^Premium-[A-Z2-9]{4}-[A-Z2-9]{4}-[A-Z2-9]{4}$")
        self.assertRegex(c1["code_hint"], r"^Premium-[A-Z2-9]{4}-\*\*\*\*-[A-Z2-9]{4}$")

        # 支持小写与去连字符输入
        messy_c1 = c1["code"].lower().replace("-", " ")
        row1, info1 = self.store.redeem_pro_code(user_id=u1["user_id"], code=messy_c1, current_ts=t0 + 10)
        self.assertEqual(info1["duration_days"], 30)
        self.assertEqual(info1["pro_expires_at"], t0 + 10 + 30 * 86400)
        pub1 = self.store.public_user_dict(row1, current_ts=t0 + 10)
        self.assertTrue(pub1["is_pro"])
        self.assertEqual(pub1["pro_status"], "active")

        # 同一兑换码不可二次使用
        with self.assertRaises(ac.ConflictError):
            self.store.redeem_pro_code(user_id=u2["user_id"], code=c1["code"], current_ts=t0 + 20)

        # 未过期时再兑一码 -> 时长叠加
        row2, info2 = self.store.redeem_pro_code(user_id=u1["user_id"], code=c2["code"], current_ts=t0 + 100)
        self.assertEqual(info2["pro_expires_at"], info1["pro_expires_at"] + 30 * 86400)
        self.assertTrue(self.store.public_user_dict(row2, current_ts=t0 + 100)["is_pro"])

        # 作废未使用兑换码后不可兑换
        self.assertTrue(self.store.revoke_redeem_code(c3["code"], current_ts=t0 + 120))
        with self.assertRaises(ac.AuthError):
            self.store.redeem_pro_code(user_id=u2["user_id"], code=c3["code"], current_ts=t0 + 130)

        # 到期后状态变为 expired，再次兑换从当前时间重新起算
        t_after_exp = info2["pro_expires_at"] + 500
        pub_exp = self.store.public_user_dict(row2, current_ts=t_after_exp)
        self.assertFalse(pub_exp["is_pro"])
        self.assertEqual(pub_exp["pro_status"], "expired")

        c4 = self.store.create_redeem_codes(count=1, duration_days=7, current_ts=t_after_exp)[0]
        row3, info3 = self.store.redeem_pro_code(user_id=u1["user_id"], code=c4["code"], current_ts=t_after_exp)
        self.assertEqual(info3["pro_expires_at"], t_after_exp + 7 * 86400)
        self.assertTrue(self.store.public_user_dict(row3, current_ts=t_after_exp)["is_pro"])

        # 无效兑换码与旧版 PRO 码拒绝
        with self.assertRaises(ac.AuthError) as ctx_invalid:
            self.store.redeem_pro_code(user_id=u2["user_id"], code="Premium-0000-0000-0000", current_ts=t_after_exp)
        self.assertIn("兑换码无效", str(ctx_invalid.exception))
        with self.assertRaises(ac.AuthError) as ctx_legacy:
            self.store.redeem_pro_code(user_id=u2["user_id"], code="PRO-0000-0000-0000", current_ts=t_after_exp)
        self.assertIn("旧版 PRO 兑换码已作废", str(ctx_legacy.exception))

    def test_legacy_pro_codes_auto_revoked_on_migration_and_rejected(self) -> None:
        self.assertEqual(ac.make_code_hint("Premium-ABCD-EFGH-JKLM"), "Premium-ABCD-****-JKLM")
        self.assertEqual(ac.make_code_hint("PRO-ABCD-EFGH-JKLM"), "PRO-ABCD-****-JKLM")

        t0 = 1_760_000_000
        with tempfile.TemporaryDirectory() as td:
            mig_db = Path(td) / "legacy_pro.db"
            s1 = ac.AccountStore(mig_db, secret="mig-test")
            u_hist = s1.register_user(username="HistPro", password="password1", current_ts=t0)
            c_new_em = s1.create_email_code(email="newuser_mig@example.com", purpose="bind_signup", current_ts=t0)
            u_new = s1.register_user(
                username="NewUser",
                password="password1",
                email="newuser_mig@example.com",
                email_code=c_new_em,
                current_ts=t0,
            )

            legacy_unused = "PRO-AAAA-BBBB-CCCC"
            legacy_used = "PRO-DDDD-EEEE-FFFF"
            legacy_unused_hash = ac.hash_redeem_code(ac.normalize_redeem_code(legacy_unused))
            legacy_used_hash = ac.hash_redeem_code(ac.normalize_redeem_code(legacy_used))
            hist_exp = t0 + 30 * 86400

            with s1._lock:
                s1._conn.execute(
                    """
                    INSERT INTO pro_redeem_codes (code_hash, code_hint, duration_days, note, created_at)
                    VALUES (?, ?, ?, ?, ?)
                    """,
                    (legacy_unused_hash, ac.make_code_hint(legacy_unused), 30, "legacy unused", t0),
                )
                s1._conn.execute(
                    """
                    INSERT INTO pro_redeem_codes (code_hash, code_hint, duration_days, note, created_at, redeemed_by, redeemed_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (legacy_used_hash, ac.make_code_hint(legacy_used), 30, "legacy used", t0, u_hist["user_id"], t0 + 5),
                )
                s1._conn.execute(
                    "UPDATE users SET pro_expires_at = ?, updated_at = ? WHERE user_id = ?",
                    (hist_exp, t0 + 5, u_hist["user_id"]),
                )
                s1._conn.commit()

            new_codes = s1.create_redeem_codes(count=3, duration_days=15, note="new batch", current_ts=t0 + 10)
            s1.close()

            # 模拟部署重启：重新初始化 AccountStore 会幂等作废未使用的旧版 PRO- 码
            s2 = ac.AccountStore(mig_db, secret="mig-test")
            try:
                revoked_rows = s2.list_redeem_codes(status="revoked")
                self.assertEqual(len(revoked_rows), 1)
                self.assertEqual(revoked_rows[0]["code_hint"], "PRO-AAAA-****-CCCC")

                # 未使用的旧版 PRO 码被拒绝并提示使用新版 Premium- 开头兑换码
                with self.assertRaises(ac.AuthError) as ctx_rev:
                    s2.redeem_pro_code(user_id=u_new["user_id"], code=legacy_unused, current_ts=t0 + 20)
                self.assertEqual(ctx_rev.exception.status_code, 400)
                self.assertIn("旧版 PRO", str(ctx_rev.exception))
                self.assertIn("Premium-", str(ctx_rev.exception))

                # 已兑换的旧版 PRO 码保持 redeemed 状态，老用户权益不受影响，再次兑换仍返回 409
                redeemed_rows = s2.list_redeem_codes(status="redeemed")
                self.assertEqual(len(redeemed_rows), 1)
                self.assertEqual(redeemed_rows[0]["code_hint"], "PRO-DDDD-****-FFFF")
                self.assertIsNone(redeemed_rows[0]["revoked_at"])
                hist_pub = s2.public_user_dict(s2.get_user_row(u_hist["user_id"]), current_ts=t0 + 20)
                self.assertTrue(hist_pub["is_pro"])
                self.assertEqual(hist_pub["pro_expires_at"], hist_exp)
                with self.assertRaises(ac.ConflictError) as ctx_used:
                    s2.redeem_pro_code(user_id=u_new["user_id"], code=legacy_used, current_ts=t0 + 20)
                self.assertEqual(str(ctx_used.exception), "该兑换码已被使用")

                # 新版 Premium- 兑换码不受影响，且兼容全大写/小写无连字符输入
                unused_rows = s2.list_redeem_codes(status="unused")
                self.assertEqual(len(unused_rows), 3)
                variants = [
                    new_codes[0]["code"],
                    new_codes[1]["code"].upper(),
                    new_codes[2]["code"].lower().replace("-", ""),
                ]
                for idx, variant in enumerate(variants):
                    row_ok, info_ok = s2.redeem_pro_code(
                        user_id=u_new["user_id"],
                        code=variant,
                        current_ts=t0 + 30 + idx,
                    )
                    self.assertEqual(info_ok["duration_days"], 15)
                    self.assertTrue(s2.public_user_dict(row_ok, current_ts=t0 + 30 + idx)["is_pro"])
            finally:
                s2.close()

    def test_free_ai_generation_quota_and_stale_release(self) -> None:
        t0 = 1_760_000_000
        u = self.store.register_user(username="FreeAI", password="password1", current_ts=t0)
        uid = u["user_id"]

        # 第一次预占后失败/取消 -> 不消耗次数，可再次预占
        g1 = self.store.reserve_ai_paper_generation(user_id=uid, paper_id="ai-1", current_ts=t0)
        with self.assertRaises(ac.ProRequiredError) as ctx_run:
            self.store.reserve_ai_paper_generation(user_id=uid, paper_id="ai-dup", current_ts=t0 + 5)
        self.assertEqual(ctx_run.exception.extra["code"], "pro_required_ai_gen")

        self.store.finish_ai_paper_generation(g1, status="failed", current_ts=t0 + 10)
        g2 = self.store.reserve_ai_paper_generation(user_id=uid, paper_id="ai-2", current_ts=t0 + 20)
        self.store.finish_ai_paper_generation(g2, status="cancelled", current_ts=t0 + 25)

        # 超时僵死 running 任务会自动释放
        self.store.reserve_ai_paper_generation(user_id=uid, paper_id="ai-stale", current_ts=t0 + 30)
        t_after_stale = t0 + 30 + ac.AI_GEN_RUNNING_STALE_SEC + 1
        g4 = self.store.reserve_ai_paper_generation(user_id=uid, paper_id="ai-ok", current_ts=t_after_stale)
        self.store.finish_ai_paper_generation(g4, status="succeeded", current_ts=t_after_stale + 10)

        # 成功后永久消耗唯一一次 AI 生卷配额
        with self.assertRaises(ac.ProRequiredError):
            self.store.reserve_ai_paper_generation(user_id=uid, paper_id="ai-more", current_ts=t_after_stale + 20)
        pub = self.store.public_user_dict(self.store.get_user_row(uid), current_ts=t_after_stale + 20)
        self.assertEqual(pub["quota"]["ai_gen_used"], 1)
        self.assertEqual(pub["quota"]["ai_gen_remaining"], 0)
        self.assertEqual(pub["quota"]["allowed_ai_paper_ids"], ["ai-ok"])

        # 升级 Pro 后无限次生卷（须先绑定邮箱才可使用兑换码）
        em_code = self.store.create_email_code(
            email="ai_pro_user@example.com", purpose="bind_account", user_id=uid, current_ts=t_after_stale + 20
        )
        self.store.bind_email(
            user_id=uid, email="ai_pro_user@example.com", code=em_code, current_ts=t_after_stale + 20
        )
        code = self.store.create_redeem_codes(count=1, duration_days=30, current_ts=t_after_stale + 20)[0]
        self.store.redeem_pro_code(user_id=uid, code=code["code"], current_ts=t_after_stale + 30)
        g5 = self.store.reserve_ai_paper_generation(user_id=uid, paper_id="ai-pro-1", current_ts=t_after_stale + 40)
        self.store.finish_ai_paper_generation(g5, status="succeeded", current_ts=t_after_stale + 50)
        g6 = self.store.reserve_ai_paper_generation(user_id=uid, paper_id="ai-pro-2", current_ts=t_after_stale + 60)
        self.assertGreater(g6, g5)

    def test_free_paper_access_and_shanghai_daily_exam_limit(self) -> None:
        # 2026-06-01 23:55 UTC+8 == 2026-06-01 15:55 UTC
        import datetime as _dt

        t_day1 = int(_dt.datetime(2026, 6, 1, 15, 55, tzinfo=_dt.timezone.utc).timestamp())
        t_day2 = int(_dt.datetime(2026, 6, 1, 16, 5, tzinfo=_dt.timezone.utc).timestamp())  # 北京时间次日 00:05
        self.assertEqual(ac.shanghai_day_key(t_day1), "2026-06-01")
        self.assertEqual(ac.shanghai_day_key(t_day2), "2026-06-02")

        u = self.store.register_user(username="Student", password="password1", current_ts=t_day1)
        u_other = self.store.register_user(username="Other", password="password1", current_ts=t_day1)
        uid = u["user_id"]

        # 为 u 生成 1 套成功的 AI 卷，为 other 生成 1 套 AI 卷
        g_own = self.store.reserve_ai_paper_generation(user_id=uid, paper_id="ai-own", current_ts=t_day1)
        self.store.finish_ai_paper_generation(g_own, status="succeeded", current_ts=t_day1)
        g_oth = self.store.reserve_ai_paper_generation(user_id=u_other["user_id"], paper_id="ai-other", current_ts=t_day1)
        self.store.finish_ai_paper_generation(g_oth, status="succeeded", current_ts=t_day1)

        # 未授权真题与他人的 AI 卷被拒绝
        for blocked_pid in ("2026-C", "2026-D", "2025-A", "ai-other"):
            with self.assertRaises(ac.ProRequiredError) as ctx:
                self.store.check_and_record_exam_start(user_id=uid, paper_id=blocked_pid, current_ts=t_day1)
            self.assertEqual(ctx.exception.extra["code"], "pro_required_paper")

        # 2026-A 与自己的 AI 卷各做 1 次（当日满 2 次）
        self.store.check_and_record_exam_start(user_id=uid, paper_id="2026-A", current_ts=t_day1)
        self.store.check_and_record_exam_start(user_id=uid, paper_id="ai-own", current_ts=t_day1 + 10)

        # 当日第 3 次（即使选 2026-B）被每日上限拦截
        with self.assertRaises(ac.ProRequiredError) as ctx_daily:
            self.store.check_and_record_exam_start(user_id=uid, paper_id="2026-B", current_ts=t_day1 + 20)
        self.assertEqual(ctx_daily.exception.extra["code"], "pro_required_daily_limit")

        # 跨北京时间 0 点后恢复 2 次额度
        self.store.check_and_record_exam_start(user_id=uid, paper_id="2026-B", current_ts=t_day2)
        pub_d2 = self.store.public_user_dict(self.store.get_user_row(uid), current_ts=t_day2)
        self.assertEqual(pub_d2["quota"]["daily_exam_used"], 1)
        self.assertEqual(pub_d2["quota"]["daily_exam_remaining"], 1)

        # 测试账号 ZZY 全部真题与无限次均放行
        zzy = self.store.register_user(username="ZZY", password="password1", current_ts=t_day1)
        for _ in range(5):
            self.store.check_and_record_exam_start(user_id=zzy["user_id"], paper_id="2018-E", current_ts=t_day1)

    def test_manage_pro_cli_end_to_end(self) -> None:
        import contextlib
        import io
        from server import manage_pro

        with tempfile.TemporaryDirectory() as td:
            cli_db = Path(td) / "cli_accounts.db"
            s = ac.AccountStore(cli_db, secret="cli-test")
            u = s.register_user(username="CliUser", password="password1")
            s.close()

            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc = manage_pro.main(["--db", str(cli_db), "generate", "--days", "15", "--count", "2", "--note", "batch1"])
            self.assertEqual(rc, 0)
            out = buf.getvalue()
            codes = re.findall(r"Premium-[A-Z2-9]{4}-[A-Z2-9]{4}-[A-Z2-9]{4}", out)
            self.assertEqual(len(codes), 2)

            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                self.assertEqual(manage_pro.main(["--db", str(cli_db), "list-codes", "--status", "unused"]), 0)
            self.assertEqual(buf.getvalue().count("[unused]"), 2)

            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                self.assertEqual(manage_pro.main(["--db", str(cli_db), "revoke-code", codes[0]]), 0)

            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                self.assertEqual(manage_pro.main(["--db", str(cli_db), "grant", "--user", "CliUser", "--days", "10"]), 0)
            self.assertIn("限时 Premium", buf.getvalue())

            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                self.assertEqual(manage_pro.main(["--db", str(cli_db), "show-user", "--user", u["user_id"]]), 0)
            self.assertIn("限时 Premium", buf.getvalue())

            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                self.assertEqual(manage_pro.main(["--db", str(cli_db), "grant", "--user", "CliUser", "--clear"]), 0)
            self.assertIn("免费版", buf.getvalue())

    def test_server_routes_wire_pro_and_quota_checks(self) -> None:
        import ast

        auth_src = (SERVER_DIR / "auth.py").read_text(encoding="utf-8")
        app_src = (SERVER_DIR / "app.py").read_text(encoding="utf-8")

        self.assertIn('@router.post("/api/account/pro/redeem")', auth_src)
        self.assertIn('@router.post("/api/account/exam/start")', auth_src)
        self.assertIn('"pro_enabled": True', auth_src)

        self.assertEqual(ac.FREE_AI_GEN_LIMIT, 1)
        tree = ast.parse(app_src, filename="server/app.py")
        for fn_name in ("create_generate_paper_job", "generate_paper"):
            fn = next(
                n for n in tree.body
                if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name == fn_name
            )
            seg = ast.get_source_segment(app_src, fn) or ""
            self.assertIn("auth.require_current_user(request)", seg, msg=f"{fn_name} missing auth check")
            self.assertIn("reserve_ai_paper_generation(", seg, msg=f"{fn_name} missing AI quota check")
            self.assertIn("status_code=403", seg, msg=f"{fn_name} missing 403 Pro response")
            self.assertIn('"pro_required_ai_gen"', seg, msg=f"{fn_name} missing pro_required_ai_gen code")

    def test_clear_auth_cookies_uses_valid_starlette_kwargs(self) -> None:
        auth_src = (SERVER_DIR / "auth.py").read_text(encoding="utf-8")
        fn_start = auth_src.index("def _clear_auth_cookies(")
        fn_end = auth_src.index("\n\ndef ", fn_start)
        fn_body = auth_src[fn_start:fn_end]
        self.assertIn("response.delete_cookie(SESSION_COOKIE_NAME", fn_body)
        self.assertIn("response.delete_cookie(AUTH_HINT_COOKIE_NAME", fn_body)
        self.assertNotIn("max_age", fn_body)
        self.assertNotIn("expires", fn_body)

    def test_sliding_window_limiter_retry_after_and_release(self) -> None:
        limiter = ac.SlidingWindowLimiter(1, 60)
        self.assertEqual(limiter.retry_after("a@example.com", now=100.0), 0)
        self.assertTrue(limiter.hit("a@example.com", now=100.0))
        self.assertFalse(limiter.hit("a@example.com", now=100.1))
        self.assertEqual(limiter.retry_after("a@example.com", now=100.1), 60)
        self.assertEqual(limiter.retry_after("a@example.com", now=142.2), 18)
        self.assertEqual(limiter.retry_after("a@example.com", now=160.0), 0)
        self.assertTrue(limiter.hit("a@example.com", now=160.0))
        self.assertEqual(limiter.retry_after("a@example.com", now=161.0), 59)
        limiter.release_last("a@example.com")
        self.assertEqual(limiter.retry_after("a@example.com", now=161.0), 0)
        self.assertTrue(limiter.hit("a@example.com", now=161.0))

    def test_send_email_code_route_returns_cooldown_and_retry_after(self) -> None:
        self.assertEqual(ac.EMAIL_CODE_RESEND_COOLDOWN_SEC, 60)
        auth_src = (SERVER_DIR / "auth.py").read_text(encoding="utf-8")
        fn_start = auth_src.index("async def send_email_code(")
        fn_end = auth_src.index("\n\n@router.", fn_start)
        fn_body = auth_src[fn_start:fn_end]
        for expected in (
            "LIMIT_OTP_EMAIL_60S.retry_after(limit_key)",
            '"retry_after": wait_sec',
            "LIMIT_OTP_EMAIL_60S.release_last(limit_key)",
            '"resend_cooldown": core.EMAIL_CODE_RESEND_COOLDOWN_SEC',
        ):
            self.assertIn(expected, fn_body, msg=f"send_email_code missing {expected}")

        for rel in ("landing/login/index.html", "landing/signup/index.html"):
            html_src = (ROOT_DIR / rel).read_text(encoding="utf-8")
            for token in (
                "font-variant-numeric:tabular-nums",
                "restoreCountdown",
                "retryAfter",
                "resend_cooldown",
            ):
                self.assertIn(token, html_src, msg=f"{rel} missing {token}")

    def test_change_username_and_delete_exam_record_isolation(self) -> None:
        u1 = self.store.register_user(username="ZZY", password="password1")
        u2 = self.store.register_user(username="Alice", password="password2")
        self.assertEqual(u1["pro_permanent"], 1)

        # Exact-case duplicate name rejected
        with self.assertRaises(ac.ConflictError):
            self.store.change_username(user_id=u1["user_id"], new_username="Alice")

        # Same name rejected
        with self.assertRaises(ac.AuthError):
            self.store.change_username(user_id=u1["user_id"], new_username="ZZY")

        # Case-insensitive duplicate of another user's name is rejected
        with self.assertRaises(ac.ConflictError):
            self.store.change_username(user_id=u1["user_id"], new_username="alice")

        # Pure 8-digit name rejected
        with self.assertRaises(ac.AuthError):
            self.store.change_username(user_id=u1["user_id"], new_username="87654321")

        # Valid rename preserves pro_permanent on u1
        renamed = self.store.change_username(user_id=u1["user_id"], new_username="NewZZY")
        self.assertEqual(renamed["username"], "NewZZY")
        self.assertEqual(renamed["pro_permanent"], 1)

        # Non-permanent user renaming to ZZY does NOT gain permanent pro
        renamed2 = self.store.change_username(user_id=u2["user_id"], new_username="AlicePro")
        self.assertEqual(renamed2["pro_permanent"], 0)

        # History delete respects user isolation
        self.store.save_exam_record(u1["user_id"], {"id": "rec-u1", "paper_id": "2026-A", "paper_title": "2026 A", "score_20": 18})
        self.assertFalse(self.store.delete_exam_record(u2["user_id"], "rec-u1"))
        self.assertEqual(len(self.store.list_exam_records(u1["user_id"])), 1)
        self.assertTrue(self.store.delete_exam_record(u1["user_id"], "rec-u1"))
        self.assertEqual(len(self.store.list_exam_records(u1["user_id"])), 0)

    def test_one_email_maps_to_single_account_and_id(self) -> None:
        t0 = 1_760_000_000
        # User A requests a bind_signup code and registers with unique@example.com
        pre_code_a = self.store.create_email_code(
            email="unique@example.com", purpose="bind_signup", current_ts=t0
        )
        u_a = self.store.register_user(
            username="UserA",
            password="password1",
            email="unique@example.com",
            email_code=pre_code_a,
            current_ts=t0 + 10,
        )

        # Sending bind_signup OTP for already-bound email (exact or mixed case) is rejected
        for em in ("unique@example.com", "UNIQUE@Example.com"):
            with self.assertRaises(ac.ConflictError) as ctx:
                self.store.create_email_code(email=em, purpose="bind_signup", current_ts=t0 + 20)
            self.assertIn("一个邮箱仅可对应一个账号和 ID", str(ctx.exception))

        # Registering another user with the same email (even with a pre-issued code) is rejected
        with self.assertRaises(ac.ConflictError):
            self.store.register_user(
                username="UserA2",
                password="password1",
                email="UNIQUE@example.com",
                email_code=pre_code_a,
                current_ts=t0 + 25,
            )

        # User B without email cannot check, request OTP for, or bind User A's email
        u_b = self.store.register_user(username="UserB", password="password2", current_ts=t0 + 30)
        with self.assertRaises(ac.ConflictError):
            self.store.check_email_bind_allowed(u_b["user_id"], "UNIQUE@Example.com", current_ts=t0 + 35)
        with self.assertRaises(ac.ConflictError):
            self.store.create_email_code(
                email="UNIQUE@Example.com", purpose="bind_account", user_id=u_b["user_id"], current_ts=t0 + 35
            )
        with self.assertRaises(ac.ConflictError):
            self.store.bind_email(
                user_id=u_b["user_id"], email="UNIQUE@Example.com", code="123456", current_ts=t0 + 35
            )

        # Pre-issued bind_account code race: User B gets code before User A registers with race@example.com
        b_race_code = self.store.create_email_code(
            email="race@example.com", purpose="bind_account", user_id=u_b["user_id"], current_ts=t0 + 40
        )
        a_race_code = self.store.create_email_code(
            email="race@example.com", purpose="bind_signup", current_ts=t0 + 41
        )
        u_race = self.store.register_user(
            username="RaceWinner",
            password="password3",
            email="race@example.com",
            email_code=a_race_code,
            current_ts=t0 + 42,
        )
        with self.assertRaises(ac.ConflictError):
            self.store.bind_email(
                user_id=u_b["user_id"], email="race@example.com", code=b_race_code, current_ts=t0 + 43
            )
        owner = self.store.find_user_by_email("race@example.com")
        self.assertIsNotNone(owner)
        self.assertEqual(owner["user_id"], u_race["user_id"])
        self.assertIsNone(self.store.get_user_row(u_b["user_id"])["email"])

        # Signup UI copy must not advertise automatic 8-digit ID generation
        auth_gate_src = (ROOT_DIR / "lib" / "ui" / "screens" / "auth_gate_screen.dart").read_text(encoding="utf-8")
        signup_html = (ROOT_DIR / "landing" / "signup" / "index.html").read_text(encoding="utf-8")
        for src in (auth_gate_src, signup_html):
            self.assertNotIn("系统将自动生成唯一", src)
            self.assertNotIn("自动生成唯一 8 位数字", src)

    def test_delete_account_unbound_cascades_and_preserves_redeemed_code(self) -> None:
        t0 = 1_760_000_000
        u = self.store.register_user(username="DelUnbound", password="password1", current_ts=t0)
        uid = u["user_id"]
        tok = self.store.create_session(uid, current_ts=t0)
        self.store.set_avatar(uid, _TINY_PNG_B64, current_ts=t0)
        av_path = self.store.get_avatar_path(uid)
        self.assertIsNotNone(av_path)
        self.assertTrue(av_path.is_file())

        self.store.save_exam_record(
            uid, {"id": "rec-del-1", "paper_id": "2026-A", "paper_title": "2026 A", "score_20": 17}
        )
        gen_id = self.store.reserve_ai_paper_generation(user_id=uid, paper_id="ai-del-1", current_ts=t0)
        self.store.finish_ai_paper_generation(gen_id, status="succeeded", current_ts=t0)
        self.store.check_and_record_exam_start(user_id=uid, paper_id="2026-A", current_ts=t0)
        code_item = self.store.create_redeem_codes(count=1, duration_days=30, current_ts=t0)[0]
        # 未绑定邮箱的账号不可直接核销兑换码
        with self.assertRaises(ac.AuthError) as ctx_unbound:
            self.store.redeem_pro_code(user_id=uid, code=code_item["code"], current_ts=t0)
        self.assertEqual(ctx_unbound.exception.extra.get("code"), "email_required")
        # 由另一个已绑定邮箱的用户核销一次，随后验证注销不影响已兑换记录
        helper_em = self.store.create_email_code(email="helper_redeem@example.com", purpose="bind_signup", current_ts=t0)
        u_helper = self.store.register_user(
            username="HelperBound",
            password="password1",
            email="helper_redeem@example.com",
            email_code=helper_em,
            current_ts=t0,
        )
        self.store.redeem_pro_code(user_id=u_helper["user_id"], code=code_item["code"], current_ts=t0)
        helper_code_del = self.store.create_email_code(
            email="helper_redeem@example.com", purpose="delete_account", user_id=u_helper["user_id"], current_ts=t0 + 5
        )
        self.store.delete_account(
            user_id=u_helper["user_id"], password="password1", email_code=helper_code_del, current_ts=t0 + 5
        )

        # Wrong / empty password rejected without deleting
        with self.assertRaises(ac.AuthError):
            self.store.delete_account(user_id=uid, password="", current_ts=t0 + 10)
        with self.assertRaises(ac.AuthError):
            self.store.delete_account(user_id=uid, password="wrong", current_ts=t0 + 10)
        self.assertIsNotNone(self.store.get_user_row(uid))

        # Cannot request delete_account OTP when no email is bound
        with self.assertRaises(ac.AuthError):
            self.store.create_email_code(
                email="nobody@example.com", purpose="delete_account", user_id=uid, current_ts=t0 + 10
            )

        info = self.store.delete_account(user_id=uid, password="password1", current_ts=t0 + 20)
        self.assertEqual(info["user_id"], uid)
        self.assertEqual(info["username"], "DelUnbound")
        self.assertIsNone(info["email"])
        self.assertIsNone(self.store.get_user_row(uid))
        self.assertIsNone(self.store.get_user_by_session(tok, current_ts=t0 + 25))
        self.assertEqual(self.store.list_exam_records(uid), [])
        self.assertFalse(av_path.exists())

        with self.store._lock:
            self.assertEqual(
                self.store._conn.execute("SELECT COUNT(*) FROM ai_paper_generations WHERE user_id = ?", (uid,)).fetchone()[0],
                0,
            )
            self.assertEqual(
                self.store._conn.execute("SELECT COUNT(*) FROM exam_attempts WHERE user_id = ?", (uid,)).fetchone()[0],
                0,
            )
            code_row = self.store._conn.execute(
                "SELECT redeemed_by, redeemed_at FROM pro_redeem_codes WHERE code_hash = ?",
                (ac.hash_redeem_code(ac.normalize_redeem_code(code_item["code"])),),
            ).fetchone()
            self.assertIsNone(code_row["redeemed_by"])
            self.assertIsNotNone(code_row["redeemed_at"])

        # Username freed and redeemed code remains unusable (requires bound email for new user too)
        new_em_code = self.store.create_email_code(email="del_new_em@example.com", purpose="bind_signup", current_ts=t0 + 30)
        u_new = self.store.register_user(
            username="DelUnbound",
            password="password2",
            email="del_new_em@example.com",
            email_code=new_em_code,
            current_ts=t0 + 30,
        )
        self.assertNotEqual(u_new["user_id"], uid)
        with self.assertRaises(ac.ConflictError):
            self.store.redeem_pro_code(user_id=u_new["user_id"], code=code_item["code"], current_ts=t0 + 35)

    def test_delete_account_bound_email_requires_matching_otp_and_frees_email(self) -> None:
        t0 = 1_760_000_000
        signup_code = self.store.create_email_code(
            email="delme@example.com", purpose="bind_signup", current_ts=t0
        )
        u = self.store.register_user(
            username="DelBound",
            password="password1",
            email="delme@example.com",
            email_code=signup_code,
            current_ts=t0,
        )
        uid = u["user_id"]

        # Mismatched email rejected when requesting OTP
        with self.assertRaises(ac.AuthError):
            self.store.create_email_code(
                email="other@example.com", purpose="delete_account", user_id=uid, current_ts=t0 + 10
            )

        # Missing email_code rejected
        with self.assertRaises(ac.AuthError):
            self.store.delete_account(user_id=uid, password="password1", current_ts=t0 + 10)

        # Wrong-purpose OTP (reset_password) rejected
        reset_code = self.store.create_email_code(
            email="delme@example.com", purpose="reset_password", user_id=uid, current_ts=t0 + 10
        )
        with self.assertRaises(ac.AuthError):
            self.store.delete_account(
                user_id=uid, password="password1", email_code=reset_code, current_ts=t0 + 15
            )

        # Valid delete_account OTP with wrong code rejected first
        del_code = self.store.create_email_code(
            email="delme@example.com", purpose="delete_account", user_id=uid, current_ts=t0 + 20
        )
        bad_code = "000000" if del_code != "000000" else "111111"
        with self.assertRaises(ac.AuthError):
            self.store.delete_account(
                user_id=uid, password="password1", email_code=bad_code, current_ts=t0 + 25
            )
        self.assertIsNotNone(self.store.get_user_row(uid))

        # Valid password + delete_account OTP deletes account and cleans email_codes
        info = self.store.delete_account(
            user_id=uid, password="password1", email_code=del_code, current_ts=t0 + 30
        )
        self.assertEqual(info["email"], "delme@example.com")
        self.assertIsNone(self.store.get_user_row(uid))
        self.assertIsNone(self.store.find_user_by_email("delme@example.com"))
        with self.store._lock:
            self.assertEqual(
                self.store._conn.execute(
                    "SELECT COUNT(*) FROM email_codes WHERE user_id = ? OR email_lower = ?",
                    (uid, "delme@example.com"),
                ).fetchone()[0],
                0,
            )

        # Permanently deleted account's bound email is blacklisted and blocked from OTP & re-registration
        self.assertTrue(self.store.is_email_blacklisted("delme@example.com"))
        with self.assertRaises(ac.AuthError) as ctx_bl_otp:
            self.store.create_email_code(
                email="delme@example.com", purpose="bind_signup", current_ts=t0 + 40
            )
        self.assertEqual(ctx_bl_otp.exception.status_code, 403)
        self.assertEqual(ctx_bl_otp.exception.extra.get("code"), "email_blacklisted")
        with self.assertRaises(ac.AuthError) as ctx_bl:
            self.store.register_user(
                username="DelBoundNew",
                password="password2",
                email="delme@example.com",
                email_code="123456",
                current_ts=t0 + 40,
            )
        self.assertEqual(ctx_bl.exception.status_code, 403)
        self.assertEqual(ctx_bl.exception.extra.get("code"), "email_blacklisted")

        # Explicit admin removal from blacklist allows re-use
        self.assertTrue(self.store.unblacklist_email("delme@example.com", current_ts=t0 + 45))
        signup_code2 = self.store.create_email_code(
            email="delme@example.com", purpose="bind_signup", current_ts=t0 + 46
        )
        u2 = self.store.register_user(
            username="DelBoundNew",
            password="password2",
            email="delme@example.com",
            email_code=signup_code2,
            current_ts=t0 + 50,
        )
        self.assertNotEqual(u2["user_id"], uid)

    def test_delete_account_route_and_send_code_wiring(self) -> None:
        auth_src = (SERVER_DIR / "auth.py").read_text(encoding="utf-8")
        self.assertIn('@router.post("/api/account/delete")', auth_src)
        self.assertIn("purge_user_feedback(uid)", auth_src)
        self.assertIn("LIMIT_DELETE_FAIL_USER", auth_src)
        self.assertIn("LIMIT_DELETE_FAIL_IP", auth_src)
        self.assertIn('"delete_account"', auth_src)
        self.assertIn("_schedule_account_deleted_email", auth_src)
        self.assertIn("_clear_auth_cookies(resp, request)", auth_src)
        self.assertIn('"Cross-Origin-Resource-Policy": "cross-origin"', auth_src)

        subj, html_b, txt = ac.render_account_deleted_email(
            "Alice", "10002026", "alice@example.com", deleted_ts=1_760_000_000
        )
        self.assertIn("注销", subj)
        self.assertIn("Alice", txt)
        self.assertIn("10002026", txt)
        self.assertIn("alice@example.com", txt)
        self.assertIn("北京时间", txt)
        self.assertIn("OpenCELST Premium", txt)
        self.assertIn("OpenCELST Premium", html_b)
        self.assertNotIn("OpenCELST Pro", html_b)
        self.assertNotIn("Pro 权益", html_b)
        self.assertNotIn("OpenCELST Pro", txt)
        self.assertNotIn("Pro 权益", txt)
        self.assertIn("Evander Y. Zhao", html_b)
        self.assertIn("Kevin Lin", html_b)
        self.assertIn("若非本人操作", html_b)
        self.assertIn("若非本人操作", txt)
        self.assertIn("support@opencelst.cv", html_b)
        self.assertIn("support@opencelst.cv", txt)
        expected_not_you = "若此次注销并非由你本人发起，请尽快写信至 support@opencelst.cv 并附上原用户 ID，我们会第一时间协助核查。"
        self.assertIn(expected_not_you, txt)
        self.assertIn("若此次注销并非由你本人发起，请尽快写信至 ", html_b)
        self.assertIn("并附上原用户 ID，我们会第一时间协助核查。", html_b)

        # XSS escaping for dynamic nickname
        _, xss_html, _ = ac.render_account_deleted_email(
            "<script>alert(1)</script>", "10002027", "xss@example.com", deleted_ts=1_760_000_000
        )
        self.assertNotIn("<script>alert(1)</script>", xss_html)
        self.assertIn("&lt;script&gt;alert(1)&lt;/script&gt;", xss_html)

        login_html = (ROOT_DIR / "landing" / "login" / "index.html").read_text(encoding="utf-8")
        self.assertIn("Q.get('deleted') === '1'", login_html)
        self.assertIn("账号已永久注销", login_html)

    def test_unbind_email_requires_matching_otp_preserves_cooldown_and_releases_email(self) -> None:
        t0 = 1_760_000_000
        # Unbound account cannot request unbind OTP or unbind
        unbound_user = self.store.register_user(
            username="UnbindNoMail",
            password="password1",
            current_ts=t0,
        )
        with self.assertRaises(ac.AuthError):
            self.store.create_email_code(
                email="nobody@example.com",
                purpose="unbind_email",
                user_id=unbound_user["user_id"],
                current_ts=t0 + 5,
            )
        with self.assertRaises(ac.AuthError):
            self.store.unbind_email(
                user_id=unbound_user["user_id"],
                code="123456",
                current_ts=t0 + 5,
            )

        # Bound account
        signup_code = self.store.create_email_code(
            email="unbindme@example.com", purpose="bind_signup", current_ts=t0
        )
        u = self.store.register_user(
            username="UnbindUser",
            password="password1",
            email="unbindme@example.com",
            email_code=signup_code,
            current_ts=t0,
        )
        uid = u["user_id"]

        # Mismatched email rejected when requesting unbind OTP
        with self.assertRaises(ac.AuthError):
            self.store.create_email_code(
                email="other@example.com", purpose="unbind_email", user_id=uid, current_ts=t0 + 10
            )

        # Wrong-purpose OTPs rejected
        for wrong_purpose in ("bind_account", "reset_password", "delete_account"):
            if wrong_purpose == "bind_account":
                target_email = "another@example.com"
                wrong_code = self.store.create_email_code(
                    email=target_email, purpose=wrong_purpose, user_id=uid, current_ts=t0 + 15 * 86400 + 10
                )
            else:
                wrong_code = self.store.create_email_code(
                    email="unbindme@example.com", purpose=wrong_purpose, user_id=uid, current_ts=t0 + 10
                )
            with self.assertRaises(ac.AuthError):
                self.store.unbind_email(user_id=uid, code=wrong_code, current_ts=t0 + 15)

        # Wrong code rejected
        unbind_code = self.store.create_email_code(
            email="unbindme@example.com", purpose="unbind_email", user_id=uid, current_ts=t0 + 20
        )
        bad_code = "000000" if unbind_code != "000000" else "111111"
        with self.assertRaises(ac.AuthError):
            self.store.unbind_email(user_id=uid, code=bad_code, current_ts=t0 + 25)
        self.assertEqual(self.store.get_user_row(uid)["email"], "unbindme@example.com")

        # Valid unbind_email OTP succeeds, releases email, clears sensitive OTPs, preserves email_bound_at cooldown
        updated, old_email = self.store.unbind_email(user_id=uid, code=unbind_code, current_ts=t0 + 30)
        self.assertEqual(old_email, "unbindme@example.com")
        self.assertIsNone(updated["email"])
        self.assertIsNone(updated["email_lower"])
        self.assertEqual(int(updated["email_bound_at"]), t0)
        self.assertIsNone(self.store.find_user_by_email("unbindme@example.com"))
        with self.assertRaises(ac.UnauthorizedError):
            self.store.verify_login("unbindme@example.com", "password1")
        with self.store._lock:
            self.assertEqual(
                self.store._conn.execute(
                    """
                    SELECT COUNT(*) FROM email_codes
                    WHERE email_lower = ? AND purpose IN ('unbind_email', 'reset_password', 'delete_account')
                      AND consumed_at IS NULL
                    """,
                    ("unbindme@example.com",),
                ).fetchone()[0],
                0,
            )

        # Rebinding back to original email is always allowed after unbind
        self.assertEqual(
            self.store.check_email_bind_allowed(uid, "unbindme@example.com", current_ts=t0 + 35),
            "unbindme@example.com",
        )
        # Registration grants 1 free change to a new email
        self.assertEqual(
            self.store.check_email_bind_allowed(uid, "newmail@example.com", current_ts=t0 + 35),
            "newmail@example.com",
        )

        # Another account can register with the released email
        signup_code2 = self.store.create_email_code(
            email="unbindme@example.com", purpose="bind_signup", current_ts=t0 + 40
        )
        u2 = self.store.register_user(
            username="UnbindNewOwner",
            password="password2",
            email="unbindme@example.com",
            email_code=signup_code2,
            current_ts=t0 + 40,
        )
        self.assertNotEqual(u2["user_id"], uid)

        # First bind to a new email consumes the 1 free change (email_change_count: 0 -> 1)
        rebind_code = self.store.create_email_code(
            email="newmail@example.com", purpose="bind_account", user_id=uid, current_ts=t0 + 50
        )
        u_rebound = self.store.bind_email(user_id=uid, email="newmail@example.com", code=rebind_code, current_ts=t0 + 50)
        self.assertEqual(u_rebound["email"], "newmail@example.com")
        self.assertEqual(int(u_rebound["email_change_count"]), 1)

        # Second unbind + binding a third new email OR rebinding the previous email within 15 days hits CooldownError
        unbind_code2 = self.store.create_email_code(
            email="newmail@example.com", purpose="unbind_email", user_id=uid, current_ts=t0 + 60
        )
        self.store.unbind_email(user_id=uid, code=unbind_code2, current_ts=t0 + 65)
        with self.assertRaises(ac.CooldownError):
            self.store.check_email_bind_allowed(uid, "newmail@example.com", current_ts=t0 + 70)
        with self.assertRaises(ac.CooldownError):
            self.store.check_email_bind_allowed(uid, "thirdmail@example.com", current_ts=t0 + 70)

        # Backend reset_email_bind_quota immediately restores binding to a new email
        self.store.reset_email_bind_quota(uid, count=0, current_ts=t0 + 75)
        self.assertEqual(
            self.store.check_email_bind_allowed(uid, "thirdmail@example.com", current_ts=t0 + 80),
            "thirdmail@example.com",
        )
        rebind_code3 = self.store.create_email_code(
            email="thirdmail@example.com", purpose="bind_account", user_id=uid, current_ts=t0 + 80
        )
        u_rebound3 = self.store.bind_email(
            user_id=uid, email="thirdmail@example.com", code=rebind_code3, current_ts=t0 + 80
        )
        self.assertEqual(u_rebound3["email"], "thirdmail@example.com")

    def test_post_signup_email_bind_enters_cooldown_and_blocks_rebind_after_unbind(self) -> None:
        t0 = 1_760_000_000
        u = self.store.register_user(
            username="LateBindUser",
            password="password1",
            current_ts=t0,
        )
        uid = u["user_id"]
        pub0 = self.store.public_user_dict(u, current_ts=t0)
        self.assertFalse(pub0["email_bound_at_signup"])
        self.assertEqual(pub0["email_free_changes_remaining"], 0)
        self.assertIsNone(pub0["email_rebind_available_at"])

        # Bind email 14 days after signup -> immediately enters a full 15-day cooldown from bind time
        t_bind = t0 + 14 * 86400
        bind_code = self.store.create_email_code(
            email="late@example.com", purpose="bind_account", user_id=uid, current_ts=t_bind
        )
        u_bound = self.store.bind_email(
            user_id=uid, email="late@example.com", code=bind_code, current_ts=t_bind
        )
        expected_avail = t_bind + 15 * 86400
        pub_bound = self.store.public_user_dict(u_bound, current_ts=t_bind)
        self.assertFalse(pub_bound["email_bound_at_signup"])
        self.assertEqual(pub_bound["email_free_changes_remaining"], 0)
        self.assertEqual(pub_bound["email_rebind_available_at"], expected_avail)

        # Cannot immediately change email
        with self.assertRaises(ac.CooldownError):
            self.store.check_email_bind_allowed(uid, "other@example.com", current_ts=t_bind + 10)
        with self.assertRaises(ac.CooldownError):
            self.store.create_email_code(
                email="other@example.com", purpose="change_email", user_id=uid, current_ts=t_bind + 10
            )

        # Can immediately unbind with valid OTP, keeping the cooldown active
        unbind_code = self.store.create_email_code(
            email="late@example.com", purpose="unbind_email", user_id=uid, current_ts=t_bind + 20
        )
        u_unbound, old_email = self.store.unbind_email(user_id=uid, code=unbind_code, current_ts=t_bind + 25)
        self.assertEqual(old_email, "late@example.com")
        self.assertIsNone(u_unbound["email"])
        pub_unbound = self.store.public_user_dict(u_unbound, current_ts=t_bind + 25)
        self.assertEqual(pub_unbound["email_rebind_available_at"], expected_avail)

        # Cannot re-bind EITHER original email OR new email during cooldown
        for target in ("late@example.com", "other@example.com"):
            with self.assertRaises(ac.CooldownError) as ctx_err:
                self.store.check_email_bind_allowed(uid, target, current_ts=t_bind + 30)
            self.assertIn("暂不可重新绑定邮箱", str(ctx_err.exception))
            with self.assertRaises(ac.CooldownError):
                self.store.create_email_code(
                    email=target, purpose="bind_account", user_id=uid, current_ts=t_bind + 30
                )

        # Still blocked 1 second before expiry, allowed at expiry
        with self.assertRaises(ac.CooldownError):
            self.store.check_email_bind_allowed(uid, "late@example.com", current_ts=expected_avail - 1)
        self.assertEqual(
            self.store.check_email_bind_allowed(uid, "late@example.com", current_ts=expected_avail),
            "late@example.com",
        )

        # Admin reset lifts cooldown immediately
        self.store.reset_email_bind_quota(uid, count=0, current_ts=t_bind + 60)
        self.assertEqual(
            self.store.check_email_bind_allowed(uid, "other@example.com", current_ts=t_bind + 61),
            "other@example.com",
        )

    def test_signup_with_email_unbind_then_rebind_same_email_consumes_quota(self) -> None:
        t0 = 1_760_000_000
        signup_code = self.store.create_email_code(
            email="same@example.com", purpose="bind_signup", current_ts=t0
        )
        u = self.store.register_user(
            username="SameRebindUser",
            password="password1",
            email="same@example.com",
            email_code=signup_code,
            current_ts=t0,
        )
        uid = u["user_id"]
        pub0 = self.store.public_user_dict(u, current_ts=t0)
        self.assertTrue(pub0["email_bound_at_signup"])
        self.assertEqual(pub0["email_free_changes_remaining"], 1)
        self.assertIsNone(pub0["email_rebind_available_at"])

        # Unbind and immediately re-bind the same email consumes the 1 signup-day opportunity
        unbind_code = self.store.create_email_code(
            email="same@example.com", purpose="unbind_email", user_id=uid, current_ts=t0 + 10
        )
        self.store.unbind_email(user_id=uid, code=unbind_code, current_ts=t0 + 15)
        rebind_code = self.store.create_email_code(
            email="same@example.com", purpose="bind_account", user_id=uid, current_ts=t0 + 20
        )
        u_rebound = self.store.bind_email(
            user_id=uid, email="same@example.com", code=rebind_code, current_ts=t0 + 25
        )
        pub_rebound = self.store.public_user_dict(u_rebound, current_ts=t0 + 25)
        self.assertEqual(pub_rebound["email_change_count"], 1)
        self.assertEqual(pub_rebound["email_free_changes_remaining"], 0)
        self.assertEqual(pub_rebound["email_rebind_available_at"], t0 + 15 * 86400)

        # Subsequent change or unbind-then-rebind is blocked until cooldown ends
        with self.assertRaises(ac.CooldownError):
            self.store.check_email_bind_allowed(uid, "another@example.com", current_ts=t0 + 30)
        unbind_code2 = self.store.create_email_code(
            email="same@example.com", purpose="unbind_email", user_id=uid, current_ts=t0 + 35
        )
        self.store.unbind_email(user_id=uid, code=unbind_code2, current_ts=t0 + 40)
        with self.assertRaises(ac.CooldownError):
            self.store.check_email_bind_allowed(uid, "same@example.com", current_ts=t0 + 45)

    def test_unbind_email_route_and_receipt_email(self) -> None:
        auth_src = (SERVER_DIR / "auth.py").read_text(encoding="utf-8")
        self.assertIn('@router.post("/api/account/email/unbind")', auth_src)
        self.assertIn('"unbind_email"', auth_src)
        self.assertIn("_schedule_email_unbound_email", auth_src)
        self.assertIn("当前账号尚未绑定邮箱，无需解绑", auth_src)

        subj, html_b, txt = ac.render_email_unbound_email(
            "Alice", "10002026", "alice@example.com", unbound_ts=1_760_000_000
        )
        self.assertIn("解绑", subj)
        self.assertNotIn("注销", subj)
        self.assertNotIn("欢迎加入", subj)
        for body in (html_b, txt):
            self.assertIn("邮箱已解除绑定", body)
            self.assertIn("Alice", body)
            self.assertIn("10002026", body)
            self.assertIn("alice@example.com", body)
            self.assertIn("若非本人操作", body)
            self.assertIn("support@opencelst.cv", body)
            self.assertIn("OpenCELST, Shantou, Guangdong", body)
        self.assertIn("@media (prefers-color-scheme: dark)", html_b)
        self.assertIn("-webkit-tap-highlight-color: transparent", html_b)
        self.assertIn("outline: none", html_b)
        self.assertIn("&copy; 2027 OpenCELST &middot; MIT License", html_b)
        self.assertNotIn("<svg", html_b.lower())
        self.assertNotIn("<script", html_b.lower())
        self.assertLess(len(html_b.encode("utf-8")), 90 * 1024)

    def test_register_conflict_specific_reasons_and_no_502(self) -> None:
        from unittest import mock

        t0 = 1_760_000_000
        code = self.store.create_email_code(email="taken@example.com", purpose="bind_signup", current_ts=t0)
        self.store.register_user(
            username="TakenName",
            password="password1",
            email="taken@example.com",
            email_code=code,
            current_ts=t0,
        )

        # Conflict checks run before expensive password hashing
        with mock.patch.object(ac, "hash_password", side_effect=AssertionError("hash_password should not be called")):
            with self.assertRaises(ac.ConflictError) as ctx_user:
                self.store.register_user(username="TakenName", password="password2", current_ts=t0 + 1)
            self.assertEqual(ctx_user.exception.status_code, 409)
            self.assertEqual(str(ctx_user.exception), ac.USERNAME_ALREADY_TAKEN_MSG)
            self.assertEqual(ctx_user.exception.extra.get("field"), "username")

            with self.assertRaises(ac.ConflictError) as ctx_email:
                self.store.register_user(
                    username="FreshName",
                    password="password2",
                    email="TAKEN@example.com",
                    email_code="123456",
                    current_ts=t0 + 2,
                )
            self.assertEqual(ctx_email.exception.status_code, 409)
            self.assertEqual(str(ctx_email.exception), ac.EMAIL_ALREADY_BOUND_MSG)
            self.assertEqual(ctx_email.exception.extra.get("field"), "email")

            with self.assertRaises(ac.ConflictError) as ctx_both:
                self.store.register_user(
                    username="TakenName",
                    password="password2",
                    email="taken@example.com",
                    email_code="123456",
                    current_ts=t0 + 3,
                )
            self.assertEqual(ctx_both.exception.status_code, 409)
            self.assertEqual(str(ctx_both.exception), ac.USERNAME_AND_EMAIL_TAKEN_MSG)
            self.assertEqual(ctx_both.exception.extra.get("fields"), ["username", "email"])

        # Backend route never emits HTTP 502, offloads hashing, checks conflicts on OTP, and releases limiters
        auth_src = (SERVER_DIR / "auth.py").read_text(encoding="utf-8")
        self.assertNotIn(", 502", auth_src)
        self.assertNotIn("status_code=502", auth_src)
        self.assertNotIn("status=502", auth_src)
        self.assertIn("asyncio.to_thread(\n            store.register_user,", auth_src)
        self.assertIn("store.find_user_by_username(raw_username)", auth_src)
        self.assertIn("LIMIT_OTP_EMAIL_60S.release_last(limit_key)", auth_src)
        self.assertIn("_release_reg_limiters", auth_src)
        self.assertIn("sqlite3.IntegrityError", auth_src)

        # Web signup & Flutter client handle error/detail and avoid exposing raw 502
        signup_html = (ROOT_DIR / "landing" / "signup" / "index.html").read_text(encoding="utf-8")
        self.assertIn("j.error || j.detail", signup_html)
        self.assertIn("用户名或邮箱已被占用，请更换后重试", signup_html)
        self.assertIn("服务响应异常，请稍后重试", signup_html)
        self.assertIn("区分大小写", signup_html)

        ctrl_dart = (ROOT_DIR / "lib" / "core" / "auth" / "auth_controller.dart").read_text(encoding="utf-8")
        self.assertIn("502 || 503 || 504 => '服务响应异常，请稍后重试'", ctrl_dart)
        self.assertIn("409 => '用户名或邮箱已被占用，请更换后重试'", ctrl_dart)

    def test_new_email_templates_and_captcha_proof(self) -> None:
        from server import auth_security as sec

        subj_chg, html_chg, txt_chg = ac.render_email_changed_email(
            "Alice",
            "10000001",
            "new@example.com",
            changed_ts=1_760_000_000,
        )
        self.assertIn("邮箱", subj_chg)
        self.assertIn("new@example.com", txt_chg)
        self.assertIn("new@example.com", html_chg)
        self.assertNotIn("copy.html", html_chg)

        subj_prem, html_prem, txt_prem = ac.render_premium_thank_you_email(
            "Alice",
            "10000001",
            duration_days=90,
            expires_at=1_768_000_000,
        )
        self.assertIn("Premium", subj_prem)
        self.assertIn("Premium", txt_prem)
        self.assertIn("Premium", html_prem)
        self.assertNotIn("OpenCELST Pro", html_prem)
        for body in (txt_prem, html_prem):
            self.assertIn("非公益", body)
            self.assertIn("成本", body)
            self.assertNotIn("非" + "营利", body)
            self.assertNotIn("非" + "盈利", body)

        # Distinct verification email for change_email
        s_reg, h_reg, _ = ac.render_verification_email("123456", purpose="bind_signup")
        s_chg, h_chg, _ = ac.render_verification_email("654321", purpose="change_email")
        self.assertNotEqual(s_reg, s_chg)
        self.assertNotIn("copy.html", h_reg)
        self.assertNotIn("一键复制验证码", h_chg)
        self.assertNotIn("双击数字或点击上方按钮一键复制", h_chg)
        self.assertIn('valign="middle"', h_chg)

        # Captcha proof issue/verify round-trip
        proof = sec.issue_captcha_proof("secret-k", "iphash1", purpose="register", ttl_sec=300, current_ts=1000)
        self.assertTrue(sec.verify_captcha_proof("secret-k", "iphash1", proof, expected_purpose="register", current_ts=1100))
        self.assertFalse(sec.verify_captcha_proof("secret-k", "iphash2", proof, expected_purpose="register", current_ts=1100))
        self.assertFalse(sec.verify_captcha_proof("secret-k", "iphash1", proof, expected_purpose="login", current_ts=1100))
        self.assertFalse(sec.verify_captcha_proof("secret-k", "iphash1", proof, expected_purpose="register", current_ts=1400))

    def test_invite_codes_generated_on_email_bind_and_redeemed_on_signup(self) -> None:
        t0 = 1_760_000_000
        # Unbound user has no invite codes yet
        inviter = self.store.register_user(username="Inviter", password="password1", current_ts=t0)
        empty_info = self.store.list_user_invite_codes(inviter["user_id"])
        self.assertFalse(empty_info["email_bound"])
        self.assertEqual(empty_info["codes"], [])

        # Binding email auto-generates exactly 1 unique invite code per user
        bind_code = self.store.create_email_code(email="inviter@example.com", purpose="bind_account", user_id=inviter["user_id"], current_ts=t0 + 1)
        self.store.bind_email(user_id=inviter["user_id"], email="inviter@example.com", code=bind_code, current_ts=t0 + 2)
        info = self.store.list_user_invite_codes(inviter["user_id"])
        self.assertTrue(info["email_bound"])
        self.assertEqual(len(info["codes"]), 1)
        first_code = info["codes"][0]["code"]
        self.assertEqual(info["invite_code"], first_code)

        # A second bound user receives a DIFFERENT unique invite code
        inviter2 = self.store.register_user(username="InviterTwo", password="password1", current_ts=t0 + 3)
        bind_code2 = self.store.create_email_code(email="inviter-other@example.com", purpose="bind_account", user_id=inviter2["user_id"], current_ts=t0 + 4)
        self.store.bind_email(user_id=inviter2["user_id"], email="inviter-other@example.com", code=bind_code2, current_ts=t0 + 5)
        info2 = self.store.list_user_invite_codes(inviter2["user_id"])
        self.assertEqual(len(info2["codes"]), 1)
        self.assertNotEqual(first_code, info2["codes"][0]["code"])

        # Changing email via change_email purpose also works (after 15-day rebind cooldown)
        chg_code = self.store.create_email_code(email="inviter2@example.com", purpose="change_email", user_id=inviter["user_id"], current_ts=t0 + 16 * 86400)
        self.assertEqual(len(chg_code), 6)

        # Unbound signup cannot redeem an invite code
        with self.assertRaises(ac.AuthError) as unbound_err:
            self.store.register_user(
                username="InviteeNoMail",
                password="password2",
                invite_code=first_code,
                current_ts=t0 + 6,
            )
        self.assertIn("请先绑定邮箱后再使用邀请码", str(unbound_err.exception))

        # First 4 invitees register WITH verified email + invite code -> two distinct 7d vouchers created, NO direct pro_expires_at mutation
        seen_vouchers: set[str] = set()
        redeem_pairs: list[tuple[str, str, str]] = []
        for idx in range(1, 5):
            em = f"invitee{idx}@example.com"
            ec = self.store.create_email_code(email=em, purpose="bind_signup", current_ts=t0 + 10 + idx)
            out_rewards: list[dict] = []
            inv_u = self.store.register_user(
                username=f"Invitee{idx}",
                password="password2",
                email=em,
                email_code=ec,
                invite_code=first_code,
                current_ts=t0 + 10 + idx,
                out_rewards=out_rewards,
            )
            self.assertIsNone(inv_u["pro_expires_at"])
            self.assertEqual(len(out_rewards), 1)
            bundle = out_rewards[0]
            self.assertEqual(bundle["reward_days"], 7)
            v_inviter = bundle["inviter"]["voucher_code"]
            v_invitee = bundle["invitee"]["voucher_code"]
            self.assertTrue(v_inviter.startswith("Premium-"))
            self.assertTrue(v_invitee.startswith("Premium-"))
            self.assertNotEqual(v_inviter, v_invitee)
            self.assertNotIn(v_inviter, seen_vouchers)
            self.assertNotIn(v_invitee, seen_vouchers)
            seen_vouchers.update({v_inviter, v_invitee})
            redeem_pairs.append((str(inv_u["user_id"]), v_inviter, v_invitee))

        after4 = self.store.list_user_invite_codes(inviter["user_id"])
        self.assertEqual(after4["invited_count"], 4)
        self.assertEqual(after4["remaining_uses"], 1)
        inviter_after4 = self.store.get_user_row(inviter["user_id"])
        self.assertIsNone(inviter_after4["pro_expires_at"])

        # Redeem the first pair of vouchers; each grants +7d and cannot be reused
        first_invitee_uid, v1_inviter, v1_invitee = redeem_pairs[0]
        inv_after_r, r_info1 = self.store.redeem_pro_code(user_id=inviter["user_id"], code=v1_inviter, current_ts=t0 + 18)
        self.assertEqual(r_info1["duration_days"], 7)
        self.assertEqual(int(inv_after_r["pro_expires_at"]), (t0 + 18) + 7 * 86400)
        ine_after_r, r_info2 = self.store.redeem_pro_code(user_id=first_invitee_uid, code=v1_invitee, current_ts=t0 + 19)
        self.assertEqual(r_info2["duration_days"], 7)
        self.assertEqual(int(ine_after_r["pro_expires_at"]), (t0 + 19) + 7 * 86400)
        with self.assertRaises(ac.ConflictError):
            self.store.redeem_pro_code(user_id=inviter["user_id"], code=v1_inviter, current_ts=t0 + 20)

        # 5th redemption via apply_invite_code on an already-registered email-bound user succeeds with email vouchers
        ec5 = self.store.create_email_code(email="invitee5@example.com", purpose="bind_signup", current_ts=t0 + 20)
        invitee5 = self.store.register_user(
            username="Invitee5",
            password="password3",
            email="invitee5@example.com",
            email_code=ec5,
            current_ts=t0 + 20,
        )
        prev_inviter_exp = int(self.store.get_user_row(inviter["user_id"])["pro_expires_at"])
        res5 = self.store.apply_invite_code(user_id=invitee5["user_id"], code=first_code, current_ts=t0 + 25)
        self.assertEqual(res5["reward_days"], 7)
        self.assertEqual(res5["reward_mode"], "email_voucher")
        self.assertIsNone(self.store.get_user_row(invitee5["user_id"])["pro_expires_at"])
        self.assertEqual(int(self.store.get_user_row(inviter["user_id"])["pro_expires_at"]), prev_inviter_exp)
        self.assertTrue(res5["inviter_voucher_code"].startswith("Premium-"))
        self.assertTrue(res5["invitee_voucher_code"].startswith("Premium-"))
        self.assertNotEqual(res5["inviter_voucher_code"], res5["invitee_voucher_code"])
        # Redeem 5th invite vouchers -> +7d each
        self.store.redeem_pro_code(user_id=inviter["user_id"], code=res5["inviter_voucher_code"], current_ts=t0 + 26)
        self.store.redeem_pro_code(user_id=invitee5["user_id"], code=res5["invitee_voucher_code"], current_ts=t0 + 26)
        self.assertEqual(int(self.store.get_user_row(invitee5["user_id"])["pro_expires_at"]), (t0 + 26) + 7 * 86400)
        self.assertEqual(int(self.store.get_user_row(inviter["user_id"])["pro_expires_at"]), prev_inviter_exp + 7 * 86400)

        after5 = self.store.list_user_invite_codes(inviter["user_id"])
        self.assertEqual(after5["invited_count"], 5)
        self.assertEqual(after5["remaining_uses"], 0)

        # Verify invite_redemptions stores reward metadata & hashes
        with self.store._lock:
            ir_rows = self.store._conn.execute(
                "SELECT reward_days, reward_issued_at, inviter_voucher_hash, inviter_voucher_hint, invitee_voucher_hash, invitee_voucher_hint FROM invite_redemptions WHERE code = ?",
                (first_code,),
            ).fetchall()
        self.assertEqual(len(ir_rows), 5)
        for r in ir_rows:
            self.assertEqual(int(r["reward_days"]), 7)
            self.assertIsNotNone(r["reward_issued_at"])
            self.assertTrue(r["inviter_voucher_hash"])
            self.assertTrue(str(r["inviter_voucher_hint"]).startswith("Premium-"))
            self.assertTrue(r["invitee_voucher_hash"])
            self.assertTrue(str(r["invitee_voucher_hint"]).startswith("Premium-"))

        # 6th attempt hits the 5-use cap
        ec6 = self.store.create_email_code(email="invitee6@example.com", purpose="bind_signup", current_ts=t0 + 30)
        with self.assertRaises(ac.AuthError):
            self.store.register_user(
                username="Invitee6",
                password="password4",
                email="invitee6@example.com",
                email_code=ec6,
                invite_code=first_code,
                current_ts=t0 + 30,
            )

        # If an inviter unbinds their email, their invite code is rejected at BOTH register_user and apply_invite_code
        unbind_code = self.store.create_email_code(
            email="inviter-other@example.com", purpose="unbind_email", user_id=inviter2["user_id"], current_ts=t0 + 32
        )
        self.store.unbind_email(user_id=inviter2["user_id"], code=unbind_code, current_ts=t0 + 33)
        inviter2_code = info2["invite_code"]
        ec_unavail = self.store.create_email_code(email="invitee-unavail@example.com", purpose="bind_signup", current_ts=t0 + 34)
        with self.assertRaises(ac.AuthError) as reg_unavail_err:
            self.store.register_user(
                username="InviteeUnavail",
                password="password4",
                email="invitee-unavail@example.com",
                email_code=ec_unavail,
                invite_code=inviter2_code,
                current_ts=t0 + 34,
            )
        self.assertEqual(reg_unavail_err.exception.extra.get("code"), "invite_unavailable")
        invitee_bound_other = self.store.register_user(
            username="InviteeOtherBound",
            password="password4",
            email="invitee-unavail@example.com",
            email_code=ec_unavail,
            current_ts=t0 + 35,
        )
        with self.assertRaises(ac.AuthError) as app_unavail_err:
            self.store.apply_invite_code(user_id=invitee_bound_other["user_id"], code=inviter2_code, current_ts=t0 + 36)
        self.assertEqual(app_unavail_err.exception.extra.get("code"), "invite_unavailable")

        # bind_email safety net: unrewarded invite_redemptions row issues 2 vouchers once when both sides become bound
        pending_inviter = self.store.register_user(username="PendInv", password="password1", current_ts=t0 + 37)
        p_inv_bind = self.store.create_email_code(
            email="pend-inv@example.com", purpose="bind_account", user_id=pending_inviter["user_id"], current_ts=t0 + 37
        )
        self.store.bind_email(user_id=pending_inviter["user_id"], email="pend-inv@example.com", code=p_inv_bind, current_ts=t0 + 37)
        p_code = self.store.list_user_invite_codes(pending_inviter["user_id"])["invite_code"]
        pending_invitee = self.store.register_user(username="PendIne", password="password1", current_ts=t0 + 38)
        with self.store._lock:
            self.store._conn.execute(
                "INSERT INTO invite_redemptions (code, inviter_user_id, invitee_user_id, created_at) VALUES (?, ?, ?, ?)",
                (p_code, pending_inviter["user_id"], pending_invitee["user_id"], t0 + 38),
            )
            self.store._conn.commit()
        p_ine_bind = self.store.create_email_code(
            email="pend-ine@example.com", purpose="bind_account", user_id=pending_invitee["user_id"], current_ts=t0 + 39
        )
        pending_out: list[dict] = []
        self.store.bind_email(
            user_id=pending_invitee["user_id"],
            email="pend-ine@example.com",
            code=p_ine_bind,
            current_ts=t0 + 39,
            out_rewards=pending_out,
        )
        self.assertEqual(len(pending_out), 1)
        self.assertNotEqual(
            pending_out[0]["inviter"]["voucher_code"],
            pending_out[0]["invitee"]["voucher_code"],
        )
        # Subsequent rebind must NOT re-issue vouchers
        p_ine_rebind = self.store.create_email_code(
            email="pend-ine2@example.com", purpose="change_email", user_id=pending_invitee["user_id"], current_ts=t0 + 16 * 86400
        )
        rebind_out: list[dict] = []
        self.store.bind_email(
            user_id=pending_invitee["user_id"],
            email="pend-ine2@example.com",
            code=p_ine_rebind,
            current_ts=t0 + 16 * 86400,
            out_rewards=rebind_out,
        )
        self.assertEqual(rebind_out, [])

        # Email OTP login works for bound users
        login_otp = self.store.create_email_code(
            email="inviter@example.com", purpose="email_login", user_id=inviter["user_id"], current_ts=t0 + 40
        )
        logged_row = self.store.verify_email_code_login(
            email="inviter@example.com", code=login_otp, current_ts=t0 + 45
        )
        self.assertEqual(logged_row["user_id"], inviter["user_id"])

        # Invalid/unknown invite code still fails
        ec_bad = self.store.create_email_code(email="invitee-bad@example.com", purpose="bind_signup", current_ts=t0 + 50)
        with self.assertRaises(ac.AuthError):
            self.store.register_user(
                username="InviteeBad",
                password="password4",
                email="invitee-bad@example.com",
                email_code=ec_bad,
                invite_code="ZZZZZZZZ",
                current_ts=t0 + 50,
            )

    def test_invite_reward_email_render_and_api_dispatch(self) -> None:
        import asyncio
        import importlib
        import sys
        import types
        from unittest.mock import AsyncMock, patch

        # 1. Template renders role-specific copy + distinct voucher code + redemption steps
        inv_subj, inv_html, inv_txt = ac.render_invite_reward_email(
            "Host",
            "10002026",
            role="inviter",
            partner_nickname="Guest",
            reward_days=7,
            voucher_code="Premium-AAAA-BBBB-CCCC",
            invite_code="INV-1234-5678",
        )
        self.assertIn("Premium-AAAA-BBBB-CCCC", inv_html)
        self.assertIn("Premium-AAAA-BBBB-CCCC", inv_txt)
        self.assertIn("INV-1234-5678", inv_html)
        self.assertIn("兑换步骤", inv_html)
        self.assertIn("邀请人专属奖励", inv_txt)
        self.assertIn("7 天", inv_subj)

        ine_subj, ine_html, ine_txt = ac.render_invite_reward_email(
            "Guest",
            "10002088",
            role="invitee",
            partner_nickname="Host",
            reward_days=7,
            voucher_code="Premium-DDDD-EEEE-FFFF",
            invite_code="INV-1234-5678",
        )
        self.assertIn("Premium-DDDD-EEEE-FFFF", ine_html)
        self.assertIn("Premium-DDDD-EEEE-FFFF", ine_txt)
        self.assertIn("受邀好友专属奖励", ine_txt)
        self.assertIn("7 天", ine_subj)

        # 2. FastAPI route dispatch for /api/auth/register and /api/account/invites/apply
        stubs: dict[str, types.ModuleType] = {}

        class _StubRouter:
            def __init__(self, **_kw):
                pass

            def _dec(self, *_a, **_kw):
                return lambda fn: fn

            get = post = put = delete = _dec

        class _StubJSONResponse:
            def __init__(self, content=None, status_code=200, headers=None):
                self.content = content
                self.status_code = status_code
                self.headers = dict(headers or {})

            def delete_cookie(self, *_a, **_kw):
                pass

            def set_cookie(self, *_a, **_kw):
                pass

        class _StubRequest:
            def __init__(self, body: dict):
                self._body = body
                self.headers = {"user-agent": "OpenCELST-Test"}
                self.cookies = {}
                self.client = types.SimpleNamespace(host="127.0.0.1")
                self.url = types.SimpleNamespace(scheme="https", hostname="api.opencelst.cv", port=443)

            async def json(self):
                return self._body

        if "httpx" not in sys.modules:
            httpx_mod = types.ModuleType("httpx")
            httpx_mod.AsyncClient = object
            stubs["httpx"] = httpx_mod
        if "fastapi" not in sys.modules:
            fa_mod = types.ModuleType("fastapi")
            fa_mod.APIRouter = _StubRouter
            fa_mod.Depends = lambda dep=None: dep
            fa_mod.HTTPException = Exception
            fa_mod.Query = lambda default=None, **_kw: default
            fa_mod.Request = _StubRequest
            stubs["fastapi"] = fa_mod
            fa_resp = types.ModuleType("fastapi.responses")
            fa_resp.JSONResponse = _StubJSONResponse
            fa_resp.FileResponse = _StubJSONResponse
            stubs["fastapi.responses"] = fa_resp

        prev_auth = sys.modules.pop("server.auth", None)
        try:
            with patch.dict(sys.modules, stubs):
                auth_mod = importlib.import_module("server.auth")
                auth_mod.reset_security_state_for_tests()
                t0 = ac.now_ts()

                # Prepare bound inviter
                inviter = self.store.register_user(username="ApiInviter", password="password1", current_ts=t0)
                bc = self.store.create_email_code(email="api-inv@example.com", purpose="bind_account", user_id=inviter["user_id"], current_ts=t0)
                self.store.bind_email(user_id=inviter["user_id"], email="api-inv@example.com", code=bc, current_ts=t0)
                inv_code = self.store.list_user_invite_codes(inviter["user_id"])["invite_code"]

                # Case A: /api/auth/register with invite code sends 2 emails, records sent timestamps, and never leaks plaintext codes
                ec_reg = self.store.create_email_code(email="api-reg@example.com", purpose="bind_signup", current_ts=t0)
                sent_mails: list[tuple[str, str, str, str]] = []

                async def _fake_send(to_email, subject, html_body, text_body):
                    sent_mails.append((to_email, subject, html_body, text_body))
                    return True

                async def _run_register_and_apply():
                    with patch.object(auth_mod, "get_store", return_value=self.store), \
                         patch.object(auth_mod, "_check_graphic_captcha", return_value=None), \
                         patch.object(auth_mod, "_consume_graphic_captcha", return_value=None), \
                         patch.object(auth_mod, "_verify_human_proof", new=AsyncMock(return_value=True)), \
                         patch.object(auth_mod.core, "verify_challenge", return_value=True), \
                         patch.object(auth_mod, "send_email", new=_fake_send):
                        reg_resp = await auth_mod.register(
                            _StubRequest({
                                "username": "ApiInviteeReg",
                                "password": "password2",
                                "email": "api-reg@example.com",
                                "email_code": ec_reg,
                                "invite_code": inv_code,
                            })
                        )
                        if auth_mod._bg_mail_tasks:
                            await asyncio.gather(*list(auth_mod._bg_mail_tasks))

                        # Case B: /api/account/invites/apply on another bound user
                        ec_app = self.store.create_email_code(email="api-app@example.com", purpose="bind_signup", current_ts=t0)
                        ine_app = self.store.register_user(
                            username="ApiInviteeApp",
                            password="password3",
                            email="api-app@example.com",
                            email_code=ec_app,
                            current_ts=t0,
                        )
                        app_resp = await auth_mod.account_apply_invite_code(
                            _StubRequest({"code": inv_code}),
                            user={"user_id": ine_app["user_id"]},
                        )
                        if auth_mod._bg_mail_tasks:
                            await asyncio.gather(*list(auth_mod._bg_mail_tasks))
                        return reg_resp, app_resp

                reg_resp, app_resp = asyncio.run(_run_register_and_apply())
                self.assertEqual(reg_resp.status_code, 201)
                self.assertNotIn("Premium-", str(reg_resp.content))
                self.assertEqual(app_resp.status_code, 200)
                self.assertEqual(app_resp.content.get("reward_mode"), "email_voucher")
                self.assertTrue(app_resp.content.get("voucher_emailed"))
                self.assertNotIn("Premium-", str(app_resp.content))

                # 1 welcome email + 2 voucher emails (register) + 2 voucher emails (apply) = 5
                voucher_mails = [m for m in sent_mails if "Premium-" in m[3]]
                self.assertEqual(len(voucher_mails), 4)
                codes_found = set()
                for _to, _subj, _html, txt in voucher_mails:
                    import re as _re
                    found = _re.findall(r"Premium-[A-Z0-9]{4}-[A-Z0-9]{4}-[A-Z0-9]{4}", txt)
                    self.assertEqual(len(found), 1)
                    codes_found.add(found[0])
                self.assertEqual(len(codes_found), 4)
                recipients = [m[0] for m in voucher_mails]
                self.assertEqual(recipients.count("api-inv@example.com"), 2)
                self.assertEqual(recipients.count("api-reg@example.com"), 1)
                self.assertEqual(recipients.count("api-app@example.com"), 1)

                with self.store._lock:
                    rows = self.store._conn.execute(
                        "SELECT inviter_email_sent_at, invitee_email_sent_at FROM invite_redemptions WHERE code = ?",
                        (inv_code,),
                    ).fetchall()
                self.assertEqual(len(rows), 2)
                for r in rows:
                    self.assertIsNotNone(r["inviter_email_sent_at"])
                    self.assertIsNotNone(r["invitee_email_sent_at"])
        finally:
            if prev_auth is not None:
                sys.modules["server.auth"] = prev_auth
            else:
                sys.modules.pop("server.auth", None)

    def test_legacy_invite_redemptions_migration_marks_existing_rows_issued(self) -> None:
        import sqlite3

        with tempfile.TemporaryDirectory() as td:
            db_path = Path(td) / "legacy.db"
            conn = sqlite3.connect(str(db_path))
            conn.executescript(
                """
                CREATE TABLE users (
                    user_id TEXT PRIMARY KEY,
                    username TEXT NOT NULL,
                    username_lower TEXT NOT NULL,
                    password_hash TEXT NOT NULL,
                    email TEXT,
                    email_lower TEXT,
                    email_bound_at INTEGER,
                    email_bound_at_signup INTEGER NOT NULL DEFAULT 0,
                    password_changed_at INTEGER,
                    avatar_file TEXT,
                    avatar_version INTEGER NOT NULL DEFAULT 0,
                    pro_permanent INTEGER NOT NULL DEFAULT 0,
                    pro_expires_at INTEGER,
                    invited_by TEXT,
                    invite_code_used TEXT,
                    created_at INTEGER NOT NULL,
                    updated_at INTEGER NOT NULL
                );
                CREATE TABLE invite_redemptions (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    code TEXT NOT NULL,
                    inviter_user_id TEXT NOT NULL,
                    invitee_user_id TEXT NOT NULL UNIQUE,
                    created_at INTEGER NOT NULL
                );
                INSERT INTO users (user_id, username, username_lower, password_hash, email, email_lower, created_at, updated_at)
                VALUES ('10000001', 'OldInv', 'oldinv', 'h', 'oldinv@example.com', 'oldinv@example.com', 100, 100),
                       ('10000002', 'OldIne', 'oldine', 'h', 'oldine@example.com', 'oldine@example.com', 110, 110);
                INSERT INTO invite_redemptions (code, inviter_user_id, invitee_user_id, created_at)
                VALUES ('INV-AAAA-BBBB', '10000001', '10000002', 110);
                """
            )
            conn.commit()
            conn.close()

            migrated = ac.AccountStore(db_path, secret="mig-secret")
            try:
                with migrated._lock:
                    row = migrated._conn.execute(
                        "SELECT reward_days, reward_issued_at FROM invite_redemptions WHERE code = 'INV-AAAA-BBBB'"
                    ).fetchone()
                    self.assertIsNotNone(row)
                    self.assertEqual(int(row["reward_days"]), 7)
                    self.assertEqual(int(row["reward_issued_at"]), 110)
                    # Calling pending-reward helper must NOT re-issue vouchers for legacy rows
                    issued = migrated._issue_pending_invite_rewards_for_user_locked("10000001", 200)
                    self.assertEqual(issued, [])
            finally:
                migrated.close()

    def test_mutual_invite_code_forbidden_and_defense_in_depth(self) -> None:
        t0 = 1_760_100_000

        # Helper to create an email-bound user
        def _bound_user(username: str, email: str, ts: int, invite_code: str | None = None):
            ec = self.store.create_email_code(email=email, purpose="bind_signup", current_ts=ts)
            out_rewards: list[dict] = []
            row = self.store.register_user(
                username=username,
                password="password1",
                email=email,
                email_code=ec,
                invite_code=invite_code,
                current_ts=ts,
                out_rewards=out_rewards,
            )
            return row, out_rewards

        # Case 1: B registers using A's invite code -> A cannot apply B's code
        user_a, _ = _bound_user("MutualA", "mutual-a@example.com", t0)
        code_a = self.store.list_user_invite_codes(user_a["user_id"])["invite_code"]
        user_b, rewards_ab = _bound_user("MutualB", "mutual-b@example.com", t0 + 1, invite_code=code_a)
        self.assertEqual(len(rewards_ab), 1)
        code_b = self.store.list_user_invite_codes(user_b["user_id"])["invite_code"]

        with self.assertRaises(ac.AuthError) as mutual_err1:
            self.store.apply_invite_code(user_id=user_a["user_id"], code=code_b, current_ts=t0 + 2)
        self.assertEqual(mutual_err1.exception.status_code, 400)
        self.assertEqual(mutual_err1.exception.extra.get("code"), "mutual_invite_forbidden")
        self.assertIn("互相填写邀请码", str(mutual_err1.exception))
        self.assertEqual(self.store.list_user_invite_codes(user_b["user_id"])["invited_count"], 0)
        with self.store._lock:
            rev_row = self.store._conn.execute(
                "SELECT 1 FROM invite_redemptions WHERE inviter_user_id = ? AND invitee_user_id = ?",
                (user_b["user_id"], user_a["user_id"]),
            ).fetchone()
        self.assertIsNone(rev_row)

        # Case 2: A can still apply a third user C's invite code (C never used A's code)
        user_c, _ = _bound_user("MutualC", "mutual-c@example.com", t0 + 3)
        code_c = self.store.list_user_invite_codes(user_c["user_id"])["invite_code"]
        res_ca = self.store.apply_invite_code(user_id=user_a["user_id"], code=code_c, current_ts=t0 + 4)
        self.assertEqual(res_ca["reward_days"], 7)

        # Case 3: D and E register independently; E applies D's code -> D cannot apply E's code
        user_d, _ = _bound_user("MutualD", "mutual-d@example.com", t0 + 5)
        user_e, _ = _bound_user("MutualE", "mutual-e@example.com", t0 + 6)
        code_d = self.store.list_user_invite_codes(user_d["user_id"])["invite_code"]
        code_e = self.store.list_user_invite_codes(user_e["user_id"])["invite_code"]
        res_de = self.store.apply_invite_code(user_id=user_e["user_id"], code=code_d, current_ts=t0 + 7)
        self.assertEqual(res_de["reward_days"], 7)
        with self.assertRaises(ac.AuthError) as mutual_err2:
            self.store.apply_invite_code(user_id=user_d["user_id"], code=code_e, current_ts=t0 + 8)
        self.assertEqual(mutual_err2.exception.status_code, 400)
        self.assertEqual(mutual_err2.exception.extra.get("code"), "mutual_invite_forbidden")

        # Case 4: Legacy defense-in-depth (invited_by set on inviter without redemption row)
        user_f, _ = _bound_user("MutualF", "mutual-f@example.com", t0 + 9)
        user_g, _ = _bound_user("MutualG", "mutual-g@example.com", t0 + 10)
        code_g = self.store.list_user_invite_codes(user_g["user_id"])["invite_code"]
        with self.store._lock:
            self.store._conn.execute(
                "UPDATE users SET invited_by = ? WHERE user_id = ?",
                (user_f["user_id"], user_g["user_id"]),
            )
            self.store._conn.commit()
        with self.assertRaises(ac.AuthError) as legacy_err:
            self.store.apply_invite_code(user_id=user_f["user_id"], code=code_g, current_ts=t0 + 11)
        self.assertEqual(legacy_err.exception.extra.get("code"), "mutual_invite_forbidden")

        # Case 5: _issue_invite_reward_vouchers_locked refuses to issue vouchers if reverse rewarded row exists
        # (use D/E from Case 3: E already redeemed D's code, and D has not redeemed any code yet)
        with self.store._lock:
            cur = self.store._conn.execute(
                "INSERT INTO invite_redemptions (code, inviter_user_id, invitee_user_id, created_at) VALUES (?, ?, ?, ?)",
                (code_e, user_e["user_id"], user_d["user_id"], t0 + 12),
            )
            fake_red_id = int(cur.lastrowid)
            blocked = self.store._issue_invite_reward_vouchers_locked(
                redemption_id=fake_red_id,
                invite_code=code_e,
                inviter_uid=user_e["user_id"],
                invitee_uid=user_d["user_id"],
                current_ts=t0 + 12,
            )
            self.assertIsNone(blocked)
            self.store._conn.execute("DELETE FROM invite_redemptions WHERE id = ?", (fake_red_id,))
            self.store._conn.commit()

        # Case 6: FastAPI POST /api/account/invites/apply returns HTTP 400 + mutual_invite_forbidden
        import asyncio
        import importlib
        import types
        from unittest.mock import patch

        class _StubRequest:
            def __init__(self, payload: dict):
                self._payload = payload
                self.headers = {"x-forwarded-for": "127.0.0.1"}
                self.cookies = {}
                self.client = types.SimpleNamespace(host="127.0.0.1")
                self.url = types.SimpleNamespace(scheme="https", netloc="api.opencelst.cv", path="/api/account/invites/apply")
                self.base_url = "https://api.opencelst.cv/"

            async def json(self):
                return self._payload

        stubs: dict[str, Any] = {}
        if "httpx" not in sys.modules:
            httpx_mod = types.ModuleType("httpx")
            httpx_mod.AsyncClient = object
            stubs["httpx"] = httpx_mod
        if importlib.util.find_spec("fastapi") is None:
            fa = types.ModuleType("fastapi")
            class _APIRouter:
                def __init__(self, *a, **kw): pass
                def _dec(self, *a, **kw): return lambda fn: fn
                get = post = put = delete = _dec
            fa.APIRouter = _APIRouter
            fa.Depends = lambda dep=None: dep
            fa.HTTPException = Exception
            fa.Query = lambda default=None, **_kw: default
            fa.Request = _StubRequest
            fa.UploadFile = object
            fa.File = lambda *a, **kw: None
            stubs["fastapi"] = fa
            fa_resp = types.ModuleType("fastapi.responses")
            class _JSONResponse:
                def __init__(self, content, status_code=200, headers=None):
                    self.content = content
                    self.status_code = status_code
                    self.headers = dict(headers or {})
                def set_cookie(self, *a, **kw): pass
                def delete_cookie(self, *a, **kw): pass
            class _FileResponse:
                def __init__(self, *a, **kw): pass
            fa_resp.JSONResponse = _JSONResponse
            fa_resp.FileResponse = _FileResponse
            stubs["fastapi.responses"] = fa_resp

        prev_auth = sys.modules.pop("server.auth", None)
        try:
            with patch.dict(sys.modules, stubs):
                auth_mod = importlib.import_module("server.auth")
                auth_mod.reset_security_state_for_tests()
                with patch.object(auth_mod, "get_store", return_value=self.store):
                    resp = asyncio.run(
                        auth_mod.account_apply_invite_code(
                            _StubRequest({"code": code_e}),
                            user={"user_id": user_d["user_id"]},
                        )
                    )
                self.assertEqual(resp.status_code, 400)
                if hasattr(resp, "content"):
                    body = resp.content
                else:
                    body = json.loads(resp.body.decode("utf-8"))
                self.assertEqual(body.get("code"), "mutual_invite_forbidden")
                self.assertIn("互相填写邀请码", str(body.get("detail") or body.get("error") or ""))
        finally:
            if prev_auth is not None:
                sys.modules["server.auth"] = prev_auth
            else:
                sys.modules.pop("server.auth", None)

    def test_online_feed_paper_allowed_and_mail_hooks_contracts(self) -> None:
        t0 = 1_760_000_000
        u = self.store.register_user(username="FeedUser", password="password1", current_ts=t0)
        # online- papers bypass free-tier real-paper lock
        self.store.check_and_record_exam_start(user_id=u["user_id"], paper_id="online-20261228-10-01", current_ts=t0 + 1)

        auth_src = (SERVER_DIR / "auth.py").read_text(encoding="utf-8")
        self.assertIn("_schedule_account_deleted_email", auth_src)
        self.assertIn("render_email_changed_email", auth_src)
        self.assertIn("render_premium_thank_you_email", auth_src)

    def test_account_delete_handler_sends_confirmation_only_when_email_bound(self) -> None:
        import asyncio
        import importlib
        import sys
        import types
        from unittest.mock import MagicMock, patch

        stubs: dict[str, types.ModuleType] = {}

        class _StubRouter:
            def __init__(self, **_kw):
                pass

            def _dec(self, *_a, **_kw):
                return lambda fn: fn

            get = post = put = delete = _dec

        class _StubJSONResponse:
            def __init__(self, content=None, status_code=200, headers=None):
                self.content = content
                self.status_code = status_code
                self.headers = dict(headers or {})

            def delete_cookie(self, *_a, **_kw):
                pass

            def set_cookie(self, *_a, **_kw):
                pass

        class _StubRequest:
            def __init__(self, body: dict):
                self._body = body
                self.headers = {}
                self.cookies = {}
                self.client = types.SimpleNamespace(host="127.0.0.1")
                self.url = types.SimpleNamespace(scheme="https", hostname="api.opencelst.cv", port=443)

            async def json(self):
                return self._body

        if "httpx" not in sys.modules:
            httpx_mod = types.ModuleType("httpx")
            httpx_mod.AsyncClient = object
            stubs["httpx"] = httpx_mod

        if "fastapi" not in sys.modules:
            fa_mod = types.ModuleType("fastapi")
            fa_mod.APIRouter = _StubRouter
            fa_mod.Depends = lambda dep=None: dep
            fa_mod.HTTPException = Exception
            fa_mod.Query = lambda default=None, **_kw: default
            fa_mod.Request = _StubRequest
            stubs["fastapi"] = fa_mod

            fa_resp = types.ModuleType("fastapi.responses")
            fa_resp.JSONResponse = _StubJSONResponse
            fa_resp.FileResponse = _StubJSONResponse
            stubs["fastapi.responses"] = fa_resp

        fake_comm = types.ModuleType("server.community")
        fake_comm.purge_user_feedback = MagicMock()
        stubs["server.community"] = fake_comm

        prev_auth = sys.modules.pop("server.auth", None)
        try:
            with patch.dict(sys.modules, stubs):
                auth_mod = importlib.import_module("server.auth")

                # Case 1: bound account triggers _schedule_account_deleted_email
                fake_store_bound = MagicMock()
                fake_store_bound.delete_account.return_value = {
                    "user_id": "10009001",
                    "username": "BoundUser",
                    "email": "bound@example.com",
                }
                with patch.object(auth_mod, "get_store", return_value=fake_store_bound), \
                     patch.object(auth_mod, "_schedule_account_deleted_email") as sched_mock:
                    resp = asyncio.run(
                        auth_mod.account_delete(
                            _StubRequest({"password": "pw", "email_code": "123456"}),
                            user={"user_id": "10009001"},
                        )
                    )
                self.assertEqual(resp.status_code, 200)
                sched_mock.assert_called_once_with("bound@example.com", "BoundUser", "10009001")
                fake_comm.purge_user_feedback.assert_called_once_with("10009001")

                # Case 2: unbound account does NOT trigger _schedule_account_deleted_email
                fake_store_unbound = MagicMock()
                fake_store_unbound.delete_account.return_value = {
                    "user_id": "10009002",
                    "username": "UnboundUser",
                    "email": "",
                }
                with patch.object(auth_mod, "get_store", return_value=fake_store_unbound), \
                     patch.object(auth_mod, "_schedule_account_deleted_email") as sched_mock2:
                    resp2 = asyncio.run(
                        auth_mod.account_delete(
                            _StubRequest({"password": "pw"}),
                            user={"user_id": "10009002"},
                        )
                    )
                self.assertEqual(resp2.status_code, 200)
                sched_mock2.assert_not_called()
        finally:
            sys.modules.pop("server.auth", None)
            if prev_auth is not None:
                sys.modules["server.auth"] = prev_auth

    def test_auth_me_and_require_current_user_report_revoked_session(self) -> None:
        import asyncio
        import importlib
        import json
        import types
        from unittest.mock import patch

        class _StubJSONResponse:
            def __init__(self, content, status_code=200, headers=None):
                self.content = content
                self.status_code = status_code
                self.headers = headers or {}
                self.deleted_cookies = []
                self.cookies = {}

            def set_cookie(self, key, value, **_kw):
                self.cookies[key] = value

            def delete_cookie(self, key, **_kw):
                self.deleted_cookies.append(key)

        class _StubRouter:
            def __init__(self, *_a, **_kw):
                pass

            def get(self, *_a, **_kw):
                return lambda fn: fn

            def post(self, *_a, **_kw):
                return lambda fn: fn

            def delete(self, *_a, **_kw):
                return lambda fn: fn

            def put(self, *_a, **_kw):
                return lambda fn: fn

        class _StubRequest:
            def __init__(self, token="", headers=None, cookies=None):
                self.headers = dict(headers or {})
                if token:
                    self.headers["authorization"] = f"Bearer {token}"
                self.cookies = dict(cookies or {})
                self.url = types.SimpleNamespace(scheme="https")

        stubs = {}
        if "httpx" not in sys.modules:
            httpx_mod = types.ModuleType("httpx")
            httpx_mod.AsyncClient = object
            stubs["httpx"] = httpx_mod
        if "fastapi" not in sys.modules:
            fa_mod = types.ModuleType("fastapi")
            fa_mod.APIRouter = _StubRouter
            fa_mod.Depends = lambda dep=None: dep
            fa_mod.HTTPException = Exception
            fa_mod.Query = lambda default=None, **_kw: default
            fa_mod.Request = _StubRequest
            stubs["fastapi"] = fa_mod
            fa_resp = types.ModuleType("fastapi.responses")
            fa_resp.JSONResponse = _StubJSONResponse
            fa_resp.FileResponse = _StubJSONResponse
            stubs["fastapi.responses"] = fa_resp

        t0 = 1_760_200_000
        code = self.store.create_email_code(email="ep@example.com", purpose="bind_signup", current_ts=t0)
        u = self.store.register_user(
            username="EpUser", password="password1", email="ep@example.com", email_code=code, current_ts=t0
        )
        tok_reset = self.store.create_session(u["user_id"], current_ts=t0 + 1)
        r_code = self.store.create_email_code(
            email="ep@example.com", purpose="reset_password", user_id=u["user_id"], current_ts=t0 + 5
        )
        self.store.reset_password_with_email(
            email="ep@example.com", code=r_code, new_password="password2", current_ts=t0 + 10
        )
        tok_change_other = self.store.create_session(u["user_id"], current_ts=t0 + 20)
        self.store.change_password(
            user_id=u["user_id"], current_password="password2", new_password="password3", current_ts=t0 + 30
        )

        prev_auth = sys.modules.pop("server.auth", None)
        try:
            with patch.dict(sys.modules, stubs):
                auth_mod = importlib.import_module("server.auth")
                with patch.object(auth_mod, "get_store", return_value=self.store):
                    resp = asyncio.run(
                        auth_mod.auth_me(
                            _StubRequest(token=tok_reset, cookies={"oc_session": tok_reset})
                        )
                    )
                    self.assertEqual(resp.status_code, 401)
                    body = resp.content if hasattr(resp, "content") else json.loads(resp.body.decode("utf-8"))
                    self.assertEqual(body.get("code"), "session_revoked_password_reset")
                    self.assertTrue(body.get("session_invalidated"))

                    with self.assertRaises(auth_mod.SessionInvalidatedError) as ctx:
                        auth_mod.require_current_user(_StubRequest(token=tok_change_other))
                    self.assertEqual(ctx.exception.status_code, 401)
                    self.assertEqual(ctx.exception.code, "session_revoked_password_change")
        finally:
            sys.modules.pop("server.auth", None)
            if prev_auth is not None:
                sys.modules["server.auth"] = prev_auth

    def test_password_reset_and_changed_emails_copy_and_wiring(self) -> None:
        v_subj, v_html, v_txt = ac.render_verification_email(
            "654321",
            nickname="Yuan",
            purpose="reset_password",
            email="yuan@example.com",
            user_id="10002026",
            ip="1.2.3.4",
            device="MacOS 客户端",
            location="CN, Shantou, Guangdong",
        )
        self.assertIn("654321", v_subj)
        with mock.patch.dict(os.environ, {"MAIL_CODE_IN_SUBJECT": "0"}):
            v_subj_cons, _, _ = ac.render_verification_email(
                "654321",
                nickname="Yuan",
                purpose="reset_password",
                email="yuan@example.com",
                user_id="10002026",
                ip="1.2.3.4",
                device="MacOS 客户端",
                location="CN, Shantou, Guangdong",
            )
        self.assertIn("重置", v_subj_cons)
        for body in (v_html, v_txt):
            self.assertIn("所有设备（含网页端）", body)
            self.assertIn("重新登录", body)

        for method, expect_subject, expect_phrase, expect_cta in (
            ("reset", "密码已重置", "所有设备（含网页端）的旧登录态均已自动退出", "https://app.opencelst.cv/login"),
            ("change", "密码已修改", "其他所有设备（含网页端）的旧登录态均已自动退出", "https://app.opencelst.cv/"),
        ):
            subj, html_b, txt_b = ac.render_password_changed_email(
                "Yuan",
                "10002026",
                method=method,
                ip="1.2.3.4",
                device="MacOS 客户端",
                location="CN, Shantou, Guangdong",
                changed_ts=1_760_200_000,
            )
            self.assertIn(expect_subject, subj)
            for body in (html_b, txt_b):
                self.assertIn(expect_phrase, body)
                self.assertIn("若非本人操作", body)
                self.assertIn("安全回执", body)
                self.assertIn("10002026", body)
                self.assertIn("MacOS 客户端", body)
                self.assertIn("1.2.3.4", body)
                self.assertIn("support@opencelst.cv", body)
            self.assertIn(expect_cta, html_b)
            self.assertIn(expect_cta, txt_b)
            self.assertIn("prefers-color-scheme: dark", html_b)

        auth_src = (SERVER_DIR / "auth.py").read_text(encoding="utf-8")
        self.assertIn("def _schedule_password_changed_email(", auth_src)
        self.assertIn('method="reset"', auth_src)
        self.assertIn('method="change"', auth_src)

    def test_low_memory_sqlite_pragmas_and_lazy_pillow(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            store = ac.AccountStore(Path(td) / "mem.db", secret="mem-test")
            try:
                cache_size = store._conn.execute("PRAGMA cache_size;").fetchone()[0]
                mmap_size = store._conn.execute("PRAGMA mmap_size;").fetchone()[0]
                self.assertEqual(cache_size, -2000)
                self.assertEqual(mmap_size, 0)
            finally:
                store.close()
        auth_core_src = (SERVER_DIR / "auth_core.py").read_text(encoding="utf-8")
        self.assertIn("def _ensure_pillow():", auth_core_src)
        self.assertIn("find_spec(\"PIL\")", auth_core_src)

    def test_validate_email_rejects_subdomains_aliases_and_disposable(self) -> None:
        # Allowed standard personal / ccTLD / numeric QQ emails
        for ok in (
            "123456789@qq.com",
            "alice@example.com",
            "stu@pku.edu.cn",
            "u@sina.com.cn",
            "bob@ox.ac.uk",
        ):
            self.assertEqual(ac.validate_email(ok), ok)
        # Rejected subdomains, free secondary suffixes, + aliases, disposable/relay domains
        for bad in (
            "a@sub.example.com",
            "a@mail.sub.qq.com",
            "a@x.eu.org",
            "a@foo.us.kg",
            "a+1@gmail.com",
            "a@mailinator.com",
            "a@tempmail.com",
            "a@simplelogin.com",
            "a@dept.pku.edu.cn",
        ):
            with self.assertRaises(ac.AuthError, msg=bad):
                ac.validate_email(bad)

    def test_redeem_requires_bound_email_and_reusable_codes(self) -> None:
        t0 = 1_760_000_000
        unbound = self.store.register_user(username="NoEmailR", password="password1", current_ts=t0)
        c_one = self.store.create_redeem_codes(count=1, duration_days=7, current_ts=t0)[0]
        with self.assertRaises(ac.AuthError) as ctx_em:
            self.store.redeem_pro_code(user_id=unbound["user_id"], code=c_one["code"], current_ts=t0)
        self.assertEqual(ctx_em.exception.extra.get("code"), "email_required")

        users = []
        for idx in range(3):
            em = f"reuser{idx}@example.com"
            otp = self.store.create_email_code(email=em, purpose="bind_signup", current_ts=t0)
            users.append(
                self.store.register_user(
                    username=f"ReuseU{idx}",
                    password="password1",
                    email=em,
                    email_code=otp,
                    current_ts=t0,
                )
            )
        # Default code is strictly one-time
        self.store.redeem_pro_code(user_id=users[0]["user_id"], code=c_one["code"], current_ts=t0 + 1)
        with self.assertRaises(ac.ConflictError):
            self.store.redeem_pro_code(user_id=users[1]["user_id"], code=c_one["code"], current_ts=t0 + 2)

        # Explicit reusable code with max_uses=2: 2 distinct users OK, duplicate user rejected, 3rd user rejected
        c_reuse = self.store.create_redeem_codes(
            count=1, duration_days=14, reusable=True, max_uses=2, current_ts=t0
        )[0]
        self.assertTrue(c_reuse["reusable"])
        self.assertEqual(c_reuse["max_uses"], 2)
        self.store.redeem_pro_code(user_id=users[0]["user_id"], code=c_reuse["code"], current_ts=t0 + 10)
        with self.assertRaises(ac.ConflictError):
            self.store.redeem_pro_code(user_id=users[0]["user_id"], code=c_reuse["code"], current_ts=t0 + 11)
        self.store.redeem_pro_code(user_id=users[1]["user_id"], code=c_reuse["code"], current_ts=t0 + 12)
        with self.assertRaises(ac.ConflictError):
            self.store.redeem_pro_code(user_id=users[2]["user_id"], code=c_reuse["code"], current_ts=t0 + 13)

    def test_ip_hourly_register_limit_two_per_hour(self) -> None:
        from server import auth as auth_mod

        auth_mod.LIMIT_REG_IP_1H.clear()
        try:
            self.assertTrue(auth_mod.LIMIT_REG_IP_1H.hit("iphash-a", now=1000.0))
            self.assertTrue(auth_mod.LIMIT_REG_IP_1H.hit("iphash-a", now=1100.0))
            self.assertFalse(auth_mod.LIMIT_REG_IP_1H.hit("iphash-a", now=1200.0))
            # Allowed again after 1 hour window passes
            self.assertTrue(auth_mod.LIMIT_REG_IP_1H.hit("iphash-a", now=4601.0))
        finally:
            auth_mod.LIMIT_REG_IP_1H.clear()

    def test_delete_account_invalidates_invite_codes_and_blacklists_email(self) -> None:
        t0 = 1_760_000_000
        inv_em = "inviter_del@example.com"
        otp1 = self.store.create_email_code(email=inv_em, purpose="bind_signup", current_ts=t0)
        inviter = self.store.register_user(
            username="InviterDel", password="password1", email=inv_em, email_code=otp1, current_ts=t0
        )
        inv_code = self.store.list_user_invite_codes(inviter["user_id"])["codes"][0]["code"]
        del_otp = self.store.create_email_code(
            email=inv_em, purpose="delete_account", user_id=inviter["user_id"], current_ts=t0 + 5
        )
        self.store.delete_account(
            user_id=inviter["user_id"], password="password1", email_code=del_otp, current_ts=t0 + 5
        )
        self.assertTrue(self.store.is_email_blacklisted(inv_em))
        # Deleted owner's invite code must no longer work
        new_em = "late_invitee@example.com"
        otp2 = self.store.create_email_code(email=new_em, purpose="bind_signup", current_ts=t0 + 10)
        with self.assertRaises(ac.AuthError) as ctx_inv:
            self.store.register_user(
                username="LateInvitee",
                password="password1",
                email=new_em,
                email_code=otp2,
                invite_code=inv_code,
                current_ts=t0 + 10,
            )
        self.assertEqual(ctx_inv.exception.extra.get("code"), "invalid_invite_code")

    def test_30min_4_ip_jump_auto_ban_lenient_subnet_logout_and_email(self) -> None:
        t0 = 1_760_000_000
        em = "jump_user@example.com"
        otp = self.store.create_email_code(email=em, purpose="bind_signup", current_ts=t0)
        u = self.store.register_user(
            username="JumpUser", password="password1", email=em, email_code=otp, current_ts=t0
        )
        uid = u["user_id"]
        tok1 = self.store.create_session(uid, current_ts=t0)
        tok2 = self.store.create_session(uid, current_ts=t0 + 1)

        # Same /24 IPv4 and same /48 IPv6 rotation must NOT trigger ban (lenient against CGNAT)
        for idx, same_net_ip in enumerate(("10.1.2.10", "10.1.2.55", "10.1.2.99", "10.1.2.200")):
            self.assertIsNone(
                self.store.record_user_ip_and_check_jump(user_id=uid, ip=same_net_ip, current_ts=t0 + idx * 10)
            )
        for idx, same_v6 in enumerate(("2001:db8:abcd:1::1", "2001:db8:abcd:2::2", "2001:db8:abcd:3::3")):
            self.assertIsNone(
                self.store.record_user_ip_and_check_jump(user_id=uid, ip=same_v6, current_ts=t0 + 100 + idx * 10)
            )

        # Distinct 3rd & 4th subnets (10.1.2.0/24, 2001:db8:abcd::/48, 203.0.113.0/24, 198.51.100.0/24) -> still allowed (4 total)
        self.assertIsNone(
            self.store.record_user_ip_and_check_jump(user_id=uid, ip="203.0.113.5", current_ts=t0 + 200)
        )
        self.assertIsNone(
            self.store.record_user_ip_and_check_jump(user_id=uid, ip="198.51.100.7", current_ts=t0 + 220)
        )
        # 5th distinct subnet within 30 minutes -> auto ban!
        ban_ev = self.store.record_user_ip_and_check_jump(user_id=uid, ip="192.0.2.9", current_ts=t0 + 250)
        self.assertIsNotNone(ban_ev)
        self.assertEqual(ban_ev["user_id"], uid)
        # All sessions across all devices immediately invalidated
        self.assertIsNone(self.store.get_user_by_session(tok1, current_ts=t0 + 260))
        self.assertIsNone(self.store.get_user_by_session(tok2, current_ts=t0 + 260))
        rev = self.store.get_session_revocation_detail(tok1, current_ts=t0 + 260)
        self.assertEqual(rev["reason"], ac.SESSION_REVOKED_REASON_BANNED)
        # Password & email login blocked with appeal email and user ID
        with self.assertRaises(ac.AuthError) as ctx_pw:
            self.store.verify_login("JumpUser", "password1")
        self.assertEqual(ctx_pw.exception.status_code, 403)
        self.assertEqual(ctx_pw.exception.extra.get("code"), "account_banned")
        self.assertIn(uid, str(ctx_pw.exception))
        self.assertIn("support@opencelst.cv", str(ctx_pw.exception))
        subj, html_b, txt_b = ac.render_account_banned_email(
            "JumpUser", uid, reason=ban_ev["reason"], banned_at=ban_ev["banned_at"]
        )
        self.assertIn(uid, subj)
        self.assertIn(uid, html_b)
        self.assertIn("support@opencelst.cv", html_b)
        self.assertIn("support@opencelst.cv", txt_b)

    def test_five_banned_accounts_auto_blacklists_ip_and_unban_lifts(self) -> None:
        t0 = 1_760_000_000
        bad_ip = "192.0.2.88"
        uids = []
        for idx in range(5):
            u = self.store.register_user(username=f"AbuseU{idx}", password="password1", current_ts=t0 + idx)
            uids.append(u["user_id"])
            res = self.store.ban_user(
                user_id=u["user_id"], reason="abusive", actor="admin", trigger_ip=bad_ip, current_ts=t0 + 10 + idx
            )
            if idx < 4:
                self.assertFalse(res["ip_blacklisted"])
                self.assertFalse(self.store.is_ip_blacklisted(bad_ip))
            else:
                self.assertTrue(res["ip_blacklisted"])
                self.assertTrue(self.store.is_ip_blacklisted(bad_ip))
        # Unbanning 1 user drops strikes below 5 and lifts the auto-blacklist
        unban_res = self.store.unban_user(user_id=uids[0], actor="admin", current_ts=t0 + 100)
        self.assertTrue(len(unban_res["lifted_ip_hashes"]) == 1)
        self.assertFalse(self.store.is_ip_blacklisted(bad_ip))

    def test_redeem_stackable_default_and_non_stackable_exception(self) -> None:
        t0 = 1_760_000_000
        users = []
        for idx in range(2):
            em = f"stacku{idx}@example.com"
            otp = self.store.create_email_code(email=em, purpose="bind_signup", current_ts=t0)
            users.append(
                self.store.register_user(
                    username=f"StackU{idx}",
                    password="password1",
                    email=em,
                    email_code=otp,
                    current_ts=t0,
                )
            )
        u0, u1 = users

        # 1. Default codes stack (30d + 7d invite voucher + 14d reusable = 51d from t0)
        c30 = self.store.create_redeem_codes(count=1, duration_days=30, current_ts=t0)[0]
        c7 = self.store.create_redeem_codes(count=1, duration_days=7, current_ts=t0)[0]
        c14_reusable = self.store.create_redeem_codes(
            count=1, duration_days=14, reusable=True, max_uses=2, current_ts=t0
        )[0]
        self.assertTrue(c30["stackable"])
        self.assertTrue(c7["stackable"])
        self.assertTrue(c14_reusable["stackable"])

        _, info1 = self.store.redeem_pro_code(user_id=u0["user_id"], code=c30["code"], current_ts=t0)
        self.assertTrue(info1["stackable"])
        self.assertFalse(info1["stacked"])
        self.assertIsNone(info1["previous_expires_at"])
        self.assertEqual(info1["pro_expires_at"], t0 + 30 * 86400)

        _, info2 = self.store.redeem_pro_code(user_id=u0["user_id"], code=c7["code"], current_ts=t0 + 10)
        self.assertTrue(info2["stackable"])
        self.assertTrue(info2["stacked"])
        self.assertEqual(info2["previous_expires_at"], t0 + 30 * 86400)
        self.assertEqual(info2["pro_expires_at"], t0 + 37 * 86400)

        _, info3 = self.store.redeem_pro_code(user_id=u0["user_id"], code=c14_reusable["code"], current_ts=t0 + 20)
        self.assertTrue(info3["stackable"])
        self.assertTrue(info3["stacked"])
        self.assertEqual(info3["previous_expires_at"], t0 + 37 * 86400)
        self.assertEqual(info3["pro_expires_at"], t0 + 51 * 86400)

        # 2. Explicit non-stackable one-time code rejected for active timed Pro WITHOUT consuming it
        c_ns = self.store.create_redeem_codes(
            count=1, duration_days=10, stackable=False, note="特价不可叠加", current_ts=t0
        )[0]
        self.assertFalse(c_ns["stackable"])
        with self.assertRaises(ac.ConflictError) as ctx_ns:
            self.store.redeem_pro_code(user_id=u0["user_id"], code=c_ns["code"], current_ts=t0 + 30)
        self.assertEqual(ctx_ns.exception.extra.get("code"), "pro_code_non_stackable")
        ns_norm = ac.normalize_redeem_code(c_ns["code"])
        ns_hash = ac.hash_redeem_code(ns_norm)
        with self.store._lock:
            row_ns = self.store._conn.execute(
                "SELECT redeemed_at, use_count FROM pro_redeem_codes WHERE code_hash = ?", (ns_hash,)
            ).fetchone()
            uses_ns = self.store._conn.execute(
                "SELECT COUNT(*) AS c FROM pro_redeem_code_uses WHERE code_hash = ?", (ns_hash,)
            ).fetchone()
        self.assertIsNone(row_ns["redeemed_at"])
        self.assertEqual(int(row_ns["use_count"]), 0)
        self.assertEqual(int(uses_ns["c"]), 0)

        # Same unused non-stackable code succeeds for free user u1
        _, info_ns_free = self.store.redeem_pro_code(user_id=u1["user_id"], code=c_ns["code"], current_ts=t0 + 40)
        self.assertFalse(info_ns_free["stackable"])
        self.assertFalse(info_ns_free["stacked"])
        self.assertEqual(info_ns_free["pro_expires_at"], (t0 + 40) + 10 * 86400)

        # Non-stackable code succeeds after expiry
        c_ns2 = self.store.create_redeem_codes(
            count=1, duration_days=12, stackable=False, current_ts=t0
        )[0]
        after_u0_exp = info3["pro_expires_at"] + 60
        _, info_ns_exp = self.store.redeem_pro_code(user_id=u0["user_id"], code=c_ns2["code"], current_ts=after_u0_exp)
        self.assertFalse(info_ns_exp["stackable"])
        self.assertFalse(info_ns_exp["stacked"])
        self.assertEqual(info_ns_exp["pro_expires_at"], after_u0_exp + 12 * 86400)

        # 3. Reusable non-stackable code does NOT increment use_count when rejected for active Pro
        c_ns_re = self.store.create_redeem_codes(
            count=1, duration_days=5, reusable=True, max_uses=2, stackable=False, current_ts=t0
        )[0]
        with self.assertRaises(ac.ConflictError) as ctx_ns_re:
            self.store.redeem_pro_code(user_id=u0["user_id"], code=c_ns_re["code"], current_ts=after_u0_exp + 10)
        self.assertEqual(ctx_ns_re.exception.extra.get("code"), "pro_code_non_stackable")
        listed_ns = [r for r in self.store.list_redeem_codes(status="unused") if r["code_hash_prefix"] == c_ns_re["code_hash_prefix"]]
        self.assertEqual(len(listed_ns), 1)
        self.assertFalse(listed_ns[0]["stackable"])
        self.assertEqual(listed_ns[0]["use_count"], 0)

        # 4. set_user_pro stacks by default, resets when stack=False
        cur_exp = info_ns_exp["pro_expires_at"]
        row_st = self.store.set_user_pro(identifier=u0["user_id"], add_days=8, current_ts=after_u0_exp + 20)
        self.assertEqual(int(row_st["pro_expires_at"]), cur_exp + 8 * 86400)
        row_nost = self.store.set_user_pro(
            identifier=u0["user_id"], add_days=3, stack=False, current_ts=after_u0_exp + 30
        )
        self.assertEqual(int(row_nost["pro_expires_at"]), (after_u0_exp + 30) + 3 * 86400)

        # 5. Legacy pro_redeem_codes migration adds stackable column defaulting to 1
        with tempfile.TemporaryDirectory() as td:
            import sqlite3 as _sq
            legacy_db = Path(td) / "legacy.db"
            conn = _sq.connect(str(legacy_db))
            conn.execute(
                """
                CREATE TABLE pro_redeem_codes (
                    code_hash TEXT PRIMARY KEY,
                    code_hint TEXT NOT NULL,
                    duration_days INTEGER NOT NULL,
                    note TEXT NOT NULL DEFAULT '',
                    created_at INTEGER NOT NULL,
                    redeemed_by TEXT,
                    redeemed_at INTEGER,
                    revoked_at INTEGER
                )
                """
            )
            conn.execute(
                "INSERT INTO pro_redeem_codes (code_hash, code_hint, duration_days, note, created_at) VALUES (?, ?, ?, ?, ?)",
                ("a" * 64, "Premium-OLD1-****-OLD2", 30, "legacy", t0),
            )
            conn.commit()
            conn.close()
            migrated_store = ac.AccountStore(legacy_db, secret="mig-secret")
            try:
                rows = migrated_store.list_redeem_codes(status="unused")
                self.assertEqual(len(rows), 1)
                self.assertTrue(rows[0]["stackable"])
            finally:
                migrated_store.close()

        # 6. Email copy reflects stacking
        _, ty_html, ty_txt = ac.render_premium_thank_you_email(
            "StackU0", u0["user_id"], duration_days=7, expires_at=info2["pro_expires_at"], stacked=True
        )
        self.assertIn("已自动叠加", ty_html)
        self.assertIn("已自动叠加", ty_txt)
        _, inv_html, inv_txt = ac.render_invite_reward_email(
            "StackU0", u0["user_id"], voucher_code="Premium-AAAA-BBBB-CCCC"
        )
        self.assertIn("除特殊说明外，会员天数可自动叠加", inv_html)
        self.assertIn("除特殊说明外，会员天数可自动叠加", inv_txt)

    def test_gmail_dot_and_googlemail_canonical_uniqueness_and_blacklist(self) -> None:
        t0 = 1_760_100_000
        self.assertEqual(ac.canonicalize_email("first.last@gmail.com"), "firstlast@gmail.com")
        self.assertEqual(ac.canonicalize_email("F.i.r.s.t.L.a.s.t@googlemail.com"), "firstlast@gmail.com")
        self.assertEqual(
            ac.canonicalize_email(ac.canonicalize_email("a.b+tag@googlemail.com")),
            "ab@gmail.com",
        )
        # Malformed local parts and + aliases rejected
        for bad in (
            ".a@gmail.com",
            "a.@gmail.com",
            "a..b@gmail.com",
            "a+1@gmail.com",
            "a.b+tag@googlemail.com",
        ):
            with self.assertRaises(ac.AuthError, msg=bad):
                ac.validate_email(bad)

        otp = self.store.create_email_code(email="first.last@gmail.com", purpose="bind_signup", current_ts=t0)
        u = self.store.register_user(
            username="GmailOwner",
            password="password1",
            email="first.last@gmail.com",
            email_code=otp,
            current_ts=t0,
        )
        self.assertEqual(u["email_lower"], "first.last@gmail.com")
        self.assertEqual(u["email_canonical"], "firstlast@gmail.com")

        unbound = self.store.register_user(username="GmailThief", password="password1", current_ts=t0)
        for variant in (
            "firstlast@gmail.com",
            "f.i.r.s.t.l.a.s.t@gmail.com",
            "firstlast@googlemail.com",
            "first.last@googlemail.com",
        ):
            self.assertIsNotNone(self.store.find_user_by_email(variant), variant)
            self.assertEqual(str(self.store.verify_login(variant, "password1")["user_id"]), str(u["user_id"]))
            with self.assertRaises(ac.ConflictError, msg=variant):
                self.store.create_email_code(email=variant, purpose="bind_signup", current_ts=t0 + 1)
            with self.assertRaises(ac.ConflictError, msg=variant):
                self.store.check_email_bind_allowed(unbound["user_id"], variant, current_ts=t0 + 1)
            with self.assertRaises(ac.ConflictError, msg=variant):
                self.store.bind_email(user_id=unbound["user_id"], email=variant, code="123456", current_ts=t0 + 1)
            # Same user trying to bind own alias also rejected
            with self.assertRaises(ac.ConflictError, msg=variant):
                self.store.check_email_bind_allowed(u["user_id"], variant, current_ts=t0 + 1)

        # Password reset & email code login work through googlemail/dot variant
        rst_otp = self.store.create_email_code(
            email="firstlast@googlemail.com", purpose="reset_password", current_ts=t0 + 10
        )
        self.store.reset_password_with_email(
            email="firstlast@googlemail.com",
            code=rst_otp,
            new_password="newpassword2",
            current_ts=t0 + 15,
        )
        login_otp = self.store.create_email_code(
            email="f.i.r.s.tlast@gmail.com", purpose="email_login", current_ts=t0 + 20
        )
        logged = self.store.verify_email_code_login(
            email="f.i.r.s.tlast@gmail.com", code=login_otp, current_ts=t0 + 25
        )
        self.assertEqual(str(logged["user_id"]), str(u["user_id"]))

        # Delete account blacklists all Gmail dot/googlemail variants
        del_otp = self.store.create_email_code(
            email="firstlast@googlemail.com",
            purpose="delete_account",
            user_id=u["user_id"],
            current_ts=t0 + 30,
        )
        self.store.delete_account(
            user_id=u["user_id"], password="newpassword2", email_code=del_otp, current_ts=t0 + 30
        )
        for variant in ("first.last@gmail.com", "firstlast@gmail.com", "firstlast@googlemail.com"):
            self.assertTrue(self.store.is_email_blacklisted(variant), variant)
            with self.assertRaises(ac.AuthError) as ctx_bl:
                self.store.create_email_code(email=variant, purpose="bind_signup", current_ts=t0 + 35)
            self.assertEqual(ctx_bl.exception.extra.get("code"), "email_blacklisted")

    def test_plus_percent_and_yahoo_dash_aliases(self) -> None:
        for bad in (
            "u+1@gmail.com",
            "u+tag@outlook.com",
            "u+1@163.com",
            "123456+1@qq.com",
            "u+1@example.com",
            "u%foo@example.com",
            "base-kw@yahoo.com",
            "base-kw@yahoo.co.jp",
        ):
            with self.assertRaises(ac.AuthError, msg=bad) as ctx:
                ac.validate_email(bad)
            self.assertEqual(ctx.exception.extra.get("code"), "unsupported_email_alias", bad)

        self.assertEqual(ac.canonicalize_email("u+tag@example.com"), "u@example.com")
        self.assertEqual(ac.canonicalize_email("base-kw@yahoo.com"), "base@yahoo.com")
        self.assertEqual(ac.canonicalize_email("a.b-c_d@protonmail.com"), "abcd@proton.me")
        self.assertEqual(ac.canonicalize_email("a-b@yandex.ru"), "a.b@yandex.com")
        self.assertEqual(ac.canonicalize_email("alice@me.com"), "alice@icloud.com")
        self.assertEqual(ac.canonicalize_email("alice@mac.com"), "alice@icloud.com")

    def test_outlook_canonical_uniqueness_and_otp_ownership(self) -> None:
        t0 = 1_760_200_000
        variants = (
            "alice@outlook.com",
            "alice@hotmail.com",
            "alice@live.com",
            "alice@msn.com",
            "alice@outlook.cn",
            "alice@hotmail.co.uk",
            "alice@live.cn",
        )
        for v in variants:
            self.assertEqual(ac.canonicalize_email(v), "alice@outlook.com", v)
            self.assertEqual(ac.validate_email(v), v, v)

        for bad in ("outlook_1a2b3c4d5e6f7890@outlook.com", "alice+1@outlook.com"):
            with self.assertRaises(ac.AuthError, msg=bad) as ctx:
                ac.validate_email(bad)
            self.assertEqual(ctx.exception.extra.get("code"), "unsupported_email_alias", bad)

        # Register with alice@hotmail.com; cross-domain OTP cannot be used to register alice@outlook.com
        hotmail_otp = self.store.create_email_code(email="alice@hotmail.com", purpose="bind_signup", current_ts=t0)
        with self.assertRaises(ac.AuthError):
            self.store.register_user(
                username="CrossOtpTry",
                password="password1",
                email="alice@outlook.com",
                email_code=hotmail_otp,
                current_ts=t0 + 1,
            )

        u = self.store.register_user(
            username="OutlookOwner",
            password="password1",
            email="alice@hotmail.com",
            email_code=hotmail_otp,
            current_ts=t0 + 2,
        )
        self.assertEqual(u["email_lower"], "alice@hotmail.com")
        self.assertEqual(u["email_canonical"], "alice@outlook.com")

        for v in variants:
            with self.assertRaises(ac.ConflictError, msg=v):
                self.store.create_email_code(email=v, purpose="bind_signup", current_ts=t0 + 5)

        # Requesting reset_password with alias outlook.com binds the OTP record to the real bound email hotmail.com
        rst_code = self.store.create_email_code(email="alice@outlook.com", purpose="reset_password", current_ts=t0 + 10)
        with self.store._lock:
            row = self.store._conn.execute(
                "SELECT email_lower, email_canonical FROM email_codes WHERE purpose = 'reset_password' ORDER BY id DESC LIMIT 1"
            ).fetchone()
        self.assertEqual(row["email_lower"], "alice@hotmail.com")
        self.assertEqual(row["email_canonical"], "alice@outlook.com")
        self.store.reset_password_with_email(
            email="alice@outlook.com", code=rst_code, new_password="newpassword2", current_ts=t0 + 15
        )

        # Delete account blacklists all Outlook/Hotmail/Live/MSN variants
        del_code = self.store.create_email_code(
            email="alice@live.cn", purpose="delete_account", user_id=u["user_id"], current_ts=t0 + 20
        )
        self.store.delete_account(user_id=u["user_id"], password="newpassword2", email_code=del_code, current_ts=t0 + 20)
        for v in variants:
            self.assertTrue(self.store.is_email_blacklisted(v), v)

    def test_qq_alias_blocking_and_legacy_account_compatibility(self) -> None:
        t0 = 1_760_300_000
        self.assertEqual(ac.validate_email("123456789@qq.com"), "123456789@qq.com")
        self.assertEqual(ac.canonicalize_email("123456789@foxmail.com"), "123456789@qq.com")
        self.assertEqual(ac.canonicalize_email("123456789@vip.qq.com"), "123456789@qq.com")

        for bad in (
            "alice@qq.com",
            "13812345678@qq.com",
            "123456789@foxmail.com",
            "alice@foxmail.com",
            "123456789@vip.qq.com",
            "012345@qq.com",
            "1234@qq.com",
        ):
            with self.assertRaises(ac.AuthError, msg=bad) as ctx:
                ac.validate_email(bad)
            self.assertEqual(ctx.exception.extra.get("code"), "unsupported_email_alias", bad)

        # Legacy account already bound to legacy@foxmail.com can still login, reset password, unbind, and delete
        pw_h = ac.hash_password("password1")
        with self.store._lock:
            self.store._conn.execute(
                """
                INSERT INTO users (
                    user_id, username, username_lower, password_hash,
                    email, email_lower, email_canonical, email_bound_at, email_bound_at_signup,
                    created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?)
                """,
                ("88001122", "LegacyFox", "legacyfox", pw_h, "legacy@foxmail.com", "legacy@foxmail.com", "legacy@qq.com", t0, t0, t0),
            )
            self.store._conn.commit()
        self.assertEqual(str(self.store.verify_login("legacy@foxmail.com", "password1")["user_id"]), "88001122")
        rst_code = self.store.create_email_code(email="legacy@foxmail.com", purpose="reset_password", current_ts=t0 + 5)
        self.store.reset_password_with_email(
            email="legacy@foxmail.com", code=rst_code, new_password="password2", current_ts=t0 + 6
        )
        # New registration cannot reuse legacy@foxmail.com or legacy@qq.com
        for blocked in ("legacy@foxmail.com", "legacy@qq.com"):
            with self.assertRaises(ac.AuthError, msg=blocked):
                self.store.create_email_code(email=blocked, purpose="bind_signup", current_ts=t0 + 10)
        unb_code = self.store.create_email_code(
            email="legacy@foxmail.com", purpose="unbind_email", user_id="88001122", current_ts=t0 + 12
        )
        self.store.unbind_email(user_id="88001122", code=unb_code, current_ts=t0 + 13)
        self.assertIsNone(self.store.get_user_row("88001122")["email_canonical"])

    def test_netease_163_alias_canonical_uniqueness(self) -> None:
        t0 = 1_760_400_000
        for v in ("alice@163.com", "alice@126.com", "alice@yeah.net", "alice@188.com", "alice@netease.com"):
            self.assertEqual(ac.canonicalize_email(v), "alice@163.com", v)
        for v in (
            "m13812345678@163.com",
            "13812345678@163.com",
            "m13812345678@126.com",
            "m13812345678@yeah.net",
        ):
            self.assertEqual(ac.canonicalize_email(v), "13812345678@163.com", v)
        for bad in ("alice@vip.163.com", "alice@vip.126.com"):
            self.assertEqual(ac.canonicalize_email(bad), "alice@163.com", bad)
            with self.assertRaises(ac.AuthError, msg=bad) as ctx:
                ac.validate_email(bad)
            self.assertEqual(ctx.exception.extra.get("code"), "unsupported_email_alias", bad)

        otp1 = self.store.create_email_code(email="alice@163.com", purpose="bind_signup", current_ts=t0)
        self.store.register_user(
            username="NeteaseA", password="password1", email="alice@163.com", email_code=otp1, current_ts=t0
        )
        for dup in ("alice@126.com", "alice@yeah.net", "alice@188.com", "alice@netease.com"):
            with self.assertRaises(ac.ConflictError, msg=dup):
                self.store.create_email_code(email=dup, purpose="bind_signup", current_ts=t0 + 2)

        otp2 = self.store.create_email_code(email="m13812345678@163.com", purpose="bind_signup", current_ts=t0 + 5)
        self.store.register_user(
            username="NeteaseMob", password="password1", email="m13812345678@163.com", email_code=otp2, current_ts=t0 + 5
        )
        for dup in ("13812345678@163.com", "m13812345678@126.com", "m13812345678@yeah.net"):
            with self.assertRaises(ac.ConflictError, msg=dup):
                self.store.create_email_code(email=dup, purpose="bind_signup", current_ts=t0 + 8)

    def test_disposable_relay_and_dynamic_env_domains(self) -> None:
        from unittest import mock

        for bad in (
            "u@1secmail.com",
            "u@mail.tm",
            "u@mail.gw",
            "u@dropmail.me",
            "u@tmailor.com",
            "u@linshiyouxiang.net",
            "u@moakt.com",
            "u@mailto.plus",
            "u@24mail.chacuo.net",
            "u@sub.mailinator.com",
            "u@privaterelay.appleid.com",
            "u@passmail.net",
            "u@slmail.me",
            "u@aleeas.com",
            "u@addy.io",
            "u@duck.com",
            "u@mozmail.com",
            "x@tempmail.xyz",
            "x@10minutemail.io",
            "x@linshiyou.cn",
        ):
            with self.assertRaises(ac.AuthError, msg=bad) as ctx:
                ac.validate_email(bad)
            self.assertEqual(ctx.exception.extra.get("code"), "disposable_email", bad)

        with mock.patch.dict(os.environ, {"EXTRA_DISPOSABLE_EMAIL_DOMAINS": "customthrow.example, badrelay.org"}):
            self.assertTrue(ac.is_disposable_email_domain("customthrow.example"))
            self.assertTrue(ac.is_disposable_email_domain("sub.badrelay.org"))
            with self.assertRaises(ac.AuthError) as ctx_env:
                ac.validate_email("bot@customthrow.example")
            self.assertEqual(ctx_env.exception.extra.get("code"), "disposable_email")

    def test_legacy_db_email_canonical_migration_and_duplicate_tolerance(self) -> None:
        import sqlite3 as _sq

        t0 = 1_760_500_000
        # 1. Clean legacy DB without email_canonical -> backfills and creates unique index
        with tempfile.TemporaryDirectory() as td:
            db_clean = Path(td) / "clean_legacy.db"
            conn = _sq.connect(str(db_clean))
            conn.executescript(
                """
                CREATE TABLE users (
                    user_id TEXT PRIMARY KEY,
                    username TEXT NOT NULL UNIQUE,
                    username_lower TEXT NOT NULL,
                    password_hash TEXT NOT NULL,
                    email TEXT,
                    email_lower TEXT UNIQUE,
                    email_bound_at INTEGER,
                    password_changed_at INTEGER,
                    avatar_file TEXT,
                    avatar_version INTEGER NOT NULL DEFAULT 0,
                    pro_permanent INTEGER NOT NULL DEFAULT 0,
                    pro_expires_at INTEGER,
                    created_at INTEGER NOT NULL,
                    updated_at INTEGER NOT NULL
                );
                CREATE TABLE email_codes (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    purpose TEXT NOT NULL,
                    user_id TEXT,
                    email TEXT NOT NULL,
                    email_lower TEXT NOT NULL,
                    code_hash TEXT NOT NULL,
                    attempts INTEGER NOT NULL DEFAULT 0,
                    created_at INTEGER NOT NULL,
                    expires_at INTEGER NOT NULL,
                    consumed_at INTEGER
                );
                CREATE TABLE email_blacklist (
                    email_lower TEXT PRIMARY KEY,
                    reason TEXT NOT NULL DEFAULT 'account_deleted',
                    source_user_id TEXT,
                    created_at INTEGER NOT NULL
                );
                """
            )
            conn.execute(
                "INSERT INTO users (user_id, username, username_lower, password_hash, email, email_lower, created_at, updated_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                ("10000001", "LegA", "lega", "scrypt$x", "a.b@gmail.com", "a.b@gmail.com", t0, t0),
            )
            conn.execute(
                "INSERT INTO users (user_id, username, username_lower, password_hash, email, email_lower, created_at, updated_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                ("10000002", "LegB", "legb", "scrypt$x", "bob@hotmail.com", "bob@hotmail.com", t0, t0),
            )
            conn.execute(
                "INSERT INTO email_blacklist (email_lower, reason, source_user_id, created_at) VALUES (?, ?, ?, ?)",
                ("old.ban@googlemail.com", "account_deleted", "10000099", t0),
            )
            conn.commit()
            conn.close()

            st = ac.AccountStore(db_clean, secret="leg-clean")
            try:
                self.assertEqual(st.get_user_row("10000001")["email_canonical"], "ab@gmail.com")
                self.assertEqual(st.get_user_row("10000002")["email_canonical"], "bob@outlook.com")
                self.assertTrue(st.is_email_blacklisted("oldban@gmail.com"))
                idxs = {
                    str(r["name"]): int(r["unique"])
                    for r in st._conn.execute("PRAGMA index_list(users)").fetchall()
                }
                self.assertEqual(idxs.get("idx_users_email_canonical_unique"), 1)
            finally:
                st.close()

        # 2. Legacy DB with existing duplicate canonical emails -> no crash, non-unique index, blocks 3rd variant
        with tempfile.TemporaryDirectory() as td:
            db_dup = Path(td) / "dup_legacy.db"
            conn = _sq.connect(str(db_dup))
            conn.executescript(
                """
                CREATE TABLE users (
                    user_id TEXT PRIMARY KEY,
                    username TEXT NOT NULL UNIQUE,
                    username_lower TEXT NOT NULL,
                    password_hash TEXT NOT NULL,
                    email TEXT,
                    email_lower TEXT UNIQUE,
                    email_bound_at INTEGER,
                    password_changed_at INTEGER,
                    avatar_file TEXT,
                    avatar_version INTEGER NOT NULL DEFAULT 0,
                    pro_permanent INTEGER NOT NULL DEFAULT 0,
                    pro_expires_at INTEGER,
                    created_at INTEGER NOT NULL,
                    updated_at INTEGER NOT NULL
                );
                """
            )
            conn.execute(
                "INSERT INTO users (user_id, username, username_lower, password_hash, email, email_lower, created_at, updated_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                ("20000001", "DupA", "dupa", "scrypt$x", "a.b@gmail.com", "a.b@gmail.com", t0, t0),
            )
            conn.execute(
                "INSERT INTO users (user_id, username, username_lower, password_hash, email, email_lower, created_at, updated_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                ("20000002", "DupB", "dupb", "scrypt$x", "ab@gmail.com", "ab@gmail.com", t0, t0),
            )
            conn.commit()
            conn.close()

            st = ac.AccountStore(db_dup, secret="leg-dup")
            try:
                self.assertEqual(st.get_user_row("20000001")["email_canonical"], "ab@gmail.com")
                self.assertEqual(st.get_user_row("20000002")["email_canonical"], "ab@gmail.com")
                idxs = {
                    str(r["name"]): int(r["unique"])
                    for r in st._conn.execute("PRAGMA index_list(users)").fetchall()
                }
                self.assertEqual(idxs.get("idx_users_email_canonical"), 0)
                with self.assertRaises(ac.ConflictError):
                    st.create_email_code(email="a.b@googlemail.com", purpose="bind_signup", current_ts=t0 + 5)
            finally:
                st.close()

    def test_send_email_code_rate_limit_and_delivery_canonical_wiring(self) -> None:
        from server import auth as auth_mod

        auth_src = (SERVER_DIR / "auth.py").read_text(encoding="utf-8")
        self.assertIn("limit_key = rate_key or core.canonicalize_email(email)", auth_src)
        self.assertIn("LIMIT_OTP_EMAIL_60S.hit(limit_key)", auth_src)
        self.assertIn("LIMIT_OTP_EMAIL_1H.hit(limit_key)", auth_src)
        self.assertIn("core.validate_email_syntax(payload.get(\"email\"))", auth_src)
        self.assertIn("core.canonicalize_email(identifier)", auth_src)

        auth_mod.LIMIT_OTP_EMAIL_60S.clear()
        try:
            k1 = ac.canonicalize_email("a.b@gmail.com")
            k2 = ac.canonicalize_email("ab@gmail.com")
            k3 = ac.canonicalize_email("a.b@googlemail.com")
            self.assertEqual(k1, k2)
            self.assertEqual(k2, k3)
            self.assertTrue(auth_mod.LIMIT_OTP_EMAIL_60S.hit(k1, now=2000.0))
            self.assertFalse(auth_mod.LIMIT_OTP_EMAIL_60S.hit(k2, now=2005.0))
            self.assertFalse(auth_mod.LIMIT_OTP_EMAIL_60S.hit(k3, now=2010.0))
        finally:
            auth_mod.LIMIT_OTP_EMAIL_60S.clear()

    def test_unban_email_template_was_banned_and_admin_endpoints(self) -> None:
        import asyncio
        import importlib
        import json
        import types
        from unittest.mock import patch

        t0 = 1_760_000_000
        em = "unban_api@example.com"
        otp = self.store.create_email_code(email=em, purpose="bind_signup", current_ts=t0)
        u = self.store.register_user(
            username="UnbanApiUser", password="password1", email=em, email_code=otp, current_ts=t0
        )
        uid = u["user_id"]
        no_mail_u = self.store.register_user(username="UnbanNoMail", password="password1", current_ts=t0)

        # Render template checks
        subj, html_u, txt_u = ac.render_account_unbanned_email("UnbanApiUser", uid, unbanned_at=t0)
        self.assertIn("申诉已通过", subj)
        self.assertIn(uid, subj)
        self.assertIn("UnbanApiUser", html_u)
        self.assertIn(uid, html_u)
        self.assertIn("北京时间", html_u)
        self.assertIn("https://app.opencelst.cv/login", html_u)
        self.assertIn("prefers-color-scheme: dark", html_u)
        self.assertIn("https://app.opencelst.cv/login", txt_u)
        self.assertIn(uid, txt_u)

        # was_banned flag checks
        self.store.ban_user(user_id=uid, reason="test", actor="admin", current_ts=t0 + 1)
        res1 = self.store.unban_user(user_id=uid, actor="admin", current_ts=t0 + 2)
        self.assertTrue(res1["was_banned"])
        res2 = self.store.unban_user(user_id=uid, actor="admin", current_ts=t0 + 3)
        self.assertFalse(res2["was_banned"])

        # Stub FastAPI/httpx if missing so test works in pure-stdlib CI
        stubs: dict[str, types.ModuleType] = {}

        class _StubJSONResponse:
            def __init__(self, content, status_code=200, headers=None):
                self.body = json.dumps(content, ensure_ascii=False).encode("utf-8")
                self.status_code = status_code
                self.content = content
                self.headers = headers or {}

        class _StubRouter:
            def __init__(self, *args, **kwargs):
                pass

            def get(self, *args, **kwargs):
                return lambda fn: fn

            def post(self, *args, **kwargs):
                return lambda fn: fn

            def delete(self, *args, **kwargs):
                return lambda fn: fn

            def put(self, *args, **kwargs):
                return lambda fn: fn

        class _StubRequest:
            def __init__(self, body: dict, headers: dict[str, str] | None = None):
                self._body = body
                self.headers = {k.lower(): v for k, v in (headers or {}).items()}
                self.cookies = {}
                self.client = types.SimpleNamespace(host="127.0.0.1")
                self.url = types.SimpleNamespace(scheme="https", hostname="api.opencelst.cv", port=443)

            async def json(self):
                return self._body

        if "httpx" not in sys.modules:
            httpx_mod = types.ModuleType("httpx")
            httpx_mod.AsyncClient = object
            stubs["httpx"] = httpx_mod
        if "fastapi" not in sys.modules:
            fa_mod = types.ModuleType("fastapi")
            fa_mod.APIRouter = _StubRouter
            fa_mod.Depends = lambda dep=None: dep
            fa_mod.HTTPException = Exception
            fa_mod.Query = lambda default=None, **_kw: default
            fa_mod.Request = _StubRequest
            stubs["fastapi"] = fa_mod
            fa_resp = types.ModuleType("fastapi.responses")
            fa_resp.JSONResponse = _StubJSONResponse
            fa_resp.FileResponse = _StubJSONResponse
            stubs["fastapi.responses"] = fa_resp

        prev_auth = sys.modules.pop("server.auth", None)
        try:
            with patch.dict(sys.modules, stubs):
                auth_mod = importlib.import_module("server.auth")
                sent_mails: list[tuple[str, str, str, str]] = []

                async def _fake_send(to_email, subject, html_body, text_body):
                    sent_mails.append((to_email, subject, html_body, text_body))
                    return True

                async def _run_cases():
                    with patch.object(auth_mod, "get_store", return_value=self.store), \
                         patch.object(auth_mod, "send_email", new=_fake_send):
                        # Direct scheduler calls must work via _bg_mail_tasks (no NameError)
                        auth_mod._schedule_account_banned_email(em, "UnbanApiUser", uid, reason="r1", banned_at=t0)
                        auth_mod._schedule_account_unbanned_email(em, "UnbanApiUser", uid, unbanned_at=t0 + 5)
                        if auth_mod._bg_mail_tasks:
                            await asyncio.gather(*list(auth_mod._bg_mail_tasks))
                        self.assertEqual(len(sent_mails), 2)
                        self.assertIn("已被封禁", sent_mails[0][1])
                        self.assertIn("申诉已通过", sent_mails[1][1])
                        sent_mails.clear()

                        # 503 when admin token unconfigured
                        with patch.dict(os.environ, {}, clear=True):
                            r503 = await auth_mod.admin_unban_account(_StubRequest({"user": uid}))
                            self.assertEqual(r503.status_code, 503)

                        with patch.dict(os.environ, {"ACCOUNT_ADMIN_TOKEN": "adm-secret"}, clear=True):
                            # 401 on missing/wrong token
                            r401 = await auth_mod.admin_unban_account(_StubRequest({"user": uid}))
                            self.assertEqual(r401.status_code, 401)
                            r401b = await auth_mod.admin_ban_account(
                                _StubRequest({"user": uid, "reason": "x"}, {"x-admin-token": "wrong"})
                            )
                            self.assertEqual(r401b.status_code, 401)

                            # 200 ban schedules ban email
                            r_ban = await auth_mod.admin_ban_account(
                                _StubRequest({"user": uid, "reason": "api ban"}, {"x-admin-token": "adm-secret"})
                            )
                            self.assertEqual(r_ban.status_code, 200)
                            ban_body = json.loads(r_ban.body.decode("utf-8"))
                            self.assertTrue(ban_body["ok"])
                            self.assertTrue(ban_body["email_scheduled"])
                            if auth_mod._bg_mail_tasks:
                                await asyncio.gather(*list(auth_mod._bg_mail_tasks))
                            self.assertEqual(len(sent_mails), 1)
                            self.assertIn("已被封禁", sent_mails[0][1])
                            sent_mails.clear()

                            # 200 unban schedules unban email (Bearer header)
                            r_unban = await auth_mod.admin_unban_account(
                                _StubRequest({"user": uid}, {"authorization": "Bearer adm-secret"})
                            )
                            self.assertEqual(r_unban.status_code, 200)
                            unban_body = json.loads(r_unban.body.decode("utf-8"))
                            self.assertTrue(unban_body["ok"])
                            self.assertTrue(unban_body["was_banned"])
                            self.assertTrue(unban_body["email_scheduled"])
                            if auth_mod._bg_mail_tasks:
                                await asyncio.gather(*list(auth_mod._bg_mail_tasks))
                            self.assertEqual(len(sent_mails), 1)
                            self.assertEqual(sent_mails[0][0], em)
                            self.assertIn("申诉已通过", sent_mails[0][1])
                            self.assertIn(uid, sent_mails[0][1])
                            sent_mails.clear()

                            # Re-unbanning active user does NOT schedule email
                            r_unban2 = await auth_mod.admin_unban_account(
                                _StubRequest({"user": uid}, {"x-admin-token": "adm-secret"})
                            )
                            self.assertEqual(r_unban2.status_code, 200)
                            unban_body2 = json.loads(r_unban2.body.decode("utf-8"))
                            self.assertFalse(unban_body2["was_banned"])
                            self.assertFalse(unban_body2["email_scheduled"])
                            self.assertEqual(sent_mails, [])

                            # User without email skips email cleanly
                            await auth_mod.admin_ban_account(
                                _StubRequest(
                                    {"user": no_mail_u["user_id"], "reason": "r"},
                                    {"x-admin-token": "adm-secret"},
                                )
                            )
                            r_nm = await auth_mod.admin_unban_account(
                                _StubRequest({"user": no_mail_u["user_id"]}, {"x-admin-token": "adm-secret"})
                            )
                            self.assertEqual(r_nm.status_code, 200)
                            self.assertFalse(json.loads(r_nm.body.decode("utf-8"))["email_scheduled"])
                            self.assertEqual(sent_mails, [])

                asyncio.run(_run_cases())
        finally:
            if prev_auth is not None:
                sys.modules["server.auth"] = prev_auth
            else:
                sys.modules.pop("server.auth", None)

    def test_send_email_code_rejects_registered_email_without_sending_or_cooldown(self) -> None:
        import asyncio
        import importlib
        import json
        import types
        from unittest.mock import patch

        t0 = 1_760_000_000
        gmail = "first.last@gmail.com"
        otp_g = self.store.create_email_code(email=gmail, purpose="bind_signup", current_ts=t0)
        self.store.register_user(
            username="RegGmailOwner", password="password1", email=gmail, email_code=otp_g, current_ts=t0
        )

        banned_em = "banned.owner@example.com"
        otp_b = self.store.create_email_code(email=banned_em, purpose="bind_signup", current_ts=t0 + 1)
        bu = self.store.register_user(
            username="BannedEmailOwner", password="password1", email=banned_em, email_code=otp_b, current_ts=t0 + 1
        )
        self.store.ban_user(user_id=bu["user_id"], reason="test", current_ts=t0 + 2)

        caller = self.store.register_user(username="BindCaller", password="password1", current_ts=t0 + 3)

        stubs: dict[str, types.ModuleType] = {}

        class _StubJSONResponse:
            def __init__(self, content, status_code=200, headers=None):
                self.body = json.dumps(content, ensure_ascii=False).encode("utf-8")
                self.status_code = status_code
                self.headers = headers or {}

        class _StubRouter:
            def __init__(self, *args, **kwargs):
                pass

            def get(self, *args, **kwargs):
                return lambda fn: fn

            def post(self, *args, **kwargs):
                return lambda fn: fn

            def delete(self, *args, **kwargs):
                return lambda fn: fn

            def put(self, *args, **kwargs):
                return lambda fn: fn

        class _StubRequest:
            def __init__(self, body: dict, headers: dict[str, str] | None = None):
                self._body = body
                self.headers = {k.lower(): v for k, v in (headers or {}).items()}
                self.cookies = {}
                self.client = types.SimpleNamespace(host="198.51.100.77")
                self.url = types.SimpleNamespace(scheme="https", hostname="api.opencelst.cv", port=443)

            async def json(self):
                return self._body

        if "httpx" not in sys.modules:
            httpx_mod = types.ModuleType("httpx")
            httpx_mod.AsyncClient = object
            stubs["httpx"] = httpx_mod
        if "fastapi" not in sys.modules:
            fa_mod = types.ModuleType("fastapi")
            fa_mod.APIRouter = _StubRouter
            fa_mod.Depends = lambda dep=None: dep
            fa_mod.HTTPException = Exception
            fa_mod.Query = lambda default=None, **_kw: default
            fa_mod.Request = _StubRequest
            stubs["fastapi"] = fa_mod
            fa_resp = types.ModuleType("fastapi.responses")
            fa_resp.JSONResponse = _StubJSONResponse
            fa_resp.FileResponse = _StubJSONResponse
            stubs["fastapi.responses"] = fa_resp

        prev_auth = sys.modules.pop("server.auth", None)
        try:
            with patch.dict(sys.modules, stubs):
                auth_mod = importlib.import_module("server.auth")
                sent_mails: list[str] = []

                async def _fake_send(to_email, subject, html_body, text_body):
                    sent_mails.append(to_email)
                    return True

                auth_mod.LIMIT_OTP_EMAIL_60S.clear()
                auth_mod.LIMIT_OTP_EMAIL_1H.clear()
                auth_mod.LIMIT_OTP_IP_1H.clear()

                async def _run():
                    with patch.object(auth_mod, "get_store", return_value=self.store), \
                         patch.object(auth_mod, "mail_configured", return_value=True), \
                         patch.object(auth_mod, "send_email", new=_fake_send):
                        for cand in (gmail, gmail.upper(), "firstlast@gmail.com", banned_em, banned_em.upper()):
                            before_rows = self.store._conn.execute("SELECT COUNT(*) FROM email_codes").fetchone()[0]
                            for _ in range(2):
                                resp = await auth_mod.send_email_code(
                                    _StubRequest({"email": cand, "purpose": "bind_signup"})
                                )
                                self.assertEqual(resp.status_code, 409, msg=f"candidate={cand}")
                                body = json.loads(resp.body.decode("utf-8"))
                                self.assertEqual(body.get("code"), "email_taken")
                                self.assertNotIn("retry_after", body)
                                self.assertNotIn("resend_cooldown", body)
                            after_rows = self.store._conn.execute("SELECT COUNT(*) FROM email_codes").fetchone()[0]
                            self.assertEqual(after_rows, before_rows)

                        # bind_account / change_email for another user's registered email
                        caller_dict = self.store.public_user_dict(self.store.get_user_row(caller["user_id"]))
                        with patch.object(auth_mod, "get_optional_user", return_value=caller_dict):
                            for purpose in ("bind_account", "change_email"):
                                resp = await auth_mod.send_email_code(
                                    _StubRequest({"email": "firstlast@gmail.com", "purpose": purpose})
                                )
                                self.assertEqual(resp.status_code, 409, msg=f"purpose={purpose}")
                                body = json.loads(resp.body.decode("utf-8"))
                                self.assertEqual(body.get("code"), "email_taken")
                                self.assertNotIn("retry_after", body)
                                self.assertNotIn("resend_cooldown", body)

                        # Verify zero emails sent and zero rate-limit slots consumed
                        self.assertEqual(sent_mails, [])
                        self.assertEqual(auth_mod.LIMIT_OTP_EMAIL_60S.retry_after(ac.canonicalize_email(gmail)), 0)
                        self.assertEqual(auth_mod.LIMIT_OTP_EMAIL_60S.retry_after(ac.canonicalize_email(banned_em)), 0)

                asyncio.run(_run())
        finally:
            if prev_auth is not None:
                sys.modules["server.auth"] = prev_auth
            else:
                sys.modules.pop("server.auth", None)

    def test_multi_account_voucher_ten_uses_adjust_and_admin_api(self) -> None:
        import asyncio
        import importlib
        import json
        import types
        from unittest.mock import patch

        t0 = 1_760_000_000
        # Passing max_uses=10 without reusable=True auto-enables multi-account mode
        voucher = self.store.create_redeem_codes(
            count=1, duration_days=30, max_uses=10, note="十人券", current_ts=t0
        )[0]
        self.assertTrue(voucher["reusable"])
        self.assertEqual(voucher["max_uses"], 10)
        self.assertEqual(voucher["remaining_uses"], 10)

        # Invalid max_uses values rejected
        for bad_max in (-1, True):
            with self.assertRaises(ac.AuthError):
                self.store.create_redeem_codes(count=1, duration_days=7, max_uses=bad_max, current_ts=t0)  # type: ignore[arg-type]

        # Register 12 distinct email-bound accounts
        users = []
        for idx in range(12):
            em = f"tenv_{idx}@example.com"
            otp = self.store.create_email_code(email=em, purpose="bind_signup", current_ts=t0)
            users.append(
                self.store.register_user(
                    username=f"TenV{idx:02d}",
                    password="password1",
                    email=em,
                    email_code=otp,
                    current_ts=t0,
                )
            )

        # Accounts 1..10 redeem successfully; account 1 retrying mid-way is blocked
        self.store.redeem_pro_code(user_id=users[0]["user_id"], code=voucher["code"], current_ts=t0 + 1)
        with self.assertRaises(ac.ConflictError) as ctx_dup_mid:
            self.store.redeem_pro_code(user_id=users[0]["user_id"], code=voucher["code"], current_ts=t0 + 2)
        self.assertEqual(str(ctx_dup_mid.exception), "你已使用过该兑换码，每个账号仅可兑换一次")
        self.assertEqual(ctx_dup_mid.exception.extra.get("code"), "pro_code_already_used_by_user")

        for idx in range(1, 10):
            self.store.redeem_pro_code(user_id=users[idx]["user_id"], code=voucher["code"], current_ts=t0 + 10 + idx)

        detail_full = self.store.get_redeem_code_detail(voucher["code"])
        self.assertEqual(detail_full["status"], "redeemed")
        self.assertEqual(detail_full["use_count"], 10)
        self.assertEqual(detail_full["max_uses"], 10)
        self.assertEqual(detail_full["remaining_uses"], 0)
        self.assertEqual(len(detail_full["uses"]), 10)

        # Account 1 retrying AFTER exhausted still gets the per-account message
        with self.assertRaises(ac.ConflictError) as ctx_dup_after:
            self.store.redeem_pro_code(user_id=users[0]["user_id"], code=voucher["code"], current_ts=t0 + 50)
        self.assertEqual(str(ctx_dup_after.exception), "你已使用过该兑换码，每个账号仅可兑换一次")

        # Accounts 11 and 12 get "该兑换券已被使用"
        for idx in (10, 11):
            with self.assertRaises(ac.ConflictError) as ctx_exhausted:
                self.store.redeem_pro_code(user_id=users[idx]["user_id"], code=voucher["code"], current_ts=t0 + 60 + idx)
            self.assertEqual(str(ctx_exhausted.exception), "该兑换券已被使用")
            self.assertEqual(ctx_exhausted.exception.extra.get("code"), "pro_code_used")

        # Backend cannot shrink max_uses below actual used count
        with self.assertRaises(ac.ConflictError):
            self.store.update_redeem_code_max_uses(voucher["code"], max_uses=9, current_ts=t0 + 70)
        with self.assertRaises(ac.AuthError):
            self.store.update_redeem_code_max_uses(voucher["code"], max_uses=-2, current_ts=t0 + 70)
        with self.assertRaises(ac.AuthError):
            self.store.update_redeem_code_max_uses(voucher["code"], max_uses=False, current_ts=t0 + 70)  # type: ignore[arg-type]

        # Re-open from 10 -> 12 using hash prefix: account 1 still blocked, accounts 11 & 12 succeed
        reopened = self.store.update_redeem_code_max_uses(
            voucher["code_hash_prefix"], max_uses=12, current_ts=t0 + 80
        )
        self.assertEqual(reopened["status"], "unused")
        self.assertEqual(reopened["max_uses"], 12)
        self.assertEqual(reopened["use_count"], 10)
        self.assertEqual(reopened["remaining_uses"], 2)
        with self.assertRaises(ac.ConflictError):
            self.store.redeem_pro_code(user_id=users[0]["user_id"], code=voucher["code"], current_ts=t0 + 81)
        self.store.redeem_pro_code(user_id=users[10]["user_id"], code=voucher["code"], current_ts=t0 + 82)
        self.store.redeem_pro_code(user_id=users[11]["user_id"], code=voucher["code"], current_ts=t0 + 83)
        self.assertEqual(self.store.get_redeem_code_detail(voucher["code"])["status"], "redeemed")

        # Shrink an unlimited code to exact actual used count seals it immediately
        unlim = self.store.create_redeem_codes(count=1, duration_days=7, max_uses=0, current_ts=t0)[0]
        self.assertTrue(unlim["reusable"])
        self.assertEqual(unlim["max_uses"], 0)
        self.assertIsNone(unlim["remaining_uses"])
        self.store.redeem_pro_code(user_id=users[0]["user_id"], code=unlim["code"], current_ts=t0 + 90)
        sealed = self.store.update_redeem_code_max_uses(unlim["code"], max_uses=1, current_ts=t0 + 91)
        self.assertEqual(sealed["status"], "redeemed")
        self.assertEqual(sealed["remaining_uses"], 0)
        self.assertFalse(sealed["reusable"])
        with self.assertRaises(ac.ConflictError):
            self.store.redeem_pro_code(user_id=users[1]["user_id"], code=unlim["code"], current_ts=t0 + 92)

        # Upgrading a legacy single-use redeemed code (without pro_redeem_code_uses row) backfills and blocks reuse
        legacy_single = self.store.create_redeem_codes(count=1, duration_days=5, current_ts=t0)[0]
        self.store.redeem_pro_code(user_id=users[0]["user_id"], code=legacy_single["code"], current_ts=t0 + 95)
        with self.store._lock:
            self.store._conn.execute(
                "DELETE FROM pro_redeem_code_uses WHERE code_hash = ?",
                (ac.hash_redeem_code(ac.normalize_redeem_code(legacy_single["code"])),),
            )
            self.store._conn.commit()
        upgraded = self.store.update_redeem_code_max_uses(legacy_single["code"], max_uses=3, current_ts=t0 + 96)
        self.assertEqual(upgraded["status"], "unused")
        self.assertEqual(upgraded["use_count"], 1)
        self.assertEqual(upgraded["remaining_uses"], 2)
        with self.assertRaises(ac.ConflictError):
            self.store.redeem_pro_code(user_id=users[0]["user_id"], code=legacy_single["code"], current_ts=t0 + 97)
        self.store.redeem_pro_code(user_id=users[1]["user_id"], code=legacy_single["code"], current_ts=t0 + 98)

        # Revoked code cannot have max_uses changed
        rev_code = self.store.create_redeem_codes(count=1, duration_days=5, max_uses=5, current_ts=t0)[0]
        self.assertTrue(self.store.revoke_redeem_code(rev_code["code"], current_ts=t0 + 99))
        with self.assertRaises(ac.ConflictError):
            self.store.update_redeem_code_max_uses(rev_code["code"], max_uses=10, current_ts=t0 + 100)

        # Pure-stdlib stub test for /api/admin/pro/codes* endpoints
        stubs: dict[str, types.ModuleType] = {}

        class _StubJSONResponse:
            def __init__(self, content, status_code=200, headers=None):
                self.body = json.dumps(content, ensure_ascii=False).encode("utf-8")
                self.status_code = status_code
                self.content = content
                self.headers = headers or {}

        class _StubRouter:
            def __init__(self, *args, **kwargs):
                pass

            def get(self, *args, **kwargs):
                return lambda fn: fn

            def post(self, *args, **kwargs):
                return lambda fn: fn

            def delete(self, *args, **kwargs):
                return lambda fn: fn

            def put(self, *args, **kwargs):
                return lambda fn: fn

        class _StubRequest:
            def __init__(self, body=None, headers=None):
                self._body = body if body is not None else {}
                self.headers = {k.lower(): v for k, v in (headers or {}).items()}
                self.cookies = {}
                self.client = types.SimpleNamespace(host="127.0.0.1")
                self.url = types.SimpleNamespace(scheme="https", hostname="api.opencelst.cv", port=443)

            async def json(self):
                return self._body

        if "httpx" not in sys.modules:
            httpx_mod = types.ModuleType("httpx")
            httpx_mod.AsyncClient = object
            stubs["httpx"] = httpx_mod
        if "fastapi" not in sys.modules:
            fa_mod = types.ModuleType("fastapi")
            fa_mod.APIRouter = _StubRouter
            fa_mod.Depends = lambda dep=None: dep
            fa_mod.HTTPException = Exception
            fa_mod.Query = lambda default=None, **_kw: default
            fa_mod.Request = _StubRequest
            stubs["fastapi"] = fa_mod
            fa_resp = types.ModuleType("fastapi.responses")
            fa_resp.JSONResponse = _StubJSONResponse
            fa_resp.FileResponse = _StubJSONResponse
            stubs["fastapi.responses"] = fa_resp

        prev_auth = sys.modules.pop("server.auth", None)
        try:
            with patch.dict(sys.modules, stubs):
                auth_mod = importlib.import_module("server.auth")

                async def _run_admin():
                    with patch.object(auth_mod, "get_store", return_value=self.store):
                        with patch.dict(os.environ, {}, clear=True):
                            self.assertEqual(
                                (await auth_mod.admin_list_pro_codes(_StubRequest())).status_code,
                                503,
                            )
                        hdr = {"x-admin-token": "adm-pro-secret"}
                        with patch.dict(os.environ, {"ACCOUNT_ADMIN_TOKEN": "adm-pro-secret"}, clear=True):
                            self.assertEqual(
                                (await auth_mod.admin_list_pro_codes(_StubRequest())).status_code,
                                401,
                            )
                            self.assertEqual(
                                (await auth_mod.admin_list_pro_codes(_StubRequest(headers=hdr), status="bad")).status_code,
                                400,
                            )
                            self.assertEqual(
                                (await auth_mod.admin_create_pro_codes(_StubRequest({"days": True}, hdr))).status_code,
                                400,
                            )
                            r_create = await auth_mod.admin_create_pro_codes(
                                _StubRequest({"days": 14, "max_uses": 10, "note": "api-ten"}, hdr)
                            )
                            self.assertEqual(r_create.status_code, 200)
                            created_code = json.loads(r_create.body.decode("utf-8"))["codes"][0]
                            self.assertTrue(created_code["reusable"])
                            self.assertEqual(created_code["max_uses"], 10)
                            self.assertEqual(created_code["remaining_uses"], 10)

                            r_list = await auth_mod.admin_list_pro_codes(
                                _StubRequest(headers=hdr), status="unused", limit=50
                            )
                            self.assertEqual(r_list.status_code, 200)
                            self.assertTrue(
                                any(c["code_hash_prefix"] == created_code["code_hash_prefix"] for c in json.loads(r_list.body.decode("utf-8"))["codes"])
                            )

                            r_upd = await auth_mod.admin_put_pro_code_max_uses(
                                _StubRequest({"code": created_code["code"], "max_uses": 25}, hdr)
                            )
                            self.assertEqual(r_upd.status_code, 200)
                            self.assertEqual(json.loads(r_upd.body.decode("utf-8"))["code"]["max_uses"], 25)

                            r_bad_bool = await auth_mod.admin_post_pro_code_max_uses(
                                _StubRequest({"code": created_code["code"], "max_uses": True}, hdr)
                            )
                            self.assertEqual(r_bad_bool.status_code, 400)

                            r_det = await auth_mod.admin_get_pro_code_detail(
                                _StubRequest({"code": created_code["code_hash_prefix"]}, hdr)
                            )
                            self.assertEqual(r_det.status_code, 200)
                            self.assertEqual(json.loads(r_det.body.decode("utf-8"))["code"]["max_uses"], 25)

                            r_rev = await auth_mod.admin_revoke_pro_code(
                                _StubRequest({"code": created_code["code"]}, hdr)
                            )
                            self.assertEqual(r_rev.status_code, 200)
                            self.assertTrue(json.loads(r_rev.body.decode("utf-8"))["revoked"])
                            r_rev2 = await auth_mod.admin_revoke_pro_code(
                                _StubRequest({"code": created_code["code"]}, hdr)
                            )
                            self.assertEqual(r_rev2.status_code, 404)

                asyncio.run(_run_admin())
        finally:
            if prev_auth is not None:
                sys.modules["server.auth"] = prev_auth
            else:
                sys.modules.pop("server.auth", None)

    def test_purge_orphaned_account_data_preserves_active_users(self) -> None:
        import hashlib
        import json

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            avatars = root / "avatars"
            avatars.mkdir()
            assets = root / "assistant_assets"
            assets.mkdir()
            feedback = root / "feedback"
            feedback.mkdir()
            store = ac.AccountStore(db_path=root / "accounts.db", avatar_dir=avatars)
            t0 = 1_798_600_000
            active = store.register_user(username="KeepUser", password="password123", current_ts=t0)
            uid = str(active["user_id"])

            # Active user avatar / asset dir / feedback file / session
            active_av = avatars / f"{uid}_1.png"
            active_av.write_bytes(b"active-av")
            orphan_av = avatars / "99999999_1.png"
            orphan_av.write_bytes(b"orphan-av")
            active_hash = hashlib.sha256(f"oc-aure:{uid}".encode("utf-8")).hexdigest()[:32]
            orphan_hash = hashlib.sha256(b"oc-aure:99999999").hexdigest()[:32]
            (assets / active_hash).mkdir()
            (assets / active_hash / "ast_ok.bin").write_bytes(b"ok")
            (assets / orphan_hash).mkdir()
            (assets / orphan_hash / "ast_old.bin").write_bytes(b"old")
            (feedback / "OC-KEEP0001.json").write_text(json.dumps({"owner_user_id": uid}), encoding="utf-8")
            (feedback / "OC-ORPH0001.json").write_text(json.dumps({"owner_user_id": "99999999"}), encoding="utf-8")
            (feedback / "OC-ANON0001.json").write_text(json.dumps({"owner_user_id": ""}), encoding="utf-8")

            with store._lock:
                store._conn.execute("UPDATE users SET avatar_file = ? WHERE user_id = ?", (active_av.name, uid))
                store._conn.commit()
                store._conn.execute("PRAGMA foreign_keys = OFF")
                try:
                    store._conn.execute(
                        "INSERT INTO sessions (token_hash, user_id, created_at, expires_at) VALUES (?, ?, ?, ?)",
                        ("tok-active", uid, t0, t0 + 86400 * 30),
                    )
                    store._conn.execute(
                        "INSERT INTO sessions (token_hash, user_id, created_at, expires_at) VALUES (?, ?, ?, ?)",
                        ("tok-orphan", "99999999", t0, t0 + 86400 * 30),
                    )
                    store._conn.execute(
                        "INSERT INTO sessions (token_hash, user_id, created_at, expires_at) VALUES (?, ?, ?, ?)",
                        ("tok-expired", uid, t0 - 86400 * 5, t0 - 86400 * 2),
                    )
                    store._conn.execute(
                        "INSERT INTO ai_paper_generations (user_id, paper_id, status, created_at, updated_at) VALUES (?, ?, 'succeeded', ?, ?)",
                        ("99999999", "p-orphan", t0, t0),
                    )
                    store._conn.execute(
                        "INSERT INTO exam_attempts (user_id, paper_id, day_key, created_at) VALUES (?, ?, '2026-12-30', ?)",
                        ("99999999", "p-orphan", t0),
                    )
                    store._conn.execute(
                        "INSERT INTO exam_records (id, user_id, paper_id, paper_title, payload_json, created_at) VALUES (?, ?, ?, ?, '{}', '2026-12-30T00:00:00Z')",
                        ("rec-orphan", "99999999", "p1", "T1"),
                    )
                    store._conn.execute(
                        "INSERT INTO exam_records (id, user_id, paper_id, paper_title, payload_json, created_at) VALUES (?, ?, ?, ?, '{}', '2026-12-30T00:00:00Z')",
                        ("rec-keep", uid, "p1", "T1"),
                    )
                    store._conn.execute(
                        "INSERT INTO user_ip_activity (user_id, ip_bucket, ip_hash, seen_at) VALUES (?, '1.2.3', 'h', ?)",
                        ("99999999", t0),
                    )
                    store._conn.execute(
                        "INSERT INTO invite_codes (code, owner_user_id, created_at) VALUES (?, ?, ?)",
                        ("INV-ORPH", "99999999", t0),
                    )
                    store._conn.execute(
                        "INSERT INTO pro_redeem_code_uses (code_hash, user_id, redeemed_at) VALUES (?, ?, ?)",
                        ("ch-1", "99999999", t0),
                    )
                    store._conn.execute(
                        "INSERT INTO email_codes (purpose, user_id, email, email_lower, code_hash, created_at, expires_at) VALUES ('bind_account', ?, 'a@b.com', 'a@b.com', 'h1', ?, ?)",
                        ("99999999", t0, t0 + 1800),
                    )
                    store._conn.execute(
                        "INSERT INTO email_codes (purpose, user_id, email, email_lower, code_hash, created_at, expires_at) VALUES ('bind_signup', NULL, 'c@d.com', 'c@d.com', 'h2', ?, ?)",
                        (t0 - 86400 * 5, t0 - 86400 * 2),
                    )
                    store._conn.commit()
                finally:
                    store._conn.execute("PRAGMA foreign_keys = ON")

            summary = store.purge_orphaned_account_data(
                assistant_assets_dir=assets,
                feedback_dir=feedback,
                current_ts=t0,
            )
            self.assertEqual(summary["active_users"], 1)
            self.assertEqual(summary["sessions_orphan"], 1)
            self.assertEqual(summary["sessions_expired"], 1)
            self.assertEqual(summary["ai_paper_generations"], 1)
            self.assertEqual(summary["exam_attempts"], 1)
            self.assertEqual(summary["exam_records"], 1)
            self.assertEqual(summary["user_ip_activity"], 1)
            self.assertEqual(summary["invite_codes"], 1)
            self.assertEqual(summary["pro_redeem_code_uses"], 1)
            self.assertEqual(summary["email_codes_orphan"], 1)
            self.assertEqual(summary["email_codes_expired"], 1)
            self.assertEqual(summary["avatars"], 1)
            self.assertEqual(summary["assistant_asset_dirs"], 1)
            self.assertEqual(summary["feedback_files"], 1)

            self.assertTrue(active_av.is_file())
            self.assertFalse(orphan_av.exists())
            self.assertTrue((assets / active_hash).is_dir())
            self.assertFalse((assets / orphan_hash).exists())
            self.assertTrue((feedback / "OC-KEEP0001.json").is_file())
            self.assertTrue((feedback / "OC-ANON0001.json").is_file())
            self.assertFalse((feedback / "OC-ORPH0001.json").exists())
            with store._lock:
                self.assertEqual(store._conn.execute("SELECT COUNT(*) FROM users").fetchone()[0], 1)
                self.assertEqual(store._conn.execute("SELECT COUNT(*) FROM exam_records").fetchone()[0], 1)
                self.assertEqual(store._conn.execute("SELECT COUNT(*) FROM sessions").fetchone()[0], 1)


class AccountChurnBlacklistTests(unittest.TestCase):
    def setUp(self) -> None:
        self._td = tempfile.TemporaryDirectory()
        self.db_path = Path(self._td.name) / "accounts.db"
        self.store = ac.AccountStore(self.db_path, secret="test-churn-secret")

    def tearDown(self) -> None:
        self.store.close()
        self._td.cleanup()

    def test_same_ip_register_delete_register_auto_blacklists_ip_and_emails(self) -> None:
        t0 = 1_760_000_000
        bad_ip = "203.0.113.42"
        em1 = "first.user@example.com"
        em2 = "second.user@example.com"

        otp1 = self.store.create_email_code(email=em1, purpose="bind_signup", ip=bad_ip, current_ts=t0)
        u1 = self.store.register_user(
            username="ChurnOne",
            password="password1",
            email=em1,
            email_code=otp1,
            ip=bad_ip,
            current_ts=t0 + 1,
        )
        del_otp1 = self.store.create_email_code(
            email=em1, purpose="delete_account", user_id=u1["user_id"], current_ts=t0 + 10
        )
        self.store.delete_account(
            user_id=u1["user_id"], password="password1", email_code=del_otp1, ip=bad_ip, current_ts=t0 + 11
        )
        self.assertFalse(self.store.is_ip_blacklisted(bad_ip))

        # Same IP attempting to re-register with a DIFFERENT email triggers churn auto-blacklist
        with self.assertRaises(ac.AuthError) as ctx_otp:
            self.store.create_email_code(email=em2, purpose="bind_signup", ip=bad_ip, current_ts=t0 + 20)
        self.assertEqual(ctx_otp.exception.status_code, 403)
        self.assertTrue(ctx_otp.exception.extra.get("churn_blacklisted"))
        self.assertEqual(ctx_otp.exception.extra.get("code"), "ip_blacklisted")
        self.assertTrue(ctx_otp.exception.extra.get("ip_blacklisted"))
        self.assertTrue(ctx_otp.exception.extra.get("email_blacklisted"))
        self.assertEqual(set(ctx_otp.exception.extra.get("notify_emails") or []), {em1, em2})
        self.assertTrue(self.store.is_ip_blacklisted(bad_ip))
        self.assertTrue(self.store.is_email_blacklisted(em1))
        self.assertTrue(self.store.is_email_blacklisted(em2))

        # Direct register_user call also blocked
        with self.assertRaises(ac.AuthError) as ctx_reg:
            self.store.register_user(
                username="ChurnTwo",
                password="password2",
                ip=bad_ip,
                current_ts=t0 + 25,
            )
        self.assertEqual(ctx_reg.exception.status_code, 403)
        self.assertEqual(ctx_reg.exception.extra.get("code"), "ip_blacklisted")

        # Manual unblacklist_ip clears both blacklist entry and lifecycle history
        self.assertTrue(self.store.unblacklist_ip(bad_ip, current_ts=t0 + 30))
        self.assertFalse(self.store.is_ip_blacklisted(bad_ip))
        u_clean = self.store.register_user(
            username="ChurnClean",
            password="password3",
            ip=bad_ip,
            current_ts=t0 + 35,
        )
        self.assertIsNotNone(u_clean["user_id"])

    def test_same_ip_unbound_and_switch_delete_ip_churn_detected(self) -> None:
        t0 = 1_760_010_000
        reg_ip = "198.51.100.77"
        del_ip = "198.51.100.88"

        u1 = self.store.register_user(
            username="UnboundChurnA",
            password="password1",
            ip=reg_ip,
            current_ts=t0,
        )
        # Deleting from a DIFFERENT IP still attributes the delete to reg_ip
        self.store.delete_account(
            user_id=u1["user_id"], password="password1", ip=del_ip, current_ts=t0 + 5
        )
        with self.assertRaises(ac.AuthError) as ctx:
            self.store.register_user(
                username="UnboundChurnB",
                password="password2",
                ip=reg_ip,
                current_ts=t0 + 10,
            )
        self.assertEqual(ctx.exception.status_code, 403)
        self.assertTrue(ctx.exception.extra.get("churn_blacklisted"))
        self.assertTrue(self.store.is_ip_blacklisted(reg_ip))

    def test_same_email_from_new_ip_blacklists_new_ip(self) -> None:
        t0 = 1_760_020_000
        ip1 = "203.0.113.10"
        ip2 = "203.0.113.20"
        em = "repeat.user@gmail.com"
        alias = "repeatuser@googlemail.com"

        otp1 = self.store.create_email_code(email=em, purpose="bind_signup", ip=ip1, current_ts=t0)
        u1 = self.store.register_user(
            username="EmailChurnA",
            password="password1",
            email=em,
            email_code=otp1,
            ip=ip1,
            current_ts=t0 + 1,
        )
        del_otp = self.store.create_email_code(
            email=em, purpose="delete_account", user_id=u1["user_id"], current_ts=t0 + 5
        )
        self.store.delete_account(
            user_id=u1["user_id"], password="password1", email_code=del_otp, ip=ip1, current_ts=t0 + 6
        )

        # Registering with canonical alias from a DIFFERENT IP auto-blacklists ip2 too
        with self.assertRaises(ac.AuthError) as ctx:
            self.store.create_email_code(email=alias, purpose="bind_signup", ip=ip2, current_ts=t0 + 20)
        self.assertEqual(ctx.exception.status_code, 403)
        self.assertEqual(ctx.exception.extra.get("code"), "email_blacklisted")
        self.assertTrue(ctx.exception.extra.get("churn_blacklisted"))
        self.assertTrue(self.store.is_ip_blacklisted(ip2))
        self.assertTrue(self.store.is_email_blacklisted(em))
        self.assertIn(alias, ctx.exception.extra.get("notify_emails") or [])

        # Unblacklisting both restores access
        self.assertTrue(self.store.unblacklist_email(em, current_ts=t0 + 30))
        self.assertTrue(self.store.unblacklist_ip(ip2, current_ts=t0 + 30))
        otp2 = self.store.create_email_code(email=em, purpose="bind_signup", ip=ip2, current_ts=t0 + 35)
        u2 = self.store.register_user(
            username="EmailChurnB",
            password="password2",
            email=em,
            email_code=otp2,
            ip=ip2,
            current_ts=t0 + 36,
        )
        self.assertNotEqual(u2["user_id"], u1["user_id"])

    def test_churn_outside_window_and_loopback_not_auto_blacklisted(self) -> None:
        t0 = 1_760_030_000
        ip = "203.0.113.55"

        u1 = self.store.register_user(username="WindowA", password="password1", ip=ip, current_ts=t0)
        self.store.delete_account(user_id=u1["user_id"], password="password1", ip=ip, current_ts=t0 + 10)
        # 25 hours later (outside default 24h window)
        u2 = self.store.register_user(
            username="WindowB", password="password2", ip=ip, current_ts=t0 + 25 * 3600
        )
        self.assertIsNotNone(u2["user_id"])
        self.assertFalse(self.store.is_ip_blacklisted(ip))

        # Loopback IP is never auto-blacklisted
        lu1 = self.store.register_user(username="LoopA", password="password1", ip="127.0.0.1", current_ts=t0)
        self.store.delete_account(user_id=lu1["user_id"], password="password1", ip="127.0.0.1", current_ts=t0 + 5)
        lu2 = self.store.register_user(username="LoopB", password="password2", ip="127.0.0.1", current_ts=t0 + 10)
        self.assertIsNotNone(lu2["user_id"])
        self.assertFalse(self.store.is_ip_blacklisted("127.0.0.1"))

    def test_cross_connection_ip_blacklist_cache_invalidation(self) -> None:
        target_ip = "203.0.113.91"
        other_store = ac.AccountStore(self.db_path, secret="test-churn-secret")
        try:
            self.assertFalse(self.store.is_ip_blacklisted(target_ip))
            other_store.blacklist_ip(target_ip, reason="cli_test")
            # PRAGMA data_version invalidates cache immediately without waiting 30s TTL
            self.assertTrue(self.store.is_ip_blacklisted(target_ip))
            other_store.unblacklist_ip(target_ip)
            self.assertFalse(self.store.is_ip_blacklisted(target_ip))
        finally:
            other_store.close()

    def test_abuse_email_template_and_route_wiring(self) -> None:
        subj, html_b, txt = ac.render_abuse_blacklisted_email(
            "abuser@example.com",
            reason=ac.ACCOUNT_CHURN_REASON,
            ip_masked="203.0.113.*",
            ip_blacklisted=True,
            email_blacklisted=True,
            blacklisted_at=1_760_000_000,
        )
        self.assertIn("黑名单", subj)
        self.assertIn("203.0.113.*", txt)
        self.assertIn("abuser@example.com", txt)
        self.assertIn(ac.SUPPORT_APPEAL_EMAIL, html_b)
        self.assertIn("官网", txt)

        auth_src = (SERVER_DIR / "auth.py").read_text(encoding="utf-8")
        for needle in (
            "/api/admin/blacklist",
            "/api/admin/blacklist/ip",
            "/api/admin/blacklist/ip/remove",
            "/api/admin/blacklist/email",
            "/api/admin/blacklist/email/remove",
            "_handle_churn_blacklist_error",
            "check_register_churn",
            'notify_emails',
        ):
            self.assertIn(needle, auth_src)

        app_src = (SERVER_DIR / "app.py").read_text(encoding="utf-8")
        self.assertIn("/internal/ip-blacklist-check", app_src)
        self.assertIn("is_ip_blacklisted(target_ip)", app_src)

    def test_unbound_signup_then_bind_email_delete_and_reregister_from_new_ip(self) -> None:
        t0 = 1_760_040_000
        ip1 = "203.0.113.61"
        ip2 = "203.0.113.62"
        em = "late.bind@example.com"

        # Register without email on ip1, bind email, then delete account
        u1 = self.store.register_user(
            username="LateBindA",
            password="password1",
            ip=ip1,
            current_ts=t0,
        )
        bind_otp = self.store.create_email_code(
            email=em, purpose="bind_account", user_id=u1["user_id"], current_ts=t0 + 4
        )
        self.store.bind_email(user_id=u1["user_id"], email=em, code=bind_otp, current_ts=t0 + 5)
        del_otp = self.store.create_email_code(
            email=em, purpose="delete_account", user_id=u1["user_id"], current_ts=t0 + 9
        )
        self.store.delete_account(
            user_id=u1["user_id"], password="password1", email_code=del_otp, ip=ip1, current_ts=t0 + 10
        )

        # Re-registering that email from a DIFFERENT IP triggers email_churn & blacklists ip2
        with self.assertRaises(ac.AuthError) as ctx:
            self.store.create_email_code(email=em, purpose="bind_signup", ip=ip2, current_ts=t0 + 20)
        self.assertEqual(ctx.exception.status_code, 403)
        self.assertTrue(ctx.exception.extra.get("churn_blacklisted"))
        self.assertEqual(ctx.exception.extra.get("code"), "email_blacklisted")
        self.assertTrue(self.store.is_ip_blacklisted(ip2))
        self.assertIn(em, ctx.exception.extra.get("notify_emails") or [])

        # Old account (>24h old at deletion) binding an email and deleting must NOT trigger churn on a new IP
        old_ip1 = "203.0.113.71"
        old_ip2 = "203.0.113.72"
        old_em = "old.account@example.com"
        u_old = self.store.register_user(
            username="OldAcctUser",
            password="password1",
            ip=old_ip1,
            current_ts=t0,
        )
        t_del = t0 + 25 * 3600
        old_bind_otp = self.store.create_email_code(
            email=old_em, purpose="bind_account", user_id=u_old["user_id"], current_ts=t_del - 5
        )
        self.store.bind_email(user_id=u_old["user_id"], email=old_em, code=old_bind_otp, current_ts=t_del - 4)
        old_del_otp = self.store.create_email_code(
            email=old_em, purpose="delete_account", user_id=u_old["user_id"], current_ts=t_del - 2
        )
        self.store.delete_account(
            user_id=u_old["user_id"], password="password1", email_code=old_del_otp, ip=old_ip1, current_ts=t_del
        )
        with self.assertRaises(ac.AuthError) as ctx_old:
            self.store.create_email_code(
                email=old_em, purpose="bind_signup", ip=old_ip2, current_ts=t_del + 10
            )
        self.assertEqual(ctx_old.exception.status_code, 403)
        self.assertEqual(ctx_old.exception.extra.get("code"), "email_blacklisted")
        self.assertFalse(bool(ctx_old.exception.extra.get("churn_blacklisted")))
        self.assertFalse(self.store.is_ip_blacklisted(old_ip2))

    def test_register_route_and_cors_middleware_wiring(self) -> None:
        auth_src = (SERVER_DIR / "auth.py").read_text(encoding="utf-8")
        reg_start = auth_src.index("async def register(request: Request):")
        reg_end = auth_src.index("async def login(request: Request):")
        reg_body = auth_src[reg_start:reg_end]
        precheck_idx = reg_body.index("check_register_churn(ip=ip, email=None)")
        limiter_idx = reg_body.index("_ip_limiter_hit(LIMIT_REG_IP_1H, ip, iph)")
        self.assertLess(precheck_idx, limiter_idx)

        app_src = (SERVER_DIR / "app.py").read_text(encoding="utf-8")
        mw_start = app_src.index("async def _security_headers_middleware(")
        mw_end = app_src.index("async def _internal_ip_blacklist_check(")
        mw_body = app_src[mw_start:mw_end]
        self.assertIn('request.method == "OPTIONS"', mw_body)
        self.assertIn("not is_cors_preflight", mw_body)
        self.assertIn("Access-Control-Allow-Origin", mw_body)
        self.assertIn("Access-Control-Allow-Credentials", mw_body)

    def test_change_username_blocks_reserved_permanent_pro_names(self) -> None:
        u = self.store.register_user(username="RegularStudent", password="password1")
        for reserved in ("ZZY", "LZD"):
            with self.assertRaises(ac.AuthError) as ctx:
                self.store.change_username(user_id=u["user_id"], new_username=reserved)
            self.assertEqual(ctx.exception.status_code, 403)
            self.assertEqual(ctx.exception.extra.get("code"), "username_reserved")
        row = self.store.get_user_row(u["user_id"])
        self.assertEqual(row["username"], "RegularStudent")
        self.assertEqual(row["pro_permanent"], 0)

    def test_invite_reward_voucher_bound_to_owner(self) -> None:
        t0 = 1_760_050_000
        ec_inv = self.store.create_email_code(email="owner.inv@example.com", purpose="bind_signup", current_ts=t0)
        inviter = self.store.register_user(
            username="VoucherHost",
            password="password1",
            email="owner.inv@example.com",
            email_code=ec_inv,
            current_ts=t0,
        )
        inv_code = self.store.list_user_invite_codes(inviter["user_id"])["codes"][0]["code"]

        ec_ine = self.store.create_email_code(email="owner.ine@example.com", purpose="bind_signup", current_ts=t0 + 1)
        out_rewards: list[dict] = []
        invitee = self.store.register_user(
            username="VoucherGuest",
            password="password2",
            email="owner.ine@example.com",
            email_code=ec_ine,
            invite_code=inv_code,
            current_ts=t0 + 1,
            out_rewards=out_rewards,
        )
        ec_thief = self.store.create_email_code(email="thief@example.com", purpose="bind_signup", current_ts=t0 + 2)
        thief = self.store.register_user(
            username="VoucherThief",
            password="password3",
            email="thief@example.com",
            email_code=ec_thief,
            current_ts=t0 + 2,
        )

        v_inviter = out_rewards[0]["inviter"]["voucher_code"]
        v_invitee = out_rewards[0]["invitee"]["voucher_code"]

        # Thief cannot redeem either voucher
        for v in (v_inviter, v_invitee):
            with self.assertRaises(ac.AuthError) as ctx_thief:
                self.store.redeem_pro_code(user_id=thief["user_id"], code=v, current_ts=t0 + 10)
            self.assertEqual(ctx_thief.exception.status_code, 403)
            self.assertEqual(ctx_thief.exception.extra.get("code"), "pro_code_owner_mismatch")

        # Cross-owner redemption blocked too
        with self.assertRaises(ac.AuthError) as ctx_cross:
            self.store.redeem_pro_code(user_id=invitee["user_id"], code=v_inviter, current_ts=t0 + 11)
        self.assertEqual(ctx_cross.exception.extra.get("code"), "pro_code_owner_mismatch")

        # Rightful owners can still redeem unconsumed vouchers
        _, info_inv = self.store.redeem_pro_code(user_id=inviter["user_id"], code=v_inviter, current_ts=t0 + 12)
        _, info_ine = self.store.redeem_pro_code(user_id=invitee["user_id"], code=v_invitee, current_ts=t0 + 13)
        self.assertEqual(info_inv["duration_days"], ac.INVITE_REWARD_DAYS)
        self.assertEqual(info_ine["duration_days"], ac.INVITE_REWARD_DAYS)

    def test_banned_user_blocked_across_all_sensitive_store_operations(self) -> None:
        t0 = 1_760_060_000
        ec = self.store.create_email_code(email="banned.user@example.com", purpose="bind_signup", current_ts=t0)
        u = self.store.register_user(
            username="BannedTarget",
            password="password1",
            email="banned.user@example.com",
            email_code=ec,
            current_ts=t0,
        )
        ec_host = self.store.create_email_code(email="host.ok@example.com", purpose="bind_signup", current_ts=t0 + 1)
        host = self.store.register_user(
            username="HostOk",
            password="password1",
            email="host.ok@example.com",
            email_code=ec_host,
            current_ts=t0 + 1,
        )
        host_code = self.store.list_user_invite_codes(host["user_id"])["codes"][0]["code"]
        reset_otp = self.store.create_email_code(
            email="banned.user@example.com", purpose="reset_password", current_ts=t0 + 2
        )
        unbind_otp = self.store.create_email_code(
            email="banned.user@example.com", purpose="unbind_email", user_id=u["user_id"], current_ts=t0 + 3
        )
        self.store.ban_user(user_id=u["user_id"], reason="violation", current_ts=t0 + 5)

        calls = [
            lambda: self.store.create_email_code(email="banned.user@example.com", purpose="reset_password", current_ts=t0 + 6),
            lambda: self.store.create_email_code(email="banned.user@example.com", purpose="email_login", current_ts=t0 + 6),
            lambda: self.store.reset_password_with_email(
                email="banned.user@example.com", code=reset_otp, new_password="password9", current_ts=t0 + 6
            ),
            lambda: self.store.apply_invite_code(user_id=u["user_id"], code=host_code, current_ts=t0 + 6),
            lambda: self.store.change_username(user_id=u["user_id"], new_username="BannedRename", current_ts=t0 + 6),
            lambda: self.store.bind_email(user_id=u["user_id"], email="other.new@example.com", code="123456", current_ts=t0 + 6),
            lambda: self.store.unbind_email(user_id=u["user_id"], code=unbind_otp, current_ts=t0 + 6),
            lambda: self.store.change_password(
                user_id=u["user_id"], current_password="password1", new_password="password9", current_ts=t0 + 6
            ),
            lambda: self.store.reserve_ai_paper_generation(user_id=u["user_id"], paper_id="ai-ban-test", current_ts=t0 + 6),
            lambda: self.store.check_and_record_exam_start(user_id=u["user_id"], paper_id="2026-A", current_ts=t0 + 6),
        ]
        for idx, fn in enumerate(calls):
            with self.assertRaises(ac.AuthError, msg=f"call #{idx} should reject banned user") as ctx:
                fn()
            self.assertEqual(ctx.exception.status_code, 403, msg=f"call #{idx}")
            self.assertEqual(ctx.exception.extra.get("code"), "account_banned", msg=f"call #{idx}")

    def test_auth_password_limiters_and_paper_job_owner_wiring(self) -> None:
        auth_src = (SERVER_DIR / "auth.py").read_text(encoding="utf-8")
        for needle in (
            "LIMIT_PW_CHANGE_FAIL_USER",
            "LIMIT_PW_CHANGE_FAIL_IP",
            "LIMIT_RESET_FAIL_IP",
        ):
            self.assertIn(needle, auth_src)

        pw_start = auth_src.index("async def account_change_password(")
        pw_end = auth_src.index("async def account_delete(")
        pw_body = auth_src[pw_start:pw_end]
        self.assertIn("LIMIT_PW_CHANGE_FAIL_USER.retry_after", pw_body)
        self.assertIn("LIMIT_PW_CHANGE_FAIL_IP.hit", pw_body)

        reset_start = auth_src.index("async def password_reset(")
        reset_end = auth_src.index("async def account_bind_email(")
        reset_body = auth_src[reset_start:reset_end]
        self.assertIn("_reject_if_ip_blacklisted(request)", reset_body)
        self.assertIn("_ip_limiter_retry_after(LIMIT_RESET_FAIL_IP, ip, iph)", reset_body)
        self.assertIn("LIMIT_RESET_FAIL_IP.hit", reset_body)

        for fn_sig, next_sig in (
            ("async def login(request: Request):", "async def login_with_email_code("),
            ("async def login_with_email_code(request: Request):", "async def logout("),
        ):
            s = auth_src.index(fn_sig)
            e = auth_src.index(next_sig)
            seg = auth_src[s:e]
            self.assertLess(seg.index("_reject_if_ip_blacklisted"), seg.index("_evaluate_request_risk"))

        app_src = (SERVER_DIR / "app.py").read_text(encoding="utf-8")
        self.assertIn("def _require_paper_job_owner(", app_src)
        self.assertGreaterEqual(app_src.count("_require_paper_job_owner("), 5)

    def test_whitelist_crud_precedence_cache_and_exemptions(self) -> None:
        t0 = 1_760_070_000
        ip_wl = "203.0.113.88"
        em_wl = "vip.user@gmail.com"
        em_alias = "vipuser@googlemail.com"

        # 1. Blacklist then whitelist IP & email -> whitelist clears blacklist and wins precedence
        self.store.blacklist_ip(ip_wl, reason="test", current_ts=t0)
        self.store.blacklist_email(em_wl, reason="test", current_ts=t0)
        self.assertTrue(self.store.is_ip_blacklisted(ip_wl))
        self.assertTrue(self.store.is_email_blacklisted(em_alias))

        self.store.whitelist_ip(ip_wl, note="campus_nat", current_ts=t0 + 1)
        self.store.whitelist_email(em_wl, note="verified_owner", current_ts=t0 + 1)
        self.assertTrue(self.store.is_ip_whitelisted(ip_wl))
        self.assertFalse(self.store.is_ip_blacklisted(ip_wl))
        self.assertTrue(self.store.is_email_whitelisted(em_alias))
        self.assertFalse(self.store.is_email_blacklisted(em_alias))

        # 2. Cross-connection cache invalidation via PRAGMA data_version
        other_store = ac.AccountStore(self.db_path, secret="test-churn-secret")
        try:
            other_ip = "198.51.100.12"
            self.assertFalse(self.store.is_ip_whitelisted(other_ip))
            other_store.whitelist_ip(other_ip, note="other_conn", current_ts=t0 + 2)
            self.assertTrue(self.store.is_ip_whitelisted(other_ip))
            other_store.unwhitelist_ip(other_ip, current_ts=t0 + 3)
            self.assertFalse(self.store.is_ip_whitelisted(other_ip))
        finally:
            other_store.close()

        # 3. Whitelisted IP and email are exempt from register->delete->register churn auto-blacklist
        otp1 = self.store.create_email_code(email=em_wl, purpose="bind_signup", ip=ip_wl, current_ts=t0 + 10)
        u1 = self.store.register_user(
            username="WlChurnA", password="password1", email=em_wl, email_code=otp1, ip=ip_wl, current_ts=t0 + 11
        )
        del_otp = self.store.create_email_code(email=em_wl, purpose="delete_account", user_id=u1["user_id"], current_ts=t0 + 12)
        self.store.delete_account(user_id=u1["user_id"], password="password1", email_code=del_otp, ip=ip_wl, current_ts=t0 + 13)
        otp2 = self.store.create_email_code(email=em_alias, purpose="bind_signup", ip=ip_wl, current_ts=t0 + 14)
        u2 = self.store.register_user(
            username="WlChurnB", password="password1", email=em_alias, email_code=otp2, ip=ip_wl, current_ts=t0 + 15
        )
        self.assertFalse(self.store.is_ip_blacklisted(ip_wl))
        self.assertFalse(self.store.is_email_blacklisted(em_wl))

        # 4. Whitelisted IP never accumulates ip_ban_strikes
        for idx in range(6):
            tmp_u = self.store.register_user(username=f"WlStrike{idx}", password="password1", current_ts=t0 + 20 + idx)
            res = self.store.ban_user(user_id=tmp_u["user_id"], reason="spam", trigger_ip=ip_wl, current_ts=t0 + 30 + idx)
            self.assertFalse(res["ip_blacklisted"])
            self.assertEqual(res["ip_strike_count"], 0)
        self.assertFalse(self.store.is_ip_blacklisted(ip_wl))

        # 5. User whitelist exempts account from multi-IP & multi-device auto-ban
        self.store.whitelist_user(u2["user_id"], note="heavy_traveler", current_ts=t0 + 40)
        self.assertTrue(self.store.is_user_whitelisted(u2["user_id"]))
        for idx in range(10):
            self.assertIsNone(
                self.store.record_user_ip_and_check_jump(
                    user_id=u2["user_id"],
                    ip=f"10.{idx + 10}.1.5",
                    device_id=f"dev-{idx}",
                    current_ts=t0 + 50 + idx,
                )
            )
        listed = self.store.list_whitelists(limit=20)
        self.assertEqual(len(listed["whitelisted_users"]), 1)
        self.assertEqual(len(listed["ip_whitelist"]), 1)
        self.assertEqual(len(listed["email_whitelist"]), 1)

        self.assertTrue(self.store.unwhitelist_user(u2["user_id"], current_ts=t0 + 70))
        self.assertTrue(self.store.unwhitelist_ip(ip_wl, current_ts=t0 + 70))
        self.assertTrue(self.store.unwhitelist_email(em_wl, current_ts=t0 + 70))
        self.assertFalse(self.store.is_user_whitelisted(u2["user_id"]))
        self.assertFalse(self.store.is_ip_whitelisted(ip_wl))
        self.assertFalse(self.store.is_email_whitelisted(em_wl))

    def test_lenient_24h_ip_and_device_share_defense_and_whitelist_routes(self) -> None:
        t0 = 1_760_080_000
        # A. 24h multi-IP: 7 distinct subnets spread >30m apart stay normal, 8th triggers ban
        u_ip = self.store.register_user(username="DailyIpUser", password="password1", current_ts=t0)
        for idx in range(7):
            self.assertIsNone(
                self.store.record_user_ip_and_check_jump(
                    user_id=u_ip["user_id"],
                    ip=f"203.{idx + 1}.5.10",
                    current_ts=t0 + idx * 3600,
                )
            )
        ban_daily = self.store.record_user_ip_and_check_jump(
            user_id=u_ip["user_id"],
            ip="203.99.5.10",
            current_ts=t0 + 7 * 3600,
        )
        self.assertIsNotNone(ban_daily)
        self.assertEqual(ban_daily["actor"], "system:ip_daily")

        # B. 24h multi-device: UA version updates collapse to the same device; 4 distinct devices normal; 5th bans
        u_dev = self.store.register_user(username="DeviceUser", password="password1", current_ts=t0)
        uas_four_devices = [
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/130.0 Safari/537.36",
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/131.0 Safari/537.36",  # same device
            "Mozilla/5.0 (Linux; Android 14) AppleWebKit/537.36 Chrome/130.0 Mobile Safari/537.36",
            "Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) AppleWebKit/605.1.15 Safari/604.1",
            "Mozilla/5.0 (Macintosh; Intel Mac OS X 14_0) AppleWebKit/537.36 Edg/130.0",
        ]
        for idx, ua in enumerate(uas_four_devices):
            self.assertIsNone(
                self.store.record_user_ip_and_check_jump(
                    user_id=u_dev["user_id"],
                    ip="10.0.1.5",
                    ua=ua,
                    current_ts=t0 + idx * 120,
                )
            )
        # 5th distinct device (iPad Safari) triggers ban
        ban_dev = self.store.record_user_ip_and_check_jump(
            user_id=u_dev["user_id"],
            ip="10.0.1.5",
            ua="Mozilla/5.0 (iPad; CPU OS 18_0 like Mac OS X) AppleWebKit/605.1.15 Safari/604.1",
            current_ts=t0 + 900,
        )
        self.assertIsNotNone(ban_dev)
        self.assertEqual(ban_dev["actor"], "system:device_share")

        # Unbanning clears user_device_activity
        self.store.unban_user(user_id=u_dev["user_id"], current_ts=t0 + 1000)
        with self.store._lock:
            cnt = self.store._conn.execute(
                "SELECT COUNT(*) FROM user_device_activity WHERE user_id = ?",
                (u_dev["user_id"],),
            ).fetchone()[0]
        self.assertEqual(cnt, 0)

        # C. Route wiring check in auth.py
        auth_src = (SERVER_DIR / "auth.py").read_text(encoding="utf-8")
        for needle in (
            "/api/admin/whitelist",
            "/api/admin/whitelist/ip",
            "/api/admin/whitelist/ip/remove",
            "/api/admin/whitelist/email",
            "/api/admin/whitelist/email/remove",
            "/api/admin/whitelist/user",
            "/api/admin/whitelist/user/remove",
            'device_id=request.headers.get("x-device-id", "")',
        ):
            self.assertIn(needle, auth_src)

    def test_cidr_domain_asn_whitelists_policy_and_admin_queries(self) -> None:
        t0 = 1_760_100_000
        # 1. CIDR IP blacklist + more specific/matching IP whitelist precedence
        self.store.blacklist_ip("198.51.100.0/24", reason="subnet_spam", current_ts=t0)
        self.assertTrue(self.store.is_ip_blacklisted("198.51.100.42"))
        self.assertFalse(self.store.is_ip_blacklisted("198.51.101.42"))
        self.store.whitelist_ip("198.51.100.42", note="vip_ip", current_ts=t0 + 1)
        self.assertFalse(self.store.is_ip_blacklisted("198.51.100.42"))
        self.assertTrue(self.store.is_ip_blacklisted("198.51.100.43"))
        self.assertTrue(self.store.unwhitelist_ip("198.51.100.42", current_ts=t0 + 2))
        self.assertTrue(self.store.is_ip_blacklisted("198.51.100.42"))
        self.assertTrue(self.store.unblacklist_ip("198.51.100.0/24", current_ts=t0 + 3))
        self.assertFalse(self.store.is_ip_blacklisted("198.51.100.42"))

        # 2. Email domain blacklist & whitelist + email_policy bypass
        self.store.blacklist_email_domain("bad-school.example", reason="abuse", current_ts=t0)
        self.assertTrue(self.store.is_email_domain_blacklisted("bad-school.example"))
        self.assertTrue(self.store.is_email_domain_blacklisted("sub.bad-school.example"))
        with self.assertRaises(ac.AuthError) as ctx:
            self.store.validate_email_for_policy("user@bad-school.example")
        self.assertEqual(ctx.exception.extra.get("code"), "email_domain_blacklisted")

        self.store.whitelist_email_domain("bad-school.example", note="verified_school", current_ts=t0 + 1)
        self.assertFalse(self.store.is_email_domain_blacklisted("bad-school.example"))
        self.assertTrue(self.store.is_email_domain_whitelisted("bad-school.example"))
        self.assertEqual(
            self.store.validate_email_for_policy("user@bad-school.example"),
            "user@bad-school.example",
        )
        # Whitelisted subdomain domain bypasses generic subdomain limit & foxmail alias check
        self.store.whitelist_email_domain("mail.sysu.edu.cn", note="edu", current_ts=t0 + 2)
        self.assertEqual(
            self.store.validate_email_for_policy("student@mail.sysu.edu.cn"),
            "student@mail.sysu.edu.cn",
        )
        # Email-level whitelist bypasses + alias check
        self.store.whitelist_email("special+tag@gmail.com", note="vip_alias", current_ts=t0 + 3)
        self.assertEqual(
            self.store.validate_email_for_policy("special+tag@gmail.com"),
            "special+tag@gmail.com",
        )

        # 3. ASN blacklist & whitelist
        self.store.blacklist_asn("AS13335", reason="warp", current_ts=t0)
        self.assertTrue(self.store.is_asn_blacklisted("13335"))
        self.store.whitelist_asn("13335", note="allow_cf", current_ts=t0 + 1)
        self.assertFalse(self.store.is_asn_blacklisted("13335"))
        self.assertTrue(self.store.is_asn_whitelisted("AS13335"))
        ov = self.store.get_risk_policy_overrides()
        self.assertIn("13335", ov["asn_allow"])
        self.assertNotIn("13335", ov["asn_block"])

        # 4. user_whitelist prevents system:* ban and unban=True unbans immediately
        u = self.store.register_user(username="PolicyHero", password="password1", current_ts=t0)
        self.store.ban_user(user_id=u["user_id"], reason="manual_test", actor="admin:test", current_ts=t0 + 5)
        wl_res = self.store.whitelist_user(u["user_id"], note="appeal_ok", unban=True, current_ts=t0 + 6)
        self.assertTrue(wl_res["unbanned"])
        self.assertIsNone(self.store.get_user_row(u["user_id"])["banned_at"])
        sys_ban = self.store.ban_user(user_id=u["user_id"], reason="auto", actor="system:ip_jump", current_ts=t0 + 7)
        self.assertTrue(sys_ban.get("skipped_whitelisted"))
        self.assertIsNone(self.store.get_user_row(u["user_id"])["banned_at"])

        # 5. Live security_policy overrides
        pol = self.store.set_security_policy(
            {
                "ip_jump_ban_enabled": False,
                "ip_jump_ban_distinct_buckets": 10,
                "account_churn_window_sec": 3600,
            },
            actor="admin:test",
            current_ts=t0 + 8,
        )
        self.assertFalse(pol["ip_jump_ban_enabled"])
        self.assertEqual(pol["ip_jump_ban_distinct_buckets"], 10)
        self.assertEqual(pol["account_churn_window_sec"], 3600)
        self.assertTrue(pol["has_overrides"])
        pol_reset = self.store.reset_security_policy(actor="admin:test", current_ts=t0 + 9)
        self.assertFalse(pol_reset["has_overrides"])

        # 6. Admin query methods: list_users, get_admin_user_detail, list_security_audit_logs
        listed = self.store.list_users(query="PolicyHero", limit=10)
        self.assertEqual(listed["total"], 1)
        self.assertTrue(listed["users"][0]["is_whitelisted"])
        detail = self.store.get_admin_user_detail(u["user_id"])
        self.assertEqual(detail["username"], "PolicyHero")
        self.assertFalse(detail["is_banned"])
        self.assertTrue(detail["is_whitelisted"])
        logs = self.store.list_security_audit_logs(limit=20, action="security_policy_updated")
        self.assertGreaterEqual(len(logs), 1)

        bans_data = self.store.list_bans_and_blacklists(limit=20)
        self.assertIn("email_domain_blacklist", bans_data)
        self.assertIn("asn_blacklist", bans_data)
        wl_data = self.store.list_whitelists(limit=20)
        self.assertEqual(len(wl_data["email_domain_whitelist"]), 2)
        self.assertEqual(len(wl_data["asn_whitelist"]), 1)

        # 7. New admin routes exist in auth.py
        auth_src = (SERVER_DIR / "auth.py").read_text(encoding="utf-8")
        for needle in (
            "/api/admin/users",
            "/api/admin/account",
            "/api/admin/account/pro",
            "/api/admin/account/reset-email-bind",
            "/api/admin/account/revoke-sessions",
            "/api/admin/blacklist/email-domain",
            "/api/admin/whitelist/email-domain",
            "/api/admin/blacklist/asn",
            "/api/admin/whitelist/asn",
            "/api/admin/security/policy",
            "/api/admin/security/reset-rate-limits",
            "/api/admin/audit-log",
            "/api/admin/maintenance/purge-orphans",
        ):
            self.assertIn(needle, auth_src)

    def test_assistant_conversation_sync_ms_timestamps_and_tombstone(self) -> None:
        u = self.store.register_user(
            username="sync_user_1",
            password="Password123!",
        )
        uid = str(u["user_id"])
        ts_ms = 1800000000500
        # Save richer reply at ts_ms
        saved = self.store.upsert_assistant_conversation(
            uid,
            {
                "id": "conv-ms-1",
                "title": "Test Sync",
                "updated_at_ms": ts_ms,
                "messages": [
                    {"role": "user", "content": "Hello"},
                    {"role": "assistant", "content": "Complete detailed answer."},
                ],
            },
        )
        self.assertEqual(saved["updated_at_ms"], ts_ms)
        self.assertEqual(saved["updated_at"], ts_ms // 1000)

        # Out-of-order stale placeholder with identical ms timestamp must NOT overwrite
        after = self.store.upsert_assistant_conversation(
            uid,
            {
                "id": "conv-ms-1",
                "title": "Test Sync",
                "updated_at_ms": ts_ms,
                "messages": [
                    {"role": "user", "content": "Hello"},
                    {"role": "assistant", "content": ""},
                ],
            },
        )
        self.assertEqual(len(after["messages"][1]["content"]), len("Complete detailed answer."))

        # Legacy seconds timestamp (1800000000 * 1000 < 1800000000500) must NOT overwrite
        after_sec = self.store.upsert_assistant_conversation(
            uid,
            {
                "id": "conv-ms-1",
                "title": "Old Sec",
                "updated_at": ts_ms // 1000,
                "messages": [{"role": "user", "content": "Hello"}],
            },
        )
        self.assertEqual(after_sec["updated_at_ms"], ts_ms)

        # Delete creates tombstone with ms timestamp
        self.assertTrue(self.store.delete_assistant_conversation(uid, "conv-ms-1"))
        listed = self.store.list_assistant_conversations(uid, limit=20)
        self.assertEqual(len(listed), 1)
        self.assertIsNotNone(listed[0]["deleted_at"])
        self.assertIsNotNone(listed[0]["deleted_at_ms"])
        self.assertEqual(listed[0]["messages"], [])


if __name__ == "__main__":
    unittest.main()
