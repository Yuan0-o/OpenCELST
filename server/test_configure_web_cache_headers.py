#!/usr/bin/env python3
"""Unit tests for server/configure_web_cache_headers.py."""
from __future__ import annotations

import io
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

_ROOT = Path(__file__).resolve().parent.parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from server import configure_web_cache_headers as cwc  # noqa: E402


class ConfigureWebCacheHeadersTests(unittest.TestCase):
    def test_snippet_renderers(self) -> None:
        redir = cwc.render_legacy_redirect_nginx_snippet("https://opencelst.cv/download")
        self.assertIn("return 301 https://opencelst.cv/download$is_args$args;", redir)
        self.assertIn("/\\.well-known/", redir)

        hdr = cwc._nginx_nocache_headers_block()
        self.assertIn("Cache-Control", hdr)
        self.assertIn("Cloudflare-CDN-Cache-Control", hdr)

        locs = cwc._nginx_subpath_locations(["login", "signup"], cache_control="no-store")
        self.assertIn("location = /login {", locs)
        self.assertIn("location = /login/index.html {", locs)
        self.assertIn("location = /signup/ {", locs)

    def test_strip_comments_preserve_len(self) -> None:
        src = 'server_name "a#b" \'c\\\'#d\'; # trailing comment\nroot /var/www;'
        stripped = cwc._strip_comments_preserve_len(src)
        self.assertEqual(len(stripped), len(src))
        self.assertIn('"a#b"', stripped)
        self.assertIn("'c\\'#d'", stripped)
        self.assertNotIn("trailing comment", stripped)
        self.assertIn("root /var/www;", stripped)

    def test_parse_nginx_server_blocks_nested_and_comments(self) -> None:
        conf = """
# server { server_name fake.example.com; root /fake; }
server {
    listen 443 ssl;
    server_name opencelst.cv www.opencelst.cv;
    root /var/www/opencelst-landing;
    location /api {
        root /var/www/should-ignore;
        if ($arg_x = 1) { return 200; }
    }
}
"""
        blocks = cwc.parse_nginx_server_blocks(conf)
        self.assertEqual(len(blocks), 1)
        self.assertEqual(blocks[0].server_names, ["opencelst.cv", "www.opencelst.cv"])
        self.assertEqual(blocks[0].root, "/var/www/opencelst-landing")

    def test_discover_and_resolve_webroots_precedence(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            nginx_dir = Path(td) / "sites-enabled"
            nginx_dir.mkdir(parents=True)
            (nginx_dir / "site.conf").write_text(
                "server {\n  server_name app.opencelst.cv;\n  root /srv/nginx-app;\n}\n",
                encoding="utf-8",
            )
            caddyfile = Path(td) / "Caddyfile"
            caddyfile.write_text(
                "app.opencelst.cv {\n  root * /srv/caddy-app\n}\n"
                "opencelst.cv {\n  root * /srv/caddy-landing\n}\n",
                encoding="utf-8",
            )
            self.assertEqual(cwc.discover_nginx_webroots([nginx_dir]), {"app.opencelst.cv": "/srv/nginx-app"})
            self.assertEqual(
                cwc.discover_caddy_webroots(caddyfile),
                {"app.opencelst.cv": "/srv/caddy-app", "opencelst.cv": "/srv/caddy-landing"},
            )
            # Without env override: Nginx wins over Caddy for app, Caddy fills landing
            resolved = cwc.resolve_all_webroots(
                nginx_dirs=[nginx_dir],
                caddyfile=caddyfile,
                env={},
            )
            self.assertEqual(resolved["app.opencelst.cv"], "/srv/nginx-app")
            self.assertEqual(resolved["opencelst.cv"], "/srv/caddy-landing")

            # Env override wins over both
            resolved_env = cwc.resolve_all_webroots(
                nginx_dirs=[nginx_dir],
                caddyfile=caddyfile,
                env={"VPS_APP_WEB_ROOT": "/srv/env-app"},
            )
            self.assertEqual(resolved_env["app.opencelst.cv"], "/srv/env-app")

    def test_inject_nginx_snippet_idempotent_and_canonical_guard(self) -> None:
        cfg = (
            "server {\n"
            "  server_name app.opencelst.cv download.opencelst.cv;\n"
            "  root /var/www/app;\n"
            "}\n"
            "server {\n"
            "  server_name api.opencelst.cv;\n"
            "  location / { proxy_pass http://127.0.0.1:8000; }\n"
            "}\n"
        )
        updated, doms = cwc.inject_nginx_snippet_into_text(
            cfg,
            {"app.opencelst.cv": "/etc/nginx/snippets/app.conf", "download.opencelst.cv": "/etc/nginx/snippets/redir.conf"},
            domain_to_extra_snippets={"api.opencelst.cv": ["/etc/nginx/snippets/media.conf"]},
        )
        self.assertIn("include /etc/nginx/snippets/app.conf;", updated)
        self.assertIn("include /etc/nginx/snippets/media.conf;", updated)
        # Canonical domain block must NOT receive legacy redirect snippet
        self.assertNotIn("redir.conf", updated)
        self.assertEqual(set(doms), {"app.opencelst.cv", "api.opencelst.cv"})

        # Second pass is a no-op
        updated2, doms2 = cwc.inject_nginx_snippet_into_text(
            updated,
            {"app.opencelst.cv": "/etc/nginx/snippets/app.conf"},
            domain_to_extra_snippets={"api.opencelst.cv": ["/etc/nginx/snippets/media.conf"]},
        )
        self.assertEqual(updated2, updated)
        self.assertEqual(doms2, [])

    def test_apply_nginx_cache_headers_dry_run_and_idempotent(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            nroot = Path(td) / "nginx"
            sites = nroot / "sites-enabled"
            sites.mkdir(parents=True)
            vhost = sites / "opencelst.conf"
            vhost.write_text(
                "server {\n  server_name opencelst.cv;\n  root /var/www/landing;\n}\n",
                encoding="utf-8",
            )
            dry = cwc.apply_nginx_cache_headers(
                nginx_root=nroot,
                validate_cmd=[sys.executable, "-c", "pass"],
                reload_cmd=[sys.executable, "-c", "pass"],
                dry_run=True,
            )
            self.assertTrue(dry["dry_run"])
            self.assertFalse(dry["reloaded"])
            self.assertFalse((nroot / "snippets").exists())

            res = cwc.apply_nginx_cache_headers(
                nginx_root=nroot,
                validate_cmd=[sys.executable, "-c", "pass"],
                reload_cmd=[sys.executable, "-c", "pass"],
                dry_run=False,
            )
            self.assertTrue(res["reloaded"])
            self.assertTrue((nroot / "snippets" / cwc.STATIC_NOCACHE_SNIPPET_NAME).is_file())
            self.assertIn("include ", vhost.read_text(encoding="utf-8"))

            res2 = cwc.apply_nginx_cache_headers(
                nginx_root=nroot,
                validate_cmd=[sys.executable, "-c", "pass"],
                reload_cmd=[sys.executable, "-c", "pass"],
                dry_run=False,
            )
            self.assertFalse(res2["reloaded"])
            self.assertEqual(res2["changed_files"], [])

    def test_caddy_inject_and_apply_idempotent(self) -> None:
        caddy_text = (
            "app.opencelst.cv {\n  root * /srv/app\n}\n"
            "opencelst.cv {\n  root * /srv/landing\n}\n"
            "download.opencelst.cv {\n  respond \"old\"\n}\n"
        )
        updated, changed = cwc.inject_caddy_nocache(caddy_text)
        self.assertTrue(changed)
        self.assertIn("redir @oc_legacy_redir https://opencelst.cv/download{uri} permanent", updated)
        updated2, changed2 = cwc.inject_caddy_nocache(updated)
        self.assertFalse(changed2)
        self.assertEqual(updated2, updated)

        with tempfile.TemporaryDirectory() as td:
            cf = Path(td) / "Caddyfile"
            cf.write_text(caddy_text, encoding="utf-8")
            r = cwc.apply_caddy_cache_headers(
                caddyfile=cf,
                validate_cmd=[sys.executable, "-c", "pass"],
                reload_cmd=[sys.executable, "-c", "pass"],
            )
            self.assertTrue(r["changed"])
            self.assertTrue(r["reloaded"])
            r2 = cwc.apply_caddy_cache_headers(
                caddyfile=cf,
                validate_cmd=[sys.executable, "-c", "pass"],
                reload_cmd=[sys.executable, "-c", "pass"],
            )
            self.assertFalse(r2["changed"])

    def test_clone_and_ensure_nginx_static_vhost(self) -> None:
        self.assertEqual(
            cwc._derive_cloned_webroot("/var/www/opencelst-changelog", "changelog.opencelst.cv", "exercise.opencelst.cv"),
            "/var/www/opencelst-exercise",
        )
        raw_block = (
            "server {\n"
            "    server_name changelog.opencelst.cv;\n"
            "    root /var/www/opencelst-changelog;\n"
            "    ssl_certificate /nonexistent/changelog.opencelst.cv/fullchain.pem;\n"
            "}\n"
        )
        rewritten = cwc._rewrite_cloned_nginx_block(
            raw_block,
            "changelog.opencelst.cv",
            "exercise.opencelst.cv",
            "/var/www/opencelst-changelog",
            "/var/www/opencelst-exercise",
        )
        self.assertIn("server_name exercise.opencelst.cv;", rewritten)
        self.assertIn("root /var/www/opencelst-exercise;", rewritten)
        # Missing per-domain SSL cert is preserved to prevent nginx -t failures
        self.assertIn("/nonexistent/changelog.opencelst.cv/fullchain.pem", rewritten)

        with tempfile.TemporaryDirectory() as td:
            nroot = Path(td) / "nginx"
            sites = nroot / "sites-enabled"
            sites.mkdir(parents=True)
            (sites / "changelog.conf").write_text(raw_block, encoding="utf-8")
            ex_root = Path(td) / "ex"

            created = cwc.ensure_nginx_static_vhost(
                "exercise.opencelst.cv",
                nginx_root=nroot,
                root_override=ex_root,
                validate_cmd=[sys.executable, "-c", "pass"],
                reload_cmd=[sys.executable, "-c", "pass"],
            )
            self.assertTrue(created["created"])
            self.assertTrue(created["reloaded"])
            self.assertTrue(ex_root.is_dir())

            # Second call is idempotent
            second = cwc.ensure_nginx_static_vhost(
                "exercise.opencelst.cv",
                nginx_root=nroot,
                root_override=ex_root,
                validate_cmd=[sys.executable, "-c", "pass"],
                reload_cmd=[sys.executable, "-c", "pass"],
            )
            self.assertFalse(second["created"])

    def test_releases_nginx_snippet_and_attachment(self) -> None:
        self.assertIn("location ^~ /releases/", cwc.RELEASES_NGINX_SNIPPET)
        self.assertIn("/var/www/opencelst-releases/", cwc.RELEASES_NGINX_SNIPPET)
        self.assertNotIn("try_files", cwc.RELEASES_NGINX_SNIPPET)
        with tempfile.TemporaryDirectory() as td:
            nroot = Path(td) / "nginx"
            sites = nroot / "sites-enabled"
            sites.mkdir(parents=True)
            (sites / "api.conf").write_text(
                "server {\n  server_name api.opencelst.cv;\n  location / { proxy_pass http://127.0.0.1:8000; }\n}\n",
                encoding="utf-8",
            )
            (sites / "landing.conf").write_text(
                "server {\n  server_name opencelst.cv;\n  root /var/www/landing;\n}\n",
                encoding="utf-8",
            )
            cwc.apply_nginx_cache_headers(
                nginx_root=nroot,
                validate_cmd=[sys.executable, "-c", "pass"],
                reload_cmd=[sys.executable, "-c", "pass"],
            )
            self.assertTrue((nroot / "snippets" / cwc.RELEASES_SNIPPET_NAME).is_file())
            self.assertIn(cwc.RELEASES_SNIPPET_NAME, (sites / "api.conf").read_text(encoding="utf-8"))
            self.assertIn(cwc.RELEASES_SNIPPET_NAME, (sites / "landing.conf").read_text(encoding="utf-8"))
            api_uploads_path = nroot / "snippets" / cwc.API_UPLOADS_SNIPPET_NAME
            self.assertTrue(api_uploads_path.is_file())
            self.assertIn("client_max_body_size 25m;", api_uploads_path.read_text(encoding="utf-8"))
            self.assertIn(cwc.API_UPLOADS_SNIPPET_NAME, (sites / "api.conf").read_text(encoding="utf-8"))

    def test_api_uploads_avoids_duplicate_client_max_body_size(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            nroot = Path(td) / "nginx"
            sites = nroot / "sites-enabled"
            sites.mkdir(parents=True)
            api_conf = sites / "api.conf"
            stale_inc = f"    include {nroot}/snippets/{cwc.API_UPLOADS_SNIPPET_NAME};\n"
            api_conf.write_text(
                "server {\n"
                "    server_name api.opencelst.cv;\n"
                "    client_max_body_size 10m;\n"
                + stale_inc
                + "    location / { proxy_pass http://127.0.0.1:8000; }\n"
                "}\n",
                encoding="utf-8",
            )
            cwc.apply_nginx_cache_headers(
                nginx_root=nroot,
                validate_cmd=[sys.executable, "-c", "pass"],
                reload_cmd=[sys.executable, "-c", "pass"],
            )
            text1 = api_conf.read_text(encoding="utf-8")
            self.assertNotIn(cwc.API_UPLOADS_SNIPPET_NAME, text1)
            self.assertIn("client_max_body_size 25m;", text1)
            self.assertNotIn("client_max_body_size 10m;", text1)

            # Second run is idempotent.
            res2 = cwc.apply_nginx_cache_headers(
                nginx_root=nroot,
                validate_cmd=[sys.executable, "-c", "pass"],
                reload_cmd=[sys.executable, "-c", "pass"],
            )
            self.assertEqual(res2["changed_files"], [])
            self.assertFalse(res2["reloaded"])

            # Existing larger (>= 25m) or unlimited (0) values are preserved without snippet include.
            for keep in ("100m", "0"):
                api_conf.write_text(
                    "server {\n"
                    "    server_name api.opencelst.cv;\n"
                    f"    client_max_body_size {keep};\n"
                    "    location / { proxy_pass http://127.0.0.1:8000; }\n"
                    "}\n",
                    encoding="utf-8",
                )
                cwc.apply_nginx_cache_headers(
                    nginx_root=nroot,
                    validate_cmd=[sys.executable, "-c", "pass"],
                    reload_cmd=[sys.executable, "-c", "pass"],
                )
                kept_text = api_conf.read_text(encoding="utf-8")
                self.assertIn(f"client_max_body_size {keep};", kept_text)
                self.assertNotIn(cwc.API_UPLOADS_SNIPPET_NAME, kept_text)

            # Nested location-only client_max_body_size still injects server-level snippet.
            api_conf.write_text(
                "server {\n"
                "    server_name api.opencelst.cv;\n"
                "    location /upload {\n"
                "        client_max_body_size 10m;\n"
                "        proxy_pass http://127.0.0.1:8000;\n"
                "    }\n"
                "}\n",
                encoding="utf-8",
            )
            cwc.apply_nginx_cache_headers(
                nginx_root=nroot,
                validate_cmd=[sys.executable, "-c", "pass"],
                reload_cmd=[sys.executable, "-c", "pass"],
            )
            nested_text = api_conf.read_text(encoding="utf-8")
            self.assertIn(cwc.API_UPLOADS_SNIPPET_NAME, nested_text)
            self.assertIn("client_max_body_size 10m;", nested_text)

    def test_cli_discover_roots_and_missing_flag(self) -> None:
        self.assertEqual(cwc.main([]), 2)
        with tempfile.TemporaryDirectory() as td:
            nroot = Path(td) / "nginx"
            sites = nroot / "sites-enabled"
            sites.mkdir(parents=True)
            (sites / "app.conf").write_text(
                "server {\n  server_name app.opencelst.cv;\n  root /srv/my-app;\n}\n",
                encoding="utf-8",
            )
            buf = io.StringIO()
            with mock.patch.dict(os.environ, {}, clear=True), redirect_stdout(buf):
                rc = cwc.main(["--discover-roots", "--nginx-root", str(nroot), "--caddyfile", str(Path(td) / "nope")])
            self.assertEqual(rc, 0)
            self.assertIn("APP_WEB_ROOT=/srv/my-app", buf.getvalue())

    def test_ip_blacklist_nginx_snippet_and_attachment(self) -> None:
        snip = cwc.IP_BLACKLIST_NGINX_SNIPPET
        self.assertIn("auth_request /_opencelst_ip_check;", snip)
        self.assertIn("error_page 500 502 503 504 =200 @opencelst_ip_check_fallback;", snip)
        self.assertIn("auth_request off;", snip)
        self.assertIn('Cloudflare-CDN-Cache-Control "no-store" always;', snip)
        self.assertIn("proxy_pass http://127.0.0.1:8000/internal/ip-blacklist-check;", snip)
        self.assertIn('proxy_set_header X-Forwarded-For "";', snip)
        self.assertIn('proxy_set_header Forwarded "";', snip)
        self.assertIn("proxy_set_header X-Client-CF-IP $http_cf_connecting_ip;", snip)
        self.assertIn("proxy_set_header X-Client-XFF $http_x_forwarded_for;", snip)
        self.assertIn("proxy_set_header X-Client-Real-IP $remote_addr;", snip)
        self.assertNotIn("proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;", snip)
        self.assertIn("support@opencelst.cv", snip)
        # Ensure single-quoted return 403 payload contains no stray single quotes inside HTML
        ret_start = snip.index("return 403 '") + len("return 403 '")
        ret_end = snip.index("';", ret_start)
        self.assertNotIn("'", snip[ret_start:ret_end])

        with tempfile.TemporaryDirectory() as td:
            nroot = Path(td) / "nginx"
            sites = nroot / "sites-enabled"
            sites.mkdir(parents=True)
            (sites / "landing.conf").write_text(
                "server {\n  server_name opencelst.cv;\n  root /var/www/landing;\n}\n",
                encoding="utf-8",
            )
            (sites / "app.conf").write_text(
                "server {\n  server_name app.opencelst.cv;\n  root /var/www/app;\n}\n",
                encoding="utf-8",
            )
            (sites / "exercise.conf").write_text(
                "server {\n  server_name exercise.opencelst.cv;\n  root /var/www/exercise;\n}\n",
                encoding="utf-8",
            )
            (sites / "api.conf").write_text(
                "server {\n  server_name api.opencelst.cv;\n  location / { proxy_pass http://127.0.0.1:8000; }\n}\n",
                encoding="utf-8",
            )
            cwc.apply_nginx_cache_headers(
                nginx_root=nroot,
                validate_cmd=[sys.executable, "-c", "pass"],
                reload_cmd=[sys.executable, "-c", "pass"],
            )
            self.assertTrue((nroot / "snippets" / cwc.IP_BLACKLIST_SNIPPET_NAME).is_file())
            self.assertIn(cwc.IP_BLACKLIST_SNIPPET_NAME, (sites / "landing.conf").read_text(encoding="utf-8"))
            self.assertIn(cwc.IP_BLACKLIST_SNIPPET_NAME, (sites / "app.conf").read_text(encoding="utf-8"))
            self.assertIn(cwc.IP_BLACKLIST_SNIPPET_NAME, (sites / "exercise.conf").read_text(encoding="utf-8"))
            self.assertNotIn(cwc.IP_BLACKLIST_SNIPPET_NAME, (sites / "api.conf").read_text(encoding="utf-8"))

    def test_api_uploads_snippet_has_180s_timeouts(self) -> None:
        self.assertIn("proxy_read_timeout 180s;", cwc.API_UPLOADS_NGINX_SNIPPET)
        self.assertIn("proxy_send_timeout 180s;", cwc.API_UPLOADS_NGINX_SNIPPET)


if __name__ == "__main__":
    unittest.main()
