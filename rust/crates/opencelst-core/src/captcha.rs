use base64::engine::general_purpose::STANDARD as B64_STANDARD;
use base64::Engine;
use hmac::{Hmac, Mac};
use image::codecs::png::{CompressionType, FilterType as PngFilterType, PngEncoder};
use image::{ColorType, ImageEncoder};
use rand_core::{OsRng, RngCore};
use sha2::Sha256;

use crate::rate_limit::ChallengeReplayGuard;

type HmacSha256 = Hmac<Sha256>;

pub const GRAPHIC_CAPTCHA_ALPHABET: &[u8] = b"ABCDEFGHJKLMNPQRSTUVWXYZ23456789";
const CAPTCHA_LETTERS: &[u8] = b"ABCDEFGHJKLMNPQRSTUVWXYZ";
const CAPTCHA_DIGITS: &[u8] = b"23456789";
pub const GRAPHIC_CAPTCHA_LENGTH: usize = 4;
pub const GRAPHIC_CAPTCHA_TTL_SEC: i64 = 300;

pub const HUMAN_CHALLENGE_TTL_SEC: i64 = 300;
pub const HUMAN_TOKEN_TTL_SEC: i64 = 300;
pub const HUMAN_SLIDER_TOLERANCE: f64 = 0.065;
pub const HUMAN_SLIDER_MIN_MS: i64 = 180;
pub const HUMAN_SLIDER_MAX_MS: i64 = 120_000;

fn rng_usize(bound: usize) -> usize {
    if bound <= 1 {
        return 0;
    }
    (OsRng.next_u64() as usize) % bound
}

fn rng_f64(lo: f64, hi: f64) -> f64 {
    let unit = (OsRng.next_u64() >> 11) as f64 / ((1u64 << 53) as f64);
    lo + (hi - lo) * unit
}

#[inline]
fn ct_eq(a: &[u8], b: &[u8]) -> bool {
    if a.len() != b.len() {
        return false;
    }
    let mut diff = 0u8;
    for (&x, &y) in a.iter().zip(b.iter()) {
        diff |= x ^ y;
    }
    diff == 0
}

pub fn hmac_hex(secret: &str, message: &str, len: usize) -> String {
    let key = if secret.is_empty() {
        "oc-auth-sec"
    } else {
        secret
    };
    let mut mac = HmacSha256::new_from_slice(key.as_bytes()).expect("HMAC accepts any key size");
    mac.update(message.as_bytes());
    let full = hex::encode(mac.finalize().into_bytes());
    full[..len.min(full.len())].to_string()
}

pub fn normalize_purpose(purpose: &str) -> &'static str {
    match purpose.trim().to_ascii_lowercase().as_str() {
        "register" => "register",
        "login" => "login",
        "send_code" => "send_code",
        "reset_password" => "reset_password",
        "change_password" => "change_password",
        _ => "login",
    }
}

fn is_valid_purpose(purpose: &str) -> bool {
    matches!(
        purpose,
        "register" | "login" | "send_code" | "reset_password" | "change_password"
    )
}

/// Exact vector stroke glyph table matching `server/auth_security.py::_STROKE_GLYPHS`.
fn stroke_glyph(ch: char) -> Option<&'static [&'static [(f64, f64)]]> {
    let g: &'static [&'static [(f64, f64)]] = match ch {
        'A' => &[
            &[(0.08, 0.96), (0.50, 0.04), (0.92, 0.96)],
            &[(0.24, 0.64), (0.76, 0.64)],
        ],
        'B' => &[
            &[
                (0.14, 0.96),
                (0.14, 0.04),
                (0.68, 0.04),
                (0.86, 0.16),
                (0.86, 0.34),
                (0.68, 0.48),
                (0.14, 0.48),
            ],
            &[
                (0.68, 0.48),
                (0.90, 0.60),
                (0.90, 0.82),
                (0.70, 0.96),
                (0.14, 0.96),
            ],
        ],
        'C' => &[&[
            (0.90, 0.22),
            (0.72, 0.06),
            (0.34, 0.06),
            (0.12, 0.28),
            (0.12, 0.72),
            (0.34, 0.94),
            (0.72, 0.94),
            (0.90, 0.78),
        ]],
        'D' => &[&[
            (0.14, 0.96),
            (0.14, 0.04),
            (0.58, 0.04),
            (0.86, 0.26),
            (0.86, 0.74),
            (0.58, 0.96),
            (0.14, 0.96),
        ]],
        'E' => &[
            &[(0.86, 0.06), (0.16, 0.06), (0.16, 0.94), (0.86, 0.94)],
            &[(0.16, 0.50), (0.74, 0.50)],
        ],
        'F' => &[
            &[(0.86, 0.06), (0.16, 0.06), (0.16, 0.96)],
            &[(0.16, 0.50), (0.74, 0.50)],
        ],
        'G' => &[&[
            (0.90, 0.22),
            (0.72, 0.06),
            (0.32, 0.06),
            (0.12, 0.28),
            (0.12, 0.72),
            (0.32, 0.94),
            (0.74, 0.94),
            (0.90, 0.74),
            (0.90, 0.52),
            (0.54, 0.52),
        ]],
        'H' => &[
            &[(0.14, 0.04), (0.14, 0.96)],
            &[(0.86, 0.04), (0.86, 0.96)],
            &[(0.14, 0.50), (0.86, 0.50)],
        ],
        'J' => &[
            &[(0.26, 0.06), (0.82, 0.06)],
            &[
                (0.64, 0.06),
                (0.64, 0.76),
                (0.48, 0.94),
                (0.24, 0.94),
                (0.12, 0.78),
            ],
        ],
        'K' => &[
            &[(0.14, 0.04), (0.14, 0.96)],
            &[(0.86, 0.06), (0.18, 0.54), (0.88, 0.96)],
        ],
        'L' => &[&[(0.18, 0.04), (0.18, 0.94), (0.86, 0.94)]],
        'M' => &[&[
            (0.08, 0.96),
            (0.08, 0.04),
            (0.50, 0.62),
            (0.92, 0.04),
            (0.92, 0.96),
        ]],
        'N' => &[&[(0.14, 0.96), (0.14, 0.04), (0.86, 0.96), (0.86, 0.04)]],
        'P' => &[&[
            (0.14, 0.96),
            (0.14, 0.04),
            (0.68, 0.04),
            (0.88, 0.18),
            (0.88, 0.38),
            (0.68, 0.54),
            (0.14, 0.54),
        ]],
        'Q' => &[
            &[
                (0.32, 0.06),
                (0.68, 0.06),
                (0.90, 0.28),
                (0.90, 0.68),
                (0.68, 0.90),
                (0.32, 0.90),
                (0.10, 0.68),
                (0.10, 0.28),
                (0.32, 0.06),
            ],
            &[(0.56, 0.66), (0.92, 0.98)],
        ],
        'R' => &[
            &[
                (0.14, 0.96),
                (0.14, 0.04),
                (0.68, 0.04),
                (0.88, 0.18),
                (0.88, 0.36),
                (0.68, 0.52),
                (0.14, 0.52),
            ],
            &[(0.54, 0.52), (0.90, 0.96)],
        ],
        'S' => &[&[
            (0.86, 0.20),
            (0.70, 0.06),
            (0.30, 0.06),
            (0.14, 0.20),
            (0.14, 0.36),
            (0.32, 0.48),
            (0.70, 0.54),
            (0.88, 0.68),
            (0.88, 0.82),
            (0.70, 0.94),
            (0.30, 0.94),
            (0.12, 0.80),
        ]],
        'T' => &[&[(0.06, 0.06), (0.94, 0.06)], &[(0.50, 0.06), (0.50, 0.96)]],
        'U' => &[&[
            (0.14, 0.04),
            (0.14, 0.72),
            (0.32, 0.94),
            (0.68, 0.94),
            (0.86, 0.72),
            (0.86, 0.04),
        ]],
        'V' => &[&[(0.08, 0.04), (0.50, 0.96), (0.92, 0.04)]],
        'W' => &[&[
            (0.04, 0.04),
            (0.26, 0.96),
            (0.50, 0.36),
            (0.74, 0.96),
            (0.96, 0.04),
        ]],
        'X' => &[&[(0.10, 0.06), (0.90, 0.94)], &[(0.90, 0.06), (0.10, 0.94)]],
        'Y' => &[
            &[(0.10, 0.04), (0.50, 0.52), (0.90, 0.04)],
            &[(0.50, 0.52), (0.50, 0.96)],
        ],
        'Z' => &[&[(0.10, 0.06), (0.90, 0.06), (0.10, 0.94), (0.90, 0.94)]],
        '2' => &[&[
            (0.14, 0.24),
            (0.32, 0.06),
            (0.70, 0.06),
            (0.88, 0.22),
            (0.88, 0.40),
            (0.12, 0.94),
            (0.90, 0.94),
        ]],
        '3' => &[
            &[
                (0.14, 0.18),
                (0.32, 0.06),
                (0.70, 0.06),
                (0.86, 0.20),
                (0.86, 0.36),
                (0.66, 0.48),
                (0.38, 0.48),
            ],
            &[
                (0.66, 0.48),
                (0.90, 0.62),
                (0.90, 0.80),
                (0.70, 0.94),
                (0.30, 0.94),
                (0.12, 0.80),
            ],
        ],
        '4' => &[&[(0.70, 0.96), (0.70, 0.04), (0.10, 0.68), (0.92, 0.68)]],
        '5' => &[&[
            (0.84, 0.06),
            (0.20, 0.06),
            (0.16, 0.46),
            (0.66, 0.46),
            (0.88, 0.60),
            (0.88, 0.80),
            (0.68, 0.94),
            (0.30, 0.94),
            (0.12, 0.80),
        ]],
        '6' => &[&[
            (0.82, 0.14),
            (0.64, 0.06),
            (0.34, 0.06),
            (0.14, 0.30),
            (0.14, 0.76),
            (0.34, 0.94),
            (0.68, 0.94),
            (0.88, 0.76),
            (0.88, 0.58),
            (0.68, 0.46),
            (0.32, 0.46),
            (0.14, 0.58),
        ]],
        '7' => &[
            &[(0.10, 0.06), (0.90, 0.06), (0.38, 0.96)],
            &[(0.30, 0.52), (0.74, 0.52)],
        ],
        '8' => &[
            &[
                (0.32, 0.48),
                (0.16, 0.36),
                (0.16, 0.18),
                (0.34, 0.06),
                (0.66, 0.06),
                (0.84, 0.18),
                (0.84, 0.36),
                (0.68, 0.48),
                (0.32, 0.48),
            ],
            &[
                (0.32, 0.48),
                (0.12, 0.64),
                (0.12, 0.82),
                (0.32, 0.94),
                (0.68, 0.94),
                (0.88, 0.82),
                (0.88, 0.64),
                (0.68, 0.48),
            ],
        ],
        '9' => &[&[
            (0.18, 0.86),
            (0.36, 0.94),
            (0.66, 0.94),
            (0.86, 0.70),
            (0.86, 0.24),
            (0.66, 0.06),
            (0.32, 0.06),
            (0.12, 0.24),
            (0.12, 0.42),
            (0.32, 0.54),
            (0.68, 0.54),
            (0.86, 0.42),
        ]],
        _ => return None,
    };
    Some(g)
}

#[inline]
fn blend_pixel(buf: &mut [u8], width: usize, height: usize, x: i32, y: i32, color: [u8; 3], alpha: f64) {
    if x < 0 || y < 0 || x >= width as i32 || y >= height as i32 || alpha <= 0.0 {
        return;
    }
    let idx = (y as usize * width + x as usize) * 3;
    if alpha >= 1.0 {
        buf[idx] = color[0];
        buf[idx + 1] = color[1];
        buf[idx + 2] = color[2];
        return;
    }
    let inv = 1.0 - alpha;
    buf[idx] = (buf[idx] as f64 * inv + color[0] as f64 * alpha + 0.5) as u8;
    buf[idx + 1] = (buf[idx + 1] as f64 * inv + color[1] as f64 * alpha + 0.5) as u8;
    buf[idx + 2] = (buf[idx + 2] as f64 * inv + color[2] as f64 * alpha + 0.5) as u8;
}

#[inline]
fn stamp_disc(
    buf: &mut [u8],
    width: usize,
    height: usize,
    cx: f64,
    cy: f64,
    radius: f64,
    color: [u8; 3],
    opacity: f64,
) {
    let x0 = (cx - radius - 1.0).floor().max(0.0) as i32;
    let x1 = (cx + radius + 1.0).ceil().min((width - 1) as f64) as i32;
    let y0 = (cy - radius - 1.0).floor().max(0.0) as i32;
    let y1 = (cy + radius + 1.0).ceil().min((height - 1) as f64) as i32;
    for py in y0..=y1 {
        let dy = py as f64 - cy;
        for px in x0..=x1 {
            let dx = px as f64 - cx;
            let dist = dx.hypot(dy);
            let cov = (radius + 0.5 - dist).clamp(0.0, 1.0);
            if cov > 0.0 {
                blend_pixel(buf, width, height, px, py, color, cov * opacity);
            }
        }
    }
}

/// Analytical Signed-Distance-Field capsule segment rasterizer with smooth anti-aliasing.
#[inline]
fn draw_segment_sdf(
    buf: &mut [u8],
    width: usize,
    height: usize,
    x0: f64,
    y0: f64,
    x1: f64,
    y1: f64,
    radius: f64,
    color: [u8; 3],
    opacity: f64,
) {
    let bx0 = (x0.min(x1) - radius - 1.0).floor().max(0.0) as i32;
    let bx1 = (x0.max(x1) + radius + 1.0).ceil().min((width - 1) as f64) as i32;
    let by0 = (y0.min(y1) - radius - 1.0).floor().max(0.0) as i32;
    let by1 = (y0.max(y1) + radius + 1.0).ceil().min((height - 1) as f64) as i32;
    let vx = x1 - x0;
    let vy = y1 - y0;
    let v_len_sq = vx * vx + vy * vy;
    for py in by0..=by1 {
        let pf_y = py as f64;
        for px in bx0..=bx1 {
            let pf_x = px as f64;
            let dist = if v_len_sq <= 1e-12 {
                (pf_x - x0).hypot(pf_y - y0)
            } else {
                let t = (((pf_x - x0) * vx + (pf_y - y0) * vy) / v_len_sq).clamp(0.0, 1.0);
                (pf_x - (x0 + vx * t)).hypot(pf_y - (y0 + vy * t))
            };
            let cov = (radius + 0.5 - dist).clamp(0.0, 1.0);
            if cov > 0.0 {
                blend_pixel(buf, width, height, px, py, color, cov * opacity);
            }
        }
    }
}

pub fn generate_captcha_code(length: usize) -> String {
    let mut chars = Vec::with_capacity(length.max(1));
    if length < 2 {
        for _ in 0..length.max(1) {
            chars.push(GRAPHIC_CAPTCHA_ALPHABET[rng_usize(GRAPHIC_CAPTCHA_ALPHABET.len())] as char);
        }
        return chars.into_iter().collect();
    }
    chars.push(CAPTCHA_LETTERS[rng_usize(CAPTCHA_LETTERS.len())] as char);
    chars.push(CAPTCHA_DIGITS[rng_usize(CAPTCHA_DIGITS.len())] as char);
    for _ in 0..(length - 2) {
        chars.push(GRAPHIC_CAPTCHA_ALPHABET[rng_usize(GRAPHIC_CAPTCHA_ALPHABET.len())] as char);
    }
    // Fisher-Yates shuffle
    for i in (1..chars.len()).rev() {
        let j = rng_usize(i + 1);
        chars.swap(i, j);
    }
    chars.into_iter().collect()
}

pub fn render_graphic_captcha_png(
    code: &str,
    dark: bool,
    width: u32,
    height: u32,
) -> Result<Vec<u8>, String> {
    if width == 0 || height == 0 || width > 1024 || height > 512 {
        return Err("invalid captcha dimensions".to_string());
    }
    let w = width as usize;
    let h = height as usize;
    let text: Vec<char> = code.trim().to_ascii_uppercase().chars().collect();
    let mut buf = vec![0u8; w * h * 3];

    let (c0, c1, ink_palette): ([u8; 3], [u8; 3], [[u8; 3]; 6]) = if dark {
        (
            [28, 30, 36],
            [37, 42, 54],
            [
                [94, 168, 255],
                [102, 217, 152],
                [255, 184, 77],
                [168, 158, 255],
                [100, 216, 232],
                [255, 128, 156],
            ],
        )
    } else {
        (
            [242, 244, 248],
            [232, 238, 247],
            [
                [10, 74, 178],
                [16, 118, 62],
                [176, 86, 8],
                [66, 56, 168],
                [12, 112, 134],
                [174, 30, 70],
            ],
        )
    };

    let denom_x = (w.saturating_sub(1)).max(1) as f64;
    let denom_y = (h.saturating_sub(1)).max(1) as f64;
    for y in 0..h {
        let ty = y as f64 / denom_y;
        for x in 0..w {
            let t = 0.65 * (x as f64 / denom_x) + 0.35 * ty;
            let idx = (y * w + x) * 3;
            buf[idx] = (c0[0] as f64 + (c1[0] as f64 - c0[0] as f64) * t) as u8;
            buf[idx + 1] = (c0[1] as f64 + (c1[1] as f64 - c0[1] as f64) * t) as u8;
            buf[idx + 2] = (c0[2] as f64 + (c1[2] as f64 - c0[2] as f64) * t) as u8;
        }
    }

    let tau = std::f64::consts::TAU;
    // 3 soft interference curves
    for _ in 0..3 {
        let lcolor = ink_palette[rng_usize(ink_palette.len())];
        let y_base = rng_f64(h as f64 * 0.2, h as f64 * 0.8);
        let amp = rng_f64(4.0, 9.5);
        let freq = rng_f64(0.035, 0.068);
        let phase = rng_f64(0.0, tau);
        let mut prev_x = 0.0;
        let mut prev_y = y_base + phase.sin() * amp;
        let mut x = 4usize;
        while x < w {
            let nx = x as f64;
            let ny = y_base + (nx * freq + phase).sin() * amp;
            draw_segment_sdf(&mut buf, w, h, prev_x, prev_y, nx, ny, 0.9, lcolor, 0.28);
            prev_x = nx;
            prev_y = ny;
            x += 4;
        }
    }

    // Characters
    let n = text.len().max(1) as f64;
    let pad_x = 14.0;
    let slot_w = (w as f64 - pad_x * 2.0) / n;
    let glyph_h_base = h as f64 * 0.56;
    let glyph_w_base = (slot_w * 0.72).min(24.0);

    for (i, ch) in text.iter().enumerate() {
        let Some(strokes) = stroke_glyph(*ch) else {
            continue;
        };
        let color = ink_palette[rng_usize(ink_palette.len())];
        let scale = rng_f64(0.90, 1.08);
        let angle = rng_f64(-16.0, 16.0).to_radians();
        let cos_a = angle.cos();
        let sin_a = angle.sin();
        let cx = pad_x + slot_w * (i as f64 + 0.5) + rng_f64(-2.6, 2.6);
        let cy = h as f64 * 0.50 + rng_f64(-3.0, 3.0);
        let gw = glyph_w_base * scale;
        let gh = glyph_h_base * scale;
        let brush = rng_f64(1.95, 2.35);

        for poly in strokes {
            let mut prev: Option<(f64, f64)> = None;
            for &(nx, ny) in *poly {
                let lx = (nx - 0.5) * gw;
                let ly = (ny - 0.5) * gh;
                let rx = cx + lx * cos_a - ly * sin_a;
                let ry = cy + lx * sin_a + ly * cos_a;
                if let Some((px, py)) = prev {
                    draw_segment_sdf(&mut buf, w, h, px, py, rx, ry, brush, color, 0.95);
                }
                prev = Some((rx, ry));
            }
        }
    }

    // 52 noise dots
    for _ in 0..52 {
        let nx = rng_f64(2.0, (w as f64 - 2.0).max(2.0));
        let ny = rng_f64(2.0, (h as f64 - 2.0).max(2.0));
        let rad = rng_f64(0.65, 1.15);
        let color = ink_palette[rng_usize(ink_palette.len())];
        stamp_disc(&mut buf, w, h, nx, ny, rad, color, 0.32);
    }

    // Bilinear-interpolated sinusoidal elastic wave warp
    let mut warped = vec![0u8; w * h * 3];
    let phase_x = rng_f64(0.0, tau);
    let phase_y = rng_f64(0.0, tau);
    let amp_x = rng_f64(1.1, 1.8);
    let amp_y = rng_f64(0.9, 1.5);
    let max_x = (w - 1) as f64;
    let max_y = (h - 1) as f64;
    for y in 0..h {
        let shift_x = (y as f64 * 0.14 + phase_x).sin() * amp_x;
        for x in 0..w {
            let shift_y = (x as f64 * 0.08 + phase_y).sin() * amp_y;
            let sx = (x as f64 + shift_x).clamp(0.0, max_x);
            let sy = (y as f64 + shift_y).clamp(0.0, max_y);
            let x0 = sx.floor() as usize;
            let y0 = sy.floor() as usize;
            let x1 = (x0 + 1).min(w - 1);
            let y1 = (y0 + 1).min(h - 1);
            let fx = sx - x0 as f64;
            let fy = sy - y0 as f64;
            let di = (y * w + x) * 3;
            let i00 = (y0 * w + x0) * 3;
            let i10 = (y0 * w + x1) * 3;
            let i01 = (y1 * w + x0) * 3;
            let i11 = (y1 * w + x1) * 3;
            for c in 0..3 {
                let top = buf[i00 + c] as f64 * (1.0 - fx) + buf[i10 + c] as f64 * fx;
                let bot = buf[i01 + c] as f64 * (1.0 - fx) + buf[i11 + c] as f64 * fx;
                warped[di + c] = (top * (1.0 - fy) + bot * fy + 0.5) as u8;
            }
        }
    }

    // 1 faint foreground slash
    let fg_color = ink_palette[rng_usize(ink_palette.len())];
    draw_segment_sdf(
        &mut warped,
        w,
        h,
        rng_f64(4.0, (24.0_f64).min(max_x)),
        rng_f64(8.0, (max_y - 8.0).max(8.0)),
        rng_f64((w as f64 - 24.0).max(4.0), max_x),
        rng_f64(8.0, (max_y - 8.0).max(8.0)),
        0.85,
        fg_color,
        0.22,
    );

    let mut png_out = Vec::with_capacity(4096);
    let encoder = PngEncoder::new_with_quality(
        &mut png_out,
        CompressionType::Fast,
        PngFilterType::Adaptive,
    );
    encoder
        .write_image(&warped, width, height, ColorType::Rgb8.into())
        .map_err(|e| format!("PNG encode error: {e}"))?;
    Ok(png_out)
}

pub fn issue_graphic_captcha(
    secret: &str,
    dark: bool,
    current_ts: i64,
) -> Result<(String, String, i64, usize), String> {
    let code = generate_captcha_code(GRAPHIC_CAPTCHA_LENGTH);
    let mut rand_bytes = [0u8; 8];
    OsRng.fill_bytes(&mut rand_bytes);
    let rand = hex::encode(rand_bytes);
    let ans_hash = hmac_hex(secret, &format!("cap-ans:{current_ts}:{rand}:{code}"), 24);
    let sig = hmac_hex(secret, &format!("cap-tok:{current_ts}.{rand}.{ans_hash}"), 24);
    let token = format!("cap.{current_ts}.{rand}.{ans_hash}.{sig}");
    let png_bytes = render_graphic_captcha_png(&code, dark, 156, 52)?;
    let b64 = B64_STANDARD.encode(&png_bytes);
    Ok((token, b64, GRAPHIC_CAPTCHA_TTL_SEC, GRAPHIC_CAPTCHA_LENGTH))
}

pub fn captcha_replay_info(secret: &str, token: &str) -> Option<(String, i64)> {
    let tok = token.trim();
    let parts: Vec<&str> = tok.split('.').collect();
    if parts.len() != 5 || parts[0] != "cap" {
        return None;
    }
    let ts = parts[1].parse::<i64>().ok()?;
    let rand = parts[2];
    let ans_hash = parts[3];
    let sig = parts[4];
    if rand.is_empty() || ans_hash.len() != 24 || sig.len() != 24 {
        return None;
    }
    let expected_sig = hmac_hex(secret, &format!("cap-tok:{ts}.{rand}.{ans_hash}"), 24);
    if !ct_eq(expected_sig.as_bytes(), sig.as_bytes()) {
        return None;
    }
    Some((format!("cap:{ts}.{rand}"), ts + GRAPHIC_CAPTCHA_TTL_SEC))
}

pub fn consume_graphic_captcha(
    secret: &str,
    token: &str,
    replay_guard: &ChallengeReplayGuard,
    current_ts: i64,
) -> bool {
    let Some((key, exp_ts)) = captcha_replay_info(secret, token) else {
        return false;
    };
    replay_guard.mark_if_unused(&key, exp_ts, current_ts)
}

pub fn verify_graphic_captcha(
    secret: &str,
    token: &str,
    user_input: &str,
    current_ts: i64,
    replay_guard: Option<&ChallengeReplayGuard>,
) -> (bool, String) {
    verify_graphic_captcha_ex(secret, token, user_input, current_ts, replay_guard, true)
}

pub fn verify_graphic_captcha_ex(
    secret: &str,
    token: &str,
    user_input: &str,
    current_ts: i64,
    replay_guard: Option<&ChallengeReplayGuard>,
    consume_on_success: bool,
) -> (bool, String) {
    let tok = token.trim();
    let parts: Vec<&str> = tok.split('.').collect();
    if parts.len() != 5 || parts[0] != "cap" {
        return (false, "图形验证码无效或已使用，请重新输入".to_string());
    }
    let Ok(ts) = parts[1].parse::<i64>() else {
        return (false, "图形验证码无效或已使用，请重新输入".to_string());
    };
    let rand = parts[2];
    let ans_hash = parts[3];
    let sig = parts[4];
    if rand.is_empty() || ans_hash.len() != 24 || sig.len() != 24 {
        return (false, "图形验证码无效或已使用，请重新输入".to_string());
    }
    if ts > current_ts + 30 || current_ts - ts > GRAPHIC_CAPTCHA_TTL_SEC {
        return (false, "图形验证码已过期，已自动刷新，请重新输入".to_string());
    }
    let expected_sig = hmac_hex(secret, &format!("cap-tok:{ts}.{rand}.{ans_hash}"), 24);
    if !ct_eq(expected_sig.as_bytes(), sig.as_bytes()) {
        return (false, "图形验证码无效或已使用，请重新输入".to_string());
    }
    let replay_key = format!("cap:{ts}.{rand}");
    let exp_ts = ts + GRAPHIC_CAPTCHA_TTL_SEC;
    if let Some(guard) = replay_guard {
        if consume_on_success {
            if !guard.mark_if_unused(&replay_key, exp_ts, current_ts) {
                return (false, "图形验证码无效或已使用，请重新输入".to_string());
            }
        } else if guard.is_used(&replay_key, current_ts) {
            return (false, "图形验证码无效或已使用，请重新输入".to_string());
        }
    }
    let cleaned = user_input.trim().to_ascii_uppercase();
    if cleaned.chars().count() != GRAPHIC_CAPTCHA_LENGTH
        || !cleaned.chars().all(|c| c.is_alphanumeric())
    {
        return (false, "请输入 4 位图形验证码".to_string());
    }
    let expected_ans = hmac_hex(secret, &format!("cap-ans:{ts}:{rand}:{cleaned}"), 24);
    if !ct_eq(expected_ans.as_bytes(), ans_hash.as_bytes()) {
        if !consume_on_success {
            if let Some(guard) = replay_guard {
                let _ = guard.mark_if_unused(&replay_key, exp_ts, current_ts);
            }
        }
        return (false, "图形验证码不正确，请重新输入".to_string());
    }
    (true, String::new())
}

pub fn issue_human_challenge(
    secret: &str,
    ip_hash: &str,
    purpose: &str,
    current_ts: i64,
) -> (String, f64, f64, i64, i64, String) {
    let norm_purpose = normalize_purpose(purpose);
    let target_milli = (rng_usize(281) + 580) as i64; // [0.580, 0.860]
    let target_ratio = (target_milli as f64 / 1000.0 * 1000.0).round() / 1000.0;
    let mut rand_bytes = [0u8; 8];
    OsRng.fill_bytes(&mut rand_bytes);
    let rand = hex::encode(rand_bytes);
    let payload = format!("{current_ts}.{norm_purpose}.{target_milli}.{rand}");
    let sig = hmac_hex(secret, &format!("hvch:{ip_hash}:{payload}"), 24);
    let token = format!("hvch.{payload}.{sig}");
    (
        token,
        target_ratio,
        HUMAN_SLIDER_TOLERANCE,
        HUMAN_SLIDER_MIN_MS,
        HUMAN_CHALLENGE_TTL_SEC,
        norm_purpose.to_string(),
    )
}

fn issue_human_token(secret: &str, ip_hash: &str, purpose: &str, current_ts: i64) -> String {
    let mut rand_bytes = [0u8; 8];
    OsRng.fill_bytes(&mut rand_bytes);
    let rand = hex::encode(rand_bytes);
    let payload = format!("{current_ts}.{purpose}.{rand}");
    let sig = hmac_hex(secret, &format!("hvpass:{ip_hash}:{payload}"), 24);
    format!("hvpass.{payload}.{sig}")
}

pub fn verify_human_slider(
    secret: &str,
    ip_hash: &str,
    hv_token: &str,
    position: f64,
    duration_ms: i64,
    trail: &[(f64, f64)],
    current_ts: i64,
    replay_guard: Option<&ChallengeReplayGuard>,
) -> (bool, String, Option<String>) {
    let tok = hv_token.trim();
    let parts: Vec<&str> = tok.split('.').collect();
    if parts.len() != 6 || parts[0] != "hvch" {
        return (false, "人机验证挑战无效，请重试".to_string(), None);
    }
    let purpose = parts[2];
    if !is_valid_purpose(purpose) {
        return (false, "人机验证挑战无效，请重试".to_string(), None);
    }
    let (Ok(ts), Ok(target_milli)) = (parts[1].parse::<i64>(), parts[3].parse::<i64>()) else {
        return (false, "人机验证挑战无效，请重试".to_string(), None);
    };
    let rand = parts[4];
    let sig = parts[5];
    if ts > current_ts + 30 || current_ts - ts > HUMAN_CHALLENGE_TTL_SEC {
        return (false, "人机验证已过期，请重新拖动滑块".to_string(), None);
    }
    let payload = format!("{ts}.{purpose}.{target_milli}.{rand}");
    let expected_sig = hmac_hex(secret, &format!("hvch:{ip_hash}:{payload}"), 24);
    if !ct_eq(expected_sig.as_bytes(), sig.as_bytes()) {
        return (false, "人机验证挑战无效，请重试".to_string(), None);
    }
    if let Some(guard) = replay_guard {
        if !guard.mark_if_unused(&format!("hvch:{ts}.{rand}"), ts + HUMAN_CHALLENGE_TTL_SEC, current_ts)
        {
            return (false, "本次验证已失效，请重新拖动滑块".to_string(), None);
        }
    }
    if duration_ms < HUMAN_SLIDER_MIN_MS {
        return (
            false,
            "拖动过快，请按住滑块自然拖动至目标位置".to_string(),
            None,
        );
    }
    if duration_ms > HUMAN_SLIDER_MAX_MS {
        return (false, "验证超时，请重新拖动滑块".to_string(), None);
    }
    if !position.is_finite() || !(0.0..=1.0).contains(&position) {
        return (false, "滑块位置异常，请重试".to_string(), None);
    }
    if trail.len() < 4 {
        return (false, "未检测到有效拖动轨迹，请重试".to_string(), None);
    }
    let mut prev_t = -1.0f64;
    let mut min_x = f64::INFINITY;
    let mut max_x = f64::NEG_INFINITY;
    let mut last_x = 0.0f64;
    for &(pt_t, pt_x) in trail.iter().take(512) {
        if !pt_t.is_finite() || !pt_x.is_finite() {
            return (false, "拖动轨迹格式无效，请重试".to_string(), None);
        }
        if pt_t < prev_t || !(-0.02..=1.02).contains(&pt_x) {
            return (false, "拖动轨迹异常，请重试".to_string(), None);
        }
        prev_t = pt_t;
        let clamped_x = pt_x.clamp(0.0, 1.0);
        if clamped_x < min_x {
            min_x = clamped_x;
        }
        if clamped_x > max_x {
            max_x = clamped_x;
        }
        last_x = clamped_x;
    }
    if max_x - min_x < 0.15 {
        return (false, "拖动距离不足，请将滑块拖至高亮缺口".to_string(), None);
    }
    if (last_x - position).abs() > 0.08 {
        return (false, "拖动终点不一致，请重试".to_string(), None);
    }
    let target_ratio = target_milli as f64 / 1000.0;
    if (position - target_ratio).abs() > HUMAN_SLIDER_TOLERANCE {
        return (false, "未对齐高亮缺口，请重新拖动".to_string(), None);
    }
    let human_token = issue_human_token(secret, ip_hash, purpose, current_ts);
    (true, String::new(), Some(human_token))
}

pub fn verify_human_token(
    secret: &str,
    ip_hash: &str,
    human_token: &str,
    expected_purpose: &str,
    current_ts: i64,
    replay_guard: Option<&ChallengeReplayGuard>,
) -> bool {
    let tok = human_token.trim();
    let parts: Vec<&str> = tok.split('.').collect();
    if parts.len() != 5 || parts[0] != "hvpass" {
        return false;
    }
    let purpose = parts[2];
    if purpose != normalize_purpose(expected_purpose) {
        return false;
    }
    let Ok(ts) = parts[1].parse::<i64>() else {
        return false;
    };
    let rand = parts[3];
    let sig = parts[4];
    if ts > current_ts + 30 || current_ts - ts > HUMAN_TOKEN_TTL_SEC {
        return false;
    }
    let payload = format!("{ts}.{purpose}.{rand}");
    let expected_sig = hmac_hex(secret, &format!("hvpass:{ip_hash}:{payload}"), 24);
    if !ct_eq(expected_sig.as_bytes(), sig.as_bytes()) {
        return false;
    }
    if let Some(guard) = replay_guard {
        if !guard.mark_if_unused(&format!("hvpass:{ts}.{rand}"), ts + HUMAN_TOKEN_TTL_SEC, current_ts)
        {
            return false;
        }
    }
    true
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn test_captcha_code_and_png_render() {
        for _ in 0..50 {
            let code = generate_captcha_code(4);
            assert_eq!(code.len(), 4);
            assert!(code.bytes().any(|b| CAPTCHA_LETTERS.contains(&b)));
            assert!(code.bytes().any(|b| CAPTCHA_DIGITS.contains(&b)));
        }
        let light = render_graphic_captcha_png("K7M4", false, 156, 52).unwrap();
        let dark = render_graphic_captcha_png("K7M4", true, 156, 52).unwrap();
        assert!(light.starts_with(b"\x89PNG\r\n\x1a\n"));
        assert!(dark.starts_with(b"\x89PNG\r\n\x1a\n"));
        let dec = image::load_from_memory(&light).unwrap();
        assert_eq!((dec.width(), dec.height()), (156, 52));
    }

    #[test]
    fn test_captcha_issue_and_verify() {
        let secret = "s";
        let guard = ChallengeReplayGuard::new();
        let t0 = 1_760_000_000;
        let (tok, b64, exp, len) = issue_graphic_captcha(secret, false, t0).unwrap();
        assert_eq!(exp, 300);
        assert_eq!(len, 4);
        assert!(!b64.is_empty());
        let (ok, err) = verify_graphic_captcha(secret, &tok, "ZZZZ", t0 + 1, Some(&guard));
        assert!(!ok);
        assert!(err.contains("不正确"));
        let (ok2, err2) = verify_graphic_captcha(secret, &tok, "ZZZZ", t0 + 2, Some(&guard));
        assert!(!ok2);
        assert!(err2.contains("已使用"));

        let code = "K7M4";
        let ans = hmac_hex(secret, &format!("cap-ans:{t0}:deadbeef:{code}"), 24);
        let sig = hmac_hex(secret, &format!("cap-tok:{t0}.deadbeef.{ans}"), 24);
        let known = format!("cap.{t0}.deadbeef.{ans}.{sig}");
        let g2 = ChallengeReplayGuard::new();
        assert!(verify_graphic_captcha(secret, &known, " k7m4 ", t0 + 5, Some(&g2)).0);
        assert!(!verify_graphic_captcha(secret, &known, "K7M4", t0 + 6, Some(&g2)).0);
    }

    #[test]
    fn test_human_slider_roundtrip() {
        let secret = "hv";
        let g1 = ChallengeReplayGuard::new();
        let g2 = ChallengeReplayGuard::new();
        let t0 = 1_760_000_000;
        let (ch, ratio, tol, min_ms, exp, purp) =
            issue_human_challenge(secret, "ip1", "login", t0);
        assert!((0.58..=0.86).contains(&ratio));
        assert_eq!(tol, 0.065);
        assert_eq!(min_ms, 180);
        assert_eq!(exp, 300);
        assert_eq!(purp, "login");
        let trail: Vec<(f64, f64)> = (0..=10)
            .map(|i| {
                let t = i as f64 / 10.0;
                (t * 500.0, ratio * (1.0 - (1.0 - t).powi(2)))
            })
            .collect();
        let (ok, err, pass) =
            verify_human_slider(secret, "ip1", &ch, ratio, 500, &trail, t0 + 1, Some(&g1));
        assert!(ok, "{err}");
        let pass = pass.unwrap();
        assert!(!verify_human_token(secret, "ip1", &pass, "register", t0 + 2, Some(&g2)));
        assert!(!verify_human_token(secret, "ip2", &pass, "login", t0 + 2, Some(&g2)));
        assert!(verify_human_token(secret, "ip1", &pass, "login", t0 + 2, Some(&g2)));
        assert!(!verify_human_token(secret, "ip1", &pass, "login", t0 + 3, Some(&g2)));
    }
}
