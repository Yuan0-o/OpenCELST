#!/usr/bin/env python3
"""CI gate: verify every visible character in lib/, assets/papers/, and papers/ is covered by Core fonts.

Also verifies assets/fonts/core_coverage.bin matches the union of Core font cmaps (or verifies against
core_coverage.bin alone when fontTools is unavailable).
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))
try:
    from server import rust_accel as _rust_accel
except Exception:
    _rust_accel = None  # type: ignore

CHECK_DIRS = ("lib", "assets/papers", "papers")
CHECK_EXTS = {".dart", ".json", ".txt", ".srt", ".md"}


def load_coverage_bitmap(bitmap_path: Path) -> set[int]:
    data = bitmap_path.read_bytes()
    if len(data) != 8192:
        raise ValueError(f"{bitmap_path} must be 8192 bytes (got {len(data)})")
    cps: set[int] = set()
    for byte_idx, byte_val in enumerate(data):
        if not byte_val:
            continue
        base = byte_idx << 3
        for bit in range(8):
            if byte_val & (1 << bit):
                cps.add(base + bit)
    return cps


def load_font_cmaps(root: Path) -> set[int] | None:
    try:
        from fontTools.ttLib import TTFont
    except ImportError:
        return None

    fonts_dir = root / "assets" / "fonts"
    core_reg = fonts_dir / "NotoSansSC-Core-Regular.otf"
    core_bold = fonts_dir / "NotoSansSC-Core-Bold.otf"
    symbols = fonts_dir / "NotoSansSymbols-Core.ttf"
    for p in (core_reg, core_bold, symbols):
        if not p.is_file():
            raise FileNotFoundError(f"Missing required Core font: {p}")

    cps: set[int] = set()
    for p in (core_reg, symbols):
        font = TTFont(str(p))
        cps.update(font.getBestCmap().keys())
        font.close()
    return cps


def scan_missing_characters(root: Path, covered: set[int]) -> dict[int, list[str]]:
    missing: dict[int, list[str]] = {}
    for rel in CHECK_DIRS:
        base = root / rel
        if not base.exists():
            continue
        for path in sorted(base.rglob("*")):
            if not path.is_file() or path.suffix.lower() not in CHECK_EXTS:
                continue
            try:
                text = path.read_text(encoding="utf-8")
            except UnicodeDecodeError:
                continue
            for ch in text:
                cp = ord(ch)
                if cp < 0x20 or cp == 0xFEFF:
                    continue
                if cp not in covered:
                    rel_path = str(path.relative_to(root))
                    locs = missing.setdefault(cp, [])
                    if rel_path not in locs and len(locs) < 5:
                        locs.append(rel_path)
    return missing


def verify_font_coverage(root: Path) -> tuple[int, int]:
    if _rust_accel is not None and getattr(_rust_accel, "HAS_RUST_NATIVE", False):
        total, bmp = _rust_accel.RUST.verify_font_coverage(str(root))
        return int(total), int(bmp)
    fonts_dir = root / "assets" / "fonts"
    bitmap_path = fonts_dir / "core_coverage.bin"
    if not bitmap_path.is_file():
        raise FileNotFoundError(f"Missing core coverage bitmap: {bitmap_path}")
    for req in (
        "NotoSansSC-Core-Regular.otf",
        "NotoSansSC-Core-Bold.otf",
        "NotoSansSymbols-Core.ttf",
        "NotoSansSC-Ext-Regular.otf",
    ):
        p = fonts_dir / req
        if not p.is_file() or p.stat().st_size == 0:
            raise FileNotFoundError(f"Missing or empty font asset: {p}")

    bitmap_cps = load_coverage_bitmap(bitmap_path)
    font_cps = load_font_cmaps(root)
    if font_cps is not None:
        bmp_from_fonts = {cp for cp in font_cps if cp <= 0xFFFF}
        if bmp_from_fonts != bitmap_cps:
            only_font = len(bmp_from_fonts - bitmap_cps)
            only_bitmap = len(bitmap_cps - bmp_from_fonts)
            raise ValueError(
                f"core_coverage.bin out of sync with Core fonts "
                f"(only_in_fonts={only_font}, only_in_bitmap={only_bitmap}). "
                "Re-run: python3 tools/build_cjk_fonts.py"
            )
        covered = font_cps
    else:
        covered = bitmap_cps

    missing = scan_missing_characters(root, covered)
    if missing:
        lines = [
            f"ERROR: {len(missing)} character(s) in repo are NOT covered by Core fonts:"
        ]
        for cp in sorted(missing):
            ch = chr(cp)
            locs = ", ".join(missing[cp])
            lines.append(f"  U+{cp:04X} ({ch!r}) in: {locs}")
        lines.append("Re-run `python3 tools/build_cjk_fonts.py` to rebuild Core fonts.")
        raise ValueError("\n".join(lines))

    return len(covered), len(bitmap_cps)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Verify Core font coverage against repo text")
    ap.add_argument("--root", type=Path, default=ROOT_DIR)
    args = ap.parse_args(argv)
    try:
        total, bmp = verify_font_coverage(args.root)
    except Exception as exc:
        print(str(exc), file=sys.stderr)
        return 1
    print(f"[font coverage OK] Core covers {total} codepoints ({bmp} BMP), 0 missing characters in repo")
    return 0


if __name__ == "__main__":
    sys.exit(main())
