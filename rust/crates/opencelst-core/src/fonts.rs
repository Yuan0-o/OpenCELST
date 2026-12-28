use std::collections::{BTreeMap, HashSet};
use std::fs;
use std::path::{Path, PathBuf};

use rayon::prelude::*;
use ttf_parser::{Face, PlatformId};
use walkdir::WalkDir;

const CHECK_DIRS: &[&str] = &["lib", "assets/papers", "papers"];
const CHECK_EXTS: &[&str] = &["dart", "json", "txt", "srt", "md"];

pub type BmpBitset = [u64; 1024];

#[inline]
fn set_bmp(bits: &mut BmpBitset, cp: u32) {
    if cp <= 0xFFFF {
        bits[(cp >> 6) as usize] |= 1u64 << (cp & 63);
    }
}

#[inline]
fn has_bmp(bits: &BmpBitset, cp: u32) -> bool {
    (bits[(cp >> 6) as usize] & (1u64 << (cp & 63))) != 0
}

fn count_bmp(bits: &BmpBitset) -> usize {
    bits.iter().map(|w| w.count_ones() as usize).sum()
}

pub fn load_coverage_bitmap(path: &Path) -> Result<(BmpBitset, usize), String> {
    let data = fs::read(path).map_err(|e| format!("Missing core coverage bitmap: {}: {e}", path.display()))?;
    if data.len() != 8192 {
        return Err(format!("{} must be 8192 bytes (got {})", path.display(), data.len()));
    }
    let mut bits = [0u64; 1024];
    for (i, chunk) in data.chunks_exact(8).enumerate() {
        bits[i] = u64::from_le_bytes(chunk.try_into().unwrap());
    }
    let total = count_bmp(&bits);
    Ok((bits, total))
}

/// Match `fontTools.ttLib.TTFont.getBestCmap()` priority order.
fn best_cmap_priority(platform_id: PlatformId, encoding_id: u16) -> Option<u8> {
    match (platform_id, encoding_id) {
        (PlatformId::Windows, 10) => Some(0),
        (PlatformId::Unicode, 4) => Some(1),
        (PlatformId::Windows, 1) => Some(2),
        (PlatformId::Unicode, 3) => Some(3),
        (PlatformId::Unicode, 6) => Some(4),
        (PlatformId::Unicode, 0) => Some(5),
        (PlatformId::Unicode, 1) => Some(6),
        (PlatformId::Unicode, 2) => Some(7),
        _ => None,
    }
}

fn collect_font_cmap(path: &Path, bmp: &mut BmpBitset, astral: &mut HashSet<u32>) -> Result<(), String> {
    let data = fs::read(path).map_err(|e| format!("Missing required Core font: {}: {e}", path.display()))?;
    let face = Face::parse(&data, 0).map_err(|e| format!("Invalid font {}: {e}", path.display()))?;
    let cmap = face
        .tables()
        .cmap
        .ok_or_else(|| format!("Font {} has no cmap table", path.display()))?;

    let mut chosen = None;
    let mut chosen_prio = u8::MAX;
    for sub in cmap.subtables {
        if let Some(p) = best_cmap_priority(sub.platform_id, sub.encoding_id) {
            if p < chosen_prio {
                chosen_prio = p;
                chosen = Some(sub);
            }
        }
    }

    let subtable = chosen.ok_or_else(|| format!("Font {} has no Unicode cmap subtable", path.display()))?;
    subtable.codepoints(|cp| {
        if cp <= 0xFFFF {
            set_bmp(bmp, cp);
        } else {
            astral.insert(cp);
        }
    });
    Ok(())
}

pub fn load_font_cmaps(root: &Path) -> Result<(BmpBitset, HashSet<u32>, usize), String> {
    let fonts_dir = root.join("assets").join("fonts");
    let core_reg = fonts_dir.join("NotoSansSC-Core-Regular.otf");
    let core_bold = fonts_dir.join("NotoSansSC-Core-Bold.otf");
    let symbols = fonts_dir.join("NotoSansSymbols-Core.ttf");
    for p in [&core_reg, &core_bold, &symbols] {
        if !p.is_file() {
            return Err(format!("Missing required Core font: {}", p.display()));
        }
    }
    let mut bmp = [0u64; 1024];
    let mut astral = HashSet::new();
    collect_font_cmap(&core_reg, &mut bmp, &mut astral)?;
    collect_font_cmap(&symbols, &mut bmp, &mut astral)?;
    let total = count_bmp(&bmp) + astral.len();
    Ok((bmp, astral, total))
}

fn diff_bmp(font_bmp: &BmpBitset, file_bmp: &BmpBitset) -> (usize, usize) {
    let mut only_font = 0usize;
    let mut only_bitmap = 0usize;
    for i in 0..1024 {
        let a = font_bmp[i];
        let b = file_bmp[i];
        only_font += (a & !b).count_ones() as usize;
        only_bitmap += (b & !a).count_ones() as usize;
    }
    (only_font, only_bitmap)
}

/// Exact 1:1 parallel Rust port of `tools/check_font_coverage.py::verify_font_coverage`.
pub fn verify_font_coverage(root: &Path) -> Result<(usize, usize), String> {
    let fonts_dir = root.join("assets").join("fonts");
    let bitmap_path = fonts_dir.join("core_coverage.bin");
    if !bitmap_path.is_file() {
        return Err(format!("Missing core coverage bitmap: {}", bitmap_path.display()));
    }
    for req in [
        "NotoSansSC-Core-Regular.otf",
        "NotoSansSC-Core-Bold.otf",
        "NotoSansSymbols-Core.ttf",
        "NotoSansSC-Ext-Regular.otf",
    ] {
        let p = fonts_dir.join(req);
        let meta = fs::metadata(&p).map_err(|_| format!("Missing or empty font asset: {}", p.display()))?;
        if !meta.is_file() || meta.len() == 0 {
            return Err(format!("Missing or empty font asset: {}", p.display()));
        }
    }

    let (bitmap_bmp, bitmap_count) = load_coverage_bitmap(&bitmap_path)?;
    let (font_bmp, font_astral, total_count) = load_font_cmaps(root)?;

    if font_bmp != bitmap_bmp {
        let (only_in_fonts, only_in_bitmap) = diff_bmp(&font_bmp, &bitmap_bmp);
        return Err(format!(
            "core_coverage.bin out of sync with Core fonts (only_in_fonts={only_in_fonts}, only_in_bitmap={only_in_bitmap}). Re-run: python3 tools/build_cjk_fonts.py"
        ));
    }

    // Collect candidate files in sorted deterministic order.
    let mut files: Vec<PathBuf> = Vec::new();
    for rel in CHECK_DIRS {
        let base = root.join(rel);
        if !base.exists() {
            continue;
        }
        let mut dir_files: Vec<PathBuf> = WalkDir::new(&base)
            .into_iter()
            .filter_map(|e| e.ok())
            .filter(|e| e.file_type().is_file())
            .filter(|e| {
                e.path()
                    .extension()
                    .and_then(|s| s.to_str())
                    .map_or(false, |ext| {
                        let lower = ext.to_ascii_lowercase();
                        CHECK_EXTS.iter().any(|&ok| ok == lower)
                    })
            })
            .map(|e| e.into_path())
            .collect();
        dir_files.sort();
        files.extend(dir_files);
    }

    // Parallel scan with L1-cached 8KB BMP bitset.
    let per_file_missing: Vec<(String, Vec<u32>)> = files
        .par_iter()
        .filter_map(|path| {
            let bytes = fs::read(path).ok()?;
            let text = std::str::from_utf8(&bytes).ok()?;
            let mut bad: Vec<u32> = Vec::new();
            for ch in text.chars() {
                let cp = ch as u32;
                if cp < 0x20 || cp == 0xFEFF {
                    continue;
                }
                let covered = if cp <= 0xFFFF {
                    has_bmp(&font_bmp, cp)
                } else {
                    font_astral.contains(&cp)
                };
                if !covered && !bad.contains(&cp) {
                    bad.push(cp);
                }
            }
            if bad.is_empty() {
                None
            } else {
                let rel = path
                    .strip_prefix(root)
                    .unwrap_or(path)
                    .to_string_lossy()
                    .into_owned();
                Some((rel, bad))
            }
        })
        .collect();

    if !per_file_missing.is_empty() {
        let mut missing: BTreeMap<u32, Vec<String>> = BTreeMap::new();
        for (rel, cps) in per_file_missing {
            for cp in cps {
                let locs = missing.entry(cp).or_default();
                if locs.len() < 5 && !locs.contains(&rel) {
                    locs.push(rel.clone());
                }
            }
        }
        let mut lines = vec![format!(
            "ERROR: {} character(s) in repo are NOT covered by Core fonts:",
            missing.len()
        )];
        for (cp, locs) in missing {
            let ch = char::from_u32(cp).unwrap_or('?');
            lines.push(format!("  U+{cp:04X} ('{ch}') in: {}", locs.join(", ")));
        }
        lines.push("Re-run `python3 tools/build_cjk_fonts.py` to rebuild Core fonts.".to_string());
        return Err(lines.join("\n"));
    }

    Ok((total_count, bitmap_count))
}
