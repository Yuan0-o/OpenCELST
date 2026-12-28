use base64::engine::general_purpose::STANDARD as B64_STANDARD;
use base64::Engine;
use hmac::{Hmac, Mac};
use sha2::{Digest, Sha256};

type HmacSha256 = Hmac<Sha256>;

pub const MIXIN_KEY_ENC_TAB: [usize; 64] = [
    46, 47, 18, 2, 53, 8, 23, 32, 15, 50, 10, 31, 58, 3, 45, 35, 27, 43, 5, 49, 33, 9, 42, 19,
    29, 28, 14, 39, 12, 38, 41, 13, 37, 48, 7, 16, 24, 55, 40, 61, 26, 17, 0, 1, 60, 51, 30, 4,
    22, 25, 54, 21, 56, 59, 6, 63, 57, 62, 11, 36, 20, 34, 44, 52,
];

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

/// Pure-Rust RFC 1321 MD5 implementation (zero external crates).
pub fn md5_hex(input: &[u8]) -> String {
    const S: [u32; 64] = [
        7, 12, 17, 22, 7, 12, 17, 22, 7, 12, 17, 22, 7, 12, 17, 22, 5, 9, 14, 20, 5, 9, 14, 20,
        5, 9, 14, 20, 5, 9, 14, 20, 4, 11, 16, 23, 4, 11, 16, 23, 4, 11, 16, 23, 4, 11, 16, 23,
        6, 10, 15, 21, 6, 10, 15, 21, 6, 10, 15, 21, 6, 10, 15, 21,
    ];
    const K: [u32; 64] = [
        0xd76aa478, 0xe8c7b756, 0x242070db, 0xc1bdceee, 0xf57c0faf, 0x4787c62a, 0xa8304613,
        0xfd469501, 0x698098d8, 0x8b44f7af, 0xffff5bb1, 0x895cd7be, 0x6b901122, 0xfd987193,
        0xa679438e, 0x49b40821, 0xf61e2562, 0xc040b340, 0x265e5a51, 0xe9b6c7aa, 0xd62f105d,
        0x02441453, 0xd8a1e681, 0xe7d3fbc8, 0x21e1cde6, 0xc33707d6, 0xf4d50d87, 0x455a14ed,
        0xa9e3e905, 0xfcefa3f8, 0x676f02d9, 0x8d2a4c8a, 0xfffa3942, 0x8771f681, 0x6d9d6122,
        0xfde5380c, 0xa4beea44, 0x4bdecfa9, 0xf6bb4b60, 0xbebfbc70, 0x289b7ec6, 0xeaa127fa,
        0xd4ef3085, 0x04881d05, 0xd9d4d039, 0xe6db99e5, 0x1fa27cf8, 0xc4ac5665, 0xf4292244,
        0x432aff97, 0xab9423a7, 0xfc93a039, 0x655b59c3, 0x8f0ccc92, 0xffeff47d, 0x85845dd1,
        0x6fa87e4f, 0xfe2ce6e0, 0xa3014314, 0x4e0811a1, 0xf7537e82, 0xbd3af235, 0x2ad7d2bb,
        0xeb86d391,
    ];

    let mut msg = input.to_vec();
    let bit_len = (input.len() as u64).wrapping_mul(8);
    msg.push(0x80);
    while (msg.len() % 64) != 56 {
        msg.push(0);
    }
    msg.extend_from_slice(&bit_len.to_le_bytes());

    let mut a0: u32 = 0x67452301;
    let mut b0: u32 = 0xefcdab89;
    let mut c0: u32 = 0x98badcfe;
    let mut d0: u32 = 0x10325476;

    for chunk in msg.chunks_exact(64) {
        let mut m = [0u32; 16];
        for i in 0..16 {
            m[i] = u32::from_le_bytes(chunk[i * 4..i * 4 + 4].try_into().unwrap());
        }
        let mut a = a0;
        let mut b = b0;
        let mut c = c0;
        let mut d = d0;
        for i in 0..64 {
            let (f, g) = match i {
                0..=15 => ((b & c) | ((!b) & d), i),
                16..=31 => ((d & b) | ((!d) & c), (5 * i + 1) % 16),
                32..=47 => (b ^ c ^ d, (3 * i + 5) % 16),
                _ => (c ^ (b | (!d)), (7 * i) % 16),
            };
            let temp = d;
            d = c;
            c = b;
            let sum = a.wrapping_add(f).wrapping_add(K[i]).wrapping_add(m[g]);
            b = b.wrapping_add(sum.rotate_left(S[i]));
            a = temp;
        }
        a0 = a0.wrapping_add(a);
        b0 = b0.wrapping_add(b);
        c0 = c0.wrapping_add(c);
        d0 = d0.wrapping_add(d);
    }

    let mut digest = [0u8; 16];
    digest[0..4].copy_from_slice(&a0.to_le_bytes());
    digest[4..8].copy_from_slice(&b0.to_le_bytes());
    digest[8..12].copy_from_slice(&c0.to_le_bytes());
    digest[12..16].copy_from_slice(&d0.to_le_bytes());
    hex::encode(digest)
}

/// Matches Python `urllib.parse.quote_plus`.
fn quote_plus(s: &str, out: &mut String) {
    const HEX: &[u8; 16] = b"0123456789ABCDEF";
    for &b in s.as_bytes() {
        match b {
            b'A'..=b'Z' | b'a'..=b'z' | b'0'..=b'9' | b'_' | b'.' | b'-' => {
                out.push(b as char);
            }
            b' ' => out.push('+'),
            _ => {
                out.push('%');
                out.push(HEX[(b >> 4) as usize] as char);
                out.push(HEX[(b & 0x0f) as usize] as char);
            }
        }
    }
}

fn urlencode_pairs(pairs: &[(String, String)]) -> String {
    let mut out = String::new();
    for (idx, (k, v)) in pairs.iter().enumerate() {
        if idx > 0 {
            out.push('&');
        }
        quote_plus(k, &mut out);
        out.push('=');
        quote_plus(v, &mut out);
    }
    out
}

pub fn get_mixin_key(orig: &str) -> String {
    let chars: Vec<char> = orig.chars().collect();
    let mut out = String::with_capacity(32);
    for &idx in &MIXIN_KEY_ENC_TAB {
        if let Some(&ch) = chars.get(idx) {
            out.push(ch);
            if out.chars().count() == 32 {
                break;
            }
        }
    }
    out
}

pub fn sign_wbi_params(
    params: &[(String, String)],
    img_key: &str,
    sub_key: &str,
    wts: i64,
) -> Vec<(String, String)> {
    let mut combined = String::with_capacity(img_key.len() + sub_key.len());
    combined.push_str(img_key);
    combined.push_str(sub_key);
    let mixin_key = get_mixin_key(&combined);

    let mut pairs: Vec<(String, String)> = params
        .iter()
        .filter(|(k, _)| k != "wts")
        .map(|(k, v)| (k.clone(), v.clone()))
        .collect();
    pairs.push(("wts".to_string(), wts.to_string()));
    pairs.sort_by(|a, b| a.0.cmp(&b.0));

    let mut cleaned: Vec<(String, String)> = pairs
        .into_iter()
        .map(|(k, v)| {
            let cv: String = v
                .chars()
                .filter(|&c| !matches!(c, '!' | '\'' | '(' | ')' | '*'))
                .collect();
            (k, cv)
        })
        .collect();

    let query = urlencode_pairs(&cleaned);
    let mut to_hash = String::with_capacity(query.len() + mixin_key.len());
    to_hash.push_str(&query);
    to_hash.push_str(&mixin_key);
    let w_rid = md5_hex(to_hash.as_bytes());
    cleaned.push(("w_rid".to_string(), w_rid));
    cleaned
}

pub fn validate_bvid(raw: &str) -> Result<String, String> {
    let cleaned = raw.trim();
    let bytes = cleaned.as_bytes();
    let ok = bytes.len() == 12
        && bytes[0] == b'B'
        && bytes[1] == b'V'
        && bytes[2..].iter().all(|b| b.is_ascii_alphanumeric());
    if !ok {
        return Err(format!("非法 B站 bvid: {raw:?}"));
    }
    Ok(cleaned.to_string())
}

pub fn validate_youtube_id(raw: &str) -> Result<String, String> {
    let cleaned = raw.trim();
    let bytes = cleaned.as_bytes();
    let ok = bytes.len() == 11
        && bytes
            .iter()
            .all(|b| b.is_ascii_alphanumeric() || *b == b'_' || *b == b'-');
    if !ok {
        return Err(format!("非法 YouTube video_id: {raw:?}"));
    }
    Ok(cleaned.to_string())
}

/// Howard Hinnant civil-from-days algorithm (UTC, pure integer math).
pub fn civil_from_days(z: i64) -> (i64, u32, u32) {
    let z = z + 719_468;
    let era = if z >= 0 { z } else { z - 146_096 } / 146_097;
    let doe = (z - era * 146_097) as u64; // [0, 146096]
    let yoe = (doe - doe / 1460 + doe / 36524 - doe / 146_096) / 365; // [0, 399]
    let y = yoe as i64 + era * 400;
    let doy = doe - (365 * yoe + yoe / 4 - yoe / 100); // [0, 365]
    let mp = (5 * doy + 2) / 153; // [0, 11]
    let d = doy - (153 * mp + 2) / 5 + 1; // [1, 31]
    let m = if mp < 10 { mp + 3 } else { mp - 9 }; // [1, 12]
    let y = if m <= 2 { y + 1 } else { y };
    (y, m as u32, d as u32)
}

/// Exact match to Python `email.utils.format_datetime(dt_utc, usegmt=True)`.
pub fn format_rfc1123_gmt(unix_ts: i64) -> String {
    const DAYS: [&str; 7] = ["Thu", "Fri", "Sat", "Sun", "Mon", "Tue", "Wed"];
    const MONTHS: [&str; 12] = [
        "Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec",
    ];
    let days_since_epoch = unix_ts.div_euclid(86_400);
    let secs_of_day = unix_ts.rem_euclid(86_400);
    let (year, month, day) = civil_from_days(days_since_epoch);
    let dow = days_since_epoch.rem_euclid(7) as usize;
    let hour = secs_of_day / 3_600;
    let min = (secs_of_day % 3_600) / 60;
    let sec = secs_of_day % 60;
    format!(
        "{}, {:02} {} {:04} {:02}:{:02}:{:02} GMT",
        DAYS[dow],
        day,
        MONTHS[(month - 1) as usize],
        year,
        hour,
        min,
        sec
    )
}

pub fn build_xf_signed_url(
    host: &str,
    path: &str,
    api_key: &str,
    api_secret: &str,
    unix_ts: i64,
) -> String {
    let date_str = format_rfc1123_gmt(unix_ts);
    let sig_origin = format!("host: {host}\ndate: {date_str}\nGET {path} HTTP/1.1");
    let mut mac =
        HmacSha256::new_from_slice(api_secret.as_bytes()).expect("HMAC accepts any key size");
    mac.update(sig_origin.as_bytes());
    let signature = B64_STANDARD.encode(mac.finalize().into_bytes());
    let auth_origin = format!(
        "api_key=\"{api_key}\", algorithm=\"hmac-sha256\", headers=\"host date request-line\", signature=\"{signature}\""
    );
    let auth_b64 = B64_STANDARD.encode(auth_origin.as_bytes());
    let query = urlencode_pairs(&[
        ("authorization".to_string(), auth_b64),
        ("date".to_string(), date_str),
        ("host".to_string(), host.to_string()),
    ]);
    format!("wss://{host}{path}?{query}")
}

pub fn verify_github_signature(secret: &str, body: &[u8], header: &str) -> bool {
    if secret.is_empty() || !header.starts_with("sha256=") {
        return false;
    }
    let mut mac = HmacSha256::new_from_slice(secret.as_bytes()).expect("HMAC accepts any key size");
    mac.update(body);
    let expected = format!("sha256={}", hex::encode(mac.finalize().into_bytes()));
    ct_eq(expected.as_bytes(), header.as_bytes())
}

pub fn hash_access_key(key: &str, pepper: &str) -> String {
    let mut h = Sha256::new();
    h.update(pepper.as_bytes());
    h.update(b"|");
    h.update(key.as_bytes());
    hex::encode(h.finalize())
}

pub fn verify_access_key(key: &str, stored_hash: &str, pepper: &str) -> bool {
    if key.is_empty() || stored_hash.is_empty() {
        return false;
    }
    let computed = hash_access_key(key, pepper);
    ct_eq(computed.as_bytes(), stored_hash.as_bytes())
}

pub fn hash_community_ip(ip: &str, pepper: &str) -> String {
    let mut h = Sha256::new();
    h.update(b"ip|");
    h.update(pepper.as_bytes());
    h.update(b"|");
    h.update(ip.as_bytes());
    let full = hex::encode(h.finalize());
    full[..24].to_string()
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn test_md5_rfc1321_vectors() {
        assert_eq!(md5_hex(b""), "d41d8cd98f00b204e9800998ecf8427e");
        assert_eq!(md5_hex(b"a"), "0cc175b9c0f1b6a831c399e269772661");
        assert_eq!(md5_hex(b"abc"), "900150983cd24fb0d6963f7d28e17f72");
        assert_eq!(
            md5_hex(b"message digest"),
            "f96b697d7cb7938d525a2f31aaf161d0"
        );
    }

    #[test]
    fn test_rfc1123_and_validators() {
        assert_eq!(format_rfc1123_gmt(0), "Thu, 01 Jan 1970 00:00:00 GMT");
        assert_eq!(
            format_rfc1123_gmt(1_766_900_000),
            "Sun, 28 Dec 2025 05:33:20 GMT"
        );
        assert_eq!(validate_bvid("BV1xx411c7mD").unwrap(), "BV1xx411c7mD");
        assert!(validate_bvid("AV123").is_err());
        assert_eq!(validate_youtube_id("dQw4w9WgXcQ").unwrap(), "dQw4w9WgXcQ");
        assert!(validate_youtube_id("short").is_err());
    }

    #[test]
    fn test_webhook_and_keys() {
        let sig = {
            let mut mac = HmacSha256::new_from_slice(b"sec").unwrap();
            mac.update(b"payload");
            format!("sha256={}", hex::encode(mac.finalize().into_bytes()))
        };
        assert!(verify_github_signature("sec", b"payload", &sig));
        assert!(!verify_github_signature("bad", b"payload", &sig));
        let h = hash_access_key("mykey", "pep");
        assert!(verify_access_key("mykey", &h, "pep"));
        assert!(!verify_access_key("other", &h, "pep"));
        assert_eq!(hash_community_ip("1.2.3.4", "p").len(), 24);
    }
}
