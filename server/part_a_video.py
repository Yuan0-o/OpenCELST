#!/usr/bin/env python3
"""OpenCELST Part A 音频旁白合成与 R2 自托管静音 720p MP4 视频管线（运行于洛杉矶 Linux VPS）。

自托管视频设计（禁止外部播放链接 & 禁止播放时回源代理）：
  - 生卷阶段调用 Vimeo / Europeana / Pexels / Pixabay / Coverr / Wikimedia Commons HD 视频 API
    获取候选源视频直链，将 clip 下载到临时目录，裁剪/拼接到目标时长，转码为静音 720p H.264 MP4
    （`-an -movflags +faststart`），经 `ffprobe` 校验通过后上传至 Cloudflare R2
    `videos/part_a/<paper_id>.mp4`，通过自有 download 域名播放。
  - manifest.json 的 `partA.videoUrl` 与 `partA.videoSource` 仅写入自有 download 域名 MP4 地址，
    绝不写入外部视频 URL、绝不回源代理、绝不静默降级成渐变或静止图。
  - 临时视频文件上传完成后立即清理，VPS 不永久落盘视频文件。
"""
import asyncio
import base64
import datetime
import json
import os
import random
import re
import shutil
import signal
import subprocess
import tempfile
import threading
import time
import urllib.parse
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
PARTA_TARGET_CLIP_SEC = 60.0
PARTA_MIN_LONG_CLIP_SEC = 45.0
PARTA_RELAXED_MIN_CLIP_SEC = 20.0
PARTA_FLOOR_MIN_CLIP_SEC = 4.0
PARTA_MAX_CLIP_SEC = 600.0
PARTA_MAX_PLAYLIST_CLIPS = 6
PARTA_SUBTITLE_MAX_CHARS = 76
PARTA_SUBTITLE_MIN_CHUNK_CHARS = 18
PARTA_MIN_HD_WIDTH = 1280
PARTA_MIN_HD_HEIGHT = 720
PARTA_HOSTED_WIDTH = 1280
PARTA_HOSTED_HEIGHT = 720
PARTA_HOSTED_FPS = 25
PARTA_MAX_SOURCE_CLIP_BYTES = 120 * 1024 * 1024
PARTA_MIN_HOSTED_MP4_BYTES = 32 * 1024
PARTA_WIKIMEDIA_MAX_ORIG_BYTES = 80 * 1024 * 1024
PLAYABLE_VIDEO_KINDS = frozenset({"video", "vimeo_embed"})
AI_PAPER_PRIMARY_PROVIDERS = ("vimeo", "europeana", "coverr")
DEFAULT_STOCK_PROVIDER_ORDER = ("vimeo", "europeana", "pexels", "pixabay", "coverr")
COMPLETE_VIDEO_PROVIDERS = ("vimeo", "europeana", "pexels", "pixabay")
SHORT_LOOP_PROVIDERS = ("coverr",)

_VIMEO_OAUTH_CACHE: dict[str, Any] = {"token": "", "expires_at": 0.0, "cred_key": ""}
_VIMEO_OAUTH_TTL_SEC = 12 * 3600.0

_WEAK_QUERY_MODIFIERS = {
    "cozy", "quiet", "warm", "nice", "calm", "soft", "gentle", "small",
    "little", "old", "new", "modern", "traditional", "beautiful", "fresh",
    "still", "slow",
}
_IMAGE_EXTS = (".jpg", ".jpeg", ".png", ".gif", ".webp")
_STATIC_CLIP_MARKERS = ("still shot", "static shot", "freeze frame", "cinemagraph")


def _is_image_like_url(url: str) -> bool:
    low = (url or "").strip().lower()
    if not low:
        return True
    if "/thumbnail" in low:
        return True
    path_only = low.split("#", 1)[0].split("?", 1)[0]
    return path_only.endswith(_IMAGE_EXTS)


def _expand_search_queries(query: str, max_queries: int = 5) -> list[str]:
    cleaned = re.sub(r"\s+", " ", (query or "").strip())
    if not cleaned:
        return []
    limit = max(1, int(max_queries))
    parts = cleaned.split()
    if len(parts) == 1:
        return [cleaned]

    deduped: list[str] = []
    seen: set[str] = set()

    def _add(item: str) -> None:
        val = re.sub(r"\s+", " ", item.strip())
        key = val.lower()
        if val and key not in seen and len(deduped) < limit:
            seen.add(key)
            deduped.append(val)

    _add(cleaned)
    if len(parts) == 2:
        _add(parts[0])
        _add(parts[1])
        return deduped

    raw_words = re.findall(r"[A-Za-z]{3,}", cleaned.lower())
    if not raw_words:
        raw_words = [p.lower() for p in parts]
    core_tokens = [w for w in raw_words if w not in STOPWORDS and w not in _WEAK_QUERY_MODIFIERS]
    if len(core_tokens) >= 2:
        _add(f"{core_tokens[0]} {core_tokens[1]}")
    for tok in core_tokens:
        _add(tok)
    for tok in raw_words:
        _add(tok)
    return deduped

_LAST_WORD_BOUNDARIES: dict[str, list[dict[str, Any]]] = {}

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


def _normalize_api_key(raw: str) -> str:
    token = str(raw or "").strip()
    if token.lower().startswith("bearer "):
        token = token[7:].strip()
    return token


def _normalize_coverr_key(raw: str) -> str:
    return _normalize_api_key(raw)


def _resolve_indexed_api_keys(
    prefix: str,
    env: Optional[Mapping[str, str]] = None,
) -> list[str]:
    """按顺序收集并去重某供应商的所有 API Key。

    收集顺序：
      1. <PREFIX>_API_KEY
      2. <PREFIX>_API_KEY_2, <PREFIX>_API_KEY_3, ...（按数字下标升序）
      3. <PREFIX>_API_KEYS（支持逗号、分号、空白分隔）
    """
    source = os.environ if env is None else env
    candidates: list[str] = []
    upper = prefix.strip().upper()
    indexed_re = re.compile(rf"^{re.escape(upper)}_API_KEY_(\d+)$")

    primary = _normalize_api_key(str(source.get(f"{upper}_API_KEY", "") or ""))
    if primary:
        candidates.append(primary)

    indexed: list[tuple[int, str]] = []
    for k, v in source.items():
        m = indexed_re.match(str(k))
        if m:
            val = _normalize_api_key(str(v or ""))
            if val:
                indexed.append((int(m.group(1)), val))
    indexed.sort(key=lambda item: item[0])
    candidates.extend(val for _, val in indexed)

    multi_raw = str(source.get(f"{upper}_API_KEYS", "") or "").strip()
    if multi_raw:
        for segment in re.split(r"[,;\r\n]+", multi_raw):
            parts = segment.split()
            idx = 0
            while idx < len(parts):
                if parts[idx].lower() == "bearer" and idx + 1 < len(parts):
                    token = _normalize_api_key(parts[idx + 1])
                    idx += 2
                else:
                    token = _normalize_api_key(parts[idx])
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


def resolve_coverr_keys(env: Optional[Mapping[str, str]] = None) -> list[str]:
    """按顺序收集并去重所有 Coverr API Key。"""
    return _resolve_indexed_api_keys("COVERR", env)


def resolve_pexels_keys(env: Optional[Mapping[str, str]] = None) -> list[str]:
    """按顺序收集并去重所有 Pexels API Key。"""
    return _resolve_indexed_api_keys("PEXELS", env)


def resolve_pixabay_keys(env: Optional[Mapping[str, str]] = None) -> list[str]:
    """按顺序收集并去重所有 Pixabay API Key。"""
    return _resolve_indexed_api_keys("PIXABAY", env)


def resolve_vimeo_tokens(env: Optional[Mapping[str, str]] = None) -> list[str]:
    """按顺序收集并去重所有 Vimeo Bearer Access Token。"""
    source = os.environ if env is None else env
    tokens: list[str] = []
    seen: set[str] = set()
    indexed_re = re.compile(r"^VIMEO_ACCESS_TOKEN_(\d+)$")

    def _add(val: str) -> None:
        v = _normalize_api_key(str(val or ""))
        if v and v not in seen:
            seen.add(v)
            tokens.append(v)

    _add(source.get("VIMEO_ACCESS_TOKEN", ""))
    _add(source.get("VIMEO_TOKEN", ""))
    _add(source.get("VIMEO_API_KEY", ""))

    indexed: list[tuple[int, str]] = []
    for k, v in source.items():
        m = indexed_re.match(str(k))
        if m:
            norm = _normalize_api_key(str(v or ""))
            if norm:
                indexed.append((int(m.group(1)), norm))
    indexed.sort(key=lambda item: item[0])
    for _, val in indexed:
        _add(val)

    multi_raw = str(source.get("VIMEO_ACCESS_TOKENS", "") or "").strip()
    if multi_raw:
        for segment in re.split(r"[,;\r\n]+", multi_raw):
            parts = segment.split()
            idx = 0
            while idx < len(parts):
                if parts[idx].lower() == "bearer" and idx + 1 < len(parts):
                    _add(parts[idx + 1])
                    idx += 2
                else:
                    _add(parts[idx])
                    idx += 1
    return tokens


def resolve_vimeo_client_credentials(
    env: Optional[Mapping[str, str]] = None,
) -> Optional[tuple[str, str]]:
    """读取 Vimeo OAuth client_credentials（VIMEO_CLIENT_ID / VIMEO_CLIENT_SECRET）。"""
    source = os.environ if env is None else env
    cid = str(source.get("VIMEO_CLIENT_ID", "") or "").strip()
    csec = str(source.get("VIMEO_CLIENT_SECRET", "") or "").strip()
    if cid and csec:
        return (cid, csec)
    return None


def has_vimeo_credentials(env: Optional[Mapping[str, str]] = None) -> bool:
    """是否存在可用的 Vimeo Access Token 或 client_credentials。"""
    return bool(resolve_vimeo_tokens(env) or resolve_vimeo_client_credentials(env))


async def _resolve_vimeo_runtime_tokens(client: Any) -> list[str]:
    direct = resolve_vimeo_tokens()
    if direct:
        return direct
    creds = resolve_vimeo_client_credentials()
    if creds is None:
        return []
    cid, csec = creds
    cred_key = f"{cid}:{len(csec)}"
    now = time.monotonic()
    if (
        _VIMEO_OAUTH_CACHE.get("token")
        and _VIMEO_OAUTH_CACHE.get("cred_key") == cred_key
        and float(_VIMEO_OAUTH_CACHE.get("expires_at") or 0.0) > now
    ):
        return [str(_VIMEO_OAUTH_CACHE["token"])]
    basic = base64.b64encode(f"{cid}:{csec}".encode("utf-8")).decode("ascii")
    try:
        resp = await client.post(
            "https://api.vimeo.com/oauth/authorize/client",
            headers={
                "Authorization": f"Basic {basic}",
                "Accept": "application/vnd.vimeo.*+json;version=3.4",
                "Content-Type": "application/json",
                "User-Agent": "OpenCELST/1.0",
            },
            json={"grant_type": "client_credentials", "scope": "public"},
        )
        if int(getattr(resp, "status_code", 200)) >= 400:
            return []
        body = resp.json()
        if not isinstance(body, dict):
            return []
        tok = _normalize_api_key(str(body.get("access_token") or ""))
        if not tok:
            return []
        _VIMEO_OAUTH_CACHE["token"] = tok
        _VIMEO_OAUTH_CACHE["cred_key"] = cred_key
        _VIMEO_OAUTH_CACHE["expires_at"] = now + _VIMEO_OAUTH_TTL_SEC
        return [tok]
    except Exception:
        return []


def resolve_europeana_keys(env: Optional[Mapping[str, str]] = None) -> list[str]:
    """按顺序收集并去重所有 Europeana API Key（X-Api-Key）。"""
    return _resolve_indexed_api_keys("EUROPEANA", env)


_ISO_DURATION_RE = re.compile(
    r"^P(?:(?P<days>\d+(?:\.\d+)?)D)?(?:T(?:(?P<hours>\d+(?:\.\d+)?)H)?(?:(?P<minutes>\d+(?:\.\d+)?)M)?(?:(?P<seconds>\d+(?:\.\d+)?)S)?)?$",
    flags=re.IGNORECASE,
)
_CLOCK_DURATION_RE = re.compile(r"^(?:(\d+):)?(\d{1,2}):(\d{1,2}(?:\.\d+)?)$")
_TEXT_DURATION_PART_RE = re.compile(
    r"(\d+(?:\.\d+)?)\s*(h|hr|hrs|hour|hours|m|min|mins|minute|minutes|s|sec|secs|second|seconds)\b",
    flags=re.IGNORECASE,
)


def _parse_duration_seconds(raw: Any) -> Optional[float]:
    """解析数字、ISO-8601（PT1M25S）、冒号时钟（01:25）或文本（1 min 20 sec）时长为秒数。"""
    if raw is None or isinstance(raw, bool):
        return None
    if isinstance(raw, (int, float)):
        val = _safe_float(raw, 0.0)
        return val if val > 0 else None
    text = str(raw).strip()
    if not text:
        return None
    num = _safe_float(text, 0.0)
    if num > 0 and re.fullmatch(r"\d+(?:\.\d+)?", text):
        return num
    m_iso = _ISO_DURATION_RE.match(text)
    if m_iso and any(m_iso.group(g) for g in ("days", "hours", "minutes", "seconds")):
        total = (
            _safe_float(m_iso.group("days"), 0.0) * 86400.0
            + _safe_float(m_iso.group("hours"), 0.0) * 3600.0
            + _safe_float(m_iso.group("minutes"), 0.0) * 60.0
            + _safe_float(m_iso.group("seconds"), 0.0)
        )
        return total if total > 0 else None
    m_clk = _CLOCK_DURATION_RE.match(text)
    if m_clk:
        h = _safe_float(m_clk.group(1), 0.0) if m_clk.group(1) else 0.0
        m = _safe_float(m_clk.group(2), 0.0)
        s = _safe_float(m_clk.group(3), 0.0)
        total = h * 3600.0 + m * 60.0 + s
        return total if total > 0 else None
    parts = _TEXT_DURATION_PART_RE.findall(text)
    if parts:
        total = 0.0
        for num_s, unit in parts:
            val = _safe_float(num_s, 0.0)
            u = unit.lower()
            if u.startswith("h"):
                total += val * 3600.0
            elif u.startswith("m"):
                total += val * 60.0
            else:
                total += val
        return total if total > 0 else None
    return None


def _is_vimeo_progressive_stream(entry: Mapping[str, Any]) -> bool:
    link = _normalize_media_url(entry.get("link"))
    if not link.startswith(("http://", "https://")):
        return False
    low_path = link.lower().split("#", 1)[0].split("?", 1)[0]
    if low_path.endswith((".m3u8", ".mpd", ".ogv", ".ogg", ".mov")):
        return False
    mime = str(entry.get("type") or "").lower()
    if mime:
        if "mpegurl" in mime or "dash" in mime or "ogg" in mime or "quicktime" in mime:
            return False
        if "mp4" in mime or "webm" in mime:
            return True
        return low_path.endswith((".mp4", ".m4v", ".webm"))
    return low_path.endswith((".mp4", ".m4v", ".webm")) or "/external/" in low_path or "/progressive" in link.lower()


def _normalize_vimeo_embed_url(raw_url: Any, video_id: str) -> str:
    """规范化 Vimeo 播放器嵌入 URL（仅保留安全参数 h，绝不附带任何 Token）。"""
    vid = str(video_id or "").strip()
    raw = str(raw_url or "").strip()
    hash_param = ""
    parsed_vid = vid if vid.isdigit() else ""

    if raw:
        try:
            parsed = urllib.parse.urlparse(raw)
            host = (parsed.hostname or "").lower()
            if parsed.scheme in ("http", "https") and host == "player.vimeo.com":
                m = re.match(r"^/video/(\d+)/?$", parsed.path or "")
                if m:
                    parsed_vid = m.group(1)
                    qs = urllib.parse.parse_qs(parsed.query)
                    h_vals = qs.get("h") or []
                    if h_vals and re.match(r"^[0-9A-Za-z_-]{4,64}$", str(h_vals[0]).strip()):
                        hash_param = str(h_vals[0]).strip()
        except Exception:
            pass

    if not parsed_vid:
        return ""

    params: dict[str, str] = {}
    if hash_param:
        params["h"] = hash_param
    params["badge"] = "0"
    params["autopause"] = "0"
    params["dnt"] = "1"
    return f"https://player.vimeo.com/video/{parsed_vid}?" + urllib.parse.urlencode(params)


def _parse_vimeo_retry_after_sec(response: Any) -> Optional[float]:
    """解析 Vimeo 限流等待秒数：优先 Retry-After，回退 X-RateLimit-Reset。"""
    retry_after = _parse_retry_after_sec(response)
    if retry_after is not None:
        return retry_after
    headers = getattr(response, "headers", None)
    if not headers:
        return None
    raw_reset: Any = None
    try:
        items = headers.items()
    except Exception:
        return None
    for k, v in items:
        if str(k).lower() == "x-ratelimit-reset":
            raw_reset = v
            break
    if raw_reset is None:
        return None
    text = str(raw_reset).strip()
    if not text:
        return None
    now_ts = datetime.datetime.now(datetime.timezone.utc).timestamp()
    reset_ts: Optional[float] = None
    try:
        reset_ts = float(text)
    except (TypeError, ValueError):
        try:
            iso = text[:-1] + "+00:00" if text.endswith("Z") else text
            dt_val = datetime.datetime.fromisoformat(iso)
            if dt_val.tzinfo is None:
                dt_val = dt_val.replace(tzinfo=datetime.timezone.utc)
            reset_ts = dt_val.timestamp()
        except Exception:
            return None
    delta = reset_ts - now_ts
    if delta <= 0:
        return None
    return min(max(delta, 1.0), 3600.0)


def _pick_vimeo_poster(item: Mapping[str, Any]) -> Optional[str]:
    pics = (item.get("pictures") or {}).get("sizes") if isinstance(item.get("pictures"), dict) else None
    if not isinstance(pics, list) or not pics:
        return None
    valid = [
        p for p in pics
        if isinstance(p, dict) and str(p.get("link") or "").strip()
    ]
    if not valid:
        return None
    hd_like = [p for p in valid if _safe_int(p.get("width"), 0) >= 960]
    if hd_like:
        hd_like.sort(key=lambda p: (abs(_safe_int(p.get("width"), 0) - 1280), -_safe_int(p.get("width"), 0)))
        return _normalize_media_url(hd_like[0].get("link")) or None
    valid.sort(key=lambda p: _safe_int(p.get("width"), 0), reverse=True)
    return _normalize_media_url(valid[0].get("link")) or None


def _extract_vimeo_tags(item: Mapping[str, Any], fallback_query: str) -> list[str]:
    raw_tags = item.get("tags")
    tags: list[str] = []
    if isinstance(raw_tags, list):
        for t in raw_tags:
            name = ""
            if isinstance(t, Mapping):
                name = str(t.get("name") or t.get("tag") or "").strip()
            elif isinstance(t, str):
                name = t.strip()
            if name and name not in tags:
                tags.append(name)
            if len(tags) >= 8:
                break
    return tags or [fallback_query]


async def _fetch_vimeo_candidates(
    query: str,
    used: set[str],
    *,
    min_duration: float = 0.0,
    max_duration: float = PARTA_MAX_CLIP_SEC,
    rotator: Optional["CoverrKeyRotator"] = None,
) -> list[dict]:
    if httpx is None:
        return []
    if not has_vimeo_credentials():
        return []
    active_rotator = _DEFAULT_VIMEO_ROTATOR if rotator is None else rotator
    queries = _expand_search_queries(query, max_queries=3) or ["nature"]
    vimeo_fields = (
        "uri,name,description,duration,width,height,is_playable,license,"
        "privacy.view,privacy.embed,player_embed_url,pictures.sizes,tags.name,files,play,download,link"
    )
    filter_passes: tuple[dict[str, Any], ...] = (
        {"filter": "CC", "filter_playable": "true"},
        {"filter": "CC"},
        {"filter": "embeddable", "filter_embeddable": "true"},
    )

    failed_in_call: set[str] = set()
    try:
        async with httpx.AsyncClient(timeout=12.0, follow_redirects=True) as client:
            tokens = await _resolve_vimeo_runtime_tokens(client)
            if not tokens:
                return []
            attempt_tokens = active_rotator.ordered_keys(tokens)
            if not attempt_tokens:
                return []

            for q in queries:
                candidates: list[dict] = []
                seen_in_call: set[str] = set()

                for extra_params in filter_passes:
                    items: Optional[list[dict]] = None
                    try_next_filter = False
                    params = {
                        "query": q,
                        "per_page": 25,
                        "sort": "relevant",
                        "fields": vimeo_fields,
                        **extra_params,
                    }
                    for token in attempt_tokens:
                        if token in failed_in_call or active_rotator.is_cooling_down(token):
                            continue
                        headers = {
                            "Authorization": f"Bearer {token}",
                            "Accept": "application/vnd.vimeo.*+json;version=3.4",
                            "User-Agent": "OpenCELST/1.0.0 (+https://opencelst.cv)",
                        }
                        try:
                            r = await client.get(
                                "https://api.vimeo.com/videos",
                                headers=headers,
                                params=params,
                            )
                        except Exception:
                            failed_in_call.add(token)
                            continue

                        status_code = int(getattr(r, "status_code", 200))
                        if _is_coverr_rate_limit(status_code, r):
                            active_rotator.mark_cooldown(
                                token,
                                cooldown_sec=_parse_vimeo_retry_after_sec(r),
                            )
                            failed_in_call.add(token)
                            continue
                        if status_code in (401, 403):
                            active_rotator.mark_cooldown(token)
                            failed_in_call.add(token)
                            continue
                        if status_code == 400 and extra_params.get("filter") in ("CC", "embeddable"):
                            try_next_filter = True
                            break
                        if status_code >= 400:
                            failed_in_call.add(token)
                            continue

                        try:
                            r.raise_for_status()
                            payload = r.json()
                        except Exception:
                            failed_in_call.add(token)
                            continue
                        if not isinstance(payload, dict):
                            failed_in_call.add(token)
                            continue

                        items = list(payload.get("data") or [])
                        break

                    if try_next_filter:
                        continue
                    if items is None:
                        if all(
                            t in failed_in_call or active_rotator.is_cooling_down(t)
                            for t in attempt_tokens
                        ):
                            return []
                        continue
                    if not items and extra_params.get("filter") == "CC" and extra_params.get("filter_playable") == "true":
                        # Empty 200 on CC+filter_playable: advance to simpler query word first
                        # instead of issuing redundant filter passes for the same empty query.
                        break

                    for item in items:
                        if not isinstance(item, dict):
                            continue
                        dur = _safe_float(item.get("duration"), 0.0)
                        if dur <= 0:
                            continue
                        if min_duration > 0 and dur < min_duration:
                            continue
                        if max_duration > 0 and dur > max_duration:
                            continue
                        uri_val = str(item.get("uri") or "")
                        vid_id = uri_val.rsplit("/", 1)[-1].strip() or str(item.get("link") or "").strip()
                        dedup_key = f"vimeo:{vid_id}"
                        if not vid_id or dedup_key in used or dedup_key in seen_in_call:
                            continue

                        item_w = _safe_int(item.get("width"), 0)
                        item_h = _safe_int(item.get("height"), 0)

                        raw_streams: list[dict] = []
                        play_obj = item.get("play")
                        if isinstance(play_obj, dict) and isinstance(play_obj.get("progressive"), list):
                            raw_streams.extend(s for s in play_obj["progressive"] if isinstance(s, dict))
                        if isinstance(item.get("files"), list):
                            raw_streams.extend(s for s in item["files"] if isinstance(s, dict))
                        if isinstance(item.get("download"), list):
                            raw_streams.extend(s for s in item["download"] if isinstance(s, dict))

                        hd_streams: list[tuple[tuple[int, int, int], int, int, str]] = []
                        lower_streams: list[tuple[int, int, str]] = []
                        seen_stream_urls: set[str] = set()
                        for st in raw_streams:
                            if not _is_vimeo_progressive_stream(st):
                                continue
                            link = _normalize_media_url(st.get("link"))
                            if not link or link in seen_stream_urls or _is_image_like_url(link):
                                continue
                            seen_stream_urls.add(link)
                            sw = _safe_int(st.get("width"), item_w)
                            sh = _safe_int(st.get("height"), item_h)
                            if sw > 0 and sh > 0 and sw < sh:
                                continue
                            if _is_hd_landscape(sw, sh):
                                hd_streams.append((_hd_stream_rank(sh, sw), sw, sh, link))
                            else:
                                lower_streams.append((sh, sw, link))

                        poster = _pick_vimeo_poster(item)
                        tags = _extract_vimeo_tags(item, q)
                        embed_url = ""
                        privacy = item.get("privacy") if isinstance(item.get("privacy"), Mapping) else {}
                        privacy_view = str(privacy.get("view") or "").strip().lower()
                        privacy_embed = str(privacy.get("embed") or "").strip().lower()
                        if (not privacy_view or privacy_view == "anybody") and (
                            not privacy_embed or privacy_embed == "public"
                        ):
                            embed_url = _normalize_vimeo_embed_url(item.get("player_embed_url"), vid_id)

                        if hd_streams or lower_streams:
                            if hd_streams:
                                hd_streams.sort(key=lambda t: t[0])
                                _, best_w, best_h, best_url = hd_streams[0]
                                best_fallback = _pick_lower_fallback(
                                    hd_streams,
                                    [(t[0], t[2]) for t in lower_streams],
                                    best_url,
                                    best_w,
                                    best_h,
                                )
                            else:
                                lower_streams.sort(key=lambda t: (-t[0], -t[1]))
                                best_h, best_w, best_url = lower_streams[0]
                                best_fallback = _pick_lower_fallback(
                                    [],
                                    [(t[0], t[2]) for t in lower_streams[1:]],
                                    best_url,
                                    best_w,
                                    best_h,
                                )
                            if not best_url or best_url in used or best_url in seen_in_call:
                                continue
                            if best_w > 0 and best_h > 0 and best_w < best_h:
                                continue
                            seen_in_call.add(dedup_key)
                            seen_in_call.add(best_url)
                            entry: dict[str, Any] = {
                                "source": "vimeo",
                                "asset_id": vid_id,
                                "url": best_url,
                                "fallback_url": best_fallback,
                                "poster_url": poster,
                                "duration_sec": round(dur, 2),
                                "duration_verified": True,
                                "width": best_w or PARTA_MIN_HD_WIDTH,
                                "height": best_h or PARTA_MIN_HD_HEIGHT,
                                "title": str(item.get("name") or q).strip(),
                                "description": str(item.get("description") or "").strip()[:300],
                                "tags": tags,
                                "query": q,
                                "kind": "video",
                            }
                            if embed_url:
                                entry["embed_url"] = embed_url
                            candidates.append(entry)
                            continue

                        # Public read-only token fallback: emit compliant player_embed_url (never cached).
                        if item.get("is_playable") is False or not embed_url:
                            continue
                        if item_w > 0 and item_h > 0:
                            if item_w < item_h or not _is_hd_landscape(item_w, item_h):
                                continue
                        if embed_url in used or embed_url in seen_in_call:
                            continue
                        seen_in_call.add(dedup_key)
                        seen_in_call.add(embed_url)
                        candidates.append(
                            {
                                "source": "vimeo",
                                "asset_id": vid_id,
                                "url": embed_url,
                                "fallback_url": None,
                                "embed_url": embed_url,
                                "poster_url": poster,
                                "duration_sec": round(dur, 2),
                                "duration_verified": True,
                                "width": item_w or PARTA_MIN_HD_WIDTH,
                                "height": item_h or PARTA_MIN_HD_HEIGHT,
                                "title": str(item.get("name") or q).strip(),
                                "description": str(item.get("description") or "").strip()[:300],
                                "tags": tags,
                                "query": q,
                                "kind": "vimeo_embed",
                            }
                        )

                    if candidates:
                        break

                if candidates:
                    candidates.sort(key=lambda c: 0 if c.get("kind") == "video" else 1)
                    return candidates
    except Exception:
        return []
    return []


async def _fetch_europeana_candidates(
    query: str,
    used: set[str],
    *,
    min_duration: float = 0.0,
    max_duration: float = PARTA_MAX_CLIP_SEC,
    rotator: Optional["CoverrKeyRotator"] = None,
) -> list[dict]:
    if httpx is None:
        return []
    keys = resolve_europeana_keys()
    if not keys:
        return []
    active_rotator = _DEFAULT_EUROPEANA_ROTATOR if rotator is None else rotator
    attempt_keys = active_rotator.ordered_keys(keys)
    if not attempt_keys:
        return []

    q_clean = query.strip()
    queries = _expand_search_queries(q_clean, max_queries=4) or ["nature"]

    def _as_text_list(value: Any) -> list[str]:
        if isinstance(value, str):
            return [value]
        if isinstance(value, list):
            return [str(x) for x in value if isinstance(x, str)]
        return []

    def _first_text(value: Any, fallback: str = "") -> str:
        for entry in _as_text_list(value):
            stripped = entry.strip()
            if stripped:
                return stripped
        return fallback

    def _extract_duration_sec(item: Mapping[str, Any]) -> tuple[float, bool]:
        for field in ("edmDuration", "duration", "ebucoreDuration", "dctermsExtent"):
            raw = item.get(field)
            candidates_raw = raw if isinstance(raw, list) else [raw]
            for val_raw in candidates_raw:
                parsed = _parse_duration_seconds(val_raw)
                if parsed is not None and parsed > 0:
                    return (parsed, True)
        return (PARTA_TARGET_CLIP_SEC, False)

    failed_in_call: set[str] = set()
    try:
        async with httpx.AsyncClient(timeout=12.0, follow_redirects=True) as client:
            for q in queries:
                items: Optional[list[dict]] = None
                for key in attempt_keys:
                    if key in failed_in_call or active_rotator.is_cooling_down(key):
                        continue
                    headers = {
                        "X-Api-Key": key,
                        "Accept": "application/json",
                        "User-Agent": "OpenCELST/1.0",
                    }
                    try:
                        r = await client.get(
                            "https://api.europeana.eu/record/v2/search.json",
                            headers=headers,
                            params={
                                "query": q,
                                "qf": "TYPE:VIDEO",
                                "reusability": "open",
                                "media": "true",
                                "profile": "rich",
                                "rows": 30,
                            },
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

                    items = list(payload.get("items") or [])
                    break

                if items is None:
                    if all(
                        k in failed_in_call or active_rotator.is_cooling_down(k)
                        for k in attempt_keys
                    ):
                        return []
                    continue

                candidates: list[dict] = []
                seen_in_call: set[str] = set()
                for item in items:
                    if not isinstance(item, dict):
                        continue
                    item_id = str(item.get("id") or "").strip()
                    dedup_key = f"europeana:{item_id}"
                    if not item_id or dedup_key in used or dedup_key in seen_in_call:
                        continue

                    dur, duration_verified = _extract_duration_sec(item)
                    if max_duration > 0 and dur > max_duration:
                        continue
                    if min_duration > 0 and dur < min_duration:
                        continue

                    playable_raw: list[str] = []
                    for field in ("edmIsShownBy", "edmHasView"):
                        for raw_u in _as_text_list(item.get(field)):
                            norm_u = _normalize_media_url(raw_u)
                            if not norm_u.startswith(("http://", "https://")):
                                continue
                            if _is_image_like_url(norm_u):
                                continue
                            path_only = norm_u.lower().split("#", 1)[0].split("?", 1)[0]
                            if path_only.endswith((".mp4", ".m4v", ".webm")):
                                playable_raw.append(norm_u)

                    if not playable_raw:
                        continue

                    dedup_urls: list[str] = []
                    seen_urls: set[str] = set()
                    for u in playable_raw:
                        if u not in seen_urls:
                            seen_urls.add(u)
                            dedup_urls.append(u)

                    def _url_rank(u: str) -> tuple[int, int]:
                        low = u.lower()
                        path_only = low.split("#", 1)[0].split("?", 1)[0]
                        is_https = 0 if low.startswith("https://") else 1
                        ext_rank = 0 if path_only.endswith((".mp4", ".m4v")) else 1
                        return (is_https, ext_rank)

                    dedup_urls.sort(key=_url_rank)
                    primary_url = dedup_urls[0]
                    if primary_url in used or primary_url in seen_in_call:
                        continue
                    fallback_url = dedup_urls[1] if len(dedup_urls) > 1 else None

                    title = _first_text(item.get("title"), q)
                    desc = _first_text(item.get("dcDescription"), "")[:300]
                    poster_raw = _first_text(item.get("edmPreview"), "")
                    poster = _normalize_media_url(poster_raw) if poster_raw else None

                    seen_in_call.add(dedup_key)
                    seen_in_call.add(primary_url)
                    candidates.append(
                        {
                            "source": "europeana",
                            "asset_id": item_id,
                            "url": primary_url,
                            "fallback_url": fallback_url,
                            "poster_url": poster,
                            "duration_sec": round(dur, 2),
                            "duration_verified": duration_verified,
                            "width": PARTA_MIN_HD_WIDTH,
                            "height": PARTA_MIN_HD_HEIGHT,
                            "title": title,
                            "description": desc,
                            "tags": [q],
                            "query": q,
                            "kind": "video",
                        }
                    )
                if candidates:
                    return candidates
    except Exception:
        return []
    return []


def _resolve_min_long_clip_sec(env: Optional[Mapping[str, str]] = None) -> float:
    source = os.environ if env is None else env
    raw = str(source.get("PARTA_MIN_CLIP_SEC", "") or "").strip()
    if not raw:
        return PARTA_MIN_LONG_CLIP_SEC
    try:
        val = float(raw)
    except (TypeError, ValueError):
        return PARTA_MIN_LONG_CLIP_SEC
    return max(15.0, min(120.0, val))


def _resolve_stock_provider_order(env: Optional[Mapping[str, str]] = None) -> list[str]:
    source = os.environ if env is None else env
    raw = str(source.get("PARTA_VIDEO_PROVIDER_ORDER", "") or "").strip()
    if not raw:
        return list(DEFAULT_STOCK_PROVIDER_ORDER)
    allowed = set(DEFAULT_STOCK_PROVIDER_ORDER)
    picked: list[str] = []
    for part in re.split(r"[,;\s]+", raw):
        name = part.strip().lower()
        if name in allowed and name not in picked:
            picked.append(name)
    return picked or list(DEFAULT_STOCK_PROVIDER_ORDER)


def configured_stock_providers(env: Optional[Mapping[str, str]] = None) -> list[str]:
    """返回当前按 PARTA_VIDEO_PROVIDER_ORDER 排序且已配置凭证的全部视频素材源。"""
    source = os.environ if env is None else env
    return [
        p for p in _resolve_stock_provider_order(source)
        if (
            (p == "vimeo" and has_vimeo_credentials(source))
            or (p == "europeana" and resolve_europeana_keys(source))
            or (p == "pexels" and resolve_pexels_keys(source))
            or (p == "pixabay" and resolve_pixabay_keys(source))
            or (p == "coverr" and resolve_coverr_keys(source))
        )
    ]


def _is_provider_rotation_enabled(env: Optional[Mapping[str, str]] = None) -> bool:
    source = os.environ if env is None else env
    raw = str(source.get("PARTA_VIDEO_PROVIDER_ROTATION", "1") or "1").strip().lower()
    return raw not in {"0", "false", "no", "off"}


_STOCK_PROVIDER_LOCK = threading.Lock()
_STOCK_PROVIDER_CURSOR = 0


def _rotate_stock_providers(
    providers: Sequence[str],
    *,
    env: Optional[Mapping[str, str]] = None,
) -> list[str]:
    """在所有已配置视频源之间轮询起始位置，保证 Vimeo / Europeana / Coverr 都被均衡使用。"""
    global _STOCK_PROVIDER_CURSOR
    items = list(providers)
    if len(items) <= 1 or not _is_provider_rotation_enabled(env):
        return items
    with _STOCK_PROVIDER_LOCK:
        start = _STOCK_PROVIDER_CURSOR % len(items)
        _STOCK_PROVIDER_CURSOR += 1
    return items[start:] + items[:start]


def _get_rust_rotator():
    try:
        from server import rust_accel as _ra
    except Exception:
        try:
            import rust_accel as _ra  # type: ignore
        except Exception:
            return None
    if getattr(_ra, "HAS_RUST_NATIVE", False):
        return _ra.RUST
    return None


class CoverrKeyRotator:
    """多 Key 轮询与限流/鉴权失败冷却器（兼容 Coverr / Pexels / Pixabay）。"""

    def __init__(self, cooldown_sec: float = DEFAULT_COVERR_COOLDOWN_SEC) -> None:
        self.cooldown_sec = cooldown_sec
        self._cursor = 0
        self._cooldown_until: dict[str, float] = {}
        rs = _get_rust_rotator()
        self._rust = rs.RustKeyRotator(float(cooldown_sec)) if (rs is not None and hasattr(rs, "RustKeyRotator")) else None

    def reset(self) -> None:
        if self._rust is not None:
            self._rust.reset()
        self._cursor = 0
        self._cooldown_until.clear()

    def mark_cooldown(
        self,
        api_key: str,
        *,
        cooldown_sec: Optional[float] = None,
        now: Optional[float] = None,
    ) -> None:
        key = _normalize_api_key(api_key)
        if not key:
            return
        if self._rust is not None:
            self._rust.mark_cooldown(key, None if cooldown_sec is None else float(cooldown_sec), now)
            return
        current = time.monotonic() if now is None else now
        dur = self.cooldown_sec if cooldown_sec is None else max(1.0, float(cooldown_sec))
        self._cooldown_until[key] = current + dur

    def is_cooling_down(self, api_key: str, *, now: Optional[float] = None) -> bool:
        key = _normalize_api_key(api_key)
        if not key:
            return False
        if self._rust is not None:
            return bool(self._rust.is_cooling_down(key, now))
        until = self._cooldown_until.get(key)
        if until is None:
            return False
        current = time.monotonic() if now is None else now
        return current < until

    def ordered_keys(self, keys: Sequence[str], *, now: Optional[float] = None) -> list[str]:
        if self._rust is not None:
            return list(self._rust.ordered_keys([str(k) for k in keys], now))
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


ApiKeyRotator = CoverrKeyRotator

_DEFAULT_COVERR_ROTATOR = CoverrKeyRotator()
_DEFAULT_PEXELS_ROTATOR = CoverrKeyRotator()
_DEFAULT_PIXABAY_ROTATOR = CoverrKeyRotator()
_DEFAULT_VIMEO_ROTATOR = CoverrKeyRotator()
_DEFAULT_EUROPEANA_ROTATOR = CoverrKeyRotator()


def reset_coverr_rotator() -> None:
    """重置全局 Coverr 轮询与冷却状态（主要供单元测试使用）。"""
    _DEFAULT_COVERR_ROTATOR.reset()


def reset_vimeo_rotator() -> None:
    """重置全局 Vimeo 轮询与冷却状态（主要供单元测试使用）。"""
    _DEFAULT_VIMEO_ROTATOR.reset()
    _VIMEO_OAUTH_CACHE.update({"token": "", "expires_at": 0.0, "cred_key": ""})


def reset_stock_rotators() -> None:
    """重置所有视频素材 API 供应商的轮询与冷却状态。"""
    global _STOCK_PROVIDER_CURSOR
    _DEFAULT_COVERR_ROTATOR.reset()
    _DEFAULT_PEXELS_ROTATOR.reset()
    _DEFAULT_PIXABAY_ROTATOR.reset()
    _DEFAULT_VIMEO_ROTATOR.reset()
    _DEFAULT_EUROPEANA_ROTATOR.reset()
    _VIMEO_OAUTH_CACHE.update({"token": "", "expires_at": 0.0, "cred_key": ""})
    with _STOCK_PROVIDER_LOCK:
        _STOCK_PROVIDER_CURSOR = 0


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


def _safe_float(value: Any, default: float = 0.0) -> float:
    try:
        num = float(value)
    except (TypeError, ValueError):
        return default
    if num != num or num in (float("inf"), float("-inf")):
        return default
    return num


def _safe_int(value: Any, default: int = 0) -> int:
    try:
        return int(round(float(value)))
    except (TypeError, ValueError):
        return default


def _normalize_media_url(raw: Any) -> str:
    url = str(raw or "").strip()
    if url.startswith("//"):
        return f"https:{url}"
    return url


def _pick_lower_fallback(
    hd_streams: Sequence[tuple],
    lower_streams: Sequence[tuple],
    primary_url: str,
    primary_w: int,
    primary_h: int,
) -> Optional[str]:
    """Select a lower-resolution fallback stream distinct from primary_url."""
    smaller_hd = [
        (item[2], item[1], item[3])
        for item in hd_streams
        if item[3] != primary_url and (item[2] < primary_h or (item[2] == primary_h and item[1] < primary_w))
    ]
    if smaller_hd:
        smaller_hd.sort(key=lambda t: (-t[0], -t[1]))
        return smaller_hd[0][2]

    lower_candidates = [
        (item[0], item[1])
        for item in lower_streams
        if item[1] != primary_url
    ]
    if lower_candidates:
        lower_candidates.sort(key=lambda t: -t[0])
        return lower_candidates[0][1]

    for item in hd_streams:
        if item[3] != primary_url:
            return item[3]
    return None


def _is_hd_landscape(width: int, height: int) -> bool:
    return width >= PARTA_MIN_HD_WIDTH and height >= PARTA_MIN_HD_HEIGHT and width > height


def _hd_stream_rank(height: int, width: int) -> tuple[int, int, int]:
    """Ranking key (lower is better): prefer 1080p > 720p, then 1440p/2K before 4K."""
    if PARTA_MIN_HD_HEIGHT <= height <= 1080:
        return (0, 1080 - height, -width)
    if height > 1080:
        return (1, height - 1080, width)
    return (2, PARTA_MIN_HD_HEIGHT - height, -width)


def _is_direct_video_candidate(c: Mapping[str, Any]) -> bool:
    return (
        isinstance(c, Mapping)
        and str(c.get("kind") or "video").strip().lower() == "video"
        and bool(str(c.get("url") or "").strip())
    )


def _rank_long_candidates(
    candidates: Sequence[dict],
    *,
    target_sec: float = PARTA_TARGET_CLIP_SEC,
    min_duration: float = PARTA_MIN_LONG_CLIP_SEC,
    max_duration: float = PARTA_MAX_CLIP_SEC,
) -> list[dict]:
    """Filter HD video candidates and strictly prioritize direct video streams over vimeo_embed,
    and complete single videos (>= target_sec) within each tier."""
    eff_target = max(1.0, float(target_sec))
    near_full_floor = max(min_duration, PARTA_MIN_LONG_CLIP_SEC)

    def _bucket_group() -> dict[str, list[dict]]:
        return {
            "complete_verified": [],   # target_sec..180s, verified duration
            "complete_estimated": [],  # target_sec..180s, unverified (e.g. Europeana without edmDuration)
            "complete_extended": [],   # 180s..max_duration, complete longer video
            "near_full": [],           # 45s..target_sec
            "other": [],               # remaining qualifying clips
        }

    direct_buckets = _bucket_group()
    embed_buckets = _bucket_group()

    for c in candidates:
        if not isinstance(c, dict):
            continue
        kind = str(c.get("kind") or "video").strip().lower()
        if kind not in PLAYABLE_VIDEO_KINDS:
            continue
        if not str(c.get("url") or "").strip():
            continue
        dur = _safe_float(c.get("duration_sec"), 0.0)
        if dur > max_duration:
            continue
        if min_duration > 0 and dur < min_duration:
            continue

        group = direct_buckets if kind == "video" else embed_buckets
        if eff_target <= dur <= 180.0:
            if c.get("duration_verified") is False:
                group["complete_estimated"].append(c)
            else:
                group["complete_verified"].append(c)
        elif 180.0 < dur <= max_duration:
            group["complete_extended"].append(c)
        elif near_full_floor <= dur < eff_target:
            group["near_full"].append(c)
        else:
            group["other"].append(c)

    out: list[dict] = []
    for group in (direct_buckets, embed_buckets):
        for key in ("complete_verified", "complete_estimated", "complete_extended", "near_full", "other"):
            items = group[key]
            random.shuffle(items)
            out.extend(items)
    return out


def _select_cover_clips(
    candidates: Sequence[dict],
    *,
    target_sec: float = PARTA_TARGET_CLIP_SEC,
    max_clips: int = PARTA_MAX_PLAYLIST_CLIPS,
) -> list[dict]:
    """Pick the fewest longest unique HD video clips whose durations sum to >= target_sec.
    Always prefers direct video streams over vimeo_embed when any direct clips exist."""
    unique_all: list[dict] = []
    seen_keys: set[str] = set()
    for c in candidates:
        if not isinstance(c, dict):
            continue
        if str(c.get("kind") or "video").strip().lower() not in PLAYABLE_VIDEO_KINDS:
            continue
        url = str(c.get("url") or "").strip()
        if not url:
            continue
        source = str(c.get("source") or "stock")
        asset_id = str(c.get("asset_id") or "").strip()
        dedup_key = f"{source}:{asset_id}" if asset_id else url
        if dedup_key in seen_keys or url in seen_keys:
            continue
        seen_keys.add(dedup_key)
        seen_keys.add(url)
        unique_all.append(c)

    if not unique_all:
        return []

    direct_unique = [c for c in unique_all if _is_direct_video_candidate(c)]
    unique = direct_unique if direct_unique else unique_all

    relaxed = [c for c in unique if _safe_float(c.get("duration_sec"), 0.0) >= PARTA_RELAXED_MIN_CLIP_SEC]
    pool = relaxed if relaxed else [
        c for c in unique if _safe_float(c.get("duration_sec"), 0.0) >= PARTA_FLOOR_MIN_CLIP_SEC
    ]
    if not pool:
        pool = unique

    # Longest-first (tiny random jitter breaks ties for variety)
    pool.sort(key=lambda c: (-_safe_float(c.get("duration_sec"), 0.0), random.random()))

    picked: list[dict] = []
    total = 0.0
    for c in pool:
        picked.append(c)
        total += max(0.0, _safe_float(c.get("duration_sec"), 0.0))
        if total >= target_sec or len(picked) >= max_clips:
            break
    return picked


def _resolve_ai_provider_tiers(
    env: Optional[Mapping[str, str]] = None,
) -> tuple[list[str], list[str]]:
    """返回 AI 生卷视频供应商两级优先级：(primary, fallback)。

    当未显式指定 PARTA_VIDEO_PROVIDER_ORDER 且已配置 Vimeo 或 Europeana 时，
    将已配置的 Vimeo / Europeana / Coverr 一并纳入主力轮询池（均衡使用、故障自动切换）；
    只有当主力池均无可用视频时才降级到 Pexels / Pixabay 与免 Key Wikimedia Commons。
    """
    source = os.environ if env is None else env
    configured = configured_stock_providers(source)
    explicit_order = str(source.get("PARTA_VIDEO_PROVIDER_ORDER", "") or "").strip()
    if not explicit_order and any(p in ("vimeo", "europeana") for p in configured):
        primary = [p for p in configured if p in AI_PAPER_PRIMARY_PROVIDERS]
        fallback = [p for p in configured if p not in AI_PAPER_PRIMARY_PROVIDERS]
        return primary, fallback
    return configured, []


def active_video_source() -> str:
    provider_counts = {
        "pexels": len(resolve_pexels_keys()),
        "pixabay": len(resolve_pixabay_keys()),
        "coverr": len(resolve_coverr_keys()),
        "vimeo": len(resolve_vimeo_tokens()) or (1 if resolve_vimeo_client_credentials() else 0),
        "europeana": len(resolve_europeana_keys()),
    }
    sources: list[str] = []
    for name in _resolve_stock_provider_order():
        count = provider_counts.get(name, 0)
        if count > 0:
            sources.append(name if count == 1 else f"{name} x{count}")
    sources.append("wikimedia_video_free")
    return " -> ".join(sources)


_DOT_PLACEHOLDER = "\u0000"
_ABBREV_SINGLE_RE = re.compile(
    r"\b(Mr|Mrs|Ms|Dr|Prof|Sr|Jr|St|vs)\.",
    flags=re.IGNORECASE,
)
_ABBREV_MULTI_RE = re.compile(
    r"\b(?:e\.g|i\.e|U\.S|U\.K)\.",
    flags=re.IGNORECASE,
)
_ABBREV_TIME_RE = re.compile(
    r"\b(a\.m|p\.m|etc)\.(?!\s+[A-Z])",
    flags=re.IGNORECASE,
)
_ABBREV_TIME_INTERNAL_RE = re.compile(
    r"\b(a|p)\.(m)\.",
    flags=re.IGNORECASE,
)
_DECIMAL_RE = re.compile(r"(?<=\d)\.(?=\d)")
_SENTENCE_SPLIT_RE = re.compile(r'(?<=[.!?])(?:["”\'’)\]]*)(?=\s+|$)')
_WORD_TOKEN_RE = re.compile(r"[A-Za-z0-9]+(?:'[A-Za-z0-9]+)?")
_CLAUSE_WORDS = (
    "and", "but", "or", "so", "while", "when", "where", "which", "that",
    "because", "although", "though", "since", "before", "after", "until",
    "as", "with", "for", "making", "allowing", "creating", "bringing",
    "showing", "turning", "leaving", "helping",
)
_CLAUSE_WORD_RE = re.compile(
    r"\s+(?=(?:" + "|".join(_CLAUSE_WORDS) + r")\b)",
    flags=re.IGNORECASE,
)


def _protect_dots(text: str) -> str:
    protected = _DECIMAL_RE.sub(_DOT_PLACEHOLDER, text)
    protected = _ABBREV_MULTI_RE.sub(
        lambda m: m.group(0).replace(".", _DOT_PLACEHOLDER),
        protected,
    )
    protected = _ABBREV_TIME_RE.sub(
        lambda m: m.group(0).replace(".", _DOT_PLACEHOLDER),
        protected,
    )
    protected = _ABBREV_TIME_INTERNAL_RE.sub(
        lambda m: f"{m.group(1)}{_DOT_PLACEHOLDER}{m.group(2)}.",
        protected,
    )
    protected = _ABBREV_SINGLE_RE.sub(
        lambda m: f"{m.group(1)}{_DOT_PLACEHOLDER}",
        protected,
    )
    return protected


def split_sentences(text: str) -> list[str]:
    """Split English narration into individual sentences without merging or truncating."""
    cleaned = re.sub(r"\s+", " ", (text or "").strip())
    if not cleaned:
        return []
    protected = _protect_dots(cleaned)
    raw = [
        s.replace(_DOT_PLACEHOLDER, ".").strip()
        for s in _SENTENCE_SPLIT_RE.split(protected)
        if s.strip()
    ]
    return raw if raw else [cleaned]


def _pick_split_index(s: str, max_chars: int, target: float) -> int:
    length = len(s)
    min_chunk = min(PARTA_SUBTITLE_MIN_CHUNK_CHARS, max(8, length // 4))
    lo = max(min_chunk, length - max_chars)
    hi = min(max_chars, length - min_chunk)
    if hi < lo:
        lo = 1
        hi = min(max_chars, length - 1)

    def _best(positions: Sequence[int]) -> Optional[int]:
        valid = [pos for pos in positions if lo <= pos <= hi]
        if not valid:
            return None
        return min(valid, key=lambda pos: abs(pos - target))

    # Priority 1: after ; : — or " - "
    p1: list[int] = []
    for m in re.finditer(r"(?:[;:—]|\s-\s)\s*", s):
        if m.end() < length:
            p1.append(m.end())
    best = _best(p1)
    if best is not None:
        return best

    # Priority 2: after comma
    p2 = [m.end() for m in re.finditer(r",\s+", s) if m.end() < length]
    best = _best(p2)
    if best is not None:
        return best

    # Priority 3: before natural clause/conjunction/participle boundary word
    p3 = [m.end() for m in _CLAUSE_WORD_RE.finditer(s) if 0 < m.end() < length]
    best = _best(p3)
    if best is not None:
        return best

    # Priority 4: any space boundary closest to target
    p4 = [m.end() for m in re.finditer(r"\s+", s) if 0 < m.end() < length]
    best = _best(p4)
    if best is not None:
        return best

    # Priority 4b: allow breaking at any space <= max_chars when sentence cannot satisfy lo
    fallback_spaces = [m.end() for m in re.finditer(r"\s+", s) if 0 < m.end() <= max_chars]
    if fallback_spaces:
        return max(fallback_spaces)

    return min(max_chars, length)


def split_subtitle_segments(
    sentence: str,
    max_chars: int = PARTA_SUBTITLE_MAX_CHARS,
) -> list[str]:
    """Split a single sentence into balanced 1-2 line subtitle segments <= max_chars."""
    cleaned = re.sub(r"\s+", " ", (sentence or "").strip())
    if not cleaned:
        return []
    limit = max(20, int(max_chars))
    if len(cleaned) <= limit:
        return [cleaned]

    pieces = max(2, int((len(cleaned) + limit - 1) // limit))
    result: list[str] = []
    remaining = cleaned
    while len(remaining) > limit and pieces > 1:
        target = len(remaining) / float(pieces)
        split_at = _pick_split_index(remaining, limit, target)
        left = remaining[:split_at].strip()
        right = remaining[split_at:].strip()
        if not left or not right:
            break
        result.append(left)
        remaining = right
        pieces = max(1, int((len(remaining) + limit - 1) // limit))
    while len(remaining) > limit:
        split_at = _pick_split_index(remaining, limit, limit * 0.85)
        left = remaining[:split_at].strip()
        right = remaining[split_at:].strip()
        if not left or not right:
            result.append(remaining[:limit].strip())
            remaining = remaining[limit:].strip()
            break
        result.append(left)
        remaining = right
    if remaining:
        result.append(remaining)
    return result


def build_subtitle_chunks(
    text: str,
    max_chars: int = PARTA_SUBTITLE_MAX_CHARS,
) -> list[str]:
    """Return all display subtitle cues for a passage: max 1 sentence and <= max_chars each."""
    chunks: list[str] = []
    for sent in split_sentences(text):
        chunks.extend(split_subtitle_segments(sent, max_chars=max_chars))
    return chunks


def align_sub_cues(
    segments: Sequence[str],
    start_ms: int,
    end_ms: int,
    word_boundaries: Optional[Sequence[Mapping[str, Any]]] = None,
    speed: float = 1.0,
) -> list[dict]:
    """Align subtitle segments of one sentence across [start_ms, end_ms] using word boundaries or weighted length."""
    segs = [str(s).strip() for s in (segments or []) if str(s).strip()]
    if not segs:
        return []
    s_ms = int(start_ms)
    if len(segs) == 1:
        return [{"startMs": s_ms, "endMs": int(end_ms), "text": segs[0]}]

    span_ms = max(len(segs) * 250, int(end_ms) - s_ms)
    e_ms = s_ms + span_ms
    eff_speed = max(0.5, float(speed or 1.0))

    # Try exact WordBoundary alignment first.
    if word_boundaries:
        wb_offsets = [
            float(wb.get("offset_ms", 0.0)) / eff_speed
            for wb in word_boundaries
            if isinstance(wb, Mapping)
        ]
        wb_ends = [
            (float(wb.get("offset_ms", 0.0)) + float(wb.get("duration_ms", 0.0))) / eff_speed
            for wb in word_boundaries
            if isinstance(wb, Mapping)
        ]
        counts = [len(_WORD_TOKEN_RE.findall(seg)) for seg in segs]
        total_words = sum(counts)
        if (
            len(wb_offsets) >= max(1, sum(counts[:-1]) + 1)
            and abs(len(wb_offsets) - total_words) <= 2
            and wb_ends
        ):
            raw_end = max(wb_ends[-1], wb_offsets[-1], 1.0)
            scale = span_ms / raw_end
            cuts: list[int] = [s_ms]
            cum = 0
            valid = True
            for cnt in counts[:-1]:
                cum += cnt
                if cum >= len(wb_offsets):
                    valid = False
                    break
                cut_ms = s_ms + int(round(wb_offsets[cum] * scale))
                if cut_ms - cuts[-1] < 300:
                    valid = False
                    break
                cuts.append(cut_ms)
            if valid and (e_ms - cuts[-1] >= 300):
                cuts.append(e_ms)
                return [
                    {"startMs": cuts[i], "endMs": cuts[i + 1], "text": segs[i]}
                    for i in range(len(segs))
                ]

    # Fallback: weighted character length allocation (strictly contiguous & monotonic).
    weights = [
        max(1.0, float(len(seg)) + 4.0 * seg.count(",") + 5.0 * seg.count(";"))
        for seg in segs
    ]
    total_w = sum(weights) or float(len(segs))
    cues: list[dict] = []
    cursor = s_ms
    for i, (seg, w) in enumerate(zip(segs, weights)):
        if i == len(segs) - 1:
            next_ms = e_ms
        else:
            rem = len(segs) - 1 - i
            dur_ms = max(250, int(round(span_ms * (w / total_w))))
            next_ms = min(e_ms - rem * 250, cursor + dur_ms)
        cues.append({"startMs": cursor, "endMs": next_ms, "text": seg})
        cursor = next_ms
    return cues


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


_EDGE_VOICE_FALLBACKS: dict[str, tuple[str, ...]] = {
    "en-US-AndrewNeural": ("en-US-AndrewNeural", "en-US-AndrewNeural", "en-US-AriaNeural", "en-US-GuyNeural"),
    "en-US-AriaNeural": ("en-US-AriaNeural", "en-US-AriaNeural", "en-US-AndrewNeural", "en-US-JennyNeural"),
    "en-GB-SoniaNeural": ("en-GB-SoniaNeural", "en-GB-SoniaNeural", "en-GB-LibbyNeural", "en-US-AriaNeural"),
    "en-GB-RyanNeural": ("en-GB-RyanNeural", "en-GB-RyanNeural", "en-GB-ThomasNeural", "en-US-AndrewNeural"),
}
_EDGE_RETRY_BACKOFFS: tuple[float, ...] = (0.8, 1.5, 2.5)


async def _synth_edge_tts(
    sentence: str,
    out_mp3: Path,
    voice: str,
    timeout: float = 30.0,
) -> None:
    import asyncio
    import edge_tts

    proxy = os.environ.get("https_proxy") or os.environ.get("HTTPS_PROXY") or None
    attempts = _EDGE_VOICE_FALLBACKS.get(voice, (voice, voice, voice))
    last_err: Optional[Exception] = None
    out_key = str(out_mp3)
    for idx, candidate_voice in enumerate(attempts):
        _LAST_WORD_BOUNDARIES.pop(out_key, None)
        try:
            comm = edge_tts.Communicate(
                sentence, candidate_voice, rate=PARTA_VOICE_RATE, proxy=proxy
            )
            stream_fn = getattr(comm, "stream", None)
            if callable(stream_fn):
                audio_buf = bytearray()
                boundaries: list[dict[str, Any]] = []

                async def _consume() -> None:
                    async for chunk in stream_fn():
                        if not isinstance(chunk, Mapping):
                            continue
                        ctype = str(chunk.get("type") or "")
                        if ctype == "audio":
                            data = chunk.get("data")
                            if data:
                                audio_buf.extend(data)
                        elif ctype == "WordBoundary":
                            boundaries.append({
                                "offset_ms": int(round(float(chunk.get("offset") or 0) / 10000.0)),
                                "duration_ms": int(round(float(chunk.get("duration") or 0) / 10000.0)),
                                "text": str(chunk.get("text") or ""),
                            })

                await asyncio.wait_for(_consume(), timeout=timeout)
                if not audio_buf:
                    raise RuntimeError("edge-tts produced empty audio")
                with open(out_mp3, "wb") as fp:
                    fp.write(audio_buf)
                if boundaries:
                    _LAST_WORD_BOUNDARIES[out_key] = boundaries
            else:
                await asyncio.wait_for(comm.save(out_key), timeout=timeout)
            if not out_mp3.is_file() or out_mp3.stat().st_size <= 0:
                raise RuntimeError("edge-tts produced empty audio")
            return
        except Exception as exc:
            _LAST_WORD_BOUNDARIES.pop(out_key, None)
            last_err = exc
            if idx < len(attempts) - 1:
                delay = _EDGE_RETRY_BACKOFFS[min(idx, len(_EDGE_RETRY_BACKOFFS) - 1)]
                await asyncio.sleep(delay)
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


async def _report_coverr_download_stat(
    client: Any,
    asset_id: Optional[str],
    headers: Optional[dict[str, str]],
) -> None:
    if not asset_id or not headers:
        return
    try:
        await client.patch(
            f"https://api.coverr.co/videos/{asset_id}/stats/downloads",
            headers=headers,
        )
    except Exception:
        pass


def _extract_pexels_title(video_obj: Mapping[str, Any], fallback: str) -> str:
    page_url = str(video_obj.get("url") or "").strip()
    m = re.search(r"/video/([^/?#]+?)(?:-\d+)?/?(?:[?#]|$)", page_url)
    if m:
        slug = m.group(1).replace("-", " ").replace("_", " ").strip()
        if slug:
            return slug
    return fallback


async def _fetch_pexels_candidates(
    query: str,
    used: set[str],
    *,
    min_duration: float = PARTA_MIN_LONG_CLIP_SEC,
    max_duration: float = PARTA_MAX_CLIP_SEC,
    rotator: Optional["CoverrKeyRotator"] = None,
    use_popular: bool = False,
) -> list[dict]:
    keys = resolve_pexels_keys()
    if not keys or httpx is None:
        return []
    active_rotator = _DEFAULT_PEXELS_ROTATOR if rotator is None else rotator
    attempt_keys = active_rotator.ordered_keys(keys)
    if not attempt_keys:
        return []

    queries = ["popular"] if use_popular else [query.strip()]
    if not use_popular:
        first_word = query.strip().split()[0] if query.strip() else ""
        if first_word and first_word != query.strip():
            queries.append(first_word)

    failed_in_call: set[str] = set()
    try:
        async with httpx.AsyncClient(timeout=12.0, follow_redirects=True) as client:
            for q in queries:
                videos: Optional[list[dict]] = None
                for key in attempt_keys:
                    if key in failed_in_call or active_rotator.is_cooling_down(key):
                        continue
                    headers = {"Authorization": key}
                    if use_popular:
                        url = "https://api.pexels.com/v1/videos/popular"
                        params: dict[str, Any] = {
                            "per_page": 50,
                            "min_width": PARTA_MIN_HD_WIDTH,
                            "min_duration": max(1, int(min_duration)) if min_duration > 0 else 1,
                            "max_duration": max(10, int(max_duration)),
                        }
                    else:
                        url = "https://api.pexels.com/v1/videos/search"
                        params = {
                            "query": q,
                            "orientation": "landscape",
                            "per_page": 50,
                        }
                    try:
                        r = await client.get(url, params=params, headers=headers)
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

                    videos = list(payload.get("videos") or [])
                    break

                if videos is None:
                    if all(
                        k in failed_in_call or active_rotator.is_cooling_down(k)
                        for k in attempt_keys
                    ):
                        return []
                    continue

                candidates: list[dict] = []
                for v in videos:
                    if not isinstance(v, dict):
                        continue
                    vid_id = str(v.get("id") or "").strip()
                    duration = _safe_float(v.get("duration"), 0.0)
                    if duration > max_duration:
                        continue
                    if min_duration > 0 and duration < min_duration:
                        continue

                    raw_files = v.get("video_files") or []
                    hd_files: list[tuple[tuple[int, int, int], int, int, str]] = []
                    lower_files: list[tuple[int, str]] = []
                    for vf in raw_files:
                        if not isinstance(vf, dict):
                            continue
                        link = _normalize_media_url(vf.get("link"))
                        ftype = str(vf.get("file_type") or "").lower()
                        if not link or ("mp4" not in ftype and ".mp4" not in link.lower()):
                            continue
                        w = _safe_int(vf.get("width"), 0)
                        h = _safe_int(vf.get("height"), 0)
                        if _is_hd_landscape(w, h):
                            hd_files.append((_hd_stream_rank(h, w), w, h, link))
                        elif w > 0 and h > 0 and w > h:
                            lower_files.append((h, link))

                    if not hd_files:
                        continue
                    hd_files.sort(key=lambda item: item[0])
                    _, best_w, best_h, primary_url = hd_files[0]

                    fallback_url = _pick_lower_fallback(
                        hd_files, lower_files, primary_url, best_w, best_h
                    )

                    dedup_key = f"pexels:{vid_id}" if vid_id else primary_url
                    if dedup_key in used or primary_url in used:
                        continue

                    poster_url = _normalize_media_url(v.get("image")) or None
                    if not poster_url:
                        pics = v.get("video_pictures") or []
                        if pics and isinstance(pics[0], dict):
                            poster_url = _normalize_media_url(pics[0].get("picture")) or None

                    title = _extract_pexels_title(v, q)
                    tags = [t for t in title.lower().split() if len(t) > 2][:8]
                    candidates.append({
                        "url": primary_url,
                        "fallback_url": fallback_url,
                        "poster_url": poster_url,
                        "kind": "video",
                        "source": "pexels",
                        "asset_id": vid_id or None,
                        "title": title,
                        "description": title,
                        "tags": tags,
                        "query": q,
                        "duration_sec": round(duration, 2) if duration > 0 else 0.0,
                        "width": best_w,
                        "height": best_h,
                    })

                if candidates:
                    return candidates
    except Exception:
        return []
    return []


async def _fetch_pexels_meta(
    query: str,
    used: set[str],
    out_path: Optional[Path] = None,  # 兼容旧签名，绝不写文件
    *,
    min_duration: float = PARTA_MIN_LONG_CLIP_SEC,
    max_duration: float = PARTA_MAX_CLIP_SEC,
    rotator: Optional["CoverrKeyRotator"] = None,
    use_popular: bool = False,
) -> Optional[dict]:
    del out_path
    candidates = await _fetch_pexels_candidates(
        query,
        used,
        min_duration=min_duration,
        max_duration=max_duration,
        rotator=rotator,
        use_popular=use_popular,
    )
    ranked = _rank_long_candidates(
        candidates,
        min_duration=min_duration,
        max_duration=max_duration,
    )
    if not ranked:
        return None
    chosen = ranked[0]
    vid_id = chosen.get("asset_id")
    used.add(f"pexels:{vid_id}" if vid_id else chosen["url"])
    used.add(chosen["url"])
    return chosen


async def _fetch_coverr_candidates(
    query: str,
    used: set[str],
    *,
    min_duration: float = 0.0,
    max_duration: float = PARTA_MAX_CLIP_SEC,
    rotator: Optional["CoverrKeyRotator"] = None,
) -> tuple[list[dict], Optional[dict[str, str]]]:
    keys = resolve_coverr_keys()
    if not keys or httpx is None:
        return [], None
    active_rotator = _DEFAULT_COVERR_ROTATOR if rotator is None else rotator
    attempt_keys = active_rotator.ordered_keys(keys)
    if not attempt_keys:
        return [], None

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
                            params={"query": q, "urls": "true", "page_size": 40},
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
                        return [], None
                    continue

                candidates: list[dict] = []
                for hit in hits:
                    if not isinstance(hit, dict):
                        continue
                    if hit.get("is_vertical") is True:
                        continue
                    max_w = _safe_int(hit.get("max_width") or hit.get("width"), 0)
                    max_h = _safe_int(hit.get("max_height") or hit.get("height"), 0)
                    if max_w > 0 and max_h > 0 and not _is_hd_landscape(max_w, max_h):
                        continue
                    duration = _safe_float(hit.get("duration"), 0.0)
                    if duration > max_duration:
                        continue
                    if min_duration > 0 and duration < min_duration:
                        continue

                    vid_id = str(hit.get("id", "")).strip()
                    urls = hit.get("urls") or {}
                    primary_link = _normalize_media_url(
                        urls.get("mp4") or urls.get("mp4_download") or urls.get("mp4_preview")
                    )
                    preview_link = _normalize_media_url(urls.get("mp4_preview"))
                    fallback_link = preview_link if (preview_link and preview_link != primary_link) else None
                    poster_url = _normalize_media_url(hit.get("thumbnail") or hit.get("poster")) or None
                    dedup_key = f"coverr:{vid_id}" if vid_id else primary_link
                    if not primary_link or _is_image_like_url(primary_link) or dedup_key in used or primary_link in used:
                        continue
                    raw_tags = hit.get("tags") or []
                    tags = [str(t) for t in raw_tags if str(t).strip()][:8]
                    candidates.append({
                        "url": primary_link,
                        "fallback_url": fallback_link,
                        "poster_url": poster_url,
                        "kind": "video",
                        "source": "coverr",
                        "asset_id": vid_id or None,
                        "title": str(hit.get("title") or q).strip(),
                        "description": str(hit.get("description") or "").strip(),
                        "tags": tags,
                        "query": q,
                        "duration_sec": round(duration, 2) if duration > 0 else 0.0,
                        "width": max_w if max_w > 0 else None,
                        "height": max_h if max_h > 0 else None,
                    })

                if candidates:
                    motion_cands = [
                        c for c in candidates
                        if not any(
                            marker in f"{c.get('title', '')} {c.get('description', '')}".lower()
                            for marker in _STATIC_CLIP_MARKERS
                        )
                    ]
                    return (motion_cands if motion_cands else candidates), winning_headers
    except Exception:
        return [], None
    return [], None


async def _fetch_coverr_meta(
    query: str,
    used: set[str],
    out_path: Optional[Path] = None,  # 兼容旧签名，绝不写文件
    *,
    rotator: Optional["CoverrKeyRotator"] = None,
    min_duration: float = 0.0,
    max_duration: float = PARTA_MAX_CLIP_SEC,
) -> Optional[dict]:
    del out_path
    candidates, winning_headers = await _fetch_coverr_candidates(
        query,
        used,
        min_duration=min_duration,
        max_duration=max_duration,
        rotator=rotator,
    )
    ranked = _rank_long_candidates(
        candidates,
        min_duration=min_duration,
        max_duration=max_duration,
    )
    if not ranked:
        return None
    chosen = ranked[0]
    vid_id = chosen.get("asset_id")
    used.add(f"coverr:{vid_id}" if vid_id else chosen["url"])
    used.add(chosen["url"])
    if vid_id and winning_headers is not None and httpx is not None:
        try:
            async with httpx.AsyncClient(timeout=8.0, follow_redirects=True) as client:
                await _report_coverr_download_stat(client, vid_id, winning_headers)
        except Exception:
            pass
    return chosen


async def _fetch_pixabay_candidates(
    query: str,
    used: set[str],
    *,
    min_duration: float = PARTA_MIN_LONG_CLIP_SEC,
    max_duration: float = PARTA_MAX_CLIP_SEC,
    rotator: Optional["CoverrKeyRotator"] = None,
) -> list[dict]:
    keys = resolve_pixabay_keys()
    if not keys or httpx is None:
        return []
    active_rotator = _DEFAULT_PIXABAY_ROTATOR if rotator is None else rotator
    attempt_keys = active_rotator.ordered_keys(keys)
    if not attempt_keys:
        return []

    queries = [query.strip()]
    first_word = query.strip().split()[0] if query.strip() else ""
    if first_word and first_word != query.strip():
        queries.append(first_word)

    failed_in_call: set[str] = set()
    try:
        async with httpx.AsyncClient(timeout=12.0, follow_redirects=True) as client:
            for q in queries:
                hits: Optional[list[dict]] = None
                for key in attempt_keys:
                    if key in failed_in_call or active_rotator.is_cooling_down(key):
                        continue
                    try:
                        r = await client.get(
                            "https://pixabay.com/api/videos/",
                            params={
                                "key": key,
                                "q": q,
                                "video_type": "film",
                                "safesearch": "true",
                                "min_width": PARTA_MIN_HD_WIDTH,
                                "min_height": PARTA_MIN_HD_HEIGHT,
                                "per_page": 50,
                                "page": 1,
                            },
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
                    break

                if hits is None:
                    if all(
                        k in failed_in_call or active_rotator.is_cooling_down(k)
                        for k in attempt_keys
                    ):
                        return []
                    continue

                candidates: list[dict] = []
                for hit in hits:
                    if not isinstance(hit, dict):
                        continue
                    duration = _safe_float(hit.get("duration"), 0.0)
                    if duration > max_duration:
                        continue
                    if min_duration > 0 and duration < min_duration:
                        continue

                    vids = hit.get("videos") or {}
                    hd_tiers: list[tuple[tuple[int, int, int], int, int, str, Optional[str]]] = []
                    lower_tiers: list[tuple[int, str, Optional[str]]] = []
                    for tier_name in ("large", "medium", "small", "tiny"):
                        tier = vids.get(tier_name)
                        if not isinstance(tier, dict):
                            continue
                        link = _normalize_media_url(tier.get("url"))
                        if not link:
                            continue
                        w = _safe_int(tier.get("width"), 0)
                        h = _safe_int(tier.get("height"), 0)
                        thumb = _normalize_media_url(tier.get("thumbnail")) or None
                        if _is_hd_landscape(w, h):
                            hd_tiers.append((_hd_stream_rank(h, w), w, h, link, thumb))
                        else:
                            lower_tiers.append((h, link, thumb))

                    if not hd_tiers:
                        continue
                    hd_tiers.sort(key=lambda item: item[0])
                    _, best_w, best_h, primary_url, poster_url = hd_tiers[0]

                    fallback_url = _pick_lower_fallback(
                        hd_tiers, lower_tiers, primary_url, best_w, best_h
                    )

                    if not poster_url:
                        for tname in ("medium", "small", "large"):
                            tval = vids.get(tname)
                            if isinstance(tval, dict) and tval.get("thumbnail"):
                                poster_url = _normalize_media_url(tval.get("thumbnail")) or None
                                break

                    vid_id = str(hit.get("id") or "").strip()
                    dedup_key = f"pixabay:{vid_id}" if vid_id else primary_url
                    if dedup_key in used or primary_url in used:
                        continue

                    tags = [t.strip() for t in str(hit.get("tags") or "").split(",") if t.strip()][:8]
                    candidates.append({
                        "url": primary_url,
                        "fallback_url": fallback_url,
                        "poster_url": poster_url,
                        "kind": "video",
                        "source": "pixabay",
                        "asset_id": vid_id or None,
                        "title": ", ".join(tags[:3]) or q,
                        "description": ", ".join(tags) or q,
                        "tags": tags,
                        "query": q,
                        "duration_sec": round(duration, 2) if duration > 0 else 0.0,
                        "width": best_w,
                        "height": best_h,
                    })

                if candidates:
                    return candidates
    except Exception:
        return []
    return []


async def _fetch_pixabay_meta(
    query: str,
    used: set[str],
    out_path: Optional[Path] = None,  # 兼容旧签名，绝不写文件
    *,
    min_duration: float = PARTA_MIN_LONG_CLIP_SEC,
    max_duration: float = PARTA_MAX_CLIP_SEC,
    rotator: Optional["CoverrKeyRotator"] = None,
) -> Optional[dict]:
    del out_path
    candidates = await _fetch_pixabay_candidates(
        query,
        used,
        min_duration=min_duration,
        max_duration=max_duration,
        rotator=rotator,
    )
    ranked = _rank_long_candidates(
        candidates,
        min_duration=min_duration,
        max_duration=max_duration,
    )
    if not ranked:
        return None
    chosen = ranked[0]
    vid_id = chosen.get("asset_id")
    used.add(f"pixabay:{vid_id}" if vid_id else chosen["url"])
    used.add(chosen["url"])
    return chosen


def _is_web_playable_video_mime(mime: str, url: str) -> bool:
    m = (mime or "").lower()
    u = (url or "").lower()
    if "ogg" in m or "theora" in m or "quicktime" in m:
        return False
    if u.endswith(".ogv") or u.endswith(".ogg") or u.endswith(".mov"):
        return False
    return ("mp4" in m or "webm" in m or u.endswith(".mp4") or u.endswith(".webm"))


def _has_latin_title(title: str) -> bool:
    """True when title contains meaningful ASCII Latin words and no Hangul/CJK spam."""
    if not title:
        return False
    has_ascii_word = bool(re.search(r"[A-Za-z]{3,}", title))
    has_hangul = bool(re.search(r"[\uac00-\ud7af\u1100-\u11ff\u3130-\u318f]", title))
    return has_ascii_word and not has_hangul


async def _fetch_wikimedia_video_candidates(
    query: str,
    used: set[str],
    *,
    min_duration: float = PARTA_MIN_LONG_CLIP_SEC,
    max_duration: float = PARTA_MAX_CLIP_SEC,
) -> list[dict]:
    """免 Key 兜底：仅检索 Wikimedia Commons 横屏高清 WebM/MP4 视频，绝不使用静态图片。"""
    if httpx is None:
        return []
    headers = {"User-Agent": "OpenCELST/1.0.0 (https://opencelst.cv)"}
    cleaned_query = (query or "").strip()
    if not cleaned_query:
        return []
    search_queries = _expand_search_queries(cleaned_query, max_queries=6)

    try:
        async with httpx.AsyncClient(timeout=12.0, follow_redirects=True, headers=headers) as client:
            for sq in search_queries:
                r = await client.get(
                    "https://commons.wikimedia.org/w/api.php",
                    params={
                        "action": "query",
                        "generator": "search",
                        "gsrsearch": f"{sq} filemime:video/webm",
                        "gsrnamespace": 6,
                        "gsrlimit": 25,
                        "prop": "videoinfo",
                        "viprop": "url|size|mime|dimensions|duration|derivatives",
                        "viurlwidth": 960,
                        "format": "json",
                    },
                )
                r.raise_for_status()
                pages = list((r.json().get("query") or {}).get("pages", {}).values())
                candidates: list[dict] = []
                for page in pages:
                    if not isinstance(page, dict):
                        continue
                    infos = page.get("videoinfo") or []
                    if not infos or not isinstance(infos[0], dict):
                        continue
                    vinfo = infos[0]
                    duration = _safe_float(vinfo.get("duration"), 0.0)
                    if duration > max_duration:
                        continue
                    if min_duration > 0 and duration < min_duration:
                        continue

                    stream_candidates: list[tuple[tuple[int, int, int], int, int, str]] = []
                    lower_streams: list[tuple[int, str]] = []

                    for deriv in vinfo.get("derivatives") or []:
                        if not isinstance(deriv, dict):
                            continue
                        src = _normalize_media_url(deriv.get("src"))
                        dtype = str(deriv.get("type") or "")
                        if not src or not _is_web_playable_video_mime(dtype, src):
                            continue
                        dw = _safe_int(deriv.get("width"), 0)
                        dh = _safe_int(deriv.get("height"), 0)
                        if _is_hd_landscape(dw, dh):
                            stream_candidates.append((_hd_stream_rank(dh, dw), dw, dh, src))
                        elif dw > 0 and dh > 0 and dw > dh:
                            lower_streams.append((dh, src))

                    orig_url = _normalize_media_url(vinfo.get("url"))
                    orig_mime = str(vinfo.get("mime") or "")
                    orig_size = _safe_int(vinfo.get("size"), 0)
                    ow = _safe_int(vinfo.get("width"), 0)
                    oh = _safe_int(vinfo.get("height"), 0)
                    if (
                        orig_url
                        and _is_web_playable_video_mime(orig_mime, orig_url)
                        and (orig_size <= 0 or orig_size <= PARTA_WIKIMEDIA_MAX_ORIG_BYTES)
                    ):
                        if _is_hd_landscape(ow, oh):
                            stream_candidates.append((_hd_stream_rank(oh, ow), ow, oh, orig_url))
                        elif ow > 0 and oh > 0 and ow > oh:
                            lower_streams.append((oh, orig_url))

                    if not stream_candidates:
                        continue
                    stream_candidates.sort(key=lambda item: item[0])
                    _, best_w, best_h, primary_url = stream_candidates[0]

                    fallback_url = _pick_lower_fallback(
                        stream_candidates, lower_streams, primary_url, best_w, best_h
                    )

                    page_id = str(page.get("pageid") or "").strip()
                    dedup_key = f"wikimedia:{page_id}" if page_id else primary_url
                    if dedup_key in used or primary_url in used:
                        continue

                    raw_title = str(page.get("title") or sq).replace("File:", "")
                    clean_title = re.sub(r"\.[a-zA-Z0-9]+$", "", raw_title).replace("_", " ").strip()
                    poster_url = _normalize_media_url(vinfo.get("thumburl")) or None
                    candidates.append({
                        "url": primary_url,
                        "fallback_url": fallback_url,
                        "poster_url": poster_url,
                        "kind": "video",
                        "source": "wikimedia",
                        "asset_id": page_id or None,
                        "title": clean_title or sq,
                        "description": clean_title or sq,
                        "tags": [w for w in clean_title.split() if len(w) > 2][:6],
                        "query": sq,
                        "duration_sec": round(duration, 2) if duration > 0 else 0.0,
                        "width": best_w,
                        "height": best_h,
                    })
                if candidates:
                    latin = [c for c in candidates if _has_latin_title(c["title"])]
                    return latin if latin else candidates
            return []
    except Exception:
        return []


async def _fetch_wikimedia_video_meta(
    query: str,
    used: set[str],
    out_path: Optional[Path] = None,  # 兼容旧签名，绝不写文件
    *,
    min_duration: float = PARTA_MIN_LONG_CLIP_SEC,
    max_duration: float = PARTA_MAX_CLIP_SEC,
) -> Optional[dict]:
    del out_path
    candidates = await _fetch_wikimedia_video_candidates(
        query,
        used,
        min_duration=min_duration,
        max_duration=max_duration,
    )
    ranked = _rank_long_candidates(
        candidates,
        min_duration=min_duration,
        max_duration=max_duration,
    )
    if not ranked:
        return None
    chosen = ranked[0]
    page_id = chosen.get("asset_id")
    used.add(f"wikimedia:{page_id}" if page_id else chosen["url"])
    used.add(chosen["url"])
    return chosen


def _report_picked_meta(
    clips: Sequence[dict],
    theme_name: str,
    on_progress: Optional[Callable[[float, str], None]],
) -> None:
    if on_progress is None:
        return
    valid = [c for c in clips if str(c.get("kind") or "") == "video" and str(c.get("url") or "").strip()]
    if not valid:
        on_progress(0.95, f"未检索到可用高清长视频，已准备渐变背景（{theme_name}）")
        return
    total_dur = sum(_safe_float(c.get("duration_sec"), 0.0) for c in valid)
    if len(valid) == 1:
        dur_str = f"约 {int(round(total_dur))}s · " if total_dur > 0 else ""
        on_progress(0.95, f"已筛选高清长视频（{dur_str}{theme_name}）")
    else:
        dur_str = f"共约 {int(round(total_dur))}s · " if total_dur > 0 else ""
        on_progress(0.95, f"已筛选 {len(valid)} 段高清视频（{dur_str}{theme_name}）")


async def _report_coverr_stats_for_clips(
    clips: Sequence[dict],
    headers_by_asset: Mapping[str, dict[str, str]],
) -> None:
    if not headers_by_asset or httpx is None:
        return
    targets = [
        (str(c.get("asset_id")), headers_by_asset[str(c.get("asset_id"))])
        for c in clips
        if c.get("source") == "coverr" and c.get("asset_id") and str(c.get("asset_id")) in headers_by_asset
    ]
    if not targets:
        return
    try:
        async with httpx.AsyncClient(timeout=8.0, follow_redirects=True) as client:
            for asset_id, headers in targets:
                await _report_coverr_download_stat(client, asset_id, headers)
    except Exception:
        pass


async def _collect_provider_candidates(
    provider: str,
    query: str,
    used: set[str],
    coverr_headers_by_asset: dict[str, dict[str, str]],
    *,
    min_duration: float = 0.0,
    max_duration: float = PARTA_MAX_CLIP_SEC,
) -> list[dict]:
    if provider == "pexels":
        return await _fetch_pexels_candidates(
            query,
            used,
            min_duration=min_duration,
            max_duration=max_duration,
        )
    if provider == "pixabay":
        return await _fetch_pixabay_candidates(
            query,
            used,
            min_duration=min_duration,
            max_duration=max_duration,
        )
    if provider == "coverr":
        cands, winning_headers = await _fetch_coverr_candidates(
            query,
            used,
            min_duration=min_duration,
            max_duration=max_duration,
        )
        if winning_headers:
            for c in cands:
                aid = c.get("asset_id")
                if aid:
                    coverr_headers_by_asset[str(aid)] = winning_headers
        return cands
    if provider == "vimeo":
        return await _fetch_vimeo_candidates(
            query,
            used,
            min_duration=min_duration,
            max_duration=max_duration,
        )
    if provider == "europeana":
        return await _fetch_europeana_candidates(
            query,
            used,
            min_duration=min_duration,
            max_duration=max_duration,
        )
    return []


async def prefetch_random_part_a_clips(
    out_dir: Optional[Path] = None,
    clip_count: int = 1,
    on_progress: Optional[Callable[[float, str], None]] = None,
    target_duration_sec: float = PARTA_TARGET_CLIP_SEC,
) -> dict:
    """随机选择纪录片视觉主题，在已配置主力视频源（Vimeo / Europeana / Coverr）间轮询均衡筛选高清视频直链，未命中降级 Pexels/Pixabay 与 Wikimedia（零 VPS 落盘）。"""
    del out_dir, clip_count
    min_long_sec = _resolve_min_long_clip_sec()
    primary_raw, fallback_raw = _resolve_ai_provider_tiers()
    ai_primary = _rotate_stock_providers(primary_raw)
    other_providers = _rotate_stock_providers(fallback_raw)

    themes = list(DOCUMENTARY_SEED_THEMES)
    random.shuffle(themes)
    selected_themes = themes[:2]
    primary_theme = selected_themes[0][0]

    used: set[str] = set()
    coverr_headers_by_asset: dict[str, dict[str, str]] = {}

    if on_progress is not None:
        on_progress(0.15, f"正在检索高清完整视频（{primary_theme}）...")

    def _is_valid_hd(c: dict) -> bool:
        dur = _safe_float(c.get("duration_sec"), 0.0)
        return dur >= PARTA_FLOOR_MIN_CLIP_SEC or dur == 0.0

    def _covered_duration(items: Sequence[dict]) -> float:
        chosen_cov = _select_cover_clips(
            items,
            target_sec=target_duration_sec,
            max_clips=PARTA_MAX_PLAYLIST_CLIPS,
        )
        return sum(max(0.0, _safe_float(c.get("duration_sec"), 0.0)) for c in chosen_cov)

    def _build_broad_fill_queries(limit: int = 4) -> list[str]:
        extra_queries: list[str] = []
        for t_name, t_qs in themes[2:5]:
            extra_queries.append(random.choice(t_qs) if t_qs else t_name)
        broad_queries = ["nature", "ocean", "forest", "mountain", "sunset", "city", "river"]
        random.shuffle(broad_queries)
        seen_q: set[str] = set()
        out_q: list[str] = []
        for q_item in extra_queries + broad_queries:
            qk = q_item.strip().lower()
            if qk and qk not in seen_q:
                seen_q.add(qk)
                out_q.append(q_item)
            if len(out_q) >= limit:
                break
        return out_q

    async def _finalize_single(chosen: dict, theme_label: str) -> dict:
        await _report_coverr_stats_for_clips([chosen], coverr_headers_by_asset)
        aid = chosen.get("asset_id")
        used.add(f"{chosen['source']}:{aid}" if aid else chosen["url"])
        used.add(chosen["url"])
        _report_picked_meta([chosen], theme_label, on_progress)
        return {
            "theme": theme_label,
            "clips": [chosen],
            "video_source": chosen["source"],
            "keyframes_b64": [],
        }

    # Stage 1: Rotated active primary pool (Vimeo / Europeana / Coverr when Vimeo or Europeana configured;
    # otherwise configured order across Pexels / Pixabay / Coverr).
    # Only direct kind=="video" streams may win early-return; vimeo_embed is held strictly as fallback
    # after Stages 1-3 fail to return any direct MP4/WebM stream.
    embed_fallback_primary: list[dict] = []
    if ai_primary:
        collected_ai_primary: list[dict] = []
        total_steps = max(1, len(selected_themes) * max(1, len(ai_primary)))
        done_steps = 0
        for theme_name, queries in selected_themes:
            shuffled_q = list(queries)
            random.shuffle(shuffled_q)
            search_queries = [shuffled_q[0], theme_name] if shuffled_q else [theme_name]
            for provider in ai_primary:
                provider_valid_hd: list[dict] = []
                for q in search_queries[:2]:
                    cands = await _collect_provider_candidates(
                        provider,
                        q,
                        used,
                        coverr_headers_by_asset,
                        min_duration=0.0,
                        max_duration=PARTA_MAX_CLIP_SEC,
                    )
                    valid_hd = [c for c in cands if _is_valid_hd(c)]
                    if not valid_hd:
                        continue
                    direct_hd = [c for c in valid_hd if _is_direct_video_candidate(c)]
                    embed_hd = [c for c in valid_hd if not _is_direct_video_candidate(c)]
                    if embed_hd:
                        embed_fallback_primary.extend(embed_hd)
                    if not direct_hd:
                        continue
                    collected_ai_primary.extend(direct_hd)
                    provider_valid_hd.extend(direct_hd)
                    complete_ranked = _rank_long_candidates(
                        direct_hd,
                        target_sec=target_duration_sec,
                        min_duration=target_duration_sec,
                        max_duration=PARTA_MAX_CLIP_SEC,
                    )
                    if complete_ranked:
                        return await _finalize_single(complete_ranked[0], theme_name)
                # Fast Path B: allow the rotated primary provider's motion clips (e.g. Coverr 20-30s)
                # to win its turn as soon as they cover target_duration_sec.
                if provider_valid_hd and _covered_duration(provider_valid_hd) >= target_duration_sec:
                    picked_prov = _select_cover_clips(
                        provider_valid_hd,
                        target_sec=target_duration_sec,
                        max_clips=PARTA_MAX_PLAYLIST_CLIPS,
                    )
                    if picked_prov:
                        await _report_coverr_stats_for_clips(picked_prov, coverr_headers_by_asset)
                        for item in picked_prov:
                            aid = item.get("asset_id")
                            used.add(f"{item['source']}:{aid}" if aid else item["url"])
                            used.add(item["url"])
                        _report_picked_meta(picked_prov, theme_name, on_progress)
                        return {
                            "theme": theme_name,
                            "clips": picked_prov,
                            "video_source": provider,
                            "keyframes_b64": [],
                        }
                done_steps += 1
                if on_progress is not None:
                    on_progress(
                        min(0.45, 0.15 + (done_steps / total_steps) * 0.30),
                        f"正在筛选 {provider} 高清完整视频（{theme_name}）...",
                    )

        # Up to 2 broad queries across ai_primary looking for a complete single direct video.
        broad_for_complete = ["nature", "ocean", "forest", "city", "mountain", "river"]
        random.shuffle(broad_for_complete)
        for q_broad in broad_for_complete[:2]:
            for provider in ai_primary:
                cands = await _collect_provider_candidates(
                    provider,
                    q_broad,
                    used,
                    coverr_headers_by_asset,
                    min_duration=0.0,
                    max_duration=PARTA_MAX_CLIP_SEC,
                )
                valid_hd = [c for c in cands if _is_valid_hd(c)]
                if not valid_hd:
                    continue
                direct_hd = [c for c in valid_hd if _is_direct_video_candidate(c)]
                embed_hd = [c for c in valid_hd if not _is_direct_video_candidate(c)]
                if embed_hd:
                    embed_fallback_primary.extend(embed_hd)
                if not direct_hd:
                    continue
                collected_ai_primary.extend(direct_hd)
                complete_ranked = _rank_long_candidates(
                    direct_hd,
                    target_sec=target_duration_sec,
                    min_duration=target_duration_sec,
                    max_duration=PARTA_MAX_CLIP_SEC,
                )
                if complete_ranked:
                    return await _finalize_single(complete_ranked[0], primary_theme)

        if collected_ai_primary:
            near_full_ranked = _rank_long_candidates(
                collected_ai_primary,
                target_sec=target_duration_sec,
                min_duration=min_long_sec,
                max_duration=PARTA_MAX_CLIP_SEC,
            )
            if near_full_ranked:
                return await _finalize_single(near_full_ranked[0], primary_theme)

            if _covered_duration(collected_ai_primary) < target_duration_sec:
                for q_fill in _build_broad_fill_queries(limit=2):
                    if _covered_duration(collected_ai_primary) >= target_duration_sec:
                        break
                    for provider in ai_primary:
                        cands = await _collect_provider_candidates(
                            provider,
                            q_fill,
                            used,
                            coverr_headers_by_asset,
                            min_duration=0.0,
                            max_duration=PARTA_MAX_CLIP_SEC,
                        )
                        valid_hd = [c for c in cands if _is_valid_hd(c)]
                        if not valid_hd:
                            continue
                        direct_hd = [c for c in valid_hd if _is_direct_video_candidate(c)]
                        embed_hd = [c for c in valid_hd if not _is_direct_video_candidate(c)]
                        if embed_hd:
                            embed_fallback_primary.extend(embed_hd)
                        if not direct_hd:
                            continue
                        collected_ai_primary.extend(direct_hd)
                        complete_ranked = _rank_long_candidates(
                            direct_hd,
                            target_sec=target_duration_sec,
                            min_duration=target_duration_sec,
                            max_duration=PARTA_MAX_CLIP_SEC,
                        )
                        if complete_ranked:
                            return await _finalize_single(complete_ranked[0], primary_theme)
                        if _covered_duration(collected_ai_primary) >= target_duration_sec:
                            break

            picked_ai = _select_cover_clips(
                collected_ai_primary,
                target_sec=target_duration_sec,
                max_clips=PARTA_MAX_PLAYLIST_CLIPS,
            )
            if picked_ai:
                await _report_coverr_stats_for_clips(picked_ai, coverr_headers_by_asset)
                sources_used = sorted({str(c.get("source") or "stock") for c in picked_ai})
                _report_picked_meta(picked_ai, primary_theme, on_progress)
                return {
                    "theme": primary_theme,
                    "clips": picked_ai,
                    "video_source": "+".join(sources_used),
                    "keyframes_b64": [],
                }

    # Stage 2: Secondary configured providers (e.g. Pexels / Pixabay when primary pool returned empty).
    collected_secondary_hd: list[dict] = []
    if other_providers:
        total_steps = max(1, len(selected_themes) * max(1, len(other_providers)))
        done_steps = 0
        for theme_name, queries in selected_themes:
            shuffled_q = list(queries)
            random.shuffle(shuffled_q)
            search_queries = [shuffled_q[0], theme_name] if shuffled_q else [theme_name]
            for provider in other_providers:
                for q in search_queries[:2]:
                    cands = await _collect_provider_candidates(
                        provider,
                        q,
                        used,
                        coverr_headers_by_asset,
                        min_duration=0.0,
                        max_duration=PARTA_MAX_CLIP_SEC,
                    )
                    valid_hd = [c for c in cands if _is_valid_hd(c)]
                    if not valid_hd:
                        continue
                    collected_secondary_hd.extend(valid_hd)
                    complete_ranked = _rank_long_candidates(
                        valid_hd,
                        target_sec=target_duration_sec,
                        min_duration=target_duration_sec,
                        max_duration=PARTA_MAX_CLIP_SEC,
                    )
                    if complete_ranked:
                        return await _finalize_single(complete_ranked[0], theme_name)
                done_steps += 1
                if on_progress is not None:
                    on_progress(
                        min(0.55, 0.25 + (done_steps / total_steps) * 0.30),
                        f"正在筛选 {provider} 高清长视频（{theme_name}）...",
                    )

        if collected_secondary_hd:
            near_full_ranked = _rank_long_candidates(
                collected_secondary_hd,
                target_sec=target_duration_sec,
                min_duration=min_long_sec,
                max_duration=PARTA_MAX_CLIP_SEC,
            )
            if near_full_ranked:
                return await _finalize_single(near_full_ranked[0], primary_theme)

        if "pexels" in other_providers:
            pop_cands = await _fetch_pexels_candidates(
                "popular",
                used,
                min_duration=min_long_sec,
                max_duration=PARTA_MAX_CLIP_SEC,
                use_popular=True,
            )
            pop_ranked = _rank_long_candidates(
                pop_cands,
                target_sec=target_duration_sec,
                min_duration=min_long_sec,
                max_duration=PARTA_MAX_CLIP_SEC,
            )
            if pop_ranked:
                chosen = pop_ranked[0]
                return await _finalize_single(chosen, chosen.get("title") or primary_theme)

    # Stage 3: Keyless Wikimedia Commons HD video fallback.
    if on_progress is not None:
        on_progress(0.62, "正在尝试 Wikimedia 完整高清视频源...")
    wiki_keywords: list[str] = []
    seen_wk: set[str] = set()
    for t_name, t_qs in selected_themes:
        for cand_q in ([t_name] + list(t_qs[:1])):
            qk = cand_q.strip().lower()
            if qk and qk not in seen_wk:
                seen_wk.add(qk)
                wiki_keywords.append(cand_q)
    doc_wiki_keywords = ["ocean", "mountain", "forest", "river", "sunset", "garden", "birds", "city"]
    random.shuffle(doc_wiki_keywords)
    for kw in doc_wiki_keywords:
        qk = kw.strip().lower()
        if qk not in seen_wk:
            seen_wk.add(qk)
            wiki_keywords.append(kw)
    for kw in wiki_keywords[:5]:
        w_cands = await _fetch_wikimedia_video_candidates(
            kw,
            used,
            min_duration=PARTA_RELAXED_MIN_CLIP_SEC,
            max_duration=PARTA_MAX_CLIP_SEC,
        )
        if not w_cands:
            continue
        collected_secondary_hd.extend(w_cands)
        long_wiki = _rank_long_candidates(
            w_cands,
            target_sec=target_duration_sec,
            min_duration=min_long_sec,
            max_duration=PARTA_MAX_CLIP_SEC,
        )
        if long_wiki:
            chosen = long_wiki[0]
            used.add(f"wikimedia:{chosen.get('asset_id')}" if chosen.get("asset_id") else chosen["url"])
            used.add(chosen["url"])
            _report_picked_meta([chosen], kw, on_progress)
            return {
                "theme": chosen.get("title") or kw,
                "clips": [chosen],
                "video_source": "wikimedia",
                "keyframes_b64": [],
            }

    if other_providers and _covered_duration(collected_secondary_hd) < target_duration_sec:
        for q_fill in _build_broad_fill_queries(limit=4):
            if _covered_duration(collected_secondary_hd) >= target_duration_sec:
                break
            for provider in other_providers:
                cands = await _collect_provider_candidates(
                    provider,
                    q_fill,
                    used,
                    coverr_headers_by_asset,
                    min_duration=0.0,
                    max_duration=PARTA_MAX_CLIP_SEC,
                )
                valid_hd = [c for c in cands if _is_valid_hd(c)]
                if not valid_hd:
                    continue
                collected_secondary_hd.extend(valid_hd)
                long_ranked = _rank_long_candidates(
                    valid_hd,
                    target_sec=target_duration_sec,
                    min_duration=min_long_sec,
                    max_duration=PARTA_MAX_CLIP_SEC,
                )
                if long_ranked:
                    return await _finalize_single(long_ranked[0], primary_theme)
                if _covered_duration(collected_secondary_hd) >= target_duration_sec:
                    break

    if collected_secondary_hd:
        picked = _select_cover_clips(
            collected_secondary_hd,
            target_sec=target_duration_sec,
            max_clips=PARTA_MAX_PLAYLIST_CLIPS,
        )
        if picked:
            await _report_coverr_stats_for_clips(picked, coverr_headers_by_asset)
            sources_used = sorted({str(c.get("source") or "stock") for c in picked})
            _report_picked_meta(picked, primary_theme, on_progress)
            return {
                "theme": primary_theme,
                "clips": picked,
                "video_source": "+".join(sources_used),
                "keyframes_b64": [],
            }

    # Stage 3.5: Vimeo embed fallback only when all direct MP4/WebM stages returned empty.
    if embed_fallback_primary:
        ranked_embed = _rank_long_candidates(
            embed_fallback_primary,
            target_sec=target_duration_sec,
            min_duration=min_long_sec,
            max_duration=PARTA_MAX_CLIP_SEC,
        )
        if ranked_embed:
            return await _finalize_single(ranked_embed[0], primary_theme)
        picked_embed = _select_cover_clips(
            embed_fallback_primary,
            target_sec=target_duration_sec,
            max_clips=PARTA_MAX_PLAYLIST_CLIPS,
        )
        if picked_embed:
            sources_used = sorted({str(c.get("source") or "vimeo") for c in picked_embed})
            _report_picked_meta(picked_embed, primary_theme, on_progress)
            return {
                "theme": primary_theme,
                "clips": picked_embed,
                "video_source": "+".join(sources_used),
                "keyframes_b64": [],
            }

    # Stage 4: Offline / all video APIs unavailable -> gradient fallback (never static images).
    _report_picked_meta([], primary_theme, on_progress)
    return {
        "theme": primary_theme,
        "clips": [{
            "url": "",
            "fallback_url": None,
            "poster_url": None,
            "kind": "none",
            "source": "gradient_fallback",
            "asset_id": None,
            "title": primary_theme,
            "description": f"scenic {primary_theme}",
            "tags": primary_theme.split(),
            "query": primary_theme,
        }],
        "video_source": "gradient_fallback",
        "keyframes_b64": [],
    }


def _build_playlist_clip_entry(chosen: dict, start_ms: int, end_ms: int) -> dict:
    provider = str(chosen.get("source") or "pexels")
    raw_kind = str(chosen.get("kind") or "video").strip().lower()
    kind = "vimeo_embed" if raw_kind == "vimeo_embed" else "video"
    entry: dict = {
        "url": str(chosen["url"]).strip(),
        "kind": kind,
        "startMs": int(start_ms),
        "endMs": int(end_ms),
        "provider": provider,
    }
    if chosen.get("fallback_url"):
        entry["fallbackUrl"] = str(chosen["fallback_url"]).strip()
    if chosen.get("embed_url"):
        entry["embedUrl"] = str(chosen["embed_url"]).strip()
    if chosen.get("poster_url"):
        entry["posterUrl"] = str(chosen["poster_url"]).strip()
    if chosen.get("asset_id"):
        entry["assetId"] = str(chosen["asset_id"]).strip()
    if chosen.get("title"):
        entry["title"] = str(chosen["title"]).strip()
    dur_sec = _safe_float(chosen.get("duration_sec"), 0.0)
    if dur_sec > 0:
        entry["durationSec"] = round(dur_sec, 2)
    w = _safe_int(chosen.get("width"), 0)
    h = _safe_int(chosen.get("height"), 0)
    if w > 0 and h > 0:
        entry["width"] = w
        entry["height"] = h
    return entry


def assemble_clip_playlist_source(slots: list[dict], clips: list[dict], total_sec: float) -> dict:
    """根据总时长与高清视频直链元数据拼装连续、无静态图的 partA.videoSource 对象。"""
    valid_clips = [
        c for c in (clips or [])
        if isinstance(c, dict)
        and str(c.get("kind") or "video").strip().lower() in PLAYABLE_VIDEO_KINDS
        and str(c.get("url") or "").strip()
    ]
    total_ms = int(round(max(_safe_float(total_sec, 0.0), 0.0) * 1000))
    if total_ms <= 0 and slots:
        last_slot = slots[-1]
        total_ms = int(last_slot.get("speech_start_ms", 0)) + int(
            round(_safe_float(last_slot.get("slot_sec"), 0.0) * 1000)
        )

    if not valid_clips or total_ms <= 0:
        return {
            "provider": "stock_playlist",
            "mode": "clip_playlist",
            "hasAudioTrack": False,
            "durationMs": total_ms,
            "clips": [],
        }

    eff_total_sec = total_ms / 1000.0
    first_dur = _safe_float(valid_clips[0].get("duration_sec"), 0.0)
    single_threshold = min(PARTA_MIN_LONG_CLIP_SEC, max(eff_total_sec * 0.75, 1.0))
    single_cover_threshold = max(single_threshold, eff_total_sec * 0.90)

    # Single long HD video covers the entire ~1 minute Part A without chopping.
    if len(valid_clips) == 1 or first_dur >= single_cover_threshold:
        chosen = valid_clips[0]
        provider = str(chosen.get("source") or "pexels")
        return {
            "provider": provider,
            "mode": "clip_playlist",
            "hasAudioTrack": False,
            "durationMs": total_ms,
            "clips": [_build_playlist_clip_entry(chosen, 0, total_ms)],
        }

    # Multi-clip contiguous coverage (minimal prefix up to PARTA_MAX_PLAYLIST_CLIPS HD videos, strictly gapless).
    picked: list[dict] = []
    acc_dur = 0.0
    has_any_dur = any(_safe_float(c.get("duration_sec"), 0.0) > 0 for c in valid_clips)
    for c in valid_clips:
        picked.append(c)
        acc_dur += max(0.0, _safe_float(c.get("duration_sec"), 0.0))
        if len(picked) >= PARTA_MAX_PLAYLIST_CLIPS or (has_any_dur and acc_dur >= eff_total_sec):
            break

    weights = [
        _safe_float(c.get("duration_sec"), 0.0) if _safe_float(c.get("duration_sec"), 0.0) > 0 else 1.0
        for c in picked
    ]
    weight_sum = sum(weights) or float(len(picked))

    playlist_clips: list[dict] = []
    providers_used: set[str] = set()
    cursor_ms = 0
    for i, (chosen, w) in enumerate(zip(picked, weights)):
        if i == len(picked) - 1:
            end_ms = total_ms
        else:
            span_ms = max(1, int(round(total_ms * (w / weight_sum))))
            remaining_clips = len(picked) - 1 - i
            end_ms = min(total_ms - remaining_clips, cursor_ms + span_ms)
        provider = str(chosen.get("source") or "pexels")
        providers_used.add(provider)
        playlist_clips.append(_build_playlist_clip_entry(chosen, cursor_ms, end_ms))
        cursor_ms = end_ms

    primary_provider = next(iter(providers_used)) if len(providers_used) == 1 else "stock_playlist"
    return {
        "provider": primary_provider,
        "mode": "clip_playlist",
        "hasAudioTrack": False,
        "durationMs": total_ms,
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
        sentence_boundaries = [
            _LAST_WORD_BOUNDARIES.pop(str(sp), [])
            for sp in sent_mp3s
        ]
        raw_durations: list[float] = [
            await _probe_duration_async(sp) for sp in sent_mp3s
        ]
        if on_progress is not None:
            on_progress(0.55, "正在计算毫秒级字幕时间轴...")

        plan = plan_timeline(raw_durations)
        speed = plan["speed"]
        slots = plan["slots"]
        total_sec = plan["total_sec"]
        subtitles: list[dict] = []
        for i, slot in enumerate(slots):
            segs = split_subtitle_segments(sentences[i])
            subtitles.extend(
                align_sub_cues(
                    segs,
                    int(slot["speech_start_ms"]),
                    int(slot["speech_end_ms"]),
                    word_boundaries=sentence_boundaries[i],
                    speed=speed,
                )
            )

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


async def build_part_a_video(
    part_a_text: str,
    out_dir: Path,
    scene_queries: Optional[list[str]] = None,
) -> dict:
    sentences = split_sentences(part_a_text)
    if not sentences:
        raise ValueError("partA.text is empty")

    min_long_sec = _resolve_min_long_clip_sec()
    candidate_queries: list[str] = []
    if scene_queries:
        candidate_queries.extend(str(q).strip() for q in scene_queries if str(q).strip())
    candidate_queries.append(extract_scene_query(part_a_text))
    if not candidate_queries:
        candidate_queries = ["nature park"]

    primary_raw, fallback_raw = _resolve_ai_provider_tiers()
    ai_primary = _rotate_stock_providers(primary_raw)
    other_providers = _rotate_stock_providers(fallback_raw)

    used: set[str] = set()
    coverr_headers_by_asset: dict[str, dict[str, str]] = {}
    clips: list[dict] = []
    sources_used: set[str] = set()

    def _is_valid_hd(c: dict) -> bool:
        dur = _safe_float(c.get("duration_sec"), 0.0)
        return dur >= PARTA_FLOOR_MIN_CLIP_SEC or dur == 0.0

    def _covered_duration(items: Sequence[dict]) -> float:
        chosen_cov = _select_cover_clips(
            items,
            target_sec=PARTA_TARGET_CLIP_SEC,
            max_clips=PARTA_MAX_PLAYLIST_CLIPS,
        )
        return sum(max(0.0, _safe_float(c.get("duration_sec"), 0.0)) for c in chosen_cov)

    async def _search_tier(providers: Sequence[str], *, allow_multi: bool) -> tuple[list[dict], set[str], list[dict]]:
        if not providers:
            return [], set(), []
        collected_tier: list[dict] = []
        embed_tier: list[dict] = []
        for provider in providers:
            provider_valid_hd: list[dict] = []
            for q in candidate_queries[:3]:
                cands = await _collect_provider_candidates(
                    provider,
                    q,
                    used,
                    coverr_headers_by_asset,
                    min_duration=0.0,
                    max_duration=PARTA_MAX_CLIP_SEC,
                )
                valid_hd = [c for c in cands if _is_valid_hd(c)]
                if not valid_hd:
                    continue
                direct_hd = [c for c in valid_hd if _is_direct_video_candidate(c)]
                embed_hd = [c for c in valid_hd if not _is_direct_video_candidate(c)]
                if embed_hd:
                    embed_tier.extend(embed_hd)
                if not direct_hd:
                    continue
                collected_tier.extend(direct_hd)
                provider_valid_hd.extend(direct_hd)
                complete_ranked = _rank_long_candidates(
                    direct_hd,
                    target_sec=PARTA_TARGET_CLIP_SEC,
                    min_duration=PARTA_TARGET_CLIP_SEC,
                    max_duration=PARTA_MAX_CLIP_SEC,
                )
                if complete_ranked:
                    chosen = complete_ranked[0]
                    await _report_coverr_stats_for_clips([chosen], coverr_headers_by_asset)
                    return [chosen], {str(chosen["source"])}, embed_tier
            if provider_valid_hd and _covered_duration(provider_valid_hd) >= PARTA_TARGET_CLIP_SEC and allow_multi:
                picked_prov = _select_cover_clips(
                    provider_valid_hd,
                    target_sec=PARTA_TARGET_CLIP_SEC,
                    max_clips=PARTA_MAX_PLAYLIST_CLIPS,
                )
                if picked_prov:
                    await _report_coverr_stats_for_clips(picked_prov, coverr_headers_by_asset)
                    return picked_prov, {str(c.get("source") or provider) for c in picked_prov}, embed_tier

        if collected_tier:
            near_full_ranked = _rank_long_candidates(
                collected_tier,
                target_sec=PARTA_TARGET_CLIP_SEC,
                min_duration=min_long_sec,
                max_duration=PARTA_MAX_CLIP_SEC,
            )
            if near_full_ranked:
                chosen = near_full_ranked[0]
                await _report_coverr_stats_for_clips([chosen], coverr_headers_by_asset)
                return [chosen], {str(chosen["source"])}, embed_tier
            if allow_multi:
                picked = _select_cover_clips(
                    collected_tier,
                    target_sec=PARTA_TARGET_CLIP_SEC,
                    max_clips=PARTA_MAX_PLAYLIST_CLIPS,
                )
                if picked:
                    await _report_coverr_stats_for_clips(picked, coverr_headers_by_asset)
                    return picked, {str(c.get("source") or "stock") for c in picked}, embed_tier
        return [], set(), embed_tier

    # 1) Rotated active primary pool (Vimeo / Europeana / Coverr when Vimeo or Europeana configured).
    embed_fallback: list[dict] = []
    clips, sources_used, primary_embeds = await _search_tier(ai_primary, allow_multi=True)
    embed_fallback.extend(primary_embeds)

    # 2) Secondary configured providers (e.g. Pexels / Pixabay).
    if not clips and other_providers:
        clips, sources_used, secondary_embeds = await _search_tier(other_providers, allow_multi=True)
        embed_fallback.extend(secondary_embeds)

    # 3) Keyless Wikimedia HD video fallback.
    if not clips:
        for q in candidate_queries[:2]:
            meta = await _fetch_wikimedia_video_meta(
                q,
                used,
                min_duration=PARTA_RELAXED_MIN_CLIP_SEC,
                max_duration=PARTA_MAX_CLIP_SEC,
            )
            if meta:
                clips = [meta]
                sources_used.add("wikimedia")
                break

    # 3.5) Vimeo embed fallback only when no direct MP4/WebM stream was found anywhere.
    if not clips and embed_fallback:
        ranked_embed = _rank_long_candidates(
            embed_fallback,
            target_sec=PARTA_TARGET_CLIP_SEC,
            min_duration=min_long_sec,
            max_duration=PARTA_MAX_CLIP_SEC,
        )
        picked_embed = [ranked_embed[0]] if ranked_embed else _select_cover_clips(
            embed_fallback,
            target_sec=PARTA_TARGET_CLIP_SEC,
            max_clips=PARTA_MAX_PLAYLIST_CLIPS,
        )
        if picked_embed:
            clips = picked_embed
            sources_used = {str(c.get("source") or "vimeo") for c in picked_embed}

    if not clips:
        sources_used.add("gradient_fallback")
        clips = [{
            "url": "",
            "fallback_url": None,
            "poster_url": None,
            "kind": "none",
            "source": "gradient_fallback",
            "query": candidate_queries[0],
        }]

    prefetched = {
        "theme": "custom",
        "clips": clips,
        "video_source": "+".join(sorted(sources_used)) or "gradient_fallback",
        "keyframes_b64": [],
    }
    return await build_part_a_audio_and_playlist(part_a_text, out_dir, prefetched)


# ---------------------------------------------------------------------------
# R2 self-hosted Part A muted 720p MP4 pipeline (download -> trim -> transcode -> verify -> upload)
# ---------------------------------------------------------------------------

def _get_r2_client_default() -> Any:
    try:
        from server import r2_storage as _r2_mod
    except ImportError:
        import r2_storage as _r2_mod  # type: ignore[no-redef]
    return _r2_mod.get_r2_client()


def is_r2_part_a_hosting_ready(r2_client: Optional[Any] = None) -> bool:
    """Return True iff ffmpeg, ffprobe, and an HTTPS public R2 download domain are ready."""
    if not shutil.which("ffmpeg") or not shutil.which("ffprobe"):
        return False
    try:
        r2 = r2_client if r2_client is not None else _get_r2_client_default()
        return bool(r2.has_public_mirror())
    except Exception:
        return False


def build_r2_hosted_video_source(
    hosted_url: str,
    duration_sec: float,
    *,
    width: int = PARTA_HOSTED_WIDTH,
    height: int = PARTA_HOSTED_HEIGHT,
    asset_id: str = "",
) -> dict[str, Any]:
    """Build manifest `partA.videoSource` pointing exclusively to our R2 download URL."""
    url = str(hosted_url or "").strip()
    if not url.startswith("https://"):
        raise ValueError(f"hosted_url must be https://, got {url!r}")
    dur = max(1.0, float(duration_sec))
    total_ms = int(round(dur * 1000))
    clip: dict[str, Any] = {
        "url": url,
        "kind": "video",
        "startMs": 0,
        "endMs": total_ms,
        "provider": "r2",
        "width": int(width),
        "height": int(height),
        "durationSec": round(dur, 2),
    }
    if asset_id:
        clip["assetId"] = str(asset_id).strip()
    return {
        "provider": "r2",
        "mode": "clip_playlist",
        "hasAudioTrack": False,
        "durationMs": total_ms,
        "url": url,
        "clips": [clip],
    }


async def _probe_video_streams_async(path: Path) -> dict[str, Any]:
    """Probe duration, dimensions, codec, and stream counts via ffprobe."""
    rc, out, _err = await _run_subprocess_async(
        [
            "ffprobe",
            "-v",
            "error",
            "-show_format",
            "-show_streams",
            "-of",
            "json",
            str(path),
        ],
        timeout=20.0,
        capture_output=True,
    )
    if rc != 0:
        return {
            "duration": 0.0,
            "width": 0,
            "height": 0,
            "vcodec": "",
            "video_streams": 0,
            "audio_streams": 0,
        }
    try:
        info = json.loads(out.decode("utf-8", "replace"))
    except Exception:
        return {
            "duration": 0.0,
            "width": 0,
            "height": 0,
            "vcodec": "",
            "video_streams": 0,
            "audio_streams": 0,
        }
    streams = info.get("streams") or []
    fmt = info.get("format") or {}
    video_streams = [s for s in streams if isinstance(s, dict) and s.get("codec_type") == "video"]
    audio_streams = [s for s in streams if isinstance(s, dict) and s.get("codec_type") == "audio"]
    dur = _safe_float(fmt.get("duration"), 0.0)
    w = 0
    h = 0
    vcodec = ""
    if video_streams:
        vs = video_streams[0]
        w = _safe_int(vs.get("width"), 0)
        h = _safe_int(vs.get("height"), 0)
        vcodec = str(vs.get("codec_name") or "").strip().lower()
        if dur <= 0:
            dur = _safe_float(vs.get("duration"), 0.0)
    return {
        "duration": dur,
        "width": w,
        "height": h,
        "vcodec": vcodec,
        "video_streams": len(video_streams),
        "audio_streams": len(audio_streams),
    }


def _candidate_download_urls(clip: Mapping[str, Any]) -> list[str]:
    primary = str(clip.get("url") or "").strip()
    fallback = str(clip.get("fallback_url") or clip.get("fallbackUrl") or "").strip()
    urls: list[str] = []
    # Prefer lighter 720p/1080p stream before 4K/2160p to stay well within VPS RAM/time budgets.
    prim_low = primary.lower()
    if fallback and any(tag in prim_low for tag in ("2160", "4k", "uhd")):
        urls.extend([fallback, primary])
    else:
        urls.extend([primary, fallback])
    out: list[str] = []
    seen: set[str] = set()
    for u in urls:
        if not u or not u.startswith(("http://", "https://")):
            continue
        low = u.lower()
        if "player.vimeo.com/" in low or _is_image_like_url(u):
            continue
        if u not in seen:
            seen.add(u)
            out.append(u)
    return out


async def _download_clip_to_file(
    clip: Mapping[str, Any],
    dest: Path,
    *,
    timeout_sec: float = 45.0,
    max_bytes: int = PARTA_MAX_SOURCE_CLIP_BYTES,
) -> Optional[dict[str, Any]]:
    if httpx is None:
        return None
    kind = str(clip.get("kind") or "video").strip().lower()
    if kind != "video":
        return None
    cand_urls = _candidate_download_urls(clip)
    if not cand_urls:
        return None
    headers = {
        "User-Agent": (
            "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
            "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
        ),
        "Accept": "video/*,*/*;q=0.8",
    }
    for url in cand_urls:
        deadline = time.monotonic() + max(10.0, float(timeout_sec))
        try:
            async with httpx.AsyncClient(
                follow_redirects=True,
                timeout=httpx.Timeout(connect=12.0, read=25.0, write=10.0, pool=10.0),
            ) as client:
                async with client.stream("GET", url, headers=headers) as resp:
                    if resp.status_code not in (200, 206):
                        continue
                    ctype = str(resp.headers.get("content-type") or "").strip().lower()
                    if ctype.startswith(("text/", "application/json", "image/", "application/xml")):
                        continue
                    clen = _safe_int(resp.headers.get("content-length"), 0)
                    if clen > max_bytes:
                        continue
                    total = 0
                    with dest.open("wb") as fh:
                        async for chunk in resp.aiter_bytes(chunk_size=65536):
                            if not chunk:
                                continue
                            if time.monotonic() > deadline:
                                raise TimeoutError("clip download deadline exceeded")
                            total += len(chunk)
                            if total > max_bytes:
                                raise ValueError("clip exceeds max_bytes")
                            fh.write(chunk)
            if total < 16 * 1024:
                dest.unlink(missing_ok=True)
                continue
            probe = await _probe_video_streams_async(dest)
            if (
                probe["video_streams"] >= 1
                and probe["width"] >= 320
                and probe["height"] >= 180
                and probe["duration"] >= 3.0
            ):
                return {**probe, "url": url, "size_bytes": total}
            dest.unlink(missing_ok=True)
        except Exception:
            dest.unlink(missing_ok=True)
            continue
    return None


async def transcode_clips_to_muted_720p_mp4(
    clip_paths: Sequence[Path],
    out_mp4: Path,
    target_duration_sec: float,
    *,
    is_cancelled: Optional[Callable[[], bool]] = None,
) -> dict[str, Any]:
    """Trim/loop/concat downloaded clips into a muted 1280x720 H.264 faststart MP4."""
    if not clip_paths:
        raise ValueError("clip_paths is empty")
    if is_cancelled is not None and is_cancelled():
        raise asyncio.CancelledError()
    target_sec = max(10.0, min(120.0, float(target_duration_sec)))
    out_mp4.parent.mkdir(parents=True, exist_ok=True)

    probed_clips: list[tuple[Path, float]] = []
    for cp in clip_paths:
        info = await _probe_video_streams_async(Path(cp))
        if info["video_streams"] < 1 or info["duration"] <= 0.5:
            continue
        probed_clips.append((Path(cp), float(info["duration"])))
    if not probed_clips:
        raise RuntimeError("没有可用的有效视频流用于转码")

    vf_norm = (
        f"scale={PARTA_HOSTED_WIDTH}:{PARTA_HOSTED_HEIGHT}:"
        f"force_original_aspect_ratio=increase,"
        f"crop={PARTA_HOSTED_WIDTH}:{PARTA_HOSTED_HEIGHT},"
        f"fps={PARTA_HOSTED_FPS},setsar=1,format=yuv420p"
    )
    preset = os.environ.get("PARTA_X264_PRESET", "ultrafast").strip() or "ultrafast"
    encode_args = [
        "-an",
        "-c:v", "libx264",
        "-preset", preset,
        "-crf", "24",
        "-maxrate", "1500k",
        "-bufsize", "3000k",
        "-profile:v", "main",
        "-level", "3.1",
        "-g", "50",
        "-keyint_min", "25",
        "-pix_fmt", "yuv420p",
        "-movflags", "+faststart",
        "-threads", "1",
        str(out_mp4),
    ]

    if len(probed_clips) == 1:
        single_path, single_dur = probed_clips[0]
        cmd = ["ffmpeg", "-y", "-threads", "1"]
        if single_dur >= target_sec:
            if single_dur - 2.0 >= target_sec:
                cmd.extend(["-ss", "2.0"])
            cmd.extend(["-i", str(single_path)])
        else:
            cmd.extend(["-stream_loop", "-1", "-i", str(single_path)])
        cmd.extend(["-t", f"{target_sec:.3f}", "-vf", vf_norm, *encode_args])
    else:
        expanded: list[tuple[Path, float]] = list(probed_clips)
        total_avail = sum(d for _, d in expanded)
        idx = 0
        while total_avail < target_sec and len(expanded) < 12:
            item = probed_clips[idx % len(probed_clips)]
            expanded.append(item)
            total_avail += item[1]
            idx += 1
        cmd = ["ffmpeg", "-y", "-threads", "1"]
        filter_parts: list[str] = []
        concat_inputs: list[str] = []
        for i, (cp, _dur) in enumerate(expanded):
            cmd.extend(["-i", str(cp)])
            filter_parts.append(f"[{i}:v]{vf_norm}[v{i}]")
            concat_inputs.append(f"[v{i}]")
        filter_complex = ";".join(filter_parts) + f";{''.join(concat_inputs)}concat=n={len(expanded)}:v=1:a=0[v]"
        cmd.extend(["-filter_complex", filter_complex, "-map", "[v]", "-t", f"{target_sec:.3f}", *encode_args])

    rc, _out, err = await _run_subprocess_async(cmd, timeout=240.0, capture_output=True)
    if is_cancelled is not None and is_cancelled():
        out_mp4.unlink(missing_ok=True)
        raise asyncio.CancelledError()
    if rc != 0:
        detail = err.decode("utf-8", "replace").strip()[-400:]
        out_mp4.unlink(missing_ok=True)
        raise RuntimeError(f"ffmpeg 转码失败 ({rc}): {detail}")

    if not out_mp4.is_file():
        raise RuntimeError("ffmpeg 未生成目标 MP4 文件")
    size_bytes = out_mp4.stat().st_size
    if size_bytes < PARTA_MIN_HOSTED_MP4_BYTES:
        raise RuntimeError(f"转码输出 MP4 过小 ({size_bytes} bytes)")

    final_probe = await _probe_video_streams_async(out_mp4)
    if (
        final_probe["video_streams"] < 1
        or final_probe["audio_streams"] != 0
        or final_probe["vcodec"] != "h264"
        or final_probe["width"] != PARTA_HOSTED_WIDTH
        or final_probe["height"] != PARTA_HOSTED_HEIGHT
        or final_probe["duration"] < max(8.0, target_sec - 2.0)
    ):
        raise RuntimeError(f"转码输出 MP4 未通过校验: {final_probe}")

    return {**final_probe, "size_bytes": size_bytes}


async def search_topic_part_a_clips(
    query: str,
    *,
    target_duration_sec: float = PARTA_TARGET_CLIP_SEC,
    exclude_urls: Optional[set[str]] = None,
) -> list[dict[str, Any]]:
    """Search HD landscape video candidates matching a specific English topic query."""
    cleaned = re.sub(r"\s+", " ", (query or "").strip()) or "nature landscape"
    used: set[str] = set(exclude_urls or ())
    coverr_headers_by_asset: dict[str, dict[str, str]] = {}
    primary_raw, fallback_raw = _resolve_ai_provider_tiers()
    providers: list[str] = []
    for p in (*primary_raw, *fallback_raw):
        if p not in providers:
            providers.append(p)
    collected: list[dict[str, Any]] = []
    for provider in providers:
        try:
            cands = await _collect_provider_candidates(
                provider,
                cleaned,
                used,
                coverr_headers_by_asset,
                min_duration=0.0,
                max_duration=PARTA_MAX_CLIP_SEC,
            )
            direct_hd = [
                c for c in cands
                if _is_direct_video_candidate(c)
                and (_safe_float(c.get("duration_sec"), 0.0) >= PARTA_FLOOR_MIN_CLIP_SEC
                     or _safe_float(c.get("duration_sec"), 0.0) == 0.0)
            ]
            if direct_hd:
                collected.extend(direct_hd)
                if len(collected) >= 8:
                    break
        except Exception:
            continue
    # Wikimedia fallback if stock providers yielded too few direct clips
    if len(collected) < 2:
        try:
            wiki = await _fetch_wikimedia_video_candidates(
                cleaned,
                used,
                min_duration=PARTA_RELAXED_MIN_CLIP_SEC,
                max_duration=PARTA_MAX_CLIP_SEC,
            )
            collected.extend(c for c in (wiki or []) if _is_direct_video_candidate(c))
        except Exception:
            pass
    return collected


async def host_part_a_video_on_r2(
    *,
    paper_id: str,
    clips: Sequence[Mapping[str, Any]],
    target_duration_sec: float,
    r2_client: Optional[Any] = None,
    on_progress: Optional[Callable[[float, str], None]] = None,
    is_cancelled: Optional[Callable[[], bool]] = None,
    allow_refetch: bool = True,
    query_hint: str = "",
) -> dict[str, Any]:
    """Download clip(s), trim/concat to muted 720p H.264 MP4, verify with ffprobe, and upload to R2."""
    def _check_cancel() -> None:
        if is_cancelled is not None and is_cancelled():
            raise asyncio.CancelledError()

    def _prog(frac: float, msg: str) -> None:
        _check_cancel()
        if on_progress is not None:
            on_progress(max(0.0, min(1.0, frac)), msg)

    if not shutil.which("ffmpeg") or not shutil.which("ffprobe"):
        raise RuntimeError("服务器缺少 ffmpeg / ffprobe，无法转码自托管 Part A 视频")
    r2 = r2_client if r2_client is not None else _get_r2_client_default()
    if not r2.has_public_mirror():
        raise RuntimeError("R2 公共视频托管域名未配置，无法自托管 Part A 视频")

    safe_pid = re.sub(r"[^A-Za-z0-9._-]", "_", str(paper_id or "").strip())[:96]
    if not safe_pid:
        raise ValueError("paper_id 不能为空")
    target_sec = max(10.0, min(120.0, float(target_duration_sec)))

    with tempfile.TemporaryDirectory(prefix="celst-partA-r2-") as td:
        td_path = Path(td)
        downloaded_paths: list[Path] = []
        downloaded_providers: set[str] = set()
        acc_dur = 0.0
        tried_urls: set[str] = set()

        async def _try_pool(pool: Sequence[Mapping[str, Any]]) -> None:
            nonlocal acc_dur
            for i, clip in enumerate(pool):
                _check_cancel()
                if acc_dur >= target_sec or len(downloaded_paths) >= 4:
                    break
                u = str(clip.get("url") or "").strip()
                if not u or u in tried_urls:
                    continue
                tried_urls.add(u)
                cand_path = td_path / f"src_{len(downloaded_paths)}_{i}.mp4"
                _prog(0.05 + min(0.35, (acc_dur / target_sec) * 0.35), "正在下载 Part A 源视频素材...")
                info = await _download_clip_to_file(clip, cand_path)
                if info is None:
                    continue
                downloaded_paths.append(cand_path)
                downloaded_providers.add(str(clip.get("source") or clip.get("provider") or "stock"))
                acc_dur += float(info["duration"])

        await _try_pool(list(clips or []))

        if allow_refetch and (not downloaded_paths):
            for attempt in range(2):
                _check_cancel()
                _prog(0.15, "源视频下载失败，正在重新筛选可下载高清素材...")
                refetch_clips: list[dict[str, Any]] = []
                if attempt == 0 and query_hint.strip():
                    refetch_clips = await search_topic_part_a_clips(
                        query_hint,
                        target_duration_sec=target_sec,
                        exclude_urls=tried_urls,
                    )
                if not refetch_clips:
                    ref = await prefetch_random_part_a_clips(target_duration_sec=target_sec)
                    refetch_clips = list(ref.get("clips") or [])
                await _try_pool(refetch_clips)
                if downloaded_paths:
                    break

        if not downloaded_paths:
            raise RuntimeError("未能下载到可用的 Part A 源视频素材")

        _prog(0.45, "正在裁剪并转码为静音 720p MP4...")
        out_mp4 = td_path / f"{safe_pid}.mp4"
        transcoded = await transcode_clips_to_muted_720p_mp4(
            downloaded_paths,
            out_mp4,
            target_sec,
            is_cancelled=is_cancelled,
        )

        _prog(0.82, "正在上传 Part A 视频至自有 R2 存储...")
        r2_key = f"videos/part_a/{safe_pid}.mp4"
        upload_res = await asyncio.to_thread(
            r2.upload_file,
            r2_key,
            out_mp4,
            content_type="video/mp4",
            cache_control="public, max-age=86400",
        )
        if not upload_res.get("ok"):
            raise RuntimeError(f"R2 视频上传失败: {upload_res}")
        hosted_url = str(upload_res.get("publicUrl") or "").strip()
        if not hosted_url.startswith("https://"):
            raise RuntimeError(f"R2 未返回有效 HTTPS 视频地址: {hosted_url!r}")

        actual_dur = float(transcoded["duration"])
        video_source = build_r2_hosted_video_source(
            hosted_url,
            actual_dur,
            width=int(transcoded["width"]),
            height=int(transcoded["height"]),
            asset_id=safe_pid,
        )
        _prog(1.0, "Part A 自托管视频已就绪")
        return {
            "r2_key": r2_key,
            "hosted_url": hosted_url,
            "video_source": video_source,
            "duration_sec": round(actual_dur, 2),
            "size_bytes": int(transcoded["size_bytes"]),
            "width": int(transcoded["width"]),
            "height": int(transcoded["height"]),
            "source_providers": sorted(downloaded_providers),
        }
