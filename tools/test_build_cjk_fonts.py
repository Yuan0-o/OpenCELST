#!/usr/bin/env python3
"""Unit tests for tools/build_cjk_fonts.py."""
from __future__ import annotations

import importlib.util
import sys
import tempfile
import types
import unittest
from pathlib import Path
from types import SimpleNamespace

TOOLS_DIR = Path(__file__).resolve().parent
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

_added_ft_stubs: list[str] = []
if importlib.util.find_spec("fontTools") is None:
    # build_cjk_fonts imports fontTools at module top-level, though these unit tests
    # only exercise pure-Python helpers; provide temporary stubs on minimal CI runners.
    _ft_mod = types.ModuleType("fontTools")
    _ft_merge = types.ModuleType("fontTools.merge")
    _ft_merge.Merger = object  # type: ignore[attr-defined]
    _ft_subset = types.ModuleType("fontTools.subset")
    _ft_subset.Options = object  # type: ignore[attr-defined]
    _ft_subset.Subsetter = object  # type: ignore[attr-defined]
    _ft_ttlib = types.ModuleType("fontTools.ttLib")
    _ft_ttlib.TTCollection = object  # type: ignore[attr-defined]
    _ft_ttlib.TTFont = object  # type: ignore[attr-defined]
    for _name, _mod in (
        ("fontTools", _ft_mod),
        ("fontTools.merge", _ft_merge),
        ("fontTools.subset", _ft_subset),
        ("fontTools.ttLib", _ft_ttlib),
    ):
        if _name not in sys.modules:
            sys.modules[_name] = _mod
            _added_ft_stubs.append(_name)

try:
    import build_cjk_fonts as bcf  # noqa: E402
finally:
    for _name in _added_ft_stubs:
        sys.modules.pop(_name, None)
import check_font_coverage as cfc  # noqa: E402


class BuildCjkFontsTests(unittest.TestCase):
    def test_enumerate_gb2312_codepoints(self) -> None:
        cps = bcf.enumerate_gb2312_codepoints()
        self.assertGreaterEqual(len(cps), 6700)
        for ch in "中国粤听说，。！？":
            self.assertIn(ord(ch), cps, msg=ch)

    def test_scan_repo_codepoints_filters_dirs_exts_and_invalid_utf8(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "lib").mkdir(parents=True)
            (root / "papers").mkdir(parents=True)
            (root / "server").mkdir(parents=True)

            # Scanned files
            (root / "lib" / "a.dart").write_text("\ufeff你好\n\t\r", encoding="utf-8")
            (root / "papers" / "b.json").write_text('{"t":"粤"}', encoding="utf-8")
            (root / "papers" / "c.txt").write_text("Z", encoding="utf-8")
            (root / "papers" / "d.srt").write_text("Ω", encoding="utf-8")
            (root / "papers" / "e.md").write_text("§", encoding="utf-8")

            # Ignored extension / dir / invalid utf-8
            (root / "lib" / "skip.py").write_text("龍", encoding="utf-8")
            (root / "lib" / "bad.txt").write_bytes(b"\xff\xfe\x00\x80")
            (root / "server" / "skip.dart").write_text("龜", encoding="utf-8")

            cps = bcf.scan_repo_codepoints(root)
            for ch in "你好粤ZΩ§":
                self.assertIn(ord(ch), cps, msg=ch)
            for ch in "\ufeff\n\t\r龍龜":
                self.assertNotIn(ord(ch), cps, msg=repr(ch))

    def test_build_core_codepoint_set_includes_standard_and_repo_chars(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "lib").mkdir(parents=True)
            (root / "lib" / "extra.dart").write_text("const s = '★♪';", encoding="utf-8")

            cps = bcf.build_core_codepoint_set(root)
            for ch in "Az09§ŋəʃʊː—…①⑳✔✗中粤★♪":
                self.assertIn(ord(ch), cps, msg=ch)
            for ch in bcf.EXTRA_MODERN_HANZI[:15]:
                self.assertIn(ord(ch), cps, msg=ch)

    def test_write_coverage_bitmap_roundtrip(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            out = Path(td) / "nested" / "core_coverage.bin"
            raw = bcf.write_coverage_bitmap({0x0000, 0x0041, 0x4E2D, 0xFFFF, 0x1F600, -5}, out)
            self.assertEqual(len(raw), 8192)
            self.assertEqual(out.read_bytes(), raw)

            loaded = cfc.load_coverage_bitmap(out)
            self.assertEqual(loaded, {0x0000, 0x0041, 0x4E2D, 0xFFFF})

    def test_normalize_cjk_vertical_metrics(self) -> None:
        os2 = SimpleNamespace(
            version=3,
            fsSelection=0x0001,
            sTypoAscender=880,
            sTypoDescender=-120,
            sTypoLineGap=200,
        )
        hhea = SimpleNamespace(ascent=1160, descent=-288, lineGap=99)
        fake_font = {"OS/2": os2, "hhea": hhea}

        bcf._normalize_cjk_vertical_metrics(fake_font)  # type: ignore[arg-type]
        self.assertEqual(os2.version, 4)
        self.assertEqual(os2.fsSelection & 0x0080, 0x0080)
        self.assertEqual(os2.fsSelection & 0x0001, 0x0001)
        self.assertEqual((os2.sTypoAscender, os2.sTypoDescender, os2.sTypoLineGap), (900, -160, 0))
        self.assertEqual((hhea.ascent, hhea.descent, hhea.lineGap), (900, -160, 0))

        # Empty font dict without OS/2 or hhea does not crash
        bcf._normalize_cjk_vertical_metrics({})  # type: ignore[arg-type]


if __name__ == "__main__":
    unittest.main()
