#!/usr/bin/env python3
"""OpenCELST 无状态视频直链与元数据解析器（零视频下载、零磁盘存储、零流量代理）。

支持平台：
  - Bilibili：解析 platform=html5 720p MP4 durl 直链（含 WBI 签名自动兜底与内存 TTL 缓存）
  - YouTube：返回合规的 youtube-nocookie.com IFrame API 嵌入描述与可选 oEmbed 元数据
  - Pexels / Pixabay / Vimeo / Europeana / Wikimedia / Coverr（兜底）：优先返回完整横屏高清长视频直链列表（零图片拼接、不下载视频字节）
"""
from __future__ import annotations

import datetime
import hashlib
import os
import re
import time
import urllib.parse
from collections import OrderedDict
from typing import Any, Optional

from server import part_a_video

try:
    from server import rust_accel as _rust_accel
except Exception:
    try:
        import rust_accel as _rust_accel  # type: ignore
    except Exception:
        _rust_accel = None  # type: ignore


def _get_rust():
    if _rust_accel is not None and getattr(_rust_accel, "HAS_RUST_NATIVE", False):
        return _rust_accel.RUST
    return None

BVID_RE = re.compile(r"^BV[0-9A-Za-z]{10}$")
YOUTUBE_ID_RE = re.compile(r"^[0-9A-Za-z_-]{11}$")
VIMEO_ID_RE = re.compile(r"^\d{1,15}$")

DEFAULT_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)
BILI_REFERER = "https://www.bilibili.com/"

MIXIN_KEY_ENC_TAB = [
    46, 47, 18, 2, 53, 8, 23, 32, 15, 50, 10, 31, 58, 3, 45, 35,
    27, 43, 5, 49, 33, 9, 42, 19, 29, 28, 14, 39, 12, 38, 41, 13,
    37, 48, 7, 16, 24, 55, 40, 61, 26, 17, 0, 1, 60, 51, 30, 4,
    22, 25, 54, 21, 56, 59, 6, 63, 57, 62, 11, 36, 20, 34, 44, 52,
]


class TTLCache:
    """线程/协程安全的纯内存 LRU + TTL 缓存（绝不落盘）。"""

    def __init__(self, max_size: int = 500, default_ttl_sec: float = 900.0):
        self._max_size = max_size
        self._default_ttl = default_ttl_sec
        self._store: OrderedDict[str, tuple[float, Any]] = OrderedDict()
        rs = _get_rust()
        self._rust = (
            rs.RustTTLCache(int(max_size), float(default_ttl_sec))
            if (rs is not None and hasattr(rs, "RustTTLCache"))
            else None
        )

    def get(self, key: str) -> Any:
        if self._rust is not None:
            return self._rust.get(key, time.monotonic())
        now = time.monotonic()
        item = self._store.get(key)
        if item is None:
            return None
        expires_at, value = item
        if now >= expires_at:
            self._store.pop(key, None)
            return None
        self._store.move_to_end(key)
        return value

    def set(self, key: str, value: Any, ttl_sec: Optional[float] = None) -> None:
        if self._rust is not None:
            self._rust.set(key, value, None if ttl_sec is None else float(ttl_sec), time.monotonic())
            return
        ttl = self._default_ttl if ttl_sec is None else max(1.0, float(ttl_sec))
        self._store[key] = (time.monotonic() + ttl, value)
        self._store.move_to_end(key)
        while len(self._store) > self._max_size:
            self._store.popitem(last=False)

    def clear(self) -> None:
        if self._rust is not None:
            self._rust.clear()
        self._store.clear()


_resolve_cache = TTLCache(max_size=500, default_ttl_sec=900.0)
_wbi_key_cache = TTLCache(max_size=4, default_ttl_sec=1800.0)


def validate_bvid(bvid: str) -> str:
    rs = _get_rust()
    if rs is not None and hasattr(rs, "validate_bvid"):
        return str(rs.validate_bvid(str(bvid or "")))
    cleaned = (bvid or "").strip()
    if not BVID_RE.match(cleaned):
        raise ValueError(f"非法 B站 bvid: {bvid!r}")
    return cleaned


def validate_youtube_id(video_id: str) -> str:
    rs = _get_rust()
    if rs is not None and hasattr(rs, "validate_youtube_id"):
        return str(rs.validate_youtube_id(str(video_id or "")))
    cleaned = (video_id or "").strip()
    if not YOUTUBE_ID_RE.match(cleaned):
        raise ValueError(f"非法 YouTube video_id: {video_id!r}")
    return cleaned


def extract_deadline_iso(url: str, fallback_ttl_sec: int = 5400) -> str:
    """从 B站直链 query 参数 deadline 提取 ISO8601 UTC 过期时间。"""
    try:
        parsed = urllib.parse.urlparse(url)
        qs = urllib.parse.parse_qs(parsed.query)
        raw_deadline = qs.get("deadline", [None])[0]
        if raw_deadline and str(raw_deadline).isdigit():
            dt = datetime.datetime.fromtimestamp(int(raw_deadline), tz=datetime.timezone.utc)
            return dt.isoformat().replace("+00:00", "Z")
    except Exception:
        pass
    dt = datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(seconds=fallback_ttl_sec)
    return dt.isoformat().replace("+00:00", "Z")


def get_mixin_key(orig: str) -> str:
    rs = _get_rust()
    if rs is not None and hasattr(rs, "get_mixin_key"):
        return str(rs.get_mixin_key(str(orig or "")))
    return "".join(orig[i] for i in MIXIN_KEY_ENC_TAB if i < len(orig))[:32]


def sign_wbi_params(params: dict[str, Any], img_key: str, sub_key: str, wts: Optional[int] = None) -> dict[str, Any]:
    """按 B站 WBI 规范计算 wts 与 w_rid 签名参数。"""
    curr_time = int(time.time()) if wts is None else int(wts)
    rs = _get_rust()
    if rs is not None and hasattr(rs, "sign_wbi_params"):
        pairs = [(str(k), str(v)) for k, v in params.items()]
        signed_pairs = rs.sign_wbi_params(pairs, str(img_key or ""), str(sub_key or ""), curr_time)
        return {str(k): str(v) for k, v in signed_pairs}
    mixin_key = get_mixin_key(img_key + sub_key)
    signed: dict[str, Any] = {k: v for k, v in params.items()}
    signed["wts"] = curr_time
    signed = dict(sorted(signed.items()))
    cleaned = {
        k: "".join(ch for ch in str(v) if ch not in "!'()*")
        for k, v in signed.items()
    }
    query = urllib.parse.urlencode(cleaned)
    cleaned["w_rid"] = hashlib.md5((query + mixin_key).encode("utf-8")).hexdigest()
    return cleaned


def build_bilibili_embed_url(bvid: str, cid: Optional[int] = None, page: int = 1) -> str:
    params = {
        "bvid": bvid,
        "page": max(1, int(page)),
        "high_quality": 1,
        "autoplay": 0,
    }
    if cid:
        params["cid"] = int(cid)
    return "https://player.bilibili.com/player.html?" + urllib.parse.urlencode(params)


def build_bilibili_result(
    *,
    bvid: str,
    cid: int,
    page: int,
    durl_item: dict[str, Any],
    duration_ms: int,
    quality: int = 64,
) -> dict[str, Any]:
    url = str(durl_item.get("url") or "").strip()
    if not url:
        raise ValueError("B站 playurl 响应缺少 durl[0].url")
    raw_backups = durl_item.get("backup_url") or durl_item.get("backupUrl") or []
    backups = [str(u).strip() for u in raw_backups if str(u).strip() and str(u).strip() != url]
    return {
        "provider": "bilibili",
        "mode": "single_stream",
        "bvid": bvid,
        "cid": int(cid),
        "page": int(page),
        "quality": int(quality),
        "url": url,
        "backupUrls": backups,
        "durationMs": int(duration_ms or durl_item.get("length") or 0),
        "sizeBytes": int(durl_item.get("size") or 0),
        "expiresAt": extract_deadline_iso(url),
        "noReferrer": True,
        "httpHeaders": {
            "Referer": BILI_REFERER,
            "User-Agent": DEFAULT_UA,
        },
        "embedUrl": build_bilibili_embed_url(bvid, cid=cid, page=page),
    }


def build_youtube_embed_url(video_id: str, origin: Optional[str] = None) -> str:
    params: dict[str, Any] = {
        "enablejsapi": 1,
        "controls": 0,
        "modestbranding": 1,
        "rel": 0,
        "playsinline": 1,
        "cc_load_policy": 0,
        "iv_load_policy": 3,
    }
    if origin and origin.strip().startswith(("http://", "https://")):
        params["origin"] = origin.strip().rstrip("/")
    return f"https://www.youtube-nocookie.com/embed/{video_id}?" + urllib.parse.urlencode(params)


def build_youtube_result(
    video_id: str,
    *,
    origin: Optional[str] = None,
    title: Optional[str] = None,
    thumbnail_url: Optional[str] = None,
) -> dict[str, Any]:
    out: dict[str, Any] = {
        "provider": "youtube",
        "mode": "youtube_embed",
        "youtubeId": video_id,
        "hasAudioTrack": True,
        "embedUrl": build_youtube_embed_url(video_id, origin=origin),
        "cacheAllowed": False,
    }
    if title:
        out["title"] = title
    if thumbnail_url:
        out["posterUrl"] = thumbnail_url
    return out


async def _fetch_wbi_keys(client: Any) -> Optional[tuple[str, str]]:
    cached = _wbi_key_cache.get("wbi")
    if cached is not None:
        return cached
    headers = {"User-Agent": DEFAULT_UA, "Referer": BILI_REFERER}
    r = await client.get("https://api.bilibili.com/x/web-interface/nav", headers=headers)
    if r.status_code != 200:
        return None
    wbi_img = (r.json().get("data") or {}).get("wbi_img") or {}
    img_url = str(wbi_img.get("img_url") or "")
    sub_url = str(wbi_img.get("sub_url") or "")
    if not img_url or not sub_url:
        return None
    img_key = img_url.rsplit("/", 1)[-1].split(".", 1)[0]
    sub_key = sub_url.rsplit("/", 1)[-1].split(".", 1)[0]
    pair = (img_key, sub_key)
    _wbi_key_cache.set("wbi", pair, ttl_sec=1800.0)
    return pair


async def _resolve_bilibili_cid(client: Any, bvid: str, page: int) -> int:
    headers = {"User-Agent": DEFAULT_UA, "Referer": BILI_REFERER}
    r = await client.get(
        "https://api.bilibili.com/x/player/pagelist",
        params={"bvid": bvid},
        headers=headers,
    )
    r.raise_for_status()
    payload = r.json()
    if payload.get("code") != 0:
        raise RuntimeError(f"B站 pagelist 返回错误: {payload.get('code')} {payload.get('message')}")
    pages = payload.get("data") or []
    if not pages:
        raise RuntimeError(f"B站视频 {bvid} 未找到分P列表")
    idx = max(0, min(len(pages) - 1, int(page) - 1))
    cid = int(pages[idx].get("cid") or 0)
    if cid <= 0:
        raise RuntimeError(f"B站视频 {bvid} 第 {page} P 缺少有效 cid")
    return cid


async def resolve_bilibili(
    bvid: str,
    cid: Optional[int] = None,
    page: int = 1,
    qn: int = 64,
    *,
    force_refresh: bool = False,
) -> dict[str, Any]:
    """解析 B站 720p html5 MP4 直链（纯 JSON 元数据 + 内存 TTL 缓存）。"""
    import httpx

    clean_bvid = validate_bvid(bvid)
    safe_page = max(1, int(page or 1))
    safe_qn = int(qn or 64)
    cache_key = f"bili:{clean_bvid}:{cid or 0}:{safe_page}:{safe_qn}"
    if not force_refresh:
        cached = _resolve_cache.get(cache_key)
        if cached is not None:
            return cached

    headers = {"User-Agent": DEFAULT_UA, "Referer": BILI_REFERER}
    cookie = os.environ.get("BILIBILI_SESSDATA", "").strip()
    if cookie:
        headers["Cookie"] = f"SESSDATA={cookie}"

    async with httpx.AsyncClient(timeout=12.0, follow_redirects=True) as client:
        resolved_cid = int(cid) if cid and int(cid) > 0 else await _resolve_bilibili_cid(client, clean_bvid, safe_page)
        base_params = {
            "bvid": clean_bvid,
            "cid": resolved_cid,
            "qn": safe_qn,
            "fnval": 1,
            "platform": "html5",
            "high_quality": 1,
        }

        last_err: Optional[str] = None
        data: Optional[dict[str, Any]] = None

        # 1) 优先直调 /x/player/playurl
        try:
            r = await client.get("https://api.bilibili.com/x/player/playurl", params=base_params, headers=headers)
            if r.status_code == 200:
                body = r.json()
                if body.get("code") == 0 and (body.get("data") or {}).get("durl"):
                    data = body["data"]
                else:
                    last_err = f"playurl code={body.get('code')} msg={body.get('message')}"
            else:
                last_err = f"playurl HTTP {r.status_code}"
        except Exception as exc:
            last_err = f"playurl error: {exc}"

        # 2) 自动兜底 WBI 签名端点 /x/player/wbi/playurl
        if data is None:
            try:
                wbi_keys = await _fetch_wbi_keys(client)
                if wbi_keys:
                    signed = sign_wbi_params(base_params, wbi_keys[0], wbi_keys[1])
                    r = await client.get("https://api.bilibili.com/x/player/wbi/playurl", params=signed, headers=headers)
                    if r.status_code == 200:
                        body = r.json()
                        if body.get("code") == 0 and (body.get("data") or {}).get("durl"):
                            data = body["data"]
                        else:
                            last_err = f"wbi playurl code={body.get('code')} msg={body.get('message')}"
                    else:
                        last_err = f"wbi playurl HTTP {r.status_code}"
            except Exception as exc:
                last_err = f"wbi playurl error: {exc}"

        if data is None:
            raise RuntimeError(f"B站直链解析失败 ({clean_bvid}): {last_err}")

        durl_list = data.get("durl") or []
        result = build_bilibili_result(
            bvid=clean_bvid,
            cid=resolved_cid,
            page=safe_page,
            durl_item=durl_list[0],
            duration_ms=int(data.get("timelength") or 0),
            quality=int(data.get("quality") or safe_qn),
        )
        _resolve_cache.set(cache_key, result, ttl_sec=900.0)
        if not cid:
            _resolve_cache.set(f"bili:{clean_bvid}:{resolved_cid}:{safe_page}:{safe_qn}", result, ttl_sec=900.0)
        return result


async def resolve_youtube(video_id: str, *, origin: Optional[str] = None) -> dict[str, Any]:
    """返回合规 YouTube nocookie IFrame 嵌入描述（不提取、不下载视频流）。"""
    clean_id = validate_youtube_id(video_id)
    cache_key = f"yt:{clean_id}:{(origin or '').strip().rstrip('/')}"
    cached = _resolve_cache.get(cache_key)
    if cached is not None:
        return cached

    title: Optional[str] = None
    thumb: Optional[str] = None
    try:
        import httpx

        async with httpx.AsyncClient(timeout=6.0) as client:
            r = await client.get(
                "https://www.youtube.com/oembed",
                params={"url": f"https://www.youtube.com/watch?v={clean_id}", "format": "json"},
            )
            if r.status_code == 200:
                meta = r.json()
                title = str(meta.get("title") or "").strip() or None
                thumb = str(meta.get("thumbnail_url") or "").strip() or None
    except Exception:
        pass

    result = build_youtube_result(clean_id, origin=origin, title=title, thumbnail_url=thumb)
    _resolve_cache.set(cache_key, result, ttl_sec=3600.0)
    return result


def validate_vimeo_id(video_id: str) -> str:
    clean = (video_id or "").strip()
    if not VIMEO_ID_RE.match(clean):
        raise ValueError(f"无效的 Vimeo video_id: {video_id!r}")
    return clean


def build_vimeo_embed_url(
    video_id: str,
    *,
    hash_param: Optional[str] = None,
    background: bool = False,
    muted: bool = False,
) -> str:
    clean_id = validate_vimeo_id(video_id)
    params: dict[str, str] = {}
    if hash_param and re.match(r"^[0-9A-Za-z_-]{4,64}$", hash_param.strip()):
        params["h"] = hash_param.strip()
    params["badge"] = "0"
    params["autopause"] = "0"
    params["dnt"] = "1"
    params["api"] = "1"
    if background:
        params["background"] = "1"
        params["autoplay"] = "1"
        params["loop"] = "1"
        params["muted"] = "1"
    elif muted:
        params["muted"] = "1"
    return f"https://player.vimeo.com/video/{clean_id}?" + urllib.parse.urlencode(params)


def build_vimeo_result(
    video_id: str,
    *,
    title: Optional[str] = None,
    poster_url: Optional[str] = None,
    duration_ms: Optional[int] = None,
    embed_url: Optional[str] = None,
    direct_url: Optional[str] = None,
    backup_urls: Optional[list[str]] = None,
    has_audio_track: bool = True,
) -> dict[str, Any]:
    clean_id = validate_vimeo_id(video_id)
    norm_embed = (
        part_a_video._normalize_vimeo_embed_url(embed_url, clean_id)
        if embed_url
        else build_vimeo_embed_url(clean_id)
    )
    if direct_url:
        res: dict[str, Any] = {
            "provider": "vimeo",
            "mode": "single_stream",
            "hasAudioTrack": has_audio_track,
            "vimeoId": clean_id,
            "url": direct_url,
            "backupUrls": [u for u in (backup_urls or []) if u and u != direct_url],
            "embedUrl": norm_embed,
            "cacheAllowed": True,
        }
    else:
        res = {
            "provider": "vimeo",
            "mode": "vimeo_embed",
            "hasAudioTrack": has_audio_track,
            "vimeoId": clean_id,
            "embedUrl": norm_embed,
            "cacheAllowed": False,
        }
    if poster_url:
        res["posterUrl"] = poster_url
    if duration_ms is not None and duration_ms > 0:
        res["durationMs"] = int(duration_ms)
    if title:
        res["title"] = title
    return res


def _extract_vimeo_single_mp4(item: dict[str, Any]) -> tuple[str, Optional[str]]:
    item_w = part_a_video._safe_int(item.get("width"), 0)
    item_h = part_a_video._safe_int(item.get("height"), 0)
    raw_streams: list[dict[str, Any]] = []
    play_obj = item.get("play")
    if isinstance(play_obj, dict) and isinstance(play_obj.get("progressive"), list):
        raw_streams.extend(s for s in play_obj["progressive"] if isinstance(s, dict))
    if isinstance(item.get("files"), list):
        raw_streams.extend(s for s in item["files"] if isinstance(s, dict))
    if isinstance(item.get("download"), list):
        raw_streams.extend(s for s in item["download"] if isinstance(s, dict))

    hd_streams: list[tuple[tuple[int, int, int], int, int, str]] = []
    lower_streams: list[tuple[int, int, str]] = []
    seen_urls: set[str] = set()
    for st in raw_streams:
        if not part_a_video._is_vimeo_progressive_stream(st):
            continue
        link = part_a_video._normalize_media_url(st.get("link"))
        if not link or link in seen_urls or part_a_video._is_image_like_url(link):
            continue
        seen_urls.add(link)
        sw = part_a_video._safe_int(st.get("width"), item_w)
        sh = part_a_video._safe_int(st.get("height"), item_h)
        if sw > 0 and sh > 0 and sw < sh:
            continue
        if part_a_video._is_hd_landscape(sw, sh):
            hd_streams.append((part_a_video._hd_stream_rank(sh, sw), sw, sh, link))
        else:
            lower_streams.append((sh, sw, link))

    if hd_streams:
        hd_streams.sort(key=lambda t: t[0])
        _, best_w, best_h, best_url = hd_streams[0]
        fb = part_a_video._pick_lower_fallback(
            hd_streams,
            [(t[0], t[2]) for t in lower_streams],
            best_url,
            best_w,
            best_h,
        )
        return best_url, fb
    if lower_streams:
        lower_streams.sort(key=lambda t: (-t[0], -t[1]))
        best_h, best_w, best_url = lower_streams[0]
        fb = part_a_video._pick_lower_fallback(
            [],
            [(t[0], t[2]) for t in lower_streams[1:]],
            best_url,
            best_w,
            best_h,
        )
        return best_url, fb
    return "", None


async def resolve_vimeo(video_id: str, *, origin: Optional[str] = None) -> dict[str, Any]:
    """解析单个 Vimeo 视频：有 progressive 直链返回 single_stream，否则返回合规 vimeo_embed。"""
    del origin
    clean_id = validate_vimeo_id(video_id)
    cache_key = f"vimeo:{clean_id}"
    cached = _resolve_cache.get(cache_key)
    if cached is not None:
        return cached

    if part_a_video.has_vimeo_credentials() and part_a_video.httpx is not None:
        rotator = part_a_video._DEFAULT_VIMEO_ROTATOR
        fields = (
            "uri,name,description,duration,width,height,is_playable,"
            "privacy.view,privacy.embed,player_embed_url,pictures.sizes,files,play,download,link"
        )
        try:
            async with part_a_video.httpx.AsyncClient(timeout=10.0, follow_redirects=True) as client:
                tokens = await part_a_video._resolve_vimeo_runtime_tokens(client)
                attempt_tokens = rotator.ordered_keys(tokens)
                for token in attempt_tokens:
                    if rotator.is_cooling_down(token):
                        continue
                    headers = {
                        "Authorization": f"Bearer {token}",
                        "Accept": "application/vnd.vimeo.*+json;version=3.4",
                        "User-Agent": "OpenCELST/0.0.1 (+https://opencelst.cv)",
                    }
                    try:
                        r = await client.get(
                            f"https://api.vimeo.com/videos/{clean_id}",
                            headers=headers,
                            params={"fields": fields},
                        )
                    except Exception:
                        continue
                    status_code = int(getattr(r, "status_code", 200))
                    if part_a_video._is_coverr_rate_limit(status_code, r):
                        rotator.mark_cooldown(
                            token,
                            cooldown_sec=part_a_video._parse_vimeo_retry_after_sec(r),
                        )
                        continue
                    if status_code in (401, 403):
                        rotator.mark_cooldown(token)
                        continue
                    if status_code != 200:
                        continue
                    try:
                        data = r.json()
                    except Exception:
                        continue
                    if not isinstance(data, dict):
                        continue
                    primary_mp4, fallback_mp4 = _extract_vimeo_single_mp4(data)
                    poster = part_a_video._pick_vimeo_poster(data)
                    dur_sec = part_a_video._safe_float(data.get("duration"), 0.0)
                    dur_ms = int(round(dur_sec * 1000)) if dur_sec > 0 else None
                    title = str(data.get("name") or "").strip() or None
                    raw_embed = data.get("player_embed_url")
                    result = build_vimeo_result(
                        clean_id,
                        title=title,
                        poster_url=poster,
                        duration_ms=dur_ms,
                        embed_url=str(raw_embed) if raw_embed else None,
                        direct_url=primary_mp4 or None,
                        backup_urls=[fallback_mp4] if fallback_mp4 else None,
                    )
                    _resolve_cache.set(cache_key, result, ttl_sec=1800.0)
                    return result
        except Exception:
            pass

    result = build_vimeo_result(clean_id)
    _resolve_cache.set(cache_key, result, ttl_sec=1800.0)
    return result


async def resolve_stock_clips(
    query: str,
    count: int = 1,
    min_duration: float = 45.0,
    preferred_provider: Optional[str] = None,
) -> dict[str, Any]:
    """纯元数据检索 Vimeo -> Europeana -> Pexels -> Pixabay -> Wikimedia -> Coverr（兜底）横屏高清完整视频直链（零静态图、绝不下载视频字节）。"""
    q = (query or "").strip() or "nature park"
    safe_count = max(1, min(10, int(count or 1)))
    safe_min_dur = max(0.0, min(300.0, float(min_duration if min_duration is not None else 45.0)))
    pref = (preferred_provider or "").strip().lower()
    if pref in ("", "stock", "stock_playlist"):
        pref = ""
        cache_key = f"stock:{q.lower()}:{safe_count}:{int(safe_min_dur)}"
    else:
        cache_key = f"stock:{pref}:{q.lower()}:{safe_count}:{int(safe_min_dur)}"
    cached = _resolve_cache.get(cache_key)
    if cached is not None:
        return cached

    used: set[str] = set()
    clips: list[dict[str, Any]] = []
    sources_used: set[str] = set()

    explicit_short_loop = bool(pref and pref in part_a_video.SHORT_LOOP_PROVIDERS)
    if pref == "wikimedia":
        configured_providers: list[str] = []
    else:
        configured_providers = [
            p for p in part_a_video._resolve_stock_provider_order()
            if (
                (p == "pexels" and part_a_video.resolve_pexels_keys())
                or (p == "pixabay" and part_a_video.resolve_pixabay_keys())
                or (p == "coverr" and part_a_video.resolve_coverr_keys())
                or (p == "vimeo" and part_a_video.has_vimeo_credentials())
                or (p == "europeana" and part_a_video.resolve_europeana_keys())
            )
        ]
        if pref and pref in configured_providers:
            configured_providers = [pref] + [p for p in configured_providers if p != pref]

    if explicit_short_loop:
        complete_providers: list[str] = []
        fallback_providers = [p for p in configured_providers if p in part_a_video.SHORT_LOOP_PROVIDERS]
    else:
        complete_providers = [p for p in configured_providers if p not in part_a_video.SHORT_LOOP_PROVIDERS]
        fallback_providers = [p for p in configured_providers if p in part_a_video.SHORT_LOOP_PROVIDERS]

    long_target = max(safe_min_dur, part_a_video.PARTA_MIN_LONG_CLIP_SEC)
    thresholds: list[float] = []
    for candidate_t in (
        long_target,
        safe_min_dur,
        part_a_video.PARTA_RELAXED_MIN_CLIP_SEC,
        part_a_video.PARTA_FLOOR_MIN_CLIP_SEC,
    ):
        if candidate_t <= long_target and candidate_t not in thresholds:
            if candidate_t == long_target or candidate_t <= safe_min_dur:
                thresholds.append(candidate_t)
    if safe_min_dur not in thresholds:
        thresholds.append(safe_min_dur)

    def _append_meta(meta: dict[str, Any]) -> None:
        sources_used.add(meta["source"])
        raw_kind = str(meta.get("kind") or "video").strip().lower()
        kind = "vimeo_embed" if raw_kind == "vimeo_embed" else "video"
        entry: dict[str, Any] = {
            "url": meta["url"],
            "fallbackUrl": meta.get("fallback_url"),
            "posterUrl": meta.get("poster_url"),
            "kind": kind,
            "provider": meta["source"],
            "assetId": meta.get("asset_id"),
            "title": meta.get("title"),
            "description": meta.get("description"),
            "tags": meta.get("tags") or [],
        }
        if meta.get("embed_url"):
            entry["embedUrl"] = str(meta["embed_url"]).strip()
        dur_sec = part_a_video._safe_float(meta.get("duration_sec"), 0.0)
        if dur_sec > 0:
            entry["durationSec"] = round(dur_sec, 2)
        w = part_a_video._safe_int(meta.get("width"), 0)
        h = part_a_video._safe_int(meta.get("height"), 0)
        if w > 0 and h > 0:
            entry["width"] = w
            entry["height"] = h
        clips.append(entry)

    def _pick_from_pool(pool: list[dict[str, Any]], *, report_coverr: bool = False) -> list[dict[str, Any]]:
        if not pool:
            return []
        picked_raw: list[dict[str, Any]] = []
        for t in thresholds:
            ranked = part_a_video._rank_long_candidates(
                pool,
                target_sec=max(safe_min_dur, part_a_video.PARTA_TARGET_CLIP_SEC),
                min_duration=t,
                max_duration=part_a_video.PARTA_MAX_CLIP_SEC,
            )
            if ranked:
                for item in ranked:
                    if len(picked_raw) >= safe_count:
                        break
                    aid = item.get("asset_id")
                    dk = f"{item['source']}:{aid}" if aid else item["url"]
                    if dk in used or item["url"] in used:
                        continue
                    used.add(dk)
                    used.add(item["url"])
                    picked_raw.append(item)
                if picked_raw:
                    break
        return picked_raw

    sub_queries = part_a_video._expand_search_queries(q, max_queries=5) or [q]
    coverr_headers_by_asset: dict[str, dict[str, str]] = {}
    complete_pool: list[dict[str, Any]] = []
    pref_satisfied = False

    # Pass 1: Complete video API providers (pexels -> pixabay -> vimeo -> europeana).
    for cur_q in sub_queries:
        for provider in complete_providers:
            cands = await part_a_video._collect_provider_candidates(
                provider,
                cur_q,
                used,
                coverr_headers_by_asset,
                min_duration=0.0,
                max_duration=part_a_video.PARTA_MAX_CLIP_SEC,
            )
            if cands:
                complete_pool.extend(cands)
                if pref and provider == pref and any(
                    part_a_video._safe_float(c.get("duration_sec"), 0.0) >= safe_min_dur
                    for c in cands
                ):
                    pref_satisfied = True
                    break
        long_hits = sum(
            1 for c in complete_pool
            if part_a_video._safe_float(c.get("duration_sec"), 0.0) >= long_target
        )
        if pref_satisfied or long_hits >= safe_count:
            break

    # Pass 2: Keyless Wikimedia complete videos (strictly BEFORE Coverr).
    if not explicit_short_loop and not pref_satisfied:
        long_hits = sum(
            1 for c in complete_pool
            if part_a_video._safe_float(c.get("duration_sec"), 0.0) >= long_target
        )
        if long_hits < safe_count:
            wiki_cands = await part_a_video._fetch_wikimedia_video_candidates(
                q,
                set(used),
                min_duration=safe_min_dur,
                max_duration=part_a_video.PARTA_MAX_CLIP_SEC,
            )
            if not wiki_cands and safe_min_dur > part_a_video.PARTA_RELAXED_MIN_CLIP_SEC:
                wiki_cands = await part_a_video._fetch_wikimedia_video_candidates(
                    q,
                    set(used),
                    min_duration=part_a_video.PARTA_RELAXED_MIN_CLIP_SEC,
                    max_duration=part_a_video.PARTA_MAX_CLIP_SEC,
                )
            if wiki_cands:
                complete_pool.extend(wiki_cands)

    # Pass 3: Pick best clips from complete_pool (complete API providers + Wikimedia).
    if complete_pool:
        picked_raw = _pick_from_pool(complete_pool)
        for item in picked_raw:
            _append_meta(item)

    # Pass 4: Coverr last-resort fallback (or explicit provider=coverr).
    if not clips and fallback_providers:
        fallback_pool: list[dict[str, Any]] = []
        for cur_q in sub_queries:
            for provider in fallback_providers:
                cands = await part_a_video._collect_provider_candidates(
                    provider,
                    cur_q,
                    used,
                    coverr_headers_by_asset,
                    min_duration=0.0,
                    max_duration=part_a_video.PARTA_MAX_CLIP_SEC,
                )
                if cands:
                    fallback_pool.extend(cands)
            if fallback_pool and any(
                part_a_video._safe_float(c.get("duration_sec"), 0.0) >= safe_min_dur
                for c in fallback_pool
            ):
                break
        if fallback_pool:
            picked_fb = _pick_from_pool(fallback_pool, report_coverr=True)
            if picked_fb:
                await part_a_video._report_coverr_stats_for_clips(picked_fb, coverr_headers_by_asset)
                for item in picked_fb:
                    _append_meta(item)

    if not clips:
        raise RuntimeError(f"未检索到匹配高清视频素材: {q}")

    primary_provider = clips[0]["provider"] if len(sources_used) == 1 else "stock_playlist"
    result = {
        "provider": primary_provider,
        "mode": "clip_playlist",
        "hasAudioTrack": False,
        "query": q,
        "sourcesUsed": sorted(sources_used),
        "clips": clips,
    }
    _resolve_cache.set(cache_key, result, ttl_sec=1800.0)
    return result
