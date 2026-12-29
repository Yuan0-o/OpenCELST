#!/usr/bin/env python3
"""Unit tests for tools/check_font_coverage.py (pure stdlib)."""
from __future__ import annotations

import io
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

ROOT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT_DIR / "tools"))

import check_font_coverage as cfc  # noqa: E402


def _build_bitmap(codepoints: set[int]) -> bytes:
    buf = bytearray(8192)
    for cp in codepoints:
        if 0 <= cp <= 0xFFFF:
            buf[cp >> 3] |= 1 << (cp & 7)
    return bytes(buf)


def _seed_fake_fonts(root: Path, bitmap_cps: set[int]) -> None:
    fdir = root / "assets" / "fonts"
    fdir.mkdir(parents=True, exist_ok=True)
    (fdir / "core_coverage.bin").write_bytes(_build_bitmap(bitmap_cps))
    for name in (
        "NotoSansSC-Core-Regular.otf",
        "NotoSansSC-Core-Bold.otf",
        "NotoSansSymbols-Core.ttf",
        "NotoSansSC-Ext-Regular.otf",
    ):
        (fdir / name).write_bytes(b"font")


class CheckFontCoverageUnitTests(unittest.TestCase):
    def test_load_coverage_bitmap_decoding_and_validation(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            bad = Path(td) / "bad.bin"
            bad.write_bytes(b"\x00" * 100)
            with self.assertRaises(ValueError):
                cfc.load_coverage_bitmap(bad)

            good = Path(td) / "good.bin"
            expected = {0x0000, 0x0041, 0x4E2D, 0xFFFF}
            good.write_bytes(_build_bitmap(expected))
            self.assertEqual(cfc.load_coverage_bitmap(good), expected)

    def test_scan_missing_characters_ignores_control_and_caps_locs(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            covered = {ord(c) for c in "abc \n\t"}
            for i in range(7):
                p = root / "lib" / f"f{i}.dart"
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_text("\ufeffabc\x01\x02\x7f\u4E2D\U0001F600", encoding="utf-8")
            # Non-checked extension and invalid UTF-8 should be ignored
            (root / "lib" / "skip.bin").write_text("\u9999", encoding="utf-8")
            (root / "lib" / "bad.txt").write_bytes(b"\xff\xfe\xfd")
            (root / "assets" / "papers").mkdir(parents=True)
            (root / "assets" / "papers" / "p.json").write_text("{}", encoding="utf-8")

            missing = cfc.scan_missing_characters(root, covered)
            self.assertIn(0x4E2D, missing)
            self.assertIn(0x1F600, missing)
            self.assertIn(ord("{"), missing)
            self.assertNotIn(0xFEFF, missing)
            self.assertNotIn(0x01, missing)
            self.assertNotIn(0x9999, missing)
            self.assertEqual(len(missing[0x4E2D]), 5)

    def test_verify_font_coverage_error_and_success_paths(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            with mock.patch.object(cfc, "_rust_accel", None):
                with self.assertRaises(FileNotFoundError):
                    cfc.verify_font_coverage(root)

                covered = {ord(c) for c in "Hello {}"}
                _seed_fake_fonts(root, covered)
                (root / "assets" / "fonts" / "NotoSansSC-Core-Bold.otf").write_bytes(b"")
                with self.assertRaises(FileNotFoundError):
                    cfc.verify_font_coverage(root)

                (root / "assets" / "fonts" / "NotoSansSC-Core-Bold.otf").write_bytes(b"font")
                (root / "lib").mkdir()
                (root / "lib" / "a.dart").write_text("Hello", encoding="utf-8")

                # Out-of-sync bitmap vs font cmaps
                with mock.patch.object(cfc, "load_font_cmaps", return_value=covered | {0x4E2D}):
                    with self.assertRaises(ValueError) as ctx:
                        cfc.verify_font_coverage(root)
                self.assertIn("out of sync", str(ctx.exception))

                # Missing glyph in repo
                (root / "lib" / "a.dart").write_text("Hello\u4E2D", encoding="utf-8")
                with mock.patch.object(cfc, "load_font_cmaps", return_value=covered):
                    with self.assertRaises(ValueError) as ctx:
                        cfc.verify_font_coverage(root)
                self.assertIn("U+4E2D", str(ctx.exception))

                # Clean repo with matching bitmap and cmaps
                (root / "lib" / "a.dart").write_text("Hello", encoding="utf-8")
                with mock.patch.object(cfc, "load_font_cmaps", return_value=covered | {0x1F600}):
                    total, bmp = cfc.verify_font_coverage(root)
                self.assertEqual(total, len(covered) + 1)
                self.assertEqual(bmp, len(covered))

    def test_main_exit_codes(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            covered = {ord(c) for c in "ok"}
            _seed_fake_fonts(root, covered)
            (root / "lib").mkdir()
            (root / "lib" / "main.dart").write_text("ok", encoding="utf-8")

            out = io.StringIO()
            with (
                mock.patch.object(cfc, "_rust_accel", None),
                mock.patch.object(cfc, "load_font_cmaps", return_value=None),
                redirect_stdout(out),
            ):
                rc = cfc.main(["--root", str(root)])
            self.assertEqual(rc, 0)
            self.assertIn("[font coverage OK]", out.getvalue())

            (root / "lib" / "main.dart").write_text("ok\u672A", encoding="utf-8")
            err = io.StringIO()
            with (
                mock.patch.object(cfc, "_rust_accel", None),
                mock.patch.object(cfc, "load_font_cmaps", return_value=None),
                redirect_stderr(err),
            ):
                rc_fail = cfc.main(["--root", str(root)])
            self.assertEqual(rc_fail, 1)
            self.assertIn("U+672A", err.getvalue())


if __name__ == "__main__":
    unittest.main(verbosity=2)
