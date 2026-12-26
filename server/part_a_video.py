#!/usr/bin/env python3
"""OpenCELST Part A 纪录片视频自动合成管线（运行于洛杉矶 Linux VPS）。

核心能力：
  1. 固定微软 Neural 纪录片音色（无需声音克隆，跨卷声音 100% 统一）：
     - 默认男声：en-US-AndrewNeural（温暖沉稳，最接近参考视频）
     - 备选女声：en-US-AriaNeural（可通过环境变量 PARTA_VOICE=female 切换）
     - 也支持通过 PARTA_VOICE 直接指定其他微软 Neural 音色全名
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
import base64
import os
import random
import re
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Optional

import httpx

ASSETS_DIR = Path(__file__).resolve().parent / "assets"
DEFAULT_BGM_MP3 = ASSETS_DIR / "partA_bgm_default.mp3"

PARTA_VOICE_MALE = "en-US-AndrewNeural"
PARTA_VOICE_FEMALE = "en-US-AriaNeural"
PARTA_VOICES = {
    "male": PARTA_VOICE_MALE,
    "female": PARTA_VOICE_FEMALE,
}
DEFAULT_EDGE_VOICE = PARTA_VOICE_MALE
PARTA_VOICE_RATE = "-6%"
LOUDNORM_FILTER = "loudnorm=I=-11:TP=-1.0:LRA=7"

DOCUMENTARY_SEED_THEMES: list[tuple[str, list[str]]] = [
    ("urban morning park", ["city park morning", "people walking trees", "sunlight leaves", "bench pond", "jogging path"]),
    ("ocean coast conservation", ["ocean waves coast", "beach cleanup", "coral reef underwater", "seabirds sky", "lighthouse sunset"]),
    ("traditional tea culture", ["tea plantation hills", "pouring hot tea", "ceramic teapot", "bamboo garden", "calm morning mist"]),
    ("mountain forest wildlife", ["misty mountain forest", "river stones stream", "birds branch", "deer woods", "pine trees sunlight"]),
    ("city library reading", ["modern library interior", "bookshelves aisle", "student reading book", "notebook desk pen", "quiet study window"]),
    ("sustainable farm harvest", ["green farm field", "fresh vegetables basket", "sunrise greenhouse", "watering plants", "farmers market"]),
    ("bicycle green city", ["cycling bike lane", "electric tram city", "solar panels rooftop", "green street trees", "pedestrian bridge"]),
    ("pottery craft workshop", ["pottery wheel hands", "clay vase studio", "painting ceramics", "artisan tools table", "finished bowls shelf"]),
    ("autumn mountain hiking", ["autumn forest trail", "hikers mountain view", "golden leaves wind", "campfire dusk", "valley clouds"]),
    ("astronomy night sky", ["starry night sky", "milky way mountains", "telescope observatory", "moon clouds", "sunrise horizon"]),
    ("street food market", ["night market lanterns", "cooking wok steam", "fresh spices bowls", "smiling vendor stall", "bakery bread oven"]),
    ("rainy day cafe", ["raindrops cafe window", "coffee brewing pour", "umbrella wet street", "warm lamp book", "city reflection night"]),
    ("science laboratory", ["lab microscope close", "scientist glass tubes", "robot arm workshop", "circuit board soldering", "greenhouse sensor"]),
    ("classical music rehearsal", ["violin bow closeup", "piano keys hands", "orchestra stage lights", "sheet music stand", "guitar acoustic play"]),
    ("wetland bird sanctuary", ["wetland reeds water", "heron flying lake", "binoculars birdwatch", "wooden boardwalk marsh", "sunset lake reflection"]),
    ("bakery bread craft", ["kneading dough flour", "fresh bread oven", "croissants wooden tray", "wheat field wind", "morning cafe counter"]),
    ("bamboo weaving craft", ["bamboo forest sunlight", "weaving basket hands", "traditional courtyard", "wooden workshop tools", "handmade lantern"]),
    ("community garden", ["planting seedlings soil", "watering can flowers", "urban garden boxes", "volunteers smiling park", "ripe tomatoes vine"]),
    ("coastal fishing village", ["harbor fishing boats", "wooden pier morning", "mending fishing net", "seagulls harbor", "ocean horizon calm"]),
    ("historic architecture", ["old stone bridge", "courtyard roof tiles", "wooden doorway carving", "narrow alley lantern", "ancient tower sky"]),
]

STOPWORDS = {
    "the", "and", "for", "with", "that", "this", "from", "they", "them", "their",
    "there", "where", "when", "what", "which", "while", "into", "over", "after",
    "before", "about", "many", "some", "most", "more", "very", "just", "only",
    "also", "even", "still", "will", "would", "could", "should", "have", "been",
    "were", "does", "make", "made", "take", "takes", "each", "both", "than", "then",
    "like", "your", "ours", "here", "next", "time", "pass", "says", "said", "other",
}


def resolve_part_a_voice() -> str:
    raw = os.environ.get("PARTA_VOICE", "").strip()
    if not raw:
        return PARTA_VOICE_MALE
    lower = raw.lower()
    if lower in PARTA_VOICES:
        return PARTA_VOICES[lower]
    return raw


def active_voice_engine() -> str:
    return f"edge_tts ({resolve_part_a_voice()})"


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


async def _synth_edge_tts(sentence: str, out_mp3: Path, voice: str) -> None:
    import edge_tts

    proxy = os.environ.get("https_proxy") or os.environ.get("HTTPS_PROXY") or None
    await edge_tts.Communicate(sentence, voice, rate=PARTA_VOICE_RATE, proxy=proxy).save(str(out_mp3))


async def _synthesize_sentence(
    sentence: str,
    out_mp3: Path,
    voice: Optional[str] = None,
) -> str:
    target_voice = voice or resolve_part_a_voice()
    await _synth_edge_tts(sentence, out_mp3, target_voice)
    return target_voice


def _extract_keyframe_b64(src_path: Path, src_kind: str, out_jpg: Path) -> Optional[str]:
    """Extracts a lightweight 480px JPEG keyframe for optional Gemini visual grounding."""
    try:
        if src_kind == "video":
            cmd = [
                "ffmpeg", "-y", "-ss", "0.5", "-i", str(src_path),
                "-frames:v", "1", "-vf", "scale=480:-2", "-q:v", "7", str(out_jpg),
            ]
        elif src_kind == "image":
            cmd = [
                "ffmpeg", "-y", "-i", str(src_path),
                "-frames:v", "1", "-vf", "scale=480:-2", "-q:v", "7", str(out_jpg),
            ]
        else:
            return None
        subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=20)
        if out_jpg.exists() and out_jpg.stat().st_size > 500:
            return base64.b64encode(out_jpg.read_bytes()).decode("ascii")
    except Exception:
        return None
    return None


async def _fetch_coverr_meta(query: str, used: set[str], out_path: Path) -> Optional[dict]:
    key = os.environ.get("COVERR_API_KEY", "").strip()
    if not key:
        return None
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
                    params={"query": q, "urls": "true", "page_size": 12},
                    headers=headers,
                )
                r.raise_for_status()
                hits = list(r.json().get("hits", []))
                random.shuffle(hits)
                for hit in hits:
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
                        raw_tags = hit.get("tags") or []
                        tags = [str(t) for t in raw_tags if str(t).strip()][:8]
                        return {
                            "path": out_path,
                            "kind": "video",
                            "source": "coverr",
                            "title": str(hit.get("title") or q).strip(),
                            "description": str(hit.get("description") or "").strip(),
                            "tags": tags,
                            "query": q,
                        }
    except Exception:
        return None
    return None


async def _fetch_pexels_meta(query: str, used: set[str], out_path: Path) -> Optional[dict]:
    key = os.environ.get("PEXELS_API_KEY", "").strip()
    if not key:
        return None
    try:
        async with httpx.AsyncClient(timeout=20.0, follow_redirects=True) as client:
            r = await client.get(
                "https://api.pexels.com/videos/search",
                params={"query": query, "orientation": "landscape", "per_page": 10, "size": "medium", "page": random.randint(1, 2)},
                headers={"Authorization": key},
            )
            r.raise_for_status()
            videos = list(r.json().get("videos", []))
            random.shuffle(videos)
            for v in videos:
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
                if out_path.stat().st_size > 10_000:
                    slug = str(v.get("url") or "").rstrip("/").split("/")[-1].replace("-", " ")
                    return {
                        "path": out_path,
                        "kind": "video",
                        "source": "pexels",
                        "title": slug or query,
                        "description": slug,
                        "tags": [w for w in slug.split() if len(w) > 2][:6],
                        "query": query,
                    }
    except Exception:
        return None
    return None


async def _fetch_pixabay_meta(query: str, used: set[str], out_path: Path) -> Optional[dict]:
    key = os.environ.get("PIXABAY_API_KEY", "").strip()
    if not key:
        return None
    try:
        async with httpx.AsyncClient(timeout=20.0, follow_redirects=True) as client:
            r = await client.get(
                "https://pixabay.com/api/videos/",
                params={"key": key, "q": query, "per_page": 10, "safesearch": "true", "page": random.randint(1, 2)},
            )
            r.raise_for_status()
            hits = list(r.json().get("hits", []))
            random.shuffle(hits)
            for hit in hits:
                vids = hit.get("videos", {})
                cand = vids.get("medium") or vids.get("small") or vids.get("large") or {}
                link = cand.get("url", "")
                if not link or link in used:
                    continue
                used.add(link)
                vr = await client.get(link)
                vr.raise_for_status()
                out_path.write_bytes(vr.content)
                if out_path.stat().st_size > 10_000:
                    tags = [t.strip() for t in str(hit.get("tags") or "").split(",") if t.strip()][:8]
                    return {
                        "path": out_path,
                        "kind": "video",
                        "source": "pixabay",
                        "title": ", ".join(tags[:3]) or query,
                        "description": ", ".join(tags),
                        "tags": tags,
                        "query": query,
                    }
    except Exception:
        return None
    return None


async def _fetch_wikimedia_image_meta(query: str, used: set[str], out_path: Path) -> Optional[dict]:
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
                    "gsrlimit": 10,
                    "prop": "imageinfo",
                    "iiprop": "url|size|mime",
                    "iiurlwidth": 960,
                    "format": "json",
                },
            )
            r.raise_for_status()
            pages = list(r.json().get("query", {}).get("pages", {}).values())
            random.shuffle(pages)
            for page in pages:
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
                if out_path.stat().st_size > 8_000:
                    raw_title = str(page.get("title") or query).replace("File:", "")
                    clean_title = re.sub(r"\.[a-zA-Z0-9]+$", "", raw_title).replace("_", " ").strip()
                    return {
                        "path": out_path,
                        "kind": "image",
                        "source": "wikimedia_free",
                        "title": clean_title or query,
                        "description": clean_title,
                        "tags": [w for w in clean_title.split() if len(w) > 2][:6],
                        "query": query,
                    }
    except Exception:
        return None
    return None


async def _fetch_coverr(query: str, used: set[str], out_path: Path) -> bool:
    return (await _fetch_coverr_meta(query, used, out_path)) is not None


async def _fetch_pexels(query: str, used: set[str], out_path: Path) -> bool:
    return (await _fetch_pexels_meta(query, used, out_path)) is not None


async def _fetch_pixabay(query: str, used: set[str], out_path: Path) -> bool:
    return (await _fetch_pixabay_meta(query, used, out_path)) is not None


async def _fetch_wikimedia_image(query: str, used: set[str], out_path: Path) -> bool:
    return (await _fetch_wikimedia_image_meta(query, used, out_path)) is not None


async def prefetch_random_part_a_clips(out_dir: Path, clip_count: int = 5) -> dict:
    """Randomly picks a documentary visual theme and fetches 4~6 clips BEFORE script generation."""
    out_dir.mkdir(parents=True, exist_ok=True)
    theme_name, queries = random.choice(DOCUMENTARY_SEED_THEMES)
    picked_queries = list(queries)
    random.shuffle(picked_queries)
    picked_queries = picked_queries[: max(4, min(6, clip_count))]

    used: set[str] = set()
    clips: list[dict] = []
    sources_used: set[str] = set()
    keyframes_b64: list[str] = []

    for i, q in enumerate(picked_queries):
        cand_mp4 = out_dir / f"clip_{i}.mp4"
        cand_img = out_dir / f"clip_{i}.jpg"
        meta = await _fetch_coverr_meta(q, used, cand_mp4)
        if not meta:
            meta = await _fetch_pexels_meta(q, used, cand_mp4)
        if not meta:
            meta = await _fetch_pixabay_meta(q, used, cand_mp4)
        if not meta:
            meta = await _fetch_wikimedia_image_meta(q, used, cand_img)
        if meta:
            sources_used.add(meta["source"])
            kf = _extract_keyframe_b64(meta["path"], meta["kind"], out_dir / f"kf_{i}.jpg")
            if kf:
                keyframes_b64.append(kf)
            clips.append(meta)
        else:
            sources_used.add("gradient_fallback")
            clips.append({
                "path": None,
                "kind": "none",
                "source": "gradient_fallback",
                "title": q,
                "description": f"scenic {theme_name} scene: {q}",
                "tags": q.split(),
                "query": q,
            })

    return {
        "theme": theme_name,
        "clips": clips,
        "video_source": "+".join(sorted(sources_used)) or "gradient_fallback",
        "keyframes_b64": keyframes_b64[:4],
    }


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


async def build_part_a_video_from_clips(
    part_a_text: str,
    out_dir: Path,
    prefetched: dict,
) -> dict:
    """Assembles Part A 58~62s video & loud narration directly from prefetched random clips."""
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

    clips = prefetched.get("clips") or []
    voice_name = resolve_part_a_voice()
    voice_engine = f"edge_tts ({voice_name})"

    with tempfile.TemporaryDirectory(prefix="celst-partA-") as td:
        td_path = Path(td)
        sent_mp3s: list[Path] = []
        raw_durations: list[float] = []

        for i, sent in enumerate(sentences):
            sp = td_path / f"s{i}.mp3"
            await _synthesize_sentence(sent, sp, voice=voice_name)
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
                f"[0:a]{LOUDNORM_FILTER}[narr];"
                f"[1:a]volume=0.06,afade=t=in:st=0:d=1.2,afade=t=out:st={fade_out:.2f}:d=2.0[bgm];"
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
                    "-af", LOUDNORM_FILTER,
                    "-ar", "24000", "-ac", "1", "-b:a", "64k", str(out_audio),
                ],
                check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            )

        seg_mp4s: list[Path] = []
        for i, slot in enumerate(slots):
            raw_clip: Optional[Path] = None
            src_kind = "none"
            if clips:
                chosen = clips[i % len(clips)]
                if chosen.get("path") is not None:
                    raw_clip = Path(chosen["path"])
                    src_kind = str(chosen.get("kind") or "none")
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
        "video_source": str(prefetched.get("video_source") or "gradient_fallback"),
    }


async def build_part_a_video(
    part_a_text: str,
    out_dir: Path,
    scene_queries: Optional[list[str]] = None,
) -> dict:
    if not shutil.which("ffmpeg") or not shutil.which("ffprobe"):
        raise RuntimeError("ffmpeg / ffprobe not installed")

    sentences = split_sentences(part_a_text)
    if not sentences:
        raise ValueError("partA.text is empty")

    with tempfile.TemporaryDirectory(prefix="celst-fetch-") as fd:
        fd_path = Path(fd)
        used: set[str] = set()
        sources_used: set[str] = set()
        clips: list[dict] = []
        for i, sent in enumerate(sentences):
            q = (
                scene_queries[i].strip()
                if scene_queries and i < len(scene_queries) and str(scene_queries[i]).strip()
                else extract_scene_query(sent)
            )
            cand_mp4 = fd_path / f"raw{i}.mp4"
            cand_img = fd_path / f"raw{i}.jpg"
            meta = await _fetch_coverr_meta(q, used, cand_mp4)
            if not meta:
                meta = await _fetch_pexels_meta(q, used, cand_mp4)
            if not meta:
                meta = await _fetch_pixabay_meta(q, used, cand_mp4)
            if not meta:
                meta = await _fetch_wikimedia_image_meta(q, used, cand_img)
            if meta:
                sources_used.add(meta["source"])
                clips.append(meta)
            else:
                sources_used.add("gradient_fallback")
                clips.append({"path": None, "kind": "none", "source": "gradient_fallback", "query": q})
        prefetched = {
            "theme": "custom",
            "clips": clips,
            "video_source": "+".join(sorted(sources_used)) or "gradient_fallback",
            "keyframes_b64": [],
        }
        return await build_part_a_video_from_clips(part_a_text, out_dir, prefetched)
