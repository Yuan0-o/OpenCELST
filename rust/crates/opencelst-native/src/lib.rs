use std::collections::HashSet;
use std::path::{Path, PathBuf};
use std::time::Instant;

use opencelst_core::pcm::PcmError;
use opencelst_core::rate_limit::{ChallengeReplayGuard, SlidingWindowLimiter};
use pyo3::exceptions::PyValueError;
use pyo3::prelude::*;
use pyo3::types::PyBytes;

#[pyfunction]
fn version() -> &'static str {
    opencelst_core::VERSION
}

#[pyfunction]
fn enabled_modules() -> Vec<&'static str> {
    opencelst_core::ENABLED_MODULES.to_vec()
}

#[pyfunction]
fn decode_pcm_b64(py: Python<'_>, b64: &str, max_bytes: usize) -> PyResult<Py<PyBytes>> {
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
    opencelst_core::pcm::format_english_ise_text(category, raw_text)
}

#[pyfunction]
fn build_ise_audio_frame(aus: i32, status: i32, pcm_chunk: &[u8]) -> String {
    opencelst_core::pcm::build_ise_audio_frame(aus, status, pcm_chunk)
}

#[pyfunction]
#[pyo3(signature = (pcm, chunk_size = 3840))]
fn build_ise_audio_frames(py: Python<'_>, pcm: &[u8], chunk_size: usize) -> Vec<String> {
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
    py.allow_threads(|| opencelst_core::pcm::build_iat_audio_frames(app_id, pcm, chunk_size))
}

#[pyfunction]
fn hash_password(py: Python<'_>, password: &str) -> PyResult<String> {
    py.allow_threads(|| opencelst_core::crypto::hash_password(password))
        .map_err(PyValueError::new_err)
}

#[pyfunction]
fn verify_argon2_password(py: Python<'_>, password: &str, stored_hash: &str) -> bool {
    py.allow_threads(|| opencelst_core::crypto::verify_argon2_password(password, stored_hash))
}

#[pyfunction]
fn leading_zero_bits(digest: &[u8]) -> u32 {
    opencelst_core::crypto::leading_zero_bits(digest)
}

#[pyfunction]
fn solve_challenge(py: Python<'_>, challenge: &str, difficulty: u32) -> String {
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
    opencelst_core::crypto::verify_challenge_core(secret, token, nonce, max_age, current_ts)
}

#[pyfunction]
fn sanitize_avatar_bytes(py: Python<'_>, data_b64: &str) -> PyResult<(Py<PyBytes>, &'static str)> {
    let (bytes, ext) = py
        .allow_threads(|| opencelst_core::avatar::sanitize_avatar_bytes(data_b64))
        .map_err(PyValueError::new_err)?;
    Ok((PyBytes::new(py, &bytes).unbind(), ext))
}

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
        self.inner.hit(key, self.resolve_now(now))
    }

    #[pyo3(signature = (key, now = None))]
    fn retry_after(&self, key: &str, now: Option<f64>) -> i64 {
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

    fn mark_if_unused(&self, token: &str, exp_ts: i64, current_ts: i64) -> bool {
        self.inner.mark_if_unused(token, exp_ts, current_ts)
    }
}

#[pyfunction]
fn validate_zip_pack(py: Python<'_>, path: &str) -> Vec<String> {
    py.allow_threads(|| opencelst_core::pack::validate_zip_pack(Path::new(path)))
}

#[pyfunction]
fn validate_zip_packs_parallel(py: Python<'_>, paths: Vec<String>) -> Vec<(String, Vec<String>)> {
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
    py.allow_threads(|| opencelst_core::fonts::verify_font_coverage(Path::new(root)))
        .map_err(PyValueError::new_err)
}

#[pymodule]
fn opencelst_native(m: &Bound<'_, PyModule>) -> PyResult<()> {
    m.add_function(wrap_pyfunction!(version, m)?)?;
    m.add_function(wrap_pyfunction!(enabled_modules, m)?)?;
    m.add_function(wrap_pyfunction!(decode_pcm_b64, m)?)?;
    m.add_function(wrap_pyfunction!(compute_rms_level, m)?)?;
    m.add_function(wrap_pyfunction!(split_pcm_by_silence, m)?)?;
    m.add_function(wrap_pyfunction!(format_english_ise_text, m)?)?;
    m.add_function(wrap_pyfunction!(build_ise_audio_frame, m)?)?;
    m.add_function(wrap_pyfunction!(build_ise_audio_frames, m)?)?;
    m.add_function(wrap_pyfunction!(build_iat_audio_frames, m)?)?;
    m.add_function(wrap_pyfunction!(hash_password, m)?)?;
    m.add_function(wrap_pyfunction!(verify_argon2_password, m)?)?;
    m.add_function(wrap_pyfunction!(leading_zero_bits, m)?)?;
    m.add_function(wrap_pyfunction!(solve_challenge, m)?)?;
    m.add_function(wrap_pyfunction!(verify_challenge_core, m)?)?;
    m.add_function(wrap_pyfunction!(sanitize_avatar_bytes, m)?)?;
    m.add_function(wrap_pyfunction!(validate_zip_pack, m)?)?;
    m.add_function(wrap_pyfunction!(validate_zip_packs_parallel, m)?)?;
    m.add_function(wrap_pyfunction!(repack_zip_with_overrides, m)?)?;
    m.add_function(wrap_pyfunction!(verify_font_coverage, m)?)?;
    m.add_class::<PySlidingWindowLimiter>()?;
    m.add_class::<PyChallengeReplayGuard>()?;
    Ok(())
}
