#!/usr/bin/env python3
"""Mirror Flutter Web CanvasKit Noto fallback fonts from main.dart.js to local self-hosted storage.

Eliminates runtime requests to fonts.gstatic.com when fontFallbackBaseUrl is set to `/fonts/fallback/`.
"""
from __future__ import annotations

import argparse
import concurrent.futures
import re
import shutil
import sys
import urllib.error
import urllib.request
from pathlib import Path

GSTATIC_BASE = "https://fonts.gstatic.com/s/"

_NOTO_PATH_RE = re.compile(
    r"""["']((?:e/)?noto[a-z0-9]+/(?:v\d+|\d+(?:\.\d+)*|latest)/[A-Za-z0-9_.-]+\.(?:ttf|otf|woff2))["']"""
)

# Families relevant to Chinese / English / IPA / Symbols / Math / Emoji fallback in OpenCELST.
DEFAULT_FAMILY_PREFIXES = (
    "notosans/",
    "notosanssc/",
    "notosanssymbols/",
    "notosanssymbols2/",
    "notosansmath/",
    "notocoloremoji/",
    "notocoloremojicompat/",
    "notoemoji/",
    "e/notoemoji/",
    "e/notocoloremoji/",
)


def extract_fallback_font_paths(
    main_js_path: Path,
    prefixes: tuple[str, ...] = DEFAULT_FAMILY_PREFIXES,
) -> list[str]:
    text = main_js_path.read_text(encoding="utf-8", errors="ignore")
    matches = set(_NOTO_PATH_RE.findall(text))
    filtered = [m for m in matches if any(m.startswith(p) for p in prefixes)]
    return sorted(filtered)


def _download_one(
    rel_path: str,
    dest_root: Path,
    cache_dir: Path | None,
    base_url: str,
    timeout: int,
) -> tuple[str, str]:
    dest = dest_root / rel_path
    dest.parent.mkdir(parents=True, exist_ok=True)
    if dest.is_file() and dest.stat().st_size > 0:
        return rel_path, "exists"

    cache_file = (cache_dir / rel_path) if cache_dir is not None else None
    if cache_file is not None and cache_file.is_file() and cache_file.stat().st_size > 0:
        shutil.copy2(cache_file, dest)
        return rel_path, "cache"

    url = base_url.rstrip("/") + "/" + rel_path.lstrip("/")
    last_err: Exception | None = None
    for _ in range(3):
        try:
            req = urllib.request.Request(
                url,
                headers={"User-Agent": "OpenCELST-FontMirror/1.0"},
            )
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                data = resp.read()
            if not data:
                raise RuntimeError(f"Empty response for {url}")
            tmp = dest.with_suffix(dest.suffix + ".tmp")
            tmp.write_bytes(data)
            tmp.replace(dest)
            if cache_file is not None:
                cache_file.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(dest, cache_file)
            return rel_path, "downloaded"
        except Exception as exc:
            last_err = exc
    raise RuntimeError(f"Failed to mirror {url}: {last_err}")


def mirror_fallback_fonts(
    web_dir: Path,
    *,
    cache_dir: Path | None = None,
    base_url: str = GSTATIC_BASE,
    prefixes: tuple[str, ...] = DEFAULT_FAMILY_PREFIXES,
    workers: int = 12,
    timeout: int = 20,
) -> dict[str, int]:
    main_js = web_dir / "main.dart.js"
    if not main_js.is_file():
        raise FileNotFoundError(f"Missing Web main bundle: {main_js}")

    rel_paths = extract_fallback_font_paths(main_js, prefixes=prefixes)
    out_dir = web_dir / "fonts" / "fallback"
    out_dir.mkdir(parents=True, exist_ok=True)

    counts = {"total": len(rel_paths), "downloaded": 0, "cache": 0, "exists": 0}
    if not rel_paths:
        return counts

    with concurrent.futures.ThreadPoolExecutor(max_workers=max(1, workers)) as pool:
        futs = [
            pool.submit(_download_one, rel, out_dir, cache_dir, base_url, timeout)
            for rel in rel_paths
        ]
        for fut in concurrent.futures.as_completed(futs):
            _, status = fut.result()
            counts[status] = counts.get(status, 0) + 1
    return counts


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Mirror Flutter Web fallback fonts for self-hosting")
    ap.add_argument("--web-dir", required=True, type=Path, help="Path to build/web directory")
    ap.add_argument("--cache-dir", type=Path, default=None, help="Optional persistent cache directory")
    ap.add_argument("--base-url", default=GSTATIC_BASE, help="Upstream fallback font base URL")
    ap.add_argument("--workers", type=int, default=12)
    ap.add_argument("--timeout", type=int, default=20)
    args = ap.parse_args(argv)

    counts = mirror_fallback_fonts(
        args.web_dir,
        cache_dir=args.cache_dir,
        base_url=args.base_url,
        workers=args.workers,
        timeout=args.timeout,
    )
    print(
        f"[mirror_fallback_fonts OK] total={counts['total']} "
        f"downloaded={counts['downloaded']} cache={counts['cache']} exists={counts['exists']}"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
