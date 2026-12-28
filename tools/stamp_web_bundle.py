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
_SOURCE_MAP_COMMENT_RE = re.compile(
    r'(?:^|\n)[ \t]*(?://[#@][ \t]*sourceMappingURL=[^\r\n]*|/\*[#@][ \t]*sourceMappingURL=.*?\*/)[ \t]*(?=\r?\n|$)',
    re.DOTALL,
)
_WEB_DEBUG_SUFFIXES: tuple[str, ...] = (".map", ".symbols")
_SOURCE_MAP_CHECK_FILES: tuple[str, ...] = ("main.dart.js", "flutter_bootstrap.js", "flutter.js")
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
_COLOR_SCHEME_META_RE = re.compile(
    r'<meta\b[^>]*\bname\s*=\s*["\']color-scheme["\'][^>]*>',
    re.IGNORECASE,
)
_COLOR_SCHEME_META_TAG = '<meta name="color-scheme" content="dark light">'
_APPLE_STATUS_BAR_RE = re.compile(
    r'(<meta\b[^>]*\bname\s*=\s*["\']apple-mobile-web-app-status-bar-style["\'][^>]*\bcontent\s*=\s*["\'])([^"\']*)(["\'][^>]*>)',
    re.IGNORECASE,
)
_APPLE_STATUS_BAR_TAG = '<meta name="apple-mobile-web-app-status-bar-style" content="black-translucent">'
_THEME_COLOR_META_RE = re.compile(
    r'<meta\b[^>]*\bname\s*=\s*["\']theme-color["\'][^>]*>',
    re.IGNORECASE,
)
_THEME_COLOR_META_TAG = '<meta name="theme-color" content="#F9F9F9">'
_HEAD_CLOSE_RE = re.compile(r'(</head\s*>)', re.IGNORECASE)
_SHELL_STYLE_RE = re.compile(
    r'<style\b[^>]*\bid\s*=\s*["\']oc-shell-theme["\'][^>]*>.*?</style>',
    re.IGNORECASE | re.DOTALL,
)
_FONT_PRELOAD_RE = re.compile(
    r'\s*<link\b[^>]*\bdata-oc-font-preload\s*=\s*["\']1["\'][^>]*>\s*',
    re.IGNORECASE,
)
_LOADER_LOAD_RE = re.compile(r'(_flutter\.loader\.load\(\s*\{)')
_FONT_FALLBACK_CFG_RE = re.compile(
    r'fontFallbackBaseUrl\s*:\s*["\'][^"\']*["\']'
)
_FONT_PRELOAD_ASSETS: tuple[tuple[str, str], ...] = (
    ("assets/assets/fonts/NotoSansSC-Core-Regular.otf", "font/otf"),
    ("assets/assets/fonts/NotoSansSC-Core-Bold.otf", "font/otf"),
    ("assets/assets/fonts/NotoSansSymbols-Core.ttf", "font/ttf"),
)
_SHELL_SCRIPT_RE = re.compile(
    r'<script\b[^>]*\bid\s*=\s*["\']oc-theme-init["\'][^>]*>.*?</script>',
    re.IGNORECASE | re.DOTALL,
)
_AUTH_GATE_SCRIPT_RE = re.compile(
    r'<script\b[^>]*\bid\s*=\s*["\']oc-auth-gate["\'][^>]*>.*?</script>',
    re.IGNORECASE | re.DOTALL,
)
_AUTH_GATE_SCRIPT_TAG = (
    '<script id="oc-auth-gate">'
    '(function(){'
    'var h=(location.hostname||"").toLowerCase();'
    'if(h!=="app.opencelst.cv"&&!h.endsWith(".opencelst.cv"))return;'
    'if(window.self!==window.top){try{if(window.parent.location.origin===location.origin){window.parent.postMessage({type:"oc-in-app-browser-return-app",url:location.href},location.origin);return;}}catch(e){}}'
    'var p=(location.pathname||"/").replace(/\\/+$/,"")||"/";'
    'if(p==="/login"||p==="/signup")return;'
    'window.addEventListener("pageshow",function(e){if(e.persisted)location.reload();});'
    'var goLogin=function(out){'
    'var u="https://app.opencelst.cv/login";'
    'u+=out?"?logged_out=1":("?next="+encodeURIComponent(location.href));'
    'location.replace(u);'
    '};'
    'var activeUid=null;'
    'try{'
    'if(typeof BroadcastChannel!=="undefined"){'
    'var bc=new BroadcastChannel("oc-auth");'
    'bc.onmessage=function(ev){'
    'var d=ev&&ev.data||{};'
    'if(d.type==="logout"){goLogin(true);}'
    'else if(d.type==="login"&&activeUid&&d.userId&&d.userId!==activeUid){location.reload();}'
    '};'
    '}'
    '}catch(e){}'
    'window.addEventListener("storage",function(ev){'
    'if(ev.key!=="oc_auth_event"||!ev.newValue)return;'
    'try{'
    'var d=JSON.parse(ev.newValue);'
    'if(d.type==="logout"){goLogin(true);}'
    'else if(d.type==="login"&&activeUid&&d.userId&&d.userId!==activeUid){location.reload();}'
    '}catch(e){}'
    '});'
    'function checkAuth(retries){'
    'fetch("https://api.opencelst.cv/api/auth/me",{credentials:"include",cache:"no-store"})'
    '.then(function(r){'
    'if(r.status===401){goLogin(false);return null;}'
    'if(!r.ok){if(retries>0){setTimeout(function(){checkAuth(retries-1);},retries===2?450:1100);}return null;}'
    'return r.json();})'
    '.then(function(j){if(j&&j.user&&j.user.user_id)activeUid=j.user.user_id;})'
    '.catch(function(){if(retries>0){setTimeout(function(){checkAuth(retries-1);},retries===2?450:1100);}});'
    '}'
    'checkAuth(2);'
    '})();'
    '</script>'
)
_SHELL_STYLE_TAG = """<style id="oc-shell-theme">
  html, body {
    margin: 0;
    padding: 0;
    width: 100%;
    height: 100%;
    min-height: 100%;
    min-height: 100dvh;
    background-color: #F2F2F7;
    background-image:
      radial-gradient(60% 50% at 16% 12%, rgba(0, 122, 255, 0.22), transparent 70%),
      radial-gradient(55% 48% at 86% 20%, rgba(88, 86, 214, 0.16), transparent 70%),
      radial-gradient(55% 50% at 24% 86%, rgba(48, 176, 199, 0.14), transparent 70%),
      radial-gradient(45% 42% at 82% 76%, rgba(255, 45, 85, 0.08), transparent 70%);
    color-scheme: light;
    overflow: hidden;
    overscroll-behavior: none;
  }
  @media (prefers-color-scheme: dark) {
    html:not([data-theme="light"]),
    html:not([data-theme="light"]) body {
      background-color: #000000;
      background-image:
        radial-gradient(60% 50% at 18% 14%, rgba(10, 132, 255, 0.28), transparent 70%),
        radial-gradient(55% 48% at 86% 22%, rgba(94, 92, 230, 0.22), transparent 70%),
        radial-gradient(55% 50% at 26% 84%, rgba(64, 200, 224, 0.14), transparent 70%),
        radial-gradient(48% 44% at 80% 78%, rgba(31, 114, 212, 0.18), transparent 70%);
      color-scheme: dark;
    }
  }
  html[data-theme="dark"],
  html[data-theme="dark"] body {
    background-color: #000000;
    background-image:
      radial-gradient(60% 50% at 18% 14%, rgba(10, 132, 255, 0.28), transparent 70%),
      radial-gradient(55% 48% at 86% 22%, rgba(94, 92, 230, 0.22), transparent 70%),
      radial-gradient(55% 50% at 26% 84%, rgba(64, 200, 224, 0.14), transparent 70%),
      radial-gradient(48% 44% at 80% 78%, rgba(31, 114, 212, 0.18), transparent 70%);
    color-scheme: dark;
  }
  html[data-theme="light"],
  html[data-theme="light"] body {
    background-color: #F2F2F7;
    background-image:
      radial-gradient(60% 50% at 16% 12%, rgba(0, 122, 255, 0.22), transparent 70%),
      radial-gradient(55% 48% at 86% 20%, rgba(88, 86, 214, 0.16), transparent 70%),
      radial-gradient(55% 50% at 24% 86%, rgba(48, 176, 199, 0.14), transparent 70%),
      radial-gradient(45% 42% at 82% 76%, rgba(255, 45, 85, 0.08), transparent 70%);
    color-scheme: light;
  }
</style>"""
_SHELL_SCRIPT_TAG = (
    '<script id="oc-theme-init">'
    '(function(){'
    'var k="oc-app-theme",p=null;'
    'try{var v=localStorage.getItem(k);if(v==="dark"||v==="light")p=v;}catch(e){}'
    'p=p||"system";'
    'var dark=false;try{dark=matchMedia("(prefers-color-scheme: dark)").matches;}catch(e){}'
    'var isDark=p==="dark"||(p==="system"&&dark);'
    'var t=isDark?"dark":"light",bg=isDark?"#000000":"#F2F2F7",tc=isDark?"#161618":"#F9F9F9";'
    'var root=document.documentElement;'
    'if(root){root.setAttribute("data-theme",t);root.style.backgroundColor=bg;root.style.colorScheme=t;}'
    'var cs=document.querySelector(\'meta[name="color-scheme"]\');if(cs)cs.setAttribute("content",t);'
    'var mt=document.querySelector(\'meta[name="theme-color"]\');if(mt)mt.setAttribute("content",tc);'
    '})();'
    '</script>'
)


def _strip_html_comments(html: str) -> str:
    return _HTML_COMMENT_RE.sub("", html)


def _find_active_match(html: str, pattern: re.Pattern[str]) -> re.Match[str] | None:
    comment_spans = [m.span() for m in _HTML_COMMENT_RE.finditer(html)]
    for m in pattern.finditer(html):
        start, end = m.span()
        if any(cs <= start and end <= ce for cs, ce in comment_spans):
            continue
        return m
    return None


def _find_active_viewport_match(html: str) -> re.Match[str] | None:
    return _find_active_match(html, _VIEWPORT_META_RE)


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


def _insert_after_head_open(html: str, tag: str) -> str:
    new_html, head_count = _HEAD_OPEN_RE.subn(rf"\g<1>\n  {tag}", html, count=1)
    if head_count == 0:
        raise ValueError("Could not find <head> tag in index.html")
    return new_html


def ensure_web_shell_chrome(index_html: str) -> str:
    html = ensure_viewport_cover(index_html)

    if _find_active_match(html, _COLOR_SCHEME_META_RE) is None:
        html = _insert_after_head_open(html, _COLOR_SCHEME_META_TAG)

    apple_match = _find_active_match(html, _APPLE_STATUS_BAR_RE)
    if apple_match is not None:
        if apple_match.group(2).strip().lower() != "black-translucent":
            html = (
                html[: apple_match.start(2)]
                + "black-translucent"
                + html[apple_match.end(2) :]
            )
    else:
        html = _insert_after_head_open(html, _APPLE_STATUS_BAR_TAG)

    if _find_active_match(html, _THEME_COLOR_META_RE) is None:
        html = _insert_after_head_open(html, _THEME_COLOR_META_TAG)

    # Remove any prior injected shell style/script blocks (outside comments) so re-stamping is idempotent
    html = _SHELL_STYLE_RE.sub("", html)
    html = _SHELL_SCRIPT_RE.sub("", html)
    html = _AUTH_GATE_SCRIPT_RE.sub("", html)

    block = f"  {_SHELL_STYLE_TAG}\n  {_SHELL_SCRIPT_TAG}\n  {_AUTH_GATE_SCRIPT_TAG}\n"
    new_html, close_count = _HEAD_CLOSE_RE.subn(lambda m: f"{block}{m.group(1)}", html, count=1)
    if close_count == 0:
        raise ValueError("Could not find </head> tag in index.html")
    return new_html


def has_active_viewport_cover(index_html: str) -> bool:
    uncommented = _strip_html_comments(index_html)
    for m in _VIEWPORT_META_RE.finditer(uncommented):
        if re.search(r'\bviewport-fit\s*=\s*cover\b', m.group(2), re.IGNORECASE):
            return True
    return False


def has_web_shell_chrome(index_html: str) -> bool:
    if not has_active_viewport_cover(index_html):
        return False
    uncommented = _strip_html_comments(index_html)
    if _COLOR_SCHEME_META_RE.search(uncommented) is None:
        return False
    apple_match = _APPLE_STATUS_BAR_RE.search(uncommented)
    if apple_match is None or apple_match.group(2).strip().lower() != "black-translucent":
        return False
    style_match = _SHELL_STYLE_RE.search(uncommented)
    if style_match is None:
        return False
    style_text = style_match.group(0)
    if "#000000" not in style_text or "#F2F2F7" not in style_text or "min-height: 100dvh" not in style_text:
        return False
    if _SHELL_SCRIPT_RE.search(uncommented) is None:
        return False
    if _AUTH_GATE_SCRIPT_RE.search(uncommented) is None:
        return False
    return True


def inject_font_fallback_base_url(
    bootstrap_js: str,
    base_url: str = "/fonts/fallback/",
) -> str:
    """Configure Flutter Web's CanvasKit FontFallbackManager to use self-hosted fallback fonts + color emoji."""
    if _FONT_FALLBACK_CFG_RE.search(bootstrap_js):
        out = _FONT_FALLBACK_CFG_RE.sub(
            f'fontFallbackBaseUrl: "{base_url}"',
            bootstrap_js,
            count=1,
        )
        if "useColorEmoji:" not in out:
            out = out.replace(
                f'fontFallbackBaseUrl: "{base_url}"',
                f'fontFallbackBaseUrl: "{base_url}", useColorEmoji: true',
                1,
            )
        return out
    if _LOADER_LOAD_RE.search(bootstrap_js):
        return _LOADER_LOAD_RE.sub(
            rf'\g<1>\n  config: {{ fontFallbackBaseUrl: "{base_url}", useColorEmoji: true }},',
            bootstrap_js,
            count=1,
        )
    return bootstrap_js


def ensure_font_preloads(index_html: str, web_dir: Path) -> str:
    """Inject idempotent <link rel="preload"> tags for bundled Core fonts when present."""
    html = _FONT_PRELOAD_RE.sub("\n", index_html)
    links: list[str] = []
    for rel_href, mime in _FONT_PRELOAD_ASSETS:
        if (web_dir / rel_href).is_file():
            links.append(
                f'  <link rel="preload" href="{rel_href}" as="fetch" '
                f'type="{mime}" crossorigin data-oc-font-preload="1">'
            )
    if not links:
        return html
    block = "\n".join(links) + "\n"
    new_html, count = _HEAD_CLOSE_RE.subn(lambda m: f"{block}{m.group(1)}", html, count=1)
    if count == 0:
        raise ValueError("Could not find </head> tag in index.html")
    return new_html


def _get_rust_hasher():
    try:
        _root = str(Path(__file__).resolve().parent.parent)
        if _root not in sys.path:
            sys.path.insert(0, _root)
        from server import rust_accel as _ra
    except Exception:
        return None
    if getattr(_ra, "HAS_RUST_NATIVE", False):
        return _ra.RUST
    return None


def compute_web_token(web_dir: Path, build_number: int) -> str:
    main_js = web_dir / "main.dart.js"
    if not main_js.is_file():
        raise FileNotFoundError(f"Missing Web main bundle: {main_js}")
    rs = _get_rust_hasher()
    if rs is not None and hasattr(rs, "compute_sha256_file_hex"):
        digest = str(rs.compute_sha256_file_hex(str(main_js)))[:8]
    else:
        digest = hashlib.sha256(main_js.read_bytes()).hexdigest()[:8]
    return f"b{build_number}-{digest}"


def strip_web_debug_artifacts(web_dir: Path) -> list[str]:
    """Delete *.map / *.symbols files and scrub sourceMappingURL directives from web JS."""
    removed: list[str] = []
    for path in sorted(web_dir.rglob("*")):
        if path.is_file() and path.name.lower().endswith(_WEB_DEBUG_SUFFIXES):
            path.unlink()
            removed.append(path.relative_to(web_dir).as_posix())
    for rel in _SOURCE_MAP_CHECK_FILES:
        js_path = web_dir / rel
        if not js_path.is_file():
            continue
        text = js_path.read_text(encoding="utf-8", errors="surrogateescape")
        if "sourceMappingURL=" not in text:
            continue
        cleaned = _SOURCE_MAP_COMMENT_RE.sub("", text)
        if cleaned != text:
            js_path.write_text(cleaned, encoding="utf-8", errors="surrogateescape")
            removed.append(f"{rel}#sourceMappingURL")
    return removed


def stamp_web_bundle(web_dir: Path, build_number: int) -> str:
    strip_web_debug_artifacts(web_dir)
    token = compute_web_token(web_dir, build_number)

    bootstrap_path = web_dir / "flutter_bootstrap.js"
    if not bootstrap_path.is_file():
        raise FileNotFoundError(f"Missing flutter_bootstrap.js: {bootstrap_path}")
    bootstrap_text = bootstrap_path.read_text(encoding="utf-8")
    new_bootstrap, bs_count = _MAIN_JS_PATH_RE.subn(rf"\g<1>main.dart.js?v={token}\g<2>", bootstrap_text)
    if bs_count == 0:
        raise ValueError(f'Could not find "mainJsPath":"main.dart.js" in {bootstrap_path}')
    new_bootstrap = inject_font_fallback_base_url(new_bootstrap)
    bootstrap_path.write_text(new_bootstrap, encoding="utf-8")

    index_path = web_dir / "index.html"
    if not index_path.is_file():
        raise FileNotFoundError(f"Missing index.html: {index_path}")
    index_text = index_path.read_text(encoding="utf-8")
    new_index, idx_count = _BOOTSTRAP_SRC_RE.subn(rf"\g<1>flutter_bootstrap.js?v={token}\g<2>", index_text)
    if idx_count == 0:
        raise ValueError(f'Could not find src="flutter_bootstrap.js" in {index_path}')
    new_index = ensure_web_shell_chrome(new_index)
    new_index = ensure_font_preloads(new_index, web_dir)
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
    if not has_web_shell_chrome(index_text):
        raise ValueError(
            f"{index_path} is missing dark/light shell chrome "
            "(color-scheme meta, black-translucent status bar, oc-shell-theme, or oc-theme-init)"
        )

    bootstrap_path = web_dir / "flutter_bootstrap.js"
    if not bootstrap_path.is_file():
        raise FileNotFoundError(f"Missing flutter_bootstrap.js: {bootstrap_path}")
    bootstrap_text = bootstrap_path.read_text(encoding="utf-8")
    if not re.search(rf'"mainJsPath"\s*:\s*"{re.escape(expected_main_ref)}"', bootstrap_text):
        raise ValueError(f'{bootstrap_path} does not set "mainJsPath" to "{expected_main_ref}"')
    if _LOADER_LOAD_RE.search(bootstrap_text) and 'fontFallbackBaseUrl: "/fonts/fallback/"' not in bootstrap_text:
        raise ValueError(f'{bootstrap_path} is missing self-hosted fontFallbackBaseUrl "/fonts/fallback/"')
    for rel_href, _mime in _FONT_PRELOAD_ASSETS:
        if (web_dir / rel_href).is_file() and f'href="{rel_href}"' not in index_text:
            raise ValueError(f"{index_path} is missing preload link for {rel_href}")
    leftover_maps = [
        p.relative_to(web_dir).as_posix()
        for p in sorted(web_dir.rglob("*"))
        if p.is_file() and p.name.lower().endswith(_WEB_DEBUG_SUFFIXES)
    ]
    if leftover_maps:
        raise ValueError(f"{web_dir} still contains debug/map artifacts: {leftover_maps}")
    for rel in _SOURCE_MAP_CHECK_FILES:
        js_path = web_dir / rel
        if js_path.is_file():
            js_text = js_path.read_text(encoding="utf-8", errors="ignore")
            if "sourceMappingURL=" in js_text:
                raise ValueError(f"{js_path} still contains sourceMappingURL directive")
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
