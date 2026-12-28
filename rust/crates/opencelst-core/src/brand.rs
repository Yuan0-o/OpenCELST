use std::collections::VecDeque;
use std::fs::File;
use std::io::Read;
use std::path::Path;

use fast_image_resize::images::Image as FirImage;
use fast_image_resize::{FilterType, PixelType, ResizeAlg, ResizeOptions, Resizer};
use sha2::{Digest, Sha256};

#[inline]
fn is_near_white(r: u8, g: u8, b: u8) -> bool {
    let mn = r.min(g).min(b);
    let mx = r.max(g).max(b);
    mn >= 240 && (mx - mn) <= 20
}

fn defringe_pixel(rgba: &mut [u8], idx: usize, soft_max_alpha: f64) {
    let r = rgba[idx] as f64;
    let g = rgba[idx + 1] as f64;
    let b = rgba[idx + 2] as f64;
    let d = (255.0 - r).max(255.0 - g).max(255.0 - b) / 255.0;
    if d <= 0.02 {
        rgba[idx] = 255;
        rgba[idx + 1] = 255;
        rgba[idx + 2] = 255;
        rgba[idx + 3] = 0;
        return;
    }
    let a = ((d - 0.02) / 0.65).min(1.0).min(soft_max_alpha);
    if a <= 0.01 {
        rgba[idx] = 255;
        rgba[idx + 1] = 255;
        rgba[idx + 2] = 255;
        rgba[idx + 3] = 0;
        return;
    }
    let ur = ((r - (1.0 - a) * 255.0) / a).clamp(0.0, 255.0).round() as u8;
    let ug = ((g - (1.0 - a) * 255.0) / a).clamp(0.0, 255.0).round() as u8;
    let ub = ((b - (1.0 - a) * 255.0) / a).clamp(0.0, 255.0).round() as u8;
    rgba[idx] = ur;
    rgba[idx + 1] = ug;
    rgba[idx + 2] = ub;
    rgba[idx + 3] = (a * 255.0).round() as u8;
}

fn resize_rgba_lanczos3(
    src: Vec<u8>,
    sw: u32,
    sh: u32,
    dw: u32,
    dh: u32,
) -> Result<Vec<u8>, String> {
    if sw == dw && sh == dh {
        return Ok(src);
    }
    let src_img = FirImage::from_vec_u8(sw, sh, src, PixelType::U8x4)
        .map_err(|e| format!("resize src error: {e}"))?;
    let mut dst_img = FirImage::new(dw, dh, PixelType::U8x4);
    let opts = ResizeOptions::new().resize_alg(ResizeAlg::Convolution(FilterType::Lanczos3));
    let mut resizer = Resizer::new();
    resizer
        .resize(&src_img, &mut dst_img, &opts)
        .map_err(|e| format!("resize error: {e}"))?;
    Ok(dst_img.into_vec())
}

/// Exact port of `tools/apply_brand_icons.py::extract_transparent_logo` returning RGBA bytes.
pub fn extract_transparent_logo_rgba(
    source_path: &Path,
    target_size: u32,
) -> Result<(Vec<u8>, u32, u32, f64), String> {
    let rgb = image::open(source_path)
        .map_err(|e| format!("Failed to open {}: {e}", source_path.display()))?
        .into_rgb8();
    let w = rgb.width() as usize;
    let h = rgb.height() as usize;
    let rgb_raw = rgb.as_raw();

    let mut visited = vec![0u8; w * h];
    let mut q = VecDeque::new();

    let try_seed = |x: usize, y: usize, visited: &mut [u8], q: &mut VecDeque<(usize, usize)>| {
        let idx = y * w + x;
        if visited[idx] != 0 {
            return;
        }
        let p = idx * 3;
        if is_near_white(rgb_raw[p], rgb_raw[p + 1], rgb_raw[p + 2]) {
            visited[idx] = 1;
            q.push_back((x, y));
        }
    };

    for x in 0..w {
        try_seed(x, 0, &mut visited, &mut q);
        try_seed(x, h - 1, &mut visited, &mut q);
    }
    for y in 0..h {
        try_seed(0, y, &mut visited, &mut q);
        try_seed(w - 1, y, &mut visited, &mut q);
    }

    while let Some((x, y)) = q.pop_front() {
        if x > 0 {
            try_seed(x - 1, y, &mut visited, &mut q);
        }
        if x + 1 < w {
            try_seed(x + 1, y, &mut visited, &mut q);
        }
        if y > 0 {
            try_seed(x, y - 1, &mut visited, &mut q);
        }
        if y + 1 < h {
            try_seed(x, y + 1, &mut visited, &mut q);
        }
    }

    let ext_count: usize = visited.iter().map(|&v| v as usize).sum();
    let ext_ratio = ext_count as f64 / (w * h) as f64;
    if !(0.15..=0.78).contains(&ext_ratio) {
        return Err(format!(
            "Unexpected exterior flood-fill ratio {ext_ratio:.3}; possible ring gap or wrong image."
        ));
    }

    let cx = (w / 2) as isize;
    let cy = (h / 2) as isize;
    let mut leaked_center = 0usize;
    let mut dy = -120isize;
    while dy <= 120 {
        let mut dx = -120isize;
        while dx <= 120 {
            let sx = cx + dx;
            let sy = cy + dy;
            if sx >= 0 && sy >= 0 && (sx as usize) < w && (sy as usize) < h {
                leaked_center += visited[sy as usize * w + sx as usize] as usize;
            }
            dx += 20;
        }
        dy += 20;
    }
    if leaked_center > 0 {
        return Err(format!(
            "Exterior flood-fill leaked into speech bubble interior ({leaked_center} sampled center pixels)!"
        ));
    }

    let mut rgba = vec![0u8; w * h * 4];
    let mut ring_mark = vec![0u8; w * h];
    let mut dist1 = Vec::new();
    for y in 0..h {
        let row = y * w;
        for x in 0..w {
            let idx = row + x;
            let p4 = idx * 4;
            if visited[idx] != 0 {
                rgba[p4] = 255;
                rgba[p4 + 1] = 255;
                rgba[p4 + 2] = 255;
                rgba[p4 + 3] = 0;
                continue;
            }
            let p3 = idx * 3;
            rgba[p4] = rgb_raw[p3];
            rgba[p4 + 1] = rgb_raw[p3 + 1];
            rgba[p4 + 2] = rgb_raw[p3 + 2];
            rgba[p4 + 3] = 255;
            let touches_ext = (x > 0 && visited[idx - 1] != 0)
                || (x + 1 < w && visited[idx + 1] != 0)
                || (y > 0 && visited[idx - w] != 0)
                || (y + 1 < h && visited[idx + w] != 0);
            if touches_ext {
                ring_mark[idx] = 1;
                dist1.push((x, y));
            }
        }
    }

    let mut dist2 = Vec::new();
    for &(x, y) in &dist1 {
        let neighbors = [
            x.checked_sub(1).map(|nx| (nx, y)),
            (x + 1 < w).then_some((x + 1, y)),
            y.checked_sub(1).map(|ny| (x, ny)),
            (y + 1 < h).then_some((x, y + 1)),
        ];
        for (nx, ny) in neighbors.into_iter().flatten() {
            let nidx = ny * w + nx;
            if visited[nidx] == 0 && ring_mark[nidx] == 0 {
                ring_mark[nidx] = 2;
                dist2.push((nx, ny));
            }
        }
    }

    for (x, y) in dist1 {
        defringe_pixel(&mut rgba, (y * w + x) * 4, 0.96);
    }
    for (x, y) in dist2 {
        let p4 = (y * w + x) * 4;
        let (r, g, b) = (rgba[p4], rgba[p4 + 1], rgba[p4 + 2]);
        let mn = r.min(g).min(b);
        let mx = r.max(g).max(b);
        if mn > 170 && (mx - mn) < 90 {
            defringe_pixel(&mut rgba, p4, 1.0);
        }
    }

    let resized = resize_rgba_lanczos3(rgba, w as u32, h as u32, target_size, target_size)?;
    Ok((resized, target_size, target_size, ext_ratio))
}

fn trim_transparent_bbox(rgba: &[u8], w: u32, h: u32) -> (u32, u32, u32, u32) {
    let uw = w as usize;
    let uh = h as usize;
    let mut x0 = uw;
    let mut y0 = uh;
    let mut x1 = 0usize;
    let mut y1 = 0usize;
    for y in 0..uh {
        for x in 0..uw {
            let a = rgba[(y * uw + x) * 4 + 3];
            if a != 0 {
                if x < x0 {
                    x0 = x;
                }
                if y < y0 {
                    y0 = y;
                }
                if x + 1 > x1 {
                    x1 = x + 1;
                }
                if y + 1 > y1 {
                    y1 = y + 1;
                }
            }
        }
    }
    if x1 <= x0 || y1 <= y0 {
        (0, 0, w, h)
    } else {
        (x0 as u32, y0 as u32, x1 as u32, y1 as u32)
    }
}

fn crop_rgba(rgba: &[u8], w: u32, x0: u32, y0: u32, x1: u32, y1: u32) -> Vec<u8> {
    let cw = (x1 - x0) as usize;
    let ch = (y1 - y0) as usize;
    let uw = w as usize;
    let mut out = vec![0u8; cw * ch * 4];
    for y in 0..ch {
        let src_start = ((y0 as usize + y) * uw + x0 as usize) * 4;
        let dst_start = y * cw * 4;
        out[dst_start..dst_start + cw * 4].copy_from_slice(&rgba[src_start..src_start + cw * 4]);
    }
    out
}

/// Exact port of `tools/apply_brand_icons.py::build_monochrome_silhouette`.
pub fn build_monochrome_silhouette_rgba(rgba: &[u8], width: u32, height: u32) -> (Vec<u8>, u32, u32) {
    let (x0, y0, x1, y1) = trim_transparent_bbox(rgba, width, height);
    let cw = x1 - x0;
    let ch = y1 - y0;
    let cropped = crop_rgba(rgba, width, x0, y0, x1, y1);
    let mut out = vec![0u8; cropped.len()];
    for i in (0..cropped.len()).step_by(4) {
        let r = cropped[i];
        let g = cropped[i + 1];
        let b = cropped[i + 2];
        let a = cropped[i + 3];
        if a == 0 {
            continue;
        }
        let dist = (255u8.saturating_sub(r))
            .max(255u8.saturating_sub(g))
            .max(255u8.saturating_sub(b));
        if dist <= 18 {
            continue;
        }
        let t = ((dist - 18) as f64 / 55.0).min(1.0);
        let out_a = (a as f64 * t).round() as u8;
        if out_a > 0 {
            out[i] = 255;
            out[i + 1] = 255;
            out[i + 2] = 255;
            out[i + 3] = out_a;
        }
    }
    (out, cw, ch)
}

/// Exact port of `tools/apply_brand_icons.py::fit_centered` using SIMD Lanczos3 resize.
pub fn fit_centered_rgba(
    rgba: &[u8],
    width: u32,
    height: u32,
    canvas_size: u32,
    fill_ratio: f64,
    bg: [u8; 4],
    trim: bool,
) -> Result<Vec<u8>, String> {
    let (work, ww, wh) = if trim {
        let (x0, y0, x1, y1) = trim_transparent_bbox(rgba, width, height);
        (crop_rgba(rgba, width, x0, y0, x1, y1), x1 - x0, y1 - y0)
    } else {
        (rgba.to_vec(), width, height)
    };
    if ww == 0 || wh == 0 || canvas_size == 0 {
        return Err("invalid image dimensions".to_string());
    }
    let max_dim = (canvas_size as f64 * fill_ratio).round().max(1.0);
    let scale = (max_dim / ww as f64).min(max_dim / wh as f64);
    let nw = ((ww as f64 * scale).round() as u32).max(1);
    let nh = ((wh as f64 * scale).round() as u32).max(1);
    let resized = resize_rgba_lanczos3(work, ww, wh, nw, nh)?;

    let cs = canvas_size as usize;
    let mut canvas = vec![0u8; cs * cs * 4];
    for p in canvas.chunks_exact_mut(4) {
        p.copy_from_slice(&bg);
    }

    let ox = (cs.saturating_sub(nw as usize)) / 2;
    let oy = (cs.saturating_sub(nh as usize)) / 2;
    for y in 0..nh as usize {
        for x in 0..nw as usize {
            let si = (y * nw as usize + x) * 4;
            let di = ((oy + y) * cs + (ox + x)) * 4;
            let sa = resized[si + 3] as f64 / 255.0;
            if sa <= 0.0 {
                continue;
            }
            let da = canvas[di + 3] as f64 / 255.0;
            let out_a = sa + da * (1.0 - sa);
            if out_a <= 0.0 {
                continue;
            }
            for c in 0..3 {
                let sc = resized[si + c] as f64;
                let dc = canvas[di + c] as f64;
                canvas[di + c] =
                    ((sc * sa + dc * da * (1.0 - sa)) / out_a).clamp(0.0, 255.0).round() as u8;
            }
            canvas[di + 3] = (out_a * 255.0).clamp(0.0, 255.0).round() as u8;
        }
    }
    Ok(canvas)
}

/// Fast 64 KiB streaming SHA-256 hex digest.
pub fn compute_sha256_file_hex(path: &Path) -> Result<String, String> {
    let mut file = File::open(path).map_err(|e| format!("open {}: {e}", path.display()))?;
    let mut hasher = Sha256::new();
    let mut buf = [0u8; 64 * 1024];
    loop {
        let n = file
            .read(&mut buf)
            .map_err(|e| format!("read {}: {e}", path.display()))?;
        if n == 0 {
            break;
        }
        hasher.update(&buf[..n]);
    }
    Ok(hex::encode(hasher.finalize()))
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::io::Write;

    #[test]
    fn test_silhouette_and_fit_centered() {
        let mut rgba = vec![0u8; 16 * 16 * 4];
        for y in 4..12 {
            for x in 4..12 {
                let i = (y * 16 + x) * 4;
                rgba[i] = 10;
                rgba[i + 1] = 120;
                rgba[i + 2] = 250;
                rgba[i + 3] = 255;
            }
        }
        let (sil, sw, sh) = build_monochrome_silhouette_rgba(&rgba, 16, 16);
        assert_eq!((sw, sh), (8, 8));
        assert_eq!(sil[0], 255);
        assert_eq!(sil[3], 255);

        let fitted = fit_centered_rgba(&rgba, 16, 16, 32, 0.5, [255, 255, 255, 255], true).unwrap();
        assert_eq!(fitted.len(), 32 * 32 * 4);
    }

    #[test]
    fn test_sha256_file_hex() {
        let tmp = std::env::temp_dir().join("oc-brand-sha-test.bin");
        {
            let mut f = File::create(&tmp).unwrap();
            f.write_all(b"abc").unwrap();
        }
        let hex_out = compute_sha256_file_hex(&tmp).unwrap();
        let _ = std::fs::remove_file(&tmp);
        assert_eq!(
            hex_out,
            "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad"
        );
    }
}
