use base64::engine::general_purpose::STANDARD as B64_STANDARD;
use base64::Engine;

pub const BYTES_PER_SEC_16K_MONO: usize = 32_000;
pub const DEFAULT_FRAME_CHUNK_BYTES: usize = 3_840;
pub const SILENCE_WINDOW_BYTES: usize = 6_400;

#[derive(Debug, Clone, PartialEq, Eq)]
pub enum PcmError {
    InvalidBase64,
    TooLarge,
}

/// Fast ASCII-whitespace-skipping Base64 decoder with upfront max-size OOM guard.
pub fn decode_pcm_b64(input: &str, max_bytes: usize) -> Result<Vec<u8>, PcmError> {
    let bytes = input.as_bytes();
    let max_b64_len = (max_bytes / 3)
        .saturating_mul(4)
        .saturating_add(if max_bytes % 3 == 0 { 0 } else { 4 });

    // Single pass: count non-whitespace bytes and validate characters early.
    let mut non_ws = 0usize;
    let mut pad_count = 0usize;
    let mut saw_pad = false;
    let mut last_non_ws = 0u8;
    let mut second_last_non_ws = 0u8;

    for &b in bytes {
        if b.is_ascii_whitespace() {
            continue;
        }
        non_ws += 1;
        if b == b'=' {
            saw_pad = true;
            pad_count += 1;
            if pad_count > 2 {
                return Err(PcmError::InvalidBase64);
            }
        } else {
            if saw_pad {
                return Err(PcmError::InvalidBase64);
            }
            if !is_b64_data_byte(b) {
                return Err(PcmError::InvalidBase64);
            }
        }
        second_last_non_ws = last_non_ws;
        last_non_ws = b;

        // Early OOM guard before allocating the full filtered buffer.
        if non_ws > max_b64_len {
            return Err(PcmError::TooLarge);
        }
    }

    if non_ws == 0 {
        return Ok(Vec::new());
    }
    if non_ws % 4 != 0 {
        return Err(PcmError::InvalidBase64);
    }

    // Exact decoded length guard.
    let exact_len = (non_ws / 4) * 3 - pad_count;
    if exact_len > max_bytes {
        return Err(PcmError::TooLarge);
    }
    let _ = (second_last_non_ws, last_non_ws);

    // Build compact buffer without whitespace and decode strictly.
    let mut compact = Vec::with_capacity(non_ws);
    for &b in bytes {
        if !b.is_ascii_whitespace() {
            compact.push(b);
        }
    }

    // Use strict canonical decoding to match Python `base64.b64decode(..., validate=True)`.
    let decoded = B64_STANDARD
        .decode(&compact)
        .map_err(|_| PcmError::InvalidBase64)?;
    if decoded.len() > max_bytes {
        return Err(PcmError::TooLarge);
    }
    Ok(decoded)
}

#[inline]
fn is_b64_data_byte(b: u8) -> bool {
    b.is_ascii_alphanumeric() || b == b'+' || b == b'/'
}

/// Exact RMS dBFS loudness calculation matching `server/xf_proxy.py::_compute_rms_level`.
pub fn compute_rms_level(pcm: &[u8]) -> f64 {
    let sample_count = pcm.len() / 2;
    if sample_count == 0 {
        return 0.0;
    }
    let mut sum_sq = 0.0f64;
    for chunk in pcm.chunks_exact(2) {
        let sample = i16::from_le_bytes([chunk[0], chunk[1]]) as f64 / 32768.0;
        sum_sq += sample * sample;
    }
    let rms = (sum_sq / (sample_count as f64)).sqrt();
    let dbfs = 20.0 * (rms + 1e-6).log10();
    let normalized = (dbfs + 55.0) / 49.0;
    normalized.clamp(0.0, 1.0)
}

/// Losslessly compute quiet-valley split byte ranges matching `server/xf_proxy.py::split_pcm_by_silence`.
pub fn split_pcm_by_silence_ranges(
    pcm: &[u8],
    min_chunk_sec: usize,
    max_chunk_sec: usize,
) -> Vec<(usize, usize)> {
    let max_bytes = max_chunk_sec.saturating_mul(BYTES_PER_SEC_16K_MONO);
    let total_len = pcm.len();
    if total_len <= max_bytes || max_bytes == 0 {
        return vec![(0, total_len)];
    }

    let mut ranges = Vec::new();
    let mut start = 0usize;
    let window_bytes = SILENCE_WINDOW_BYTES;

    while start < total_len {
        let remaining = total_len - start;
        if remaining <= max_bytes {
            ranges.push((start, total_len));
            break;
        }
        let search_start = start.saturating_add(min_chunk_sec.saturating_mul(BYTES_PER_SEC_16K_MONO));
        let search_end = total_len
            .saturating_sub(window_bytes)
            .min(start.saturating_add(max_bytes));
        let mut best_pos = search_end;
        let mut best_rms = f64::INFINITY;

        let mut pos = search_start;
        while pos <= search_end {
            let end = (pos + window_bytes).min(total_len);
            let lvl = compute_rms_level(&pcm[pos..end]);
            if lvl < best_rms {
                best_rms = lvl;
                best_pos = pos + (window_bytes / 2);
            }
            pos += window_bytes;
        }

        let mut aligned = best_pos - (best_pos % 2);
        if aligned <= start {
            aligned = total_len.min(start.saturating_add(max_bytes));
            aligned -= aligned % 2;
        }
        ranges.push((start, aligned));
        start = aligned;
    }

    ranges
}

/// Format English reference text per iFlytek ISE specification.
pub fn format_english_ise_text(category: &str, raw_text: &str) -> String {
    // Pass 1: remove non-nested `(...)` and `[...]`, matching Python regex `\([^)]*\)|\[[^\]]*\]`.
    let chars: Vec<char> = raw_text.chars().collect();
    let mut stripped = String::with_capacity(raw_text.len());
    let mut i = 0usize;
    while i < chars.len() {
        let ch = chars[i];
        if ch == '(' {
            if let Some(rel_end) = chars[i + 1..].iter().position(|&c| c == ')') {
                stripped.push(' ');
                i += 1 + rel_end + 1;
                continue;
            }
            // Unclosed `(`: replaced with space in stray-bracket pass.
            stripped.push(' ');
            i += 1;
        } else if ch == '[' {
            if let Some(rel_end) = chars[i + 1..].iter().position(|&c| c == ']') {
                stripped.push(' ');
                i += 1 + rel_end + 1;
                continue;
            }
            stripped.push(' ');
            i += 1;
        } else if ch == ')' || ch == ']' {
            stripped.push(' ');
            i += 1;
        } else {
            stripped.push(ch);
            i += 1;
        }
    }

    // Pass 2: normalize curly quotes / dashes and collapse whitespace.
    let mut norm = String::with_capacity(stripped.len());
    let mut prev_ws = true; // trim leading whitespace
    for ch in stripped.chars() {
        match ch {
            '\u{2018}' | '\u{2019}' => {
                norm.push('\'');
                prev_ws = false;
            }
            '\u{201c}' | '\u{201d}' => {
                norm.push('"');
                prev_ws = false;
            }
            '\u{2014}' | '\u{2013}' => {
                if !prev_ws {
                    norm.push(' ');
                }
                norm.push('-');
                norm.push(' ');
                prev_ws = true;
            }
            c if c.is_whitespace() => {
                if !prev_ws {
                    norm.push(' ');
                    prev_ws = true;
                }
            }
            c => {
                norm.push(c);
                prev_ws = false;
            }
        }
    }
    let trimmed = norm.trim_end();

    if category == "read_word" {
        let mut out = String::with_capacity(trimmed.len() + 10);
        out.push_str("\u{FEFF}[word]\n");
        for c in trimmed.chars() {
            if c.is_ascii_alphanumeric() || matches!(c, '.' | '-' | '\'') || c.is_whitespace() {
                out.push(c);
            }
        }
        out
    } else {
        let mut out = String::with_capacity(trimmed.len() + 12);
        out.push_str("\u{FEFF}[content]\n");
        out.push_str(trimmed);
        out
    }
}

/// Build a single ISE audio frame JSON string with zero serde overhead.
pub fn build_ise_audio_frame(aus: i32, status: i32, pcm_chunk: &[u8]) -> String {
    let b64_len = (pcm_chunk.len() / 3 + 1) * 4;
    let mut out = String::with_capacity(112 + b64_len);
    out.push_str("{\"business\": {\"cmd\": \"auw\", \"aus\": ");
    out.push_str(&aus.to_string());
    out.push_str(", \"aue\": \"raw\"}, \"data\": {\"status\": ");
    out.push_str(&status.to_string());
    out.push_str(", \"data\": \"");
    B64_STANDARD.encode_string(pcm_chunk, &mut out);
    out.push_str("\", \"data_type\": 1, \"encoding\": \"raw\"}}");
    out
}

/// Build all ISE audio frames (data chunks + final end frame) in one pass.
pub fn build_ise_audio_frames(pcm: &[u8], chunk_size: usize) -> Vec<String> {
    let step = if chunk_size == 0 {
        DEFAULT_FRAME_CHUNK_BYTES
    } else {
        chunk_size
    };
    if pcm.is_empty() {
        return vec![
            build_ise_audio_frame(1, 1, &[]),
            build_ise_audio_frame(4, 2, &[]),
        ];
    }
    let num_chunks = (pcm.len() + step - 1) / step;
    let mut frames = Vec::with_capacity(num_chunks + 1);
    for (idx, chunk) in pcm.chunks(step).enumerate() {
        let aus = if idx == 0 { 1 } else { 2 };
        frames.push(build_ise_audio_frame(aus, 1, chunk));
    }
    frames.push(build_ise_audio_frame(4, 2, &[]));
    frames
}

/// Build all IAT audio frames (frame 0 with common/business, data chunks, and final end frame).
pub fn build_iat_audio_frames(app_id: &str, pcm: &[u8], chunk_size: usize) -> Vec<String> {
    let step = if chunk_size == 0 {
        DEFAULT_FRAME_CHUNK_BYTES
    } else {
        chunk_size
    };
    let escaped_app_id = serde_json::to_string(app_id).unwrap_or_else(|_| "\"\"".to_string());

    let chunk_iter: Vec<&[u8]> = if pcm.is_empty() {
        vec![&[]]
    } else {
        pcm.chunks(step).collect()
    };

    let mut frames = Vec::with_capacity(chunk_iter.len() + 1);
    for (idx, chunk) in chunk_iter.iter().enumerate() {
        let b64_len = (chunk.len() / 3 + 1) * 4;
        if idx == 0 {
            let mut out = String::with_capacity(224 + escaped_app_id.len() + b64_len);
            out.push_str(
                "{\"data\": {\"status\": 0, \"format\": \"audio/L16;rate=16000\", \"encoding\": \"raw\", \"audio\": \"",
            );
            B64_STANDARD.encode_string(chunk, &mut out);
            out.push_str("\"}, \"common\": {\"app_id\": ");
            out.push_str(&escaped_app_id);
            out.push_str(
                "}, \"business\": {\"language\": \"en_us\", \"domain\": \"iat\", \"vad_eos\": 5000, \"ptt\": 1}}",
            );
            frames.push(out);
        } else {
            let mut out = String::with_capacity(112 + b64_len);
            out.push_str(
                "{\"data\": {\"status\": 1, \"format\": \"audio/L16;rate=16000\", \"encoding\": \"raw\", \"audio\": \"",
            );
            B64_STANDARD.encode_string(chunk, &mut out);
            out.push_str("\"}}");
            frames.push(out);
        }
    }

    frames.push(
        "{\"data\": {\"status\": 2, \"format\": \"audio/L16;rate=16000\", \"encoding\": \"raw\", \"audio\": \"\"}}"
            .to_string(),
    );
    frames
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn test_decode_pcm_b64_whitespace_and_guards() {
        let sample = b"hello world pcm bytes 1234";
        let b64 = B64_STANDARD.encode(sample);
        let with_ws = format!("  {}\n\t{} \r\n", &b64[..10], &b64[10..]);
        assert_eq!(decode_pcm_b64(&with_ws, 1024).unwrap(), sample);
        assert_eq!(decode_pcm_b64("   \n ", 1024).unwrap(), Vec::<u8>::new());
        assert_eq!(
            decode_pcm_b64(&b64, sample.len()).unwrap(),
            sample.as_slice()
        );
        assert_eq!(
            decode_pcm_b64(&b64, sample.len() - 1).unwrap_err(),
            PcmError::TooLarge
        );
        assert_eq!(
            decode_pcm_b64("!!!not-b64!!", 1024).unwrap_err(),
            PcmError::InvalidBase64
        );
        // Trailing garbage after padding rejected
        assert_eq!(
            decode_pcm_b64("YQ==YQ==", 1024).unwrap_err(),
            PcmError::InvalidBase64
        );
    }

    #[test]
    fn test_format_english_ise_text_matches_python() {
        assert_eq!(
            format_english_ise_text("read_word", "apple, (fruit)"),
            "\u{FEFF}[word]\napple"
        );
        assert_eq!(
            format_english_ise_text("read_chapter", "Hello [Tom]\u{2014}world!"),
            "\u{FEFF}[content]\nHello - world!"
        );
        assert_eq!(
            format_english_ise_text("read_chapter", "\u{201c}It\u{2019}s\u{201d} fine (note) [x]"),
            "\u{FEFF}[content]\n\"It's\" fine"
        );
    }

    #[test]
    fn test_split_pcm_by_silence_ranges_exact() {
        let exact_55s = vec![0u8; 55 * BYTES_PER_SEC_16K_MONO];
        assert_eq!(
            split_pcm_by_silence_ranges(&exact_55s, 42, 55),
            vec![(0, exact_55s.len())]
        );

        let long_pcm = vec![0u8; 130 * BYTES_PER_SEC_16K_MONO];
        let ranges = split_pcm_by_silence_ranges(&long_pcm, 42, 55);
        assert!(ranges.len() >= 3);
        let mut cursor = 0usize;
        for (s, e) in ranges {
            assert_eq!(s, cursor);
            assert!((e - s) % 2 == 0);
            assert!(e - s <= 55 * BYTES_PER_SEC_16K_MONO);
            cursor = e;
        }
        assert_eq!(cursor, long_pcm.len());
    }

    #[test]
    fn test_frame_builders_valid_json() {
        let ise_frames = build_ise_audio_frames(&[1, 2, 3, 4, 5], 3);
        assert_eq!(ise_frames.len(), 3);
        let v0: serde_json::Value = serde_json::from_str(&ise_frames[0]).unwrap();
        assert_eq!(v0["business"]["aus"], 1);
        assert_eq!(v0["data"]["status"], 1);
        let v2: serde_json::Value = serde_json::from_str(&ise_frames[2]).unwrap();
        assert_eq!(v2["business"]["aus"], 4);
        assert_eq!(v2["data"]["status"], 2);

        let iat_frames = build_iat_audio_frames("app\"id", &[1, 2, 3], 2);
        assert_eq!(iat_frames.len(), 3);
        let i0: serde_json::Value = serde_json::from_str(&iat_frames[0]).unwrap();
        assert_eq!(i0["common"]["app_id"], "app\"id");
        assert_eq!(i0["business"]["language"], "en_us");
        assert_eq!(i0["business"]["vad_eos"], 5000);
        let i2: serde_json::Value = serde_json::from_str(&iat_frames[2]).unwrap();
        assert_eq!(i2["data"]["status"], 2);
    }

    #[test]
    fn test_rms_silence_and_loud() {
        let silence = vec![0u8; 640];
        assert_eq!(compute_rms_level(&silence), 0.0);
        let mut loud = vec![0u8; 640];
        for chunk in loud.chunks_exact_mut(2) {
            chunk.copy_from_slice(&16384i16.to_le_bytes());
        }
        let lvl = compute_rms_level(&loud);
        assert!(lvl > 0.9 && lvl <= 1.0);
    }
}
