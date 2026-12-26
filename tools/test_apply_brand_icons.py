#!/usr/bin/env python3
"""Unit tests for OpenCELST web brand icon generation and verification."""
from __future__ import annotations

import json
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


if __name__ == "__main__":
    unittest.main()
