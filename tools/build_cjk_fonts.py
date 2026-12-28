#!/usr/bin/env python3
"""Build Core (Regular 400 + Bold 700 + Symbols/IPA) and Ext CJK fonts + coverage bitmap.

Produces:
  - assets/fonts/NotoSansSC-Core-Regular.otf  (FontManifest weight 400)
  - assets/fonts/NotoSansSC-Core-Bold.otf     (FontManifest weight 700)
  - assets/fonts/NotoSansSymbols-Core.ttf     (FontManifest IPA + Dingbats + Symbols)
  - assets/fonts/NotoSansSC-Ext-Regular.otf   (Lazy asset loaded on demand by GlyphGuard)
  - assets/fonts/core_coverage.bin            (8 KiB BMP codepoint bitmap for GlyphGuard)

All source fonts are OFL-licensed Google Noto fonts.
"""
from __future__ import annotations

import argparse
import os
import sys
import tempfile
from pathlib import Path
from typing import Iterable

from fontTools.merge import Merger
from fontTools.subset import Options, Subsetter
from fontTools.ttLib import TTCollection, TTFont

ROOT_DIR = Path(__file__).resolve().parent.parent

DEFAULT_CJK_REGULAR = Path("/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc")
DEFAULT_CJK_BOLD = Path("/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc")
DEFAULT_NOTO_SANS_REGULAR = Path("/usr/share/fonts/truetype/noto/NotoSans-Regular.ttf")
DEFAULT_NOTO_SYMBOLS = Path("/usr/share/fonts/truetype/noto/NotoSansSymbols-Regular.ttf")
DEFAULT_NOTO_SYMBOLS2 = Path("/usr/share/fonts/truetype/noto/NotoSansSymbols2-Regular.ttf")

# Scan targets for repository text coverage
SCAN_DIRS = ("lib", "assets/papers", "papers", "landing")
SCAN_EXTS = {".dart", ".json", ".txt", ".srt", ".md"}

# Frequently used modern Simplified Chinese characters outside GB2312 (from 通用规范汉字表)
EXTRA_MODERN_HANZI = (
    "〇啰嗯哒喔呗呃喵嗨哇呀啦哦嘛呢吧吗喆镕淼垚鑫焱犇骉羴麤饕餮囧撸怼飒炫酷赞萌宅"
    "咔嘀嘟哼咦哟嗯呗咧嘟哝嘀咕咔嚓啪嗒嘭咚锵哐铛叮咚叽喳呱嘎喵汪哞咩嘶嗷吼呜咽"
    "囧尬懵懂愣怔惚恍惚惬意慵懒倦怠惬愕诧愕讶嗔怒愠恼恨怼呛哄骗唬吓唬忽悠"
    "炫耀酷炫飙车飙升跻身媲美荟萃璀璨熠熠炜烨煜煊焕炜晔熇熹昊旻昱昶晟晖"
    "晗晞晟晏晁晋昼曦曜朦胧昳昀昕昉昊昌明昕昉昀昂昆昊昌明昏易昔昕昙"
    "祺祥祯禧禄福寿禧禧祐祾祺祯禔禧禅"
    "妍妤妩妗姁姱姝姣娅娆娇娈娉娌娑娓娜娟娣娥娴婉婕婧婵婷媚媛嫣嫦嫩嬉嬗"
    "瑾瑜璇玑璟璐璨琳琅琪瑛琦琬琰琮琛琢琥珀璀璨璃璎珞"
    "茗茶荌荩荪荫茹茗茜茈茨茫茭茯茱兹茴茵茶茸茹荀荛茺荃荟荠荡荣荤荥荦荧荨"
    "莓莺萚萝萤营萦萧萨萱落葆叶葎著葛葜葡董葩葫葬葭葵蒂蒋蒌蒎蒐蒙蒜蒡蒲蒸"
    "蒹蒺蒻苍蒿蓁蓄蓉蓊蓍蓐蓑蓓蓖蓝蓟蓠蔂蓬莲蓰蓼蓿蔑蔓蔗蔚蔟蔡蔫蔬蔷蔼蔽"
    "蕃蕉蕊蕖蕙蕞蕨荡芜萧蕾薄薇薏薛薪薮薯薰薹济濡藏藐藕藜艺藤药藩藻藿芦苏蕴"
    "蘋蘑蘖蘧兰蘸"
    "榕楠榆槐榉槠樟模横樱樵朴树桦樽橘橙橡檐檩檀檄檎檐"
    "汐汕汗汛汜汝江池污汤汨汪汰汲汴汶汹汽汾沁沂沃沈沉沐沙沛沟没沥沦沧沪沫"
    "沫沭沮沱河沸油治沼沽沾沿泄泉泊泌泓法泗泛泞泠泡波泣泥注泪泰泳泵泷泸泺"
    "泻泼泽泾洁洋洒洗洛洞津洪洮洱洲洳洵活洼洽派流浅浆浇浊测浍济浏浑浒浓浔"
    "浙浚浜浞浣浦浩浪浮浴海浸涂涅消涉涌涎涕涛涝涞涟涠涡涣涤润涧涨涩涪涮涯"
    "液涵涸涿淀淄淅淆淇淋淌淑淖淘淙淝淞淡淤淦净凌沦淫淬淮深淳混淹添清渊渍"
    "渎渐渑渔渗渚渝渠渡渣渤渥温测港渲渴游渺湃湄湍湎湖湘湛湜湟湫湮汤湲湾湿"
    "溃溅溉溏源溜溟溢溥溪溯溶溺溽滁滂滇滋滑滓滔滕满滤滥滦滨滩滴漂漆漏漓演"
    "漕漠汉涟漩漪漫漱涨漳漶漾潘潜潞潢潭潮浔溃潴潸潺潼澄澈浇澎澜澡泽澧澳瀚"
    "瀛瀑"
)


def enumerate_gb2312_codepoints() -> set[int]:
    """Return every Unicode codepoint representable in GB2312 (6,763 Hanzi + symbols)."""
    cps: set[int] = set()
    for lead in range(0xA1, 0xF8):
        for trail in range(0xA1, 0xFF):
            try:
                ch = bytes([lead, trail]).decode("gb2312")
            except UnicodeDecodeError:
                continue
            if len(ch) == 1:
                cps.add(ord(ch))
    return cps


def scan_repo_codepoints(root: Path, dirs: Iterable[str] = SCAN_DIRS) -> set[int]:
    """Scan repository source & paper files for all visible Unicode codepoints."""
    cps: set[int] = set()
    for rel in dirs:
        base = root / rel
        if not base.exists():
            continue
        for path in base.rglob("*"):
            if not path.is_file() or path.suffix.lower() not in SCAN_EXTS:
                continue
            try:
                text = path.read_text(encoding="utf-8")
            except UnicodeDecodeError:
                continue
            for ch in text:
                cp = ord(ch)
                if cp >= 0x20 and cp != 0xFEFF:
                    cps.add(cp)
    return cps


def build_core_codepoint_set(root: Path) -> set[int]:
    """Build the comprehensive Core codepoint set per UI-FIX-PLAN.md §4.2 F1."""
    cps: set[int] = set()
    # Standard Latin, IPA, Punctuation, Arrows, Enclosed, Dingbats, CJK Punct, Fullwidth
    ranges = [
        (0x0020, 0x007E),  # Basic Latin
        (0x00A0, 0x00FF),  # Latin-1 Supplement (includes §)
        (0x0100, 0x024F),  # Latin Extended-A & B (includes ŋ)
        (0x0250, 0x02AF),  # IPA Extensions (ɒ ɔ ə ɜ ɪ ʃ ʊ ʌ ʒ ...)
        (0x02B0, 0x02FF),  # Spacing Modifier Letters (ː ...)
        (0x2000, 0x206F),  # General Punctuation (— … • ‘ ’ “ ”)
        (0x20A0, 0x20CF),  # Currency Symbols
        (0x2190, 0x21FF),  # Arrows
        (0x2460, 0x24FF),  # Enclosed Alphanumerics (①–⑳)
        (0x2700, 0x27BF),  # Dingbats (✓ ✔ ✗ ✘ ...)
        (0x3000, 0x303F),  # CJK Symbols and Punctuation
        (0xFF00, 0xFFEF),  # Halfwidth and Fullwidth Forms
    ]
    for lo, hi in ranges:
        cps.update(range(lo, hi + 1))

    # GB2312 (6,763 Hanzi + punctuation/symbols)
    cps.update(enumerate_gb2312_codepoints())
    # Extra modern Simplified Chinese characters
    cps.update(ord(c) for c in EXTRA_MODERN_HANZI)
    # Everything present anywhere in the repository
    cps.update(scan_repo_codepoints(root))
    return cps


def _load_cjk_sc_font(ttc_path: Path) -> TTFont:
    ttc = TTCollection(str(ttc_path))
    for font in ttc.fonts:
        name = font["name"].getDebugName(4) or font["name"].getDebugName(1) or ""
        if "CJK SC" in name and "Mono" not in name:
            return font
    raise RuntimeError(f"Could not locate Noto Sans CJK SC inside {ttc_path}")


def _normalize_cjk_vertical_metrics(font: TTFont) -> None:
    """Center Latin capitals and CJK glyphs symmetrically inside the line box.

    Noto Sans CJK ships with hhea ascent/descent = 1160/-288 (mid +436) and
    USE_TYPO_METRICS unset, pushing single-line text ~6-7% em downward across
    Flutter widgets (avatar initials, chips, badges, buttons).
    Keep usWinAscent/usWinDescent untouched so Windows GDI never clips tall glyphs.
    """
    if "OS/2" in font:
        os2 = font["OS/2"]
        if os2.version < 4:
            os2.version = 4
        os2.fsSelection |= 0x0080  # USE_TYPO_METRICS
        os2.sTypoAscender = 900
        os2.sTypoDescender = -160
        os2.sTypoLineGap = 0
    if "hhea" in font:
        hhea = font["hhea"]
        hhea.ascent = 900
        hhea.descent = -160
        hhea.lineGap = 0


def _subset_font(font: TTFont, unicodes: set[int], out_path: Path) -> set[int]:
    opts = Options()
    opts.layout_features = ["*"]
    opts.hinting = False
    opts.desubroutinize = True
    opts.notdef_outline = True
    opts.recommended_glyphs = True
    subsetter = Subsetter(options=opts)
    subsetter.populate(unicodes=sorted(unicodes))
    subsetter.subset(font)
    _normalize_cjk_vertical_metrics(font)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    font.save(str(out_path))
    return set(font.getBestCmap().keys())


def _build_symbols_ttf(
    missing_from_sc: set[int],
    noto_sans_path: Path,
    symbols1_path: Path,
    symbols2_path: Path,
    out_path: Path,
) -> set[int]:
    """Create a tiny TTF containing IPA + Dingbats + Symbols not present in Noto Sans CJK SC."""
    sources = [noto_sans_path, symbols1_path, symbols2_path]
    remaining = set(missing_from_sc)
    part_paths: list[Path] = []
    covered: set[int] = set()

    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        for idx, src in enumerate(sources):
            if not src.is_file() or not remaining:
                continue
            font = TTFont(str(src))
            cmap = set(font.getBestCmap().keys())
            take = remaining & cmap
            if not take:
                font.close()
                continue
            # Ensure space (U+0020) is present for clean font metrics/merging
            take_with_space = take | ({0x0020} & cmap)
            part_file = tmp / f"part_{idx}.ttf"
            opts = Options()
            opts.layout_features = ["*"]
            opts.hinting = False
            opts.notdef_outline = True
            subsetter = Subsetter(options=opts)
            subsetter.populate(unicodes=sorted(take_with_space))
            subsetter.subset(font)
            font.save(str(part_file))
            font.close()
            part_paths.append(part_file)
            covered.update(take)
            remaining -= take

        if not part_paths:
            raise RuntimeError("No symbol/IPA glyphs could be extracted from source TTFs")

        if len(part_paths) == 1:
            merged = TTFont(str(part_paths[0]))
        else:
            merger = Merger()
            merged = merger.merge([str(p) for p in part_paths])

        # Rename family cleanly to NotoSansSymbols
        name_tbl = merged["name"]
        for rec in list(name_tbl.names):
            if rec.nameID in (1, 16):
                name_tbl.setName("NotoSansSymbols", rec.nameID, rec.platformID, rec.platEncID, rec.langID)
            elif rec.nameID == 4:
                name_tbl.setName("NotoSansSymbols Regular", rec.nameID, rec.platformID, rec.platEncID, rec.langID)
            elif rec.nameID == 6:
                name_tbl.setName("NotoSansSymbols-Regular", rec.nameID, rec.platformID, rec.platEncID, rec.langID)

        out_path.parent.mkdir(parents=True, exist_ok=True)
        merged.save(str(out_path))
        final_cmap = set(merged.getBestCmap().keys())
        merged.close()
        return final_cmap


def write_coverage_bitmap(codepoints: set[int], out_path: Path) -> bytes:
    """Write an 8 KiB BMP bitmap (bit i == 1 iff U+i is covered by Core fonts)."""
    buf = bytearray(8192)
    for cp in codepoints:
        if 0 <= cp <= 0xFFFF:
            buf[cp >> 3] |= 1 << (cp & 7)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_bytes(bytes(buf))
    return bytes(buf)


def build_fonts(
    root: Path,
    cjk_regular: Path = DEFAULT_CJK_REGULAR,
    cjk_bold: Path = DEFAULT_CJK_BOLD,
    noto_sans_regular: Path = DEFAULT_NOTO_SANS_REGULAR,
    noto_symbols: Path = DEFAULT_NOTO_SYMBOLS,
    noto_symbols2: Path = DEFAULT_NOTO_SYMBOLS2,
) -> dict[str, int]:
    out_dir = root / "assets" / "fonts"
    core_wanted = build_core_codepoint_set(root)

    # 1. Core Regular (weight 400)
    sc_reg = _load_cjk_sc_font(cjk_regular)
    sc_full_cmap = set(sc_reg.getBestCmap().keys())
    core_reg_path = out_dir / "NotoSansSC-Core-Regular.otf"
    core_reg_cov = _subset_font(sc_reg, core_wanted & sc_full_cmap, core_reg_path)
    sc_reg.close()

    # 2. Core Bold (weight 700)
    sc_bold = _load_cjk_sc_font(cjk_bold)
    sc_bold_cmap = set(sc_bold.getBestCmap().keys())
    core_bold_path = out_dir / "NotoSansSC-Core-Bold.otf"
    core_bold_cov = _subset_font(sc_bold, core_wanted & sc_bold_cmap, core_bold_path)
    sc_bold.close()

    # 3. Symbols + IPA TTF (covers IPA U+0250-02FF, Latin Ext, Dingbats ✔✗, etc. missing from CJK SC)
    missing_for_symbols = core_wanted - core_reg_cov
    symbols_path = out_dir / "NotoSansSymbols-Core.ttf"
    symbols_cov = _build_symbols_ttf(
        missing_for_symbols,
        noto_sans_regular,
        noto_symbols,
        noto_symbols2,
        symbols_path,
    )

    # 4. Ext Regular (lazy-loaded on demand by GlyphGuard): remaining CJK ideographs in Noto Sans CJK SC
    cjk_ext_pool = (
        set(range(0x3400, 0x4DC0))  # CJK Extension A
        | set(range(0x4E00, 0xA000))  # CJK Unified Ideographs
        | set(range(0xF900, 0xFB00))  # CJK Compatibility Ideographs
    )
    ext_wanted = (sc_full_cmap & cjk_ext_pool) - core_reg_cov
    sc_ext = _load_cjk_sc_font(cjk_regular)
    ext_path = out_dir / "NotoSansSC-Ext-Regular.otf"
    ext_cov = _subset_font(sc_ext, ext_wanted, ext_path)
    sc_ext.close()

    # 5. Core coverage bitmap (BMP 65536 bits = 8192 bytes)
    total_core_cov = core_reg_cov | symbols_cov
    bitmap_path = out_dir / "core_coverage.bin"
    write_coverage_bitmap(total_core_cov, bitmap_path)

    stats = {
        "core_regular_glyphs": len(core_reg_cov),
        "core_regular_bytes": core_reg_path.stat().st_size,
        "core_bold_glyphs": len(core_bold_cov),
        "core_bold_bytes": core_bold_path.stat().st_size,
        "symbols_glyphs": len(symbols_cov),
        "symbols_bytes": symbols_path.stat().st_size,
        "ext_glyphs": len(ext_cov),
        "ext_bytes": ext_path.stat().st_size,
        "total_core_bmp": sum(1 for cp in total_core_cov if cp <= 0xFFFF),
    }
    for k, v in stats.items():
        print(f"[build_cjk_fonts] {k}: {v}")
    return stats


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Build OpenCELST Core/Ext CJK fonts and coverage bitmap")
    ap.add_argument("--root", type=Path, default=ROOT_DIR, help="Repository root directory")
    ap.add_argument("--cjk-regular", type=Path, default=DEFAULT_CJK_REGULAR)
    ap.add_argument("--cjk-bold", type=Path, default=DEFAULT_CJK_BOLD)
    ap.add_argument("--noto-sans-regular", type=Path, default=DEFAULT_NOTO_SANS_REGULAR)
    ap.add_argument("--noto-symbols", type=Path, default=DEFAULT_NOTO_SYMBOLS)
    ap.add_argument("--noto-symbols2", type=Path, default=DEFAULT_NOTO_SYMBOLS2)
    args = ap.parse_args(argv)
    build_fonts(
        root=args.root,
        cjk_regular=args.cjk_regular,
        cjk_bold=args.cjk_bold,
        noto_sans_regular=args.noto_sans_regular,
        noto_symbols=args.noto_symbols,
        noto_symbols2=args.noto_symbols2,
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
