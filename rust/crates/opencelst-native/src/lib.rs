use std::collections::{HashMap, HashSet, VecDeque};
use std::path::{Path, PathBuf};
use std::sync::Mutex;
use std::time::{Instant, SystemTime, UNIX_EPOCH};

use opencelst_core::metrics::{ModuleId, ScopedTimer};
use opencelst_core::pcm::PcmError;
use opencelst_core::rate_limit::{ChallengeReplayGuard, SlidingWindowLimiter};
use pyo3::exceptions::PyValueError;
use pyo3::prelude::*;
use pyo3::types::{PyBytes, PyDict};

fn now_unix_secs() -> i64 {
    SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map(|d| d.as_secs() as i64)
        .unwrap_or(0)
}

#[pyfunction]
fn version() -> &'static str {
    opencelst_core::VERSION
}

#[pyfunction]
fn enabled_modules() -> Vec<&'static str> {
    opencelst_core::ENABLED_MODULES.to_vec()
}

#[pyfunction]
fn telemetry_snapshot(py: Python<'_>) -> PyResult<Py<PyDict>> {
    let d = PyDict::new(py);
    for (name, calls, total_ns) in opencelst_core::metrics::snapshot() {
        let entry = PyDict::new(py);
        entry.set_item("calls", calls)?;
        entry.set_item("total_ns", total_ns)?;
        d.set_item(name, entry)?;
    }
    Ok(d.unbind())
}

#[pyfunction]
fn build_info(py: Python<'_>) -> PyResult<Py<PyDict>> {
    let (os, arch) = opencelst_core::metrics::arch_info();
    let d = PyDict::new(py);
    d.set_item("version", opencelst_core::VERSION)?;
    d.set_item("os", os)?;
    d.set_item("arch", arch)?;
    d.set_item("modules", opencelst_core::ENABLED_MODULES.len())?;
    Ok(d.unbind())
}

// ---------------------------------------------------------------------------
// PCM
// ---------------------------------------------------------------------------

#[pyfunction]
fn decode_pcm_b64(py: Python<'_>, b64: &str, max_bytes: usize) -> PyResult<Py<PyBytes>> {
    let _t = ScopedTimer::start(ModuleId::Pcm);
    let decoded = py
        .allow_threads(|| opencelst_core::pcm::decode_pcm_b64(b64, max_bytes))
        .map_err(|err| match err {
            PcmError::TooLarge => PyValueError::new_err("too_large"),
            PcmError::InvalidBase64 => PyValueError::new_err("invalid_b64"),
        })?;
    Ok(PyBytes::new(py, &decoded).unbind())
}

#[pyfunction]
fn compute_rms_level(py: Python<'_>, pcm: &[u8]) -> f64 {
    let _t = ScopedTimer::start(ModuleId::Pcm);
    py.allow_threads(|| opencelst_core::pcm::compute_rms_level(pcm))
}

#[pyfunction]
#[pyo3(signature = (pcm, min_chunk_sec = 42, max_chunk_sec = 55))]
fn split_pcm_by_silence(
    py: Python<'_>,
    pcm: &[u8],
    min_chunk_sec: usize,
    max_chunk_sec: usize,
) -> Vec<Py<PyBytes>> {
    let _t = ScopedTimer::start(ModuleId::Pcm);
    let ranges = py.allow_threads(|| {
        opencelst_core::pcm::split_pcm_by_silence_ranges(pcm, min_chunk_sec, max_chunk_sec)
    });
    ranges
        .into_iter()
        .map(|(s, e)| PyBytes::new(py, &pcm[s..e]).unbind())
        .collect()
}

#[pyfunction]
fn format_english_ise_text(category: &str, raw_text: &str) -> String {
    let _t = ScopedTimer::start(ModuleId::Pcm);
    opencelst_core::pcm::format_english_ise_text(category, raw_text)
}

#[pyfunction]
fn build_ise_audio_frame(aus: i32, status: i32, pcm_chunk: &[u8]) -> String {
    let _t = ScopedTimer::start(ModuleId::Pcm);
    opencelst_core::pcm::build_ise_audio_frame(aus, status, pcm_chunk)
}

#[pyfunction]
#[pyo3(signature = (pcm, chunk_size = 3840))]
fn build_ise_audio_frames(py: Python<'_>, pcm: &[u8], chunk_size: usize) -> Vec<String> {
    let _t = ScopedTimer::start(ModuleId::Pcm);
    py.allow_threads(|| opencelst_core::pcm::build_ise_audio_frames(pcm, chunk_size))
}

#[pyfunction]
#[pyo3(signature = (app_id, pcm, chunk_size = 3840))]
fn build_iat_audio_frames(
    py: Python<'_>,
    app_id: &str,
    pcm: &[u8],
    chunk_size: usize,
) -> Vec<String> {
    let _t = ScopedTimer::start(ModuleId::Pcm);
    py.allow_threads(|| opencelst_core::pcm::build_iat_audio_frames(app_id, pcm, chunk_size))
}

// ---------------------------------------------------------------------------
// Crypto
// ---------------------------------------------------------------------------

#[pyfunction]
fn hash_password(py: Python<'_>, password: &str) -> PyResult<String> {
    let _t = ScopedTimer::start(ModuleId::Crypto);
    py.allow_threads(|| opencelst_core::crypto::hash_password(password))
        .map_err(PyValueError::new_err)
}

#[pyfunction]
fn verify_argon2_password(py: Python<'_>, password: &str, stored_hash: &str) -> bool {
    let _t = ScopedTimer::start(ModuleId::Crypto);
    py.allow_threads(|| opencelst_core::crypto::verify_argon2_password(password, stored_hash))
}

#[pyfunction]
fn leading_zero_bits(digest: &[u8]) -> u32 {
    opencelst_core::crypto::leading_zero_bits(digest)
}

#[pyfunction]
fn solve_challenge(py: Python<'_>, challenge: &str, difficulty: u32) -> String {
    let _t = ScopedTimer::start(ModuleId::Crypto);
    py.allow_threads(|| opencelst_core::crypto::solve_challenge(challenge, difficulty))
}

#[pyfunction]
fn verify_challenge_core(
    secret: &str,
    token: &str,
    nonce: &str,
    max_age: i64,
    current_ts: i64,
) -> Option<i64> {
    let _t = ScopedTimer::start(ModuleId::Crypto);
    opencelst_core::crypto::verify_challenge_core(secret, token, nonce, max_age, current_ts)
}

// ---------------------------------------------------------------------------
// Avatar
// ---------------------------------------------------------------------------

#[pyfunction]
fn sanitize_avatar_bytes(py: Python<'_>, data_b64: &str) -> PyResult<(Py<PyBytes>, &'static str)> {
    let _t = ScopedTimer::start(ModuleId::Avatar);
    let (bytes, ext) = py
        .allow_threads(|| opencelst_core::avatar::sanitize_avatar_bytes(data_b64))
        .map_err(PyValueError::new_err)?;
    Ok((PyBytes::new(py, &bytes).unbind(), ext))
}

// ---------------------------------------------------------------------------
// Rate limit & replay guard
// ---------------------------------------------------------------------------

#[pyclass(name = "RustSlidingWindowLimiter")]
struct PySlidingWindowLimiter {
    inner: SlidingWindowLimiter,
    epoch: Instant,
}

impl PySlidingWindowLimiter {
    #[inline]
    fn resolve_now(&self, now: Option<f64>) -> f64 {
        now.unwrap_or_else(|| self.epoch.elapsed().as_secs_f64())
    }
}

#[pymethods]
impl PySlidingWindowLimiter {
    #[new]
    fn new(limit: usize, window_sec: f64) -> Self {
        Self {
            inner: SlidingWindowLimiter::new(limit, window_sec),
            epoch: Instant::now(),
        }
    }

    #[pyo3(signature = (key, now = None))]
    fn hit(&self, key: &str, now: Option<f64>) -> bool {
        let _t = ScopedTimer::start(ModuleId::RateLimit);
        self.inner.hit(key, self.resolve_now(now))
    }

    #[pyo3(signature = (key, now = None))]
    fn retry_after(&self, key: &str, now: Option<f64>) -> i64 {
        let _t = ScopedTimer::start(ModuleId::RateLimit);
        self.inner.retry_after(key, self.resolve_now(now))
    }

    fn release_last(&self, key: &str) {
        self.inner.release_last(key);
    }

    fn clear(&self) {
        self.inner.clear();
    }
}

#[pyclass(name = "RustChallengeReplayGuard")]
struct PyChallengeReplayGuard {
    inner: ChallengeReplayGuard,
}

#[pymethods]
impl PyChallengeReplayGuard {
    #[new]
    fn new() -> Self {
        Self {
            inner: ChallengeReplayGuard::new(),
        }
    }

    fn is_used(&self, token: &str, current_ts: i64) -> bool {
        let _t = ScopedTimer::start(ModuleId::RateLimit);
        self.inner.is_used(token, current_ts)
    }

    fn mark_if_unused(&self, token: &str, exp_ts: i64, current_ts: i64) -> bool {
        let _t = ScopedTimer::start(ModuleId::RateLimit);
        self.inner.mark_if_unused(token, exp_ts, current_ts)
    }
}

// ---------------------------------------------------------------------------
// Pack & Fonts
// ---------------------------------------------------------------------------

#[pyfunction]
fn validate_zip_pack(py: Python<'_>, path: &str) -> Vec<String> {
    let _t = ScopedTimer::start(ModuleId::Pack);
    py.allow_threads(|| opencelst_core::pack::validate_zip_pack(Path::new(path)))
}

#[pyfunction]
fn validate_zip_packs_parallel(py: Python<'_>, paths: Vec<String>) -> Vec<(String, Vec<String>)> {
    let _t = ScopedTimer::start(ModuleId::Pack);
    let pbufs: Vec<PathBuf> = paths.into_iter().map(PathBuf::from).collect();
    py.allow_threads(|| {
        opencelst_core::pack::validate_zip_packs_parallel(&pbufs)
            .into_iter()
            .map(|(p, errs)| (p.to_string_lossy().into_owned(), errs))
            .collect()
    })
}

#[pyfunction]
fn repack_zip_with_overrides(
    py: Python<'_>,
    src_zip: &str,
    dst_zip: &str,
    skip_names: Vec<String>,
    memory_files: Vec<(String, Vec<u8>)>,
    disk_files: Vec<(String, String)>,
) -> PyResult<()> {
    let _t = ScopedTimer::start(ModuleId::Pack);
    let skip_set: HashSet<String> = skip_names.into_iter().collect();
    let dfiles: Vec<(String, PathBuf)> = disk_files
        .into_iter()
        .map(|(arc, p)| (arc, PathBuf::from(p)))
        .collect();
    py.allow_threads(|| {
        opencelst_core::pack::repack_zip_with_overrides(
            Path::new(src_zip),
            Path::new(dst_zip),
            &skip_set,
            &memory_files,
            &dfiles,
        )
    })
    .map_err(PyValueError::new_err)
}

#[pyfunction]
fn verify_font_coverage(py: Python<'_>, root: &str) -> PyResult<(usize, usize)> {
    let _t = ScopedTimer::start(ModuleId::Fonts);
    py.allow_threads(|| opencelst_core::fonts::verify_font_coverage(Path::new(root)))
        .map_err(PyValueError::new_err)
}

// ---------------------------------------------------------------------------
// Captcha & Human Slider
// ---------------------------------------------------------------------------

#[pyfunction]
#[pyo3(signature = (length = 4))]
fn generate_captcha_code(length: usize) -> String {
    let _t = ScopedTimer::start(ModuleId::Captcha);
    opencelst_core::captcha::generate_captcha_code(length)
}

#[pyfunction]
#[pyo3(signature = (code, dark = false, width = 156, height = 52))]
fn render_graphic_captcha_png(
    py: Python<'_>,
    code: &str,
    dark: bool,
    width: u32,
    height: u32,
) -> PyResult<Py<PyBytes>> {
    let _t = ScopedTimer::start(ModuleId::Captcha);
    let png = py
        .allow_threads(|| opencelst_core::captcha::render_graphic_captcha_png(code, dark, width, height))
        .map_err(PyValueError::new_err)?;
    Ok(PyBytes::new(py, &png).unbind())
}

#[pyfunction]
#[pyo3(signature = (secret, dark = false, current_ts = None))]
fn issue_graphic_captcha(
    py: Python<'_>,
    secret: &str,
    dark: bool,
    current_ts: Option<i64>,
) -> PyResult<(String, String, i64, usize)> {
    let _t = ScopedTimer::start(ModuleId::Captcha);
    let ts = current_ts.unwrap_or_else(now_unix_secs);
    py.allow_threads(|| opencelst_core::captcha::issue_graphic_captcha(secret, dark, ts))
        .map_err(PyValueError::new_err)
}

#[pyfunction]
#[pyo3(signature = (secret, token, user_input, current_ts = None, replay_guard = None, consume_on_success = true))]
fn verify_graphic_captcha(
    secret: &str,
    token: &str,
    user_input: &str,
    current_ts: Option<i64>,
    replay_guard: Option<&PyChallengeReplayGuard>,
    consume_on_success: bool,
) -> (bool, String) {
    let _t = ScopedTimer::start(ModuleId::Captcha);
    let ts = current_ts.unwrap_or_else(now_unix_secs);
    opencelst_core::captcha::verify_graphic_captcha_ex(
        secret,
        token,
        user_input,
        ts,
        replay_guard.map(|g| &g.inner),
        consume_on_success,
    )
}

#[pyfunction]
#[pyo3(signature = (secret, token, replay_guard, current_ts = None))]
fn consume_graphic_captcha(
    secret: &str,
    token: &str,
    replay_guard: &PyChallengeReplayGuard,
    current_ts: Option<i64>,
) -> bool {
    let _t = ScopedTimer::start(ModuleId::Captcha);
    let ts = current_ts.unwrap_or_else(now_unix_secs);
    opencelst_core::captcha::consume_graphic_captcha(secret, token, &replay_guard.inner, ts)
}

#[pyfunction]
#[pyo3(signature = (secret, ip_hash, purpose = "login", current_ts = None))]
fn issue_human_challenge(
    secret: &str,
    ip_hash: &str,
    purpose: &str,
    current_ts: Option<i64>,
) -> (String, f64, f64, i64, i64, String) {
    let _t = ScopedTimer::start(ModuleId::Captcha);
    let ts = current_ts.unwrap_or_else(now_unix_secs);
    opencelst_core::captcha::issue_human_challenge(secret, ip_hash, purpose, ts)
}

#[pyfunction]
#[pyo3(signature = (secret, ip_hash, hv_token, position, duration_ms, trail, current_ts = None, replay_guard = None))]
#[allow(clippy::too_many_arguments)]
fn verify_human_slider(
    secret: &str,
    ip_hash: &str,
    hv_token: &str,
    position: f64,
    duration_ms: i64,
    trail: Vec<(f64, f64)>,
    current_ts: Option<i64>,
    replay_guard: Option<&PyChallengeReplayGuard>,
) -> (bool, String, Option<String>) {
    let _t = ScopedTimer::start(ModuleId::Captcha);
    let ts = current_ts.unwrap_or_else(now_unix_secs);
    opencelst_core::captcha::verify_human_slider(
        secret,
        ip_hash,
        hv_token,
        position,
        duration_ms,
        &trail,
        ts,
        replay_guard.map(|g| &g.inner),
    )
}

#[pyfunction]
#[pyo3(signature = (secret, ip_hash, human_token, expected_purpose, current_ts = None, replay_guard = None))]
fn verify_human_token(
    secret: &str,
    ip_hash: &str,
    human_token: &str,
    expected_purpose: &str,
    current_ts: Option<i64>,
    replay_guard: Option<&PyChallengeReplayGuard>,
) -> bool {
    let _t = ScopedTimer::start(ModuleId::Captcha);
    let ts = current_ts.unwrap_or_else(now_unix_secs);
    opencelst_core::captcha::verify_human_token(
        secret,
        ip_hash,
        human_token,
        expected_purpose,
        ts,
        replay_guard.map(|g| &g.inner),
    )
}

// ---------------------------------------------------------------------------
// Risk Engine
// ---------------------------------------------------------------------------

#[pyclass(name = "RustAuthRiskEngine")]
struct PyAuthRiskEngine {
    inner: opencelst_core::risk::AuthRiskEngine,
    epoch: Instant,
}

impl PyAuthRiskEngine {
    #[inline]
    fn resolve_now(&self, now: Option<f64>) -> f64 {
        now.unwrap_or_else(|| self.epoch.elapsed().as_secs_f64())
    }
}

#[pymethods]
impl PyAuthRiskEngine {
    #[new]
    #[pyo3(signature = (max_keys = 12000))]
    fn new(max_keys: usize) -> Self {
        Self {
            inner: opencelst_core::risk::AuthRiskEngine::new(max_keys),
            epoch: Instant::now(),
        }
    }

    fn clear(&self) {
        self.inner.clear();
    }

    #[pyo3(signature = (ip_hash, user_id = "", now = None))]
    fn record_logout(&self, ip_hash: &str, user_id: &str, now: Option<f64>) {
        let _t = ScopedTimer::start(ModuleId::Risk);
        self.inner
            .record_logout(ip_hash, user_id, self.resolve_now(now));
    }

    #[pyo3(signature = (ip_hash, account_key = "", now = None))]
    fn record_login_failure(&self, ip_hash: &str, account_key: &str, now: Option<f64>) {
        let _t = ScopedTimer::start(ModuleId::Risk);
        self.inner
            .record_login_failure(ip_hash, account_key, self.resolve_now(now));
    }

    #[pyo3(signature = (ip_hash, user_id, verified_human = false, account_key = "", now = None))]
    fn record_login_success(
        &self,
        ip_hash: &str,
        user_id: &str,
        verified_human: bool,
        account_key: &str,
        now: Option<f64>,
    ) {
        let _t = ScopedTimer::start(ModuleId::Risk);
        self.inner.record_login_success(
            ip_hash,
            user_id,
            verified_human,
            account_key,
            self.resolve_now(now),
        );
    }

    #[pyo3(signature = (ip_hash, now = None))]
    fn record_auth_velocity(&self, ip_hash: &str, now: Option<f64>) {
        let _t = ScopedTimer::start(ModuleId::Risk);
        self.inner
            .record_auth_velocity(ip_hash, self.resolve_now(now));
    }

    #[pyo3(signature = (ip_hash, now = None))]
    fn record_reset_failure(&self, ip_hash: &str, now: Option<f64>) {
        let _t = ScopedTimer::start(ModuleId::Risk);
        self.inner
            .record_reset_failure(ip_hash, self.resolve_now(now));
    }

    #[pyo3(signature = (ip, ip_hash, headers, scene = "login", user_id = "", account_key = "", now = None, env = None, external_risk = None))]
    #[allow(clippy::too_many_arguments, clippy::type_complexity)]
    fn evaluate(
        &self,
        py: Python<'_>,
        ip: &str,
        ip_hash: &str,
        headers: Vec<(String, String)>,
        scene: &str,
        user_id: &str,
        account_key: &str,
        now: Option<f64>,
        env: Option<Vec<(String, String)>>,
        external_risk: Option<bool>,
    ) -> (i32, &'static str, bool, Vec<String>, bool, bool, String) {
        let _t = ScopedTimer::start(ModuleId::Risk);
        let t = self.resolve_now(now);
        let env_pairs = env.unwrap_or_default();
        let res = py.allow_threads(|| {
            self.inner.evaluate(
                ip,
                ip_hash,
                &headers,
                scene,
                user_id,
                account_key,
                t,
                &env_pairs,
                external_risk,
            )
        });
        (
            res.score,
            res.level,
            res.require_human_verify,
            res.reasons,
            res.is_risk_ip,
            res.is_behavioral_anomaly,
            res.summary,
        )
    }
}

// ---------------------------------------------------------------------------
// Signing & Validators
// ---------------------------------------------------------------------------

#[pyfunction]
fn md5_hex(data: &[u8]) -> String {
    let _t = ScopedTimer::start(ModuleId::Signing);
    opencelst_core::signing::md5_hex(data)
}

#[pyfunction]
fn get_mixin_key(orig: &str) -> String {
    let _t = ScopedTimer::start(ModuleId::Signing);
    opencelst_core::signing::get_mixin_key(orig)
}

#[pyfunction]
fn sign_wbi_params(
    params: Vec<(String, String)>,
    img_key: &str,
    sub_key: &str,
    wts: i64,
) -> Vec<(String, String)> {
    let _t = ScopedTimer::start(ModuleId::Signing);
    opencelst_core::signing::sign_wbi_params(&params, img_key, sub_key, wts)
}

#[pyfunction]
fn validate_bvid(raw: &str) -> PyResult<String> {
    let _t = ScopedTimer::start(ModuleId::Signing);
    opencelst_core::signing::validate_bvid(raw).map_err(PyValueError::new_err)
}

#[pyfunction]
fn validate_youtube_id(raw: &str) -> PyResult<String> {
    let _t = ScopedTimer::start(ModuleId::Signing);
    opencelst_core::signing::validate_youtube_id(raw).map_err(PyValueError::new_err)
}

#[pyfunction]
fn build_xf_signed_url(
    host: &str,
    path: &str,
    api_key: &str,
    api_secret: &str,
    unix_ts: i64,
) -> String {
    let _t = ScopedTimer::start(ModuleId::Signing);
    opencelst_core::signing::build_xf_signed_url(host, path, api_key, api_secret, unix_ts)
}

#[pyfunction]
fn verify_github_signature(secret: &str, body: &[u8], header: &str) -> bool {
    let _t = ScopedTimer::start(ModuleId::Signing);
    opencelst_core::signing::verify_github_signature(secret, body, header)
}

#[pyfunction]
#[pyo3(signature = (key, pepper = ""))]
fn hash_access_key(key: &str, pepper: &str) -> String {
    let _t = ScopedTimer::start(ModuleId::Signing);
    opencelst_core::signing::hash_access_key(key, pepper)
}

#[pyfunction]
#[pyo3(signature = (key, stored_hash, pepper = ""))]
fn verify_access_key(key: &str, stored_hash: &str, pepper: &str) -> bool {
    let _t = ScopedTimer::start(ModuleId::Signing);
    opencelst_core::signing::verify_access_key(key, stored_hash, pepper)
}

#[pyfunction]
#[pyo3(signature = (ip, pepper = ""))]
fn hash_community_ip(ip: &str, pepper: &str) -> String {
    let _t = ScopedTimer::start(ModuleId::Signing);
    opencelst_core::signing::hash_community_ip(ip, pepper)
}

// ---------------------------------------------------------------------------
// Text Ops
// ---------------------------------------------------------------------------

#[pyfunction]
#[pyo3(signature = (text, secrets = vec![], max_len = 300, collapse_ws = true))]
fn sanitize_error_text(
    text: &str,
    secrets: Vec<String>,
    max_len: usize,
    collapse_ws: bool,
) -> String {
    let _t = ScopedTimer::start(ModuleId::TextOps);
    opencelst_core::text_ops::sanitize_error_text(text, &secrets, max_len, collapse_ws)
}

#[pyfunction]
fn strip_thinking_tags(text: &str) -> String {
    let _t = ScopedTimer::start(ModuleId::TextOps);
    opencelst_core::text_ops::strip_thinking_tags(text)
}

#[pyfunction]
fn extract_json_str(py: Python<'_>, raw: &str) -> PyResult<String> {
    let _t = ScopedTimer::start(ModuleId::TextOps);
    py.allow_threads(|| opencelst_core::text_ops::extract_json_str(raw))
        .map_err(PyValueError::new_err)
}

#[pyfunction]
#[pyo3(signature = (status_code, body))]
fn is_quota_error(status_code: Option<i32>, body: &str) -> bool {
    let _t = ScopedTimer::start(ModuleId::TextOps);
    opencelst_core::text_ops::is_quota_error(status_code, body)
}

#[pyfunction]
#[pyo3(signature = (status_code, body, headers = vec![]))]
fn is_model_api_off_error(
    status_code: Option<i32>,
    body: &str,
    headers: Vec<(String, String)>,
) -> bool {
    let _t = ScopedTimer::start(ModuleId::TextOps);
    opencelst_core::text_ops::is_model_api_off_error(status_code, body, &headers)
}

#[pyfunction]
#[pyo3(signature = (status_code, body))]
fn is_model_unavailable_error(status_code: Option<i32>, body: &str) -> bool {
    let _t = ScopedTimer::start(ModuleId::TextOps);
    opencelst_core::text_ops::is_model_unavailable_error(status_code, body)
}

#[pyfunction]
fn parse_conventional(message: &str) -> Option<(String, Vec<String>, bool, String)> {
    let _t = ScopedTimer::start(ModuleId::TextOps);
    opencelst_core::text_ops::parse_conventional(message)
}

#[pyfunction]
fn classify_commit(message: &str) -> Option<(String, Vec<String>, String, bool)> {
    let _t = ScopedTimer::start(ModuleId::TextOps);
    opencelst_core::text_ops::classify_commit(message)
}

#[pyfunction]
fn extract_ticket_ids(text: &str) -> Vec<String> {
    let _t = ScopedTimer::start(ModuleId::TextOps);
    opencelst_core::text_ops::extract_ticket_ids(text)
}

#[pyfunction]
fn neutralize_markdown(text: &str) -> String {
    let _t = ScopedTimer::start(ModuleId::TextOps);
    opencelst_core::text_ops::neutralize_markdown(text)
}

#[pyfunction]
#[pyo3(signature = (ua, platform = "", platform_version = "", model = ""))]
fn summarize_user_agent(ua: &str, platform: &str, platform_version: &str, model: &str) -> String {
    let _t = ScopedTimer::start(ModuleId::TextOps);
    opencelst_core::text_ops::summarize_user_agent(ua, platform, platform_version, model)
}

#[pyfunction]
fn count_english_words(text: &str) -> usize {
    let _t = ScopedTimer::start(ModuleId::TextOps);
    opencelst_core::text_ops::count_english_words(text)
}

#[pyfunction]
fn parse_dialogue_lines(transcript: &str) -> Vec<(String, String)> {
    let _t = ScopedTimer::start(ModuleId::TextOps);
    opencelst_core::text_ops::parse_dialogue_lines(transcript)
}

// ---------------------------------------------------------------------------
// Cache, Rotators & Job Progress
// ---------------------------------------------------------------------------

struct TtlCacheInner {
    max_size: usize,
    default_ttl: f64,
    order: VecDeque<(String, u64)>,
    store: HashMap<String, (f64, u64, Py<PyAny>)>,
    next_gen: u64,
}

#[pyclass(name = "RustTTLCache")]
struct PyTTLCache {
    inner: Mutex<TtlCacheInner>,
    epoch: Instant,
}

impl PyTTLCache {
    #[inline]
    fn now(&self) -> f64 {
        self.epoch.elapsed().as_secs_f64()
    }
}

#[pymethods]
impl PyTTLCache {
    #[new]
    #[pyo3(signature = (max_size = 500, default_ttl_sec = 900.0))]
    fn new(max_size: usize, default_ttl_sec: f64) -> Self {
        Self {
            inner: Mutex::new(TtlCacheInner {
                max_size: max_size.max(1),
                default_ttl: default_ttl_sec.max(1.0),
                order: VecDeque::new(),
                store: HashMap::new(),
                next_gen: 1,
            }),
            epoch: Instant::now(),
        }
    }

    #[pyo3(signature = (key, now = None))]
    fn get(&self, py: Python<'_>, key: &str, now: Option<f64>) -> Option<Py<PyAny>> {
        let _t = ScopedTimer::start(ModuleId::Cache);
        let now = now.unwrap_or_else(|| self.now());
        let mut s = self.inner.lock().unwrap_or_else(|e| e.into_inner());
        let (exp, _gen, val) = match s.store.get(key) {
            Some((e, g, v)) => (*e, *g, v.clone_ref(py)),
            None => return None,
        };
        if now >= exp {
            s.store.remove(key);
            return None;
        }
        let gen = s.next_gen;
        s.next_gen += 1;
        if let Some(entry) = s.store.get_mut(key) {
            entry.1 = gen;
        }
        s.order.push_back((key.to_owned(), gen));
        Some(val)
    }

    #[pyo3(signature = (key, value, ttl_sec = None, now = None))]
    fn set(&self, key: &str, value: Py<PyAny>, ttl_sec: Option<f64>, now: Option<f64>) {
        let _t = ScopedTimer::start(ModuleId::Cache);
        let now = now.unwrap_or_else(|| self.now());
        let mut s = self.inner.lock().unwrap_or_else(|e| e.into_inner());
        let ttl = ttl_sec.unwrap_or(s.default_ttl).max(1.0);
        let gen = s.next_gen;
        s.next_gen += 1;
        s.store.insert(key.to_owned(), (now + ttl, gen, value));
        s.order.push_back((key.to_owned(), gen));
        while s.store.len() > s.max_size {
            if let Some((old_k, old_g)) = s.order.pop_front() {
                if s.store
                    .get(&old_k)
                    .map_or(false, |(_, cur_g, _)| *cur_g == old_g)
                {
                    s.store.remove(&old_k);
                }
            } else {
                break;
            }
        }
        if s.order.len() > s.max_size * 4 {
            let live: HashSet<(String, u64)> =
                s.store.iter().map(|(k, (_, g, _))| (k.clone(), *g)).collect();
            s.order.retain(|item| live.contains(item));
        }
    }

    fn clear(&self) {
        let mut s = self.inner.lock().unwrap_or_else(|e| e.into_inner());
        s.store.clear();
        s.order.clear();
    }

    fn __len__(&self) -> usize {
        let s = self.inner.lock().unwrap_or_else(|e| e.into_inner());
        s.store.len()
    }
}

#[pyclass(name = "RustKeyRotator")]
struct PyKeyRotator {
    inner: opencelst_core::cache::KeyRotator,
    epoch: Instant,
}

impl PyKeyRotator {
    #[inline]
    fn resolve_now(&self, now: Option<f64>) -> f64 {
        now.unwrap_or_else(|| self.epoch.elapsed().as_secs_f64())
    }
}

#[pymethods]
impl PyKeyRotator {
    #[new]
    #[pyo3(signature = (cooldown_sec = 300.0))]
    fn new(cooldown_sec: f64) -> Self {
        Self {
            inner: opencelst_core::cache::KeyRotator::new(cooldown_sec),
            epoch: Instant::now(),
        }
    }

    fn reset(&self) {
        self.inner.reset();
    }

    #[pyo3(signature = (api_key, cooldown_sec = None, now = None))]
    fn mark_cooldown(&self, api_key: &str, cooldown_sec: Option<f64>, now: Option<f64>) {
        let _t = ScopedTimer::start(ModuleId::Cache);
        self.inner
            .mark_cooldown(api_key, cooldown_sec, self.resolve_now(now));
    }

    #[pyo3(signature = (api_key, now = None))]
    fn is_cooling_down(&self, api_key: &str, now: Option<f64>) -> bool {
        let _t = ScopedTimer::start(ModuleId::Cache);
        self.inner.is_cooling_down(api_key, self.resolve_now(now))
    }

    #[pyo3(signature = (keys, now = None))]
    fn ordered_keys(&self, keys: Vec<String>, now: Option<f64>) -> Vec<String> {
        let _t = ScopedTimer::start(ModuleId::Cache);
        self.inner.ordered_keys(&keys, self.resolve_now(now))
    }
}

#[pyclass(name = "RustXfKeyRotator")]
struct PyXfKeyRotator {
    inner: opencelst_core::cache::XfKeyRotator,
    epoch: Instant,
}

impl PyXfKeyRotator {
    #[inline]
    fn resolve_now(&self, now: Option<f64>) -> f64 {
        now.unwrap_or_else(|| self.epoch.elapsed().as_secs_f64())
    }
}

#[pymethods]
impl PyXfKeyRotator {
    #[new]
    fn new() -> Self {
        Self {
            inner: opencelst_core::cache::XfKeyRotator::new(),
            epoch: Instant::now(),
        }
    }

    fn reset(&self) {
        self.inner.reset();
    }

    #[pyo3(signature = (app_ids, now = None))]
    fn next_available_index(&self, app_ids: Vec<String>, now: Option<f64>) -> Option<usize> {
        let _t = ScopedTimer::start(ModuleId::Cache);
        self.inner
            .next_available_index(&app_ids, self.resolve_now(now))
    }

    #[pyo3(signature = (app_id, code, now = None, utc_ts = None))]
    fn mark_error(
        &self,
        app_id: &str,
        code: Option<i32>,
        now: Option<f64>,
        utc_ts: Option<i64>,
    ) -> bool {
        let _t = ScopedTimer::start(ModuleId::Cache);
        self.inner.mark_error(
            app_id,
            code,
            self.resolve_now(now),
            utc_ts.unwrap_or_else(now_unix_secs),
        )
    }
}

#[pyfunction]
#[pyo3(signature = (steps, status, prev, section = "full"))]
fn compute_job_progress(
    steps: Vec<(String, String, f64)>,
    status: &str,
    prev: i32,
    section: &str,
) -> i32 {
    let _t = ScopedTimer::start(ModuleId::Cache);
    opencelst_core::cache::compute_job_progress(&steps, status, prev, section)
}

// ---------------------------------------------------------------------------
// Mail
// ---------------------------------------------------------------------------

#[pyfunction]
fn next_utc_day_ts(now: f64) -> f64 {
    let _t = ScopedTimer::start(ModuleId::Mail);
    opencelst_core::mail::next_utc_day_ts(now)
}

#[pyfunction]
fn next_utc_month_ts(now: f64) -> f64 {
    let _t = ScopedTimer::start(ModuleId::Mail);
    opencelst_core::mail::next_utc_month_ts(now)
}

#[pyfunction]
#[pyo3(signature = (status_code, body_text = "", retry_after = "", err_cd = 120, rate_cd = 300, auth_cd = 1800, now = None))]
#[allow(clippy::too_many_arguments)]
fn classify_http_failure(
    status_code: i32,
    body_text: &str,
    retry_after: &str,
    err_cd: i64,
    rate_cd: i64,
    auth_cd: i64,
    now: Option<f64>,
) -> (&'static str, f64) {
    let _t = ScopedTimer::start(ModuleId::Mail);
    let ts = now.unwrap_or_else(|| now_unix_secs() as f64);
    opencelst_core::mail::classify_http_failure(
        status_code,
        body_text,
        retry_after,
        err_cd,
        rate_cd,
        auth_cd,
        ts,
    )
}

// ---------------------------------------------------------------------------
// Brand & Hashing
// ---------------------------------------------------------------------------

#[pyfunction]
#[pyo3(signature = (source_path, target_size = 1024))]
fn extract_transparent_logo_rgba(
    py: Python<'_>,
    source_path: &str,
    target_size: u32,
) -> PyResult<(Py<PyBytes>, u32, u32, f64)> {
    let _t = ScopedTimer::start(ModuleId::Brand);
    let (rgba, w, h, ratio) = py
        .allow_threads(|| {
            opencelst_core::brand::extract_transparent_logo_rgba(Path::new(source_path), target_size)
        })
        .map_err(PyValueError::new_err)?;
    Ok((PyBytes::new(py, &rgba).unbind(), w, h, ratio))
}

#[pyfunction]
fn build_monochrome_silhouette_rgba(
    py: Python<'_>,
    rgba: &[u8],
    width: u32,
    height: u32,
) -> (Py<PyBytes>, u32, u32) {
    let _t = ScopedTimer::start(ModuleId::Brand);
    let (out, w, h) = py.allow_threads(|| {
        opencelst_core::brand::build_monochrome_silhouette_rgba(rgba, width, height)
    });
    (PyBytes::new(py, &out).unbind(), w, h)
}

#[pyfunction]
#[pyo3(signature = (rgba, width, height, canvas_size, fill_ratio, bg = (0, 0, 0, 0), trim = true))]
#[allow(clippy::too_many_arguments)]
fn fit_centered_rgba(
    py: Python<'_>,
    rgba: &[u8],
    width: u32,
    height: u32,
    canvas_size: u32,
    fill_ratio: f64,
    bg: (u8, u8, u8, u8),
    trim: bool,
) -> PyResult<Py<PyBytes>> {
    let _t = ScopedTimer::start(ModuleId::Brand);
    let out = py
        .allow_threads(|| {
            opencelst_core::brand::fit_centered_rgba(
                rgba,
                width,
                height,
                canvas_size,
                fill_ratio,
                [bg.0, bg.1, bg.2, bg.3],
                trim,
            )
        })
        .map_err(PyValueError::new_err)?;
    Ok(PyBytes::new(py, &out).unbind())
}

#[pyfunction]
fn compute_sha256_file_hex(py: Python<'_>, path: &str) -> PyResult<String> {
    let _t = ScopedTimer::start(ModuleId::Brand);
    py.allow_threads(|| opencelst_core::brand::compute_sha256_file_hex(Path::new(path)))
        .map_err(PyValueError::new_err)
}

#[pymodule]
fn opencelst_native(m: &Bound<'_, PyModule>) -> PyResult<()> {
    // Metadata & telemetry
    m.add_function(wrap_pyfunction!(version, m)?)?;
    m.add_function(wrap_pyfunction!(enabled_modules, m)?)?;
    m.add_function(wrap_pyfunction!(telemetry_snapshot, m)?)?;
    m.add_function(wrap_pyfunction!(build_info, m)?)?;
    // PCM
    m.add_function(wrap_pyfunction!(decode_pcm_b64, m)?)?;
    m.add_function(wrap_pyfunction!(compute_rms_level, m)?)?;
    m.add_function(wrap_pyfunction!(split_pcm_by_silence, m)?)?;
    m.add_function(wrap_pyfunction!(format_english_ise_text, m)?)?;
    m.add_function(wrap_pyfunction!(build_ise_audio_frame, m)?)?;
    m.add_function(wrap_pyfunction!(build_ise_audio_frames, m)?)?;
    m.add_function(wrap_pyfunction!(build_iat_audio_frames, m)?)?;
    // Crypto
    m.add_function(wrap_pyfunction!(hash_password, m)?)?;
    m.add_function(wrap_pyfunction!(verify_argon2_password, m)?)?;
    m.add_function(wrap_pyfunction!(leading_zero_bits, m)?)?;
    m.add_function(wrap_pyfunction!(solve_challenge, m)?)?;
    m.add_function(wrap_pyfunction!(verify_challenge_core, m)?)?;
    // Avatar
    m.add_function(wrap_pyfunction!(sanitize_avatar_bytes, m)?)?;
    // Pack & Fonts
    m.add_function(wrap_pyfunction!(validate_zip_pack, m)?)?;
    m.add_function(wrap_pyfunction!(validate_zip_packs_parallel, m)?)?;
    m.add_function(wrap_pyfunction!(repack_zip_with_overrides, m)?)?;
    m.add_function(wrap_pyfunction!(verify_font_coverage, m)?)?;
    // Captcha & Human Slider
    m.add_function(wrap_pyfunction!(generate_captcha_code, m)?)?;
    m.add_function(wrap_pyfunction!(render_graphic_captcha_png, m)?)?;
    m.add_function(wrap_pyfunction!(issue_graphic_captcha, m)?)?;
    m.add_function(wrap_pyfunction!(verify_graphic_captcha, m)?)?;
    m.add_function(wrap_pyfunction!(consume_graphic_captcha, m)?)?;
    m.add_function(wrap_pyfunction!(issue_human_challenge, m)?)?;
    m.add_function(wrap_pyfunction!(verify_human_slider, m)?)?;
    m.add_function(wrap_pyfunction!(verify_human_token, m)?)?;
    // Signing & Validators
    m.add_function(wrap_pyfunction!(md5_hex, m)?)?;
    m.add_function(wrap_pyfunction!(get_mixin_key, m)?)?;
    m.add_function(wrap_pyfunction!(sign_wbi_params, m)?)?;
    m.add_function(wrap_pyfunction!(validate_bvid, m)?)?;
    m.add_function(wrap_pyfunction!(validate_youtube_id, m)?)?;
    m.add_function(wrap_pyfunction!(build_xf_signed_url, m)?)?;
    m.add_function(wrap_pyfunction!(verify_github_signature, m)?)?;
    m.add_function(wrap_pyfunction!(hash_access_key, m)?)?;
    m.add_function(wrap_pyfunction!(verify_access_key, m)?)?;
    m.add_function(wrap_pyfunction!(hash_community_ip, m)?)?;
    // Text Ops
    m.add_function(wrap_pyfunction!(sanitize_error_text, m)?)?;
    m.add_function(wrap_pyfunction!(strip_thinking_tags, m)?)?;
    m.add_function(wrap_pyfunction!(extract_json_str, m)?)?;
    m.add_function(wrap_pyfunction!(is_quota_error, m)?)?;
    m.add_function(wrap_pyfunction!(is_model_api_off_error, m)?)?;
    m.add_function(wrap_pyfunction!(is_model_unavailable_error, m)?)?;
    m.add_function(wrap_pyfunction!(parse_conventional, m)?)?;
    m.add_function(wrap_pyfunction!(classify_commit, m)?)?;
    m.add_function(wrap_pyfunction!(extract_ticket_ids, m)?)?;
    m.add_function(wrap_pyfunction!(neutralize_markdown, m)?)?;
    m.add_function(wrap_pyfunction!(summarize_user_agent, m)?)?;
    m.add_function(wrap_pyfunction!(count_english_words, m)?)?;
    m.add_function(wrap_pyfunction!(parse_dialogue_lines, m)?)?;
    // Cache, Rotators & Job Progress
    m.add_function(wrap_pyfunction!(compute_job_progress, m)?)?;
    // Mail
    m.add_function(wrap_pyfunction!(next_utc_day_ts, m)?)?;
    m.add_function(wrap_pyfunction!(next_utc_month_ts, m)?)?;
    m.add_function(wrap_pyfunction!(classify_http_failure, m)?)?;
    // Brand & Hashing
    m.add_function(wrap_pyfunction!(extract_transparent_logo_rgba, m)?)?;
    m.add_function(wrap_pyfunction!(build_monochrome_silhouette_rgba, m)?)?;
    m.add_function(wrap_pyfunction!(fit_centered_rgba, m)?)?;
    m.add_function(wrap_pyfunction!(compute_sha256_file_hex, m)?)?;
    // Classes
    m.add_class::<PySlidingWindowLimiter>()?;
    m.add_class::<PyChallengeReplayGuard>()?;
    m.add_class::<PyAuthRiskEngine>()?;
    m.add_class::<PyTTLCache>()?;
    m.add_class::<PyKeyRotator>()?;
    m.add_class::<PyXfKeyRotator>()?;
    Ok(())
}
