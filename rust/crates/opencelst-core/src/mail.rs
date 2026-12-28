use crate::signing::civil_from_days;

const MONTHLY_KEYWORDS: &[&str] = &[
    "monthly_quota",
    "monthly limit",
    "monthly quota",
    "month limit",
    "month quota",
];
const MONTHLY_PAIR_WORDS: &[&str] = &["quota", "limit", "credit", "exceeded", "reached"];
const DAILY_QUOTA_KEYWORDS: &[&str] = &[
    "daily_quota",
    "daily limit",
    "daily quota",
    "quota",
    "not_enough_credits",
    "out_of_credits",
    "credit",
    "exceeded",
    "plan limit",
    "limit reached",
    "maximum number of emails",
];
const STRONG_QUOTA_KEYWORDS: &[&str] = &[
    "daily_quota",
    "daily limit",
    "daily quota",
    "quota",
    "not_enough_credits",
    "out_of_credits",
    "credit",
    "plan limit",
    "limit reached",
    "maximum number of emails",
];
const AUTH_BODY_KEYWORDS: &[&str] = &[
    "account_under_validation",
    "under validation",
    "under review",
    "unvalidated sender",
    "sender not verified",
    "sender is not valid",
    "unauthorized",
    "invalid api key",
    "api key is invalid",
    "domain is not verified",
];

/// Howard Hinnant days-from-civil algorithm (inverse of `civil_from_days`).
pub fn days_from_civil(y: i64, m: u32, d: u32) -> i64 {
    let y = if m <= 2 { y - 1 } else { y };
    let era = if y >= 0 { y } else { y - 399 } / 400;
    let yoe = (y - era * 400) as u64; // [0, 399]
    let m = m as u64;
    let d = d as u64;
    let doy = (153 * (if m > 2 { m - 3 } else { m + 9 }) + 2) / 5 + d - 1; // [0, 365]
    let doe = yoe * 365 + yoe / 4 - yoe / 100 + doy; // [0, 146096]
    era * 146_097 + doe as i64 - 719_468
}

pub fn next_utc_day_ts(now: f64) -> f64 {
    let sec = now.floor() as i64;
    let day = sec.div_euclid(86_400);
    ((day + 1) * 86_400) as f64
}

pub fn next_utc_month_ts(now: f64) -> f64 {
    let sec = now.floor() as i64;
    let day = sec.div_euclid(86_400);
    let (y, m, _d) = civil_from_days(day);
    let (ny, nm) = if m == 12 { (y + 1, 1) } else { (y, m + 1) };
    (days_from_civil(ny, nm, 1) * 86_400) as f64
}

pub fn utc_day_key(ts: f64) -> String {
    let day = (ts.floor() as i64).div_euclid(86_400);
    let (y, m, d) = civil_from_days(day);
    format!("{y:04}-{m:02}-{d:02}")
}

pub fn utc_month_key(ts: f64) -> String {
    let day = (ts.floor() as i64).div_euclid(86_400);
    let (y, m, _d) = civil_from_days(day);
    format!("{y:04}-{m:02}")
}

fn parse_retry_after(raw: &str, default_sec: i64) -> i64 {
    let trimmed = raw.trim();
    if trimmed.is_empty() {
        return default_sec;
    }
    let Ok(val) = trimmed.parse::<f64>() else {
        return default_sec;
    };
    if !val.is_finite() {
        return default_sec;
    }
    (val as i64).clamp(15, 3600)
}

/// Exact port of `server/mail_router.py::classify_http_failure`.
pub fn classify_http_failure(
    status_code: i32,
    body_text: &str,
    retry_after: &str,
    err_cd: i64,
    rate_cd: i64,
    auth_cd: i64,
    now: f64,
) -> (&'static str, f64) {
    let body = body_text.to_ascii_lowercase();
    let eff_err_cd = err_cd.max(1);
    let eff_rate_cd = rate_cd.max(1);
    let eff_auth_cd = auth_cd.max(1);

    if matches!(status_code, 400 | 402 | 429) {
        let is_monthly = MONTHLY_KEYWORDS.iter().any(|kw| body.contains(kw))
            || (body.contains("monthly") && MONTHLY_PAIR_WORDS.iter().any(|w| body.contains(w)));
        if is_monthly {
            return ("quota_monthly", next_utc_month_ts(now));
        }
    }

    if status_code == 402 {
        return ("quota_daily", next_utc_day_ts(now));
    }

    if matches!(status_code, 400 | 429) {
        let has_quota_signal = DAILY_QUOTA_KEYWORDS.iter().any(|kw| body.contains(kw));
        let has_burst_signal = body.contains("rate_limit")
            || body.contains("rate limit")
            || body.contains("too many requests");
        let has_strong_quota = STRONG_QUOTA_KEYWORDS.iter().any(|kw| body.contains(kw));
        if has_strong_quota || (has_quota_signal && !has_burst_signal) {
            return ("quota_daily", next_utc_day_ts(now));
        }
    }

    if status_code == 429 {
        let wait_sec = parse_retry_after(retry_after, eff_rate_cd);
        return ("rate_limit", now + wait_sec as f64);
    }

    if matches!(status_code, 401 | 403) || AUTH_BODY_KEYWORDS.iter().any(|kw| body.contains(kw)) {
        return ("auth", now + eff_auth_cd as f64);
    }

    ("transient", now + eff_err_cd as f64)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn test_utc_rollover_and_leap_year() {
        assert_eq!(days_from_civil(1970, 1, 1), 0);
        // 2024-02-29T12:00:00Z -> next day 2024-03-01T00:00:00Z
        let feb29 = days_from_civil(2024, 2, 29) * 86_400 + 43_200;
        let mar1 = days_from_civil(2024, 3, 1) * 86_400;
        assert_eq!(next_utc_day_ts(feb29 as f64), mar1 as f64);
        assert_eq!(utc_day_key(feb29 as f64), "2024-02-29");
        assert_eq!(next_utc_month_ts(feb29 as f64), mar1 as f64);

        // 2026-12-15 -> next month 2027-01-01
        let dec15 = days_from_civil(2026, 12, 15) * 86_400;
        let jan1 = days_from_civil(2027, 1, 1) * 86_400;
        assert_eq!(next_utc_month_ts(dec15 as f64), jan1 as f64);
        assert_eq!(utc_month_key(dec15 as f64), "2026-12");
    }

    #[test]
    fn test_classify_http_failure_tiers() {
        let now = 1_766_900_000.0;
        assert_eq!(
            classify_http_failure(429, "monthly limit exceeded", "", 120, 300, 1800, now).0,
            "quota_monthly"
        );
        assert_eq!(
            classify_http_failure(402, "payment required", "", 120, 300, 1800, now).0,
            "quota_daily"
        );
        let (k, u) = classify_http_failure(429, "rate limit exceeded", "45", 120, 300, 1800, now);
        assert_eq!(k, "rate_limit");
        assert_eq!(u, now + 45.0);
        assert_eq!(
            classify_http_failure(401, "bad key", "", 120, 300, 1800, now).0,
            "auth"
        );
        assert_eq!(
            classify_http_failure(503, "unavailable", "", 120, 300, 1800, now).0,
            "transient"
        );
    }
}
