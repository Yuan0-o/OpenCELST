#!/usr/bin/env python3
"""Edge-case unit tests for tools/apply_brand_icons.py (pure stdlib + PIL)."""
from __future__ import annotations

import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path

from PIL import Image, ImageDraw

ROOT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT_DIR / "tools"))

import apply_brand_icons as abi  # noqa: E402


def _make_logo(size: int = 128) -> Image.Image:
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    outer = max(2, size // 5)
    inner = max(outer + 2, size // 3)
    d.ellipse((outer, outer, size - outer, size - outer), fill=(255, 255, 255, 255))
    d.rectangle((inner, inner, size - inner, size - inner), fill=(30, 180, 90, 255))
    return img


class ApplyBrandIconsEdgeTests(unittest.TestCase):
    def test_color_crop_fit_silhouette_mask_and_upsert_meta(self) -> None:
        self.assertTrue(abi._is_near_white(250, 248, 245))
        self.assertFalse(abi._is_near_white(200, 248, 245))
        self.assertEqual(abi._hex_to_rgb("#0a84ff"), (10, 132, 255))

        empty = Image.new("RGBA", (40, 40), (0, 0, 0, 0))
        self.assertEqual(abi.trim_transparent(empty).size, (40, 40))

        padded = Image.new("RGBA", (80, 80), (0, 0, 0, 0))
        ImageDraw.Draw(padded).rectangle((30, 30, 49, 49), fill=(20, 160, 80, 255))
        cropped = abi.trim_transparent(padded, pad_px=4)
        self.assertEqual(cropped.size, (28, 28))

        fitted = abi.fit_centered(_make_logo(), 96, 0.7, (255, 255, 255, 255))
        self.assertEqual(fitted.size, (96, 96))
        self.assertEqual(fitted.mode, "RGBA")

        sil = abi.build_monochrome_silhouette(_make_logo())
        self.assertEqual(sil.mode, "RGBA")
        # Pure white pixels should be stripped while colored pixels remain white-tinted
        self.assertTrue(any(p[3] > 0 and p[:3] == (255, 255, 255) for p in sil.getdata()))

        masked = abi._circle_mask(_make_logo(64))
        self.assertEqual(masked.getpixel((0, 0))[3], 0)

        html = "<html><head><title>T</title></head></html>"
        inserted = abi._upsert_meta(html, r'<meta name="theme-color"[^>]*>', '<meta name="theme-color" content="#007AFF">')
        self.assertIn('content="#007AFF"', inserted)
        replaced = abi._upsert_meta(inserted, r'<meta name="theme-color"[^>]*>', '<meta name="theme-color" content="#0A84FF">')
        self.assertIn('content="#0A84FF"', replaced)
        self.assertNotIn('content="#007AFF"', replaced)

    def test_macos_squircle_and_og_card_generation(self) -> None:
        logo = _make_logo(128)
        sq = abi._render_macos_squircle_icon(logo, 128)
        self.assertEqual(sq.size, (128, 128))
        self.assertEqual(sq.mode, "RGBA")
        self.assertEqual(sq.getpixel((0, 0))[3], 0)

        with tempfile.TemporaryDirectory() as td:
            og_path = Path(td) / "og-card.png"
            abi.generate_og_card(logo, None, og_path)
            self.assertTrue(og_path.is_file())
            with Image.open(og_path) as im:
                self.assertEqual(im.size, (1280, 640))
                self.assertEqual(im.mode, "RGB")

    def test_verification_helpers(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            img_path = root / "green.png"
            _make_logo(100).save(img_path, format="PNG")
            abi._check_img(img_path, (100, 100), "RGBA")
            abi._check_has_brand_green(img_path)
            abi._check_transparent_safe_bounds(img_path, max_fill_ratio=0.65, max_radius_ratio=0.45)

            with self.assertRaises(AssertionError):
                abi._check_img(root / "missing.png")
            with self.assertRaises(AssertionError):
                abi._check_img(img_path, (64, 64))
            with self.assertRaises(AssertionError):
                abi._check_img(img_path, expected_mode="RGB")
            with self.assertRaises(AssertionError):
                abi._check_transparent_safe_bounds(img_path, max_fill_ratio=0.3)

            blue_path = root / "blue.png"
            Image.new("RGBA", (32, 32), (0, 100, 255, 255)).save(blue_path, format="PNG")
            with self.assertRaises(AssertionError):
                abi._check_has_brand_green(blue_path)

            empty_path = root / "empty.png"
            Image.new("RGBA", (32, 32), (0, 0, 0, 0)).save(empty_path, format="PNG")
            with self.assertRaises(AssertionError):
                abi._check_transparent_safe_bounds(empty_path, max_fill_ratio=1.0)

            xml_ok = root / "ok.xml"
            xml_ok.write_text("<root><item/></root>", encoding="utf-8")
            abi._check_xml(xml_ok)
            xml_bad = root / "bad.xml"
            xml_bad.write_text("<root><unclosed></root>", encoding="utf-8")
            with self.assertRaises(ET.ParseError):
                abi._check_xml(xml_bad)
            with self.assertRaises(AssertionError):
                abi._check_xml(root / "nope.xml")

            ico_path = root / "fav.ico"
            _make_logo(64).save(ico_path, format="ICO", sizes=[(16, 16), (32, 32)])
            abi._check_ico(ico_path, [(16, 16), (32, 32)])
            with self.assertRaises(AssertionError):
                abi._check_ico(ico_path, [(16, 16), (48, 48)])


if __name__ == "__main__":
    unittest.main(verbosity=2)
