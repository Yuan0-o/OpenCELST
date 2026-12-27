#!/usr/bin/env python3
"""OpenCELST 统一账号系统单元测试（纯标准库，可在无 pip 依赖的 CI 环境直接运行）。"""
from __future__ import annotations

import base64
import re
import sys
import tempfile
import unittest
from pathlib import Path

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

        # Login by username (case-insensitive) and 8-digit user_id
        self.assertEqual(self.store.verify_login("zzy", "88888888")["user_id"], r1["user_id"])
        self.assertEqual(self.store.verify_login(r1["user_id"], "88888888")["user_id"], r1["user_id"])
        with self.assertRaises(ac.UnauthorizedError):
            self.store.verify_login("ZZY", "wrongpass")

        # Reject duplicate username (case-insensitive)
        with self.assertRaises(ac.ConflictError):
            self.store.register_user(username="zzy", password="88888888")

        # Reject pure 8-digit usernames to avoid colliding with user_id
        with self.assertRaises(ac.AuthError):
            self.store.register_user(username="12345678", password="88888888")

    def test_single_session_guarantee_and_logout(self) -> None:
        u1 = self.store.register_user(username="UserOne", password="password1")
        u2 = self.store.register_user(username="UserTwo", password="password2")

        tok1 = self.store.create_session(u1["user_id"])
        self.assertEqual(self.store.get_user_by_session(tok1)["user_id"], u1["user_id"])

        # Second login for SAME user revokes previous token
        tok1_new = self.store.create_session(u1["user_id"])
        self.assertIsNone(self.store.get_user_by_session(tok1))
        self.assertEqual(self.store.get_user_by_session(tok1_new)["user_id"], u1["user_id"])

        # Switching account with revoke_token revokes u1 session when u2 logs in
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

        # Rebind locked for 15 days
        with self.assertRaises(ac.CooldownError):
            self.store.check_email_bind_allowed(u["user_id"], "alice2@example.com", current_ts=t0 + 60 + 14 * 86400)

        # After 15 days, rebind allowed
        t_after = t0 + 60 + 15 * 86400 + 1
        code_rebind = self.store.create_email_code(
            email="alice2@example.com", purpose="bind_account", user_id=u["user_id"], current_ts=t_after
        )
        u2 = self.store.bind_email(user_id=u["user_id"], email="alice2@example.com", code=code_rebind, current_ts=t_after)
        self.assertEqual(u2["email"], "alice2@example.com")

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
        # First change succeeds
        self.store.change_password(
            user_id=u["user_id"], current_password="password1", new_password="password2", current_ts=t0 + 10
        )
        # Second change within 7 days rejected
        with self.assertRaises(ac.CooldownError):
            self.store.change_password(
                user_id=u["user_id"],
                current_password="password2",
                new_password="password3",
                current_ts=t0 + 10 + 6 * 86400,
            )
        # After 7 days succeeds
        self.store.change_password(
            user_id=u["user_id"],
            current_password="password2",
            new_password="password3",
            current_ts=t0 + 10 + 7 * 86400 + 1,
        )
        self.assertEqual(self.store.verify_login("Bob", "password3")["user_id"], u["user_id"])

        # Email password reset revokes active sessions
        tok = self.store.create_session(u["user_id"], current_ts=t0 + 8 * 86400)
        r_code = self.store.create_email_code(
            email="bob@example.com", purpose="reset_password", user_id=u["user_id"], current_ts=t0 + 8 * 86400
        )
        self.store.reset_password_with_email(
            email="bob@example.com", code=r_code, new_password="password4", current_ts=t0 + 8 * 86400 + 5
        )
        self.assertIsNone(self.store.get_user_by_session(tok, current_ts=t0 + 8 * 86400 + 10))
        self.assertEqual(self.store.verify_login("Bob", "password4")["user_id"], u["user_id"])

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
        subj, html_b, txt = ac.render_verification_email("123456", nickname="ZZY", purpose="bind_signup")
        for body in (html_b, txt):
            self.assertIn("你好", body)
            self.assertIn("欢迎注册", body)
            self.assertIn("123456", body)
            self.assertIn("30 分钟", body)
            self.assertIn("忽略", body)
        self.assertIn("OpenCELST", subj)

        w_subj, w_html, w_txt = ac.render_welcome_email("ZZY", "12345678")
        self.assertIn("ZZY", w_subj)
        for body in (w_html, w_txt):
            self.assertIn("ZZY", body)
            self.assertIn("12345678", body)
            self.assertIn("开源的非营利性非公益项目", body)
            self.assertIn("广东英语听说高效备考", body)
            self.assertIn("反馈", body)
            self.assertIn("Evander Y.Zhao", body)
            self.assertNotIn("Evander Zhao", body)
            self.assertNotIn("Lucien Zhao", body)
            self.assertIn("Kevin Lin", body)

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

    def test_clear_auth_cookies_uses_valid_starlette_kwargs(self) -> None:
        auth_src = (SERVER_DIR / "auth.py").read_text(encoding="utf-8")
        fn_start = auth_src.index("def _clear_auth_cookies(")
        fn_end = auth_src.index("\n\ndef ", fn_start)
        fn_body = auth_src[fn_start:fn_end]
        self.assertIn("response.delete_cookie(SESSION_COOKIE_NAME", fn_body)
        self.assertIn("response.delete_cookie(AUTH_HINT_COOKIE_NAME", fn_body)
        self.assertNotIn("max_age", fn_body)
        self.assertNotIn("expires", fn_body)


if __name__ == "__main__":
    unittest.main()
