#!/usr/bin/env python3
"""Pure stdlib tests for CI/CD auto-deploy, web cache headers, and landing assets."""
from __future__ import annotations

import html
import os
import re
import shutil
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
            self.assertTrue((snippets / cwch.MEDIA_SNIPPET_NAME).is_file())

            updated = vhost.read_text(encoding="utf-8")
            self.assertEqual(updated.count(cwch.APP_NOCACHE_SNIPPET_NAME), 1)
            self.assertEqual(updated.count(cwch.STATIC_NOCACHE_SNIPPET_NAME), 1)
            self.assertEqual(updated.count(cwch.MEDIA_SNIPPET_NAME), 1)
            self.assertNotIn("location = / ", (snippets / cwch.APP_NOCACHE_SNIPPET_NAME).read_text(encoding="utf-8"))
            media_snip = (snippets / cwch.MEDIA_SNIPPET_NAME).read_text(encoding="utf-8")
            self.assertIn("location ^~ /media/", media_snip)
            self.assertIn("alias /var/www/opencelst-media/;", media_snip)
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
            self.assertFalse((snippets / cwch.MEDIA_SNIPPET_NAME).exists())
            self.assertEqual([p.name for p in enabled.iterdir()], ["app.conf"])

    def test_apply_nginx_media_snippet_injects_into_api_proxy_and_app(self) -> None:
        api_vhost = """
server {
    listen 80;
    server_name api.opencelst.cv;
    return 301 https://$host$request_uri;
}
server {
    listen 443 ssl;
    server_name api.opencelst.cv;
    location / {
        proxy_pass http://127.0.0.1:8000;
    }
}
"""
        with tempfile.TemporaryDirectory() as td:
            nginx_root = Path(td)
            enabled = nginx_root / "sites-enabled"
            snippets = nginx_root / "snippets"
            enabled.mkdir()
            (enabled / "api.conf").write_text(api_vhost, encoding="utf-8")
            (enabled / "app.conf").write_text(SAMPLE_NGINX_MULTI, encoding="utf-8")

            res = cwch.apply_nginx_cache_headers(
                nginx_root=nginx_root,
                snippet_dir=snippets,
                validate_cmd=[sys.executable, "-c", "pass"],
                reload_cmd=[sys.executable, "-c", "pass"],
            )
            self.assertTrue(res["reloaded"])
            self.assertIn("api.opencelst.cv", res["injected_domains"])
            self.assertIn("app.opencelst.cv", res["injected_domains"])
            api_updated = (enabled / "api.conf").read_text(encoding="utf-8")
            self.assertEqual(api_updated.count(cwch.MEDIA_SNIPPET_NAME), 1)
            self.assertNotIn(cwch.APP_NOCACHE_SNIPPET_NAME, api_updated)
            app_updated = (enabled / "app.conf").read_text(encoding="utf-8")
            self.assertEqual(app_updated.count(cwch.MEDIA_SNIPPET_NAME), 1)
            self.assertEqual(app_updated.count(cwch.APP_NOCACHE_SNIPPET_NAME), 1)

            # Second run is idempotent
            res2 = cwch.apply_nginx_cache_headers(
                nginx_root=nginx_root,
                snippet_dir=snippets,
                validate_cmd=[sys.executable, "-c", "pass"],
                reload_cmd=[sys.executable, "-c", "pass"],
            )
            self.assertFalse(res2["reloaded"])
            self.assertEqual(res2["changed_files"], [])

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
            landing_dir / "license" / "index.html",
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
        deploy_sh = (SERVER_DIR / "deploy_remote.sh").read_text(encoding="utf-8")
        self.assertIn("/var/www/opencelst-media", deploy_sh)
        self.assertIn("media-2016-2026", deploy_sh)
        self.assertIn("2556ae0dbf1fa6f99aa4b4415268081c35e4e4a33700cb2c7721770667758744", deploy_sh)
        self.assertIn("build/web/_headers", wf)
        self.assertIn("flutter_service_worker.js", wf)
        self.assertIn("cf-cache-status", wf)
        self.assertIn("_verify=", wf)
        # All 7 checkout jobs must fetch external binary resources from OpenCELST-resources
        self.assertGreaterEqual(wf.count("tools/fetch_resources.py"), 7)
        self.assertGreaterEqual(
            wf.count("OPENCELST_RESOURCES_TOKEN: ${{ secrets.OPENCELST_RESOURCES_TOKEN }}"), 7
        )
        self.assertNotIn("OpenCELST_resources", wf)
        self.assertIn("server/assets/partA_bgm_default.mp3", wf)
        self.assertIn("server/assets/partA_bgm_default.mp3", deploy_sh)
        # Ensure we didn't disturb the 7 flutter build commands invariant
        build_count = len(
            re.findall(r"flutter build (?:web|apk|windows|linux|ios|macos)\b(?!.*--config-only)", wf)
        )
        self.assertEqual(build_count, 7)

    def test_no_external_binary_resources_tracked_in_git(self) -> None:
        if not (ROOT_DIR / ".git").exists():
            self.skipTest("Not a git checkout")
        proc = subprocess.run(
            ["git", "ls-files"],
            cwd=str(ROOT_DIR),
            capture_output=True,
            text=True,
            check=True,
        )
        forbidden_prefixes = (
            "assets/fonts/",
            "assets/brand/",
            "assets/audio/",
            "server/assets/",
            "docs/ui-preview/",
        )
        tracked_bins = [
            line
            for line in proc.stdout.splitlines()
            if any(line.startswith(p) for p in forbidden_prefixes)
        ]
        self.assertEqual(
            tracked_bins,
            [],
            f"External binary resources must live in OpenCELST-resources, not OpenCELST: {tracked_bins}",
        )

    def test_license_page_synced_with_repo_license_and_menu_updated(self) -> None:
        landing_dir = ROOT_DIR / "landing"
        repo_license = (ROOT_DIR / "LICENSE").read_text(encoding="utf-8").strip()
        license_html = (landing_dir / "license" / "index.html").read_text(encoding="utf-8")

        m_pre = re.search(r'<pre[^>]*id="licText"[^>]*>(.*?)</pre>', license_html, re.S)
        self.assertIsNotNone(m_pre, "landing/license/index.html missing #licText <pre>")
        rendered_license = html.unescape(m_pre.group(1)).strip()
        self.assertEqual(rendered_license, repo_license)

        self.assertIn("SPDX: MIT", license_html)
        self.assertIn("https://github.com/Yuan0-o/OpenCELST/blob/main/LICENSE", license_html)
        self.assertIn("https://license.opencelst.cv", license_html)
        self.assertIn("default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; img-src data:", license_html)

        index_html = (landing_dir / "index.html").read_text(encoding="utf-8")
        m_res = re.search(r'<div class="m-res">(.*?)</div>', index_html, re.S)
        self.assertIsNotNone(m_res, "landing/index.html missing .m-res menu block")
        res_html = m_res.group(1)
        self.assertIn('href="https://license.opencelst.cv">MIT 许可证</a>', res_html)
        self.assertIn(
            'href="https://github.com/Yuan0-o/OpenCELST" target="_blank" rel="noopener">GitHub 仓库</a>',
            res_html,
        )
        self.assertNotIn("<svg", res_html.lower())
        self.assertLess(res_html.index("MIT 许可证"), res_html.index("GitHub 仓库"))

        for rel in (
            "index.html",
            "download.html",
            "changelog/index.html",
            "issue/index.html",
            "license/index.html",
        ):
            page_html = (landing_dir / rel).read_text(encoding="utf-8")
            m_foot = re.search(r"<footer>(.*?)</footer>", page_html, re.S)
            self.assertIsNotNone(m_foot, f"landing/{rel} missing <footer>")
            self.assertIn('href="https://license.opencelst.cv"', m_foot.group(1), f"landing/{rel} footer missing license link")

    def test_license_domain_discovery_and_ensure_nginx_static_vhost(self) -> None:
        sample_changelog_tpl = """
server {{
    listen 80;
    server_name changelog.opencelst.cv;
    return 301 https://$host$request_uri;
}}

server {{
    listen 443 ssl http2;
    server_name changelog.opencelst.cv;
    root {changelog_root};
    index index.html;
    ssl_certificate /etc/letsencrypt/live/changelog.opencelst.cv/fullchain.pem;
    ssl_certificate_key /etc/letsencrypt/live/changelog.opencelst.cv/privkey.pem;
    access_log /var/log/nginx/changelog.opencelst.cv.access.log;
}}
"""
        with tempfile.TemporaryDirectory() as td:
            nginx_root = Path(td)
            avail = nginx_root / "sites-available"
            enabled = nginx_root / "sites-enabled"
            snippets = nginx_root / "snippets"
            avail.mkdir()
            enabled.mkdir()
            changelog_root = nginx_root / "www" / "opencelst-changelog"
            expected_license_root = str(nginx_root / "www" / "opencelst-license")

            tpl = avail / "opencelst-changelog.conf"
            tpl.write_text(sample_changelog_tpl.format(changelog_root=changelog_root), encoding="utf-8")
            (enabled / "opencelst-changelog.conf").symlink_to(tpl)

            # 1) Clone changelog vhost for license.opencelst.cv (preserving missing per-domain SSL cert)
            res = cwch.ensure_nginx_static_vhost(
                cwch.LICENSE_DOMAIN,
                nginx_root=nginx_root,
                validate_cmd=[sys.executable, "-c", "pass"],
                reload_cmd=[sys.executable, "-c", "pass"],
            )
            self.assertTrue(res["created"])
            self.assertTrue(res["reloaded"])
            self.assertEqual(res["root"], expected_license_root)

            cfg_path = avail / "opencelst-license.conf"
            link_path = enabled / "opencelst-license.conf"
            self.assertTrue(cfg_path.is_file())
            self.assertTrue(link_path.is_symlink())
            self.assertTrue(Path(expected_license_root).is_dir())
            cfg_text = cfg_path.read_text(encoding="utf-8")
            self.assertIn("server_name license.opencelst.cv;", cfg_text)
            self.assertIn(f"root {expected_license_root};", cfg_text)
            self.assertIn("access_log /var/log/nginx/license.opencelst.cv.access.log;", cfg_text)
            # Non-existent license cert must NOT break nginx -t; original existing cert path is preserved
            self.assertIn("/etc/letsencrypt/live/changelog.opencelst.cv/fullchain.pem", cfg_text)
            self.assertIn("/etc/letsencrypt/live/changelog.opencelst.cv/privkey.pem", cfg_text)

            # Discovery finds license.opencelst.cv
            discovered = cwch.discover_nginx_webroots([enabled])
            self.assertEqual(discovered[cwch.LICENSE_DOMAIN], expected_license_root)

            # No-cache snippet injection picks up license.opencelst.cv
            res_hdr = cwch.apply_nginx_cache_headers(
                nginx_root=nginx_root,
                snippet_dir=snippets,
                validate_cmd=[sys.executable, "-c", "pass"],
                reload_cmd=[sys.executable, "-c", "pass"],
            )
            self.assertIn(cwch.LICENSE_DOMAIN, res_hdr["injected_domains"])
            self.assertIn(cwch.STATIC_NOCACHE_SNIPPET_NAME, cfg_path.read_text(encoding="utf-8"))

            # 2) Idempotent on second call
            res2 = cwch.ensure_nginx_static_vhost(
                cwch.LICENSE_DOMAIN,
                nginx_root=nginx_root,
                validate_cmd=[sys.executable, "-c", "pass"],
                reload_cmd=[sys.executable, "-c", "pass"],
            )
            self.assertFalse(res2["created"])
            self.assertFalse(res2["reloaded"])
            self.assertEqual(res2["root"], expected_license_root)

        # 3) Rollback removes newly created config and symlink if nginx -t fails
        with tempfile.TemporaryDirectory() as td:
            nginx_root = Path(td)
            avail = nginx_root / "sites-available"
            enabled = nginx_root / "sites-enabled"
            avail.mkdir()
            enabled.mkdir()
            changelog_root = nginx_root / "www" / "opencelst-changelog"
            tpl = avail / "opencelst-changelog.conf"
            tpl.write_text(sample_changelog_tpl.format(changelog_root=changelog_root), encoding="utf-8")
            (enabled / "opencelst-changelog.conf").symlink_to(tpl)

            with self.assertRaisesRegex(RuntimeError, "validation failed"):
                cwch.ensure_nginx_static_vhost(
                    cwch.LICENSE_DOMAIN,
                    nginx_root=nginx_root,
                    validate_cmd=[sys.executable, "-c", "import sys; sys.stderr.write('boom'); sys.exit(1)"],
                    reload_cmd=[sys.executable, "-c", "pass"],
                )
            self.assertFalse((avail / "opencelst-license.conf").exists())
            self.assertFalse((enabled / "opencelst-license.conf").exists())

    def test_download_page_uses_effective_release_time_and_versioned_cache(self) -> None:
        dl_html = (ROOT_DIR / "landing" / "download.html").read_text(encoding="utf-8")
        self.assertIn("function effectiveReleaseTime(rel)", dl_html)
        self.assertIn("RELEASE_CACHE_VER = 2", dl_html)
        self.assertIn("raw.v === RELEASE_CACHE_VER", dl_html)
        self.assertIn("updated_at:j.updated_at || ''", dl_html)
        self.assertIn("released_at:effectiveReleaseTime(j)", dl_html)
        self.assertIn("updated_at:a.updated_at || a.created_at || ''", dl_html)
        self.assertIn("fmtDate(d.released_at || effectiveReleaseTime(d))", dl_html)
        self.assertIn("fmtDate(S.data.released_at || effectiveReleaseTime(S.data))", dl_html)
        self.assertNotIn("fmtDate(d.published_at)", dl_html)
        self.assertNotIn("fmtDate(S.data.published_at)", dl_html)

        node = shutil.which("node")
        if node:
            m = re.search(r"function effectiveReleaseTime\(rel\)\{.*?\n\}", dl_html, re.S)
            self.assertIsNotNone(m, "Could not extract effectiveReleaseTime from download.html")
            js = (
                m.group(0)
                + "\nconst assert = require('assert');\n"
                + "assert.strictEqual(effectiveReleaseTime({published_at:'2026-12-25T23:52:39Z',updated_at:'2026-12-30T00:00:00Z',assets:[{created_at:'2026-12-27T00:51:01Z',updated_at:'2026-12-27T00:51:06Z'},{created_at:'2026-12-27T00:51:16Z',updated_at:'2026-12-27T00:51:30Z'}]}),'2026-12-27T00:51:30Z');\n"
                + "assert.strictEqual(effectiveReleaseTime({published_at:'2026-12-28T01:00:00Z',assets:[{updated_at:'2026-12-28T00:55:00Z'}]}),'2026-12-28T01:00:00Z');\n"
                + "assert.strictEqual(effectiveReleaseTime({created_at:'2026-12-24T00:00:00Z',published_at:'2026-12-25T00:00:00Z',updated_at:'2026-12-27T08:00:00Z',assets:[]}),'2026-12-27T08:00:00Z');\n"
                + "assert.strictEqual(effectiveReleaseTime(null),'');\n"
                + "console.log('node effectiveReleaseTime OK');\n"
            )
            proc = subprocess.run([node, "-e", js], capture_output=True, text=True, check=False)
            self.assertEqual(proc.returncode, 0, f"node check failed: {proc.stderr}")

    def test_support_email_present_across_all_landing_sites(self) -> None:
        landing_dir = ROOT_DIR / "landing"
        email = "support@opencelst.cv"
        mailto = f'href="mailto:{email}"'

        # All 5 static sites: giffgaff-style footer with single logo, no email, centered bottom copyright
        for rel in (
            "index.html",
            "download.html",
            "changelog/index.html",
            "issue/index.html",
            "license/index.html",
        ):
            page_html = (landing_dir / rel).read_text(encoding="utf-8")
            m_foot = re.search(r"<footer>(.*?)</footer>", page_html, re.S)
            self.assertIsNotNone(m_foot, f"landing/{rel} missing <footer>")
            foot_html = m_foot.group(1)
            self.assertNotIn(email, foot_html, f"landing/{rel} footer must not contain email")
            self.assertNotIn("foot-mail", foot_html, f"landing/{rel} footer must not contain foot-mail")
            self.assertNotIn("mailto:", foot_html, f"landing/{rel} footer must not contain mailto:")
            self.assertIn('class="foot-brand"', foot_html, f"landing/{rel} footer missing .foot-brand")
            self.assertEqual(
                len(re.findall(r'class="logo"', foot_html)),
                1,
                f"landing/{rel} footer must contain exactly one OpenCELST logo",
            )
            self.assertIn('class="foot-grid"', foot_html, f"landing/{rel} footer missing .foot-grid")
            self.assertIn('class="foot-bottom"', foot_html, f"landing/{rel} footer missing .foot-bottom")
            for label in ("在线测评", "下载", "更新日志", "反馈", "许可证", "GitHub"):
                self.assertIn(label, foot_html, f"landing/{rel} footer missing {label}")

        # index.html: #opensource keeps 联系我们 button without subtext sentence; .m-res plain link
        index_html = (landing_dir / "index.html").read_text(encoding="utf-8")
        self.assertNotIn("m-mail", index_html)
        self.assertNotIn("os-mail", index_html)
        self.assertNotIn("合作、题库纠错或安全披露", index_html)
        m_res = re.search(r'<div class="m-res">(.*?)</div>', index_html, re.S)
        self.assertIsNotNone(m_res, "landing/index.html missing .m-res")
        self.assertIn(f'<!--email_off--><a {mailto}>官方邮箱</a><!--/email_off-->', m_res.group(1))
        self.assertNotIn(f"<code>{email}</code>", m_res.group(1))
        m_os = re.search(r'<section id="opensource">(.*?)</section>', index_html, re.S)
        self.assertIsNotNone(m_os, "landing/index.html missing #opensource")
        self.assertIn(mailto, m_os.group(1))
        self.assertIn("联系我们", m_os.group(1))

        # download.html: .foot-note split into 3 centered <span> sentences
        dl_html = (landing_dir / "download.html").read_text(encoding="utf-8")
        m_fn = re.search(r'<p class="foot-note">(.*?)</p>', dl_html, re.S)
        self.assertIsNotNone(m_fn, "landing/download.html missing .foot-note")
        spans = re.findall(r"<span>(.*?)</span>", m_fn.group(1), re.S)
        self.assertEqual(len(spans), 3, "download.html .foot-note must have exactly 3 sentences")
        self.assertTrue(spans[0].startswith("所有文件"))
        self.assertTrue(spans[1].startswith("下载慢"))
        self.assertTrue(spans[2].startswith("安装遇到问题"))
        self.assertIn(mailto, m_fn.group(1))
        self.assertIn('href="https://issue.opencelst.cv"', m_fn.group(1))

        # issue/index.html: mail-card + copy button + centered toast + fallbacks
        issue_html = (landing_dir / "issue" / "index.html").read_text(encoding="utf-8")
        self.assertIn("邮件备选通道", issue_html)
        self.assertIn(f'data-cp="{email}"', issue_html)
        self.assertIn("发送邮件", issue_html)
        self.assertIn("复制邮箱", issue_html)
        self.assertIn("justify-content:center;text-align:center", issue_html)
        self.assertNotIn("max-width:none;justify-content:space-between", issue_html)
        self.assertIn(f'id="off" hidden>反馈表单暂时关闭，请直接发送邮件至 <!--email_off--><a class="mail-link" {mailto}>{email}</a><!--/email_off-->。</div>', issue_html)
        self.assertIn(f'如有紧急情况可凭工单号邮件联系 <a class="mail-link" {mailto}>{email}</a>', issue_html)

        # license/index.html: .lic-note includes support email
        lic_html = (landing_dir / "license" / "index.html").read_text(encoding="utf-8")
        m_ln = re.search(r'<p class="lic-note">(.*?)</p>', lic_html, re.S)
        self.assertIsNotNone(m_ln, "landing/license/index.html missing .lic-note")
        self.assertIn(mailto, m_ln.group(1))

    def test_landing_no_focus_boxes_year_2027_and_wechat_contact(self) -> None:
        landing_dir = ROOT_DIR / "landing"
        for rel in (
            "index.html",
            "download.html",
            "changelog/index.html",
            "issue/index.html",
            "license/index.html",
        ):
            page_html = (landing_dir / rel).read_text(encoding="utf-8")
            self.assertIn("-webkit-tap-highlight-color:transparent !important", page_html, rel)
            self.assertIn("outline:none !important", page_html, rel)
            self.assertNotIn("outline:2px solid", page_html, rel)
            self.assertIn('<span id="yr">2027</span>', page_html, rel)

        for rel in ("index.html", "download.html"):
            page_html = (landing_dir / rel).read_text(encoding="utf-8")
            self.assertIn("Math.max(2027, new Date().getFullYear())", page_html, rel)

        issue_html = (landing_dir / "issue" / "index.html").read_text(encoding="utf-8")
        self.assertIn("可选 · 邮箱或微信", issue_html)
        self.assertNotIn("邮箱或 QQ", issue_html)

    def test_landing_online_load_copy_and_copy_protection_allowlist(self) -> None:
        index_html = (ROOT_DIR / "landing" / "index.html").read_text(encoding="utf-8")
        self.assertIn("启动即可在线加载", index_html)
        self.assertNotIn("离线加载", index_html)
        self.assertIn('id="copyTermBtn"', index_html)

        for rel in (
            "landing/index.html",
            "landing/download.html",
            "landing/changelog/index.html",
            "landing/issue/index.html",
            "landing/license/index.html",
            "docs/intro/index.html",
        ):
            page_html = (ROOT_DIR / rel).read_text(encoding="utf-8")
            self.assertIn("user-select: none" if "docs/intro" in rel else "user-select:none", page_html, rel)
            self.assertIn("addEventListener('copy'", page_html, rel)
            self.assertIn("addEventListener('selectstart'", page_html, rel)
            self.assertIn("addEventListener('dragstart'", page_html, rel)
            self.assertIn(".codebox code", page_html, rel)
            self.assertIn(".lic-pre", page_html, rel)
            self.assertIn(".term pre", page_html, rel)

    def test_changelog_archive_accordion_and_time_span_grouping(self) -> None:
        cl_html = (ROOT_DIR / "landing" / "changelog" / "index.html").read_text(encoding="utf-8")
        self.assertIn('id="earlierWrap"', cl_html)
        self.assertIn('aria-controls="earlierWrap"', cl_html)
        self.assertIn("收起更早的记录", cl_html)
        self.assertIn("function computeArchiveMode(", cl_html)
        self.assertIn('data-level="year"', cl_html)
        self.assertIn('data-level="month"', cl_html)
        self.assertIn('data-level="day"', cl_html)
        self.assertIn("collapseCard(sib)", cl_html)

        node = shutil.which("node")
        if node:
            m = re.search(
                r"function parseYmd\(s\)\{.*?function computeArchiveMode\(earliestYmd, refYmd\)\{.*?\n\}",
                cl_html,
                re.S,
            )
            self.assertIsNotNone(m, "Could not extract archive calendar helpers from changelog/index.html")
            js = (
                m.group(0)
                + "\nconst assert = require('assert');\n"
                + "assert.strictEqual(addCalendarMonths('2024-01-31', 1), '2024-02-29');\n"
                + "assert.strictEqual(addCalendarMonths('2026-11-30', 3), '2027-02-28');\n"
                + "assert.strictEqual(addCalendarMonths('2026-12-25', 3), '2027-03-25');\n"
                + "assert.strictEqual(addCalendarMonths('2026-12-25', 24), '2028-12-25');\n"
                + "assert.strictEqual(computeArchiveMode('2026-12-25', '2026-12-27'), 'day');\n"
                + "assert.strictEqual(computeArchiveMode('2026-12-25', '2027-03-24'), 'day');\n"
                + "assert.strictEqual(computeArchiveMode('2026-12-25', '2027-03-25'), 'month');\n"
                + "assert.strictEqual(computeArchiveMode('2026-12-25', '2028-12-24'), 'month');\n"
                + "assert.strictEqual(computeArchiveMode('2026-12-25', '2028-12-25'), 'year');\n"
                + "console.log('node changelog archive mode OK');\n"
            )
            proc = subprocess.run([node, "-e", js], capture_output=True, text=True, check=False)
            self.assertEqual(proc.returncode, 0, f"node check failed: {proc.stderr}")

    def test_deploy_remote_secrets_file_contract_and_env_preservation(self) -> None:
        deploy_sh = (SERVER_DIR / "deploy_remote.sh").read_text(encoding="utf-8")
        wf = (ROOT_DIR / ".github" / "workflows" / "build_release.yml").read_text(encoding="utf-8")
        self.assertIn("--secrets-file", deploy_sh)
        self.assertIn("FEEDBACK_KEY_PEPPER", deploy_sh)
        self.assertIn("feedback_sync_ready", deploy_sh)
        self.assertIn("FEEDBACK_GH_TOKEN", wf)
        self.assertIn("GH_WEBHOOK_SECRET", wf)
        self.assertIn("--secrets-file", wf)
        self.assertIn("feedback_sync_ready", wf)
        self.assertIn("feedback_pending_count", wf)

        # Extract the exact python upsert snippet from deploy_remote.sh and test it safely
        m = re.search(r"run_priv python3 - \"\$REPO_DIR/server/\.env\" \"\$REPO_DIR/server/\.env\.example\" \"\$SECRETS_FILE\" <<'PY'\n(.*?)\nPY", deploy_sh, re.S)
        self.assertIsNotNone(m, "Could not locate secrets upsert python block in deploy_remote.sh")
        script = m.group(1)
        with tempfile.TemporaryDirectory() as tmp:
            env_path = Path(tmp) / ".env"
            example_path = SERVER_DIR / ".env.example"
            secrets_path = Path(tmp) / ".deploy_secrets.env"
            env_path.write_text(
                "SPARK_API_KEY=keep-me\nGH_TOKEN=\nFEEDBACK_REPO=\nFEEDBACK_KEY_PEPPER=keep-pepper-xyz\n",
                encoding="utf-8",
            )
            secrets_path.write_text(
                "FEEDBACK_GH_TOKEN=ghp_dummy_secret_value\nGH_WEBHOOK_SECRET=wh_dummy_secret_value\n",
                encoding="utf-8",
            )
            proc = subprocess.run(
                [sys.executable, "-", str(env_path), str(example_path), str(secrets_path)],
                input=script,
                capture_output=True,
                text=True,
                check=True,
            )
            # Never print secret values
            self.assertNotIn("ghp_dummy_secret_value", proc.stdout + proc.stderr)
            self.assertNotIn("wh_dummy_secret_value", proc.stdout + proc.stderr)
            self.assertIn("KEYS=FEEDBACK_REPO,GH_TOKEN,GH_WEBHOOK_SECRET", proc.stdout)
            updated = env_path.read_text(encoding="utf-8")
            self.assertIn("SPARK_API_KEY=keep-me", updated)
            self.assertIn("FEEDBACK_KEY_PEPPER=keep-pepper-xyz", updated)
            self.assertIn("GH_TOKEN=ghp_dummy_secret_value", updated)
            self.assertIn("GH_WEBHOOK_SECRET=wh_dummy_secret_value", updated)
            self.assertIn("FEEDBACK_REPO=Yuan0-o/OpenCELST-feedback", updated)
            self.assertEqual(oct(env_path.stat().st_mode & 0o777), "0o600")

    def test_issue_page_has_refresh_button_and_visibility_sync(self) -> None:
        issue_html = (ROOT_DIR / "landing" / "issue" / "index.html").read_text(encoding="utf-8")
        self.assertIn('id="refreshBtn"', issue_html)
        self.assertIn("?refresh=1", issue_html)
        self.assertIn("visibilitychange", issue_html)
        self.assertIn("th-refresh", issue_html)
        self.assertIn("-webkit-tap-highlight-color:transparent", issue_html)

    def test_issue_page_split_sections_and_chat_ui(self) -> None:
        issue_html = (ROOT_DIR / "landing" / "issue" / "index.html").read_text(encoding="utf-8")
        # Requirement 1: two distinct sections (my submissions vs ticket lookup) + auto-scroll list
        self.assertIn("mine-stack", issue_html)
        self.assertIn("mine-panel", issue_html)
        self.assertIn("lookup-panel", issue_html)
        self.assertIn("本设备提交过的反馈", issue_html)
        self.assertIn("工单查询", issue_html)
        self.assertIn('id="mineCount"', issue_html)
        self.assertIn("mine-scroll", issue_html)
        self.assertIn("max-height:360px", issue_html)
        self.assertIn("overflow-y:auto", issue_html)
        # Requirement 2: chat conversation view + compact composer with send button on the right
        self.assertIn("chat-card", issue_html)
        self.assertIn("chat-body", issue_html)
        self.assertIn("chat-row in", issue_html)
        self.assertIn("chat-row out", issue_html)
        self.assertIn(".chat-row{display:flex;align-items:flex-start;", issue_html)
        self.assertIn("margin-top:2px}", issue_html)
        self.assertNotIn("margin-bottom:2px}", issue_html)
        self.assertIn("bubble in", issue_html)
        self.assertIn(".bubble.in{border-radius:6px 18px 18px 18px;", issue_html)
        self.assertIn("bubble out", issue_html)
        self.assertIn("chat-composer", issue_html)
        self.assertIn("chat-input", issue_html)
        self.assertIn("chat-send", issue_html)
        self.assertIn('id="replyTx"', issue_html)
        self.assertIn('id="rBtn"', issue_html)
        self.assertIn("html.thread-mode .chat-body{flex:1 1 auto;", issue_html)
        self.assertIn("opts.refresh !== false", issue_html)
        self.assertIn("preserveState", issue_html)

    def test_issue_page_replied_green_status_badge(self) -> None:
        issue_html = (ROOT_DIR / "landing" / "issue" / "index.html").read_text(encoding="utf-8")
        self.assertIn("replied: ['ok', '已回复']", issue_html)
        self.assertNotIn("开发者已回复", issue_html)
        self.assertIn(".status-pill.ok{color:var(--green);", issue_html)
        self.assertIn("html[data-theme=light] .status-pill.ok{color:color-mix(in srgb,var(--green)", issue_html)
        self.assertIn(".status-pill.ok i{background:var(--green);", issue_html)
        for token in (
            "function resolveStatus(",
            "function statusPillHtml(",
            "function syncMineStatuses(",
            "mine-end",
            "data-ticket-status",
            "data-status",
        ):
            self.assertIn(token, issue_html, token)

        node = shutil.which("node")
        if node:
            m = re.search(
                r"var STATUS = \{.*?\};\nfunction resolveStatus\(.*?\n\}\nfunction statusPillHtml\(.*?\n\}",
                issue_html,
                re.S,
            )
            self.assertIsNotNone(m, "Could not extract STATUS/resolveStatus/statusPillHtml from issue/index.html")
            js = (
                "function esc(s){ return String(s).replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;').replace(/\"/g,'&quot;'); }\n"
                + m.group(0)
                + "\nconst assert = require('assert');\n"
                + "assert.strictEqual(resolveStatus('received', []), 'received');\n"
                + "assert.strictEqual(resolveStatus('open', [{role:'user'}]), 'open');\n"
                + "assert.strictEqual(resolveStatus('open', [{role:'maintainer'}]), 'replied');\n"
                + "assert.strictEqual(resolveStatus('received', [{role:'maintainer'}]), 'replied');\n"
                + "assert.strictEqual(resolveStatus('resolved', [{role:'maintainer'}]), 'resolved');\n"
                + "assert.strictEqual(resolveStatus('not_planned', [{role:'maintainer'}]), 'not_planned');\n"
                + "const pill = statusPillHtml(resolveStatus('open', [{role:'maintainer'}]), 'OC-TEST1234');\n"
                + "assert.ok(pill.includes('status-pill ok'));\n"
                + "assert.ok(pill.includes('data-status=\"replied\"'));\n"
                + "assert.ok(pill.includes('data-ticket-status=\"OC-TEST1234\"'));\n"
                + "assert.ok(pill.includes('><i></i>已回复</span>'));\n"
                + "assert.ok(statusPillHtml('received').includes('status-pill info'));\n"
                + "assert.ok(statusPillHtml('open').includes('status-pill wait'));\n"
                + "assert.ok(statusPillHtml('not_planned').includes('status-pill mute'));\n"
                + "console.log('node issue status pill OK');\n"
            )
            proc = subprocess.run([node, "-e", js], capture_output=True, text=True, check=False)
            self.assertEqual(proc.returncode, 0, f"node check failed: {proc.stderr}")

    def test_issue_page_local_feedback_delete_and_confirm_dialog(self) -> None:
        issue_html = (ROOT_DIR / "landing" / "issue" / "index.html").read_text(encoding="utf-8")
        for token in (
            'id="mineClear"',
            "清空记录",
            "mine-del",
            "data-del=",
            "mine-item",
            'id="ocAlert"',
            'role="alertdialog"',
            'id="ocAlertCancel"',
            'id="ocAlertOk"',
            "oc-alert-acts",
            "function removeTicket(",
            "function clearTickets(",
            "function openConfirm(",
            "删除这条本地记录？",
            "清空全部本地记录？",
            "if (seq !== mineSyncSeq || !findKey(t.ticket)) return;",
        ):
            self.assertIn(token, issue_html, token)

        node = shutil.which("node")
        if node:
            m_store = re.search(r"var STORE = 'oc-feedback-tickets';", issue_html)
            m_fns = re.search(
                r"function loadTickets\(\)\{.*?function clearTickets\(\)\{.*?\n\}",
                issue_html,
                re.S,
            )
            self.assertIsNotNone(m_store, "Could not locate STORE in issue/index.html")
            self.assertIsNotNone(m_fns, "Could not extract ticket storage helpers from issue/index.html")
            js = (
                "const map = new Map();\n"
                "const localStorage = {\n"
                "  getItem: k => (map.has(k) ? map.get(k) : null),\n"
                "  setItem: (k, v) => map.set(k, String(v)),\n"
                "  removeItem: k => map.delete(k),\n"
                "};\n"
                + m_store.group(0)
                + "\n"
                + m_fns.group(0)
                + "\nconst assert = require('assert');\n"
                + "saveTicket({ ticket:'OC-AAAAAAAA', key:'k1', title:'First', at:'2026-12-26T01:00:00Z', status:'received', statusAt:10 });\n"
                + "saveTicket({ ticket:'OC-BBBBBBBB', key:'k2', title:'Second', at:'2026-12-26T02:00:00Z', status:'open', statusAt:20 });\n"
                + "assert.deepStrictEqual(loadTickets().map(x => x.ticket), ['OC-BBBBBBBB', 'OC-AAAAAAAA']);\n"
                + "saveTicket({ ticket:'OC-AAAAAAAA', status:'replied', statusAt:30 }, { keepOrder:true });\n"
                + "assert.deepStrictEqual(loadTickets().map(x => x.ticket), ['OC-BBBBBBBB', 'OC-AAAAAAAA']);\n"
                + "assert.strictEqual(loadTickets()[1].key, 'k1');\n"
                + "assert.strictEqual(loadTickets()[1].title, 'First');\n"
                + "assert.strictEqual(loadTickets()[1].status, 'replied');\n"
                + "const r1 = removeTicket('OC-AAAAAAAA');\n"
                + "assert.strictEqual(r1.removed, true);\n"
                + "assert.deepStrictEqual(r1.remaining.map(x => x.ticket), ['OC-BBBBBBBB']);\n"
                + "assert.deepStrictEqual(loadTickets().map(x => x.ticket), ['OC-BBBBBBBB']);\n"
                + "const r2 = removeTicket('OC-ZZZZZZZZ');\n"
                + "assert.strictEqual(r2.removed, false);\n"
                + "assert.deepStrictEqual(loadTickets().map(x => x.ticket), ['OC-BBBBBBBB']);\n"
                + "saveTicket({ ticket:'OC-CCCCCCCC', key:'k3', title:'Third', at:'2026-12-26T03:00:00Z' });\n"
                + "const cleared = clearTickets();\n"
                + "assert.strictEqual(cleared, 2);\n"
                + "assert.deepStrictEqual(loadTickets(), []);\n"
                + "console.log('node issue local feedback delete OK');\n"
            )
            proc = subprocess.run([node, "-e", js], capture_output=True, text=True, check=False)
            self.assertEqual(proc.returncode, 0, f"node check failed: {proc.stderr}")

    def test_issue_page_thread_breadcrumb_and_fullscreen_chat(self) -> None:
        issue_html = (ROOT_DIR / "landing" / "issue" / "index.html").read_text(encoding="utf-8")
        cl_html = (ROOT_DIR / "landing" / "changelog" / "index.html").read_text(encoding="utf-8")
        lic_html = (ROOT_DIR / "landing" / "license" / "index.html").read_text(encoding="utf-8")

        # Breadcrumb markup only on issue page; changelog and license remain unchanged
        for token in (
            'class="brand nav-crumb"',
            'id="navPg"',
            'href="#/mine">问题反馈</a>',
            'id="navIssueSl"',
            'id="navIssueTitle"',
            "html.thread-mode",
            "100dvh",
            "html.thread-mode .hero,html.thread-mode .tabs,html.thread-mode .priv,html.thread-mode #off,html.thread-mode .mail-card,html.thread-mode footer{display:none !important}",
            "html.thread-mode .toast{bottom:calc(96px + env(safe-area-inset-bottom))}",
            "function setThreadChrome(",
            "setThreadChrome(true, j.title || t);",
            "setThreadChrome(true, j.title || j.ticket);",
            "setThreadChrome(false);",
        ):
            self.assertIn(token, issue_html, token)
        self.assertIn('<span class="pg">更新日志</span>', cl_html)
        self.assertIn('<span class="pg">许可证</span>', lic_html)
        self.assertNotIn("navIssueTitle", cl_html)
        self.assertNotIn("navIssueTitle", lic_html)

        node = shutil.which("node")
        if node:
            m_script = re.search(r"<script>\n(\(function\(\)\{.*?\}\)\(\);)\n</script>", issue_html, re.S)
            self.assertIsNotNone(m_script, "Could not extract main inline script from issue/index.html")
            syntax_js = f"new Function({m_script.group(1)!r}); console.log('inline script syntax OK');"
            proc = subprocess.run([node, "-e", syntax_js], capture_output=True, text=True, check=False)
            self.assertEqual(proc.returncode, 0, f"inline script syntax check failed: {proc.stderr}")

            m_fn = re.search(
                r"var BASE_TITLE = .*?;\nfunction setThreadChrome\(.*?\n\}",
                issue_html,
                re.S,
            )
            self.assertIsNotNone(m_fn, "Could not extract setThreadChrome from issue/index.html")
            behavior_js = (
                "const cls = new Set();\n"
                "const makeEl = () => ({ hidden: false, textContent: '', attrs: {}, setAttribute(k, v){ this.attrs[k] = v; }, removeAttribute(k){ delete this.attrs[k]; } });\n"
                "const els = { navIssueSl: makeEl(), navIssueTitle: makeEl(), navPg: makeEl() };\n"
                "const $ = id => els[id] || null;\n"
                "const document = { title: '', documentElement: { classList: { toggle(c, on){ if (on) cls.add(c); else cls.delete(c); } } } };\n"
                + m_fn.group(0)
                + "\nconst assert = require('assert');\n"
                + "setThreadChrome(true, 'Part B 播放无声');\n"
                + "assert.strictEqual(cls.has('thread-mode'), true);\n"
                + "assert.strictEqual(els.navIssueSl.hidden, false);\n"
                + "assert.strictEqual(els.navIssueTitle.hidden, false);\n"
                + "assert.strictEqual(els.navIssueTitle.textContent, 'Part B 播放无声');\n"
                + "assert.strictEqual(els.navIssueTitle.attrs.title, 'Part B 播放无声');\n"
                + "assert.strictEqual(els.navPg.attrs['aria-label'], '返回问题反馈');\n"
                + "assert.strictEqual(document.title, 'Part B 播放无声 · 问题反馈 · OpenCELST');\n"
                + "setThreadChrome(false);\n"
                + "assert.strictEqual(cls.has('thread-mode'), false);\n"
                + "assert.strictEqual(els.navIssueSl.hidden, true);\n"
                + "assert.strictEqual(els.navIssueTitle.hidden, true);\n"
                + "assert.strictEqual(els.navIssueTitle.textContent, '');\n"
                + "assert.strictEqual('title' in els.navIssueTitle.attrs, false);\n"
                + "assert.strictEqual('aria-label' in els.navPg.attrs, false);\n"
                + "assert.strictEqual(document.title, '问题反馈 · OpenCELST');\n"
                + "console.log('node setThreadChrome OK');\n"
            )
            proc2 = subprocess.run([node, "-e", behavior_js], capture_output=True, text=True, check=False)
            self.assertEqual(proc2.returncode, 0, f"setThreadChrome behavior check failed: {proc2.stderr}")

    def test_issue_page_official_badge_centering_and_logo_avatar(self) -> None:
        issue_html = (ROOT_DIR / "landing" / "issue" / "index.html").read_text(encoding="utf-8")
        m_tag = re.search(r"\.chat-meta \.tag\{([^}]*)\}", issue_html)
        self.assertIsNotNone(m_tag, "Could not locate .chat-meta .tag CSS rule")
        tag_css = m_tag.group(1)
        for token in (
            "display:inline-flex",
            "align-items:center",
            "justify-content:center",
            "height:18px",
            "line-height:1",
            "text-align:center",
        ):
            self.assertIn(token, tag_css, token)
        self.assertNotIn("var(--mono)", tag_css)

        self.assertIn('<div class="chat-av" aria-hidden="true"><span class="logo"></span></div>', issue_html)
        self.assertNotIn('<div class="chat-av" aria-hidden="true">官</div>', issue_html)
        self.assertIn("margin-top:2px}", issue_html)
        self.assertIn("html[data-theme=light] .chat-av", issue_html)
        self.assertIn(".chat-av .logo{width:100%;height:100%", issue_html)


if __name__ == "__main__":
    unittest.main()
