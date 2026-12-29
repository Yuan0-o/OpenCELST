#!/usr/bin/env python3
"""OpenCELST brand asset generator and multi-platform icon installer.

Usage:
  Mode A (generate canonical assets in assets/brand/):
    python3 tools/apply_brand_icons.py --generate-brand --source /path/to/logo.png --root .

  Mode B (apply icons & metadata to generated Flutter platform folders):
    python3 tools/apply_brand_icons.py --root . --platforms web android ios windows linux --verify
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import re
import shutil
import sys
import xml.etree.ElementTree as ET
from collections import deque
from pathlib import Path
from typing import Iterable

from PIL import Image, ImageDraw, ImageFont

LANCZOS = Image.Resampling.LANCZOS if hasattr(Image, "Resampling") else Image.LANCZOS

APP_TITLE = "OpenCELST · 广东省普通高考英语听说模拟考试"
APP_SHORT_NAME = "OpenCELST"
APP_DESCRIPTION = "开源版广东高考英语听说（CELST）全真模拟与训练系统"
THEME_COLOR = "#1F72D4"
PRIMARY_DARK = "#1557A8"
CANVAS_BG = "#F4F7FB"
CANVAS_BG_2 = "#EBF2FC"
APP_ID = "cv.opencelst.app"

ALL_PLATFORMS = ("web", "android", "ios", "macos", "windows", "linux")

ICON_LAYOUT_VERSION = "v2-safe-padding"

# Safe-zone centered fill ratios (relative to target canvas or inner tile)
BRAND_SQUARE_FILL_RATIO = 0.72
OG_CARD_LOGO_FILL_RATIO = 0.80
WINDOWS_ICO_FILL_RATIO = 0.80
LINUX_ICON_FILL_RATIO = 0.80
WEB_FAVICON_FILL_RATIO = 0.84
WEB_PWA_ANY_FILL_RATIO = 0.78
WEB_PWA_MASKABLE_FILL_RATIO = 0.62
WEB_APPLE_TOUCH_FILL_RATIO = 0.72
ANDROID_LEGACY_FILL_RATIO = 0.72
ANDROID_ROUND_FILL_RATIO = 0.68
ANDROID_ADAPTIVE_FILL_RATIO = 0.46
IOS_ICON_FILL_RATIO = 0.72
IOS_LAUNCH_FILL_RATIO = 0.78
MACOS_INNER_FILL_RATIO = 0.72

ANDROID_DENSITIES = {
    "mdpi": (48, 108),
    "hdpi": (72, 162),
    "xhdpi": (96, 216),
    "xxhdpi": (144, 324),
    "xxxhdpi": (192, 432),
}

IOS_ICON_SPECS = [
    ("Icon-App-20x20@1x.png", 20, "iphone", "20x20", "1x"),
    ("Icon-App-20x20@2x.png", 40, "iphone", "20x20", "2x"),
    ("Icon-App-20x20@3x.png", 60, "iphone", "20x20", "3x"),
    ("Icon-App-29x29@1x.png", 29, "iphone", "29x29", "1x"),
    ("Icon-App-29x29@2x.png", 58, "iphone", "29x29", "2x"),
    ("Icon-App-29x29@3x.png", 87, "iphone", "29x29", "3x"),
    ("Icon-App-40x40@1x.png", 40, "iphone", "40x40", "1x"),
    ("Icon-App-40x40@2x.png", 80, "iphone", "40x40", "2x"),
    ("Icon-App-40x40@3x.png", 120, "iphone", "40x40", "3x"),
    ("Icon-App-60x60@2x.png", 120, "iphone", "60x60", "2x"),
    ("Icon-App-60x60@3x.png", 180, "iphone", "60x60", "3x"),
    ("Icon-App-20x20@1x.png", 20, "ipad", "20x20", "1x"),
    ("Icon-App-20x20@2x.png", 40, "ipad", "20x20", "2x"),
    ("Icon-App-29x29@1x.png", 29, "ipad", "29x29", "1x"),
    ("Icon-App-29x29@2x.png", 58, "ipad", "29x29", "2x"),
    ("Icon-App-40x40@1x.png", 40, "ipad", "40x40", "1x"),
    ("Icon-App-40x40@2x.png", 80, "ipad", "40x40", "2x"),
    ("Icon-App-76x76@1x.png", 76, "ipad", "76x76", "1x"),
    ("Icon-App-76x76@2x.png", 152, "ipad", "76x76", "2x"),
    ("Icon-App-83.5x83.5@2x.png", 167, "ipad", "83.5x83.5", "2x"),
    ("Icon-App-1024x1024@1x.png", 1024, "ios-marketing", "1024x1024", "1x"),
]

MACOS_ICON_SPECS = [
    ("app_icon_16.png", 16, "16x16", "1x"),
    ("app_icon_32.png", 32, "16x16", "2x"),
    ("app_icon_32.png", 32, "32x32", "1x"),
    ("app_icon_64.png", 64, "32x32", "2x"),
    ("app_icon_128.png", 128, "128x128", "1x"),
    ("app_icon_256.png", 256, "128x128", "2x"),
    ("app_icon_256.png", 256, "256x256", "1x"),
    ("app_icon_512.png", 512, "256x256", "2x"),
    ("app_icon_512.png", 512, "512x512", "1x"),
    ("app_icon_1024.png", 1024, "512x512", "2x"),
]

LINUX_HICOLOR_SIZES = (16, 24, 32, 48, 64, 128, 256, 512)


def _is_near_white(r: int, g: int, b: int) -> bool:
    mn = min(r, g, b)
    mx = max(r, g, b)
    return mn >= 240 and (mx - mn) <= 20


def _get_rust_brand():
    try:
        import sys as _sys
        _root = str(Path(__file__).resolve().parent.parent)
        if _root not in _sys.path:
            _sys.path.insert(0, _root)
        from server import rust_accel as _ra
    except Exception:
        return None
    if getattr(_ra, "HAS_RUST_NATIVE", False):
        return _ra.RUST
    return None


def extract_transparent_logo(source_path: Path, target_size: int = 1024) -> Image.Image:
    """Flood-fill exterior near-white background to alpha=0, keeping interior white opaque."""
    rs = _get_rust_brand()
    if rs is not None and hasattr(rs, "extract_transparent_logo_rgba"):
        try:
            rgba_bytes, w, h, ext_ratio = rs.extract_transparent_logo_rgba(str(source_path), int(target_size))
        except ValueError as exc:
            raise RuntimeError(str(exc)) from exc
        print(f"[brand] Exterior flood-fill ratio: {ext_ratio:.3f} (rust-simd)")
        return Image.frombytes("RGBA", (int(w), int(h)), bytes(rgba_bytes))
    rgb = Image.open(source_path).convert("RGB")
    w, h = rgb.size
    src = rgb.load()

    visited = bytearray(w * h)
    q: deque[tuple[int, int]] = deque()

    def try_seed(x: int, y: int) -> None:
        idx = y * w + x
        if visited[idx]:
            return
        r, g, b = src[x, y]
        if _is_near_white(r, g, b):
            visited[idx] = 1
            q.append((x, y))

    for x in range(w):
        try_seed(x, 0)
        try_seed(x, h - 1)
    for y in range(h):
        try_seed(0, y)
        try_seed(w - 1, y)

    while q:
        x, y = q.popleft()
        if x > 0:
            try_seed(x - 1, y)
        if x + 1 < w:
            try_seed(x + 1, y)
        if y > 0:
            try_seed(x, y - 1)
        if y + 1 < h:
            try_seed(x, y + 1)

    ext_count = sum(visited)
    ext_ratio = ext_count / (w * h)
    print(f"[brand] Exterior flood-fill ratio: {ext_ratio:.3f} ({ext_count}/{w*h})")
    if ext_ratio < 0.15 or ext_ratio > 0.78:
        raise RuntimeError(
            f"Unexpected exterior flood-fill ratio {ext_ratio:.3f}; possible ring gap or wrong image."
        )

    # Verify center interior remains opaque (flood-fill did not leak inside the speech bubble)
    cx, cy = w // 2, h // 2
    leaked_center = sum(
        visited[(cy + dy) * w + (cx + dx)]
        for dy in range(-120, 121, 20)
        for dx in range(-120, 121, 20)
    )
    if leaked_center > 0:
        raise RuntimeError(
            f"Exterior flood-fill leaked into speech bubble interior ({leaked_center} sampled center pixels)!"
        )

    rgba = rgb.convert("RGBA")
    px = rgba.load()

    # Collect exterior boundary pixels (non-exterior pixels touching exterior) for 2px AA de-fringing
    dist1: list[tuple[int, int]] = []
    ring_mark = bytearray(w * h)

    for y in range(h):
        row = y * w
        for x in range(w):
            if visited[row + x]:
                px[x, y] = (255, 255, 255, 0)
                continue
            touches_ext = (
                (x > 0 and visited[row + x - 1])
                or (x + 1 < w and visited[row + x + 1])
                or (y > 0 and visited[row - w + x])
                or (y + 1 < h and visited[row + w + x])
            )
            if touches_ext:
                ring_mark[row + x] = 1
                dist1.append((x, y))

    dist2: list[tuple[int, int]] = []
    for x, y in dist1:
        for nx, ny in ((x - 1, y), (x + 1, y), (x, y - 1), (x, y + 1)):
            if 0 <= nx < w and 0 <= ny < h:
                idx = ny * w + nx
                if not visited[idx] and not ring_mark[idx]:
                    ring_mark[idx] = 2
                    dist2.append((nx, ny))

    # De-fringe against pure white (#FFFFFF) on the 2px outer halo so dark UIs have no white fringe
    def defringe_pixel(x: int, y: int, soft_max_alpha: float = 1.0) -> None:
        r, g, b, _ = px[x, y]
        # How far from white? Pure white = 0, saturated blue/cyan/green = ~0.8-1.0
        d = max(255 - r, 255 - g, 255 - b) / 255.0
        # Map d in [0.02, 0.72] -> alpha in [0, 1]
        if d <= 0.02:
            px[x, y] = (255, 255, 255, 0)
            return
        a = min(1.0, (d - 0.02) / 0.65)
        a = min(a, soft_max_alpha)
        if a <= 0.01:
            px[x, y] = (255, 255, 255, 0)
            return
        # Un-premultiply against white background: c_out = (c - (1 - a) * 255) / a
        ur = int(round(max(0.0, min(255.0, (r - (1.0 - a) * 255.0) / a))))
        ug = int(round(max(0.0, min(255.0, (g - (1.0 - a) * 255.0) / a))))
        ub = int(round(max(0.0, min(255.0, (b - (1.0 - a) * 255.0) / a))))
        px[x, y] = (ur, ug, ub, int(round(a * 255)))

    for x, y in dist1:
        defringe_pixel(x, y, soft_max_alpha=0.96)
    for x, y in dist2:
        r, g, b, _ = px[x, y]
        if min(r, g, b) > 170 and (max(r, g, b) - min(r, g, b)) < 90:
            defringe_pixel(x, y, soft_max_alpha=1.0)

    return rgba.resize((target_size, target_size), LANCZOS)


def trim_transparent(img: Image.Image, pad_px: int = 0) -> Image.Image:
    bbox = img.convert("RGBA").getbbox()
    if not bbox:
        return img
    x0, y0, x1, y1 = bbox
    x0 = max(0, x0 - pad_px)
    y0 = max(0, y0 - pad_px)
    x1 = min(img.width, x1 + pad_px)
    y1 = min(img.height, y1 + pad_px)
    return img.crop((x0, y0, x1, y1))


def fit_centered(
    src: Image.Image,
    canvas_size: int,
    fill_ratio: float,
    bg_rgba: tuple[int, int, int, int] = (0, 0, 0, 0),
    trim: bool = True,
) -> Image.Image:
    rs = _get_rust_brand()
    if rs is not None and hasattr(rs, "fit_centered_rgba"):
        rgba_src = src.convert("RGBA")
        out_bytes = rs.fit_centered_rgba(
            rgba_src.tobytes(),
            rgba_src.width,
            rgba_src.height,
            int(canvas_size),
            float(fill_ratio),
            tuple(int(c) for c in bg_rgba),
            bool(trim),
        )
        return Image.frombytes("RGBA", (int(canvas_size), int(canvas_size)), bytes(out_bytes))
    work = trim_transparent(src) if trim else src.convert("RGBA")
    max_dim = max(1, int(round(canvas_size * fill_ratio)))
    scale = min(max_dim / work.width, max_dim / work.height)
    nw = max(1, int(round(work.width * scale)))
    nh = max(1, int(round(work.height * scale)))
    resized = work.resize((nw, nh), LANCZOS)
    canvas = Image.new("RGBA", (canvas_size, canvas_size), bg_rgba)
    ox = (canvas_size - nw) // 2
    oy = (canvas_size - nh) // 2
    canvas.alpha_composite(resized, (ox, oy))
    return canvas


def build_monochrome_silhouette(src_rgba: Image.Image) -> Image.Image:
    """Create a white silhouette of colored ink strokes (headphones + bubble + waveform E)."""
    rs = _get_rust_brand()
    if rs is not None and hasattr(rs, "build_monochrome_silhouette_rgba"):
        rgba_src = src_rgba.convert("RGBA")
        out_bytes, w, h = rs.build_monochrome_silhouette_rgba(
            rgba_src.tobytes(), rgba_src.width, rgba_src.height
        )
        return Image.frombytes("RGBA", (int(w), int(h)), bytes(out_bytes))
    work = trim_transparent(src_rgba).convert("RGBA")
    out = Image.new("RGBA", work.size, (255, 255, 255, 0))
    sp = work.load()
    dp = out.load()
    for y in range(work.height):
        for x in range(work.width):
            r, g, b, a = sp[x, y]
            if a == 0:
                continue
            # Distance from pure white separates blue/cyan/green ink from white speech-bubble interior
            dist = max(255 - r, 255 - g, 255 - b)
            if dist <= 18:
                continue
            t = min(1.0, (dist - 18) / 55.0)
            out_a = int(round(a * t))
            if out_a > 0:
                dp[x, y] = (255, 255, 255, out_a)
    return out


def _load_font(font_path: Path | None, size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    candidates: list[Path] = []
    if font_path and font_path.exists():
        candidates.append(font_path)
    candidates.extend(
        [
            Path("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"),
            Path("/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf"),
        ]
    )
    for c in candidates:
        if c.exists():
            return ImageFont.truetype(str(c), size)
    return ImageFont.load_default()


def _hex_to_rgb(hx: str) -> tuple[int, int, int]:
    h = hx.lstrip("#")
    return int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)


def generate_og_card(logo_rgba: Image.Image, font_path: Path | None, out_path: Path) -> None:
    w, h = 1280, 640
    img = Image.new("RGB", (w, h), _hex_to_rgb(CANVAS_BG))
    draw = ImageDraw.Draw(img)

    # Subtle vertical/diagonal gradient #F4F7FB -> #EBF2FC
    c1 = _hex_to_rgb(CANVAS_BG)
    c2 = _hex_to_rgb(CANVAS_BG_2)
    for y in range(h):
        t = y / (h - 1)
        r = int(round(c1[0] + (c2[0] - c1[0]) * t))
        g = int(round(c1[1] + (c2[1] - c1[1]) * t))
        b = int(round(c1[2] + (c2[2] - c1[2]) * t))
        draw.line([(0, y), (w, y)], fill=(r, g, b))

    # Top brand accent bar
    draw.rectangle([(0, 0), (w, 12)], fill=_hex_to_rgb(THEME_COLOR))

    # Soft decorative rings on the right (purely geometric, very faint)
    overlay = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    od = ImageDraw.Draw(overlay)
    od.ellipse([900, -140, 1460, 420], fill=(31, 114, 212, 14))
    od.ellipse([980, 340, 1420, 780], fill=(0, 180, 216, 14))
    # Subtle card shadow plate behind logo
    card_x0, card_y0, card_x1, card_y1 = 84, 156, 404, 476
    od.rounded_rectangle(
        [card_x0, card_y0 + 8, card_x1, card_y1 + 8],
        radius=44,
        fill=(15, 23, 42, 18),
    )
    od.rounded_rectangle(
        [card_x0, card_y0, card_x1, card_y1],
        radius=44,
        fill=(255, 255, 255, 255),
        outline=(220, 228, 238, 255),
        width=2,
    )
    img = Image.alpha_composite(img.convert("RGBA"), overlay)

    # Paste centered trimmed logo inside white rounded card
    logo_tile = fit_centered(
        logo_rgba, 260, fill_ratio=OG_CARD_LOGO_FILL_RATIO, bg_rgba=(0, 0, 0, 0), trim=True
    )
    img.alpha_composite(logo_tile, (card_x0 + 30, card_y0 + 30))

    draw = ImageDraw.Draw(img)
    title_font = _load_font(font_path, 78)
    subtitle_font = _load_font(font_path, 30)
    pill_font = _load_font(font_path, 22)
    url_font = _load_font(font_path, 24)

    tx = 468
    draw.text((tx, 168), "OpenCELST", font=title_font, fill=_hex_to_rgb(PRIMARY_DARK))
    draw.text(
        (tx, 274),
        "开源版广东高考英语听说（CELST）",
        font=subtitle_font,
        fill=(51, 65, 85),
    )
    draw.text(
        (tx, 318),
        "全真模拟与训练系统",
        font=subtitle_font,
        fill=(51, 65, 85),
    )

    # Platform pills
    pills = ["Web", "Android", "iOS", "Windows", "MacOS", "Linux"]
    px = tx
    py = 388
    for label in pills:
        bbox = draw.textbbox((0, 0), label, font=pill_font)
        tw = bbox[2] - bbox[0]
        th = bbox[3] - bbox[1]
        pw = tw + 30
        ph = 42
        draw.rounded_rectangle(
            [px, py, px + pw, py + ph],
            radius=21,
            fill=(239, 246, 255),
            outline=(147, 197, 253),
            width=2,
        )
        draw.text((px + 15, py + (ph - th) // 2 - bbox[1]), label, font=pill_font, fill=_hex_to_rgb(PRIMARY_DARK))
        px += pw + 12

    # Footer URL + repo line
    draw.line([(tx, 466), (1188, 466)], fill=(203, 213, 225), width=2)
    draw.text((tx, 488), "opencelst.cv", font=url_font, fill=_hex_to_rgb(THEME_COLOR))
    draw.text(
        (tx + 190, 488),
        "·  github.com/Yuan0-o/OpenCELST",
        font=url_font,
        fill=(100, 116, 139),
    )

    out_path.parent.mkdir(parents=True, exist_ok=True)
    img.convert("RGB").save(out_path, format="PNG", optimize=True)


def generate_derived_brand_assets(logo_rgba: Image.Image, root: Path) -> None:
    """Regenerate logo-square.png, app_icon.ico, and og-card.png from canonical logo RGBA."""
    brand_dir = root / "assets" / "brand"
    brand_dir.mkdir(parents=True, exist_ok=True)

    square_rgba = fit_centered(
        logo_rgba,
        1024,
        fill_ratio=BRAND_SQUARE_FILL_RATIO,
        bg_rgba=(255, 255, 255, 255),
        trim=True,
    )
    square_rgb = square_rgba.convert("RGB")
    square_path = brand_dir / "logo-square.png"
    square_rgb.save(square_path, format="PNG", optimize=True)
    print(f"[brand] Wrote {square_path} ({square_rgb.size}, {square_rgb.mode})")

    ico_path = brand_dir / "app_icon.ico"
    ico_base = fit_centered(
        logo_rgba, 256, fill_ratio=WINDOWS_ICO_FILL_RATIO, bg_rgba=(0, 0, 0, 0), trim=True
    )
    ico_sizes = [(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)]
    ico_base.save(ico_path, format="ICO", sizes=ico_sizes)
    print(f"[brand] Wrote {ico_path} (sizes: {[s[0] for s in ico_sizes]})")

    font_path = root / "assets" / "fonts" / "NotoSansSC-Core-Regular.otf"
    if not font_path.exists():
        font_path = root / "assets" / "fonts" / "NotoSansSC-Regular.otf"
    og_path = brand_dir / "og-card.png"
    generate_og_card(logo_rgba, font_path if font_path.exists() else None, og_path)
    print(f"[brand] Wrote {og_path} (1280x640, RGB)")


def generate_brand_assets(source_path: Path, root: Path) -> None:
    brand_dir = root / "assets" / "brand"
    brand_dir.mkdir(parents=True, exist_ok=True)

    logo_rgba = extract_transparent_logo(source_path, target_size=1024)
    logo_path = brand_dir / "logo.png"
    logo_rgba.save(logo_path, format="PNG", optimize=True)
    print(f"[brand] Wrote {logo_path} ({logo_rgba.size}, {logo_rgba.mode})")

    generate_derived_brand_assets(logo_rgba, root)


def _upsert_meta(html: str, marker_re: str, tag: str) -> str:
    if re.search(marker_re, html, flags=re.IGNORECASE):
        return re.sub(marker_re, tag, html, count=1, flags=re.IGNORECASE)
    return html.replace("</head>", f"  {tag}\n</head>", 1)


def get_brand_version(root: Path) -> str:
    """Return short SHA-256 hash of assets/brand/logo.png + layout version for cache-busting icon URLs."""
    logo_path = root / "assets" / "brand" / "logo.png"
    h = hashlib.sha256(logo_path.read_bytes())
    h.update(ICON_LAYOUT_VERSION.encode("utf-8"))
    return h.hexdigest()[:8]


def apply_web(root: Path, logo_rgba: Image.Image) -> None:
    web_dir = root / "web"
    if not web_dir.exists():
        print("[web] Skipped (web/ not found)")
        return
    icons_dir = web_dir / "icons"
    icons_dir.mkdir(parents=True, exist_ok=True)
    ver = get_brand_version(root)

    # Favicons & icons
    fit_centered(logo_rgba, 32, WEB_FAVICON_FILL_RATIO, (0, 0, 0, 0), trim=True).save(
        web_dir / "favicon.png", format="PNG", optimize=True
    )
    fit_centered(logo_rgba, 256, WEB_FAVICON_FILL_RATIO, (0, 0, 0, 0), trim=True).save(
        web_dir / "favicon.ico", format="ICO", sizes=[(16, 16), (32, 32), (48, 48)]
    )
    fit_centered(logo_rgba, 16, WEB_FAVICON_FILL_RATIO, (0, 0, 0, 0), trim=True).save(
        icons_dir / "favicon-16x16.png", format="PNG", optimize=True
    )
    fit_centered(logo_rgba, 48, WEB_FAVICON_FILL_RATIO, (0, 0, 0, 0), trim=True).save(
        icons_dir / "favicon-48x48.png", format="PNG", optimize=True
    )
    fit_centered(logo_rgba, 192, WEB_PWA_ANY_FILL_RATIO, (0, 0, 0, 0), trim=True).save(
        icons_dir / "Icon-192.png", format="PNG", optimize=True
    )
    fit_centered(logo_rgba, 512, WEB_PWA_ANY_FILL_RATIO, (0, 0, 0, 0), trim=True).save(
        icons_dir / "Icon-512.png", format="PNG", optimize=True
    )
    fit_centered(
        logo_rgba, 192, WEB_PWA_MASKABLE_FILL_RATIO, (255, 255, 255, 255), trim=True
    ).convert("RGB").save(icons_dir / "Icon-maskable-192.png", format="PNG", optimize=True)
    fit_centered(
        logo_rgba, 512, WEB_PWA_MASKABLE_FILL_RATIO, (255, 255, 255, 255), trim=True
    ).convert("RGB").save(icons_dir / "Icon-maskable-512.png", format="PNG", optimize=True)
    apple_icon_path = icons_dir / "apple-touch-icon.png"
    fit_centered(
        logo_rgba, 180, WEB_APPLE_TOUCH_FILL_RATIO, (255, 255, 255, 255), trim=True
    ).convert("RGB").save(apple_icon_path, format="PNG", optimize=True)
    shutil.copy2(apple_icon_path, web_dir / "apple-touch-icon.png")

    shutil.copy2(root / "assets" / "brand" / "logo.png", web_dir / "logo.png")
    shutil.copy2(root / "assets" / "brand" / "og-card.png", web_dir / "og-card.png")

    # Patch web/index.html idempotently
    index_path = web_dir / "index.html"
    if index_path.exists():
        html = index_path.read_text(encoding="utf-8")
        if re.search(r"<title>.*?</title>", html, flags=re.IGNORECASE | re.DOTALL):
            html = re.sub(
                r"<title>.*?</title>",
                f"<title>{APP_TITLE}</title>",
                html,
                count=1,
                flags=re.IGNORECASE | re.DOTALL,
            )
        else:
            html = html.replace("</head>", f"  <title>{APP_TITLE}</title>\n</head>", 1)

        meta_updates = [
            (
                r'<meta\s+name="description"\s+content="[^"]*"\s*/?>',
                f'<meta name="description" content="{APP_DESCRIPTION}">',
            ),
            (
                r'<meta\s+name="apple-mobile-web-app-title"\s+content="[^"]*"\s*/?>',
                f'<meta name="apple-mobile-web-app-title" content="{APP_SHORT_NAME}">',
            ),
            (
                r'<meta\s+name="theme-color"\s+content="[^"]*"\s*/?>',
                f'<meta name="theme-color" content="{THEME_COLOR}">',
            ),
            (
                r'<meta\s+property="og:title"\s+content="[^"]*"\s*/?>',
                f'<meta property="og:title" content="{APP_TITLE}">',
            ),
            (
                r'<meta\s+property="og:description"\s+content="[^"]*"\s*/?>',
                f'<meta property="og:description" content="{APP_DESCRIPTION}">',
            ),
            (
                r'<meta\s+property="og:type"\s+content="[^"]*"\s*/?>',
                '<meta property="og:type" content="website">',
            ),
            (
                r'<meta\s+property="og:image"\s+content="[^"]*"\s*/?>',
                '<meta property="og:image" content="og-card.png">',
            ),
            (
                r'<meta\s+name="twitter:card"\s+content="[^"]*"\s*/?>',
                '<meta name="twitter:card" content="summary_large_image">',
            ),
            (
                r'<meta\s+name="twitter:title"\s+content="[^"]*"\s*/?>',
                f'<meta name="twitter:title" content="{APP_TITLE}">',
            ),
            (
                r'<meta\s+name="twitter:description"\s+content="[^"]*"\s*/?>',
                f'<meta name="twitter:description" content="{APP_DESCRIPTION}">',
            ),
            (
                r'<meta\s+name="twitter:image"\s+content="[^"]*"\s*/?>',
                '<meta name="twitter:image" content="og-card.png">',
            ),
        ]
        for pat, tag in meta_updates:
            html = _upsert_meta(html, pat, tag)

        # Strip all existing icon/manifest <link> tags regardless of attribute order
        html = re.sub(
            r'[ \t]*<link\b(?=[^>]*\brel\s*=\s*["\'](?:shortcut\s+icon|icon|apple-touch-icon|manifest)["\'])[^>]*>\s*\r?\n?',
            "",
            html,
            flags=re.IGNORECASE,
        )
        icon_links = (
            f'  <link rel="icon" type="image/png" sizes="192x192" href="icons/Icon-192.png?v={ver}">\n'
            f'  <link rel="icon" type="image/png" sizes="48x48" href="icons/favicon-48x48.png?v={ver}">\n'
            f'  <link rel="icon" type="image/png" sizes="32x32" href="favicon.png?v={ver}">\n'
            f'  <link rel="icon" type="image/png" sizes="16x16" href="icons/favicon-16x16.png?v={ver}">\n'
            f'  <link rel="icon" sizes="any" href="favicon.ico?v={ver}">\n'
            f'  <link rel="shortcut icon" href="favicon.ico?v={ver}">\n'
            f'  <link rel="apple-touch-icon" sizes="180x180" href="icons/apple-touch-icon.png?v={ver}">\n'
            f'  <link rel="manifest" href="manifest.json?v={ver}">\n'
        )
        html = html.replace("</head>", f"{icon_links}</head>", 1)
        index_path.write_text(html, encoding="utf-8")

    # Patch web/manifest.json idempotently
    manifest_path = web_dir / "manifest.json"
    if manifest_path.exists():
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    else:
        manifest = {"start_url": ".", "display": "standalone", "orientation": "any"}
    manifest["name"] = APP_TITLE
    manifest["short_name"] = APP_SHORT_NAME
    manifest["description"] = APP_DESCRIPTION
    manifest["theme_color"] = THEME_COLOR
    manifest["background_color"] = CANVAS_BG
    manifest["icons"] = [
        {"src": f"icons/Icon-192.png?v={ver}", "sizes": "192x192", "type": "image/png", "purpose": "any"},
        {"src": f"icons/Icon-512.png?v={ver}", "sizes": "512x512", "type": "image/png", "purpose": "any"},
        {
            "src": f"icons/Icon-maskable-192.png?v={ver}",
            "sizes": "192x192",
            "type": "image/png",
            "purpose": "maskable",
        },
        {
            "src": f"icons/Icon-maskable-512.png?v={ver}",
            "sizes": "512x512",
            "type": "image/png",
            "purpose": "maskable",
        },
    ]
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"[web] Applied multi-size favicons, PWA icons, og-card, index.html, and manifest.json (v={ver})")


def _circle_mask(img_rgba: Image.Image) -> Image.Image:
    size = img_rgba.width
    mask = Image.new("L", (size * 2, size * 2), 0)
    ImageDraw.Draw(mask).ellipse((0, 0, size * 2 - 1, size * 2 - 1), fill=255)
    mask = mask.resize((size, size), LANCZOS)
    out = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    out.paste(img_rgba, (0, 0), mask)
    return out


def apply_android(root: Path, logo_rgba: Image.Image) -> None:
    res_dir = root / "android" / "app" / "src" / "main" / "res"
    if not res_dir.parent.exists():
        print("[android] Skipped (android/ not found)")
        return

    mono_src = build_monochrome_silhouette(logo_rgba)

    for dpi, (legacy_sz, fg_sz) in ANDROID_DENSITIES.items():
        d = res_dir / f"mipmap-{dpi}"
        d.mkdir(parents=True, exist_ok=True)
        # Legacy launcher icon on white background
        fit_centered(
            logo_rgba, legacy_sz, ANDROID_LEGACY_FILL_RATIO, (255, 255, 255, 255), trim=True
        ).save(d / "ic_launcher.png", format="PNG", optimize=True)
        # Legacy round icon (circular masked white disc with comfortable safe padding)
        round_base = fit_centered(
            logo_rgba, legacy_sz, ANDROID_ROUND_FILL_RATIO, (255, 255, 255, 255), trim=True
        )
        _circle_mask(round_base).save(d / "ic_launcher_round.png", format="PNG", optimize=True)
        # Adaptive icon foreground (46% so even the speech-bubble tail stays inside 66/108 safe circle)
        fit_centered(
            logo_rgba, fg_sz, ANDROID_ADAPTIVE_FILL_RATIO, (0, 0, 0, 0), trim=True
        ).save(d / "ic_launcher_foreground.png", format="PNG", optimize=True)
        # Adaptive icon monochrome (Material You themed icon, matching safe zone)
        fit_centered(
            mono_src, fg_sz, ANDROID_ADAPTIVE_FILL_RATIO, (0, 0, 0, 0), trim=True
        ).save(d / "ic_launcher_monochrome.png", format="PNG", optimize=True)

    values_dir = res_dir / "values"
    values_dir.mkdir(parents=True, exist_ok=True)
    (values_dir / "ic_launcher_background.xml").write_text(
        '<?xml version="1.0" encoding="utf-8"?>\n'
        "<resources>\n"
        '    <color name="ic_launcher_background">#FFFFFF</color>\n'
        "</resources>\n",
        encoding="utf-8",
    )

    anydpi_dir = res_dir / "mipmap-anydpi-v26"
    anydpi_dir.mkdir(parents=True, exist_ok=True)
    adaptive_xml = (
        '<?xml version="1.0" encoding="utf-8"?>\n'
        '<adaptive-icon xmlns:android="http://schemas.android.com/apk/res/android">\n'
        '    <background android:drawable="@color/ic_launcher_background"/>\n'
        '    <foreground android:drawable="@mipmap/ic_launcher_foreground"/>\n'
        '    <monochrome android:drawable="@mipmap/ic_launcher_monochrome"/>\n'
        "</adaptive-icon>\n"
    )
    (anydpi_dir / "ic_launcher.xml").write_text(adaptive_xml, encoding="utf-8")
    (anydpi_dir / "ic_launcher_round.xml").write_text(adaptive_xml, encoding="utf-8")

    manifest = root / "android" / "app" / "src" / "main" / "AndroidManifest.xml"
    if manifest.exists():
        mtxt = manifest.read_text(encoding="utf-8")
        if 'android:roundIcon="' not in mtxt:
            mtxt = re.sub(
                r'(android:icon="@mipmap/ic_launcher")',
                r'\1\n        android:roundIcon="@mipmap/ic_launcher_round"',
                mtxt,
                count=1,
            )
            manifest.write_text(mtxt, encoding="utf-8")

    print("[android] Applied legacy, round, adaptive foreground, monochrome icons & XMLs")


def apply_ios(root: Path, logo_rgba: Image.Image) -> None:
    ios_assets = root / "ios" / "Runner" / "Assets.xcassets"
    if not ios_assets.parent.exists():
        print("[ios] Skipped (ios/ not found)")
        return
    iconset = ios_assets / "AppIcon.appiconset"
    iconset.mkdir(parents=True, exist_ok=True)

    written: set[str] = set()
    images_json: list[dict[str, str]] = []
    for filename, px_size, idiom, size_str, scale_str in IOS_ICON_SPECS:
        if filename not in written:
            # Opaque RGB PNG (strictly no alpha channel for iOS App Store)
            tile = fit_centered(
                logo_rgba, px_size, IOS_ICON_FILL_RATIO, (255, 255, 255, 255), trim=True
            ).convert("RGB")
            tile.save(iconset / filename, format="PNG", optimize=True)
            written.add(filename)
        images_json.append(
            {
                "size": size_str,
                "idiom": idiom,
                "filename": filename,
                "scale": scale_str,
            }
        )

    contents = {
        "images": images_json,
        "info": {"version": 1, "author": "xcode"},
    }
    (iconset / "Contents.json").write_text(
        json.dumps(contents, indent=2) + "\n", encoding="utf-8"
    )

    launch_dir = ios_assets / "LaunchImage.imageset"
    if launch_dir.exists():
        for name, sz in (("LaunchImage.png", 120), ("LaunchImage@2x.png", 240), ("LaunchImage@3x.png", 360)):
            fit_centered(logo_rgba, sz, IOS_LAUNCH_FILL_RATIO, (0, 0, 0, 0), trim=True).save(
                launch_dir / name, format="PNG", optimize=True
            )

    print(f"[ios] Applied {len(written)} opaque RGB AppIcon PNGs and Contents.json")


def _render_macos_squircle_icon(logo_rgba: Image.Image, px_size: int) -> Image.Image:
    """Render a MacOS Big Sur+ squircle white tile icon on transparent RGBA canvas."""
    render_size = max(px_size * 4, 256)
    canvas = Image.new("RGBA", (render_size, render_size), (0, 0, 0, 0))
    margin = int(round(render_size * 0.098))
    tile_size = render_size - 2 * margin
    radius = int(round(tile_size * 0.225))
    outline_w = max(1, int(round(render_size / 256)))

    draw = ImageDraw.Draw(canvas)
    draw.rounded_rectangle(
        [margin, margin, margin + tile_size - 1, margin + tile_size - 1],
        radius=radius,
        fill=(255, 255, 255, 255),
        outline=(220, 228, 238, 255),
        width=outline_w,
    )

    inner = fit_centered(logo_rgba, tile_size, MACOS_INNER_FILL_RATIO, (0, 0, 0, 0), trim=True)
    canvas.alpha_composite(inner, (margin, margin))
    if canvas.size != (px_size, px_size):
        canvas = canvas.resize((px_size, px_size), LANCZOS)
    return canvas


def apply_macos(root: Path, logo_rgba: Image.Image) -> None:
    macos_assets = root / "macos" / "Runner" / "Assets.xcassets"
    if not macos_assets.parent.exists():
        print("[macos] Skipped (macos/ not found)")
        return
    iconset = macos_assets / "AppIcon.appiconset"
    iconset.mkdir(parents=True, exist_ok=True)

    written: set[str] = set()
    images_json: list[dict[str, str]] = []
    for filename, px_size, size_str, scale_str in MACOS_ICON_SPECS:
        if filename not in written:
            tile = _render_macos_squircle_icon(logo_rgba, px_size)
            tile.save(iconset / filename, format="PNG", optimize=True)
            written.add(filename)
        images_json.append(
            {
                "size": size_str,
                "idiom": "mac",
                "filename": filename,
                "scale": scale_str,
            }
        )

    contents = {
        "images": images_json,
        "info": {"version": 1, "author": "xcode"},
    }
    (iconset / "Contents.json").write_text(
        json.dumps(contents, indent=2) + "\n", encoding="utf-8"
    )
    print(f"[macos] Applied {len(written)} RGBA squircle AppIcon PNGs and Contents.json")


def apply_windows(root: Path, logo_rgba: Image.Image) -> None:
    win_res = root / "windows" / "runner" / "resources"
    if not win_res.parent.exists():
        print("[windows] Skipped (windows/ not found)")
        return
    win_res.mkdir(parents=True, exist_ok=True)
    ico_src = root / "assets" / "brand" / "app_icon.ico"
    ico_dst = win_res / "app_icon.ico"
    if ico_src.exists():
        shutil.copy2(ico_src, ico_dst)
    else:
        ico_base = fit_centered(logo_rgba, 256, WINDOWS_ICO_FILL_RATIO, (0, 0, 0, 0), trim=True)
        ico_base.save(
            ico_dst,
            format="ICO",
            sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)],
        )
    print(f"[windows] Applied {ico_dst.relative_to(root)}")


def apply_linux(root: Path, logo_rgba: Image.Image) -> None:
    linux_dir = root / "linux"
    if not linux_dir.exists():
        print("[linux] Skipped (linux/ not found)")
        return

    res_dir = linux_dir / "runner" / "resources"
    res_dir.mkdir(parents=True, exist_ok=True)
    fit_centered(logo_rgba, 256, LINUX_ICON_FILL_RATIO, (0, 0, 0, 0), trim=True).save(
        res_dir / "app_icon.png", format="PNG", optimize=True
    )

    hicolor_base = linux_dir / "packaging" / "icons" / "hicolor"
    for sz in LINUX_HICOLOR_SIZES:
        d = hicolor_base / f"{sz}x{sz}" / "apps"
        d.mkdir(parents=True, exist_ok=True)
        fit_centered(logo_rgba, sz, LINUX_ICON_FILL_RATIO, (0, 0, 0, 0), trim=True).save(
            d / f"{APP_ID}.png", format="PNG", optimize=True
        )

    desktop_path = linux_dir / "packaging" / f"{APP_ID}.desktop"
    desktop_path.parent.mkdir(parents=True, exist_ok=True)
    desktop_path.write_text(
        "[Desktop Entry]\n"
        "Type=Application\n"
        f"Name={APP_SHORT_NAME}\n"
        "GenericName=CELST Exam Simulator\n"
        f"Comment={APP_DESCRIPTION}\n"
        "Exec=opencelst\n"
        f"Icon={APP_ID}\n"
        "Terminal=false\n"
        "Categories=Education;Languages;\n",
        encoding="utf-8",
    )

    my_app = linux_dir / "runner" / "my_application.cc"
    if my_app.exists():
        txt = my_app.read_text(encoding="utf-8")
        new_txt = txt.replace(
            'gtk_window_set_title(window, "opencelst")',
            'gtk_window_set_title(window, "OpenCELST")',
        )
        new_txt = new_txt.replace(
            'gtk_header_bar_set_title(header_bar, "opencelst")',
            'gtk_header_bar_set_title(header_bar, "OpenCELST")',
        )
        if new_txt != txt:
            my_app.write_text(new_txt, encoding="utf-8")

    print(f"[linux] Applied app_icon.png, {len(LINUX_HICOLOR_SIZES)} hicolor icons, and .desktop")


def _check_img(path: Path, expected_size: tuple[int, int] | None = None, expected_mode: str | None = None) -> None:
    if not path.exists():
        raise AssertionError(f"Missing image: {path}")
    with Image.open(path) as im:
        im.verify()
    with Image.open(path) as im:
        if expected_size and im.size != expected_size:
            raise AssertionError(f"{path}: expected size {expected_size}, got {im.size}")
        if expected_mode and im.mode != expected_mode:
            raise AssertionError(f"{path}: expected mode {expected_mode}, got {im.mode}")


def _check_xml(path: Path) -> None:
    if not path.exists():
        raise AssertionError(f"Missing XML: {path}")
    ET.parse(path)


def _check_ico(path: Path, required_sizes: Iterable[tuple[int, int]]) -> None:
    if not path.exists():
        raise AssertionError(f"Missing ICO: {path}")
    with Image.open(path) as im:
        im.verify()
    with Image.open(path) as im:
        if im.format != "ICO":
            raise AssertionError(f"{path}: expected ICO format, got {im.format}")
        sizes = set(im.info.get("sizes") or ())
        missing = [s for s in required_sizes if s not in sizes]
        if missing:
            raise AssertionError(f"{path}: missing ICO sizes {missing}, found {sorted(sizes)}")


def _check_has_brand_green(path: Path) -> None:
    with Image.open(path) as im:
        rgba = im.convert("RGBA")
        green_px = sum(
            1 for r, g, b, a in rgba.getdata() if a > 128 and g > r + 40 and g > b + 10
        )
    if green_px == 0:
        raise AssertionError(
            f"{path}: no OpenCELST green waveform pixels detected (possible default Flutter icon)"
        )


def verify_web_dir(web_dir: Path, expected_version: str) -> None:
    """Verify web icons, manifest, and index.html metadata in a source web/ or build/web/ directory."""
    _check_img(web_dir / "favicon.png", (32, 32), "RGBA")
    _check_ico(web_dir / "favicon.ico", [(16, 16), (32, 32), (48, 48)])
    _check_img(web_dir / "apple-touch-icon.png", (180, 180), "RGB")
    _check_img(web_dir / "icons" / "favicon-16x16.png", (16, 16), "RGBA")
    _check_img(web_dir / "icons" / "favicon-48x48.png", (48, 48), "RGBA")
    _check_img(web_dir / "icons" / "Icon-192.png", (192, 192), "RGBA")
    _check_img(web_dir / "icons" / "Icon-512.png", (512, 512), "RGBA")
    _check_img(web_dir / "icons" / "Icon-maskable-192.png", (192, 192), "RGB")
    _check_img(web_dir / "icons" / "Icon-maskable-512.png", (512, 512), "RGB")
    _check_img(web_dir / "icons" / "apple-touch-icon.png", (180, 180), "RGB")
    _check_img(web_dir / "logo.png", (1024, 1024), "RGBA")
    _check_img(web_dir / "og-card.png", (1280, 640), "RGB")

    # Pixel signature guard against Flutter's blue-only default icons
    _check_has_brand_green(web_dir / "favicon.png")
    _check_has_brand_green(web_dir / "icons" / "Icon-192.png")
    _check_has_brand_green(web_dir / "icons" / "apple-touch-icon.png")

    manifest = json.loads((web_dir / "manifest.json").read_text(encoding="utf-8"))
    assert manifest.get("short_name") == APP_SHORT_NAME
    icons = manifest.get("icons", [])
    assert len(icons) == 4, f"Expected 4 manifest icons, got {len(icons)}"
    expected_suffix = f"?v={expected_version}"
    for entry in icons:
        src = entry.get("src", "")
        assert src.endswith(expected_suffix), f"Manifest icon missing version suffix {expected_suffix}: {src}"
        assert entry.get("purpose"), f"Manifest icon missing purpose: {entry}"

    html = (web_dir / "index.html").read_text(encoding="utf-8")
    required_snippets = [
        f"favicon.png?v={expected_version}",
        f"favicon.ico?v={expected_version}",
        f"icons/favicon-48x48.png?v={expected_version}",
        f"icons/favicon-16x16.png?v={expected_version}",
        f"icons/Icon-192.png?v={expected_version}",
        f"icons/apple-touch-icon.png?v={expected_version}",
        f"manifest.json?v={expected_version}",
        f'<meta name="apple-mobile-web-app-title" content="{APP_SHORT_NAME}">',
        "og-card.png",
    ]
    for snippet in required_snippets:
        assert snippet in html, f"{web_dir / 'index.html'} missing required snippet: {snippet}"

    forbidden_snippets = [
        'href="favicon.png"',
        'href="icons/Icon-192.png"',
        'href="icons/apple-touch-icon.png"',
    ]
    for snippet in forbidden_snippets:
        assert snippet not in html, f"{web_dir / 'index.html'} contains unversioned icon link: {snippet}"

    print(f"[verify] web OK ({web_dir}, v={expected_version})")


def _check_transparent_safe_bounds(
    path: Path,
    max_fill_ratio: float,
    max_radius_ratio: float | None = None,
    center_tol_px: float = 2.0,
) -> None:
    """Verify non-transparent artwork is centered and fits within safe fill and radius bounds."""
    with Image.open(path) as im:
        rgba = im.convert("RGBA")
    w, h = rgba.size
    alpha = rgba.getchannel("A")
    # Threshold faint AA noise so bounds reflect visible artwork
    mask = alpha.point(lambda a: 255 if a > 128 else 0)
    bbox = mask.getbbox()
    if not bbox:
        raise AssertionError(f"{path}: image has no visible opaque artwork")
    x0, y0, x1, y1 = bbox
    bw = x1 - x0
    bh = y1 - y0
    fill = max(bw / w, bh / h)
    if fill > max_fill_ratio:
        raise AssertionError(
            f"{path}: artwork fill ratio {fill:.3f} exceeds max {max_fill_ratio:.3f} (bbox={bbox}, size={w}x{h})"
        )
    bcx = (x0 + x1) / 2.0
    bcy = (y0 + y1) / 2.0
    cx = w / 2.0
    cy = h / 2.0
    if abs(bcx - cx) > center_tol_px or abs(bcy - cy) > center_tol_px:
        raise AssertionError(
            f"{path}: artwork center ({bcx:.1f}, {bcy:.1f}) off canvas center ({cx:.1f}, {cy:.1f}) by > {center_tol_px}px"
        )
    if max_radius_ratio is not None:
        max_r = max_radius_ratio * min(w, h)
        mp = mask.load()
        worst_r = 0.0
        for y in range(y0, y1):
            for x in range(x0, x1):
                if mp[x, y]:
                    r = math.hypot(x + 0.5 - cx, y + 0.5 - cy)
                    if r > worst_r:
                        worst_r = r
        if worst_r > max_r:
            raise AssertionError(
                f"{path}: artwork max radius {worst_r:.2f}px ({worst_r/min(w,h):.3f}) exceeds safe zone {max_r:.2f}px ({max_radius_ratio:.3f})"
            )


def verify_platforms(root: Path, platforms: Iterable[str]) -> None:
    for p in platforms:
        if p == "web" and (root / "web").exists():
            verify_web_dir(root / "web", get_brand_version(root))

        elif p == "android" and (root / "android").exists():
            res = root / "android" / "app" / "src" / "main" / "res"
            for dpi, (legacy_sz, fg_sz) in ANDROID_DENSITIES.items():
                d = res / f"mipmap-{dpi}"
                _check_img(d / "ic_launcher.png", (legacy_sz, legacy_sz))
                _check_img(d / "ic_launcher_round.png", (legacy_sz, legacy_sz), "RGBA")
                _check_img(d / "ic_launcher_foreground.png", (fg_sz, fg_sz), "RGBA")
                _check_img(d / "ic_launcher_monochrome.png", (fg_sz, fg_sz), "RGBA")
                _check_transparent_safe_bounds(
                    d / "ic_launcher_foreground.png",
                    max_fill_ratio=0.50,
                    max_radius_ratio=33.0 / 108.0,
                )
                _check_transparent_safe_bounds(
                    d / "ic_launcher_monochrome.png",
                    max_fill_ratio=0.50,
                    max_radius_ratio=33.0 / 108.0,
                )
            _check_xml(res / "values" / "ic_launcher_background.xml")
            _check_xml(res / "mipmap-anydpi-v26" / "ic_launcher.xml")
            _check_xml(res / "mipmap-anydpi-v26" / "ic_launcher_round.xml")
            manifest = root / "android" / "app" / "src" / "main" / "AndroidManifest.xml"
            if manifest.exists():
                assert "android:roundIcon=\"@mipmap/ic_launcher_round\"" in manifest.read_text(encoding="utf-8")
            print("[verify] android OK")

        elif p == "ios" and (root / "ios").exists():
            iconset = root / "ios" / "Runner" / "Assets.xcassets" / "AppIcon.appiconset"
            checked: set[str] = set()
            for filename, px_size, _, _, _ in IOS_ICON_SPECS:
                if filename not in checked:
                    _check_img(iconset / filename, (px_size, px_size), "RGB")
                    checked.add(filename)
            contents = json.loads((iconset / "Contents.json").read_text(encoding="utf-8"))
            assert len(contents.get("images", [])) == len(IOS_ICON_SPECS)
            print(f"[verify] ios OK ({len(checked)} RGB icons, no alpha)")

        elif p == "macos" and (root / "macos").exists():
            iconset = root / "macos" / "Runner" / "Assets.xcassets" / "AppIcon.appiconset"
            checked_mac: set[str] = set()
            for filename, px_size, _, _ in MACOS_ICON_SPECS:
                if filename not in checked_mac:
                    _check_img(iconset / filename, (px_size, px_size), "RGBA")
                    checked_mac.add(filename)
            contents = json.loads((iconset / "Contents.json").read_text(encoding="utf-8"))
            assert len(contents.get("images", [])) == len(MACOS_ICON_SPECS)
            print(f"[verify] macos OK ({len(checked_mac)} RGBA squircle icons)")

        elif p == "windows" and (root / "windows").exists():
            ico = root / "windows" / "runner" / "resources" / "app_icon.ico"
            _check_img(ico)
            print("[verify] windows OK")

        elif p == "linux" and (root / "linux").exists():
            linux_app_icon = root / "linux" / "runner" / "resources" / "app_icon.png"
            _check_img(linux_app_icon, (256, 256), "RGBA")
            _check_transparent_safe_bounds(linux_app_icon, max_fill_ratio=0.84)
            for sz in LINUX_HICOLOR_SIZES:
                _check_img(
                    root / "linux" / "packaging" / "icons" / "hicolor" / f"{sz}x{sz}" / "apps" / f"{APP_ID}.png",
                    (sz, sz),
                    "RGBA",
                )
            desktop = root / "linux" / "packaging" / f"{APP_ID}.desktop"
            assert desktop.exists() and f"Icon={APP_ID}" in desktop.read_text(encoding="utf-8")
            print("[verify] linux OK")


def main() -> int:
    ap = argparse.ArgumentParser(description="OpenCELST 品牌素材生成与全平台图标应用工具")
    ap.add_argument("--root", default=".", help="Flutter 仓库根目录")
    ap.add_argument("--generate-brand", action="store_true", help="从原始 logo 生成 assets/brand/Canonical 资产")
    ap.add_argument(
        "--refresh-derived",
        action="store_true",
        help="从现有 assets/brand/logo.png 重新生成 logo-square.png、app_icon.ico 与 og-card.png",
    )
    ap.add_argument("--source", help="--generate-brand 使用的原始图片路径")
    ap.add_argument("--platforms", nargs="*", choices=ALL_PLATFORMS, default=[], help="目标平台列表")
    ap.add_argument("--verify", action="store_true", help="校验已生成的图标与元数据")
    ap.add_argument("--verify-web-dir", help="校验指定 Web 目录（如 build/web）的品牌图标、manifest 与 HTML 引用")
    args = ap.parse_args()

    root = Path(args.root).resolve()

    if args.generate_brand:
        if not args.source:
            ap.error("--generate-brand 需要提供 --source")
        src = Path(args.source).resolve()
        if not src.exists():
            print(f"错误：找不到源图片 {src}", file=sys.stderr)
            return 2
        generate_brand_assets(src, root)

    if args.refresh_derived:
        logo_path = root / "assets" / "brand" / "logo.png"
        if not logo_path.exists():
            print(f"错误：找不到 {logo_path}，请先运行 --generate-brand", file=sys.stderr)
            return 2
        logo_rgba = Image.open(logo_path).convert("RGBA")
        generate_derived_brand_assets(logo_rgba, root)

    if args.platforms:
        logo_path = root / "assets" / "brand" / "logo.png"
        if not logo_path.exists():
            print(f"错误：找不到 {logo_path}，请先运行 --generate-brand", file=sys.stderr)
            return 2
        logo_rgba = Image.open(logo_path).convert("RGBA")
        dispatch = {
            "web": apply_web,
            "android": apply_android,
            "ios": apply_ios,
            "macos": apply_macos,
            "windows": apply_windows,
            "linux": apply_linux,
        }
        for p in args.platforms:
            dispatch[p](root, logo_rgba)
        if args.verify:
            verify_platforms(root, args.platforms)
    elif args.verify and not args.generate_brand and not args.refresh_derived:
        verify_platforms(root, ALL_PLATFORMS)

    if args.verify_web_dir:
        web_dir = Path(args.verify_web_dir).resolve()
        verify_web_dir(web_dir, get_brand_version(root))

    return 0


if __name__ == "__main__":
    sys.exit(main())
