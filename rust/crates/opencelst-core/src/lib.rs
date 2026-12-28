pub mod avatar;
pub mod crypto;
pub mod fonts;
pub mod pack;
pub mod pcm;
pub mod rate_limit;

pub const VERSION: &str = env!("CARGO_PKG_VERSION");

pub const ENABLED_MODULES: &[&str] = &["pcm", "crypto", "avatar", "rate_limit", "pack", "fonts"];
