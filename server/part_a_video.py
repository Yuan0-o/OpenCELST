#!/usr/bin/env python3
"""OpenCELST Part A 纪录片视频自动合成管线（运行于洛杉矶 Linux VPS）。

核心能力：
  1. 声音克隆 / 固定纪录片音色（每套卷声音一致）：
     - 优先：Fish Audio API（FISH_AUDIO_API_KEY），默认内联携带从参考视频提取的
       server/assets/partA_voice_ref.mp3（19s 纯净男声）+ partA_voice_ref.txt
     - 次选：OpenAI 兼容语音克隆端点（VOICE_CLONE_API_URL / VOICE_CLONE_API_KEY）
     - 零成本兜底：edge-tts 锁定美式温暖纪录片男声 en-US-AndrewNeural（rate=-6%）
  2. 精准锁定 58~62 秒 + 毫秒级零误差字幕：
     - 逐句合成并探测精确时长，自动平分句间画面留白（0.8~2.6s），超时轻微加速（<=1.15x）
     - 字幕在说话时显示、句间留白时消失，与参考视频完全一致
  3. 免费无版权横屏空镜抓取：
     - 首选：Coverr API（COVERR_API_KEY，Bearer 头，GET /videos?urls=true，下载后 PATCH stats/downloads）
     - 次选：Pexels Video API（PEXELS_API_KEY）
     - 备选：Pixabay Video API（PIXABAY_API_KEY）
     - 零 Key 兜底：Wikimedia Commons API 免费横屏高清实景图 + 平滑 Ken Burns 运镜
     - 最终离线渐变动画兜底（绝不崩溃）
  4. 统一输出 H.264 (AVC) + AAC + faststart MP4，100% 兼容 Web / Android / Windows
"""
import asyncio
import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Optional

import httpx

ASSETS_DIR = Path(__file__).resolve().parent / "assets"
VOICE_REF_MP3 = ASSETS_DIR / "partA_voice_ref.mp3"
VOICE_REF_TXT = ASSETS_DIR / "partA_voice_ref.txt"
DEFAULT_BGM_MP3 = ASSETS_DIR / "partA_bgm_default.mp3"

DEFAULT_EDGE_VOICE = "en-US-AndrewNeural"

STOPWORDS = {
    "the", "and", "for", "with", "that", "this", "from", "they", "them", "their",
    "there", "where", "when", "what", "which", "while", "into", "over", "after",
    "before", "about", "many", "some", "most", "more", "very", "just", "only",
    "also", "even", "still", "will", "would", "could", "should", "have", "been",
    "were", "does", "make", "made", "take", "takes", "each", "both", "than", "then",
    "like", "your", "ours", "here", "next", "time", "pass", "says", "said", "other",
}


def active_voice_engine() -> str:
    if os.environ.get("FISH_AUDIO_API_KEY", "").strip():
        return f"fish_audio ({os.environ.get('FISH_AUDIO_MODEL', 's1').strip() or 's1'})"
    if os.environ.get("VOICE_CLONE_API_URL", "").strip() and os.environ.get("VOICE_CLONE_API_KEY", "").strip():
        return "custom_voice_clone"
    return f"edge_tts ({DEFAULT_EDGE_VOICE})"


def active_video_source() -> str:
    sources = []
    if os.environ.get("COVERR_API_KEY", "").strip():
        sources.append("coverr")
    if os.environ.get("PEXELS_API_KEY", "").strip():
        sources.append("pexels")
    if os.environ.get("PIXABAY_API_KEY", "").strip():
        sources.append("pixabay")
    sources.append("wikimedia_free")
    return " -> ".join(sources)


def split_sentences(text: str) -> list[str]:
    cleaned = re.sub(r"\s+", " ", (text or "").strip())
    if not cleaned:
        return []
    raw = [s.strip() for s in re.split(r"(?<=[.!?])\s+", cleaned) if s.strip()]
    if not raw:
        return [cleaned]
    merged: list[str] = []
    for seg in raw:
        if merged and len(seg) < 18:
            merged[-1] = f"{merged[-1]} {seg}"
        elif merged and len(merged[-1]) < 18:
            merged[-1] = f"{merged[-1]} {seg}"
        else:
            merged.append(seg)
    return merged[:10]


def extract_scene_query(sentence: str, fallback: str = "nature park") -> str:
    words = re.findall(r"[a-zA-Z]{3,}", sentence.lower())
    picked: list[str] = []
    for w in words:
        if w in STOPWORDS or w in picked:
            continue
        picked.append(w)
        if len(picked) >= 3:
            break
    return " ".join(picked) if picked else fallback


def plan_timeline(
    durations: list[float],
    target_sec: float = 60.0,
    min_sec: float = 58.0,
    max_sec: float = 62.0,
) -> dict:
    if not durations:
        return {"speed": 1.0, "gap_sec": 1.5, "slots": [], "total_sec": 0.0}
    n = len(durations)
    raw_sum = sum(durations)
    max_speech = max(40.0, max_sec - n * 0.8)
    speed = min(1.15, raw_sum / max_speech) if raw_sum > max_speech else 1.0

    adj = [d / speed for d in durations]
    adj_sum = sum(adj)
    gap = max(0.8, min(2.6, (target_sec - adj_sum) / n))
    total = adj_sum + gap * n
    if total < min_sec:
        gap = min(3.8, (min_sec - adj_sum) / n)
    elif total > max_sec:
        gap = max(0.5, (max_sec - adj_sum) / n)

    slots: list[dict] = []
    cursor_ms = 0
    for d in adj:
        s_ms = int(round(d * 1000))
        g_ms = int(round(gap * 1000))
        slots.append({
            "speech_start_ms": cursor_ms,
            "speech_end_ms": cursor_ms + s_ms,
            "speech_sec": d,
            "gap_sec": gap,
            "slot_sec": d + gap,
        })
        cursor_ms += s_ms + g_ms

    return {"speed": speed, "gap_sec": gap, "slots": slots, "total_sec": cursor_ms / 1000.0}


def probe_duration(path: Path) -> float:
    out = subprocess.check_output(
        [
            "ffprobe", "-v", "error",
            "-show_entries", "format=duration",
            "-of", "default=noprint_wrappers=1:nokey=1",
            str(path),
        ],
        text=True,
        timeout=15,
    ).strip()
    return max(0.1, float(out))


async def _synth_fish_audio(sentence: str, out_mp3: Path) -> None:
    import msgpack

    api_key = os.environ["FISH_AUDIO_API_KEY"].strip()
    ref_id = os.environ.get("FISH_AUDIO_REFERENCE_ID", "").strip()
    model = os.environ.get("FISH_AUDIO_MODEL", "s1").strip() or "s1"

    body: dict = {"text": sentence, "format": "mp3", "mp3_bitrate": 64}
    if ref_id:
        body["reference_id"] = ref_id
    elif VOICE_REF_MP3.exists() and VOICE_REF_TXT.exists():
        body["references"] = [{
            "audio": VOICE_REF_MP3.read_bytes(),
            "text": VOICE_REF_TXT.read_text(encoding="utf-8").strip(),
        }]
    payload = msgpack.packb(body, use_bin_type=True)
    async with httpx.AsyncClient(timeout=60.0) as client:
        r = await client.post(
            "https://api.fish.audio/v1/tts",
            content=payload,
            headers={
                "Authorization": f"Bearer {api_key}",
                "Content-Type": "application/msgpack",
                "model": model,
            },
        )
        r.raise_for_status()
        out_mp3.write_bytes(r.content)


async def _synth_custom_clone(sentence: str, out_mp3: Path) -> None:
    url = os.environ["VOICE_CLONE_API_URL"].strip()
    api_key = os.environ["VOICE_CLONE_API_KEY"].strip()
    model = os.environ.get("VOICE_CLONE_MODEL", "FunAudioLLM/CosyVoice2-0.5B").strip()
    voice_id = os.environ.get("VOICE_CLONE_VOICE_ID", "").strip()
    payload: dict = {"model": model, "input": sentence, "response_format": "mp3"}
    if voice_id:
        payload["voice"] = voice_id
    async with httpx.AsyncClient(timeout=60.0) as client:
        r = await client.post(
            url,
            json=payload,
            headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
        )
        r.raise_for_status()
        out_mp3.write_bytes(r.content)


async def _synth_edge_tts(sentence: str, out_mp3: Path) -> None:
    import edge_tts

    proxy = os.environ.get("https_proxy") or os.environ.get("HTTPS_PROXY") or None
    await edge_tts.Communicate(sentence, DEFAULT_EDGE_VOICE, rate="-6%", proxy=proxy).save(str(out_mp3))


async def _synthesize_sentence(sentence: str, out_mp3: Path) -> str:
    if os.environ.get("FISH_AUDIO_API_KEY", "").strip():
        try:
            await _synth_fish_audio(sentence, out_mp3)
            if out_mp3.exists() and out_mp3.stat().st_size > 512:
                return "fish_audio"
        except Exception:
            pass
    if os.environ.get("VOICE_CLONE_API_URL", "").strip() and os.environ.get("VOICE_CLONE_API_KEY", "").strip():
        try:
            await _synth_custom_clone(sentence, out_mp3)
            if out_mp3.exists() and out_mp3.stat().st_size > 512:
                return "custom_voice_clone"
        except Exception:
            pass
    await _synth_edge_tts(sentence, out_mp3)
    return DEFAULT_EDGE_VOICE


async def _fetch_coverr(query: str, used: set[str], out_path: Path) -> bool:
    """Fetches landscape stock video from Coverr API (Bearer auth) and pings stats/downloads."""
    key = os.environ.get("COVERR_API_KEY", "").strip()
    if not key:
        return False
    headers = {"Authorization": f"Bearer {key}"}
    queries = [query.strip()]
    first_word = query.strip().split()[0] if query.strip() else ""
    if first_word and first_word != query.strip():
        queries.append(first_word)

    try:
        async with httpx.AsyncClient(timeout=20.0, follow_redirects=True) as client:
            for q in queries:
                r = await client.get(
                    "https://api.coverr.co/videos",
                    params={"query": q, "urls": "true", "page_size": 8},
                    headers=headers,
                )
                r.raise_for_status()
                for hit in r.json().get("hits", []):
                    if hit.get("is_vertical") is True:
                        continue
                    vid_id = str(hit.get("id", "")).strip()
                    urls = hit.get("urls") or {}
                    link = urls.get("mp4") or urls.get("mp4_download") or urls.get("mp4_preview") or ""
                    dedup_key = f"coverr:{vid_id}" if vid_id else link
                    if not link or dedup_key in used or link in used:
                        continue
                    used.add(dedup_key)
                    used.add(link)
                    vr = await client.get(link)
                    vr.raise_for_status()
                    out_path.write_bytes(vr.content)
                    if out_path.stat().st_size > 10_000:
                        if vid_id:
                            try:
                                await client.patch(
                                    f"https://api.coverr.co/videos/{vid_id}/stats/downloads",
                                    headers=headers,
                                )
                            except Exception:
                                pass
                        return True
    except Exception:
        return False
    return False


async def _fetch_pexels(query: str, used: set[str], out_path: Path) -> bool:
    key = os.environ.get("PEXELS_API_KEY", "").strip()
    if not key:
        return False
    try:
        async with httpx.AsyncClient(timeout=20.0, follow_redirects=True) as client:
            r = await client.get(
                "https://api.pexels.com/videos/search",
                params={"query": query, "orientation": "landscape", "per_page": 6, "size": "medium"},
                headers={"Authorization": key},
            )
            r.raise_for_status()
            for v in r.json().get("videos", []):
                files = [
                    f for f in v.get("video_files", [])
                    if f.get("file_type") == "video/mp4" and (f.get("width") or 0) >= 640
                ]
                files.sort(key=lambda f: abs((f.get("height") or 720) - 540))
                if not files:
                    continue
                link = files[0].get("link", "")
                if not link or link in used:
                    continue
                used.add(link)
                vr = await client.get(link)
                vr.raise_for_status()
                out_path.write_bytes(vr.content)
                return out_path.stat().st_size > 10_000
    except Exception:
        return False
    return False


async def _fetch_pixabay(query: str, used: set[str], out_path: Path) -> bool:
    key = os.environ.get("PIXABAY_API_KEY", "").strip()
    if not key:
        return False
    try:
        async with httpx.AsyncClient(timeout=20.0, follow_redirects=True) as client:
            r = await client.get(
                "https://pixabay.com/api/videos/",
                params={"key": key, "q": query, "per_page": 6, "safesearch": "true"},
            )
            r.raise_for_status()
            for hit in r.json().get("hits", []):
                vids = hit.get("videos", {})
                cand = vids.get("medium") or vids.get("small") or vids.get("large") or {}
                link = cand.get("url", "")
                if not link or link in used:
                    continue
                used.add(link)
                vr = await client.get(link)
                vr.raise_for_status()
                out_path.write_bytes(vr.content)
                return out_path.stat().st_size > 10_000
    except Exception:
        return False
    return False


async def _fetch_wikimedia_image(query: str, used: set[str], out_path: Path) -> bool:
    headers = {"User-Agent": "OpenCELST/1.0 (https://opencelst.cv)"}
    try:
        async with httpx.AsyncClient(timeout=18.0, follow_redirects=True, headers=headers) as client:
            r = await client.get(
                "https://commons.wikimedia.org/w/api.php",
                params={
                    "action": "query",
                    "generator": "search",
                    "gsrsearch": f"{query} filetype:bitmap",
                    "gsrnamespace": 6,
                    "gsrlimit": 6,
                    "prop": "imageinfo",
                    "iiprop": "url|size|mime",
                    "iiurlwidth": 960,
                    "format": "json",
                },
            )
            r.raise_for_status()
            pages = r.json().get("query", {}).get("pages", {})
            for page in pages.values():
                infos = page.get("imageinfo", [])
                if not infos:
                    continue
                info = infos[0]
                w, h = info.get("width", 0), info.get("height", 0)
                if w < 640 or h < 360 or w < h:
                    continue
                url = info.get("thumburl") or info.get("url", "")
                if not url or url in used:
                    continue
                used.add(url)
                ir = await client.get(url)
                ir.raise_for_status()
                out_path.write_bytes(ir.content)
                return out_path.stat().st_size > 8_000
    except Exception:
        return False
    return False


def _render_segment(
    src_path: Optional[Path],
    src_kind: str,
    slot_sec: float,
    out_mp4: Path,
    width: int,
    height: int,
    idx: int,
) -> None:
    fps = 24
    frames = max(24, int(round(slot_sec * fps)))
    if src_path and src_kind == "video":
        vf = (
            f"scale={width}:{height}:force_original_aspect_ratio=increase,"
            f"crop={width}:{height},fps={fps},format=yuv420p"
        )
        cmd = [
            "ffmpeg", "-y", "-stream_loop", "-1", "-i", str(src_path),
            "-t", f"{slot_sec:.3f}", "-vf", vf, "-an",
            "-c:v", "libx264", "-preset", "veryfast", "-crf", "24",
            "-pix_fmt", "yuv420p", str(out_mp4),
        ]
    elif src_path and src_kind == "image":
        vf = (
            f"scale={width * 2}:{height * 2}:force_original_aspect_ratio=increase,"
            f"crop={width * 2}:{height * 2},"
            f"zoompan=z='min(zoom+0.0005,1.08)':d={frames}:x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':s={width}x{height}:fps={fps},"
            f"format=yuv420p"
        )
        cmd = [
            "ffmpeg", "-y", "-loop", "1", "-i", str(src_path),
            "-t", f"{slot_sec:.3f}", "-vf", vf, "-an",
            "-c:v", "libx264", "-preset", "veryfast", "-crf", "24",
            "-pix_fmt", "yuv420p", str(out_mp4),
        ]
    else:
        palette = ["0x133c72", "0x1a508b", "0x1f639e", "0x144552", "0x1b4d3e", "0x244675"]
        bg = palette[idx % len(palette)]
        cmd = [
            "ffmpeg", "-y", "-f", "lavfi",
            "-i", f"color=c={bg}:s={width}x{height}:r={fps}",
            "-t", f"{slot_sec:.3f}", "-an",
            "-c:v", "libx264", "-preset", "veryfast", "-crf", "26",
            "-pix_fmt", "yuv420p", str(out_mp4),
        ]
    subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=90)


async def build_part_a_video(
    part_a_text: str,
    out_dir: Path,
    scene_queries: Optional[list[str]] = None,
) -> dict:
    if not shutil.which("ffmpeg") or not shutil.which("ffprobe"):
        raise RuntimeError("ffmpeg / ffprobe not installed")

    out_dir.mkdir(parents=True, exist_ok=True)
    out_audio = out_dir / "partA.mp3"
    out_video = out_dir / "partA.mp4"

    sentences = split_sentences(part_a_text)
    if not sentences:
        raise ValueError("partA.text is empty")

    height = 720 if int(os.environ.get("PARTA_VIDEO_HEIGHT", "540")) >= 720 else 540
    width = 1280 if height == 720 else 960
    bgm_enabled = os.environ.get("PARTA_BGM_ENABLED", "1").strip() != "0"

    used: set[str] = set()
    sources_used: set[str] = set()
    voice_engine = DEFAULT_EDGE_VOICE

    with tempfile.TemporaryDirectory(prefix="celst-partA-") as td:
        td_path = Path(td)
        sent_mp3s: list[Path] = []
        raw_durations: list[float] = []

        for i, sent in enumerate(sentences):
            sp = td_path / f"s{i}.mp3"
            voice_engine = await _synthesize_sentence(sent, sp)
            sent_mp3s.append(sp)
            raw_durations.append(probe_duration(sp))

        plan = plan_timeline(raw_durations)
        speed = plan["speed"]
        slots = plan["slots"]
        total_sec = plan["total_sec"]
        subtitles = [
            {
                "startMs": slot["speech_start_ms"],
                "endMs": slot["speech_end_ms"],
                "text": sentences[i],
            }
            for i, slot in enumerate(slots)
        ]

        audio_parts: list[Path] = []
        for i, (s_mp3, slot) in enumerate(zip(sent_mp3s, slots)):
            adj_wav = td_path / f"adj{i}.wav"
            af = f"atempo={speed:.4f}" if abs(speed - 1.0) > 0.01 else "anull"
            subprocess.run(
                ["ffmpeg", "-y", "-i", str(s_mp3), "-af", af, "-ar", "24000", "-ac", "1", str(adj_wav)],
                check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            )
            gap_wav = td_path / f"gap{i}.wav"
            subprocess.run(
                ["ffmpeg", "-y", "-f", "lavfi", "-i", "anullsrc=r=24000:cl=mono", "-t", f"{slot['gap_sec']:.3f}", str(gap_wav)],
                check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            )
            audio_parts.extend([adj_wav, gap_wav])

        a_list = td_path / "a_list.txt"
        a_list.write_text("\n".join(f"file '{p}'" for p in audio_parts), encoding="utf-8")
        narr_wav = td_path / "narr.wav"
        subprocess.run(
            ["ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", str(a_list), "-c", "copy", str(narr_wav)],
            check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )

        if bgm_enabled and DEFAULT_BGM_MP3.exists():
            fade_out = max(1.0, total_sec - 2.2)
            fc = (
                f"[0:a]loudnorm=I=-16:TP=-1.5:LRA=11[narr];"
                f"[1:a]volume=0.075,afade=t=in:st=0:d=1.2,afade=t=out:st={fade_out:.2f}:d=2.0[bgm];"
                f"[narr][bgm]amix=inputs=2:duration=first:dropout_transition=2[out]"
            )
            subprocess.run(
                [
                    "ffmpeg", "-y", "-i", str(narr_wav), "-stream_loop", "-1", "-i", str(DEFAULT_BGM_MP3),
                    "-filter_complex", fc, "-map", "[out]",
                    "-t", f"{total_sec:.3f}", "-ar", "24000", "-ac", "1", "-b:a", "64k", str(out_audio),
                ],
                check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            )
        else:
            subprocess.run(
                [
                    "ffmpeg", "-y", "-i", str(narr_wav),
                    "-af", "loudnorm=I=-16:TP=-1.5:LRA=11",
                    "-ar", "24000", "-ac", "1", "-b:a", "64k", str(out_audio),
                ],
                check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            )

        seg_mp4s: list[Path] = []
        for i, (sent, slot) in enumerate(zip(sentences, slots)):
            q = (
                scene_queries[i].strip()
                if scene_queries and i < len(scene_queries) and str(scene_queries[i]).strip()
                else extract_scene_query(sent)
            )
            raw_clip: Optional[Path] = None
            src_kind = "none"
            cand_mp4 = td_path / f"raw{i}.mp4"
            cand_img = td_path / f"raw{i}.jpg"
            if await _fetch_coverr(q, used, cand_mp4):
                raw_clip, src_kind = cand_mp4, "video"
                sources_used.add("coverr")
            elif await _fetch_pexels(q, used, cand_mp4):
                raw_clip, src_kind = cand_mp4, "video"
                sources_used.add("pexels")
            elif await _fetch_pixabay(q, used, cand_mp4):
                raw_clip, src_kind = cand_mp4, "video"
                sources_used.add("pixabay")
            elif await _fetch_wikimedia_image(q, used, cand_img):
                raw_clip, src_kind = cand_img, "image"
                sources_used.add("wikimedia_free")
            else:
                sources_used.add("gradient_fallback")

            seg_mp4 = td_path / f"seg{i}.mp4"
            await asyncio.to_thread(_render_segment, raw_clip, src_kind, slot["slot_sec"], seg_mp4, width, height, i)
            seg_mp4s.append(seg_mp4)

        v_list = td_path / "v_list.txt"
        v_list.write_text("\n".join(f"file '{p}'" for p in seg_mp4s), encoding="utf-8")
        silent_mp4 = td_path / "silent.mp4"
        subprocess.run(
            ["ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", str(v_list), "-c", "copy", str(silent_mp4)],
            check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )

        subprocess.run(
            [
                "ffmpeg", "-y", "-i", str(silent_mp4), "-i", str(out_audio),
                "-c:v", "copy", "-c:a", "aac", "-b:a", "64k",
                "-shortest", "-movflags", "+faststart", str(out_video),
            ],
            check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )

    final_dur = probe_duration(out_video)
    return {
        "audio_path": str(out_audio),
        "video_path": str(out_video),
        "subtitles": subtitles,
        "duration_sec": round(final_dur, 2),
        "voice_engine": voice_engine,
        "video_source": "+".join(sorted(sources_used)),
    }
