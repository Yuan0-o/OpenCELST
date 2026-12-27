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
        cases = (
            ("bind_signup", "欢迎注册"),
            ("bind_account", "绑定"),
            ("reset_password", "重置"),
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
            self.assertIn("非营利性非公益", body)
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
            self.assertIn("Evander Y. Zhao、Kevin Lin", body)
            self.assertNotIn("Evander Y.Zhao", body)
            self.assertNotIn("Evander Zhao", body)
            self.assertNotIn("Lucien Zhao", body)
            self.assertIn("Kevin Lin", body)
            self.assertIn("OpenCELST 创始人", body)
            self.assertIn("OpenCELST, Shantou, Guangdong", body)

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
            ("reset_password", "重置你的账号密码", "重置登录密码", "管理账号安全", "可能有人正在尝试访问你的账号"),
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
                    "只需复制下方临时 6 位数字验证码",
                    "694572",
                    "30 分钟",
                    "账号信息",
                    action_label,
                    "Yuan123abc",
                    "10002026",
                    "yuan@example.com",
                    expected_when,
                    "移动端 · Google Chrome · Android",
                    "JP, Shibuya City",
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
            for purpose in ("bind_signup", "bind_account", "reset_password"):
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
                self.assertNotIn("oc-banner", html_b)

            # 2. 关闭 MAIL_CODE_IN_SUBJECT=0：使用保守主题，不含验证码和【】
            os.environ["MAIL_CODE_IN_SUBJECT"] = "0"
            expected_conservative = {
                "bind_signup": "完成 OpenCELST 注册 · 邮箱验证",
                "bind_account": "确认绑定 OpenCELST 邮箱",
                "reset_password": "重置你的 OpenCELST 密码",
            }
            for purpose, expected_subj in expected_conservative.items():
                subj, _, _ = ac.render_verification_email("694572", nickname="ZZY", purpose=purpose)
                self.assertEqual(subj, expected_subj)
                self.assertNotIn("694572", subj)
                self.assertNotIn("【", subj)
        finally:
            if old_flag is None:
                os.environ.pop("MAIL_CODE_IN_SUBJECT", None)
            else:
                os.environ["MAIL_CODE_IN_SUBJECT"] = old_flag

        # 3. 欢迎邮件：深色模式、去点击蓝框、无 SVG/script、体积 < 90KB、双人维护与创始人来信
        w_subj, w_html, w_txt = ac.render_welcome_email("ZZY", "12345678")
        self.assertEqual(w_subj, "欢迎加入 OpenCELST，ZZY！")
        self.assertLess(len(w_html.encode("utf-8")), 90 * 1024)
        self.assertNotIn("<svg", w_html.lower())
        self.assertNotIn("<script", w_html.lower())
        self.assertIn("@media (prefers-color-scheme: dark)", w_html)
        self.assertIn("[data-ogsc]", w_html)
        self.assertIn("-webkit-tap-highlight-color: transparent", w_html)
        self.assertIn("outline: none", w_html)
        self.assertIn("由两位独立开发者发起并持续维护", w_html)
        self.assertIn("由两位独立开发者发起并持续维护", w_txt)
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
                    self.assertEqual(im.size, (160, 160), f"Unexpected size for {fp}: {im.size}")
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
            self.assertEqual(len(manifest), 4)
            self.assertTrue((out_dir / "index.html").is_file())
            self.assertTrue((out_dir / "assets" / "logo@2x.png").is_file())
            self.assertTrue((out_dir / "assets" / "noise.png").is_file())
            self.assertTrue((out_dir / "assets" / "founder1.jpg").is_file())
            self.assertTrue((out_dir / "assets" / "founder2.jpg").is_file())
            welcome_light = (out_dir / "welcome.light.html").read_text(encoding="utf-8")
            self.assertIn("assets/founder1.jpg", welcome_light)
            self.assertIn("assets/founder2.jpg", welcome_light)
            self.assertNotIn("https://opencelst.cv/mail/founder1.jpg", welcome_light)
            self.assertNotIn("https://opencelst.cv/mail/founder2.jpg", welcome_light)
            for item in manifest:
                self.assertTrue((out_dir / item["light"]).is_file())
                self.assertTrue((out_dir / item["dark"]).is_file())
                self.assertTrue((out_dir / item["text"]).is_file())

    def test_summarize_device_from_ua(self) -> None:
        self.assertEqual(
            ac.summarize_device_from_ua(
                "Mozilla/5.0 (Linux; Android 14; Pixel 8) AppleWebKit/537.36 Chrome/126.0.0.0 Mobile Safari/537.36"
            ),
            "移动端 · Google Chrome · Android",
        )
        self.assertEqual(
            ac.summarize_device_from_ua(
                "Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) AppleWebKit/605.1.15 Version/18.0 Mobile/15E148 Safari/604.1"
            ),
            "移动端 · Safari · iOS",
        )
        self.assertEqual(
            ac.summarize_device_from_ua(
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/126.0.0.0 Safari/537.36 Edg/126.0.0.0"
            ),
            "桌面端 · Microsoft Edge · Windows",
        )
        self.assertEqual(
            ac.summarize_device_from_ua(
                "Mozilla/5.0 (Macintosh; Intel Mac OS X 14_5) AppleWebKit/537.36 Chrome/126.0.0.0 Safari/537.36"
            ),
            "桌面端 · Google Chrome · macOS",
        )
        self.assertEqual(ac.summarize_device_from_ua("Dart/3.5 (dart:io)"), "OpenCELST 客户端")
        self.assertEqual(ac.summarize_device_from_ua("OpenCELST/0.0.1"), "OpenCELST 客户端")
        self.assertEqual(ac.summarize_device_from_ua(""), "")

    def test_auth_send_email_code_passes_metadata(self) -> None:
        auth_src = (SERVER_DIR / "auth.py").read_text(encoding="utf-8")
        fn_start = auth_src.index("async def send_email_code(")
        fn_end = auth_src.index("\n\n@router.", fn_start)
        fn_body = auth_src[fn_start:fn_end]
        for kw in ("email=email", "user_id=target_uid", "ip=ip", "device=device", "location=location"):
            self.assertIn(kw, fn_body, msg=f"send_email_code missing {kw}")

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

        # 1. 新注册 ZZY / LZD（含小写）自动永久 Pro
        u_zzy = self.store.register_user(username="zzy", password="password1")
        u_lzd = self.store.register_user(username="LZD", password="password1")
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
            finally:
                migrated.close()

    def test_redeem_codes_single_use_stacking_expiry_and_revoke(self) -> None:
        t0 = 1_760_000_000
        u1 = self.store.register_user(username="Alice", password="password1", current_ts=t0)
        u2 = self.store.register_user(username="Bob", password="password1", current_ts=t0)

        c1, c2, c3 = self.store.create_redeem_codes(count=3, duration_days=30, note="test", current_ts=t0)
        self.assertRegex(c1["code"], r"^PRO-[A-Z2-9]{4}-[A-Z2-9]{4}-[A-Z2-9]{4}$")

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

        # 无效兑换码拒绝
        with self.assertRaises(ac.AuthError):
            self.store.redeem_pro_code(user_id=u2["user_id"], code="PRO-0000-0000-0000", current_ts=t_after_exp)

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

        # 升级 Pro 后无限次生卷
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
            codes = re.findall(r"PRO-[A-Z2-9]{4}-[A-Z2-9]{4}-[A-Z2-9]{4}", out)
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
            self.assertIn("限时 Pro", buf.getvalue())

            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                self.assertEqual(manage_pro.main(["--db", str(cli_db), "show-user", "--user", u["user_id"]]), 0)
            self.assertIn("限时 Pro", buf.getvalue())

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
            "LIMIT_OTP_EMAIL_60S.retry_after(email)",
            '"retry_after": wait_sec',
            "LIMIT_OTP_EMAIL_60S.release_last(email)",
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

        # Duplicate name rejected (case-insensitive)
        with self.assertRaises(ac.ConflictError):
            self.store.change_username(user_id=u1["user_id"], new_username="alice")

        # Same name rejected
        with self.assertRaises(ac.AuthError):
            self.store.change_username(user_id=u1["user_id"], new_username="ZZY")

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


if __name__ == "__main__":
    unittest.main()
