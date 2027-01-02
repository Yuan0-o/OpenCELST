#!/usr/bin/env python3
"""Lightweight in-process Edge TTS synthesizer & ZIP packager for OpenCELST.

Replaces heavy `tts_packager.py` subprocess + 15+ `ffmpeg`/`ffprobe` calls on
the 1C1G LA VPS with pure-async `edge_tts` streaming and `ZIP_STORED` output.
"""
from __future__ import annotations

import asyncio
import json
import os
import re
import zipfile
from pathlib import Path
from typing import Any, Callable, Optional

PARTA_VOICE_MALE = "en-US-AndrewNeural"
PARTA_VOICE_FEMALE = "en-US-AriaNeural"
PARTA_VOICES = {
    "male": PARTA_VOICE_MALE,
    "female": PARTA_VOICE_FEMALE,
}
PARTA_RATE = "-8%"
VOICE_F = "en-GB-SoniaNeural"
VOICE_M = "en-GB-RyanNeural"
RATE = "-10%"

# MPEG-2 Layer III, 24kHz mono, 48kbps, 144 bytes/frame (24ms/frame).
# 21 frames = 504ms silent pause (3,024 bytes) for Part B dialogue concatenation.
_SILENT_MP3_FRAME_24K_48K_MONO = b"\xff\xf3\x64\xc0" + b"\x00" * 140
SILENCE_500MS_MP3: bytes = _SILENT_MP3_FRAME_24K_48K_MONO * 21

_EDGE_VOICE_FALLBACKS = {
    "en-US-AndrewNeural": ("en-US-AndrewNeural", "en-US-AndrewNeural", "en-US-AriaNeural", "en-US-GuyNeural"),
    "en-US-AriaNeural": ("en-US-AriaNeural", "en-US-AriaNeural", "en-US-AndrewNeural", "en-US-JennyNeural"),
    "en-GB-SoniaNeural": ("en-GB-SoniaNeural", "en-GB-SoniaNeural", "en-GB-LibbyNeural", "en-US-AriaNeural"),
    "en-GB-RyanNeural": ("en-GB-RyanNeural", "en-GB-RyanNeural", "en-GB-ThomasNeural", "en-US-AndrewNeural"),
}
_EDGE_RETRY_BACKOFFS = (0.8, 1.5, 2.5)


def resolve_part_a_voice() -> str:
    raw = os.environ.get("PARTA_VOICE", "").strip()
    if not raw:
        return PARTA_VOICE_MALE
    return PARTA_VOICES.get(raw.lower(), raw)


def _proxy() -> Optional[str]:
    return os.environ.get("https_proxy") or os.environ.get("HTTPS_PROXY") or None


_ABBREV_WORDS = (
    "Mr", "Mrs", "Ms", "Dr", "Prof", "St", "Jr", "Sr", "vs", "etc", "No", "Fig",
)
_ABBREV_RE = re.compile(
    r"\b(?:" + "|".join(_ABBREV_WORDS) + r")\.|"
    r"\b(?:[A-Za-z]\.){2,}|"
    r"(?<=\d)\.(?=\d)",
    re.IGNORECASE,
)


def _split_sentences(text: str) -> list[str]:
    raw = re.sub(r"\s+", " ", str(text or "")).strip()
    if not raw:
        return []
    sentinel = "\x00"
    protected = _ABBREV_RE.sub(lambda m: m.group(0).replace(".", sentinel), raw)
    parts = [
        s.replace(sentinel, ".").strip()
        for s in re.sub(r'([.!?]["\x27”’)\]]*)\s+', r"\1\n", protected).split("\n")
        if s.strip()
    ]
    return parts if parts else [raw]


def _split_part_a_clauses(sentence: str) -> list[tuple[str, str]]:
    """Split a long Part A sentence into (clause_text, pause_kind) pairs.

    `pause_kind` is 'strong' for `;`/`:`/`—`, 'comma' for `,`, or '' for the final clause.
    Only splits commas when both sides carry at least 5 words so short phrases stay fluent.
    """
    s = re.sub(r"\s+", " ", str(sentence or "")).strip()
    if not s:
        return []
    if _word_count(s) < 12:
        return [(s, "")]

    tokens = re.split(r"(?<=[;:])\s+|\s+(?:—|--)\s+|(?<=,)\s+", s)
    if len(tokens) <= 1:
        return [(s, "")]

    out: list[tuple[str, str]] = []
    buf = ""
    for idx, tok in enumerate(tokens):
        part = tok.strip()
        if not part:
            continue
        candidate = f"{buf} {part}".strip() if buf else part
        rest = " ".join(t.strip() for t in tokens[idx + 1 :] if t.strip())
        if not rest:
            out.append((candidate, ""))
            buf = ""
            break
        ends_strong = candidate.endswith((";", ":")) or "—" in s[max(0, s.find(part) - 2) : s.find(part) + len(part) + 2]
        min_words = 4 if ends_strong else 5
        if _word_count(candidate) >= min_words and _word_count(rest) >= min_words:
            out.append((candidate, "strong" if ends_strong else "comma"))
            buf = ""
        else:
            buf = candidate
    if buf:
        out.append((buf, ""))
    return out if out else [(s, "")]


def _part_a_prosody_for_sentence(text: str, base_rate: str = PARTA_RATE) -> tuple[str, str]:
    """Calm, clear exam-narrator prosody for Part A (never rushes short sentences)."""
    s = str(text or "").strip()
    base_pct = -8
    if isinstance(base_rate, str) and base_rate.endswith("%"):
        try:
            base_pct = int(base_rate[:-1])
        except ValueError:
            base_pct = -8
    if s.endswith("?"):
        return f"{base_pct - 1:+d}%", "+2Hz"
    if s.endswith("!"):
        return f"{base_pct:+d}%", "+2Hz"
    wc = _word_count(s)
    if wc >= 18:
        return f"{base_pct - 1:+d}%", "-1Hz"
    return f"{base_pct:+d}%", "+0Hz"


def _word_count(text: str) -> int:
    return len(re.findall(r"[A-Za-z]+(?:['-][A-Za-z]+)*", text or ""))


def _format_srt_ts(ms: int) -> str:
    clamped = max(0, int(ms))
    h, rem = divmod(clamped, 3_600_000)
    m, rem = divmod(rem, 60_000)
    s, milli = divmod(rem, 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{milli:03d}"


def format_srt(subtitles: list[dict[str, Any]]) -> str:
    lines: list[str] = []
    for idx, cue in enumerate(subtitles, 1):
        start_ms = int(cue.get("startMs") or 0)
        end_ms = max(start_ms + 100, int(cue.get("endMs") or (start_ms + 500)))
        txt = str(cue.get("text") or "").strip()
        if not txt:
            continue
        lines.append(f"{idx}\n{_format_srt_ts(start_ms)} --> {_format_srt_ts(end_ms)}\n{txt}\n")
    return "\n".join(lines)


def _normalize_word_token(raw: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", str(raw or "").lower())


def build_subtitles_from_boundaries(
    text: str,
    boundaries: list[dict[str, Any]],
    total_duration_ms: int,
) -> list[dict[str, Any]]:
    """Build sentence-level millisecond-aligned subtitle cues from Edge TTS boundaries."""
    sentences = _split_sentences(text)
    if not sentences:
        return []

    total_ms = max(len(sentences) * 500, int(total_duration_ms or 0))
    # Prefer SentenceBoundary events directly when provided in matching count
    sent_bounds = [b for b in boundaries if b.get("type") == "SentenceBoundary" and str(b.get("text") or "").strip()]
    if sent_bounds:
        cues: list[dict[str, Any]] = []
        for idx, b in enumerate(sent_bounds):
            st = max(0, int(b.get("offset_ms") or 0))
            dur = max(250, int(b.get("duration_ms") or 500))
            en = st + dur
            if idx + 1 < len(sent_bounds):
                nxt_st = int(sent_bounds[idx + 1].get("offset_ms") or en)
                if nxt_st > st:
                    en = min(en, nxt_st)
            cues.append({"startMs": st, "endMs": max(st + 200, en), "text": str(b["text"]).strip()})
        if cues:
            return cues

    # Next, align WordBoundary events to sentences by sequential word count
    word_bounds = [b for b in boundaries if b.get("type") == "WordBoundary" and _normalize_word_token(str(b.get("text") or ""))]
    if word_bounds:
        cues = []
        wb_idx = 0
        for s_idx, sent in enumerate(sentences):
            swc = max(1, _word_count(sent))
            if wb_idx >= len(word_bounds):
                prev_end = cues[-1]["endMs"] if cues else 0
                cues.append({"startMs": prev_end, "endMs": max(prev_end + 500, total_ms), "text": sent})
                continue
            start_b = word_bounds[wb_idx]
            end_i = min(len(word_bounds) - 1, wb_idx + swc - 1)
            if s_idx == len(sentences) - 1:
                end_i = len(word_bounds) - 1
            end_b = word_bounds[end_i]
            st = max(0, int(start_b.get("offset_ms") or 0))
            en = max(st + 250, int(end_b.get("offset_ms") or 0) + max(100, int(end_b.get("duration_ms") or 200)))
            cues.append({"startMs": st, "endMs": en, "text": sent})
            wb_idx = end_i + 1
        return cues

    # Fallback: proportional word-count estimation
    counts = [max(1, _word_count(s)) for s in sentences]
    total_words = sum(counts)
    gap_ms = min(500, max(150, int(total_ms * 0.015)))
    usable_ms = max(len(sentences) * 400, total_ms - gap_ms * max(0, len(sentences) - 1))
    cues = []
    cursor = 0
    for i, (sent, wc) in enumerate(zip(sentences, counts)):
        if i == len(sentences) - 1:
            end_ms = max(cursor + 400, total_ms)
        else:
            dur = max(400, int(round(usable_ms * wc / total_words)))
            end_ms = min(total_ms, cursor + dur)
        cues.append({"startMs": cursor, "endMs": end_ms, "text": sent})
        cursor = min(total_ms, end_ms + gap_ms)
    return cues


def estimate_mp3_duration_ms(mp3_bytes: bytes, *, bitrate_kbps: int = 48) -> int:
    if not mp3_bytes:
        return 0
    kbps = max(8, int(bitrate_kbps))
    return max(200, int(round((len(mp3_bytes) * 8.0) / kbps)))


def prosody_for_sentence(text: str, base_rate: str = RATE) -> tuple[str, str]:
    """Return subtle (rate, pitch) adjustments for natural non-monotone narration."""
    s = str(text or "").strip()
    base_pct = 0
    if isinstance(base_rate, str) and base_rate.endswith("%"):
        try:
            base_pct = int(base_rate[:-1])
        except ValueError:
            base_pct = 0
    if s.endswith("?"):
        return f"{base_pct - 2:+d}%", "+4Hz"
    if s.endswith("!"):
        return f"{base_pct + 2:+d}%", "+3Hz"
    wc = _word_count(s)
    if wc >= 18:
        return f"{base_pct - 2:+d}%", "-1Hz"
    if wc <= 6:
        return f"{base_pct + 1:+d}%", "+2Hz"
    return f"{base_pct:+d}%", "+0Hz"


async def synth_mp3_with_boundaries(
    text: str,
    voice: str,
    rate: str = RATE,
    *,
    timeout: float = 30.0,
    part_a_natural_pacing: bool = False,
) -> tuple[bytes, list[dict[str, Any]]]:
    """Synthesize MP3 bytes in-memory using `edge_tts` with sentence-level prosody and pauses."""
    import edge_tts  # lazy import so pure stdlib environments can import module

    cleaned = str(text or "").strip()
    if not cleaned:
        return b"", []

    sentences = _split_sentences(cleaned)
    if part_a_natural_pacing:
        # Synthesize every sentence (and long-sentence clauses) first so we can
        # dynamically balance inter-sentence pauses to natural exam pacing (~55-62s
        # for a 95-115 word passage) with accurate subtitle offset tracking.
        sent_chunks: list[tuple[str, list[tuple[bytes, list[dict[str, Any]], int]]]] = []
        total_speech_ms = 0
        total_clause_pause_ms = 0
        lead_frames = 10  # 240ms
        tail_frames = 15  # 360ms

        for sent in sentences:
            eff_rate, eff_pitch = _part_a_prosody_for_sentence(sent, base_rate=rate)
            clauses = _split_part_a_clauses(sent)
            clause_results: list[tuple[bytes, list[dict[str, Any]], int]] = []
            for c_idx, (clause_txt, pause_kind) in enumerate(clauses):
                seg_bytes, seg_bounds = await _synth_single_chunk(
                    edge_tts, clause_txt, voice, eff_rate, eff_pitch, timeout=timeout
                )
                total_speech_ms += estimate_mp3_duration_ms(seg_bytes)
                if c_idx + 1 < len(clauses):
                    c_frames = 14 if pause_kind == "strong" else 11  # 336ms / 264ms
                    total_clause_pause_ms += c_frames * 24
                else:
                    c_frames = 0
                clause_results.append((seg_bytes, seg_bounds, c_frames))
            sent_chunks.append((sent, clause_results))

        n_gaps = max(0, len(sent_chunks) - 1)
        lead_ms = lead_frames * 24
        tail_ms = tail_frames * 24
        target_ms = 56_000
        if n_gaps > 0:
            rem_ms = target_ms - (total_speech_ms + total_clause_pause_ms + lead_ms + tail_ms)
            base_gap_frames = int(round((rem_ms / n_gaps) / 24.0))
        else:
            base_gap_frames = 35
        base_gap_frames = max(35, min(58, base_gap_frames))  # 840ms..1392ms

        combined = bytearray(_SILENT_MP3_FRAME_24K_48K_MONO * lead_frames)
        all_bounds: list[dict[str, Any]] = []
        cursor_ms = lead_ms
        for s_idx, (sent, clause_results) in enumerate(sent_chunks):
            for seg_bytes, seg_bounds, c_frames in clause_results:
                for b in seg_bounds:
                    all_bounds.append(
                        {
                            **b,
                            "offset_ms": int(b.get("offset_ms") or 0) + cursor_ms,
                        }
                    )
                combined.extend(seg_bytes)
                cursor_ms += estimate_mp3_duration_ms(seg_bytes)
                if c_frames > 0:
                    combined.extend(_SILENT_MP3_FRAME_24K_48K_MONO * c_frames)
                    cursor_ms += c_frames * 24
            if s_idx + 1 < len(sent_chunks):
                if sent.endswith(("?", "!", '?"', '!"', "?”", "!”")):
                    gap_frames = max(42, min(65, base_gap_frames + 7))  # 1008ms..1560ms
                else:
                    gap_frames = base_gap_frames
                combined.extend(_SILENT_MP3_FRAME_24K_48K_MONO * gap_frames)
                cursor_ms += gap_frames * 24

        combined.extend(_SILENT_MP3_FRAME_24K_48K_MONO * tail_frames)
        return bytes(combined), all_bounds

    # Multi-sentence passages (Part B/C): synthesize per sentence with subtle pitch/rate
    # variation and stitch short silent MP3 pauses.
    if len(sentences) > 1:
        combined = bytearray()
        all_bounds = []
        cursor_ms = 0
        for s_idx, sent in enumerate(sentences):
            eff_rate, eff_pitch = prosody_for_sentence(sent, base_rate=rate)
            seg_bytes, seg_bounds = await _synth_single_chunk(
                edge_tts, sent, voice, eff_rate, eff_pitch, timeout=timeout
            )
            for b in seg_bounds:
                all_bounds.append(
                    {
                        **b,
                        "offset_ms": int(b.get("offset_ms") or 0) + cursor_ms,
                    }
                )
            combined.extend(seg_bytes)
            cursor_ms += estimate_mp3_duration_ms(seg_bytes)
            if s_idx + 1 < len(sentences):
                frames = 21 if sent.endswith(("?", "!")) else 13
                pause_bytes = _SILENT_MP3_FRAME_24K_48K_MONO * frames
                combined.extend(pause_bytes)
                cursor_ms += frames * 24
        return bytes(combined), all_bounds

    eff_rate, eff_pitch = prosody_for_sentence(cleaned, base_rate=rate)
    return await _synth_single_chunk(edge_tts, cleaned, voice, eff_rate, eff_pitch, timeout=timeout)


async def _synth_single_chunk(
    edge_tts: Any,
    cleaned: str,
    voice: str,
    rate: str,
    pitch: str,
    *,
    timeout: float = 30.0,
) -> tuple[bytes, list[dict[str, Any]]]:
    attempts = _EDGE_VOICE_FALLBACKS.get(voice, (voice, voice, voice))
    last_err: Optional[Exception] = None
    for idx, candidate_voice in enumerate(attempts):
        audio_buf = bytearray()
        boundaries: list[dict[str, Any]] = []
        try:
            async def _collect() -> None:
                try:
                    comm = edge_tts.Communicate(
                        cleaned, candidate_voice, rate=rate, pitch=pitch, proxy=_proxy()
                    )
                except TypeError:
                    comm = edge_tts.Communicate(
                        cleaned, candidate_voice, rate=rate, proxy=_proxy()
                    )
                async for chunk in comm.stream():
                    ctype = chunk.get("type")
                    if ctype == "audio":
                        data = chunk.get("data")
                        if data:
                            audio_buf.extend(data)
                    elif ctype in ("WordBoundary", "SentenceBoundary"):
                        offset_ticks = int(chunk.get("offset") or 0)
                        dur_ticks = int(chunk.get("duration") or 0)
                        boundaries.append(
                            {
                                "type": ctype,
                                "text": str(chunk.get("text") or ""),
                                "offset_ms": offset_ticks // 10_000,
                                "duration_ms": dur_ticks // 10_000,
                            }
                        )

            await asyncio.wait_for(_collect(), timeout=timeout)
            if not audio_buf:
                raise RuntimeError("edge-tts produced empty audio")
            return bytes(audio_buf), boundaries
        except Exception as exc:  # noqa: BLE001
            last_err = exc
            if idx < len(attempts) - 1:
                delay = _EDGE_RETRY_BACKOFFS[min(idx, len(_EDGE_RETRY_BACKOFFS) - 1)]
                await asyncio.sleep(delay)
    assert last_err is not None
    raise last_err


def _build_clip_slots_from_subtitles(subtitles: list[dict[str, Any]], total_sec: float) -> list[dict[str, Any]]:
    slots: list[dict[str, Any]] = []
    for idx, cue in enumerate(subtitles):
        st = max(0, int(cue.get("startMs") or 0))
        en = max(st + 250, int(cue.get("endMs") or (st + 500)))
        nxt_st = int(subtitles[idx + 1].get("startMs") or en) if idx + 1 < len(subtitles) else int(round(total_sec * 1000))
        gap_ms = max(0, nxt_st - en)
        slots.append(
            {
                "speech_start_ms": st,
                "speech_end_ms": en,
                "speech_sec": (en - st) / 1000.0,
                "gap_sec": gap_ms / 1000.0,
                "slot_sec": (en - st + gap_ms) / 1000.0,
            }
        )
    return slots


def _build_video_source_simple(
    subtitles: list[dict[str, Any]],
    prefetched: Optional[dict[str, Any]],
    total_sec: float,
) -> dict[str, Any]:
    clips = list((prefetched or {}).get("clips") or [])
    try:
        from server import part_a_video

        slots = _build_clip_slots_from_subtitles(subtitles, total_sec)
        return part_a_video.assemble_clip_playlist_source(slots, clips, total_sec)
    except Exception:
        return {
            "mode": "clip_playlist",
            "provider": str((prefetched or {}).get("video_source") or "gradient_fallback"),
            "hasAudioTrack": False,
            "durationMs": int(round(total_sec * 1000)),
            "clips": [],
        }


async def package_paper_lightweight(
    manifest: dict[str, Any],
    dialogue_lines: list[dict[str, Any]],
    out_zip: Path,
    *,
    section: str = "full",
    prefetched: Optional[dict[str, Any]] = None,
    hosted_video_source: Optional[dict[str, Any]] = None,
    hosted_video_url: str = "",
    on_progress: Optional[Callable[[float, str], None]] = None,
    is_cancelled: Optional[Callable[[], bool]] = None,
) -> dict[str, Any]:
    """Synthesize required TTS audio in-process (zero ffmpeg/subprocess) and write a ZIP_STORED pack."""
    def _check_cancel() -> None:
        if is_cancelled is not None and is_cancelled():
            raise asyncio.CancelledError()

    def _prog(frac: float, msg: str) -> None:
        _check_cancel()
        if on_progress is not None:
            on_progress(max(0.0, min(1.0, frac)), msg)

    part_a_voice = resolve_part_a_voice()
    include_a = section in ("full", "part_a")
    include_b = section in ("full", "part_b")
    include_c = section in ("full", "part_c")

    part_a = manifest.get("partA") or {}
    part_b = manifest.get("partB") or {}
    part_c = manifest.get("partC") or {}

    part_a_rel = str(part_a.get("modelAudio") or "media/partA/audio.mp3").strip() or "media/partA/audio.mp3"
    dialogue_rel = str(part_b.get("dialogueAudio") or "media/partB/dialogue.mp3").strip() or "media/partB/dialogue.mp3"
    story_rel = str(part_c.get("storyAudio") or "media/partC/story.mp3").strip() or "media/partC/story.mp3"

    # Collect synthesis jobs: (arcname, text, voice, rate)
    single_jobs: list[tuple[str, str, str, str]] = []
    part_b_padded_arcs: set[str] = set()
    if include_a and str(part_a.get("text") or "").strip():
        single_jobs.append((part_a_rel, str(part_a["text"]).strip(), part_a_voice, PARTA_RATE))
    if include_b:
        for i, q in enumerate(part_b.get("threeQuestions") or [], 1):
            rel = str(q.get("computerReplyAudio") or f"media/partB/reply{i}.mp3").strip()
            txt = str(q.get("computerReplyTranscript") or "").strip()
            if txt:
                single_jobs.append((rel, txt, VOICE_M, RATE))
                part_b_padded_arcs.add(rel)
        for i, q in enumerate(part_b.get("fiveAnswers") or [], 1):
            rel = str(q.get("questionAudio") or f"media/partB/question{i}.mp3").strip()
            txt = str(q.get("questionEn") or "").strip()
            if txt:
                single_jobs.append((rel, txt, VOICE_M, RATE))
                part_b_padded_arcs.add(rel)
    if include_c and str(part_c.get("storyTranscript") or "").strip():
        single_jobs.append((story_rel, str(part_c["storyTranscript"]).strip(), VOICE_F, RATE))

    dl_lines = [
        {
            "speaker": str(ln.get("speaker") or "F").strip().upper(),
            "text": str(ln.get("text") or "").strip(),
        }
        for ln in (dialogue_lines or [])
        if str(ln.get("text") or "").strip()
    ]
    total_units = len(single_jobs) + (len(dl_lines) if include_b else 0)
    total_units = max(1, total_units)
    done_units = 0
    sem = asyncio.Semaphore(2)
    audio_map: dict[str, bytes] = {}
    part_a_boundaries: list[dict[str, Any]] = []

    async def _run_single(arc: str, text: str, voice: str, rate: str) -> None:
        nonlocal done_units
        _check_cancel()
        async with sem:
            data, bounds = await synth_mp3_with_boundaries(
                text,
                voice,
                rate=rate,
                part_a_natural_pacing=(arc == part_a_rel),
            )
        audio_map[arc] = (data + SILENCE_500MS_MP3) if (arc in part_b_padded_arcs and data) else data
        if arc == part_a_rel:
            part_a_boundaries.extend(bounds)
        done_units += 1
        _prog(done_units / total_units, f"已合成配音 {done_units}/{total_units}")

    tasks = [_run_single(a, t, v, r) for a, t, v, r in single_jobs]
    if tasks:
        await asyncio.gather(*tasks)

    if include_b:
        _check_cancel()
        if dl_lines:
            dl_parts: list[bytes] = []
            for idx, ln in enumerate(dl_lines):
                _check_cancel()
                voice = VOICE_M if ln["speaker"] == "M" else VOICE_F
                async with sem:
                    seg_bytes, _ = await synth_mp3_with_boundaries(ln["text"], voice, rate=RATE)
                if idx > 0:
                    dl_parts.append(SILENCE_500MS_MP3)
                dl_parts.append(seg_bytes)
                done_units += 1
                _prog(done_units / total_units, f"已合成对话 {idx + 1}/{len(dl_lines)}")
            audio_map[dialogue_rel] = b"".join(dl_parts)
        else:
            fallback_txt = str(part_b.get("dialogueTranscript") or "").strip()
            if fallback_txt:
                async with sem:
                    seg_bytes, _ = await synth_mp3_with_boundaries(fallback_txt, VOICE_F, rate=RATE)
                audio_map[dialogue_rel] = seg_bytes

    subtitles: list[dict[str, Any]] = []
    duration_sec = 0.0
    video_source_obj: dict[str, Any] = {}
    srt_text = ""

    if include_a and part_a_rel in audio_map:
        pa_bytes = audio_map[part_a_rel]
        max_bound_end_ms = 0
        for b in part_a_boundaries:
            end_ms = int(b.get("offset_ms") or 0) + int(b.get("duration_ms") or 0)
            if end_ms > max_bound_end_ms:
                max_bound_end_ms = end_ms
        total_ms = max(max_bound_end_ms, estimate_mp3_duration_ms(pa_bytes, bitrate_kbps=48))
        duration_sec = round(max(10.0, total_ms / 1000.0), 2)
        subtitles = build_subtitles_from_boundaries(
            str(part_a.get("text") or ""),
            part_a_boundaries,
            total_ms,
        )
        if hosted_video_source is not None and hosted_video_url:
            video_source_obj = hosted_video_source
        else:
            video_source_obj = _build_video_source_simple(subtitles, prefetched, duration_sec)
        srt_text = format_srt(subtitles)
        manifest.setdefault("partA", {})
        manifest["partA"].pop("videoAsset", None)
        if hosted_video_url:
            manifest["partA"]["videoUrl"] = hosted_video_url
        else:
            manifest["partA"].pop("videoUrl", None)
        manifest["partA"]["modelAudio"] = part_a_rel
        manifest["partA"]["videoSource"] = video_source_obj
        manifest["partA"]["subtitles"] = subtitles
        manifest["partA"]["recordSec"] = int(round(duration_sec))

    if include_c:
        manifest.setdefault("partC", {})["recordSec"] = 120

    out_zip.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(out_zip, "w", compression=zipfile.ZIP_STORED) as zf:
        zf.writestr(
            "manifest.json",
            json.dumps(manifest, ensure_ascii=False, indent=2).encode("utf-8"),
        )
        if srt_text:
            zf.writestr("media/partA/subtitles.srt", srt_text.encode("utf-8"))
        for arcname, data in audio_map.items():
            zf.writestr(arcname, data)

    return {
        "video_source": video_source_obj,
        "subtitles": subtitles,
        "duration_sec": duration_sec,
        "voice_engine": f"edge_tts ({part_a_voice})",
        "video_source_name": str((prefetched or {}).get("video_source") or "gradient_fallback"),
        "lightweight": True,
    }
