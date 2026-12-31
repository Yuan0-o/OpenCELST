#!/usr/bin/env python3
"""Split composite Part B audio timestamps in all 48 built-in real CELST papers
into clean single-play segments with explicit playCount=2 and gapMs=5000.

Usage:
  python3 tools/split_real_paper_partb.py [--dry-run] [--ids 2023-A,2016-A]
  python3 tools/split_real_paper_partb.py --verify
"""
from __future__ import annotations

import argparse
import concurrent.futures
import json
import subprocess
import urllib.request
from pathlib import Path
from typing import Any

import numpy as np

ROOT_DIR = Path(__file__).resolve().parent.parent
ASSETS_PAPERS_DIR = ROOT_DIR / "assets" / "papers"
PUBLIC_REAL_DIR = ROOT_DIR / "papers" / "real"
VPS_MEDIA_DIR = Path("/home/hatch/workspace/opencelst-papers/vps-media/papers")
CACHE_DIR = Path("/tmp/partb_m4a_cache")

SAMPLE_RATE = 16000
FRAME_HZ = 50  # 20ms frames
HOP = SAMPLE_RATE // FRAME_HZ


def pearson_corr(a: np.ndarray, b: np.ndarray) -> float:
    if len(a) != len(b) or len(a) < 5:
        return -1.0
    az = a - float(np.mean(a))
    bz = b - float(np.mean(b))
    denom = float(np.sqrt(np.sum(az * az) * np.sum(bz * bz)))
    if denom < 1e-9:
        return -1.0
    return float(np.sum(az * bz) / denom)


def decode_envelope(audio_path: Path) -> tuple[np.ndarray, float]:
    """Decode full audio file to 50Hz RMS envelope array and exact duration in seconds."""
    cmd = [
        "ffmpeg",
        "-hide_banner",
        "-loglevel",
        "error",
        "-i",
        str(audio_path),
        "-vn",
        "-ac",
        "1",
        "-ar",
        str(SAMPLE_RATE),
        "-f",
        "s16le",
        "-",
    ]
    raw = subprocess.check_output(cmd)
    samples = np.frombuffer(raw, dtype=np.int16).astype(np.float32)
    duration_sec = len(samples) / float(SAMPLE_RATE)
    n_frames = len(samples) // HOP
    if n_frames == 0:
        return np.zeros(0, dtype=np.float32), duration_sec
    framed = samples[: n_frames * HOP].reshape(n_frames, HOP)
    env = np.sqrt(np.mean(framed * framed, axis=1))
    return env, duration_sec


def env_db_relative(env: np.ndarray) -> np.ndarray:
    peak = float(np.max(env)) if len(env) > 0 else 0.0
    if peak < 1e-9:
        return np.full(len(env), -120.0, dtype=np.float32)
    return 20.0 * np.log10(np.maximum(env, 1e-9) / peak)


def find_silence_runs(
    db: np.ndarray, *, thresh_db: float = -35.0, min_frames: int = 18
) -> list[tuple[int, int]]:
    """Return list of (start_frame, end_frame_exclusive) where db < thresh_db."""
    quiet = db < thresh_db
    runs: list[tuple[int, int]] = []
    start: int | None = None
    for i, q in enumerate(quiet):
        if q and start is None:
            start = i
        elif not q and start is not None:
            if i - start >= min_frames:
                runs.append((start, i))
            start = None
    if start is not None and len(quiet) - start >= min_frames:
        runs.append((start, len(quiet)))
    return runs


def trim_leading_silence(db: np.ndarray, s: int, e: int, *, thresh_db: float = -35.0) -> int:
    for i in range(s, e):
        if db[i] >= thresh_db:
            return i
    return s


def trim_trailing_silence(db: np.ndarray, s: int, e: int, *, thresh_db: float = -35.0) -> int:
    for i in range(e - 1, s - 1, -1):
        if db[i] >= thresh_db:
            return i + 1
    return e


def split_three_question_reply(
    env: np.ndarray,
    orig_start: float,
    orig_end: float,
    file_dur: float,
    *,
    thresh_db: float = -35.0,
) -> dict[str, Any]:
    """Find clean single-play (Play 1) bounds inside a composite 3Q reply segment."""
    n = len(env)
    s0 = max(0, int(round(orig_start * FRAME_HZ)))
    e0 = min(n, int(round(orig_end * FRAME_HZ)))
    if e0 - s0 < 10 * FRAME_HZ:
        raise ValueError(f"3Q segment too short: {orig_start:.2f}..{orig_end:.2f}")

    seg_env = env[s0:e0]
    seg_db = env_db_relative(seg_env)
    # Trim leading silence
    sp_start_rel = trim_leading_silence(seg_db, 0, len(seg_db), thresh_db=thresh_db)
    # Also ensure we don't accidentally include a tiny click before speech if followed by >1s silence
    sp_start_abs = s0 + sp_start_rel
    avail = e0 - sp_start_abs
    if avail < 10 * FRAME_HZ:
        raise ValueError(f"3Q speech too short after trim: {sp_start_abs / FRAME_HZ:.2f}..{orig_end:.2f}")

    tpl_len = min(12 * FRAME_HZ, int(avail * 0.35))
    tpl_len = max(4 * FRAME_HZ, tpl_len)
    tpl = env[sp_start_abs : sp_start_abs + tpl_len]
    tpl_z = tpl - float(np.mean(tpl))
    tpl_norm = float(np.sqrt(np.sum(tpl_z * tpl_z)))
    if tpl_norm < 1e-9:
        raise ValueError(f"3Q template has zero energy: {orig_start:.2f}..{orig_end:.2f}")

    search_lo = sp_start_abs + 8 * FRAME_HZ
    search_hi = e0 - tpl_len
    if search_hi <= search_lo:
        search_hi = e0 - max(2 * FRAME_HZ, tpl_len // 2)

    best_idx = -1
    best_tpl_r = -1.0
    for idx in range(search_lo, search_hi + 1):
        end_idx = min(e0, idx + tpl_len)
        w_len = end_idx - idx
        if w_len < tpl_len:
            cand = env[idx:end_idx]
            tz = tpl[:w_len] - float(np.mean(tpl[:w_len]))
            cz = cand - float(np.mean(cand))
            denom = float(np.sqrt(np.sum(tz * tz) * np.sum(cz * cz)))
            r = float(np.sum(tz * cz) / denom) if denom > 1e-9 else -1.0
        else:
            cand = env[idx : idx + tpl_len]
            cz = cand - float(np.mean(cand))
            denom = tpl_norm * float(np.sqrt(np.sum(cz * cz)))
            r = float(np.sum(tpl_z * cz) / denom) if denom > 1e-9 else -1.0
        if r > best_tpl_r:
            best_tpl_r = r
            best_idx = idx

    if best_idx < 0:
        raise ValueError(f"3Q no candidate play2 start in {orig_start:.2f}..{orig_end:.2f}")

    t_play2_start = best_idx
    # Walk backwards from t_play2_start across quiet frames to locate Play 1 end
    p1_end = t_play2_start
    rel_p2 = t_play2_start - s0
    for i in range(rel_p2 - 1, sp_start_rel, -1):
        if seg_db[i] >= thresh_db:
            p1_end = s0 + i + 1
            break

    # Refine t_play2_start forward to actual speech onset after the gap (handles small silence pad at sp_start_abs)
    p2_onset = t_play2_start
    for i in range(max(0, t_play2_start - s0), len(seg_db)):
        if seg_db[i] >= thresh_db:
            p2_onset = s0 + i
            break

    # Ensure gap is quiet: if p1_end == t_play2_start, search local quietest trough in [t_play2_start - 5s, t_play2_start]
    if t_play2_start - p1_end < int(0.25 * FRAME_HZ):
        w_lo = max(sp_start_abs + 8 * FRAME_HZ, t_play2_start - 5 * FRAME_HZ)
        win_db = env_db_relative(env[w_lo : t_play2_start + 1])
        runs = find_silence_runs(win_db, thresh_db=-30.0, min_frames=12)
        if runs:
            longest = max(runs, key=lambda r: r[1] - r[0])
            p1_end = w_lo + longest[0]
            p2_onset = w_lo + longest[1]

    p1_dur = (p1_end - sp_start_abs) / FRAME_HZ
    gap_dur = (p2_onset - p1_end) / FRAME_HZ
    # Use the template argmax lag (with small +/-3 frame refinement) so 1-2 frame
    # threshold differences between sp_start_abs and p2_onset never skew correlation.
    base_lag = best_idx - sp_start_abs
    full_r = -1.0
    for delta in range(-3, 4):
        lag_frames = base_lag + delta
        if lag_frames <= 0:
            continue
        cmp_len = min(p1_end - sp_start_abs, e0 - (sp_start_abs + lag_frames))
        if cmp_len < 4 * FRAME_HZ:
            continue
        cand_r = pearson_corr(
            env[sp_start_abs : sp_start_abs + cmp_len],
            env[sp_start_abs + lag_frames : sp_start_abs + lag_frames + cmp_len],
        )
        if cand_r > full_r:
            full_r = cand_r
    if full_r < -0.5:
        cmp_len = min(p1_end - sp_start_abs, max(0, e0 - t_play2_start))
        full_r = pearson_corr(
            env[sp_start_abs : sp_start_abs + cmp_len],
            env[t_play2_start : t_play2_start + cmp_len],
        )

    if not (10.0 <= p1_dur <= 42.0):
        raise ValueError(
            f"3Q p1_dur={p1_dur:.2f}s out of [10, 42] (orig={orig_start:.2f}..{orig_end:.2f}, gap={gap_dur:.2f}s, r={full_r:.3f}, tpl_r={best_tpl_r:.3f})"
        )
    if not (0.30 <= gap_dur <= 5.50):
        raise ValueError(
            f"3Q gap={gap_dur:.2f}s out of [0.30, 5.50] (orig={orig_start:.2f}..{orig_end:.2f}, p1={p1_dur:.2f}s, r={full_r:.3f}, tpl_r={best_tpl_r:.3f})"
        )
    if full_r < 0.80:
        raise ValueError(
            f"3Q low corr={full_r:.3f} (tpl_r={best_tpl_r:.3f}, orig={orig_start:.2f}..{orig_end:.2f}, p1={p1_dur:.2f}s, gap={gap_dur:.2f}s)"
        )

    new_start = round(max(orig_start, (sp_start_abs / FRAME_HZ) - 0.15), 2)
    new_end = round(min(file_dur, (p2_onset / FRAME_HZ) - 0.10, (p1_end / FRAME_HZ) + 0.25), 2)
    if new_end <= new_start + 9.0:
        raise ValueError(f"3Q invalid padded window {new_start:.2f}..{new_end:.2f}")

    return {
        "startSec": new_start,
        "endSec": new_end,
        "play1DurSec": round(p1_dur, 2),
        "gapDurSec": round(gap_dur, 2),
        "corr": round(full_r, 3),
        "tplCorr": round(best_tpl_r, 3),
        "speechStartSec": round(sp_start_abs / FRAME_HZ, 2),
        "speechEndSec": round(p1_end / FRAME_HZ, 2),
        "play2StartSec": round(p2_onset / FRAME_HZ, 2),
    }


def _describe_bursts(env: np.ndarray, s: int, e: int, thresh_db: float = -35.0) -> list[tuple[float, float, float]]:
    seg_db = env_db_relative(env[s:e])
    runs = find_silence_runs(seg_db, thresh_db=thresh_db, min_frames=12)
    bursts: list[tuple[float, float, float]] = []
    prev = 0
    for rs, re_ in runs:
        if rs - prev >= 5:
            bursts.append((round((s + prev) / FRAME_HZ, 2), round((s + rs) / FRAME_HZ, 2), round((rs - prev) / FRAME_HZ, 2)))
        prev = re_
    if len(seg_db) - prev >= 5:
        bursts.append((round((s + prev) / FRAME_HZ, 2), round((s + len(seg_db)) / FRAME_HZ, 2), round((len(seg_db) - prev) / FRAME_HZ, 2)))
    return bursts


def _score_five_answer_candidates(
    env: np.ndarray,
    seg_db: np.ndarray,
    s0: int,
    sp_end_abs: int,
    *,
    thresh_db: float,
    min_gap_frames: int,
    max_q_len_frames: int = int(10.0 * FRAME_HZ),
    min_q_len_frames: int = int(0.8 * FRAME_HZ),
    min_gap_sec: float = 0.20,
) -> dict[str, Any] | None:
    """Find best (p1_start, p1_end, p2_start, p2_end) repeating question right before sp_end_abs."""
    search_left = max(s0, sp_end_abs - max_q_len_frames - int(0.8 * FRAME_HZ))
    rel_left = search_left - s0
    rel_end = sp_end_abs - s0
    runs = find_silence_runs(seg_db[rel_left:rel_end], thresh_db=thresh_db, min_frames=min_gap_frames)

    cand_p2_starts: list[tuple[int, int]] = []  # (p2_start_abs, gap_len_frames)
    for rs, re_ in runs:
        p2_start_abs = search_left + re_
        q_len = sp_end_abs - p2_start_abs
        if min_q_len_frames <= q_len <= max_q_len_frames:
            cand_p2_starts.append((p2_start_abs, re_ - rs))

    best: dict[str, Any] | None = None
    best_score = -1.0

    for p2_start_abs, _gap_frames in cand_p2_starts:
        q_len = sp_end_abs - p2_start_abs
        p2_vec = env[p2_start_abs:sp_end_abs]
        # Play 1 must end in [p2_start_abs - 4.5s, p2_start_abs - min_gap_sec]
        p1_start_lo = max(s0, p2_start_abs - int(4.5 * FRAME_HZ) - q_len)
        p1_start_hi = min(p2_start_abs - int(min_gap_sec * FRAME_HZ) - q_len, len(env) - q_len)
        if p1_start_hi < p1_start_lo:
            continue

        for p1_start_abs in range(p1_start_lo, p1_start_hi + 1):
            p1_end_abs = p1_start_abs + q_len
            gap_dur = (p2_start_abs - p1_end_abs) / FRAME_HZ
            if not (min_gap_sec <= gap_dur <= 4.50):
                continue
            r = pearson_corr(env[p1_start_abs:p1_end_abs], p2_vec)
            if r < 0.70:
                continue
            # Prefer silence immediately before p1_start_abs so we match the full question rather than a tail
            lead_bonus = 0.0
            lead_lo = max(s0, p1_start_abs - int(0.35 * FRAME_HZ))
            if p1_start_abs > lead_lo:
                lead_quiet_frac = float(np.mean(seg_db[lead_lo - s0 : p1_start_abs - s0] < thresh_db))
                lead_bonus = 0.05 * lead_quiet_frac
            elif p1_start_abs == s0:
                lead_bonus = 0.02
            # Small bonus for quiet gap between p1_end_abs and p2_start_abs
            gap_quiet_frac = float(np.mean(seg_db[p1_end_abs - s0 : p2_start_abs - s0] < thresh_db))
            if gap_quiet_frac < 0.70:
                continue
            score = r + lead_bonus + 0.03 * gap_quiet_frac
            if score > best_score:
                best_score = score
                best = {
                    "p1_start": p1_start_abs,
                    "p1_end": p1_end_abs,
                    "p2_start": p2_start_abs,
                    "p2_end": sp_end_abs,
                    "corr": r,
                    "gap_dur": gap_dur,
                    "q_dur": q_len / FRAME_HZ,
                }
    return best


def refine_speech_tail_end(
    env: np.ndarray,
    seg_start_frame: int,
    speech_end_frame: int,
    file_dur: float,
    *,
    tail_thresh_db: float = -48.0,
    silence_hold_sec: float = 0.50,
    pad_sec: float = 0.90,
    max_extend_sec: float = 2.5,
    next_sound_guard_sec: float = 0.25,
) -> float:
    """Extend a speech segment end to preserve soft trailing consonants/intonation tails."""
    n = len(env)
    s_idx = max(0, min(n, seg_start_frame))
    e_idx = max(s_idx, min(n, speech_end_frame))
    pk_end = min(n, e_idx + int(1.0 * FRAME_HZ))
    pk = float(np.max(env[s_idx:pk_end])) if pk_end > s_idx else 0.0
    if pk < 1e-9:
        return round(min(file_dur, (e_idx / FRAME_HZ) + pad_sec), 2)

    scan_start = max(s_idx, e_idx - 15)
    scan_end = min(n, e_idx + int(round(max_extend_sec * FRAME_HZ)))
    hold_frames = max(1, int(round(silence_hold_sec * FRAME_HZ)))

    last_active = e_idx
    quiet_run = 0
    if scan_end > scan_start:
        db_arr = 20.0 * np.log10(np.maximum(env[scan_start:scan_end], 1e-9) / pk)
        for off, db in enumerate(db_arr):
            if db > tail_thresh_db:
                last_active = scan_start + off + 1
                quiet_run = 0
            else:
                quiet_run += 1
                if quiet_run >= hold_frames:
                    break

    tail_end = min(n, last_active + int(10.0 * FRAME_HZ))
    next_sound_sec = file_dur
    if tail_end > last_active:
        after_db = 20.0 * np.log10(np.maximum(env[last_active:tail_end], 1e-9) / pk)
        if len(after_db) >= 4:
            above = after_db > -36.0
            for i in range(len(after_db) - 3):
                if int(np.sum(above[i : i + 6])) >= 4:
                    next_sound_sec = (last_active + i) / FRAME_HZ
                    break

    cap_next = (next_sound_sec - next_sound_guard_sec) if next_sound_sec < file_dur else file_dur
    end_sec = min(file_dur, cap_next, (last_active / FRAME_HZ) + pad_sec)
    return round(end_sec, 2)


def split_five_answer_question(
    env: np.ndarray,
    orig_start: float,
    orig_end: float,
    prev_bound: float,
    file_dur: float,
    *,
    thresh_db: float = -35.0,
) -> dict[str, Any]:
    """Find clean single-play (Play 2) bounds for a Part B 5A question ending near orig_end."""
    n = len(env)
    win_start_sec = max(0.0, max(prev_bound, orig_end - 24.0))
    win_end_sec = min(file_dur, orig_end + 2.5)
    s0 = max(0, int(round(win_start_sec * FRAME_HZ)))
    e0 = min(n, int(round(win_end_sec * FRAME_HZ)))
    if e0 - s0 < 3 * FRAME_HZ:
        raise ValueError(f"5A search window too short: {win_start_sec:.2f}..{win_end_sec:.2f}")

    seg_db = env_db_relative(env[s0:e0])
    # Scan forward across continuous speech past orig_end (stops after 0.50s quiet) so
    # clipped legacy orig_end timestamps do not truncate Play 2 during matching.
    fwd_start_rel = max(0, min(len(seg_db) - 1, int(round((orig_end - 0.3) * FRAME_HZ)) - s0))
    fwd_cap_rel = min(len(seg_db), int(round((orig_end + 1.5) * FRAME_HZ)) - s0)
    trim_end_rel = max(1, min(len(seg_db), int(round(min(file_dur, orig_end + 0.4) * FRAME_HZ)) - s0))
    if fwd_cap_rel > fwd_start_rel:
        hold_frames = int(0.50 * FRAME_HZ)
        quiet_run = 0
        last_sp_rel = fwd_start_rel
        for rel_i in range(fwd_start_rel, fwd_cap_rel):
            if seg_db[rel_i] >= thresh_db:
                last_sp_rel = rel_i + 1
                quiet_run = 0
            else:
                quiet_run += 1
                if quiet_run >= hold_frames:
                    break
        trim_end_rel = max(trim_end_rel, last_sp_rel)

    sp_end_rel = trim_trailing_silence(seg_db, 0, max(1, trim_end_rel), thresh_db=thresh_db)
    sp_end_abs = s0 + sp_end_rel

    best = _score_five_answer_candidates(
        env, seg_db, s0, sp_end_abs, thresh_db=thresh_db, min_gap_frames=16, min_gap_sec=0.30
    )
    if best is None or best["corr"] < 0.75:
        # Relax gap length/threshold for tightly spaced or noisier recordings (e.g. 2026-C 5A[2] = 0.26s)
        seg_db_relaxed = env_db_relative(env[s0:e0])
        alt = _score_five_answer_candidates(
            env, seg_db_relaxed, s0, sp_end_abs, thresh_db=-30.0, min_gap_frames=10, min_gap_sec=0.20
        )
        if alt is not None and (best is None or alt["corr"] > best["corr"]):
            best = alt

    if best is None or best["corr"] < 0.75:
        bursts = _describe_bursts(env, s0, e0, thresh_db=-35.0)
        raise ValueError(
            f"5A could not locate clean repeated question near {orig_end:.2f}s "
            f"(orig={orig_start:.2f}..{orig_end:.2f}, win={win_start_sec:.2f}..{win_end_sec:.2f}, "
            f"best={best}, bursts={bursts})"
        )

    p1_end = best["p1_end"]
    p2_start = best["p2_start"]
    p2_end = best["p2_end"]
    q_dur = best["q_dur"]
    gap_dur = best["gap_dur"]
    corr = best["corr"]

    if not (0.8 <= q_dur <= 10.0):
        raise ValueError(
            f"5A q_dur={q_dur:.2f}s out of [0.8, 10.0] (orig={orig_start:.2f}..{orig_end:.2f}, corr={corr:.3f})"
        )
    if not (0.20 <= gap_dur <= 4.50):
        raise ValueError(
            f"5A gap={gap_dur:.2f}s out of [0.20, 4.50] (orig={orig_start:.2f}..{orig_end:.2f}, corr={corr:.3f})"
        )

    new_start = round(max((p1_end / FRAME_HZ) + 0.08, (p2_start / FRAME_HZ) - 0.12), 2)
    min_end = round(min(file_dur, (p2_end / FRAME_HZ) + 0.20), 2)
    new_end = max(min_end, refine_speech_tail_end(env, p2_start, p2_end, file_dur))
    if new_end <= new_start + 0.7:
        raise ValueError(f"5A invalid padded window {new_start:.2f}..{new_end:.2f}")

    return {
        "startSec": new_start,
        "endSec": new_end,
        "qDurSec": round(q_dur, 2),
        "gapDurSec": round(gap_dur, 2),
        "corr": round(corr, 3),
        "p1StartSec": round(best["p1_start"] / FRAME_HZ, 2),
        "p1EndSec": round(p1_end / FRAME_HZ, 2),
        "p2StartSec": round(p2_start / FRAME_HZ, 2),
        "p2EndSec": round(p2_end / FRAME_HZ, 2),
    }


def has_internal_repeat(env: np.ndarray, start_sec: float, end_sec: float) -> tuple[bool, float, float]:
    """Check whether [start_sec, end_sec] still contains a full duplicated reading."""
    s0 = max(0, int(round(start_sec * FRAME_HZ)))
    e0 = min(len(env), int(round(end_sec * FRAME_HZ)))
    seg = env[s0:e0]
    n = len(seg)
    if n < 60:
        return False, 0.0, 0.0
    ez = seg - float(np.mean(seg))
    best_r = -1.0
    best_lag = 0
    for lag in range(max(1, n // 4), min(n - 1, (3 * n) // 4)):
        a = ez[:-lag]
        b = ez[lag:]
        # Require at least 40% overlap to avoid spurious correlation between two short vowel peaks
        if len(a) < int(0.40 * n):
            continue
        denom = float(np.sqrt(np.sum(a * a) * np.sum(b * b)))
        if denom < 1e-9:
            continue
        r = float(np.sum(a * b) / denom)
        if r > best_r:
            best_r = r
            best_lag = lag
    return best_r > 0.80, round(best_r, 3), round(best_lag / FRAME_HZ, 2)


def resolve_partb_audio(pid: str, audio_urls: list[str]) -> Path:
    local_vps = VPS_MEDIA_DIR / pid / "partB.m4a"
    if local_vps.is_file() and local_vps.stat().st_size > 10 * 1024:
        return local_vps

    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    cached = CACHE_DIR / f"{pid}_partB.m4a"
    if cached.is_file() and cached.stat().st_size > 10 * 1024:
        return cached

    last_err: Exception | None = None
    for url in audio_urls:
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "OpenCELST-PartBSplitter/1.0"})
            with urllib.request.urlopen(req, timeout=60) as resp:
                data = resp.read()
            if len(data) > 10 * 1024:
                tmp = cached.with_suffix(".tmp")
                tmp.write_bytes(data)
                tmp.replace(cached)
                return cached
        except Exception as exc:
            last_err = exc
    raise RuntimeError(f"{pid}: failed to download partB.m4a from {audio_urls}: {last_err}")


CANONICAL_FLOW: dict[str, int] = {
    "partAPrepSec": 60,
    "partAListenAgainCountdownSec": 5,
    "partARecordCountdownSec": 5,
    "partBScenarioReadSec": 30,
    "partBCountdownSec": 3,
    "partBAskPrepSec": 20,
    "partBAskRecordSec": 10,
    "partBReplyPlayCount": 2,
    "partBReplyGapMs": 5000,
    "partBAnsLeadPauseMs": 2700,
    "partBAnsPlayCount": 2,
    "partBAnsGapMs": 5000,
    "partBAnsPrepSec": 10,
    "partBAnsRecordSec": 10,
    "partCSynopsisReadSec": 15,
    "partCInterPlayGapSec": 5,
    "partCPrepSec": 60,
    "partCRetellCountdownSec": 5,
    "partCRecordSec": 120,
}

MIN_SEGMENT_RMS = 200.0


def segment_rms(env: np.ndarray, start_sec: float, end_sec: float) -> float:
    s0 = max(0, int(round(start_sec * FRAME_HZ)))
    e0 = min(len(env), int(round(end_sec * FRAME_HZ)))
    if e0 <= s0:
        return 0.0
    seg = env[s0:e0]
    return float(np.sqrt(np.mean(seg * seg)))


def process_paper(
    pid: str,
    *,
    verify_only: bool = False,
    dry_run: bool = False,
    canonicalize_flow: bool = False,
    refine_5a_only: bool = False,
) -> tuple[str, list[str], dict[str, Any]]:
    asset_path = ASSETS_PAPERS_DIR / f"{pid}.json"
    real_path = PUBLIC_REAL_DIR / f"{pid}.json"
    paper = json.loads(asset_path.read_text(encoding="utf-8"))
    pb = paper["partB"]

    if canonicalize_flow:
        paper["flow"] = dict(CANONICAL_FLOW)
        pb["dialoguePlayCount"] = 1
        for q in pb.get("threeQuestions") or []:
            q["prepareSec"] = 20
            q["recordSec"] = 10
            q["replyPlayCount"] = 2
            q["replyGapMs"] = 5000
        for a in pb.get("fiveAnswers") or []:
            a["prepareSec"] = 10
            a["recordSec"] = 10
            a["questionPlayCount"] = 2
            a["questionGapMs"] = 5000
            a["includesLeadIn"] = False
        if not dry_run:
            payload = json.dumps(paper, ensure_ascii=False, indent=2)
            asset_path.write_text(payload, encoding="utf-8")
            real_path.write_text(payload, encoding="utf-8")
        return pid, [], {"pid": pid, "3q": [], "5a": []}

    audio_path = resolve_partb_audio(pid, pb.get("audioUrls") or [])
    env, file_dur = decode_envelope(audio_path)

    errors: list[str] = []
    report: dict[str, Any] = {"pid": pid, "audioPath": str(audio_path), "fileDur": round(file_dur, 2), "3q": [], "5a": []}

    if verify_only:
        if paper.get("flow") != CANONICAL_FLOW:
            errors.append(f"{pid}: flow != CANONICAL_FLOW")
        if pb.get("dialoguePlayCount") != 1:
            errors.append(f"{pid}: dialoguePlayCount={pb.get('dialoguePlayCount')} != 1")
        dlg_s, dlg_e = float(pb["dialogueStartSec"]), float(pb["dialogueEndSec"])
        dlg_rms = segment_rms(env, dlg_s, dlg_e)
        if dlg_rms < MIN_SEGMENT_RMS:
            errors.append(f"{pid} dialogue: near-silent rms={dlg_rms:.1f}")
        prev_end = dlg_e
        for i, q in enumerate(pb["threeQuestions"]):
            s, e = float(q["replyStartSec"]), float(q["replyEndSec"])
            dur = e - s
            if q.get("replyPlayCount") != 2:
                errors.append(f"{pid} 3Q[{i}]: replyPlayCount={q.get('replyPlayCount')} != 2")
            if q.get("replyGapMs") != 5000:
                errors.append(f"{pid} 3Q[{i}]: replyGapMs={q.get('replyGapMs')} != 5000")
            if not (10.0 <= dur <= 42.0):
                errors.append(f"{pid} 3Q[{i}]: dur={dur:.2f}s out of [10, 42]")
            if not (prev_end < s < e <= file_dur + 0.05):
                errors.append(f"{pid} 3Q[{i}]: non-monotonic {prev_end:.2f} < {s:.2f} < {e:.2f} <= {file_dur:.2f}")
            rms = segment_rms(env, s, e)
            if rms < MIN_SEGMENT_RMS:
                errors.append(f"{pid} 3Q[{i}]: near-silent rms={rms:.1f} [{s:.2f}..{e:.2f}]")
            rep, r, lag = has_internal_repeat(env, s, e)
            if rep:
                errors.append(f"{pid} 3Q[{i}]: still contains internal repeat (r={r}, lag={lag}s, [{s:.2f}..{e:.2f}])")
            report["3q"].append({"start": s, "end": e, "dur": round(dur, 2), "selfR": r, "rms": round(rms, 1)})
            prev_end = e
        for i, a in enumerate(pb["fiveAnswers"]):
            s, e = float(a["questionStartSec"]), float(a["questionEndSec"])
            dur = e - s
            if a.get("questionPlayCount") != 2:
                errors.append(f"{pid} 5A[{i}]: questionPlayCount={a.get('questionPlayCount')} != 2")
            if a.get("questionGapMs") != 5000:
                errors.append(f"{pid} 5A[{i}]: questionGapMs={a.get('questionGapMs')} != 5000")
            if a.get("includesLeadIn") is not False:
                errors.append(f"{pid} 5A[{i}]: includesLeadIn={a.get('includesLeadIn')!r} != False")
            if not (0.8 <= dur <= 12.0):
                errors.append(f"{pid} 5A[{i}]: dur={dur:.2f}s out of [0.8, 12.0]")
            if not (prev_end < s < e <= file_dur + 0.05):
                errors.append(f"{pid} 5A[{i}]: non-monotonic {prev_end:.2f} < {s:.2f} < {e:.2f} <= {file_dur:.2f}")
            rms = segment_rms(env, s, e)
            if rms < MIN_SEGMENT_RMS:
                errors.append(f"{pid} 5A[{i}]: near-silent rms={rms:.1f} [{s:.2f}..{e:.2f}]")
            rep, r, lag = has_internal_repeat(env, s, e)
            if rep:
                errors.append(f"{pid} 5A[{i}]: still contains internal repeat (r={r}, lag={lag}s, [{s:.2f}..{e:.2f}])")
            fs = max(0, int(round(s * FRAME_HZ)))
            fe = min(len(env), int(round(e * FRAME_HZ)))
            fe_after = min(len(env), int(round(min(file_dur, e + 0.20) * FRAME_HZ)))
            if fe > fs and fe_after > fe:
                seg_pk = float(np.max(env[fs:fe]))
                if seg_pk > 1e-9:
                    after_db = float(20.0 * np.log10(max(float(np.max(env[fe:fe_after])), 1e-9) / seg_pk))
                    if after_db > -38.0:
                        # Only flag if followed by silence (meaning speech tail was clipped)
                        fe_sil = min(len(env), int(round(min(file_dur, e + 0.70) * FRAME_HZ)))
                        sil_slice = env[fe_after:fe_sil]
                        if len(sil_slice) > 0:
                            sil_db = float(20.0 * np.log10(max(float(np.min(sil_slice)), 1e-9) / seg_pk))
                            if sil_db < -42.0:
                                errors.append(f"{pid} 5A[{i}]: tail clipped (after_db={after_db:.1f}dB at [{s:.2f}..{e:.2f}])")
            report["5a"].append({"start": s, "end": e, "dur": round(dur, 2), "selfR": r, "rms": round(rms, 1)})
            prev_end = e
        if asset_path.read_bytes() != real_path.read_bytes():
            errors.append(f"{pid}: assets/papers and papers/real differ")
        return pid, errors, report

    if refine_5a_only:
        prev_end = float(pb["threeQuestions"][-1]["replyEndSec"]) if pb.get("threeQuestions") else float(pb["dialogueEndSec"])
        for i, a in enumerate(pb["fiveAnswers"]):
            orig_s = float(a["questionStartSec"])
            orig_e = float(a["questionEndSec"])
            s_frame = max(0, int(round(orig_s * FRAME_HZ)))
            e_frame = min(len(env), int(round(orig_e * FRAME_HZ)))
            new_e = max(orig_e, refine_speech_tail_end(env, s_frame, e_frame, file_dur))
            a["questionEndSec"] = new_e
            dur = new_e - orig_s
            if not (0.8 <= dur <= 12.0):
                errors.append(f"{pid} 5A[{i}]: dur={dur:.2f}s out of [0.8, 12.0] ({orig_s:.2f}..{new_e:.2f})")
            if not (prev_end < orig_s < new_e <= file_dur + 0.05):
                errors.append(f"{pid} 5A[{i}]: non-monotonic {prev_end:.2f} < {orig_s:.2f} < {new_e:.2f} <= {file_dur:.2f}")
            rep, r, lag = has_internal_repeat(env, orig_s, new_e)
            if rep:
                errors.append(f"{pid} 5A[{i}]: repeat after tail refine (r={r}, lag={lag}s)")
            report["5a"].append({"start": orig_s, "end": new_e, "oldEnd": orig_e, "dur": round(dur, 2)})
            prev_end = new_e
        if not errors and not dry_run:
            payload = json.dumps(paper, ensure_ascii=False, indent=2)
            asset_path.write_text(payload, encoding="utf-8")
            real_path.write_text(payload, encoding="utf-8")
        return pid, errors, report

    paper["flow"] = dict(CANONICAL_FLOW)
    pb["dialoguePlayCount"] = 1

    # Split 3Q replies
    prev_end = float(pb["dialogueEndSec"])
    first_5a_end = float(pb["fiveAnswers"][0]["questionEndSec"]) if pb.get("fiveAnswers") else file_dur
    for i, q in enumerate(pb["threeQuestions"]):
        orig_s = float(q["replyStartSec"])
        orig_e = float(q["replyEndSec"])
        # For 3Q[2], extend search upper bound if legacy replyEndSec stopped right after Play 1
        search_e = max(orig_e, min(file_dur, first_5a_end)) if (i == 2 and (orig_e - orig_s) < 38.0) else orig_e
        try:
            res = split_three_question_reply(env, orig_s, search_e, file_dur)
            q["replyStartSec"] = res["startSec"]
            q["replyEndSec"] = res["endSec"]
            q["replyPlayCount"] = 2
            q["replyGapMs"] = 5000
            report["3q"].append(res)
            if res["startSec"] <= prev_end:
                errors.append(f"{pid} 3Q[{i}]: start {res['startSec']:.2f} <= prev_end {prev_end:.2f}")
            rep, r, lag = has_internal_repeat(env, res["startSec"], res["endSec"])
            if rep:
                errors.append(f"{pid} 3Q[{i}]: split still repeats (r={r}, lag={lag}s)")
            prev_end = res["endSec"]
        except Exception as exc:
            errors.append(f"{pid} 3Q[{i}]: {exc}")

    # Split 5A questions
    for i, a in enumerate(pb["fiveAnswers"]):
        orig_s = float(a["questionStartSec"])
        orig_e = float(a["questionEndSec"])
        prev_bound = prev_end if i == 0 else (prev_end + 15.0)
        try:
            res = split_five_answer_question(env, orig_s, orig_e, prev_bound, file_dur)
            a["questionStartSec"] = res["startSec"]
            a["questionEndSec"] = res["endSec"]
            a["questionPlayCount"] = 2
            a["questionGapMs"] = 5000
            a["includesLeadIn"] = False
            report["5a"].append(res)
            if res["startSec"] <= prev_end:
                errors.append(f"{pid} 5A[{i}]: start {res['startSec']:.2f} <= prev_end {prev_end:.2f}")
            rep, r, lag = has_internal_repeat(env, res["startSec"], res["endSec"])
            if rep:
                errors.append(f"{pid} 5A[{i}]: split still repeats (r={r}, lag={lag}s)")
            prev_end = res["endSec"]
        except Exception as exc:
            errors.append(f"{pid} 5A[{i}]: {exc}")

    if not errors and not dry_run:
        payload = json.dumps(paper, ensure_ascii=False, indent=2)
        asset_path.write_text(payload, encoding="utf-8")
        real_path.write_text(payload, encoding="utf-8")

    return pid, errors, report


def main() -> int:
    parser = argparse.ArgumentParser(description="Split Part B composite audio timestamps in 48 real papers")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--verify", action="store_true")
    parser.add_argument("--canonicalize-flow", action="store_true")
    parser.add_argument("--refine-5a-only", action="store_true", help="Extend Five Answers questionEndSec tails without re-splitting 3Q")
    parser.add_argument("--ids", type=str, default="", help="Comma-separated paper IDs to process")
    parser.add_argument("--workers", type=int, default=6)
    args = parser.parse_args()

    idx = json.loads((ASSETS_PAPERS_DIR / "index.json").read_text(encoding="utf-8"))
    pids = [e["id"] for e in idx]
    if args.ids.strip():
        wanted = {s.strip() for s in args.ids.split(",") if s.strip()}
        pids = [p for p in pids if p in wanted]

    all_errors: list[str] = []
    ok_count = 0
    with concurrent.futures.ThreadPoolExecutor(max_workers=max(1, args.workers)) as pool:
        futs = {
            pool.submit(
                process_paper,
                pid,
                verify_only=args.verify,
                dry_run=args.dry_run,
                canonicalize_flow=args.canonicalize_flow,
                refine_5a_only=args.refine_5a_only,
            ): pid
            for pid in pids
        }
        results = {}
        for fut in concurrent.futures.as_completed(futs):
            pid = futs[fut]
            try:
                results[pid] = fut.result()
            except Exception as exc:
                results[pid] = (pid, [f"{pid}: fatal {exc}"], {})

    for pid in pids:
        _, errs, rep = results[pid]
        if errs:
            all_errors.extend(errs)
            print(f"[FAIL] {pid}: {len(errs)} error(s)", flush=True)
            for e in errs:
                print(f"  - {e}", flush=True)
        else:
            ok_count += 1
            mode = "VERIFY OK" if args.verify else ("DRY OK" if args.dry_run else "OK")
            q3_str = ", ".join(
                f"{x.get('startSec', x.get('start')):.2f}-{x.get('endSec', x.get('end')):.2f}({x.get('play1DurSec', x.get('dur')):.1f}s)"
                for x in rep.get("3q", [])
            )
            a5_str = ", ".join(
                f"{x.get('startSec', x.get('start')):.2f}-{x.get('endSec', x.get('end')):.2f}({x.get('qDurSec', x.get('dur')):.1f}s)"
                for x in rep.get("5a", [])
            )
            print(f"[{mode}] {pid} | 3Q: {q3_str} | 5A: {a5_str}", flush=True)

    print(f"\nSummary: {ok_count}/{len(pids)} papers OK, {len(all_errors)} error(s).")
    return 1 if all_errors else 0


if __name__ == "__main__":
    raise SystemExit(main())
