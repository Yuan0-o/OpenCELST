use std::collections::{HashMap, HashSet, VecDeque};
use std::fs;
use std::net::IpAddr;
use std::path::Path;
use std::sync::Mutex;
use std::time::SystemTime;

use crate::captcha::normalize_purpose;

const DEFAULT_RISK_ASNS: &[&str] = &[
    "14061", "20473", "63949", "16276", "24940", "16509", "14618", "15169", "396982", "8075",
    "31898", "9009", "13335", "202425", "45102", "37963", "132203",
];

const BOT_UA_NEEDLES: &[&str] = &[
    "curl/",
    "python-requests",
    "python-urllib",
    "go-http-client",
    "scrapy",
    "headlesschrome",
    "phantomjs",
    "selenium",
    "playwright",
    "wget/",
    "httpie",
    "aiohttp/",
    "libwww-perl",
];

fn reason_label(reason: &str) -> &'static str {
    match reason {
        "ip_blocklist" => "当前网络 IP 位于风险名单",
        "tor_exit_node" => "当前连接来自 Tor 匿名出口节点",
        "cf_threat_score" => "边缘安全检测到当前网络 IP 风险评分较高",
        "datacenter_asn" => "当前网络属于数据中心或代理节点 IP",
        "proxy_headers" => "检测到多层代理转发特征",
        "suspicious_ua" => "检测到异常客户端请求特征",
        "risk_cidr_list" => "当前网络 IP 命中风险网段规则",
        "external_ip_intel" => "IP 风险情报检测到高风险网络",
        "frequent_logout" => "短时间内多次退出登录",
        "login_failures" => "近期登录失败次数异常",
        "multi_account_switch" => "当前网络短时间内切换了多个账号",
        "high_auth_velocity" => "当前网络认证操作过于频繁",
        "password_reset_abuse" => "近期密码重置尝试异常",
        _ => "异常网络或操作",
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum IpNet {
    V4 { net: u32, mask: u32 },
    V6 { net: u128, mask: u128 },
}

impl IpNet {
    pub fn parse(raw: &str) -> Option<Self> {
        let s = raw.trim();
        if s.is_empty() {
            return None;
        }
        if let Some((addr_s, prefix_s)) = s.split_once('/') {
            let ip: IpAddr = addr_s.trim().parse().ok()?;
            let prefix: u32 = prefix_s.trim().parse().ok()?;
            match ip {
                IpAddr::V4(v4) => {
                    if prefix > 32 {
                        return None;
                    }
                    let mask = if prefix == 0 {
                        0
                    } else {
                        u32::MAX << (32 - prefix)
                    };
                    Some(IpNet::V4 {
                        net: u32::from(v4) & mask,
                        mask,
                    })
                }
                IpAddr::V6(v6) => {
                    if prefix > 128 {
                        return None;
                    }
                    let mask = if prefix == 0 {
                        0
                    } else {
                        u128::MAX << (128 - prefix)
                    };
                    Some(IpNet::V6 {
                        net: u128::from(v6) & mask,
                        mask,
                    })
                }
            }
        } else {
            let ip: IpAddr = s.parse().ok()?;
            match ip {
                IpAddr::V4(v4) => Some(IpNet::V4 {
                    net: u32::from(v4),
                    mask: u32::MAX,
                }),
                IpAddr::V6(v6) => Some(IpNet::V6 {
                    net: u128::from(v6),
                    mask: u128::MAX,
                }),
            }
        }
    }

    #[inline]
    pub fn contains(&self, ip: IpAddr) -> bool {
        match (*self, ip) {
            (IpNet::V4 { net, mask }, IpAddr::V4(v4)) => (u32::from(v4) & mask) == net,
            (IpNet::V6 { net, mask }, IpAddr::V6(v6)) => (u128::from(v6) & mask) == net,
            _ => false,
        }
    }
}

pub fn parse_networks(raw: &str) -> Vec<IpNet> {
    raw.split(|c: char| c == ',' || c == ';' || c.is_whitespace())
        .filter(|s| !s.is_empty())
        .filter_map(IpNet::parse)
        .collect()
}

pub fn ip_in_networks(ip: Option<IpAddr>, nets: &[IpNet]) -> bool {
    let Some(addr) = ip else {
        return false;
    };
    nets.iter().any(|n| n.contains(addr))
}

pub fn parse_ip(raw: &str) -> Option<IpAddr> {
    let s = raw.trim();
    if s.is_empty() || s.eq_ignore_ascii_case("unknown") {
        return None;
    }
    s.parse().ok()
}

/// Matches Python `ipaddress.ip_address(...).is_global`.
pub fn is_global_ip(ip: IpAddr) -> bool {
    match ip {
        IpAddr::V4(v4) => {
            let o = v4.octets();
            let u = u32::from(v4);
            // 0.0.0.0/8, 10.0.0.0/8, 100.64.0.0/10, 127.0.0.0/8, 169.254.0.0/16,
            // 172.16.0.0/12, 192.0.0.0/24, 192.0.2.0/24, 192.168.0.0/16,
            // 198.18.0.0/15, 198.51.100.0/24, 203.0.113.0/24, 224.0.0.0/4+, 240.0.0.0/4+
            !(o[0] == 0
                || o[0] == 10
                || o[0] == 127
                || (o[0] == 100 && (o[1] & 0xC0) == 64)
                || (o[0] == 169 && o[1] == 254)
                || (o[0] == 172 && (16..=31).contains(&o[1]))
                || (o[0] == 192 && o[1] == 168)
                || (o[0] == 192 && o[1] == 0 && o[2] == 0)
                || (o[0] == 192 && o[1] == 0 && o[2] == 2)
                || (o[0] == 198 && (o[1] == 18 || o[1] == 19))
                || (o[0] == 198 && o[1] == 51 && o[2] == 100)
                || (o[0] == 203 && o[1] == 0 && o[2] == 113)
                || o[0] >= 224
                || u == u32::MAX)
        }
        IpAddr::V6(v6) => {
            if let Some(mapped) = v6.to_ipv4_mapped() {
                return is_global_ip(IpAddr::V4(mapped));
            }
            let seg = v6.segments();
            // ::, ::1, ::/96, 64:ff9b::/96, 100::/64, 2001:db8::/32, 2002::/16,
            // fc00::/7, fe80::/10, ff00::/8
            !(v6.is_unspecified()
                || v6.is_loopback()
                || (seg[0] == 0 && seg[1] == 0 && seg[2] == 0 && seg[3] == 0 && seg[4] == 0 && seg[5] == 0)
                || (seg[0] == 0x0064 && seg[1] == 0xff9b)
                || (seg[0] == 0x0100 && seg[1] == 0 && seg[2] == 0 && seg[3] == 0)
                || (seg[0] == 0x2001 && seg[1] == 0x0db8)
                || (seg[0] & 0xfe00) == 0xfc00
                || (seg[0] & 0xffc0) == 0xfe80
                || (seg[0] & 0xff00) == 0xff00)
        }
    }
}

fn get_ci<'a>(pairs: &'a [(String, String)], name: &str) -> &'a str {
    for (k, v) in pairs {
        if k.eq_ignore_ascii_case(name) {
            return v.trim();
        }
    }
    ""
}

fn get_env<'a>(env: &'a [(String, String)], key: &str) -> &'a str {
    for (k, v) in env {
        if k == key {
            return v.trim();
        }
    }
    ""
}

fn is_bot_ua(ua: &str) -> bool {
    let lower = ua.to_ascii_lowercase();
    BOT_UA_NEEDLES.iter().any(|n| lower.contains(n))
}

#[derive(Debug, Clone)]
pub struct RiskAssessmentData {
    pub score: i32,
    pub level: &'static str,
    pub require_human_verify: bool,
    pub reasons: Vec<String>,
    pub is_risk_ip: bool,
    pub is_behavioral_anomaly: bool,
    pub summary: String,
}

struct RiskState {
    logout_ip: HashMap<String, VecDeque<f64>>,
    logout_user: HashMap<String, VecDeque<f64>>,
    login_fail_ip: HashMap<String, VecDeque<f64>>,
    login_fail_acct: HashMap<String, VecDeque<f64>>,
    ip_users: HashMap<String, VecDeque<(f64, String)>>,
    auth_velocity_ip: HashMap<String, VecDeque<f64>>,
    reset_fail_ip: HashMap<String, VecDeque<f64>>,
    cidr_cache: HashMap<String, (Option<SystemTime>, Vec<IpNet>)>,
}

pub struct AuthRiskEngine {
    max_keys: usize,
    state: Mutex<RiskState>,
}

impl AuthRiskEngine {
    pub fn new(max_keys: usize) -> Self {
        Self {
            max_keys: max_keys.max(16),
            state: Mutex::new(RiskState {
                logout_ip: HashMap::new(),
                logout_user: HashMap::new(),
                login_fail_ip: HashMap::new(),
                login_fail_acct: HashMap::new(),
                ip_users: HashMap::new(),
                auth_velocity_ip: HashMap::new(),
                reset_fail_ip: HashMap::new(),
                cidr_cache: HashMap::new(),
            }),
        }
    }

    pub fn clear(&self) {
        let mut s = self.state.lock().unwrap_or_else(|e| e.into_inner());
        s.logout_ip.clear();
        s.logout_user.clear();
        s.login_fail_ip.clear();
        s.login_fail_acct.clear();
        s.ip_users.clear();
        s.auth_velocity_ip.clear();
        s.reset_fail_ip.clear();
    }

    fn push_event(
        store: &mut HashMap<String, VecDeque<f64>>,
        key: &str,
        window: f64,
        t: f64,
        max_keys: usize,
    ) {
        if key.is_empty() {
            return;
        }
        let dq = store.entry(key.to_owned()).or_default();
        while let Some(&front) = dq.front() {
            if t - front >= window {
                dq.pop_front();
            } else {
                break;
            }
        }
        dq.push_back(t);
        if store.len() > max_keys {
            let stale: Vec<String> = store
                .iter()
                .take(max_keys / 4)
                .filter_map(|(k, q)| {
                    if q.back().map_or(true, |&last| t - last >= window) {
                        Some(k.clone())
                    } else {
                        None
                    }
                })
                .collect();
            for k in stale {
                store.remove(&k);
            }
        }
    }

    fn count_events(store: &mut HashMap<String, VecDeque<f64>>, key: &str, window: f64, t: f64) -> usize {
        if key.is_empty() {
            return 0;
        }
        let mut remove = false;
        let len = if let Some(dq) = store.get_mut(key) {
            while let Some(&front) = dq.front() {
                if t - front >= window {
                    dq.pop_front();
                } else {
                    break;
                }
            }
            if dq.is_empty() {
                remove = true;
                0
            } else {
                dq.len()
            }
        } else {
            return 0;
        };
        if remove {
            store.remove(key);
        }
        len
    }

    pub fn record_logout(&self, ip_hash: &str, user_id: &str, now: f64) {
        let mut s = self.state.lock().unwrap_or_else(|e| e.into_inner());
        Self::push_event(&mut s.logout_ip, ip_hash, 600.0, now, self.max_keys);
        if !user_id.is_empty() {
            Self::push_event(&mut s.logout_user, user_id, 600.0, now, self.max_keys);
        }
    }

    pub fn record_login_failure(&self, ip_hash: &str, account_key: &str, now: f64) {
        let mut s = self.state.lock().unwrap_or_else(|e| e.into_inner());
        Self::push_event(&mut s.login_fail_ip, ip_hash, 900.0, now, self.max_keys);
        if !account_key.is_empty() {
            let lower = account_key.to_ascii_lowercase();
            Self::push_event(&mut s.login_fail_acct, &lower, 900.0, now, self.max_keys);
        }
    }

    pub fn record_login_success(
        &self,
        ip_hash: &str,
        user_id: &str,
        verified_human: bool,
        account_key: &str,
        now: f64,
    ) {
        let mut s = self.state.lock().unwrap_or_else(|e| e.into_inner());
        if !ip_hash.is_empty() && !user_id.is_empty() {
            let dq = s.ip_users.entry(ip_hash.to_owned()).or_default();
            while let Some((ts, _)) = dq.front() {
                if now - ts >= 900.0 {
                    dq.pop_front();
                } else {
                    break;
                }
            }
            dq.push_back((now, user_id.to_owned()));
            if s.ip_users.len() > self.max_keys {
                let stale: Vec<String> = s
                    .ip_users
                    .iter()
                    .take(self.max_keys / 4)
                    .filter_map(|(k, q)| {
                        if q.back().map_or(true, |(ts, _)| now - ts >= 900.0) {
                            Some(k.clone())
                        } else {
                            None
                        }
                    })
                    .collect();
                for k in stale {
                    s.ip_users.remove(&k);
                }
            }
        }
        if verified_human {
            s.logout_ip.remove(ip_hash);
            s.login_fail_ip.remove(ip_hash);
            s.auth_velocity_ip.remove(ip_hash);
            if !user_id.is_empty() {
                s.logout_user.remove(user_id);
            }
            if !account_key.is_empty() {
                s.login_fail_acct.remove(&account_key.to_ascii_lowercase());
            }
        }
    }

    pub fn record_auth_velocity(&self, ip_hash: &str, now: f64) {
        let mut s = self.state.lock().unwrap_or_else(|e| e.into_inner());
        Self::push_event(&mut s.auth_velocity_ip, ip_hash, 300.0, now, self.max_keys);
    }

    pub fn record_reset_failure(&self, ip_hash: &str, now: f64) {
        let mut s = self.state.lock().unwrap_or_else(|e| e.into_inner());
        Self::push_event(&mut s.reset_fail_ip, ip_hash, 900.0, now, self.max_keys);
    }

    fn load_cidr_file(&self, path_str: &str) -> Vec<IpNet> {
        let mtime = fs::metadata(Path::new(path_str))
            .ok()
            .and_then(|m| m.modified().ok());
        if mtime.is_none() {
            return Vec::new();
        }
        {
            let s = self.state.lock().unwrap_or_else(|e| e.into_inner());
            if let Some((cached_m, nets)) = s.cidr_cache.get(path_str) {
                if *cached_m == mtime {
                    return nets.clone();
                }
            }
        }
        let Ok(content) = fs::read_to_string(path_str) else {
            return Vec::new();
        };
        let mut nets = Vec::new();
        for line in content.lines() {
            let item = line.split('#').next().unwrap_or("").trim();
            if let Some(n) = IpNet::parse(item) {
                nets.push(n);
            }
        }
        let mut s = self.state.lock().unwrap_or_else(|e| e.into_inner());
        s.cidr_cache.insert(path_str.to_owned(), (mtime, nets.clone()));
        nets
    }

    fn is_risk_asn(asn: &str, env: &[(String, String)]) -> bool {
        let raw = get_env(env, "AUTH_RISK_ASN_LIST");
        if raw.is_empty() {
            return DEFAULT_RISK_ASNS.contains(&asn);
        }
        let lower = raw.to_ascii_lowercase();
        if matches!(lower.as_str(), "none" | "off" | "0" | "false") {
            return false;
        }
        raw.split(|c: char| c == ',' || c == ';' || c.is_whitespace())
            .map(|p| p.trim().trim_start_matches(['A', 'S', 'a', 's']))
            .any(|p| !p.is_empty() && p == asn)
    }

    #[allow(clippy::too_many_arguments)]
    pub fn evaluate(
        &self,
        ip: &str,
        ip_hash: &str,
        headers: &[(String, String)],
        scene: &str,
        user_id: &str,
        account_key: &str,
        now: f64,
        env: &[(String, String)],
        external_risk: Option<bool>,
    ) -> RiskAssessmentData {
        let mut reasons: Vec<String> = Vec::new();
        let mut score = 0i32;
        let mut is_risk_ip = false;
        let mut is_behavioral_anomaly = false;

        let ip_obj = parse_ip(ip);
        let allow_nets = parse_networks(get_env(env, "AUTH_RISK_IP_ALLOWLIST"));
        let block_nets = parse_networks(get_env(env, "AUTH_RISK_IP_BLOCKLIST"));
        let in_allowlist = ip_in_networks(ip_obj, &allow_nets);

        if !in_allowlist {
            if ip_in_networks(ip_obj, &block_nets) {
                score += 100;
                reasons.push("ip_blocklist".to_string());
                is_risk_ip = true;
            }
            if get_ci(headers, "cf-ipcountry").eq_ignore_ascii_case("T1") {
                score += 70;
                reasons.push("tor_exit_node".to_string());
                is_risk_ip = true;
            }
            let cf_threat_raw = get_ci(headers, "cf-threat-score");
            if !cf_threat_raw.is_empty() {
                let ts = cf_threat_raw.parse::<i32>().unwrap_or(0);
                if ts >= 15 {
                    score += 45;
                    reasons.push("cf_threat_score".to_string());
                    is_risk_ip = true;
                } else if ts >= 5 {
                    score += 20;
                    reasons.push("cf_threat_score".to_string());
                }
            }
            let asn_raw = {
                let a = get_ci(headers, "cf-ipasn");
                let src = if !a.is_empty() {
                    a
                } else {
                    get_ci(headers, "x-client-asn")
                };
                src.trim_start_matches(['A', 'S', 'a', 's']).trim()
            };
            if !asn_raw.is_empty() && Self::is_risk_asn(asn_raw, env) {
                score += 45;
                reasons.push("datacenter_asn".to_string());
                is_risk_ip = true;
            }
            let mut has_proxy_hdr = ["via", "forwarded", "proxy-connection", "x-proxy-id"]
                .iter()
                .any(|h| !get_ci(headers, h).is_empty());
            if !has_proxy_hdr {
                let xff = get_ci(headers, "x-forwarded-for");
                if !xff.is_empty() {
                    let mut public_hops = HashSet::new();
                    for hop in xff.split(',') {
                        if let Some(addr) = parse_ip(hop) {
                            if is_global_ip(addr) {
                                public_hops.insert(addr.to_string());
                            }
                        }
                    }
                    if public_hops.len() >= 3 {
                        has_proxy_hdr = true;
                    }
                }
            }
            if has_proxy_hdr {
                score += 35;
                reasons.push("proxy_headers".to_string());
                is_risk_ip = true;
            }

            let ua = get_ci(headers, "user-agent");
            let is_native = ua.contains("OpenCELST/") || ua.contains("Dart/");
            if !is_native {
                if !ua.is_empty() && is_bot_ua(ua) {
                    score += 45;
                    reasons.push("suspicious_ua".to_string());
                    is_risk_ip = true;
                } else if ua.is_empty() && ip_obj.map_or(false, is_global_ip) {
                    score += 25;
                    reasons.push("suspicious_ua".to_string());
                }
            }

            let cidr_file = get_env(env, "AUTH_RISK_CIDR_FILE");
            if !cidr_file.is_empty() && ip_obj.is_some() {
                let nets = self.load_cidr_file(cidr_file);
                if ip_in_networks(ip_obj, &nets) {
                    score += 60;
                    reasons.push("risk_cidr_list".to_string());
                    is_risk_ip = true;
                }
            }

            if external_risk == Some(true) {
                score += 55;
                reasons.push("external_ip_intel".to_string());
                is_risk_ip = true;
            }
        }

        let logout_ip_limit = get_env(env, "AUTH_ANOMALY_LOGOUT_IP_LIMIT")
            .parse::<usize>()
            .unwrap_or(3)
            .max(1);
        let logout_user_limit = get_env(env, "AUTH_ANOMALY_LOGOUT_USER_LIMIT")
            .parse::<usize>()
            .unwrap_or(2)
            .max(1);

        let (logout_ip_cnt, logout_user_cnt, fail_ip_cnt, fail_acct_cnt, vel_cnt, reset_cnt, distinct_users) = {
            let mut s = self.state.lock().unwrap_or_else(|e| e.into_inner());
            let li = Self::count_events(&mut s.logout_ip, ip_hash, 600.0, now);
            let lu = if !user_id.is_empty() {
                Self::count_events(&mut s.logout_user, user_id, 600.0, now)
            } else {
                0
            };
            let fi = Self::count_events(&mut s.login_fail_ip, ip_hash, 900.0, now);
            let fa = if !account_key.is_empty() {
                let lower = account_key.to_ascii_lowercase();
                Self::count_events(&mut s.login_fail_acct, &lower, 900.0, now)
            } else {
                0
            };
            let vc = Self::count_events(&mut s.auth_velocity_ip, ip_hash, 300.0, now);
            let rc = Self::count_events(&mut s.reset_fail_ip, ip_hash, 900.0, now);
            let mut du = 0usize;
            let mut drop_ip = false;
            if let Some(dq_u) = s.ip_users.get_mut(ip_hash) {
                while let Some((ts, _)) = dq_u.front() {
                    if now - ts >= 900.0 {
                        dq_u.pop_front();
                    } else {
                        break;
                    }
                }
                if dq_u.is_empty() {
                    drop_ip = true;
                } else {
                    let uniq: HashSet<&str> = dq_u.iter().map(|(_, u)| u.as_str()).collect();
                    du = uniq.len();
                }
            }
            if drop_ip {
                s.ip_users.remove(ip_hash);
            }
            (li, lu, fi, fa, vc, rc, du)
        };

        if logout_ip_cnt >= logout_ip_limit || logout_user_cnt >= logout_user_limit {
            score += 50;
            reasons.push("frequent_logout".to_string());
            is_behavioral_anomaly = true;
        }
        if fail_ip_cnt >= 3 || fail_acct_cnt >= 2 {
            score += 45;
            reasons.push("login_failures".to_string());
            is_behavioral_anomaly = true;
        }
        if distinct_users >= 3 {
            score += 45;
            reasons.push("multi_account_switch".to_string());
            is_behavioral_anomaly = true;
        }
        if vel_cnt >= 6 {
            score += 40;
            reasons.push("high_auth_velocity".to_string());
            is_behavioral_anomaly = true;
        }
        if reset_cnt >= 2 {
            score += 45;
            reasons.push("password_reset_abuse".to_string());
            is_behavioral_anomaly = true;
        }

        let threshold = get_env(env, "AUTH_RISK_SCORE_THRESHOLD")
            .parse::<i32>()
            .unwrap_or(40)
            .max(1);
        let norm_scene = normalize_purpose(scene);
        let require_human_verify = norm_scene == "register" || score >= threshold;

        let level = if score >= 70 {
            "high"
        } else if score >= threshold {
            "medium"
        } else {
            "low"
        };

        let summary = if !require_human_verify {
            String::new()
        } else if norm_scene == "register" && reasons.is_empty() {
            "注册前请完成人机验证和 4 位图形验证码".to_string()
        } else if let Some(first) = reasons.first() {
            let label = reason_label(first);
            if label.starts_with("检测到") {
                format!("{}，请先完成人机验证", label)
            } else {
                format!("检测到{}，请先完成人机验证", label)
            }
        } else {
            "检测到当前网络或操作存在风险，请先完成人机验证".to_string()
        };

        RiskAssessmentData {
            score,
            level,
            require_human_verify,
            reasons,
            is_risk_ip,
            is_behavioral_anomaly,
            summary,
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn test_cidr_and_global() {
        let nets = parse_networks("198.51.100.0/24; 2001:db8::/32, 10.0.0.1");
        assert!(ip_in_networks(parse_ip("198.51.100.42"), &nets));
        assert!(!ip_in_networks(parse_ip("203.0.113.1"), &nets));
        assert!(ip_in_networks(parse_ip("2001:db8::1"), &nets));
        assert!(ip_in_networks(parse_ip("10.0.0.1"), &nets));
        assert!(is_global_ip(parse_ip("8.8.8.8").unwrap()));
        assert!(!is_global_ip(parse_ip("127.0.0.1").unwrap()));
        assert!(!is_global_ip(parse_ip("192.168.1.5").unwrap()));
        assert!(!is_global_ip(parse_ip("::1").unwrap()));
        assert!(!is_global_ip(parse_ip("::ffff:10.0.0.1").unwrap()));
    }

    #[test]
    fn test_risk_engine_signals_and_behavior() {
        let eng = AuthRiskEngine::new(100);
        let ua = ("user-agent".to_string(), "Mozilla/5.0 Safari/605".to_string());
        let r = eng.evaluate("203.0.113.10", "h1", &[ua.clone()], "login", "", "", 100.0, &[], None);
        assert!(!r.require_human_verify);

        let r_reg = eng.evaluate("203.0.113.10", "h1", &[ua.clone()], "register", "", "", 100.0, &[], None);
        assert!(r_reg.require_human_verify);

        let r_tor = eng.evaluate(
            "1.1.1.1",
            "h2",
            &[ua.clone(), ("CF-IPCountry".to_string(), "T1".to_string())],
            "login",
            "",
            "",
            100.0,
            &[],
            None,
        );
        assert!(r_tor.is_risk_ip);
        assert!(r_tor.reasons.contains(&"tor_exit_node".to_string()));

        eng.record_logout("h3", "u1", 10.0);
        eng.record_logout("h3", "u1", 20.0);
        let r_beh = eng.evaluate("8.8.8.8", "h3", &[ua], "login", "u1", "", 30.0, &[], None);
        assert!(r_beh.is_behavioral_anomaly);
        assert!(r_beh.reasons.contains(&"frequent_logout".to_string()));
    }
}
