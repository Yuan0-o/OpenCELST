use std::sync::Mutex;

use argon2::password_hash::{PasswordHash, PasswordHasher, PasswordVerifier, SaltString};
use argon2::{Algorithm, Argon2, Params, Version};
use hmac::{Hmac, Mac};
use rand_core::{OsRng, RngCore};
use sha2::{Digest, Sha256};

type HmacSha256 = Hmac<Sha256>;

/// Serializes Argon2id hashing/verification so peak RAM stays strictly bounded to 19 MiB on 1C1G VPS.
static HASH_MUTEX: Mutex<()> = Mutex::new(());

fn build_argon2() -> Result<Argon2<'static>, String> {
    let params = Params::new(19456, 2, 1, Some(32)).map_err(|e| format!("Argon2 params error: {e}"))?;
    Ok(Argon2::new(Algorithm::Argon2id, Version::V0x13, params))
}

/// Hash password with OWASP Argon2id tuned for 1C1G VPS (19 MiB, t=2, p=1, 32B hash, 16B salt).
pub fn hash_password(password: &str) -> Result<String, String> {
    let _guard = HASH_MUTEX.lock().unwrap_or_else(|e| e.into_inner());
    let argon2 = build_argon2()?;
    let mut salt_bytes = [0u8; 16];
    OsRng.fill_bytes(&mut salt_bytes);
    let salt = SaltString::encode_b64(&salt_bytes).map_err(|e| format!("Salt encode error: {e}"))?;
    let hash = argon2
        .hash_password(password.as_bytes(), &salt)
        .map_err(|e| format!("Argon2 hash error: {e}"))?;
    Ok(hash.to_string())
}

/// Verify an Argon2 PHC password hash strictly serialized under HASH_MUTEX.
pub fn verify_argon2_password(password: &str, stored_hash: &str) -> bool {
    if password.is_empty() || !stored_hash.starts_with("$argon2") {
        return false;
    }
    let _guard = HASH_MUTEX.lock().unwrap_or_else(|e| e.into_inner());
    let parsed = match PasswordHash::new(stored_hash) {
        Ok(h) => h,
        Err(_) => return false,
    };
    Argon2::default()
        .verify_password(password.as_bytes(), &parsed)
        .is_ok()
}

/// Count leading zero bits in a digest slice.
#[inline]
pub fn leading_zero_bits(digest: &[u8]) -> u32 {
    let mut count = 0u32;
    for &b in digest {
        if b == 0 {
            count += 8;
        } else {
            count += b.leading_zeros();
            break;
        }
    }
    count
}

#[inline]
fn fmt_u64_stack(mut val: u64, buf: &mut [u8; 24]) -> &[u8] {
    let mut pos = buf.len();
    if val == 0 {
        pos -= 1;
        buf[pos] = b'0';
        return &buf[pos..];
    }
    while val > 0 {
        pos -= 1;
        buf[pos] = b'0' + (val % 10) as u8;
        val /= 10;
    }
    &buf[pos..]
}

/// Zero-heap-allocation Proof-of-Work solver matching `server/auth_core.py::solve_challenge`.
pub fn solve_challenge(challenge: &str, difficulty: u32) -> String {
    let mut base = Sha256::new();
    base.update(challenge.as_bytes());
    base.update(b":");

    let mut nonce: u64 = 0;
    let mut buf = [0u8; 24];
    loop {
        let mut h = base.clone();
        h.update(fmt_u64_stack(nonce, &mut buf));
        let digest = h.finalize();
        if leading_zero_bits(&digest) >= difficulty {
            return nonce.to_string();
        }
        nonce += 1;
    }
}

/// Verify HMAC signature, TTL window, and SHA-256 PoW difficulty.
/// Returns `Some(exp_ts)` if valid (for caller replay guard), else `None`.
pub fn verify_challenge_core(
    secret: &str,
    token: &str,
    nonce: &str,
    max_age: i64,
    current_ts: i64,
) -> Option<i64> {
    if token.is_empty() || nonce.is_empty() || nonce.len() > 64 {
        return None;
    }
    let mut parts = token.split('.');
    let ts_s = parts.next()?;
    let diff_s = parts.next()?;
    let rand = parts.next()?;
    let sig = parts.next()?;
    if parts.next().is_some() {
        return None;
    }

    let ts: i64 = ts_s.parse().ok()?;
    let diff: u32 = diff_s.parse().ok()?;
    if !(8..=24).contains(&diff) {
        return None;
    }
    if ts > current_ts + 30 || current_ts - ts > max_age {
        return None;
    }

    let key = if secret.is_empty() { "oc-pow" } else { secret };
    let payload = format!("{ts}.{diff}.{rand}");
    let mut mac = HmacSha256::new_from_slice(key.as_bytes()).ok()?;
    mac.update(payload.as_bytes());
    let expected_full = hex::encode(mac.finalize().into_bytes());
    let expected_sig = &expected_full[..32];

    // Constant-time compare on signature bytes.
    if !ct_eq(expected_sig.as_bytes(), sig.as_bytes()) {
        return None;
    }

    let mut hasher = Sha256::new();
    hasher.update(token.as_bytes());
    hasher.update(b":");
    hasher.update(nonce.as_bytes());
    let digest = hasher.finalize();
    if leading_zero_bits(&digest) < diff {
        return None;
    }
    Some(ts + max_age)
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

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn test_argon2id_roundtrip() {
        let h = hash_password("MyStr0ng!Pass").unwrap();
        assert!(h.starts_with("$argon2id$v=19$m=19456,t=2,p=1$"));
        assert!(verify_argon2_password("MyStr0ng!Pass", &h));
        assert!(!verify_argon2_password("WrongPass", &h));
        assert!(!verify_argon2_password("MyStr0ng!Pass", "scrypt$16384$8$1$x$y"));
    }

    #[test]
    fn test_pow_solve_and_verify() {
        let ts = 1_700_000_000i64;
        let diff = 12u32;
        let rand = "0123456789abcdef";
        let secret = "test-secret";
        let payload = format!("{ts}.{diff}.{rand}");
        let mut mac = HmacSha256::new_from_slice(secret.as_bytes()).unwrap();
        mac.update(payload.as_bytes());
        let sig = &hex::encode(mac.finalize().into_bytes())[..32];
        let token = format!("{payload}.{sig}");

        let nonce = solve_challenge(&token, diff);
        assert_eq!(verify_challenge_core(secret, &token, &nonce, 300, ts + 10), Some(ts + 300));
        assert_eq!(verify_challenge_core(secret, &token, &nonce, 300, ts + 301), None);
        assert_eq!(verify_challenge_core("wrong", &token, &nonce, 300, ts + 10), None);
    }

    #[test]
    fn test_leading_zero_bits() {
        assert_eq!(leading_zero_bits(&[0x00, 0x00, 0x0F]), 20);
        assert_eq!(leading_zero_bits(&[0x80, 0x00]), 0);
        assert_eq!(leading_zero_bits(&[0x00, 0x01]), 15);
    }
}
