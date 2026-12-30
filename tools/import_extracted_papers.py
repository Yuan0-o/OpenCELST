#!/usr/bin/env python3
"""Import 2016-2026 real Guangdong CELST papers (47 extracted + 2018-E = 48 sets)
and transcode watermark-free 720p Part A videos + Part B/C audio for VPS hosting.

Usage:
  python3 tools/import_extracted_papers.py --detect
  python3 tools/import_extracted_papers.py --transcode [--workers 4]
  python3 tools/import_extracted_papers.py --build-json
  python3 tools/import_extracted_papers.py --verify
"""
from __future__ import annotations

import argparse
import concurrent.futures
import json
import os
import re
import shutil
import subprocess
import sys
import urllib.request
from pathlib import Path
from typing import Any

ROOT_DIR = Path(__file__).resolve().parent.parent
WORKSPACE_DIR = ROOT_DIR.parent
DEFAULT_EXTRACTED_DIR = Path("/home/hatch/workspace/opencelst-papers/extracted")
DEFAULT_MEDIA_OUT_DIR = Path("/home/hatch/workspace/opencelst-papers/vps-media")
CELST_LEGACY_JSON = WORKSPACE_DIR / "celst" / "data" / "papers.json"

ASSETS_PAPERS_DIR = ROOT_DIR / "assets" / "papers"
PUBLIC_PAPERS_DIR = ROOT_DIR / "papers"
PUBLIC_REAL_DIR = PUBLIC_PAPERS_DIR / "real"

MEDIA_PRIMARY_BASE = "https://api.opencelst.cv/media/papers"
MEDIA_BACKUP_BASE = "https://app.opencelst.cv/media/papers"

NEW_PAPER_IDS = [
    "2020-A", "2020-B", "2020-C", "2020-D",
    "2026-A", "2026-B", "2026-C", "2026-D",
]
EXTRA_EXISTING_IDS = ["2018-E"]

URL_2018E_RAW = "https://github.com/caijizy2/celst/releases/download/v2018/2018-E_partA.mp4"
TMP_2018E_RAW = Path("/tmp/2018-E_raw.mp4")
RAW_2018E_TIMELINE: dict[str, float] = {
    "listenEndSec": 77.8,
    "recStartSec": 221.1,
    "recEndSec": 283.0,
}
PART_A_MIN_LEAD_SILENCE_SEC = 0.40
PART_A_MIN_INTRO_MARGIN_SEC = 0.15

# Verified metadata from official video slides (2026-A..D)
VERIFIED_2026_META: dict[str, dict[str, Any]] = {
    "2026-A": {
        "topic": "油纸伞",
        "scenarioZh": "情景介绍\n角色：你是Mary。\n任务：(1) 与朋友Tom谈论油纸伞的话题；\n(2) 根据谈话内容回答另一朋友的提问。",
        "vocabHints": [],
        "keywords": [
            {"en": "songs", "zh": "歌曲"},
            {"en": "attracted", "zh": "被吸引"},
            {"en": "contest", "zh": "比赛"},
            {"en": "won", "zh": "赢得"},
            {"en": "famous", "zh": "著名的"},
        ],
        "storyHintZh": "梗概：Tom喜欢写歌，机缘巧合，歌手Mary演唱他的歌并获奖，Tom因此成名。",
    },
    "2026-B": {
        "topic": "演奏二胡",
        "scenarioZh": "情景介绍\n角色：你是Tom。\n任务：(1) 与外国朋友Mary谈论演奏二胡的话题；\n(2) 根据谈话内容回答另一朋友的提问。",
        "vocabHints": [],
        "keywords": [
            {"en": "late", "zh": "晚了"},
            {"en": "waving", "zh": "招手"},
            {"en": "hesitated", "zh": "犹豫"},
            {"en": "warning", "zh": "警告"},
            {"en": "decision", "zh": "决定"},
        ],
        "storyHintZh": "梗概：Mary雨天驾车上班，遇路人拦车，她伸出援手，结果助己助人。",
        "fix3q": {
            1: ["How did you deal with this challenge?", "How did you cope with this challenge?"],
        },
    },
    "2026-C": {
        "topic": "玻璃工艺品",
        "scenarioZh": "情景介绍\n角色：你是Tom。\n任务：(1) 与Mary谈论玻璃工艺品（glasswork）的话题；\n(2) 根据谈话内容回答另一朋友的提问。",
        "vocabHints": [],
        "keywords": [
            {"en": "worried", "zh": "担忧的"},
            {"en": "research", "zh": "调研"},
            {"en": "stuck to", "zh": "坚持"},
            {"en": "take care of", "zh": "打理"},
            {"en": "surprised", "zh": "惊讶的"},
        ],
        "storyHintZh": "梗概：Tom仓促推出雪糕新品，未获成功；Mary调研后设计新配方，大受欢迎。",
    },
    "2026-D": {
        "topic": "接待英国朋友",
        "scenarioZh": "情景介绍\n角色：你是Tom。\n任务：(1) 与朋友Mary谈论接待英国朋友的话题；\n(2) 根据谈话内容回答另一朋友的提问。",
        "vocabHints": ["host family 寄宿家庭"],
        "threeQZh": [
            "你父母会说英语吗？",
            "你们的旅行目的地是哪里？",
            "你们参加了什么活动？",
        ],
        "keywords": [
            {"en": "sleep", "zh": "睡觉"},
            {"en": "noise", "zh": "嘈杂声"},
            {"en": "disturbed", "zh": "被扰"},
            {"en": "note", "zh": "便条"},
            {"en": "smile", "zh": "微笑"},
        ],
        "storyHintZh": "梗概：Mary因火车上小孩喧哗，倍感受扰，后收到其感谢便条，反被逗乐。",
        "fix3q": {
            2: ["What activities did you participate in?", "What activities did you take part in?"],
        },
    },
}

VERIFIED_2020_TOPICS: dict[str, str] = {
    "2020-A": "古扇展览",
    "2020-B": "园艺",
    "2020-C": "组织阅读活动",
    "2020-D": "大学开放日",
}


def normalize_quotes(text: str) -> str:
    return (
        (text or "")
        .replace("\u2018", "'")
        .replace("\u2019", "'")
        .replace("\u201c", '"')
        .replace("\u201d", '"')
        .replace("\u2014", " - ")
        .replace("\u2013", " - ")
        .replace("\u00a0", " ")
    )


def clean_english_passage(text: str) -> str:
    t = normalize_quotes(text)
    t = re.sub(r"\([^)]*\)|\[[^\]]*\]", " ", t)
    t = re.sub(r"[\(\)\[\]]", " ", t)
    t = re.sub(r"\s+", " ", t).strip()
    return t


def split_sentences_en(text: str) -> list[str]:
    return [p.strip() for p in re.split(r"(?<=[.!?])\s+", text.strip()) if p.strip()]


def parse_keywords_from_legacy(raw_list: list[Any]) -> list[dict[str, str]]:
    out: list[dict[str, str]] = []
    for item in raw_list or []:
        s = str(item).strip()
        m = re.match(r"^(.+?)\s*[（(]([^()（）]*)[)）]\s*$", s)
        if m:
            en = normalize_quotes(m.group(1)).strip()
            zh = m.group(2).strip()
            if en and zh:
                out.append({"en": en, "zh": zh})
    return out[:5]


def make_keypoints(text: str) -> list[str]:
    sents = split_sentences_en(text)
    if not sents:
        return []
    step = max(1, (len(sents) + 8) // 9)
    return [" ".join(sents[j : j + step]) for j in range(0, len(sents), step)]


def ffprobe_json(path: Path) -> dict[str, Any]:
    out = subprocess.check_output(
        [
            "ffprobe",
            "-v",
            "error",
            "-show_entries",
            "format=duration,size:stream=codec_type,codec_name,width,height",
            "-of",
            "json",
            str(path),
        ],
        text=True,
    )
    return json.loads(out)


def detect_silences(
    path: Path,
    *,
    noise_db: int = -35,
    min_dur: float = 3.5,
    start_sec: float | None = None,
    duration_sec: float | None = None,
) -> list[tuple[float, float, float]]:
    """Returns list of (start, end, duration) in seconds relative to input file."""
    cmd = ["ffmpeg", "-hide_banner", "-nostats"]
    offset = 0.0
    if start_sec is not None and start_sec > 0:
        cmd += ["-ss", f"{start_sec:.3f}"]
        offset = start_sec
    cmd += ["-i", str(path)]
    if duration_sec is not None and duration_sec > 0:
        cmd += ["-t", f"{duration_sec:.3f}"]
    cmd += ["-vn", "-af", f"silencedetect=noise={noise_db}dB:d={min_dur}", "-f", "null", "-"]
    proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
    stderr = proc.stderr
    results: list[tuple[float, float, float]] = []
    for m in re.finditer(
        r"silence_end:\s*([0-9.]+)\s*\|\s*silence_duration:\s*([0-9.]+)", stderr
    ):
        end_t = float(m.group(1)) + offset
        dur = float(m.group(2))
        start_t = max(offset, end_t - dur)
        results.append((round(start_t, 3), round(end_t, 3), round(dur, 3)))
    return results


def _sample_gray_frames_fps(
    path: Path,
    start_sec: float,
    duration_sec: float,
    *,
    fps: int = 5,
    width: int = 64,
    height: int = 36,
) -> tuple[list[bytes], int, int]:
    cmd = [
        "ffmpeg",
        "-hide_banner",
        "-loglevel",
        "error",
        "-ss",
        f"{start_sec:.3f}",
        "-i",
        str(path),
        "-t",
        f"{duration_sec:.3f}",
        "-vf",
        f"fps={fps},crop=iw*0.65:ih*0.6:iw*0.25:ih*0.2,scale={width}:{height},format=gray",
        "-f",
        "rawvideo",
        "-",
    ]
    raw = subprocess.check_output(cmd)
    frame_size = width * height
    n_frames = len(raw) // frame_size
    frames = [raw[i * frame_size : (i + 1) * frame_size] for i in range(n_frames)]
    return frames, width, height


def _sample_gray_frames(
    path: Path, start_sec: float, duration_sec: float
) -> tuple[list[bytes], int, int]:
    return _sample_gray_frames_fps(path, start_sec, duration_sec, fps=1, width=80, height=45)


def _frame_mad(a: bytes, b: bytes) -> float:
    return sum(abs(x - y) for x, y in zip(a, b)) / max(1, len(a))


def detect_exact_part_a_listen_start(
    path: Path, listen_end: float, rec_dur: float
) -> tuple[float, dict[str, Any]]:
    """Anchor on the static Part A intro slide and align start inside the silence gap
    immediately before the video clip so neither intro narration nor opening audio is clipped.
    """
    est_start = max(0.0, listen_end - rec_dur)
    scan_start = max(0.0, est_start - 8.0)
    scan_end = min(listen_end - 45.0, est_start + 5.0)
    scan_dur = max(4.0, scan_end - scan_start)

    fps = 5
    frames, _w, _h = _sample_gray_frames_fps(
        path, scan_start, scan_dur, fps=fps, width=64, height=36
    )
    v_start: float | None = None
    if len(frames) >= 2:
        ref = frames[0]
        for i in range(1, len(frames)):
            if _frame_mad(frames[i], ref) > 10.0:
                nxt = frames[min(i + 1, len(frames) - 1)]
                if _frame_mad(nxt, ref) > 10.0:
                    v_start = round(scan_start + i * (1.0 / fps), 2)
                    break

    a_start = max(0.0, (v_start - 4.0) if v_start is not None else scan_start)
    a_dur = max(1.0, min(listen_end - a_start, 8.0))
    sils = detect_silences(
        path, noise_db=-40, min_dur=0.30, start_sec=a_start, duration_sec=a_dur
    )

    chosen_sil: tuple[float, float, float] | None = None
    if sils:
        anchor = v_start if v_start is not None else est_start
        containing = [s for s in sils if s[0] - 0.15 <= anchor <= s[1] + 0.40]
        if containing:
            chosen_sil = max(containing, key=lambda s: s[2])
        else:
            near = [
                s for s in sils
                if abs(s[1] - anchor) <= 2.5 or abs(s[0] - anchor) <= 2.5
            ]
            if near:
                chosen_sil = max(near, key=lambda s: s[2])

    meta: dict[str, Any] = {
        "vStartSec": v_start,
        "silStartSec": None,
        "silEndSec": None,
        "leadSilenceSec": None,
        "introMarginSec": None,
    }
    if chosen_sil is not None:
        sil_s, sil_e, _sil_d = chosen_sil
        safe_lo = sil_s + PART_A_MIN_INTRO_MARGIN_SEC
        safe_hi = max(safe_lo, sil_e - PART_A_MIN_LEAD_SILENCE_SEC)
        if v_start is not None:
            listen_start = min(max(v_start, safe_lo), safe_hi)
        else:
            listen_start = safe_hi
        meta["silStartSec"] = round(sil_s, 3)
        meta["silEndSec"] = round(sil_e, 3)
        meta["leadSilenceSec"] = round(sil_e - listen_start, 3)
        meta["introMarginSec"] = round(listen_start - sil_s, 3)
    else:
        listen_start = v_start if v_start is not None else est_start

    return round(listen_start, 2), meta


def verify_part_a_leading_audio(
    mp4_path: Path,
    *,
    min_lead_silence_sec: float = 0.25,
    max_open_db: float = -35.0,
) -> list[str]:
    """Verify transcoded Part A mp4 starts with clean silence and speaks promptly thereafter."""
    errs: list[str] = []
    if not mp4_path.is_file():
        return [f"{mp4_path}: file missing"]

    vol_proc = subprocess.run(
        [
            "ffmpeg",
            "-hide_banner",
            "-nostats",
            "-i",
            str(mp4_path),
            "-t",
            "0.25",
            "-vn",
            "-af",
            "volumedetect",
            "-f",
            "null",
            "-",
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    m_max = re.search(r"max_volume:\s*(-?\d+(?:\.\d+)?|-inf)\s*dB", vol_proc.stderr)
    if not m_max:
        errs.append(f"{mp4_path.name}: volumedetect missing max_volume")
    else:
        raw_val = m_max.group(1)
        max_db = float("-inf") if raw_val == "-inf" else float(raw_val)
        if max_db > max_open_db:
            errs.append(
                f"{mp4_path.name}: opening 0.25s max_volume={max_db:.1f}dB > {max_open_db:.1f}dB"
            )

    sil_proc = subprocess.run(
        [
            "ffmpeg",
            "-hide_banner",
            "-nostats",
            "-i",
            str(mp4_path),
            "-t",
            "8.0",
            "-vn",
            "-af",
            "silencedetect=noise=-35dB:d=0.05",
            "-f",
            "null",
            "-",
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    s_starts = [float(x) for x in re.findall(r"silence_start:\s*([-\d.]+)", sil_proc.stderr)]
    s_ends = [
        (float(x), float(y))
        for x, y in re.findall(
            r"silence_end:\s*([0-9.]+)\s*\|\s*silence_duration:\s*([0-9.]+)",
            sil_proc.stderr,
        )
    ]
    if not s_starts or s_starts[0] > 0.05:
        errs.append(
            f"{mp4_path.name}: no silence starting at <=0.05s (starts={s_starts[:3]})"
        )
    elif not s_ends:
        errs.append(f"{mp4_path.name}: opening 8.0s is entirely silent (no speech onset)")
    else:
        lead_sil = s_ends[0][0]
        if lead_sil < min_lead_silence_sec:
            errs.append(
                f"{mp4_path.name}: leading silence {lead_sil:.3f}s < {min_lead_silence_sec:.3f}s"
            )
        elif lead_sil > 6.5:
            errs.append(
                f"{mp4_path.name}: leading silence {lead_sil:.3f}s > 6.5s (speech starts too late)"
            )
    return errs


def detect_part_a_window(path: Path, pid: str) -> dict[str, Any]:
    total_dur = float(ffprobe_json(path)["format"]["duration"])
    silences = detect_silences(path, noise_db=-35, min_dur=3.5)

    # S_prep: first silence >= 50s with start in [115, 205]
    s_prep = None
    for s in silences:
        if s[2] >= 50.0 and 115.0 <= s[0] <= 205.0:
            s_prep = s
            break
    if s_prep is None:
        # fallback wider search
        for s in silences:
            if s[2] >= 45.0 and 100.0 <= s[0] <= 220.0:
                s_prep = s
                break
    if s_prep is None:
        raise RuntimeError(f"{pid}: could not find Part A prep silence. silences={silences[:12]}")

    # S_rec: first silence >= 50s after S_prep.end (start in [245, 360])
    s_rec = None
    for s in silences:
        if s[0] >= s_prep[1] + 20.0 and s[2] >= 48.0 and s[0] <= 380.0:
            s_rec = s
            break
    if s_rec is None:
        raise RuntimeError(f"{pid}: could not find Part A record silence. s_prep={s_prep}, silences={silences[:12]}")

    listen_end = s_prep[0]
    rec_start = s_rec[0]
    rec_end = s_rec[1]
    rec_dur = round(rec_end - rec_start, 2)

    listen_start, start_meta = detect_exact_part_a_listen_start(path, listen_end, rec_dur)
    listen_dur = round(listen_end - listen_start, 2)

    out: dict[str, Any] = {
        "pid": pid,
        "totalDur": round(total_dur, 2),
        "listenStartSec": round(listen_start, 2),
        "listenEndSec": round(listen_end, 2),
        "listenDur": listen_dur,
        "recStartSec": round(rec_start, 2),
        "recEndSec": round(rec_end, 2),
        "recDur": rec_dur,
        "silences": silences,
    }
    if start_meta.get("leadSilenceSec") is not None:
        out["leadSilenceSec"] = start_meta["leadSilenceSec"]
    if start_meta.get("introMarginSec") is not None:
        out["introMarginSec"] = start_meta["introMarginSec"]
    return out


def _find_contiguous_pairs(
    silences: list[tuple[float, float, float]],
    *,
    prep_lo: float,
    prep_hi: float,
    rec_lo: float,
    rec_hi: float,
    count: int,
    max_gap_between_pair: float = 4.0,
) -> list[tuple[tuple[float, float, float], tuple[float, float, float]]]:
    """Find `count` pairs of (prep_silence, rec_silence) closely following each other."""
    pairs = []
    i = 0
    while i < len(silences) - 1:
        a = silences[i]
        b = silences[i + 1]
        if (
            prep_lo <= a[2] <= prep_hi
            and rec_lo <= b[2] <= rec_hi
            and 0.0 <= (b[0] - a[1]) <= max_gap_between_pair
        ):
            pairs.append((a, b))
            i += 2
            continue
        i += 1
    if len(pairs) < count:
        return []
    return pairs[:count]


def detect_part_b_c_windows(
    path: Path, pid: str, s_rec_end: float, silences: list[tuple[float, float, float]]
) -> dict[str, Any]:
    """Detect exact Part B and Part C audio slice windows for a brand-new full-exam video."""
    after_a = [s for s in silences if s[0] >= s_rec_end + 10.0]

    # Scenario prep silence: usually 20..42s, first big silence after Part A ends
    s_b_prep = None
    for s in after_a:
        if 19.0 <= s[2] <= 45.0 and s[0] <= s_rec_end + 100.0:
            s_b_prep = s
            break
    if s_b_prep is None:
        raise RuntimeError(f"{pid}: missing Part B scenario prep silence; after_a={after_a[:8]}")

    after_b_prep = [s for s in after_a if s[0] >= s_b_prep[1] + 5.0]

    # Find 3Q pairs: (prep ~19-28s, rec ~10-16s)
    pairs_3q = _find_contiguous_pairs(
        after_b_prep, prep_lo=18.5, prep_hi=28.0, rec_lo=9.5, rec_hi=17.0, count=3, max_gap_between_pair=5.0
    )
    if len(pairs_3q) != 3:
        raise RuntimeError(f"{pid}: expected 3 pairs for 3Q, got {pairs_3q}; after_b_prep={after_b_prep[:12]}")

    after_3q = [s for s in after_b_prep if s[0] >= pairs_3q[-1][1][1] + 5.0]

    # Find 5A pairs: (prep ~9-15s, rec ~9-17s)
    pairs_5a = _find_contiguous_pairs(
        after_3q, prep_lo=8.5, prep_hi=15.0, rec_lo=8.5, rec_hi=17.5, count=5, max_gap_between_pair=5.0
    )
    if len(pairs_5a) != 5:
        raise RuntimeError(f"{pid}: expected 5 pairs for 5A, got {pairs_5a}; after_3q={after_3q[:14]}")

    # Part B origin & end
    part_b_origin = s_b_prep[1]
    part_b_end = pairs_5a[-1][0][0] + 1.0  # right after 5A Q5 question finishes

    dialogue_end = round(pairs_3q[0][0][0] - part_b_origin, 2)

    # Separate Q3 reply end, 5A instruction prompt, and 5A Q1 question between pairs_3q[2][1].end and pairs_5a[0][0].start
    gap_start = pairs_3q[2][1][1]
    gap_end = pairs_5a[0][0][0]
    fine_sils = detect_silences(
        path, noise_db=-35, min_dur=0.8, start_sec=gap_start, duration_sec=gap_end - gap_start
    )
    # The last silence inside [gap_start, gap_end] before the final ~4-16s question is Q1's start.
    # The 5A prompt is ~11s long; typically: [Q3 reply] -> silence -> [5A prompt ~11s] -> silence -> [Q1 ~4-12s] -> Q1 prep
    q1_start_abs = max(gap_start, gap_end - 12.0)
    q3_reply_end_abs = min(gap_end - 15.0, gap_start + 55.0)
    if fine_sils:
        # Look for silence ending 2.5..16s before gap_end as Q1 question start
        q1_candidates = [s for s in fine_sils if 2.0 <= (gap_end - s[1]) <= 16.5]
        if q1_candidates:
            q1_sil = q1_candidates[-1]
            q1_start_abs = q1_sil[1]
            # Look for silence before the ~9-18s 5A prompt
            prompt_candidates = [s for s in fine_sils if 8.0 <= (q1_sil[0] - s[1]) <= 22.0]
            if prompt_candidates:
                q3_reply_end_abs = prompt_candidates[-1][0]
            else:
                q3_reply_end_abs = max(gap_start + 15.0, q1_sil[0] - 12.0)
        else:
            q3_reply_end_abs = max(gap_start + 15.0, fine_sils[-1][0])

    three_q_windows = []
    for i in range(3):
        r_start = round(pairs_3q[i][1][1] - part_b_origin, 2)
        if i < 2:
            r_end = round(pairs_3q[i + 1][0][0] - part_b_origin, 2)
        else:
            r_end = round(q3_reply_end_abs - part_b_origin, 2)
        three_q_windows.append({"replyStartSec": r_start, "replyEndSec": r_end})

    five_a_windows = []
    for i in range(5):
        if i == 0:
            q_start_abs = q1_start_abs
        else:
            q_start_abs = pairs_5a[i - 1][1][1]
        q_end_abs = pairs_5a[i][0][0]
        # Guard against extra instruction silence pushing start too far back
        if q_end_abs - q_start_abs > 18.0:
            q_start_abs = max(q_start_abs, q_end_abs - 12.0)
        five_a_windows.append({
            "questionStartSec": round(q_start_abs - part_b_origin, 2),
            "questionEndSec": round(q_end_abs - part_b_origin, 2),
        })

    # Part C: prompt-read silence (13..24s) after 5A Q5 rec end
    after_5a = [s for s in silences if s[0] >= pairs_5a[-1][1][1] - 1.0]
    s_c_prompt = None
    for s in after_5a:
        if 12.5 <= s[2] <= 24.0 and s[0] <= pairs_5a[-1][1][1] + 50.0:
            s_c_prompt = s
            break
    if s_c_prompt is None:
        raise RuntimeError(f"{pid}: missing Part C prompt silence; after_5a={after_5a[:8]}")

    part_c_origin = s_c_prompt[1]
    s_c_prep = None
    for s in after_5a:
        if s[0] >= part_c_origin + 100.0 and s[2] >= 50.0:
            s_c_prep = s
            break
    if s_c_prep is None:
        raise RuntimeError(f"{pid}: missing Part C prep silence after {part_c_origin}")

    part_c_end = s_c_prep[0]
    c_total = part_c_end - part_c_origin

    # Fine silence detection inside [part_c_origin, part_c_end] to find gap between Play 1 and Play 2
    c_sils = detect_silences(
        path, noise_db=-35, min_dur=1.8, start_sec=part_c_origin, duration_sec=c_total
    )
    mid_lo = part_c_origin + c_total * 0.40
    mid_hi = part_c_origin + c_total * 0.60
    mid_candidates = [s for s in c_sils if mid_lo <= (s[0] + s[1]) / 2.0 <= mid_hi]
    if mid_candidates:
        gap = max(mid_candidates, key=lambda s: s[2])
        first_end = round(gap[0] - part_c_origin, 2)
        second_start = round(gap[1] - part_c_origin, 2)
    else:
        # fallback wider search with -32dB / 1.2s
        c_sils2 = detect_silences(
            path, noise_db=-32, min_dur=1.2, start_sec=part_c_origin + c_total * 0.35, duration_sec=c_total * 0.30
        )
        if c_sils2:
            gap = max(c_sils2, key=lambda s: s[2])
            first_end = round(gap[0] - part_c_origin, 2)
            second_start = round(gap[1] - part_c_origin, 2)
        else:
            half = round(c_total / 2.0, 2)
            first_end = half
            second_start = half

    return {
        "partB": {
            "originSec": round(part_b_origin, 3),
            "endSec": round(part_b_end, 3),
            "durationSec": round(part_b_end - part_b_origin, 2),
            "dialogueStartSec": 0.0,
            "dialogueEndSec": dialogue_end,
            "threeQuestions": three_q_windows,
            "fiveAnswers": five_a_windows,
        },
        "partC": {
            "originSec": round(part_c_origin, 3),
            "endSec": round(part_c_end, 3),
            "durationSec": round(c_total, 2),
            "firstPlayStartSec": 0.0,
            "firstPlayEndSec": first_end,
            "secondPlayStartSec": second_start,
            "secondPlayEndSec": round(c_total, 2),
        },
    }


def validate_part_a_window(w: dict[str, Any]) -> list[str]:
    errs = []
    pid = w["pid"]
    ld = w["listenDur"]
    rd = w["recDur"]
    if not (48.0 <= ld <= 78.0):
        errs.append(f"{pid}: listenDur={ld} out of [48, 78]")
    if not (48.0 <= rd <= 78.0):
        errs.append(f"{pid}: recDur={rd} out of [48, 78]")
    if abs(ld - rd) > 10.0:
        errs.append(f"{pid}: |listenDur({ld}) - recDur({rd})| > 10s")
    return errs


def validate_part_bc_windows(pid: str, bc: dict[str, Any]) -> list[str]:
    errs = []
    pb = bc["partB"]
    pc = bc["partC"]
    if not (25.0 <= pb["dialogueEndSec"] <= 95.0):
        errs.append(f"{pid}: partB dialogueEndSec={pb['dialogueEndSec']}")
    prev = pb["dialogueEndSec"]
    for i, q in enumerate(pb["threeQuestions"]):
        dur = q["replyEndSec"] - q["replyStartSec"]
        if not (15.0 <= dur <= 85.0):
            errs.append(f"{pid}: 3Q[{i}] reply dur={dur:.2f}s ({q})")
        if q["replyStartSec"] <= prev:
            errs.append(f"{pid}: 3Q[{i}] replyStart {q['replyStartSec']} <= prev {prev}")
        prev = q["replyEndSec"]
    for i, q in enumerate(pb["fiveAnswers"]):
        dur = q["questionEndSec"] - q["questionStartSec"]
        if not (2.0 <= dur <= 19.0):
            errs.append(f"{pid}: 5A[{i}] q dur={dur:.2f}s ({q})")
        if q["questionStartSec"] < prev - 0.5:
            errs.append(f"{pid}: 5A[{i}] qStart {q['questionStartSec']} < prev {prev}")
        prev = q["questionEndSec"]
    p1 = pc["firstPlayEndSec"] - pc["firstPlayStartSec"]
    p2 = pc["secondPlayEndSec"] - pc["secondPlayStartSec"]
    if not (55.0 <= p1 <= 135.0):
        errs.append(f"{pid}: partC play1 dur={p1:.2f}s")
    if not (55.0 <= p2 <= 135.0):
        errs.append(f"{pid}: partC play2 dur={p2:.2f}s")
    if pc["secondPlayStartSec"] < pc["firstPlayEndSec"]:
        errs.append(f"{pid}: partC play2 starts before play1 ends")
    return errs


def find_all_extracted_videos(extracted_dir: Path) -> list[tuple[str, Path]]:
    found = []
    for mp4 in sorted(extracted_dir.glob("videos-*/*.mp4")):
        found.append((mp4.stem, mp4))
    return found


def transcode_part_a_mp4(
    src_mp4: Path,
    out_mp4: Path,
    listen_start: float,
    listen_end: float,
    rec_start: float,
    rec_end: float,
) -> dict[str, Any]:
    out_mp4.parent.mkdir(parents=True, exist_ok=True)
    tmp_mp4 = out_mp4.with_suffix(".tmp.mp4")
    listen_dur = listen_end - listen_start
    rec_dur = rec_end - rec_start

    # Concatenate Listen [listen_start..listen_end] (with audio) + Record [rec_start..rec_end] (silent audio)
    # Using -ss before -i on two inputs avoids decoding the whole ~22-minute file.
    filter_complex = (
        f"[0:v]scale=-2:720,setpts=PTS-STARTPTS[v0];"
        f"[0:a]aresample=44100,aformat=channel_layouts=mono,asetpts=PTS-STARTPTS[a0];"
        f"[1:v]scale=-2:720,setpts=PTS-STARTPTS[v1];"
        f"anullsrc=r=44100:cl=mono,atrim=duration={rec_dur:.3f},asetpts=PTS-STARTPTS[a1];"
        f"[v0][a0][v1][a1]concat=n=2:v=1:a=1[v][a]"
    )
    cmd = [
        "ffmpeg",
        "-y",
        "-hide_banner",
        "-loglevel",
        "error",
        "-ss",
        f"{listen_start:.3f}",
        "-t",
        f"{listen_dur:.3f}",
        "-i",
        str(src_mp4),
        "-ss",
        f"{rec_start:.3f}",
        "-t",
        f"{rec_dur:.3f}",
        "-i",
        str(src_mp4),
        "-filter_complex",
        filter_complex,
        "-map",
        "[v]",
        "-map",
        "[a]",
        "-c:v",
        "libx264",
        "-preset",
        "veryfast",
        "-crf",
        "27",
        "-threads",
        "2",
        "-pix_fmt",
        "yuv420p",
        "-g",
        "60",
        "-c:a",
        "aac",
        "-b:a",
        "64k",
        "-ac",
        "1",
        "-ar",
        "44100",
        "-movflags",
        "+faststart",
        str(tmp_mp4),
    ]
    subprocess.run(cmd, check=True)
    os.replace(tmp_mp4, out_mp4)

    probe = ffprobe_json(out_mp4)
    fmt = probe["format"]
    vstream = next(s for s in probe["streams"] if s["codec_type"] == "video")
    total_dur = round(float(fmt["duration"]), 2)
    return {
        "listenStartSec": 0.0,
        "listenEndSec": round(listen_dur, 2),
        "recStartSec": round(listen_dur, 2),
        "recEndSec": total_dur,
        "durationSec": total_dur,
        "sizeBytes": int(fmt["size"]),
        "width": int(vstream["width"]),
        "height": int(vstream["height"]),
    }


def extract_m4a_slice(src_mp4: Path, out_m4a: Path, origin_sec: float, duration_sec: float) -> int:
    out_m4a.parent.mkdir(parents=True, exist_ok=True)
    tmp_m4a = out_m4a.with_suffix(".tmp.m4a")
    cmd = [
        "ffmpeg",
        "-y",
        "-hide_banner",
        "-loglevel",
        "error",
        "-ss",
        f"{origin_sec:.3f}",
        "-t",
        f"{duration_sec:.3f}",
        "-i",
        str(src_mp4),
        "-vn",
        "-c:a",
        "aac",
        "-b:a",
        "64k",
        "-ac",
        "1",
        "-ar",
        "44100",
        "-movflags",
        "+faststart",
        str(tmp_m4a),
    ]
    subprocess.run(cmd, check=True)
    os.replace(tmp_m4a, out_m4a)
    return int(out_m4a.stat().st_size)


def _process_one_extracted(
    pid: str,
    src_mp4: Path,
    media_out_dir: Path,
    detect_only: bool = False,
    cached_entry: dict[str, Any] | None = None,
    force_retranscode: bool = False,
) -> dict[str, Any]:
    if (
        not detect_only
        and not force_retranscode
        and cached_entry
        and not cached_entry.get("errors")
        and isinstance(cached_entry.get("partA_window"), dict)
        and (pid not in NEW_PAPER_IDS or isinstance(cached_entry.get("partBC_window"), dict))
    ):
        w = dict(cached_entry["partA_window"])
        bc = cached_entry.get("partBC_window")
        errs: list[str] = []
    else:
        w_full = detect_part_a_window(src_mp4, pid)
        errs = validate_part_a_window(w_full)
        bc = None
        if pid in NEW_PAPER_IDS:
            bc = detect_part_b_c_windows(src_mp4, pid, w_full["recEndSec"], w_full["silences"])
            errs.extend(validate_part_bc_windows(pid, bc))
        w = {k: v for k, v in w_full.items() if k != "silences"}

    result: dict[str, Any] = {
        "pid": pid,
        "partA_window": w,
        "errors": errs,
    }
    if bc is not None:
        result["partBC_window"] = bc

    if detect_only or errs:
        return result

    paper_media_dir = media_out_dir / "papers" / pid
    part_a_mp4 = paper_media_dir / "partA.mp4"
    expected_ld = round(w["listenEndSec"] - w["listenStartSec"], 2)
    expected_rd = round(w["recEndSec"] - w["recStartSec"], 2)
    expected_total = expected_ld + expected_rd
    need_transcode = force_retranscode
    if not need_transcode and part_a_mp4.is_file() and part_a_mp4.stat().st_size > 100_000:
        try:
            probe = ffprobe_json(part_a_mp4)
            v = next(s for s in probe["streams"] if s["codec_type"] == "video")
            probed_dur = float(probe["format"]["duration"])
            audio_errs = verify_part_a_leading_audio(part_a_mp4)
            if (
                int(v["height"]) == 720
                and probed_dur > 90.0
                and abs(probed_dur - expected_total) <= 0.8
                and not audio_errs
            ):
                td = round(probed_dur, 2)
                result["partA_media"] = {
                    "listenStartSec": 0.0,
                    "listenEndSec": expected_ld,
                    "recStartSec": expected_ld,
                    "recEndSec": td,
                    "durationSec": td,
                    "sizeBytes": int(probe["format"]["size"]),
                    "width": int(v["width"]),
                    "height": int(v["height"]),
                }
            else:
                need_transcode = True
        except Exception:
            need_transcode = True
    else:
        need_transcode = True

    if need_transcode:
        result["partA_media"] = transcode_part_a_mp4(
            src_mp4,
            part_a_mp4,
            w["listenStartSec"],
            w["listenEndSec"],
            w["recStartSec"],
            w["recEndSec"],
        )
        audio_errs = verify_part_a_leading_audio(part_a_mp4)
        if audio_errs:
            result["errors"].extend(audio_errs)

    if bc is not None:
        pb_out = paper_media_dir / "partB.m4a"
        pc_out = paper_media_dir / "partC.m4a"
        if not (pb_out.is_file() and pb_out.stat().st_size > 50_000):
            pb_sz = extract_m4a_slice(src_mp4, pb_out, bc["partB"]["originSec"], bc["partB"]["durationSec"])
        else:
            pb_sz = int(pb_out.stat().st_size)
        if not (pc_out.is_file() and pc_out.stat().st_size > 50_000):
            pc_sz = extract_m4a_slice(src_mp4, pc_out, bc["partC"]["originSec"], bc["partC"]["durationSec"])
        else:
            pc_sz = int(pc_out.stat().st_size)
        result["partB_sizeBytes"] = pb_sz
        result["partC_sizeBytes"] = pc_sz

    return result


def _load_raw_2018_e_timeline() -> dict[str, float]:
    """Read raw source timestamps for 2018-E from legacy celst papers.json (never migrated assets)."""
    if CELST_LEGACY_JSON.is_file():
        try:
            legacy_raw = json.loads(CELST_LEGACY_JSON.read_text(encoding="utf-8"))
            for p in legacy_raw.get("papers", []):
                if p.get("id") == "2018-E":
                    tl = (p.get("partA") or {}).get("timeline") or {}
                    le = float(tl.get("prepStartSec") or RAW_2018E_TIMELINE["listenEndSec"])
                    rs = float(tl.get("recStartSec") or RAW_2018E_TIMELINE["recStartSec"])
                    re_ = float(tl.get("recEndSec") or RAW_2018E_TIMELINE["recEndSec"])
                    if re_ > rs > le > 45.0:
                        return {
                            "listenEndSec": le,
                            "recStartSec": rs,
                            "recEndSec": re_,
                        }
        except Exception:
            pass
    return dict(RAW_2018E_TIMELINE)


def _process_2018_e(media_out_dir: Path) -> dict[str, Any]:
    raw_tl = _load_raw_2018_e_timeline()
    listen_end = raw_tl["listenEndSec"]
    rec_start = raw_tl["recStartSec"]
    rec_end = raw_tl["recEndSec"]

    if not (TMP_2018E_RAW.is_file() and TMP_2018E_RAW.stat().st_size > 1_000_000):
        print(f"Downloading 2018-E raw video from {URL_2018E_RAW} ...", flush=True)
        req = urllib.request.Request(URL_2018E_RAW, headers={"User-Agent": "OpenCELST-Importer/1.0"})
        with urllib.request.urlopen(req, timeout=120) as resp:
            TMP_2018E_RAW.write_bytes(resp.read())

    listen_start, start_meta = detect_exact_part_a_listen_start(
        TMP_2018E_RAW, listen_end, rec_end - rec_start
    )
    out_mp4 = media_out_dir / "papers" / "2018-E" / "partA.mp4"
    media_info = transcode_part_a_mp4(
        TMP_2018E_RAW, out_mp4, listen_start, listen_end, rec_start, rec_end
    )
    errs = verify_part_a_leading_audio(out_mp4)
    pw: dict[str, Any] = {
        "listenStartSec": listen_start,
        "listenEndSec": listen_end,
        "listenDur": round(listen_end - listen_start, 2),
        "recStartSec": rec_start,
        "recEndSec": rec_end,
        "recDur": round(rec_end - rec_start, 2),
    }
    if start_meta.get("leadSilenceSec") is not None:
        pw["leadSilenceSec"] = start_meta["leadSilenceSec"]
    if start_meta.get("introMarginSec") is not None:
        pw["introMarginSec"] = start_meta["introMarginSec"]
    return {
        "pid": "2018-E",
        "partA_window": pw,
        "partA_media": media_info,
        "errors": errs,
    }


def cmd_detect_or_transcode(args: argparse.Namespace) -> int:
    extracted_dir = Path(args.extracted_dir)
    media_out_dir = Path(args.media_out_dir)
    media_out_dir.mkdir(parents=True, exist_ok=True)

    videos = find_all_extracted_videos(extracted_dir)
    if args.only:
        only_set = set(args.only)
        videos = [(pid, p) for pid, p in videos if pid in only_set]
    print(f"Found {len(videos)} extracted videos to process (detect_only={args.detect})", flush=True)

    results: dict[str, dict[str, Any]] = {}
    manifest_path = media_out_dir / "media_manifest.json"
    if manifest_path.is_file() and not args.detect:
        try:
            old = json.loads(manifest_path.read_text(encoding="utf-8"))
            if isinstance(old, dict) and isinstance(old.get("papers"), dict):
                results.update(old["papers"])
        except Exception:
            pass

    def _save_manifest() -> int:
        total_b = 0
        for r in results.values():
            if "partA_media" in r:
                total_b += int(r["partA_media"]["sizeBytes"])
            total_b += int(r.get("partB_sizeBytes", 0))
            total_b += int(r.get("partC_sizeBytes", 0))
        manifest_obj = {
            "count": len(results),
            "totalBytes": total_b,
            "papers": dict(sorted(results.items())),
        }
        tmp_mf = manifest_path.with_suffix(".tmp.json")
        tmp_mf.write_text(json.dumps(manifest_obj, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp_mf, manifest_path)
        return total_b

    all_errors: list[str] = []
    workers = 1 if args.detect else max(1, int(args.workers))
    with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as ex:
        fut_map = {
            ex.submit(
                _process_one_extracted,
                pid,
                path,
                media_out_dir,
                args.detect,
                results.get(pid),
                args.force_retranscode,
            ): pid
            for pid, path in videos
        }
        done_count = 0
        for fut in concurrent.futures.as_completed(fut_map):
            pid = fut_map[fut]
            done_count += 1
            try:
                res = fut.result()
            except Exception as exc:
                msg = f"{pid}: EXCEPTION {exc}"
                print(f"[{done_count}/{len(videos)}] ERROR {msg}", flush=True)
                all_errors.append(msg)
                continue
            results[pid] = res
            _save_manifest()
            if res["errors"]:
                for e in res["errors"]:
                    all_errors.append(e)
                print(f"[{done_count}/{len(videos)}] WARN {pid}: {res['errors']}", flush=True)
            else:
                pw = res["partA_window"]
                extra = ""
                if "partA_media" in res:
                    mb = res["partA_media"]["sizeBytes"] / (1024 * 1024)
                    extra = f" -> {mb:.2f} MB ({res['partA_media']['width']}x{res['partA_media']['height']})"
                if "partBC_window" in res:
                    pb = res["partBC_window"]["partB"]
                    pc = res["partBC_window"]["partC"]
                    extra += f" | B:{pb['durationSec']}s C:{pc['durationSec']}s"
                print(
                    f"[{done_count}/{len(videos)}] OK {pid}: L={pw['listenStartSec']:.1f}-{pw['listenEndSec']:.1f}({pw['listenDur']:.1f}s) "
                    f"R={pw['recStartSec']:.1f}-{pw['recEndSec']:.1f}({pw['recDur']:.1f}s){extra}",
                    flush=True,
                )

    if not args.detect and (not args.only or "2018-E" in args.only):
        print("Processing 2018-E from existing release mirror ...", flush=True)
        res_18e = _process_2018_e(media_out_dir)
        results["2018-E"] = res_18e
        if res_18e["errors"]:
            for e in res_18e["errors"]:
                all_errors.append(e)
            print(f"WARN 2018-E: {res_18e['errors']}", flush=True)
        else:
            pw18 = res_18e["partA_window"]
            mb = res_18e["partA_media"]["sizeBytes"] / (1024 * 1024)
            print(
                f"OK 2018-E: L={pw18['listenStartSec']:.2f}-{pw18['listenEndSec']:.2f}({pw18['listenDur']:.2f}s) "
                f"-> {mb:.2f} MB ({res_18e['partA_media']['width']}x{res_18e['partA_media']['height']})",
                flush=True,
            )

    # Save manifest
    total_bytes = _save_manifest()
    print(f"Saved {manifest_path} ({len(results)} papers, {total_bytes / 1024 / 1024:.1f} MiB)", flush=True)

    if all_errors:
        print(f"\nFOUND {len(all_errors)} ERRORS/WARNINGS:", flush=True)
        for e in all_errors:
            print("  -", e, flush=True)
        return 1
    return 0


def _build_vps_part_a_fields(pid: str, pa_text: str, media_info: dict[str, Any], orig_pa: dict[str, Any]) -> dict[str, Any]:
    listen_start = 0.0
    listen_end = round(float(media_info["listenEndSec"]), 2)
    rec_start = round(float(media_info["recStartSec"]), 2)
    rec_end = round(float(media_info["recEndSec"]), 2)
    total_ms = int(round(rec_end * 1000))
    primary_url = f"{MEDIA_PRIMARY_BASE}/{pid}/partA.mp4"
    backup_url = f"{MEDIA_BACKUP_BASE}/{pid}/partA.mp4"

    cleaned_text = clean_english_passage(pa_text)
    sents = split_sentences_en(cleaned_text)
    highlight = orig_pa.get("highlightSentence") or (max(sents, key=len) if sents else "")
    highlight = clean_english_passage(highlight)
    speaker_hint = orig_pa.get("speakerHint") or f"原真题视频 · {len(cleaned_text.split())} 词"

    return {
        "title": "Part A Reading Aloud（模仿朗读）",
        "fullScore": 20,
        "modelAudio": "audio/partA.mp3",
        "videoUrl": primary_url,
        "burnedInSubtitles": True,
        "listenStartSec": listen_start,
        "listenEndSec": listen_end,
        "recStartSec": rec_start,
        "recEndSec": rec_end,
        "videoTimeline": {
            "listenStartSec": listen_start,
            "listenEndSec": listen_end,
            "recStartSec": rec_start,
            "recEndSec": rec_end,
        },
        "text": cleaned_text,
        "highlightSentence": highlight,
        "speakerHint": speaker_hint,
        "prepareSec": 60,
        "recordSec": max(45, int(round(rec_end - rec_start))),
        "videoSource": {
            "provider": "direct_url",
            "mode": "single_stream",
            "hasAudioTrack": True,
            "url": primary_url,
            "backupUrls": [backup_url],
            "cacheKey": f"vps_720p_v2_{pid}_partA",
            "durationMs": total_ms,
            "window": {
                "listenStartMs": 0,
                "listenEndMs": int(round(listen_end * 1000)),
                "recordStartMs": int(round(rec_start * 1000)),
                "recordEndMs": total_ms,
            },
        },
    }


def _extract_word_keypoints(sentences: list[str]) -> list[str]:
    stop = {
        "the", "and", "for", "that", "this", "with", "from", "have", "has", "had",
        "was", "were", "are", "is", "be", "been", "to", "of", "in", "on", "at",
        "it", "its", "he", "she", "they", "we", "you", "your", "his", "her", "their",
        "my", "our", "me", "him", "them", "a", "an", "as", "by", "or", "but", "not",
        "so", "if", "can", "could", "will", "would", "did", "do", "does", "what",
        "when", "where", "who", "why", "how", "about", "there", "here", "very",
        "just", "only", "also", "then", "than", "some", "any", "all", "into", "over",
    }
    words: list[str] = []
    seen: set[str] = set()
    for s in sentences:
        for w in re.findall(r"[A-Za-z0-9]+(?:'[A-Za-z]+)?", s.lower()):
            if len(w) <= 2 or w in stop or w in seen:
                continue
            seen.add(w)
            words.append(w)
    return words[:8]


def _build_new_paper(
    pid: str,
    extracted_dir: Path,
    manifest_entry: dict[str, Any],
    legacy_map: dict[str, dict[str, Any]],
) -> tuple[dict[str, Any], dict[str, Any]]:
    ext_json = json.loads(
        (extracted_dir / "celst-papers-2016-2026" / "papers" / f"{pid}.json").read_text(encoding="utf-8")
    )
    year = int(ext_json["year"])
    pset = str(ext_json["test"])
    title = f"{year}年广东高考英语听说考试 {pset}卷"
    legacy = legacy_map.get(pid) or {}
    meta_2026 = VERIFIED_2026_META.get(pid)

    # Part A
    part_a = _build_vps_part_a_fields(
        pid,
        ext_json["partA"]["text"],
        manifest_entry["partA_media"],
        {},
    )

    # Part B
    pb_ext = ext_json["partB"]
    pb_win = manifest_entry["partBC_window"]["partB"]
    if meta_2026:
        topic = meta_2026["topic"]
        scenario_zh = meta_2026["scenarioZh"]
        vocab_hints = meta_2026.get("vocabHints", [])
    else:
        topic = VERIFIED_2020_TOPICS.get(pid) or (legacy.get("partB", {}).get("topic") or "情景对话")
        role_raw = (pb_ext.get("role") or "Mary").strip() or "Mary"
        scen_raw = (pb_ext.get("scenario") or "").strip()
        if scen_raw:
            scenario_zh = f"情景介绍\n角色：你是{role_raw}。\n任务：{scen_raw}"
        else:
            scenario_zh = (legacy.get("partB", {}).get("rolePrompt") or "").strip() or (
                f"情景介绍\n角色：你是{role_raw}。\n任务：(1) 与朋友谈论「{topic}」的话题；\n(2) 根据谈话内容回答另一朋友的提问。"
            )
        vocab_raw = (legacy.get("partB", {}).get("vocab") or "").strip()
        vocab_hints = [p.strip() for p in re.split(r"[;；\n]+", re.sub(r"^生词[:：]\s*", "", vocab_raw)) if p.strip()] if vocab_raw else []

    three_questions = []
    for i, q in enumerate(pb_ext["threeQuestions"]):
        prompt_zh = (q.get("promptZh") or "").strip()
        if not prompt_zh and meta_2026 and "threeQZh" in meta_2026:
            prompt_zh = meta_2026["threeQZh"][i]
        refs = [normalize_quotes(str(r)).strip() for r in (q.get("referenceQuestions") or []) if str(r).strip()]
        if meta_2026 and "fix3q" in meta_2026 and i in meta_2026["fix3q"]:
            refs = meta_2026["fix3q"][i]
        reply = normalize_quotes(q.get("computerAnswer") or "").strip()
        win = pb_win["threeQuestions"][i]
        three_questions.append({
            "promptZh": prompt_zh,
            "prepareSec": 20,
            "recordSec": 10,
            "keyPoints": _extract_word_keypoints(refs),
            "references": refs,
            "computerReplyAudio": f"audio/partB_reply{i + 1}.mp3",
            "computerReplyTranscript": reply,
            "replyStartSec": win["replyStartSec"],
            "replyEndSec": win["replyEndSec"],
        })

    five_answers = []
    for i, q in enumerate(pb_ext["fiveAnswers"]):
        q_en = normalize_quotes(q.get("question") or "").strip()
        refs = [normalize_quotes(str(r)).strip() for r in (q.get("referenceAnswers") or []) if str(r).strip()]
        win = pb_win["fiveAnswers"][i]
        five_answers.append({
            "questionAudio": f"audio/partB_q{i + 1}.mp3",
            "questionEn": q_en,
            "prepareSec": 10,
            "recordSec": 10,
            "keyPoints": _extract_word_keypoints(refs),
            "references": refs,
            "questionStartSec": win["questionStartSec"],
            "questionEndSec": win["questionEndSec"],
        })

    part_b = {
        "title": "Part B Role Play（角色扮演）",
        "fullScore": 16,
        "scenarioZh": scenario_zh,
        "vocabHints": vocab_hints,
        "dialogueAudio": "audio/partB_dialogue.mp3",
        "audioUrls": [
            f"{MEDIA_PRIMARY_BASE}/{pid}/partB.m4a",
            f"{MEDIA_BACKUP_BASE}/{pid}/partB.m4a",
        ],
        "dialoguePlayCount": 1,
        "dialogueStartSec": pb_win["dialogueStartSec"],
        "dialogueEndSec": pb_win["dialogueEndSec"],
        "dialogueTranscript": normalize_quotes(pb_ext.get("dialogueTranscript") or "").strip(),
        "threeQuestions": three_questions,
        "fiveAnswers": five_answers,
    }

    # Part C
    pc_ext = ext_json["partC"]
    pc_win = manifest_entry["partBC_window"]["partC"]
    story_transcript = clean_english_passage(pc_ext.get("transcript") or "")
    sample_raw = clean_english_passage(pc_ext.get("sampleRetelling") or "")
    sample_answer = sample_raw if sample_raw else story_transcript

    if meta_2026:
        story_hint_zh = meta_2026["storyHintZh"]
        keywords = meta_2026["keywords"]
    else:
        raw_hint = (pc_ext.get("summaryZh") or legacy.get("partC", {}).get("summaryPrompt") or "").strip()
        story_hint_zh = raw_hint if raw_hint.startswith("梗概") else f"梗概：{raw_hint}"
        keywords = parse_keywords_from_legacy(legacy.get("partC", {}).get("keywordsPrompt") or [])
        if len(keywords) != 5:
            keywords = [{"en": normalize_quotes(str(k)).strip(), "zh": ""} for k in (pc_ext.get("keywords") or [])[:5]]

    part_c = {
        "title": "Part C Retelling（故事复述）",
        "fullScore": 24,
        "storyHintZh": story_hint_zh,
        "keywords": keywords,
        "storyAudio": "audio/partC_story.mp3",
        "audioUrls": [
            f"{MEDIA_PRIMARY_BASE}/{pid}/partC.m4a",
            f"{MEDIA_BACKUP_BASE}/{pid}/partC.m4a",
        ],
        "firstPlayStartSec": pc_win["firstPlayStartSec"],
        "firstPlayEndSec": pc_win["firstPlayEndSec"],
        "secondPlayStartSec": pc_win["secondPlayStartSec"],
        "secondPlayEndSec": pc_win["secondPlayEndSec"],
        "storyTranscript": story_transcript,
        "playCount": 2,
        "prepareSec": 60,
        "recordSec": 120,
        "keyPoints": make_keypoints(story_transcript),
        "sampleAnswer": sample_answer,
    }

    paper_obj = {
        "schemaVersion": 2,
        "id": pid,
        "title": title,
        "description": f"广东高考英语听说真题（{year}年 {pset}卷 · 话题：{topic}）",
        "partA": part_a,
        "partB": part_b,
        "partC": part_c,
    }
    index_entry = {
        "id": pid,
        "title": title,
        "url": f"papers/real/{pid}.json",
        "assetPath": f"assets/papers/{pid}.json",
        "topic": topic,
        "category": "real",
        "year": year,
        "set": pset,
        "hasPartAVideo": True,
        "isRealExam": True,
        "createdAt": f"{year}-03-01",
    }
    return paper_obj, index_entry


def validate_paper_json(paper: dict[str, Any]) -> list[str]:
    errs = []
    pid = paper.get("id", "?")
    raw_str = json.dumps(paper, ensure_ascii=False)
    for banned in ("bilibili", "bvid", "sourceBvid", "BV1"):
        if banned in raw_str:
            errs.append(f"{pid}: contains banned Bilibili token '{banned}'")

    pa = paper.get("partA", {})
    pb = paper.get("partB", {})
    pc = paper.get("partC", {})

    if not pa.get("text"):
        errs.append(f"{pid}: partA.text empty")
    elif re.search(r"[()\[\]]", pa["text"]):
        errs.append(f"{pid}: partA.text has brackets")
    if not pa.get("videoUrl", "").startswith(f"{MEDIA_PRIMARY_BASE}/{pid}/partA.mp4"):
        errs.append(f"{pid}: invalid partA.videoUrl={pa.get('videoUrl')}")
    vs = pa.get("videoSource") or {}
    if vs.get("provider") != "direct_url" or vs.get("mode") != "single_stream":
        errs.append(f"{pid}: invalid videoSource provider/mode")
    if vs.get("backupUrls") != [f"{MEDIA_BACKUP_BASE}/{pid}/partA.mp4"]:
        errs.append(f"{pid}: missing backupUrls")
    if not (0 <= pa["listenStartSec"] < pa["listenEndSec"]):
        errs.append(f"{pid}: invalid partA listen range")
    if not (pa["listenEndSec"] <= pa["recStartSec"] < pa["recEndSec"]):
        errs.append(f"{pid}: invalid partA rec range")

    if not pb.get("scenarioZh"):
        errs.append(f"{pid}: partB.scenarioZh empty")
    if len(pb.get("audioUrls") or []) < 2:
        errs.append(f"{pid}: partB.audioUrls len < 2")
    if not (pb["dialogueStartSec"] < pb["dialogueEndSec"]):
        errs.append(f"{pid}: invalid partB dialogue range")
    t3 = pb.get("threeQuestions") or []
    if len(t3) != 3:
        errs.append(f"{pid}: partB.threeQuestions len={len(t3)}")
    else:
        for i, q in enumerate(t3):
            if not (q.get("promptZh") or "").strip():
                errs.append(f"{pid}: 3q[{i}].promptZh empty")
            if not (q.get("computerReplyTranscript") or "").strip():
                errs.append(f"{pid}: 3q[{i}].reply empty")
            if not (q["replyStartSec"] < q["replyEndSec"]):
                errs.append(f"{pid}: 3q[{i}] invalid reply range")
    f5 = pb.get("fiveAnswers") or []
    if len(f5) != 5:
        errs.append(f"{pid}: partB.fiveAnswers len={len(f5)}")
    else:
        for i, q in enumerate(f5):
            if not (q.get("questionEn") or "").strip():
                errs.append(f"{pid}: 5a[{i}].questionEn empty")
            if not (q.get("references") or []):
                errs.append(f"{pid}: 5a[{i}].references empty")
            if not (q["questionStartSec"] < q["questionEndSec"]):
                errs.append(f"{pid}: 5a[{i}] invalid question range")

    if not (pc.get("storyHintZh") or "").strip():
        errs.append(f"{pid}: partC.storyHintZh empty")
    kws = pc.get("keywords") or []
    if len(kws) != 5 or any(not (k.get("en") or "").strip() for k in kws):
        errs.append(f"{pid}: partC.keywords invalid: {kws}")
    if not (pc.get("storyTranscript") or "").strip():
        errs.append(f"{pid}: partC.storyTranscript empty")
    elif re.search(r"[()\[\]]", pc["storyTranscript"]):
        errs.append(f"{pid}: partC.storyTranscript has brackets")
    if re.search(r"[\u4e00-\u9fff]", pc.get("storyTranscript") or ""):
        errs.append(f"{pid}: partC.storyTranscript has Chinese chars")
    if not (pc.get("keyPoints") or []):
        errs.append(f"{pid}: partC.keyPoints empty")
    if len(pc.get("audioUrls") or []) < 2:
        errs.append(f"{pid}: partC.audioUrls len < 2")
    return errs


def cmd_build_json(args: argparse.Namespace) -> int:
    extracted_dir = Path(args.extracted_dir)
    media_out_dir = Path(args.media_out_dir)
    manifest = json.loads((media_out_dir / "media_manifest.json").read_text(encoding="utf-8"))
    media_papers = manifest["papers"]

    legacy_map: dict[str, dict[str, Any]] = {}
    if CELST_LEGACY_JSON.is_file():
        legacy_raw = json.loads(CELST_LEGACY_JSON.read_text(encoding="utf-8"))
        for p in legacy_raw.get("papers", []):
            legacy_map[p["id"]] = p

    # Load existing 40 papers + index entries before rewriting
    existing_index_entries = {
        e["id"]: e
        for e in json.loads((ASSETS_PAPERS_DIR / "index.json").read_text(encoding="utf-8"))
    }
    existing_papers: dict[str, dict[str, Any]] = {}
    for pid in existing_index_entries:
        existing_papers[pid] = json.loads(
            (ASSETS_PAPERS_DIR / f"{pid}.json").read_text(encoding="utf-8")
        )

    all_ids = sorted(
        set(p.stem for p in (extracted_dir / "celst-papers-2016-2026" / "papers").glob("*.json"))
        | set(EXTRA_EXISTING_IDS)
    )
    if len(all_ids) != 48:
        raise AssertionError(f"Expected 48 total papers, got {len(all_ids)}: {all_ids}")

    built_papers: list[tuple[dict[str, Any], dict[str, Any]]] = []
    all_errors: list[str] = []

    for pid in all_ids:
        if pid not in media_papers or "partA_media" not in media_papers[pid]:
            raise RuntimeError(f"Missing transcoded partA_media for {pid} in media_manifest.json")
        m_entry = media_papers[pid]
        if pid in existing_papers and pid not in NEW_PAPER_IDS:
            # Preserve existing verified partB/partC (incl. 2017-F, 2018-E, etc.), replace partA with VPS 720p
            paper_obj = json.loads(json.dumps(existing_papers[pid]))
            orig_pa = paper_obj["partA"]
            paper_obj["partA"] = _build_vps_part_a_fields(
                pid, orig_pa["text"], m_entry["partA_media"], orig_pa
            )
            idx_entry = dict(existing_index_entries[pid])
            idx_entry["hasPartAVideo"] = True
            idx_entry["isRealExam"] = True
        else:
            paper_obj, idx_entry = _build_new_paper(pid, extracted_dir, m_entry, legacy_map)

        errs = validate_paper_json(paper_obj)
        all_errors.extend(errs)
        built_papers.append((paper_obj, idx_entry))

    if all_errors:
        print(f"VALIDATION FAILED ({len(all_errors)} errors):")
        for e in all_errors:
            print("  -", e)
        return 1

    # Sort newest year first, set A..F
    built_papers.sort(key=lambda pair: (-int(pair[1]["year"]), str(pair[1]["set"])))

    # Write cleanly to assets/papers/ and papers/real/
    for target_dir in (ASSETS_PAPERS_DIR, PUBLIC_REAL_DIR):
        if target_dir.exists():
            shutil.rmtree(target_dir)
        target_dir.mkdir(parents=True, exist_ok=True)

    index_entries = []
    for paper_obj, idx_entry in built_papers:
        payload = json.dumps(paper_obj, ensure_ascii=False, indent=2)
        (ASSETS_PAPERS_DIR / f"{paper_obj['id']}.json").write_text(payload, encoding="utf-8")
        (PUBLIC_REAL_DIR / f"{paper_obj['id']}.json").write_text(payload, encoding="utf-8")
        index_entries.append(idx_entry)

    idx_payload = json.dumps(index_entries, ensure_ascii=False, indent=2)
    (ASSETS_PAPERS_DIR / "index.json").write_text(idx_payload, encoding="utf-8")
    (PUBLIC_PAPERS_DIR / "index.json").write_text(idx_payload, encoding="utf-8")

    total_kb = sum(p.stat().st_size for p in ASSETS_PAPERS_DIR.glob("*.json")) / 1024
    print(f"Successfully built and validated {len(index_entries)} papers (0 errors).")
    print(f"  assets/papers/ total size: {total_kb:.1f} KB")
    return 0


def cmd_verify(_args: argparse.Namespace) -> int:
    idx_assets = json.loads((ASSETS_PAPERS_DIR / "index.json").read_text(encoding="utf-8"))
    idx_public = json.loads((PUBLIC_PAPERS_DIR / "index.json").read_text(encoding="utf-8"))
    if idx_assets != idx_public:
        print("ERROR: assets/papers/index.json != papers/index.json")
        return 1
    if len(idx_assets) != 48:
        print(f"ERROR: expected 48 entries, got {len(idx_assets)}")
        return 1
    errs = []
    for entry in idx_assets:
        pid = entry["id"]
        a_path = ASSETS_PAPERS_DIR / f"{pid}.json"
        p_path = PUBLIC_REAL_DIR / f"{pid}.json"
        if not a_path.is_file() or not p_path.is_file():
            errs.append(f"Missing json for {pid}")
            continue
        if a_path.read_text(encoding="utf-8") != p_path.read_text(encoding="utf-8"):
            errs.append(f"Mismatch between assets and papers/real for {pid}")
            continue
        errs.extend(validate_paper_json(json.loads(a_path.read_text(encoding="utf-8"))))
    if errs:
        print(f"VERIFY FAILED ({len(errs)} errors):")
        for e in errs:
            print("  -", e)
        return 1
    years = sorted({int(e["year"]) for e in idx_assets})
    print(f"VERIFY OK: {len(idx_assets)} papers, years {years[0]}-{years[-1]}, first={idx_assets[0]['id']}, last={idx_assets[-1]['id']}")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--extracted-dir", default=str(DEFAULT_EXTRACTED_DIR))
    ap.add_argument("--media-out-dir", default=str(DEFAULT_MEDIA_OUT_DIR))
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--only", nargs="*", default=None)
    ap.add_argument("--detect", action="store_true")
    ap.add_argument("--transcode", action="store_true")
    ap.add_argument("--force-retranscode", action="store_true")
    ap.add_argument("--build-json", action="store_true")
    ap.add_argument("--verify", action="store_true")
    args = ap.parse_args()

    rc = 0
    if args.detect or args.transcode:
        rc = cmd_detect_or_transcode(args)
        if rc != 0:
            return rc
    if args.build_json:
        rc = cmd_build_json(args)
        if rc != 0:
            return rc
    if args.verify:
        rc = cmd_verify(args)
    if not (args.detect or args.transcode or args.build_json or args.verify):
        ap.print_help()
    return rc


if __name__ == "__main__":
    raise SystemExit(main())
