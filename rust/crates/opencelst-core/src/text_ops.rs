use std::collections::HashSet;

const QUOTA_PATTERNS: &[&str] = &[
    "resource_exhausted",
    "quota",
    "rate limit",
    "rate_limit",
    "ratelimit",
    "too many requests",
    "exceeded your current quota",
    "limit exceeded",
    "insufficient_quota",
];

const MODEL_API_OFF_PATTERNS: &[&str] = &[
    "model_api_off",
    "switched-off",
    "turned off right now",
];

const MODEL_UNAVAILABLE_PATTERNS: &[&str] = &[
    "payment_required",
    "insufficient_balance",
    "model_off",
    "model_not_found",
    "model not found",
    "does not exist",
    "no such model",
    "model_region_restricted",
];

const INTERNAL_SCOPES: &[&str] = &[
    "test", "tests", "ci", "lint", "deps", "build", "docs", "chore", "style", "tools",
];
const DROP_TYPES: &[&str] = &["test", "ci", "chore", "build", "style", "docs", "revert"];
const REFACTOR_VISIBLE_SCOPES: &[&str] = &[
    "ui", "ux", "app", "partA", "parta", "partb", "partc", "eval",
];

fn is_word_byte(b: u8) -> bool {
    b.is_ascii_alphanumeric() || b == b'_'
}

fn is_secret_char(b: u8) -> bool {
    b.is_ascii_alphanumeric() || b == b'-' || b == b'_'
}

fn redact_prefix_tokens(s: &str, prefix: &str, min_tail: usize) -> String {
    let bytes = s.as_bytes();
    let pbytes = prefix.as_bytes();
    let mut out = String::with_capacity(s.len());
    let mut i = 0usize;
    while i < bytes.len() {
        let boundary_ok = i == 0 || !is_word_byte(bytes[i - 1]);
        if boundary_ok && bytes[i..].starts_with(pbytes) {
            let mut j = i + pbytes.len();
            while j < bytes.len() && is_secret_char(bytes[j]) {
                j += 1;
            }
            if j - (i + pbytes.len()) >= min_tail {
                out.push_str("***");
                i = j;
                continue;
            }
        }
        let ch = s[i..].chars().next().unwrap();
        out.push(ch);
        i += ch.len_utf8();
    }
    out
}

fn redact_bearer(s: &str) -> String {
    let mut out = String::with_capacity(s.len());
    let bytes = s.as_bytes();
    let mut i = 0usize;
    while i < bytes.len() {
        if i + 7 <= bytes.len() && bytes[i..i + 6].eq_ignore_ascii_case(b"bearer") && bytes[i + 6].is_ascii_whitespace() {
            let mut j = i + 6;
            while j < bytes.len() && bytes[j].is_ascii_whitespace() {
                j += 1;
            }
            let mut k = j;
            while k < bytes.len()
                && !bytes[k].is_ascii_whitespace()
                && !matches!(bytes[k], b'"' | b'\'' | b',' | b';')
            {
                k += 1;
            }
            if k > j {
                out.push_str("Bearer ***");
                i = k;
                continue;
            }
        }
        let ch = s[i..].chars().next().unwrap();
        out.push(ch);
        i += ch.len_utf8();
    }
    out
}

fn redact_query_secrets(s: &str) -> String {
    const KEYS: &[&str] = &[
        "key=",
        "api_key=",
        "token=",
        "access_token=",
        "authorization=",
        "signature=",
    ];
    let mut out = String::with_capacity(s.len());
    let bytes = s.as_bytes();
    let mut i = 0usize;
    while i < bytes.len() {
        let is_delim = bytes[i] == b'?' || bytes[i] == b'&';
        let is_bare_start = i == 0 || !is_word_byte(bytes[i - 1]);
        if is_delim || is_bare_start {
            let key_off = usize::from(is_delim);
            let rest = &bytes[i + key_off..];
            let mut matched: Option<usize> = None;
            for key in KEYS {
                let kb = key.as_bytes();
                if rest.len() >= kb.len() && rest[..kb.len()].eq_ignore_ascii_case(kb) {
                    matched = Some(kb.len());
                    break;
                }
            }
            if let Some(klen) = matched {
                let val_start = i + key_off + klen;
                let mut val_end = val_start;
                while val_end < bytes.len()
                    && !bytes[val_end].is_ascii_whitespace()
                    && !matches!(bytes[val_end], b'&' | b'"' | b'\'')
                {
                    val_end += 1;
                }
                if val_end > val_start {
                    out.push_str(&s[i..val_start]);
                    out.push_str("***");
                    i = val_end;
                    continue;
                }
            }
        }
        let ch = s[i..].chars().next().unwrap();
        out.push(ch);
        i += ch.len_utf8();
    }
    out
}

pub fn sanitize_error_text(
    text: &str,
    secrets: &[String],
    max_len: usize,
    collapse_ws: bool,
) -> String {
    let mut out = text.to_string();
    for secret in secrets {
        if !secret.is_empty() {
            out = out.replace(secret.as_str(), "***");
        }
    }
    out = redact_prefix_tokens(&out, "AIza", 10);
    out = redact_prefix_tokens(&out, "ak-", 8);
    out = redact_prefix_tokens(&out, "coa_", 8);
    out = redact_prefix_tokens(&out, "sk-", 8);
    out = redact_bearer(&out);
    out = redact_query_secrets(&out);

    if collapse_ws {
        let mut collapsed = String::with_capacity(out.len());
        let mut prev_ws = true;
        for ch in out.chars() {
            if ch.is_whitespace() {
                if !prev_ws {
                    collapsed.push(' ');
                    prev_ws = true;
                }
            } else {
                collapsed.push(ch);
                prev_ws = false;
            }
        }
        out = collapsed.trim_end().to_string();
    } else {
        out = out.trim().to_string();
    }

    if max_len > 3 && out.chars().count() > max_len {
        let truncated: String = out.chars().take(max_len - 3).collect();
        return format!("{truncated}...");
    }
    out
}

fn find_ascii_ci(hay: &str, needle: &str, from: usize) -> Option<usize> {
    let h = hay.as_bytes();
    let n = needle.as_bytes();
    if n.is_empty() || from + n.len() > h.len() {
        return None;
    }
    for i in from..=(h.len() - n.len()) {
        if h[i..i + n.len()].eq_ignore_ascii_case(n) {
            return Some(i);
        }
    }
    None
}

/// Remove `<think>...</think>` and unclosed `<think>...(?=\{|$)` blocks (case-insensitive).
pub fn strip_thinking_tags(text: &str) -> String {
    let mut out = String::with_capacity(text.len());
    let mut i = 0usize;
    while let Some(open) = find_ascii_ci(text, "<think>", i) {
        out.push_str(&text[i..open]);
        let body_start = open + 7;
        if let Some(close) = find_ascii_ci(text, "</think>", body_start) {
            i = close + 8;
        } else if let Some(brace_rel) = text[body_start..].find('{') {
            i = body_start + brace_rel;
        } else {
            return out;
        }
    }
    out.push_str(&text[i..]);
    out
}

fn next_non_ws(bytes: &[u8], mut i: usize) -> (Option<u8>, usize) {
    while i < bytes.len() && bytes[i].is_ascii_whitespace() {
        i += 1;
    }
    if i < bytes.len() {
        (Some(bytes[i]), i)
    } else {
        (None, bytes.len())
    }
}

/// Exact port of `tools/ai_paper_generator.py::_repair_unescaped_quotes`.
fn repair_unescaped_quotes(text: &str) -> String {
    let bytes = text.as_bytes();
    let mut out = String::with_capacity(text.len() + 16);
    let mut in_string = false;
    let mut escaped = false;
    let mut i = 0usize;
    while i < bytes.len() {
        let ch = text[i..].chars().next().unwrap();
        let ch_len = ch.len_utf8();
        if !in_string {
            out.push(ch);
            if ch == '"' {
                in_string = true;
                escaped = false;
            }
            i += ch_len;
            continue;
        }
        if escaped {
            out.push(ch);
            escaped = false;
            i += ch_len;
            continue;
        }
        if ch == '\\' {
            out.push(ch);
            escaped = true;
            i += ch_len;
            continue;
        }
        if ch != '"' {
            out.push(ch);
            i += ch_len;
            continue;
        }
        let (nxt, nxt_idx) = next_non_ws(bytes, i + 1);
        match nxt {
            None | Some(b']') | Some(b'}') | Some(b':') => {
                out.push('"');
                in_string = false;
            }
            Some(b',') => {
                let (after_comma, after_idx) = next_non_ws(bytes, nxt_idx + 1);
                let tail = &bytes[after_idx..];
                let is_lit = ["true", "false", "null"].iter().any(|lit| {
                    let lb = lit.as_bytes();
                    tail.starts_with(lb)
                        && (tail.len() == lb.len()
                            || matches!(
                                tail[lb.len()],
                                b' ' | b'\t' | b'\r' | b'\n' | b',' | b'}' | b']'
                            ))
                });
                if matches!(
                    after_comma,
                    Some(b'"') | Some(b'{') | Some(b'[') | Some(b'-') | Some(b'}') | Some(b']')
                ) || after_comma.map_or(false, |b| b.is_ascii_digit())
                    || is_lit
                {
                    out.push('"');
                    in_string = false;
                } else {
                    out.push_str("\\\"");
                }
            }
            _ => {
                out.push_str("\\\"");
            }
        }
        i += ch_len;
    }
    out
}

fn escape_raw_controls_in_strings(s: &str) -> String {
    let mut out = String::with_capacity(s.len());
    let mut in_string = false;
    let mut escaped = false;
    for ch in s.chars() {
        if !in_string {
            out.push(ch);
            if ch == '"' {
                in_string = true;
                escaped = false;
            }
            continue;
        }
        if escaped {
            out.push(ch);
            escaped = false;
            continue;
        }
        if ch == '\\' {
            out.push(ch);
            escaped = true;
            continue;
        }
        if ch == '"' {
            out.push(ch);
            in_string = false;
            continue;
        }
        match ch {
            '\n' => out.push_str("\\n"),
            '\r' => out.push_str("\\r"),
            '\t' => out.push_str("\\t"),
            c if (c as u32) < 0x20 => out.push_str(&format!("\\u{:04x}", c as u32)),
            c => out.push(c),
        }
    }
    out
}

fn strip_markdown_fence(text: &str) -> &str {
    let mut s = text.trim();
    if let Some(after) = s.strip_prefix("```") {
        let after_lang = if after.len() >= 4 && after[..4].eq_ignore_ascii_case("json") {
            &after[4..]
        } else {
            after
        };
        s = after_lang.trim_start();
    }
    if let Some(before) = s.strip_suffix("```") {
        s = before.trim_end();
    }
    s
}

/// Strip `<think>`, markdown fences, extract `{...}`, repair unescaped quotes, and validate JSON.
pub fn extract_json_str(raw: &str) -> Result<String, String> {
    let stripped = strip_thinking_tags(raw);
    let fenced = strip_markdown_fence(&stripped);
    let Some(start) = fenced.find('{') else {
        return Err("模型输出中找不到 JSON 对象".to_string());
    };
    let Some(end) = fenced.rfind('}') else {
        return Err("模型输出中找不到 JSON 对象".to_string());
    };
    if end <= start {
        return Err("模型输出中找不到 JSON 对象".to_string());
    }
    let candidate = &fenced[start..=end];
    if serde_json::from_str::<serde_json::Value>(candidate).is_ok() {
        return Ok(candidate.to_string());
    }
    let ctrl_escaped = escape_raw_controls_in_strings(candidate);
    if serde_json::from_str::<serde_json::Value>(&ctrl_escaped).is_ok() {
        return Ok(ctrl_escaped);
    }
    let repaired = repair_unescaped_quotes(candidate);
    if repaired != candidate {
        if serde_json::from_str::<serde_json::Value>(&repaired).is_ok() {
            return Ok(repaired);
        }
        let rep_ctrl = escape_raw_controls_in_strings(&repaired);
        if serde_json::from_str::<serde_json::Value>(&rep_ctrl).is_ok() {
            return Ok(rep_ctrl);
        }
    }
    Err("JSON 解析失败".to_string())
}

pub fn is_quota_error(status_code: Option<i32>, body: &str) -> bool {
    if status_code == Some(429) {
        return true;
    }
    let lower = body.to_ascii_lowercase();
    QUOTA_PATTERNS.iter().any(|p| lower.contains(p))
}

pub fn is_model_api_off_error(
    _status_code: Option<i32>,
    body: &str,
    headers: &[(String, String)],
) -> bool {
    for (k, v) in headers {
        if k.to_ascii_lowercase().ends_with("-model-api")
            && v.to_ascii_lowercase().contains("switched-off")
        {
            return true;
        }
    }
    let lower = body.to_ascii_lowercase();
    MODEL_API_OFF_PATTERNS.iter().any(|p| lower.contains(p))
}

pub fn is_model_unavailable_error(status_code: Option<i32>, body: &str) -> bool {
    if matches!(status_code, Some(402) | Some(404)) {
        return true;
    }
    let lower = body.to_ascii_lowercase();
    MODEL_UNAVAILABLE_PATTERNS.iter().any(|p| lower.contains(p))
}

fn starts_with_ci(s: &str, prefix: &str) -> bool {
    s.len() >= prefix.len() && s.as_bytes()[..prefix.len()].eq_ignore_ascii_case(prefix.as_bytes())
}

fn is_word_boundary_after(s: &str, pos: usize) -> bool {
    if pos >= s.len() {
        return true;
    }
    let b = s.as_bytes()[pos];
    !is_word_byte(b)
}

/// Exact port of `server/community_core.py::parse_conventional`.
pub fn parse_conventional(message: &str) -> Option<(String, Vec<String>, bool, String)> {
    let trimmed = message.trim();
    if trimmed.is_empty() {
        return None;
    }
    let first = trimmed.lines().next()?.trim();
    if first.is_empty() {
        return None;
    }
    for prefix in [
        "merge pull request",
        "merge branch",
        "merge remote-tracking branch",
    ] {
        if starts_with_ci(first, prefix) && is_word_boundary_after(first, prefix.len()) {
            return None;
        }
    }
    if starts_with_ci(first, "revert") && is_word_boundary_after(first, 6) {
        return None;
    }

    let bytes = first.as_bytes();
    let mut pos = 0usize;
    while pos < bytes.len() && bytes[pos].is_ascii_alphabetic() {
        pos += 1;
    }
    if pos == 0 {
        return None;
    }
    let commit_type = first[..pos].to_ascii_lowercase();

    let mut scopes = Vec::new();
    if pos < bytes.len() && bytes[pos] == b'(' {
        let close_rel = first[pos + 1..].find(')')?;
        let scope_str = &first[pos + 1..pos + 1 + close_rel];
        for s in scope_str.split(',') {
            let clean = s.trim().to_ascii_lowercase();
            if !clean.is_empty() {
                scopes.push(clean);
            }
        }
        pos = pos + 1 + close_rel + 1;
    }

    let breaking = if pos < bytes.len() && bytes[pos] == b'!' {
        pos += 1;
        true
    } else {
        false
    };

    if pos >= bytes.len() || bytes[pos] != b':' {
        return None;
    }
    pos += 1;
    if pos >= bytes.len() || !bytes[pos].is_ascii_whitespace() {
        return None;
    }
    let subject = first[pos..].trim().to_string();
    if subject.is_empty() {
        return None;
    }
    Some((commit_type, scopes, breaking, subject))
}

/// Exact port of `server/community_core.py::classify_commit`.
pub fn classify_commit(message: &str) -> Option<(String, Vec<String>, String, bool)> {
    let (t, scopes, breaking, subject) = parse_conventional(message)?;
    if DROP_TYPES.contains(&t.as_str()) {
        return None;
    }
    if !scopes.is_empty() && scopes.iter().all(|s| INTERNAL_SCOPES.contains(&s.as_str())) {
        return None;
    }
    let mut cat = match t.as_str() {
        "feat" => "feature",
        "fix" => "fix",
        "perf" => "improve",
        "refactor" => {
            if scopes.is_empty()
                || !scopes
                    .iter()
                    .any(|s| REFACTOR_VISIBLE_SCOPES.contains(&s.as_str()))
            {
                return None;
            }
            "improve"
        }
        _ => return None,
    };
    if scopes.iter().any(|s| s == "papers" || s == "paper") {
        cat = "papers";
    }
    Some((cat.to_string(), scopes, subject, breaking))
}

#[inline]
fn is_ticket_char(b: u8) -> bool {
    matches!(b, b'A'..=b'H' | b'J' | b'K' | b'M' | b'N' | b'P'..=b'Z' | b'2'..=b'9')
}

#[inline]
fn is_ticket_boundary(b: u8) -> bool {
    b.is_ascii_uppercase() || b.is_ascii_digit() || b == b'-'
}

/// Extract deduplicated order-preserving `OC-XXXXXXXX` ticket IDs.
pub fn extract_ticket_ids(text: &str) -> Vec<String> {
    let bytes = text.as_bytes();
    let mut out = Vec::new();
    let mut seen = HashSet::new();
    let mut i = 0usize;
    while i + 11 <= bytes.len() {
        if &bytes[i..i + 3] == b"OC-" {
            let left_ok = i == 0 || !is_ticket_boundary(bytes[i - 1]);
            let right_ok = i + 11 == bytes.len() || !is_ticket_boundary(bytes[i + 11]);
            if left_ok && right_ok && bytes[i + 3..i + 11].iter().all(|&b| is_ticket_char(b)) {
                let id = std::str::from_utf8(&bytes[i..i + 11]).unwrap().to_string();
                if seen.insert(id.clone()) {
                    out.push(id);
                }
                i += 11;
                continue;
            }
        }
        i += 1;
    }
    out
}

/// Exact port of `server/community_core.py::neutralize_markdown`.
pub fn neutralize_markdown(text: &str) -> String {
    let mut s = String::with_capacity(text.len() + 16);
    for ch in text.chars() {
        match ch {
            '<' => s.push_str("&lt;"),
            '>' => s.push_str("&gt;"),
            c => s.push(c),
        }
    }
    let bytes = s.as_bytes();
    let mut out = String::with_capacity(s.len() + 16);
    let mut i = 0usize;
    while i < bytes.len() {
        let b = bytes[i];
        if b == b'@'
            && i + 1 < bytes.len()
            && (bytes[i + 1].is_ascii_alphanumeric() || bytes[i + 1] == b'-')
        {
            out.push('@');
            out.push('\u{200b}');
            i += 1;
            continue;
        }
        if b == b'#'
            && i + 1 < bytes.len()
            && bytes[i + 1].is_ascii_digit()
            && (i == 0 || (bytes[i - 1] != b'&' && !is_word_byte(bytes[i - 1])))
        {
            out.push('#');
            out.push('\u{200b}');
            i += 1;
            continue;
        }
        if i + 4 <= bytes.len()
            && bytes[i..i + 3].eq_ignore_ascii_case(b"gh-")
            && bytes[i + 3].is_ascii_digit()
            && (i == 0 || !is_word_byte(bytes[i - 1]))
        {
            out.push_str(&s[i..i + 2]);
            out.push('\u{200b}');
            out.push(bytes[i + 2] as char);
            i += 3;
            continue;
        }
        let ch = s[i..].chars().next().unwrap();
        out.push(ch);
        i += ch.len_utf8();
    }
    out
}

fn find_digits_after(s: &str, needle: &str) -> Option<String> {
    let idx = s.find(needle)?;
    let start = idx + needle.len();
    let bytes = s.as_bytes();
    let mut end = start;
    while end < bytes.len() && bytes[end].is_ascii_digit() {
        end += 1;
    }
    if end > start {
        Some(s[start..end].to_string())
    } else {
        None
    }
}

fn parse_major(v: &str) -> Option<i32> {
    let trimmed = v.trim_start();
    let end = trimmed
        .bytes()
        .take_while(|b| b.is_ascii_digit())
        .count();
    if end == 0 {
        None
    } else {
        trimmed[..end].parse().ok()
    }
}

/// Exact port of `server/community_core.py::summarize_user_agent`.
pub fn summarize_user_agent(ua: &str, platform: &str, platform_version: &str, model: &str) -> String {
    let plat = platform.trim().trim_matches('"').trim();
    let pv = parse_major(platform_version.trim().trim_matches('"').trim());
    let mdl = model.trim().trim_matches('"').trim();

    let mut os_name = String::new();
    let android_ver = find_digits_after(ua, "Android ");
    if plat == "Android" || ua.contains("Android") {
        let frozen = ua.contains("Android 10; K;") || ua.contains("Android 10; K)");
        if let Some(p) = pv.filter(|&x| x != 0) {
            os_name = format!("Android {p}");
        } else if let Some(av) = android_ver.filter(|_| !frozen) {
            os_name = format!("Android {av}");
        } else {
            os_name = if frozen { "Android 10+" } else { "Android" }.to_string();
        }
        if !mdl.is_empty() && mdl != "K" {
            let short_m: String = mdl.chars().take(40).collect();
            os_name.push_str(&format!(" ({short_m})"));
        }
    } else if ua.contains("iPhone") || ua.contains("iPad") || ua.contains("iPod") {
        if let Some(v) = find_digits_after(ua, "OS ") {
            os_name = format!("iOS {v}");
        } else {
            os_name = "iOS".to_string();
        }
    } else if plat == "Windows" || ua.contains("Windows") {
        os_name = match pv {
            Some(p) if p >= 13 => "Windows 11".to_string(),
            Some(p) if p != 0 => "Windows 10".to_string(),
            _ => "Windows".to_string(),
        };
    } else if plat.eq_ignore_ascii_case("macos") || ua.contains("Mac OS X") || ua.contains("Macintosh") {
        os_name = match pv {
            Some(p) if p != 0 && p != 10 => format!("MacOS {p}"),
            _ => "MacOS".to_string(),
        };
    } else if plat == "Chrome OS" || ua.contains("CrOS") {
        os_name = "ChromeOS".to_string();
    } else if plat == "Linux" || ua.contains("Linux") {
        os_name = "Linux".to_string();
    }

    let mut browser = String::new();
    for (name, pat) in [
        ("Edge", "Edg/"),
        ("微信", "MicroMessenger/"),
        ("QQ", "QQ/"),
        ("Firefox", "Firefox/"),
        ("Chrome", "Chrome/"),
    ] {
        if let Some(ver) = find_digits_after(ua, pat) {
            browser = format!("{name} {ver}");
            break;
        }
    }
    if browser.is_empty() {
        if let Some(idx) = ua.find("Version/") {
            let start = idx + 8;
            let bytes = ua.as_bytes();
            let mut end = start;
            while end < bytes.len() && bytes[end].is_ascii_digit() {
                end += 1;
            }
            if end > start && ua[end..].contains("Safari") {
                browser = format!("Safari {}", &ua[start..end]);
            }
        }
    }

    let joined = match (os_name.is_empty(), browser.is_empty()) {
        (false, false) => format!("{os_name} · {browser}"),
        (false, true) => os_name,
        (true, false) => browser,
        (true, true) => String::new(),
    };
    joined.chars().take(120).collect()
}

/// Counts English words matching `[A-Za-z]+(?:['-][A-Za-z]+)*`.
pub fn count_english_words(text: &str) -> usize {
    let bytes = text.as_bytes();
    let mut count = 0usize;
    let mut i = 0usize;
    while i < bytes.len() {
        if bytes[i].is_ascii_alphabetic() {
            count += 1;
            while i < bytes.len() && bytes[i].is_ascii_alphabetic() {
                i += 1;
            }
            while i + 1 < bytes.len()
                && (bytes[i] == b'\'' || bytes[i] == b'-')
                && bytes[i + 1].is_ascii_alphabetic()
            {
                i += 1;
                while i < bytes.len() && bytes[i].is_ascii_alphabetic() {
                    i += 1;
                }
            }
        } else {
            i += 1;
        }
    }
    count
}

pub fn parse_dialogue_lines(transcript: &str) -> Vec<(String, String)> {
    let mut out = Vec::new();
    for raw_line in transcript.lines() {
        let trimmed = raw_line.trim();
        let Some((tag_part, rest)) = trimmed
            .split_once(':')
            .or_else(|| trimmed.split_once('：'))
        else {
            continue;
        };
        let tag = tag_part.trim().to_ascii_lowercase();
        let speaker = match tag.as_str() {
            "m" | "man" | "male" | "boy" => "M",
            "w" | "f" | "woman" | "female" | "girl" => "F",
            _ => continue,
        };
        let text = rest.trim();
        if !text.is_empty() {
            out.push((speaker.to_string(), text.to_string()));
        }
    }
    out
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn test_sanitize_and_think_and_json() {
        let dirty = "err Bearer secret123 key=abc&token=xyz sk-1234567890 AIzaSy1234567890";
        let clean = sanitize_error_text(dirty, &["custom-pw".to_string()], 300, true);
        assert!(!clean.contains("secret123"));
        assert!(!clean.contains("abc"));
        assert!(!clean.contains("xyz"));
        assert!(!clean.contains("sk-1234567890"));
        assert!(!clean.contains("AIzaSy1234567890"));

        let raw = "<think>reasoning</think>```json\n{\"a\": \"say \"hi\" now\", \"b\": 1}\n```";
        let extracted = extract_json_str(raw).unwrap();
        let v: serde_json::Value = serde_json::from_str(&extracted).unwrap();
        assert_eq!(v["b"], 1);
    }

    #[test]
    fn test_commits_tickets_markdown_ua() {
        assert_eq!(
            classify_commit("feat(papers): add 2026-D"),
            Some(("papers".to_string(), vec!["papers".to_string()], "add 2026-D".to_string(), false))
        );
        assert_eq!(classify_commit("chore(ci): bump"), None);
        assert_eq!(
            extract_ticket_ids("see OC-ABCD2345 and OC-ABCD2345 plus XOC-ABCD2345"),
            vec!["OC-ABCD2345".to_string()]
        );
        assert_eq!(
            neutralize_markdown("hi @alice #12 gh-3 <b>"),
            "hi @\u{200b}alice #\u{200b}12 gh\u{200b}-3 &lt;b&gt;"
        );
        assert_eq!(
            summarize_user_agent(
                "Mozilla/5.0 (Linux; Android 10; K) Chrome/131.0.0.0",
                "Android",
                "15.0.0",
                "Pixel 9"
            ),
            "Android 15 (Pixel 9) · Chrome 131"
        );
        assert_eq!(count_english_words("Tom's well-known book, 2026!"), 3);
    }
}
