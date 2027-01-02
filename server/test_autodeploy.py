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
            for snip_name in cwch.LEGACY_REDIRECT_SNIPPET_NAMES.values():
                self.assertFalse((snippets / snip_name).exists())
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
            self.assertIn("/login*", updated)
            self.assertIn("@oc_legacy_redir not path /.well-known/*", updated)
            self.assertIn("redir @oc_legacy_redir https://opencelst.cv/download{uri} permanent", updated)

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

        mail_dir = landing_dir / "mail"
        for fn in (
            "logo@2x.png",
            "noise.png",
            "founder1.jpg",
            "founder2.jpg",
            "bimi-logo.svg",
            "support-avatar.png",
            "copy.html",
        ):
            p = mail_dir / fn
            self.assertTrue(p.is_file(), f"Missing mail asset: {p}")
            self.assertGreater(p.stat().st_size, 0, f"Empty mail asset: {p}")
        deploy_sh = (SERVER_DIR / "deploy_remote.sh").read_text(encoding="utf-8")
        wf = (ROOT_DIR / ".github" / "workflows" / "job_deploy_vps.yml").read_text(encoding="utf-8")
        self.assertIn("landing/mail", deploy_sh)
        self.assertIn("landing/mail", wf)
        self.assertIn("landing/mail/copy.html", wf)

        copy_html = (mail_dir / "copy.html").read_text(encoding="utf-8")
        for token in (
            "-webkit-tap-highlight-color: transparent !important",
            "outline: none !important",
            "prefers-color-scheme: dark",
            "prefers-reduced-motion",
            "prefers-reduced-transparency",
            "noindex, nofollow",
            "no-referrer",
            r"/^\d{6}$/",
            "navigator.clipboard",
            "execCommand",
            "history.replaceState",
            '<span id="yr">2027</span>',
        ):
            self.assertIn(token, copy_html, f"copy.html missing {token!r}")
        self.assertNotIn("outline:2px solid", copy_html)
        if shutil.which("node"):
            m_script = re.search(r"<script>([\s\S]*?)</script>", copy_html)
            self.assertIsNotNone(m_script, "Missing inline script in landing/mail/copy.html")
            with tempfile.NamedTemporaryFile("w", suffix=".js", encoding="utf-8", delete=False) as tf:
                tf.write(m_script.group(1))
                js_path = tf.name
            try:
                proc = subprocess.run(["node", "--check", js_path], capture_output=True, text=True)
                self.assertEqual(proc.returncode, 0, f"copy.html JS syntax error: {proc.stderr}")
            finally:
                os.unlink(js_path)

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
        wf_dir = ROOT_DIR / ".github" / "workflows"
        wf_alpha = (wf_dir / "build_alpha.yml").read_text(encoding="utf-8")
        wf_stable = (wf_dir / "build_stable.yml").read_text(encoding="utf-8")
        wf_dep = (wf_dir / "job_deploy_vps.yml").read_text(encoding="utf-8")
        wf_web = (wf_dir / "job_build_web.yml").read_text(encoding="utf-8")
        wf_and = (wf_dir / "job_build_android.yml").read_text(encoding="utf-8")
        for orchestrator in (wf_alpha, wf_stable):
            self.assertIn("deploy-vps:", orchestrator)
            for upstream in (
                "lint-and-test",
                "build-web-and-deploy",
                "build-android-apk",
                "build-windows-exe",
                "build-linux-appimage",
                "build-ios",
                "build-macos",
                "publish-release",
            ):
                self.assertIn(upstream, orchestrator)
            self.assertIn("needs: [lint-and-test, build-web-and-deploy, build-android-apk, build-windows-exe, build-linux-appimage, build-ios, build-macos, publish-release]", orchestrator)
        self.assertIn("secrets.VPS_HOST", wf_dep)
        self.assertIn("secrets.VPS_SSH_KEY", wf_dep)
        self.assertIn("name: OpenCELST-Web-Bundle", wf_dep)
        self.assertIn("deploy_remote.sh", wf_dep)
        deploy_sh = (SERVER_DIR / "deploy_remote.sh").read_text(encoding="utf-8")
        self.assertIn("/var/www/opencelst-media", deploy_sh)
        self.assertIn("media-2016-2026", deploy_sh)
        self.assertIn("e62f16bcc5d69f6bad13fd0315efc7c13a101071d59a931fbd93223ca2750280", deploy_sh)
        self.assertIn("python3 tools/configure_android_release.py --root .", wf_and)
        self.assertIn(
            "python3 tools/configure_android_release.py --root . --verify --apk-dir build/app/outputs/flutter-apk",
            wf_and,
        )
        self.assertIn("build/web/_headers", wf_web)
        self.assertIn("flutter_service_worker.js", wf_web)
        wf_all = "\n".join(p.read_text(encoding="utf-8") for p in sorted(wf_dir.glob("*.yml")))
        self.assertIn("cf-cache-status", wf_dep)
        self.assertIn("_verify=", wf_dep)
        # All 7 checkout jobs must fetch external binary resources from OpenCELST-resources
        self.assertGreaterEqual(wf_all.count("tools/fetch_resources.py"), 7)
        self.assertGreaterEqual(
            wf_all.count("OPENCELST_RESOURCES_TOKEN: ${{ secrets.OPENCELST_RESOURCES_TOKEN }}"), 7
        )
        self.assertNotIn("OpenCELST_resources", wf_all)
        self.assertIn("server/assets/partA_bgm_default.mp3", wf_dep)
        self.assertIn("server/assets/partA_bgm_default.mp3", deploy_sh)
        # Graphic captcha 200 + PNG smoke checks in both local deploy and live CI verification
        self.assertIn("/api/auth/captcha?theme=", deploy_sh)
        self.assertIn("[captcha local OK]", deploy_sh)
        self.assertIn("https://api.opencelst.cv/api/auth/config", wf_dep)
        self.assertIn("https://api.opencelst.cv/api/auth/captcha?theme=", wf_dep)
        self.assertIn("https://api.opencelst.cv/api/auth/captcha/?theme=light", wf_dep)
        self.assertIn("[captcha API OK]", wf_dep)
        # Ensure we didn't disturb the 7 flutter build commands invariant
        build_count = len(
            re.findall(r"flutter build (?:web|apk|windows|linux|ios|macos)\b(?!.*--config-only)", wf_all)
        )
        self.assertEqual(build_count, 7)
        # Anti-reverse-engineering gates: web --no-source-maps + all 5 native --obfuscate
        web_builds = re.findall(r"flutter build web[^\n]*(?:\n[ \t]+--[^\n]*)*", wf_all)
        self.assertEqual(len(web_builds), 2)
        for wb in web_builds:
            self.assertIn("--no-source-maps", wb)
        for plat in ("apk", "windows", "linux", "ios", "macos"):
            m_nat = re.search(
                rf"flutter build {plat}(?!.*--config-only)[^\n]*(?:\n[ \t]+--[^\n]*)*",
                wf_all,
            )
            self.assertIsNotNone(m_nat, f"Missing native release build for {plat}")
            block = m_nat.group(0)
            self.assertIn("--obfuscate", block, f"{plat} build missing --obfuscate")
            self.assertIn("--split-debug-info=", block, f"{plat} build missing --split-debug-info=")
            self.assertIn("APP_BUILD_ID=", block, f"{plat} build missing APP_BUILD_ID")
        self.assertIn("js\\.map", cwch.APP_NOCACHE_NGINX_SNIPPET)
        self.assertIn("return 404;", cwch.APP_NOCACHE_NGINX_SNIPPET)
        # Release channel separation invariants
        wf_test = (wf_dir / "job_test.yml").read_text(encoding="utf-8")
        wf_pub = (wf_dir / "job_publish_release.yml").read_text(encoding="utf-8")
        self.assertIn("tools/release_channel.py", wf_test)
        self.assertIn("workflow_dispatch:", wf_stable)
        self.assertNotIn("\n  push:\n", wf_alpha)
        self.assertNotIn("\n  push:\n", wf_stable)
        self.assertIn('--channel "${{ inputs.channel || \'preview\' }}"', wf_test)
        self.assertIn('--event-name "${{ github.event_name }}"', wf_test)
        self.assertIn('--ref "${{ github.ref }}"', wf_test)
        self.assertIn("--scan-recent", wf_test)
        self.assertIn("deploy_production == 'true'", wf_dep)
        self.assertIn("git/refs/tags/${RELEASE_TAG}", wf_pub)
        self.assertIn("gh release delete-asset", wf_pub)
        self.assertIn("opencelst-build-id:", wf_pub)
        wf_r2 = (wf_dir / "sync_release_to_r2.yml").read_text(encoding="utf-8")
        self.assertIn("opencelst-app-version:${APP_VERSION}", wf_pub)
        self.assertIn('TITLE="OpenCELST Preview 预览版（测试通道）"', wf_pub)
        self.assertNotIn('TITLE="OpenCELST v${APP_VERSION} 预览版（Alpha 通道）"', wf_pub)
        self.assertIn("--prerelease", wf_pub)
        self.assertIn("--release-tag preview", wf_test)
        self.assertIn("--scope r2_mirror --optional", wf_r2)
        self.assertIn("--sync-latest-both", wf_r2)
        self.assertIn("--prune-stale", wf_r2)
        self.assertIn("--sync-latest-both", deploy_sh)
        self.assertIn("release retention OK", deploy_sh)
        self.assertNotIn("if ($oldReg.DisplayVersion -ne $appVer)", wf_all)
        iss = (ROOT_DIR / "tools" / "OpenCELST.iss").read_text(encoding="utf-8")
        self.assertIn("AppNumericVersion", iss)
        self.assertIn("VersionInfoVersion={#AppNumericVersion}.{#BuildNumber}", iss)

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
        self.assertIn("https://opencelst.cv/license", license_html)
        self.assertIn("default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; img-src data:", license_html)

        index_html = (landing_dir / "index.html").read_text(encoding="utf-8")
        m_res = re.search(r'<div class="m-res">(.*?)</div>', index_html, re.S)
        self.assertIsNotNone(m_res, "landing/index.html missing .m-res menu block")
        res_html = m_res.group(1)
        self.assertIn('href="https://opencelst.cv/license">MIT 许可证</a>', res_html)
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
            self.assertIn('href="https://opencelst.cv/license"', m_foot.group(1), f"landing/{rel} footer missing license link")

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

            # Legacy redirect snippet injection picks up license.opencelst.cv (NOT static nocache)
            res_hdr = cwch.apply_nginx_cache_headers(
                nginx_root=nginx_root,
                snippet_dir=snippets,
                validate_cmd=[sys.executable, "-c", "pass"],
                reload_cmd=[sys.executable, "-c", "pass"],
            )
            self.assertIn(cwch.LICENSE_DOMAIN, res_hdr["injected_domains"])
            cfg_after = cfg_path.read_text(encoding="utf-8")
            self.assertIn(cwch.LEGACY_REDIRECT_SNIPPET_NAMES[cwch.LICENSE_DOMAIN], cfg_after)
            self.assertNotIn(cwch.STATIC_NOCACHE_SNIPPET_NAME, cfg_after)
            redir_snip = (snippets / cwch.LEGACY_REDIRECT_SNIPPET_NAMES[cwch.LICENSE_DOMAIN]).read_text(encoding="utf-8")
            self.assertIn("return 301 https://opencelst.cv/license$is_args$args;", redir_snip)
            self.assertIn(".well-known", redir_snip)
            self.assertNotIn("add_header", redir_snip)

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
        self.assertIn("RELEASE_CACHE_VER = 4", dl_html)
        self.assertIn("raw.v === RELEASE_CACHE_VER", dl_html)
        self.assertIn("function isStableRelease(rel)", dl_html)
        self.assertIn("function pickLatestStableRelease(list)", dl_html)
        self.assertIn("isStableRelease(raw.data)", dl_html)
        self.assertIn("isStableRelease(cand)", dl_html)
        self.assertIn("releases?per_page=30", dl_html)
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

            m_stable = re.search(
                r"var PREVIEW_TAG_RE = .*?function pickLatestStableRelease\(list\)\{.*?\n\}",
                dl_html,
                re.S,
            )
            self.assertIsNotNone(m_stable, "Could not extract stable release helpers from download.html")
            stable_js = (
                "const PLATFORMS = [{ext:/\\.apk$/i},{ext:/\\.exe$/i},{ext:/\\.dmg$/i}];\n"
                + m_stable.group(0)
                + "\nconst assert = require('assert');\n"
                + "assert.strictEqual(isStableRelease({tag_name:'latest',name:'OpenCELST v0.0.1',prerelease:false,draft:false}), true);\n"
                + "assert.strictEqual(isStableRelease({tag_name:'v1.1.2',name:'OpenCELST v1.1.2',prerelease:false,draft:false}), true);\n"
                + "assert.strictEqual(isStableRelease({tag_name:'preview',name:'OpenCELST Preview',prerelease:true,draft:false}), false);\n"
                + "assert.strictEqual(isStableRelease({tag_name:'preview',name:'OpenCELST v1.1.2',prerelease:false,draft:false}), false);\n"
                + "assert.strictEqual(isStableRelease({tag_name:'1.1.2-alpha',name:'OpenCELST v1.1.2-alpha',prerelease:true,draft:false}), false);\n"
                + "assert.strictEqual(isStableRelease({tag_name:'v1.1.2-alpha',name:'OpenCELST v1.1.2-alpha',prerelease:false,draft:false}), false);\n"
                + "assert.strictEqual(isStableRelease({tag_name:'v1.1.2',name:'OpenCELST v1.1.2',prerelease:false,draft:true}), false);\n"
                + "assert.strictEqual(isStableRelease({tag_name:'v1.1.2',name:'OpenCELST 预览版',prerelease:false,draft:false}), false);\n"
                + "const picked = pickLatestStableRelease([\n"
                + "  {tag_name:'preview',name:'OpenCELST v1.1.2-alpha 预览版',prerelease:true,draft:false,assets:[{name:'app-arm64-v8a-release.apk'}]},\n"
                + "  {tag_name:'v1.1.2-alpha',name:'OpenCELST v1.1.2-alpha',prerelease:false,draft:false,assets:[{name:'app-arm64-v8a-release.apk'}]},\n"
                + "  {tag_name:'v1.1.2',name:'OpenCELST v1.1.2',prerelease:false,draft:true,assets:[{name:'app-arm64-v8a-release.apk'}]},\n"
                + "  {tag_name:'v1.1.1',name:'OpenCELST v1.1.1 notes',prerelease:false,draft:false,assets:[]},\n"
                + "  {tag_name:'latest',name:'OpenCELST v0.0.1',prerelease:false,draft:false,assets:[{name:'app-arm64-v8a-release.apk'}]}\n"
                + "]);\n"
                + "assert.strictEqual(picked && picked.tag_name, 'latest');\n"
                + "assert.strictEqual(pickLatestStableRelease([{tag_name:'preview',prerelease:true}]), null);\n"
                + "console.log('node isStableRelease/pickLatestStableRelease OK');\n"
            )
            proc_stable = subprocess.run([node, "-e", stable_js], capture_output=True, text=True, check=False)
            self.assertEqual(proc_stable.returncode, 0, f"node stable check failed: {proc_stable.stderr}")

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
            for label in ("在线测评", "下载", "更新日志", "许可证", "GitHub"):
                self.assertIn(label, foot_html, f"landing/{rel} footer missing {label}")
            self.assertNotIn("app.opencelst.cv/issue", foot_html, f"landing/{rel} footer must not link to issue")
            self.assertNotIn(">反馈<", foot_html, f"landing/{rel} footer must not contain 反馈 link")

        # index.html: #opensource keeps 联系我们 button without subtext sentence; .m-res plain link
        index_html = (landing_dir / "index.html").read_text(encoding="utf-8")
        self.assertNotIn("m-mail", index_html)
        self.assertNotIn("os-mail", index_html)
        self.assertNotIn("合作、题库纠错或安全披露", index_html)
        m_res = re.search(r'<div class="m-res">(.*?)</div>', index_html, re.S)
        self.assertIsNotNone(m_res, "landing/index.html missing .m-res")
        self.assertNotIn("app.opencelst.cv/issue", index_html)
        self.assertNotIn("问题反馈", m_res.group(1))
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
        self.assertNotIn("app.opencelst.cv/issue", dl_html)

        # issue/index.html is now a pure auth-gate redirecting into app/login
        issue_html = (landing_dir / "issue" / "index.html").read_text(encoding="utf-8")
        self.assertIn("app.opencelst.cv/login", issue_html)
        self.assertNotIn('id="lookup"', issue_html)
        self.assertNotIn("X-Feedback-Key", issue_html)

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
            "login/index.html",
            "signup/index.html",
        ):
            page_html = (landing_dir / rel).read_text(encoding="utf-8")
            self.assertIn("-webkit-tap-highlight-color:transparent !important", page_html, rel)
            self.assertIn("outline:none !important", page_html, rel)
            self.assertNotIn("outline:2px solid", page_html, rel)
            self.assertIn('<span id="yr">2027</span>', page_html, rel)

        for rel in ("index.html", "download.html"):
            page_html = (landing_dir / rel).read_text(encoding="utf-8")
            self.assertIn("Math.max(2027, new Date().getFullYear())", page_html, rel)
            self.assertIn("oc_auth_hint=1", page_html, rel)
            self.assertIn("app.opencelst.cv/login", page_html, rel)
            self.assertNotIn("https://login.opencelst.cv", page_html, rel)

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
        wf = (ROOT_DIR / ".github" / "workflows" / "job_deploy_vps.yml").read_text(encoding="utf-8")
        self.assertIn("--secrets-file", deploy_sh)
        self.assertIn("FEEDBACK_KEY_PEPPER", deploy_sh)
        self.assertIn("feedback_sync_ready", deploy_sh)
        self.assertIn("FEEDBACK_GH_TOKEN", wf)
        self.assertIn("GH_WEBHOOK_SECRET", wf)
        self.assertTrue("--bootstrap-vault" in wf or "--secrets-file" in wf)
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
            self.assertIn(
                "KEYS=AUTH_COOKIE_DOMAIN,AUTH_SECRET,FEEDBACK_REPO,GH_TOKEN,GH_WEBHOOK_SECRET,MAIL_FROM",
                proc.stdout,
            )
            updated = env_path.read_text(encoding="utf-8")
            self.assertIn("SPARK_API_KEY=keep-me", updated)
            self.assertIn("FEEDBACK_KEY_PEPPER=keep-pepper-xyz", updated)
            self.assertIn("AUTH_COOKIE_DOMAIN=.opencelst.cv", updated)
            self.assertIn("MAIL_FROM=OpenCELST <noreply@opencelst.cv>", updated)
            self.assertIn("GH_TOKEN=ghp_dummy_secret_value", updated)
            self.assertIn("GH_WEBHOOK_SECRET=wh_dummy_secret_value", updated)
            self.assertIn("FEEDBACK_REPO=Yuan0-o/OpenCELST-feedback", updated)
            self.assertEqual(oct(env_path.stat().st_mode & 0o777), "0o600")
            m_secret = re.search(r"^AUTH_SECRET=(.+)$", updated, re.M)
            self.assertIsNotNone(m_secret)
            first_secret = m_secret.group(1)
            # Re-running upsert must preserve existing AUTH_SECRET
            proc2 = subprocess.run(
                [sys.executable, "-", str(env_path), str(example_path), str(secrets_path)],
                input=script,
                capture_output=True,
                text=True,
                check=True,
            )
            self.assertNotIn("AUTH_SECRET", proc2.stdout)
            self.assertIn(f"AUTH_SECRET={first_secret}", env_path.read_text(encoding="utf-8"))

            # Legacy MAIL_FROM (support@) must be migrated to noreply@ on next deploy.
            legacy_env_path = Path(tmp) / ".legacy.env"
            legacy_env_path.write_text(
                "MAIL_FROM=OpenCELST Support <support@opencelst.cv>\nAUTH_SECRET=keep\nAUTH_COOKIE_DOMAIN=.opencelst.cv\nFEEDBACK_REPO=Yuan0-o/OpenCELST-feedback\nFEEDBACK_KEY_PEPPER=keep-p\n",
                encoding="utf-8",
            )
            subprocess.run(
                [sys.executable, "-", str(legacy_env_path), str(example_path), str(secrets_path)],
                input=script,
                capture_output=True,
                text=True,
                check=True,
            )
            self.assertIn("MAIL_FROM=OpenCELST <noreply@opencelst.cv>", legacy_env_path.read_text(encoding="utf-8"))

            # Existing BREVO_API_KEY in VPS .env must be preserved when absent from secrets_path,
            # and incoming MAILJET_API_KEY / MAILJET_API_SECRET must be upserted without printing values.
            env_path.write_text(
                updated + "BREVO_API_KEY=bv_existing_keep_me\n",
                encoding="utf-8",
            )
            secrets_path.write_text(
                "SMTP2GO_API_KEY=api_s2g_dummy_val\nMAILJET_API_KEY=mj_dummy_key_val\nMAILJET_API_SECRET=mj_dummy_secret_val\n",
                encoding="utf-8",
            )
            proc3 = subprocess.run(
                [sys.executable, "-", str(env_path), str(example_path), str(secrets_path)],
                input=script,
                capture_output=True,
                text=True,
                check=True,
            )
            self.assertNotIn("api_s2g_dummy_val", proc3.stdout + proc3.stderr)
            self.assertNotIn("mj_dummy_key_val", proc3.stdout + proc3.stderr)
            self.assertNotIn("mj_dummy_secret_val", proc3.stdout + proc3.stderr)
            self.assertNotIn("BREVO_API_KEY", proc3.stdout)
            self.assertIn("SMTP2GO_API_KEY", proc3.stdout)
            self.assertIn("MAILJET_API_KEY", proc3.stdout)
            self.assertIn("MAILJET_API_SECRET", proc3.stdout)
            updated3 = env_path.read_text(encoding="utf-8")
            self.assertIn("BREVO_API_KEY=bv_existing_keep_me", updated3)
            self.assertIn("SMTP2GO_API_KEY=api_s2g_dummy_val", updated3)
            self.assertIn("MAILJET_API_KEY=mj_dummy_key_val", updated3)
            self.assertIn("MAILJET_API_SECRET=mj_dummy_secret_val", updated3)

        deploy_src = (ROOT_DIR / "server" / "deploy_remote.sh").read_text(encoding="utf-8")
        for needle in (
            'senders.get("noreply") == "noreply@opencelst.cv"',
            'senders.get("hello") == "hello@opencelst.cv"',
            'senders.get("support") == "support@opencelst.cv"',
            'senders.get("reply_to") == "support@opencelst.cv"',
            "mail_ops.setup_cloudflare_routing(env)",
            "mail_ops.load_env()",
            "mail_ops.setup_smtp2go_dns(env)",
            "mail_ops.setup_providers(env)",
            "mail_ops.run_smoke_test(",
            "mail_ops.run_failover_test(",
            '["brevo", "resend", "smtp2go"]',
        ):
            self.assertIn(needle, deploy_src, f"deploy_remote.sh missing {needle}")

    def test_issue_gate_login_signup_and_in_app_issue_contracts(self) -> None:
        landing_dir = ROOT_DIR / "landing"
        issue_html = (landing_dir / "issue" / "index.html").read_text(encoding="utf-8")
        login_html = (landing_dir / "login" / "index.html").read_text(encoding="utf-8")
        signup_html = (landing_dir / "signup" / "index.html").read_text(encoding="utf-8")

        # issue page must be a strict auth gate with zero legacy form/key bypass
        for tok in (
            "https://api.opencelst.cv/api/auth/me",
            "credentials:'include'",
            "cache:'no-store'",
            "https://app.opencelst.cv/login?next=",
            "https://app.opencelst.cv/",
            "e.persisted",
            "location.reload()",
        ):
            self.assertIn(tok, issue_html, tok)
        for removed in ('id="lookup"', 'id="form"', "X-Feedback-Key", "oc-feedback-tickets", "https://login.opencelst.cv"):
            self.assertNotIn(removed, issue_html, removed)

        # login & signup pages enforce single session, safe next URL, PoW, unbound-email warning
        for tok in (
            "/api/auth/login",
            "/api/auth/me",
            "/api/auth/logout",
            "/api/auth/password-reset",
            'id="loginChecking"',
            'id="loginForm" novalidate hidden',
            "[hidden]{display:none !important}",
            "safeNextUrl",
            "BroadcastChannel('oc-auth')",
            "https://app.opencelst.cv/signup",
            "e.persisted",
        ):
            self.assertIn(tok, login_html, tok)
        self.assertNotIn("https://signup.opencelst.cv", login_html)

        for tok in (
            "/api/auth/register",
            "/api/auth/challenge",
            "/api/auth/email/send-code",
            "solvePow",
            "noEmailAlert",
            "永远失去该账号的访问权限，无法找回",
            "https://app.opencelst.cv/login",
            "e.persisted",
            "clientAppBanner",
            "clientBannerDownload",
            "dismissClientBanner",
            "https://opencelst.cv/download",
            "syncClientBanner",
        ):
            self.assertIn(tok, signup_html, tok)
        for tok in (
            "clientAppBanner",
            "clientBannerDownload",
            "dismissClientBanner",
            "https://opencelst.cv/download",
            "syncClientBanner",
            "account_banned",
        ):
            self.assertIn(tok, login_html, tok)
        self.assertNotIn("https://login.opencelst.cv", signup_html)
        self.assertNotIn("系统将为你自动生成唯一 8 位数字用户 ID", signup_html)
        self.assertNotIn("自动生成唯一 8 位数字用户 ID", signup_html)

        # In-app issue screen preserves modern iOS issue UI without access keys
        issue_dart = (ROOT_DIR / "lib" / "ui" / "screens" / "issue_screen.dart").read_text(encoding="utf-8")
        for tok in ("我的工单", "提交反馈", "官方", "listIssues", "createIssue", "getIssueThread", "replyIssue"):
            self.assertIn(tok, issue_dart, tok)
        self.assertNotIn("X-Feedback-Key", issue_dart)

        # Cache header tool manages canonical paths & legacy redirects with no-store
        self.assertIn("login.opencelst.cv", cwch.ALL_DOMAINS)
        self.assertIn("signup.opencelst.cv", cwch.ALL_DOMAINS)
        self.assertIn("no-store", cwch.STATIC_NOCACHE_NGINX_SNIPPET)
        self.assertIn("no-store", cwch.CADDY_STATIC_NOCACHE_BLOCK)

        # Node syntax verification on all three auth/gate inline scripts
        node = shutil.which("node")
        if node:
            for name, content in (("issue", issue_html), ("login", login_html), ("signup", signup_html)):
                m_script = re.search(r"<script>\n(\(function\(\)\{.*?\}\)\(\);)\n</script>", content, re.S)
                self.assertIsNotNone(m_script, f"Missing inline script in {name}/index.html")
                proc = subprocess.run(
                    [node, "-e", f"new Function({m_script.group(1)!r});"],
                    capture_output=True,
                    text=True,
                    check=False,
                )
                self.assertEqual(proc.returncode, 0, f"{name} JS syntax error: {proc.stderr}")

            # Verify safeNextUrl rejects /login and /signup loops while allowing /issue and /
            m_safe = re.search(
                r"var DEFAULT_NEXT = .*?;\nfunction safeNextUrl\(raw\)\{.*?\n\}",
                login_html,
                re.S,
            )
            self.assertIsNotNone(m_safe, "Missing safeNextUrl in login/index.html")
            safe_js = (
                "const location = { href: 'https://app.opencelst.cv/login' };\n"
                + m_safe.group(0)
                + "\nconst assert = require('assert');\n"
                + "assert.strictEqual(safeNextUrl('https://app.opencelst.cv/login'), 'https://app.opencelst.cv/');\n"
                + "assert.strictEqual(safeNextUrl('https://app.opencelst.cv/login/index.html?x=1'), 'https://app.opencelst.cv/');\n"
                + "assert.strictEqual(safeNextUrl('https://app.opencelst.cv/signup'), 'https://app.opencelst.cv/');\n"
                + "assert.strictEqual(safeNextUrl('https://login.opencelst.cv/'), 'https://app.opencelst.cv/');\n"
                + "assert.strictEqual(safeNextUrl('https://signup.opencelst.cv/'), 'https://app.opencelst.cv/');\n"
                + "assert.strictEqual(safeNextUrl('https://app.opencelst.cv/issue?ticket=OC-12345678'), 'https://app.opencelst.cv/issue?ticket=OC-12345678');\n"
                + "assert.strictEqual(safeNextUrl('https://evil.example/phish'), 'https://app.opencelst.cv/');\n"
                + "assert.strictEqual(safeNextUrl('http://localhost:8080/login'), 'https://app.opencelst.cv/');\n"
                + "assert.strictEqual(safeNextUrl('http://localhost:8080/issue'), 'http://localhost:8080/issue');\n"
                + "console.log('node safeNextUrl OK');\n"
            )
            proc_safe = subprocess.run([node, "-e", safe_js], capture_output=True, text=True, check=False)
            self.assertEqual(proc_safe.returncode, 0, f"safeNextUrl check failed: {proc_safe.stderr}")

            # Verify isHomeUrl does not hijack app.opencelst.cv/ when clicked from app.opencelst.cv/login
            m_home = re.search(r"function isHomeUrl\(u\)\{.*?\n\}", login_html, re.S)
            self.assertIsNotNone(m_home, "Missing isHomeUrl in login/index.html")
            home_js = (
                "const location = { origin: 'https://app.opencelst.cv', pathname: '/login' };\n"
                + m_home.group(0)
                + "\nconst assert = require('assert');\n"
                + "assert.strictEqual(isHomeUrl(new URL('https://app.opencelst.cv/')), false);\n"
                + "assert.strictEqual(isHomeUrl(new URL('https://app.opencelst.cv/index.html')), false);\n"
                + "assert.strictEqual(isHomeUrl(new URL('https://opencelst.cv/')), true);\n"
                + "assert.strictEqual(isHomeUrl(new URL('https://www.opencelst.cv/')), true);\n"
                + "assert.strictEqual(isHomeUrl(new URL('https://opencelst.cv/download')), false);\n"
                + "console.log('node isHomeUrl OK');\n"
            )
            proc_home = subprocess.run([node, "-e", home_js], capture_output=True, text=True, check=False)
            self.assertEqual(proc_home.returncode, 0, f"isHomeUrl check failed: {proc_home.stderr}")

    def test_two_domain_snippets_legacy_redirects_and_deploy_contract(self) -> None:
        # 1) Canonical snippets contain exact-match subpath rules + try_files + convenience 301s
        for slug in ("login", "signup", "issue"):
            self.assertIn(f"location = /{slug} {{", cwch.APP_NOCACHE_NGINX_SNIPPET)
            self.assertIn(f"try_files /{slug}/index.html =404;", cwch.APP_NOCACHE_NGINX_SNIPPET)
        for slug in ("download", "changelog", "license"):
            self.assertIn(f"location = /{slug} {{", cwch.STATIC_NOCACHE_NGINX_SNIPPET)
            self.assertIn(f"try_files /{slug}/index.html =404;", cwch.STATIC_NOCACHE_NGINX_SNIPPET)
        self.assertIn("location = /download.html {\n    return 301 https://opencelst.cv/download$is_args$args;", cwch.STATIC_NOCACHE_NGINX_SNIPPET)
        for slug in ("issue", "login", "signup"):
            self.assertIn(f"return 301 https://app.opencelst.cv/{slug}$is_args$args;", cwch.STATIC_NOCACHE_NGINX_SNIPPET)

        # 2) Legacy redirect snippets never inject into a server block sharing a canonical domain
        shared_vhost = """
server {
    listen 443 ssl;
    server_name opencelst.cv download.opencelst.cv;
    root /var/www/opencelst-landing;
    index index.html;
}
server {
    listen 443 ssl;
    server_name changelog.opencelst.cv;
    root /var/www/opencelst-changelog;
    index index.html;
}
"""
        with tempfile.TemporaryDirectory() as td:
            nginx_root = Path(td)
            enabled = nginx_root / "sites-enabled"
            snippets = nginx_root / "snippets"
            enabled.mkdir()
            (enabled / "sites.conf").write_text(shared_vhost, encoding="utf-8")

            res = cwch.apply_nginx_cache_headers(
                nginx_root=nginx_root,
                snippet_dir=snippets,
                validate_cmd=[sys.executable, "-c", "pass"],
                reload_cmd=[sys.executable, "-c", "pass"],
            )
            self.assertTrue(res["reloaded"])
            sites_text = (enabled / "sites.conf").read_text(encoding="utf-8")
            self.assertIn(cwch.STATIC_NOCACHE_SNIPPET_NAME, sites_text)
            self.assertNotIn(cwch.LEGACY_REDIRECT_SNIPPET_NAMES[cwch.DOWNLOAD_DOMAIN], sites_text)
            self.assertIn(cwch.LEGACY_REDIRECT_SNIPPET_NAMES[cwch.CHANGELOG_DOMAIN], sites_text)

            # Second run is idempotent
            res2 = cwch.apply_nginx_cache_headers(
                nginx_root=nginx_root,
                snippet_dir=snippets,
                validate_cmd=[sys.executable, "-c", "pass"],
                reload_cmd=[sys.executable, "-c", "pass"],
            )
            self.assertFalse(res2["reloaded"])
            self.assertFalse(res2["snippets_changed"])

        # 3) deploy_remote.sh stages login/signup/issue into web bundle, syncs download/changelog/license under LANDING_ROOT, and writes legacy redirect stubs
        deploy_sh = (SERVER_DIR / "deploy_remote.sh").read_text(encoding="utf-8")
        self.assertIn("for sub in login signup issue; do", deploy_sh)
        self.assertIn('install -m 0644 "$src_page" "$BUNDLE_DIR/web/${sub}/index.html"', deploy_sh)
        self.assertIn('"${LANDING_ROOT}/download"', deploy_sh)
        self.assertIn('"${LANDING_ROOT}/changelog"', deploy_sh)
        self.assertIn('"${LANDING_ROOT}/license"', deploy_sh)
        self.assertIn("sync_legacy_redirect", deploy_sh)
        self.assertNotIn("--ensure-static-vhost", deploy_sh)
        self.assertIn("umask 022", deploy_sh)
        self.assertEqual(deploy_sh.count('run_priv install -d -m 0755 "$target_dir"'), 2)
        self.assertEqual(deploy_sh.count('run_priv chmod 0755 "$target_dir"'), 2)

    def test_apply_nginx_cache_headers_auto_provisions_exercise_vhost(self) -> None:
        from unittest import mock

        with tempfile.TemporaryDirectory() as td:
            nginx_root = Path(td)
            avail = nginx_root / "sites-available"
            enabled = nginx_root / "sites-enabled"
            snippets = nginx_root / "snippets"
            avail.mkdir()
            enabled.mkdir()
            ex_root = nginx_root / "www" / "opencelst-exercise"
            ex_root.mkdir(parents=True)
            (ex_root / "index.html").write_text("<html>exercise</html>", encoding="utf-8")
            tpl = avail / "opencelst-landing.conf"
            tpl.write_text(
                """
server {
    listen 443 ssl;
    server_name opencelst.cv;
    root /var/www/opencelst-landing;
    index index.html;
}
""",
                encoding="utf-8",
            )
            (enabled / "opencelst-landing.conf").symlink_to(tpl)

            with mock.patch.dict(os.environ, {"VPS_EXERCISE_ROOT": str(ex_root)}):
                res = cwch.apply_nginx_cache_headers(
                    nginx_root=nginx_root,
                    snippet_dir=snippets,
                    validate_cmd=[sys.executable, "-c", "pass"],
                    reload_cmd=[sys.executable, "-c", "pass"],
                )

            ex_cfg = avail / "opencelst-exercise.conf"
            ex_link = enabled / "opencelst-exercise.conf"
            self.assertTrue(ex_cfg.is_file(), "exercise vhost config should be created")
            self.assertTrue(ex_link.is_symlink(), "exercise vhost symlink should be created")
            cfg_text = ex_cfg.read_text(encoding="utf-8")
            self.assertIn("server_name exercise.opencelst.cv;", cfg_text)
            self.assertIn(f"root {ex_root};", cfg_text)
            self.assertIn(cwch.EXERCISE_DOMAIN, res["injected_domains"])

        # (a) Cloning changelog vhost with redirect snippet(s) must NOT copy the 301 include
        with tempfile.TemporaryDirectory() as td:
            nginx_root = Path(td)
            avail = nginx_root / "sites-available"
            enabled = nginx_root / "sites-enabled"
            snippets = nginx_root / "snippets"
            avail.mkdir()
            enabled.mkdir()
            ex_root = nginx_root / "www" / "opencelst-exercise"
            ex_root.mkdir(parents=True)
            (ex_root / "index.html").write_text("<html>exercise</html>", encoding="utf-8")
            redirect_snippet = cwch.LEGACY_REDIRECT_SNIPPET_NAMES[cwch.CHANGELOG_DOMAIN]
            tpl = avail / "opencelst-changelog.conf"
            tpl.write_text(
                f"""
server {{
    listen 80;
    server_name changelog.opencelst.cv;
    include /etc/nginx/snippets/{redirect_snippet};
}}
server {{
    listen 443 ssl;
    server_name changelog.opencelst.cv;
    root /var/www/opencelst-changelog;
    index index.html;
    include /etc/nginx/snippets/{redirect_snippet};
    include /etc/nginx/snippets/opencelst-legacy-redirect-changelog.conf;
}}
""",
                encoding="utf-8",
            )
            (enabled / "opencelst-changelog.conf").symlink_to(tpl)

            with mock.patch.dict(os.environ, {"VPS_EXERCISE_ROOT": str(ex_root)}):
                res = cwch.apply_nginx_cache_headers(
                    nginx_root=nginx_root,
                    snippet_dir=snippets,
                    validate_cmd=[sys.executable, "-c", "pass"],
                    reload_cmd=[sys.executable, "-c", "pass"],
                )

            ex_cfg = avail / "opencelst-exercise.conf"
            cfg_text = ex_cfg.read_text(encoding="utf-8")
            self.assertNotIn(redirect_snippet, cfg_text)
            self.assertNotIn("opencelst-legacy-redirect-changelog.conf", cfg_text)
            self.assertIn(cwch.STATIC_NOCACHE_SNIPPET_NAME, cfg_text)
            self.assertIn(cwch.EXERCISE_DOMAIN, res["injected_domains"])

        # (b) Existing opencelst-exercise.conf with stray redirect include(s) (including port-80 block) is repaired automatically
        with tempfile.TemporaryDirectory() as td:
            nginx_root = Path(td)
            avail = nginx_root / "sites-available"
            enabled = nginx_root / "sites-enabled"
            snippets = nginx_root / "snippets"
            avail.mkdir()
            enabled.mkdir()
            ex_root = nginx_root / "www" / "opencelst-exercise"
            ex_root.mkdir(parents=True)
            (ex_root / "index.html").write_text("<html>exercise</html>", encoding="utf-8")
            redirect_snippet = cwch.LEGACY_REDIRECT_SNIPPET_NAMES[cwch.CHANGELOG_DOMAIN]
            ex_cfg = avail / "opencelst-exercise.conf"
            ex_cfg.write_text(
                f"""
server {{
    listen 80;
    server_name exercise.opencelst.cv;
    include /etc/nginx/snippets/{redirect_snippet};
}}
server {{
    listen 443 ssl;
    server_name exercise.opencelst.cv;
    root {ex_root};
    index index.html;
    include /etc/nginx/snippets/{redirect_snippet};
    include /etc/nginx/snippets/opencelst-legacy-redirect-changelog.conf;
}}
""",
                encoding="utf-8",
            )
            (enabled / "opencelst-exercise.conf").symlink_to(ex_cfg)

            with mock.patch.dict(os.environ, {"VPS_EXERCISE_ROOT": str(ex_root)}):
                res = cwch.apply_nginx_cache_headers(
                    nginx_root=nginx_root,
                    snippet_dir=snippets,
                    validate_cmd=[sys.executable, "-c", "pass"],
                    reload_cmd=[sys.executable, "-c", "pass"],
                )

            self.assertTrue(res["reloaded"])
            repaired_text = ex_cfg.read_text(encoding="utf-8")
            self.assertNotIn(redirect_snippet, repaired_text)
            self.assertNotIn("opencelst-legacy-redirect-changelog.conf", repaired_text)
            self.assertIn(cwch.STATIC_NOCACHE_SNIPPET_NAME, repaired_text)
            self.assertIn(cwch.EXERCISE_DOMAIN, res["injected_domains"])

    def test_deploy_remote_online_bank_reset_and_r2_sync_contract(self) -> None:
        deploy_sh = (SERVER_DIR / "deploy_remote.sh").read_text(encoding="utf-8")
        self.assertIn("purge_r2_exercises.py", deploy_sh)
        self.assertIn("ALLOW_DESTRUCTIVE_BANK_RESET", deploy_sh)
        self.assertIn("--allow-bank-reset", deploy_sh)
        self.assertIn("--also-purge-local-online-data", deploy_sh)
        self.assertIn("--allow-unconfigured", deploy_sh)
        self.assertIn("--sync-catalog", deploy_sh)
        self.assertIn(".online_bank_reset_v3.json", deploy_sh)
        self.assertIn('cid.startswith("ci-verify-")', deploy_sh)
        # Ensure chown happens before run_as_api_user purge inside [D0]
        d0_start = deploy_sh.index("=== [D0]")
        d_start = deploy_sh.index("=== [D]")
        d0_block = deploy_sh[d0_start:d_start]
        self.assertLess(d0_block.index("chown -R"), d0_block.index("purge_r2_exercises.py"))
        reset_block = d0_block[d0_block.index('RESET_STAMP='):]
        self.assertIn('ALLOW_DESTRUCTIVE_BANK_RESET}" = "1"', reset_block)
        self.assertIn("--backup-only", reset_block)
        self.assertIn("--backup-dir", reset_block)
        self.assertIn("backup_manifest.json", reset_block)
        self.assertIn("--restore-from", reset_block)
        self.assertLess(reset_block.index("--backup-only"), reset_block.index("--apply"))
        self.assertLess(reset_block.index("backup_manifest.json"), reset_block.index("--apply"))
        self.assertLess(reset_block.index("--apply"), reset_block.index("--restore-from"))
        self.assertIn("online-2026-12-29-", d0_block)
        # Ensure non-reset path runs rearrange_r2_papers before seed_online_bank.py
        else_start = d0_block.index("  else\n")
        else_end = d0_block.index("\n  fi\n", else_start)
        else_block = d0_block[else_start:else_end]
        self.assertIn("run_r2_rearrange_if_needed", else_block)
        self.assertLess(
            else_block.index("run_r2_rearrange_if_needed"),
            else_block.index("seed_online_bank.py"),
        )
        # Ensure VPS deploy job has extended timeout and SSH keepalive
        wf = (ROOT_DIR / ".github" / "workflows" / "job_deploy_vps.yml").read_text(encoding="utf-8")
        deploy_job_block = wf[wf.index("name: 9. Auto-Deploy to VPS"):]
        self.assertIn("timeout-minutes: 45", deploy_job_block)
        self.assertIn("ServerAliveInterval=30", deploy_job_block)
        self.assertIn("ServerAliveCountMax=10", deploy_job_block)
        self.assertIn("--prune-local-after-r2", reset_block)
        self.assertIn("--prune-local-after-r2", else_block)

    def test_sync_release_to_r2_workflow_contract(self) -> None:
        wf_path = ROOT_DIR / ".github" / "workflows" / "sync_release_to_r2.yml"
        self.assertTrue(wf_path.is_file())
        wf = wf_path.read_text(encoding="utf-8")
        self.assertIn("workflow_dispatch:", wf)
        self.assertIn("workflow_call:", wf)
        self.assertNotIn("\n  release:\n", wf)
        self.assertIn("mirror_release_to_r2.py", wf)
        self.assertIn("--sync-latest-both", wf)
        self.assertIn("--prune-stale", wf)

    def test_deploy_remote_orphan_cleanup_memory_and_no_secret_dart_defines(self) -> None:
        deploy_sh = (SERVER_DIR / "deploy_remote.sh").read_text(encoding="utf-8")
        self.assertIn("purge_orphaned_account_data", deploy_sh)
        self.assertIn("assistant_assets", deploy_sh)
        self.assertIn("free -m", deploy_sh)
        self.assertIn("VmRSS", deploy_sh)
        self.assertIn("MemoryHigh=380M", deploy_sh)
        # Ensure live ai-gen download verification sends non-default User-Agent for Cloudflare R2 302 redirects
        dl_idx = deploy_sh.index("/api/generate-paper/jobs/{job_id}/download")
        dl_snippet = deploy_sh[dl_idx:dl_idx + 220]
        self.assertIn("OpenCELST-Deploy-Verify/1.0", dl_snippet)

        wf_all = "\n".join(p.read_text(encoding="utf-8") for p in sorted((ROOT_DIR / ".github" / "workflows").glob("*.yml")))
        dart_define_lines = [ln for ln in wf_all.splitlines() if "--dart-define=" in ln]
        self.assertTrue(dart_define_lines)
        for ln in dart_define_lines:
            for secret_name in ("XF_KEY_POOL_B64", "SPARK_API_KEY", "R2_SECRET_ACCESS_KEY", "R2_ACCESS_KEY_ID"):
                self.assertNotIn(secret_name, ln, f"Secret {secret_name} must never be passed via --dart-define: {ln}")


if __name__ == "__main__":
    unittest.main()
