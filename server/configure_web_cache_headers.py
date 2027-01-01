#!/usr/bin/env python3
"""Auto-discover OpenCELST webroots and idempotently apply no-cache headers.

Pure Python standard library. Supports Nginx (primary) and Caddy (fallback).
Designed to run safely from CI SSH deploys and one-time VPS bootstrap.
"""
from __future__ import annotations

import argparse
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Mapping, Sequence

APP_DOMAIN = "app.opencelst.cv"
API_DOMAIN = "api.opencelst.cv"
LANDING_DOMAIN = "opencelst.cv"
DOWNLOAD_DOMAIN = "download.opencelst.cv"
ISSUE_DOMAIN = "issue.opencelst.cv"
CHANGELOG_DOMAIN = "changelog.opencelst.cv"
LICENSE_DOMAIN = "license.opencelst.cv"
LOGIN_DOMAIN = "login.opencelst.cv"
SIGNUP_DOMAIN = "signup.opencelst.cv"
EXERCISE_DOMAIN = "exercise.opencelst.cv"

DOMAIN_ENV_MAP: dict[str, str] = {
    APP_DOMAIN: "VPS_APP_WEB_ROOT",
    LANDING_DOMAIN: "VPS_LANDING_ROOT",
    DOWNLOAD_DOMAIN: "VPS_DOWNLOAD_ROOT",
    ISSUE_DOMAIN: "VPS_ISSUE_ROOT",
    CHANGELOG_DOMAIN: "VPS_CHANGELOG_ROOT",
    LICENSE_DOMAIN: "VPS_LICENSE_ROOT",
    LOGIN_DOMAIN: "VPS_LOGIN_ROOT",
    SIGNUP_DOMAIN: "VPS_SIGNUP_ROOT",
    EXERCISE_DOMAIN: "VPS_EXERCISE_ROOT",
}

DOMAIN_OUTPUT_VAR: dict[str, str] = {
    APP_DOMAIN: "APP_WEB_ROOT",
    LANDING_DOMAIN: "LANDING_ROOT",
    DOWNLOAD_DOMAIN: "DOWNLOAD_ROOT",
    ISSUE_DOMAIN: "ISSUE_ROOT",
    CHANGELOG_DOMAIN: "CHANGELOG_ROOT",
    LICENSE_DOMAIN: "LICENSE_ROOT",
    LOGIN_DOMAIN: "LOGIN_ROOT",
    SIGNUP_DOMAIN: "SIGNUP_ROOT",
    EXERCISE_DOMAIN: "EXERCISE_ROOT",
}

STATIC_DOMAINS: tuple[str, ...] = (
    LANDING_DOMAIN,
    DOWNLOAD_DOMAIN,
    ISSUE_DOMAIN,
    CHANGELOG_DOMAIN,
    LICENSE_DOMAIN,
    LOGIN_DOMAIN,
    SIGNUP_DOMAIN,
    EXERCISE_DOMAIN,
)

CANONICAL_DOMAINS: tuple[str, ...] = (
    APP_DOMAIN,
    LANDING_DOMAIN,
    API_DOMAIN,
)

LEGACY_REDIRECT_MAP: dict[str, str] = {
    DOWNLOAD_DOMAIN: "https://opencelst.cv/download",
    CHANGELOG_DOMAIN: "https://opencelst.cv/changelog",
    LICENSE_DOMAIN: "https://opencelst.cv/license",
    ISSUE_DOMAIN: "https://app.opencelst.cv/issue",
    LOGIN_DOMAIN: "https://app.opencelst.cv/login",
    SIGNUP_DOMAIN: "https://app.opencelst.cv/signup",
}

LEGACY_REDIRECT_SNIPPET_NAMES: dict[str, str] = {
    dom: f"opencelst-redirect-{dom.split('.')[0]}.conf" for dom in LEGACY_REDIRECT_MAP
}

ALL_DOMAINS: tuple[str, ...] = (APP_DOMAIN, *STATIC_DOMAINS)

APP_NOCACHE_SNIPPET_NAME = "opencelst-nocache-app.conf"
STATIC_NOCACHE_SNIPPET_NAME = "opencelst-nocache-static.conf"
MEDIA_SNIPPET_NAME = "opencelst-media.conf"
MEDIA_ROOT_DEFAULT = "/var/www/opencelst-media"
RELEASES_SNIPPET_NAME = "opencelst-releases.conf"
RELEASES_ROOT_DEFAULT = "/var/www/opencelst-releases"
API_UPLOADS_SNIPPET_NAME = "opencelst-api-uploads.conf"
IP_BLACKLIST_SNIPPET_NAME = "opencelst-ip-blacklist.conf"

API_UPLOADS_NGINX_SNIPPET = """\
# Managed by OpenCELST CI/CD (server/configure_web_cache_headers.py)
# Allow Aure attachments (up to 20 MiB) and speech evaluation PCM payloads without Nginx 413/504.
client_max_body_size 25m;
proxy_read_timeout 180s;
proxy_send_timeout 180s;
"""

IP_BLACKLIST_NGINX_SNIPPET = """\
# Managed by OpenCELST CI/CD (server/configure_web_cache_headers.py)
# Enforce real-time IP blacklist on official sites via local FastAPI subrequest.
auth_request /_opencelst_ip_check;
error_page 403 /_opencelst_ip_blocked;

location = /_opencelst_ip_check {
    internal;
    auth_request off;
    proxy_pass http://127.0.0.1:8000/internal/ip-blacklist-check;
    proxy_pass_request_body off;
    proxy_set_header Content-Length "";
    # Clear forwarding headers so Uvicorn ProxyHeadersMiddleware keeps client.host == 127.0.0.1
    proxy_set_header X-Forwarded-For "";
    proxy_set_header Forwarded "";
    proxy_set_header X-Original-URI $request_uri;
    proxy_set_header X-Client-CF-IP $http_cf_connecting_ip;
    proxy_set_header X-Client-XFF $http_x_forwarded_for;
    proxy_set_header X-Client-Real-IP $remote_addr;
    proxy_set_header CF-Connecting-IP $http_cf_connecting_ip;
    proxy_set_header X-Real-IP $remote_addr;
    proxy_connect_timeout 500ms;
    proxy_read_timeout 1s;
    proxy_intercept_errors on;
    error_page 500 502 503 504 =200 @opencelst_ip_check_fallback;
}

location @opencelst_ip_check_fallback {
    internal;
    return 200;
}

location = /_opencelst_ip_blocked {
    internal;
    auth_request off;
    default_type text/html;
    charset utf-8;
    add_header Cache-Control "no-store, no-cache, must-revalidate, max-age=0" always;
    add_header Cloudflare-CDN-Cache-Control "no-store" always;
    add_header CDN-Cache-Control "no-store" always;
    add_header Pragma "no-cache" always;
    add_header Expires "0" always;
    return 403 '<!doctype html><html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>访问受限 - OpenCELST</title><style>:root{color-scheme:light dark;--bg:#f2f2f7;--card:rgba(255,255,255,0.78);--text:#1c1c1e;--sub:#636366;--line:rgba(60,60,67,0.12);--accent:#007aff}@media (prefers-color-scheme:dark){:root{--bg:#000000;--card:rgba(28,28,30,0.78);--text:#f5f5f7;--sub:#aeaeb2;--line:rgba(235,235,245,0.16);--accent:#0a84ff}}*{box-sizing:border-box;-webkit-tap-highlight-color:transparent}body{margin:0;min-height:100vh;display:flex;align-items:center;justify-content:center;padding:24px;font-family:-apple-system,BlinkMacSystemFont,"SF Pro Text","PingFang SC",sans-serif;background:radial-gradient(circle at 20% 20%,rgba(0,122,255,0.14),transparent 45%),radial-gradient(circle at 80% 80%,rgba(255,59,48,0.12),transparent 45%),var(--bg);color:var(--text)}.card{width:100%;max-width:440px;padding:32px 28px;border-radius:28px;background:var(--card);backdrop-filter:blur(24px) saturate(1.8);-webkit-backdrop-filter:blur(24px) saturate(1.8);border:1px solid var(--line);box-shadow:0 20px 50px rgba(0,0,0,0.12);text-align:center}h1{margin:0 0 12px;font-size:24px;font-weight:700;letter-spacing:-0.02em}p{margin:0 0 24px;font-size:15px;line-height:1.65;color:var(--sub)}a.btn{display:inline-flex;align-items:center;justify-content:center;min-height:44px;padding:0 24px;border-radius:999px;background:var(--accent);color:#fff;text-decoration:none;font-size:15px;font-weight:600;outline:none}</style></head><body><main class="card"><h1>当前 IP 已被禁止访问</h1><p>检测到异常注册或注销行为，该网络已禁止登录、注册及访问 OpenCELST 官网。如有异议请发送邮件申请人工审核。</p><a class="btn" href="mailto:support@opencelst.cv">联系 support@opencelst.cv</a></main></body></html>';
}
"""


def render_legacy_redirect_nginx_snippet(target_url: str) -> str:
    """Render an Nginx server-level snippet issuing HTTP 301 while sparing ACME challenges."""
    return (
        "# Managed by OpenCELST CI/CD (server/configure_web_cache_headers.py)\n"
        "# Permanently redirect legacy subdomain to canonical path while preserving query string & ACME challenges.\n"
        'if ($request_uri !~ "^/\\.well-known/") {\n'
        f"    return 301 {target_url}$is_args$args;\n"
        "}\n"
    )


def _nginx_nocache_headers_block(
    *,
    cache_control: str = "no-store, no-cache, must-revalidate, proxy-revalidate, max-age=0",
) -> str:
    return (
        f'    add_header Cache-Control "{cache_control}" always;\n'
        '    add_header Cloudflare-CDN-Cache-Control "no-store" always;\n'
        '    add_header CDN-Cache-Control "no-store" always;\n'
        '    add_header Pragma "no-cache" always;\n'
        '    add_header Expires "0" always;\n'
    )


def _nginx_subpath_locations(slugs: Sequence[str], *, cache_control: str) -> str:
    hdr = _nginx_nocache_headers_block(cache_control=cache_control)
    parts: list[str] = []
    for slug in slugs:
        parts.append(
            f"location = /{slug} {{\n"
            f"    try_files /{slug}/index.html =404;\n"
            f"{hdr}"
            "}\n"
            f"location = /{slug}/ {{\n"
            f"    try_files /{slug}/index.html =404;\n"
            f"{hdr}"
            "}\n"
            f"location = /{slug}/index.html {{\n"
            f"{hdr}"
            "}\n"
        )
    return "".join(parts)


# Do NOT add `location = /` to avoid duplicate-location errors with existing
# vhost configs; Nginx `index index.html;` internally redirects `/` to
# `/index.html`, so it automatically hits `location = /index.html`.
APP_NOCACHE_NGINX_SNIPPET = (
    """\
# Managed by OpenCELST CI/CD (server/configure_web_cache_headers.py)
# Prevent browsers and CDNs from serving stale app shell or service worker.
location = /index.html {
    add_header Cache-Control "no-store, no-cache, must-revalidate, proxy-revalidate, max-age=0" always;
    add_header Cloudflare-CDN-Cache-Control "no-store" always;
    add_header CDN-Cache-Control "no-store" always;
    add_header Pragma "no-cache" always;
    add_header Expires "0" always;
}
location = /flutter_service_worker.js {
    add_header Cache-Control "no-store, no-cache, must-revalidate, proxy-revalidate, max-age=0" always;
    add_header Cloudflare-CDN-Cache-Control "no-store" always;
    add_header CDN-Cache-Control "no-store" always;
    add_header Pragma "no-cache" always;
    add_header Expires "0" always;
}
location = /flutter_bootstrap.js {
    add_header Cache-Control "no-store, no-cache, must-revalidate, proxy-revalidate, max-age=0" always;
    add_header Cloudflare-CDN-Cache-Control "no-store" always;
    add_header CDN-Cache-Control "no-store" always;
    add_header Pragma "no-cache" always;
    add_header Expires "0" always;
}
location = /flutter.js {
    add_header Cache-Control "no-store, no-cache, must-revalidate, proxy-revalidate, max-age=0" always;
    add_header Cloudflare-CDN-Cache-Control "no-store" always;
    add_header CDN-Cache-Control "no-store" always;
    add_header Pragma "no-cache" always;
    add_header Expires "0" always;
}
location = /version.json {
    add_header Cache-Control "no-store, no-cache, must-revalidate, proxy-revalidate, max-age=0" always;
    add_header Cloudflare-CDN-Cache-Control "no-store" always;
    add_header CDN-Cache-Control "no-store" always;
    add_header Pragma "no-cache" always;
    add_header Expires "0" always;
}
location = /manifest.json {
    add_header Cache-Control "no-store, no-cache, must-revalidate, proxy-revalidate, max-age=0" always;
    add_header Cloudflare-CDN-Cache-Control "no-store" always;
    add_header CDN-Cache-Control "no-store" always;
    add_header Pragma "no-cache" always;
    add_header Expires "0" always;
}
location = /papers/index.json {
    add_header Cache-Control "no-store, no-cache, must-revalidate, proxy-revalidate, max-age=0" always;
    add_header Cloudflare-CDN-Cache-Control "no-store" always;
    add_header CDN-Cache-Control "no-store" always;
    add_header Pragma "no-cache" always;
    add_header Expires "0" always;
}
location = /main.dart.js {
    add_header Cache-Control "no-cache, must-revalidate" always;
    add_header Cloudflare-CDN-Cache-Control "no-cache" always;
}
location ~* \\.(?:js\\.map|css\\.map|wasm\\.map|symbols)$ {
    return 404;
}
"""
    + _nginx_subpath_locations(
        ("login", "signup", "issue"),
        cache_control="no-store, no-cache, must-revalidate, proxy-revalidate, max-age=0",
    )
)

STATIC_NOCACHE_NGINX_SNIPPET = (
    """\
# Managed by OpenCELST CI/CD (server/configure_web_cache_headers.py)
# Prevent browsers, BFCache, and CDNs from serving stale static entry HTML pages.
location = /index.html {
    add_header Cache-Control "no-store, no-cache, must-revalidate, max-age=0" always;
    add_header Cloudflare-CDN-Cache-Control "no-store" always;
    add_header CDN-Cache-Control "no-store" always;
    add_header Pragma "no-cache" always;
    add_header Expires "0" always;
}
location = /download.html {
    return 301 https://opencelst.cv/download$is_args$args;
}
location = /issue {
    return 301 https://app.opencelst.cv/issue$is_args$args;
}
location = /issue/ {
    return 301 https://app.opencelst.cv/issue$is_args$args;
}
location = /login {
    return 301 https://app.opencelst.cv/login$is_args$args;
}
location = /login/ {
    return 301 https://app.opencelst.cv/login$is_args$args;
}
location = /signup {
    return 301 https://app.opencelst.cv/signup$is_args$args;
}
location = /signup/ {
    return 301 https://app.opencelst.cv/signup$is_args$args;
}
"""
    + _nginx_subpath_locations(
        ("download", "changelog", "license"),
        cache_control="no-store, no-cache, must-revalidate, max-age=0",
    )
)

MEDIA_NGINX_SNIPPET = """\
# Managed by OpenCELST CI/CD (server/configure_web_cache_headers.py)
# Serve compressed watermark-free 720p exam videos & audio directly via Nginx.
location ^~ /media/ {
    alias /var/www/opencelst-media/;
    autoindex off;
    sendfile on;
    tcp_nopush on;
    if ($request_method = OPTIONS) {
        add_header Access-Control-Allow-Origin "*" always;
        add_header Access-Control-Allow-Methods "GET, HEAD, OPTIONS" always;
        add_header Access-Control-Allow-Headers "Range, Origin, Accept" always;
        add_header Access-Control-Max-Age 86400 always;
        add_header Content-Length 0;
        return 204;
    }
    add_header Accept-Ranges "bytes" always;
    add_header Access-Control-Allow-Origin "*" always;
    add_header Access-Control-Expose-Headers "Content-Length, Content-Range, Accept-Ranges" always;
    add_header Cache-Control "public, max-age=31536000, immutable" always;
}
"""

RELEASES_NGINX_SNIPPET = """\
# Managed by OpenCELST CI/CD (server/configure_web_cache_headers.py)
# Serve mirrored native release installers directly via Nginx for fast China downloads.
location ^~ /releases/ {
    alias /var/www/opencelst-releases/;
    autoindex off;
    sendfile on;
    tcp_nopush on;
    if ($request_method = OPTIONS) {
        add_header Access-Control-Allow-Origin "*" always;
        add_header Access-Control-Allow-Methods "GET, HEAD, OPTIONS" always;
        add_header Access-Control-Allow-Headers "Range, If-Modified-Since, If-None-Match" always;
        add_header Access-Control-Max-Age 86400 always;
        add_header Content-Length 0;
        return 204;
    }
    add_header Access-Control-Allow-Origin "*" always;
    add_header Accept-Ranges "bytes" always;
    add_header Cache-Control "public, max-age=300" always;
    add_header X-Content-Type-Options "nosniff" always;
}
"""

CADDY_NOCACHE_MARKER = "# opencelst-nocache"

CADDY_APP_NOCACHE_BLOCK = f"""\
    {CADDY_NOCACHE_MARKER}
    @oc_app_nocache path / /index.html /flutter_service_worker.js /flutter_bootstrap.js /flutter.js /version.json /manifest.json /papers/index.json /login* /signup* /issue*
    header @oc_app_nocache {{
        Cache-Control "no-store, no-cache, must-revalidate, proxy-revalidate, max-age=0"
        Cloudflare-CDN-Cache-Control "no-store"
        CDN-Cache-Control "no-store"
        Pragma "no-cache"
        Expires "0"
    }}
    @oc_app_main path /main.dart.js
    header @oc_app_main {{
        Cache-Control "no-cache, must-revalidate"
        Cloudflare-CDN-Cache-Control "no-cache"
    }}
"""

CADDY_STATIC_NOCACHE_BLOCK = f"""\
    {CADDY_NOCACHE_MARKER}
    @oc_static_nocache path / /index.html /download.html /download* /changelog* /license*
    header @oc_static_nocache {{
        Cache-Control "no-store, no-cache, must-revalidate, max-age=0"
        Cloudflare-CDN-Cache-Control "no-store"
        CDN-Cache-Control "no-store"
        Pragma "no-cache"
        Expires "0"
    }}
"""

_SERVER_NAME_RE = re.compile(r"\bserver_name\s+([^;]+);")
_ROOT_RE = re.compile(r"(?<![A-Za-z0-9_-])root\s+([^;]+);")
_INCLUDE_RE_CACHE: dict[str, re.Pattern[str]] = {}
_CADDY_ROOT_RE = re.compile(r"(?m)^\s*root\s+(?:\*\s+)?(\S+)")


@dataclass(frozen=True)
class NginxServerBlock:
    start: int
    end: int
    server_names: list[str]
    root: str | None
    body: str


def _strip_comments_preserve_len(text: str) -> str:
    """Replace Nginx/Caddy '#' comments outside quotes with spaces, preserving offsets."""
    out = list(text)
    in_quote: str | None = None
    i = 0
    n = len(text)
    while i < n:
        ch = text[i]
        if in_quote:
            if ch == "\\" and i + 1 < n:
                i += 2
                continue
            if ch == in_quote:
                in_quote = None
            i += 1
            continue
        if ch in ('"', "'"):
            in_quote = ch
            i += 1
            continue
        if ch == "#":
            while i < n and text[i] != "\n":
                out[i] = " "
                i += 1
            continue
        i += 1
    return "".join(out)


API_UPLOADS_MIN_BYTES = 25 * 1024 * 1024
API_PROXY_TIMEOUT_MIN_SEC = 180
_CLIENT_MAX_BODY_SIZE_RE = re.compile(
    r"(?m)(^[ \t]*client_max_body_size\s+)([^;{}\n]+?)(\s*;)"
)
_PROXY_READ_TIMEOUT_RE = re.compile(
    r"(?m)(^[ \t]*proxy_read_timeout\s+)([^;{}\n]+?)(\s*;)"
)
_PROXY_SEND_TIMEOUT_RE = re.compile(
    r"(?m)(^[ \t]*proxy_send_timeout\s+)([^;{}\n]+?)(\s*;)"
)
_API_UPLOADS_INCLUDE_RE = re.compile(
    rf"(?m)^[ \t]*include\s+[^\s;]*{re.escape(API_UPLOADS_SNIPPET_NAME)}\s*;\n?"
)


def _mask_nested_blocks_preserve_len(body: str) -> str:
    """Strip comments and mask characters inside nested `{ ... }` (depth > 0), preserving newlines and length."""
    clean = _strip_comments_preserve_len(body)
    out = list(clean)
    depth = 0
    in_quote: str | None = None
    i = 0
    n = len(clean)
    while i < n:
        ch = clean[i]
        if in_quote:
            if ch == "\\" and i + 1 < n:
                if depth > 0:
                    if out[i] != "\n":
                        out[i] = " "
                    if out[i + 1] != "\n":
                        out[i + 1] = " "
                i += 2
                continue
            if ch == in_quote:
                in_quote = None
            if depth > 0 and out[i] != "\n":
                out[i] = " "
            i += 1
            continue
        if ch in ('"', "'"):
            in_quote = ch
            if depth > 0 and out[i] != "\n":
                out[i] = " "
            i += 1
            continue
        if ch == "{":
            depth += 1
            if out[i] != "\n":
                out[i] = " "
            i += 1
            continue
        if ch == "}":
            if depth > 0:
                depth -= 1
            if out[i] != "\n":
                out[i] = " "
            i += 1
            continue
        if depth > 0 and out[i] != "\n":
            out[i] = " "
        i += 1
    return "".join(out)


def _parse_nginx_time_seconds(raw: str) -> int | None:
    """Parse Nginx duration literals like `60s`, `3m`, `180`, `1h` into seconds."""
    m = re.fullmatch(r"(\d+)\s*([smhdSMHD]?)", raw.strip())
    if not m:
        return None
    value = int(m.group(1))
    unit = m.group(2).lower()
    mult = {"": 1, "s": 1, "m": 60, "h": 3600, "d": 86400}[unit]
    return value * mult


def _parse_nginx_size_bytes(raw: str) -> int | None:
    """Parse Nginx size literals like `0`, `10m`, `25M`, `1024k`, `1g` into bytes."""
    m = re.fullmatch(r"(\d+)\s*([kKmMgG]?)", raw.strip())
    if not m:
        return None
    value = int(m.group(1))
    unit = m.group(2).lower()
    if value == 0:
        return 0
    mult = {"": 1, "k": 1024, "m": 1024 * 1024, "g": 1024 * 1024 * 1024}[unit]
    return value * mult


def _extract_top_level_root(body: str) -> str | None:
    """Extract the first `root <dir>;` directive at server-block depth (not inside nested locations)."""
    clean = _strip_comments_preserve_len(body)
    depth = 0
    in_quote: str | None = None
    top_chars: list[str] = []
    i = 0
    n = len(clean)
    while i < n:
        ch = clean[i]
        if in_quote:
            if ch == "\\" and i + 1 < n:
                if depth == 0:
                    top_chars.append(ch)
                    top_chars.append(clean[i + 1])
                i += 2
                continue
            if ch == in_quote:
                in_quote = None
            if depth == 0:
                top_chars.append(ch)
            i += 1
            continue
        if ch in ('"', "'"):
            in_quote = ch
            if depth == 0:
                top_chars.append(ch)
            i += 1
            continue
        if ch == "{":
            depth += 1
            i += 1
            continue
        if ch == "}":
            if depth > 0:
                depth -= 1
            i += 1
            continue
        if depth == 0:
            top_chars.append(ch)
        i += 1

    top_text = "".join(top_chars)
    m = _ROOT_RE.search(top_text)
    if not m:
        return None
    val = m.group(1).strip().strip('"').strip("'")
    return val or None


def _extract_server_names(body: str) -> list[str]:
    clean = _strip_comments_preserve_len(body)
    names: list[str] = []
    for m in _SERVER_NAME_RE.finditer(clean):
        for tok in m.group(1).split():
            cleaned = tok.strip().strip('"').strip("'")
            if cleaned and cleaned not in names:
                names.append(cleaned)
    return names


def _find_matching_brace(text: str, open_idx: int) -> int:
    """Return index of '}' matching '{' at open_idx, ignoring comments and quoted strings."""
    depth = 0
    in_quote: str | None = None
    i = open_idx
    n = len(text)
    while i < n:
        ch = text[i]
        if in_quote:
            if ch == "\\" and i + 1 < n:
                i += 2
                continue
            if ch == in_quote:
                in_quote = None
            i += 1
            continue
        if ch in ('"', "'"):
            in_quote = ch
            i += 1
            continue
        if ch == "#":
            while i < n and text[i] != "\n":
                i += 1
            continue
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return i
        i += 1
    return -1


def parse_nginx_server_blocks(text: str) -> list[NginxServerBlock]:
    """Parse top-level (or http-nested) Nginx `server { ... }` blocks."""
    blocks: list[NginxServerBlock] = []
    clean = _strip_comments_preserve_len(text)
    server_kw_re = re.compile(r"(?<![A-Za-z0-9_-])server\s*\{")
    pos = 0
    while True:
        m = server_kw_re.search(clean, pos)
        if not m:
            break
        open_idx = m.end() - 1
        close_idx = _find_matching_brace(text, open_idx)
        if close_idx == -1:
            break
        body = text[open_idx + 1 : close_idx]
        blocks.append(
            NginxServerBlock(
                start=m.start(),
                end=close_idx + 1,
                server_names=_extract_server_names(body),
                root=_extract_top_level_root(body),
                body=body,
            )
        )
        pos = close_idx + 1
    return blocks


def _iter_nginx_config_files(config_dirs: Sequence[Path]) -> list[Path]:
    """Return deduplicated realpaths of Nginx vhost config files (skipping backups)."""
    seen: set[str] = set()
    files: list[Path] = []
    for d in config_dirs:
        if not d.is_dir():
            continue
        is_conf_d = d.name == "conf.d"
        for entry in sorted(d.iterdir()):
            name = entry.name
            if ".bak" in name or name.endswith("~") or name.startswith("."):
                continue
            if is_conf_d and not name.endswith(".conf"):
                continue
            real = Path(os.path.realpath(entry))
            if not real.is_file():
                continue
            key = str(real)
            if key in seen:
                continue
            seen.add(key)
            files.append(real)
    return files


def discover_nginx_webroots(config_dirs: Sequence[Path]) -> dict[str, str]:
    """Discover webroot paths for OpenCELST domains from Nginx configs."""
    roots: dict[str, str] = {}
    target_set = set(ALL_DOMAINS)
    for cfg in _iter_nginx_config_files(config_dirs):
        try:
            text = cfg.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        for block in parse_nginx_server_blocks(text):
            if not block.root:
                continue
            for name in block.server_names:
                if name in target_set and name not in roots:
                    roots[name] = block.root
    return roots


def _parse_caddy_site_blocks(text: str) -> list[tuple[int, int, list[str], str]]:
    """Parse top-level Caddyfile site blocks. Returns (start, end, domains, body)."""
    blocks: list[tuple[int, int, list[str], str]] = []
    n = len(text)
    i = 0
    while i < n:
        # Skip whitespace and blank lines
        while i < n and text[i] in " \t\r\n":
            i += 1
        if i >= n:
            break
        if text[i] == "#":
            while i < n and text[i] != "\n":
                i += 1
            continue
        header_start = i
        # Read until '{' or newline
        brace_idx = -1
        while i < n:
            ch = text[i]
            if ch == "#":
                while i < n and text[i] != "\n":
                    i += 1
                continue
            if ch == "{":
                brace_idx = i
                break
            if ch == "\n":
                break
            i += 1
        if brace_idx == -1:
            if i < n and text[i] == "\n":
                i += 1
            continue
        header_raw = text[header_start:brace_idx].strip()
        close_idx = _find_matching_brace(text, brace_idx)
        if close_idx == -1:
            break
        # Global options block starts with empty header
        if header_raw:
            addresses: list[str] = []
            for part in header_raw.split(","):
                addr = part.strip()
                # Strip scheme and port if present
                addr = re.sub(r"^https?://", "", addr)
                addr = addr.split("/")[0].split(":")[0].strip()
                if addr:
                    addresses.append(addr)
            body = text[brace_idx + 1 : close_idx]
            blocks.append((header_start, close_idx + 1, addresses, body))
        i = close_idx + 1
    return blocks


def discover_caddy_webroots(caddyfile: Path) -> dict[str, str]:
    """Discover webroot paths for OpenCELST domains from a Caddyfile."""
    if not caddyfile.is_file():
        return {}
    try:
        text = caddyfile.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return {}
    roots: dict[str, str] = {}
    target_set = set(ALL_DOMAINS)
    for _start, _end, addresses, body in _parse_caddy_site_blocks(text):
        clean_body = _strip_comments_preserve_len(body)
        m = _CADDY_ROOT_RE.search(clean_body)
        if not m:
            continue
        root_dir = m.group(1).strip().strip('"').strip("'")
        for addr in addresses:
            if addr in target_set and addr not in roots:
                roots[addr] = root_dir
    return roots


def resolve_all_webroots(
    nginx_dirs: Sequence[Path],
    caddyfile: Path,
    env: Mapping[str, str],
) -> dict[str, str]:
    """Merge webroots: explicit env overrides > Nginx discovered > Caddy discovered."""
    merged: dict[str, str] = {}
    merged.update(discover_caddy_webroots(caddyfile))
    for domain, path in discover_nginx_webroots(nginx_dirs).items():
        merged[domain] = path
    for domain, env_name in DOMAIN_ENV_MAP.items():
        override = (env.get(env_name) or "").strip()
        if override:
            merged[domain] = override
    return merged


def _has_include(body: str, snippet_path: str) -> bool:
    pat = _INCLUDE_RE_CACHE.get(snippet_path)
    if pat is None:
        pat = re.compile(rf"(?m)^\s*include\s+{re.escape(snippet_path)}\s*;")
        _INCLUDE_RE_CACHE[snippet_path] = pat
    clean = _strip_comments_preserve_len(body)
    return bool(pat.search(clean))


def _is_proxy_block(body: str) -> bool:
    clean = _strip_comments_preserve_len(body)
    return bool(re.search(r"\bproxy_pass\s+", clean))


def inject_nginx_snippet_into_text(
    text: str,
    domain_to_snippet: Mapping[str, str],
    domain_to_extra_snippets: Mapping[str, Sequence[str]] | None = None,
) -> tuple[str, list[str]]:
    """Idempotently inject `include <snippet>;` into matching Nginx `server {}` blocks."""
    blocks = parse_nginx_server_blocks(text)
    if not blocks:
        return text, []

    block_edits: list[tuple[int, int, str]] = []
    injected_domains: list[str] = []
    canonical_set = set(CANONICAL_DOMAINS)
    legacy_set = set(LEGACY_REDIRECT_MAP)

    for block in blocks:
        has_root = bool(block.root)
        has_proxy = _is_proxy_block(block.body)
        block_has_canonical = any(n in canonical_set for n in block.server_names)
        block_has_legacy = any(n in legacy_set for n in block.server_names)
        orig_block = text[block.start : block.end]
        repaired_block = orig_block
        if not block_has_legacy:
            stripped_block = _LEGACY_REDIRECT_INCLUDE_RE.sub("", orig_block)
            if stripped_block != orig_block:
                repaired_block = stripped_block
        if not has_root and not has_proxy:
            if repaired_block != orig_block:
                block_edits.append((block.start, block.end, repaired_block))
            continue
        snippets_to_add: list[str] = []
        matched_domains: list[str] = []
        for name in block.server_names:
            # Never inject a legacy subdomain redirect snippet into a block sharing a canonical domain.
            if name in LEGACY_REDIRECT_MAP and block_has_canonical:
                continue
            snippet = domain_to_snippet.get(name) if has_root else None
            if snippet:
                matched_domains.append(name)
                if snippet not in snippets_to_add:
                    snippets_to_add.append(snippet)
            if domain_to_extra_snippets:
                for extra in domain_to_extra_snippets.get(name, ()):
                    if name not in matched_domains:
                        matched_domains.append(name)
                    if extra not in snippets_to_add:
                        snippets_to_add.append(extra)
        if any(Path(s).name == API_UPLOADS_SNIPPET_NAME for s in snippets_to_add):
            body_start = repaired_block.find("{") + 1
            if body_start > 0 and repaired_block.endswith("}"):
                repaired_body = repaired_block[body_start:-1]
                top_level_body = _mask_nested_blocks_preserve_len(repaired_body)
                if _CLIENT_MAX_BODY_SIZE_RE.search(top_level_body):
                    snippets_to_add = [
                        s
                        for s in snippets_to_add
                        if Path(s).name != API_UPLOADS_SNIPPET_NAME
                    ]
                    repaired_block = _API_UPLOADS_INCLUDE_RE.sub("", repaired_block)
                    body_start = repaired_block.find("{") + 1
                    repaired_body = repaired_block[body_start:-1]
                    top_level_body = _mask_nested_blocks_preserve_len(repaired_body)
                    matches = list(_CLIENT_MAX_BODY_SIZE_RE.finditer(top_level_body))
                    for cm in reversed(matches):
                        size_bytes = _parse_nginx_size_bytes(cm.group(2))
                        if (
                            size_bytes is not None
                            and size_bytes != 0
                            and size_bytes < API_UPLOADS_MIN_BYTES
                        ):
                            abs_start = body_start + cm.start(2)
                            abs_end = body_start + cm.end(2)
                            repaired_block = (
                                repaired_block[:abs_start]
                                + "25m"
                                + repaired_block[abs_end:]
                            )
                    # Also ensure existing top-level proxy_read_timeout / proxy_send_timeout >= 180s
                    for timeout_re, directive in (
                        (_PROXY_READ_TIMEOUT_RE, "proxy_read_timeout"),
                        (_PROXY_SEND_TIMEOUT_RE, "proxy_send_timeout"),
                    ):
                        t_body_start = repaired_block.find("{") + 1
                        t_top_body = _mask_nested_blocks_preserve_len(repaired_block[t_body_start:-1])
                        t_matches = list(timeout_re.finditer(t_top_body))
                        if t_matches:
                            for tm in reversed(t_matches):
                                secs = _parse_nginx_time_seconds(tm.group(2))
                                if secs is not None and 0 < secs < API_PROXY_TIMEOUT_MIN_SEC:
                                    abs_s = t_body_start + tm.start(2)
                                    abs_e = t_body_start + tm.end(2)
                                    repaired_block = repaired_block[:abs_s] + "180s" + repaired_block[abs_e:]
                        else:
                            close_pos = len(repaired_block) - 1
                            prefix_nl = "" if close_pos > 0 and repaired_block[close_pos - 1] == "\n" else "\n"
                            repaired_block = (
                                repaired_block[:close_pos]
                                + f"{prefix_nl}    {directive} 180s;\n"
                                + repaired_block[close_pos:]
                            )
        missing = [s for s in snippets_to_add if not _has_include(repaired_block, s)]
        if not missing and repaired_block == orig_block:
            continue
        new_block = repaired_block
        if missing:
            close_pos = len(new_block) - 1
            prefix_nl = "" if close_pos > 0 and new_block[close_pos - 1] == "\n" else "\n"
            insert_text = prefix_nl + "".join(f"    include {s};\n" for s in missing)
            new_block = new_block[:close_pos] + insert_text + new_block[close_pos:]
        block_edits.append((block.start, block.end, new_block))
        for dom in matched_domains:
            if dom not in injected_domains:
                injected_domains.append(dom)

    if not block_edits:
        return text, []

    new_text = text
    for start, end, replacement in sorted(block_edits, key=lambda item: item[0], reverse=True):
        new_text = new_text[:start] + replacement + new_text[end:]
    return new_text, injected_domains


def apply_nginx_cache_headers(
    nginx_root: Path = Path("/etc/nginx"),
    snippet_dir: Path | None = None,
    validate_cmd: Sequence[str] | None = None,
    reload_cmd: Sequence[str] | None = None,
    dry_run: bool = False,
) -> dict[str, object]:
    """Write no-cache, media, and legacy-redirect snippets and inject includes into matching Nginx vhosts with rollback."""
    if snippet_dir is None:
        snippet_dir = nginx_root / "snippets"
    # Auto-provision exercise.opencelst.cv vhost when its static root is deployed on VPS
    ex_root = Path(os.environ.get("VPS_EXERCISE_ROOT", "/var/www/opencelst-exercise"))
    if not dry_run and (ex_root / "index.html").is_file() and (nginx_root / "sites-enabled").is_dir():
        try:
            existing_vhosts = _iter_nginx_config_files([nginx_root / "sites-enabled", nginx_root / "conf.d"])
            has_ex = any(EXERCISE_DOMAIN in p.read_text(encoding="utf-8", errors="ignore") for p in existing_vhosts)
            if not has_ex:
                ensure_nginx_static_vhost(
                    EXERCISE_DOMAIN,
                    root_override=ex_root,
                    nginx_root=nginx_root,
                    template_domains=(
                        LANDING_DOMAIN,
                        CHANGELOG_DOMAIN,
                        ISSUE_DOMAIN,
                        DOWNLOAD_DOMAIN,
                    ),
                    validate_cmd=validate_cmd,
                    reload_cmd=reload_cmd,
                )
        except Exception as exc:
            print(
                f"[warn] failed to auto-provision {EXERCISE_DOMAIN} vhost: {exc}",
                file=sys.stderr,
            )
    app_snippet_path = snippet_dir / APP_NOCACHE_SNIPPET_NAME
    static_snippet_path = snippet_dir / STATIC_NOCACHE_SNIPPET_NAME
    media_snippet_path = snippet_dir / MEDIA_SNIPPET_NAME
    releases_snippet_path = snippet_dir / RELEASES_SNIPPET_NAME
    api_uploads_snippet_path = snippet_dir / API_UPLOADS_SNIPPET_NAME
    ip_blacklist_snippet_path = snippet_dir / IP_BLACKLIST_SNIPPET_NAME

    snippet_specs: list[tuple[Path, str]] = [
        (app_snippet_path, APP_NOCACHE_NGINX_SNIPPET),
        (static_snippet_path, STATIC_NOCACHE_NGINX_SNIPPET),
        (media_snippet_path, MEDIA_NGINX_SNIPPET),
        (releases_snippet_path, RELEASES_NGINX_SNIPPET),
        (api_uploads_snippet_path, API_UPLOADS_NGINX_SNIPPET),
        (ip_blacklist_snippet_path, IP_BLACKLIST_NGINX_SNIPPET),
    ]
    domain_to_snippet: dict[str, str] = {
        APP_DOMAIN: str(app_snippet_path),
        LANDING_DOMAIN: str(static_snippet_path),
        EXERCISE_DOMAIN: str(static_snippet_path),
    }
    for dom, target_url in LEGACY_REDIRECT_MAP.items():
        redir_path = snippet_dir / LEGACY_REDIRECT_SNIPPET_NAMES[dom]
        snippet_specs.append((redir_path, render_legacy_redirect_nginx_snippet(target_url)))
        domain_to_snippet[dom] = str(redir_path)

    domain_to_extra_snippets: dict[str, list[str]] = {
        APP_DOMAIN: [str(media_snippet_path), str(ip_blacklist_snippet_path)],
        API_DOMAIN: [str(media_snippet_path), str(releases_snippet_path), str(api_uploads_snippet_path)],
        LANDING_DOMAIN: [str(releases_snippet_path), str(ip_blacklist_snippet_path)],
        EXERCISE_DOMAIN: [str(ip_blacklist_snippet_path)],
    }

    config_dirs = [nginx_root / "sites-enabled", nginx_root / "conf.d"]
    vhost_files = _iter_nginx_config_files(config_dirs)

    planned_edits: list[tuple[Path, str, list[str]]] = []
    for cfg in vhost_files:
        orig = cfg.read_text(encoding="utf-8")
        updated, injected = inject_nginx_snippet_into_text(
            orig,
            domain_to_snippet,
            domain_to_extra_snippets=domain_to_extra_snippets,
        )
        if updated != orig:
            planned_edits.append((cfg, updated, injected))

    snippets_changed = any(
        (not sp.is_file()) or sp.read_text(encoding="utf-8") != content
        for sp, content in snippet_specs
    )

    result: dict[str, object] = {
        "changed_files": [str(p) for p, _, _ in planned_edits],
        "injected_domains": [d for _, _, doms in planned_edits for d in doms],
        "snippets_changed": snippets_changed,
        "reloaded": False,
        "dry_run": dry_run,
    }

    if dry_run or (not planned_edits and not snippets_changed):
        return result

    snippet_dir.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="opencelst-nginx-bak-") as bak_dir_str:
        bak_dir = Path(bak_dir_str)
        backups: list[tuple[Path, Path | None]] = []

        # Back up snippets & vhost files outside /etc/nginx/
        for idx, (sp, _content) in enumerate(snippet_specs):
            if sp.is_file():
                bp = bak_dir / f"snippet-{idx}.bak"
                shutil.copy2(sp, bp)
                backups.append((sp, bp))
            else:
                backups.append((sp, None))

        for idx, (cfg, _updated, _doms) in enumerate(planned_edits):
            bp = bak_dir / f"vhost-{idx}.bak"
            shutil.copy2(cfg, bp)
            backups.append((cfg, bp))

        try:
            for sp, content in snippet_specs:
                sp.write_text(content, encoding="utf-8")
            for cfg, updated, _doms in planned_edits:
                cfg.write_text(updated, encoding="utf-8")

            vcmd = list(validate_cmd) if validate_cmd is not None else ["nginx", "-t"]
            proc = subprocess.run(vcmd, capture_output=True, text=True, check=False)
            if proc.returncode != 0:
                raise RuntimeError(
                    f"Nginx validation failed ({' '.join(vcmd)}): "
                    f"{(proc.stderr or proc.stdout).strip()}"
                )
        except Exception:
            for orig_path, bak_path in backups:
                if bak_path is None:
                    if orig_path.exists():
                        orig_path.unlink()
                else:
                    shutil.copy2(bak_path, orig_path)
            raise

        if reload_cmd is None:
            if shutil.which("systemctl"):
                rcmd = ["systemctl", "reload", "nginx"]
            else:
                rcmd = ["nginx", "-s", "reload"]
        else:
            rcmd = list(reload_cmd)
        rproc = subprocess.run(rcmd, capture_output=True, text=True, check=False)
        if rproc.returncode != 0:
            raise RuntimeError(
                f"Nginx reload failed ({' '.join(rcmd)}): "
                f"{(rproc.stderr or rproc.stdout).strip()}"
            )
        result["reloaded"] = True

    return result


def inject_caddy_nocache(caddyfile_text: str) -> tuple[str, bool]:
    """Idempotently inject no-cache headers (canonical domains) and 301 redirects (legacy subdomains) into Caddyfile blocks."""
    blocks = _parse_caddy_site_blocks(caddyfile_text)
    if not blocks:
        return caddyfile_text, False

    edits: list[tuple[int, str]] = []
    canonical_set = set(CANONICAL_DOMAINS)

    for _start, end, addresses, body in blocks:
        if CADDY_NOCACHE_MARKER in body:
            continue
        is_app = APP_DOMAIN in addresses
        is_landing = LANDING_DOMAIN in addresses
        has_canonical = any(a in canonical_set for a in addresses)
        legacy_target = next((LEGACY_REDIRECT_MAP[a] for a in addresses if a in LEGACY_REDIRECT_MAP), None)
        if is_app:
            block_to_add = CADDY_APP_NOCACHE_BLOCK
        elif is_landing:
            block_to_add = CADDY_STATIC_NOCACHE_BLOCK
        elif legacy_target and not has_canonical:
            block_to_add = (
                f"    {CADDY_NOCACHE_MARKER}\n"
                "    @oc_legacy_redir not path /.well-known/*\n"
                f"    redir @oc_legacy_redir {legacy_target}{{uri}} permanent\n"
            )
        else:
            continue
        close_pos = end - 1
        prefix_nl = "" if close_pos > 0 and caddyfile_text[close_pos - 1] == "\n" else "\n"
        edits.append((close_pos, f"{prefix_nl}{block_to_add}"))

    if not edits:
        return caddyfile_text, False

    new_text = caddyfile_text
    for pos, insert_text in sorted(edits, key=lambda item: item[0], reverse=True):
        new_text = new_text[:pos] + insert_text + new_text[pos:]
    return new_text, True


def apply_caddy_cache_headers(
    caddyfile: Path = Path("/etc/caddy/Caddyfile"),
    validate_cmd: Sequence[str] | None = None,
    reload_cmd: Sequence[str] | None = None,
    dry_run: bool = False,
) -> dict[str, object]:
    """Update Caddyfile with no-cache headers, validate, rollback on error, and reload."""
    if not caddyfile.is_file():
        return {"changed": False, "reloaded": False, "dry_run": dry_run}
    orig = caddyfile.read_text(encoding="utf-8")
    updated, changed = inject_caddy_nocache(orig)
    if dry_run or not changed:
        return {"changed": changed, "reloaded": False, "dry_run": dry_run}

    with tempfile.TemporaryDirectory(prefix="opencelst-caddy-bak-") as bak_dir_str:
        bak_path = Path(bak_dir_str) / "Caddyfile.bak"
        shutil.copy2(caddyfile, bak_path)
        try:
            caddyfile.write_text(updated, encoding="utf-8")
            vcmd = (
                list(validate_cmd)
                if validate_cmd is not None
                else ["caddy", "validate", "--config", str(caddyfile)]
            )
            proc = subprocess.run(vcmd, capture_output=True, text=True, check=False)
            if proc.returncode != 0:
                raise RuntimeError(
                    f"Caddy validation failed ({' '.join(vcmd)}): "
                    f"{(proc.stderr or proc.stdout).strip()}"
                )
        except Exception:
            shutil.copy2(bak_path, caddyfile)
            raise

        if reload_cmd is None:
            if shutil.which("systemctl"):
                rcmd = ["systemctl", "reload", "caddy"]
            else:
                rcmd = ["caddy", "reload", "--config", str(caddyfile)]
        else:
            rcmd = list(reload_cmd)
        rproc = subprocess.run(rcmd, capture_output=True, text=True, check=False)
        if rproc.returncode != 0:
            raise RuntimeError(
                f"Caddy reload failed ({' '.join(rcmd)}): "
                f"{(rproc.stderr or rproc.stdout).strip()}"
            )
    return {"changed": True, "reloaded": True, "dry_run": dry_run}


_SSL_DIRECTIVE_RE = re.compile(
    r"^(\s*(?:ssl_certificate|ssl_certificate_key|ssl_trusted_certificate)\s+)(\S+)(\s*;.*)$"
)
_LEGACY_REDIRECT_INCLUDE_RE = re.compile(
    r"^[ \t]*include[ \t]+[^;]*opencelst-(?:legacy-)?redirect-[^;]*\.conf[ \t]*;[ \t]*(?:\r?\n|$)",
    re.MULTILINE,
)


def _derive_cloned_webroot(template_root: str, template_domain: str, domain: str) -> str:
    t_root = template_root.rstrip("/")
    t_slug = template_domain.split(".")[0]
    slug = domain.split(".")[0]
    if t_root.endswith(f"-{t_slug}"):
        return f"{t_root[: -len(t_slug)]}{slug}"
    if t_root.endswith(f"/{t_slug}"):
        return f"{t_root[: -len(t_slug)]}{slug}"
    return str(Path(t_root).parent / f"opencelst-{slug}")


def _rewrite_cloned_nginx_block(
    raw_block: str,
    template_domain: str,
    domain: str,
    template_root: str,
    new_root: str,
) -> str:
    dom_re = re.compile(rf"(?<![A-Za-z0-9.-]){re.escape(template_domain)}(?![A-Za-z0-9-])")
    t_root = template_root.rstrip("/")
    root_re = re.compile(rf"(?<!\S){re.escape(t_root)}(?=$|[;\s/])")
    out_lines: list[str] = []
    for line in raw_block.splitlines(keepends=True):
        if _LEGACY_REDIRECT_INCLUDE_RE.match(line):
            continue
        m = _SSL_DIRECTIVE_RE.match(line.rstrip("\r\n"))
        if m:
            prefix, raw_cert, suffix = m.groups()
            quote = raw_cert[0] if len(raw_cert) >= 2 and raw_cert[0] == raw_cert[-1] and raw_cert[0] in ('"', "'") else ""
            cert_unquoted = raw_cert[1:-1] if quote else raw_cert
            candidate_unquoted = dom_re.sub(domain, cert_unquoted)
            if candidate_unquoted != cert_unquoted and Path(candidate_unquoted).exists():
                eol = line[len(line.rstrip("\r\n")) :]
                out_lines.append(f"{prefix}{quote}{candidate_unquoted}{quote}{suffix}{eol}")
            else:
                out_lines.append(line)
            continue
        rewritten = root_re.sub(new_root, line)
        rewritten = dom_re.sub(domain, rewritten)
        out_lines.append(rewritten)
    return "".join(out_lines)


def ensure_nginx_static_vhost(
    domain: str,
    nginx_root: Path = Path("/etc/nginx"),
    template_domains: Sequence[str] = (
        CHANGELOG_DOMAIN,
        ISSUE_DOMAIN,
        DOWNLOAD_DOMAIN,
        LANDING_DOMAIN,
    ),
    validate_cmd: Sequence[str] | None = None,
    reload_cmd: Sequence[str] | None = None,
    dry_run: bool = False,
    root_override: Path | str | None = None,
) -> dict[str, object]:
    """Idempotently provision an Nginx vhost for a static subdomain by cloning an existing one.

    Preserves existing SSL certificate paths when a per-domain certificate for `domain`
    does not yet exist on disk, preventing `nginx -t` failures.
    """
    config_dirs = [nginx_root / "sites-enabled", nginx_root / "conf.d"]
    existing = discover_nginx_webroots(config_dirs)
    if domain in existing:
        return {
            "domain": domain,
            "root": existing[domain],
            "created": False,
            "config_path": "",
            "reloaded": False,
            "dry_run": dry_run,
        }

    vhost_files = _iter_nginx_config_files(config_dirs)
    matched_cfg: Path | None = None
    matched_text = ""
    matched_template_domain = ""
    matched_root = ""
    matched_blocks: list[NginxServerBlock] = []

    parsed_files: list[tuple[Path, str, list[NginxServerBlock]]] = []
    for cfg in vhost_files:
        try:
            text = cfg.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        parsed_files.append((cfg, text, parse_nginx_server_blocks(text)))

    for t_dom in template_domains:
        for cfg, text, blocks in parsed_files:
            dom_blocks = [b for b in blocks if t_dom in b.server_names]
            root_block = next((b for b in dom_blocks if b.root), None)
            if root_block and root_block.root:
                matched_cfg = cfg
                matched_text = text
                matched_template_domain = t_dom
                matched_root = root_block.root
                matched_blocks = dom_blocks
                break
        if matched_cfg is not None:
            break

    if matched_cfg is None or not matched_blocks:
        return {
            "domain": domain,
            "root": "",
            "created": False,
            "config_path": "",
            "reloaded": False,
            "dry_run": dry_run,
            "reason": "no template vhost found",
        }

    slug = domain.split(".")[0]
    new_root = (
        str(root_override)
        if root_override is not None and str(root_override).strip()
        else _derive_cloned_webroot(matched_root, matched_template_domain, domain)
    )
    cloned_parts = [
        _rewrite_cloned_nginx_block(
            matched_text[b.start : b.end],
            matched_template_domain,
            domain,
            matched_root,
            new_root,
        ).strip()
        for b in matched_blocks
    ]
    rendered = (
        "# Managed by OpenCELST CI/CD (server/configure_web_cache_headers.py)\n"
        + "\n\n".join(cloned_parts)
        + "\n"
    )

    sites_avail = nginx_root / "sites-available"
    sites_enabled = nginx_root / "sites-enabled"
    if sites_avail.is_dir() and sites_enabled.is_dir():
        cfg_path = sites_avail / f"opencelst-{slug}.conf"
        link_path: Path | None = sites_enabled / f"opencelst-{slug}.conf"
    else:
        cfg_path = nginx_root / "conf.d" / f"opencelst-{slug}.conf"
        link_path = None

    result: dict[str, object] = {
        "domain": domain,
        "root": new_root,
        "created": False,
        "config_path": str(cfg_path),
        "template_domain": matched_template_domain,
        "template_file": str(matched_cfg),
        "reloaded": False,
        "dry_run": dry_run,
    }

    if dry_run:
        return result

    Path(new_root).mkdir(parents=True, exist_ok=True)
    cfg_path.parent.mkdir(parents=True, exist_ok=True)
    created_cfg = False
    created_link = False
    prev_cfg_text = cfg_path.read_text(encoding="utf-8") if cfg_path.is_file() else None
    try:
        if prev_cfg_text is None:
            created_cfg = True
        cfg_path.write_text(rendered, encoding="utf-8")
        if link_path is not None and not link_path.exists() and not link_path.is_symlink():
            link_path.symlink_to(cfg_path)
            created_link = True

        vcmd = list(validate_cmd) if validate_cmd is not None else ["nginx", "-t"]
        proc = subprocess.run(vcmd, capture_output=True, text=True, check=False)
        if proc.returncode != 0:
            raise RuntimeError(
                f"Nginx validation failed ({' '.join(vcmd)}): "
                f"{(proc.stderr or proc.stdout).strip()}"
            )
    except Exception:
        if created_link and link_path is not None and (link_path.is_symlink() or link_path.exists()):
            link_path.unlink()
        if created_cfg and cfg_path.exists():
            cfg_path.unlink()
        elif prev_cfg_text is not None:
            cfg_path.write_text(prev_cfg_text, encoding="utf-8")
        raise

    if reload_cmd is None:
        if shutil.which("systemctl"):
            rcmd = ["systemctl", "reload", "nginx"]
        else:
            rcmd = ["nginx", "-s", "reload"]
    else:
        rcmd = list(reload_cmd)
    rproc = subprocess.run(rcmd, capture_output=True, text=True, check=False)
    if rproc.returncode != 0:
        raise RuntimeError(
            f"Nginx reload failed ({' '.join(rcmd)}): "
            f"{(rproc.stderr or rproc.stdout).strip()}"
        )
    result["created"] = True
    result["reloaded"] = True
    return result


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(
        description="Discover OpenCELST webroots and apply no-cache headers."
    )
    ap.add_argument(
        "--discover-roots",
        action="store_true",
        help="Print shell-safe export statements for discovered webroots.",
    )
    ap.add_argument(
        "--apply",
        action="store_true",
        help="Write no-cache snippets/rules and reload Nginx/Caddy if changed.",
    )
    ap.add_argument(
        "--dry-run",
        action="store_true",
        help="Plan no-cache header updates without modifying files or reloading.",
    )
    ap.add_argument(
        "--ensure-static-vhost",
        action="append",
        default=[],
        metavar="DOMAIN",
        help="Idempotently clone an existing static Nginx vhost for DOMAIN if missing.",
    )
    ap.add_argument("--nginx-root", type=Path, default=Path("/etc/nginx"))
    ap.add_argument("--caddyfile", type=Path, default=Path("/etc/caddy/Caddyfile"))
    return ap


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if not (args.discover_roots or args.apply or args.dry_run or args.ensure_static_vhost):
        print("Specify --discover-roots, --apply, --dry-run, or --ensure-static-vhost", file=sys.stderr)
        return 2

    if args.ensure_static_vhost:
        dry_run = bool(args.dry_run and not args.apply)
        if args.nginx_root.is_dir():
            for domain in args.ensure_static_vhost:
                override = (
                    os.environ.get("VPS_EXERCISE_ROOT", "/var/www/opencelst-exercise")
                    if domain == EXERCISE_DOMAIN
                    else None
                )
                res = ensure_nginx_static_vhost(
                    domain,
                    nginx_root=args.nginx_root,
                    dry_run=dry_run,
                    root_override=override,
                )
                print(f"[ensure static vhost] {res}")

    if args.discover_roots:
        roots = resolve_all_webroots(
            nginx_dirs=[args.nginx_root / "sites-enabled", args.nginx_root / "conf.d"],
            caddyfile=args.caddyfile,
            env=os.environ,
        )
        for domain in ALL_DOMAINS:
            var_name = DOMAIN_OUTPUT_VAR[domain]
            value = roots.get(domain, "")
            print(f"export {var_name}={shlex.quote(value)}")

    if args.apply or args.dry_run:
        dry_run = bool(args.dry_run and not args.apply)
        if args.nginx_root.is_dir():
            res = apply_nginx_cache_headers(nginx_root=args.nginx_root, dry_run=dry_run)
            print(f"[nginx cache headers] {res}")
        if args.caddyfile.is_file():
            res = apply_caddy_cache_headers(caddyfile=args.caddyfile, dry_run=dry_run)
            print(f"[caddy cache headers] {res}")

    return 0


if __name__ == "__main__":
    sys.exit(main())
