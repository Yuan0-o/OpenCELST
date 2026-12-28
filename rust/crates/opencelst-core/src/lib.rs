pub mod avatar;
pub mod brand;
pub mod cache;
pub mod captcha;
pub mod crypto;
pub mod fonts;
pub mod mail;
pub mod metrics;
pub mod pack;
pub mod pcm;
pub mod rate_limit;
pub mod risk;
pub mod signing;
pub mod text_ops;

pub const VERSION: &str = env!("CARGO_PKG_VERSION");

pub const ENABLED_MODULES: &[&str] = &[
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
    "metrics",
];
