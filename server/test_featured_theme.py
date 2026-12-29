"""Unit tests for backend-configurable featured theme label, env overrides, upsert, CLI, and admin API."""
from __future__ import annotations

import copy
import io
import json
import os
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

from server import featured_theme_core as core
from server import manage_pro as mp


class FeaturedThemeBackendTests(unittest.TestCase):
    def _clean_env(self, theme_file: Path) -> dict[str, str]:
        env = {
            k: v
            for k, v in os.environ.items()
            if k
            not in (
                "FEATURED_THEME_JSON",
                "FEATURED_THEME_NAME",
                "FEATURED_THEME_LABEL",
                "THEME_ADMIN_TOKEN",
                "ANNOUNCEMENT_ADMIN_TOKEN",
                "ADMIN_TOKEN",
            )
        }
        env["FEATURED_THEME_FILE"] = str(theme_file)
        return env

    def test_default_theme_and_env_overrides_do_not_mutate_default(self) -> None:
        baseline = copy.deepcopy(core.DEFAULT_FEATURED_THEME)
        with tempfile.TemporaryDirectory() as td:
            theme_file = Path(td) / "featured_theme.json"
            with mock.patch.dict(os.environ, self._clean_env(theme_file), clear=True):
                theme = core.load_featured_theme()
                self.assertIsNotNone(theme)
                self.assertEqual(theme["name"], "元旦限定")

                os.environ["FEATURED_THEME_NAME"] = "春节限定"
                os.environ["FEATURED_THEME_LABEL"] = "新春限定"
                overridden = core.load_featured_theme()
                self.assertIsNotNone(overridden)
                self.assertEqual(overridden["name"], "春节限定")
                self.assertEqual(overridden["label"], "新春限定")

        self.assertEqual(core.DEFAULT_FEATURED_THEME, baseline)

    def test_upsert_disable_clear_and_label_reset(self) -> None:
        default_ver = core.DEFAULT_FEATURED_THEME["version"]
        with tempfile.TemporaryDirectory() as td:
            theme_file = Path(td) / "featured_theme.json"
            with mock.patch.dict(os.environ, self._clean_env(theme_file), clear=True):
                # Set explicit label first
                res = core.upsert_featured_theme({"name": "旧主题名", "label": "旧标签"})
                self.assertIsNotNone(res)
                self.assertEqual(res["name"], "旧主题名")
                self.assertEqual(res["label"], "旧标签")
                self.assertEqual(res["version"], default_ver + 1)

                # Updating name without label clears stale label and bumps version
                updated = core.upsert_featured_theme({"name": "春节限定"})
                self.assertIsNotNone(updated)
                self.assertEqual(updated["name"], "春节限定")
                self.assertNotIn("label", updated)
                self.assertEqual(updated["version"], default_ver + 2)
                self.assertEqual(core.load_featured_theme()["name"], "春节限定")

                # Disable theme
                self.assertIsNone(core.upsert_featured_theme({"active": False}))
                self.assertIsNone(core.load_featured_theme())

                # Clear override restores default 元旦限定
                cleared, path = core.clear_featured_theme_file()
                self.assertTrue(cleared)
                self.assertEqual(path, theme_file)
                self.assertEqual(core.load_featured_theme()["name"], "元旦限定")

                # Second clear is a no-op
                cleared2, _ = core.clear_featured_theme_file()
                self.assertFalse(cleared2)

    def test_manage_pro_cli_theme_patch_show_and_clear(self) -> None:
        default_ver = core.DEFAULT_FEATURED_THEME["version"]

        def run_cli(*argv: str) -> tuple[int, str, str]:
            out = io.StringIO()
            err = io.StringIO()
            with redirect_stdout(out), redirect_stderr(err):
                rc = mp.main(list(argv))
            return rc, out.getvalue(), err.getvalue()

        with tempfile.TemporaryDirectory() as td:
            theme_file = Path(td) / "featured_theme.json"
            with mock.patch.dict(os.environ, self._clean_env(theme_file), clear=True):
                # Calling set-theme without --file or patch flags fails cleanly
                rc, _, _ = run_cli("set-theme")
                self.assertEqual(rc, 1)

                # Patch theme label + name via CLI
                rc, _, _ = run_cli("set-theme", "--name", "中秋限定主题", "--label", "中秋限定")
                self.assertEqual(rc, 0)
                self.assertTrue(theme_file.is_file())
                saved = json.loads(theme_file.read_text(encoding="utf-8"))
                self.assertEqual(saved["name"], "中秋限定主题")
                self.assertEqual(saved["label"], "中秋限定")
                self.assertEqual(saved["version"], default_ver + 1)

                # Patching --name alone clears stale label
                rc, _, _ = run_cli("set-theme", "--name", "中秋限定")
                self.assertEqual(rc, 0)
                saved2 = json.loads(theme_file.read_text(encoding="utf-8"))
                self.assertEqual(saved2["name"], "中秋限定")
                self.assertNotIn("label", saved2)
                self.assertEqual(saved2["version"], default_ver + 2)

                # show-theme prints effective theme
                rc, out, _ = run_cli("show-theme")
                self.assertEqual(rc, 0)
                self.assertEqual(json.loads(out)["name"], "中秋限定")

                # --disable turns theme off
                rc, _, _ = run_cli("set-theme", "--disable")
                self.assertEqual(rc, 0)
                rc, out, _ = run_cli("show-theme")
                self.assertEqual(rc, 0)
                self.assertIsNone(json.loads(out))

                # clear-theme restores default
                rc, _, _ = run_cli("clear-theme")
                self.assertEqual(rc, 0)
                self.assertFalse(theme_file.exists())

                rc, out, _ = run_cli("show-theme")
                self.assertEqual(rc, 0)
                self.assertEqual(json.loads(out)["name"], "元旦限定")

    def test_public_and_admin_featured_theme_endpoints(self) -> None:
        try:
            from fastapi.testclient import TestClient
            from server import app as server_app
        except ImportError as exc:
            self.skipTest(f"fastapi/app runtime unavailable: {exc}")
        client = TestClient(server_app.app)

        with tempfile.TemporaryDirectory() as td:
            theme_file = Path(td) / "featured_theme.json"
            with mock.patch.dict(os.environ, self._clean_env(theme_file), clear=True):
                # Default public endpoint returns 元旦限定
                r_pub = client.get("/api/theme/featured")
                self.assertEqual(r_pub.status_code, 200)
                pub_body = r_pub.json()
                self.assertTrue(pub_body["ok"])
                self.assertEqual(pub_body["theme"]["name"], "元旦限定")
                default_ver = pub_body["theme"]["version"]

                # Fail closed (503) when no admin token is configured
                self.assertEqual(client.get("/api/admin/theme/featured").status_code, 503)

                os.environ["THEME_ADMIN_TOKEN"] = "secret-theme-tok"
                # 401 on missing / wrong token
                self.assertEqual(client.get("/api/admin/theme/featured").status_code, 401)
                self.assertEqual(
                    client.get(
                        "/api/admin/theme/featured",
                        headers={"X-Admin-Token": "wrong"},
                    ).status_code,
                    401,
                )

                headers = {"X-Admin-Token": "secret-theme-tok"}
                r_admin = client.get("/api/admin/theme/featured", headers=headers)
                self.assertEqual(r_admin.status_code, 200)
                self.assertFalse(r_admin.json()["has_override_file"])

                # Set explicit label first via PUT
                r_put = client.put(
                    "/api/admin/theme/featured",
                    headers=headers,
                    json={"name": "旧主题名", "label": "旧标签"},
                )
                self.assertEqual(r_put.status_code, 200)
                self.assertEqual(r_put.json()["theme"]["label"], "旧标签")
                self.assertEqual(r_put.json()["theme"]["version"], default_ver + 1)

                # Partial patch updating name clears stale label and bumps version
                r_post = client.post(
                    "/api/admin/theme/featured",
                    headers={"Authorization": "Bearer secret-theme-tok"},
                    json={"name": "春节限定"},
                )
                self.assertEqual(r_post.status_code, 200)
                updated = r_post.json()["theme"]
                self.assertEqual(updated["name"], "春节限定")
                self.assertNotIn("label", updated)
                self.assertEqual(updated["version"], default_ver + 2)

                r_pub2 = client.get("/api/theme/featured")
                self.assertEqual(r_pub2.status_code, 200)
                self.assertEqual(r_pub2.json()["theme"]["name"], "春节限定")

                # Disable theme
                r_off = client.put(
                    "/api/admin/theme/featured",
                    headers=headers,
                    json={"active": False},
                )
                self.assertEqual(r_off.status_code, 200)
                self.assertIsNone(r_off.json()["theme"])
                self.assertIsNone(client.get("/api/theme/featured").json()["theme"])

                # Clear override restores default 元旦限定
                r_del = client.delete("/api/admin/theme/featured", headers=headers)
                self.assertEqual(r_del.status_code, 200)
                self.assertTrue(r_del.json()["cleared"])
                self.assertEqual(r_del.json()["theme"]["name"], "元旦限定")

                # Reject invalid non-dict body
                r_bad = client.put(
                    "/api/admin/theme/featured",
                    headers=headers,
                    json=["bad"],
                )
                self.assertEqual(r_bad.status_code, 400)

                # Admin GET exposes built-in hot-switch presets
                r_admin2 = client.get("/api/admin/theme/featured", headers=headers)
                self.assertEqual(r_admin2.status_code, 200)
                preset_ids = {p["id"] for p in r_admin2.json()["presets"]}
                self.assertIn("winter_snow", preset_ids)
                self.assertIn("sakura_spring", preset_ids)
                self.assertIn("aurora_night", preset_ids)

                # Hot-switch preset + deep-merge light override + HTTPS background sanitization
                r_preset = client.put(
                    "/api/admin/theme/featured",
                    headers=headers,
                    json={
                        "preset": "winter_snow",
                        "light": {"accent": "#1E40AF"},
                        "background": {
                            "imageLightUrl": "https://cdn.opencelst.cv/bg/snow-light.webp",
                            "imageDarkUrl": "http://insecure.example/nope.webp",
                            "opacityLight": 0.45,
                        },
                    },
                )
                self.assertEqual(r_preset.status_code, 200)
                snow_theme = r_preset.json()["theme"]
                self.assertEqual(snow_theme["id"], "winter_snow")
                self.assertEqual(snow_theme["effects"], ["snow"])
                self.assertEqual(snow_theme["light"]["accent"], "#1E40AF")
                # Deep-merge preserves other keys from winter_snow preset
                self.assertEqual(snow_theme["light"]["canvasBg"], "#F4F7FC")
                self.assertEqual(snow_theme["background"]["imageLightUrl"], "https://cdn.opencelst.cv/bg/snow-light.webp")
                self.assertNotIn("imageDarkUrl", snow_theme["background"])

                # Unknown preset returns 400
                r_unknown = client.put(
                    "/api/admin/theme/featured",
                    headers=headers,
                    json={"preset": "does_not_exist"},
                )
                self.assertEqual(r_unknown.status_code, 400)

    def test_manage_pro_cli_presets_and_effects(self) -> None:
        def run_cli(*argv: str) -> tuple[int, str, str]:
            out = io.StringIO()
            err = io.StringIO()
            with redirect_stdout(out), redirect_stderr(err):
                rc = mp.main(list(argv))
            return rc, out.getvalue(), err.getvalue()

        with tempfile.TemporaryDirectory() as td:
            theme_file = Path(td) / "featured_theme.json"
            with mock.patch.dict(os.environ, self._clean_env(theme_file), clear=True):
                rc, _, _ = run_cli("set-theme", "--preset", "aurora_night", "--effects", "aurora,stars")
                self.assertEqual(rc, 0)
                rc, out, _ = run_cli("show-theme")
                self.assertEqual(rc, 0)
                obj = json.loads(out)
                self.assertEqual(obj["id"], "aurora_night")
                self.assertEqual(obj["effects"], ["aurora", "stars"])

                rc, list_out, _ = run_cli("list-themes")
                self.assertEqual(rc, 0)
                self.assertIn("aurora_night", list_out)
                self.assertIn("*当前*", list_out)

                rc, _, _ = run_cli("set-theme", "--effects", "none")
                self.assertEqual(rc, 0)
                rc, out2, _ = run_cli("show-theme")
                self.assertEqual(rc, 0)
                self.assertEqual(json.loads(out2)["effects"], [])

                rc, _, _ = run_cli("set-theme", "--preset", "nonexistent")
                self.assertEqual(rc, 1)


if __name__ == "__main__":
    unittest.main()
