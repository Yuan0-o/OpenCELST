#!/usr/bin/env python3
"""Pure stdlib tests for CI/CD auto-deploy, web cache headers, and landing assets."""
from __future__ import annotations

import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
SERVER_DIR = ROOT_DIR / "server"
if str(SERVER_DIR) not in sys.path:
    sys.path.insert(0, str(SERVER_DIR))

import configure_web_cache_headers as cwch  # noqa: E402

SAMPLE_NGINX_MULTI = """
# Redirect block should be ignored (no root)
server {
    listen 80;
    server_name app.opencelst.cv;
    return 301 https://$host$request_uri;
}

server {
    listen 443 ssl http2;
    server_name app.opencelst.cv;
    root /var/www/opencelst-app;
    index index.html;
    location / {
        try_files $uri $uri/ /index.html;
    }
}

server {
    listen 443 ssl;
    server_name opencelst.cv www.opencelst.cv;
    # root /var/www/commented-out;
    root /var/www/opencelst-landing;
    index index.html;
}
"""

SAMPLE_CADDY = """
{
    email admin@opencelst.cv
}

app.opencelst.cv {
    root * /srv/opencelst/app
    file_server
}

download.opencelst.cv, https://issue.opencelst.cv:443 {
    root * /srv/opencelst/static
    file_server
}

api.opencelst.cv {
    reverse_proxy 127.0.0.1:8000
}
"""


class AutoDeployTests(unittest.TestCase):
    def test_parse_nginx_and_discover_with_symlink_dedup_and_env_override(self) -> None:
        blocks = cwch.parse_nginx_server_blocks(SAMPLE_NGINX_MULTI)
        self.assertEqual(len(blocks), 3)
        self.assertIsNone(blocks[0].root)
        self.assertEqual(blocks[0].server_names, ["app.opencelst.cv"])
        self.assertEqual(blocks[1].root, "/var/www/opencelst-app")
        self.assertEqual(blocks[2].root, "/var/www/opencelst-landing")
        self.assertIn("www.opencelst.cv", blocks[2].server_names)

        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            avail = base / "sites-available"
            enabled = base / "sites-enabled"
            conf_d = base / "conf.d"
            avail.mkdir()
            enabled.mkdir()
            conf_d.mkdir()

            vhost = avail / "opencelst.conf"
            vhost.write_text(SAMPLE_NGINX_MULTI, encoding="utf-8")
            (enabled / "opencelst.conf").symlink_to(vhost)
            (conf_d / "opencelst.conf").symlink_to(vhost)
            # Backup file must be ignored
            (enabled / "opencelst.conf.bak").write_text(
                "server { server_name download.opencelst.cv; root /wrong/path; }",
                encoding="utf-8",
            )
            (conf_d / "extra.conf").write_text(
                "server { server_name download.opencelst.cv; root /var/www/dl; }\n",
                encoding="utf-8",
            )

            discovered = cwch.discover_nginx_webroots([enabled, conf_d])
            self.assertEqual(discovered["app.opencelst.cv"], "/var/www/opencelst-app")
            self.assertEqual(discovered["opencelst.cv"], "/var/www/opencelst-landing")
            self.assertEqual(discovered["download.opencelst.cv"], "/var/www/dl")

            caddyfile = base / "Caddyfile"
            caddyfile.write_text(SAMPLE_CADDY, encoding="utf-8")

            merged = cwch.resolve_all_webroots(
                nginx_dirs=[enabled, conf_d],
                caddyfile=caddyfile,
                env={"VPS_LANDING_ROOT": "/custom/landing"},
            )
            # Env override wins
            self.assertEqual(merged["opencelst.cv"], "/custom/landing")
            # Nginx beats Caddy when both define app.opencelst.cv
            self.assertEqual(merged["app.opencelst.cv"], "/var/www/opencelst-app")
            # Caddy fills in issue.opencelst.cv missing from Nginx
            self.assertEqual(merged["issue.opencelst.cv"], "/srv/opencelst/static")

    def test_apply_nginx_cache_headers_idempotent_and_no_bak_left(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            nginx_root = Path(td)
            enabled = nginx_root / "sites-enabled"
            conf_d = nginx_root / "conf.d"
            snippets = nginx_root / "snippets"
            enabled.mkdir()
            conf_d.mkdir()
            vhost = enabled / "app.conf"
            vhost.write_text(SAMPLE_NGINX_MULTI, encoding="utf-8")

            # First apply injects into app + landing blocks (not redirect block)
            res1 = cwch.apply_nginx_cache_headers(
                nginx_root=nginx_root,
                snippet_dir=snippets,
                validate_cmd=[sys.executable, "-c", "pass"],
                reload_cmd=[sys.executable, "-c", "pass"],
            )
            self.assertTrue(res1["reloaded"])
            self.assertTrue(res1["snippets_changed"])
            self.assertEqual(res1["injected_domains"], ["app.opencelst.cv", "opencelst.cv"])
            self.assertTrue((snippets / cwch.APP_NOCACHE_SNIPPET_NAME).is_file())
            self.assertTrue((snippets / cwch.STATIC_NOCACHE_SNIPPET_NAME).is_file())

            updated = vhost.read_text(encoding="utf-8")
            self.assertEqual(updated.count(cwch.APP_NOCACHE_SNIPPET_NAME), 1)
            self.assertEqual(updated.count(cwch.STATIC_NOCACHE_SNIPPET_NAME), 1)
            self.assertNotIn("location = / ", (snippets / cwch.APP_NOCACHE_SNIPPET_NAME).read_text(encoding="utf-8"))
            # No backup files left inside sites-enabled or conf.d
            self.assertEqual([p.name for p in enabled.iterdir()], ["app.conf"])
            self.assertEqual(list(conf_d.iterdir()), [])

            # Second apply is a no-op
            res2 = cwch.apply_nginx_cache_headers(
                nginx_root=nginx_root,
                snippet_dir=snippets,
                validate_cmd=[sys.executable, "-c", "pass"],
                reload_cmd=[sys.executable, "-c", "pass"],
            )
            self.assertFalse(res2["reloaded"])
            self.assertFalse(res2["snippets_changed"])
            self.assertEqual(res2["changed_files"], [])

    def test_apply_nginx_cache_headers_rolls_back_on_validation_failure(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            nginx_root = Path(td)
            enabled = nginx_root / "sites-enabled"
            snippets = nginx_root / "snippets"
            enabled.mkdir()
            vhost = enabled / "app.conf"
            vhost.write_text(SAMPLE_NGINX_MULTI, encoding="utf-8")

            with self.assertRaisesRegex(RuntimeError, "validation failed"):
                cwch.apply_nginx_cache_headers(
                    nginx_root=nginx_root,
                    snippet_dir=snippets,
                    validate_cmd=[sys.executable, "-c", "import sys; sys.stderr.write('bad config'); sys.exit(1)"],
                    reload_cmd=[sys.executable, "-c", "pass"],
                )

            # Original vhost restored and newly created snippet files removed
            self.assertEqual(vhost.read_text(encoding="utf-8"), SAMPLE_NGINX_MULTI)
            self.assertFalse((snippets / cwch.APP_NOCACHE_SNIPPET_NAME).exists())
            self.assertFalse((snippets / cwch.STATIC_NOCACHE_SNIPPET_NAME).exists())
            self.assertEqual([p.name for p in enabled.iterdir()], ["app.conf"])

    def test_discover_and_inject_caddy_nocache_idempotent(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            caddyfile = Path(td) / "Caddyfile"
            caddyfile.write_text(SAMPLE_CADDY, encoding="utf-8")

            roots = cwch.discover_caddy_webroots(caddyfile)
            self.assertEqual(roots["app.opencelst.cv"], "/srv/opencelst/app")
            self.assertEqual(roots["download.opencelst.cv"], "/srv/opencelst/static")
            self.assertEqual(roots["issue.opencelst.cv"], "/srv/opencelst/static")
            self.assertNotIn("api.opencelst.cv", roots)

            updated, changed = cwch.inject_caddy_nocache(SAMPLE_CADDY)
            self.assertTrue(changed)
            self.assertEqual(updated.count(cwch.CADDY_NOCACHE_MARKER), 2)
            self.assertIn("flutter_service_worker.js", updated)

            updated2, changed2 = cwch.inject_caddy_nocache(updated)
            self.assertFalse(changed2)
            self.assertEqual(updated2, updated)

    def test_shell_scripts_syntax_valid(self) -> None:
        for script in (
            SERVER_DIR / "deploy_remote.sh",
            SERVER_DIR / "setup_autodeploy.sh",
            SERVER_DIR / "deploy.sh",
        ):
            self.assertTrue(script.is_file(), f"Missing {script}")
            proc = subprocess.run(["bash", "-n", str(script)], capture_output=True, text=True, check=False)
            self.assertEqual(proc.returncode, 0, f"bash -n failed for {script}: {proc.stderr}")

    def test_landing_assets_complete_and_secret_free(self) -> None:
        landing_dir = ROOT_DIR / "landing"
        required = [
            landing_dir / "index.html",
            landing_dir / "download.html",
            landing_dir / "issue" / "index.html",
            landing_dir / "changelog" / "index.html",
            landing_dir / "tools" / "build_community_pages.py",
            landing_dir / "_headers",
        ]
        secret_re = re.compile(r"ak-[A-Za-z0-9]{10,}|AIza[A-Za-z0-9_-]{20,}|ghp_[A-Za-z0-9]{20,}")
        for path in required:
            self.assertTrue(path.is_file(), f"Missing landing asset: {path}")
            self.assertGreater(path.stat().st_size, 0, f"Empty landing asset: {path}")
            text = path.read_text(encoding="utf-8", errors="ignore")
            self.assertIsNone(secret_re.search(text), f"Plaintext secret found in {path}")
        headers_text = (landing_dir / "_headers").read_text(encoding="utf-8")
        self.assertIn("no-cache", headers_text)
        self.assertIn("Cloudflare-CDN-Cache-Control: no-store", headers_text)

    def test_no_legacy_celst_zip_extension_anywhere(self) -> None:
        forbidden = ".celst" + ".zip"
        landing_html = (ROOT_DIR / "landing" / "index.html").read_text(encoding="utf-8")
        self.assertIn("<code>.zip</code>", landing_html)
        self.assertNotIn(forbidden, landing_html.lower())

        prune_dirs = {".git", "build", ".dart_tool", "__pycache__", ".venv", "node_modules"}
        binary_exts = {
            ".png", ".jpg", ".jpeg", ".gif", ".webp", ".ico", ".icns",
            ".mp3", ".mp4", ".wav", ".otf", ".ttf", ".woff", ".woff2",
            ".zip", ".gz", ".tar", ".pdf", ".apk", ".ipa", ".exe",
            ".dmg", ".appimage", ".so", ".dylib", ".dll", ".a", ".o",
        }
        hits: list[str] = []
        for dirpath, dirnames, filenames in os.walk(ROOT_DIR):
            dirnames[:] = [d for d in dirnames if d not in prune_dirs]
            for name in filenames:
                path = Path(dirpath) / name
                rel = path.relative_to(ROOT_DIR).as_posix()
                if forbidden in rel.lower():
                    hits.append(rel)
                    continue
                if path.suffix.lower() in binary_exts:
                    continue
                try:
                    text = path.read_text(encoding="utf-8", errors="ignore")
                except OSError:
                    continue
                if forbidden in text.lower():
                    hits.append(rel)
        self.assertEqual(hits, [], f"Legacy {forbidden} extension found in: {hits}")

    def test_workflow_deploy_vps_contract(self) -> None:
        wf = (ROOT_DIR / ".github" / "workflows" / "build_release.yml").read_text(encoding="utf-8")
        self.assertIn("deploy-vps:", wf)
        for upstream in (
            "lint-and-test",
            "build-web-and-deploy",
            "build-android-apk",
            "build-windows-exe",
            "build-linux-appimage",
            "build-apple",
            "publish-release",
        ):
            self.assertIn(upstream, wf)
        self.assertIn("needs: [lint-and-test, build-web-and-deploy, build-android-apk, build-windows-exe, build-linux-appimage, build-apple, publish-release]", wf)
        self.assertIn("secrets.VPS_HOST", wf)
        self.assertIn("secrets.VPS_SSH_KEY", wf)
        self.assertIn("name: OpenCELST-Web-Bundle", wf)
        self.assertIn("deploy_remote.sh", wf)
        self.assertIn("build/web/_headers", wf)
        self.assertIn("flutter_service_worker.js", wf)
        self.assertIn("cf-cache-status", wf)
        self.assertIn("_verify=", wf)
        # Ensure we didn't disturb the 7 flutter build commands invariant
        build_count = len(
            re.findall(r"flutter build (?:web|apk|windows|linux|ios|macos)\b(?!.*--config-only)", wf)
        )
        self.assertEqual(build_count, 7)


if __name__ == "__main__":
    unittest.main()
