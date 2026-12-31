#!/usr/bin/env python3
"""Unit tests for server/manage_pro.py and server/tools/preview_emails.py."""
from __future__ import annotations

import io
import json
import os
import re
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

_ROOT = Path(__file__).resolve().parent.parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from server import auth_core as ac  # noqa: E402
from server import manage_pro as mp  # noqa: E402
from server.tools import preview_emails as pe  # noqa: E402


class ManageProCliTests(unittest.TestCase):
    def test_load_env_file_and_resolve_db_path_precedence(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            env_p = Path(td) / ".env"
            self.assertEqual(mp._load_env_file(env_p), {})
            env_p.write_text(
                "# comment\n\nFOO=\"bar\"\nBAZ='qux'\nNOEQ\n",
                encoding="utf-8",
            )
            self.assertEqual(mp._load_env_file(env_p), {"FOO": "bar", "BAZ": "qux"})

            self.assertEqual(mp._resolve_db_path("/tmp/explicit.db"), Path("/tmp/explicit.db"))
            with mock.patch.dict(os.environ, {"AUTH_DB_PATH": "/tmp/env.db"}, clear=True):
                self.assertEqual(mp._resolve_db_path(None), Path("/tmp/env.db"))
            with mock.patch.dict(os.environ, {"COMMUNITY_DATA_DIR": "/tmp/cdata"}, clear=True):
                with mock.patch.object(mp, "_load_env_file", return_value={}):
                    self.assertEqual(mp._resolve_db_path(None), Path("/tmp/cdata/accounts.db"))

    def test_cli_full_code_user_and_theme_workflows(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            db_path = Path(td) / "accounts.db"
            store = ac.AccountStore(db_path, secret="test-cli-secret")
            user = store.register_user(username="ProTester", password="password123")
            uid = str(user["user_id"])
            store.close()

            def run_cli(*args: str) -> tuple[int, str, str]:
                out, err = io.StringIO(), io.StringIO()
                with redirect_stdout(out), redirect_stderr(err):
                    rc = mp.main(["--db", str(db_path), *args])
                return rc, out.getvalue(), err.getvalue()

            # Generate 3 codes
            rc, out, _ = run_cli("generate", "--days", "30", "--count", "3", "--note", "测试批次")
            self.assertEqual(rc, 0)
            codes = re.findall(r"Premium-[A-Za-z0-9-]+", out)
            hashes = re.findall(r"hash=([a-f0-9]+)", out)
            self.assertEqual(len(codes), 3)
            self.assertEqual(len(hashes), 3)

            # List unused codes
            rc, out, _ = run_cli("list-codes", "--status", "unused")
            self.assertEqual(rc, 0)
            self.assertIn("共 3 条兑换码", out)

            # Revoke by plaintext and by hash prefix, then duplicate fails
            self.assertEqual(run_cli("revoke-code", codes[0])[0], 0)
            self.assertEqual(run_cli("revoke-code", hashes[1])[0], 0)
            self.assertEqual(run_cli("revoke-code", codes[0])[0], 1)
            self.assertEqual(run_cli("revoke-code", "Premium-NOPE-0000-0000")[0], 1)

            rc, out, _ = run_cli("list-codes", "--status", "revoked")
            self.assertEqual(rc, 0)
            self.assertIn("共 2 条兑换码", out)
            rc, out, _ = run_cli("list-codes", "--status", "redeemed")
            self.assertEqual(rc, 0)
            self.assertIn("暂无符合条件的兑换码", out)

            # Grant validation & lifecycle
            self.assertEqual(run_cli("grant", "--user", "ProTester")[0], 2)
            rc, out, _ = run_cli("grant", "--user", "ProTester", "--days", "15")
            self.assertEqual(rc, 0)
            self.assertIn("限时 Premium", out)
            rc, out, _ = run_cli("grant", "--user", uid, "--permanent")
            self.assertEqual(rc, 0)
            self.assertIn("永久 Premium", out)
            rc, out, _ = run_cli("grant", "--user", "ProTester", "--clear")
            self.assertEqual(rc, 0)
            self.assertIn("免费版", out)

            # show-user found / missing
            rc, out, _ = run_cli("show-user", "--user", "ProTester")
            self.assertEqual(rc, 0)
            self.assertIn(uid, out)
            self.assertEqual(run_cli("show-user", "--user", "GhostUser")[0], 1)

            # reset-email-bind found / missing
            rc, out, _ = run_cli("reset-email-bind", "--user", "ProTester", "--count", "0")
            self.assertEqual(rc, 0)
            self.assertIn("邮箱换绑次数：0", out)
            self.assertEqual(run_cli("reset-email-bind", "--user", "GhostUser")[0], 1)

            # set-theme / clear-theme with isolated FEATURED_THEME_FILE
            theme_dst = Path(td) / "featured_theme.json"
            good_src = Path(td) / "theme_ok.json"
            good_src.write_text(json.dumps({"id": "fireworks"}), encoding="utf-8")
            bad_src = Path(td) / "theme_arr.json"
            bad_src.write_text(json.dumps(["not", "dict"]), encoding="utf-8")
            with mock.patch.dict(os.environ, {"FEATURED_THEME_FILE": str(theme_dst)}):
                self.assertEqual(run_cli("clear-theme")[0], 0)
                self.assertEqual(run_cli("set-theme", "--file", str(Path(td) / "missing.json"))[0], 1)
                self.assertEqual(run_cli("set-theme", "--file", str(bad_src))[0], 1)
                self.assertEqual(run_cli("set-theme", "--file", str(good_src))[0], 0)
                self.assertTrue(theme_dst.is_file())
                self.assertEqual(json.loads(theme_dst.read_text(encoding="utf-8")), {"id": "fireworks"})
                self.assertEqual(run_cli("clear-theme")[0], 0)
                self.assertFalse(theme_dst.exists())


class PreviewEmailsTests(unittest.TestCase):
    def test_force_dark_and_rewrite_assets(self) -> None:
        raw = (
            '<meta name="color-scheme" content="light dark">'
            "<style>@media (prefers-color-scheme: dark){body{background:#000}}</style>"
            f'<img src="{ac._mail_asset_base()}/logo@2x.png">'
        )
        local = pe._rewrite_assets_for_local(raw)
        self.assertIn('src="assets/logo@2x.png"', local)
        dark = pe._force_dark_html(local)
        self.assertIn('<meta name="color-scheme" content="dark">', dark)
        self.assertIn("@media all", dark)
        self.assertNotIn("prefers-color-scheme: dark", dark)

    def test_generate_previews_outputs_all_slugs_and_index(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            out_dir = Path(td) / "preview"
            manifest = pe.generate_previews(out_dir, local_assets=True)
            self.assertEqual(len(manifest), 18)
            index_file = out_dir / "index.html"
            self.assertTrue(index_file.is_file())
            index_html = index_file.read_text(encoding="utf-8")
            self.assertIn("-webkit-tap-highlight-color: transparent", index_html)
            for item in manifest:
                for key in ("light", "dark", "text"):
                    p = out_dir / item[key]
                    self.assertTrue(p.is_file(), msg=f"missing {p}")
                    self.assertGreater(p.stat().st_size, 0, msg=f"empty {p}")
                self.assertIn(item["light"], index_html)
                self.assertIn(item["dark"], index_html)
            self.assertTrue((out_dir / "account_banned.light.html").is_file())
            self.assertTrue((out_dir / "account_unbanned.light.html").is_file())
            # Copied local assets
            self.assertTrue((out_dir / "assets" / "logo@2x.png").is_file())

    def test_manage_pro_reusable_and_ban_blacklist_cli(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            db_path = Path(td) / "cli.db"
            s = ac.AccountStore(db_path, secret="cli-test")
            s.register_user(username="CliBanUser", password="password1")
            s.close()

            with redirect_stdout(io.StringIO()) as buf:
                rc = mp.main(["--db", str(db_path), "generate", "--days", "7", "--reusable", "--max-uses", "2"])
            self.assertEqual(rc, 0)
            self.assertIn("可重复/最多 2 人", buf.getvalue())
            self.assertIn("可叠加", buf.getvalue())

            # Passing --max-uses 10 without --reusable auto-enables multi-account mode
            with redirect_stdout(io.StringIO()) as buf:
                rc = mp.main(["--db", str(db_path), "generate", "--days", "30", "--max-uses", "10"])
            self.assertEqual(rc, 0)
            gen10_out = buf.getvalue()
            self.assertIn("可重复/最多 10 人/每号限1次", gen10_out)
            code10 = re.search(r"Premium-[A-Za-z0-9-]+", gen10_out).group(0)  # type: ignore[union-attr]

            # show-code before redemption
            with redirect_stdout(io.StringIO()) as buf:
                rc = mp.main(["--db", str(db_path), "show-code", code10])
            self.assertEqual(rc, 0)
            self.assertIn("已用 0 / 上限 10（剩余 10）", buf.getvalue())
            self.assertIn("暂无兑换记录", buf.getvalue())

            # Redeem once and verify show-code + set-code-uses validation
            s = ac.AccountStore(db_path, secret="cli-test")
            otp = s.create_email_code(email="cli10@example.com", purpose="bind_signup", current_ts=1_760_000_000)
            u10 = s.register_user(
                username="CliTenOne",
                password="password1",
                email="cli10@example.com",
                email_code=otp,
                current_ts=1_760_000_000,
            )
            s.redeem_pro_code(user_id=u10["user_id"], code=code10, current_ts=1_760_000_010)
            s.close()

            with redirect_stdout(io.StringIO()) as buf:
                rc = mp.main(["--db", str(db_path), "show-code", code10])
            self.assertEqual(rc, 0)
            show_out = buf.getvalue()
            self.assertIn("已用 1 / 上限 10（剩余 9）", show_out)
            self.assertIn("CliTenOne", show_out)

            # set-code-uses update, seal to 1, and reject negative / < use_count
            with redirect_stdout(io.StringIO()) as buf:
                rc = mp.main(["--db", str(db_path), "set-code-uses", code10, "--max-uses", "15"])
            self.assertEqual(rc, 0)
            self.assertIn("已用 1 / 上限 15（剩余 14）", buf.getvalue())

            with redirect_stdout(io.StringIO()) as buf:
                rc = mp.main(["--db", str(db_path), "set-code-uses", code10, "--max-uses", "1"])
            self.assertEqual(rc, 0)
            self.assertIn("状态：redeemed", buf.getvalue())
            self.assertIn("已用 1 / 上限 1（剩余 0）", buf.getvalue())

            with redirect_stderr(io.StringIO()):
                self.assertEqual(mp.main(["--db", str(db_path), "set-code-uses", code10, "--max-uses", "-1"]), 1)

            # Test rejecting shrinking below actual used count (2 users redeemed -> max_uses=1 fails)
            s = ac.AccountStore(db_path, secret="cli-test")
            s.update_redeem_code_max_uses(code10, max_uses=5, current_ts=1_760_000_020)
            otp2 = s.create_email_code(email="cli10b@example.com", purpose="bind_signup", current_ts=1_760_000_020)
            u10b = s.register_user(
                username="CliTenTwo",
                password="password1",
                email="cli10b@example.com",
                email_code=otp2,
                current_ts=1_760_000_020,
            )
            s.redeem_pro_code(user_id=u10b["user_id"], code=code10, current_ts=1_760_000_025)
            s.close()
            with redirect_stderr(io.StringIO()) as err_buf:
                self.assertEqual(mp.main(["--db", str(db_path), "set-code-uses", code10, "--max-uses", "1"]), 1)
            self.assertIn("不能小于已使用次数", err_buf.getvalue())

            with redirect_stdout(io.StringIO()) as buf:
                rc = mp.main(["--db", str(db_path), "generate", "--days", "15", "--non-stackable", "--note", "特价不可叠加"])
            self.assertEqual(rc, 0)
            self.assertIn("不可叠加", buf.getvalue())

            with redirect_stdout(io.StringIO()) as buf:
                rc = mp.main(["--db", str(db_path), "list-codes", "--status", "unused"])
            self.assertEqual(rc, 0)
            self.assertIn("[不可叠加]", buf.getvalue())

            # grant stacks by default and resets from current time with --no-stack
            s = ac.AccountStore(db_path, secret="cli-test")
            s.set_user_pro(identifier="CliBanUser", add_days=30, current_ts=1_760_000_000)
            before_exp = int(s.find_user_by_identifier("CliBanUser")["pro_expires_at"])
            s.close()
            with mock.patch.object(ac, "now_ts", return_value=1_760_000_100):
                with redirect_stdout(io.StringIO()) as buf:
                    rc = mp.main(["--db", str(db_path), "grant", "--user", "CliBanUser", "--days", "10"])
                self.assertEqual(rc, 0)
            s = ac.AccountStore(db_path, secret="cli-test")
            stacked_exp = int(s.find_user_by_identifier("CliBanUser")["pro_expires_at"])
            s.close()
            self.assertEqual(stacked_exp, before_exp + 10 * 86400)
            with mock.patch.object(ac, "now_ts", return_value=1_760_000_200):
                with redirect_stdout(io.StringIO()) as buf:
                    rc = mp.main(["--db", str(db_path), "grant", "--user", "CliBanUser", "--days", "5", "--no-stack"])
                self.assertEqual(rc, 0)
            s = ac.AccountStore(db_path, secret="cli-test")
            reset_exp = int(s.find_user_by_identifier("CliBanUser")["pro_expires_at"])
            s.close()
            self.assertEqual(reset_exp, 1_760_000_200 + 5 * 86400)

            with redirect_stdout(io.StringIO()) as buf:
                rc = mp.main(["--db", str(db_path), "ban", "--user", "CliBanUser", "--reason", "spam", "--ip", "198.51.100.20"])
            self.assertEqual(rc, 0)
            self.assertIn("已封禁用户", buf.getvalue())

            with redirect_stdout(io.StringIO()) as buf:
                rc = mp.main(["--db", str(db_path), "blacklist-ip", "--ip", "203.0.113.99", "--reason", "bot"])
            self.assertEqual(rc, 0)
            with redirect_stdout(io.StringIO()) as buf:
                rc = mp.main(["--db", str(db_path), "blacklist-email", "--email", "bad@example.com", "--reason", "abuse"])
            self.assertEqual(rc, 0)

            with redirect_stdout(io.StringIO()) as buf:
                rc = mp.main(["--db", str(db_path), "list-bans"])
            self.assertEqual(rc, 0)
            out = buf.getvalue()
            self.assertIn("CliBanUser", out)
            self.assertIn("bad@example.com", out)

            self.assertEqual(mp.main(["--db", str(db_path), "unban", "--user", "CliBanUser"]), 0)
            self.assertEqual(mp.main(["--db", str(db_path), "unblacklist-ip", "--ip", "203.0.113.99"]), 0)
            self.assertEqual(mp.main(["--db", str(db_path), "unblacklist-email", "--email", "bad@example.com"]), 0)

            with redirect_stdout(io.StringIO()) as buf:
                rc = mp.main(["--db", str(db_path), "whitelist-ip", "--ip", "203.0.113.55", "--note", "school"])
            self.assertEqual(rc, 0)
            with redirect_stdout(io.StringIO()) as buf:
                rc = mp.main(["--db", str(db_path), "whitelist-email", "--email", "good@example.com", "--note", "verified"])
            self.assertEqual(rc, 0)
            with redirect_stdout(io.StringIO()) as buf:
                rc = mp.main(["--db", str(db_path), "whitelist-user", "--user", "CliBanUser", "--note", "travel"])
            self.assertEqual(rc, 0)
            with redirect_stdout(io.StringIO()) as buf:
                rc = mp.main(["--db", str(db_path), "list-whitelist"])
            self.assertEqual(rc, 0)
            wl_out = buf.getvalue()
            self.assertIn("CliBanUser", wl_out)
            self.assertIn("good@example.com", wl_out)
            self.assertIn("school", wl_out)
            self.assertEqual(mp.main(["--db", str(db_path), "unwhitelist-user", "--user", "CliBanUser"]), 0)
            self.assertEqual(mp.main(["--db", str(db_path), "unwhitelist-ip", "--ip", "203.0.113.55"]), 0)
            self.assertEqual(mp.main(["--db", str(db_path), "unwhitelist-email", "--email", "good@example.com"]), 0)

    def test_load_runtime_env_precedence(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            vault = Path(td) / "secrets.env"
            local_env = Path(td) / ".env"
            vault.write_text("A=vault\nB=vault\nC=vault\n", encoding="utf-8")
            local_env.write_text("B=local\nC=local\n", encoding="utf-8")
            with mock.patch.object(mp, "DEFAULT_VAULT_ENV_PATH", vault), \
                 mock.patch.object(mp, "SERVER_DIR", Path(td)), \
                 mock.patch.dict(os.environ, {"C": "proc", "D": ""}, clear=True):
                merged = mp._load_runtime_env()
            self.assertEqual(merged.get("A"), "vault")
            self.assertEqual(merged.get("B"), "local")
            self.assertEqual(merged.get("C"), "proc")
            self.assertNotIn("D", merged)

    def test_manage_pro_unban_and_ban_auto_email_behavior(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            db_path = Path(td) / "mail_cli.db"
            s = ac.AccountStore(db_path, secret="cli-mail-test")
            t0 = 1_760_000_000
            otp = s.create_email_code(email="auto@example.com", purpose="bind_signup", current_ts=t0)
            u = s.register_user(
                username="MailBanUser",
                password="password1",
                email="auto@example.com",
                email_code=otp,
                current_ts=t0,
            )
            uid = str(u["user_id"])
            s.register_user(username="NoMailUser", password="password1", current_ts=t0)
            s.close()

            def run_cli(*args: str) -> tuple[int, str, str]:
                out, err = io.StringIO(), io.StringIO()
                with redirect_stdout(out), redirect_stderr(err):
                    rc = mp.main(["--db", str(db_path), *args])
                return rc, out.getvalue(), err.getvalue()

            # 1. ban auto-sends notification email via mail_router.send_email with runtime env
            fake_env = {"BREVO_API_KEY": "bk-test"}
            captured: list[tuple[str, str, str, str, str | None, dict | None]] = []

            async def _fake_router_send(to_email, subject, html_body, text_body, *, env=None, sender=None, **_kw):
                captured.append((to_email, subject, html_body, text_body, sender, dict(env) if env else None))
                return True

            with mock.patch("server.mail_router.send_email", new=_fake_router_send), \
                 mock.patch.object(mp, "_load_runtime_env", return_value=fake_env):
                rc, out, err = run_cli("ban", "--user", "MailBanUser", "--reason", "测试封禁")
            self.assertEqual(rc, 0)
            self.assertEqual(err, "")
            self.assertIn("已自动发送封禁通知邮件至：auto@example.com", out)
            self.assertEqual(len(captured), 1)
            self.assertEqual(captured[0][0], "auto@example.com")
            self.assertIn(uid, captured[0][1])
            self.assertEqual(captured[0][4], "noreply")
            self.assertEqual(captured[0][5], fake_env)

            # 2. re-banning already banned user skips duplicate email
            with mock.patch.object(mp, "_send_account_email_sync", return_value=True) as m_send:
                rc, out, _ = run_cli("ban", "--user", "MailBanUser", "--reason", "重复封禁")
            self.assertEqual(rc, 0)
            self.assertIn("此前已处于封禁状态", out)
            m_send.assert_not_called()

            # 3. unban with --no-email skips sending
            with mock.patch.object(mp, "_send_account_email_sync", return_value=True) as m_send:
                rc, out, _ = run_cli("unban", "--user", "MailBanUser", "--no-email")
            self.assertEqual(rc, 0)
            self.assertIn("--no-email", out)
            m_send.assert_not_called()

            # 4. unbanning an active (not banned) user skips sending
            with mock.patch.object(mp, "_send_account_email_sync", return_value=True) as m_send:
                rc, out, _ = run_cli("unban", "--user", "MailBanUser")
            self.assertEqual(rc, 0)
            self.assertIn("未处于封禁状态", out)
            m_send.assert_not_called()

            # 5. ban with --no-email then unban auto-sends unban email via mail_router.send_email
            captured.clear()
            with mock.patch.object(mp, "_send_account_email_sync", return_value=True) as m_send:
                rc, out, _ = run_cli("ban", "--user", "MailBanUser", "--reason", "再次封禁", "--no-email")
            self.assertEqual(rc, 0)
            self.assertIn("--no-email", out)
            m_send.assert_not_called()

            with mock.patch("server.mail_router.send_email", new=_fake_router_send), \
                 mock.patch.object(mp, "_load_runtime_env", return_value=fake_env):
                rc, out, err = run_cli("unban", "--user", "MailBanUser")
            self.assertEqual(rc, 0)
            self.assertEqual(err, "")
            self.assertIn("已自动发送解封通知邮件至：auto@example.com", out)
            self.assertEqual(len(captured), 1)
            self.assertEqual(captured[0][0], "auto@example.com")
            self.assertIn("申诉已通过", captured[0][1])
            self.assertIn(uid, captured[0][1])
            self.assertIn("https://app.opencelst.cv/login", captured[0][2])
            self.assertIn("https://app.opencelst.cv/login", captured[0][3])
            self.assertEqual(captured[0][4], "noreply")
            self.assertEqual(captured[0][5], fake_env)

            # 6. mail failure prints stderr warning while still returning exit code 0
            with mock.patch.object(mp, "_send_account_email_sync", return_value=True):
                self.assertEqual(run_cli("ban", "--user", "MailBanUser", "--reason", "失败测试")[0], 0)
            with mock.patch.object(mp, "_send_account_email_sync", return_value=False):
                rc, out, err = run_cli("unban", "--user", "MailBanUser")
            self.assertEqual(rc, 0)
            self.assertIn("已解封用户", out)
            self.assertIn("解封通知邮件发送失败", err)

            # 7. user without email skips sending gracefully
            with mock.patch.object(mp, "_send_account_email_sync", return_value=True) as m_send:
                self.assertEqual(run_cli("ban", "--user", "NoMailUser", "--reason", "no email")[0], 0)
                rc, out, _ = run_cli("unban", "--user", "NoMailUser")
            self.assertEqual(rc, 0)
            self.assertIn("未绑定邮箱", out)
            m_send.assert_not_called()

    def test_builtin_spark_access_policy_and_cli(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            db_path = Path(td) / "accounts.db"
            s = ac.AccountStore(db_path, secret="spark-policy-secret")
            t0 = 1_760_000_000
            u1 = s.register_user(username="SparkAlpha", password="password1", current_ts=t0)
            u2 = s.register_user(username="SparkBeta", password="password1", current_ts=t0)
            u1_id, u2_id = str(u1["user_id"]), str(u2["user_id"])

            # Default open mode: both users can use built-in Spark
            self.assertFalse(s.is_builtin_spark_restricted())
            self.assertTrue(s.can_user_use_builtin_spark(u1_id))
            self.assertTrue(s.can_user_use_builtin_spark(u2_id))
            pub1 = s.public_user_dict(s.get_user_row(u1_id))  # type: ignore[arg-type]
            self.assertTrue(pub1["builtin_spark_enabled"])
            self.assertIsNone(pub1["builtin_spark_override"])
            self.assertFalse(pub1["builtin_spark_restricted"])

            def run_cli(*args: str) -> tuple[int, str, str]:
                out, err = io.StringIO(), io.StringIO()
                with redirect_stdout(out), redirect_stderr(err):
                    rc = mp.main(["--db", str(db_path), *args])
                return rc, out.getvalue(), err.getvalue()

            # Deny SparkBeta in open mode
            rc, out, _ = run_cli("spark-access", "--user", "SparkBeta", "--off")
            self.assertEqual(rc, 0)
            self.assertIn("禁止使用", out)
            self.assertTrue(s.can_user_use_builtin_spark(u1_id))
            self.assertFalse(s.can_user_use_builtin_spark(u2_id))

            # Switch to restricted mode: only explicitly enabled users allowed
            rc, out, _ = run_cli("spark-policy", "--restrict")
            self.assertEqual(rc, 0)
            self.assertIn("仅限白名单用户可用", out)
            self.assertTrue(s.is_builtin_spark_restricted())
            self.assertFalse(s.can_user_use_builtin_spark(u1_id))
            self.assertFalse(s.can_user_use_builtin_spark(u2_id))
            with self.assertRaises(ac.BuiltinSparkAccessDeniedError):
                s.require_builtin_spark_access(u1_id)

            # Allow SparkAlpha explicitly
            rc, out, _ = run_cli("spark-access", "--user", u1_id, "--on")
            self.assertEqual(rc, 0)
            self.assertIn("允许使用", out)
            self.assertTrue(s.can_user_use_builtin_spark(u1_id))
            self.assertFalse(s.can_user_use_builtin_spark(u2_id))

            # list-spark-users and show-user report status accurately
            rc, out, _ = run_cli("list-spark-users")
            self.assertEqual(rc, 0)
            self.assertIn("SparkAlpha", out)
            self.assertIn("SparkBeta", out)
            rc, out, _ = run_cli("show-user", "--user", "SparkAlpha")
            self.assertEqual(rc, 0)
            self.assertIn("内置 Spark：允许（已单独开启）", out)

            # Re-open globally: SparkBeta remains explicitly denied, resetting restores open
            rc, out, _ = run_cli("spark-policy", "--open")
            self.assertEqual(rc, 0)
            self.assertIn("默认全员开放", out)
            self.assertFalse(s.can_user_use_builtin_spark(u2_id))
            rc, out, _ = run_cli("spark-access", "--user", "SparkBeta", "--default")
            self.assertEqual(rc, 0)
            self.assertTrue(s.can_user_use_builtin_spark(u2_id))
            s.close()

    def test_builtin_spark_admin_api_and_endpoint_enforcement(self) -> None:
        try:
            from fastapi import FastAPI
            from fastapi.testclient import TestClient
        except ImportError:
            self.skipTest("fastapi not installed")
        from server import auth as srv_auth

        with tempfile.TemporaryDirectory() as td:
            db_path = Path(td) / "accounts.db"
            prev_store = srv_auth._STORE
            srv_auth._STORE = ac.AccountStore(db_path, secret="api-spark-secret")
            try:
                u = srv_auth._STORE.register_user(username="ApiSparkUser", password="password1")
                uid = str(u["user_id"])
                app = FastAPI()
                app.include_router(srv_auth.router)
                client = TestClient(app)

                with mock.patch.dict(os.environ, {}, clear=False):
                    os.environ.pop("ACCOUNT_ADMIN_TOKEN", None)
                    os.environ.pop("ADMIN_TOKEN", None)
                    self.assertEqual(client.get("/api/admin/spark/policy").status_code, 503)

                with mock.patch.dict(os.environ, {"ACCOUNT_ADMIN_TOKEN": "adm-tok"}, clear=False):
                    self.assertEqual(client.get("/api/admin/spark/policy").status_code, 401)
                    headers = {"X-Admin-Token": "adm-tok"}
                    r_get = client.get("/api/admin/spark/policy", headers=headers)
                    self.assertEqual(r_get.status_code, 200)
                    self.assertFalse(r_get.json()["restricted"])

                    r_put = client.put(
                        "/api/admin/spark/policy",
                        headers=headers,
                        json={"restricted": True},
                    )
                    self.assertEqual(r_put.status_code, 200)
                    self.assertTrue(r_put.json()["restricted"])
                    self.assertFalse(srv_auth._STORE.can_user_use_builtin_spark(uid))

                    r_acc = client.post(
                        "/api/admin/account/spark-access",
                        headers=headers,
                        json={"user": "ApiSparkUser", "enabled": True},
                    )
                    self.assertEqual(r_acc.status_code, 200)
                    self.assertTrue(r_acc.json()["builtin_spark_enabled"])
                    self.assertTrue(r_acc.json()["builtin_spark_override"])

                    r_mode = client.put(
                        "/api/admin/account/spark-access",
                        headers=headers,
                        json={"user": uid, "mode": "off"},
                    )
                    self.assertEqual(r_mode.status_code, 200)
                    self.assertFalse(r_mode.json()["builtin_spark_enabled"])
                    self.assertFalse(r_mode.json()["builtin_spark_override"])
            finally:
                srv_auth._STORE.close()
                srv_auth._STORE = prev_store

    def test_new_manage_pro_cli_subcommands(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            db_path = Path(td) / "cli_ext.db"
            s = ac.AccountStore(db_path, secret="cli-ext-sec")
            u = s.register_user(username="CliExtUser", password="password1")
            uid = str(u["user_id"])
            s.create_session(uid)
            s.close()

            def run_cli(*args: str) -> tuple[int, str, str]:
                out, err = io.StringIO(), io.StringIO()
                with redirect_stdout(out), redirect_stderr(err):
                    rc = mp.main(["--db", str(db_path), *args])
                return rc, out.getvalue(), err.getvalue()

            rc, out, _ = run_cli("list-users", "--q", "CliExt")
            self.assertEqual(rc, 0)
            self.assertIn("CliExtUser", out)

            rc, out, _ = run_cli("revoke-sessions", "--user", uid, "--reason", "admin_reset")
            self.assertEqual(rc, 0)
            self.assertIn("1 个会话", out)

            rc, out, _ = run_cli("blacklist-email-domain", "--domain", "spam.example", "--reason", "bad")
            self.assertEqual(rc, 0)
            rc, out, _ = run_cli("whitelist-email-domain", "--domain", "spam.example", "--note", "ok")
            self.assertEqual(rc, 0)
            rc, out, _ = run_cli("blacklist-asn", "--asn", "AS64512", "--reason", "proxy")
            self.assertEqual(rc, 0)
            rc, out, _ = run_cli("whitelist-asn", "--asn", "64512", "--note", "ok")
            self.assertEqual(rc, 0)
            rc, out, _ = run_cli("list-whitelist")
            self.assertEqual(rc, 0)
            self.assertIn("spam.example", out)
            self.assertIn("AS64512", out)

            rc, out, _ = run_cli("ban", "--user", uid, "--reason", "test", "--no-email")
            self.assertEqual(rc, 0)
            rc, out, _ = run_cli("whitelist-user", "--user", uid, "--note", "restore", "--unban")
            self.assertEqual(rc, 0)
            self.assertIn("并已同步解封", out)

            rc, out, _ = run_cli("security-policy", "--ip-jump-enabled", "off", "--ip-jump-limit", "9")
            self.assertEqual(rc, 0)
            self.assertIn('"ip_jump_ban_enabled": false', out)
            rc, out, _ = run_cli("security-policy", "--reset")
            self.assertEqual(rc, 0)
            self.assertIn('"has_overrides": false', out)

            rc, out, _ = run_cli("audit-log", "--limit", "10")
            self.assertEqual(rc, 0)
            self.assertIn("security_policy_reset", out)

            rc, out, _ = run_cli("purge-orphans")
            self.assertEqual(rc, 0)
            self.assertIn("sessions_expired", out)

            cf_file = Path(td) / "cf_ips.json"
            rc, out, _ = run_cli("set-cf-ips", "--file", str(cf_file), "--disable", "--ips", "104.16.132.229")
            self.assertEqual(rc, 0)
            self.assertIn('"enabled": false', out)
            rc, out, _ = run_cli("show-cf-ips", "--file", str(cf_file))
            self.assertEqual(rc, 0)
            self.assertIn('"enabled": false', out)
            rc, out, _ = run_cli("reset-cf-ips", "--file", str(cf_file))
            self.assertEqual(rc, 0)


if __name__ == "__main__":
    unittest.main()
