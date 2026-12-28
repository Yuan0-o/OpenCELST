use std::collections::{HashMap, VecDeque};
use std::sync::Mutex;

/// Thread-safe sliding window rate limiter matching `server/auth_core.py::SlidingWindowLimiter`.
pub struct SlidingWindowLimiter {
    pub limit: usize,
    pub window: f64,
    hits: Mutex<HashMap<String, VecDeque<f64>>>,
}

impl SlidingWindowLimiter {
    pub fn new(limit: usize, window_sec: f64) -> Self {
        Self {
            limit,
            window: window_sec,
            hits: Mutex::new(HashMap::new()),
        }
    }

    pub fn hit(&self, key: &str, now: f64) -> bool {
        let mut map = self.hits.lock().unwrap_or_else(|e| e.into_inner());
        let q = map.entry(key.to_owned()).or_default();
        while let Some(&front) = q.front() {
            if now - front >= self.window {
                q.pop_front();
            } else {
                break;
            }
        }
        if q.len() >= self.limit {
            return false;
        }
        q.push_back(now);
        if map.len() > 20_000 {
            let stale_keys: Vec<String> = map
                .iter()
                .take(5_000)
                .filter_map(|(k, dq)| {
                    if dq.back().map_or(true, |&last| now - last >= self.window) {
                        Some(k.clone())
                    } else {
                        None
                    }
                })
                .collect();
            for k in stale_keys {
                map.remove(&k);
            }
        }
        true
    }

    pub fn retry_after(&self, key: &str, now: f64) -> i64 {
        let mut map = self.hits.lock().unwrap_or_else(|e| e.into_inner());
        let should_remove;
        let result;
        if let Some(q) = map.get_mut(key) {
            while let Some(&front) = q.front() {
                if now - front >= self.window {
                    q.pop_front();
                } else {
                    break;
                }
            }
            if q.is_empty() {
                should_remove = true;
                result = 0;
            } else if q.len() >= self.limit {
                should_remove = false;
                let oldest = q.front().copied().unwrap_or(now);
                result = ((self.window - (now - oldest)).ceil() as i64).max(1);
            } else {
                should_remove = false;
                result = 0;
            }
        } else {
            return 0;
        }
        if should_remove {
            map.remove(key);
        }
        result
    }

    pub fn release_last(&self, key: &str) {
        let mut map = self.hits.lock().unwrap_or_else(|e| e.into_inner());
        let empty = if let Some(q) = map.get_mut(key) {
            q.pop_back();
            q.is_empty()
        } else {
            false
        };
        if empty {
            map.remove(key);
        }
    }

    pub fn clear(&self) {
        let mut map = self.hits.lock().unwrap_or_else(|e| e.into_inner());
        map.clear();
    }
}

/// Thread-safe replay guard matching `server/auth_core.py::ChallengeReplayGuard`.
pub struct ChallengeReplayGuard {
    used: Mutex<HashMap<String, i64>>,
}

impl Default for ChallengeReplayGuard {
    fn default() -> Self {
        Self::new()
    }
}

impl ChallengeReplayGuard {
    pub fn new() -> Self {
        Self {
            used: Mutex::new(HashMap::new()),
        }
    }

    pub fn is_used(&self, token: &str, current_ts: i64) -> bool {
        let map = self.used.lock().unwrap_or_else(|e| e.into_inner());
        match map.get(token) {
            Some(&exp) => exp >= current_ts,
            None => false,
        }
    }

    pub fn mark_if_unused(&self, token: &str, exp_ts: i64, current_ts: i64) -> bool {
        let mut map = self.used.lock().unwrap_or_else(|e| e.into_inner());
        if map.len() > 10_000 {
            map.retain(|_, &mut v| v >= current_ts);
        }
        if map.contains_key(token) {
            return false;
        }
        map.insert(token.to_owned(), exp_ts);
        true
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn test_sliding_window_limiter() {
        let lim = SlidingWindowLimiter::new(2, 10.0);
        assert!(lim.hit("a", 100.0));
        assert!(lim.hit("a", 102.0));
        assert!(!lim.hit("a", 105.0));
        assert_eq!(lim.retry_after("a", 105.0), 5);
        lim.release_last("a");
        assert!(lim.hit("a", 105.0));
        assert!(lim.hit("a", 110.0)); // 100.0 expired
        lim.clear();
        assert_eq!(lim.retry_after("a", 110.0), 0);
    }

    #[test]
    fn test_replay_guard() {
        let g = ChallengeReplayGuard::new();
        assert!(g.mark_if_unused("tok1", 200, 100));
        assert!(!g.mark_if_unused("tok1", 200, 120));
        assert!(g.mark_if_unused("tok2", 200, 120));
    }
}
