#!/usr/bin/env python3
"""OpenCELST server-side iFlytek ISE/IAT WebSocket proxy.

All iFlytek credentials (XF_KEY_POOL_B64 or XF_APP_ID/XF_API_KEY/XF_API_SECRET)
stay strictly inside the VPS server/.env and are never shipped to clients.

Pure standard library at module import time; `websockets` is lazily imported
so unit tests run cleanly without third-party dependencies.
"""
from __future__ import annotations

import asyncio
import base64
from collections import deque
from contextlib import asynccontextmanager
import datetime
import email.utils
import hashlib
import hmac
import json
import math
import os
import re
import struct
import time
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from typing import Any, AsyncIterator, Awaitable, Callable, Mapping, Optional, Sequence
from urllib.parse import urlencode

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

BYTES_PER_SEC_16K_MONO = 32000  # 16000 Hz * 2 bytes/sample * 1 channel
FRAME_CHUNK_BYTES = 3840  # 120ms @ 16kHz/16-bit/mono (ISE)
IAT_FRAME_CHUNK_BYTES = 1280  # 40ms @ 16kHz/16-bit/mono (official IAT recommendation)


class ConcurrencyLimitError(RuntimeError):
    """Raised when a VPS scoring concurrency or queue limit is exceeded."""

    def __init__(
        self,
        message: str,
        *,
        retry_after: int = 3,
        reason: str = "queue_full",
    ) -> None:
        super().__init__(message)
        self.retry_after = max(1, int(retry_after))
        self.reason = str(reason or "queue_full")


class BoundedConcurrencyLimiter:
    """Pure-stdlib, FIFO, event-loop-safe bounded concurrency + queue limiter.

    Uses per-waiter Futures created on the running loop instead of a module-level
    asyncio.Semaphore so repeated asyncio.run() calls in tests never hit loop mismatch.
    """

    def __init__(
        self,
        *,
        name: str,
        max_concurrent: int,
        max_queue: int,
        queue_wait_sec: float,
        per_caller_max_inflight: int = 0,
        retry_after_sec: int = 3,
        busy_message: str = "评分服务繁忙，请稍后重试",
    ) -> None:
        self.name = str(name)
        self.max_concurrent = max(1, int(max_concurrent))
        self.max_queue = max(0, int(max_queue))
        self.queue_wait_sec = max(0.05, float(queue_wait_sec))
        self.per_caller_max_inflight = max(0, int(per_caller_max_inflight))
        self.retry_after_sec = max(1, int(retry_after_sec))
        self.busy_message = str(busy_message)
        self._active = 0
        self._waiters: deque[asyncio.Future[bool]] = deque()
        self._caller_inflight: dict[str, int] = {}
        self._total_accepted = 0
        self._total_rejected = 0

    def _prune_waiters(self) -> None:
        while self._waiters and self._waiters[0].done():
            self._waiters.popleft()

    def _live_waiter_count(self) -> int:
        self._prune_waiters()
        return sum(1 for w in self._waiters if not w.done())

    def _inc_caller(self, caller_key: str) -> None:
        if caller_key:
            self._caller_inflight[caller_key] = self._caller_inflight.get(caller_key, 0) + 1

    def _dec_caller(self, caller_key: str) -> None:
        if not caller_key:
            return
        cur = self._caller_inflight.get(caller_key, 0) - 1
        if cur <= 0:
            self._caller_inflight.pop(caller_key, None)
        else:
            self._caller_inflight[caller_key] = cur

    def _release_one(self) -> None:
        while self._waiters:
            waiter = self._waiters.popleft()
            if not waiter.done():
                waiter.set_result(True)
                return
        self._active = max(0, self._active - 1)

    @asynccontextmanager
    async def acquire(self, caller_key: Optional[str] = None) -> AsyncIterator[None]:
        ck = (caller_key or "").strip()
        if (
            ck
            and self.per_caller_max_inflight > 0
            and self._caller_inflight.get(ck, 0) >= self.per_caller_max_inflight
        ):
            self._total_rejected += 1
            raise ConcurrencyLimitError(
                "当前账号有正在进行的评分请求，请稍候重试",
                retry_after=self.retry_after_sec,
                reason="caller_limit",
            )

        self._prune_waiters()
        if self._active < self.max_concurrent and not self._waiters:
            self._active += 1
            self._inc_caller(ck)
            self._total_accepted += 1
        else:
            if self._live_waiter_count() >= self.max_queue:
                self._total_rejected += 1
                raise ConcurrencyLimitError(
                    self.busy_message,
                    retry_after=self.retry_after_sec,
                    reason="queue_full",
                )
            self._inc_caller(ck)
            fut: asyncio.Future[bool] = asyncio.get_running_loop().create_future()
            self._waiters.append(fut)
            try:
                await asyncio.wait_for(fut, timeout=self.queue_wait_sec)
            except asyncio.TimeoutError:
                try:
                    self._waiters.remove(fut)
                except ValueError:
                    pass
                handed_off = fut.done() and not fut.cancelled()
                if handed_off:
                    self._release_one()
                self._dec_caller(ck)
                self._total_rejected += 1
                raise ConcurrencyLimitError(
                    self.busy_message,
                    retry_after=self.retry_after_sec,
                    reason="queue_timeout",
                )
            except asyncio.CancelledError:
                try:
                    self._waiters.remove(fut)
                except ValueError:
                    pass
                handed_off = fut.done() and not fut.cancelled()
                if handed_off:
                    self._release_one()
                self._dec_caller(ck)
                raise
            self._total_accepted += 1

        try:
            yield
        finally:
            self._dec_caller(ck)
            self._release_one()

    def snapshot(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "max_concurrent": self.max_concurrent,
            "max_queue": self.max_queue,
            "queue_wait_sec": self.queue_wait_sec,
            "per_caller_max_inflight": self.per_caller_max_inflight,
            "active": self._active,
            "queued": self._live_waiter_count(),
            "total_accepted": self._total_accepted,
            "total_rejected": self._total_rejected,
        }


@dataclass(frozen=True)
class XfCredential:
    name: str
    app_id: str
    api_key: str
    api_secret: str

    @property
    def is_valid(self) -> bool:
        return bool(self.app_id and self.api_key and self.api_secret)


class NoXfCredentialsError(RuntimeError):
    """Raised when no iFlytek credentials are configured on the server."""


class XfUpstreamError(RuntimeError):
    """Raised when iFlytek ISE/IAT returns an API or transport error."""

    def __init__(self, message: str, *, code: Optional[int] = None, key_name: str = "") -> None:
        super().__init__(message)
        self.code = code
        self.key_name = key_name


def _pick_first(obj: Mapping[str, Any], keys: Sequence[str]) -> str:
    for k in keys:
        val = obj.get(k)
        if val is not None:
            s = str(val).strip()
            if s:
                return s
    return ""


_HEX32_LOWER_RE = re.compile(r"^[0-9a-f]{32}$")
_B64_32_RE = re.compile(r"^[A-Za-z0-9+/=]{32}$")


def _looks_like_swapped_xf_key_pair(api_key: str, api_secret: str) -> bool:
    """Detect real iFlytek APIKey (32-char lowercase hex) / APISecret (32-char Base64) pasted swapped."""
    k = (api_key or "").strip()
    s = (api_secret or "").strip()
    if len(k) != 32 or len(s) != 32:
        return False
    return bool(
        _HEX32_LOWER_RE.fullmatch(s)
        and not _HEX32_LOWER_RE.fullmatch(k)
        and _B64_32_RE.fullmatch(k)
    )


def normalize_xf_key_pair(api_key: str, api_secret: str) -> tuple[str, str, bool]:
    """Return (normalized_api_key, normalized_api_secret, was_swapped)."""
    k = (api_key or "").strip()
    s = (api_secret or "").strip()
    if _looks_like_swapped_xf_key_pair(k, s):
        return s, k, True
    return k, s, False


def _looks_like_malformed_32_xf_pair(cred: XfCredential) -> bool:
    """Detect 32-char iFlytek key/secret pairs that cannot be a valid (hex32 APIKey, b64 APISecret) pair.

    Short mock strings (len != 32) return False so unit-test ordering is preserved.
    """
    k = (cred.api_key or "").strip()
    s = (cred.api_secret or "").strip()
    if len(k) != 32 or len(s) != 32:
        return False
    if k == s:
        return True
    return not bool(_HEX32_LOWER_RE.fullmatch(k))


def _cred_slot_key(cred: XfCredential) -> str:
    digest = hashlib.sha256(f"{cred.api_key}\x00{cred.api_secret}".encode("utf-8")).hexdigest()[:16]
    return f"{cred.app_id}:{digest}"


_FAILOVER_ERROR_CODES = frozenset(
    {401, 403, 429, 500, 502, 503, 504, 10105, 10114, 10313, 11200, 11201, 11202, 11203}
)
_WS_HTTP_STATUS_RE = re.compile(r"\b(?:HTTP|status(?:\s+code)?)\s+([45]\d{2})\b", re.IGNORECASE)


def _extract_ws_http_status(exc: BaseException) -> Optional[int]:
    resp = getattr(exc, "response", None)
    sc = getattr(resp, "status_code", None)
    if isinstance(sc, int):
        return sc
    sc2 = getattr(exc, "status_code", None)
    if isinstance(sc2, int):
        return sc2
    m = _WS_HTTP_STATUS_RE.search(str(exc))
    if m:
        try:
            return int(m.group(1))
        except ValueError:
            return None
    return None


def _extract_ws_error_detail(exc: BaseException, creds: Sequence[XfCredential]) -> str:
    base = str(exc).strip() or type(exc).__name__
    resp = getattr(exc, "response", None)
    body = getattr(resp, "body", None)
    if body:
        if isinstance(body, (bytes, bytearray)):
            body_text = body.decode("utf-8", "replace")
        else:
            body_text = str(body)
        body_text = re.sub(r"\s+", " ", body_text).strip()
        if body_text:
            base = f"{base} ({body_text[:200]})"
    return sanitize_xf_error(base, creds)


def resolve_xf_credentials(env: Optional[Mapping[str, str]] = None) -> list[XfCredential]:
    """Resolve iFlytek credentials from XF_APP_ID/XF_APPID, XF_API_KEY/XF_APIKEY, XF_API_SECRET/XF_APISECRET and XF_KEY_POOL_B64.

    When both single-env credentials (XF_APP_ID/XF_APPID + XF_API_KEY + XF_API_SECRET) and
    XF_KEY_POOL_B64 are configured, the explicit single-env credential is
    prepended ahead of pool entries and deduplicated by (app_id, api_key, api_secret)
    so a newly configured app becomes primary while older pool entries remain failover.
    """
    source = os.environ if env is None else env
    pool_creds: list[XfCredential] = []

    raw_b64 = re.sub(r"\s+", "", str(source.get("XF_KEY_POOL_B64", "") or ""))
    if raw_b64:
        try:
            decoded = base64.b64decode(raw_b64).decode("utf-8")
            parsed = json.loads(decoded)
            items: list[Any]
            if isinstance(parsed, list):
                items = parsed
            elif isinstance(parsed, dict):
                items = [parsed]
            else:
                items = []
            for idx, item in enumerate(items, 1):
                if not isinstance(item, dict):
                    continue
                raw_k = _pick_first(item, ("apiKey", "apikey", "api_key"))
                raw_s = _pick_first(item, ("apiSecret", "apisecret", "api_secret"))
                norm_k, norm_s, _ = normalize_xf_key_pair(raw_k, raw_s)
                cred = XfCredential(
                    name=_pick_first(item, ("name",)) or f"Key{idx}",
                    app_id=_pick_first(item, ("appId", "appid", "app_id")),
                    api_key=norm_k,
                    api_secret=norm_s,
                )
                if cred.is_valid:
                    pool_creds.append(cred)
        except Exception:
            # Ignore malformed XF_KEY_POOL_B64 and allow single-env fallback.
            pass

    ordered: list[XfCredential] = []
    app_ids: list[str] = []
    for k in ("XF_APP_ID", "XF_APPID"):
        v = str(source.get(k, "") or "").strip()
        if v and v not in app_ids:
            app_ids.append(v)
    raw_api_key = str(source.get("XF_API_KEY") or source.get("XF_APIKEY") or "").strip()
    raw_api_secret = str(source.get("XF_API_SECRET") or source.get("XF_APISECRET") or "").strip()
    api_key, api_secret, _ = normalize_xf_key_pair(raw_api_key, raw_api_secret)
    if app_ids and api_key and api_secret:
        for aid in app_ids:
            ordered.append(
                XfCredential(
                    name="default",
                    app_id=aid,
                    api_key=api_key,
                    api_secret=api_secret,
                )
            )
    ordered.extend(pool_creds)

    out: list[XfCredential] = []
    seen: set[tuple[str, str, str]] = set()
    for cred in ordered:
        ident = (cred.app_id, cred.api_key, cred.api_secret)
        if ident not in seen:
            seen.add(ident)
            out.append(cred)
    out.sort(key=lambda c: 1 if _looks_like_malformed_32_xf_pair(c) else 0)
    return out


def sanitize_xf_error(text: str, creds: Sequence[XfCredential] = ()) -> str:
    """Redact credential secrets/keys/app_ids from error messages."""
    rs = _get_rust()
    if rs is not None and hasattr(rs, "sanitize_error_text"):
        secrets = [
            sec
            for cred in creds
            for sec in (cred.api_secret, cred.api_key, cred.app_id)
            if sec
        ]
        return str(rs.sanitize_error_text(str(text or ""), secrets, 300, True))
    out = str(text or "")
    for cred in creds:
        for secret in (cred.api_secret, cred.api_key, cred.app_id):
            if secret:
                out = out.replace(secret, "***")
    out = re.sub(
        r"([?&](?:authorization|signature|api_key|key|token)=)[^&\s\"']+",
        r"\1***",
        out,
        flags=re.IGNORECASE,
    )
    out = re.sub(r"\s+", " ", out).strip()
    if len(out) > 300:
        out = out[:297] + "..."
    return out


class XfKeyPoolRotator:
    """Round-robin key pool with error-code-aware cooldowns matching XfKeyPool."""

    def __init__(self) -> None:
        self._cursor = 0
        self._cooldown_until: dict[str, float] = {}
        rs = _get_rust()
        self._rust = rs.RustXfKeyRotator() if (rs is not None and hasattr(rs, "RustXfKeyRotator")) else None

    def reset(self) -> None:
        if self._rust is not None:
            self._rust.reset()
        self._cursor = 0
        self._cooldown_until.clear()

    def next_available(
        self,
        creds: Sequence[XfCredential],
        *,
        now: Optional[float] = None,
    ) -> XfCredential:
        if not creds:
            raise NoXfCredentialsError(
                "服务器尚未配置讯飞语音评测密钥（请在 server/.env 配置 XF_KEY_POOL_B64 或 XF_APP_ID(XF_APPID)/XF_API_KEY/XF_API_SECRET）"
            )
        current = time.monotonic() if now is None else now
        available = [
            cred
            for cred in creds
            if (until := self._cooldown_until.get(_cred_slot_key(cred))) is None
            or current >= until
        ]
        if not available:
            # All cooling down: pick the one expiring earliest.
            return min(creds, key=lambda c: self._cooldown_until.get(_cred_slot_key(c), current))
        healthy_available = [c for c in available if not _looks_like_malformed_32_xf_pair(c)]
        pool = healthy_available if healthy_available else available
        pool_slots = {_cred_slot_key(c) for c in pool}
        if self._rust is not None:
            idx = self._rust.next_available_index([_cred_slot_key(c) for c in pool], now)
            if idx is not None:
                return pool[int(idx)]
        n = len(creds)
        for offset in range(n):
            idx = (self._cursor + offset) % n
            cred = creds[idx]
            if _cred_slot_key(cred) in pool_slots:
                self._cursor = (idx + 1) % n
                return cred
        return pool[0]

    def mark_error(
        self,
        cred: XfCredential,
        code: Optional[int],
        *,
        now: Optional[float] = None,
        now_utc: Optional[datetime.datetime] = None,
    ) -> bool:
        """Record error cooldown; returns True when caller should fail over to next key."""
        slot = _cred_slot_key(cred)
        dt = now_utc or datetime.datetime.now(datetime.timezone.utc)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=datetime.timezone.utc)
        current = time.monotonic() if now is None else now
        py_marked = False
        if code == 11200:
            self._cooldown_until[slot] = current + 365 * 86400
            py_marked = True
        elif code == 11201:
            next_midnight = (dt + datetime.timedelta(days=1)).replace(
                hour=0, minute=5, second=0, microsecond=0
            )
            delta = max(60.0, (next_midnight - dt).total_seconds())
            self._cooldown_until[slot] = current + delta
            py_marked = True
        elif code in (401, 403, 10105, 10313):
            self._cooldown_until[slot] = current + 3600.0
            py_marked = True
        elif code in (429, 10114, 11202, 11203):
            self._cooldown_until[slot] = current + 20.0
            py_marked = True
        rust_marked = False
        if self._rust is not None:
            rust_marked = bool(self._rust.mark_error(slot, code, now, int(dt.timestamp())))
        return bool(rust_marked or py_marked)

    async def run_with_failover(
        self,
        creds: Sequence[XfCredential],
        task_fn: Callable[[XfCredential], Awaitable[Any]],
    ) -> Any:
        if not creds:
            raise NoXfCredentialsError(
                "服务器尚未配置讯飞语音评测密钥（请在 server/.env 配置 XF_KEY_POOL_B64 或 XF_APP_ID(XF_APPID)/XF_API_KEY/XF_API_SECRET）"
            )
        tried_slots: set[str] = set()
        last_err: Optional[Exception] = None
        while True:
            remaining = [c for c in creds if _cred_slot_key(c) not in tried_slots]
            if not remaining:
                break
            cred = self.next_available(remaining)
            tried_slots.add(_cred_slot_key(cred))
            try:
                return await task_fn(cred)
            except XfUpstreamError as exc:
                last_err = exc
                marked = self.mark_error(cred, exc.code)
                has_more = any(_cred_slot_key(c) not in tried_slots for c in creds)
                should_failover = has_more and (
                    marked or exc.code is None or exc.code in _FAILOVER_ERROR_CODES
                )
                if not should_failover:
                    raise
        if last_err is not None:
            raise last_err
        raise XfUpstreamError("讯飞密钥池执行失败")


_DEFAULT_XF_ROTATOR = XfKeyPoolRotator()


def reset_xf_rotator() -> None:
    _DEFAULT_XF_ROTATOR.reset()


def build_xf_signed_url(
    host: str,
    path: str,
    api_key: str,
    api_secret: str,
    *,
    now_utc: Optional[datetime.datetime] = None,
) -> str:
    """Build HMAC-SHA256 signed wss:// URL matching lib/core/xfyun/xf_signer.dart."""
    dt = now_utc or datetime.datetime.now(datetime.timezone.utc)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=datetime.timezone.utc)
    rs = _get_rust()
    if rs is not None and hasattr(rs, "build_xf_signed_url"):
        return str(rs.build_xf_signed_url(host, path, api_key, api_secret, int(dt.timestamp())))
    date_str = email.utils.format_datetime(dt, usegmt=True)
    signature_origin = f"host: {host}\ndate: {date_str}\nGET {path} HTTP/1.1"
    digest = hmac.new(
        api_secret.encode("utf-8"),
        signature_origin.encode("utf-8"),
        hashlib.sha256,
    ).digest()
    signature = base64.b64encode(digest).decode("ascii")
    auth_origin = (
        f'api_key="{api_key}", algorithm="hmac-sha256", '
        f'headers="host date request-line", signature="{signature}"'
    )
    auth_b64 = base64.b64encode(auth_origin.encode("utf-8")).decode("ascii")
    query = urlencode(
        {
            "authorization": auth_b64,
            "date": date_str,
            "host": host,
        }
    )
    return f"wss://{host}{path}?{query}"


def format_english_ise_text(category: str, raw_text: str) -> str:
    """Format English reference text per iFlytek ISE specification."""
    rs = _get_rust()
    if rs is not None:
        return rs.format_english_ise_text(category, raw_text or "")
    cleaned = re.sub(r"\([^)]*\)|\[[^\]]*\]", " ", str(raw_text or ""))
    cleaned = re.sub(r"[()\[\]]", " ", cleaned)
    cleaned = (
        cleaned.replace("\u2018", "'")
        .replace("\u2019", "'")
        .replace("\u201c", '"')
        .replace("\u201d", '"')
        .replace("\u2014", " - ")
        .replace("\u2013", " - ")
    )
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    if category == "read_word":
        cleaned = re.sub(r"[^a-zA-Z0-9.\-'\s]", "", cleaned)
        return f"\uFEFF[word]\n{cleaned}"
    return f"\uFEFF[content]\n{cleaned}"


def _compute_rms_level(pcm_slice: bytes) -> float:
    rs = _get_rust()
    if rs is not None:
        return float(rs.compute_rms_level(pcm_slice))
    sample_count = len(pcm_slice) // 2
    if sample_count <= 0:
        return 0.0
    samples = struct.unpack_from(f"<{sample_count}h", pcm_slice, 0)
    sum_sq = sum((s / 32768.0) ** 2 for s in samples)
    rms = math.sqrt(sum_sq / sample_count)
    dbfs = 20.0 * math.log10(rms + 1e-6)
    normalized = (dbfs + 55.0) / 49.0
    return max(0.0, min(1.0, normalized))


def split_pcm_by_silence(
    pcm_bytes: bytes,
    *,
    min_chunk_sec: int = 42,
    max_chunk_sec: int = 55,
) -> list[bytes]:
    """Losslessly split 16kHz/16-bit mono PCM (>55s) at quiet valleys for IAT."""
    rs = _get_rust()
    if rs is not None:
        return list(rs.split_pcm_by_silence(pcm_bytes, min_chunk_sec, max_chunk_sec))
    max_bytes = max_chunk_sec * BYTES_PER_SEC_16K_MONO
    if len(pcm_bytes) <= max_bytes:
        return [pcm_bytes]
    segments: list[bytes] = []
    start = 0
    window_bytes = 6400  # 200ms
    total_len = len(pcm_bytes)
    while start < total_len:
        remaining = total_len - start
        if remaining <= max_bytes:
            segments.append(pcm_bytes[start:])
            break
        search_start = start + min_chunk_sec * BYTES_PER_SEC_16K_MONO
        search_end = min(total_len - window_bytes, start + max_bytes)
        best_pos = search_end
        best_rms = float("inf")
        pos = search_start
        while pos <= search_end:
            lvl = _compute_rms_level(pcm_bytes[pos : min(pos + window_bytes, total_len)])
            if lvl < best_rms:
                best_rms = lvl
                best_pos = pos + (window_bytes // 2)
            pos += window_bytes
        aligned = best_pos - (best_pos % 2)
        if aligned <= start:
            aligned = min(total_len, start + max_bytes)
            aligned -= aligned % 2
        segments.append(pcm_bytes[start:aligned])
        start = aligned
    return segments


def _chunk_pcm(pcm_bytes: bytes, chunk_size: int = FRAME_CHUNK_BYTES) -> list[bytes]:
    if not pcm_bytes:
        return []
    return [pcm_bytes[i : i + chunk_size] for i in range(0, len(pcm_bytes), chunk_size)]


def build_ise_start_frame(app_id: str, category: str, text: str) -> str:
    return json.dumps(
        {
            "common": {"app_id": app_id},
            "business": {
                "sub": "ise",
                "ent": "en_vip",
                "category": category,
                "cmd": "ssb",
                "text": format_english_ise_text(category, text),
                "tte": "utf-8",
                "ttp_skip": True,
                "aue": "raw",
                "auf": "audio/L16;rate=16000",
                "rstcd": "utf8",
                "rst": "entirety",
                "ise_unite": "1",
                "extra_ability": "multi_dimension;syll_phone_err_msg",
            },
            "data": {"status": 0, "data": ""},
        },
        ensure_ascii=False,
    )


def build_ise_audio_frame(aus: int, status: int, pcm_chunk: bytes) -> str:
    rs = _get_rust()
    if rs is not None:
        return rs.build_ise_audio_frame(aus, status, pcm_chunk)
    return json.dumps(
        {
            "business": {"cmd": "auw", "aus": aus, "aue": "raw"},
            "data": {
                "status": status,
                "data": base64.b64encode(pcm_chunk).decode("ascii"),
                "data_type": 1,
                "encoding": "raw",
            },
        }
    )


async def _ise_single_call(
    cred: XfCredential,
    all_creds: Sequence[XfCredential],
    pcm_bytes: bytes,
    text: str,
    category: str,
    timeout: float,
) -> str:
    import websockets  # lazy import

    async def _attempt(api_key: str, api_secret: str) -> str:
        url = build_xf_signed_url("ise-api.xfyun.cn", "/v2/open-ise", api_key, api_secret)
        async with websockets.connect(url, open_timeout=10, close_timeout=5, max_size=8 * 1024 * 1024) as ws:
            async def _send_all() -> None:
                await ws.send(build_ise_start_frame(cred.app_id, category, text))
                await asyncio.sleep(0.02)
                rs = _get_rust()
                if rs is not None:
                    for frame in rs.build_ise_audio_frames(pcm_bytes, FRAME_CHUNK_BYTES):
                        await ws.send(frame)
                        await asyncio.sleep(0.02)
                else:
                    frames = _chunk_pcm(pcm_bytes)
                    for idx, chunk in enumerate(frames):
                        aus = 1 if idx == 0 else 2
                        await ws.send(build_ise_audio_frame(aus, 1, chunk))
                        await asyncio.sleep(0.02)
                    if not frames:
                        await ws.send(build_ise_audio_frame(1, 1, b""))
                        await asyncio.sleep(0.02)
                    await ws.send(build_ise_audio_frame(4, 2, b""))

            async def _recv_xml() -> str:
                async for message in ws:
                    payload = json.loads(message)
                    code = int(payload.get("code") or 0)
                    if code != 0:
                        msg = sanitize_xf_error(
                            str(payload.get("message") or f"ISE error {code}"),
                            all_creds,
                        )
                        raise XfUpstreamError(
                            f"[{cred.name}] 讯飞 ISE 错误({code}): {msg}",
                            code=code,
                            key_name=cred.name,
                        )
                    data = payload.get("data") or {}
                    status = int(data.get("status") or 0)
                    b64 = data.get("data")
                    if status == 2 and b64:
                        return base64.b64decode(b64).decode("utf-8", errors="replace")
                raise XfUpstreamError(
                    f"[{cred.name}] 讯飞 ISE 连接提前关闭，未收到最终结果",
                    key_name=cred.name,
                )

            send_task = asyncio.create_task(_send_all())
            try:
                return await asyncio.wait_for(_recv_xml(), timeout=timeout)
            finally:
                if not send_task.done():
                    send_task.cancel()
                    try:
                        await send_task
                    except (asyncio.CancelledError, Exception):
                        pass

    try:
        return await _attempt(cred.api_key, cred.api_secret)
    except XfUpstreamError:
        raise
    except Exception as exc:
        http_status = _extract_ws_http_status(exc)
        if http_status == 401 and cred.api_key != cred.api_secret:
            try:
                return await _attempt(cred.api_secret, cred.api_key)
            except XfUpstreamError:
                raise
            except Exception as exc2:
                raise XfUpstreamError(
                    f"[{cred.name}] 讯飞 ISE 连接失败: {_extract_ws_error_detail(exc, all_creds)}",
                    code=http_status,
                    key_name=cred.name,
                ) from exc2
        raise XfUpstreamError(
            f"[{cred.name}] 讯飞 ISE 连接失败: {_extract_ws_error_detail(exc, all_creds)}",
            code=http_status,
            key_name=cred.name,
        ) from exc


def _extract_ise_xml_status(xml_str: str) -> tuple[bool, int, float]:
    """Return (is_rejected, except_info, total_score) from an iFlytek ISE XML payload."""
    raw = (xml_str or "").strip()
    if not raw:
        return False, 0, 0.0
    try:
        root = ET.fromstring(raw)
    except ET.ParseError:
        return False, 0, 0.0
    eval_node = None
    for root_cand in list(root.iter("rec_paper")) + [root]:
        for tag_name in ("read_chapter", "read_sentence", "read_word"):
            for el in root_cand.iter(tag_name):
                if (
                    el.get("total_score") is not None
                    or el.get("accuracy_score") is not None
                    or el.get("is_rejected") is not None
                ):
                    eval_node = el
                    break
            if eval_node is not None:
                break
        if eval_node is not None:
            break
    if eval_node is None:
        return False, 0, 0.0
    is_rejected = str(eval_node.get("is_rejected") or "").strip().lower() == "true"
    try:
        except_info = int(str(eval_node.get("except_info") or "0").strip() or "0")
    except ValueError:
        except_info = 0
    try:
        total_score = float(str(eval_node.get("total_score") or "0").strip() or "0")
    except ValueError:
        total_score = 0.0
    return is_rejected, except_info, total_score


async def evaluate_ise_pcm(
    pcm_bytes: bytes,
    *,
    text: str,
    category: str = "read_chapter",
    timeout: float = 35.0,
    env: Optional[Mapping[str, str]] = None,
    rotator: Optional[XfKeyPoolRotator] = None,
) -> str:
    """Evaluate 16kHz/16-bit mono PCM against reference text via iFlytek ISE.

    When read_chapter triggers iFlytek false-rejection code 28676, retries once
    with read_sentence inside the same VPS request.
    """
    creds = resolve_xf_credentials(env)
    active_rotator = _DEFAULT_XF_ROTATOR if rotator is None else rotator
    xml_str = await active_rotator.run_with_failover(
        creds,
        lambda cred: _ise_single_call(cred, creds, pcm_bytes, text, category, timeout),
    )
    if category == "read_chapter":
        is_rejected, except_info, _ = _extract_ise_xml_status(xml_str)
        if is_rejected and except_info == 28676:
            try:
                fallback_xml = await active_rotator.run_with_failover(
                    creds,
                    lambda cred: _ise_single_call(
                        cred, creds, pcm_bytes, text, "read_sentence", timeout
                    ),
                )
            except Exception:
                return xml_str
            fb_rejected, fb_except, fb_score = _extract_ise_xml_status(fallback_xml)
            if not fb_rejected and fb_except == 0 and fb_score > 0.0:
                return fallback_xml
    return xml_str


async def _iat_single_segment(
    cred: XfCredential,
    all_creds: Sequence[XfCredential],
    pcm_bytes: bytes,
    timeout: float,
) -> str:
    import websockets  # lazy import

    effective_timeout = max(float(timeout), (len(pcm_bytes) / BYTES_PER_SEC_16K_MONO) + 25.0)

    async def _attempt(api_key: str, api_secret: str) -> str:
        url = build_xf_signed_url("iat-api.xfyun.cn", "/v2/iat", api_key, api_secret)
        async with websockets.connect(url, open_timeout=10, close_timeout=5, max_size=4 * 1024 * 1024) as ws:
            parts: list[str] = []

            async def _send_all() -> None:
                rs = _get_rust()
                if rs is not None:
                    for frame in rs.build_iat_audio_frames(cred.app_id, pcm_bytes, IAT_FRAME_CHUNK_BYTES):
                        await ws.send(frame)
                        await asyncio.sleep(0.025)
                    return
                frames = _chunk_pcm(pcm_bytes, chunk_size=IAT_FRAME_CHUNK_BYTES) or [b""]
                for idx, chunk in enumerate(frames):
                    is_first = idx == 0
                    frame: dict[str, Any] = {
                        "data": {
                            "status": 0 if is_first else 1,
                            "format": "audio/L16;rate=16000",
                            "encoding": "raw",
                            "audio": base64.b64encode(chunk).decode("ascii"),
                        }
                    }
                    if is_first:
                        frame["common"] = {"app_id": cred.app_id}
                        frame["business"] = {
                            "language": "en_us",
                            "domain": "iat",
                            "vad_eos": 5000,
                            "ptt": 1,
                        }
                    await ws.send(json.dumps(frame))
                    await asyncio.sleep(0.025)
                await ws.send(
                    json.dumps(
                        {
                            "data": {
                                "status": 2,
                                "format": "audio/L16;rate=16000",
                                "encoding": "raw",
                                "audio": "",
                            }
                        }
                    )
                )

            async def _recv_text() -> str:
                async for message in ws:
                    payload = json.loads(message)
                    code = int(payload.get("code") or 0)
                    if code != 0:
                        msg = sanitize_xf_error(
                            str(payload.get("message") or f"IAT error {code}"),
                            all_creds,
                        )
                        raise XfUpstreamError(
                            f"[{cred.name}] 讯飞 IAT 错误({code}): {msg}",
                            code=code,
                            key_name=cred.name,
                        )
                    data = payload.get("data") or {}
                    result = data.get("result") or {}
                    for ws_item in result.get("ws") or []:
                        cw = ws_item.get("cw") or []
                        if cw:
                            word = str(cw[0].get("w") or "")
                            if word:
                                parts.append(word)
                    if int(data.get("status") or 0) == 2:
                        break
                return "".join(parts).strip()

            send_task = asyncio.create_task(_send_all())
            try:
                try:
                    return await asyncio.wait_for(_recv_text(), timeout=effective_timeout)
                except asyncio.TimeoutError:
                    partial = "".join(parts).strip()
                    if partial:
                        return partial
                    raise
            finally:
                if not send_task.done():
                    send_task.cancel()
                    try:
                        await send_task
                    except (asyncio.CancelledError, Exception):
                        pass

    try:
        return await _attempt(cred.api_key, cred.api_secret)
    except XfUpstreamError:
        raise
    except Exception as exc:
        http_status = _extract_ws_http_status(exc)
        if http_status == 401 and cred.api_key != cred.api_secret:
            try:
                return await _attempt(cred.api_secret, cred.api_key)
            except XfUpstreamError:
                raise
            except Exception as exc2:
                raise XfUpstreamError(
                    f"[{cred.name}] 讯飞 IAT 连接失败: {_extract_ws_error_detail(exc, all_creds)}",
                    code=http_status,
                    key_name=cred.name,
                ) from exc2
        raise XfUpstreamError(
            f"[{cred.name}] 讯飞 IAT 连接失败: {_extract_ws_error_detail(exc, all_creds)}",
            code=http_status,
            key_name=cred.name,
        ) from exc


async def transcribe_iat_pcm(
    pcm_bytes: bytes,
    *,
    timeout: float = 35.0,
    env: Optional[Mapping[str, str]] = None,
    rotator: Optional[XfKeyPoolRotator] = None,
) -> str:
    """Transcribe 16kHz/16-bit mono PCM (supports >55s via quiet-valley splitting)."""
    if not pcm_bytes:
        return ""
    creds = resolve_xf_credentials(env)
    active_rotator = _DEFAULT_XF_ROTATOR if rotator is None else rotator
    segments = split_pcm_by_silence(pcm_bytes, min_chunk_sec=42, max_chunk_sec=55)
    if len(segments) == 1:
        piece = await active_rotator.run_with_failover(
            creds,
            lambda cred, s=segments[0]: _iat_single_segment(cred, creds, s, timeout),
        )
        return str(piece or "").strip()

    sem = asyncio.Semaphore(2)

    async def _run_seg(seg: bytes) -> str:
        async with sem:
            return await active_rotator.run_with_failover(
                creds,
                lambda cred, s=seg: _iat_single_segment(cred, creds, s, timeout),
            )

    tasks = [asyncio.create_task(_run_seg(seg)) for seg in segments]
    try:
        raw_pieces = await asyncio.gather(*tasks)
    except BaseException:
        for t in tasks:
            if not t.done():
                t.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        raise
    transcripts = [cleaned for piece in raw_pieces if (cleaned := str(piece or "").strip())]
    return " ".join(transcripts).strip()
