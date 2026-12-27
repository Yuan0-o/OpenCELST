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
import asyncio
import os
import random
import re
import shutil
import signal
import subprocess
import tempfile
import time
from pathlib import Path
from typing import Any, Callable, Mapping, Optional, Sequence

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

DEFAULT_COVERR_COOLDOWN_SEC = 300.0
_COVERR_KEY_INDEXED_RE = re.compile(r"^COVERR_API_KEY_(\d+)$")
_COVERR_RATE_LIMIT_PATTERNS = (
    "rate limit",
    "rate_limit",
    "ratelimit",
    "too many requests",
    "quota",
    "limit exceeded",
)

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


def _normalize_coverr_key(raw: str) -> str:
    token = str(raw or "").strip()
    if token.lower().startswith("bearer "):
        token = token[7:].strip()
    return token


def resolve_coverr_keys(env: Optional[Mapping[str, str]] = None) -> list[str]:
    """按顺序收集并去重所有 Coverr API Key。

    收集顺序：
      1. COVERR_API_KEY
      2. COVERR_API_KEY_2, COVERR_API_KEY_3, ...（按数字下标升序）
      3. COVERR_API_KEYS（支持逗号、分号、空白分隔）
    """
    source = os.environ if env is None else env
    candidates: list[str] = []

    primary = _normalize_coverr_key(str(source.get("COVERR_API_KEY", "") or ""))
    if primary:
        candidates.append(primary)

    indexed: list[tuple[int, str]] = []
    for k, v in source.items():
        m = _COVERR_KEY_INDEXED_RE.match(str(k))
        if m:
            val = _normalize_coverr_key(str(v or ""))
            if val:
                indexed.append((int(m.group(1)), val))
    indexed.sort(key=lambda item: item[0])
    candidates.extend(val for _, val in indexed)

    multi_raw = str(source.get("COVERR_API_KEYS", "") or "").strip()
    if multi_raw:
        for segment in re.split(r"[,;\r\n]+", multi_raw):
            parts = segment.split()
            idx = 0
            while idx < len(parts):
                if parts[idx].lower() == "bearer" and idx + 1 < len(parts):
                    token = _normalize_coverr_key(parts[idx + 1])
                    idx += 2
                else:
                    token = _normalize_coverr_key(parts[idx])
                    idx += 1
                if token:
                    candidates.append(token)

    deduped: list[str] = []
    seen: set[str] = set()
    for key in candidates:
        if key not in seen:
            seen.add(key)
            deduped.append(key)
    return deduped


class CoverrKeyRotator:
    """Coverr 多 Key 轮询与限流/鉴权失败冷却器。"""

    def __init__(self, cooldown_sec: float = DEFAULT_COVERR_COOLDOWN_SEC) -> None:
        self.cooldown_sec = cooldown_sec
        self._cursor = 0
        self._cooldown_until: dict[str, float] = {}

    def reset(self) -> None:
        self._cursor = 0
        self._cooldown_until.clear()

    def mark_cooldown(
        self,
        api_key: str,
        *,
        cooldown_sec: Optional[float] = None,
        now: Optional[float] = None,
    ) -> None:
        key = _normalize_coverr_key(api_key)
        if not key:
            return
        current = time.monotonic() if now is None else now
        dur = self.cooldown_sec if cooldown_sec is None else max(1.0, float(cooldown_sec))
        self._cooldown_until[key] = current + dur

    def is_cooling_down(self, api_key: str, *, now: Optional[float] = None) -> bool:
        key = _normalize_coverr_key(api_key)
        if not key:
            return False
        until = self._cooldown_until.get(key)
        if until is None:
            return False
        current = time.monotonic() if now is None else now
        return current < until

    def ordered_keys(self, keys: Sequence[str], *, now: Optional[float] = None) -> list[str]:
        if not keys:
            return []
        current = time.monotonic() if now is None else now
        active = [k for k in keys if self._cooldown_until.get(k, -1.0) <= current]
        if not active:
            return []
        start = self._cursor % len(active)
        rotated = active[start:] + active[:start]
        self._cursor = (self._cursor + 1) % max(len(keys), 1)
        return rotated


_DEFAULT_COVERR_ROTATOR = CoverrKeyRotator()


def reset_coverr_rotator() -> None:
    """重置全局 Coverr 轮询与冷却状态（主要供单元测试使用）。"""
    _DEFAULT_COVERR_ROTATOR.reset()


def _is_coverr_rate_limit(status_code: int, response: Any) -> bool:
    if status_code == 429:
        return True
    if status_code < 400:
        return False
    body_text = str(getattr(response, "text", "") or "").lower()
    return any(pat in body_text for pat in _COVERR_RATE_LIMIT_PATTERNS)


def _parse_retry_after_sec(response: Any) -> Optional[float]:
    headers = getattr(response, "headers", None)
    if not headers:
        return None
    raw_val: Any = None
    try:
        items = headers.items()
    except Exception:
        return None
    for k, v in items:
        if str(k).lower() == "retry-after":
            raw_val = v
            break
    if raw_val is None:
        return None
    try:
        sec = float(str(raw_val).strip())
    except (TypeError, ValueError):
        return None
    if sec <= 0:
        return None
    return min(max(sec, 1.0), 3600.0)


def active_video_source() -> str:
    sources = []
    coverr_keys = resolve_coverr_keys()
    if coverr_keys:
        sources.append("coverr" if len(coverr_keys) == 1 else f"coverr x{len(coverr_keys)}")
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


def _signal_process_group(proc: asyncio.subprocess.Process, sig: int) -> None:
    if proc.returncode is not None:
        return
    try:
        if os.name == "posix":
            os.killpg(proc.pid, sig)
        elif sig == signal.SIGTERM:
            proc.terminate()
        else:
            proc.kill()
    except ProcessLookupError:
        pass
    except PermissionError:
        try:
            if sig == signal.SIGTERM:
                proc.terminate()
            else:
                proc.kill()
        except ProcessLookupError:
            pass


async def _terminate_subprocess(proc: asyncio.subprocess.Process) -> None:
    if proc.returncode is not None:
        return
    _signal_process_group(proc, signal.SIGTERM)
    try:
        await asyncio.wait_for(asyncio.shield(proc.wait()), timeout=1.5)
    except asyncio.TimeoutError:
        _signal_process_group(proc, signal.SIGKILL)
        try:
            await asyncio.wait_for(asyncio.shield(proc.wait()), timeout=2.0)
        except BaseException:
            _signal_process_group(proc, signal.SIGKILL)
    except asyncio.CancelledError:
        _signal_process_group(proc, signal.SIGKILL)
        try:
            await proc.wait()
        except BaseException:
            pass
    finally:
        if proc.returncode is None:
            _signal_process_group(proc, signal.SIGKILL)


async def _run_subprocess_async(
    cmd: Sequence[str],
    *,
    timeout: Optional[float] = None,
    capture_output: bool = False,
    env: Optional[Mapping[str, str]] = None,
) -> tuple[int, bytes, bytes]:
    proc = await asyncio.create_subprocess_exec(
        *cmd,
        stdout=asyncio.subprocess.PIPE if capture_output else asyncio.subprocess.DEVNULL,
        stderr=asyncio.subprocess.PIPE if capture_output else asyncio.subprocess.DEVNULL,
        start_new_session=(os.name == "posix"),
        env=dict(env) if env is not None else None,
    )
    try:
        coro = proc.communicate()
        stdout, stderr = (
            await asyncio.wait_for(coro, timeout=timeout)
            if timeout is not None
            else await coro
        )
    except BaseException:
        await _terminate_subprocess(proc)
        raise
    return int(proc.returncode or 0), stdout or b"", stderr or b""


async def _run_subprocess_streaming_async(
    cmd: Sequence[str],
    *,
    on_stdout_line: Optional[Callable[[str], None]] = None,
    timeout: Optional[float] = None,
    env: Optional[Mapping[str, str]] = None,
) -> tuple[int, bytes, bytes]:
    proc = await asyncio.create_subprocess_exec(
        *cmd,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        start_new_session=(os.name == "posix"),
        env=dict(env) if env is not None else None,
    )
    stdout_chunks: list[bytes] = []
    stderr_chunks: list[bytes] = []

    async def _pump_stdout() -> None:
        if proc.stdout is None:
            return
        while True:
            line = await proc.stdout.readline()
            if not line:
                break
            stdout_chunks.append(line)
            if on_stdout_line is not None:
                try:
                    on_stdout_line(line.decode("utf-8", "replace").rstrip("\r\n"))
                except asyncio.CancelledError:
                    raise
                except Exception:
                    pass

    async def _pump_stderr() -> None:
        if proc.stderr is None:
            return
        while True:
            chunk = await proc.stderr.read(4096)
            if not chunk:
                break
            stderr_chunks.append(chunk)

    async def _drive() -> int:
        await asyncio.gather(_pump_stdout(), _pump_stderr())
        return int(await proc.wait())

    try:
        rc = (
            await asyncio.wait_for(_drive(), timeout=timeout)
            if timeout is not None
            else await _drive()
        )
    except BaseException:
        await _terminate_subprocess(proc)
        raise
    return rc, b"".join(stdout_chunks), b"".join(stderr_chunks)


async def _probe_duration_async(path: Path) -> float:
    rc, out, err = await _run_subprocess_async(
        [
            "ffprobe", "-v", "error",
            "-show_entries", "format=duration",
            "-of", "default=noprint_wrappers=1:nokey=1",
            str(path),
        ],
        timeout=15.0,
        capture_output=True,
    )
    if rc != 0:
        detail = err.decode("utf-8", "replace").strip()
        raise RuntimeError(f"ffprobe failed ({rc}): {detail}")
    return max(0.1, float(out.decode("utf-8", "replace").strip()))


async def _synth_edge_tts(
    sentence: str,
    out_mp3: Path,
    voice: str,
    timeout: float = 30.0,
) -> None:
    import asyncio
    import edge_tts

    proxy = os.environ.get("https_proxy") or os.environ.get("HTTPS_PROXY") or None
    last_err: Optional[Exception] = None
    for attempt in range(3):
        try:
            await asyncio.wait_for(
                edge_tts.Communicate(
                    sentence, voice, rate=PARTA_VOICE_RATE, proxy=proxy
                ).save(str(out_mp3)),
                timeout=timeout,
            )
            return
        except Exception as exc:
            last_err = exc
            if attempt < 2:
                await asyncio.sleep(0.8)
    assert last_err is not None
    raise last_err


async def _synthesize_sentence(
    sentence: str,
    out_mp3: Path,
    voice: Optional[str] = None,
    timeout: float = 30.0,
) -> str:
    target_voice = voice or resolve_part_a_voice()
    await _synth_edge_tts(sentence, out_mp3, target_voice, timeout=timeout)
    return target_voice


async def _fetch_coverr_meta(
    query: str,
    used: set[str],
    out_path: Optional[Path] = None,  # 兼容旧签名，绝不写文件
    *,
    rotator: Optional[CoverrKeyRotator] = None,
) -> Optional[dict]:
    del out_path
    keys = resolve_coverr_keys()
    if not keys or httpx is None:
        return None
    active_rotator = _DEFAULT_COVERR_ROTATOR if rotator is None else rotator
    attempt_keys = active_rotator.ordered_keys(keys)
    if not attempt_keys:
        return None

    queries = [query.strip()]
    first_word = query.strip().split()[0] if query.strip() else ""
    if first_word and first_word != query.strip():
        queries.append(first_word)

    failed_in_call: set[str] = set()
    try:
        async with httpx.AsyncClient(timeout=10.0, follow_redirects=True) as client:
            for q in queries:
                hits: Optional[list[dict]] = None
                winning_headers: Optional[dict[str, str]] = None
                for key in attempt_keys:
                    if key in failed_in_call or active_rotator.is_cooling_down(key):
                        continue
                    headers = {"Authorization": f"Bearer {key}"}
                    try:
                        r = await client.get(
                            "https://api.coverr.co/videos",
                            params={"query": q, "urls": "true", "page_size": 12},
                            headers=headers,
                        )
                    except Exception:
                        failed_in_call.add(key)
                        continue

                    status_code = int(getattr(r, "status_code", 200))
                    if _is_coverr_rate_limit(status_code, r):
                        active_rotator.mark_cooldown(key, cooldown_sec=_parse_retry_after_sec(r))
                        failed_in_call.add(key)
                        continue
                    if status_code in (401, 403):
                        active_rotator.mark_cooldown(key)
                        failed_in_call.add(key)
                        continue
                    if status_code >= 400:
                        failed_in_call.add(key)
                        continue

                    try:
                        r.raise_for_status()
                        payload = r.json()
                    except Exception:
                        failed_in_call.add(key)
                        continue
                    if not isinstance(payload, dict):
                        failed_in_call.add(key)
                        continue

                    hits = list(payload.get("hits") or [])
                    winning_headers = headers
                    break

                if hits is None:
                    if all(
                        k in failed_in_call or active_rotator.is_cooling_down(k)
                        for k in attempt_keys
                    ):
                        return None
                    continue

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
                    if vid_id and winning_headers is not None:
                        try:
                            await client.patch(
                                f"https://api.coverr.co/videos/{vid_id}/stats/downloads",
                                headers=winning_headers,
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
        async with httpx.AsyncClient(timeout=10.0, follow_redirects=True) as client:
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
        async with httpx.AsyncClient(timeout=10.0, follow_redirects=True, headers=headers) as client:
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
    on_progress: Optional[Callable[[float, str], None]] = None,
) -> dict:
    """随机选择纪录片视觉主题，仅抓取 4~6 条素材直链元数据（绝不在 VPS 下载任何视频或图片）。"""
    del out_dir  # 保持参数兼容，但不再写入磁盘
    theme_name, queries = random.choice(DOCUMENTARY_SEED_THEMES)
    picked_queries = list(queries)
    random.shuffle(picked_queries)
    picked_queries = picked_queries[: max(4, min(6, clip_count))]
    total_q = max(1, len(picked_queries))

    used: set[str] = set()
    clips: list[dict] = []
    sources_used: set[str] = set()

    for idx, q in enumerate(picked_queries, 1):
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
        if on_progress is not None:
            on_progress(
                min(0.95, idx / total_q * 0.95),
                f"已抓取 {idx}/{total_q} 个视频片段（{theme_name}）",
            )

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
    on_progress: Optional[Callable[[float, str], None]] = None,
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
        sent_mp3s: list[Path] = [td_path / f"s{i}.mp3" for i in range(len(sentences))]
        synth_sem = asyncio.Semaphore(4)
        total_sents = max(1, len(sentences))
        done_sents = 0

        async def _synth_indexed(sent: str, out_path: Path) -> None:
            nonlocal done_sents
            async with synth_sem:
                await _synthesize_sentence(sent, out_path, voice=voice_name)
                done_sents += 1
                if on_progress is not None:
                    frac = 0.05 + (done_sents / total_sents) * 0.40
                    on_progress(frac, f"已合成 Part A 朗读句 {done_sents}/{total_sents}")

        await asyncio.gather(
            *[_synth_indexed(sent, sp) for sent, sp in zip(sentences, sent_mp3s)]
        )
        raw_durations: list[float] = [
            await _probe_duration_async(sp) for sp in sent_mp3s
        ]
        if on_progress is not None:
            on_progress(0.55, "正在计算毫秒级字幕时间轴...")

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

        async def _run_ffmpeg_checked(cmd: list[str]) -> None:
            rc, _out, err = await _run_subprocess_async(
                cmd,
                timeout=60.0,
                capture_output=True,
            )
            if rc != 0:
                detail = err.decode("utf-8", "replace").strip()
                raise RuntimeError(f"ffmpeg failed ({rc}): {detail}")

        gap_sec = float(plan["gap_sec"])
        gap_wav: Optional[Path] = None
        if gap_sec > 0.01:
            gap_wav = td_path / "gap.wav"
            await _run_ffmpeg_checked(
                [
                    "ffmpeg", "-y", "-f", "lavfi",
                    "-i", "anullsrc=r=24000:cl=mono",
                    "-t", f"{gap_sec:.3f}",
                    str(gap_wav),
                ]
            )

        audio_parts: list[Path] = []
        for i, s_mp3 in enumerate(sent_mp3s):
            adj_wav = td_path / f"adj{i}.wav"
            cmd = ["ffmpeg", "-y", "-i", str(s_mp3)]
            if abs(speed - 1.0) > 0.01:
                cmd.extend(["-af", f"atempo={speed:.4f}"])
            cmd.extend(["-ar", "24000", "-ac", "1", str(adj_wav)])
            await _run_ffmpeg_checked(cmd)
            audio_parts.append(adj_wav)
            if gap_wav is not None:
                audio_parts.append(gap_wav)
            if on_progress is not None:
                frac = 0.55 + ((i + 1) / total_sents) * 0.23
                on_progress(frac, f"正在对齐第 {i + 1}/{total_sents} 句语速...")

        a_list = td_path / "a_list.txt"
        a_list.write_text("\n".join(f"file '{p}'" for p in audio_parts), encoding="utf-8")
        narr_wav = td_path / "narr.wav"
        await _run_ffmpeg_checked(
            ["ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", str(a_list), "-c", "copy", str(narr_wav)]
        )
        if on_progress is not None:
            on_progress(0.88, "正在混音 Part A 旁白与背景音...")

        if bgm_enabled and DEFAULT_BGM_MP3.exists():
            fade_out = max(1.0, total_sec - 2.2)
            fc = (
                f"[0:a]{LOUDNORM_FILTER}[narr];"
                f"[1:a]volume=0.06,afade=t=in:st=0:d=1.2,afade=t=out:st={fade_out:.2f}:d=2.0[bgm];"
                f"[narr][bgm]amix=inputs=2:duration=first:dropout_transition=2[out]"
            )
            await _run_ffmpeg_checked(
                [
                    "ffmpeg", "-y", "-i", str(narr_wav), "-stream_loop", "-1", "-i", str(DEFAULT_BGM_MP3),
                    "-filter_complex", fc, "-map", "[out]",
                    "-t", f"{total_sec:.3f}", "-ar", "24000", "-ac", "1", "-b:a", "64k", str(out_audio),
                ]
            )
        else:
            await _run_ffmpeg_checked(
                [
                    "ffmpeg", "-y", "-i", str(narr_wav),
                    "-af", LOUDNORM_FILTER,
                    "-ar", "24000", "-ac", "1", "-b:a", "64k", str(out_audio),
                ]
            )
        final_dur = await _probe_duration_async(out_audio)
        if on_progress is not None:
            on_progress(0.94, "正在写入字幕与视频播放列表...")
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
