#!/usr/bin/env python3
"""Scan all 48 built-in real exam Part A MP4s for leading/trailing instruction slides.

Detects contiguous bright light-blue/white `爱听大课堂` prompt/instruction slides and
pure-black transition frames at the head and tail of both `listen` and `rec` windows,
checks symmetry between trimmed `listen` and `rec` durations, and optionally checks
audio silence boundaries so narrator speech is never cut.

Usage on VPS:
  python3 tools/audit_trim_part_a_slides.py --media-root /var/www/opencelst-media/papers --json-out /tmp/part_a_trimmed.json
Apply locally:
  python3 tools/audit_trim_part_a_slides.py --apply /tmp/part_a_trimmed.json
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
REAL_DIR = REPO_ROOT / "papers" / "real"
ASSETS_DIR = REPO_ROOT / "assets" / "papers"

W, H = 64, 36
FSIZE = W * H * 3


def is_prompt_slide(frame: bytes) -> tuple[bool, float, float, float]:
    bright_cnt = 0
    total_cnt = 0
    diffs: list[int] = []
    for y in list(range(2, 8)) + list(range(29, 34)):
        x_range = range(44, 62) if y < 10 else range(6, 58)
        prev = None
        for x in x_range:
            idx = (y * W + x) * 3
            r, g, b = frame[idx], frame[idx + 1], frame[idx + 2]
            total_cnt += 1
            if r >= 175 and g >= 195 and b >= 210 and b >= r - 12:
                bright_cnt += 1
            if prev is not None:
                diffs.append(abs(r - prev[0]) + abs(g - prev[1]) + abs(b - prev[2]))
            prev = (r, g, b)

    blk = 0
    tot = W * H
    for p in range(0, FSIZE, 3):
        if frame[p] < 18 and frame[p + 1] < 18 and frame[p + 2] < 18:
            blk += 1

    bright_ratio = bright_cnt / max(1, total_cnt)
    smoothness = sum(diffs) / max(1, len(diffs))
    blk_ratio = blk / tot
    is_slide = (bright_ratio >= 0.85 and smoothness < 14.0) or (blk_ratio >= 0.92)
    return is_slide, round(bright_ratio, 2), round(smoothness, 1), round(blk_ratio, 2)


def scan_edges(mp4: Path, start_s: float, dur_s: float, fps: int = 10) -> list[tuple[float, bool, float, float, float]]:
    if dur_s <= 0.1:
        return []
    cmd = [
        "ffmpeg", "-v", "error",
        "-ss", f"{max(0.0, start_s):.3f}",
        "-t", f"{dur_s:.3f}",
        "-i", str(mp4),
        "-vf", f"fps={fps},scale={W}:{H}",
        "-f", "rawvideo", "-pix_fmt", "rgb24", "-",
    ]
    raw = subprocess.check_output(cmd)
    n = len(raw) // FSIZE
    out: list[tuple[float, bool, float, float, float]] = []
    for i in range(n):
        f = raw[i * FSIZE : (i + 1) * FSIZE]
        sl, br, sm, blk = is_prompt_slide(f)
        out.append((round(start_s + i / fps, 2), sl, br, sm, blk))
    return out


def trim_head(frames: list[tuple[float, bool, float, float, float]], orig_start: float) -> float:
    t = orig_start
    for ts, sl, *_ in frames:
        if sl:
            t = round(ts + 0.1, 2)
        else:
            break
    return t


def trim_tail(frames: list[tuple[float, bool, float, float, float]], orig_end: float) -> float:
    t = orig_end
    for ts, sl, *_ in reversed(frames):
        if sl:
            t = round(ts, 2)
        else:
            break
    return t


def detect_speech_activity(mp4: Path, start_s: float, dur_s: float) -> list[tuple[float, float]]:
    """Return list of (start, end) silence intervals inside [start_s, start_s + dur_s]."""
    cmd = [
        "ffmpeg", "-v", "info", "-nostats",
        "-ss", f"{max(0.0, start_s):.3f}",
        "-t", f"{dur_s:.3f}",
        "-i", str(mp4),
        "-af", "silencedetect=noise=-35dB:d=0.15",
        "-f", "null", "-",
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True)
    silences: list[tuple[float, float]] = []
    cur_start: float | None = None
    for line in (proc.stderr or "").splitlines():
        if "silence_start:" in line:
            try:
                cur_start = float(line.split("silence_start:")[1].strip().split()[0])
            except ValueError:
                cur_start = None
        elif "silence_end:" in line and cur_start is not None:
            try:
                end_v = float(line.split("silence_end:")[1].strip().split()[0])
                silences.append((round(start_s + cur_start, 2), round(start_s + end_v, 2)))
            except ValueError:
                pass
            cur_start = None
    if cur_start is not None:
        silences.append((round(start_s + cur_start, 2), round(start_s + dur_s, 2)))
    return silences


def scan_all(media_root: Path, papers_dir: Path, json_out: Path | None) -> int:
    results: dict[str, dict[str, Any]] = {}
    anomalies: list[str] = []
    changed_count = 0

    for pjson in sorted(papers_dir.glob("*.json")):
        d = json.loads(pjson.read_text(encoding="utf-8"))
        if not isinstance(d, dict) or "partA" not in d:
            continue
        pid = str(d["id"])
        pa = d["partA"]
        ls = float(pa["listenStartSec"])
        le = float(pa["listenEndSec"])
        rs = float(pa["recStartSec"])
        re_ = float(pa["recEndSec"])
        mp4 = media_root / pid / "partA.mp4"
        if not mp4.is_file():
            anomalies.append(f"{pid}: missing {mp4}")
            print(f"{pid:8s} MISSING MP4", flush=True)
            continue

        lh = scan_edges(mp4, ls, min(8.0, le - ls), fps=10)
        lt = scan_edges(mp4, max(ls, le - 10.0), min(10.0, le - ls), fps=10)
        rh = scan_edges(mp4, rs, min(8.0, re_ - rs), fps=10)
        rt = scan_edges(mp4, max(rs, re_ - 10.0), min(10.0, re_ - rs), fps=10)

        nls = trim_head(lh, ls)
        nle = trim_tail(lt, le)
        nrs = trim_head(rh, rs)
        nre = trim_tail(rt, re_)

        ld = round(nle - nls, 2)
        rd = round(nre - nrs, 2)
        diff = round(ld - rd, 2)
        changed = (nls != ls or nle != le or nrs != rs or nre != re_)
        if changed:
            changed_count += 1

        # Quick check whether narrator speech might overlap trimmed regions
        audio_warn = ""
        if nls > ls + 0.15 or nle < le - 0.15:
            # Check audio silence inside the trimmed tail/head
            if nls > ls + 0.15:
                sils = detect_speech_activity(mp4, ls, (nls - ls) + 0.5)
                # Keep note if trim starts far before silence ends or hits sound
                head_has_speech = not any(s0 <= ls + 0.15 and s1 >= nls - 0.1 for s0, s1 in sils)
                if head_has_speech:
                    audio_warn += f" head_audio({sils})"
            if nle < le - 0.15:
                sils = detect_speech_activity(mp4, max(ls, nle - 1.0), (le - nle) + 1.0)
                tail_has_speech = not any(s0 <= nle + 0.15 and s1 >= le - 0.1 for s0, s1 in sils)
                if tail_has_speech:
                    audio_warn += f" tail_audio({sils})"

        sym_flag = abs(diff) > 1.0 or ld < 45.0 or rd < 45.0
        if sym_flag:
            anomalies.append(f"{pid}: diff={diff:+.2f}s ld={ld:.2f}s rd={rd:.2f}s")
        mark = " <== CHECK" if sym_flag else (" <== AUDIO" if audio_warn else "")
        print(
            f"{pid:8s} L:[{ls:4.2f}->{nls:4.2f}, {le:6.2f}->{nle:6.2f}] ({ld:5.2f}s) "
            f"| R:[{rs:6.2f}->{nrs:6.2f}, {re_:6.2f}->{nre:6.2f}] ({rd:5.2f}s) "
            f"| diff={diff:+5.2f}s{mark}{audio_warn}",
            flush=True,
        )
        results[pid] = {
            "orig": {"listenStartSec": ls, "listenEndSec": le, "recStartSec": rs, "recEndSec": re_},
            "listenStartSec": nls,
            "listenEndSec": nle,
            "recStartSec": nrs,
            "recEndSec": nre,
            "listenDur": ld,
            "recDur": rd,
            "diff": diff,
            "changed": changed,
            "anomaly": sym_flag,
            "audioWarn": audio_warn.strip(),
        }

    print(f"\nScanned {len(results)} papers: {changed_count} changed, {len(anomalies)} anomalies.", flush=True)
    for a in anomalies:
        print("  ANOMALY:", a, flush=True)

    if json_out is not None:
        json_out.parent.mkdir(parents=True, exist_ok=True)
        json_out.write_text(json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"Wrote {json_out}", flush=True)
    return 0


def apply_trimmed(trim_json: Path) -> int:
    data = json.loads(trim_json.read_text(encoding="utf-8"))
    updated = 0
    for pid, win in sorted(data.items()):
        ls = round(float(win["listenStartSec"]), 2)
        le = round(float(win["listenEndSec"]), 2)
        rs = round(float(win["recStartSec"]), 2)
        re_ = round(float(win["recEndSec"]), 2)
        if not (0.0 <= ls < le <= rs < re_):
            raise SystemExit(f"Invalid timestamps for {pid}: {ls}, {le}, {rs}, {re_}")
        rec_sec = int(round(re_ - rs))
        for folder in (REAL_DIR, ASSETS_DIR):
            p = folder / f"{pid}.json"
            if not p.is_file():
                continue
            doc = json.loads(p.read_text(encoding="utf-8"))
            pa = doc.setdefault("partA", {})
            pa["listenStartSec"] = ls
            pa["listenEndSec"] = le
            pa["recStartSec"] = rs
            pa["recEndSec"] = re_
            pa["recordSec"] = rec_sec
            tl = pa.setdefault("videoTimeline", {})
            tl["listenStartSec"] = ls
            tl["listenEndSec"] = le
            tl["recStartSec"] = rs
            tl["recEndSec"] = re_
            vs = pa.get("videoSource")
            if isinstance(vs, dict):
                w = vs.setdefault("window", {})
                w["listenStartMs"] = int(round(ls * 1000))
                w["listenEndMs"] = int(round(le * 1000))
                w["recordStartMs"] = int(round(rs * 1000))
                w["recordEndMs"] = int(round(re_ * 1000))
            p.write_text(json.dumps(doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        updated += 1
    print(f"Applied trimmed timestamps to {updated} paper(s) in papers/real and assets/papers.")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description="Audit & trim built-in Part A instruction slides")
    ap.add_argument("--media-root", default="/var/www/opencelst-media/papers")
    ap.add_argument("--papers-dir", default=str(ASSETS_DIR))
    ap.add_argument("--json-out", default="")
    ap.add_argument("--apply", default="")
    args = ap.parse_args()

    if args.apply:
        return apply_trimmed(Path(args.apply))
    out = Path(args.json_out) if args.json_out else None
    return scan_all(Path(args.media_root), Path(args.papers_dir), out)


if __name__ == "__main__":
    raise SystemExit(main())
