#!/usr/bin/env python3
"""OpenCELST Part A 音频旁白合成与无版权素材直链播放列表管线（运行于洛杉矶 Linux VPS）。

零 VPS 视频存储设计：
  - 绝不下载、转码、落盘或分发任何平台视频文件（.mp4 / .jpg）。
  - 仅调用 Coverr / Pixabay / Wikimedia API 获取直链 URL 元数据，
    写入 manifest.json 的 partA.videoSource（mode: clip_playlist），
    由客户端直接从原平台 CDN 流式播放并循环对齐时间槽。
  - VPS 仅负责轻量级 edge-tts 纯音频合成（58~62s partA.mp3，约 480 KB）
    以及毫秒级零误差字幕时间轴规划。
"""
import os
import random
import re
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Optional

try:
    import httpx
except ImportError:  # pragma: no cover - 仅用于无依赖环境静态检查与纯单测
    httpx = None  # type: ignore[assignment]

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


async def _fetch_coverr_meta(
    query: str,
    used: set[str],
    out_path: Optional[Path] = None,  # 兼容旧签名，绝不写文件
) -> Optional[dict]:
    del out_path
    key = os.environ.get("COVERR_API_KEY", "").strip()
    if not key or httpx is None:
        return None
    headers = {"Authorization": f"Bearer {key}"}
    queries = [query.strip()]
    first_word = query.strip().split()[0] if query.strip() else ""
    if first_word and first_word != query.strip():
        queries.append(first_word)

    try:
        async with httpx.AsyncClient(timeout=15.0, follow_redirects=True) as client:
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
                    link = urls.get("mp4") or urls.get("mp4_preview") or urls.get("mp4_download") or ""
                    fallback_link = urls.get("mp4_preview") if urls.get("mp4") and urls.get("mp4_preview") != urls.get("mp4") else None
                    poster_url = str(hit.get("thumbnail") or hit.get("poster") or "").strip() or None
                    dedup_key = f"coverr:{vid_id}" if vid_id else link
                    if not link or dedup_key in used or link in used:
                        continue
                    used.add(dedup_key)
                    used.add(link)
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
                        "url": link,
                        "fallback_url": fallback_link,
                        "poster_url": poster_url,
                        "kind": "video",
                        "source": "coverr",
                        "asset_id": vid_id or None,
                        "title": str(hit.get("title") or q).strip(),
                        "description": str(hit.get("description") or "").strip(),
                        "tags": tags,
                        "query": q,
                    }
    except Exception:
        return None
    return None


async def _fetch_pixabay_meta(
    query: str,
    used: set[str],
    out_path: Optional[Path] = None,  # 兼容旧签名，绝不写文件
) -> Optional[dict]:
    del out_path
    key = os.environ.get("PIXABAY_API_KEY", "").strip()
    if not key or httpx is None:
        return None
    try:
        async with httpx.AsyncClient(timeout=15.0, follow_redirects=True) as client:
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
                alt = vids.get("small") if vids.get("medium") and vids.get("small") != vids.get("medium") else None
                link = str(cand.get("url") or "").strip()
                fallback_link = str((alt or {}).get("url") or "").strip() or None
                poster_url = str(cand.get("thumbnail") or "").strip() or None
                if not link or link in used:
                    continue
                used.add(link)
                tags = [t.strip() for t in str(hit.get("tags") or "").split(",") if t.strip()][:8]
                return {
                    "url": link,
                    "fallback_url": fallback_link,
                    "poster_url": poster_url,
                    "kind": "video",
                    "source": "pixabay",
                    "asset_id": str(hit.get("id") or "").strip() or None,
                    "title": ", ".join(tags[:3]) or query,
                    "description": ", ".join(tags),
                    "tags": tags,
                    "query": query,
                }
    except Exception:
        return None
    return None


async def _fetch_wikimedia_image_meta(
    query: str,
    used: set[str],
    out_path: Optional[Path] = None,  # 兼容旧签名，绝不写文件
) -> Optional[dict]:
    del out_path
    if httpx is None:
        return None
    headers = {"User-Agent": "OpenCELST/0.0.1 (https://opencelst.cv)"}
    try:
        async with httpx.AsyncClient(timeout=15.0, follow_redirects=True, headers=headers) as client:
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
                url = str(info.get("thumburl") or info.get("url") or "").strip()
                fallback_url = str(info.get("url") or "").strip() or None
                if fallback_url == url:
                    fallback_url = None
                if not url or url in used:
                    continue
                used.add(url)
                raw_title = str(page.get("title") or query).replace("File:", "")
                clean_title = re.sub(r"\.[a-zA-Z0-9]+$", "", raw_title).replace("_", " ").strip()
                return {
                    "url": url,
                    "fallback_url": fallback_url,
                    "poster_url": url,
                    "kind": "image",
                    "source": "wikimedia",
                    "asset_id": str(page.get("pageid") or "").strip() or None,
                    "title": clean_title or query,
                    "description": clean_title,
                    "tags": [w for w in clean_title.split() if len(w) > 2][:6],
                    "query": query,
                }
    except Exception:
        return None
    return None


async def prefetch_random_part_a_clips(
    out_dir: Optional[Path] = None,
    clip_count: int = 5,
) -> dict:
    """随机选择纪录片视觉主题，仅抓取 4~6 条素材直链元数据（绝不在 VPS 下载任何视频或图片）。"""
    del out_dir  # 保持参数兼容，但不再写入磁盘
    theme_name, queries = random.choice(DOCUMENTARY_SEED_THEMES)
    picked_queries = list(queries)
    random.shuffle(picked_queries)
    picked_queries = picked_queries[: max(4, min(6, clip_count))]

    used: set[str] = set()
    clips: list[dict] = []
    sources_used: set[str] = set()

    for q in picked_queries:
        meta = await _fetch_coverr_meta(q, used)
        if not meta:
            meta = await _fetch_pixabay_meta(q, used)
        if not meta:
            meta = await _fetch_wikimedia_image_meta(q, used)
        if meta:
            sources_used.add(meta["source"])
            clips.append(meta)
        else:
            sources_used.add("gradient_fallback")
            clips.append({
                "url": "",
                "fallback_url": None,
                "poster_url": None,
                "kind": "none",
                "source": "gradient_fallback",
                "asset_id": None,
                "title": q,
                "description": f"scenic {theme_name} scene: {q}",
                "tags": q.split(),
                "query": q,
            })

    return {
        "theme": theme_name,
        "clips": clips,
        "video_source": "+".join(sorted(sources_used)) or "gradient_fallback",
        "keyframes_b64": [],
    }


def assemble_clip_playlist_source(slots: list[dict], clips: list[dict], total_sec: float) -> dict:
    """根据时间槽与直链素材元数据拼装客户端统一的 partA.videoSource 对象。"""
    valid_clips = [c for c in (clips or []) if str(c.get("url") or "").strip()]
    playlist_clips: list[dict] = []
    providers_used: set[str] = set()

    for i, slot in enumerate(slots):
        start_ms = int(slot["speech_start_ms"])
        end_ms = start_ms + int(round(float(slot["slot_sec"]) * 1000))
        if valid_clips:
            chosen = valid_clips[i % len(valid_clips)]
            provider = str(chosen.get("source") or "coverr")
            providers_used.add(provider)
            entry: dict = {
                "url": str(chosen["url"]).strip(),
                "kind": str(chosen.get("kind") or "video"),
                "startMs": start_ms,
                "endMs": end_ms,
                "provider": provider,
            }
            if chosen.get("fallback_url"):
                entry["fallbackUrl"] = str(chosen["fallback_url"]).strip()
            if chosen.get("poster_url"):
                entry["posterUrl"] = str(chosen["poster_url"]).strip()
            if chosen.get("asset_id"):
                entry["assetId"] = str(chosen["asset_id"]).strip()
            if chosen.get("title"):
                entry["title"] = str(chosen["title"]).strip()
            playlist_clips.append(entry)

    primary_provider = next(iter(providers_used)) if len(providers_used) == 1 else "stock_playlist"
    if not playlist_clips:
        primary_provider = "stock_playlist"

    return {
        "provider": primary_provider,
        "mode": "clip_playlist",
        "hasAudioTrack": False,
        "durationMs": int(round(total_sec * 1000)),
        "clips": playlist_clips,
    }


async def build_part_a_audio_and_playlist(
    part_a_text: str,
    out_dir: Path,
    prefetched: dict,
) -> dict:
    """仅合成 58~62s Part A 纯音频 (partA.mp3) 并产出 Coverr 等素材直链播放列表，零 .mp4 产出。"""
    if not shutil.which("ffmpeg") or not shutil.which("ffprobe"):
        raise RuntimeError("ffmpeg / ffprobe not installed")

    out_dir.mkdir(parents=True, exist_ok=True)
    out_audio = out_dir / "partA.mp3"

    sentences = split_sentences(part_a_text)
    if not sentences:
        raise ValueError("partA.text is empty")

    bgm_enabled = os.environ.get("PARTA_BGM_ENABLED", "1").strip() != "0"
    clips = prefetched.get("clips") or []
    voice_name = resolve_part_a_voice()
    voice_engine = f"edge_tts ({voice_name})"

    with tempfile.TemporaryDirectory(prefix="celst-partA-audio-") as td:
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

    final_dur = probe_duration(out_audio)
    video_source_obj = assemble_clip_playlist_source(slots, clips, final_dur)
    return {
        "audio_path": str(out_audio),
        "subtitles": subtitles,
        "video_source": video_source_obj,
        "duration_sec": round(final_dur, 2),
        "voice_engine": voice_engine,
        "video_source_name": str(prefetched.get("video_source") or "gradient_fallback"),
    }


# 兼容旧函数名（绝不再产出 .mp4）
async def build_part_a_video_from_clips(
    part_a_text: str,
    out_dir: Path,
    prefetched: dict,
) -> dict:
    return await build_part_a_audio_and_playlist(part_a_text, out_dir, prefetched)


async def build_part_a_video(
    part_a_text: str,
    out_dir: Path,
    scene_queries: Optional[list[str]] = None,
) -> dict:
    sentences = split_sentences(part_a_text)
    if not sentences:
        raise ValueError("partA.text is empty")

    used: set[str] = set()
    sources_used: set[str] = set()
    clips: list[dict] = []
    for i, sent in enumerate(sentences):
        q = (
            scene_queries[i].strip()
            if scene_queries and i < len(scene_queries) and str(scene_queries[i]).strip()
            else extract_scene_query(sent)
        )
        meta = await _fetch_coverr_meta(q, used)
        if not meta:
            meta = await _fetch_pixabay_meta(q, used)
        if not meta:
            meta = await _fetch_wikimedia_image_meta(q, used)
        if meta:
            sources_used.add(meta["source"])
            clips.append(meta)
        else:
            sources_used.add("gradient_fallback")
            clips.append({"url": "", "kind": "none", "source": "gradient_fallback", "query": q})

    prefetched = {
        "theme": "custom",
        "clips": clips,
        "video_source": "+".join(sorted(sources_used)) or "gradient_fallback",
        "keyframes_b64": [],
    }
    return await build_part_a_audio_and_playlist(part_a_text, out_dir, prefetched)
