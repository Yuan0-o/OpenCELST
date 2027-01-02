#!/usr/bin/env python3
"""Cross-correlate and trim Part C two-play story audio across all 48 real papers.

For each built-in real paper (`assets/papers/*.json`), decodes `partC.m4a` to a
low-rate mono PCM RMS envelope (100 Hz), finds the exact lag `delta_sec` between
the first and second identical story plays via normalized cross-correlation,
locates clean silence boundaries so leading/inter-play/trailing narrator prompts
are excluded without clipping any speech, and keeps `|dur1 - dur2| <= 0.5s`.

Usage on VPS:
  python3 tools/audit_trim_part_c.py --media-root /var/www/opencelst-media/papers --json-out /tmp/part_c_trimmed.json
Apply locally:
  python3 tools/audit_trim_part_c.py --apply /tmp/part_c_trimmed.json
"""
from __future__ import annotations

import argparse
import array
import json
import math
import subprocess
import sys
import urllib.request
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
REAL_DIR = REPO_ROOT / "papers" / "real"
ASSETS_DIR = REPO_ROOT / "assets" / "papers"

SAMPLE_RATE = 2000
FRAME_SAMPLES = 20  # 100 Hz envelope (10 ms per frame)
ENV_HZ = SAMPLE_RATE / FRAME_SAMPLES


def _duration(path: Path) -> float:
    out = subprocess.check_output(
        [
            "ffprobe",
            "-v",
            "error",
            "-show_entries",
            "format=duration",
            "-of",
            "csv=p=0",
            str(path),
        ],
        text=True,
    ).strip()
    return float(out)


def _rms_envelope(path: Path) -> list[float]:
    raw = subprocess.check_output(
        [
            "ffmpeg",
            "-v",
            "error",
            "-i",
            str(path),
            "-ac",
            "1",
            "-ar",
            str(SAMPLE_RATE),
            "-f",
            "s16le",
            "-",
        ]
    )
    samples = array.array("h")
    samples.frombytes(raw[: len(raw) - (len(raw) % 2)])
    n_frames = len(samples) // FRAME_SAMPLES
    env: list[float] = []
    for i in range(n_frames):
        base = i * FRAME_SAMPLES
        acc = 0.0
        for j in range(FRAME_SAMPLES):
            v = samples[base + j] / 32768.0
            acc += v * v
        env.append(math.sqrt(acc / FRAME_SAMPLES))
    return env


def _smooth(env: list[float], radius: int = 2) -> list[float]:
    n = len(env)
    if n == 0:
        return []
    ps = [0.0] * (n + 1)
    for i, v in enumerate(env):
        ps[i + 1] = ps[i] + v
    out: list[float] = []
    for i in range(n):
        lo = max(0, i - radius)
        hi = min(n, i + radius + 1)
        out.append((ps[hi] - ps[lo]) / (hi - lo))
    return out


def _find_best_lag(env: list[float]) -> tuple[int, float]:
    """Find lag (in frames) maximizing normalized correlation between Play 1 and Play 2."""
    n = len(env)
    # Downsample to 20 Hz for fast global search
    step = 5
    ds = [sum(env[i : i + step]) / step for i in range(0, n - step + 1, step)]
    m = len(ds)
    min_lag = int(m * 0.36)
    max_lag = int(m * 0.62)
    # Anchor window inside middle of first half (pure story, away from prompts)
    a0 = int(m * 0.12)
    a1 = int(m * 0.36)
    seg_len = a1 - a0
    if seg_len < 100:
        raise ValueError(f"audio too short ({n / ENV_HZ:.1f}s)")
    a = ds[a0:a1]
    a_mean = sum(a) / seg_len
    a_z = [x - a_mean for x in a]
    a_norm = math.sqrt(sum(x * x for x in a_z)) or 1.0

    best_lag_ds = min_lag
    best_score = -1.0
    for lag in range(min_lag, min(max_lag, m - a0 - seg_len)):
        b = ds[a0 + lag : a0 + lag + seg_len]
        b_mean = sum(b) / seg_len
        dot = 0.0
        b_sq = 0.0
        for x, y in zip(a_z, b):
            yz = y - b_mean
            dot += x * yz
            b_sq += yz * yz
        score = dot / (a_norm * (math.sqrt(b_sq) or 1.0))
        if score > best_score:
            best_score = score
            best_lag_ds = lag

    # Fine-tune at full 100 Hz within ±0.8s (±80 frames)
    f_a0 = int(n * 0.12)
    f_a1 = int(n * 0.36)
    f_len = f_a1 - f_a0
    fa = env[f_a0:f_a1]
    fa_mean = sum(fa) / f_len
    fa_z = [x - fa_mean for x in fa]
    fa_norm = math.sqrt(sum(x * x for x in fa_z)) or 1.0

    center = best_lag_ds * step
    best_lag = center
    best_fine = -1.0
    for lag in range(max(1, center - 80), min(n - f_a0 - f_len, center + 81)):
        fb = env[f_a0 + lag : f_a0 + lag + f_len]
        fb_mean = sum(fb) / f_len
        dot = 0.0
        fb_sq = 0.0
        for x, y in zip(fa_z, fb):
            yz = y - fb_mean
            dot += x * yz
            fb_sq += yz * yz
        score = dot / (fa_norm * (math.sqrt(fb_sq) or 1.0))
        if score > best_fine:
            best_fine = score
            best_lag = lag
    return best_lag, best_fine


def _matched_story_bounds(
    env: list[float], lag: int
) -> tuple[float, float, float, float, float]:
    """Identify the shared [start1, end1] and [start2, end2] identical story span."""
    n = len(env)
    # Threshold for active speech vs silence (relative to 75th percentile energy)
    sorted_e = sorted(env)
    p75 = sorted_e[int(len(sorted_e) * 0.75)] if sorted_e else 0.02
    speech_thr = max(0.008, p75 * 0.14)

    # Compare overlapping frames i in [0, n - lag) with i + lag
    overlap_len = n - lag
    if overlap_len <= int(45 * ENV_HZ):
        raise ValueError("insufficient overlap for two-play Part C")

    # Compute local similarity in 1.0s windows (100 frames) stepped by 0.2s (20 frames)
    win = 100
    step = 20
    sim_series: list[tuple[int, float]] = []
    for s in range(0, overlap_len - win + 1, step):
        e1 = env[s : s + win]
        e2 = env[s + lag : s + lag + win]
        m1 = sum(e1) / win
        m2 = sum(e2) / win
        # If both are nearly silent, treat neutrally
        if m1 < speech_thr and m2 < speech_thr:
            sim_series.append((s, 0.0))
            continue
        dot = 0.0
        n1 = 0.0
        n2 = 0.0
        for x, y in zip(e1, e2):
            xz = x - m1
            yz = y - m2
            dot += xz * yz
            n1 += xz * xz
            n2 += yz * yz
        corr = dot / ((math.sqrt(n1) * math.sqrt(n2)) or 1.0)
        sim_series.append((s, corr))

    # Find the longest contiguous run around the middle anchor where corr >= 0.45
    mid_idx = len(sim_series) // 2
    # Anchor near strongest correlated region in [0.25..0.75] of overlap
    anchor_lo = len(sim_series) // 4
    anchor_hi = (len(sim_series) * 3) // 4
    mid_idx = max(range(anchor_lo, anchor_hi), key=lambda k: sim_series[k][1])

    def _expand(start_idx: int, direction: int) -> int:
        idx = start_idx
        bad_run = 0
        last_good = start_idx
        while 0 <= idx < len(sim_series):
            _, corr = sim_series[idx]
            if corr >= 0.35:
                bad_run = 0
                last_good = idx
            elif corr == 0.0:
                # Silence gap inside story — allow up to 3.5s
                bad_run += 1
                if bad_run > 18:
                    break
            else:
                bad_run += 1
                if bad_run > 12:
                    break
            idx += direction
        return last_good

    lo_w = _expand(mid_idx, -1)
    hi_w = _expand(mid_idx, 1)
    rough_start = sim_series[lo_w][0]
    rough_end = sim_series[hi_w][0] + win

    # Refine to exact active speech edges where both Play 1 and Play 2 agree,
    # keeping 0.20s safety margin.
    # Search backward/forward from rough_start/rough_end within 2.5s.
    def _both_active(idx: int) -> bool:
        return 0 <= idx < overlap_len and env[idx] >= speech_thr and env[idx + lag] >= speech_thr

    s_frame = rough_start
    while s_frame < rough_end and not _both_active(s_frame):
        s_frame += 1
    e_frame = rough_end
    while e_frame > s_frame and not _both_active(e_frame - 1):
        e_frame -= 1

    # Step back/forward up to 0.20s inside quiet margin without crossing into narrator prompt
    margin = int(0.20 * ENV_HZ)
    s1 = max(0, s_frame - margin)
    e1 = min(overlap_len, e_frame + margin)
    # Prevent play1 tail from overlapping play2 head
    if e1 > lag:
        e1 = lag
    s2 = s1 + lag
    e2 = min(n, e1 + lag)
    if e2 - s2 < e1 - s1:
        e1 = s1 + (e2 - s2)
    return (
        round(s1 / ENV_HZ, 2),
        round(e1 / ENV_HZ, 2),
        round(s2 / ENV_HZ, 2),
        round(e2 / ENV_HZ, 2),
        round(lag / ENV_HZ, 2),
    )


def _locate_audio(pid: str, pc: dict[str, Any], media_root: Path, cache_dir: Path) -> Path | None:
    candidates = [
        media_root / pid / "partC.m4a",
        media_root / pid / "partC.mp3",
        Path("/opt/opencelst/server/data/paper_audio_cache") / f"{pid}_partC.m4a",
        Path("/opt/opencelst/server/data/paper_audio_cache") / f"{pid}_partC.mp3",
        cache_dir / f"{pid}.m4a",
    ]
    for c in candidates:
        if c.is_file() and c.stat().st_size > 10240:
            return c
    cache_dir.mkdir(parents=True, exist_ok=True)
    for url in pc.get("audioUrls") or []:
        if not isinstance(url, str) or not url.startswith("https://"):
            continue
        dest = cache_dir / f"{pid}.m4a"
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "OpenCELST-Audit/1.0"})
            with urllib.request.urlopen(req, timeout=45) as resp:
                data = resp.read()
            if len(data) > 10240:
                dest.write_bytes(data)
                return dest
        except Exception:
            continue
    return None


def scan_all(media_root: Path, papers_dir: Path, cache_dir: Path, json_out: Path | None) -> int:
    results: dict[str, dict[str, Any]] = {}
    anomalies: list[str] = []
    changed = 0
    for pjson in sorted(papers_dir.glob("*.json")):
        doc = json.loads(pjson.read_text(encoding="utf-8"))
        if not isinstance(doc, dict) or "partC" not in doc:
            continue
        pid = str(doc["id"])
        pc = doc["partC"]
        old_s1 = float(pc.get("firstPlayStartSec") or 0.0)
        old_e1 = float(pc.get("firstPlayEndSec") or 0.0)
        old_s2 = float(pc.get("secondPlayStartSec") or 0.0)
        old_e2 = float(pc.get("secondPlayEndSec") or 0.0)
        old_d1 = round(old_e1 - old_s1, 2)
        old_d2 = round(old_e2 - old_s2, 2)
        audio = _locate_audio(pid, pc, media_root, cache_dir)
        if audio is None:
            anomalies.append(f"{pid}: missing audio")
            print(f"{pid:8s} MISSING AUDIO", flush=True)
            continue
        try:
            dur = round(_duration(audio), 2)
            env = _smooth(_rms_envelope(audio), radius=2)
            lag, score = _find_best_lag(env)
            s1, e1, s2, e2, lag_s = _matched_story_bounds(env, lag)
        except Exception as exc:
            anomalies.append(f"{pid}: {exc}")
            print(f"{pid:8s} ERROR: {exc}", flush=True)
            continue

        d1 = round(e1 - s1, 2)
        d2 = round(e2 - s2, 2)
        diff = round(d2 - d1, 2)
        bad = score < 0.55 or abs(diff) > 0.5 or d1 < 55.0 or d1 > 140.0
        if bad:
            anomalies.append(f"{pid}: corr={score:.2f} d1={d1} d2={d2} diff={diff:+.2f}")
        is_changed = abs(s1 - old_s1) > 0.3 or abs(e1 - old_e1) > 0.3 or abs(s2 - old_s2) > 0.3 or abs(e2 - old_e2) > 0.3
        if is_changed:
            changed += 1
        flag = " <== CHECK" if bad else (" *" if is_changed else "")
        print(
            f"{pid:8s} dur={dur:6.2f} corr={score:.2f} | "
            f"old:[{old_s1:5.2f}-{old_e1:6.2f}({old_d1:5.1f}) / {old_s2:6.2f}-{old_e2:6.2f}({old_d2:5.1f})] -> "
            f"new:[{s1:5.2f}-{e1:6.2f}({d1:5.1f}) / {s2:6.2f}-{e2:6.2f}({d2:5.1f})] diff={diff:+4.2f}s{flag}",
            flush=True,
        )
        results[pid] = {
            "duration": dur,
            "corr": round(score, 3),
            "lagSec": lag_s,
            "old": {"firstPlayStartSec": old_s1, "firstPlayEndSec": old_e1, "secondPlayStartSec": old_s2, "secondPlayEndSec": old_e2},
            "firstPlayStartSec": s1,
            "firstPlayEndSec": e1,
            "secondPlayStartSec": s2,
            "secondPlayEndSec": e2,
            "dur1": d1,
            "dur2": d2,
            "diff": diff,
            "changed": is_changed,
            "anomaly": bad,
        }

    print(f"\nScanned {len(results)} papers: {changed} changed, {len(anomalies)} anomalies.", flush=True)
    for a in anomalies:
        print("  ANOMALY:", a, flush=True)
    if json_out is not None:
        json_out.parent.mkdir(parents=True, exist_ok=True)
        json_out.write_text(json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"Wrote {json_out}", flush=True)
    return 0


def apply_trimmed(trim_json: Path, *, max_anomaly: bool = False) -> int:
    data = json.loads(trim_json.read_text(encoding="utf-8"))
    updated = 0
    skipped = 0
    for pid, win in sorted(data.items()):
        if win.get("anomaly") and not max_anomaly:
            print(f"SKIP anomaly {pid}: corr={win.get('corr')} d1={win.get('dur1')} d2={win.get('dur2')}")
            skipped += 1
            continue
        s1 = round(float(win["firstPlayStartSec"]), 2)
        e1 = round(float(win["firstPlayEndSec"]), 2)
        s2 = round(float(win["secondPlayStartSec"]), 2)
        e2 = round(float(win["secondPlayEndSec"]), 2)
        if not (0.0 <= s1 < e1 <= s2 < e2):
            raise SystemExit(f"Invalid Part C timestamps for {pid}: {s1}, {e1}, {s2}, {e2}")
        for folder in (REAL_DIR, ASSETS_DIR):
            p = folder / f"{pid}.json"
            if not p.is_file():
                continue
            doc = json.loads(p.read_text(encoding="utf-8"))
            pc = doc.setdefault("partC", {})
            pc["firstPlayStartSec"] = s1
            pc["firstPlayEndSec"] = e1
            pc["secondPlayStartSec"] = s2
            pc["secondPlayEndSec"] = e2
            p.write_text(json.dumps(doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        updated += 1
    print(f"Applied Part C timestamps to {updated} paper(s) ({skipped} skipped).")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description="Audit & re-cut Part C two-play audio windows across all 48 real papers")
    ap.add_argument("--media-root", default="/var/www/opencelst-media/papers")
    ap.add_argument("--papers-dir", default=str(ASSETS_DIR))
    ap.add_argument("--cache-dir", default="/tmp/partc_cache")
    ap.add_argument("--json-out", default="")
    ap.add_argument("--apply", default="")
    args = ap.parse_args()
    if args.apply:
        return apply_trimmed(Path(args.apply))
    out = Path(args.json_out) if args.json_out else None
    return scan_all(Path(args.media_root), Path(args.papers_dir), Path(args.cache_dir), out)


if __name__ == "__main__":
    raise SystemExit(main())
