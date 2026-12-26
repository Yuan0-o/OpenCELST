#!/usr/bin/env python3
"""Stamp Flutter Web build artifacts with a cache-busting version/hash token.

Prevents CDNs (e.g. Cloudflare with long JS Cache-Control TTLs) and browsers
from serving stale `flutter_bootstrap.js` or `main.dart.js` bundles after deploys.
"""
from __future__ import annotations

import argparse
import hashlib
import re
import sys
from pathlib import Path

_MAIN_JS_PATH_RE = re.compile(r'("mainJsPath"\s*:\s*")main\.dart\.js(?:\?[^"]*)?(")')
_BOOTSTRAP_SRC_RE = re.compile(r'''(src\s*=\s*["'])flutter_bootstrap\.js(?:\?[^"']*)?(["'])''')
_CACHE_CONTROL_META_RE = re.compile(r'http-equiv\s*=\s*["\']Cache-Control["\']', re.IGNORECASE)
_HEAD_OPEN_RE = re.compile(r'(<head\b[^>]*>)', re.IGNORECASE)
_CACHE_CONTROL_META_TAG = '<meta http-equiv="Cache-Control" content="no-cache, no-store, must-revalidate">'
_HTML_COMMENT_RE = re.compile(r"<!--.*?-->", re.DOTALL)
_VIEWPORT_META_RE = re.compile(
    r'(<meta\b[^>]*\bname\s*=\s*["\']viewport["\'][^>]*\bcontent\s*=\s*["\'])([^"\']*)(["\'][^>]*>)',
    re.IGNORECASE,
)
_VIEWPORT_META_TAG = '<meta name="viewport" content="width=device-width, initial-scale=1.0, viewport-fit=cover">'


def _strip_html_comments(html: str) -> str:
    return _HTML_COMMENT_RE.sub("", html)


def _find_active_viewport_match(html: str) -> re.Match[str] | None:
    comment_spans = [m.span() for m in _HTML_COMMENT_RE.finditer(html)]
    for m in _VIEWPORT_META_RE.finditer(html):
        start, end = m.span()
        if any(cs <= start and end <= ce for cs, ce in comment_spans):
            continue
        return m
    return None


def ensure_viewport_cover(index_html: str) -> str:
    active = _find_active_viewport_match(index_html)
    if active is not None:
        content = active.group(2)
        if re.search(r'\bviewport-fit\s*=', content, re.IGNORECASE):
            return index_html
        sep = ", " if content.strip() else ""
        new_content = f"{content.rstrip()}{sep}viewport-fit=cover"
        return index_html[: active.start(2)] + new_content + index_html[active.end(2) :]

    new_html, head_count = _HEAD_OPEN_RE.subn(rf"\g<1>\n  {_VIEWPORT_META_TAG}", index_html, count=1)
    if head_count == 0:
        raise ValueError("Could not find <head> tag in index.html")
    return new_html


def has_active_viewport_cover(index_html: str) -> bool:
    uncommented = _strip_html_comments(index_html)
    for m in _VIEWPORT_META_RE.finditer(uncommented):
        if re.search(r'\bviewport-fit\s*=\s*cover\b', m.group(2), re.IGNORECASE):
            return True
    return False


def compute_web_token(web_dir: Path, build_number: int) -> str:
    main_js = web_dir / "main.dart.js"
    if not main_js.is_file():
        raise FileNotFoundError(f"Missing Web main bundle: {main_js}")
    digest = hashlib.sha256(main_js.read_bytes()).hexdigest()[:8]
    return f"b{build_number}-{digest}"


def stamp_web_bundle(web_dir: Path, build_number: int) -> str:
    token = compute_web_token(web_dir, build_number)

    bootstrap_path = web_dir / "flutter_bootstrap.js"
    if not bootstrap_path.is_file():
        raise FileNotFoundError(f"Missing flutter_bootstrap.js: {bootstrap_path}")
    bootstrap_text = bootstrap_path.read_text(encoding="utf-8")
    new_bootstrap, bs_count = _MAIN_JS_PATH_RE.subn(rf"\g<1>main.dart.js?v={token}\g<2>", bootstrap_text)
    if bs_count == 0:
        raise ValueError(f'Could not find "mainJsPath":"main.dart.js" in {bootstrap_path}')
    bootstrap_path.write_text(new_bootstrap, encoding="utf-8")

    index_path = web_dir / "index.html"
    if not index_path.is_file():
        raise FileNotFoundError(f"Missing index.html: {index_path}")
    index_text = index_path.read_text(encoding="utf-8")
    new_index, idx_count = _BOOTSTRAP_SRC_RE.subn(rf"\g<1>flutter_bootstrap.js?v={token}\g<2>", index_text)
    if idx_count == 0:
        raise ValueError(f'Could not find src="flutter_bootstrap.js" in {index_path}')
    new_index = ensure_viewport_cover(new_index)
    if not _CACHE_CONTROL_META_RE.search(new_index):
        new_index, head_count = _HEAD_OPEN_RE.subn(rf"\g<1>\n  {_CACHE_CONTROL_META_TAG}", new_index, count=1)
        if head_count == 0:
            raise ValueError(f"Could not find <head> tag in {index_path}")
    index_path.write_text(new_index, encoding="utf-8")
    return token


def verify_stamped_web_bundle(web_dir: Path, build_number: int) -> str:
    token = compute_web_token(web_dir, build_number)
    expected_bootstrap_ref = f"flutter_bootstrap.js?v={token}"
    expected_main_ref = f"main.dart.js?v={token}"

    index_path = web_dir / "index.html"
    if not index_path.is_file():
        raise FileNotFoundError(f"Missing index.html: {index_path}")
    index_text = index_path.read_text(encoding="utf-8")
    if expected_bootstrap_ref not in index_text:
        raise ValueError(f"{index_path} does not reference {expected_bootstrap_ref}")
    if not _CACHE_CONTROL_META_RE.search(index_text):
        raise ValueError(f"{index_path} is missing http-equiv=\"Cache-Control\" meta tag")
    if not has_active_viewport_cover(index_text):
        raise ValueError(f"{index_path} is missing an active <meta name=\"viewport\" ... viewport-fit=cover> tag")

    bootstrap_path = web_dir / "flutter_bootstrap.js"
    if not bootstrap_path.is_file():
        raise FileNotFoundError(f"Missing flutter_bootstrap.js: {bootstrap_path}")
    bootstrap_text = bootstrap_path.read_text(encoding="utf-8")
    if not re.search(rf'"mainJsPath"\s*:\s*"{re.escape(expected_main_ref)}"', bootstrap_text):
        raise ValueError(f'{bootstrap_path} does not set "mainJsPath" to "{expected_main_ref}"')
    return token


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(description="Stamp Flutter Web bundle with cache-busting query token")
    ap.add_argument("--web-dir", required=True, type=Path, help="Path to build/web directory")
    ap.add_argument("--build-number", required=True, type=int, help="Monotonic CI build number")
    ap.add_argument("--verify", action="store_true", help="Verify stamped references after stamping")
    return ap


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    token = stamp_web_bundle(args.web_dir, args.build_number)
    if args.verify:
        token = verify_stamped_web_bundle(args.web_dir, args.build_number)
    print(f"[web stamp OK] token={token}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
