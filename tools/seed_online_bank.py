#!/usr/bin/env python3
"""Seed the persistent VPS online question bank (`server/data/online_bank/`).

Creates 20 real, non-builtin-48 Guangdong-CELST-standard full `.zip` exams AND
60 real section-only `.zip` packages (20 `part_a`, 20 `part_b`, 20 `part_c`), using:
  - Latest unified `.zip` manifest format (`docs/PAPER_PACK_SPEC.md`)
  - Real Edge-TTS Neural English audio via `tools/tts_packager.py` & `server/part_a_video.py`
  - Distinct 1-to-1 bound online HD landscape video playlists (with Wikimedia Tier 3 fallback)
  - Full `validate_pack.validate(...)` and `ai_paper_generator.check(...)` verification

Idempotent: skips any item whose valid, up-to-date `.zip` already exists and is
referenced in `manifest.json`. Run on VPS with `server/.venv/bin/python tools/seed_online_bank.py`.
"""
from __future__ import annotations

import argparse
import asyncio
import datetime as _dt
import json
import os
import re
import sys
import tempfile
import time
import zipfile
from pathlib import Path
from typing import Any, Optional

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))
TOOLS_DIR = REPO_ROOT / "tools"
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

from server import (  # noqa: E402
    exercise_catalog,
    lightweight_tts,
    online_bank,
    part_a_video,
    r2_storage,
    secret_vault,
    video_resolver,
)
import validate_pack  # noqa: E402

try:
    secret_vault.load_runtime_env()
except Exception as exc:  # pragma: no cover - graceful local fallback
    print(f"[seed_online_bank] load_runtime_env skipped: {exc}", flush=True)


BANK_PACK_SCHEMA_VERSION = 2
TTS_PACK_TIMEOUT_SEC = 240.0

DEFAULT_FLOW: dict[str, int] = {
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

_WORD_RE = re.compile(r"[A-Za-z]+(?:['-][A-Za-z]+)*")


def _count_english_words(text: str) -> int:
    return len(_WORD_RE.findall(text or ""))


from online_bank_specs import SEED_SPECS  # noqa: E402,F401

def _build_dialogue_transcript(dialogue_lines: list[dict[str, str]]) -> str:
    rows = []
    for turn in dialogue_lines:
        spk = "W" if turn.get("speaker") == "F" else "M"
        txt = str(turn.get("text") or "").strip()
        if txt:
            rows.append(f"{spk}: {txt}")
    return "\n".join(rows)


def _derive_keywords(transcript: str, topic: str) -> list[dict[str, str]]:
    words = re.findall(r"[A-Za-z][A-Za-z'-]{3,}", transcript or "")
    stop = {
        "that", "this", "with", "from", "have", "were", "been", "they", "their",
        "when", "where", "which", "while", "about", "after", "before", "into",
        "over", "under", "more", "than", "then", "also", "just", "only", "very",
        "could", "would", "should", "through", "again", "every", "some", "many",
    }
    picked: list[dict[str, str]] = []
    seen: set[str] = set()
    for w in words:
        wl = w.lower()
        if wl in stop or wl in seen:
            continue
        seen.add(wl)
        picked.append({"en": w, "zh": ""})
        if len(picked) >= 5:
            break
    return picked or [{"en": topic or "story", "zh": ""}]


def _build_dialogue_lines(spec: dict[str, Any]) -> list[dict[str, str]]:
    return [
        {"speaker": turn["speaker"], "text": turn["text"]}
        for turn in spec["partB"]["dialogue"]
    ]


def _make_manifest(spec: dict[str, Any], *, section: str = "full") -> dict[str, Any]:
    pid = spec["id"] if section == "full" else f"{spec['id']}-{section}"
    section_title = {
        "full": spec["title"],
        "part_a": f"{spec['title']} · PART A",
        "part_b": f"{spec['title']} · PART B",
        "part_c": f"{spec['title']} · PART C",
    }.get(section, spec["title"])
    m: dict[str, Any] = {
        "id": pid,
        "section": section,
        "title": section_title,
        "description": f"按 OpenCELST 统一标准封装的模拟卷（{spec['difficulty_label']} · {spec['topic']}）",
        "difficulty": spec["difficulty"],
        "topic": spec["topic"],
        "flow": dict(DEFAULT_FLOW),
    }
    if section in ("full", "part_a"):
        pa = spec["partA"]
        text = pa["text"]
        highlight = str(pa.get("highlightSentence") or "").strip()
        if not highlight:
            sents = part_a_video.split_sentences(text)
            highlight = sents[0] if sents else text
        m["partA"] = {
            "title": "Part A Reading Aloud（模仿朗读）",
            "fullScore": 20,
            "modelAudio": "media/partA/audio.mp3",
            "burnedInSubtitles": False,
            "subtitles": [],
            "text": text,
            "highlightSentence": highlight,
            "speakerHint": part_a_video.resolve_part_a_voice(),
            "prepareSec": 60,
            "recordSec": 60,
            "durationSec": 60,
        }
    if section in ("full", "part_b"):
        pb = spec["partB"]
        dialogue_lines = _build_dialogue_lines(spec)
        three_qs = []
        for i, q in enumerate(pb["threeQuestions"], 1):
            refs = list(q.get("references") or [])
            three_qs.append({
                "promptZh": q["promptZh"],
                "prepareSec": 20,
                "recordSec": 10,
                "keyPoints": list(q.get("keyPoints") or refs[:3]),
                "references": refs,
                "computerReplyAudio": f"media/partB/reply{i}.mp3",
                "computerReplyTranscript": q["computerReplyTranscript"],
                "replyPlayCount": 2,
                "replyGapMs": 5000,
            })
        five_as = []
        for i, q in enumerate(pb["fiveAnswers"], 1):
            refs = list(q.get("references") or [])
            five_as.append({
                "questionAudio": f"media/partB/question{i}.mp3",
                "questionEn": q["questionEn"],
                "prepareSec": 10,
                "recordSec": 10,
                "keyPoints": list(q.get("keyPoints") or refs[:3]),
                "references": refs,
                "questionPlayCount": 2,
                "questionGapMs": 5000,
                "includesLeadIn": False,
            })
        m["partB"] = {
            "title": "Part B Role Play（角色扮演）",
            "fullScore": 16,
            "scenarioZh": pb["scenarioZh"],
            "vocabLabel": str(pb.get("vocabLabel") or "参考词汇"),
            "vocabHints": list(pb.get("vocabHints") or []),
            "dialogueAudio": "media/partB/dialogue.mp3",
            "dialoguePlayCount": 1,
            "dialogueTranscript": _build_dialogue_transcript(dialogue_lines),
            "threeQuestions": three_qs,
            "fiveAnswers": five_as,
        }
    if section in ("full", "part_c"):
        pc = spec["partC"]
        key_pts = list(pc.get("keyPoints") or [])
        raw_kws = pc.get("keywords")
        if isinstance(raw_kws, list) and raw_kws and all(isinstance(k, dict) for k in raw_kws):
            keywords = [
                {"en": str(k.get("en") or "").strip(), "zh": str(k.get("zh") or "").strip()}
                for k in raw_kws
            ]
        else:
            keywords = _derive_keywords(pc["storyTranscript"], spec["topic"])
        m["partC"] = {
            "title": "Part C Retelling（故事复述）",
            "fullScore": 24,
            "storyHintZh": str(pc["storyHintZh"]).strip(),
            "keywords": keywords,
            "storyAudio": "media/partC/story.mp3",
            "storyTranscript": pc["storyTranscript"],
            "playCount": 2,
            "synopsisReadSec": 15,
            "interPlayGapSec": 5,
            "prepareSec": 60,
            "retellCountdownSec": 5,
            "recordSec": 120,
            "keyPoints": key_pts,
            "sampleAnswer": str(pc.get("sampleAnswer") or "").strip(),
        }
    return m


def _normalize_picked_clip(clip: dict[str, Any]) -> dict[str, Any]:
    url = str(clip.get("url") or clip.get("stream_url") or "").strip()
    embed_url = str(clip.get("embedUrl") or clip.get("embed_url") or "").strip()
    raw_kind = str(clip.get("kind") or "video").strip().lower()
    kind = "vimeo_embed" if raw_kind == "vimeo_embed" else "video"
    poster = str(clip.get("posterUrl") or clip.get("poster_url") or clip.get("thumbnail") or "").strip()
    fallback = str(clip.get("fallbackUrl") or clip.get("fallback_url") or "").strip()
    provider = str(clip.get("provider") or clip.get("source") or "pexels").strip().lower()
    asset_id = str(clip.get("assetId") or clip.get("asset_id") or "").strip()
    title = str(clip.get("title") or "").strip()
    duration_sec = float(clip.get("durationSec") or clip.get("duration_sec") or 0.0)
    width = int(clip.get("width") or 0)
    height = int(clip.get("height") or 0)
    out = {
        **clip,
        "kind": kind,
        "url": url,
        "poster_url": poster,
        "fallback_url": fallback,
        "source": provider,
        "provider": provider,
        "asset_id": asset_id,
        "title": title,
        "duration_sec": duration_sec,
        "width": width,
        "height": height,
    }
    if embed_url:
        out["embed_url"] = embed_url
    return out


def _is_preferred_hd_landscape(clip: dict[str, Any]) -> bool:
    w = int(clip.get("width") or 0)
    h = int(clip.get("height") or 0)
    if w <= 0 or h <= 0:
        return True
    return w >= 1280 and h >= 720 and w > h


_FALLBACK_WIKI_KEYWORDS = ("garden", "forest", "books", "ocean", "mountain", "river")


async def _pick_unique_video(
    query: str,
    used_urls: set[str],
    *,
    target_sec: float = 60.0,
    preferred_provider: str | None = None,
) -> dict[str, Any]:
    picked: list[dict[str, Any]] = []
    embed_fallback: list[dict[str, Any]] = []
    acc_dur = 0.0
    max_clips = part_a_video.PARTA_MAX_PLAYLIST_CLIPS
    primary_source = ""

    def _has_complete_single_clip() -> bool:
        return bool(picked and float(picked[0].get("duration_sec") or 0.0) >= 45.0)

    def _consume_candidates(raw_clips: list[dict[str, Any]], source_hint: str = "") -> None:
        nonlocal acc_dur, primary_source
        normalized = []
        for raw in raw_clips:
            if not isinstance(raw, dict):
                continue
            nc = _normalize_picked_clip(raw)
            if not nc["url"] or nc["url"] in used_urls:
                continue
            if nc.get("kind") == "vimeo_embed":
                embed_fallback.append(nc)
                continue
            normalized.append(nc)
        # Prefer HD landscape, >=45s single clips, then longest duration across all active providers (incl. Coverr).
        normalized.sort(
            key=lambda c: (
                0 if _is_preferred_hd_landscape(c) else 1,
                0 if float(c.get("duration_sec") or 0.0) >= 45.0 else 1,
                -float(c.get("duration_sec") or 0.0),
            )
        )
        for nc in normalized:
            if _has_complete_single_clip() or len(picked) >= max_clips or acc_dur >= target_sec:
                break
            url = nc["url"]
            if url in used_urls:
                continue
            used_urls.add(url)
            picked.append(nc)
            acc_dur += max(0.0, float(nc.get("duration_sec") or 0.0))
            if not primary_source:
                primary_source = str(source_hint or nc.get("source") or "stock")

    # Pass 1: Resolve using preferred_provider when rotating across configured providers, else general stock.
    pref = str(preferred_provider or "").strip().lower()
    if pref:
        try:
            res = await video_resolver.resolve_stock_clips(
                query=query,
                count=8,
                min_duration=20.0,
                preferred_provider=pref,
            )
            raw_list = list((res or {}).get("clips") or [])
            _consume_candidates(raw_list, str((res or {}).get("source") or ""))
        except Exception as exc:
            print(f"[seed_online_bank] preferred video resolve warning ({pref}/{query}): {exc}", flush=True)

        if not picked or (not _has_complete_single_clip() and acc_dur < target_sec * 0.90 and len(picked) < max_clips):
            try:
                res = await video_resolver.resolve_stock_clips(query=query, count=8, min_duration=20.0)
                raw_list = list((res or {}).get("clips") or [])
                _consume_candidates(raw_list, str((res or {}).get("source") or ""))
            except Exception as exc:
                print(f"[seed_online_bank] video resolve fallback warning ({query}): {exc}", flush=True)
    else:
        try:
            res = await video_resolver.resolve_stock_clips(query=query, count=8, min_duration=20.0)
            raw_list = list((res or {}).get("clips") or [])
            _consume_candidates(raw_list, str((res or {}).get("source") or ""))
        except Exception as exc:
            print(f"[seed_online_bank] video resolve warning ({query}): {exc}", flush=True)

    # Pass 2: Keyless Wikimedia Tier 3 fallback when stock providers yielded insufficient coverage.
    if (not picked or (not _has_complete_single_clip() and acc_dur < target_sec * 0.90)) and len(picked) < max_clips:
        for wiki_q, min_d in ((query, 45.0), (query, 20.0)):
            if _has_complete_single_clip() or (acc_dur >= target_sec * 0.90 and picked) or len(picked) >= max_clips:
                break
            try:
                wiki_clips = await part_a_video._fetch_wikimedia_video_candidates(
                    wiki_q,
                    set(used_urls),
                    min_duration=min_d,
                )
                _consume_candidates(list(wiki_clips or []), "wikimedia")
            except Exception as exc:
                print(f"[seed_online_bank] wikimedia fallback warning ({wiki_q}): {exc}", flush=True)
        if not picked or (not _has_complete_single_clip() and acc_dur < target_sec * 0.90):
            for kw in _FALLBACK_WIKI_KEYWORDS:
                if _has_complete_single_clip() or (acc_dur >= target_sec * 0.90 and picked) or len(picked) >= max_clips:
                    break
                try:
                    wiki_clips = await part_a_video._fetch_wikimedia_video_candidates(
                        kw,
                        set(used_urls),
                        min_duration=45.0,
                    )
                    _consume_candidates(list(wiki_clips or []), "wikimedia")
                except Exception as exc:
                    print(f"[seed_online_bank] wikimedia broad fallback warning ({kw}): {exc}", flush=True)

    if not picked and embed_fallback:
        embed_fallback.sort(
            key=lambda c: (
                0 if _is_preferred_hd_landscape(c) else 1,
                0 if float(c.get("duration_sec") or 0.0) >= 45.0 else 1,
                -float(c.get("duration_sec") or 0.0),
            )
        )
        chosen_emb = embed_fallback[0]
        used_urls.add(chosen_emb["url"])
        picked.append(chosen_emb)
        primary_source = str(chosen_emb.get("source") or "vimeo")

    if not picked:
        return {
            "clips": [],
            "video_source": "gradient_fallback",
            "video_url": "",
            "poster_url": "",
            "source_label": "AI 模拟卷",
        }

    first = picked[0]
    providers_used = {str(c.get("source") or "").strip().lower() for c in picked if c.get("source")}
    video_source_name = next(iter(providers_used)) if len(providers_used) == 1 else "stock_playlist"
    first_provider = str(first.get("source") or primary_source or "stock").strip().lower()
    source_label = first_provider.capitalize() if first_provider else "AI 模拟卷"
    return {
        "clips": picked,
        "video_source": video_source_name,
        "video_url": str(first.get("url") or ""),
        "poster_url": str(first.get("poster_url") or ""),
        "source_label": source_label,
    }


def _is_pack_up_to_date(zip_path: Path, expected_section: str) -> bool:
    if not zip_path.is_file():
        return False
    if validate_pack.validate(str(zip_path)):
        return False
    try:
        with zipfile.ZipFile(zip_path, "r") as z:
            manifest = json.loads(z.read("manifest.json").decode("utf-8"))
    except Exception:
        return False
    if not isinstance(manifest, dict):
        return False
    if "schemaVersion" in manifest:
        return False
    flow = manifest.get("flow")
    if not isinstance(flow, dict) or len(flow) < len(DEFAULT_FLOW):
        return False
    if (
        flow.get("partBReplyPlayCount") != 2
        or flow.get("partBReplyGapMs") != 5000
        or flow.get("partBAnsPlayCount") != 2
        or flow.get("partBAnsGapMs") != 5000
    ):
        return False
    sec = str(manifest.get("section") or "full").strip().lower()
    if sec != expected_section:
        return False
    if expected_section in ("full", "part_a"):
        pa = manifest.get("partA") or {}
        vs = pa.get("videoSource")
        if not isinstance(vs, dict):
            return False
        vs_clips = vs.get("clips")
        if not isinstance(vs_clips, list) or not vs_clips:
            return False
        video_clips = [
            c for c in vs_clips
            if isinstance(c, dict)
            and str(c.get("kind") or "video").strip().lower() == "video"
            and str(c.get("url") or "").strip().startswith(("http://", "https://"))
        ]
        if not video_clips:
            return False
    if expected_section in ("full", "part_b"):
        pb = manifest.get("partB") or {}
        if pb.get("dialoguePlayCount") != 1:
            return False
        if not str(pb.get("dialogueTranscript") or "").strip():
            return False
        for q in pb.get("threeQuestions") or []:
            if q.get("replyPlayCount") != 2 or q.get("replyGapMs") != 5000:
                return False
        for q in pb.get("fiveAnswers") or []:
            if (
                q.get("questionPlayCount") != 2
                or q.get("questionGapMs") != 5000
                or q.get("includesLeadIn") is not False
            ):
                return False
    if expected_section in ("full", "part_c"):
        pc = manifest.get("partC") or {}
        kws = pc.get("keywords")
        if not isinstance(kws, list) or len(kws) != 5:
            return False
        if not all(isinstance(k, dict) and str(k.get("en") or "").strip() and str(k.get("zh") or "").strip() for k in kws):
            return False
        wc = _count_english_words(str(pc.get("storyTranscript") or ""))
        if not (160 <= wc <= 240):
            return False
    return True


async def _run_tts_pack(
    work_dir: Path,
    staged_dir: Path,
    topic: str,
    *,
    timeout_sec: float = TTS_PACK_TIMEOUT_SEC,
) -> Path:
    cmd = [
        sys.executable,
        str(REPO_ROOT / "tools" / "tts_packager.py"),
        "--in",
        str(work_dir),
        "--topic",
        topic,
        "--papers-dir",
        str(staged_dir),
        "--section",
        "full",
        "--skip-part-a-audio",
    ]
    proc = await asyncio.create_subprocess_exec(
        *cmd,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.STDOUT,
    )
    try:
        out_bytes, _ = await asyncio.wait_for(proc.communicate(), timeout=timeout_sec)
    except asyncio.TimeoutError as exc:
        try:
            proc.terminate()
        except ProcessLookupError:
            pass
        try:
            await asyncio.wait_for(proc.communicate(), timeout=5.0)
        except asyncio.TimeoutError:
            try:
                proc.kill()
            except ProcessLookupError:
                pass
            await proc.communicate()
        raise RuntimeError(f"tts_packager timed out after {timeout_sec:.0f}s for {topic}") from exc
    if proc.returncode != 0:
        raise RuntimeError(
            f"tts_packager failed (rc={proc.returncode}): "
            + out_bytes.decode("utf-8", "replace")[-500:]
        )
    zips = list(staged_dir.glob("*.zip"))
    if not zips:
        raise RuntimeError("tts_packager produced no zip")
    return zips[0]


def _extract_part_zip(full_zip: Path, section: str, spec: dict[str, Any], out_zip: Path) -> None:
    prefix = {
        "part_a": "media/partA/",
        "part_b": "media/partB/",
        "part_c": "media/partC/",
    }[section]
    with zipfile.ZipFile(full_zip, "r") as zin:
        full_m = json.loads(zin.read("manifest.json").decode("utf-8"))
        mod_m = _make_manifest(spec, section=section)
        if section == "part_a":
            mod_m["partA"] = dict(full_m["partA"])
            mod_m["partA"].pop("videoAsset", None)
            mod_m["partA"].pop("videoUrl", None)
        elif section == "part_b":
            mod_m["partB"] = dict(full_m["partB"])
        elif section == "part_c":
            mod_m["partC"] = dict(full_m["partC"])
        out_zip.parent.mkdir(parents=True, exist_ok=True)
        tmp_zip = out_zip.with_suffix(".zip.tmp")
        with zipfile.ZipFile(tmp_zip, "w", compression=zipfile.ZIP_DEFLATED) as zout:
            zout.writestr("manifest.json", json.dumps(mod_m, ensure_ascii=False, indent=2).encode("utf-8"))
            for info in zin.infolist():
                if info.filename.startswith(prefix):
                    zout.writestr(info, zin.read(info.filename))
        os.replace(tmp_zip, out_zip)
    errs = validate_pack.validate(str(out_zip))
    if errs:
        raise RuntimeError(f"validate_pack failed for module {out_zip}: {errs}")


_REQUIRED_FULL_AUDIO_FILES: tuple[str, ...] = (
    "media/partA/audio.mp3",
    "media/partB/dialogue.mp3",
    "media/partB/reply1.mp3",
    "media/partB/reply2.mp3",
    "media/partB/reply3.mp3",
    "media/partB/question1.mp3",
    "media/partB/question2.mp3",
    "media/partB/question3.mp3",
    "media/partB/question4.mp3",
    "media/partB/question5.mp3",
    "media/partC/story.mp3",
)


def _try_upgrade_pack_in_place(
    spec: dict[str, Any],
    full_zip: Path,
    part_files: dict[str, Path],
    existing_by_id: dict[str, dict[str, Any]],
) -> Optional[list[dict[str, Any]]]:
    """Upgrade a stale full ZIP manifest in-place when audio/video and text match `spec`.

    Avoids triggering a ~20-minute Edge-TTS + stock-video rebuild for schema-only bumps
    (e.g. adding `partBAnsGapMs` or updating `playCount`/`gapMs` metadata). Returns the
    4 bank manifest entries on success, or `None` if a full rebuild is required.
    """
    if not full_zip.is_file():
        return None
    try:
        zin = zipfile.ZipFile(full_zip, "r")
    except (zipfile.BadZipFile, OSError):
        return None

    with zin:
        info_by_name = {info.filename: info for info in zin.infolist()}
        if "manifest.json" not in info_by_name:
            return None
        try:
            existing_m = json.loads(zin.read("manifest.json").decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError, OSError):
            return None
        if not isinstance(existing_m, dict):
            return None

        for rel_audio in _REQUIRED_FULL_AUDIO_FILES:
            ainfo = info_by_name.get(rel_audio)
            if ainfo is None or ainfo.file_size < 1024:
                return None

        existing_pa = existing_m.get("partA") if isinstance(existing_m.get("partA"), dict) else {}
        existing_pb = existing_m.get("partB") if isinstance(existing_m.get("partB"), dict) else {}
        existing_pc = existing_m.get("partC") if isinstance(existing_m.get("partC"), dict) else {}

        # Verify audio-driving text matches current spec exactly so real content edits rebuild TTS.
        if str(existing_pa.get("text") or "").strip() != str(spec["partA"]["text"]).strip():
            return None
        expected_dialogue_txt = _build_dialogue_transcript(_build_dialogue_lines(spec)).strip()
        if str(existing_pb.get("dialogueTranscript") or "").strip() != expected_dialogue_txt:
            return None

        existing_3q = existing_pb.get("threeQuestions")
        spec_3q = spec["partB"]["threeQuestions"]
        if not isinstance(existing_3q, list) or len(existing_3q) != len(spec_3q):
            return None
        for eq, sq in zip(existing_3q, spec_3q):
            if not isinstance(eq, dict):
                return None
            if str(eq.get("computerReplyTranscript") or "").strip() != str(sq["computerReplyTranscript"]).strip():
                return None

        existing_5a = existing_pb.get("fiveAnswers")
        spec_5a = spec["partB"]["fiveAnswers"]
        if not isinstance(existing_5a, list) or len(existing_5a) != len(spec_5a):
            return None
        for ea, sq in zip(existing_5a, spec_5a):
            if not isinstance(ea, dict):
                return None
            if str(ea.get("questionEn") or "").strip() != str(sq["questionEn"]).strip():
                return None

        if str(existing_pc.get("storyTranscript") or "").strip() != str(spec["partC"]["storyTranscript"]).strip():
            return None

        # Verify reusable videoSource + subtitles exist.
        vs = existing_pa.get("videoSource")
        if not isinstance(vs, dict):
            return None
        vs_clips = vs.get("clips")
        if not isinstance(vs_clips, list) or not vs_clips:
            return None
        video_clips = [
            c for c in vs_clips
            if isinstance(c, dict)
            and str(c.get("kind") or "video").strip().lower() == "video"
            and str(c.get("url") or "").strip().startswith(("http://", "https://"))
        ]
        if not video_clips:
            return None
        existing_subs = existing_pa.get("subtitles")
        if not isinstance(existing_subs, list) or not existing_subs:
            return None

        new_m = _make_manifest(spec, section="full")
        new_m["partA"]["videoSource"] = vs
        new_m["partA"]["subtitles"] = existing_subs
        if existing_pa.get("recordSec") is not None:
            new_m["partA"]["recordSec"] = existing_pa["recordSec"]
        if existing_pa.get("durationSec") is not None:
            new_m["partA"]["durationSec"] = existing_pa["durationSec"]
        speaker_hint = str(existing_pa.get("speakerHint") or "").strip()
        if speaker_hint:
            new_m["partA"]["speakerHint"] = speaker_hint
        new_m["partA"].pop("videoAsset", None)
        new_m["partA"].pop("videoUrl", None)

        new_manifest_bytes = json.dumps(new_m, ensure_ascii=False, indent=2).encode("utf-8")
        tmp_full = full_zip.with_suffix(".zip.tmp")
        try:
            with zipfile.ZipFile(tmp_full, "w") as zout:
                for info in zin.infolist():
                    if info.filename == "manifest.json":
                        new_info = zipfile.ZipInfo("manifest.json", date_time=info.date_time)
                        new_info.compress_type = zipfile.ZIP_DEFLATED
                        zout.writestr(new_info, new_manifest_bytes)
                    else:
                        clone_info = zipfile.ZipInfo(info.filename, date_time=info.date_time)
                        clone_info.compress_type = info.compress_type
                        clone_info.external_attr = info.external_attr
                        zout.writestr(clone_info, zin.read(info.filename))
        except Exception:
            tmp_full.unlink(missing_ok=True)
            return None

    try:
        errs = validate_pack.validate(str(tmp_full))
        if errs or not _is_pack_up_to_date(tmp_full, "full"):
            tmp_full.unlink(missing_ok=True)
            return None
        os.replace(tmp_full, full_zip)
    except Exception:
        tmp_full.unlink(missing_ok=True)
        return None

    try:
        for sec, ppath in part_files.items():
            _extract_part_zip(full_zip, sec, spec, ppath)
            if not _is_pack_up_to_date(ppath, sec):
                return None
    except Exception:
        return None

    sid = spec["id"]
    full_fn = full_zip.name
    prev = existing_by_id.get(sid) if isinstance(existing_by_id.get(sid), dict) else {}
    first_clip = video_clips[0]
    first_provider = str(first_clip.get("provider") or first_clip.get("source") or "").strip().lower()
    fallback_source_label = first_provider.capitalize() if first_provider else "AI 模拟卷"
    today_str = _dt.datetime.now(_dt.timezone(_dt.timedelta(hours=8))).strftime("%Y-%m-%d")

    video_url = str(prev.get("video_url") or prev.get("videoUrl") or first_clip.get("url") or "").strip()
    poster_url = str(
        prev.get("poster_url")
        or prev.get("posterUrl")
        or first_clip.get("posterUrl")
        or first_clip.get("poster_url")
        or ""
    ).strip()
    source_label = str(prev.get("source_label") or prev.get("sourceLabel") or fallback_source_label).strip()
    created_at = str(prev.get("created_at") or prev.get("createdAt") or today_str).strip()

    base_meta = {
        "topic": spec["topic"],
        "difficulty": spec["difficulty"],
        "difficulty_label": spec["difficulty_label"],
        "source_label": source_label,
        "created_at": created_at,
    }
    video_meta_fields = {
        "poster_url": poster_url,
        "video_url": video_url,
        "hasPartAVideo": bool(video_url),
    }
    spec_entries = [{
        "id": sid,
        "title": spec["title"],
        "kind": "full",
        "section": "all",
        "filename": full_fn,
        **base_meta,
        **video_meta_fields,
    }]
    for sec, label in (("part_a", "Part A"), ("part_b", "Part B"), ("part_c", "Part C")):
        extra = (
            video_meta_fields
            if sec == "part_a"
            else {"poster_url": "", "video_url": "", "hasPartAVideo": False}
        )
        spec_entries.append({
            "id": f"{sid}-{sec}",
            "title": f"{spec['topic']} · {label}",
            "kind": sec,
            "section": sec,
            "filename": f"{sid}-{sec}.zip",
            **base_meta,
            **extra,
        })
    return spec_entries


def _is_r2_offloaded_up_to_date(
    entry: Optional[dict[str, Any]],
    catalog_item: Optional[dict[str, Any]] = None,
) -> bool:
    if not isinstance(entry, dict):
        return False
    try:
        schema_ver = int(entry.get("schema_version") or 0)
    except (TypeError, ValueError):
        schema_ver = 0
    if schema_ver < BANK_PACK_SCHEMA_VERSION:
        return False
    r2_key = str(entry.get("r2_key") or entry.get("r2Key") or "").strip()
    if not r2_key:
        return False
    if catalog_item is not None and not str(catalog_item.get("r2Key") or "").strip():
        return False
    return True


async def seed_bank(
    out_dir: Path,
    *,
    force: bool = False,
    concurrency: int = 1,
    catalog_dir: Optional[Path] = None,
) -> dict[str, Any]:
    bank = online_bank.OnlineBankManager(out_dir)
    catalog_obj = exercise_catalog.ExerciseCatalog(catalog_dir) if catalog_dir is not None else None
    existing_manifest = bank._load_manifest_locked() if not force else {"version": 1, "items": []}
    existing_by_id = {
        str(item.get("id")): item
        for item in (existing_manifest.get("items") or [])
        if isinstance(item, dict) and item.get("id")
    }
    used_video_urls: set[str] = {
        str(item.get("video_url") or "")
        for item in existing_by_id.values()
        if item.get("video_url")
    }

    configured_providers = part_a_video.configured_stock_providers()
    entries_by_index: dict[int, list[dict[str, Any]]] = {}
    pending_jobs: list[tuple[int, dict[str, Any], dict[str, Any], Path, dict[str, Path]]] = []

    def _flush_manifest() -> dict[str, Any]:
        ordered: list[dict[str, Any]] = []
        for i in sorted(entries_by_index.keys()):
            ordered.extend(entries_by_index[i])
        out_m = {"version": 1, "items": ordered}
        bank.save_manifest(out_m)
        return out_m

    # Phase 1: Skip up-to-date items and pre-pick unique videos sequentially for deterministic
    # preferred_provider rotation and strict 1-to-1 video URL deduplication.
    for idx, spec in enumerate(SEED_SPECS):
        sid = spec["id"]
        full_fn = f"{sid}.zip"
        full_zip = out_dir / "full" / full_fn
        part_files = {
            "part_a": out_dir / "part_a" / f"{sid}-part_a.zip",
            "part_b": out_dir / "part_b" / f"{sid}-part_b.zip",
            "part_c": out_dir / "part_c" / f"{sid}-part_c.zip",
        }

        local_all_exist = (
            not force
            and _is_pack_up_to_date(full_zip, "full")
            and all(_is_pack_up_to_date(pp, sec) for sec, pp in part_files.items())
            and sid in existing_by_id
            and all(f"{sid}-{sec}" in existing_by_id for sec in part_files)
        )
        r2_all_exist = False
        if not force and not local_all_exist:
            all_ids = (sid, *(f"{sid}-{sec}" for sec in ("part_a", "part_b", "part_c")))
            r2_all_exist = all(
                _is_r2_offloaded_up_to_date(
                    existing_by_id.get(item_id),
                    catalog_obj.get_item_raw(item_id) if catalog_obj is not None else None,
                )
                for item_id in all_ids
            )
        if local_all_exist or r2_all_exist:
            print(f"[seed_online_bank] skip existing {sid}", flush=True)
            entries_by_index[idx] = [
                existing_by_id[sid],
                *[existing_by_id[f"{sid}-{sec}"] for sec in ("part_a", "part_b", "part_c")],
            ]
            continue

        if not force:
            upgraded = _try_upgrade_pack_in_place(spec, full_zip, part_files, existing_by_id)
            if upgraded is not None:
                vid_u = str(upgraded[0].get("video_url") or "").strip()
                if vid_u:
                    used_video_urls.add(vid_u)
                entries_by_index[idx] = upgraded
                _flush_manifest()
                print(
                    f"[seed_online_bank] upgraded manifest in-place for {sid} (skipped TTS rebuild)",
                    flush=True,
                )
                continue

        print(f"[seed_online_bank] building {sid} ({spec['topic']}) ...", flush=True)
        pref = configured_providers[idx % len(configured_providers)] if configured_providers else None
        if pref:
            prefetched = await _pick_unique_video(
                spec["video_query"],
                used_video_urls,
                preferred_provider=pref,
            )
        else:
            prefetched = await _pick_unique_video(spec["video_query"], used_video_urls)
        pending_jobs.append((idx, spec, prefetched, full_zip, part_files))

    # Phase 2: Build audio + ZIP packages with bounded concurrency and incremental manifest saves.
    eff_concurrency = max(1, int(concurrency))
    sem = asyncio.Semaphore(eff_concurrency)
    save_lock = asyncio.Lock()
    total_pending = len(pending_jobs)
    completed_count = 0

    async def _build_one(
        idx: int,
        spec: dict[str, Any],
        prefetched: dict[str, Any],
        full_zip: Path,
        part_files: dict[str, Path],
    ) -> None:
        nonlocal completed_count
        sid = spec["id"]
        full_fn = full_zip.name
        async with sem:
            t0 = time.monotonic()
            print(f"[seed_online_bank] packaging {sid} ({spec['topic']}) ...", flush=True)
            with tempfile.TemporaryDirectory(prefix=f"oc-bank-{sid}-") as tmp:
                tpath = Path(tmp)
                work_dir = tpath / "work"
                staged_dir = tpath / "staged"
                work_dir.mkdir(parents=True, exist_ok=True)
                staged_dir.mkdir(parents=True, exist_ok=True)

                manifest = _make_manifest(spec, section="full")
                pa_dir = tpath / "partA"
                pa_meta = await part_a_video.build_part_a_audio_and_playlist(
                    part_a_text=spec["partA"]["text"],
                    out_dir=pa_dir,
                    prefetched=prefetched,
                )
                dur_sec = int(round(float(pa_meta["duration_sec"])))
                manifest["partA"]["videoSource"] = pa_meta["video_source"]
                manifest["partA"]["subtitles"] = pa_meta["subtitles"]
                manifest["partA"]["recordSec"] = dur_sec
                manifest["partA"]["durationSec"] = dur_sec
                manifest["partA"].pop("videoAsset", None)
                manifest["partA"].pop("videoUrl", None)

                (work_dir / "manifest.json").write_text(
                    json.dumps(manifest, ensure_ascii=False, indent=2),
                    encoding="utf-8",
                )
                (work_dir / "dialogue_lines.json").write_text(
                    json.dumps(_build_dialogue_lines(spec), ensure_ascii=False, indent=2),
                    encoding="utf-8",
                )
                staged_full = await _run_tts_pack(work_dir, staged_dir, spec["topic"])

                full_zip.parent.mkdir(parents=True, exist_ok=True)
                tmp_full = full_zip.with_suffix(".zip.tmp")
                srt_text = lightweight_tts.format_srt(pa_meta.get("subtitles") or [])
                with zipfile.ZipFile(staged_full, "r") as zin, zipfile.ZipFile(
                    tmp_full, "w", compression=zipfile.ZIP_DEFLATED
                ) as zout:
                    for info in zin.infolist():
                        if info.filename in (
                            "manifest.json",
                            "media/partA/audio.mp3",
                            "media/partA/subtitles.srt",
                        ):
                            continue
                        zout.writestr(info, zin.read(info.filename))
                    zout.writestr(
                        "manifest.json",
                        json.dumps(manifest, ensure_ascii=False, indent=2).encode("utf-8"),
                    )
                    zout.write(pa_meta["audio_path"], arcname="media/partA/audio.mp3")
                    if srt_text.strip():
                        zout.writestr("media/partA/subtitles.srt", srt_text.encode("utf-8"))
                os.replace(tmp_full, full_zip)

                errs = validate_pack.validate(str(full_zip))
                if errs:
                    raise RuntimeError(f"validate_pack failed for {full_zip}: {errs}")

                for sec, ppath in part_files.items():
                    _extract_part_zip(full_zip, sec, spec, ppath)

            today_str = _dt.datetime.now(_dt.timezone(_dt.timedelta(hours=8))).strftime("%Y-%m-%d")
            base_meta = {
                "topic": spec["topic"],
                "difficulty": spec["difficulty"],
                "difficulty_label": spec["difficulty_label"],
                "source_label": prefetched["source_label"],
                "created_at": today_str,
            }
            video_meta_fields = {
                "poster_url": prefetched["poster_url"],
                "video_url": prefetched["video_url"],
                "hasPartAVideo": bool(prefetched["video_url"]),
            }
            spec_entries = [{
                "id": sid,
                "title": spec["title"],
                "kind": "full",
                "section": "all",
                "filename": full_fn,
                **base_meta,
                **video_meta_fields,
            }]
            for sec, label in (("part_a", "Part A"), ("part_b", "Part B"), ("part_c", "Part C")):
                extra = (
                    video_meta_fields
                    if sec == "part_a"
                    else {"poster_url": "", "video_url": "", "hasPartAVideo": False}
                )
                spec_entries.append({
                    "id": f"{sid}-{sec}",
                    "title": f"{spec['topic']} · {label}",
                    "kind": sec,
                    "section": sec,
                    "filename": f"{sid}-{sec}.zip",
                    **base_meta,
                    **extra,
                })
            async with save_lock:
                entries_by_index[idx] = spec_entries
                _flush_manifest()
                completed_count += 1
                print(
                    f"[seed_online_bank] built {sid} ({completed_count}/{total_pending}) "
                    f"in {time.monotonic() - t0:.1f}s",
                    flush=True,
                )

    if pending_jobs:
        if eff_concurrency == 1:
            for job in pending_jobs:
                await _build_one(*job)
        else:
            await asyncio.gather(*(_build_one(*job) for job in pending_jobs))

    out_manifest = _flush_manifest()
    print(f"[seed_online_bank] done: {len(out_manifest['items'])} total bank entries in {out_dir}", flush=True)
    return out_manifest

def sync_bank_to_catalog(
    out_dir: Path,
    catalog_dir: Path,
    *,
    force_r2_upload: bool = False,
    r2_client: Any = None,
    prune_local_after_r2: bool = False,
) -> dict[str, Any]:
    """Register/upgrade all seeded bank items into `ExerciseCatalog` (and R2 if configured)."""
    bank = online_bank.OnlineBankManager(out_dir)
    catalog = exercise_catalog.ExerciseCatalog(catalog_dir)
    r2 = r2_client if r2_client is not None else r2_storage.get_r2_client()
    r2_ready = r2.is_configured()

    total = 0
    synced = 0
    r2_count = 0
    local_count = 0
    manifest_changed = False
    bank_manifest = bank._load_manifest_locked()
    bank_items_by_id = {
        str(x.get("id") or ""): x
        for x in (bank_manifest.get("items") or [])
        if isinstance(x, dict) and x.get("id")
    }

    for kind in ("full", "part_a", "part_b", "part_c"):
        section = "all" if kind == "full" else kind
        items = bank.list_items(kind=kind, shuffle=False, limit=100)
        for it in items:
            pid = str(it.get("id") or "").strip()
            fn = str(it.get("filename") or "").strip()
            if not pid or not fn:
                continue
            zp = bank.zip_path_for(kind, fn)
            existing = catalog.get_item_raw(pid)
            if zp is None or not zp.is_file():
                if existing is not None and str(existing.get("r2Key") or "").strip():
                    total += 1
                    r2_count += 1
                    m_entry = bank_items_by_id.get(pid)
                    if m_entry is not None:
                        desired = {
                            "r2_key": str(existing.get("r2Key") or ""),
                            "r2_url": str(existing.get("r2Url") or ""),
                            "size_bytes": int(existing.get("sizeBytes") or 0),
                            "schema_version": BANK_PACK_SCHEMA_VERSION,
                        }
                        if any(m_entry.get(k) != v for k, v in desired.items()):
                            m_entry.update(desired)
                            manifest_changed = True
                continue
            total += 1
            file_size = zp.stat().st_size
            needs_register = (
                existing is None
                or force_r2_upload
                or (r2_ready and not str(existing.get("r2Key") or "").strip())
                or int(existing.get("sizeBytes") or 0) != file_size
                or str(existing.get("videoUrl") or "") != str(it.get("videoUrl") or "")
                or str(existing.get("sourceLabel") or "") != str(it.get("sourceLabel") or "")
            )
            if needs_register:
                entry = catalog.register_paper(
                    paper_id=pid,
                    title=str(it.get("title") or pid),
                    section=section,
                    source_label=str(it.get("sourceLabel") or "AI 模拟卷"),
                    topic=str(it.get("topic") or ""),
                    summary=str(it.get("summary") or ""),
                    created_at=str(it.get("createdAt") or ""),
                    poster_url=str(it.get("posterUrl") or ""),
                    video_url=str(it.get("videoUrl") or ""),
                    zip_path=zp,
                    r2_client=r2,
                    prune_local_on_r2=prune_local_after_r2,
                )
                synced += 1
                storage_kind = entry.get("storage")
                raw_after = catalog.get_item_raw(pid)
                print(
                    f"[seed_online_bank] synced {pid} -> {storage_kind} ({synced} uploaded)",
                    flush=True,
                )
            else:
                storage_kind = "r2" if str(existing.get("r2Key") or "").strip() else "local"
                raw_after = existing
                if storage_kind == "r2" and prune_local_after_r2:
                    if zp.is_file():
                        try:
                            zp.unlink(missing_ok=True)
                        except OSError:
                            pass
                    if str(existing.get("localPath") or "").strip():
                        with catalog._lock:
                            cat_items = list(catalog._load_items_locked())
                            for ci in cat_items:
                                if str(ci.get("id") or "") == pid:
                                    ci["localPath"] = ""
                            catalog._save_items_locked(cat_items)
            if storage_kind == "r2":
                r2_count += 1
                m_entry = bank_items_by_id.get(pid)
                if m_entry is not None and isinstance(raw_after, dict):
                    desired = {
                        "r2_key": str(raw_after.get("r2Key") or ""),
                        "r2_url": str(raw_after.get("r2Url") or ""),
                        "size_bytes": int(raw_after.get("sizeBytes") or file_size),
                        "schema_version": BANK_PACK_SCHEMA_VERSION,
                    }
                    if any(m_entry.get(k) != v for k, v in desired.items()):
                        m_entry.update(desired)
                        manifest_changed = True
            else:
                local_count += 1

    if manifest_changed:
        bank.save_manifest(bank_manifest)

    summary = {
        "total": total,
        "synced": synced,
        "r2_count": r2_count,
        "local_count": local_count,
        "r2_configured": r2_ready,
    }
    print(
        f"[seed_online_bank] catalog sync: total={total} synced={synced} "
        f"r2={r2_count} local={local_count} r2_configured={r2_ready}",
        flush=True,
    )
    return summary


def main() -> int:
    parser = argparse.ArgumentParser(description="Seed persistent VPS online question bank")
    parser.add_argument(
        "--out-dir",
        default=str(REPO_ROOT / "server" / "data" / "online_bank"),
        help="Target online bank directory",
    )
    parser.add_argument("--force", action="store_true", help="Rebuild all seeded ZIPs")
    parser.add_argument(
        "--concurrency",
        type=int,
        default=1,
        help="Concurrent exam build workers (default: 1).",
    )
    parser.add_argument(
        "--sync-catalog",
        action="store_true",
        help="Register/upgrade all seeded bank items into ExerciseCatalog (and R2 if configured).",
    )
    parser.add_argument(
        "--catalog-dir",
        default="",
        help="Target ExerciseCatalog data directory (defaults to out-dir parent).",
    )
    parser.add_argument(
        "--prune-local-after-r2",
        action="store_true",
        help="Delete local ZIP copies after confirming R2 upload so VPS disk stays clean.",
    )
    args = parser.parse_args()
    out_dir = Path(args.out_dir).resolve()
    catalog_dir = (
        Path(args.catalog_dir).resolve()
        if args.catalog_dir
        else (out_dir.parent if args.sync_catalog else None)
    )
    asyncio.run(
        seed_bank(
            out_dir,
            force=args.force,
            concurrency=args.concurrency,
            catalog_dir=catalog_dir,
        )
    )
    if args.sync_catalog and catalog_dir is not None:
        sync_bank_to_catalog(
            out_dir,
            catalog_dir,
            force_r2_upload=args.force,
            prune_local_after_r2=args.prune_local_after_r2,
        )
        cat = exercise_catalog.ExerciseCatalog(catalog_dir)
        migrated_extra = cat.migrate_local_items_to_r2(
            extra_zip_dirs=[REPO_ROOT / "server" / "generated_papers"],
            prune_local=args.prune_local_after_r2,
        )
        if migrated_extra:
            print(f"[seed_online_bank] migrated {migrated_extra} remaining local catalog item(s) to R2", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
