use std::collections::HashMap;
use std::sync::Mutex;

use crate::signing::civil_from_days;

/// Thread-safe multi-key round-robin rotator with cooldowns.
/// Matches `llm_failover.KeyRotator` and `part_a_video.CoverrKeyRotator`.
pub struct KeyRotator {
    pub cooldown_sec: f64,
    inner: Mutex<KeyRotatorInner>,
}

struct KeyRotatorInner {
    cursor: usize,
    cooldown_until: HashMap<String, f64>,
}

impl KeyRotator {
    pub fn new(cooldown_sec: f64) -> Self {
        Self {
            cooldown_sec,
            inner: Mutex::new(KeyRotatorInner {
                cursor: 0,
                cooldown_until: HashMap::new(),
            }),
        }
    }

    pub fn reset(&self) {
        let mut s = self.inner.lock().unwrap_or_else(|e| e.into_inner());
        s.cursor = 0;
        s.cooldown_until.clear();
    }

    pub fn mark_cooldown(&self, api_key: &str, cooldown_sec: Option<f64>, now: f64) {
        let key = api_key.trim();
        if key.is_empty() {
            return;
        }
        let dur = cooldown_sec.unwrap_or(self.cooldown_sec).max(1.0);
        let mut s = self.inner.lock().unwrap_or_else(|e| e.into_inner());
        s.cooldown_until.insert(key.to_owned(), now + dur);
    }

    pub fn is_cooling_down(&self, api_key: &str, now: f64) -> bool {
        let key = api_key.trim();
        if key.is_empty() {
            return false;
        }
        let s = self.inner.lock().unwrap_or_else(|e| e.into_inner());
        match s.cooldown_until.get(key) {
            Some(&until) => now < until,
            None => false,
        }
    }

    pub fn ordered_keys(&self, keys: &[String], now: f64) -> Vec<String> {
        if keys.is_empty() {
            return Vec::new();
        }
        let mut s = self.inner.lock().unwrap_or_else(|e| e.into_inner());
        let active: Vec<String> = keys
            .iter()
            .filter(|k| s.cooldown_until.get(k.as_str()).map_or(true, |&u| u <= now))
            .cloned()
            .collect();
        if active.is_empty() {
            return Vec::new();
        }
        let start = s.cursor % active.len();
        let mut rotated = Vec::with_capacity(active.len());
        rotated.extend_from_slice(&active[start..]);
        rotated.extend_from_slice(&active[..start]);
        s.cursor = (s.cursor + 1) % keys.len().max(1);
        rotated
    }
}

/// Thread-safe iFlytek key pool rotator matching `server/xf_proxy.py::XfKeyPoolRotator`.
pub struct XfKeyRotator {
    inner: Mutex<KeyRotatorInner>,
}

impl Default for XfKeyRotator {
    fn default() -> Self {
        Self::new()
    }
}

impl XfKeyRotator {
    pub fn new() -> Self {
        Self {
            inner: Mutex::new(KeyRotatorInner {
                cursor: 0,
                cooldown_until: HashMap::new(),
            }),
        }
    }

    pub fn reset(&self) {
        let mut s = self.inner.lock().unwrap_or_else(|e| e.into_inner());
        s.cursor = 0;
        s.cooldown_until.clear();
    }

    pub fn next_available_index(&self, app_ids: &[String], now: f64) -> Option<usize> {
        if app_ids.is_empty() {
            return None;
        }
        let mut s = self.inner.lock().unwrap_or_else(|e| e.into_inner());
        let n = app_ids.len();
        for offset in 0..n {
            let idx = (s.cursor + offset) % n;
            let aid = &app_ids[idx];
            match s.cooldown_until.get(aid.as_str()) {
                Some(&until) if now < until => continue,
                _ => {
                    s.cursor = (idx + 1) % n;
                    return Some(idx);
                }
            }
        }
        // All cooling down: return the index expiring earliest.
        let mut best_idx = 0usize;
        let mut best_until = f64::INFINITY;
        for (idx, aid) in app_ids.iter().enumerate() {
            let until = s.cooldown_until.get(aid.as_str()).copied().unwrap_or(now);
            if until < best_until {
                best_until = until;
                best_idx = idx;
            }
        }
        Some(best_idx)
    }

    pub fn mark_error(&self, app_id: &str, code: Option<i32>, now: f64, utc_ts: i64) -> bool {
        let Some(c) = code else {
            return false;
        };
        let mut s = self.inner.lock().unwrap_or_else(|e| e.into_inner());
        match c {
            11200 => {
                s.cooldown_until
                    .insert(app_id.to_owned(), now + 365.0 * 86_400.0);
                true
            }
            11201 => {
                let day = utc_ts.div_euclid(86_400);
                let _ = civil_from_days(day);
                let next_midnight_plus_5m = (day + 1) * 86_400 + 5 * 60;
                let delta = (next_midnight_plus_5m - utc_ts).max(60) as f64;
                s.cooldown_until.insert(app_id.to_owned(), now + delta);
                true
            }
            401 | 403 | 10105 | 10313 => {
                s.cooldown_until.insert(app_id.to_owned(), now + 3600.0);
                true
            }
            429 | 10114 | 11202 | 11203 => {
                s.cooldown_until.insert(app_id.to_owned(), now + 20.0);
                true
            }
            _ => false,
        }
    }
}

fn step_weights(section: &str) -> &'static [(&'static str, i32)] {
    match section {
        "part_a" => &[
            ("video_clips", 25),
            ("llm_script", 25),
            ("contract_check", 10),
            ("part_a_audio", 35),
            ("zip_verify", 5),
        ],
        "part_b" => &[
            ("llm_script", 35),
            ("contract_check", 10),
            ("tts_packaging", 50),
            ("zip_verify", 5),
        ],
        "part_c" => &[
            ("llm_script", 40),
            ("contract_check", 10),
            ("tts_packaging", 45),
            ("zip_verify", 5),
        ],
        _ => &[
            ("video_clips", 15),
            ("llm_script", 35),
            ("contract_check", 10),
            ("tts_packaging", 20),
            ("part_a_audio", 15),
            ("zip_verify", 5),
        ],
    }
}

/// Exact port of `server/paper_job_store.py::_compute_progress`.
pub fn compute_job_progress(
    steps: &[(String, String, f64)],
    status: &str,
    prev: i32,
    section: &str,
) -> i32 {
    if status == "succeeded" {
        return 100;
    }
    let defs = step_weights(section);
    let total_weight: i32 = defs.iter().map(|(_, w)| *w).sum();
    let total = if total_weight == 0 { 100.0 } else { total_weight as f64 };
    let mut score = 0.0f64;
    for (key, st, frac) in steps {
        let weight = defs
            .iter()
            .find(|(k, _)| *k == key.as_str())
            .map(|(_, w)| *w as f64)
            .unwrap_or(0.0);
        if st == "done" {
            score += weight;
        } else if st == "running" {
            score += weight * frac.clamp(0.0, 0.99);
        }
    }
    // Match Python's bankers rounding `round()` (round-half-to-even).
    let mut pct = (score * 100.0 / total).round_ties_even() as i32;
    if status == "queued" || status == "running" {
        pct = pct.clamp(0, 99);
    }
    prev.max(pct)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn test_rotators_and_progress() {
        let rot = KeyRotator::new(60.0);
        let keys = vec!["k1".to_string(), "k2".to_string(), "k3".to_string()];
        assert_eq!(rot.ordered_keys(&keys, 10.0), vec!["k1", "k2", "k3"]);
        assert_eq!(rot.ordered_keys(&keys, 11.0), vec!["k2", "k3", "k1"]);
        rot.mark_cooldown("k2", None, 11.0);
        assert!(rot.is_cooling_down("k2", 20.0));
        assert!(!rot.ordered_keys(&keys, 20.0).contains(&"k2".to_string()));

        let xf = XfKeyRotator::new();
        let aids = vec!["a".to_string(), "b".to_string()];
        assert_eq!(xf.next_available_index(&aids, 0.0), Some(0));
        assert!(xf.mark_error("b", Some(10114), 0.0, 1_000));
        assert_eq!(xf.next_available_index(&aids, 5.0), Some(0));
        assert!(xf.mark_error("a", Some(401), 0.0, 1_000));
        assert_eq!(xf.next_available_index(&aids, 100.0), Some(1));
        assert!(xf.mark_error("b", Some(429), 0.0, 1_000));

        let steps = vec![
            ("video_clips".to_string(), "done".to_string(), 1.0),
            ("llm_script".to_string(), "running".to_string(), 0.5),
        ];
        // 15 + 35 * 0.5 = 32.5; matches Python round(32.5) == 32 (round-half-to-even).
        assert_eq!(compute_job_progress(&steps, "running", 0, "full"), 32);
        assert_eq!(compute_job_progress(&steps, "succeeded", 32, "full"), 100);
    }
}
