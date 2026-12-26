#!/usr/bin/env python3
"""Unit tests for OpenCELST web brand icon generation and verification."""
from __future__ import annotations

import json
import math
import re
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

from PIL import Image

TOOLS_DIR = Path(__file__).resolve().parent
REPO_ROOT = TOOLS_DIR.parent
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

import apply_brand_icons as abi  # noqa: E402

DEFAULT_FLUTTER_INDEX_HTML = """<!DOCTYPE html>
<html>
<head>
  <base href="$FLUTTER_BASE_HREF">
  <meta charset="UTF-8">
  <meta content="IE=Edge" http-equiv="X-UA-Compatible">
  <meta name="description" content="A new Flutter project.">
  <meta name="mobile-web-app-capable" content="yes">
  <meta name="apple-mobile-web-app-status-bar-style" content="black">
  <meta name="apple-mobile-web-app-title" content="opencelst">
  <link rel="apple-touch-icon" href="icons/Icon-192.png">
  <link rel="icon" type="image/png" href="favicon.png"/>
  <link rel="stylesheet" href="custom.css">
  <title>opencelst</title>
  <link rel="manifest" href="manifest.json">
</head>
<body>
  <script src="flutter_bootstrap.js" async></script>
</body>
</html>
"""

DEFAULT_FLUTTER_MANIFEST = {
    "name": "opencelst",
    "short_name": "opencelst",
    "start_url": ".",
    "display": "standalone",
    "background_color": "#0175C2",
    "theme_color": "#0175C2",
    "description": "A new Flutter project.",
    "orientation": "portrait-primary",
    "prefer_related_applications": False,
    "icons": [
        {"src": "icons/Icon-192.png", "sizes": "192x192", "type": "image/png"},
        {"src": "icons/Icon-512.png", "sizes": "512x512", "type": "image/png"},
    ],
}


class TestApplyWebBrandIcons(unittest.TestCase):
    def _make_temp_repo(self) -> tuple[tempfile.TemporaryDirectory[str], Path]:
        tmp = tempfile.TemporaryDirectory(prefix="opencelst-web-brand-test-")
        root = Path(tmp.name)
        brand_dst = root / "assets" / "brand"
        brand_dst.mkdir(parents=True)
        shutil.copy2(REPO_ROOT / "assets" / "brand" / "logo.png", brand_dst / "logo.png")
        shutil.copy2(REPO_ROOT / "assets" / "brand" / "og-card.png", brand_dst / "og-card.png")
        web_dir = root / "web"
        (web_dir / "icons").mkdir(parents=True)
        (web_dir / "index.html").write_text(DEFAULT_FLUTTER_INDEX_HTML, encoding="utf-8")
        (web_dir / "manifest.json").write_text(
            json.dumps(DEFAULT_FLUTTER_MANIFEST, indent=2) + "\n", encoding="utf-8"
        )
        return tmp, root

    def test_apply_web_idempotent_and_verified(self) -> None:
        tmp, root = self._make_temp_repo()
        self.addCleanup(tmp.cleanup)

        logo_rgba = Image.open(root / "assets" / "brand" / "logo.png").convert("RGBA")
        ver = abi.get_brand_version(root)

        abi.apply_web(root, logo_rgba)
        html_1 = (root / "web" / "index.html").read_text(encoding="utf-8")
        manifest_1 = (root / "web" / "manifest.json").read_text(encoding="utf-8")

        # Preserves non-icon link tags
        self.assertIn('<link rel="stylesheet" href="custom.css">', html_1)

        # Idempotent on repeated runs
        abi.apply_web(root, logo_rgba)
        html_2 = (root / "web" / "index.html").read_text(encoding="utf-8")
        manifest_2 = (root / "web" / "manifest.json").read_text(encoding="utf-8")
        self.assertEqual(html_1, html_2)
        self.assertEqual(manifest_1, manifest_2)

        # Exactly one manifest link, one apple-touch-icon link, and no duplicate shortcut icon
        self.assertEqual(len(re.findall(r'rel="manifest"', html_2)), 1)
        self.assertEqual(len(re.findall(r'rel="apple-touch-icon"', html_2)), 1)
        self.assertEqual(len(re.findall(r'rel="shortcut icon"', html_2)), 1)
        self.assertEqual(len(re.findall(r'rel="icon"', html_2)), 5)

        abi.verify_web_dir(root / "web", ver)

    def test_verify_web_dir_rejects_blue_only_flutter_favicon(self) -> None:
        tmp, root = self._make_temp_repo()
        self.addCleanup(tmp.cleanup)

        logo_rgba = Image.open(root / "assets" / "brand" / "logo.png").convert("RGBA")
        ver = abi.get_brand_version(root)
        abi.apply_web(root, logo_rgba)

        # Overwrite favicon.png with a blue-only square mimicking the Flutter default icon
        Image.new("RGBA", (32, 32), (1, 117, 194, 255)).save(root / "web" / "favicon.png")
        with self.assertRaises(AssertionError):
            abi.verify_web_dir(root / "web", ver)

    def test_intro_page_uses_versioned_icons(self) -> None:
        ver = abi.get_brand_version(REPO_ROOT)
        intro_html = (REPO_ROOT / "docs" / "intro" / "index.html").read_text(encoding="utf-8")
        icon_hrefs = re.findall(
            r'<link\b[^>]*\brel="(?:shortcut\s+icon|icon|apple-touch-icon)"[^>]*\bhref="([^"]+)"',
            intro_html,
            flags=re.IGNORECASE,
        )
        self.assertGreaterEqual(len(icon_hrefs), 7)
        for href in icon_hrefs:
            self.assertTrue(
                href.endswith(f"?v={ver}"),
                f"Intro page icon link missing ?v={ver}: {href}",
            )


    def _non_white_stats(
        self, img: Image.Image, *, require_opaque: bool = False
    ) -> tuple[tuple[int, int, int, int], float]:
        rgba = img.convert("RGBA")
        w, h = rgba.size
        px = rgba.load()
        x0, y0, x1, y1 = w, h, -1, -1
        cx, cy = w / 2.0, h / 2.0
        worst_r = 0.0
        alpha_min = 254 if require_opaque else 128
        for y in range(h):
            for x in range(w):
                r, g, b, a = px[x, y]
                if a > alpha_min and (r < 245 or g < 245 or b < 245):
                    if x < x0:
                        x0 = x
                    if y < y0:
                        y0 = y
                    if x + 1 > x1:
                        x1 = x + 1
                    if y + 1 > y1:
                        y1 = y + 1
                    d = math.hypot(x + 0.5 - cx, y + 0.5 - cy)
                    if d > worst_r:
                        worst_r = d
        self.assertGreater(x1, x0, "Expected non-white artwork pixels")
        return (x0, y0, x1, y1), worst_r

    def _alpha_stats(self, img: Image.Image) -> tuple[tuple[int, int, int, int], float]:
        rgba = img.convert("RGBA")
        w, h = rgba.size
        alpha = rgba.getchannel("A")
        mask = alpha.point(lambda a: 255 if a > 128 else 0)
        bbox = mask.getbbox()
        self.assertIsNotNone(bbox, "Expected opaque artwork pixels")
        assert bbox is not None
        x0, y0, x1, y1 = bbox
        cx, cy = w / 2.0, h / 2.0
        mp = mask.load()
        worst_r = 0.0
        for y in range(y0, y1):
            for x in range(x0, x1):
                if mp[x, y]:
                    d = math.hypot(x + 0.5 - cx, y + 0.5 - cy)
                    if d > worst_r:
                        worst_r = d
        return bbox, worst_r

    def _assert_centered(self, bbox: tuple[int, int, int, int], size: int, tol: float = 2.0) -> None:
        x0, y0, x1, y1 = bbox
        bcx = (x0 + x1) / 2.0
        bcy = (y0 + y1) / 2.0
        c = size / 2.0
        self.assertLessEqual(abs(bcx - c), tol, f"Horizontal center {bcx} off {c} (bbox={bbox})")
        self.assertLessEqual(abs(bcy - c), tol, f"Vertical center {bcy} off {c} (bbox={bbox})")

    def test_android_adaptive_icon_safe_zone_and_centering(self) -> None:
        tmp, root = self._make_temp_repo()
        self.addCleanup(tmp.cleanup)
        (root / "android" / "app" / "src" / "main").mkdir(parents=True)

        logo_rgba = Image.open(root / "assets" / "brand" / "logo.png").convert("RGBA")
        abi.apply_android(root, logo_rgba)
        abi.verify_platforms(root, ["android"])

        d = root / "android" / "app" / "src" / "main" / "res" / "mipmap-xxxhdpi"
        for name in ("ic_launcher_foreground.png", "ic_launcher_monochrome.png"):
            with Image.open(d / name) as im:
                self.assertEqual(im.size, (432, 432))
                bbox, worst_r = self._alpha_stats(im)
            fill = max((bbox[2] - bbox[0]) / 432.0, (bbox[3] - bbox[1]) / 432.0)
            self.assertGreaterEqual(fill, 0.42, f"{name} too small: {fill:.3f}")
            self.assertLessEqual(fill, 0.49, f"{name} too large: {fill:.3f}")
            self._assert_centered(bbox, 432, tol=2.0)
            self.assertLess(
                worst_r,
                432.0 * (33.0 / 108.0),
                f"{name} exceeds 66dp safe circle: r={worst_r:.2f}",
            )

        with Image.open(d / "ic_launcher.png") as im:
            self.assertEqual(im.size, (192, 192))
            bbox, _ = self._non_white_stats(im)
        legacy_fill = max((bbox[2] - bbox[0]) / 192.0, (bbox[3] - bbox[1]) / 192.0)
        self.assertLessEqual(legacy_fill, 0.76, f"ic_launcher.png too large: {legacy_fill:.3f}")
        self._assert_centered(bbox, 192, tol=2.0)

        with Image.open(d / "ic_launcher_round.png") as im:
            self.assertEqual(im.size, (192, 192))
            bbox, worst_r = self._non_white_stats(im, require_opaque=True)
        self._assert_centered(bbox, 192, tol=2.0)
        self.assertLess(worst_r, 0.43 * 192.0, f"ic_launcher_round.png too tight: r={worst_r:.2f}")

    def test_all_other_platforms_safe_margin_and_centering(self) -> None:
        tmp, root = self._make_temp_repo()
        self.addCleanup(tmp.cleanup)
        shutil.copy2(REPO_ROOT / "assets" / "brand" / "app_icon.ico", root / "assets" / "brand" / "app_icon.ico")
        shutil.copy2(
            REPO_ROOT / "assets" / "brand" / "logo-square.png",
            root / "assets" / "brand" / "logo-square.png",
        )
        (root / "ios" / "Runner").mkdir(parents=True)
        (root / "macos" / "Runner").mkdir(parents=True)
        (root / "windows" / "runner").mkdir(parents=True)
        (root / "linux").mkdir(parents=True)

        logo_rgba = Image.open(root / "assets" / "brand" / "logo.png").convert("RGBA")
        abi.apply_ios(root, logo_rgba)
        abi.apply_macos(root, logo_rgba)
        abi.apply_windows(root, logo_rgba)
        abi.apply_linux(root, logo_rgba)
        abi.apply_web(root, logo_rgba)
        abi.verify_platforms(root, ["ios", "macos", "windows", "linux", "web"])

        # iOS 1024x1024
        with Image.open(
            root / "ios" / "Runner" / "Assets.xcassets" / "AppIcon.appiconset" / "Icon-App-1024x1024@1x.png"
        ) as im:
            bbox, _ = self._non_white_stats(im)
        ios_fill = max((bbox[2] - bbox[0]) / 1024.0, (bbox[3] - bbox[1]) / 1024.0)
        self.assertGreaterEqual(ios_fill, 0.68)
        self.assertLessEqual(ios_fill, 0.76)
        self._assert_centered(bbox, 1024, tol=3.0)

        # macOS 1024x1024 (exclude outer squircle tile border by checking saturated ink)
        with Image.open(
            root / "macos" / "Runner" / "Assets.xcassets" / "AppIcon.appiconset" / "app_icon_1024.png"
        ) as im:
            rgba = im.convert("RGBA")
            px = rgba.load()
            x0, y0, x1, y1 = 1024, 1024, -1, -1
            for y in range(1024):
                for x in range(1024):
                    r, g, b, a = px[x, y]
                    if a > 128 and (max(r, g, b) - min(r, g, b)) > 40:
                        if x < x0:
                            x0 = x
                        if y < y0:
                            y0 = y
                        if x + 1 > x1:
                            x1 = x + 1
                        if y + 1 > y1:
                            y1 = y + 1
            bbox = (x0, y0, x1, y1)
        mac_fill = max((bbox[2] - bbox[0]) / 1024.0, (bbox[3] - bbox[1]) / 1024.0)
        self.assertGreaterEqual(mac_fill, 0.54, f"macOS inner ink too small: {mac_fill:.3f}")
        self.assertLessEqual(mac_fill, 0.62, f"macOS inner ink too large: {mac_fill:.3f}")
        self._assert_centered(bbox, 1024, tol=3.0)

        # Windows app_icon.ico (256x256 layer) and canonical assets/brand/app_icon.ico
        for ico_path in (
            root / "windows" / "runner" / "resources" / "app_icon.ico",
            REPO_ROOT / "assets" / "brand" / "app_icon.ico",
        ):
            with Image.open(ico_path) as im:
                im.size = (256, 256)
                bbox, _ = self._alpha_stats(im)
            win_fill = max((bbox[2] - bbox[0]) / 256.0, (bbox[3] - bbox[1]) / 256.0)
            self.assertGreaterEqual(win_fill, 0.76, f"{ico_path} fill {win_fill:.3f}")
            self.assertLessEqual(win_fill, 0.84, f"{ico_path} fill {win_fill:.3f}")
            self._assert_centered(bbox, 256, tol=2.0)

        # Linux 256x256 app_icon.png
        with Image.open(root / "linux" / "runner" / "resources" / "app_icon.png") as im:
            bbox, _ = self._alpha_stats(im)
        linux_fill = max((bbox[2] - bbox[0]) / 256.0, (bbox[3] - bbox[1]) / 256.0)
        self.assertGreaterEqual(linux_fill, 0.76)
        self.assertLessEqual(linux_fill, 0.84)
        self._assert_centered(bbox, 256, tol=2.0)

        # Web icons
        with Image.open(root / "web" / "icons" / "Icon-maskable-512.png") as im:
            bbox, worst_r = self._non_white_stats(im)
        self._assert_centered(bbox, 512, tol=2.0)
        self.assertLess(worst_r, 0.40 * 512.0, f"Maskable icon exceeds 80% safe circle: r={worst_r:.2f}")

        with Image.open(root / "web" / "icons" / "apple-touch-icon.png") as im:
            bbox, _ = self._non_white_stats(im)
        apple_fill = max((bbox[2] - bbox[0]) / 180.0, (bbox[3] - bbox[1]) / 180.0)
        self.assertLessEqual(apple_fill, 0.76)
        self._assert_centered(bbox, 180, tol=2.0)

        with Image.open(root / "web" / "icons" / "Icon-512.png") as im:
            bbox, _ = self._alpha_stats(im)
        pwa_fill = max((bbox[2] - bbox[0]) / 512.0, (bbox[3] - bbox[1]) / 512.0)
        self.assertLessEqual(pwa_fill, 0.82)
        self._assert_centered(bbox, 512, tol=2.0)

        # Canonical assets/brand/logo-square.png
        with Image.open(REPO_ROOT / "assets" / "brand" / "logo-square.png") as im:
            bbox, _ = self._non_white_stats(im)
        sq_fill = max((bbox[2] - bbox[0]) / 1024.0, (bbox[3] - bbox[1]) / 1024.0)
        self.assertGreaterEqual(sq_fill, 0.68)
        self.assertLessEqual(sq_fill, 0.76)
        self._assert_centered(bbox, 1024, tol=3.0)


if __name__ == "__main__":
    unittest.main()
