use std::sync::atomic::{AtomicU64, Ordering};
use std::time::Instant;

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
#[repr(usize)]
pub enum ModuleId {
    Pcm = 0,
    Crypto = 1,
    Avatar = 2,
    RateLimit = 3,
    Pack = 4,
    Fonts = 5,
    Captcha = 6,
    Risk = 7,
    Signing = 8,
    TextOps = 9,
    Cache = 10,
    Mail = 11,
    Brand = 12,
}

const MODULE_COUNT: usize = 13;

const MODULE_NAMES: [&str; MODULE_COUNT] = [
    "pcm",
    "crypto",
    "avatar",
    "rate_limit",
    "pack",
    "fonts",
    "captcha",
    "risk",
    "signing",
    "text_ops",
    "cache",
    "mail",
    "brand",
];

#[allow(clippy::declare_interior_mutable_const)]
const ZERO: AtomicU64 = AtomicU64::new(0);

static CALLS: [AtomicU64; MODULE_COUNT] = [ZERO; MODULE_COUNT];
static TOTAL_NS: [AtomicU64; MODULE_COUNT] = [ZERO; MODULE_COUNT];

/// RAII timer that records call count and cumulative duration on drop using relaxed atomics.
pub struct ScopedTimer {
    id: ModuleId,
    start: Instant,
}

impl ScopedTimer {
    #[inline]
    pub fn start(id: ModuleId) -> Self {
        Self {
            id,
            start: Instant::now(),
        }
    }
}

impl Drop for ScopedTimer {
    #[inline]
    fn drop(&mut self) {
        let idx = self.id as usize;
        let elapsed = self.start.elapsed().as_nanos() as u64;
        CALLS[idx].fetch_add(1, Ordering::Relaxed);
        TOTAL_NS[idx].fetch_add(elapsed, Ordering::Relaxed);
    }
}

/// Returns `(module_name, calls, total_ns)` for every instrumented module.
pub fn snapshot() -> Vec<(&'static str, u64, u64)> {
    let mut out = Vec::with_capacity(MODULE_COUNT);
    for (idx, &name) in MODULE_NAMES.iter().enumerate() {
        out.push((
            name,
            CALLS[idx].load(Ordering::Relaxed),
            TOTAL_NS[idx].load(Ordering::Relaxed),
        ));
    }
    out
}

/// Returns `(os, arch)` compile-time target metadata.
pub fn arch_info() -> (&'static str, &'static str) {
    (std::env::consts::OS, std::env::consts::ARCH)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn test_scoped_timer_records() {
        let before = snapshot()
            .into_iter()
            .find(|(n, _, _)| *n == "signing")
            .unwrap()
            .1;
        {
            let _t = ScopedTimer::start(ModuleId::Signing);
            let _ = std::hint::black_box(42u64.wrapping_mul(7));
        }
        let after = snapshot()
            .into_iter()
            .find(|(n, _, _)| *n == "signing")
            .unwrap()
            .1;
        assert!(after >= before + 1);
        let (os, arch) = arch_info();
        assert!(!os.is_empty());
        assert!(!arch.is_empty());
    }
}
