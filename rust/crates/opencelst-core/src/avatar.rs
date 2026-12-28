use std::io::Cursor;

use base64::engine::general_purpose::STANDARD as B64_STANDARD;
use base64::Engine;
use fast_image_resize::images::Image as FirImage;
use fast_image_resize::{FilterType, PixelType, ResizeAlg, ResizeOptions, Resizer};
use image::codecs::png::{CompressionType, FilterType as PngFilterType, PngEncoder};
use image::metadata::Orientation;
use image::{ColorType, DynamicImage, ImageDecoder, ImageEncoder, ImageFormat, ImageReader};

pub const MAX_AVATAR_BYTES: usize = 2 * 1024 * 1024;
const AVATAR_SIZE: u32 = 256;

fn detect_image_format(raw: &[u8]) -> Option<ImageFormat> {
    if raw.starts_with(b"\x89PNG\r\n\x1a\n") {
        Some(ImageFormat::Png)
    } else if raw.starts_with(b"\xff\xd8\xff") {
        Some(ImageFormat::Jpeg)
    } else if raw.len() >= 12 && &raw[..4] == b"RIFF" && &raw[8..12] == b"WEBP" {
        Some(ImageFormat::WebP)
    } else {
        None
    }
}

/// Validate, strip EXIF/metadata via orientation transpose, center-crop, and SIMD Lanczos3 resize to 256x256 PNG.
pub fn sanitize_avatar_bytes(data_b64: &str) -> Result<(Vec<u8>, &'static str), String> {
    let mut raw_s = data_b64.trim();
    if let Some(comma_idx) = raw_s.find(',') {
        let prefix = &raw_s[..comma_idx];
        if prefix.to_ascii_lowercase().starts_with("data:image/") {
            raw_s = &raw_s[comma_idx + 1..];
        }
    }
    let raw_s = raw_s.trim();
    if raw_s.is_empty() {
        return Err("请先选择头像图片".to_string());
    }

    // Strict base64 validation matching Python `base64.b64decode(raw_s, validate=True)`.
    let raw = B64_STANDARD
        .decode(raw_s.as_bytes())
        .map_err(|_| "头像数据格式无效".to_string())?;
    if raw.is_empty() || raw.len() > MAX_AVATAR_BYTES {
        return Err("头像图片不能超过 2 MB".to_string());
    }

    let fmt = detect_image_format(&raw)
        .ok_or_else(|| "仅支持 PNG、JPEG 或 WebP 格式的头像图片".to_string())?;

    let mut decoder = ImageReader::with_format(Cursor::new(&raw), fmt)
        .into_decoder()
        .map_err(|_| "无法解析该图片，请更换其他图片重试".to_string())?;
    let orientation = decoder.orientation().unwrap_or(Orientation::NoTransforms);
    let mut img = DynamicImage::from_decoder(decoder)
        .map_err(|_| "无法解析该图片，请更换其他图片重试".to_string())?;
    img.apply_orientation(orientation);

    let has_alpha = img.color().has_alpha();
    let w = img.width();
    let h = img.height();
    let side = w.min(h);
    if side == 0 {
        return Err("无法解析该图片，请更换其他图片重试".to_string());
    }
    let left = (w - side) / 2;
    let top = (h - side) / 2;
    let cropped = img.crop_imm(left, top, side, side);

    let resize_opts = ResizeOptions::new().resize_alg(ResizeAlg::Convolution(FilterType::Lanczos3));
    let mut resizer = Resizer::new();
    let mut out_png = Vec::with_capacity(32 * 1024);

    if has_alpha {
        let rgba = cropped.to_rgba8();
        let src_img = FirImage::from_vec_u8(side, side, rgba.into_raw(), PixelType::U8x4)
            .map_err(|_| "无法解析该图片，请更换其他图片重试".to_string())?;
        let mut dst_img = FirImage::new(AVATAR_SIZE, AVATAR_SIZE, PixelType::U8x4);
        resizer
            .resize(&src_img, &mut dst_img, &resize_opts)
            .map_err(|_| "无法解析该图片，请更换其他图片重试".to_string())?;
        let encoder = PngEncoder::new_with_quality(
            &mut out_png,
            CompressionType::Default,
            PngFilterType::Adaptive,
        );
        encoder
            .write_image(dst_img.buffer(), AVATAR_SIZE, AVATAR_SIZE, ColorType::Rgba8.into())
            .map_err(|_| "无法解析该图片，请更换其他图片重试".to_string())?;
    } else {
        let rgb = cropped.to_rgb8();
        let src_img = FirImage::from_vec_u8(side, side, rgb.into_raw(), PixelType::U8x3)
            .map_err(|_| "无法解析该图片，请更换其他图片重试".to_string())?;
        let mut dst_img = FirImage::new(AVATAR_SIZE, AVATAR_SIZE, PixelType::U8x3);
        resizer
            .resize(&src_img, &mut dst_img, &resize_opts)
            .map_err(|_| "无法解析该图片，请更换其他图片重试".to_string())?;
        let encoder = PngEncoder::new_with_quality(
            &mut out_png,
            CompressionType::Default,
            PngFilterType::Adaptive,
        );
        encoder
            .write_image(dst_img.buffer(), AVATAR_SIZE, AVATAR_SIZE, ColorType::Rgb8.into())
            .map_err(|_| "无法解析该图片，请更换其他图片重试".to_string())?;
    }

    Ok((out_png, ".png"))
}

#[cfg(test)]
mod tests {
    use super::*;
    use image::{ImageBuffer, Rgb, Rgba};

    #[test]
    fn test_sanitize_rgb_and_rgba_and_errors() {
        // RGB JPEG 400x200 -> center crop 200x200 -> resize 256x256 PNG
        let rgb = ImageBuffer::from_fn(400, 200, |x, y| {
            Rgb([(x % 256) as u8, (y % 256) as u8, 128])
        });
        let mut jpeg_buf = Vec::new();
        DynamicImage::ImageRgb8(rgb)
            .write_to(&mut Cursor::new(&mut jpeg_buf), ImageFormat::Jpeg)
            .unwrap();
        let data_url = format!("data:image/jpeg;base64,{}", B64_STANDARD.encode(&jpeg_buf));
        let (out_png, ext) = sanitize_avatar_bytes(&data_url).unwrap();
        assert_eq!(ext, ".png");
        assert!(out_png.starts_with(b"\x89PNG\r\n\x1a\n"));
        let decoded = image::load_from_memory(&out_png).unwrap();
        assert_eq!((decoded.width(), decoded.height()), (256, 256));

        // RGBA PNG -> preserves alpha
        let rgba = ImageBuffer::from_fn(128, 128, |x, y| Rgba([x as u8, y as u8, 200, 128]));
        let mut png_buf = Vec::new();
        DynamicImage::ImageRgba8(rgba)
            .write_to(&mut Cursor::new(&mut png_buf), ImageFormat::Png)
            .unwrap();
        let (out_rgba, _) = sanitize_avatar_bytes(&B64_STANDARD.encode(&png_buf)).unwrap();
        let dec_rgba = image::load_from_memory(&out_rgba).unwrap();
        assert_eq!((dec_rgba.width(), dec_rgba.height()), (256, 256));
        assert!(dec_rgba.color().has_alpha());

        // Error messages match Python contract
        assert_eq!(sanitize_avatar_bytes("").unwrap_err(), "请先选择头像图片");
        assert_eq!(sanitize_avatar_bytes("!!!").unwrap_err(), "头像数据格式无效");
        assert_eq!(
            sanitize_avatar_bytes(&B64_STANDARD.encode(b"not an image")).unwrap_err(),
            "仅支持 PNG、JPEG 或 WebP 格式的头像图片"
        );
    }
}
