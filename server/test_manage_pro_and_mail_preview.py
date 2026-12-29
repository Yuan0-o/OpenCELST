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
            self.assertEqual(len(manifest), 16)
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


if __name__ == "__main__":
    unittest.main()
