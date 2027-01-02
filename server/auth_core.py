#!/usr/bin/env python3
"""OpenCELST 统一账号系统核心逻辑层（低内存 SQLite WAL + Argon2id/scrypt + 防滥注册 PoW）。

设计目标：
  * 复用现有 FastAPI 进程，零额外守护进程，稳态内存增量 < 8 MB（适配 1C1G VPS）
  * 尽量只依赖 Python 标准库（sqlite3/hashlib/hmac/secrets/threading），确保 CI 无 pip 依赖即可单测
  * 若运行环境安装了 argon2-cffi 与 Pillow，自动启用 OWASP Argon2id 与 256×256 去 EXIF 头像裁剪
  * 所有冷却、唯一会话、防重放、数据隔离规则严格在服务端执行
"""
from __future__ import annotations

import base64
import datetime as _dt
import hashlib
import hmac
import html as _html
import io
import ipaddress
import json
import logging
import math
import os
import re
import secrets
import sqlite3
import threading
import time
from collections import deque
from pathlib import Path
from typing import Any, Mapping, Optional

SHANGHAI_TZ = _dt.timezone(_dt.timedelta(hours=8))

EMAIL_CODE_TTL_SEC = 30 * 60  # 30 分钟
EMAIL_CODE_RESEND_COOLDOWN_SEC = 60  # 60 秒后可再次发送
EMAIL_REBIND_COOLDOWN_SEC = 15 * 86400  # 15 天
FREE_EMAIL_CHANGES = 1  # 注册自带 1 次换绑机会
EMAIL_ALREADY_BOUND_MSG = "该邮箱已被其他账号绑定，一个邮箱仅可对应一个账号和 ID"
USERNAME_ALREADY_TAKEN_MSG = "该用户名已被使用，请换一个昵称"
USERNAME_AND_EMAIL_TAKEN_MSG = "该用户名已被使用，且该邮箱已被其他账号绑定（一个邮箱仅可对应一个账号和 ID）"
PASSWORD_CHANGE_COOLDOWN_SEC = 7 * 86400  # 历史常量保留兼容，不再限制修改频率
PASSWORD_CHANGE_HUMAN_VERIFY_THRESHOLD = 3  # 连续修改 3 次后，第 4 次触发人机验证
PASSWORD_CHANGE_STREAK_WINDOW_SEC = 24 * 3600
MAX_INVITE_CODE_USES = 5
INVITE_REWARD_DAYS = 7
SESSION_DEFAULT_TTL_SEC = 90 * 86400  # 90 天（滑动续期）
SESSION_MAX_PER_USER = 10
SESSION_REVOKED_REASON_PASSWORD_RESET = "password_reset"
SESSION_REVOKED_REASON_PASSWORD_CHANGE = "password_change"
SESSION_REVOKED_REASON_BANNED = "account_banned"
SESSION_REVOKED_RETENTION_SEC = 7 * 86400
SESSION_REVOKED_PASSWORD_RESET_MSG = "账号密码已重置，当前设备的旧登录态已自动失效，请使用新密码重新登录"
SESSION_REVOKED_PASSWORD_CHANGE_MSG = "账号密码已在其他设备修改，当前设备的旧登录态已自动失效，请使用新密码重新登录"
SUPPORT_APPEAL_EMAIL = "support@opencelst.cv"
IP_JUMP_WINDOW_SEC = 1800  # 30 分钟
IP_JUMP_BAN_DISTINCT_BUCKETS = 5  # 30 分钟内 4 个不同 /24 或 /48 网络段内算正常，第 5 个触发封禁
IP_DAILY_WINDOW_SEC = 24 * 3600  # 24 小时宽松多 IP 窗口
IP_DAILY_BAN_DISTINCT_BUCKETS = 8  # 24 小时内 7 个不同 /24 或 /48 网络段内算正常，第 8 个触发封禁
DEVICE_SHARE_WINDOW_SEC = 24 * 3600  # 24 小时多设备窗口
DEVICE_SHARE_BAN_DISTINCT = 5  # 24 小时内 4 台设备内算正常，第 5 台触发封禁
IP_BLACKLIST_BAN_THRESHOLD = 5  # 同一 IP 封禁满 5 个账号自动全站拉黑
ACCOUNT_CHURN_WINDOW_SEC = 24 * 3600  # 注册→注销→再注册 恶意循环检测时间窗（默认 24 小时）
ACCOUNT_CHURN_RETENTION_SEC = 7 * 86400  # 账号生命周期事件保留时长
ACCOUNT_CHURN_REASON = "短时间内恶意注册注销后再次注册"
EMAIL_BLACKLISTED_MSG = "该邮箱已加入黑名单，无法用于注册或绑定"
IP_BLACKLISTED_MSG = f"当前 IP 已被全站禁止访问，如有异议请发送邮件至 {SUPPORT_APPEAL_EMAIL} 申请人工审核"
ACCOUNT_CHURN_BLACKLISTED_MSG = f"检测到同一 IP 或邮箱在短时间内频繁注册并注销账号，当前已禁止注册、登录及访问官网。如有异议请发送邮件至 {SUPPORT_APPEAL_EMAIL} 申请人工审核"


def _parse_threshold_env(key: str, default: int, *, min_val: int) -> int:
    raw = str(os.environ.get(key, "") or "").strip()
    if raw:
        try:
            return max(min_val, int(raw))
        except ValueError:
            pass
    return default


def _parse_ip_or_cidr(raw: str) -> tuple[bool, str]:
    s = str(raw or "").strip()
    if not s:
        raise AuthError("请提供有效 IP 或 CIDR 网段")
    if "/" in s:
        try:
            net = ipaddress.ip_network(s, strict=False)
        except ValueError as exc:
            raise AuthError("请提供有效的 IP 或 CIDR 网段") from exc
        return True, str(net)
    try:
        ip_obj = ipaddress.ip_address(s)
    except ValueError as exc:
        raise AuthError("请提供有效的 IP 或 CIDR 网段") from exc
    return False, str(ip_obj)


def _normalize_asn(raw: Any) -> str:
    s = str(raw or "").strip()
    if s.lower().startswith("as"):
        s = s[2:].strip()
    if not s or not s.isdigit() or len(s) > 10:
        raise AuthError("请提供有效的 ASN 编号（如 13335 或 AS13335）")
    return str(int(s))


def _normalize_email_domain(raw: Any) -> str:
    d = str(raw or "").strip().lower().lstrip("@").strip(".")
    if not d or len(d) > 180 or "." not in d or " " in d:
        raise AuthError("请提供有效的邮箱域名（如 example.edu.cn）")
    labels = d.split(".")
    if any(
        (
            not lbl
            or len(lbl) > 63
            or lbl.startswith("-")
            or lbl.endswith("-")
            or not all(ch.isascii() and (ch.isalnum() or ch == "-") for ch in lbl)
        )
        for lbl in labels
    ):
        raise AuthError("请提供有效的邮箱域名（如 example.edu.cn）")
    return d


def _domain_matches_rules(domain: str, domain_set: set[str]) -> bool:
    d = str(domain or "").strip().lower().strip(".")
    if not d or not domain_set:
        return False
    parts = d.split(".")
    for i in range(len(parts) - 1):
        if ".".join(parts[i:]) in domain_set:
            return True
    return d in domain_set


def _ip_matches_nets(
    raw_ip: str,
    nets: list[ipaddress.IPv4Network | ipaddress.IPv6Network],
) -> bool:
    if not raw_ip or not nets:
        return False
    try:
        ip_obj = ipaddress.ip_address(raw_ip)
    except ValueError:
        return False
    for net in nets:
        if ip_obj.version == net.version and ip_obj in net:
            return True
    return False


def _ip_jump_ban_threshold() -> int:
    return _parse_threshold_env("IP_JUMP_BAN_DISTINCT_BUCKETS", IP_JUMP_BAN_DISTINCT_BUCKETS, min_val=2)


def _ip_daily_ban_threshold() -> int:
    return _parse_threshold_env("IP_DAILY_BAN_DISTINCT_BUCKETS", IP_DAILY_BAN_DISTINCT_BUCKETS, min_val=3)


def _device_share_ban_threshold() -> int:
    return _parse_threshold_env("DEVICE_SHARE_BAN_DISTINCT", DEVICE_SHARE_BAN_DISTINCT, min_val=2)


def normalize_device_fingerprint(ua: str = "", device_id: str = "", secret: str = "") -> tuple[str, str]:
    """生成宽松且耐升级的设备指纹（忽略 App/浏览器版本号，避免升级软件误判为新设备）。"""
    clean_id = str(device_id or "").strip()[:128]
    if clean_id:
        label = f"id:{clean_id[:16]}"
        dev_hash = hashlib.sha256(f"{secret}:devid:{clean_id}".encode("utf-8")).hexdigest()[:24]
        return dev_hash, label
    raw_ua = str(ua or "").strip().lower()
    if not raw_ua:
        return "", ""
    if "ipad" in raw_ua:
        os_name = "ipados"
    elif "iphone" in raw_ua or "ipod" in raw_ua:
        os_name = "ios"
    elif "android" in raw_ua:
        os_name = "android"
    elif "windows" in raw_ua:
        os_name = "windows"
    elif "mac os" in raw_ua or "macintosh" in raw_ua or "darwin" in raw_ua:
        os_name = "macos"
    elif "linux" in raw_ua:
        os_name = "linux"
    else:
        os_name = "other"

    if "dart/" in raw_ua or "opencelst" in raw_ua:
        client_name = "opencelst-app"
    elif "edg/" in raw_ua or "edga/" in raw_ua or "edgios/" in raw_ua:
        client_name = "edge"
    elif "firefox/" in raw_ua or "fxios/" in raw_ua:
        client_name = "firefox"
    elif "chrome/" in raw_ua or "crios/" in raw_ua:
        client_name = "chrome"
    elif "safari/" in raw_ua:
        client_name = "safari"
    elif "webview" in raw_ua or "; wv)" in raw_ua:
        client_name = "webview"
    else:
        client_name = "other"

    label = f"{os_name}:{client_name}"
    dev_hash = hashlib.sha256(f"{secret}:devua:{label}".encode("utf-8")).hexdigest()[:24]
    return dev_hash, label


def _account_churn_window_sec() -> int:
    raw = str(os.environ.get("ACCOUNT_CHURN_WINDOW_SEC", "") or "").strip()
    if raw:
        try:
            return max(60, int(raw))
        except ValueError:
            pass
    return ACCOUNT_CHURN_WINDOW_SEC


def _is_auto_blacklistable_ip(ip: str) -> bool:
    raw = str(ip or "").strip()
    if not raw or raw.lower() in ("unknown", "testclient", "localhost"):
        return False
    try:
        addr = ipaddress.ip_address(raw)
        return not addr.is_loopback
    except ValueError:
        return False


def _has_register_then_delete(event_types: list[str]) -> bool:
    seen_register = False
    for ev in event_types:
        if ev == "register":
            seen_register = True
        elif ev == "delete" and seen_register:
            return True
    return False
CHALLENGE_TTL_SEC = 300  # 5 分钟
CHALLENGE_DEFAULT_DIFFICULTY = 16
MAX_AVATAR_BYTES = 2 * 1024 * 1024  # 2 MB
MAX_CODE_ATTEMPTS = 5

# Pro 会员与免费配额常量
PERMANENT_PRO_USERNAMES: frozenset[str] = frozenset({"ZZY", "LZD"})
FREE_REAL_PAPER_IDS: frozenset[str] = frozenset({"2026-A", "2026-B"})
FREE_AI_GEN_LIMIT = 1
FREE_DAILY_EXAM_LIMIT = 2
AI_GEN_RUNNING_STALE_SEC = 15 * 60  # 15 分钟超时释放僵死 running 占坑
REDEEM_CODE_PREFIX = "Premium"
LEGACY_PRO_CODE_REVOKED_MSG = "旧版 PRO 兑换码已作废，请使用新版 Premium- 开头兑换码"
REDEEM_CODE_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
_REDEEM_CODE_CLEAN_RE = re.compile(r"[^A-Z0-9]")
INVITE_CODE_COUNT_DEFAULT = 1
_INVITE_CODE_CLEAN_RE = re.compile(r"[^A-Z0-9]")

try:
    from server import email_policy as _email_policy
except Exception:
    import email_policy as _email_policy  # type: ignore

_log = logging.getLogger("opencelst.auth_core")

# 常见一次性/临时/转发批量邮箱域名（由 email_policy 统一维护并重导出）
DISPOSABLE_EMAIL_DOMAINS: frozenset[str] = _email_policy.DISPOSABLE_EMAIL_DOMAINS

# 常见国家/地区公共二级域名后缀（由 email_policy 统一维护并重导出）
_PUBLIC_TWO_LEVEL_TLDS: frozenset[str] = _email_policy.PUBLIC_TWO_LEVEL_TLDS

# 免费公共二级/动态子域名后缀（由 email_policy 统一维护并重导出）
_BLOCKED_FREE_SUBDOMAIN_SUFFIXES: tuple[str, ...] = _email_policy.BLOCKED_FREE_SUBDOMAIN_SUFFIXES

_USERNAME_CTRL_RE = re.compile(r"[\x00-\x1f\x7f]")
_USERNAME_ALLOWED_RE = re.compile(r"^[A-Za-z0-9_\-.\u4e00-\u9fff ]+$")
_EIGHT_DIGIT_RE = re.compile(r"^\d{8}$")
_EMAIL_RE = _email_policy.EMAIL_SYNTAX_RE
_CODE_6_RE = re.compile(r"^\d{6}$")

# 可选依赖：Rust 原生加速（优先，避免加载 argon2-cffi/Pillow 节省 ~35-40MB 内存）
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


HAS_RUST_NATIVE = _get_rust() is not None
HAS_RUST_AVATAR = HAS_RUST_NATIVE

# 可选依赖：argon2-cffi（1C1G 调优参数：19 MiB, t=2, p=1）与模块级串行锁防内存尖峰
_HASH_LOCK = threading.Semaphore(1)
if HAS_RUST_NATIVE:
    _ARGON2_HASHER = None
    _Argon2Invalid = ValueError  # type: ignore
    _Argon2Mismatch = ValueError  # type: ignore
    HAS_ARGON2 = True
    _PILImage = None
    _PILImageOps = None
    HAS_PILLOW = False
else:
    try:
        from argon2 import PasswordHasher as _Argon2Hasher  # type: ignore
        from argon2.exceptions import InvalidHashError as _Argon2Invalid  # type: ignore
        from argon2.exceptions import VerifyMismatchError as _Argon2Mismatch  # type: ignore

        _ARGON2_HASHER = _Argon2Hasher(
            time_cost=2,
            memory_cost=19456,
            parallelism=1,
            hash_len=32,
            salt_len=16,
        )
        HAS_ARGON2 = True
    except Exception:  # pragma: no cover - fallback when argon2-cffi not installed
        _ARGON2_HASHER = None
        _Argon2Invalid = ValueError  # type: ignore
        _Argon2Mismatch = ValueError  # type: ignore
        HAS_ARGON2 = False

    import importlib.util as _importlib_util

    _PILImage = None
    _PILImageOps = None
    try:
        HAS_PILLOW = _importlib_util.find_spec("PIL") is not None
    except Exception:  # pragma: no cover
        HAS_PILLOW = False


def _ensure_pillow():
    """Lazily import Pillow only when processing an avatar without Rust native support."""
    global _PILImage, _PILImageOps, HAS_PILLOW
    if _PILImage is not None and _PILImageOps is not None:
        return _PILImage, _PILImageOps
    if not HAS_PILLOW:
        return None, None
    try:
        from PIL import Image as _img  # type: ignore
        from PIL import ImageOps as _ops  # type: ignore

        _PILImage = _img
        _PILImageOps = _ops
        return _PILImage, _PILImageOps
    except Exception:  # pragma: no cover
        HAS_PILLOW = False
        return None, None


# ---------------------------------------------------------------------------
# 异常类型
# ---------------------------------------------------------------------------


class AuthError(ValueError):
    """面向用户的认证错误（message 为简体中文，可直接返回前端）。"""

    status_code: int = 400

    def __init__(self, message: str, *, status_code: int = 400, extra: Optional[dict[str, Any]] = None) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.extra = extra or {}


class ConflictError(AuthError):
    def __init__(self, message: str, *, extra: Optional[dict[str, Any]] = None) -> None:
        super().__init__(message, status_code=409, extra=extra)


class UnauthorizedError(AuthError):
    def __init__(self, message: str = "请先登录") -> None:
        super().__init__(message, status_code=401)


class CooldownError(AuthError):
    def __init__(self, message: str, *, available_at: int) -> None:
        super().__init__(message, status_code=429, extra={"available_at": available_at})


class RateLimitError(AuthError):
    def __init__(self, message: str) -> None:
        super().__init__(message, status_code=429)


class ProRequiredError(AuthError):
    def __init__(self, message: str, *, code: str = "pro_required", extra: Optional[dict[str, Any]] = None) -> None:
        merged: dict[str, Any] = {"code": code}
        if extra:
            merged.update(extra)
        super().__init__(message, status_code=403, extra=merged)


BUILTIN_SPARK_ACCESS_DENIED_MSG = (
    "当前账号暂未开通内置 Spark 模型使用权限，请在「设置 · 高级设置」中配置自定义大模型接口"
)


class BuiltinSparkAccessDeniedError(AuthError):
    def __init__(self, message: str = BUILTIN_SPARK_ACCESS_DENIED_MSG) -> None:
        super().__init__(
            message,
            status_code=403,
            extra={"code": "builtin_spark_access_denied"},
        )


# ---------------------------------------------------------------------------
# 时间、限流、校验
# ---------------------------------------------------------------------------


def now_ts() -> int:
    return int(time.time())


def format_shanghai_time(ts: Optional[int]) -> str:
    if not ts:
        return ""
    return _dt.datetime.fromtimestamp(int(ts), tz=_dt.timezone.utc).astimezone(SHANGHAI_TZ).strftime(
        "%Y-%m-%d %H:%M"
    )


def iso_utc(ts: Optional[int] = None) -> str:
    t = now_ts() if ts is None else int(ts)
    return _dt.datetime.fromtimestamp(t, tz=_dt.timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def compute_cycle_next_available(
    created_at: int,
    last_used_at: Optional[int],
    period_sec: int,
    current_ts: int,
) -> Optional[int]:
    """按注册时间锚定周期计算下次可重置时间戳（未使用周期自动顺延，注册即获首次机会）。"""
    if period_sec <= 0:
        return None
    base = int(created_at)
    now = int(current_ts)
    if last_used_at is None:
        return None
    if now < base:
        return base + period_sec
    cycle_idx = max(0, (now - base) // period_sec)
    cycle_start = base + cycle_idx * period_sec
    if int(last_used_at) < cycle_start:
        return None
    return base + (cycle_idx + 1) * period_sec


def _row_optional_int(row: sqlite3.Row, col: str) -> Optional[int]:
    try:
        val = row[col]
        return int(val) if val else None
    except (KeyError, IndexError):
        return None


def remaining_days_label(target_ts: int, current_ts: int) -> str:
    diff = max(0, int(target_ts) - int(current_ts))
    days = diff // 86400
    hours = (diff % 86400 + 3599) // 3600
    if days >= 1:
        return f"{days} 天"
    if hours >= 1:
        return f"{hours} 小时"
    return "不到 1 小时"


def shanghai_day_key(ts: Optional[int] = None) -> str:
    t = now_ts() if ts is None else int(ts)
    return _dt.datetime.fromtimestamp(t, tz=_dt.timezone.utc).astimezone(SHANGHAI_TZ).strftime("%Y-%m-%d")


def normalize_redeem_code(raw: Any) -> str:
    cleaned = _REDEEM_CODE_CLEAN_RE.sub("", str(raw or "").strip().upper())
    if len(cleaned) < 8 or len(cleaned) > 32:
        raise AuthError("兑换码格式无效，请核对后重试")
    return cleaned


def generate_invite_code() -> str:
    chars = "".join(secrets.choice(REDEEM_CODE_ALPHABET) for _ in range(8))
    return f"INV-{chars[0:4]}-{chars[4:8]}"


def normalize_invite_code(raw: Any) -> str:
    cleaned = _INVITE_CODE_CLEAN_RE.sub("", str(raw or "").strip().upper())
    if not cleaned:
        return ""
    if cleaned.startswith("INV") and len(cleaned) == 11:
        body = cleaned[3:]
        return f"INV-{body[0:4]}-{body[4:8]}"
    if len(cleaned) == 8:
        return f"INV-{cleaned[0:4]}-{cleaned[4:8]}"
    return str(raw or "").strip().upper()


def generate_redeem_code() -> str:
    chars = "".join(secrets.choice(REDEEM_CODE_ALPHABET) for _ in range(12))
    return f"{REDEEM_CODE_PREFIX}-{chars[0:4]}-{chars[4:8]}-{chars[8:12]}"


def hash_redeem_code(normalized_code: str) -> str:
    return hashlib.sha256(f"oc-pro-v1:{normalized_code}".encode("utf-8")).hexdigest()


def make_code_hint(formatted_code: str) -> str:
    cleaned = _REDEEM_CODE_CLEAN_RE.sub("", str(formatted_code or "").upper())
    if cleaned.startswith("PREMIUM") and len(cleaned) == 19:
        return f"Premium-{cleaned[7:11]}-****-{cleaned[15:19]}"
    if cleaned.startswith("PRO") and len(cleaned) == 15:
        return f"PRO-{cleaned[3:7]}-****-{cleaned[11:15]}"
    if len(cleaned) >= 8:
        return f"{cleaned[:4]}-****-{cleaned[-4:]}"
    return "****"


class SlidingWindowLimiter:
    """线程安全的内存滑动窗口限流器（单进程 uvicorn，控制最大 key 数防内存增长）。"""

    def __init__(self, limit: int, window_sec: float) -> None:
        self.limit = limit
        self.window = window_sec
        self._hits: dict[str, deque[float]] = {}
        self._lock = threading.Lock()
        rs = _get_rust()
        self._rust = rs.RustSlidingWindowLimiter(limit, float(window_sec)) if rs is not None else None

    def hit(self, key: str, now: Optional[float] = None) -> bool:
        if self._rust is not None:
            return bool(self._rust.hit(key, now))
        t = time.monotonic() if now is None else now
        with self._lock:
            q = self._hits.setdefault(key, deque())
            while q and t - q[0] >= self.window:
                q.popleft()
            if len(q) >= self.limit:
                return False
            q.append(t)
            if len(self._hits) > 20000:
                for k in list(self._hits)[:5000]:
                    if not self._hits[k] or t - self._hits[k][-1] >= self.window:
                        self._hits.pop(k, None)
            return True

    def retry_after(self, key: str, now: Optional[float] = None) -> int:
        if self._rust is not None:
            return int(self._rust.retry_after(key, now))
        t = time.monotonic() if now is None else now
        with self._lock:
            q = self._hits.get(key)
            if not q:
                return 0
            while q and t - q[0] >= self.window:
                q.popleft()
            if not q:
                self._hits.pop(key, None)
                return 0
            if len(q) >= self.limit:
                return max(1, int(math.ceil(self.window - (t - q[0]))))
            return 0

    def release_last(self, key: str) -> None:
        if self._rust is not None:
            self._rust.release_last(key)
            return
        with self._lock:
            q = self._hits.get(key)
            if not q:
                return
            q.pop()
            if not q:
                self._hits.pop(key, None)

    def clear(self) -> None:
        if self._rust is not None:
            self._rust.clear()
            return
        with self._lock:
            self._hits.clear()


def hash_ip(ip: str, secret: str = "") -> str:
    return hmac.new(
        (secret or "oc-auth-ip").encode("utf-8"),
        (ip or "unknown").encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()[:24]


def normalize_ip_bucket(ip: str) -> str:
    """将 IP 归一化到宽松网络段（IPv4 /24、IPv6 /48），避免移动基站或 CGNAT 轮换误封。"""
    raw = str(ip or "").strip()
    if not raw or raw.lower() in ("unknown", "testclient"):
        return ""
    try:
        addr = ipaddress.ip_address(raw)
    except ValueError:
        return ""
    if addr.is_loopback or addr.is_unspecified:
        return ""
    if isinstance(addr, ipaddress.IPv4Address):
        net = ipaddress.ip_network(f"{addr}/24", strict=False)
        return f"v4:{net}"
    net = ipaddress.ip_network(f"{addr}/48", strict=False)
    return f"v6:{net}"


def mask_ip_for_log(ip: str) -> str:
    raw = str(ip or "").strip()
    if not raw:
        return ""
    try:
        addr = ipaddress.ip_address(raw)
    except ValueError:
        return ""
    if isinstance(addr, ipaddress.IPv4Address):
        parts = str(addr).split(".")
        return f"{parts[0]}.{parts[1]}.*.*"
    net = ipaddress.ip_network(f"{addr}/48", strict=False)
    return f"{net}"


def format_account_banned_message(user_id: str, reason: str = "") -> str:
    clean_uid = str(user_id or "").strip() or "未知"
    clean_reason = str(reason or "").strip() or "违反使用规范"
    return (
        f"账号已被封禁（原因：{clean_reason}）。"
        f"如有异议，请使用绑定邮箱发送申诉邮件至 {SUPPORT_APPEAL_EMAIL} "
        f"并附上你的用户 ID（{clean_uid}）申请人工审核。"
    )


def validate_username(raw: Any) -> str:
    s = _USERNAME_CTRL_RE.sub("", str(raw or "")).strip()
    s = re.sub(r"\s+", " ", s)
    if len(s) < 2 or len(s) > 24:
        raise AuthError("用户名需为 2–24 个字符")
    if not _USERNAME_ALLOWED_RE.match(s):
        raise AuthError("用户名仅支持中英文、数字、空格、下划线、短横线与点号")
    if _EIGHT_DIGIT_RE.match(s):
        raise AuthError("用户名不能为纯 8 位数字（避免与系统用户 ID 冲突）")
    return s


def validate_password(raw: Any) -> str:
    pw = str(raw or "")
    if len(pw) < 6 or len(pw) > 72:
        raise AuthError("密码长度需为 6–72 个字符")
    if not pw.strip():
        raise AuthError("密码不能全为空格")
    return pw


def is_disposable_email_domain(domain: str) -> bool:
    return _email_policy.is_disposable_email_domain(domain)


def canonicalize_email(raw: Any) -> str:
    return _email_policy.canonicalize_email(raw)


def validate_email_syntax(raw: Any) -> str:
    try:
        return _email_policy.validate_email_syntax(raw)
    except _email_policy.EmailPolicyError as exc:
        raise AuthError(str(exc), status_code=400, extra={"code": exc.code, "field": exc.field}) from exc


def validate_email(raw: Any) -> str:
    try:
        delivery_email, _canonical = _email_policy.check_email_policy(raw)
        return delivery_email
    except _email_policy.EmailPolicyError as exc:
        raise AuthError(str(exc), status_code=400, extra={"code": exc.code, "field": exc.field}) from exc


def validate_otp_code(raw: Any) -> str:
    code = str(raw or "").strip()
    if not _CODE_6_RE.match(code):
        raise AuthError("验证码应为 6 位数字")
    return code


def avatar_initial(username: str) -> str:
    s = (username or "").strip()
    if not s:
        return "O"
    ch = s[0]
    return ch.upper() if ("a" <= ch <= "z") else ch


def generate_user_id_candidate() -> str:
    return str(secrets.randbelow(90_000_000) + 10_000_000)


def generate_email_code() -> str:
    return f"{secrets.randbelow(1_000_000):06d}"


def hash_token(token: str) -> str:
    return hashlib.sha256((token or "").encode("utf-8")).hexdigest()


def hash_email_code(email_lower: str, purpose: str, code: str, secret: str) -> str:
    msg = f"{purpose}|{email_lower}|{code}".encode("utf-8")
    return hmac.new((secret or "oc-otp").encode("utf-8"), msg, hashlib.sha256).hexdigest()


# ---------------------------------------------------------------------------
# 密码哈希（Argon2id 优先，stdlib scrypt 回退）
# ---------------------------------------------------------------------------


def hash_password(password: str) -> str:
    pw = str(password or "")
    rs = _get_rust()
    if rs is not None:
        return str(rs.hash_password(pw))
    with _HASH_LOCK:
        if HAS_ARGON2 and _ARGON2_HASHER is not None:
            return _ARGON2_HASHER.hash(pw)
        salt = secrets.token_bytes(16)
        dk = hashlib.scrypt(pw.encode("utf-8"), salt=salt, n=2**14, r=8, p=1, dklen=32)
        return "scrypt$16384$8$1$" + base64.b64encode(salt).decode("ascii") + "$" + base64.b64encode(dk).decode("ascii")


def verify_password(password: str, stored_hash: str) -> bool:
    if not password or not stored_hash:
        return False
    if stored_hash.startswith("$argon2"):
        rs = _get_rust()
        if rs is not None:
            return bool(rs.verify_argon2_password(password, stored_hash))
    with _HASH_LOCK:
        if stored_hash.startswith("$argon2"):
            if not HAS_ARGON2 or _ARGON2_HASHER is None:
                return False
            try:
                return bool(_ARGON2_HASHER.verify(stored_hash, password))
            except (_Argon2Mismatch, _Argon2Invalid, Exception):
                return False
        if stored_hash.startswith("scrypt$"):
            try:
                _, n_s, r_s, p_s, salt_b64, dk_b64 = stored_hash.split("$", 5)
                salt = base64.b64decode(salt_b64)
                expected = base64.b64decode(dk_b64)
                dk = hashlib.scrypt(
                    password.encode("utf-8"),
                    salt=salt,
                    n=int(n_s),
                    r=int(r_s),
                    p=int(p_s),
                    dklen=len(expected),
                )
                return hmac.compare_digest(dk, expected)
            except Exception:
                return False
        return False


# ---------------------------------------------------------------------------
# 轻量防滥注册 Proof-of-Work Challenge（HMAC 签名 + 防重放）
# ---------------------------------------------------------------------------


def _leading_zero_bits(digest: bytes) -> int:
    rs = _get_rust()
    if rs is not None:
        return int(rs.leading_zero_bits(digest))
    count = 0
    for b in digest:
        if b == 0:
            count += 8
        else:
            count += 8 - b.bit_length()
            break
    return count


def issue_challenge(secret: str, *, difficulty: int = CHALLENGE_DEFAULT_DIFFICULTY, ttl: int = CHALLENGE_TTL_SEC) -> dict[str, Any]:
    ts = now_ts()
    rand = secrets.token_hex(8)
    payload = f"{ts}.{difficulty}.{rand}"
    sig = hmac.new((secret or "oc-pow").encode("utf-8"), payload.encode("ascii"), hashlib.sha256).hexdigest()[:32]
    token = f"{payload}.{sig}"
    return {"challenge": token, "difficulty": difficulty, "expires_in": ttl}


def solve_challenge(challenge: str, difficulty: int) -> str:
    """求解器（单测 / 脚本 / CLI 创建账号使用）。"""
    rs = _get_rust()
    if rs is not None:
        return str(rs.solve_challenge(challenge, int(difficulty)))
    nonce = 0
    prefix = f"{challenge}:"
    while True:
        cand = str(nonce)
        d = hashlib.sha256((prefix + cand).encode("utf-8")).digest()
        if _leading_zero_bits(d) >= difficulty:
            return cand
        nonce += 1


class ChallengeReplayGuard:
    def __init__(self) -> None:
        self._used: dict[str, int] = {}
        self._lock = threading.Lock()
        rs = _get_rust()
        self._rust = rs.RustChallengeReplayGuard() if rs is not None else None

    def is_used(self, token: str, current_ts: int) -> bool:
        if self._rust is not None and hasattr(self._rust, "is_used"):
            return bool(self._rust.is_used(token, int(current_ts)))
        with self._lock:
            exp = self._used.get(token)
            return exp is not None and exp >= current_ts

    def mark_if_unused(self, token: str, exp_ts: int, current_ts: int) -> bool:
        if self._rust is not None:
            ok = bool(self._rust.mark_if_unused(token, int(exp_ts), int(current_ts)))
            if ok and not hasattr(self._rust, "is_used"):
                with self._lock:
                    if len(self._used) > 10000:
                        expired = [k for k, v in self._used.items() if v < current_ts]
                        for k in expired:
                            self._used.pop(k, None)
                    self._used[token] = exp_ts
            return ok
        with self._lock:
            if len(self._used) > 10000:
                expired = [k for k, v in self._used.items() if v < current_ts]
                for k in expired:
                    self._used.pop(k, None)
            if token in self._used:
                return False
            self._used[token] = exp_ts
            return True


def verify_challenge(
    secret: str,
    token: str,
    nonce: str,
    *,
    replay_guard: Optional[ChallengeReplayGuard] = None,
    max_age: int = CHALLENGE_TTL_SEC,
    current_ts: Optional[int] = None,
) -> bool:
    rs = _get_rust()
    if rs is not None:
        now = now_ts() if current_ts is None else int(current_ts)
        exp_ts = rs.verify_challenge_core(secret or "", token or "", nonce or "", int(max_age), now)
        if exp_ts is None:
            return False
        if replay_guard is not None:
            if not replay_guard.mark_if_unused(token, int(exp_ts), now):
                return False
        return True
    if not token or not nonce or len(nonce) > 64:
        return False
    parts = token.split(".")
    if len(parts) != 4:
        return False
    ts_s, diff_s, rand, sig = parts
    try:
        ts = int(ts_s)
        diff = int(diff_s)
    except ValueError:
        return False
    if diff < 8 or diff > 24:
        return False
    now = now_ts() if current_ts is None else int(current_ts)
    if ts > now + 30 or now - ts > max_age:
        return False
    payload = f"{ts}.{diff}.{rand}"
    expected_sig = hmac.new((secret or "oc-pow").encode("utf-8"), payload.encode("ascii"), hashlib.sha256).hexdigest()[:32]
    if not hmac.compare_digest(expected_sig, sig):
        return False
    digest = hashlib.sha256(f"{token}:{nonce}".encode("utf-8")).digest()
    if _leading_zero_bits(digest) < diff:
        return False
    if replay_guard is not None:
        if not replay_guard.mark_if_unused(token, ts + max_age, now):
            return False
    return True


# ---------------------------------------------------------------------------
# 邮件模板（参考 Spaceship 样式 + 现代 iOS 浅/深色配色 token）
# ---------------------------------------------------------------------------


def _clean_email_field(raw: Any, max_len: int = 120) -> str:
    s = _USERNAME_CTRL_RE.sub("", str(raw or ""))
    s = re.sub(r"\s+", " ", s).strip()
    return s[:max_len]


def _get_header_ci(headers: Optional[Mapping[str, str]], name: str) -> str:
    if not headers:
        return ""
    target = name.lower()
    for k, v in headers.items():
        if str(k).lower() == target:
            return str(v or "").strip()
    return ""


_NATIVE_PLATFORM_LABELS: dict[str, str] = {
    "android": "Android",
    "ios": "iOS",
    "ipados": "iPadOS",
    "ipad": "iPadOS",
    "macos": "MacOS",
    "darwin": "MacOS",
    "osx": "MacOS",
    "windows": "Windows",
    "win": "Windows",
    "win32": "Windows",
    "linux": "Linux",
    "harmonyos": "HarmonyOS",
    "ohos": "HarmonyOS",
    "openharmony": "HarmonyOS",
    "fuchsia": "Fuchsia",
}

_NATIVE_UA_PLATFORM_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"\b(?:iPadOS|iPad)\b", re.IGNORECASE), "iPadOS"),
    (re.compile(r"\b(?:iOS|iPhone|iPod)\b", re.IGNORECASE), "iOS"),
    (re.compile(r"\b(?:MacOS|Mac OS(?:\s*X)?|Macintosh|Darwin)\b", re.IGNORECASE), "MacOS"),
    (re.compile(r"\b(?:HarmonyOS|OpenHarmony|OHOS)\b", re.IGNORECASE), "HarmonyOS"),
    (re.compile(r"\bAndroid\b", re.IGNORECASE), "Android"),
    (re.compile(r"\b(?:Windows|Win64|Win32)\b", re.IGNORECASE), "Windows"),
    (re.compile(r"\bLinux\b", re.IGNORECASE), "Linux"),
    (re.compile(r"\bFuchsia\b", re.IGNORECASE), "Fuchsia"),
)


def _extract_native_platform_from_ua(ua_s: str) -> str:
    for pattern, label in _NATIVE_UA_PLATFORM_PATTERNS:
        if pattern.search(ua_s):
            return label
    return ""


def _device_icon(device: str) -> str:
    d = str(device or "").strip()
    if not d:
        return "🖥"
    if d.startswith("Web") or "浏览器" in d:
        return "🌐"
    d_lower = d.lower()
    if any(k in d_lower for k in ("android", "ios", "ipados", "harmonyos", "移动端", "平板")):
        return "📱"
    if any(k in d_lower for k in ("windows", "macos", "linux", "chromeos", "桌面端")):
        return "💻"
    return "🖥"


def summarize_device_from_ua(
    ua: str,
    hints: Optional[Mapping[str, str]] = None,
    *,
    client_platform: str = "",
) -> str:
    """将客户端平台、User-Agent 与可选 Client Hints 格式化为简洁的设备描述。"""
    ua_s = str(ua or "")
    raw_plat = str(client_platform or "").strip() or _get_header_ci(hints, "x-opencelst-platform")
    plat_token = re.sub(r"[\s_-]+", "", raw_plat).lower()
    is_explicit_web = plat_token in ("web", "browser")
    explicit_native = _NATIVE_PLATFORM_LABELS.get(plat_token, "")

    if explicit_native:
        return f"{explicit_native} 客户端"
    if ("OpenCELST" in ua_s or "Dart/" in ua_s) and not is_explicit_web:
        ua_native = _extract_native_platform_from_ua(ua_s)
        return f"{ua_native} 客户端" if ua_native else "OpenCELST 客户端"

    plat_hint = _get_header_ci(hints, "sec-ch-ua-platform").strip('"').strip()
    plat_lower = plat_hint.lower()
    mobile_hint = _get_header_ci(hints, "sec-ch-ua-mobile") == "?1"

    os_name = ""
    if "OpenHarmony" in ua_s or "HarmonyOS" in ua_s or plat_lower in ("harmonyos", "openharmony", "ohos"):
        os_name = "HarmonyOS"
    elif "iPad" in ua_s:
        os_name = "iPadOS"
    elif "iPhone" in ua_s or "iPod" in ua_s:
        os_name = "iOS"
    elif plat_lower == "android" or "Android" in ua_s:
        os_name = "Android"
    elif plat_lower == "windows" or "Windows" in ua_s:
        os_name = "Windows"
    elif plat_lower in ("macos", "mac os x") or "Mac OS X" in ua_s or "Macintosh" in ua_s:
        os_name = "MacOS"
    elif plat_lower in ("chrome os", "chromeos") or "CrOS" in ua_s:
        os_name = "ChromeOS"
    elif plat_lower == "linux" or "Linux" in ua_s:
        os_name = "Linux"

    browser = ""
    if "MicroMessenger/" in ua_s:
        browser = "微信内置浏览器"
    elif "QQ/" in ua_s:
        browser = "QQ 内置浏览器"
    elif "Edg/" in ua_s or "EdgA/" in ua_s or "EdgiOS/" in ua_s:
        browser = "Microsoft Edge"
    elif "OPR/" in ua_s or "Opera/" in ua_s:
        browser = "Opera"
    elif "Firefox/" in ua_s or "FxiOS/" in ua_s:
        browser = "Firefox"
    elif "Chrome/" in ua_s or "CriOS/" in ua_s:
        browser = "Google Chrome"
    elif "Safari/" in ua_s:
        browser = "Safari"

    if os_name or browser:
        parts = ["Web", *[p for p in (os_name, browser) if p]]
        return " · ".join(parts)[:120]
    if is_explicit_web or mobile_hint:
        return "Web 浏览器"
    return ""


_ISO_COUNTRY_NAMES_ZH: dict[str, str] = {
    "AD": "安道尔",
    "AE": "阿联酋",
    "AF": "阿富汗",
    "AG": "安提瓜和巴布达",
    "AI": "安圭拉",
    "AL": "阿尔巴尼亚",
    "AM": "亚美尼亚",
    "AO": "安哥拉",
    "AQ": "南极洲",
    "AR": "阿根廷",
    "AS": "美属萨摩亚",
    "AT": "奥地利",
    "AU": "澳大利亚",
    "AW": "阿鲁巴",
    "AX": "奥兰群岛",
    "AZ": "阿塞拜疆",
    "BA": "波斯尼亚和黑塞哥维那",
    "BB": "巴巴多斯",
    "BD": "孟加拉国",
    "BE": "比利时",
    "BF": "布基纳法索",
    "BG": "保加利亚",
    "BH": "巴林",
    "BI": "布隆迪",
    "BJ": "贝宁",
    "BL": "圣巴泰勒米",
    "BM": "百慕大",
    "BN": "文莱",
    "BO": "玻利维亚",
    "BQ": "荷属加勒比区",
    "BR": "巴西",
    "BS": "巴哈马",
    "BT": "不丹",
    "BV": "布韦岛",
    "BW": "博茨瓦纳",
    "BY": "白俄罗斯",
    "BZ": "伯利兹",
    "CA": "加拿大",
    "CC": "科科斯（基林）群岛",
    "CD": "刚果（金）",
    "CF": "中非",
    "CG": "刚果（布）",
    "CH": "瑞士",
    "CI": "科特迪瓦",
    "CK": "库克群岛",
    "CL": "智利",
    "CM": "喀麦隆",
    "CN": "中国",
    "CO": "哥伦比亚",
    "CR": "哥斯达黎加",
    "CU": "古巴",
    "CV": "佛得角",
    "CW": "库拉索",
    "CX": "圣诞岛",
    "CY": "塞浦路斯",
    "CZ": "捷克",
    "DE": "德国",
    "DJ": "吉布提",
    "DK": "丹麦",
    "DM": "多米尼克",
    "DO": "多米尼加",
    "DZ": "阿尔及利亚",
    "EC": "厄瓜多尔",
    "EE": "爱沙尼亚",
    "EG": "埃及",
    "EH": "西撒哈拉",
    "ER": "厄立特里亚",
    "ES": "西班牙",
    "ET": "埃塞俄比亚",
    "FI": "芬兰",
    "FJ": "斐济",
    "FK": "福克兰群岛",
    "FM": "密克罗尼西亚",
    "FO": "法罗群岛",
    "FR": "法国",
    "GA": "加蓬",
    "GB": "英国",
    "GD": "格林纳达",
    "GE": "格鲁吉亚",
    "GF": "法属圭亚那",
    "GG": "根西岛",
    "GH": "加纳",
    "GI": "直布罗陀",
    "GL": "格陵兰",
    "GM": "冈比亚",
    "GN": "几内亚",
    "GP": "瓜德罗普",
    "GQ": "赤道几内亚",
    "GR": "希腊",
    "GS": "南乔治亚和南桑威奇群岛",
    "GT": "危地马拉",
    "GU": "关岛",
    "GW": "几内亚比绍",
    "GY": "圭亚那",
    "HK": "中国香港",
    "HM": "赫德岛和麦克唐纳群岛",
    "HN": "洪都拉斯",
    "HR": "克罗地亚",
    "HT": "海地",
    "HU": "匈牙利",
    "ID": "印度尼西亚",
    "IE": "爱尔兰",
    "IL": "以色列",
    "IM": "马恩岛",
    "IN": "印度",
    "IO": "英属印度洋领地",
    "IQ": "伊拉克",
    "IR": "伊朗",
    "IS": "冰岛",
    "IT": "意大利",
    "JE": "泽西岛",
    "JM": "牙买加",
    "JO": "约旦",
    "JP": "日本",
    "KE": "肯尼亚",
    "KG": "吉尔吉斯斯坦",
    "KH": "柬埔寨",
    "KI": "基里巴斯",
    "KM": "科摩罗",
    "KN": "圣基茨和尼维斯",
    "KP": "朝鲜",
    "KR": "韩国",
    "KW": "科威特",
    "KY": "开曼群岛",
    "KZ": "哈萨克斯坦",
    "LA": "老挝",
    "LB": "黎巴嫩",
    "LC": "圣卢西亚",
    "LI": "列支敦士登",
    "LK": "斯里兰卡",
    "LR": "利比里亚",
    "LS": "莱索托",
    "LT": "立陶宛",
    "LU": "卢森堡",
    "LV": "拉脱维亚",
    "LY": "利比亚",
    "MA": "摩洛哥",
    "MC": "摩纳哥",
    "MD": "摩尔多瓦",
    "ME": "黑山",
    "MF": "法属圣马丁",
    "MG": "马达加斯加",
    "MH": "马绍尔群岛",
    "MK": "北马其顿",
    "ML": "马里",
    "MM": "缅甸",
    "MN": "蒙古",
    "MO": "中国澳门",
    "MP": "北马里亚纳群岛",
    "MQ": "马提尼克",
    "MR": "毛里塔尼亚",
    "MS": "蒙特塞拉特",
    "MT": "马耳他",
    "MU": "毛里求斯",
    "MV": "马尔代夫",
    "MW": "马拉维",
    "MX": "墨西哥",
    "MY": "马来西亚",
    "MZ": "莫桑比克",
    "NA": "纳米比亚",
    "NC": "新喀里多尼亚",
    "NE": "尼日尔",
    "NF": "诺福克岛",
    "NG": "尼日利亚",
    "NI": "尼加拉瓜",
    "NL": "荷兰",
    "NO": "挪威",
    "NP": "尼泊尔",
    "NR": "瑙鲁",
    "NU": "纽埃",
    "NZ": "新西兰",
    "OM": "阿曼",
    "PA": "巴拿马",
    "PE": "秘鲁",
    "PF": "法属波利尼西亚",
    "PG": "巴布亚新几内亚",
    "PH": "菲律宾",
    "PK": "巴基斯坦",
    "PL": "波兰",
    "PM": "圣皮埃尔和密克隆",
    "PN": "皮特凯恩群岛",
    "PR": "波多黎各",
    "PS": "巴勒斯坦",
    "PT": "葡萄牙",
    "PW": "帕劳",
    "PY": "巴拉圭",
    "QA": "卡塔尔",
    "RE": "留尼汪",
    "RO": "罗马尼亚",
    "RS": "塞尔维亚",
    "RU": "俄罗斯",
    "RW": "卢旺达",
    "SA": "沙特阿拉伯",
    "SB": "所罗门群岛",
    "SC": "塞舌尔",
    "SD": "苏丹",
    "SE": "瑞典",
    "SG": "新加坡",
    "SH": "圣赫勒拿",
    "SI": "斯洛文尼亚",
    "SJ": "斯瓦尔巴和扬马延",
    "SK": "斯洛伐克",
    "SL": "塞拉利昂",
    "SM": "圣马力诺",
    "SN": "塞内加尔",
    "SO": "索马里",
    "SR": "苏里南",
    "SS": "南苏丹",
    "ST": "圣多美和普林西比",
    "SV": "萨尔瓦多",
    "SX": "荷属圣马丁",
    "SY": "叙利亚",
    "SZ": "斯威士兰",
    "TC": "特克斯和凯科斯群岛",
    "TD": "乍得",
    "TF": "法属南部领地",
    "TG": "多哥",
    "TH": "泰国",
    "TJ": "塔吉克斯坦",
    "TK": "托克劳",
    "TL": "东帝汶",
    "TM": "土库曼斯坦",
    "TN": "突尼斯",
    "TO": "汤加",
    "TR": "土耳其",
    "TT": "特立尼达和多巴哥",
    "TV": "图瓦卢",
    "TW": "中国台湾",
    "TZ": "坦桑尼亚",
    "UA": "乌克兰",
    "UG": "乌干达",
    "UM": "美国本土外小岛屿",
    "US": "美国",
    "UY": "乌拉圭",
    "UZ": "乌兹别克斯坦",
    "VA": "梵蒂冈",
    "VC": "圣文森特和格林纳丁斯",
    "VE": "委内瑞拉",
    "VG": "英属维尔京群岛",
    "VI": "美属维尔京群岛",
    "VN": "越南",
    "VU": "瓦努阿图",
    "WF": "瓦利斯和富图纳",
    "WS": "萨摩亚",
    "XK": "科索沃",
    "YE": "也门",
    "YT": "马约特",
    "ZA": "南非",
    "ZM": "赞比亚",
    "ZW": "津巴布韦",
}

_UNKNOWN_COUNTRY_CODES: frozenset[str] = frozenset({"XX", "T1"})


def format_country_code(code: str) -> str:
    """将 ISO 3166-1 alpha-2 代码格式化为「中文名（缩写）」，如「日本（JP）」。"""
    upper = _clean_email_field(code, 16).upper()
    if not upper or upper in _UNKNOWN_COUNTRY_CODES:
        return ""
    name = _ISO_COUNTRY_NAMES_ZH.get(upper)
    if name:
        return f"{name}（{upper}）"
    return upper


def format_email_location(country_code: str = "", city_or_region: str = "") -> str:
    """将国家/地区代码与可选城市格式化为邮件位置文案，如「日本（JP） · Shibuya City」。"""
    country_label = format_country_code(country_code)
    if not country_label:
        return ""
    clean_city = _clean_email_field(city_or_region, 96)
    if clean_city:
        return _clean_email_field(f"{country_label} · {clean_city}", 120)
    return country_label


def normalize_email_location(location: str) -> str:
    """将裸国家缩写或旧格式位置字符串归一化为「中文名（缩写）」格式，对已格式化文案保持幂等。"""
    clean = _clean_email_field(location, 120)
    if not clean:
        return ""
    if clean.upper() in _UNKNOWN_COUNTRY_CODES:
        return ""
    if re.fullmatch(r"[A-Za-z]{2}", clean):
        return format_country_code(clean)
    m = re.match(r"^([A-Za-z0-9]{2})\s*[,，·]\s*(.+)$", clean)
    if m:
        code = m.group(1).upper()
        rest = m.group(2).strip()
        if code in _UNKNOWN_COUNTRY_CODES:
            return ""
        if code in _ISO_COUNTRY_NAMES_ZH:
            return format_email_location(code, rest)
    return clean


# ---------------------------------------------------------------------------
# 邮件设计系统（与 docs/DESIGN_SYSTEM.md 对齐的 iOS Liquid Glass 邮件 token 与组件）
# ---------------------------------------------------------------------------

MAIL_ASSET_BASE = "https://opencelst.cv/mail"

_EMAIL_ALLOWED_URLS: frozenset[str] = frozenset(
    {
        "https://opencelst.cv",
        "https://opencelst.cv/",
        "https://opencelst.cv/download",
        "https://opencelst.cv/changelog",
        "https://opencelst.cv/changelog/",
        "https://opencelst.cv/issue",
        "https://opencelst.cv/license",
        "https://app.opencelst.cv",
        "https://app.opencelst.cv/",
        "https://app.opencelst.cv/login",
        "https://app.opencelst.cv/issue",
        "mailto:support@opencelst.cv",
    }
)

_EMAIL_TOKENS: dict[str, Any] = {
    "light": {
        "bg": "#F2F2F7",
        "card": "#FFFFFF",
        "grouped": "#F2F2F7",
        "grouped_soft": "#F7F7FA",
        "label": "#000000",
        "secondary": "#3C3C43",
        "tertiary": "#8E8E93",
        "separator": "rgba(60,60,67,0.12)",
        "separator_solid": "#E5E5EA",
        "accent": "#007AFF",
        "accent_top": "#2E8BFF",
        "accent_2": "#5856D6",
        "accent_tint": "rgba(0,122,255,0.10)",
        "accent_border": "rgba(0,122,255,0.22)",
        "success": "#34C759",
        "warning": "#FF9500",
        "warning_text": "#B25E00",
        "warning_bg": "#FFF8EE",
        "warning_tint": "rgba(255,149,0,0.14)",
        "hero_bg": "#EEF4FF",
        "glass_bg": "rgba(255,255,255,0.58)",
        "glass_border": "rgba(255,255,255,0.45)",
    },
    "dark": {
        "bg": "#000000",
        "card": "#1C1C1E",
        "grouped": "#2C2C2E",
        "grouped_soft": "#242426",
        "label": "#FFFFFF",
        "secondary": "#EBEBF5",
        "tertiary": "#98989F",
        "separator": "rgba(84,84,88,0.48)",
        "separator_solid": "#38383A",
        "accent": "#0A84FF",
        "accent_top": "#409CFF",
        "accent_2": "#5E5CE6",
        "accent_tint": "rgba(10,132,255,0.18)",
        "accent_border": "rgba(10,132,255,0.32)",
        "success": "#30D158",
        "warning": "#FF9F0A",
        "warning_text": "#FFB340",
        "warning_bg": "#2B2216",
        "warning_tint": "rgba(255,159,10,0.20)",
        "hero_bg": "#151926",
        "glass_bg": "rgba(44,44,46,0.68)",
        "glass_border": "rgba(255,255,255,0.18)",
    },
    "radius": {"xs": 8, "sm": 12, "md": 16, "lg": 22, "pill": 999},
    "space": {"xs": 8, "sm": 12, "md": 16, "lg": 20, "xl": 24, "xxl": 32, "xxxl": 40},
    "type": {
        "large_title": 34,
        "title1": 28,
        "title2": 22,
        "headline": 17,
        "body": 15,
        "subhead": 14,
        "footnote": 13,
        "caption": 12,
    },
    "font_sans": (
        "-apple-system,BlinkMacSystemFont,'SF Pro Text','PingFang SC',"
        "'Hiragino Sans GB','Microsoft YaHei','Segoe UI',Roboto,sans-serif"
    ),
    "font_mono": "'SF Mono',ui-monospace,SFMono-Regular,Menlo,Monaco,Consolas,monospace",
}

_EMAIL_LINK_RESET = "-webkit-tap-highlight-color: transparent; outline: none;"
_PREHEADER_PAD = "&zwnj;&nbsp;" * 64
_MAIL_OTP_CODE_RE = re.compile(r"^\d{6}$")


def _mail_asset_base() -> str:
    raw = os.environ.get("MAIL_ASSET_BASE", MAIL_ASSET_BASE).strip().rstrip("/")
    if raw.startswith("https://") or raw.startswith("http://"):
        return raw
    return MAIL_ASSET_BASE


def _mail_code_in_subject() -> bool:
    raw = os.environ.get("MAIL_CODE_IN_SUBJECT", "1").strip().lower()
    return raw not in ("0", "false", "no", "off")


def _safe_mail_url(url: str) -> str:
    if url in _EMAIL_ALLOWED_URLS:
        return _html.escape(url, quote=True)
    copy_prefix = f"{_mail_asset_base()}/copy.html?code="
    if url.startswith(copy_prefix) and _MAIL_OTP_CODE_RE.match(url[len(copy_prefix):]):
        return _html.escape(url, quote=True)
    raise ValueError(f"Unsupported mail URL: {url!r}")


def _email_styles() -> str:
    lt = _EMAIL_TOKENS["light"]
    dk = _EMAIL_TOKENS["dark"]
    noise_url = _html.escape(f"{_mail_asset_base()}/noise.png", quote=True)
    return f"""<style>
  a, button {{
    -webkit-tap-highlight-color: transparent !important;
    outline: none !important;
  }}
  a:focus, a:active, button:focus, button:active {{
    outline: none !important;
    box-shadow: none !important;
  }}
  .oc-hero {{
    background-color: {lt["hero_bg"]};
    background-image:
      url('{noise_url}'),
      radial-gradient(circle at 12% 16%, rgba(0,122,255,0.22) 0%, rgba(0,122,255,0) 56%),
      radial-gradient(circle at 88% 84%, rgba(88,86,214,0.18) 0%, rgba(88,86,214,0) 58%);
    background-size: 48px 48px, 100% 100%, 100% 100%;
  }}
  .oc-glass-badge {{
    background-color: {lt["glass_bg"]};
    border: 1px solid {lt["glass_border"]};
    box-shadow: inset 0 1px 0 rgba(255,255,255,0.80), 0 2px 8px -4px rgba(0,0,0,0.12);
  }}
  .oc-code-card {{
    box-shadow: 0 8px 24px -12px rgba(0,122,255,0.35), inset 0 1px 0 rgba(255,255,255,0.75);
  }}
  .oc-btn-primary-td {{
    background-image: linear-gradient(180deg, {lt["accent_top"]} 0%, {lt["accent"]} 100%);
    box-shadow: inset 0 1px 0 rgba(255,255,255,0.35), 0 6px 16px -6px rgba(0,122,255,0.50);
  }}
  .oc-btn-secondary-td {{
    box-shadow: inset 0 1px 0 rgba(255,255,255,0.70);
  }}
  .oc-copy-btn-td {{
    background-color: #E5F1FF;
    background-image: linear-gradient(180deg, rgba(255,255,255,0.72) 0%, {lt["accent_tint"]} 100%);
    border: 1px solid {lt["accent_border"]};
    box-shadow: inset 0 1px 0 rgba(255,255,255,0.82), 0 4px 12px -6px rgba(0,122,255,0.28);
  }}
  .oc-copy-btn {{
    color: {lt["accent"]};
    background: transparent;
    border: 0;
    cursor: pointer;
    font-family: inherit;
    -webkit-tap-highlight-color: transparent !important;
    outline: none !important;
  }}
  @media (prefers-reduced-motion: no-preference) {{
    @keyframes oc-mesh-drift {{
      0%, 100% {{ background-position: 0 0, 0% 0%, 100% 100%; }}
      50% {{ background-position: 0 0, 8% 6%, 92% 94%; }}
    }}
    .oc-hero {{
      animation: oc-mesh-drift 18s ease-in-out infinite;
    }}
  }}
  @media (prefers-reduced-motion: reduce) {{
    .oc-hero {{
      animation: none !important;
      transition: none !important;
    }}
  }}
  @media only screen and (max-width: 520px) {{
    .oc-pad-outer {{ padding: 14px 8px !important; }}
    .oc-pad-hero {{ padding: 20px 20px 22px !important; }}
    .oc-pad-body {{ padding: 24px 20px !important; }}
    .oc-pad-footer {{ padding: 20px !important; }}
    .oc-hero-title {{ font-size: 28px !important; }}
    .oc-h1 {{ font-size: 24px !important; }}
    .oc-code-value {{ font-size: 32px !important; letter-spacing: 0.14em !important; }}
    .oc-kv-label, .oc-kv-val {{ display: block !important; width: 100% !important; text-align: left !important; }}
    .oc-kv-val {{ padding-top: 2px !important; }}
    .oc-stack-col {{ display: block !important; width: 100% !important; padding: 0 0 10px 0 !important; }}
    .oc-stack-gap {{ display: none !important; }}
  }}
  @media (prefers-color-scheme: dark) {{
    body, .oc-outer {{ background-color: {dk["bg"]} !important; color: {dk["label"]} !important; }}
    .oc-card {{ background-color: {dk["card"]} !important; border-color: {dk["separator"]} !important; }}
    .oc-hero {{
      background-color: {dk["hero_bg"]} !important;
      background-image:
        url('{noise_url}'),
        radial-gradient(circle at 12% 16%, rgba(10,132,255,0.28) 0%, rgba(10,132,255,0) 58%),
        radial-gradient(circle at 88% 84%, rgba(94,92,230,0.24) 0%, rgba(94,92,230,0) 60%) !important;
      border-bottom-color: {dk["separator"]} !important;
    }}
    .oc-glass-badge {{
      background-color: {dk["glass_bg"]} !important;
      border-color: {dk["glass_border"]} !important;
      color: {dk["label"]} !important;
      box-shadow: inset 0 1px 0 rgba(255,255,255,0.18) !important;
    }}
    .oc-grouped, .oc-code-card, .oc-letter-card, .oc-footer {{
      background-color: {dk["grouped"]} !important;
      border-color: {dk["separator"]} !important;
    }}
    .oc-grouped-soft {{
      background-color: {dk["grouped_soft"]} !important;
      border-color: {dk["separator"]} !important;
    }}
    .oc-code-card {{
      box-shadow: 0 8px 24px -12px rgba(10,132,255,0.45), inset 0 1px 0 rgba(255,255,255,0.08) !important;
    }}
    .oc-warning-card {{
      background-color: {dk["warning_bg"]} !important;
      border-color: rgba(255,159,10,0.28) !important;
      border-left-color: {dk["warning"]} !important;
    }}
    .oc-warn-pill {{
      background-color: {dk["warning_tint"]} !important;
      color: {dk["warning_text"]} !important;
    }}
    .oc-chip {{
      background-color: {dk["grouped_soft"]} !important;
      border-color: {dk["separator"]} !important;
      color: {dk["secondary"]} !important;
    }}
    .oc-bar-track {{ background-color: rgba(255,255,255,0.10) !important; }}
    .oc-divider {{ border-color: {dk["separator"]} !important; }}
    .oc-title, .oc-label {{ color: {dk["label"]} !important; }}
    .oc-text {{ color: {dk["secondary"]} !important; }}
    .oc-muted {{ color: {dk["tertiary"]} !important; }}
    .oc-accent, .oc-link {{ color: {dk["accent"]} !important; }}
    .oc-code-value {{ color: {dk["accent"]} !important; }}
    .oc-btn-primary-td {{
      background-color: {dk["accent"]} !important;
      background-image: linear-gradient(180deg, {dk["accent_top"]} 0%, {dk["accent"]} 100%) !important;
    }}
    .oc-btn-primary {{ color: #FFFFFF !important; }}
    .oc-btn-secondary-td {{
      background-color: {dk["grouped"]} !important;
      border-color: {dk["accent_border"]} !important;
      box-shadow: none !important;
    }}
    .oc-btn-secondary {{ color: {dk["accent"]} !important; }}
    .oc-copy-btn-td {{
      background-color: #16263A !important;
      background-image: none !important;
      border-color: {dk["accent_border"]} !important;
      box-shadow: inset 0 1px 0 rgba(255,255,255,0.10) !important;
    }}
    .oc-copy-btn {{ color: {dk["accent"]} !important; }}
    .oc-avatar-ring {{ border-color: {dk["grouped"]} !important; }}
  }}
  [data-ogsc] .oc-outer, [data-ogsb] .oc-outer {{ background-color: {dk["bg"]} !important; }}
  [data-ogsc] .oc-card, [data-ogsb] .oc-card {{ background-color: {dk["card"]} !important; border-color: {dk["separator"]} !important; }}
  [data-ogsc] .oc-hero, [data-ogsb] .oc-hero {{ background-color: {dk["hero_bg"]} !important; }}
  [data-ogsc] .oc-grouped, [data-ogsb] .oc-grouped, [data-ogsc] .oc-code-card, [data-ogsb] .oc-code-card, [data-ogsc] .oc-footer, [data-ogsb] .oc-footer {{ background-color: {dk["grouped"]} !important; }}
  [data-ogsc] .oc-title, [data-ogsc] .oc-label {{ color: {dk["label"]} !important; }}
  [data-ogsc] .oc-text {{ color: {dk["secondary"]} !important; }}
  [data-ogsc] .oc-muted {{ color: {dk["tertiary"]} !important; }}
  [data-ogsc] .oc-accent, [data-ogsc] .oc-link, [data-ogsc] .oc-code-value {{ color: {dk["accent"]} !important; }}
  [data-ogsc] .oc-copy-btn-td, [data-ogsb] .oc-copy-btn-td {{ background-color: #16263A !important; border-color: {dk["accent_border"]} !important; }}
  [data-ogsc] .oc-copy-btn {{ color: {dk["accent"]} !important; }}
  [data-ogsc] .oc-avatar-ring, [data-ogsb] .oc-avatar-ring {{ border-color: {dk["grouped"]} !important; }}
</style>"""


def _email_btn(
    label: str,
    url: str,
    *,
    variant: str = "primary",
    full_width: bool = True,
) -> str:
    lt = _EMAIL_TOKENS["light"]
    safe_label = _html.escape(label, quote=True)
    safe_url = _safe_mail_url(url)
    width_attr = ' width="100%"' if full_width else ""
    width_css = "width:100%;" if full_width else ""
    if variant == "primary":
        td_class = "oc-btn-primary-td"
        a_class = "oc-btn-primary"
        bg = lt["accent"]
        fg = "#FFFFFF"
        border_css = "border:1px solid rgba(0,122,255,0.0);"
        vml_stroke = 'stroked="f"'
        vml_fill = f'fillcolor="{bg}"'
    else:
        td_class = "oc-btn-secondary-td"
        a_class = "oc-btn-secondary"
        bg = lt["grouped"]
        fg = lt["accent"]
        border_css = f"border:1px solid {lt['accent_border']};"
        vml_stroke = f'strokecolor="{lt["accent"]}" strokeweight="1pt"'
        vml_fill = f'fillcolor="{bg}"'

    pad_x = "20px" if full_width else "24px"
    vml_w = "504px" if full_width else "220px"
    return (
        f'<table role="presentation" cellpadding="0" cellspacing="0" border="0"{width_attr} '
        f'style="{width_css}border-collapse:separate;">'
        "<tr>"
        f'<td align="center" bgcolor="{bg}" class="{td_class}" '
        f'style="background-color:{bg};border-radius:999px;{border_css}text-align:center;">'
        f'<!--[if mso]><v:roundrect xmlns:v="urn:schemas-microsoft-com:vml" '
        f'xmlns:w="urn:schemas-microsoft-com:office:word" href="{safe_url}" '
        f'style="height:48px;v-text-anchor:middle;width:{vml_w};" arcsize="50%" {vml_stroke} {vml_fill}>'
        f'<w:anchorlock/><center style="color:{fg};font-family:sans-serif;font-size:15px;font-weight:bold;">'
        f"{safe_label}</center></v:roundrect><![endif]-->"
        f'<!--[if !mso]><!--><a class="{a_class}" href="{safe_url}" target="_blank" rel="noopener noreferrer" '
        f'style="display:block;padding:0 {pad_x};font-size:15px;font-weight:600;line-height:48px;min-height:48px;'
        f'color:{fg};text-decoration:none;border-radius:999px;{_EMAIL_LINK_RESET}">{safe_label}</a><!--<![endif]-->'
        "</td></tr></table>"
    )


def _email_section_header(number: str, title: str) -> str:
    lt = _EMAIL_TOKENS["light"]
    return (
        f'<div class="oc-accent" style="font-size:12px;line-height:1.3;font-weight:700;letter-spacing:0.08em;'
        f'color:{lt["accent"]};font-variant-numeric:tabular-nums;margin:0 0 4px;">'
        f"{_html.escape(number, quote=True)}</div>"
        f'<h2 class="oc-title" style="margin:0 0 10px;font-size:17px;line-height:1.35;font-weight:700;'
        f'letter-spacing:-0.01em;color:{lt["label"]};">{_html.escape(title, quote=True)}</h2>'
    )


def _email_code_card(
    value: str,
    *,
    label: str = "验证码",
    badge_text: str = "30 分钟内有效",
    hint: str = "",
    animate: bool = True,
    font_size: int = 40,
    letter_spacing: str = "0.14em",
    copy_url: str = "",
    copy_label: str = "",
    show_copy_button: bool = False,
) -> str:
    del animate, copy_url, copy_label, show_copy_button
    lt = _EMAIL_TOKENS["light"]
    mono = _EMAIL_TOKENS["font_mono"]
    safe_val = _html.escape(value, quote=True)
    safe_label = _html.escape(label, quote=True)
    clean_hint = str(hint or "").strip()
    safe_hint = _html.escape(clean_hint, quote=True)
    badge_html = ""
    if badge_text:
        badge_html = (
            '<td align="right" valign="middle">'
            f'<span class="oc-warn-pill" style="display:inline-block;padding:4px 10px;border-radius:999px;'
            f'background-color:{lt["warning_tint"]};color:{lt["warning_text"]};font-size:12px;font-weight:600;'
            f'line-height:1.2;white-space:nowrap;">{_html.escape(badge_text, quote=True)}</span>'
            "</td>"
        )
    hint_html = (
        f'<div class="oc-muted" style="font-size:13px;line-height:1.45;color:{lt["tertiary"]};text-align:center;margin:0;">'
        f"{safe_hint}</div>"
        if clean_hint
        else ""
    )
    return (
        '<table role="presentation" cellpadding="0" cellspacing="0" border="0" width="100%" '
        f'class="oc-code-card" style="width:100%;background-color:{lt["grouped"]};'
        f'border:1px solid {lt["separator"]};border-radius:22px;border-collapse:separate;">'
        '<tr><td style="padding:18px 22px 20px;">'
        '<table role="presentation" cellpadding="0" cellspacing="0" border="0" width="100%" '
        'style="width:100%;border-collapse:collapse;"><tr>'
        f'<td align="left" valign="middle" class="oc-muted" '
        f'style="font-size:12px;line-height:1.3;font-weight:600;letter-spacing:0.04em;color:{lt["tertiary"]};">'
        f"{safe_label}</td>"
        f"{badge_html}"
        "</tr></table>"
        f'<div style="padding:16px 0 {"12px" if clean_hint else "6px"};text-align:center;-webkit-user-select:all;user-select:all;">'
        f'<code class="oc-code-value" data-code="{safe_val}" '
        f'style="display:inline-block;font-family:{mono};font-size:{font_size}px;'
        f'line-height:1.15;font-weight:700;letter-spacing:{letter_spacing};padding-left:{letter_spacing};'
        f'color:{lt["accent"]};font-variant-numeric:tabular-nums;background:transparent;'
        f'-webkit-user-select:all;user-select:all;cursor:text;">'
        f"{safe_val}</code></div>"
        f"{hint_html}"
        "</td></tr></table>"
    )


def _email_grouped_rows(rows: list[tuple[str, str, bool, str]]) -> str:
    """iOS inset grouped 键值行：(label, value, is_tabular, icon_prefix)。"""
    lt = _EMAIL_TOKENS["light"]
    mono = _EMAIL_TOKENS["font_mono"]
    parts: list[str] = []
    for idx, (label, value, is_tabular, icon) in enumerate(rows):
        is_last = idx == len(rows) - 1
        safe_label = _html.escape(label, quote=True)
        safe_val = _html.escape(value, quote=True)
        prefix = f"{icon}&nbsp;" if icon else ""
        num_css = f"font-family:{mono};font-size:13px;font-variant-numeric:tabular-nums;" if is_tabular else ""
        parts.append(
            "<tr>"
            '<td style="padding:12px 16px;">'
            '<table role="presentation" cellpadding="0" cellspacing="0" border="0" width="100%" '
            'style="width:100%;border-collapse:collapse;"><tr>'
            f'<td class="oc-kv-label oc-muted" valign="top" width="32%" '
            f'style="font-size:14px;line-height:1.45;font-weight:500;color:{lt["tertiary"]};'
            f'padding-right:12px;white-space:nowrap;">{safe_label}</td>'
            f'<td class="oc-kv-val oc-label" valign="top" align="right" width="68%" '
            f'style="font-size:14px;line-height:1.45;font-weight:600;color:{lt["label"]};'
            f'word-break:break-word;{num_css}">{prefix}{safe_val}</td>'
            "</tr></table>"
            "</td>"
            "</tr>"
        )
        if not is_last:
            parts.append(
                '<tr><td style="padding:0 0 0 16px;">'
                f'<div class="oc-divider" style="height:1px;line-height:1px;font-size:1px;'
                f'border-top:1px solid {lt["separator"]};">&nbsp;</div>'
                "</td></tr>"
            )
    return (
        '<table role="presentation" cellpadding="0" cellspacing="0" border="0" width="100%" '
        f'class="oc-grouped" style="width:100%;background-color:{lt["grouped"]};'
        f'border:1px solid {lt["separator"]};border-radius:16px;border-collapse:separate;">'
        + "".join(parts)
        + "</table>"
    )


def _email_footer(*, note_lines: list[str], extra_links: Optional[list[tuple[str, str]]] = None) -> str:
    lt = _EMAIL_TOKENS["light"]
    logo_url = _html.escape(f"{_mail_asset_base()}/logo@2x.png", quote=True)
    links: list[tuple[str, str]] = [("opencelst.cv", "https://opencelst.cv")]
    if extra_links:
        links.extend(extra_links)
    links.append(("support@opencelst.cv", "mailto:support@opencelst.cv"))
    link_html = " &middot; ".join(
        f'<a class="oc-link" href="{_safe_mail_url(url)}" target="_blank" rel="noopener noreferrer" '
        f'style="color:{lt["accent"]};text-decoration:none;{_EMAIL_LINK_RESET}">{_html.escape(lbl, quote=True)}</a>'
        for lbl, url in links
    )
    notes_html = "".join(
        f'<div class="oc-muted" style="font-size:12px;line-height:1.6;color:{lt["tertiary"]};margin:4px 0 0;">'
        f"{_html.escape(line, quote=True)}</div>"
        for line in note_lines
        if line
    )
    return (
        "<tr>"
        f'<td class="oc-footer oc-pad-footer" style="background-color:{lt["grouped"]};'
        f'border-top:1px solid {lt["separator"]};padding:22px 28px 24px;text-align:left;">'
        '<table role="presentation" cellpadding="0" cellspacing="0" border="0" style="border-collapse:collapse;margin:0 0 6px;"><tr>'
        f'<td valign="middle" style="padding-right:8px;"><img src="{logo_url}" width="24" height="24" alt="OpenCELST" style="display:block;width:24px;height:24px;border-radius:6px;border:0;outline:none;text-decoration:none;"></td>'
        f'<td valign="middle">'
        f'<div class="oc-label" style="font-size:13px;line-height:1.25;font-weight:700;color:{lt["label"]};margin:0;">OpenCELST</div>'
        f'<div class="oc-muted" style="font-size:12px;line-height:1.4;color:{lt["tertiary"]};margin:1px 0 0;">OpenCELST, Shantou, Guangdong</div>'
        '</td>'
        '</tr></table>'
        f'<div class="oc-muted" style="font-size:12px;line-height:1.6;color:{lt["tertiary"]};margin:4px 0 10px;">{link_html}</div>'
        f"{notes_html}"
        f'<div class="oc-muted" style="font-size:11px;line-height:1.5;color:{lt["tertiary"]};margin:10px 0 0;">&copy; 2027 OpenCELST &middot; MIT License</div>'
        "</td>"
        "</tr>"
    )


def _email_shell(
    *,
    subject: str,
    preheader: str,
    badge: str,
    hero_extra_html: str,
    body_html: str,
    footer_html: str,
) -> str:
    lt = _EMAIL_TOKENS["light"]
    sans = _EMAIL_TOKENS["font_sans"]
    logo_url = _html.escape(f"{_mail_asset_base()}/logo@2x.png", quote=True)
    safe_subject = _html.escape(subject, quote=True)
    safe_preheader = _html.escape(preheader, quote=True)
    safe_badge = _html.escape(badge, quote=True)
    hero_content_pad = "24px 28px 28px" if hero_extra_html else "20px 28px"

    return f"""<!DOCTYPE html>
<html lang="zh-CN" xmlns="http://www.w3.org/1999/xhtml" xmlns:v="urn:schemas-microsoft-com:vml" xmlns:o="urn:schemas-microsoft-com:office:office">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1.0">
<meta http-equiv="X-UA-Compatible" content="IE=edge">
<meta name="x-apple-disable-message-reformatting">
<meta name="color-scheme" content="light dark">
<meta name="supported-color-schemes" content="light dark">
<title>{safe_subject}</title>
<!--[if mso]><noscript><xml><o:OfficeDocumentSettings><o:PixelsPerInch>96</o:PixelsPerInch></o:OfficeDocumentSettings></xml></noscript><![endif]-->
{_email_styles()}
</head>
<body class="oc-outer" style="margin:0;padding:0;background-color:{lt["bg"]};color:{lt["label"]};font-family:{sans};-webkit-font-smoothing:antialiased;-webkit-text-size-adjust:100%;-ms-text-size-adjust:100%;">
  <div style="display:none;max-height:0;overflow:hidden;opacity:0;mso-hide:all;font-size:1px;line-height:1px;color:{lt["bg"]};">{safe_preheader}{_PREHEADER_PAD}</div>
  <table role="presentation" cellpadding="0" cellspacing="0" border="0" width="100%" class="oc-outer" style="width:100%;background-color:{lt["bg"]};border-collapse:collapse;">
    <tr>
      <td align="center" class="oc-pad-outer" style="padding:24px 12px;">
        <table role="presentation" cellpadding="0" cellspacing="0" border="0" width="100%" class="oc-card" style="max-width:560px;width:100%;background-color:{lt["card"]};border-radius:22px;overflow:hidden;border:1px solid {lt["separator"]};border-collapse:separate;">
          <!-- Hero：弥散光斑 + Logo + 玻璃徽标 -->
          <tr>
            <td class="oc-hero oc-pad-hero" bgcolor="{lt["hero_bg"]}" style="background-color:{lt["hero_bg"]};border-bottom:1px solid {lt["separator"]};padding:{hero_content_pad};text-align:left;">
              <!--[if mso]><v:rect xmlns:v="urn:schemas-microsoft-com:vml" fill="true" stroke="false" style="width:560px;"><v:fill type="solid" color="{lt["hero_bg"]}" /><v:textbox style="mso-fit-shape-to-text:true" inset="0,0,0,0"><![endif]-->
              <div>
                <table role="presentation" cellpadding="0" cellspacing="0" border="0" width="100%" style="width:100%;border-collapse:collapse;">
                  <tr>
                    <td align="left" valign="middle">
                      <table role="presentation" cellpadding="0" cellspacing="0" border="0" style="border-collapse:collapse;">
                        <tr>
                          <td valign="middle" style="padding-right:10px;">
                            <img src="{logo_url}" width="36" height="36" alt="OpenCELST" style="display:block;width:36px;height:36px;border-radius:10px;border:0;outline:none;text-decoration:none;">
                          </td>
                          <td valign="middle" class="oc-title" style="font-size:17px;line-height:1.2;font-weight:700;letter-spacing:-0.01em;color:{lt["label"]};">OpenCELST</td>
                        </tr>
                      </table>
                    </td>
                    <td align="right" valign="middle">
                      <span class="oc-glass-badge" style="display:inline-block;padding:5px 12px;border-radius:999px;background-color:{lt["glass_bg"]};border:1px solid {lt["glass_border"]};color:{lt["label"]};font-size:12px;font-weight:600;line-height:1.2;white-space:nowrap;">{safe_badge}</span>
                    </td>
                  </tr>
                </table>
                {hero_extra_html}
              </div>
              <!--[if mso]></v:textbox></v:rect><![endif]-->
            </td>
          </tr>
          {body_html}
          {footer_html}
        </table>
      </td>
    </tr>
  </table>
</body>
</html>"""


def render_verification_email(
    code: str,
    nickname: str = "",
    purpose: str = "bind",
    *,
    email: str = "",
    user_id: str = "",
    ip: str = "",
    device: str = "",
    location: str = "",
    request_ts: Optional[int] = None,
) -> tuple[str, str, str]:
    """返回 (subject, html, text)。"""
    lt = _EMAIL_TOKENS["light"]
    clean_code = _clean_email_field(code, 32)
    clean_nick = _clean_email_field(nickname, 48)
    greet = f"你好，{clean_nick}，" if clean_nick else "你好，"
    safe_greet = _html.escape(greet, quote=True)

    if purpose == "reset_password":
        conservative_subject = "重置你的 OpenCELST 密码"
        badge = "密码找回"
        headline = "重置你的账号密码"
        action_label = "重置登录密码"
        lead = (
            "你正在通过绑定邮箱重置 OpenCELST 登录密码。"
            "请在 30 分钟内输入下方 6 位验证码以完成密码找回；重置完成后，所有设备（含网页端）的旧登录态都将自动退出，需使用新密码重新登录。"
            "如非本人操作，无需任何处理，你的原密码仍保持安全。"
        )
        cta_label = "管理账号安全"
        cta_url = "https://app.opencelst.cv/"
        existing_account = True
        is_password_reset = True
    elif purpose == "email_login":
        conservative_subject = "OpenCELST 登录验证码"
        badge = "邮箱验证码登录"
        headline = "确认你的登录请求"
        action_label = "邮箱验证码登录"
        lead = (
            "你正在通过邮箱验证码登录 OpenCELST，请在 30 分钟内输入以下 6 位验证码确认本人操作；"
            "如非本人发起，请忽略此邮件并留意账号安全。"
        )
        cta_label = "管理账号安全"
        cta_url = "https://app.opencelst.cv/"
        existing_account = True
        is_password_reset = False
    elif purpose == "bind_account":
        conservative_subject = "确认绑定 OpenCELST 邮箱"
        badge = "安全验证"
        headline = "确认你的绑定邮箱"
        action_label = "绑定邮箱"
        lead = "你正在把这个邮箱绑定到 OpenCELST 账号。绑定后可用于登录、找回密码和接收安全通知。"
        cta_label = "管理账号安全"
        cta_url = "https://app.opencelst.cv/"
        existing_account = True
        is_password_reset = False
    elif purpose == "change_email":
        conservative_subject = "确认更换 OpenCELST 绑定邮箱"
        badge = "换绑邮箱验证"
        headline = "确认更换你的绑定邮箱"
        action_label = "更换绑定邮箱"
        lead = "我们收到了更换 OpenCELST 账号绑定邮箱的请求。完成本次验证后，新邮箱将替代原邮箱用于登录、找回密码及接收安全通知。"
        cta_label = "管理账号安全"
        cta_url = "https://app.opencelst.cv/"
        existing_account = True
        is_password_reset = False
    elif purpose == "unbind_email":
        conservative_subject = "确认解绑你的 OpenCELST 邮箱"
        badge = "邮箱解绑验证"
        headline = "确认解绑你的邮箱"
        action_label = "解绑邮箱"
        lead = "我们收到了将此邮箱与你的 OpenCELST 账号解除绑定的请求。解绑后，你将无法再通过该邮箱登录账号或找回密码；你的账号本身、历史成绩与 Premium 权益不会受到影响。请先确认是你本人操作。"
        cta_label = "管理账号安全"
        cta_url = "https://app.opencelst.cv/"
        existing_account = True
        is_password_reset = False
    elif purpose == "bind_signup":
        conservative_subject = "完成 OpenCELST 注册 · 邮箱验证"
        badge = "欢迎注册"
        headline = "确认你的注册邮箱"
        action_label = "注册账号验证"
        lead = "欢迎注册 OpenCELST。还差最后一步：验证这个邮箱确实属于你，我们就能为你开通账号。"
        cta_label = "访问 OpenCELST"
        cta_url = "https://opencelst.cv/"
        existing_account = False
        is_password_reset = False
    elif purpose == "delete_account":
        conservative_subject = "确认注销你的 OpenCELST 账号"
        badge = "账号注销验证"
        headline = "确认注销你的账号"
        action_label = "永久注销账号"
        lead = (
            "我们收到了你注销 OpenCELST 账号的申请。一经验证确认，账号身份、云端练习档案、"
            "AI 模拟卷记录与关联的 Premium 权益都将被永久清除，无法找回。若这确是你深思熟虑后的决定，"
            "请使用下方验证码完成最后一步确认。"
        )
        cta_label = "管理账号安全"
        cta_url = "https://app.opencelst.cv/"
        existing_account = True
        is_password_reset = False
    else:
        conservative_subject = "确认你的 OpenCELST 邮箱验证"
        badge = "安全验证"
        headline = "确认你的邮箱验证请求"
        action_label = "邮箱验证"
        lead = "欢迎使用 OpenCELST。请确认本次邮箱验证请求由你本人发起，以保护你的账号安全。"
        cta_label = "访问 OpenCELST"
        cta_url = "https://opencelst.cv/"
        existing_account = False
        is_password_reset = False

    subject = f"OpenCELST 验证码：{clean_code}" if _mail_code_in_subject() else conservative_subject
    if purpose == "unbind_email":
        preheader = f"{clean_code} 是你的 OpenCELST 解绑邮箱验证码，30 分钟内有效。请勿转发给任何人。"
    elif purpose == "email_login":
        preheader = f"{clean_code} 是你的 OpenCELST 登录验证码，30 分钟内有效。请勿转发给任何人。"
    elif purpose == "reset_password":
        preheader = f"{clean_code} 是你的 OpenCELST 找回密码验证码，30 分钟内有效。请勿转发给任何人。"
    else:
        preheader = f"{clean_code} 是你的 OpenCELST 验证码，30 分钟内有效。请勿转发给任何人。"
    instruction = "请在 OpenCELST 验证页面输入下方临时 6 位数字验证码即可完成确认。"
    expiry_note = "该验证码将在请求发出后 30 分钟 过期，请勿向他人泄露。"

    ts = now_ts() if request_ts is None else int(request_ts)
    when_label = f"{format_shanghai_time(ts)} (北京时间)"
    clean_email = _clean_email_field(email, 120)
    clean_uid = _clean_email_field(user_id, 32)
    clean_device = _clean_email_field(device, 120)
    clean_location = normalize_email_location(location)
    raw_ip = _clean_email_field(ip, 64)
    clean_ip = "" if raw_ip.lower() == "unknown" else raw_ip

    account_rows: list[tuple[str, str, bool, str]] = [("操作类型", action_label, False, "")]
    if clean_nick:
        account_rows.append(("用户名", clean_nick, False, ""))
    if clean_uid:
        account_rows.append(("用户 ID", clean_uid, True, ""))
    if clean_email:
        account_rows.append(("邮箱", clean_email, False, ""))
    account_rows.append(("时间", when_label, True, ""))
    if clean_device:
        account_rows.append(("设备", clean_device, False, _device_icon(clean_device)))
    if clean_location:
        account_rows.append(("位置", clean_location, False, "📍"))
    if clean_ip:
        account_rows.append(("IP 地址", clean_ip, True, ""))

    location_footnote = "*位置信息基于本次请求的 IP 地址估算。"
    security_tip = "安全提示：OpenCELST 团队绝不会以任何理由向你索要验证码或密码。"

    support_link = (
        f'<a class="oc-link" href="{_safe_mail_url("mailto:support@opencelst.cv")}" '
        f'style="color:{lt["accent"]};text-decoration:underline;{_EMAIL_LINK_RESET}">support@opencelst.cv</a>'
    )
    if existing_account:
        if purpose == "delete_account":
            extra_pw_html = "未经本次验证码确认，你的账号不会被注销。"
            extra_pw_text = "未经本次验证码确认，你的账号不会被注销。"
        elif purpose == "unbind_email":
            extra_pw_html = "未经本次验证码确认，你的邮箱不会被解绑。"
            extra_pw_text = "未经本次验证码确认，你的邮箱不会被解绑。"
        else:
            extra_pw_html = "你的当前密码仍然有效，不会被更改。" if is_password_reset else ""
            extra_pw_text = "你的当前密码仍然有效，不会被更改。" if is_password_reset else ""
        not_you_html = (
            f'如果你未曾发起此请求，<strong class="oc-title" style="color:{lt["label"]};">可能有人正在尝试访问你的账号</strong>。'
            f"请直接忽略此邮件（验证码 30 分钟 后自动失效），{extra_pw_html}并建议尽快修改登录密码以保障账号安全。"
            f"如需进一步协助，请联系 {support_link}。"
        )
        not_you_text = (
            "如果你未曾发起此请求，可能有人正在尝试访问你的账号。"
            f"请直接忽略此邮件（验证码 30 分钟 后自动失效），{extra_pw_text}并建议尽快修改登录密码以保障账号安全。"
            "如需进一步协助，请联系 support@opencelst.cv。"
        )
    else:
        not_you_html = (
            f'如果你未曾发起此请求，或本邮件误发至你的邮箱，<strong class="oc-title" style="color:{lt["label"]};">请直接忽略此邮件</strong>，'
            "无需任何操作——未经验证码确认，你的邮箱不会被绑定。"
            f"如需进一步协助，请联系 {support_link}。"
        )
        not_you_text = (
            "如果你未曾发起此请求，或本邮件误发至你的邮箱，请直接忽略此邮件，无需任何操作——未经验证码确认，你的邮箱不会被绑定。"
            "如需进一步协助，请联系 support@opencelst.cv。"
        )

    safe_headline = _html.escape(headline, quote=True)
    safe_lead = _html.escape(lead, quote=True)
    safe_instruction = _html.escape(instruction, quote=True)
    safe_tip = _html.escape(security_tip, quote=True)

    loc_footnote_html = (
        f'<p class="oc-muted" style="font-size:13px;line-height:1.55;color:{lt["tertiary"]};margin:12px 0 0;">'
        f"{_html.escape(location_footnote, quote=True)}</p>"
        if clean_location
        else ""
    )

    text_lines = [
        headline,
        "",
        greet,
        lead,
        "",
        instruction,
        "",
        f"验证码：{clean_code}",
        expiry_note,
        "",
        "账号信息",
        *[f"{label}：{value}" for label, value, _, _ in account_rows],
    ]
    if clean_location:
        text_lines.append("")
        text_lines.append(location_footnote)
    text_lines.extend(
        [
            "",
            "如果不是你本人操作",
            not_you_text,
            "",
            f"{cta_label}：{cta_url}",
            "联系支持团队：mailto:support@opencelst.cv",
            "",
            security_tip,
            "",
            "— OpenCELST",
            "OpenCELST, Shantou, Guangdong",
            "https://opencelst.cv · support@opencelst.cv",
            "这是一封系统自动发送的安全邮件，请勿直接回复。",
            "",
        ]
    )
    text = "\n".join(text_lines)

    code_card_html = _email_code_card(
        clean_code,
        label="验证码",
        badge_text="30 分钟内有效",
        hint="",
        animate=False,
        font_size=40,
        letter_spacing="0.14em",
        show_copy_button=False,
    )
    rows_table_html = _email_grouped_rows(account_rows)
    btn_primary_html = _email_btn(cta_label, cta_url, variant="primary", full_width=True)
    btn_secondary_html = _email_btn("联系支持团队", "mailto:support@opencelst.cv", variant="secondary", full_width=True)

    body_html = f"""
          <!-- 主区：标题 + 问候 + 说明 + 验证码凭证卡 + 30 分钟过期 -->
          <tr>
            <td class="oc-pad-body" style="padding:32px 28px 28px;text-align:left;">
              <h1 class="oc-title oc-h1" style="margin:0 0 18px;font-size:28px;line-height:1.25;font-weight:700;letter-spacing:-0.02em;color:{lt["label"]};">{safe_headline}</h1>
              <p class="oc-title" style="margin:0 0 12px;font-size:17px;line-height:1.4;font-weight:700;color:{lt["label"]};">{safe_greet}</p>
              <p class="oc-text" style="margin:0 0 12px;font-size:15px;line-height:1.65;color:{lt["secondary"]};">{safe_lead}</p>
              <p class="oc-text" style="margin:0 0 22px;font-size:15px;line-height:1.65;color:{lt["secondary"]};">{safe_instruction}</p>
              {code_card_html}
              <p class="oc-muted" style="margin:14px 0 0;font-size:14px;line-height:1.55;color:{lt["tertiary"]};">该验证码将在请求发出后 <strong class="oc-title" style="color:{lt["label"]};">30 分钟</strong> 过期，请勿向他人泄露。</p>
            </td>
          </tr>
          <!-- 账号信息（iOS inset grouped） -->
          <tr>
            <td class="oc-pad-body" style="padding:0 28px 28px;text-align:left;">
              <div class="oc-divider" style="height:1px;line-height:1px;font-size:1px;border-top:1px solid {lt["separator"]};margin:0 0 24px;">&nbsp;</div>
              <h2 class="oc-title" style="margin:0 0 14px;font-size:17px;line-height:1.35;font-weight:700;letter-spacing:-0.01em;color:{lt["label"]};">账号信息</h2>
              {rows_table_html}
              {loc_footnote_html}
            </td>
          </tr>
          <!-- 如果不是你本人操作（橙色 4px 左边条提示卡）+ 胶囊按钮 + 安全提示 -->
          <tr>
            <td class="oc-pad-body" style="padding:0 28px 32px;text-align:left;">
              <table role="presentation" cellpadding="0" cellspacing="0" border="0" width="100%" class="oc-warning-card" style="width:100%;background-color:{lt["warning_bg"]};border:1px solid rgba(255,149,0,0.22);border-left:4px solid {lt["warning"]};border-radius:14px;border-collapse:separate;margin:0 0 22px;">
                <tr>
                  <td style="padding:16px 18px;text-align:left;">
                    <h2 class="oc-title" style="margin:0 0 8px;font-size:16px;line-height:1.35;font-weight:700;color:{lt["label"]};">&#9888;&#65039;&nbsp;如果不是你本人操作</h2>
                    <p class="oc-text" style="margin:0;font-size:14px;line-height:1.65;color:{lt["secondary"]};">{not_you_html}</p>
                  </td>
                </tr>
              </table>
              <table role="presentation" cellpadding="0" cellspacing="0" border="0" width="100%" style="width:100%;border-collapse:collapse;">
                <tr>
                  <td style="padding:0 0 12px 0;">{btn_primary_html}</td>
                </tr>
                <tr>
                  <td style="padding:0 0 22px 0;">{btn_secondary_html}</td>
                </tr>
              </table>
              <table role="presentation" cellpadding="0" cellspacing="0" border="0" width="100%" style="width:100%;border-collapse:collapse;">
                <tr>
                  <td style="width:26px;vertical-align:top;padding-top:1px;">
                    <table role="presentation" width="18" height="18" cellpadding="0" cellspacing="0" border="0" style="width:18px;height:18px;border-radius:999px;background-color:{lt["accent"]};border-collapse:separate;">
                      <tr>
                        <td width="18" height="18" align="center" valign="middle" style="width:18px;height:18px;padding:0;margin:0;border-radius:999px;color:#FFFFFF;font-family:Arial,Helvetica,sans-serif;font-size:12px;font-weight:700;line-height:1;mso-line-height-rule:exactly;text-align:center;vertical-align:middle;">!</td>
                      </tr>
                    </table>
                  </td>
                  <td class="oc-muted" style="vertical-align:top;font-size:13px;line-height:1.55;color:{lt["tertiary"]};">{safe_tip}</td>
                </tr>
              </table>
            </td>
          </tr>"""

    footer_notes = ["这是一封系统自动发送的安全邮件，请勿直接回复。"]
    if clean_email:
        footer_notes.append(f"你收到此邮件是因为有人使用 {clean_email} 发起了 OpenCELST 账号操作。")
    footer_html = _email_footer(note_lines=footer_notes)

    html_body = _email_shell(
        subject=subject,
        preheader=preheader,
        badge=badge,
        hero_extra_html="",
        body_html=body_html,
        footer_html=footer_html,
    )
    return subject, html_body, text


def render_welcome_email(nickname: str, user_id: str) -> tuple[str, str, str]:
    """成功绑定邮箱后自动发送的欢迎邮件（分段详细介绍 OpenCELST，含创始人来信与双人署名）。"""
    lt = _EMAIL_TOKENS["light"]
    clean_nick = _clean_email_field(nickname, 48) or "同学"
    clean_uid = _clean_email_field(user_id, 32)
    safe_nick = _html.escape(clean_nick, quote=True)
    subject = f"欢迎加入 OpenCELST，{clean_nick}！"
    preheader = f"你的账号（ID {clean_uid}）已就绪：48 套真题、AI 模拟卷与逐词诊断，现在就能开始。"

    p_hero_sub = "你的账号已就绪，从今天起，把每一次开口都练到位。"
    p_welcome = (
        "你的邮箱已成功绑定。下面是你的专属 8 位用户 ID：可以直接用它登录，也会在你的所有设备间同步模考记录。"
    )
    p_about = (
        "OpenCELST 是一个基于 MIT 协议开源的非公益独立项目，专注一件事：让广东高考英语听说（CELST）的备考更高效。"
        "它由几位独立开发者发起并持续维护，与任何官方考试机构无隶属关系。"
        "云端服务器、语音评测与大模型接口等实际运行均需持续成本投入；我们想做的，是一个简洁、顺手、值得信赖的练习工具。"
    )
    p_exam_lead = "从入场倒计时到交卷，完整复刻人机对话考试的每一个环节。"
    exam_parts = (
        ("Part A 模仿朗读", "20 分", "高清视频原声、60 秒练读准备、消音跟读录音。"),
        ("Part B 角色扮演", "16 分", "30 秒情景阅读、对话听力，三问五答全真节奏。"),
        ("Part C 故事复述", "24 分", "梗概与关键词提示、两遍听故事、120 秒完整复述。"),
    )
    p_papers = (
        "内置 48 套 2016–2026 广东高考真题，打开就能考。想刷新题？"
        "「AI 生成模拟卷」提供基础入门、标准实战、进阶突破、极限挑战四档难度；"
        "也支持导入标准化 .zip 试卷包，自己出题、和同学分享。"
    )
    p_grading_1 = (
        "作答录音全程暂存在本地内存，网络波动不会打断考试。交卷后统一评分，按广东高考规则"
        "（卷面 60 分 ÷ 3，四舍五入）折算为 20 分制诊断成绩单。"
    )
    p_grading_2 = (
        "Part A 给出准确度、流利度、完整度三维评分，逐词红黄绿着色，标出错词音素，并可切片回放对比；"
        "Part B 与 Part C 提供语音转写、要点命中/遗漏诊断和参考答案对照。哪里丢分，一目了然。"
    )
    p_platform = (
        "全平台覆盖：Web 在线版（app.opencelst.cv）以及 Android、iOS、Windows、MacOS、Linux "
        "客户端（opencelst.cv/download）。在电脑前模拟全真考场，在手机上利用碎片时间练读，登录同一账号即可无缝衔接。"
    )
    p_feedback = (
        "遇到问题、发现题目有误，或者有新的想法？欢迎在 App 内「账号 → 问题反馈」提交，"
        "或直接写信到 support@opencelst.cv。每一条反馈我们都会亲自阅读。"
    )
    p_letter_1 = (
        "做 OpenCELST 的初衷很简单：听说考试拼的是开口的次数，而好的练习工具不该遥不可及。"
        "所以我们把它做成开源、跨平台的样子，并提供基础免费额度与可持续运转的云端服务，交到每一位考生手里。"
    )
    p_letter_2 = "希望它能陪你把每一次练习都变成底气。祝备考顺利，考场上自信开口。"
    signature_role = "OpenCELST 创始人"
    founder1_url = _html.escape(f"{_mail_asset_base()}/founder1.jpg", quote=True)
    founder2_url = _html.escape(f"{_mail_asset_base()}/founder2.jpg?v=2", quote=True)
    founders = (
        ("Evander Y. Zhao", signature_role, founder1_url, lt["accent"]),
        ("Kevin Lin", signature_role, founder2_url, lt["accent_2"]),
    )

    text = (
        f"欢迎加入，{clean_nick}！\n\n"
        f"{p_hero_sub}\n"
        f"{p_welcome}\n"
        f"专属用户 ID：{clean_uid}\n"
        "开始在线练习：https://app.opencelst.cv\n"
        "下载客户端：https://opencelst.cv/download\n\n"
        f"01 关于 OpenCELST\n{p_about}\n\n"
        f"02 1:1 还原全真考场\n{p_exam_lead}\n"
        + "\n".join(f"- {name} · {score}：{desc}" for name, score, desc in exam_parts)
        + "\n\n"
        f"03 真题打底，AI 无限续航\n{p_papers}\n\n"
        f"04 看得见的进步\n{p_grading_1}\n{p_grading_2}\n\n"
        f"05 全平台，一个账号\n{p_platform}\n\n"
        f"06 一起把它做得更好\n{p_feedback}\n\n"
        f"创始人来信\n{p_letter_1}\n{p_letter_2}\n\n"
        + "\n".join(f"{name} · {role}" for name, role, _, _ in founders)
        + "\n\n"
        "OpenCELST, Shantou, Guangdong\n"
        "https://opencelst.cv · https://app.opencelst.cv · support@opencelst.cv\n"
        "这是一封因你绑定邮箱而自动发送的系统欢迎邮件，不会用于营销推送，无需退订。\n"
    )

    uid_card_html = _email_code_card(
        clean_uid,
        label="专属用户 ID",
        badge_text="多端同步",
        hint="点击或长按即可选中复制，可直接用于登录",
        animate=False,
        font_size=30,
        letter_spacing="0.16em",
    )
    hero_primary_btn = _email_btn("开始在线练习", "https://app.opencelst.cv", variant="primary", full_width=True)
    hero_secondary_btn = _email_btn("下载客户端", "https://opencelst.cv/download", variant="secondary", full_width=True)

    hero_extra_html = f"""
                <div style="padding-top:22px;">
                  <h1 class="oc-title oc-hero-title" style="margin:0 0 10px;font-size:34px;line-height:1.18;font-weight:700;letter-spacing:-0.025em;color:{lt["label"]};">欢迎加入，{safe_nick}！</h1>
                  <p class="oc-text" style="margin:0 0 8px;font-size:15px;line-height:1.6;font-weight:500;color:{lt["secondary"]};">{_html.escape(p_hero_sub, quote=True)}</p>
                  <p class="oc-muted" style="margin:0 0 20px;font-size:14px;line-height:1.6;color:{lt["tertiary"]};">{_html.escape(p_welcome, quote=True)}</p>
                  <div style="margin:0 0 18px;">{uid_card_html}</div>
                  <table role="presentation" cellpadding="0" cellspacing="0" border="0" width="100%" style="width:100%;border-collapse:collapse;">
                    <tr>
                      <td class="oc-stack-col" width="48%" valign="top">{hero_primary_btn}</td>
                      <td class="oc-stack-gap" width="4%" style="width:12px;">&nbsp;</td>
                      <td class="oc-stack-col" width="48%" valign="top">{hero_secondary_btn}</td>
                    </tr>
                  </table>
                </div>"""

    exam_rows_parts: list[str] = []
    for idx, (name, score, desc) in enumerate(exam_parts):
        exam_rows_parts.append(
            '<tr><td style="padding:14px 16px;">'
            '<table role="presentation" cellpadding="0" cellspacing="0" border="0" width="100%" style="width:100%;border-collapse:collapse;"><tr>'
            f'<td align="left" valign="middle" class="oc-label" style="font-size:15px;font-weight:600;color:{lt["label"]};">{_html.escape(name, quote=True)}</td>'
            f'<td align="right" valign="middle"><span style="display:inline-block;padding:3px 10px;border-radius:999px;background-color:{lt["accent_tint"]};color:{lt["accent"]};font-size:12px;font-weight:600;font-variant-numeric:tabular-nums;white-space:nowrap;">{_html.escape(score, quote=True)}</span></td>'
            "</tr></table>"
            f'<div class="oc-muted" style="font-size:13px;line-height:1.55;color:{lt["tertiary"]};margin:4px 0 0;">{_html.escape(desc, quote=True)}</div>'
            "</td></tr>"
        )
        if idx < len(exam_parts) - 1:
            exam_rows_parts.append(
                '<tr><td style="padding:0 0 0 16px;">'
                f'<div class="oc-divider" style="height:1px;line-height:1px;font-size:1px;border-top:1px solid {lt["separator"]};">&nbsp;</div>'
                "</td></tr>"
            )
    exam_card_html = (
        '<table role="presentation" cellpadding="0" cellspacing="0" border="0" width="100%" '
        f'class="oc-grouped" style="width:100%;background-color:{lt["grouped"]};border:1px solid {lt["separator"]};'
        'border-radius:16px;border-collapse:separate;margin:12px 0 0;">'
        + "".join(exam_rows_parts)
        + "</table>"
    )

    diff_tiers = (
        ("基础入门", "#34C759", "rgba(52,199,89,0.12)"),
        ("标准实战", "#007AFF", "rgba(0,122,255,0.10)"),
        ("进阶突破", "#FF9500", "rgba(255,149,0,0.13)"),
        ("极限挑战", "#AF52DE", "rgba(175,82,222,0.12)"),
    )

    def _diff_pill(name: str, fg: str, bg: str) -> str:
        return (
            f'<div style="padding:10px 12px;border-radius:12px;background-color:{bg};'
            f'text-align:center;font-size:13px;font-weight:600;color:{fg};">{_html.escape(name, quote=True)}</div>'
        )

    diff_grid_html = (
        '<table role="presentation" cellpadding="0" cellspacing="0" border="0" width="100%" '
        'style="width:100%;border-collapse:collapse;margin:12px 0 0;">'
        "<tr>"
        f'<td width="48%" style="padding:0 4px 8px 0;">{_diff_pill(*diff_tiers[0])}</td>'
        f'<td width="48%" style="padding:0 0 8px 4px;">{_diff_pill(*diff_tiers[1])}</td>'
        "</tr><tr>"
        f'<td width="48%" style="padding:0 4px 0 0;">{_diff_pill(*diff_tiers[2])}</td>'
        f'<td width="48%" style="padding:0 0 0 4px;">{_diff_pill(*diff_tiers[3])}</td>'
        "</tr></table>"
    )

    metrics = (
        ("准确度", "发音 & 音素", "92%", lt["accent"]),
        ("流利度", "连读 & 节奏", "88%", lt["success"]),
        ("完整度", "逐词覆盖率", "96%", lt["accent_2"]),
    )
    metric_cells: list[str] = []
    for idx, (m_title, m_sub, m_pct, m_color) in enumerate(metrics):
        pad_css = "padding:0 6px 0 0;" if idx == 0 else ("padding:0 3px;" if idx == 1 else "padding:0 0 0 6px;")
        metric_cells.append(
            f'<td width="33.33%" valign="top" style="{pad_css}">'
            f'<table role="presentation" cellpadding="0" cellspacing="0" border="0" width="100%" class="oc-grouped" '
            f'style="width:100%;background-color:{lt["grouped"]};border:1px solid {lt["separator"]};border-radius:12px;border-collapse:separate;">'
            '<tr><td style="padding:12px 10px;">'
            f'<div class="oc-label" style="font-size:13px;font-weight:700;color:{lt["label"]};margin:0 0 2px;">{m_title}</div>'
            f'<div class="oc-muted" style="font-size:11px;line-height:1.35;color:{lt["tertiary"]};margin:0 0 8px;">{m_sub}</div>'
            '<table role="presentation" cellpadding="0" cellspacing="0" border="0" width="100%" class="oc-bar-track" '
            'style="width:100%;background-color:rgba(120,120,128,0.18);border-radius:999px;overflow:hidden;border-collapse:collapse;">'
            f'<tr><td width="{m_pct}" height="5" bgcolor="{m_color}" style="height:5px;line-height:5px;font-size:1px;background-color:{m_color};border-radius:999px;">&nbsp;</td>'
            '<td height="5" style="height:5px;line-height:5px;font-size:1px;">&nbsp;</td></tr>'
            "</table>"
            "</td></tr></table></td>"
        )
    metrics_html = (
        '<table role="presentation" cellpadding="0" cellspacing="0" border="0" width="100%" '
        'style="width:100%;border-collapse:collapse;margin:14px 0 0;"><tr>'
        + "".join(metric_cells)
        + "</tr></table>"
    )

    platforms = ("Web", "Android", "iOS", "Windows", "MacOS", "Linux")
    platform_pills_html = (
        '<div style="margin:12px 0 0;line-height:2.2;">'
        + "".join(
            f'<span class="oc-chip" style="display:inline-block;margin:0 6px 6px 0;padding:4px 11px;'
            f'border-radius:999px;background-color:{lt["grouped"]};border:1px solid {lt["separator"]};'
            f'font-size:12px;font-weight:600;line-height:1.3;color:{lt["secondary"]};">{p}</span>'
            for p in platforms
        )
        + "</div>"
    )

    app_link = (
        f'<a class="oc-link" href="{_safe_mail_url("https://app.opencelst.cv")}" target="_blank" rel="noopener noreferrer" '
        f'style="color:{lt["accent"]};text-decoration:none;font-weight:600;{_EMAIL_LINK_RESET}">app.opencelst.cv</a>'
    )
    dl_link = (
        f'<a class="oc-link" href="{_safe_mail_url("https://opencelst.cv/download")}" target="_blank" rel="noopener noreferrer" '
        f'style="color:{lt["accent"]};text-decoration:none;font-weight:600;{_EMAIL_LINK_RESET}">opencelst.cv/download</a>'
    )
    support_link = (
        f'<a class="oc-link" href="{_safe_mail_url("mailto:support@opencelst.cv")}" '
        f'style="color:{lt["accent"]};text-decoration:none;font-weight:600;{_EMAIL_LINK_RESET}">support@opencelst.cv</a>'
    )

    founder_rows_parts: list[str] = []
    for idx, (f_name, f_role, f_url, f_bg) in enumerate(founders):
        row_pad = "padding-bottom:12px;" if idx < len(founders) - 1 else "padding-bottom:0;"
        safe_f_name = _html.escape(f_name, quote=True)
        safe_f_role = _html.escape(f_role, quote=True)
        founder_rows_parts.append(
            f"""                      <tr>
                        <td valign="middle" style="padding-right:12px;{row_pad}white-space:nowrap;">
                          <img class="oc-avatar-ring" src="{f_url}" width="40" height="40" alt="{safe_f_name}" style="display:block;width:40px;height:40px;border-radius:999px;object-fit:cover;background-color:{f_bg};color:#FFFFFF;font-size:12px;font-weight:700;line-height:40px;text-align:center;border:2px solid {lt["grouped"]};outline:none;text-decoration:none;">
                        </td>
                        <td valign="middle" style="{row_pad}">
                          <div class="oc-title" style="font-size:15px;line-height:1.35;font-weight:700;color:{lt["label"]};">{safe_f_name}</div>
                          <div class="oc-muted" style="font-size:13px;line-height:1.4;color:{lt["tertiary"]};margin-top:2px;">{safe_f_role}</div>
                        </td>
                      </tr>"""
        )
    founders_rows_html = "\n".join(founder_rows_parts)
    founders_letter_html = f"""
              <table role="presentation" cellpadding="0" cellspacing="0" border="0" width="100%" class="oc-letter-card" style="width:100%;background-color:{lt["grouped"]};border:1px solid {lt["separator"]};border-left:3px solid {lt["accent"]};border-radius:16px;border-collapse:separate;margin:32px 0 0;">
                <tr>
                  <td style="padding:22px 22px 24px;text-align:left;">
                    <div class="oc-accent" style="font-size:12px;line-height:1.3;font-weight:700;letter-spacing:0.06em;color:{lt["accent"]};margin:0 0 10px;">创始人来信</div>
                    <p class="oc-text" style="margin:0 0 12px;font-size:16px;line-height:1.75;color:{lt["secondary"]};">{_html.escape(p_letter_1, quote=True)}</p>
                    <p class="oc-text" style="margin:0 0 20px;font-size:16px;line-height:1.75;color:{lt["secondary"]};">{_html.escape(p_letter_2, quote=True)}</p>
                    <table role="presentation" cellpadding="0" cellspacing="0" border="0" style="border-collapse:collapse;">
{founders_rows_html}
                    </table>
                  </td>
                </tr>
              </table>"""

    body_html = f"""
          <!-- 正文：01–06 分段详细介绍 + 创始人来信 -->
          <tr>
            <td class="oc-pad-body" style="padding:32px 28px 34px;text-align:left;">
              <!-- 01 -->
              {_email_section_header("01", "关于 OpenCELST")}
              <p class="oc-text" style="margin:0 0 32px;font-size:15px;line-height:1.7;color:{lt["secondary"]};">{_html.escape(p_about, quote=True)}</p>

              <!-- 02 -->
              {_email_section_header("02", "1:1 还原全真考场")}
              <p class="oc-text" style="margin:0;font-size:15px;line-height:1.7;color:{lt["secondary"]};">{_html.escape(p_exam_lead, quote=True)}</p>
              {exam_card_html}

              <!-- 03 -->
              <div style="height:32px;line-height:32px;font-size:1px;">&nbsp;</div>
              {_email_section_header("03", "真题打底，AI 无限续航")}
              <p class="oc-text" style="margin:0;font-size:15px;line-height:1.7;color:{lt["secondary"]};">{_html.escape(p_papers, quote=True)}</p>
              {diff_grid_html}

              <!-- 04 -->
              <div style="height:32px;line-height:32px;font-size:1px;">&nbsp;</div>
              {_email_section_header("04", "看得见的进步")}
              <p class="oc-text" style="margin:0 0 10px;font-size:15px;line-height:1.7;color:{lt["secondary"]};">{_html.escape(p_grading_1, quote=True)}</p>
              <p class="oc-text" style="margin:0;font-size:15px;line-height:1.7;color:{lt["secondary"]};">{_html.escape(p_grading_2, quote=True)}</p>
              {metrics_html}

              <!-- 05 -->
              <div style="height:32px;line-height:32px;font-size:1px;">&nbsp;</div>
              {_email_section_header("05", "全平台，一个账号")}
              <p class="oc-text" style="margin:0;font-size:15px;line-height:1.7;color:{lt["secondary"]};">全平台覆盖：Web 在线版（{app_link}）以及 Android、iOS、Windows、MacOS、Linux 客户端（{dl_link}）。在电脑前模拟全真考场，在手机上利用碎片时间练读，登录同一账号即可无缝衔接。</p>
              {platform_pills_html}

              <!-- 06 -->
              <div style="height:32px;line-height:32px;font-size:1px;">&nbsp;</div>
              {_email_section_header("06", "一起把它做得更好")}
              <p class="oc-text" style="margin:0;font-size:15px;line-height:1.7;color:{lt["secondary"]};">遇到问题、发现题目有误，或者有新的想法？欢迎在 App 内「账号 &rarr; 问题反馈」提交，或直接写信到 {support_link}。每一条反馈我们都会亲自阅读。</p>

              <!-- 创始人来信 -->
              {founders_letter_html}
            </td>
          </tr>"""

    footer_html = _email_footer(
        note_lines=["这是一封因你绑定邮箱而自动发送的系统欢迎邮件，不会用于营销推送，无需退订。"],
        extra_links=[("app.opencelst.cv", "https://app.opencelst.cv")],
    )
    html_body = _email_shell(
        subject=subject,
        preheader=preheader,
        badge="欢迎加入",
        hero_extra_html=hero_extra_html,
        body_html=body_html,
        footer_html=footer_html,
    )
    return subject, html_body, text


def render_account_deleted_email(
    nickname: str,
    user_id: str,
    email: str,
    *,
    deleted_ts: Optional[int] = None,
) -> tuple[str, str, str]:
    """账号永久注销完成后自动发送的确认邮件（温和、体面、风险告知清晰，含双创始人署名）。"""
    lt = _EMAIL_TOKENS["light"]
    clean_nick = _clean_email_field(nickname, 48) or "同学"
    clean_uid = _clean_email_field(user_id, 32)
    clean_email = _clean_email_field(email, 120)
    ts = now_ts() if deleted_ts is None else int(deleted_ts)
    when_label = f"{format_shanghai_time(ts)} (北京时间)"

    subject = "你的 OpenCELST 账号已注销"
    preheader = f"账号 {clean_nick}（ID {clean_uid}）及云端数据已永久清除，感谢这段并肩前行的时光。"
    p_lead = (
        "按你的确认请求，你的 OpenCELST 账号现已完成永久注销。"
        "相关的身份信息、云端练习记录、AI 模拟卷、问题反馈工单、专属邀请码以及关联的 OpenCELST Premium 权益均已永久清除且无法恢复，"
        "已绑定的邮箱已加入黑名单，不可再次用于注册或绑定。"
    )
    p_farewell_1 = (
        "一段备考的旅程或许暂时告一段落，又或许你正准备换一种方式轻装上阵。"
        "无论走向何处，我们都由衷感谢你曾把这方小小的练习场当作同行的一站。"
    )
    p_farewell_2 = (
        "愿你往后在每一次开口时都能从容笃定，愿所有安静积攒的时光，终会在考场与更远的路上发光。"
        "若未来某天你仍需要我们，OpenCELST 依然在这里，随时欢迎重新相逢。"
    )
    support_link = (
        f'<a class="oc-link" href="{_safe_mail_url("mailto:support@opencelst.cv")}" '
        f'style="color:{lt["accent"]};text-decoration:underline;{_EMAIL_LINK_RESET}">support@opencelst.cv</a>'
    )
    p_not_you = (
        "若此次注销并非由你本人发起，请尽快写信至 support@opencelst.cv 并附上原用户 ID，我们会第一时间协助核查。"
    )

    rows: list[tuple[str, str, bool, str]] = [
        ("操作状态", "账号已永久注销", False, ""),
        ("原用户名", clean_nick, False, ""),
    ]
    if clean_uid:
        rows.append(("原用户 ID", clean_uid, True, ""))
    if clean_email:
        rows.append(("已解绑邮箱", clean_email, False, ""))
    rows.append(("注销时间", when_label, True, ""))

    founder1_url = _html.escape(f"{_mail_asset_base()}/founder1.jpg", quote=True)
    founder2_url = _html.escape(f"{_mail_asset_base()}/founder2.jpg?v=2", quote=True)
    founders = (
        ("Evander Y. Zhao", "OpenCELST 创始人", founder1_url, lt["accent"]),
        ("Kevin Lin", "OpenCELST 创始人", founder2_url, lt["accent_2"]),
    )

    text_lines = [
        "你的 OpenCELST 账号已注销",
        "",
        f"你好，{clean_nick}：",
        p_lead,
        "",
        "注销回执",
        *[f"{label}：{value}" for label, value, _, _ in rows],
        "",
        p_farewell_1,
        p_farewell_2,
        "",
        *[f"{name} · {role}" for name, role, _, _ in founders],
        "",
        "若非本人操作",
        p_not_you,
        "",
        "OpenCELST, Shantou, Guangdong",
        "https://opencelst.cv · support@opencelst.cv",
        "这是一封因账号完成注销而自动发送的系统确认邮件，无需回复。",
    ]
    text = "\n".join(text_lines)

    rows_html = _email_grouped_rows(rows)
    founder_rows_parts: list[str] = []
    for idx, (f_name, f_role, f_url, f_bg) in enumerate(founders):
        row_pad = "padding-bottom:12px;" if idx < len(founders) - 1 else "padding-bottom:0;"
        safe_f_name = _html.escape(f_name, quote=True)
        safe_f_role = _html.escape(f_role, quote=True)
        founder_rows_parts.append(
            f"""                      <tr>
                        <td valign="middle" style="padding-right:12px;{row_pad}white-space:nowrap;">
                          <img class="oc-avatar-ring" src="{f_url}" width="40" height="40" alt="{safe_f_name}" style="display:block;width:40px;height:40px;border-radius:999px;object-fit:cover;background-color:{f_bg};color:#FFFFFF;font-size:12px;font-weight:700;line-height:40px;text-align:center;border:2px solid {lt["grouped"]};outline:none;text-decoration:none;">
                        </td>
                        <td valign="middle" style="{row_pad}">
                          <div class="oc-title" style="font-size:15px;line-height:1.35;font-weight:700;color:{lt["label"]};">{safe_f_name}</div>
                          <div class="oc-muted" style="font-size:13px;line-height:1.4;color:{lt["tertiary"]};margin-top:2px;">{safe_f_role}</div>
                        </td>
                      </tr>"""
        )

    body_html = f"""
          <tr>
            <td class="oc-pad-body" style="padding:32px 28px 24px;text-align:left;">
              <h1 class="oc-title oc-h1" style="margin:0 0 18px;font-size:28px;line-height:1.25;font-weight:700;letter-spacing:-0.02em;color:{lt["label"]};">账号已永久注销</h1>
              <p class="oc-title" style="margin:0 0 12px;font-size:17px;line-height:1.4;font-weight:700;color:{lt["label"]};">你好，{_html.escape(clean_nick, quote=True)}：</p>
              <p class="oc-text" style="margin:0 0 22px;font-size:15px;line-height:1.7;color:{lt["secondary"]};">{_html.escape(p_lead, quote=True)}</p>
              <h2 class="oc-title" style="margin:0 0 12px;font-size:16px;line-height:1.35;font-weight:700;color:{lt["label"]};">注销回执</h2>
              {rows_html}
            </td>
          </tr>
          <tr>
            <td class="oc-pad-body" style="padding:0 28px 28px;text-align:left;">
              <table role="presentation" cellpadding="0" cellspacing="0" border="0" width="100%" class="oc-letter-card" style="width:100%;background-color:{lt["grouped"]};border:1px solid {lt["separator"]};border-left:3px solid {lt["accent"]};border-radius:16px;border-collapse:separate;margin:0 0 22px;">
                <tr>
                  <td style="padding:20px 22px 22px;text-align:left;">
                    <div class="oc-accent" style="font-size:12px;line-height:1.3;font-weight:700;letter-spacing:0.06em;color:{lt["accent"]};margin:0 0 10px;">临别寄语</div>
                    <p class="oc-text" style="margin:0 0 12px;font-size:15px;line-height:1.75;color:{lt["secondary"]};">{_html.escape(p_farewell_1, quote=True)}</p>
                    <p class="oc-text" style="margin:0 0 18px;font-size:15px;line-height:1.75;color:{lt["secondary"]};">{_html.escape(p_farewell_2, quote=True)}</p>
                    <table role="presentation" cellpadding="0" cellspacing="0" border="0" style="border-collapse:collapse;">
{chr(10).join(founder_rows_parts)}
                    </table>
                  </td>
                </tr>
              </table>
              <table role="presentation" cellpadding="0" cellspacing="0" border="0" width="100%" class="oc-warning-card" style="width:100%;background-color:{lt["warning_bg"]};border:1px solid rgba(255,149,0,0.22);border-left:4px solid {lt["warning"]};border-radius:14px;border-collapse:separate;">
                <tr>
                  <td style="padding:16px 18px;text-align:left;">
                    <h2 class="oc-title" style="margin:0 0 8px;font-size:16px;line-height:1.35;font-weight:700;color:{lt["label"]};">&#9888;&#65039;&nbsp;若非本人操作</h2>
                    <p class="oc-text" style="margin:0;font-size:14px;line-height:1.65;color:{lt["secondary"]};">若此次注销并非由你本人发起，请尽快写信至 {support_link} 并附上原用户 ID，我们会第一时间协助核查。</p>
                  </td>
                </tr>
              </table>
            </td>
          </tr>"""

    footer_html = _email_footer(
        note_lines=["这是一封因账号完成注销而自动发送的系统确认邮件，无需回复。"],
        extra_links=[("opencelst.cv", "https://opencelst.cv")],
    )
    html_body = _email_shell(
        subject=subject,
        preheader=preheader,
        badge="注销确认",
        hero_extra_html="",
        body_html=body_html,
        footer_html=footer_html,
    )
    return subject, html_body, text


def render_account_banned_email(
    nickname: str,
    user_id: str,
    *,
    reason: str = "",
    banned_at: Optional[int] = None,
    support_email: str = SUPPORT_APPEAL_EMAIL,
) -> tuple[str, str, str]:
    """账号被封禁后发送的安全通知邮件，附用户 ID 与人工申诉指引。"""
    lt = _EMAIL_TOKENS["light"]
    clean_nick = _clean_email_field(nickname, 48) or "同学"
    clean_uid = _clean_email_field(user_id, 32)
    clean_reason = _clean_email_field(reason, 200) or "检测到异常使用行为"
    clean_support = _clean_email_field(support_email, 120) or SUPPORT_APPEAL_EMAIL
    ts = now_ts() if banned_at is None else int(banned_at)
    when_label = f"{format_shanghai_time(ts)} (北京时间)"
    subject = f"重要通知：你的 OpenCELST 账号已被封禁（ID: {clean_uid}）"
    preheader = f"账号 {clean_nick}（ID {clean_uid}）已退出全部设备；如需申诉请发送邮件至 {clean_support} 并附 ID。"

    rows: list[tuple[str, str, bool, str]] = [
        ("账号状态", "已封禁（全端已退出登录）", False, ""),
        ("用户名", clean_nick, False, ""),
        ("用户 ID（申诉必填）", clean_uid, True, ""),
        ("封禁原因", clean_reason, False, ""),
        ("封禁时间", when_label, True, ""),
        ("申诉邮箱", clean_support, False, ""),
    ]
    mailto_url = f"mailto:{clean_support}" if clean_support == SUPPORT_APPEAL_EMAIL else "mailto:support@opencelst.cv"
    text = "\n".join(
        [
            subject,
            "",
            f"你好，{clean_nick}：",
            f"你的 OpenCELST 账号已被系统封禁，所有设备（含网页端）的登录态已立即失效，当前无法登录。",
            "",
            "封禁详情",
            *[f"{label}：{value}" for label, value, _, _ in rows],
            "",
            "申诉方式",
            f"如果你认为此次封禁为误判（如多人网络切换/校园网出口变化），请发送邮件至 {clean_support}，",
            f"并在邮件中务必附上你的用户 ID：{clean_uid} 及情况说明，我们将安排人工审核并尽快邮件回复结果。",
            "",
            "OpenCELST 安全团队",
        ]
    )
    rows_html = _email_grouped_rows(rows)
    btn_html = _email_btn("发送申诉邮件", mailto_url, variant="primary", full_width=True)
    body_html = f"""
          <tr>
            <td class="oc-pad-body" style="padding:32px 28px 24px;text-align:left;">
              <h1 class="oc-title oc-h1" style="margin:0 0 14px;font-size:24px;line-height:1.3;font-weight:700;color:{lt["label"]};">账号已被封禁</h1>
              <p class="oc-text" style="margin:0 0 18px;font-size:15px;line-height:1.7;color:{lt["secondary"]};">你好，{_html.escape(clean_nick, quote=True)}：你的 OpenCELST 账号已被封禁，全部设备（含网页端）均已自动退出登录，当前无法再次登录。</p>
              {rows_html}
            </td>
          </tr>
          <tr>
            <td class="oc-pad-body" style="padding:0 28px 30px;text-align:left;">
              <table role="presentation" cellpadding="0" cellspacing="0" border="0" width="100%" class="oc-warning-card" style="width:100%;background-color:{lt["warning_bg"]};border:1px solid rgba(255,149,0,0.22);border-left:4px solid {lt["warning"]};border-radius:14px;border-collapse:separate;margin:0 0 20px;">
                <tr>
                  <td style="padding:16px 18px;text-align:left;">
                    <h2 class="oc-title" style="margin:0 0 8px;font-size:15px;font-weight:700;color:{lt["label"]};">人工审核申诉</h2>
                    <p class="oc-text" style="margin:0;font-size:14px;line-height:1.65;color:{lt["secondary"]};">若你认为此次封禁属于误判，请使用邮箱发送申诉至 <strong>{_html.escape(clean_support, quote=True)}</strong>，并在标题或正文中附上你的 <strong>用户 ID：{_html.escape(clean_uid, quote=True)}</strong> 及简要说明，我们将尽快人工审核。</p>
                  </td>
                </tr>
              </table>
              {btn_html}
            </td>
          </tr>"""
    footer_html = _email_footer(
        note_lines=["这是一封因账号安全策略触发封禁而自动发送的系统通知邮件。"],
        extra_links=[("opencelst.cv", "https://opencelst.cv")],
    )
    html_body = _email_shell(
        subject=subject,
        preheader=preheader,
        badge="安全通知",
        hero_extra_html="",
        body_html=body_html,
        footer_html=footer_html,
    )
    return subject, html_body, text


def render_account_unbanned_email(
    nickname: str,
    user_id: str,
    *,
    unbanned_at: Optional[int] = None,
) -> tuple[str, str, str]:
    """人工审核通过、解除封禁后发送的恢复通知邮件。"""
    lt = _EMAIL_TOKENS["light"]
    clean_nick = _clean_email_field(nickname, 48) or "同学"
    clean_uid = _clean_email_field(user_id, 32)
    ts = now_ts() if unbanned_at is None else int(unbanned_at)
    when_label = f"{format_shanghai_time(ts)} (北京时间)"
    subject = f"申诉已通过：你的 OpenCELST 账号已恢复正常（ID: {clean_uid}）"
    preheader = f"账号 {clean_nick}（ID {clean_uid}）已解除封禁，现可重新登录。"
    rows: list[tuple[str, str, bool, str]] = [
        ("账号状态", "已恢复正常", False, ""),
        ("用户名", clean_nick, False, ""),
        ("用户 ID", clean_uid, True, ""),
        ("解封时间", when_label, True, ""),
    ]
    text = "\n".join(
        [
            subject,
            "",
            f"你好，{clean_nick}：",
            "经人工审核，你的 OpenCELST 账号已解除封禁，现在可以重新登录网页端或客户端继续练习。",
            "",
            *[f"{label}：{value}" for label, value, _, _ in rows],
            "",
            "前往登录：https://app.opencelst.cv/login",
        ]
    )
    rows_html = _email_grouped_rows(rows)
    btn_html = _email_btn("前往登录", "https://app.opencelst.cv/login", variant="primary", full_width=True)
    body_html = f"""
          <tr>
            <td class="oc-pad-body" style="padding:32px 28px 24px;text-align:left;">
              <h1 class="oc-title oc-h1" style="margin:0 0 14px;font-size:24px;line-height:1.3;font-weight:700;color:{lt["label"]};">账号已恢复正常</h1>
              <p class="oc-text" style="margin:0 0 18px;font-size:15px;line-height:1.7;color:{lt["secondary"]};">你好，{_html.escape(clean_nick, quote=True)}：经人工审核，你的 OpenCELST 账号已解除封禁，现可正常登录使用。</p>
              {rows_html}
            </td>
          </tr>
          <tr>
            <td class="oc-pad-body" style="padding:0 28px 30px;text-align:left;">
              {btn_html}
            </td>
          </tr>"""
    footer_html = _email_footer(
        note_lines=["这是一封因账号申诉审核通过而发送的系统通知邮件。"],
        extra_links=[("app.opencelst.cv", "https://app.opencelst.cv")],
    )
    html_body = _email_shell(
        subject=subject,
        preheader=preheader,
        badge="解封通知",
        hero_extra_html="",
        body_html=body_html,
        footer_html=footer_html,
    )
    return subject, html_body, text


def render_abuse_blacklisted_email(
    email: str,
    *,
    reason: str = ACCOUNT_CHURN_REASON,
    ip_masked: str = "",
    ip_blacklisted: bool = True,
    email_blacklisted: bool = True,
    blacklisted_at: Optional[int] = None,
    support_email: str = SUPPORT_APPEAL_EMAIL,
) -> tuple[str, str, str]:
    """恶意注册/注销或黑名单拉黑后自动发送的安全通知邮件，附申诉邮箱。"""
    lt = _EMAIL_TOKENS["light"]
    clean_email = _clean_email_field(email, 120)
    clean_reason = _clean_email_field(reason, 200) or ACCOUNT_CHURN_REASON
    clean_ip = _clean_email_field(ip_masked, 64)
    clean_support = _clean_email_field(support_email, 120) or SUPPORT_APPEAL_EMAIL
    ts = now_ts() if blacklisted_at is None else int(blacklisted_at)
    when_label = f"{format_shanghai_time(ts)} (北京时间)"

    scope_parts: list[str] = []
    if email_blacklisted:
        scope_parts.append("该邮箱已禁止再次注册或绑定")
    if ip_blacklisted:
        scope_parts.append("当前 IP 已禁止登录、注册及访问官网")
    scope_desc = "；".join(scope_parts) or "已限制相关账号与网络访问"

    subject = "安全通知：你的邮箱或网络已被加入 OpenCELST 黑名单"
    preheader = f"因「{clean_reason}」，{scope_desc}。如需申诉请发送邮件至 {clean_support}。"

    rows: list[tuple[str, str, bool, str]] = [
        ("处置状态", "已加入黑名单", False, ""),
        ("触发原因", clean_reason, False, ""),
        ("限制范围", scope_desc, False, ""),
    ]
    if clean_email:
        rows.append(("关联邮箱", clean_email, False, ""))
    if clean_ip:
        rows.append(("关联 IP", clean_ip, True, ""))
    rows.append(("处置时间", when_label, True, ""))
    rows.append(("申诉邮箱", clean_support, False, ""))

    mailto_url = f"mailto:{clean_support}" if clean_support == SUPPORT_APPEAL_EMAIL else "mailto:support@opencelst.cv"
    text = "\n".join(
        [
            subject,
            "",
            "你好：",
            f"系统检测到异常注册/注销行为，现已执行黑名单处置：{scope_desc}。",
            "",
            "处置详情",
            *[f"{label}：{value}" for label, value, _, _ in rows],
            "",
            "申诉方式",
            f"若你认为此次处置属于误判，请发送邮件至 {clean_support}，附上相关邮箱与情况说明，我们将安排人工审核并处理移出。",
            "",
            "OpenCELST 安全团队",
        ]
    )
    rows_html = _email_grouped_rows(rows)
    btn_html = _email_btn("发送申诉邮件", mailto_url, variant="primary", full_width=True)
    body_html = f"""
          <tr>
            <td class="oc-pad-body" style="padding:32px 28px 24px;text-align:left;">
              <h1 class="oc-title oc-h1" style="margin:0 0 14px;font-size:24px;line-height:1.3;font-weight:700;color:{lt["label"]};">已加入黑名单</h1>
              <p class="oc-text" style="margin:0 0 18px;font-size:15px;line-height:1.7;color:{lt["secondary"]};">系统检测到异常操作，已执行安全限制：{_html.escape(scope_desc, quote=True)}。</p>
              {rows_html}
            </td>
          </tr>
          <tr>
            <td class="oc-pad-body" style="padding:0 28px 30px;text-align:left;">
              <table role="presentation" cellpadding="0" cellspacing="0" border="0" width="100%" class="oc-warning-card" style="width:100%;background-color:{lt["warning_bg"]};border:1px solid rgba(255,149,0,0.22);border-left:4px solid {lt["warning"]};border-radius:14px;border-collapse:separate;margin:0 0 20px;">
                <tr>
                  <td style="padding:16px 18px;text-align:left;">
                    <h2 class="oc-title" style="margin:0 0 8px;font-size:15px;font-weight:700;color:{lt["label"]};">人工审核申诉</h2>
                    <p class="oc-text" style="margin:0;font-size:14px;line-height:1.65;color:{lt["secondary"]};">若你认为此次处置属于误判，请发送邮件至 <strong>{_html.escape(clean_support, quote=True)}</strong> 并附上相关邮箱与简要说明，核实后可随时从黑名单移出。</p>
                  </td>
                </tr>
              </table>
              {btn_html}
            </td>
          </tr>"""
    footer_html = _email_footer(
        note_lines=["这是一封因安全策略触发黑名单处置而自动发送的系统通知邮件。"],
        extra_links=[("opencelst.cv", "https://opencelst.cv")],
    )
    html_body = _email_shell(
        subject=subject,
        preheader=preheader,
        badge="安全通知",
        hero_extra_html="",
        body_html=body_html,
        footer_html=footer_html,
    )
    return subject, html_body, text


def render_email_unbound_email(
    nickname: str,
    user_id: str,
    email: str,
    *,
    unbound_ts: Optional[int] = None,
) -> tuple[str, str, str]:
    """成功解绑邮箱后自动发送的安全通知邮件。"""
    lt = _EMAIL_TOKENS["light"]
    clean_nick = _clean_email_field(nickname, 48) or "同学"
    clean_uid = _clean_email_field(user_id, 32)
    clean_email = _clean_email_field(email, 120)
    ts = now_ts() if unbound_ts is None else int(unbound_ts)
    when_label = f"{format_shanghai_time(ts)} (北京时间)"

    subject = "你的 OpenCELST 账号已解绑此邮箱"
    preheader = f"账号 {clean_nick}（ID {clean_uid}）已与 {clean_email} 解除绑定，账号数据仍安全保留。"
    p_lead = (
        "按你的验证请求，此邮箱已与对应的 OpenCELST 账号解除绑定。"
        "此后你将无法再通过该邮箱登录或重置密码；你的账号身份、云端成绩记录与 Premium 权益均保持不变，"
        "仍可使用用户名或 8 位用户 ID 登录。"
    )
    support_link = (
        f'<a class="oc-link" href="{_safe_mail_url("mailto:support@opencelst.cv")}" '
        f'style="color:{lt["accent"]};text-decoration:underline;{_EMAIL_LINK_RESET}">support@opencelst.cv</a>'
    )
    p_not_you = (
        "若此次解绑并非由你本人操作，请立即登录账号修改密码并重新绑定安全邮箱，"
        "或写信至 support@opencelst.cv 并附上你的用户 ID，我们会第一时间协助核查。"
    )

    rows: list[tuple[str, str, bool, str]] = [
        ("操作状态", "邮箱已解绑", False, ""),
        ("用户名", clean_nick, False, ""),
    ]
    if clean_uid:
        rows.append(("用户 ID", clean_uid, True, ""))
    if clean_email:
        rows.append(("已解绑邮箱", clean_email, False, ""))
    rows.append(("解绑时间", when_label, True, ""))

    text_lines = [
        "邮箱已解除绑定",
        "",
        f"你好，{clean_nick}：",
        p_lead,
        "",
        "解绑回执",
        *[f"{label}：{value}" for label, value, _, _ in rows],
        "",
        "若非本人操作",
        p_not_you,
        "",
        "管理账号安全：https://app.opencelst.cv/",
        "联系支持团队：mailto:support@opencelst.cv",
        "",
        "OpenCELST, Shantou, Guangdong",
        "https://opencelst.cv · support@opencelst.cv",
        "这是一封因邮箱解除绑定而自动发送的系统安全通知，无需回复。",
    ]
    text = "\n".join(text_lines)

    rows_html = _email_grouped_rows(rows)
    btn_primary_html = _email_btn("管理账号安全", "https://app.opencelst.cv/", variant="primary", full_width=True)
    btn_secondary_html = _email_btn("联系支持团队", "mailto:support@opencelst.cv", variant="secondary", full_width=True)

    body_html = f"""
          <tr>
            <td class="oc-pad-body" style="padding:32px 28px 24px;text-align:left;">
              <h1 class="oc-title oc-h1" style="margin:0 0 18px;font-size:28px;line-height:1.25;font-weight:700;letter-spacing:-0.02em;color:{lt["label"]};">邮箱已解除绑定</h1>
              <p class="oc-title" style="margin:0 0 12px;font-size:17px;line-height:1.4;font-weight:700;color:{lt["label"]};">你好，{_html.escape(clean_nick, quote=True)}：</p>
              <p class="oc-text" style="margin:0 0 22px;font-size:15px;line-height:1.7;color:{lt["secondary"]};">{_html.escape(p_lead, quote=True)}</p>
              <h2 class="oc-title" style="margin:0 0 12px;font-size:16px;line-height:1.35;font-weight:700;color:{lt["label"]};">解绑回执</h2>
              {rows_html}
            </td>
          </tr>
          <tr>
            <td class="oc-pad-body" style="padding:0 28px 32px;text-align:left;">
              <table role="presentation" cellpadding="0" cellspacing="0" border="0" width="100%" class="oc-warning-card" style="width:100%;background-color:{lt["warning_bg"]};border:1px solid rgba(255,149,0,0.22);border-left:4px solid {lt["warning"]};border-radius:14px;border-collapse:separate;margin:0 0 22px;">
                <tr>
                  <td style="padding:16px 18px;text-align:left;">
                    <h2 class="oc-title" style="margin:0 0 8px;font-size:16px;line-height:1.35;font-weight:700;color:{lt["label"]};">&#9888;&#65039;&nbsp;若非本人操作</h2>
                    <p class="oc-text" style="margin:0;font-size:14px;line-height:1.65;color:{lt["secondary"]};">若此次解绑并非由你本人操作，请立即登录账号修改密码并重新绑定安全邮箱，或写信至 {support_link} 并附上你的用户 ID，我们会第一时间协助核查。</p>
                  </td>
                </tr>
              </table>
              <table role="presentation" cellpadding="0" cellspacing="0" border="0" width="100%" style="width:100%;border-collapse:collapse;">
                <tr>
                  <td style="padding:0 0 12px 0;">{btn_primary_html}</td>
                </tr>
                <tr>
                  <td>{btn_secondary_html}</td>
                </tr>
              </table>
            </td>
          </tr>"""

    footer_html = _email_footer(
        note_lines=["这是一封因邮箱解除绑定而自动发送的系统安全通知，无需回复。"],
        extra_links=[("app.opencelst.cv", "https://app.opencelst.cv")],
    )
    html_body = _email_shell(
        subject=subject,
        preheader=preheader,
        badge="安全通知",
        hero_extra_html="",
        body_html=body_html,
        footer_html=footer_html,
    )
    return subject, html_body, text


def render_email_changed_email(
    nickname: str,
    user_id: str,
    new_email: str,
    *,
    changed_ts: Optional[int] = None,
) -> tuple[str, str, str]:
    """成功更换绑定邮箱后自动发送的安全通知邮件。"""
    lt = _EMAIL_TOKENS["light"]
    clean_nick = _clean_email_field(nickname, 48) or "同学"
    clean_uid = _clean_email_field(user_id, 32)
    clean_email = _clean_email_field(new_email, 120)
    ts = now_ts() if changed_ts is None else int(changed_ts)
    when_label = f"{format_shanghai_time(ts)} (北京时间)"

    subject = "你的 OpenCELST 绑定邮箱已更新"
    preheader = f"账号 {clean_nick}（ID {clean_uid}）的绑定邮箱已更换为 {clean_email}。"
    p_lead = (
        "你的 OpenCELST 账号已完成绑定邮箱更换。此后你将可以使用新邮箱登录、找回密码及接收账号安全通知，"
        "原邮箱将不再关联此账号。历史成绩、账号设置与 Premium 权益均保持不变。"
    )
    support_link = (
        f'<a class="oc-link" href="{_safe_mail_url("mailto:support@opencelst.cv")}" '
        f'style="color:{lt["accent"]};text-decoration:underline;{_EMAIL_LINK_RESET}">support@opencelst.cv</a>'
    )
    p_not_you = (
        "若此次更换邮箱并非由你本人操作，请立即登录账号修改密码，"
        "或写信至 support@opencelst.cv 并附上你的用户 ID，我们会第一时间协助核查。"
    )
    rows: list[tuple[str, str, bool, str]] = [
        ("操作状态", "绑定邮箱已更换", False, ""),
        ("用户名", clean_nick, False, ""),
    ]
    if clean_uid:
        rows.append(("用户 ID", clean_uid, True, ""))
    if clean_email:
        rows.append(("新绑定邮箱", clean_email, False, ""))
    rows.append(("更换时间", when_label, True, ""))

    text = "\n".join(
        [
            "绑定邮箱已更新",
            "",
            f"你好，{clean_nick}：",
            p_lead,
            "",
            "更换回执",
            *[f"{label}：{value}" for label, value, _, _ in rows],
            "",
            "若非本人操作",
            p_not_you,
            "",
            "管理账号安全：https://app.opencelst.cv/",
            "联系支持团队：mailto:support@opencelst.cv",
            "",
            "OpenCELST, Shantou, Guangdong",
            "https://opencelst.cv · support@opencelst.cv",
            "这是一封因更换绑定邮箱而自动发送的系统安全通知，无需回复。",
        ]
    )
    rows_html = _email_grouped_rows(rows)
    btn_primary_html = _email_btn("管理账号安全", "https://app.opencelst.cv/", variant="primary", full_width=True)
    btn_secondary_html = _email_btn("联系支持团队", "mailto:support@opencelst.cv", variant="secondary", full_width=True)
    body_html = f"""
          <tr>
            <td class="oc-pad-body" style="padding:32px 28px 24px;text-align:left;">
              <h1 class="oc-title oc-h1" style="margin:0 0 18px;font-size:28px;line-height:1.25;font-weight:700;letter-spacing:-0.02em;color:{lt["label"]};">绑定邮箱已更新</h1>
              <p class="oc-title" style="margin:0 0 12px;font-size:17px;line-height:1.4;font-weight:700;color:{lt["label"]};">你好，{_html.escape(clean_nick, quote=True)}：</p>
              <p class="oc-text" style="margin:0 0 22px;font-size:15px;line-height:1.7;color:{lt["secondary"]};">{_html.escape(p_lead, quote=True)}</p>
              <h2 class="oc-title" style="margin:0 0 12px;font-size:16px;line-height:1.35;font-weight:700;color:{lt["label"]};">更换回执</h2>
              {rows_html}
            </td>
          </tr>
          <tr>
            <td class="oc-pad-body" style="padding:0 28px 32px;text-align:left;">
              <table role="presentation" cellpadding="0" cellspacing="0" border="0" width="100%" class="oc-warning-card" style="width:100%;background-color:{lt["warning_bg"]};border:1px solid rgba(255,149,0,0.22);border-left:4px solid {lt["warning"]};border-radius:14px;border-collapse:separate;margin:0 0 22px;">
                <tr>
                  <td style="padding:16px 18px;text-align:left;">
                    <h2 class="oc-title" style="margin:0 0 8px;font-size:16px;line-height:1.35;font-weight:700;color:{lt["label"]};">&#9888;&#65039;&nbsp;若非本人操作</h2>
                    <p class="oc-text" style="margin:0;font-size:14px;line-height:1.65;color:{lt["secondary"]};">若此次更换邮箱并非由你本人操作，请立即登录账号修改密码，或写信至 {support_link} 并附上你的用户 ID，我们会第一时间协助核查。</p>
                  </td>
                </tr>
              </table>
              <table role="presentation" cellpadding="0" cellspacing="0" border="0" width="100%" style="width:100%;border-collapse:collapse;">
                <tr><td style="padding:0 0 12px 0;">{btn_primary_html}</td></tr>
                <tr><td>{btn_secondary_html}</td></tr>
              </table>
            </td>
          </tr>"""
    footer_html = _email_footer(
        note_lines=["这是一封因更换绑定邮箱而自动发送的系统安全通知，无需回复。"],
        extra_links=[("app.opencelst.cv", "https://app.opencelst.cv")],
    )
    html_body = _email_shell(
        subject=subject,
        preheader=preheader,
        badge="安全通知",
        hero_extra_html="",
        body_html=body_html,
        footer_html=footer_html,
    )
    return subject, html_body, text


def render_password_changed_email(
    nickname: str,
    user_id: str,
    *,
    method: str = "change",
    ip: str = "",
    device: str = "",
    location: str = "",
    changed_ts: Optional[int] = None,
) -> tuple[str, str, str]:
    """成功修改或重置密码后自动发送的安全通知邮件。"""
    lt = _EMAIL_TOKENS["light"]
    clean_nick = _clean_email_field(nickname, 48) or "同学"
    clean_uid = _clean_email_field(user_id, 32)
    clean_ip = _clean_email_field(ip, 64)
    clean_device = _clean_email_field(device, 96)
    clean_location = _clean_email_field(location, 96)
    ts = now_ts() if changed_ts is None else int(changed_ts)
    when_label = f"{format_shanghai_time(ts)} (北京时间)"
    is_reset = (method or "").strip().lower() == "reset"

    if is_reset:
        subject = "你的 OpenCELST 密码已重置"
        headline = "登录密码已重置"
        preheader = f"账号 {clean_nick}（ID {clean_uid}）的登录密码已重置，所有设备（含网页端）均已自动退出。"
        status_label = "密码已重置"
        method_label = "邮箱验证码找回"
        p_lead = (
            "你的 OpenCELST 登录密码已通过绑定邮箱验证完成重置。"
            "为保护账号安全，所有设备（含网页端）的旧登录态均已自动退出，请使用新密码重新登录。"
            "历史成绩、账号设置与 Premium 权益均保持不变。"
        )
        p_not_you = (
            "若此次重置并非由你本人操作，请立即前往登录页重新找回密码并检查绑定邮箱安全，"
            "或写信至 support@opencelst.cv 并附上你的用户 ID，我们会第一时间协助核查。"
        )
        primary_label = "前往登录"
        primary_url = "https://app.opencelst.cv/login"
        note_line = "这是一封因重置密码而自动发送的系统安全通知，无需回复。"
    else:
        subject = "你的 OpenCELST 密码已修改"
        headline = "登录密码已更新"
        preheader = f"账号 {clean_nick}（ID {clean_uid}）的登录密码已修改，其他设备（含网页端）均已自动退出。"
        status_label = "密码已修改"
        method_label = "账号设置修改"
        p_lead = (
            "你的 OpenCELST 登录密码已修改成功。"
            "为保护账号安全，其他所有设备（含网页端）的旧登录态均已自动退出，当前设备已自动续签新会话。"
            "历史成绩、账号设置与 Premium 权益均保持不变。"
        )
        p_not_you = (
            "若此次修改并非由你本人操作，请立即前往登录页重置密码并检查绑定邮箱安全，"
            "或写信至 support@opencelst.cv 并附上你的用户 ID，我们会第一时间协助核查。"
        )
        primary_label = "管理账号安全"
        primary_url = "https://app.opencelst.cv/"
        note_line = "这是一封因修改密码而自动发送的系统安全通知，无需回复。"

    support_link = (
        f'<a class="oc-link" href="{_safe_mail_url("mailto:support@opencelst.cv")}" '
        f'style="color:{lt["accent"]};text-decoration:underline;{_EMAIL_LINK_RESET}">support@opencelst.cv</a>'
    )
    rows: list[tuple[str, str, bool, str]] = [
        ("操作状态", status_label, False, ""),
        ("操作方式", method_label, False, ""),
        ("用户名", clean_nick, False, ""),
    ]
    if clean_uid:
        rows.append(("用户 ID", clean_uid, True, ""))
    if clean_device:
        rows.append(("操作设备", clean_device, False, ""))
    if clean_ip:
        rows.append(("来源 IP", clean_ip, True, ""))
    if clean_location:
        rows.append(("归属地区", clean_location, False, ""))
    rows.append(("变更时间", when_label, True, ""))

    text = "\n".join(
        [
            headline,
            "",
            f"你好，{clean_nick}：",
            p_lead,
            "",
            "安全回执",
            *[f"{label}：{value}" for label, value, _, _ in rows],
            "",
            "若非本人操作",
            p_not_you,
            "",
            f"{primary_label}：{primary_url}",
            "联系支持团队：mailto:support@opencelst.cv",
            "",
            "OpenCELST, Shantou, Guangdong",
            "https://opencelst.cv · support@opencelst.cv",
            note_line,
        ]
    )
    rows_html = _email_grouped_rows(rows)
    btn_primary_html = _email_btn(primary_label, primary_url, variant="primary", full_width=True)
    btn_secondary_html = _email_btn("联系支持团队", "mailto:support@opencelst.cv", variant="secondary", full_width=True)
    body_html = f"""
          <tr>
            <td class="oc-pad-body" style="padding:32px 28px 24px;text-align:left;">
              <h1 class="oc-title oc-h1" style="margin:0 0 18px;font-size:28px;line-height:1.25;font-weight:700;letter-spacing:-0.02em;color:{lt["label"]};">{_html.escape(headline, quote=True)}</h1>
              <p class="oc-title" style="margin:0 0 12px;font-size:17px;line-height:1.4;font-weight:700;color:{lt["label"]};">你好，{_html.escape(clean_nick, quote=True)}：</p>
              <p class="oc-text" style="margin:0 0 22px;font-size:15px;line-height:1.7;color:{lt["secondary"]};">{_html.escape(p_lead, quote=True)}</p>
              <h2 class="oc-title" style="margin:0 0 12px;font-size:16px;line-height:1.35;font-weight:700;color:{lt["label"]};">安全回执</h2>
              {rows_html}
            </td>
          </tr>
          <tr>
            <td class="oc-pad-body" style="padding:0 28px 32px;text-align:left;">
              <table role="presentation" cellpadding="0" cellspacing="0" border="0" width="100%" class="oc-warning-card" style="width:100%;background-color:{lt["warning_bg"]};border:1px solid rgba(255,149,0,0.22);border-left:4px solid {lt["warning"]};border-radius:14px;border-collapse:separate;margin:0 0 22px;">
                <tr>
                  <td style="padding:16px 18px;text-align:left;">
                    <h2 class="oc-title" style="margin:0 0 8px;font-size:16px;line-height:1.35;font-weight:700;color:{lt["label"]};">&#9888;&#65039;&nbsp;若非本人操作</h2>
                    <p class="oc-text" style="margin:0;font-size:14px;line-height:1.65;color:{lt["secondary"]};">{_html.escape(p_not_you.replace("support@opencelst.cv", "__SUPPORT_LINK__"), quote=True).replace("__SUPPORT_LINK__", support_link)}</p>
                  </td>
                </tr>
              </table>
              <table role="presentation" cellpadding="0" cellspacing="0" border="0" width="100%" style="width:100%;border-collapse:collapse;">
                <tr><td style="padding:0 0 12px 0;">{btn_primary_html}</td></tr>
                <tr><td>{btn_secondary_html}</td></tr>
              </table>
            </td>
          </tr>"""
    footer_html = _email_footer(
        note_lines=[note_line],
        extra_links=[("app.opencelst.cv", "https://app.opencelst.cv")],
    )
    html_body = _email_shell(
        subject=subject,
        preheader=preheader,
        badge="安全通知",
        hero_extra_html="",
        body_html=body_html,
        footer_html=footer_html,
    )
    return subject, html_body, text


def render_premium_thank_you_email(
    nickname: str,
    user_id: str,
    *,
    duration_days: int = 0,
    expires_at: Optional[int] = None,
    stacked: bool = False,
) -> tuple[str, str, str]:
    """已绑定邮箱的用户成功兑换 OpenCELST Premium 后发送的感谢邮件。"""
    lt = _EMAIL_TOKENS["light"]
    clean_nick = _clean_email_field(nickname, 48) or "同学"
    clean_uid = _clean_email_field(user_id, 32)
    exp_label = f"{format_shanghai_time(expires_at)} (北京时间)" if expires_at else "已生效"
    subject = "感谢支持 OpenCELST Premium！"
    preheader = f"{clean_nick}，你的 OpenCELST Premium 权益已激活，由衷感谢你的支持。"
    p_lead = (
        "你的 OpenCELST Premium 兑换已成功生效！OpenCELST 为独立运作的非公益开源项目，"
        "实际运行需要持续承担服务器、语音评测与大模型接口以及题库维护等成本，感谢你对项目长期运转的支持。"
    )
    p_sign = "愿你在每一次开口练习里都更从容笃定，祝备考顺利。"
    rows: list[tuple[str, str, bool, str]] = [
        ("会员状态", "OpenCELST Premium 生效中", False, ""),
        ("用户名", clean_nick, False, ""),
    ]
    if clean_uid:
        rows.append(("用户 ID", clean_uid, True, ""))
    if duration_days > 0:
        days_label = f"{int(duration_days)} 天（已自动叠加）" if stacked else f"{int(duration_days)} 天"
        rows.append(("本次增加时长", days_label, True, ""))
    rows.append(("当前有效期", exp_label, True, ""))

    founder1_url = _html.escape(f"{_mail_asset_base()}/founder1.jpg", quote=True)
    founder2_url = _html.escape(f"{_mail_asset_base()}/founder2.jpg?v=2", quote=True)
    founders = (
        ("Evander Y. Zhao", "OpenCELST 创始人", founder1_url, lt["accent"]),
        ("Kevin Lin", "OpenCELST 创始人", founder2_url, lt["accent_2"]),
    )
    text = "\n".join(
        [
            "感谢支持 OpenCELST Premium！",
            "",
            f"你好，{clean_nick}：",
            p_lead,
            "",
            "权益信息",
            *[f"{label}：{value}" for label, value, _, _ in rows],
            "",
            p_sign,
            *[f"{name} · {role}" for name, role, _, _ in founders],
            "",
            "开始练习：https://app.opencelst.cv",
            "OpenCELST, Shantou, Guangdong",
            "https://opencelst.cv · support@opencelst.cv",
        ]
    )
    rows_html = _email_grouped_rows(rows)
    btn_html = _email_btn("开始练习", "https://app.opencelst.cv/", variant="primary", full_width=True)
    founder_rows_parts = [
        f"""<tr>
          <td valign="middle" style="padding-right:12px;{'padding-bottom:12px;' if idx == 0 else ''}white-space:nowrap;">
            <img class="oc-avatar-ring" src="{f_url}" width="40" height="40" alt="{_html.escape(f_name, quote=True)}" style="display:block;width:40px;height:40px;border-radius:999px;object-fit:cover;background-color:{f_bg};color:#FFFFFF;font-size:12px;font-weight:700;line-height:40px;text-align:center;border:2px solid {lt["grouped"]};outline:none;text-decoration:none;">
          </td>
          <td valign="middle" style="{'padding-bottom:12px;' if idx == 0 else ''}">
            <div class="oc-title" style="font-size:15px;line-height:1.35;font-weight:700;color:{lt["label"]};">{_html.escape(f_name, quote=True)}</div>
            <div class="oc-muted" style="font-size:13px;line-height:1.4;color:{lt["tertiary"]};margin-top:2px;">{_html.escape(f_role, quote=True)}</div>
          </td>
        </tr>"""
        for idx, (f_name, f_role, f_url, f_bg) in enumerate(founders)
    ]
    body_html = f"""
          <tr>
            <td class="oc-pad-body" style="padding:32px 28px 24px;text-align:left;">
              <table role="presentation" width="52" height="52" cellpadding="0" cellspacing="0" border="0" style="width:52px;height:52px;border-radius:999px;background-color:{lt["accent"]};margin:0 0 18px;border-collapse:separate;">
                <tr>
                  <td width="52" height="52" align="center" valign="middle" style="width:52px;height:52px;padding:0;margin:0;border-radius:999px;color:#FFFFFF;font-family:Arial,Helvetica,sans-serif;font-size:26px;font-weight:700;line-height:1;mso-line-height-rule:exactly;text-align:center;vertical-align:middle;">&#10003;</td>
                </tr>
              </table>
              <h1 class="oc-title oc-h1" style="margin:0 0 14px;font-size:28px;line-height:1.25;font-weight:700;letter-spacing:-0.02em;color:{lt["label"]};">感谢支持 OpenCELST Premium</h1>
              <p class="oc-title" style="margin:0 0 12px;font-size:17px;line-height:1.4;font-weight:700;color:{lt["label"]};">你好，{_html.escape(clean_nick, quote=True)}：</p>
              <p class="oc-text" style="margin:0 0 22px;font-size:15px;line-height:1.7;color:{lt["secondary"]};">{_html.escape(p_lead, quote=True)}</p>
              <h2 class="oc-title" style="margin:0 0 12px;font-size:16px;line-height:1.35;font-weight:700;color:{lt["label"]};">权益信息</h2>
              {rows_html}
            </td>
          </tr>
          <tr>
            <td class="oc-pad-body" style="padding:0 28px 32px;text-align:left;">
              <table role="presentation" cellpadding="0" cellspacing="0" border="0" width="100%" class="oc-letter-card" style="width:100%;background-color:{lt["grouped"]};border:1px solid {lt["separator"]};border-left:3px solid {lt["accent"]};border-radius:16px;border-collapse:separate;margin:0 0 22px;">
                <tr>
                  <td style="padding:20px 22px 22px;text-align:left;">
                    <p class="oc-text" style="margin:0 0 18px;font-size:15px;line-height:1.75;color:{lt["secondary"]};">{_html.escape(p_sign, quote=True)}</p>
                    <table role="presentation" cellpadding="0" cellspacing="0" border="0" style="border-collapse:collapse;">
{chr(10).join(founder_rows_parts)}
                    </table>
                  </td>
                </tr>
              </table>
              {btn_html}
            </td>
          </tr>"""
    footer_html = _email_footer(
        note_lines=["这是一封因你激活 OpenCELST Premium 权益而自动发送的感谢邮件，无需回复。"],
        extra_links=[("app.opencelst.cv", "https://app.opencelst.cv")],
    )
    html_body = _email_shell(
        subject=subject,
        preheader=preheader,
        badge="Premium 权益",
        hero_extra_html="",
        body_html=body_html,
        footer_html=footer_html,
    )
    return subject, html_body, text


def render_invite_reward_email(
    nickname: str,
    user_id: str,
    *,
    role: str = "inviter",
    partner_nickname: str = "",
    reward_days: int = INVITE_REWARD_DAYS,
    voucher_code: str = "",
    invite_code: str = "",
    expires_at: Optional[int] = None,
) -> tuple[str, str, str]:
    """邀请码奖励邮件：自动创建独立 7 天 Premium 兑换券并发送至双方绑定邮箱。"""
    lt = _EMAIL_TOKENS["light"]
    clean_nick = _clean_email_field(nickname, 48) or "同学"
    clean_partner = _clean_email_field(partner_nickname, 48) or "好友"
    clean_uid = _clean_email_field(user_id, 32)
    clean_voucher = _clean_email_field(voucher_code, 48)
    clean_invite = _clean_email_field(invite_code, 32)
    days = max(1, int(reward_days))
    exp_label = f"{format_shanghai_time(expires_at)} (北京时间)" if expires_at else "已生效"
    is_inviter = (role or "").strip().lower() != "invitee"

    if is_inviter:
        subject = f"你的 {days} 天 OpenCELST Premium 兑换券已送达（好友 {clean_partner} 受邀加入）"
        headline = f"你的 {days} 天 Premium 兑换券已送达"
        preheader = f"好友 {clean_partner} 已通过你的邀请码加入并绑定邮箱，查收你的 {days} 天 Premium 专属兑换券。"
        p_lead = (
            f"好消息！你的好友「{clean_partner}」已通过你的专属邀请码加入 OpenCELST，"
            f"且双方均已完成邮箱绑定。为感谢这份真诚的分享，系统已自动为你和好友各生成一张 "
            f"{days} 天 OpenCELST Premium 专属兑换券，下方为你的个人兑换码："
        )
        p_sign = "好的学习工具值得被温柔地传递，愿你们在英语听说备考路上结伴同行、彼此照亮。"
        role_label = "邀请人专属奖励"
    else:
        subject = f"欢迎同行：你的 {days} 天 OpenCELST Premium 兑换券已送达"
        headline = "好友同礼兑换券已为你备好"
        preheader = f"你已使用 {clean_partner} 的邀请码并完成邮箱绑定，查收你的 {days} 天 Premium 专属兑换券。"
        p_lead = (
            f"欢迎加入 OpenCELST！你已成功使用好友「{clean_partner}」的邀请码，"
            f"且双方均已完成邮箱绑定。系统已自动为你和「{clean_partner}」各生成一张 "
            f"{days} 天 OpenCELST Premium 专属兑换券，下方为你的个人兑换码："
        )
        p_sign = "很高兴在这里遇见你，愿每一次开口练习都成为更笃定的自己。"
        role_label = "受邀好友专属奖励"

    rows: list[tuple[str, str, bool, str]] = [
        ("奖励类型", role_label, False, ""),
        ("兑换券面额", f"{days} 天 OpenCELST Premium", True, ""),
        ("同行伙伴", clean_partner, False, ""),
    ]
    if clean_invite:
        rows.append(("关联邀请码", clean_invite, True, ""))
    if clean_uid:
        rows.append(("用户 ID", clean_uid, True, ""))
    rows.append(("兑换入口", "账号 → OpenCELST Premium → 输入兑换码", False, ""))
    if not clean_voucher and expires_at:
        rows.append(("当前有效期", exp_label, True, ""))

    steps = [
        "1. 打开网页版 https://app.opencelst.cv 或 OpenCELST 客户端并登录你的账号。",
        "2. 前往「账号」→「OpenCELST Premium」，点击「输入兑换码开通/续费」。",
        f"3. 粘贴上方专属兑换码即可立即激活；除特殊说明外，会员天数可自动叠加，已有 Premium 将自动顺延累加 {days} 天。",
    ]

    text_lines = [
        subject,
        "",
        f"你好，{clean_nick}：",
        p_lead,
        "",
    ]
    if clean_voucher:
        text_lines.extend(
            [
                f"兑换券代码：{clean_voucher}",
                f"面额：{days} 天 OpenCELST Premium（一次性有效）",
                "",
            ]
        )
    text_lines.extend(
        [
            "礼遇明细",
            *[f"{label}：{value}" for label, value, _, _ in rows],
            "",
            "兑换步骤",
            *steps,
            "",
            p_sign,
            "",
            "前往兑换 Premium：https://app.opencelst.cv/",
            "OpenCELST, Shantou, Guangdong",
            "https://opencelst.cv · support@opencelst.cv",
            "这是一封因好友邀请奖励自动创建兑换券而发送的系统邮件，兑换码仅限使用一次，请妥善保管，无需回复。",
        ]
    )
    text = "\n".join(text_lines)

    voucher_card_html = (
        f'<div style="margin:0 0 22px;">'
        + _email_code_card(
            clean_voucher,
            label=f"OpenCELST Premium 兑换券（{days} 天）",
            badge_text="一次性有效",
            hint="打开 OpenCELST → 账号 → OpenCELST Premium → 输入兑换码激活",
            animate=False,
            font_size=22,
            letter_spacing="0.06em",
            show_copy_button=False,
        )
        + "</div>"
        if clean_voucher
        else ""
    )
    rows_html = _email_grouped_rows(rows)
    steps_html = "".join(
        f'<p class="oc-text" style="margin:{"0" if idx == len(steps) - 1 else "0 0 8px"};font-size:14px;line-height:1.65;color:{lt["secondary"]};">{_html.escape(step, quote=True)}</p>'
        for idx, step in enumerate(steps)
    )
    btn_html = _email_btn("前往兑换 Premium", "https://app.opencelst.cv/", variant="primary", full_width=True)
    body_html = f"""
          <tr>
            <td class="oc-pad-body" style="padding:32px 28px 24px;text-align:left;">
              <table role="presentation" cellpadding="0" cellspacing="0" border="0" style="margin:0 0 18px;border-collapse:separate;">
                <tr>
                  <td style="padding:8px 16px;border-radius:999px;background:linear-gradient(135deg,#FF2D55 0%,#5856D6 100%);background-color:#5856D6;color:#FFFFFF;font-size:13px;font-weight:700;letter-spacing:0.02em;">&#127873;&nbsp;好友同礼 &middot; {days} 天 Premium 兑换券</td>
                </tr>
              </table>
              <h1 class="oc-title oc-h1" style="margin:0 0 14px;font-size:26px;line-height:1.28;font-weight:700;letter-spacing:-0.02em;color:{lt["label"]};">{_html.escape(headline, quote=True)}</h1>
              <p class="oc-title" style="margin:0 0 12px;font-size:17px;line-height:1.4;font-weight:700;color:{lt["label"]};">你好，{_html.escape(clean_nick, quote=True)}：</p>
              <p class="oc-text" style="margin:0 0 22px;font-size:15px;line-height:1.72;color:{lt["secondary"]};">{_html.escape(p_lead, quote=True)}</p>
              {voucher_card_html}
              <h2 class="oc-title" style="margin:0 0 12px;font-size:16px;line-height:1.35;font-weight:700;color:{lt["label"]};">礼遇明细</h2>
              {rows_html}
            </td>
          </tr>
          <tr>
            <td class="oc-pad-body" style="padding:0 28px 32px;text-align:left;">
              <table role="presentation" cellpadding="0" cellspacing="0" border="0" width="100%" class="oc-grouped" style="width:100%;background-color:{lt["grouped"]};border:1px solid {lt["separator"]};border-radius:16px;border-collapse:separate;margin:0 0 18px;">
                <tr>
                  <td style="padding:18px 20px;text-align:left;">
                    <h2 class="oc-title" style="margin:0 0 10px;font-size:15px;line-height:1.35;font-weight:700;color:{lt["label"]};">兑换步骤</h2>
                    {steps_html}
                  </td>
                </tr>
              </table>
              <table role="presentation" cellpadding="0" cellspacing="0" border="0" width="100%" class="oc-letter-card" style="width:100%;background-color:{lt["grouped"]};border:1px solid {lt["separator"]};border-left:3px solid #5856D6;border-radius:16px;border-collapse:separate;margin:0 0 22px;">
                <tr>
                  <td style="padding:18px 20px;text-align:left;">
                    <p class="oc-text" style="margin:0;font-size:15px;line-height:1.75;color:{lt["secondary"]};">{_html.escape(p_sign, quote=True)}</p>
                  </td>
                </tr>
              </table>
              {btn_html}
            </td>
          </tr>"""
    footer_html = _email_footer(
        note_lines=["这是一封因好友邀请奖励自动创建兑换券而发送的系统邮件，兑换码仅限使用一次，请妥善保管，无需回复。"],
        extra_links=[("app.opencelst.cv", "https://app.opencelst.cv")],
    )
    html_body = _email_shell(
        subject=subject,
        preheader=preheader,
        badge="好友同礼",
        hero_extra_html="",
        body_html=body_html,
        footer_html=footer_html,
    )
    return subject, html_body, text


def render_announcement_email(
    title: str,
    body_paragraphs: list[str],
    *,
    nickname: str = "",
    cta_label: str = "",
    cta_url: str = "",
    preheader: str = "",
    badge: str = "官方公告",
) -> tuple[str, str, str]:
    """官方公告邮件（发件人 hello@opencelst.cv，回复/反馈引导至 support@opencelst.cv）。"""
    lt = _EMAIL_TOKENS["light"]
    clean_title = _clean_email_field(title, 120) or "OpenCELST 官方公告"
    clean_nick = _clean_email_field(nickname, 48)
    clean_badge = _clean_email_field(badge, 24) or "官方公告"
    cleaned_paras = [p.strip() for p in (body_paragraphs or []) if str(p or "").strip()]
    if not cleaned_paras:
        cleaned_paras = ["OpenCELST 发布了一条新公告，请访问官网或应用查看详情。"]
    clean_preheader = _clean_email_field(preheader, 160) or _clean_email_field(cleaned_paras[0], 140)
    clean_cta_label = _clean_email_field(cta_label, 48)
    clean_cta_url = _safe_mail_url(cta_url) if (cta_url or "").strip() else ""

    subject = clean_title
    greeting_html = (
        f'<p class="oc-title" style="margin:0 0 12px;font-size:17px;line-height:1.4;font-weight:700;color:{lt["label"]};">'
        f'你好，{_html.escape(clean_nick, quote=True)}：</p>'
        if clean_nick
        else ""
    )
    paras_html = "".join(
        f'<p class="oc-text" style="margin:0 0 16px;font-size:15px;line-height:1.72;color:{lt["secondary"]};">'
        f'{_html.escape(p, quote=True)}</p>'
        for p in cleaned_paras
    )
    btn_html = (
        _email_btn(clean_cta_label, clean_cta_url, variant="primary", full_width=True)
        if clean_cta_label and clean_cta_url
        else ""
    )

    text_lines = [subject, ""]
    if clean_nick:
        text_lines.append(f"你好，{clean_nick}：")
    text_lines.extend(cleaned_paras)
    if clean_cta_label and clean_cta_url:
        text_lines.extend(["", f"{clean_cta_label}：{clean_cta_url}"])
    text_lines.extend(
        [
            "",
            "这是一封由 hello@opencelst.cv 发送的 OpenCELST 官方公告邮件。如需反馈或咨询，请直接回复本邮件或写信至 support@opencelst.cv。",
            "OpenCELST, Shantou, Guangdong",
            "https://opencelst.cv · support@opencelst.cv",
        ]
    )
    text = "\n".join(text_lines)

    body_html = f"""
          <tr>
            <td class="oc-pad-body" style="padding:32px 28px 28px;text-align:left;">
              <table role="presentation" cellpadding="0" cellspacing="0" border="0" style="margin:0 0 18px;border-collapse:separate;">
                <tr>
                  <td style="padding:6px 14px;border-radius:999px;background-color:{lt["accent"]};color:#FFFFFF;font-size:12px;font-weight:700;letter-spacing:0.03em;">{_html.escape(clean_badge, quote=True)}</td>
                </tr>
              </table>
              <h1 class="oc-title oc-h1" style="margin:0 0 16px;font-size:26px;line-height:1.28;font-weight:700;letter-spacing:-0.02em;color:{lt["label"]};">{_html.escape(clean_title, quote=True)}</h1>
              {greeting_html}
              {paras_html}
              {btn_html}
            </td>
          </tr>"""
    footer_html = _email_footer(
        note_lines=[
            "这是一封由 hello@opencelst.cv 发送的 OpenCELST 官方公告邮件。",
            "如需反馈或联系我们，请直接回复本邮件或写信至 support@opencelst.cv。",
        ],
        extra_links=[("app.opencelst.cv", "https://app.opencelst.cv")],
    )
    html_body = _email_shell(
        subject=subject,
        preheader=clean_preheader,
        badge=clean_badge,
        hero_extra_html="",
        body_html=body_html,
        footer_html=footer_html,
    )
    return subject, html_body, text


# ---------------------------------------------------------------------------
# 头像清洗与校验（256x256 PNG，去 EXIF）
# ---------------------------------------------------------------------------


def _detect_image_mime(raw: bytes) -> Optional[str]:
    if raw.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if raw.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if len(raw) >= 12 and raw[:4] == b"RIFF" and raw[8:12] == b"WEBP":
        return "image/webp"
    return None


def sanitize_avatar_bytes(data_b64: str) -> tuple[bytes, str]:
    """校验并规范化头像二进制数据，返回 (bytes, ext)。"""
    rs = _get_rust()
    if rs is not None:
        try:
            raw_out, ext = rs.sanitize_avatar_bytes(str(data_b64 or ""))
            return bytes(raw_out), str(ext)
        except ValueError as exc:
            raise AuthError(str(exc)) from exc
    raw_s = str(data_b64 or "").strip()
    if "," in raw_s and raw_s.lower().startswith("data:image/"):
        raw_s = raw_s.split(",", 1)[1]
    if not raw_s:
        raise AuthError("请先选择头像图片")
    try:
        raw = base64.b64decode(raw_s, validate=True)
    except Exception as exc:
        raise AuthError("头像数据格式无效") from exc
    if not raw or len(raw) > MAX_AVATAR_BYTES:
        raise AuthError("头像图片不能超过 2 MB")
    mime = _detect_image_mime(raw)
    if mime is None:
        raise AuthError("仅支持 PNG、JPEG 或 WebP 格式的头像图片")
    if HAS_PILLOW:
        pil_image, pil_ops = _ensure_pillow()
    else:
        pil_image, pil_ops = None, None
    if pil_image is not None and pil_ops is not None:
        try:
            with pil_image.open(io.BytesIO(raw)) as img:
                img = pil_ops.exif_transpose(img)
                if img.mode not in ("RGB", "RGBA"):
                    img = img.convert("RGBA" if "A" in img.getbands() else "RGB")
                w, h = img.size
                side = min(w, h)
                left = (w - side) // 2
                top = (h - side) // 2
                img = img.crop((left, top, left + side, top + side))
                img = img.resize((256, 256), pil_image.Resampling.LANCZOS)
                out = io.BytesIO()
                img.save(out, format="PNG", optimize=True)
                return out.getvalue(), ".png"
        except Exception as exc:
            raise AuthError("无法解析该图片，请更换其他图片重试") from exc
    ext = {"image/png": ".png", "image/jpeg": ".jpg", "image/webp": ".webp"}[mime]
    return raw, ext


# ---------------------------------------------------------------------------
# SQLite 存储层
# ---------------------------------------------------------------------------


class AccountStore:
    """线程安全的轻量 SQLite 账号/会话/验证码/成绩库（WAL 模式）。"""

    def __init__(self, db_path: Path, *, avatar_dir: Optional[Path] = None, secret: str = "") -> None:
        self.db_path = Path(db_path)
        self.avatar_dir = Path(avatar_dir) if avatar_dir else (self.db_path.parent / "avatars")
        self.secret = secret or "oc-auth-default-secret"
        self._lock = threading.RLock()
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.avatar_dir.mkdir(parents=True, exist_ok=True)
        self._ip_blacklist_cache: set[str] = set()
        self._ip_blacklist_nets: list[ipaddress.IPv4Network | ipaddress.IPv6Network] = []
        self._ip_blacklist_loaded_at: float = 0.0
        self._ip_blacklist_data_version: Optional[int] = None
        self._ip_whitelist_cache: set[str] = set()
        self._ip_whitelist_nets: list[ipaddress.IPv4Network | ipaddress.IPv6Network] = []
        self._ip_whitelist_loaded_at: float = 0.0
        self._ip_whitelist_data_version: Optional[int] = None
        self._domain_rules_data_version: Optional[int] = None
        self._domain_whitelist_cache: set[str] = set()
        self._domain_blacklist_cache: set[str] = set()
        self._conn = sqlite3.connect(str(self.db_path), check_same_thread=False, timeout=15.0)
        self._conn.row_factory = sqlite3.Row
        try:
            os.chmod(self.db_path, 0o600)
        except OSError:
            pass
        self._init_schema()
        self._refresh_ip_blacklist_cache_locked(force=True)
        self._refresh_ip_whitelist_cache_locked(force=True)

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    def _init_schema(self) -> None:
        with self._lock:
            self._conn.execute("PRAGMA journal_mode=WAL;")
            self._conn.execute("PRAGMA foreign_keys=ON;")
            self._conn.execute("PRAGMA busy_timeout=5000;")
            self._conn.execute("PRAGMA cache_size=-2000;")
            self._conn.execute("PRAGMA temp_store=FILE;")
            self._conn.execute("PRAGMA mmap_size=0;")
            self._conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS users (
                    user_id TEXT PRIMARY KEY,
                    username TEXT NOT NULL UNIQUE,
                    username_lower TEXT NOT NULL,
                    password_hash TEXT NOT NULL,
                    email TEXT,
                    email_lower TEXT UNIQUE,
                    email_canonical TEXT,
                    email_bound_at INTEGER,
                    email_bound_at_signup INTEGER NOT NULL DEFAULT 0,
                    password_changed_at INTEGER,
                    avatar_file TEXT,
                    avatar_version INTEGER NOT NULL DEFAULT 0,
                    pro_permanent INTEGER NOT NULL DEFAULT 0,
                    pro_expires_at INTEGER,
                    builtin_spark_access INTEGER,
                    register_ip TEXT,
                    last_login_ip TEXT,
                    last_login_at INTEGER,
                    created_at INTEGER NOT NULL,
                    updated_at INTEGER NOT NULL
                );

                CREATE TABLE IF NOT EXISTS user_ip_history (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id TEXT NOT NULL,
                    ip TEXT NOT NULL,
                    event_type TEXT NOT NULL,
                    created_at INTEGER NOT NULL,
                    FOREIGN KEY (user_id) REFERENCES users(user_id) ON DELETE CASCADE
                );
                CREATE INDEX IF NOT EXISTS idx_user_ip_history_user ON user_ip_history(user_id, created_at DESC);

                CREATE TABLE IF NOT EXISTS pro_redeem_codes (
                    code_hash TEXT PRIMARY KEY,
                    code_hint TEXT NOT NULL,
                    duration_days INTEGER NOT NULL,
                    note TEXT NOT NULL DEFAULT '',
                    created_at INTEGER NOT NULL,
                    redeemed_by TEXT,
                    redeemed_at INTEGER,
                    revoked_at INTEGER,
                    stackable INTEGER NOT NULL DEFAULT 1,
                    FOREIGN KEY (redeemed_by) REFERENCES users(user_id) ON DELETE SET NULL
                );
                CREATE INDEX IF NOT EXISTS idx_pro_codes_status ON pro_redeem_codes(redeemed_at, revoked_at, created_at DESC);

                CREATE TABLE IF NOT EXISTS ai_paper_generations (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id TEXT NOT NULL,
                    paper_id TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'running',
                    created_at INTEGER NOT NULL,
                    updated_at INTEGER NOT NULL,
                    FOREIGN KEY (user_id) REFERENCES users(user_id) ON DELETE CASCADE
                );
                CREATE INDEX IF NOT EXISTS idx_ai_gen_user ON ai_paper_generations(user_id, status, created_at DESC);
                CREATE INDEX IF NOT EXISTS idx_ai_gen_paper ON ai_paper_generations(user_id, paper_id);

                CREATE TABLE IF NOT EXISTS exam_attempts (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id TEXT NOT NULL,
                    paper_id TEXT NOT NULL,
                    day_key TEXT NOT NULL,
                    created_at INTEGER NOT NULL,
                    FOREIGN KEY (user_id) REFERENCES users(user_id) ON DELETE CASCADE
                );
                CREATE INDEX IF NOT EXISTS idx_exam_attempts_user_day ON exam_attempts(user_id, day_key);

                CREATE TABLE IF NOT EXISTS sessions (
                    token_hash TEXT PRIMARY KEY,
                    user_id TEXT NOT NULL,
                    created_at INTEGER NOT NULL,
                    expires_at INTEGER NOT NULL,
                    ip_hash TEXT,
                    ua TEXT,
                    revoked_at INTEGER,
                    revoked_reason TEXT,
                    FOREIGN KEY (user_id) REFERENCES users(user_id) ON DELETE CASCADE
                );
                CREATE INDEX IF NOT EXISTS idx_sessions_user_id ON sessions(user_id);

                CREATE TABLE IF NOT EXISTS email_codes (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    purpose TEXT NOT NULL,
                    user_id TEXT,
                    email TEXT NOT NULL,
                    email_lower TEXT NOT NULL,
                    email_canonical TEXT,
                    code_hash TEXT NOT NULL,
                    attempts INTEGER NOT NULL DEFAULT 0,
                    created_at INTEGER NOT NULL,
                    expires_at INTEGER NOT NULL,
                    consumed_at INTEGER
                );
                CREATE INDEX IF NOT EXISTS idx_email_codes_lookup ON email_codes(email_lower, purpose, created_at DESC);

                CREATE TABLE IF NOT EXISTS invite_codes (
                    code TEXT PRIMARY KEY,
                    owner_user_id TEXT NOT NULL,
                    created_at INTEGER NOT NULL,
                    used_by TEXT,
                    used_at INTEGER,
                    FOREIGN KEY (owner_user_id) REFERENCES users(user_id) ON DELETE CASCADE,
                    FOREIGN KEY (used_by) REFERENCES users(user_id) ON DELETE SET NULL
                );
                CREATE INDEX IF NOT EXISTS idx_invite_codes_owner ON invite_codes(owner_user_id);

                CREATE TABLE IF NOT EXISTS invite_redemptions (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    code TEXT NOT NULL,
                    inviter_user_id TEXT NOT NULL,
                    invitee_user_id TEXT NOT NULL UNIQUE,
                    created_at INTEGER NOT NULL,
                    reward_days INTEGER NOT NULL DEFAULT 7,
                    reward_issued_at INTEGER,
                    inviter_voucher_hash TEXT,
                    inviter_voucher_hint TEXT,
                    invitee_voucher_hash TEXT,
                    invitee_voucher_hint TEXT,
                    inviter_email_sent_at INTEGER,
                    invitee_email_sent_at INTEGER
                );
                CREATE INDEX IF NOT EXISTS idx_invite_redemptions_code ON invite_redemptions(code);
                CREATE INDEX IF NOT EXISTS idx_invite_redemptions_pair ON invite_redemptions(inviter_user_id, invitee_user_id);

                CREATE TABLE IF NOT EXISTS exam_records (
                    id TEXT PRIMARY KEY,
                    user_id TEXT NOT NULL,
                    paper_id TEXT NOT NULL,
                    paper_title TEXT NOT NULL,
                    score_20 REAL NOT NULL DEFAULT 0,
                    score_60 REAL NOT NULL DEFAULT 0,
                    part_a REAL NOT NULL DEFAULT 0,
                    part_b REAL NOT NULL DEFAULT 0,
                    part_c REAL NOT NULL DEFAULT 0,
                    payload_json TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    FOREIGN KEY (user_id) REFERENCES users(user_id) ON DELETE CASCADE
                );
                CREATE INDEX IF NOT EXISTS idx_exam_records_user ON exam_records(user_id, created_at DESC);

                CREATE TABLE IF NOT EXISTS exam_record_tombstones (
                    id TEXT NOT NULL,
                    user_id TEXT NOT NULL,
                    deleted_at INTEGER NOT NULL,
                    PRIMARY KEY (user_id, id),
                    FOREIGN KEY (user_id) REFERENCES users(user_id) ON DELETE CASCADE
                );
                CREATE INDEX IF NOT EXISTS idx_exam_record_tombstones_user ON exam_record_tombstones(user_id, deleted_at DESC);

                CREATE TABLE IF NOT EXISTS user_announcement_acks (
                    user_id TEXT NOT NULL,
                    announcement_id TEXT NOT NULL,
                    ack_date TEXT NOT NULL,
                    created_at INTEGER NOT NULL,
                    PRIMARY KEY (user_id, announcement_id, ack_date),
                    FOREIGN KEY (user_id) REFERENCES users(user_id) ON DELETE CASCADE
                );

                CREATE TABLE IF NOT EXISTS assistant_conversations (
                    id TEXT PRIMARY KEY,
                    user_id TEXT NOT NULL,
                    title TEXT NOT NULL DEFAULT '',
                    messages_json TEXT NOT NULL DEFAULT '[]',
                    updated_at INTEGER NOT NULL,
                    deleted_at INTEGER,
                    FOREIGN KEY (user_id) REFERENCES users(user_id) ON DELETE CASCADE
                );
                CREATE INDEX IF NOT EXISTS idx_assistant_conv_user ON assistant_conversations(user_id, updated_at DESC);

                CREATE TABLE IF NOT EXISTS assistant_attachments (
                    id TEXT PRIMARY KEY,
                    user_id TEXT NOT NULL,
                    filename TEXT NOT NULL,
                    mime_type TEXT NOT NULL,
                    size_bytes INTEGER NOT NULL,
                    storage_key TEXT NOT NULL,
                    created_at INTEGER NOT NULL,
                    FOREIGN KEY (user_id) REFERENCES users(user_id) ON DELETE CASCADE
                );
                CREATE INDEX IF NOT EXISTS idx_assistant_att_user ON assistant_attachments(user_id, created_at DESC);
                """
            )
            self._conn.execute(
                "CREATE UNIQUE INDEX IF NOT EXISTS idx_users_email_lower_unique "
                "ON users(email_lower) WHERE email_lower IS NOT NULL"
            )
            # 幂等迁移旧库 users 表列
            user_cols = {
                str(r["name"])
                for r in self._conn.execute("PRAGMA table_info(users)").fetchall()
            }
            if "pro_permanent" not in user_cols:
                self._conn.execute("ALTER TABLE users ADD COLUMN pro_permanent INTEGER NOT NULL DEFAULT 0")
            if "pro_expires_at" not in user_cols:
                self._conn.execute("ALTER TABLE users ADD COLUMN pro_expires_at INTEGER")
            # Keep legacy username casing migration off; enforce case-insensitive uniqueness safely.
            user_cols_post = {
                str(r["name"])
                for r in self._conn.execute("PRAGMA table_info(users)").fetchall()
            }
            if "register_ip" not in user_cols_post:
                self._conn.execute("ALTER TABLE users ADD COLUMN register_ip TEXT")
            if "last_login_ip" not in user_cols_post:
                self._conn.execute("ALTER TABLE users ADD COLUMN last_login_ip TEXT")
            if "last_login_at" not in user_cols_post:
                self._conn.execute("ALTER TABLE users ADD COLUMN last_login_at INTEGER")
            dup_lower = self._conn.execute(
                "SELECT 1 FROM users GROUP BY username_lower HAVING COUNT(*) > 1 LIMIT 1"
            ).fetchone()
            if dup_lower is None:
                self._conn.execute(
                    "CREATE UNIQUE INDEX IF NOT EXISTS idx_users_username_lower_unique "
                    "ON users(username_lower)"
                )
            if "invited_by" not in user_cols_post:
                self._conn.execute("ALTER TABLE users ADD COLUMN invited_by TEXT")
            if "invite_code_used" not in user_cols_post:
                self._conn.execute("ALTER TABLE users ADD COLUMN invite_code_used TEXT")
            if "email_rebound_at" not in user_cols_post:
                self._conn.execute("ALTER TABLE users ADD COLUMN email_rebound_at INTEGER")
            if "last_unbound_email_lower" not in user_cols_post:
                self._conn.execute("ALTER TABLE users ADD COLUMN last_unbound_email_lower TEXT")
            if "email_canonical" not in user_cols_post:
                self._conn.execute("ALTER TABLE users ADD COLUMN email_canonical TEXT")
            if "last_unbound_email_canonical" not in user_cols_post:
                self._conn.execute("ALTER TABLE users ADD COLUMN last_unbound_email_canonical TEXT")
            if "email_change_count" not in user_cols_post:
                self._conn.execute("ALTER TABLE users ADD COLUMN email_change_count INTEGER NOT NULL DEFAULT 0")
            if "email_bound_at_signup" not in user_cols_post:
                self._conn.execute("ALTER TABLE users ADD COLUMN email_bound_at_signup INTEGER NOT NULL DEFAULT 0")
                self._conn.execute(
                    "UPDATE users SET email_bound_at_signup = 1 "
                    "WHERE email_bound_at IS NOT NULL AND email_bound_at <= created_at"
                )
                self._conn.execute(
                    "UPDATE users SET email_rebound_at = email_bound_at "
                    "WHERE email_bound_at_signup = 0 "
                    "  AND email_bound_at IS NOT NULL "
                    "  AND email_rebound_at IS NULL"
                )
            if "password_change_streak" not in user_cols_post:
                self._conn.execute("ALTER TABLE users ADD COLUMN password_change_streak INTEGER NOT NULL DEFAULT 0")
            if "password_change_streak_at" not in user_cols_post:
                self._conn.execute("ALTER TABLE users ADD COLUMN password_change_streak_at INTEGER")
            if "banned_at" not in user_cols_post:
                self._conn.execute("ALTER TABLE users ADD COLUMN banned_at INTEGER")
            if "ban_reason" not in user_cols_post:
                self._conn.execute("ALTER TABLE users ADD COLUMN ban_reason TEXT")
            if "banned_by" not in user_cols_post:
                self._conn.execute("ALTER TABLE users ADD COLUMN banned_by TEXT")
            if "ban_ip_hash" not in user_cols_post:
                self._conn.execute("ALTER TABLE users ADD COLUMN ban_ip_hash TEXT")
            if "builtin_spark_access" not in user_cols_post:
                self._conn.execute("ALTER TABLE users ADD COLUMN builtin_spark_access INTEGER")
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS system_settings (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL,
                    updated_at INTEGER NOT NULL
                )
                """
            )
            pro_code_cols = {
                str(r["name"])
                for r in self._conn.execute("PRAGMA table_info(pro_redeem_codes)").fetchall()
            }
            if "reusable" not in pro_code_cols:
                self._conn.execute("ALTER TABLE pro_redeem_codes ADD COLUMN reusable INTEGER NOT NULL DEFAULT 0")
            if "max_uses" not in pro_code_cols:
                self._conn.execute("ALTER TABLE pro_redeem_codes ADD COLUMN max_uses INTEGER NOT NULL DEFAULT 1")
            if "use_count" not in pro_code_cols:
                self._conn.execute("ALTER TABLE pro_redeem_codes ADD COLUMN use_count INTEGER NOT NULL DEFAULT 0")
            if "stackable" not in pro_code_cols:
                self._conn.execute("ALTER TABLE pro_redeem_codes ADD COLUMN stackable INTEGER NOT NULL DEFAULT 1")
            self._conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS pro_redeem_code_uses (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    code_hash TEXT NOT NULL,
                    user_id TEXT NOT NULL,
                    redeemed_at INTEGER NOT NULL,
                    UNIQUE(code_hash, user_id)
                );
                CREATE INDEX IF NOT EXISTS idx_pro_code_uses_hash ON pro_redeem_code_uses(code_hash);

                CREATE TABLE IF NOT EXISTS user_ip_activity (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id TEXT NOT NULL,
                    ip_bucket TEXT NOT NULL,
                    ip_hash TEXT NOT NULL,
                    seen_at INTEGER NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_user_ip_act_user_time ON user_ip_activity(user_id, seen_at DESC);

                CREATE TABLE IF NOT EXISTS user_device_activity (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id TEXT NOT NULL,
                    device_hash TEXT NOT NULL,
                    device_label TEXT NOT NULL DEFAULT '',
                    ip_bucket TEXT NOT NULL DEFAULT '',
                    seen_at INTEGER NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_user_dev_act_user_time ON user_device_activity(user_id, seen_at DESC);

                CREATE TABLE IF NOT EXISTS ip_whitelist (
                    ip_hash TEXT PRIMARY KEY,
                    ip_masked TEXT NOT NULL DEFAULT '',
                    note TEXT NOT NULL DEFAULT '',
                    created_at INTEGER NOT NULL
                );

                CREATE TABLE IF NOT EXISTS email_whitelist (
                    email_lower TEXT PRIMARY KEY,
                    email_canonical TEXT NOT NULL,
                    note TEXT NOT NULL DEFAULT '',
                    created_at INTEGER NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_email_whitelist_canon ON email_whitelist(email_canonical);

                CREATE TABLE IF NOT EXISTS user_whitelist (
                    user_id TEXT PRIMARY KEY,
                    note TEXT NOT NULL DEFAULT '',
                    created_at INTEGER NOT NULL
                );

                CREATE TABLE IF NOT EXISTS email_domain_blacklist (
                    domain TEXT PRIMARY KEY,
                    reason TEXT NOT NULL DEFAULT 'manual_blacklist',
                    created_at INTEGER NOT NULL
                );

                CREATE TABLE IF NOT EXISTS email_domain_whitelist (
                    domain TEXT PRIMARY KEY,
                    note TEXT NOT NULL DEFAULT 'manual_whitelist',
                    created_at INTEGER NOT NULL
                );

                CREATE TABLE IF NOT EXISTS asn_blacklist (
                    asn TEXT PRIMARY KEY,
                    reason TEXT NOT NULL DEFAULT 'manual_blacklist',
                    created_at INTEGER NOT NULL
                );

                CREATE TABLE IF NOT EXISTS asn_whitelist (
                    asn TEXT PRIMARY KEY,
                    note TEXT NOT NULL DEFAULT 'manual_whitelist',
                    created_at INTEGER NOT NULL
                );

                CREATE TABLE IF NOT EXISTS ip_ban_strikes (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    ip_hash TEXT NOT NULL,
                    ip_masked TEXT NOT NULL DEFAULT '',
                    user_id TEXT NOT NULL,
                    reason TEXT NOT NULL DEFAULT '',
                    created_at INTEGER NOT NULL,
                    UNIQUE(ip_hash, user_id)
                );
                CREATE INDEX IF NOT EXISTS idx_ip_ban_strikes_ip ON ip_ban_strikes(ip_hash);

                CREATE TABLE IF NOT EXISTS ip_blacklist (
                    ip_hash TEXT PRIMARY KEY,
                    ip_masked TEXT NOT NULL DEFAULT '',
                    reason TEXT NOT NULL DEFAULT '',
                    banned_count INTEGER NOT NULL DEFAULT 5,
                    created_at INTEGER NOT NULL,
                    expires_at INTEGER
                );

                CREATE TABLE IF NOT EXISTS email_blacklist (
                    email_lower TEXT PRIMARY KEY,
                    email_canonical TEXT,
                    reason TEXT NOT NULL DEFAULT 'account_deleted',
                    source_user_id TEXT,
                    created_at INTEGER NOT NULL
                );

                CREATE TABLE IF NOT EXISTS account_lifecycle_events (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    event_type TEXT NOT NULL,
                    user_id TEXT NOT NULL,
                    ip_hash TEXT NOT NULL DEFAULT '',
                    ip_masked TEXT NOT NULL DEFAULT '',
                    email_lower TEXT NOT NULL DEFAULT '',
                    email_canonical TEXT NOT NULL DEFAULT '',
                    created_at INTEGER NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_acct_lifecycle_ip ON account_lifecycle_events(ip_hash, created_at DESC);
                CREATE INDEX IF NOT EXISTS idx_acct_lifecycle_email ON account_lifecycle_events(email_canonical, created_at DESC);

                CREATE TABLE IF NOT EXISTS security_audit_log (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    event_type TEXT NOT NULL,
                    user_id TEXT,
                    ip_hash TEXT,
                    detail TEXT NOT NULL DEFAULT '',
                    created_at INTEGER NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_sec_audit_time ON security_audit_log(created_at DESC);
                """
            )
            session_cols = {
                str(r["name"])
                for r in self._conn.execute("PRAGMA table_info(sessions)").fetchall()
            }
            if "revoked_at" not in session_cols:
                self._conn.execute("ALTER TABLE sessions ADD COLUMN revoked_at INTEGER")
            if "revoked_reason" not in session_cols:
                self._conn.execute("ALTER TABLE sessions ADD COLUMN revoked_reason TEXT")
            # 幂等迁移与回填 email_canonical（users / email_codes / email_blacklist）
            self._migrate_email_canonical_locked()
            # 回填历史 invite_redemptions（幂等）
            self._conn.execute(
                """
                INSERT OR IGNORE INTO invite_redemptions (code, inviter_user_id, invitee_user_id, created_at)
                SELECT invite_code_used, invited_by, user_id, created_at
                FROM users
                WHERE invite_code_used IS NOT NULL AND invite_code_used != ''
                  AND invited_by IS NOT NULL AND invited_by != ''
                """
            )
            # 幂等迁移旧库 invite_redemptions 奖励兑换券列
            ir_cols = {
                str(r["name"])
                for r in self._conn.execute("PRAGMA table_info(invite_redemptions)").fetchall()
            }
            had_reward_issued_at = "reward_issued_at" in ir_cols
            for col_name, col_def in (
                ("reward_days", "INTEGER NOT NULL DEFAULT 7"),
                ("reward_issued_at", "INTEGER"),
                ("inviter_voucher_hash", "TEXT"),
                ("inviter_voucher_hint", "TEXT"),
                ("invitee_voucher_hash", "TEXT"),
                ("invitee_voucher_hint", "TEXT"),
                ("inviter_email_sent_at", "INTEGER"),
                ("invitee_email_sent_at", "INTEGER"),
            ):
                if col_name not in ir_cols:
                    self._conn.execute(f"ALTER TABLE invite_redemptions ADD COLUMN {col_name} {col_def}")
            if not had_reward_issued_at:
                # 仅在首次升级旧表时将历史记录标记为已发放，避免重复补发兑换券
                self._conn.execute(
                    "UPDATE invite_redemptions SET reward_issued_at = created_at WHERE reward_issued_at IS NULL"
                )
            # 确保测试账号（ZZY、LZD）始终为永久 Pro（严格区分大小写）
            if PERMANENT_PRO_USERNAMES:
                placeholders = ",".join("?" for _ in PERMANENT_PRO_USERNAMES)
                self._conn.execute(
                    f"UPDATE users SET pro_permanent = 1 WHERE username IN ({placeholders}) AND pro_permanent != 1",
                    tuple(PERMANENT_PRO_USERNAMES),
                )
            # 幂等作废所有未使用的旧版 PRO- 兑换码（保留已兑换历史记录与用户权益）
            self._revoke_legacy_pro_codes_locked(now_ts())
            self._conn.commit()

    def _migrate_email_canonical_locked(self) -> None:
        ec_cols = {
            str(r["name"])
            for r in self._conn.execute("PRAGMA table_info(email_codes)").fetchall()
        }
        if "email_canonical" not in ec_cols:
            self._conn.execute("ALTER TABLE email_codes ADD COLUMN email_canonical TEXT")

        eb_cols = {
            str(r["name"])
            for r in self._conn.execute("PRAGMA table_info(email_blacklist)").fetchall()
        }
        if "email_canonical" not in eb_cols:
            self._conn.execute("ALTER TABLE email_blacklist ADD COLUMN email_canonical TEXT")

        # 回填 users.email_canonical
        user_rows = self._conn.execute(
            "SELECT user_id, email_lower FROM users "
            "WHERE email_lower IS NOT NULL AND email_lower != '' "
            "  AND (email_canonical IS NULL OR email_canonical = '')"
        ).fetchall()
        for r in user_rows:
            self._conn.execute(
                "UPDATE users SET email_canonical = ? WHERE user_id = ?",
                (canonicalize_email(r["email_lower"]), r["user_id"]),
            )

        # 回填 users.last_unbound_email_canonical
        unbound_rows = self._conn.execute(
            "SELECT user_id, last_unbound_email_lower FROM users "
            "WHERE last_unbound_email_lower IS NOT NULL AND last_unbound_email_lower != '' "
            "  AND (last_unbound_email_canonical IS NULL OR last_unbound_email_canonical = '')"
        ).fetchall()
        for r in unbound_rows:
            self._conn.execute(
                "UPDATE users SET last_unbound_email_canonical = ? WHERE user_id = ?",
                (canonicalize_email(r["last_unbound_email_lower"]), r["user_id"]),
            )

        # 回填 email_codes.email_canonical
        code_rows = self._conn.execute(
            "SELECT id, email_lower FROM email_codes "
            "WHERE email_lower IS NOT NULL AND email_lower != '' "
            "  AND (email_canonical IS NULL OR email_canonical = '')"
        ).fetchall()
        for r in code_rows:
            self._conn.execute(
                "UPDATE email_codes SET email_canonical = ? WHERE id = ?",
                (canonicalize_email(r["email_lower"]), r["id"]),
            )

        # 回填 email_blacklist.email_canonical
        bl_rows = self._conn.execute(
            "SELECT email_lower FROM email_blacklist "
            "WHERE email_lower IS NOT NULL AND email_lower != '' "
            "  AND (email_canonical IS NULL OR email_canonical = '')"
        ).fetchall()
        for r in bl_rows:
            self._conn.execute(
                "UPDATE email_blacklist SET email_canonical = ? WHERE email_lower = ?",
                (canonicalize_email(r["email_lower"]), r["email_lower"]),
            )

        # 安全建立唯一索引：若存量旧库存在历史重复别名，仅建普通索引并告警，避免服务启动崩溃
        dup_rows = self._conn.execute(
            "SELECT email_canonical, COUNT(*) AS c FROM users "
            "WHERE email_canonical IS NOT NULL AND email_canonical != '' "
            "GROUP BY email_canonical HAVING c > 1"
        ).fetchall()
        if dup_rows:
            _log.warning(
                "Found %d duplicate canonical email group(s) in users table; "
                "creating non-unique index while enforcing canonical uniqueness in application layer",
                len(dup_rows),
            )
            self._conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_users_email_canonical "
                "ON users(email_canonical) WHERE email_canonical IS NOT NULL"
            )
        else:
            self._conn.execute("DROP INDEX IF EXISTS idx_users_email_canonical")
            self._conn.execute(
                "CREATE UNIQUE INDEX IF NOT EXISTS idx_users_email_canonical_unique "
                "ON users(email_canonical) WHERE email_canonical IS NOT NULL"
            )

        self._conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_email_codes_canonical "
            "ON email_codes(email_canonical, purpose, created_at DESC)"
        )
        self._conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_email_blacklist_canonical "
            "ON email_blacklist(email_canonical)"
        )

    def _migrate_users_username_case_sensitive_locked(self) -> None:
        has_username_lower_unique = False
        has_username_unique = False
        for idx_row in self._conn.execute("PRAGMA index_list(users)").fetchall():
            if not idx_row["unique"]:
                continue
            idx_name = str(idx_row["name"]).replace('"', '""')
            cols = tuple(
                str(r["name"])
                for r in self._conn.execute(f'PRAGMA index_info("{idx_name}")').fetchall()
            )
            if cols == ("username_lower",):
                has_username_lower_unique = True
            elif cols == ("username",):
                has_username_unique = True

        if has_username_lower_unique:
            # PRAGMA foreign_keys 必须在事务外切换，避免 DROP TABLE users 触发 ON DELETE CASCADE
            self._conn.commit()
            self._conn.execute("PRAGMA foreign_keys=OFF;")
            try:
                self._conn.execute("DROP TABLE IF EXISTS users_new")
                self._conn.execute(
                    """
                    CREATE TABLE users_new (
                        user_id TEXT PRIMARY KEY,
                        username TEXT NOT NULL UNIQUE,
                        username_lower TEXT NOT NULL,
                        password_hash TEXT NOT NULL,
                        email TEXT,
                        email_lower TEXT UNIQUE,
                        email_bound_at INTEGER,
                        password_changed_at INTEGER,
                        avatar_file TEXT,
                        avatar_version INTEGER NOT NULL DEFAULT 0,
                        pro_permanent INTEGER NOT NULL DEFAULT 0,
                        pro_expires_at INTEGER,
                        created_at INTEGER NOT NULL,
                        updated_at INTEGER NOT NULL
                    )
                    """
                )
                self._conn.execute(
                    """
                    INSERT INTO users_new (
                        user_id, username, username_lower, password_hash,
                        email, email_lower, email_bound_at, password_changed_at,
                        avatar_file, avatar_version, pro_permanent, pro_expires_at,
                        created_at, updated_at
                    )
                    SELECT
                        user_id, username, username_lower, password_hash,
                        email, email_lower, email_bound_at, password_changed_at,
                        avatar_file, avatar_version, pro_permanent, pro_expires_at,
                        created_at, updated_at
                    FROM users
                    """
                )
                self._conn.execute("DROP TABLE users")
                self._conn.execute("ALTER TABLE users_new RENAME TO users")
                self._conn.execute(
                    "CREATE UNIQUE INDEX IF NOT EXISTS idx_users_email_lower_unique "
                    "ON users(email_lower) WHERE email_lower IS NOT NULL"
                )
                self._conn.commit()
            except Exception:
                self._conn.rollback()
                raise
            finally:
                self._conn.execute("PRAGMA foreign_keys=ON;")
            fk_issues = self._conn.execute("PRAGMA foreign_key_check").fetchall()
            if fk_issues:
                raise RuntimeError(f"Foreign key check failed after users migration: {fk_issues[:5]}")
        elif not has_username_unique:
            self._conn.execute(
                "CREATE UNIQUE INDEX IF NOT EXISTS idx_users_username_unique ON users(username)"
            )

    def is_row_pro(
        self,
        row: sqlite3.Row | dict[str, Any],
        *,
        current_ts: Optional[int] = None,
    ) -> tuple[bool, bool, Optional[int]]:
        ts = now_ts() if current_ts is None else int(current_ts)
        keys = set(row.keys())
        raw_perm = row["pro_permanent"] if "pro_permanent" in keys else 0
        raw_exp = row["pro_expires_at"] if "pro_expires_at" in keys else None
        username = str(row["username"] or "")
        is_permanent = bool(raw_perm) or username in PERMANENT_PRO_USERNAMES
        exp_ts = int(raw_exp) if raw_exp is not None else None
        is_pro = is_permanent or (exp_ts is not None and exp_ts > ts)
        return is_pro, is_permanent, exp_ts

    def _cleanup_stale_ai_generations_locked(self, current_ts: int) -> None:
        cutoff = current_ts - AI_GEN_RUNNING_STALE_SEC
        self._conn.execute(
            """
            UPDATE ai_paper_generations
            SET status = 'failed', updated_at = ?
            WHERE status = 'running' AND created_at < ?
            """,
            (current_ts, cutoff),
        )

    def get_user_quota_summary(
        self,
        user_id: str,
        *,
        is_pro: bool,
        current_ts: Optional[int] = None,
    ) -> dict[str, Any]:
        ts = now_ts() if current_ts is None else int(current_ts)
        day_key = shanghai_day_key(ts)
        uid = str(user_id)
        with self._lock:
            self._cleanup_stale_ai_generations_locked(ts)
            self._conn.commit()
            ai_row = self._conn.execute(
                """
                SELECT COUNT(*) AS c FROM ai_paper_generations
                WHERE user_id = ? AND status IN ('running', 'succeeded')
                """,
                (uid,),
            ).fetchone()
            ai_gen_used = int(ai_row["c"]) if ai_row else 0
            paper_rows = self._conn.execute(
                """
                SELECT paper_id FROM ai_paper_generations
                WHERE user_id = ? AND status = 'succeeded'
                ORDER BY id DESC
                """,
                (uid,),
            ).fetchall()
            seen_pids: set[str] = set()
            allowed_ai_paper_ids: list[str] = []
            for r in paper_rows:
                pid = str(r["paper_id"])
                if pid not in seen_pids:
                    seen_pids.add(pid)
                    allowed_ai_paper_ids.append(pid)
            exam_row = self._conn.execute(
                """
                SELECT COUNT(*) AS c FROM exam_attempts
                WHERE user_id = ? AND day_key = ?
                """,
                (uid, day_key),
            ).fetchone()
            daily_exam_used = int(exam_row["c"]) if exam_row else 0
        return {
            "free_real_papers": sorted(FREE_REAL_PAPER_IDS),
            "ai_gen_used": ai_gen_used,
            "ai_gen_limit": None if is_pro else FREE_AI_GEN_LIMIT,
            "ai_gen_remaining": None if is_pro else max(0, FREE_AI_GEN_LIMIT - ai_gen_used),
            "daily_exam_used": daily_exam_used,
            "daily_exam_limit": None if is_pro else FREE_DAILY_EXAM_LIMIT,
            "daily_exam_remaining": None if is_pro else max(0, FREE_DAILY_EXAM_LIMIT - daily_exam_used),
            "daily_exam_day": day_key,
            "allowed_ai_paper_ids": allowed_ai_paper_ids,
        }

    def _email_cooldown_status(
        self,
        row: sqlite3.Row | Mapping[str, Any],
        current_ts: int,
    ) -> tuple[bool, int, int, Optional[int]]:
        """返回 (bound_at_signup, email_change_count, email_free_remaining, email_rebind_avail)。"""
        email_bound_at = _row_optional_int(row, "email_bound_at")
        email_rebound_at = _row_optional_int(row, "email_rebound_at")
        created_at = int(row["created_at"])
        try:
            keys = set(row.keys())
        except Exception:
            keys = set()
        if "email_bound_at_signup" in keys:
            bound_at_signup = bool(int(row["email_bound_at_signup"] or 0))
        else:
            bound_at_signup = bool(email_bound_at is not None and email_bound_at <= created_at)
        email_change_count = 0
        try:
            email_change_count = int(row["email_change_count"] or 0)
        except (KeyError, IndexError, TypeError, ValueError):
            email_change_count = 0
        email_free_remaining = max(0, FREE_EMAIL_CHANGES - email_change_count) if bound_at_signup else 0
        if email_bound_at is None and email_rebound_at is None:
            email_rebind_avail: Optional[int] = None
        elif email_free_remaining > 0:
            email_rebind_avail = None
        else:
            anchor = email_bound_at if email_bound_at is not None else created_at
            email_rebind_avail = compute_cycle_next_available(
                anchor, email_rebound_at, EMAIL_REBIND_COOLDOWN_SEC, current_ts
            )
        return bound_at_signup, email_change_count, email_free_remaining, email_rebind_avail

    def public_user_dict(
        self,
        row: sqlite3.Row | dict[str, Any],
        *,
        avatar_base_url: str = "",
        current_ts: Optional[int] = None,
    ) -> dict[str, Any]:
        ts = now_ts() if current_ts is None else int(current_ts)
        uid = str(row["user_id"])
        username = str(row["username"])
        email = row["email"]
        email_bound_at = int(row["email_bound_at"]) if row["email_bound_at"] else None
        last_unbound_email = ""
        try:
            last_unbound_email = str(row["last_unbound_email_lower"] or "")
        except (KeyError, IndexError):
            last_unbound_email = ""
        password_change_streak = 0
        try:
            password_change_streak = int(row["password_change_streak"] or 0)
        except (KeyError, IndexError, TypeError, ValueError):
            password_change_streak = 0
        password_changed_at = int(row["password_changed_at"]) if row["password_changed_at"] else None
        (
            bound_at_signup,
            email_change_count,
            email_free_remaining,
            email_rebind_avail,
        ) = self._email_cooldown_status(row, ts)
        password_change_avail = None
        avatar_file = row["avatar_file"]
        avatar_ver = int(row["avatar_version"] or 0)
        avatar_url = ""
        if avatar_file:
            prefix = avatar_base_url.rstrip("/")
            avatar_url = f"{prefix}/api/account/avatar/{uid}?v={avatar_ver}"
        is_pro, is_permanent, raw_exp = self.is_row_pro(row, current_ts=ts)
        if is_permanent:
            pro_status = "permanent"
            pub_exp: Optional[int] = None
        elif is_pro:
            pro_status = "active"
            pub_exp = raw_exp
        elif raw_exp is not None:
            pro_status = "expired"
            pub_exp = raw_exp
        else:
            pro_status = "free"
            pub_exp = None
        quota = self.get_user_quota_summary(uid, is_pro=is_pro, current_ts=ts)
        spark_allowed, spark_override, spark_restricted = self.resolve_builtin_spark_access(row)
        return {
            "user_id": uid,
            "username": username,
            "email": email or None,
            "email_bound_at": email_bound_at,
            "email_bound_at_signup": bound_at_signup,
            "email_rebind_available_at": email_rebind_avail,
            "email_change_count": email_change_count,
            "email_free_changes_remaining": email_free_remaining,
            "last_unbound_email": last_unbound_email or None,
            "password_changed_at": password_changed_at,
            "password_change_available_at": password_change_avail,
            "password_change_streak": password_change_streak,
            "avatar_url": avatar_url or None,
            "avatar_initial": avatar_initial(username),
            "is_pro": is_pro,
            "pro_permanent": is_permanent,
            "pro_expires_at": pub_exp,
            "pro_status": pro_status,
            "builtin_spark_enabled": spark_allowed,
            "builtin_spark_override": spark_override,
            "builtin_spark_restricted": spark_restricted,
            "banned": bool(row["banned_at"]) if "banned_at" in (row.keys() if hasattr(row, "keys") else ()) else False,
            "ban_reason": (row["ban_reason"] if "ban_reason" in (row.keys() if hasattr(row, "keys") else ()) else None),
            "quota": quota,
            "created_at": int(row["created_at"]),
        }

    def count_users(self) -> int:
        with self._lock:
            row = self._conn.execute("SELECT COUNT(*) AS c FROM users").fetchone()
            return int(row["c"]) if row else 0

    def get_user_row(self, user_id: str) -> Optional[sqlite3.Row]:
        with self._lock:
            return self._conn.execute("SELECT * FROM users WHERE user_id = ?", (str(user_id),)).fetchone()

    def find_user_by_username(self, username: str) -> Optional[sqlite3.Row]:
        clean = _USERNAME_CTRL_RE.sub("", str(username or "")).strip()
        clean = re.sub(r"\s+", " ", clean)
        if not clean:
            return None
        with self._lock:
            return self._conn.execute("SELECT * FROM users WHERE username = ?", (clean,)).fetchone()

    def find_user_by_identifier(self, identifier: str) -> Optional[sqlite3.Row]:
        ident = str(identifier or "").strip()
        if not ident:
            return None
        with self._lock:
            if _EIGHT_DIGIT_RE.match(ident):
                row = self._conn.execute("SELECT * FROM users WHERE user_id = ?", (ident,)).fetchone()
                if row:
                    return row
            if "@" in ident:
                ident_lower = ident.lower()
                row = self._conn.execute("SELECT * FROM users WHERE email_lower = ?", (ident_lower,)).fetchone()
                if row:
                    return row
                ident_canon = canonicalize_email(ident_lower)
                row = self._conn.execute("SELECT * FROM users WHERE email_canonical = ?", (ident_canon,)).fetchone()
                if row:
                    return row
            return self._conn.execute("SELECT * FROM users WHERE username = ?", (ident,)).fetchone()

    def find_user_by_email(self, email: str) -> Optional[sqlite3.Row]:
        em = str(email or "").strip().lower()
        if not em:
            return None
        canon = canonicalize_email(em)
        with self._lock:
            row = self._conn.execute("SELECT * FROM users WHERE email_lower = ?", (em,)).fetchone()
            if row:
                return row
            row = self._conn.execute("SELECT * FROM users WHERE email_canonical = ?", (canon,)).fetchone()
            if row:
                return row
            return self._conn.execute(
                "SELECT * FROM users WHERE email IS NOT NULL AND LOWER(email) = ? LIMIT 1",
                (em,),
            ).fetchone()

    def _allocate_user_id_locked(self) -> str:
        for _ in range(50):
            cand = generate_user_id_candidate()
            exists = self._conn.execute("SELECT 1 FROM users WHERE user_id = ?", (cand,)).fetchone()
            if not exists:
                return cand
        raise RuntimeError("Failed to allocate unique 8-digit user_id")

    # ---- 邮箱验证码 ----

    def create_email_code(
        self,
        *,
        email: str,
        purpose: str,
        user_id: Optional[str] = None,
        ip: str = "",
        current_ts: Optional[int] = None,
    ) -> str:
        if purpose not in ("bind_signup", "bind_account", "change_email", "unbind_email", "reset_password", "delete_account", "email_login"):
            raise AuthError("无效的验证码用途")
        if purpose in ("bind_signup", "bind_account", "change_email"):
            clean_email = validate_email(email)
        else:
            clean_email = validate_email_syntax(email)
        canon_email = canonicalize_email(clean_email)
        target_email = clean_email
        target_canon = canon_email
        ts = now_ts() if current_ts is None else int(current_ts)
        code = generate_email_code()
        with self._lock:
            if purpose == "bind_signup":
                self._check_register_churn_locked(ip=ip, clean_email=clean_email, current_ts=ts)
                if self._is_email_blacklisted_locked(clean_email):
                    raise AuthError(
                        EMAIL_BLACKLISTED_MSG,
                        status_code=403,
                        extra={"code": "email_blacklisted", "field": "email"},
                    )
                if self._conn.execute(
                    "SELECT 1 FROM users WHERE email_canonical = ? OR email_lower = ? OR (email IS NOT NULL AND LOWER(email) = ?)",
                    (canon_email, clean_email, clean_email),
                ).fetchone():
                    raise ConflictError(
                        EMAIL_ALREADY_BOUND_MSG,
                        extra={"code": "email_taken", "field": "email"},
                    )
            elif purpose in ("bind_account", "change_email"):
                if user_id:
                    self.check_email_bind_allowed(user_id, clean_email, current_ts=ts)
                else:
                    if self._is_email_blacklisted_locked(clean_email):
                        raise AuthError(
                            EMAIL_BLACKLISTED_MSG,
                            status_code=403,
                            extra={"code": "email_blacklisted", "field": "email"},
                        )
                    if self._conn.execute(
                        "SELECT 1 FROM users WHERE email_canonical = ? OR email_lower = ? OR (email IS NOT NULL AND LOWER(email) = ?)",
                        (canon_email, clean_email, clean_email),
                    ).fetchone():
                        raise ConflictError(
                            EMAIL_ALREADY_BOUND_MSG,
                            extra={"code": "email_taken", "field": "email"},
                        )
            elif purpose == "unbind_email":
                if not user_id:
                    raise UnauthorizedError()
                user = self._conn.execute(
                    "SELECT * FROM users WHERE user_id = ?", (str(user_id),)
                ).fetchone()
                if not user:
                    raise UnauthorizedError()
                bound_email = str(user["email_lower"] or "").strip()
                if not bound_email:
                    raise AuthError("当前账号尚未绑定邮箱")
                bound_canon = canonicalize_email(bound_email)
                if bound_email != clean_email and bound_canon != canon_email:
                    raise AuthError("邮箱与当前账号绑定邮箱不一致")
                target_email = bound_email
                target_canon = bound_canon
            elif purpose in ("email_login", "reset_password"):
                found = self._conn.execute(
                    "SELECT * FROM users WHERE email_lower = ? OR email_canonical = ? "
                    "ORDER BY CASE WHEN email_lower = ? THEN 0 ELSE 1 END LIMIT 1",
                    (clean_email, canon_email, clean_email),
                ).fetchone()
                if not found:
                    if purpose == "email_login":
                        raise AuthError("该邮箱未绑定任何账号", status_code=404)
                else:
                    self._ensure_not_banned_locked(found)
                    target_email = str(found["email_lower"] or clean_email).strip().lower()
                    target_canon = str(found["email_canonical"] or canonicalize_email(target_email))
            elif purpose == "delete_account":
                if not user_id:
                    raise UnauthorizedError()
                user = self._conn.execute(
                    "SELECT * FROM users WHERE user_id = ?", (str(user_id),)
                ).fetchone()
                if not user:
                    raise UnauthorizedError()
                bound_email = str(user["email_lower"] or "").strip()
                if not bound_email:
                    raise AuthError("当前账号未绑定邮箱，无需发送邮箱验证码")
                bound_canon = canonicalize_email(bound_email)
                if bound_email != clean_email and bound_canon != canon_email:
                    raise AuthError("邮箱与当前账号绑定邮箱不一致")
                target_email = bound_email
                target_canon = bound_canon
            code_h = hash_email_code(target_email, purpose, code, self.secret)
            # 作废同一归一邮箱同用途的旧未使用验证码
            self._conn.execute(
                "UPDATE email_codes SET consumed_at = ? "
                "WHERE (email_canonical = ? OR email_lower = ?) AND purpose = ? AND consumed_at IS NULL",
                (ts, target_canon, target_email, purpose),
            )
            self._conn.execute(
                """
                INSERT INTO email_codes (purpose, user_id, email, email_lower, email_canonical, code_hash, attempts, created_at, expires_at)
                VALUES (?, ?, ?, ?, ?, ?, 0, ?, ?)
                """,
                (purpose, user_id, target_email, target_email, target_canon, code_h, ts, ts + EMAIL_CODE_TTL_SEC),
            )
            self._conn.commit()
        return code

    def _consume_email_code_locked(
        self,
        *,
        email_lower: str,
        purpose: str,
        code: str,
        user_id: Optional[str],
        current_ts: int,
    ) -> None:
        clean_code = validate_otp_code(code)
        row = self._conn.execute(
            """
            SELECT * FROM email_codes
            WHERE email_lower = ? AND purpose = ? AND consumed_at IS NULL
            ORDER BY id DESC LIMIT 1
            """,
            (email_lower, purpose),
        ).fetchone()
        if not row:
            raise AuthError("请先获取邮箱验证码")
        if user_id and row["user_id"] and row["user_id"] != user_id:
            raise AuthError("验证码与当前账号不匹配")
        if int(row["expires_at"]) < current_ts:
            self._conn.execute("UPDATE email_codes SET consumed_at = ? WHERE id = ?", (current_ts, row["id"]))
            self._conn.commit()
            raise AuthError("验证码已过期，请重新发送")
        attempts = int(row["attempts"])
        if attempts >= MAX_CODE_ATTEMPTS:
            self._conn.execute("UPDATE email_codes SET consumed_at = ? WHERE id = ?", (current_ts, row["id"]))
            self._conn.commit()
            raise AuthError("验证码错误次数过多，请重新发送")
        expected = hash_email_code(email_lower, purpose, clean_code, self.secret)
        if not hmac.compare_digest(expected, str(row["code_hash"])):
            self._conn.execute("UPDATE email_codes SET attempts = attempts + 1 WHERE id = ?", (row["id"],))
            self._conn.commit()
            raise AuthError("验证码不正确")
        self._conn.execute("UPDATE email_codes SET consumed_at = ? WHERE id = ?", (current_ts, row["id"]))

    # ---- 注册 / 登录 / 会话 ----

    def _check_register_conflicts_locked(self, clean_name: str, clean_email: Optional[str]) -> None:
        if clean_email and self._is_email_blacklisted_locked(clean_email):
            raise AuthError(
                EMAIL_BLACKLISTED_MSG,
                status_code=403,
                extra={"code": "email_blacklisted", "field": "email"},
            )
        username_taken = (
            self._conn.execute(
                "SELECT 1 FROM users WHERE username_lower = ?",
                (clean_name.lower(),),
            ).fetchone()
            is not None
        )
        canon_email = canonicalize_email(clean_email) if clean_email else None
        email_taken = bool(
            clean_email
            and self._conn.execute(
                "SELECT 1 FROM users WHERE email_canonical = ? OR email_lower = ?",
                (canon_email, clean_email),
            ).fetchone()
            is not None
        )
        if username_taken and email_taken:
            raise ConflictError(
                USERNAME_AND_EMAIL_TAKEN_MSG,
                extra={"code": "username_and_email_taken", "fields": ["username", "email"]},
            )
        if username_taken:
            raise ConflictError(
                USERNAME_ALREADY_TAKEN_MSG,
                extra={"code": "username_taken", "field": "username"},
            )
        if email_taken:
            raise ConflictError(
                EMAIL_ALREADY_BOUND_MSG,
                extra={"code": "email_taken", "field": "email"},
            )

    def _ensure_user_invite_codes_locked(
        self,
        user_id: str,
        *,
        count: int = INVITE_CODE_COUNT_DEFAULT,
        current_ts: Optional[int] = None,
    ) -> list[str]:
        ts = now_ts() if current_ts is None else int(current_ts)
        uid = str(user_id)
        existing_rows = self._conn.execute(
            "SELECT code, used_by FROM invite_codes WHERE owner_user_id = ? ORDER BY created_at ASC, code ASC",
            (uid,),
        ).fetchall()
        if existing_rows:
            # 每位用户仅保留唯一一个专属邀请码，清理历史多余未使用码
            primary_code = str(existing_rows[0]["code"])
            if len(existing_rows) > 1:
                self._conn.execute(
                    "DELETE FROM invite_codes WHERE owner_user_id = ? AND code != ? AND used_by IS NULL",
                    (uid, primary_code),
                )
            return []
        need = max(1, int(count))
        created: list[str] = []
        for _ in range(need):
            for _attempt in range(16):
                code = generate_invite_code()
                try:
                    self._conn.execute(
                        "INSERT INTO invite_codes (code, owner_user_id, created_at) VALUES (?, ?, ?)",
                        (code, uid, ts),
                    )
                    created.append(code)
                    break
                except sqlite3.IntegrityError:
                    continue
        return created

    def ensure_user_invite_codes(
        self,
        user_id: str,
        *,
        count: int = INVITE_CODE_COUNT_DEFAULT,
        current_ts: Optional[int] = None,
    ) -> list[str]:
        with self._lock:
            row = self._conn.execute("SELECT email_lower FROM users WHERE user_id = ?", (str(user_id),)).fetchone()
            if not row or not row["email_lower"]:
                return []
            created = self._ensure_user_invite_codes_locked(str(user_id), count=count, current_ts=current_ts)
            self._conn.commit()
            return created

    def _grant_pro_days_locked(self, user_id: str, days: int, ts: int) -> Optional[int]:
        row = self._conn.execute(
            "SELECT pro_permanent, pro_expires_at FROM users WHERE user_id = ?", (str(user_id),)
        ).fetchone()
        if not row:
            return None
        if int(row["pro_permanent"] or 0) == 1:
            return None
        raw_exp = int(row["pro_expires_at"]) if row["pro_expires_at"] is not None else 0
        base_ts = max(int(ts), raw_exp)
        new_exp = base_ts + int(days) * 86400
        self._conn.execute(
            "UPDATE users SET pro_expires_at = ?, updated_at = ? WHERE user_id = ?",
            (new_exp, int(ts), str(user_id)),
        )
        return new_exp

    def list_user_invite_codes(self, user_id: str) -> dict[str, Any]:
        uid = str(user_id)
        with self._lock:
            user = self._conn.execute(
                "SELECT email_lower, invite_code_used FROM users WHERE user_id = ?", (uid,)
            ).fetchone()
            if not user:
                raise UnauthorizedError()
            email_bound = bool(user["email_lower"])
            if not email_bound:
                return {
                    "email_bound": False,
                    "invite_code": "",
                    "codes": [],
                    "invited_count": 0,
                    "max_uses": MAX_INVITE_CODE_USES,
                    "remaining_uses": 0,
                    "can_apply_invite": False,
                    "invite_code_used": "",
                }
            self._ensure_user_invite_codes_locked(uid)
            self._conn.commit()
            primary = self._conn.execute(
                """
                SELECT ic.code, ic.created_at, ic.used_by, ic.used_at, u.username AS used_by_username
                FROM invite_codes ic
                LEFT JOIN users u ON u.user_id = ic.used_by
                WHERE ic.owner_user_id = ?
                ORDER BY ic.created_at ASC, ic.code ASC
                LIMIT 1
                """,
                (uid,),
            ).fetchone()
            invite_code_used = str(user["invite_code_used"] or "").strip()
            used_red = self._conn.execute(
                "SELECT code FROM invite_redemptions WHERE invitee_user_id = ?", (uid,)
            ).fetchone()
            can_apply = not bool(invite_code_used) and used_red is None
            if not primary:
                return {
                    "email_bound": True,
                    "invite_code": "",
                    "codes": [],
                    "invited_count": 0,
                    "max_uses": MAX_INVITE_CODE_USES,
                    "remaining_uses": MAX_INVITE_CODE_USES,
                    "can_apply_invite": can_apply,
                    "invite_code_used": invite_code_used,
                }
            p_code = str(primary["code"])
            cnt_row = self._conn.execute(
                "SELECT COUNT(*) AS c FROM invite_redemptions WHERE code = ?",
                (p_code,),
            ).fetchone()
            invited_count = int(cnt_row["c"]) if cnt_row else 0
            remaining_uses = max(0, MAX_INVITE_CODE_USES - invited_count)
            entry = {
                "code": p_code,
                "created_at": int(primary["created_at"]),
                "used": invited_count >= MAX_INVITE_CODE_USES,
                "used_count": invited_count,
                "max_uses": MAX_INVITE_CODE_USES,
                "remaining_uses": remaining_uses,
                "used_by": str(primary["used_by"]) if primary["used_by"] else None,
                "used_by_username": str(primary["used_by_username"]) if primary["used_by_username"] else None,
                "used_at": int(primary["used_at"]) if primary["used_at"] is not None else None,
            }
            return {
                "email_bound": True,
                "invite_code": p_code,
                "codes": [entry],
                "invited_count": invited_count,
                "max_uses": MAX_INVITE_CODE_USES,
                "remaining_uses": remaining_uses,
                "can_apply_invite": can_apply,
                "invite_code_used": invite_code_used,
            }

    def _issue_invite_reward_vouchers_locked(
        self,
        *,
        redemption_id: int,
        invite_code: str,
        inviter_uid: str,
        invitee_uid: str,
        current_ts: int,
    ) -> Optional[dict[str, Any]]:
        red_row = self._conn.execute(
            "SELECT id, reward_issued_at FROM invite_redemptions WHERE id = ?",
            (int(redemption_id),),
        ).fetchone()
        if not red_row or red_row["reward_issued_at"] is not None:
            return None
        reciprocal_reward = self._conn.execute(
            """
            SELECT 1 FROM invite_redemptions
            WHERE inviter_user_id = ? AND invitee_user_id = ?
              AND reward_issued_at IS NOT NULL
            LIMIT 1
            """,
            (str(invitee_uid), str(inviter_uid)),
        ).fetchone()
        if reciprocal_reward is not None:
            return None
        inviter = self._conn.execute(
            "SELECT user_id, username, email, email_lower, banned_at FROM users WHERE user_id = ?",
            (str(inviter_uid),),
        ).fetchone()
        invitee = self._conn.execute(
            "SELECT user_id, username, email, email_lower, banned_at FROM users WHERE user_id = ?",
            (str(invitee_uid),),
        ).fetchone()
        if (
            not inviter
            or not invitee
            or not inviter["email_lower"]
            or not invitee["email_lower"]
            or inviter["banned_at"] is not None
            or invitee["banned_at"] is not None
        ):
            return None
        inviter_v = self._create_redeem_code_locked(
            duration_days=INVITE_REWARD_DAYS,
            note=f"invite-reward:inviter:{invite_code}:{inviter_uid}->{invitee_uid}",
            current_ts=current_ts,
        )
        invitee_v = self._create_redeem_code_locked(
            duration_days=INVITE_REWARD_DAYS,
            note=f"invite-reward:invitee:{invite_code}:{inviter_uid}->{invitee_uid}",
            current_ts=current_ts,
        )
        cur = self._conn.execute(
            """
            UPDATE invite_redemptions
            SET reward_days = ?,
                reward_issued_at = ?,
                inviter_voucher_hash = ?,
                inviter_voucher_hint = ?,
                invitee_voucher_hash = ?,
                invitee_voucher_hint = ?
            WHERE id = ? AND reward_issued_at IS NULL
            """,
            (
                INVITE_REWARD_DAYS,
                int(current_ts),
                inviter_v["code_hash"],
                inviter_v["code_hint"],
                invitee_v["code_hash"],
                invitee_v["code_hint"],
                int(redemption_id),
            ),
        )
        if cur.rowcount != 1:
            return None
        return {
            "redemption_id": int(redemption_id),
            "invite_code": invite_code,
            "reward_days": INVITE_REWARD_DAYS,
            "issued_at": int(current_ts),
            "inviter": {
                "user_id": str(inviter["user_id"]),
                "username": str(inviter["username"]),
                "email": str(inviter["email"] or inviter["email_lower"]),
                "voucher_code": inviter_v["code"],
                "voucher_hint": inviter_v["code_hint"],
                "voucher_hash": inviter_v["code_hash"],
            },
            "invitee": {
                "user_id": str(invitee["user_id"]),
                "username": str(invitee["username"]),
                "email": str(invitee["email"] or invitee["email_lower"]),
                "voucher_code": invitee_v["code"],
                "voucher_hint": invitee_v["code_hint"],
                "voucher_hash": invitee_v["code_hash"],
            },
        }

    def _issue_pending_invite_rewards_for_user_locked(
        self,
        user_id: str,
        current_ts: int,
    ) -> list[dict[str, Any]]:
        uid = str(user_id)
        pending = self._conn.execute(
            """
            SELECT id, code, inviter_user_id, invitee_user_id
            FROM invite_redemptions
            WHERE (inviter_user_id = ? OR invitee_user_id = ?)
              AND reward_issued_at IS NULL
            ORDER BY id ASC
            """,
            (uid, uid),
        ).fetchall()
        bundles: list[dict[str, Any]] = []
        for row in pending:
            bundle = self._issue_invite_reward_vouchers_locked(
                redemption_id=int(row["id"]),
                invite_code=str(row["code"]),
                inviter_uid=str(row["inviter_user_id"]),
                invitee_uid=str(row["invitee_user_id"]),
                current_ts=current_ts,
            )
            if bundle is not None:
                bundles.append(bundle)
        return bundles

    def mark_invite_reward_email_sent(
        self,
        *,
        redemption_id: int,
        role: str,
        current_ts: Optional[int] = None,
    ) -> None:
        ts = now_ts() if current_ts is None else int(current_ts)
        col = "invitee_email_sent_at" if (role or "").strip().lower() == "invitee" else "inviter_email_sent_at"
        with self._lock:
            self._conn.execute(
                f"UPDATE invite_redemptions SET {col} = ? WHERE id = ?",
                (ts, int(redemption_id)),
            )
            self._conn.commit()

    def apply_invite_code(
        self,
        *,
        user_id: str,
        code: str,
        current_ts: Optional[int] = None,
    ) -> dict[str, Any]:
        ts = now_ts() if current_ts is None else int(current_ts)
        uid = str(user_id)
        clean_invite = normalize_invite_code(code)
        if not clean_invite:
            raise AuthError("请输入有效的邀请码", status_code=400, extra={"code": "invalid_invite_code"})
        with self._lock:
            user = self._conn.execute("SELECT * FROM users WHERE user_id = ?", (uid,)).fetchone()
            if not user:
                raise UnauthorizedError()
            self._ensure_not_banned_locked(user)
            if not user["email_lower"]:
                raise AuthError("请先绑定邮箱后再使用邀请码", status_code=400, extra={"code": "email_required"})
            already_used = str(user["invite_code_used"] or "").strip()
            existing_red = self._conn.execute(
                "SELECT code FROM invite_redemptions WHERE invitee_user_id = ?", (uid,)
            ).fetchone()
            if already_used or existing_red is not None:
                raise ConflictError("当前账号已使用过邀请码", extra={"code": "invite_already_used"})
            inv_row = self._conn.execute(
                "SELECT code, owner_user_id FROM invite_codes WHERE code = ?",
                (clean_invite,),
            ).fetchone()
            if not inv_row:
                raise AuthError("邀请码无效或不存在", status_code=400, extra={"code": "invalid_invite_code"})
            inviter_uid = str(inv_row["owner_user_id"])
            if inviter_uid == uid:
                raise AuthError("不能使用自己的邀请码", status_code=400, extra={"code": "self_invite"})
            inviter = self._conn.execute("SELECT * FROM users WHERE user_id = ?", (inviter_uid,)).fetchone()
            if not inviter or not inviter["email_lower"] or inviter["banned_at"] is not None:
                raise AuthError("邀请码当前不可用", status_code=400, extra={"code": "invite_unavailable"})
            reciprocal = self._conn.execute(
                """
                SELECT 1 FROM invite_redemptions
                WHERE inviter_user_id = ? AND invitee_user_id = ?
                LIMIT 1
                """,
                (uid, inviter_uid),
            ).fetchone()
            if reciprocal is None and str(inviter["invited_by"] or "").strip() == uid:
                reciprocal = (1,)
            if reciprocal is not None:
                raise AuthError(
                    "对方已使用过你的邀请码，不能互相填写邀请码",
                    status_code=400,
                    extra={"code": "mutual_invite_forbidden"},
                )
            cnt_row = self._conn.execute(
                "SELECT COUNT(*) AS c FROM invite_redemptions WHERE code = ?", (clean_invite,)
            ).fetchone()
            used_count = int(cnt_row["c"]) if cnt_row else 0
            if used_count >= MAX_INVITE_CODE_USES:
                raise AuthError(
                    f"该邀请码已达 {MAX_INVITE_CODE_USES} 次使用上限",
                    status_code=400,
                    extra={"code": "invite_limit_reached"},
                )
            cur = self._conn.execute(
                """
                INSERT INTO invite_redemptions (code, inviter_user_id, invitee_user_id, created_at)
                VALUES (?, ?, ?, ?)
                """,
                (clean_invite, inviter_uid, uid, ts),
            )
            redemption_id = int(cur.lastrowid)
            self._conn.execute(
                "UPDATE invite_codes SET used_by = COALESCE(used_by, ?), used_at = COALESCE(used_at, ?) WHERE code = ?",
                (uid, ts, clean_invite),
            )
            self._conn.execute(
                "UPDATE users SET invited_by = ?, invite_code_used = ?, updated_at = ? WHERE user_id = ?",
                (inviter_uid, clean_invite, ts, uid),
            )
            reward_bundle = self._issue_invite_reward_vouchers_locked(
                redemption_id=redemption_id,
                invite_code=clean_invite,
                inviter_uid=inviter_uid,
                invitee_uid=uid,
                current_ts=ts,
            )
            self._conn.commit()
            inviter_after = self._conn.execute("SELECT * FROM users WHERE user_id = ?", (inviter_uid,)).fetchone()
            invitee_after = self._conn.execute("SELECT * FROM users WHERE user_id = ?", (uid,)).fetchone()
            assert inviter_after is not None and invitee_after is not None
            return {
                "code": clean_invite,
                "reward_days": INVITE_REWARD_DAYS,
                "reward_mode": "email_voucher",
                "inviter_row": inviter_after,
                "invitee_row": invitee_after,
                "reward_bundle": reward_bundle,
                "inviter_voucher_code": reward_bundle["inviter"]["voucher_code"] if reward_bundle else "",
                "invitee_voucher_code": reward_bundle["invitee"]["voucher_code"] if reward_bundle else "",
            }

    def register_user(
        self,
        *,
        username: str,
        password: str,
        email: Optional[str] = None,
        email_code: Optional[str] = None,
        invite_code: Optional[str] = None,
        ip: str = "",
        current_ts: Optional[int] = None,
        out_rewards: Optional[list[dict[str, Any]]] = None,
    ) -> sqlite3.Row:
        clean_name = validate_username(username)
        clean_pw = validate_password(password)
        ts = now_ts() if current_ts is None else int(current_ts)
        clean_email: Optional[str] = None
        canon_email: Optional[str] = None
        clean_code: Optional[str] = None
        clean_invite = normalize_invite_code(invite_code) if invite_code and str(invite_code).strip() else ""
        if email and str(email).strip():
            clean_email = self.validate_email_for_policy(email)
            canon_email = canonicalize_email(clean_email)
            if not email_code or not str(email_code).strip():
                raise AuthError("请输入邮箱收到的 6 位验证码")
            clean_code = validate_otp_code(email_code)
        # 在执行高开销密码哈希前先检查恶意注册循环与唯一性冲突，避免 1C1G VPS 浪费内存/CPU
        with self._lock:
            self._check_register_churn_locked(ip=ip, clean_email=clean_email, current_ts=ts)
            self._check_register_conflicts_locked(clean_name, clean_email)
            if clean_invite:
                if not clean_email:
                    raise AuthError(
                        "请先绑定邮箱后再使用邀请码",
                        status_code=400,
                        extra={"code": "email_required", "field": "invite_code"},
                    )
                inv_row = self._conn.execute(
                    "SELECT code, owner_user_id, used_by FROM invite_codes WHERE code = ?",
                    (clean_invite,),
                ).fetchone()
                if not inv_row:
                    raise AuthError("邀请码无效或不存在", status_code=400, extra={"code": "invalid_invite_code", "field": "invite_code"})
                inviter_check = self._conn.execute(
                    "SELECT email_lower, banned_at FROM users WHERE user_id = ?",
                    (str(inv_row["owner_user_id"]),),
                ).fetchone()
                if not inviter_check or not inviter_check["email_lower"] or inviter_check["banned_at"] is not None:
                    raise AuthError(
                        "邀请码当前不可用",
                        status_code=400,
                        extra={"code": "invite_unavailable", "field": "invite_code"},
                    )
                cnt_row = self._conn.execute(
                    "SELECT COUNT(*) AS c FROM invite_redemptions WHERE code = ?",
                    (clean_invite,),
                ).fetchone()
                if int(cnt_row["c"] if cnt_row else 0) >= MAX_INVITE_CODE_USES:
                    raise AuthError(
                        f"该邀请码已达 {MAX_INVITE_CODE_USES} 次使用上限",
                        status_code=400,
                        extra={"code": "invite_limit_reached", "field": "invite_code"},
                    )
        pw_hash = hash_password(clean_pw)
        with self._lock:
            self._check_register_churn_locked(ip=ip, clean_email=clean_email, current_ts=ts)
            self._check_register_conflicts_locked(clean_name, clean_email)
            inviter_uid: Optional[str] = None
            if clean_invite:
                if not clean_email:
                    raise AuthError(
                        "请先绑定邮箱后再使用邀请码",
                        status_code=400,
                        extra={"code": "email_required", "field": "invite_code"},
                    )
                inv_row = self._conn.execute(
                    "SELECT code, owner_user_id, used_by FROM invite_codes WHERE code = ?",
                    (clean_invite,),
                ).fetchone()
                if not inv_row:
                    raise AuthError("邀请码无效或不存在", status_code=400, extra={"code": "invalid_invite_code", "field": "invite_code"})
                inviter_uid = str(inv_row["owner_user_id"])
                inviter_check = self._conn.execute(
                    "SELECT email_lower, banned_at FROM users WHERE user_id = ?",
                    (inviter_uid,),
                ).fetchone()
                if not inviter_check or not inviter_check["email_lower"] or inviter_check["banned_at"] is not None:
                    raise AuthError(
                        "邀请码当前不可用",
                        status_code=400,
                        extra={"code": "invite_unavailable", "field": "invite_code"},
                    )
                cnt_row = self._conn.execute(
                    "SELECT COUNT(*) AS c FROM invite_redemptions WHERE code = ?",
                    (clean_invite,),
                ).fetchone()
                if int(cnt_row["c"] if cnt_row else 0) >= MAX_INVITE_CODE_USES:
                    raise AuthError(
                        f"该邀请码已达 {MAX_INVITE_CODE_USES} 次使用上限",
                        status_code=400,
                        extra={"code": "invite_limit_reached", "field": "invite_code"},
                    )
            if clean_email:
                self._consume_email_code_locked(
                    email_lower=clean_email,
                    purpose="bind_signup",
                    code=str(clean_code),
                    user_id=None,
                    current_ts=ts,
                )
            user_id = self._allocate_user_id_locked()
            pro_perm = 1 if clean_name in PERMANENT_PRO_USERNAMES else 0
            reward_bundle: Optional[dict[str, Any]] = None
            try:
                raw_reg_ip = (ip or "").strip() or None
                self._conn.execute(
                    """
                    INSERT INTO users (
                        user_id, username, username_lower, password_hash,
                        email, email_lower, email_canonical, email_bound_at, email_bound_at_signup, password_changed_at,
                        avatar_file, avatar_version, pro_permanent, pro_expires_at,
                        invited_by, invite_code_used, register_ip,
                        created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, NULL, NULL, 0, ?, NULL, ?, ?, ?, ?, ?)
                    """,
                    (
                        user_id,
                        clean_name,
                        clean_name.lower(),
                        pw_hash,
                        clean_email,
                        clean_email,
                        canon_email,
                        ts if clean_email else None,
                        1 if clean_email else 0,
                        pro_perm,
                        inviter_uid,
                        clean_invite or None,
                        raw_reg_ip,
                        ts,
                        ts,
                    ),
                )
                if raw_reg_ip:
                    self._conn.execute(
                        """
                        INSERT INTO user_ip_history (user_id, ip, event_type, created_at)
                        VALUES (?, ?, 'register', ?)
                        """,
                        (user_id, raw_reg_ip[:128], ts),
                    )
                if clean_invite and inviter_uid and clean_email:
                    self._conn.execute(
                        "UPDATE invite_codes SET used_by = COALESCE(used_by, ?), used_at = COALESCE(used_at, ?) WHERE code = ?",
                        (user_id, ts, clean_invite),
                    )
                    cur = self._conn.execute(
                        """
                        INSERT INTO invite_redemptions (code, inviter_user_id, invitee_user_id, created_at)
                        VALUES (?, ?, ?, ?)
                        """,
                        (clean_invite, inviter_uid, user_id, ts),
                    )
                    redemption_id = int(cur.lastrowid)
                    reward_bundle = self._issue_invite_reward_vouchers_locked(
                        redemption_id=redemption_id,
                        invite_code=clean_invite,
                        inviter_uid=inviter_uid,
                        invitee_uid=user_id,
                        current_ts=ts,
                    )
                if clean_email:
                    self._conn.execute(
                        """
                        UPDATE users SET last_unbound_email_lower = ?, last_unbound_email_canonical = ? WHERE user_id = ?
                        """,
                        (clean_email, canon_email, user_id),
                    )
                if clean_email:
                    self._conn.execute(
                        """
                        UPDATE email_codes SET consumed_at = ?
                        WHERE (email_canonical = ? OR email_lower = ?)
                          AND purpose IN ('bind_signup', 'bind_account', 'change_email')
                          AND consumed_at IS NULL
                        """,
                        (ts, canon_email, clean_email),
                    )
                    self._ensure_user_invite_codes_locked(user_id, current_ts=ts)
                reg_iph = hash_ip(ip, self.secret) if _is_auto_blacklistable_ip(ip) else ""
                reg_masked = mask_ip_for_log(ip) if reg_iph else ""
                self._record_lifecycle_event_locked(
                    event_type="register",
                    user_id=user_id,
                    ip_hash=reg_iph,
                    ip_masked=reg_masked,
                    email_lower=clean_email or "",
                    email_canonical=canon_email or "",
                    current_ts=ts,
                )
                self._conn.commit()
            except sqlite3.IntegrityError as exc:
                self._conn.rollback()
                self._check_register_conflicts_locked(clean_name, clean_email)
                msg = str(exc).lower()
                if "email" in msg:
                    raise ConflictError(EMAIL_ALREADY_BOUND_MSG, extra={"code": "email_taken", "field": "email"})
                if "username" in msg:
                    raise ConflictError(USERNAME_ALREADY_TAKEN_MSG, extra={"code": "username_taken", "field": "username"})
                raise ConflictError("用户名或邮箱已被占用，请更换后重试", extra={"code": "conflict"})
            if reward_bundle is not None and out_rewards is not None:
                out_rewards.append(reward_bundle)
            row = self._conn.execute("SELECT * FROM users WHERE user_id = ?", (user_id,)).fetchone()
            assert row is not None
            return row

    def create_session(
        self,
        user_id: str,
        *,
        revoke_token: Optional[str] = None,
        ip_hash: str = "",
        ua: str = "",
        ttl_sec: int = SESSION_DEFAULT_TTL_SEC,
        current_ts: Optional[int] = None,
    ) -> str:
        """创建会话：保留多端最近活跃会话（最多 10 个），更新软件/网页不互相踢下线。"""
        ts = now_ts() if current_ts is None else int(current_ts)
        token = secrets.token_urlsafe(32)
        tok_h = hash_token(token)
        with self._lock:
            self._conn.execute(
                "DELETE FROM sessions WHERE expires_at <= ? OR (revoked_at IS NOT NULL AND revoked_at <= ?)",
                (ts, ts - SESSION_REVOKED_RETENTION_SEC),
            )
            if revoke_token:
                self._conn.execute("DELETE FROM sessions WHERE token_hash = ?", (hash_token(revoke_token),))
            existing_rows = self._conn.execute(
                "SELECT token_hash FROM sessions WHERE user_id = ? AND revoked_at IS NULL ORDER BY created_at DESC",
                (str(user_id),),
            ).fetchall()
            if len(existing_rows) >= SESSION_MAX_PER_USER:
                for old_row in existing_rows[SESSION_MAX_PER_USER - 1 :]:
                    self._conn.execute(
                        "DELETE FROM sessions WHERE token_hash = ?",
                        (str(old_row["token_hash"]),),
                    )
            self._conn.execute(
                """
                INSERT INTO sessions (token_hash, user_id, created_at, expires_at, ip_hash, ua)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (tok_h, str(user_id), ts, ts + ttl_sec, ip_hash[:24], (ua or "")[:160]),
            )
            self._conn.commit()
        return token

    def refresh_session_if_needed(
        self,
        token: Optional[str],
        *,
        ttl_sec: int = SESSION_DEFAULT_TTL_SEC,
        current_ts: Optional[int] = None,
    ) -> bool:
        """滑动续期：剩余有效期不足总时长 2/3 时自动延长至 full ttl_sec。"""
        if not token:
            return False
        ts = now_ts() if current_ts is None else int(current_ts)
        tok_h = hash_token(token)
        threshold = ts + int(ttl_sec * 2 / 3)
        with self._lock:
            cur = self._conn.execute(
                "SELECT expires_at FROM sessions WHERE token_hash = ? AND revoked_at IS NULL AND expires_at > ?",
                (tok_h, ts),
            ).fetchone()
            if not cur:
                return False
            if int(cur["expires_at"]) < threshold:
                self._conn.execute(
                    "UPDATE sessions SET expires_at = ? WHERE token_hash = ?",
                    (ts + ttl_sec, tok_h),
                )
                self._conn.commit()
                return True
        return False

    def revoke_session(self, token: Optional[str]) -> None:
        if not token:
            return
        with self._lock:
            self._conn.execute("DELETE FROM sessions WHERE token_hash = ?", (hash_token(token),))
            self._conn.commit()

    def revoke_user_sessions(
        self,
        user_id: str,
        *,
        reason: Optional[str] = None,
        exclude_token: Optional[str] = None,
        current_ts: Optional[int] = None,
    ) -> int:
        ts = now_ts() if current_ts is None else int(current_ts)
        excl_h = hash_token(exclude_token) if exclude_token else None
        with self._lock:
            if reason is not None:
                if excl_h:
                    cur = self._conn.execute(
                        """
                        UPDATE sessions
                        SET revoked_at = ?, revoked_reason = ?
                        WHERE user_id = ? AND revoked_at IS NULL AND token_hash != ?
                        """,
                        (ts, str(reason), str(user_id), excl_h),
                    )
                else:
                    cur = self._conn.execute(
                        """
                        UPDATE sessions
                        SET revoked_at = ?, revoked_reason = ?
                        WHERE user_id = ? AND revoked_at IS NULL
                        """,
                        (ts, str(reason), str(user_id)),
                    )
            else:
                if excl_h:
                    cur = self._conn.execute(
                        "DELETE FROM sessions WHERE user_id = ? AND token_hash != ?",
                        (str(user_id), excl_h),
                    )
                else:
                    cur = self._conn.execute(
                        "DELETE FROM sessions WHERE user_id = ?",
                        (str(user_id),),
                    )
            self._conn.commit()
            return int(cur.rowcount or 0)

    def get_session_revocation_detail(
        self,
        token: Optional[str],
        *,
        current_ts: Optional[int] = None,
    ) -> Optional[dict[str, Any]]:
        if not token:
            return None
        _ = current_ts
        tok_h = hash_token(token)
        with self._lock:
            row = self._conn.execute(
                """
                SELECT s.revoked_at, s.revoked_reason, s.created_at, s.expires_at,
                       u.user_id, u.password_changed_at, u.banned_at, u.ban_reason
                FROM sessions s
                LEFT JOIN users u ON u.user_id = s.user_id
                WHERE s.token_hash = ?
                """,
                (tok_h,),
            ).fetchone()
            if not row:
                return None
            if row["banned_at"] is not None or str(row["revoked_reason"] or "") == SESSION_REVOKED_REASON_BANNED:
                return {
                    "reason": SESSION_REVOKED_REASON_BANNED,
                    "user_id": str(row["user_id"] or ""),
                    "ban_reason": str(row["ban_reason"] or ""),
                }
            if row["revoked_at"] is not None:
                return {
                    "reason": str(row["revoked_reason"] or "revoked"),
                    "user_id": str(row["user_id"] or ""),
                    "ban_reason": "",
                }
            pw_changed = row["password_changed_at"]
            if pw_changed is not None and int(row["created_at"]) < int(pw_changed):
                return {
                    "reason": SESSION_REVOKED_REASON_PASSWORD_RESET,
                    "user_id": str(row["user_id"] or ""),
                    "ban_reason": "",
                }
            return None

    def get_session_revocation(
        self,
        token: Optional[str],
        *,
        current_ts: Optional[int] = None,
    ) -> Optional[str]:
        detail = self.get_session_revocation_detail(token, current_ts=current_ts)
        return str(detail["reason"]) if detail else None

    def get_user_by_session(self, token: Optional[str], *, current_ts: Optional[int] = None) -> Optional[sqlite3.Row]:
        if not token:
            return None
        ts = now_ts() if current_ts is None else int(current_ts)
        tok_h = hash_token(token)
        with self._lock:
            row = self._conn.execute(
                """
                SELECT u.* FROM sessions s
                JOIN users u ON u.user_id = s.user_id
                WHERE s.token_hash = ?
                  AND s.revoked_at IS NULL
                  AND s.expires_at > ?
                  AND u.banned_at IS NULL
                  AND (u.password_changed_at IS NULL OR s.created_at >= u.password_changed_at)
                """,
                (tok_h, ts),
            ).fetchone()
            return row

    def verify_login(self, identifier: str, password: str) -> sqlite3.Row:
        row = self.find_user_by_identifier(identifier)
        if not row or not verify_password(password, str(row["password_hash"])):
            raise UnauthorizedError("用户名/ID/邮箱或密码错误")
        if row["banned_at"] is not None:
            uid = str(row["user_id"])
            reason = str(row["ban_reason"] or "")
            raise AuthError(
                format_account_banned_message(uid, reason),
                status_code=403,
                extra={
                    "code": "account_banned",
                    "user_id": uid,
                    "ban_reason": reason,
                    "appeal_email": SUPPORT_APPEAL_EMAIL,
                },
            )
        return row

    def verify_email_code_login(
        self,
        *,
        email: str,
        code: str,
        current_ts: Optional[int] = None,
    ) -> sqlite3.Row:
        ts = now_ts() if current_ts is None else int(current_ts)
        clean_email = validate_email_syntax(email)
        canon_email = canonicalize_email(clean_email)
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM users WHERE email_lower = ? OR email_canonical = ? "
                "ORDER BY CASE WHEN email_lower = ? THEN 0 ELSE 1 END LIMIT 1",
                (clean_email, canon_email, clean_email),
            ).fetchone()
            if not row:
                raise AuthError("该邮箱未绑定任何账号", status_code=404)
            if row["banned_at"] is not None:
                uid = str(row["user_id"])
                reason = str(row["ban_reason"] or "")
                raise AuthError(
                    format_account_banned_message(uid, reason),
                    status_code=403,
                    extra={
                        "code": "account_banned",
                        "user_id": uid,
                        "ban_reason": reason,
                        "appeal_email": SUPPORT_APPEAL_EMAIL,
                    },
                )
            bound_email = str(row["email_lower"] or clean_email).strip().lower()
            self._consume_email_code_locked(
                email_lower=bound_email,
                purpose="email_login",
                code=code,
                user_id=str(row["user_id"]),
                current_ts=ts,
            )
            self._conn.commit()
            return row

    # ---- 邮箱绑定 / 换绑（注册自带 1 次换绑/重绑机会；注册后绑定直接进入 15 天冷却期；后端可重置）----

    def _ensure_not_banned_locked(self, user: sqlite3.Row) -> None:
        if user["banned_at"] is not None:
            uid = str(user["user_id"])
            reason = str(user["ban_reason"] or "")
            raise AuthError(
                format_account_banned_message(uid, reason),
                status_code=403,
                extra={
                    "code": "account_banned",
                    "user_id": uid,
                    "ban_reason": reason,
                    "appeal_email": SUPPORT_APPEAL_EMAIL,
                },
            )

    def check_email_bind_allowed(self, user_id: str, new_email: str, *, current_ts: Optional[int] = None) -> str:
        clean_email = self.validate_email_for_policy(new_email)
        canon_email = canonicalize_email(clean_email)
        ts = now_ts() if current_ts is None else int(current_ts)
        with self._lock:
            user = self._conn.execute("SELECT * FROM users WHERE user_id = ?", (str(user_id),)).fetchone()
            if not user:
                raise UnauthorizedError()
            if self._is_email_blacklisted_locked(clean_email):
                raise AuthError(
                    EMAIL_BLACKLISTED_MSG,
                    status_code=403,
                    extra={"code": "email_blacklisted", "field": "email"},
                )
            current_lower = str(user["email_lower"] or "").strip().lower()
            current_canon = canonicalize_email(current_lower) if current_lower else ""
            if current_lower and (current_lower == clean_email or current_canon == canon_email):
                raise ConflictError(
                    "该邮箱已绑定在当前账号",
                    extra={"code": "email_already_bound_self", "field": "email"},
                )
            taken = self._conn.execute(
                "SELECT 1 FROM users WHERE (email_canonical = ? OR email_lower = ? OR (email IS NOT NULL AND LOWER(email) = ?)) AND user_id != ?",
                (canon_email, clean_email, clean_email, str(user_id)),
            ).fetchone()
            if taken:
                raise ConflictError(
                    EMAIL_ALREADY_BOUND_MSG,
                    extra={"code": "email_taken", "field": "email"},
                )

            # 首次绑定：始终允许
            if not current_lower and not user["email_bound_at"]:
                return clean_email

            # 注册时绑定邮箱享 1 次免费换绑/重绑机会；注册后再绑定直接进入 15 天冷却期；冷却期内禁止重新绑定任何邮箱
            _, _, _, avail = self._email_cooldown_status(user, ts)
            if avail is not None and ts < avail:
                rem = remaining_days_label(avail, ts)
                if current_lower:
                    msg = f"邮箱每 15 天可换绑一次，还需等待 {rem}（{format_shanghai_time(avail)} 后可操作）"
                else:
                    msg = f"当前处于邮箱冷却期，暂不可重新绑定邮箱，还需等待 {rem}（{format_shanghai_time(avail)} 后可操作）"
                raise CooldownError(msg, available_at=avail)
        return clean_email

    def bind_email(
        self,
        *,
        user_id: str,
        email: str,
        code: str,
        current_ts: Optional[int] = None,
        out_rewards: Optional[list[dict[str, Any]]] = None,
    ) -> sqlite3.Row:
        ts = now_ts() if current_ts is None else int(current_ts)
        with self._lock:
            prev_row = self._conn.execute(
                "SELECT * FROM users WHERE user_id = ?",
                (str(user_id),),
            ).fetchone()
            if not prev_row:
                raise UnauthorizedError()
            self._ensure_not_banned_locked(prev_row)
            current_lower = str(prev_row["email_lower"] or "").strip().lower()
            had_email = bool(current_lower)
            expected_purpose = "change_email" if had_email else "bind_account"
            clean_email = self.check_email_bind_allowed(user_id, email, current_ts=ts)
            is_initial_bind = (not current_lower) and (not prev_row["email_bound_at"])
            try:
                self._consume_email_code_locked(
                    email_lower=clean_email,
                    purpose=expected_purpose,
                    code=code,
                    user_id=str(user_id),
                    current_ts=ts,
                )
            except AuthError:
                if had_email:
                    self._consume_email_code_locked(
                        email_lower=clean_email,
                        purpose="bind_account",
                        code=code,
                        user_id=str(user_id),
                        current_ts=ts,
                    )
                else:
                    raise
            try:
                canon_email = canonicalize_email(clean_email)
                if is_initial_bind:
                    # 注册后再首次绑定邮箱：立即进入 15 天冷却期
                    self._conn.execute(
                        """
                        UPDATE users
                        SET email = ?, email_lower = ?, email_canonical = ?, email_bound_at = ?,
                            email_rebound_at = ?, last_unbound_email_lower = ?,
                            last_unbound_email_canonical = ?, updated_at = ?
                        WHERE user_id = ?
                        """,
                        (clean_email, clean_email, canon_email, ts, ts, clean_email, canon_email, ts, str(user_id)),
                    )
                else:
                    # 换绑或解绑后重新绑定（含绑回原邮箱）：消耗一次机会并进入/刷新 15 天冷却期
                    self._conn.execute(
                        """
                        UPDATE users
                        SET email = ?, email_lower = ?, email_canonical = ?,
                            email_bound_at = COALESCE(email_bound_at, ?),
                            email_rebound_at = ?, email_change_count = COALESCE(email_change_count, 0) + 1,
                            last_unbound_email_lower = ?, last_unbound_email_canonical = ?, updated_at = ?
                        WHERE user_id = ?
                        """,
                        (clean_email, clean_email, canon_email, ts, ts, clean_email, canon_email, ts, str(user_id)),
                    )
                self._conn.execute(
                    """
                    UPDATE email_codes SET consumed_at = ?
                    WHERE (email_canonical = ? OR email_lower = ?)
                      AND purpose IN ('bind_signup', 'bind_account', 'change_email')
                      AND consumed_at IS NULL
                    """,
                    (ts, canon_email, clean_email),
                )
                self._ensure_user_invite_codes_locked(str(user_id), current_ts=ts)
                issued_rewards = self._issue_pending_invite_rewards_for_user_locked(str(user_id), ts)
                if issued_rewards and out_rewards is not None:
                    out_rewards.extend(issued_rewards)
                self._conn.commit()
            except sqlite3.IntegrityError:
                self._conn.rollback()
                raise ConflictError(EMAIL_ALREADY_BOUND_MSG)
            row = self._conn.execute("SELECT * FROM users WHERE user_id = ?", (str(user_id),)).fetchone()
            assert row is not None
            return row

    def unbind_email(
        self,
        *,
        user_id: str,
        code: str,
        current_ts: Optional[int] = None,
    ) -> tuple[sqlite3.Row, str]:
        ts = now_ts() if current_ts is None else int(current_ts)
        uid = str(user_id)
        with self._lock:
            user = self._conn.execute("SELECT * FROM users WHERE user_id = ?", (uid,)).fetchone()
            if not user:
                raise UnauthorizedError()
            self._ensure_not_banned_locked(user)
            bound_email = str(user["email_lower"] or "").strip()
            if not bound_email:
                raise AuthError("当前账号尚未绑定邮箱", status_code=400)
            old_email = str(user["email"] or bound_email)
            self._consume_email_code_locked(
                email_lower=bound_email,
                purpose="unbind_email",
                code=code,
                user_id=uid,
                current_ts=ts,
            )
            bound_canon = canonicalize_email(bound_email)
            # 保留冷却状态与 last_unbound_email_lower/canonical；若账号已处于冷却期，解绑后须等冷却结束方可重新绑定
            self._conn.execute(
                """
                UPDATE users
                SET email = NULL, email_lower = NULL, email_canonical = NULL,
                    last_unbound_email_lower = ?, last_unbound_email_canonical = ?, updated_at = ?
                WHERE user_id = ?
                """,
                (bound_email.lower(), bound_canon, ts, uid),
            )
            self._conn.execute(
                """
                UPDATE email_codes SET consumed_at = ?
                WHERE (email_canonical = ? OR email_lower = ?)
                  AND purpose IN ('unbind_email', 'reset_password', 'delete_account', 'email_login')
                  AND consumed_at IS NULL
                """,
                (ts, bound_canon, bound_email),
            )
            self._conn.commit()
            row = self._conn.execute("SELECT * FROM users WHERE user_id = ?", (uid,)).fetchone()
            assert row is not None
            return row, old_email

    def reset_email_bind_quota(
        self,
        user_id: str,
        *,
        count: int = 0,
        current_ts: Optional[int] = None,
    ) -> sqlite3.Row:
        ts = now_ts() if current_ts is None else int(current_ts)
        uid = str(user_id)
        with self._lock:
            row = self._conn.execute("SELECT * FROM users WHERE user_id = ?", (uid,)).fetchone()
            if not row:
                raise AuthError("未找到指定用户", status_code=404)
            self._conn.execute(
                """
                UPDATE users
                SET email_change_count = ?, email_rebound_at = NULL, updated_at = ?
                WHERE user_id = ?
                """,
                (max(0, int(count)), ts, uid),
            )
            self._conn.commit()
            updated = self._conn.execute("SELECT * FROM users WHERE user_id = ?", (uid,)).fetchone()
            assert updated is not None
            return updated

    # ---- 修改昵称 ----

    def change_username(
        self,
        *,
        user_id: str,
        new_username: str,
        current_ts: Optional[int] = None,
    ) -> sqlite3.Row:
        clean_name = validate_username(new_username)
        ts = now_ts() if current_ts is None else int(current_ts)
        with self._lock:
            user = self._conn.execute("SELECT * FROM users WHERE user_id = ?", (str(user_id),)).fetchone()
            if not user:
                raise UnauthorizedError()
            self._ensure_not_banned_locked(user)
            if str(user["username"]) == clean_name:
                raise AuthError("新昵称与当前昵称相同", status_code=400)
            if clean_name in PERMANENT_PRO_USERNAMES:
                raise AuthError(
                    "该昵称为系统保留名称，不可使用",
                    status_code=403,
                    extra={"code": "username_reserved", "field": "username"},
                )
            taken = self._conn.execute(
                "SELECT 1 FROM users WHERE username_lower = ? AND user_id != ?",
                (clean_name.lower(), str(user_id)),
            ).fetchone()
            if taken:
                raise ConflictError("该昵称已被使用，请更换其他昵称", extra={"code": "username_taken", "field": "username"})
            try:
                self._conn.execute(
                    "UPDATE users SET username = ?, username_lower = ?, updated_at = ? WHERE user_id = ?",
                    (clean_name, clean_name.lower(), ts, str(user_id)),
                )
                self._conn.commit()
            except sqlite3.IntegrityError:
                self._conn.rollback()
                raise ConflictError("该昵称已被其他用户使用，请换一个", extra={"code": "username_taken", "field": "username"})
            updated = self._conn.execute("SELECT * FROM users WHERE user_id = ?", (str(user_id),)).fetchone()
            assert updated is not None
            return updated

    # ---- 修改密码（无 7 天限制；连续修改第 4 次触发人机验证）& 邮箱找回 ----

    def requires_password_change_human_verify(
        self,
        user_id: str,
        *,
        current_ts: Optional[int] = None,
    ) -> bool:
        ts = now_ts() if current_ts is None else int(current_ts)
        with self._lock:
            user = self._conn.execute(
                "SELECT password_change_streak, password_change_streak_at FROM users WHERE user_id = ?",
                (str(user_id),),
            ).fetchone()
            if not user:
                return False
            streak = int(user["password_change_streak"] or 0)
            streak_at = int(user["password_change_streak_at"] or 0)
            if streak_at > 0 and ts - streak_at > PASSWORD_CHANGE_STREAK_WINDOW_SEC:
                return False
            return streak >= PASSWORD_CHANGE_HUMAN_VERIFY_THRESHOLD

    def change_password(
        self,
        *,
        user_id: str,
        current_password: str,
        new_password: str,
        human_verified: bool = False,
        current_ts: Optional[int] = None,
    ) -> sqlite3.Row:
        ts = now_ts() if current_ts is None else int(current_ts)
        clean_new = validate_password(new_password)
        with self._lock:
            user = self._conn.execute("SELECT * FROM users WHERE user_id = ?", (str(user_id),)).fetchone()
            if not user:
                raise UnauthorizedError()
            self._ensure_not_banned_locked(user)
            if not verify_password(current_password, str(user["password_hash"])):
                raise AuthError("原密码不正确", status_code=400)
            if verify_password(clean_new, str(user["password_hash"])):
                raise AuthError("新密码不能与原密码相同", status_code=400)
            prev_streak = 0
            prev_streak_at = 0
            try:
                prev_streak = int(user["password_change_streak"] or 0)
                prev_streak_at = int(user["password_change_streak_at"] or 0)
            except (KeyError, IndexError, TypeError, ValueError):
                prev_streak = 0
                prev_streak_at = 0
            if prev_streak_at > 0 and ts - prev_streak_at > PASSWORD_CHANGE_STREAK_WINDOW_SEC:
                prev_streak = 0
            if human_verified:
                next_streak = 0
            else:
                next_streak = prev_streak + 1
            new_hash = hash_password(clean_new)
            self._conn.execute(
                """
                UPDATE users
                SET password_hash = ?, password_changed_at = ?,
                    password_change_streak = ?, password_change_streak_at = ?, updated_at = ?
                WHERE user_id = ?
                """,
                (new_hash, ts, next_streak, ts, ts, str(user_id)),
            )
            self._conn.execute(
                "UPDATE sessions SET revoked_at = ?, revoked_reason = ? WHERE user_id = ? AND revoked_at IS NULL",
                (ts, SESSION_REVOKED_REASON_PASSWORD_CHANGE, str(user_id)),
            )
            self._conn.commit()
            updated = self._conn.execute("SELECT * FROM users WHERE user_id = ?", (str(user_id),)).fetchone()
            assert updated is not None
            return updated

    def reset_password_with_email(
        self,
        *,
        email: str,
        code: str,
        new_password: str,
        current_ts: Optional[int] = None,
    ) -> sqlite3.Row:
        ts = now_ts() if current_ts is None else int(current_ts)
        clean_email = validate_email_syntax(email)
        canon_email = canonicalize_email(clean_email)
        clean_new = validate_password(new_password)
        with self._lock:
            user = self._conn.execute(
                "SELECT * FROM users WHERE email_lower = ? OR email_canonical = ? "
                "ORDER BY CASE WHEN email_lower = ? THEN 0 ELSE 1 END LIMIT 1",
                (clean_email, canon_email, clean_email),
            ).fetchone()
            if not user:
                raise AuthError("该邮箱未绑定任何账号", status_code=404)
            self._ensure_not_banned_locked(user)
            bound_email = str(user["email_lower"] or clean_email).strip().lower()
            self._consume_email_code_locked(
                email_lower=bound_email,
                purpose="reset_password",
                code=code,
                user_id=str(user["user_id"]),
                current_ts=ts,
            )
            if verify_password(clean_new, str(user["password_hash"])):
                raise AuthError("新密码不能与原密码相同", status_code=400)
            new_hash = hash_password(clean_new)
            self._conn.execute(
                "UPDATE users SET password_hash = ?, password_changed_at = ?, updated_at = ? WHERE user_id = ?",
                (new_hash, ts, ts, str(user["user_id"])),
            )
            self._conn.execute(
                "UPDATE sessions SET revoked_at = ?, revoked_reason = ? WHERE user_id = ? AND revoked_at IS NULL",
                (ts, SESSION_REVOKED_REASON_PASSWORD_RESET, str(user["user_id"])),
            )
            self._conn.commit()
            updated = self._conn.execute("SELECT * FROM users WHERE user_id = ?", (str(user["user_id"]),)).fetchone()
            assert updated is not None
            return updated

    # ---- 注销账号（校验当前密码 + 已绑定邮箱时强制校验 OTP + 彻底清理数据）----

    def delete_account(
        self,
        *,
        user_id: str,
        password: str,
        email_code: Optional[str] = None,
        ip: str = "",
        current_ts: Optional[int] = None,
    ) -> dict[str, Any]:
        ts = now_ts() if current_ts is None else int(current_ts)
        uid = str(user_id)
        with self._lock:
            user = self._conn.execute("SELECT * FROM users WHERE user_id = ?", (uid,)).fetchone()
            if not user:
                raise UnauthorizedError()
            if not password or not verify_password(password, str(user["password_hash"])):
                raise AuthError("当前密码不正确", status_code=400)
            bound_email = str(user["email_lower"] or "").strip()
            if bound_email:
                if not email_code or not str(email_code).strip():
                    raise AuthError("该账号已绑定邮箱，请输入 6 位邮箱验证码", status_code=400)
                self._consume_email_code_locked(
                    email_lower=bound_email,
                    purpose="delete_account",
                    code=str(email_code),
                    user_id=uid,
                    current_ts=ts,
                )
            old_avatar = user["avatar_file"]
            deleted_info: dict[str, Any] = {
                "user_id": uid,
                "username": str(user["username"]),
                "email": user["email"] or None,
            }
            self._conn.execute("DELETE FROM invite_codes WHERE owner_user_id = ?", (uid,))
            self._conn.execute(
                "DELETE FROM invite_redemptions WHERE (inviter_user_id = ? OR invitee_user_id = ?) AND reward_issued_at IS NULL",
                (uid, uid),
            )
            self._conn.execute("DELETE FROM user_ip_activity WHERE user_id = ?", (uid,))
            self._conn.execute("DELETE FROM user_device_activity WHERE user_id = ?", (uid,))
            self._conn.execute("DELETE FROM user_whitelist WHERE user_id = ?", (uid,))
            self._conn.execute("DELETE FROM pro_redeem_code_uses WHERE user_id = ?", (uid,))
            self._conn.execute("DELETE FROM email_codes WHERE user_id = ?", (uid,))
            last_unbound = str(user["last_unbound_email_lower"] or "").strip().lower()
            if bound_email:
                bound_canon = canonicalize_email(bound_email)
                self._conn.execute(
                    "DELETE FROM email_codes WHERE email_lower = ? OR email_canonical = ?",
                    (bound_email, bound_canon),
                )
                self._conn.execute(
                    """
                    INSERT OR REPLACE INTO email_blacklist (email_lower, email_canonical, reason, source_user_id, created_at)
                    VALUES (?, ?, 'account_deleted', ?, ?)
                    """,
                    (bound_email, bound_canon, uid, ts),
                )
            else:
                if last_unbound:
                    last_unbound_canon = canonicalize_email(last_unbound)
                    self._conn.execute(
                        """
                        INSERT OR IGNORE INTO email_blacklist (email_lower, email_canonical, reason, source_user_id, created_at)
                        VALUES (?, ?, 'account_deleted_unbound', ?, ?)
                        """,
                        (last_unbound, last_unbound_canon, uid, ts),
                    )
            effective_email = bound_email or last_unbound
            effective_canon = canonicalize_email(effective_email) if effective_email else ""
            del_iph = hash_ip(ip, self.secret) if _is_auto_blacklistable_ip(ip) else ""
            del_masked = mask_ip_for_log(ip) if del_iph else ""
            reg_row = self._conn.execute(
                """
                SELECT id, ip_hash, ip_masked, email_canonical FROM account_lifecycle_events
                WHERE user_id = ? AND event_type = 'register'
                ORDER BY created_at DESC, id DESC LIMIT 1
                """,
                (uid,),
            ).fetchone()
            reg_iph = str(reg_row["ip_hash"]) if reg_row and reg_row["ip_hash"] else ""
            reg_masked = str(reg_row["ip_masked"]) if reg_row and reg_row["ip_masked"] else ""
            if effective_email and effective_canon:
                reg_ts = int(user["created_at"] or ts)
                existing_em_reg = self._conn.execute(
                    """
                    SELECT 1 FROM account_lifecycle_events
                    WHERE user_id = ? AND event_type = 'register' AND email_canonical = ?
                    LIMIT 1
                    """,
                    (uid, effective_canon),
                ).fetchone()
                if not existing_em_reg:
                    if reg_row and not str(reg_row["email_canonical"] or "").strip():
                        self._conn.execute(
                            """
                            UPDATE account_lifecycle_events
                            SET email_lower = ?, email_canonical = ?
                            WHERE id = ?
                            """,
                            (effective_email, effective_canon, int(reg_row["id"])),
                        )
                    elif reg_ts >= ts - ACCOUNT_CHURN_RETENTION_SEC:
                        self._record_lifecycle_event_locked(
                            event_type="register",
                            user_id=uid,
                            ip_hash="",
                            ip_masked="",
                            email_lower=effective_email,
                            email_canonical=effective_canon,
                            current_ts=reg_ts,
                        )
            recorded_delete = False
            if del_iph:
                self._record_lifecycle_event_locked(
                    event_type="delete",
                    user_id=uid,
                    ip_hash=del_iph,
                    ip_masked=del_masked,
                    email_lower=effective_email,
                    email_canonical=effective_canon,
                    current_ts=ts,
                )
                recorded_delete = True
            if reg_iph and reg_iph != del_iph:
                self._record_lifecycle_event_locked(
                    event_type="delete",
                    user_id=uid,
                    ip_hash=reg_iph,
                    ip_masked=reg_masked,
                    email_lower=effective_email,
                    email_canonical=effective_canon,
                    current_ts=ts,
                )
                recorded_delete = True
            if not recorded_delete:
                self._record_lifecycle_event_locked(
                    event_type="delete",
                    user_id=uid,
                    ip_hash="",
                    ip_masked="",
                    email_lower=effective_email,
                    email_canonical=effective_canon,
                    current_ts=ts,
                )
            self._audit_locked("account_deleted", user_id=uid, ip_hash=del_iph or None, detail=f"email_blacklisted={bool(bound_email)}", current_ts=ts)
            self._conn.execute("DELETE FROM sessions WHERE user_id = ?", (uid,))
            self._conn.execute("DELETE FROM users WHERE user_id = ?", (uid,))
            self._conn.commit()
        if old_avatar:
            try:
                (self.avatar_dir / Path(str(old_avatar)).name).unlink(missing_ok=True)
            except OSError:
                pass
        return deleted_info

    # ---- 头像 ----

    def set_avatar(self, user_id: str, data_b64: str, *, current_ts: Optional[int] = None) -> sqlite3.Row:
        ts = now_ts() if current_ts is None else int(current_ts)
        raw, ext = sanitize_avatar_bytes(data_b64)
        with self._lock:
            user = self._conn.execute("SELECT * FROM users WHERE user_id = ?", (str(user_id),)).fetchone()
            if not user:
                raise UnauthorizedError()
            old_file = user["avatar_file"]
            new_ver = int(user["avatar_version"] or 0) + 1
            new_name = f"{user_id}_{new_ver}{ext}"
            self.avatar_dir.mkdir(parents=True, exist_ok=True)
            dest = self.avatar_dir / new_name
            tmp = dest.with_suffix(dest.suffix + ".tmp")
            tmp.write_bytes(raw)
            try:
                os.chmod(tmp, 0o644)
            except OSError:
                pass
            os.replace(tmp, dest)
            self._conn.execute(
                "UPDATE users SET avatar_file = ?, avatar_version = ?, updated_at = ? WHERE user_id = ?",
                (new_name, new_ver, ts, str(user_id)),
            )
            self._conn.commit()
            if old_file and old_file != new_name:
                try:
                    (self.avatar_dir / Path(str(old_file)).name).unlink(missing_ok=True)
                except OSError:
                    pass
            updated = self._conn.execute("SELECT * FROM users WHERE user_id = ?", (str(user_id),)).fetchone()
            assert updated is not None
            return updated

    def remove_avatar(self, user_id: str, *, current_ts: Optional[int] = None) -> sqlite3.Row:
        ts = now_ts() if current_ts is None else int(current_ts)
        with self._lock:
            user = self._conn.execute("SELECT * FROM users WHERE user_id = ?", (str(user_id),)).fetchone()
            if not user:
                raise UnauthorizedError()
            old_file = user["avatar_file"]
            new_ver = int(user["avatar_version"] or 0) + 1
            self._conn.execute(
                "UPDATE users SET avatar_file = NULL, avatar_version = ?, updated_at = ? WHERE user_id = ?",
                (new_ver, ts, str(user_id)),
            )
            self._conn.commit()
            if old_file:
                try:
                    (self.avatar_dir / Path(str(old_file)).name).unlink(missing_ok=True)
                except OSError:
                    pass
            updated = self._conn.execute("SELECT * FROM users WHERE user_id = ?", (str(user_id),)).fetchone()
            assert updated is not None
            return updated

    def get_avatar_path(self, user_id: str) -> Optional[Path]:
        if not _EIGHT_DIGIT_RE.match(str(user_id or "")):
            return None
        with self._lock:
            row = self._conn.execute("SELECT avatar_file FROM users WHERE user_id = ?", (str(user_id),)).fetchone()
        if not row or not row["avatar_file"]:
            return None
        path = self.avatar_dir / Path(str(row["avatar_file"])).name
        return path if path.is_file() else None

    # ---- 用户隔离的历史成绩 ----

    def save_exam_record(self, user_id: str, payload: dict[str, Any]) -> dict[str, Any]:
        rec_id = str(payload.get("id") or "").strip()[:64] or secrets.token_hex(12)
        paper_id = str(payload.get("paper_id") or "").strip()[:64] or "unknown"
        paper_title = str(payload.get("paper_title") or "").strip()[:120] or paper_id
        try:
            score_20 = float(payload.get("score_20") or 0.0)
            score_60 = float(payload.get("score_60") or 0.0)
            part_a = float(payload.get("part_a") or 0.0)
            part_b = float(payload.get("part_b") or 0.0)
            part_c = float(payload.get("part_c") or 0.0)
        except (TypeError, ValueError) as exc:
            raise AuthError("成绩数值格式无效") from exc
        created_at = str(payload.get("created_at") or "").strip()[:40] or iso_utc()
        raw_json = json.dumps(payload.get("details") if isinstance(payload.get("details"), dict) else {}, ensure_ascii=False)
        if len(raw_json) > 524288:
            raise AuthError("成绩详情过大")
        with self._lock:
            # 防止覆盖其他用户的同 id 记录
            existing = self._conn.execute("SELECT user_id FROM exam_records WHERE id = ?", (rec_id,)).fetchone()
            if existing and existing["user_id"] != str(user_id):
                rec_id = f"{user_id}-{secrets.token_hex(8)}"
            self._conn.execute(
                "DELETE FROM exam_record_tombstones WHERE id = ? AND user_id = ?",
                (rec_id, str(user_id)),
            )
            self._conn.execute(
                """
                INSERT INTO exam_records (id, user_id, paper_id, paper_title, score_20, score_60, part_a, part_b, part_c, payload_json, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    score_20=excluded.score_20,
                    score_60=excluded.score_60,
                    part_a=excluded.part_a,
                    part_b=excluded.part_b,
                    part_c=excluded.part_c,
                    payload_json=excluded.payload_json
                WHERE exam_records.user_id = excluded.user_id
                """,
                (rec_id, str(user_id), paper_id, paper_title, score_20, score_60, part_a, part_b, part_c, raw_json, created_at),
            )
            self._conn.commit()
        return {
            "id": rec_id,
            "paper_id": paper_id,
            "paper_title": paper_title,
            "score_20": score_20,
            "score_60": score_60,
            "part_a": part_a,
            "part_b": part_b,
            "part_c": part_c,
            "created_at": created_at,
        }

    def delete_exam_record(self, user_id: str, record_id: str) -> bool:
        rec_id = str(record_id or "").strip()
        if not rec_id:
            return False
        ts = now_ts()
        with self._lock:
            cur = self._conn.execute(
                "DELETE FROM exam_records WHERE id = ? AND user_id = ?",
                (rec_id, str(user_id)),
            )
            # Record tombstone even if already absent so multi-device sync won't resurrect it.
            self._conn.execute(
                """
                INSERT INTO exam_record_tombstones (id, user_id, deleted_at)
                VALUES (?, ?, ?)
                ON CONFLICT(user_id, id) DO UPDATE SET deleted_at = excluded.deleted_at
                """,
                (rec_id, str(user_id), ts),
            )
            self._conn.commit()
            return cur.rowcount > 0

    def list_exam_record_tombstones(self, user_id: str, *, limit: int = 500) -> list[str]:
        lim = max(1, min(int(limit), 1000))
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT id FROM exam_record_tombstones
                WHERE user_id = ?
                ORDER BY deleted_at DESC
                LIMIT ?
                """,
                (str(user_id), lim),
            ).fetchall()
        return [str(r["id"]) for r in rows]

    # ---- Per-account system announcement daily ack ----

    def ack_announcement(self, user_id: str, announcement_id: str, ack_date: str) -> None:
        uid = str(user_id or "").strip()
        ann_id = str(announcement_id or "").strip()[:128]
        day = str(ack_date or "").strip()[:16]
        if not uid or not ann_id or not day:
            return
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO user_announcement_acks (user_id, announcement_id, ack_date, created_at)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(user_id, announcement_id, ack_date) DO NOTHING
                """,
                (uid, ann_id, day, now_ts()),
            )
            self._conn.commit()

    def is_announcement_acked(self, user_id: str, announcement_id: str, ack_date: str) -> bool:
        uid = str(user_id or "").strip()
        ann_id = str(announcement_id or "").strip()[:128]
        day = str(ack_date or "").strip()[:16]
        if not uid or not ann_id or not day:
            return False
        with self._lock:
            row = self._conn.execute(
                """
                SELECT 1 FROM user_announcement_acks
                WHERE user_id = ? AND announcement_id = ? AND ack_date = ?
                LIMIT 1
                """,
                (uid, ann_id, day),
            ).fetchone()
            return row is not None

    # ---- Multi-platform Aure assistant conversation & attachment sync ----

    @staticmethod
    def _to_ms(value: Any, fallback_ms: int = 0) -> int:
        try:
            n = int(value)
        except (TypeError, ValueError):
            return fallback_ms
        if n <= 0:
            return fallback_ms
        return n if n >= 1_000_000_000_000 else n * 1000

    @staticmethod
    def _msg_text_len(messages: list[Any]) -> int:
        total = 0
        for m in messages:
            if isinstance(m, dict):
                total += len(str(m.get("content") or ""))
                total += len(str(m.get("text") or ""))
        return total

    def list_assistant_conversations(self, user_id: str, *, limit: int = 100) -> list[dict[str, Any]]:
        lim = max(1, min(int(limit), 200))
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT id, title, messages_json, updated_at, deleted_at
                FROM assistant_conversations
                WHERE user_id = ?
                ORDER BY updated_at DESC
                LIMIT ?
                """,
                (str(user_id), lim),
            ).fetchall()
        out: list[dict[str, Any]] = []
        for r in rows:
            try:
                msgs = json.loads(r["messages_json"])
            except Exception:
                msgs = []
            raw_ts = int(r["updated_at"])
            ts_ms = self._to_ms(raw_ts, raw_ts)
            del_raw = int(r["deleted_at"]) if r["deleted_at"] is not None else None
            out.append(
                {
                    "id": str(r["id"]),
                    "title": str(r["title"] or ""),
                    "messages": msgs if isinstance(msgs, list) else [],
                    "updated_at": ts_ms // 1000,
                    "updated_at_ms": ts_ms,
                    "deleted_at": (self._to_ms(del_raw, del_raw) // 1000) if del_raw is not None else None,
                    "deleted_at_ms": self._to_ms(del_raw, del_raw) if del_raw is not None else None,
                }
            )
        out.sort(key=lambda item: int(item["updated_at_ms"]), reverse=True)
        return out

    def upsert_assistant_conversation(self, user_id: str, payload: dict[str, Any]) -> dict[str, Any]:
        cid = str(payload.get("id") or "").strip()[:64] or secrets.token_hex(12)
        title = str(payload.get("title") or "").strip()[:160]
        messages = payload.get("messages") if isinstance(payload.get("messages"), list) else []
        raw_msgs = json.dumps(messages, ensure_ascii=False)
        if len(raw_msgs) > 1048576:
            raise AuthError("对话记录过大", status_code=413)
        now_ms = int(now_ts() * 1000)
        if payload.get("updated_at_ms") is not None:
            ts_ms = self._to_ms(payload.get("updated_at_ms"), now_ms)
        elif payload.get("updated_at") is not None:
            ts_ms = self._to_ms(payload.get("updated_at"), now_ms)
        else:
            ts_ms = now_ms
        incoming_len = self._msg_text_len(messages)
        with self._lock:
            existing = self._conn.execute(
                "SELECT user_id, updated_at, deleted_at, messages_json FROM assistant_conversations WHERE id = ?",
                (cid,),
            ).fetchone()
            if existing and str(existing["user_id"]) != str(user_id):
                cid = f"{user_id}-{secrets.token_hex(8)}"
            if existing and str(existing["user_id"]) == str(user_id):
                ex_ms = self._to_ms(existing["updated_at"], 0)
                if ex_ms > ts_ms:
                    return self.get_assistant_conversation(str(user_id), cid) or {
                        "id": cid,
                        "title": title,
                        "updated_at": ex_ms // 1000,
                        "updated_at_ms": ex_ms,
                    }
                if ex_ms == ts_ms:
                    if existing["deleted_at"] is not None:
                        return self.get_assistant_conversation(str(user_id), cid) or {
                            "id": cid,
                            "title": title,
                            "updated_at": ex_ms // 1000,
                            "updated_at_ms": ex_ms,
                        }
                    try:
                        ex_msgs = json.loads(existing["messages_json"])
                        if not isinstance(ex_msgs, list):
                            ex_msgs = []
                    except Exception:
                        ex_msgs = []
                    if len(messages) < len(ex_msgs) or (
                        len(messages) == len(ex_msgs) and incoming_len < self._msg_text_len(ex_msgs)
                    ):
                        return self.get_assistant_conversation(str(user_id), cid) or {
                            "id": cid,
                            "title": title,
                            "updated_at": ex_ms // 1000,
                            "updated_at_ms": ex_ms,
                        }
            self._conn.execute(
                """
                INSERT INTO assistant_conversations (id, user_id, title, messages_json, updated_at, deleted_at)
                VALUES (?, ?, ?, ?, ?, NULL)
                ON CONFLICT(id) DO UPDATE SET
                    title = excluded.title,
                    messages_json = excluded.messages_json,
                    updated_at = excluded.updated_at,
                    deleted_at = NULL
                WHERE assistant_conversations.user_id = excluded.user_id
                """,
                (cid, str(user_id), title, raw_msgs, ts_ms),
            )
            self._conn.commit()
        return {"id": cid, "title": title, "updated_at": ts_ms // 1000, "updated_at_ms": ts_ms, "deleted_at": None, "deleted_at_ms": None}

    def get_assistant_conversation(self, user_id: str, conv_id: str) -> Optional[dict[str, Any]]:
        with self._lock:
            r = self._conn.execute(
                "SELECT id, title, messages_json, updated_at, deleted_at FROM assistant_conversations WHERE id = ? AND user_id = ?",
                (str(conv_id), str(user_id)),
            ).fetchone()
        if not r:
            return None
        try:
            msgs = json.loads(r["messages_json"])
        except Exception:
            msgs = []
        raw_ts = int(r["updated_at"])
        ts_ms = self._to_ms(raw_ts, raw_ts)
        del_raw = int(r["deleted_at"]) if r["deleted_at"] is not None else None
        return {
            "id": str(r["id"]),
            "title": str(r["title"] or ""),
            "messages": msgs if isinstance(msgs, list) else [],
            "updated_at": ts_ms // 1000,
            "updated_at_ms": ts_ms,
            "deleted_at": (self._to_ms(del_raw, del_raw) // 1000) if del_raw is not None else None,
            "deleted_at_ms": self._to_ms(del_raw, del_raw) if del_raw is not None else None,
        }

    def delete_assistant_conversation(self, user_id: str, conv_id: str) -> bool:
        cid = str(conv_id or "").strip()
        if not cid:
            return False
        ts_ms = int(now_ts() * 1000)
        with self._lock:
            cur = self._conn.execute(
                """
                UPDATE assistant_conversations
                SET deleted_at = ?, updated_at = ?, messages_json = '[]'
                WHERE id = ? AND user_id = ?
                """,
                (ts_ms, ts_ms, cid, str(user_id)),
            )
            self._conn.commit()
            return cur.rowcount > 0

    def register_assistant_attachment(
        self,
        *,
        user_id: str,
        att_id: str,
        filename: str,
        mime_type: str,
        size_bytes: int,
        storage_key: str,
    ) -> dict[str, Any]:
        ts = now_ts()
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO assistant_attachments (id, user_id, filename, mime_type, size_bytes, storage_key, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (att_id, str(user_id), filename[:200], mime_type[:120], int(size_bytes), storage_key, ts),
            )
            self._conn.commit()
        return {
            "id": att_id,
            "filename": filename[:200],
            "mime_type": mime_type[:120],
            "size_bytes": int(size_bytes),
            "created_at": ts,
        }

    def get_assistant_attachment(self, user_id: str, att_id: str) -> Optional[dict[str, Any]]:
        with self._lock:
            r = self._conn.execute(
                "SELECT id, user_id, filename, mime_type, size_bytes, storage_key, created_at FROM assistant_attachments WHERE id = ? AND user_id = ?",
                (str(att_id), str(user_id)),
            ).fetchone()
        if not r:
            return None
        return {
            "id": str(r["id"]),
            "user_id": str(r["user_id"]),
            "filename": str(r["filename"]),
            "mime_type": str(r["mime_type"]),
            "size_bytes": int(r["size_bytes"]),
            "storage_key": str(r["storage_key"]),
            "created_at": int(r["created_at"]),
        }

    def list_exam_records(self, user_id: str, *, limit: int = 100) -> list[dict[str, Any]]:
        lim = max(1, min(int(limit), 200))
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT id, paper_id, paper_title, score_20, score_60, part_a, part_b, part_c, payload_json, created_at
                FROM exam_records
                WHERE user_id = ?
                ORDER BY created_at DESC
                LIMIT ?
                """,
                (str(user_id), lim),
            ).fetchall()
        out: list[dict[str, Any]] = []
        for r in rows:
            try:
                details = json.loads(r["payload_json"])
            except Exception:
                details = {}
            out.append(
                {
                    "id": r["id"],
                    "paper_id": r["paper_id"],
                    "paper_title": r["paper_title"],
                    "score_20": float(r["score_20"]),
                    "score_60": float(r["score_60"]),
                    "part_a": float(r["part_a"]),
                    "part_b": float(r["part_b"]),
                    "part_c": float(r["part_c"]),
                    "details": details if isinstance(details, dict) else {},
                    "created_at": r["created_at"],
                }
            )
        return out

    # ---- Pro 兑换码与权益配额 ----

    def _revoke_legacy_pro_codes_locked(self, ts: int) -> int:
        cur = self._conn.execute(
            """
            UPDATE pro_redeem_codes
            SET revoked_at = ?
            WHERE redeemed_at IS NULL
              AND revoked_at IS NULL
              AND UPPER(code_hint) LIKE 'PRO-%'
            """,
            (int(ts),),
        )
        return int(cur.rowcount or 0)

    def revoke_legacy_pro_codes(self, *, current_ts: Optional[int] = None) -> int:
        ts = now_ts() if current_ts is None else int(current_ts)
        with self._lock:
            count = self._revoke_legacy_pro_codes_locked(ts)
            self._conn.commit()
            return count

    def _format_redeem_code_row(
        self,
        r: sqlite3.Row,
        *,
        redeemed_username: Optional[str] = None,
    ) -> dict[str, Any]:
        keys = set(r.keys())
        if r["redeemed_at"] is not None:
            row_status = "redeemed"
        elif r["revoked_at"] is not None:
            row_status = "revoked"
        else:
            row_status = "unused"
        is_reusable = bool(r["reusable"]) if "reusable" in keys else False
        max_uses = int(r["max_uses"]) if "max_uses" in keys and r["max_uses"] is not None else 1
        use_count = (
            int(r["use_count"])
            if "use_count" in keys and r["use_count"] is not None
            else (1 if r["redeemed_at"] is not None else 0)
        )
        remaining_uses: Optional[int]
        if is_reusable and max_uses <= 0:
            remaining_uses = None
        else:
            remaining_uses = max(0, max_uses - use_count)
        resolved_username = redeemed_username
        if resolved_username is None and "redeemed_username" in keys:
            resolved_username = r["redeemed_username"]
        return {
            "code_hash_prefix": str(r["code_hash"])[:12],
            "code_hint": str(r["code_hint"]),
            "duration_days": int(r["duration_days"]),
            "note": str(r["note"] or ""),
            "reusable": is_reusable,
            "max_uses": max_uses,
            "use_count": use_count,
            "remaining_uses": remaining_uses,
            "stackable": bool(r["stackable"]) if "stackable" in keys and r["stackable"] is not None else True,
            "status": row_status,
            "created_at": int(r["created_at"]),
            "redeemed_by": r["redeemed_by"],
            "redeemed_username": resolved_username,
            "redeemed_at": int(r["redeemed_at"]) if r["redeemed_at"] is not None else None,
            "revoked_at": int(r["revoked_at"]) if r["revoked_at"] is not None else None,
        }

    def _resolve_redeem_code_row_locked(self, code_or_hash_prefix: str) -> sqlite3.Row:
        raw = str(code_or_hash_prefix or "").strip()
        if not raw:
            raise AuthError("请提供兑换码或哈希前缀")
        try:
            norm = normalize_redeem_code(raw)
            code_h = hash_redeem_code(norm)
            row = self._conn.execute(
                "SELECT * FROM pro_redeem_codes WHERE code_hash = ?",
                (code_h,),
            ).fetchone()
            if row is not None:
                return row
        except AuthError:
            pass
        if re.fullmatch(r"[0-9a-fA-F]{8,64}", raw):
            prefix = raw.lower()
            matches = self._conn.execute(
                "SELECT * FROM pro_redeem_codes WHERE code_hash LIKE ? LIMIT 2",
                (f"{prefix}%",),
            ).fetchall()
            if len(matches) == 2:
                raise AuthError("哈希前缀命中多条兑换码，请提供更长前缀或完整兑换码", status_code=400)
            if len(matches) == 1:
                return matches[0]
        raise AuthError("未找到指定兑换码", status_code=404)

    def _resolve_redeem_code_limits(
        self,
        *,
        reusable: bool = False,
        max_uses: Optional[int] = None,
    ) -> tuple[int, int]:
        if max_uses is not None:
            if isinstance(max_uses, bool):
                raise AuthError("最大使用次数需为 0（不限）或正整数")
            try:
                parsed_max = int(max_uses)
            except (TypeError, ValueError) as exc:
                raise AuthError("最大使用次数需为 0（不限）或正整数") from exc
            if parsed_max < 0:
                raise AuthError("最大使用次数需为 0（不限）或正整数")
            if reusable and parsed_max == 1:
                raise AuthError("可重复兑换码的 max_uses 需为 0（不限）或 >= 2")
            if parsed_max == 1:
                return 0, 1
            return 1, parsed_max
        if reusable:
            return 1, 0
        return 0, 1

    def _create_redeem_code_locked(
        self,
        *,
        duration_days: int,
        note: str,
        current_ts: int,
        reusable: bool = False,
        max_uses: Optional[int] = None,
        stackable: bool = True,
    ) -> dict[str, Any]:
        days = int(duration_days)
        clean_note = str(note or "").strip()[:120]
        ts = int(current_ts)
        is_reusable, resolved_max = self._resolve_redeem_code_limits(
            reusable=reusable,
            max_uses=max_uses,
        )
        is_stackable = 1 if stackable else 0
        remaining_uses = None if (is_reusable and resolved_max == 0) else resolved_max
        for _attempt in range(20):
            formatted = generate_redeem_code()
            norm = normalize_redeem_code(formatted)
            code_h = hash_redeem_code(norm)
            exists = self._conn.execute(
                "SELECT 1 FROM pro_redeem_codes WHERE code_hash = ?",
                (code_h,),
            ).fetchone()
            if not exists:
                hint = make_code_hint(formatted)
                self._conn.execute(
                    """
                    INSERT INTO pro_redeem_codes (code_hash, code_hint, duration_days, note, created_at, reusable, max_uses, use_count, stackable)
                    VALUES (?, ?, ?, ?, ?, ?, ?, 0, ?)
                    """,
                    (code_h, hint, days, clean_note, ts, is_reusable, resolved_max, is_stackable),
                )
                return {
                    "code": formatted,
                    "code_hint": hint,
                    "code_hash": code_h,
                    "code_hash_prefix": code_h[:12],
                    "duration_days": days,
                    "note": clean_note,
                    "reusable": bool(is_reusable),
                    "max_uses": resolved_max,
                    "remaining_uses": remaining_uses,
                    "stackable": bool(is_stackable),
                    "created_at": ts,
                }
        raise RuntimeError("Failed to generate unique redeem code")

    def create_redeem_codes(
        self,
        *,
        count: int = 1,
        duration_days: int = 30,
        note: str = "",
        reusable: bool = False,
        max_uses: Optional[int] = None,
        stackable: bool = True,
        current_ts: Optional[int] = None,
    ) -> list[dict[str, Any]]:
        if isinstance(count, bool) or isinstance(duration_days, bool):
            raise AuthError("参数格式无效")
        cnt = int(count)
        days = int(duration_days)
        if cnt < 1 or cnt > 500:
            raise AuthError("单次生成数量需在 1–500 之间")
        if days < 1 or days > 3650:
            raise AuthError("有效期天数需在 1–3650 之间")
        self._resolve_redeem_code_limits(reusable=reusable, max_uses=max_uses)
        clean_note = str(note or "").strip()[:120]
        ts = now_ts() if current_ts is None else int(current_ts)
        created: list[dict[str, Any]] = []
        with self._lock:
            for _ in range(cnt):
                item = self._create_redeem_code_locked(
                    duration_days=days,
                    note=clean_note,
                    reusable=reusable,
                    max_uses=max_uses,
                    stackable=stackable,
                    current_ts=ts,
                )
                created.append(
                    {
                        "code": item["code"],
                        "code_hint": item["code_hint"],
                        "code_hash_prefix": item["code_hash_prefix"],
                        "duration_days": item["duration_days"],
                        "note": item["note"],
                        "reusable": item["reusable"],
                        "max_uses": item["max_uses"],
                        "remaining_uses": item["remaining_uses"],
                        "stackable": item["stackable"],
                        "created_at": item["created_at"],
                    }
                )
            self._conn.commit()
        return created

    def list_redeem_codes(self, *, status: str = "all", limit: int = 100) -> list[dict[str, Any]]:
        lim = max(1, min(int(limit), 500))
        st = str(status or "all").strip().lower()
        where = ""
        if st == "unused":
            where = "WHERE c.redeemed_at IS NULL AND c.revoked_at IS NULL"
        elif st == "redeemed":
            where = "WHERE c.redeemed_at IS NOT NULL"
        elif st == "revoked":
            where = "WHERE c.revoked_at IS NOT NULL AND c.redeemed_at IS NULL"
        with self._lock:
            rows = self._conn.execute(
                f"""
                SELECT c.*, u.username AS redeemed_username
                FROM pro_redeem_codes c
                LEFT JOIN users u ON u.user_id = c.redeemed_by
                {where}
                ORDER BY c.created_at DESC
                LIMIT ?
                """,
                (lim,),
            ).fetchall()
        return [self._format_redeem_code_row(r) for r in rows]

    def get_redeem_code_detail(
        self,
        code_or_hash_prefix: str,
        *,
        uses_limit: int = 200,
    ) -> dict[str, Any]:
        lim = max(1, min(int(uses_limit), 500))
        with self._lock:
            row = self._resolve_redeem_code_row_locked(code_or_hash_prefix)
            code_h = str(row["code_hash"])
            joined = self._conn.execute(
                """
                SELECT c.*, u.username AS redeemed_username
                FROM pro_redeem_codes c
                LEFT JOIN users u ON u.user_id = c.redeemed_by
                WHERE c.code_hash = ?
                """,
                (code_h,),
            ).fetchone()
            assert joined is not None
            use_rows = self._conn.execute(
                """
                SELECT u_use.user_id, u_use.redeemed_at, u.username, u.email_lower
                FROM pro_redeem_code_uses u_use
                LEFT JOIN users u ON u.user_id = u_use.user_id
                WHERE u_use.code_hash = ?
                ORDER BY u_use.redeemed_at ASC
                LIMIT ?
                """,
                (code_h, lim),
            ).fetchall()
        detail = self._format_redeem_code_row(joined)
        detail["uses"] = [
            {
                "user_id": str(ur["user_id"]),
                "username": ur["username"],
                "email": ur["email_lower"],
                "redeemed_at": int(ur["redeemed_at"]),
            }
            for ur in use_rows
        ]
        return detail

    def update_redeem_code_max_uses(
        self,
        code_or_hash_prefix: str,
        *,
        max_uses: int,
        current_ts: Optional[int] = None,
    ) -> dict[str, Any]:
        if isinstance(max_uses, bool):
            raise AuthError("最大使用次数需为 0（不限）或正整数")
        try:
            new_max = int(max_uses)
        except (TypeError, ValueError) as exc:
            raise AuthError("最大使用次数需为 0（不限）或正整数") from exc
        if new_max < 0:
            raise AuthError("最大使用次数需为 0（不限）或正整数")
        ts = now_ts() if current_ts is None else int(current_ts)
        with self._lock:
            row = self._resolve_redeem_code_row_locked(code_or_hash_prefix)
            if str(row["code_hint"] or "").upper().startswith("PRO-"):
                raise AuthError(LEGACY_PRO_CODE_REVOKED_MSG, status_code=400)
            if row["revoked_at"] is not None:
                raise ConflictError("该兑换码已作废，无法修改使用次数")
            code_h = str(row["code_hash"])
            if row["redeemed_by"] is not None:
                self._conn.execute(
                    "INSERT OR IGNORE INTO pro_redeem_code_uses (code_hash, user_id, redeemed_at) VALUES (?, ?, ?)",
                    (code_h, str(row["redeemed_by"]), int(row["redeemed_at"] or ts)),
                )
            uses_table_count = int(
                self._conn.execute(
                    "SELECT COUNT(*) FROM pro_redeem_code_uses WHERE code_hash = ?",
                    (code_h,),
                ).fetchone()[0]
            )
            actual_used = max(
                int(row["use_count"] or 0),
                uses_table_count,
                1 if row["redeemed_at"] is not None else 0,
            )
            if new_max > 0 and new_max < actual_used:
                raise ConflictError(
                    f"该兑换码已被使用 {actual_used} 次，最大使用次数不能小于已使用次数（可设为 {actual_used} 立即封顶，或使用 revoke-code 作废）"
                )
            new_reusable = 0 if new_max == 1 else 1
            if new_max == 0 or actual_used < new_max:
                new_redeemed_by: Optional[str] = None
                new_redeemed_at: Optional[int] = None
            else:
                if row["redeemed_by"] is not None and row["redeemed_at"] is not None:
                    new_redeemed_by = str(row["redeemed_by"])
                    new_redeemed_at = int(row["redeemed_at"])
                else:
                    last_use = self._conn.execute(
                        """
                        SELECT user_id, redeemed_at FROM pro_redeem_code_uses
                        WHERE code_hash = ?
                        ORDER BY redeemed_at DESC
                        LIMIT 1
                        """,
                        (code_h,),
                    ).fetchone()
                    if last_use is not None:
                        new_redeemed_by = str(last_use["user_id"])
                        new_redeemed_at = int(last_use["redeemed_at"])
                    else:
                        new_redeemed_by = None
                        new_redeemed_at = ts
            self._conn.execute(
                """
                UPDATE pro_redeem_codes
                SET reusable = ?, max_uses = ?, use_count = ?, redeemed_by = ?, redeemed_at = ?
                WHERE code_hash = ?
                """,
                (new_reusable, new_max, actual_used, new_redeemed_by, new_redeemed_at, code_h),
            )
            self._conn.commit()
            updated = self._conn.execute(
                """
                SELECT c.*, u.username AS redeemed_username
                FROM pro_redeem_codes c
                LEFT JOIN users u ON u.user_id = c.redeemed_by
                WHERE c.code_hash = ?
                """,
                (code_h,),
            ).fetchone()
            assert updated is not None
            return self._format_redeem_code_row(updated)

    def revoke_redeem_code(self, code_or_hash_prefix: str, *, current_ts: Optional[int] = None) -> bool:
        raw = str(code_or_hash_prefix or "").strip()
        if not raw:
            raise AuthError("请提供兑换码或哈希前缀")
        ts = now_ts() if current_ts is None else int(current_ts)
        with self._lock:
            updated = 0
            # 先按完整兑换码哈希匹配
            try:
                norm = normalize_redeem_code(raw)
                code_h = hash_redeem_code(norm)
                cur = self._conn.execute(
                    """
                    UPDATE pro_redeem_codes
                    SET revoked_at = ?
                    WHERE code_hash = ? AND redeemed_at IS NULL AND revoked_at IS NULL
                    """,
                    (ts, code_h),
                )
                updated = cur.rowcount
            except AuthError:
                updated = 0
            # 若未命中，按哈希前缀匹配（仅限唯一匹配）
            if updated == 0 and re.fullmatch(r"[0-9a-fA-F]{8,64}", raw):
                prefix = raw.lower()
                matches = self._conn.execute(
                    """
                    SELECT code_hash FROM pro_redeem_codes
                    WHERE code_hash LIKE ? AND redeemed_at IS NULL AND revoked_at IS NULL
                    LIMIT 2
                    """,
                    (f"{prefix}%",),
                ).fetchall()
                if len(matches) == 1:
                    cur = self._conn.execute(
                        """
                        UPDATE pro_redeem_codes
                        SET revoked_at = ?
                        WHERE code_hash = ? AND redeemed_at IS NULL AND revoked_at IS NULL
                        """,
                        (ts, matches[0]["code_hash"]),
                    )
                    updated = cur.rowcount
            self._conn.commit()
            return updated == 1

    def redeem_pro_code(
        self,
        *,
        user_id: str,
        code: str,
        current_ts: Optional[int] = None,
    ) -> tuple[sqlite3.Row, dict[str, Any]]:
        norm = normalize_redeem_code(code)
        code_h = hash_redeem_code(norm)
        ts = now_ts() if current_ts is None else int(current_ts)
        uid = str(user_id)
        with self._lock:
            user = self._conn.execute("SELECT * FROM users WHERE user_id = ?", (uid,)).fetchone()
            if not user:
                raise UnauthorizedError()
            if user["banned_at"] is not None:
                raise AuthError(
                    format_account_banned_message(uid, str(user["ban_reason"] or "")),
                    status_code=403,
                    extra={"code": "account_banned", "user_id": uid, "appeal_email": SUPPORT_APPEAL_EMAIL},
                )
            is_pro, is_permanent, raw_exp = self.is_row_pro(user, current_ts=ts)
            if is_permanent:
                raise ConflictError("当前账号已是永久 Premium，无需使用兑换码")
            if not str(user["email_lower"] or "").strip():
                raise AuthError(
                    "请先绑定邮箱后再使用兑换码",
                    status_code=400,
                    extra={"code": "email_required"},
                )
            code_row = self._conn.execute(
                "SELECT * FROM pro_redeem_codes WHERE code_hash = ?",
                (code_h,),
            ).fetchone()
            is_reusable = bool(code_row["reusable"]) if code_row is not None and "reusable" in code_row.keys() else False
            if not is_reusable and code_row is not None and code_row["redeemed_at"] is not None:
                raise ConflictError("该兑换码已被使用")
            if norm.startswith("PRO") or (
                code_row is not None and str(code_row["code_hint"] or "").upper().startswith("PRO-")
            ):
                raise AuthError(LEGACY_PRO_CODE_REVOKED_MSG, status_code=400)
            if not code_row:
                raise AuthError("兑换码无效，请核对后重试", status_code=400)
            if code_row["revoked_at"] is not None:
                raise AuthError("该兑换码已失效", status_code=400)
            note = str(code_row["note"] or "").strip()
            if note.startswith("invite-reward:inviter:") or note.startswith("invite-reward:invitee:"):
                parts = note.split(":", 3)
                if len(parts) == 4 and "->" in parts[3]:
                    role = parts[1].strip()
                    inv_uid, ine_uid = parts[3].split("->", 1)
                    expected_uid = inv_uid.strip() if role == "inviter" else ine_uid.strip()
                    if expected_uid and uid != expected_uid:
                        raise AuthError(
                            "该邀请奖励兑换券仅限对应账号本人使用",
                            status_code=403,
                            extra={"code": "pro_code_owner_mismatch"},
                        )
            is_stackable = (
                bool(code_row["stackable"])
                if "stackable" in code_row.keys() and code_row["stackable"] is not None
                else True
            )
            max_uses = int(code_row["max_uses"] or 0) if "max_uses" in code_row.keys() else 1
            use_count = int(code_row["use_count"] or 0) if "use_count" in code_row.keys() else 0
            if not is_reusable:
                if code_row["redeemed_at"] is not None:
                    raise ConflictError("该兑换码已被使用")
                if not is_stackable and is_pro:
                    raise ConflictError(
                        "该兑换码为特殊说明不可叠加类型，需等待当前 Premium 到期后再使用",
                        extra={"code": "pro_code_non_stackable"},
                    )
                cur = self._conn.execute(
                    """
                    UPDATE pro_redeem_codes
                    SET redeemed_by = ?, redeemed_at = ?, use_count = 1
                    WHERE code_hash = ? AND redeemed_at IS NULL AND revoked_at IS NULL
                    """,
                    (uid, ts, code_h),
                )
                if cur.rowcount != 1:
                    self._conn.rollback()
                    raise ConflictError("该兑换码已被使用")
                self._conn.execute(
                    "INSERT OR IGNORE INTO pro_redeem_code_uses (code_hash, user_id, redeemed_at) VALUES (?, ?, ?)",
                    (code_h, uid, ts),
                )
            else:
                used_by_me = self._conn.execute(
                    "SELECT 1 FROM pro_redeem_code_uses WHERE code_hash = ? AND user_id = ?",
                    (code_h, uid),
                ).fetchone()
                if used_by_me:
                    raise ConflictError(
                        "你已使用过该兑换码，每个账号仅可兑换一次",
                        extra={"code": "pro_code_already_used_by_user"},
                    )
                if max_uses > 0 and use_count >= max_uses:
                    raise ConflictError("该兑换券已被使用", extra={"code": "pro_code_used"})
                if not is_stackable and is_pro:
                    raise ConflictError(
                        "该兑换码为特殊说明不可叠加类型，需等待当前 Premium 到期后再使用",
                        extra={"code": "pro_code_non_stackable"},
                    )
                try:
                    self._conn.execute(
                        "INSERT INTO pro_redeem_code_uses (code_hash, user_id, redeemed_at) VALUES (?, ?, ?)",
                        (code_h, uid, ts),
                    )
                except sqlite3.IntegrityError:
                    self._conn.rollback()
                    raise ConflictError(
                        "你已使用过该兑换码，每个账号仅可兑换一次",
                        extra={"code": "pro_code_already_used_by_user"},
                    )
                next_count = use_count + 1
                if max_uses > 0 and next_count >= max_uses:
                    cur = self._conn.execute(
                        """
                        UPDATE pro_redeem_codes
                        SET use_count = ?, redeemed_by = ?, redeemed_at = ?
                        WHERE code_hash = ? AND revoked_at IS NULL AND use_count < ?
                        """,
                        (next_count, uid, ts, code_h, max_uses),
                    )
                elif max_uses > 0:
                    cur = self._conn.execute(
                        """
                        UPDATE pro_redeem_codes
                        SET use_count = ?
                        WHERE code_hash = ? AND revoked_at IS NULL AND use_count < ?
                        """,
                        (next_count, code_h, max_uses),
                    )
                else:
                    cur = self._conn.execute(
                        """
                        UPDATE pro_redeem_codes
                        SET use_count = ?
                        WHERE code_hash = ? AND revoked_at IS NULL
                        """,
                        (next_count, code_h),
                    )
                if cur.rowcount != 1:
                    self._conn.rollback()
                    raise ConflictError("该兑换券已被使用", extra={"code": "pro_code_used"})
            duration_days = int(code_row["duration_days"])
            had_active_pro = raw_exp is not None and int(raw_exp) > ts
            previous_expires_at = int(raw_exp) if had_active_pro else None
            base_ts = max(ts, int(raw_exp or 0)) if is_stackable else ts
            new_expires_at = base_ts + duration_days * 86400
            self._conn.execute(
                "UPDATE users SET pro_expires_at = ?, updated_at = ? WHERE user_id = ?",
                (new_expires_at, ts, uid),
            )
            self._conn.commit()
            updated = self._conn.execute("SELECT * FROM users WHERE user_id = ?", (uid,)).fetchone()
            assert updated is not None
            return updated, {
                "duration_days": duration_days,
                "pro_expires_at": new_expires_at,
                "previous_expires_at": previous_expires_at,
                "stackable": is_stackable,
                "stacked": bool(is_stackable and is_pro),
            }

    def set_user_pro(
        self,
        *,
        identifier: str,
        permanent: Optional[bool] = None,
        add_days: Optional[int] = None,
        clear: bool = False,
        stack: bool = True,
        current_ts: Optional[int] = None,
    ) -> sqlite3.Row:
        ts = now_ts() if current_ts is None else int(current_ts)
        with self._lock:
            user = self.find_user_by_identifier(identifier)
            if not user:
                raise AuthError("未找到指定用户", status_code=404)
            uid = str(user["user_id"])
            cur_perm = int(user["pro_permanent"] or 0)
            cur_exp = int(user["pro_expires_at"]) if user["pro_expires_at"] is not None else None
            if clear:
                if str(user["username"] or "") in PERMANENT_PRO_USERNAMES:
                    raise AuthError("测试账号 ZZY/LZD 为内置永久 Premium，不可清除")
                new_perm = 0
                new_exp: Optional[int] = None
            else:
                new_perm = cur_perm
                new_exp = cur_exp
                if permanent is not None:
                    new_perm = 1 if permanent else 0
                if add_days is not None:
                    days = int(add_days)
                    if days < 1 or days > 3650:
                        raise AuthError("天数需在 1–3650 之间")
                    base_ts = max(ts, int(new_exp or 0)) if stack else ts
                    new_exp = base_ts + days * 86400
            self._conn.execute(
                "UPDATE users SET pro_permanent = ?, pro_expires_at = ?, updated_at = ? WHERE user_id = ?",
                (new_perm, new_exp, ts, uid),
            )
            self._conn.commit()
            updated = self._conn.execute("SELECT * FROM users WHERE user_id = ?", (uid,)).fetchone()
            assert updated is not None
            return updated

    def is_builtin_spark_restricted(self) -> bool:
        with self._lock:
            row = self._conn.execute(
                "SELECT value FROM system_settings WHERE key = 'builtin_spark_restricted'"
            ).fetchone()
        if row is not None:
            return str(row["value"]).strip().lower() in ("1", "true", "yes", "on")
        return os.environ.get("BUILTIN_SPARK_RESTRICTED", "").strip().lower() in (
            "1",
            "true",
            "yes",
            "on",
        )

    def set_builtin_spark_restricted(
        self,
        restricted: bool,
        *,
        actor: str = "admin",
        current_ts: Optional[int] = None,
    ) -> dict[str, Any]:
        ts = now_ts() if current_ts is None else int(current_ts)
        val = "1" if restricted else "0"
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO system_settings (key, value, updated_at)
                VALUES ('builtin_spark_restricted', ?, ?)
                ON CONFLICT(key) DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at
                """,
                (val, ts),
            )
            self._conn.execute(
                """
                INSERT INTO security_audit_log (event_type, user_id, ip_hash, detail, created_at)
                VALUES ('spark_policy_updated', NULL, NULL, ?, ?)
                """,
                (f"restricted={val} actor={actor}", ts),
            )
            self._conn.commit()
        return {"restricted": bool(restricted), "updated_at": ts}

    def resolve_builtin_spark_access(
        self,
        row: sqlite3.Row | dict[str, Any],
    ) -> tuple[bool, Optional[bool], bool]:
        keys = row.keys() if hasattr(row, "keys") else ()
        raw = row["builtin_spark_access"] if "builtin_spark_access" in keys else None
        override: Optional[bool] = None if raw is None else bool(int(raw))
        restricted = self.is_builtin_spark_restricted()
        allowed = (not restricted) if override is None else override
        return allowed, override, restricted

    def can_user_use_builtin_spark(self, user_id: str) -> bool:
        user = self.get_user_row(user_id)
        if not user:
            return not self.is_builtin_spark_restricted()
        return self.resolve_builtin_spark_access(user)[0]

    def require_builtin_spark_access(self, user_id: str) -> None:
        if not self.can_user_use_builtin_spark(user_id):
            raise BuiltinSparkAccessDeniedError()

    def set_user_builtin_spark_access(
        self,
        *,
        identifier: str,
        enabled: Optional[bool],
        actor: str = "admin",
        current_ts: Optional[int] = None,
    ) -> dict[str, Any]:
        ts = now_ts() if current_ts is None else int(current_ts)
        with self._lock:
            user = self.find_user_by_identifier(identifier)
            if not user:
                raise AuthError("未找到指定用户", status_code=404)
            uid = str(user["user_id"])
            db_val: Optional[int] = None if enabled is None else (1 if enabled else 0)
            self._conn.execute(
                "UPDATE users SET builtin_spark_access = ?, updated_at = ? WHERE user_id = ?",
                (db_val, ts, uid),
            )
            self._conn.execute(
                """
                INSERT INTO security_audit_log (event_type, user_id, ip_hash, detail, created_at)
                VALUES ('spark_access_updated', ?, NULL, ?, ?)
                """,
                (uid, f"enabled={enabled} actor={actor}", ts),
            )
            self._conn.commit()
            updated = self._conn.execute("SELECT * FROM users WHERE user_id = ?", (uid,)).fetchone()
            assert updated is not None
        allowed, override, restricted = self.resolve_builtin_spark_access(updated)
        return {
            "user_id": uid,
            "username": str(updated["username"]),
            "email": updated["email"] or None,
            "builtin_spark_enabled": allowed,
            "builtin_spark_override": override,
            "builtin_spark_restricted": restricted,
        }

    def list_builtin_spark_overrides(self, *, limit: int = 200) -> dict[str, Any]:
        lim = max(1, min(int(limit or 200), 1000))
        restricted = self.is_builtin_spark_restricted()
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT user_id, username, email, builtin_spark_access, updated_at
                FROM users
                WHERE builtin_spark_access IS NOT NULL
                ORDER BY updated_at DESC
                LIMIT ?
                """,
                (lim,),
            ).fetchall()
        allowed_users: list[dict[str, Any]] = []
        denied_users: list[dict[str, Any]] = []
        for r in rows:
            item = {
                "user_id": str(r["user_id"]),
                "username": str(r["username"]),
                "email": r["email"] or None,
                "updated_at": int(r["updated_at"]),
            }
            if int(r["builtin_spark_access"]) == 1:
                allowed_users.append(item)
            else:
                denied_users.append(item)
        return {
            "restricted": restricted,
            "allowed_users": allowed_users,
            "denied_users": denied_users,
        }

    def reserve_ai_paper_generation(
        self,
        *,
        user_id: str,
        paper_id: str,
        current_ts: Optional[int] = None,
    ) -> int:
        ts = now_ts() if current_ts is None else int(current_ts)
        uid = str(user_id)
        pid = str(paper_id or "").strip()[:80] or f"ai-{ts}"
        with self._lock:
            user = self._conn.execute("SELECT * FROM users WHERE user_id = ?", (uid,)).fetchone()
            if not user:
                raise UnauthorizedError()
            self._ensure_not_banned_locked(user)
            is_pro, _, _ = self.is_row_pro(user, current_ts=ts)
            self._cleanup_stale_ai_generations_locked(ts)
            if not is_pro:
                row = self._conn.execute(
                    """
                    SELECT COUNT(*) AS c FROM ai_paper_generations
                    WHERE user_id = ? AND status IN ('running', 'succeeded')
                    """,
                    (uid,),
                ).fetchone()
                used = int(row["c"]) if row else 0
                if used >= FREE_AI_GEN_LIMIT:
                    self._conn.commit()
                    raise ProRequiredError(
                        "非 Premium 账号仅支持 1 次 AI 生成模拟卷，升级 Premium 即可无限次 AI 生卷",
                        code="pro_required_ai_gen",
                    )
            cur = self._conn.execute(
                """
                INSERT INTO ai_paper_generations (user_id, paper_id, status, created_at, updated_at)
                VALUES (?, ?, 'running', ?, ?)
                """,
                (uid, pid, ts, ts),
            )
            self._conn.commit()
            return int(cur.lastrowid)

    def finish_ai_paper_generation(
        self,
        gen_id: int,
        *,
        status: str,
        current_ts: Optional[int] = None,
    ) -> None:
        if status not in ("succeeded", "failed", "cancelled"):
            raise ValueError(f"Invalid ai generation status: {status}")
        ts = now_ts() if current_ts is None else int(current_ts)
        with self._lock:
            self._conn.execute(
                "UPDATE ai_paper_generations SET status = ?, updated_at = ? WHERE id = ?",
                (status, ts, int(gen_id)),
            )
            self._conn.commit()

    def check_and_record_exam_start(
        self,
        *,
        user_id: str,
        paper_id: str,
        consume: bool = True,
        current_ts: Optional[int] = None,
    ) -> sqlite3.Row:
        ts = now_ts() if current_ts is None else int(current_ts)
        uid = str(user_id)
        pid = str(paper_id or "").strip()[:80]
        if not pid:
            raise AuthError("缺少试卷 ID")
        day_key = shanghai_day_key(ts)
        with self._lock:
            user = self._conn.execute("SELECT * FROM users WHERE user_id = ?", (uid,)).fetchone()
            if not user:
                raise UnauthorizedError()
            self._ensure_not_banned_locked(user)
            is_pro, _, _ = self.is_row_pro(user, current_ts=ts)
            if not is_pro:
                allowed = (
                    (pid in FREE_REAL_PAPER_IDS)
                    or pid.startswith("online-")
                    or pid.startswith("bank-")
                )
                if not allowed:
                    own_ai = self._conn.execute(
                        """
                        SELECT 1 FROM ai_paper_generations
                        WHERE user_id = ? AND paper_id = ? AND status = 'succeeded'
                        LIMIT 1
                        """,
                        (uid, pid),
                    ).fetchone()
                    allowed = own_ai is not None
                if not allowed:
                    raise ProRequiredError(
                        "非 Premium 账号仅可使用 2026 年 A/B 两套真题与 1 套 AI 生成模拟卷，升级 Premium 解锁全部 48 套历年真题",
                        code="pro_required_paper",
                    )
                cnt_row = self._conn.execute(
                    """
                    SELECT COUNT(*) AS c FROM exam_attempts
                    WHERE user_id = ? AND day_key = ?
                    """,
                    (uid, day_key),
                ).fetchone()
                used = int(cnt_row["c"]) if cnt_row else 0
                if used >= FREE_DAILY_EXAM_LIMIT:
                    raise ProRequiredError(
                        "非 Premium 账号每天最多进行 2 次模考，今日次数已用完，升级 Premium 享无限次模考",
                        code="pro_required_daily_limit",
                    )
            if consume:
                self._conn.execute(
                    """
                    INSERT INTO exam_attempts (user_id, paper_id, day_key, created_at)
                    VALUES (?, ?, ?, ?)
                    """,
                    (uid, pid, day_key, ts),
                )
                self._conn.commit()
            return user

    # ---- 安全策略：邮箱黑名单 / IP 黑名单 / 30 分钟 4 IP 跳封禁 / 人工申诉解封 ----

    def _audit_locked(
        self,
        event_type: str,
        *,
        user_id: Optional[str] = None,
        ip_hash: Optional[str] = None,
        detail: str = "",
        current_ts: Optional[int] = None,
    ) -> None:
        ts = now_ts() if current_ts is None else int(current_ts)
        self._conn.execute(
            """
            INSERT INTO security_audit_log (event_type, user_id, ip_hash, detail, created_at)
            VALUES (?, ?, ?, ?, ?)
            """,
            (str(event_type)[:64], user_id, ip_hash, str(detail or "")[:400], ts),
        )

    def _record_lifecycle_event_locked(
        self,
        *,
        event_type: str,
        user_id: str,
        ip_hash: str,
        ip_masked: str,
        email_lower: str,
        email_canonical: str,
        current_ts: int,
    ) -> None:
        self._conn.execute(
            """
            INSERT INTO account_lifecycle_events (
                event_type, user_id, ip_hash, ip_masked, email_lower, email_canonical, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                str(event_type)[:16],
                str(user_id),
                str(ip_hash or ""),
                str(ip_masked or ""),
                str(email_lower or "").strip().lower(),
                str(email_canonical or "").strip().lower(),
                int(current_ts),
            ),
        )
        cutoff = int(current_ts) - ACCOUNT_CHURN_RETENTION_SEC
        self._conn.execute(
            "DELETE FROM account_lifecycle_events WHERE created_at < ?",
            (cutoff,),
        )

    def _check_register_churn_locked(
        self,
        *,
        ip: str = "",
        clean_email: Optional[str] = None,
        current_ts: int,
    ) -> None:
        sec_policy = self._get_security_policy_locked()
        window_start = int(current_ts) - int(sec_policy["account_churn_window_sec"])
        ip_valid = _is_auto_blacklistable_ip(ip)
        iph = hash_ip(ip, self.secret) if ip_valid else ""
        masked = mask_ip_for_log(ip) if ip_valid else ""
        em_lower = str(clean_email or "").strip().lower()
        em_canon = canonicalize_email(em_lower) if em_lower else ""
        ip_whitelisted = ip_valid and self._is_ip_whitelisted_locked(ip)
        email_whitelisted = bool(em_lower) and self._is_email_whitelisted_locked(em_lower)

        ip_churn = False
        email_churn = False
        related_emails: list[str] = []

        if ip_valid and not ip_whitelisted:
            ip_rows = self._conn.execute(
                """
                SELECT event_type, email_lower FROM account_lifecycle_events
                WHERE ip_hash = ? AND created_at >= ?
                ORDER BY created_at ASC, id ASC
                """,
                (iph, window_start),
            ).fetchall()
            if _has_register_then_delete([str(r["event_type"]) for r in ip_rows]):
                ip_churn = True
                for r in ip_rows:
                    rel = str(r["email_lower"] or "").strip().lower()
                    if rel and rel not in related_emails and not self._is_email_whitelisted_locked(rel):
                        related_emails.append(rel)

        if em_canon and not email_whitelisted:
            em_rows = self._conn.execute(
                """
                SELECT event_type FROM account_lifecycle_events
                WHERE email_canonical = ? AND created_at >= ?
                ORDER BY created_at ASC, id ASC
                """,
                (em_canon, window_start),
            ).fetchall()
            if _has_register_then_delete([str(r["event_type"]) for r in em_rows]):
                email_churn = True

        if not ip_churn and not email_churn:
            return

        ip_blacklisted_applied = False
        if ip_valid and not ip_whitelisted:
            self._conn.execute(
                """
                INSERT OR REPLACE INTO ip_blacklist (ip_hash, ip_masked, reason, banned_count, created_at, expires_at)
                VALUES (?, ?, ?, 1, ?, NULL)
                """,
                (iph, masked, ACCOUNT_CHURN_REASON, int(current_ts)),
            )
            ip_blacklisted_applied = True
        email_blacklisted_applied = False
        if em_lower and not email_whitelisted:
            self._conn.execute(
                """
                INSERT OR REPLACE INTO email_blacklist (email_lower, email_canonical, reason, source_user_id, created_at)
                VALUES (?, ?, ?, NULL, ?)
                """,
                (em_lower, em_canon, ACCOUNT_CHURN_REASON, int(current_ts)),
            )
            email_blacklisted_applied = True
        for rel_em in related_emails:
            if self._is_email_whitelisted_locked(rel_em):
                continue
            rel_canon = canonicalize_email(rel_em)
            self._conn.execute(
                """
                INSERT OR IGNORE INTO email_blacklist (email_lower, email_canonical, reason, source_user_id, created_at)
                VALUES (?, ?, ?, NULL, ?)
                """,
                (rel_em, rel_canon, ACCOUNT_CHURN_REASON, int(current_ts)),
            )
        self._audit_locked(
            "account_churn_blacklisted",
            ip_hash=iph or None,
            detail=f"ip_churn={ip_churn} email_churn={email_churn} ip_bl={ip_blacklisted_applied} email_bl={email_blacklisted_applied}",
            current_ts=int(current_ts),
        )
        self._conn.commit()
        if ip_blacklisted_applied:
            self._refresh_ip_blacklist_cache_locked(force=True)

        notify_emails: list[str] = []
        seen_canon: set[str] = set()
        for cand in ([em_lower] if email_blacklisted_applied else []) + related_emails:
            c_low = str(cand or "").strip().lower()
            if not c_low or "@" not in c_low:
                continue
            c_can = canonicalize_email(c_low)
            if c_can in seen_canon:
                continue
            seen_canon.add(c_can)
            notify_emails.append(c_low)

        extra: dict[str, Any] = {
            "churn_blacklisted": True,
            "ip_blacklisted": ip_blacklisted_applied,
            "email_blacklisted": email_blacklisted_applied,
            "ip_masked": masked,
            "notify_emails": notify_emails,
            "blacklisted_at": int(current_ts),
            "appeal_email": SUPPORT_APPEAL_EMAIL,
        }
        if email_churn and em_lower:
            extra["code"] = "email_blacklisted"
            extra["field"] = "email"
        else:
            extra["code"] = "ip_blacklisted"
        raise AuthError(ACCOUNT_CHURN_BLACKLISTED_MSG, status_code=403, extra=extra)

    def check_register_churn(
        self,
        *,
        ip: str = "",
        email: Optional[str] = None,
        current_ts: Optional[int] = None,
    ) -> None:
        ts = now_ts() if current_ts is None else int(current_ts)
        clean_em = str(email or "").strip().lower() or None
        with self._lock:
            self._check_register_churn_locked(ip=ip, clean_email=clean_em, current_ts=ts)

    def _refresh_ip_blacklist_cache_locked(self, *, force: bool = False) -> None:
        now_m = time.monotonic()
        dv_row = self._conn.execute("PRAGMA data_version").fetchone()
        data_ver = int(dv_row[0]) if dv_row is not None else 0
        if (
            not force
            and data_ver == self._ip_blacklist_data_version
            and (now_m - self._ip_blacklist_loaded_at) < 30.0
        ):
            return
        ts = now_ts()
        rows = self._conn.execute(
            "SELECT ip_hash, ip_masked FROM ip_blacklist WHERE expires_at IS NULL OR expires_at > ?",
            (ts,),
        ).fetchall()
        cache: set[str] = set()
        nets: list[ipaddress.IPv4Network | ipaddress.IPv6Network] = []
        for r in rows:
            ih = str(r["ip_hash"] or "").strip()
            if not ih:
                continue
            cache.add(ih)
            if ih.startswith("cidr:"):
                try:
                    nets.append(ipaddress.ip_network(ih[5:], strict=False))
                except ValueError:
                    pass
        self._ip_blacklist_cache = cache
        self._ip_blacklist_nets = nets
        self._ip_blacklist_loaded_at = now_m
        self._ip_blacklist_data_version = data_ver

    def _refresh_ip_whitelist_cache_locked(self, *, force: bool = False) -> None:
        now_m = time.monotonic()
        dv_row = self._conn.execute("PRAGMA data_version").fetchone()
        data_ver = int(dv_row[0]) if dv_row is not None else 0
        if (
            not force
            and data_ver == self._ip_whitelist_data_version
            and (now_m - self._ip_whitelist_loaded_at) < 30.0
        ):
            return
        rows = self._conn.execute("SELECT ip_hash, ip_masked FROM ip_whitelist").fetchall()
        cache: set[str] = set()
        nets: list[ipaddress.IPv4Network | ipaddress.IPv6Network] = []
        for r in rows:
            ih = str(r["ip_hash"] or "").strip()
            if not ih:
                continue
            cache.add(ih)
            if ih.startswith("cidr:"):
                try:
                    nets.append(ipaddress.ip_network(ih[5:], strict=False))
                except ValueError:
                    pass
        self._ip_whitelist_cache = cache
        self._ip_whitelist_nets = nets
        self._ip_whitelist_loaded_at = now_m
        self._ip_whitelist_data_version = data_ver

    def _refresh_domain_rules_cache_locked(self, *, force: bool = False) -> None:
        dv_row = self._conn.execute("PRAGMA data_version").fetchone()
        data_ver = int(dv_row[0]) if dv_row is not None else 0
        if not force and data_ver == self._domain_rules_data_version:
            return
        wl_rows = self._conn.execute("SELECT domain FROM email_domain_whitelist").fetchall()
        bl_rows = self._conn.execute("SELECT domain FROM email_domain_blacklist").fetchall()
        self._domain_whitelist_cache = {str(r["domain"]).strip().lower() for r in wl_rows if r["domain"]}
        self._domain_blacklist_cache = {str(r["domain"]).strip().lower() for r in bl_rows if r["domain"]}
        self._domain_rules_data_version = data_ver

    def _is_ip_whitelisted_locked(self, ip_or_hash: str) -> bool:
        raw = str(ip_or_hash or "").strip()
        if not raw or raw.lower() in ("unknown", "testclient"):
            return False
        self._refresh_ip_whitelist_cache_locked()
        if raw in self._ip_whitelist_cache:
            return True
        iph = hash_ip(raw, self.secret)
        if iph in self._ip_whitelist_cache:
            return True
        if _ip_matches_nets(raw, self._ip_whitelist_nets):
            return True
        return False

    def is_ip_whitelisted(self, ip: str) -> bool:
        raw = str(ip or "").strip()
        if not raw or raw.lower() in ("unknown", "testclient"):
            return False
        with self._lock:
            return self._is_ip_whitelisted_locked(raw)

    def whitelist_ip(
        self,
        ip: str,
        *,
        note: str = "manual_whitelist",
        current_ts: Optional[int] = None,
    ) -> dict[str, Any]:
        is_cidr, norm = _parse_ip_or_cidr(ip)
        ts = now_ts() if current_ts is None else int(current_ts)
        if is_cidr:
            iph = f"cidr:{norm}"
            masked = norm
        else:
            iph = hash_ip(norm, self.secret)
            masked = mask_ip_for_log(norm)
        clean_note = str(note or "manual_whitelist").strip()[:200]
        with self._lock:
            self._conn.execute(
                """
                INSERT OR REPLACE INTO ip_whitelist (ip_hash, ip_masked, note, created_at)
                VALUES (?, ?, ?, ?)
                """,
                (iph, masked, clean_note, ts),
            )
            self._conn.execute(
                "DELETE FROM ip_blacklist WHERE ip_hash = ? OR ip_hash = ?",
                (iph, str(ip).strip()),
            )
            if not is_cidr:
                self._conn.execute(
                    "DELETE FROM account_lifecycle_events WHERE ip_hash = ? OR ip_hash = ?",
                    (iph, norm),
                )
            self._audit_locked("ip_whitelisted", ip_hash=iph, detail=f"{masked} {clean_note}", current_ts=ts)
            self._conn.commit()
            self._refresh_ip_whitelist_cache_locked(force=True)
            self._refresh_ip_blacklist_cache_locked(force=True)
        return {"ip_hash": iph, "ip_masked": masked, "is_cidr": is_cidr, "note": clean_note, "created_at": ts}

    def unwhitelist_ip(self, ip_or_hash: str, *, current_ts: Optional[int] = None) -> bool:
        raw = str(ip_or_hash or "").strip()
        if not raw:
            raise AuthError("请提供 IP 地址、CIDR 或 ip_hash")
        ts = now_ts() if current_ts is None else int(current_ts)
        candidates = {raw}
        if raw.startswith("cidr:"):
            try:
                candidates.add(f"cidr:{ipaddress.ip_network(raw[5:], strict=False)}")
            except ValueError:
                pass
        elif "/" in raw:
            try:
                candidates.add(f"cidr:{ipaddress.ip_network(raw, strict=False)}")
            except ValueError:
                pass
        else:
            candidates.add(hash_ip(raw, self.secret))
        cand_list = list(candidates)
        placeholders = ",".join("?" for _ in cand_list)
        with self._lock:
            cur = self._conn.execute(
                f"DELETE FROM ip_whitelist WHERE ip_hash IN ({placeholders})",
                cand_list,
            )
            removed = int(cur.rowcount or 0) > 0
            if removed:
                self._audit_locked("ip_unwhitelisted", ip_hash=cand_list[0], detail=raw[:64], current_ts=ts)
            self._conn.commit()
            self._refresh_ip_whitelist_cache_locked(force=True)
        return removed

    def _is_email_whitelisted_locked(self, email_lower: str) -> bool:
        clean = str(email_lower or "").strip().lower()
        if not clean:
            return False
        canon = canonicalize_email(clean)
        row = self._conn.execute(
            "SELECT 1 FROM email_whitelist WHERE email_canonical = ? OR email_lower = ?",
            (canon, clean),
        ).fetchone()
        return row is not None

    def is_email_whitelisted(self, email: str) -> bool:
        clean = str(email or "").strip().lower()
        if not clean:
            return False
        with self._lock:
            return self._is_email_whitelisted_locked(clean)

    def get_email_domain_rules(self) -> tuple[set[str], set[str]]:
        with self._lock:
            self._refresh_domain_rules_cache_locked()
            return set(self._domain_whitelist_cache), set(self._domain_blacklist_cache)

    def is_email_domain_whitelisted(self, domain: str) -> bool:
        d = str(domain or "").strip().lower().lstrip("@").strip(".")
        if not d:
            return False
        with self._lock:
            self._refresh_domain_rules_cache_locked()
            return _domain_matches_rules(d, self._domain_whitelist_cache)

    def is_email_domain_blacklisted(self, domain: str) -> bool:
        d = str(domain or "").strip().lower().lstrip("@").strip(".")
        if not d:
            return False
        with self._lock:
            self._refresh_domain_rules_cache_locked()
            if _domain_matches_rules(d, self._domain_whitelist_cache):
                return False
            return _domain_matches_rules(d, self._domain_blacklist_cache)

    def blacklist_email_domain(
        self,
        domain: str,
        *,
        reason: str = "manual_blacklist",
        current_ts: Optional[int] = None,
    ) -> dict[str, Any]:
        clean = _normalize_email_domain(domain)
        ts = now_ts() if current_ts is None else int(current_ts)
        clean_reason = str(reason or "manual_blacklist").strip()[:200]
        with self._lock:
            self._conn.execute(
                """
                INSERT OR REPLACE INTO email_domain_blacklist (domain, reason, created_at)
                VALUES (?, ?, ?)
                """,
                (clean, clean_reason, ts),
            )
            self._audit_locked("email_domain_blacklisted", detail=f"{clean} {clean_reason}", current_ts=ts)
            self._conn.commit()
            self._refresh_domain_rules_cache_locked(force=True)
            wl_override = _domain_matches_rules(clean, self._domain_whitelist_cache)
        return {"domain": clean, "reason": clean_reason, "whitelisted": wl_override, "created_at": ts}

    def unblacklist_email_domain(self, domain: str, *, current_ts: Optional[int] = None) -> bool:
        clean = _normalize_email_domain(domain)
        ts = now_ts() if current_ts is None else int(current_ts)
        with self._lock:
            cur = self._conn.execute("DELETE FROM email_domain_blacklist WHERE domain = ?", (clean,))
            removed = int(cur.rowcount or 0) > 0
            if removed:
                self._audit_locked("email_domain_unblacklisted", detail=clean, current_ts=ts)
            self._conn.commit()
            self._refresh_domain_rules_cache_locked(force=True)
        return removed

    def whitelist_email_domain(
        self,
        domain: str,
        *,
        note: str = "manual_whitelist",
        current_ts: Optional[int] = None,
    ) -> dict[str, Any]:
        clean = _normalize_email_domain(domain)
        ts = now_ts() if current_ts is None else int(current_ts)
        clean_note = str(note or "manual_whitelist").strip()[:200]
        with self._lock:
            self._conn.execute(
                """
                INSERT OR REPLACE INTO email_domain_whitelist (domain, note, created_at)
                VALUES (?, ?, ?)
                """,
                (clean, clean_note, ts),
            )
            self._conn.execute("DELETE FROM email_domain_blacklist WHERE domain = ?", (clean,))
            self._audit_locked("email_domain_whitelisted", detail=f"{clean} {clean_note}", current_ts=ts)
            self._conn.commit()
            self._refresh_domain_rules_cache_locked(force=True)
        return {"domain": clean, "note": clean_note, "created_at": ts}

    def unwhitelist_email_domain(self, domain: str, *, current_ts: Optional[int] = None) -> bool:
        clean = _normalize_email_domain(domain)
        ts = now_ts() if current_ts is None else int(current_ts)
        with self._lock:
            cur = self._conn.execute("DELETE FROM email_domain_whitelist WHERE domain = ?", (clean,))
            removed = int(cur.rowcount or 0) > 0
            if removed:
                self._audit_locked("email_domain_unwhitelisted", detail=clean, current_ts=ts)
            self._conn.commit()
            self._refresh_domain_rules_cache_locked(force=True)
        return removed

    def validate_email_for_policy(self, raw: Any) -> str:
        em = validate_email_syntax(raw)
        with self._lock:
            whitelisted = self._is_email_whitelisted_locked(em)
            self._refresh_domain_rules_cache_locked()
            allowed_domains = set(self._domain_whitelist_cache)
            blocked_domains = set(self._domain_blacklist_cache)
        try:
            delivery_email, _canonical = _email_policy.check_email_policy(
                em,
                whitelisted_email=whitelisted,
                allowed_domains=allowed_domains,
                blocked_domains=blocked_domains,
            )
            return delivery_email
        except _email_policy.EmailPolicyError as exc:
            raise AuthError(str(exc), status_code=400, extra={"code": exc.code, "field": exc.field}) from exc

    def blacklist_asn(
        self,
        asn: Any,
        *,
        reason: str = "manual_blacklist",
        current_ts: Optional[int] = None,
    ) -> dict[str, Any]:
        clean = _normalize_asn(asn)
        ts = now_ts() if current_ts is None else int(current_ts)
        clean_reason = str(reason or "manual_blacklist").strip()[:200]
        with self._lock:
            self._conn.execute(
                "INSERT OR REPLACE INTO asn_blacklist (asn, reason, created_at) VALUES (?, ?, ?)",
                (clean, clean_reason, ts),
            )
            self._audit_locked("asn_blacklisted", detail=f"AS{clean} {clean_reason}", current_ts=ts)
            self._conn.commit()
            wl_row = self._conn.execute("SELECT 1 FROM asn_whitelist WHERE asn = ?", (clean,)).fetchone()
        return {"asn": clean, "reason": clean_reason, "whitelisted": wl_row is not None, "created_at": ts}

    def unblacklist_asn(self, asn: Any, *, current_ts: Optional[int] = None) -> bool:
        clean = _normalize_asn(asn)
        ts = now_ts() if current_ts is None else int(current_ts)
        with self._lock:
            cur = self._conn.execute("DELETE FROM asn_blacklist WHERE asn = ?", (clean,))
            removed = int(cur.rowcount or 0) > 0
            if removed:
                self._audit_locked("asn_unblacklisted", detail=f"AS{clean}", current_ts=ts)
            self._conn.commit()
        return removed

    def whitelist_asn(
        self,
        asn: Any,
        *,
        note: str = "manual_whitelist",
        current_ts: Optional[int] = None,
    ) -> dict[str, Any]:
        clean = _normalize_asn(asn)
        ts = now_ts() if current_ts is None else int(current_ts)
        clean_note = str(note or "manual_whitelist").strip()[:200]
        with self._lock:
            self._conn.execute(
                "INSERT OR REPLACE INTO asn_whitelist (asn, note, created_at) VALUES (?, ?, ?)",
                (clean, clean_note, ts),
            )
            self._conn.execute("DELETE FROM asn_blacklist WHERE asn = ?", (clean,))
            self._audit_locked("asn_whitelisted", detail=f"AS{clean} {clean_note}", current_ts=ts)
            self._conn.commit()
        return {"asn": clean, "note": clean_note, "created_at": ts}

    def unwhitelist_asn(self, asn: Any, *, current_ts: Optional[int] = None) -> bool:
        clean = _normalize_asn(asn)
        ts = now_ts() if current_ts is None else int(current_ts)
        with self._lock:
            cur = self._conn.execute("DELETE FROM asn_whitelist WHERE asn = ?", (clean,))
            removed = int(cur.rowcount or 0) > 0
            if removed:
                self._audit_locked("asn_unwhitelisted", detail=f"AS{clean}", current_ts=ts)
            self._conn.commit()
        return removed

    def is_asn_whitelisted(self, asn: Any) -> bool:
        try:
            clean = _normalize_asn(asn)
        except AuthError:
            return False
        with self._lock:
            row = self._conn.execute("SELECT 1 FROM asn_whitelist WHERE asn = ?", (clean,)).fetchone()
            return row is not None

    def is_asn_blacklisted(self, asn: Any) -> bool:
        try:
            clean = _normalize_asn(asn)
        except AuthError:
            return False
        with self._lock:
            if self._conn.execute("SELECT 1 FROM asn_whitelist WHERE asn = ?", (clean,)).fetchone() is not None:
                return False
            return self._conn.execute("SELECT 1 FROM asn_blacklist WHERE asn = ?", (clean,)).fetchone() is not None

    def get_risk_policy_overrides(self) -> dict[str, list[str]]:
        with self._lock:
            self._refresh_ip_whitelist_cache_locked()
            self._refresh_ip_blacklist_cache_locked()
            ip_allow = [str(n) for n in self._ip_whitelist_nets]
            ip_block = [str(n) for n in self._ip_blacklist_nets]
            asn_allow = [
                str(r["asn"])
                for r in self._conn.execute("SELECT asn FROM asn_whitelist ORDER BY asn ASC").fetchall()
            ]
            asn_block = [
                str(r["asn"])
                for r in self._conn.execute("SELECT asn FROM asn_blacklist ORDER BY asn ASC").fetchall()
            ]
        return {
            "ip_allow_cidrs": ip_allow,
            "ip_block_cidrs": ip_block,
            "asn_allow": asn_allow,
            "asn_block": asn_block,
        }

    def whitelist_email(
        self,
        email: str,
        *,
        note: str = "manual_whitelist",
        current_ts: Optional[int] = None,
    ) -> dict[str, Any]:
        clean = str(email or "").strip().lower()
        if not clean or "@" not in clean:
            raise AuthError("请提供有效邮箱地址")
        canon = canonicalize_email(clean)
        ts = now_ts() if current_ts is None else int(current_ts)
        clean_note = str(note or "manual_whitelist").strip()[:200]
        with self._lock:
            self._conn.execute(
                """
                INSERT OR REPLACE INTO email_whitelist (email_lower, email_canonical, note, created_at)
                VALUES (?, ?, ?, ?)
                """,
                (clean, canon, clean_note, ts),
            )
            self._conn.execute(
                "DELETE FROM email_blacklist WHERE email_canonical = ? OR email_lower = ?",
                (canon, clean),
            )
            self._conn.execute(
                "DELETE FROM account_lifecycle_events WHERE email_canonical = ? OR email_lower = ?",
                (canon, clean),
            )
            self._audit_locked("email_whitelisted", detail=clean_note, current_ts=ts)
            self._conn.commit()
        return {"email_lower": clean, "email_canonical": canon, "note": clean_note, "created_at": ts}

    def unwhitelist_email(self, email: str, *, current_ts: Optional[int] = None) -> bool:
        clean = str(email or "").strip().lower()
        if not clean:
            raise AuthError("请提供邮箱地址")
        canon = canonicalize_email(clean)
        ts = now_ts() if current_ts is None else int(current_ts)
        with self._lock:
            cur = self._conn.execute(
                "DELETE FROM email_whitelist WHERE email_canonical = ? OR email_lower = ?",
                (canon, clean),
            )
            removed = int(cur.rowcount or 0) > 0
            if removed:
                self._audit_locked("email_unwhitelisted", detail="manual", current_ts=ts)
            self._conn.commit()
        return removed

    def _is_user_whitelisted_locked(self, user_id: str) -> bool:
        uid = str(user_id or "").strip()
        if not uid:
            return False
        row = self._conn.execute(
            "SELECT 1 FROM user_whitelist WHERE user_id = ?",
            (uid,),
        ).fetchone()
        return row is not None

    def is_user_whitelisted(self, user_id: str) -> bool:
        with self._lock:
            return self._is_user_whitelisted_locked(user_id)

    def whitelist_user(
        self,
        identifier: str,
        *,
        note: str = "manual_whitelist",
        unban: bool = False,
        current_ts: Optional[int] = None,
    ) -> dict[str, Any]:
        ts = now_ts() if current_ts is None else int(current_ts)
        clean_note = str(note or "manual_whitelist").strip()[:200]
        unbanned = False
        with self._lock:
            user = self.find_user_by_identifier(identifier)
            if not user:
                raise AuthError("未找到指定用户", status_code=404)
            uid = str(user["user_id"])
            self._conn.execute(
                """
                INSERT OR REPLACE INTO user_whitelist (user_id, note, created_at)
                VALUES (?, ?, ?)
                """,
                (uid, clean_note, ts),
            )
            self._audit_locked("user_whitelisted", user_id=uid, detail=clean_note, current_ts=ts)
            self._conn.commit()
            was_banned = user["banned_at"] is not None
        if unban and was_banned:
            self.unban_user(user_id=uid, actor="admin:whitelist", current_ts=ts)
            unbanned = True
        return {
            "user_id": uid,
            "username": str(user["username"]),
            "email": user["email"] or None,
            "note": clean_note,
            "unbanned": unbanned,
            "created_at": ts,
        }

    def unwhitelist_user(self, identifier: str, *, current_ts: Optional[int] = None) -> bool:
        raw = str(identifier or "").strip()
        if not raw:
            raise AuthError("请提供用户名、ID 或邮箱")
        ts = now_ts() if current_ts is None else int(current_ts)
        with self._lock:
            user = self.find_user_by_identifier(raw)
            uid = str(user["user_id"]) if user else raw
            cur = self._conn.execute("DELETE FROM user_whitelist WHERE user_id = ?", (uid,))
            removed = int(cur.rowcount or 0) > 0
            if removed:
                self._audit_locked("user_unwhitelisted", user_id=uid, detail="manual", current_ts=ts)
            self._conn.commit()
        return removed

    def list_whitelists(self, *, limit: int = 100) -> dict[str, list[dict[str, Any]]]:
        lim = max(1, min(int(limit), 500))
        with self._lock:
            whitelisted_users = [
                {
                    "user_id": str(r["user_id"]),
                    "username": str(r["username"] or ""),
                    "email": r["email"],
                    "note": str(r["note"] or ""),
                    "created_at": int(r["created_at"]),
                }
                for r in self._conn.execute(
                    """
                    SELECT w.user_id, u.username, u.email, w.note, w.created_at
                    FROM user_whitelist w
                    LEFT JOIN users u ON u.user_id = w.user_id
                    ORDER BY w.created_at DESC
                    LIMIT ?
                    """,
                    (lim,),
                ).fetchall()
            ]
            ip_wl = [
                {
                    "ip_hash": str(r["ip_hash"]),
                    "ip_masked": str(r["ip_masked"] or ""),
                    "is_cidr": str(r["ip_hash"] or "").startswith("cidr:"),
                    "note": str(r["note"] or ""),
                    "created_at": int(r["created_at"]),
                }
                for r in self._conn.execute(
                    "SELECT ip_hash, ip_masked, note, created_at FROM ip_whitelist ORDER BY created_at DESC LIMIT ?",
                    (lim,),
                ).fetchall()
            ]
            email_wl = [
                {
                    "email_lower": str(r["email_lower"]),
                    "note": str(r["note"] or ""),
                    "created_at": int(r["created_at"]),
                }
                for r in self._conn.execute(
                    "SELECT email_lower, note, created_at FROM email_whitelist ORDER BY created_at DESC LIMIT ?",
                    (lim,),
                ).fetchall()
            ]
            email_domain_wl = [
                {
                    "domain": str(r["domain"]),
                    "note": str(r["note"] or ""),
                    "created_at": int(r["created_at"]),
                }
                for r in self._conn.execute(
                    "SELECT domain, note, created_at FROM email_domain_whitelist ORDER BY created_at DESC LIMIT ?",
                    (lim,),
                ).fetchall()
            ]
            asn_wl = [
                {
                    "asn": str(r["asn"]),
                    "note": str(r["note"] or ""),
                    "created_at": int(r["created_at"]),
                }
                for r in self._conn.execute(
                    "SELECT asn, note, created_at FROM asn_whitelist ORDER BY created_at DESC LIMIT ?",
                    (lim,),
                ).fetchall()
            ]
        return {
            "whitelisted_users": whitelisted_users,
            "ip_whitelist": ip_wl,
            "email_whitelist": email_wl,
            "email_domain_whitelist": email_domain_wl,
            "asn_whitelist": asn_wl,
        }

    def is_ip_blacklisted(self, ip: str) -> bool:
        raw = str(ip or "").strip()
        if not raw or raw.lower() in ("unknown", "testclient"):
            return False
        iph = hash_ip(raw, self.secret)
        with self._lock:
            self._refresh_ip_whitelist_cache_locked()
            if iph in self._ip_whitelist_cache or raw in self._ip_whitelist_cache or _ip_matches_nets(raw, self._ip_whitelist_nets):
                return False
            self._refresh_ip_blacklist_cache_locked()
            return (
                iph in self._ip_blacklist_cache
                or raw in self._ip_blacklist_cache
                or _ip_matches_nets(raw, self._ip_blacklist_nets)
            )

    def blacklist_ip(
        self,
        ip: str,
        *,
        reason: str = "manual_blacklist",
        banned_count: int = IP_BLACKLIST_BAN_THRESHOLD,
        current_ts: Optional[int] = None,
    ) -> dict[str, Any]:
        is_cidr, norm = _parse_ip_or_cidr(ip)
        ts = now_ts() if current_ts is None else int(current_ts)
        if is_cidr:
            iph = f"cidr:{norm}"
            masked = norm
        else:
            iph = hash_ip(norm, self.secret)
            masked = mask_ip_for_log(norm)
        clean_reason = str(reason or "manual_blacklist").strip()[:200]
        with self._lock:
            self._conn.execute(
                """
                INSERT OR REPLACE INTO ip_blacklist (ip_hash, ip_masked, reason, banned_count, created_at, expires_at)
                VALUES (?, ?, ?, ?, ?, NULL)
                """,
                (iph, masked, clean_reason, int(banned_count), ts),
            )
            self._audit_locked("ip_blacklisted", ip_hash=iph, detail=f"{masked} {clean_reason}", current_ts=ts)
            self._conn.commit()
            self._refresh_ip_blacklist_cache_locked(force=True)
            self._refresh_ip_whitelist_cache_locked()
            wl_override = (
                iph in self._ip_whitelist_cache
                or (not is_cidr and _ip_matches_nets(norm, self._ip_whitelist_nets))
            )
        return {
            "ip_hash": iph,
            "ip_masked": masked,
            "is_cidr": is_cidr,
            "reason": clean_reason,
            "whitelisted": wl_override,
            "created_at": ts,
        }

    def unblacklist_ip(self, ip_or_hash: str, *, current_ts: Optional[int] = None) -> bool:
        raw = str(ip_or_hash or "").strip()
        if not raw:
            raise AuthError("请提供 IP 地址、CIDR 或 ip_hash")
        ts = now_ts() if current_ts is None else int(current_ts)
        candidates = {raw}
        is_cidr = raw.startswith("cidr:") or "/" in raw
        if raw.startswith("cidr:"):
            try:
                candidates.add(f"cidr:{ipaddress.ip_network(raw[5:], strict=False)}")
            except ValueError:
                pass
        elif "/" in raw:
            try:
                candidates.add(f"cidr:{ipaddress.ip_network(raw, strict=False)}")
            except ValueError:
                pass
        else:
            candidates.add(hash_ip(raw, self.secret))
        cand_list = list(candidates)
        placeholders = ",".join("?" for _ in cand_list)
        with self._lock:
            cur = self._conn.execute(
                f"DELETE FROM ip_blacklist WHERE ip_hash IN ({placeholders})",
                cand_list,
            )
            removed = int(cur.rowcount or 0) > 0
            ev_removed = 0
            if not is_cidr:
                ev_cur = self._conn.execute(
                    f"DELETE FROM account_lifecycle_events WHERE ip_hash IN ({placeholders})",
                    cand_list,
                )
                ev_removed = int(ev_cur.rowcount or 0)
            if removed or ev_removed > 0:
                self._audit_locked("ip_unblacklisted", ip_hash=cand_list[0], detail=raw[:64], current_ts=ts)
            self._conn.commit()
            self._refresh_ip_blacklist_cache_locked(force=True)
        return removed

    def _is_email_blacklisted_locked(self, email_lower: str) -> bool:
        clean = str(email_lower or "").strip().lower()
        if not clean:
            return False
        if self._is_email_whitelisted_locked(clean):
            return False
        canon = canonicalize_email(clean)
        row = self._conn.execute(
            "SELECT 1 FROM email_blacklist WHERE email_canonical = ? OR email_lower = ?",
            (canon, clean),
        ).fetchone()
        return row is not None

    def is_email_blacklisted(self, email: str) -> bool:
        clean = str(email or "").strip().lower()
        if not clean:
            return False
        with self._lock:
            return self._is_email_blacklisted_locked(clean)

    def blacklist_email(
        self,
        email: str,
        *,
        reason: str = "manual_blacklist",
        source_user_id: Optional[str] = None,
        current_ts: Optional[int] = None,
    ) -> dict[str, Any]:
        clean = str(email or "").strip().lower()
        if not clean or "@" not in clean:
            raise AuthError("请提供有效邮箱地址")
        canon = canonicalize_email(clean)
        ts = now_ts() if current_ts is None else int(current_ts)
        clean_reason = str(reason or "manual_blacklist").strip()[:200]
        with self._lock:
            self._conn.execute(
                """
                INSERT OR REPLACE INTO email_blacklist (email_lower, email_canonical, reason, source_user_id, created_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (clean, canon, clean_reason, source_user_id, ts),
            )
            self._audit_locked("email_blacklisted", user_id=source_user_id, detail=clean_reason, current_ts=ts)
            self._conn.commit()
            whitelisted = self._is_email_whitelisted_locked(clean)
        return {
            "email_lower": clean,
            "email_canonical": canon,
            "reason": clean_reason,
            "whitelisted": whitelisted,
            "created_at": ts,
        }

    def unblacklist_email(self, email: str, *, current_ts: Optional[int] = None) -> bool:
        clean = str(email or "").strip().lower()
        if not clean:
            raise AuthError("请提供邮箱地址")
        canon = canonicalize_email(clean)
        ts = now_ts() if current_ts is None else int(current_ts)
        with self._lock:
            cur = self._conn.execute(
                "DELETE FROM email_blacklist WHERE email_canonical = ? OR email_lower = ?",
                (canon, clean),
            )
            removed = int(cur.rowcount or 0) > 0
            ev_cur = self._conn.execute(
                "DELETE FROM account_lifecycle_events WHERE email_canonical = ? OR email_lower = ?",
                (canon, clean),
            )
            if removed or int(ev_cur.rowcount or 0) > 0:
                self._audit_locked("email_unblacklisted", detail="manual", current_ts=ts)
            self._conn.commit()
        return removed

    def ban_user(
        self,
        *,
        user_id: str,
        reason: str,
        actor: str = "system",
        trigger_ip: str = "",
        current_ts: Optional[int] = None,
    ) -> dict[str, Any]:
        ts = now_ts() if current_ts is None else int(current_ts)
        uid = str(user_id)
        clean_reason = str(reason or "违反使用规范").strip()[:240]
        clean_actor = str(actor or "system").strip()[:64]
        raw_ip = str(trigger_ip or "").strip()
        trigger_ip_hash = (
            hash_ip(raw_ip, self.secret)
            if raw_ip and raw_ip.lower() not in ("unknown", "testclient")
            else ""
        )
        masked_ip = mask_ip_for_log(raw_ip) if trigger_ip_hash else ""
        ip_blacklisted = False
        strike_count = 0
        with self._lock:
            user = self._conn.execute("SELECT * FROM users WHERE user_id = ?", (uid,)).fetchone()
            if not user:
                raise AuthError("未找到指定用户", status_code=404)
            if clean_actor.startswith("system:") and self._is_user_whitelisted_locked(uid):
                return {
                    "user_id": uid,
                    "username": str(user["username"]),
                    "email": str(user["email"] or user["email_lower"] or "").strip() or None,
                    "reason": clean_reason,
                    "actor": clean_actor,
                    "banned_at": None,
                    "already_banned": False,
                    "skipped_whitelisted": True,
                    "ip_hash": trigger_ip_hash or None,
                    "ip_strike_count": 0,
                    "ip_blacklisted": False,
                }
            if not trigger_ip_hash:
                sess = self._conn.execute(
                    "SELECT ip_hash FROM sessions WHERE user_id = ? AND ip_hash IS NOT NULL AND ip_hash != '' ORDER BY created_at DESC LIMIT 1",
                    (uid,),
                ).fetchone()
                if sess and sess["ip_hash"]:
                    trigger_ip_hash = str(sess["ip_hash"])
            already_banned = user["banned_at"] is not None
            self._conn.execute(
                """
                UPDATE users
                SET banned_at = COALESCE(banned_at, ?),
                    ban_reason = ?,
                    banned_by = ?,
                    ban_ip_hash = COALESCE(NULLIF(?, ''), ban_ip_hash),
                    updated_at = ?
                WHERE user_id = ?
                """,
                (ts, clean_reason, clean_actor, trigger_ip_hash, ts, uid),
            )
            self._conn.execute(
                "UPDATE sessions SET revoked_at = ?, revoked_reason = ? WHERE user_id = ? AND revoked_at IS NULL",
                (ts, SESSION_REVOKED_REASON_BANNED, uid),
            )
            if trigger_ip_hash and not self._is_ip_whitelisted_locked(trigger_ip_hash):
                self._conn.execute(
                    """
                    INSERT OR IGNORE INTO ip_ban_strikes (ip_hash, ip_masked, user_id, reason, created_at)
                    VALUES (?, ?, ?, ?, ?)
                    """,
                    (trigger_ip_hash, masked_ip, uid, clean_reason, ts),
                )
                cnt_row = self._conn.execute(
                    "SELECT COUNT(DISTINCT user_id) AS c FROM ip_ban_strikes WHERE ip_hash = ?",
                    (trigger_ip_hash,),
                ).fetchone()
                strike_count = int(cnt_row["c"] if cnt_row else 0)
                if strike_count >= IP_BLACKLIST_BAN_THRESHOLD:
                    self._conn.execute(
                        """
                        INSERT OR REPLACE INTO ip_blacklist (ip_hash, ip_masked, reason, banned_count, created_at, expires_at)
                        VALUES (?, ?, ?, ?, ?, NULL)
                        """,
                        (
                            trigger_ip_hash,
                            masked_ip,
                            f"同一 IP 累计封禁 {strike_count} 个账号自动拉黑",
                            strike_count,
                            ts,
                        ),
                    )
                    ip_blacklisted = True
            self._audit_locked(
                "user_banned",
                user_id=uid,
                ip_hash=trigger_ip_hash or None,
                detail=f"actor={clean_actor} reason={clean_reason} ip_strikes={strike_count} ip_blacklisted={ip_blacklisted}",
                current_ts=ts,
            )
            self._conn.commit()
            if ip_blacklisted:
                self._refresh_ip_blacklist_cache_locked(force=True)
            return {
                "user_id": uid,
                "username": str(user["username"]),
                "email": str(user["email"] or user["email_lower"] or "").strip() or None,
                "reason": clean_reason,
                "actor": clean_actor,
                "banned_at": int(user["banned_at"] or ts),
                "already_banned": already_banned,
                "ip_hash": trigger_ip_hash or None,
                "ip_strike_count": strike_count,
                "ip_blacklisted": ip_blacklisted,
            }

    def unban_user(
        self,
        *,
        user_id: str,
        actor: str = "admin",
        current_ts: Optional[int] = None,
    ) -> dict[str, Any]:
        ts = now_ts() if current_ts is None else int(current_ts)
        uid = str(user_id)
        with self._lock:
            user = self._conn.execute("SELECT * FROM users WHERE user_id = ?", (uid,)).fetchone()
            if not user:
                raise AuthError("未找到指定用户", status_code=404)
            was_banned = user["banned_at"] is not None
            strike_rows = self._conn.execute(
                "SELECT DISTINCT ip_hash FROM ip_ban_strikes WHERE user_id = ?",
                (uid,),
            ).fetchall()
            affected_ips = [str(r["ip_hash"]) for r in strike_rows if r["ip_hash"]]
            self._conn.execute(
                """
                UPDATE users
                SET banned_at = NULL, ban_reason = NULL, banned_by = NULL, ban_ip_hash = NULL, updated_at = ?
                WHERE user_id = ?
                """,
                (ts, uid),
            )
            self._conn.execute("DELETE FROM user_ip_activity WHERE user_id = ?", (uid,))
            self._conn.execute("DELETE FROM user_device_activity WHERE user_id = ?", (uid,))
            self._conn.execute("DELETE FROM ip_ban_strikes WHERE user_id = ?", (uid,))
            lifted_ips: list[str] = []
            for iph in affected_ips:
                cnt_row = self._conn.execute(
                    "SELECT COUNT(DISTINCT user_id) AS c FROM ip_ban_strikes WHERE ip_hash = ?",
                    (iph,),
                ).fetchone()
                remaining = int(cnt_row["c"] if cnt_row else 0)
                if remaining < IP_BLACKLIST_BAN_THRESHOLD:
                    cur = self._conn.execute(
                        "DELETE FROM ip_blacklist WHERE ip_hash = ? AND reason LIKE '同一 IP 累计封禁%'",
                        (iph,),
                    )
                    if int(cur.rowcount or 0) > 0:
                        lifted_ips.append(iph)
            self._audit_locked("user_unbanned", user_id=uid, detail=f"actor={actor} lifted_ips={len(lifted_ips)}", current_ts=ts)
            self._conn.commit()
            if lifted_ips:
                self._refresh_ip_blacklist_cache_locked(force=True)
            return {
                "user_id": uid,
                "username": str(user["username"]),
                "email": str(user["email"] or user["email_lower"] or "").strip() or None,
                "unbanned_at": ts,
                "was_banned": was_banned,
                "lifted_ip_hashes": lifted_ips,
            }

    def _get_security_policy_locked(self) -> dict[str, Any]:
        defaults: dict[str, Any] = {
            "ip_jump_ban_enabled": os.environ.get("IP_JUMP_BAN_ENABLED", "1").strip().lower() not in ("0", "false", "no", "off"),
            "device_share_ban_enabled": os.environ.get("DEVICE_SHARE_BAN_ENABLED", "1").strip().lower() not in ("0", "false", "no", "off"),
            "ip_jump_ban_distinct_buckets": _ip_jump_ban_threshold(),
            "ip_daily_ban_distinct_buckets": _ip_daily_ban_threshold(),
            "device_share_ban_distinct": _device_share_ban_threshold(),
            "account_churn_window_sec": _account_churn_window_sec(),
        }
        overrides: dict[str, Any] = {}
        row = self._conn.execute(
            "SELECT value FROM system_settings WHERE key = 'security_policy_json'"
        ).fetchone()
        if row and row["value"]:
            try:
                parsed = json.loads(str(row["value"]))
                if isinstance(parsed, dict):
                    overrides = parsed
            except (ValueError, TypeError):
                overrides = {}
        eff = dict(defaults)
        for k, v in overrides.items():
            if k in eff:
                eff[k] = v
        eff["has_overrides"] = bool(overrides)
        eff["overrides"] = overrides
        return eff

    def get_security_policy(self) -> dict[str, Any]:
        with self._lock:
            return self._get_security_policy_locked()

    def set_security_policy(
        self,
        patch: Mapping[str, Any],
        *,
        actor: str = "admin",
        current_ts: Optional[int] = None,
    ) -> dict[str, Any]:
        if not isinstance(patch, Mapping):
            raise AuthError("安全策略配置必须为对象")
        ts = now_ts() if current_ts is None else int(current_ts)
        bool_keys = ("ip_jump_ban_enabled", "device_share_ban_enabled")
        int_bounds = {
            "ip_jump_ban_distinct_buckets": (2, 100),
            "ip_daily_ban_distinct_buckets": (3, 500),
            "device_share_ban_distinct": (2, 100),
            "account_churn_window_sec": (60, 30 * 86400),
        }
        with self._lock:
            cur_policy = self._get_security_policy_locked()
            overrides = dict(cur_policy.get("overrides") or {})
            for key, raw in patch.items():
                if key in bool_keys:
                    if not isinstance(raw, bool):
                        raise AuthError(f"字段 {key} 必须是布尔值")
                    overrides[key] = raw
                elif key in int_bounds:
                    if isinstance(raw, bool):
                        raise AuthError(f"字段 {key} 必须是整数")
                    try:
                        val = int(raw)
                    except (TypeError, ValueError) as exc:
                        raise AuthError(f"字段 {key} 必须是整数") from exc
                    lo, hi = int_bounds[key]
                    if val < lo or val > hi:
                        raise AuthError(f"字段 {key} 取值范围为 {lo}–{hi}")
                    overrides[key] = val
                elif key == "reset" and raw is True:
                    overrides = {}
                    break
                else:
                    raise AuthError(f"不支持的安全策略字段：{key}")
            if overrides:
                self._conn.execute(
                    """
                    INSERT OR REPLACE INTO system_settings (key, value, updated_at)
                    VALUES ('security_policy_json', ?, ?)
                    """,
                    (json.dumps(overrides, ensure_ascii=False), ts),
                )
            else:
                self._conn.execute("DELETE FROM system_settings WHERE key = 'security_policy_json'")
            self._audit_locked("security_policy_updated", detail=f"actor={actor} keys={','.join(sorted(overrides.keys())) or 'reset'}", current_ts=ts)
            self._conn.commit()
            return self._get_security_policy_locked()

    def reset_security_policy(self, *, actor: str = "admin", current_ts: Optional[int] = None) -> dict[str, Any]:
        ts = now_ts() if current_ts is None else int(current_ts)
        with self._lock:
            self._conn.execute("DELETE FROM system_settings WHERE key = 'security_policy_json'")
            self._audit_locked("security_policy_reset", detail=f"actor={actor}", current_ts=ts)
            self._conn.commit()
            return self._get_security_policy_locked()

    def record_user_ip_event(
        self,
        *,
        user_id: str,
        ip: str,
        event_type: str = "login",
        current_ts: Optional[int] = None,
    ) -> None:
        """Unconditionally record raw client IP on register/login (including whitelisted IPs)."""
        raw_ip = (ip or "").strip()
        if not raw_ip:
            return
        raw_ip = raw_ip[:128]
        ts = now_ts() if current_ts is None else int(current_ts)
        uid = str(user_id)
        ev = (event_type or "login").strip()[:32]
        with self._lock:
            if ev == "register":
                self._conn.execute(
                    "UPDATE users SET register_ip = COALESCE(NULLIF(register_ip, ''), ?) WHERE user_id = ?",
                    (raw_ip, uid),
                )
            else:
                self._conn.execute(
                    "UPDATE users SET last_login_ip = ?, last_login_at = ? WHERE user_id = ?",
                    (raw_ip, ts, uid),
                )
            self._conn.execute(
                "INSERT INTO user_ip_history (user_id, ip, event_type, created_at) VALUES (?, ?, ?, ?)",
                (uid, raw_ip, ev, ts),
            )
            # Cap per-user history to last 200 entries
            self._conn.execute(
                """
                DELETE FROM user_ip_history
                WHERE user_id = ? AND id NOT IN (
                    SELECT id FROM user_ip_history WHERE user_id = ? ORDER BY id DESC LIMIT 200
                )
                """,
                (uid, uid),
            )
            self._conn.commit()

    def record_user_ip_and_check_jump(
        self,
        *,
        user_id: str,
        ip: str,
        ua: str = "",
        device_id: str = "",
        current_ts: Optional[int] = None,
    ) -> Optional[dict[str, Any]]:
        """记录用户网络段与设备活动，执行宽松的一人一号检测（白名单与测试账号免检）。"""
        sec_policy = self.get_security_policy()
        ip_jump_enabled = bool(sec_policy["ip_jump_ban_enabled"])
        device_share_enabled = bool(sec_policy["device_share_ban_enabled"])
        ip_jump_limit = int(sec_policy["ip_jump_ban_distinct_buckets"])
        ip_daily_limit = int(sec_policy["ip_daily_ban_distinct_buckets"])
        device_share_limit = int(sec_policy["device_share_ban_distinct"])
        bucket = normalize_ip_bucket(ip)
        dev_hash, dev_label = normalize_device_fingerprint(ua=ua, device_id=device_id, secret=self.secret)
        if not bucket and not dev_hash:
            return None
        ts = now_ts() if current_ts is None else int(current_ts)
        uid = str(user_id)
        iph = hash_ip(ip, self.secret) if bucket else ""
        distinct_30m = 0
        distinct_24h = 0
        distinct_devices_24h = 0
        with self._lock:
            user = self._conn.execute(
                "SELECT user_id, username, banned_at FROM users WHERE user_id = ?",
                (uid,),
            ).fetchone()
            if not user or user["banned_at"] is not None:
                return None
            if str(user["username"] or "") in PERMANENT_PRO_USERNAMES:
                return None
            if self._is_user_whitelisted_locked(uid):
                return None
            if ip and self._is_ip_whitelisted_locked(ip):
                return None
            if ip_jump_enabled and bucket:
                recent_same = self._conn.execute(
                    """
                    SELECT 1 FROM user_ip_activity
                    WHERE user_id = ? AND ip_bucket = ? AND seen_at >= ?
                    LIMIT 1
                    """,
                    (uid, bucket, ts - 60),
                ).fetchone()
                if not recent_same:
                    self._conn.execute(
                        """
                        INSERT INTO user_ip_activity (user_id, ip_bucket, ip_hash, seen_at)
                        VALUES (?, ?, ?, ?)
                        """,
                        (uid, bucket, iph, ts),
                    )
                    self._conn.execute(
                        "DELETE FROM user_ip_activity WHERE seen_at < ?",
                        (ts - IP_DAILY_WINDOW_SEC,),
                    )
                cnt_30m = self._conn.execute(
                    """
                    SELECT COUNT(DISTINCT ip_bucket) AS c
                    FROM user_ip_activity
                    WHERE user_id = ? AND seen_at >= ?
                    """,
                    (uid, ts - IP_JUMP_WINDOW_SEC),
                ).fetchone()
                distinct_30m = int(cnt_30m["c"] if cnt_30m else 0)
                cnt_24h = self._conn.execute(
                    """
                    SELECT COUNT(DISTINCT ip_bucket) AS c
                    FROM user_ip_activity
                    WHERE user_id = ? AND seen_at >= ?
                    """,
                    (uid, ts - IP_DAILY_WINDOW_SEC),
                ).fetchone()
                distinct_24h = int(cnt_24h["c"] if cnt_24h else 0)
            if device_share_enabled and dev_hash:
                recent_dev = self._conn.execute(
                    """
                    SELECT 1 FROM user_device_activity
                    WHERE user_id = ? AND device_hash = ? AND seen_at >= ?
                    LIMIT 1
                    """,
                    (uid, dev_hash, ts - 60),
                ).fetchone()
                if not recent_dev:
                    self._conn.execute(
                        """
                        INSERT INTO user_device_activity (user_id, device_hash, device_label, ip_bucket, seen_at)
                        VALUES (?, ?, ?, ?, ?)
                        """,
                        (uid, dev_hash, dev_label, bucket, ts),
                    )
                    self._conn.execute(
                        "DELETE FROM user_device_activity WHERE seen_at < ?",
                        (ts - DEVICE_SHARE_WINDOW_SEC,),
                    )
                dev_cnt = self._conn.execute(
                    """
                    SELECT COUNT(DISTINCT device_hash) AS c
                    FROM user_device_activity
                    WHERE user_id = ? AND seen_at >= ?
                    """,
                    (uid, ts - DEVICE_SHARE_WINDOW_SEC),
                ).fetchone()
                distinct_devices_24h = int(dev_cnt["c"] if dev_cnt else 0)
            self._conn.commit()
        if ip_jump_enabled and distinct_30m >= ip_jump_limit:
            return self.ban_user(
                user_id=uid,
                reason="检测到短时间内在多个不同网络环境频繁切换，疑似多人共享账号",
                actor="system:ip_jump",
                trigger_ip=ip,
                current_ts=ts,
            )
        if ip_jump_enabled and distinct_24h >= ip_daily_limit:
            return self.ban_user(
                user_id=uid,
                reason="检测到单日内在过多不同网络环境登录使用，疑似多人共享账号",
                actor="system:ip_daily",
                trigger_ip=ip,
                current_ts=ts,
            )
        if device_share_enabled and distinct_devices_24h >= device_share_limit:
            return self.ban_user(
                user_id=uid,
                reason="检测到短期内在过多不同设备上登录使用，疑似多人共享账号",
                actor="system:device_share",
                trigger_ip=ip,
                current_ts=ts,
            )
        return None

    def list_bans_and_blacklists(self, *, limit: int = 100) -> dict[str, list[dict[str, Any]]]:
        lim = max(1, min(int(limit), 500))
        with self._lock:
            banned_users = [
                {
                    "user_id": str(r["user_id"]),
                    "username": str(r["username"]),
                    "email": r["email"],
                    "banned_at": int(r["banned_at"]),
                    "ban_reason": str(r["ban_reason"] or ""),
                    "banned_by": str(r["banned_by"] or ""),
                }
                for r in self._conn.execute(
                    "SELECT user_id, username, email, banned_at, ban_reason, banned_by FROM users WHERE banned_at IS NOT NULL ORDER BY banned_at DESC LIMIT ?",
                    (lim,),
                ).fetchall()
            ]
            ip_bl = [
                {
                    "ip_hash": str(r["ip_hash"]),
                    "ip_masked": str(r["ip_masked"] or ""),
                    "is_cidr": str(r["ip_hash"] or "").startswith("cidr:"),
                    "reason": str(r["reason"] or ""),
                    "banned_count": int(r["banned_count"] or 0),
                    "created_at": int(r["created_at"]),
                }
                for r in self._conn.execute(
                    "SELECT ip_hash, ip_masked, reason, banned_count, created_at FROM ip_blacklist ORDER BY created_at DESC LIMIT ?",
                    (lim,),
                ).fetchall()
            ]
            email_bl = [
                {
                    "email_lower": str(r["email_lower"]),
                    "reason": str(r["reason"] or ""),
                    "source_user_id": r["source_user_id"],
                    "created_at": int(r["created_at"]),
                }
                for r in self._conn.execute(
                    "SELECT email_lower, reason, source_user_id, created_at FROM email_blacklist ORDER BY created_at DESC LIMIT ?",
                    (lim,),
                ).fetchall()
            ]
            email_domain_bl = [
                {
                    "domain": str(r["domain"]),
                    "reason": str(r["reason"] or ""),
                    "created_at": int(r["created_at"]),
                }
                for r in self._conn.execute(
                    "SELECT domain, reason, created_at FROM email_domain_blacklist ORDER BY created_at DESC LIMIT ?",
                    (lim,),
                ).fetchall()
            ]
            asn_bl = [
                {
                    "asn": str(r["asn"]),
                    "reason": str(r["reason"] or ""),
                    "created_at": int(r["created_at"]),
                }
                for r in self._conn.execute(
                    "SELECT asn, reason, created_at FROM asn_blacklist ORDER BY created_at DESC LIMIT ?",
                    (lim,),
                ).fetchall()
            ]
        return {
            "banned_users": banned_users,
            "ip_blacklist": ip_bl,
            "email_blacklist": email_bl,
            "email_domain_blacklist": email_domain_bl,
            "asn_blacklist": asn_bl,
        }

    def list_users(
        self,
        *,
        query: str = "",
        limit: int = 50,
        offset: int = 0,
        pro_only: bool = False,
        banned_only: bool = False,
        avatar_base_url: str = "",
    ) -> dict[str, Any]:
        lim = max(1, min(int(limit), 200))
        off = max(0, int(offset))
        q = str(query or "").strip()
        ts = now_ts()
        where: list[str] = []
        params: list[Any] = []
        if q:
            like = f"%{q}%"
            where.append("(user_id LIKE ? OR username LIKE ? OR email LIKE ? OR email_lower LIKE ?)")
            params.extend([like, like, like, like.lower()])
        if banned_only:
            where.append("banned_at IS NOT NULL")
        if pro_only:
            where.append("(pro_permanent = 1 OR (pro_expires_at IS NOT NULL AND pro_expires_at > ?))")
            params.append(ts)
        where_sql = f"WHERE {' AND '.join(where)}" if where else ""
        with self._lock:
            total_row = self._conn.execute(f"SELECT COUNT(*) AS c FROM users {where_sql}", params).fetchone()
            total = int(total_row["c"] if total_row else 0)
            rows = self._conn.execute(
                f"SELECT * FROM users {where_sql} ORDER BY created_at DESC LIMIT ? OFFSET ?",
                [*params, lim, off],
            ).fetchall()
            wl_ids = {
                str(r["user_id"])
                for r in self._conn.execute("SELECT user_id FROM user_whitelist").fetchall()
            }
            items: list[dict[str, Any]] = []
            for row in rows:
                pub = self.public_user_dict(row, avatar_base_url=avatar_base_url, current_ts=ts)
                uid = str(row["user_id"])
                pub["is_banned"] = row["banned_at"] is not None
                pub["banned_at"] = int(row["banned_at"]) if row["banned_at"] is not None else None
                pub["ban_reason"] = str(row["ban_reason"] or "") if row["banned_at"] is not None else ""
                pub["banned_by"] = str(row["banned_by"] or "") if row["banned_at"] is not None else ""
                pub["is_whitelisted"] = uid in wl_ids
                pub["register_ip"] = str(row["register_ip"] or "") if "register_ip" in row.keys() else ""
                pub["last_login_ip"] = str(row["last_login_ip"] or "") if "last_login_ip" in row.keys() else ""
                pub["last_login_at"] = int(row["last_login_at"]) if ("last_login_at" in row.keys() and row["last_login_at"] is not None) else None
                pub["created_at"] = int(row["created_at"])
                pub["updated_at"] = int(row["updated_at"])
                items.append(pub)
        return {"total": total, "limit": lim, "offset": off, "users": items}

    def get_admin_user_detail(
        self,
        identifier: str,
        *,
        avatar_base_url: str = "",
    ) -> dict[str, Any]:
        ts = now_ts()
        with self._lock:
            row = self.find_user_by_identifier(identifier)
            if not row:
                raise AuthError("未找到指定用户", status_code=404)
            uid = str(row["user_id"])
            pub = self.public_user_dict(row, avatar_base_url=avatar_base_url, current_ts=ts)
            is_wl = self._is_user_whitelisted_locked(uid)
            sess_row = self._conn.execute(
                "SELECT COUNT(*) AS c FROM sessions WHERE user_id = ? AND revoked_at IS NULL AND expires_at > ?",
                (uid, ts),
            ).fetchone()
            active_sessions = int(sess_row["c"] if sess_row else 0)
            pub["is_banned"] = row["banned_at"] is not None
            pub["banned_at"] = int(row["banned_at"]) if row["banned_at"] is not None else None
            pub["ban_reason"] = str(row["ban_reason"] or "") if row["banned_at"] is not None else ""
            pub["banned_by"] = str(row["banned_by"] or "") if row["banned_at"] is not None else ""
            pub["is_whitelisted"] = is_wl
            pub["active_session_count"] = active_sessions
            pub["register_ip"] = str(row["register_ip"] or "") if "register_ip" in row.keys() else ""
            pub["last_login_ip"] = str(row["last_login_ip"] or "") if "last_login_ip" in row.keys() else ""
            pub["last_login_at"] = int(row["last_login_at"]) if ("last_login_at" in row.keys() and row["last_login_at"] is not None) else None
            ip_rows = self._conn.execute(
                "SELECT ip, event_type, created_at FROM user_ip_history WHERE user_id = ? ORDER BY id DESC LIMIT 30",
                (uid,),
            ).fetchall()
            pub["ip_history"] = [
                {
                    "ip": str(r["ip"]),
                    "event_type": str(r["event_type"]),
                    "created_at": int(r["created_at"]),
                }
                for r in ip_rows
            ]
            pub["created_at"] = int(row["created_at"])
            pub["updated_at"] = int(row["updated_at"])
            return pub

    def list_security_audit_logs(
        self,
        *,
        limit: int = 100,
        action: str = "",
        user_id: str = "",
    ) -> list[dict[str, Any]]:
        lim = max(1, min(int(limit), 500))
        where: list[str] = []
        params: list[Any] = []
        clean_action = str(action or "").strip()
        clean_uid = str(user_id or "").strip()
        if clean_action:
            where.append("event_type = ?")
            params.append(clean_action)
        if clean_uid:
            where.append("user_id = ?")
            params.append(clean_uid)
        where_sql = f"WHERE {' AND '.join(where)}" if where else ""
        with self._lock:
            rows = self._conn.execute(
                f"""
                SELECT id, event_type, user_id, ip_hash, detail, created_at
                FROM security_audit_log
                {where_sql}
                ORDER BY id DESC
                LIMIT ?
                """,
                [*params, lim],
            ).fetchall()
        return [
            {
                "id": int(r["id"]),
                "event_type": str(r["event_type"]),
                "user_id": r["user_id"],
                "ip_hash": r["ip_hash"],
                "detail": str(r["detail"] or ""),
                "created_at": int(r["created_at"]),
            }
            for r in rows
        ]

    def purge_orphaned_account_data(
        self,
        *,
        assistant_assets_dir: Optional[Path] = None,
        feedback_dir: Optional[Path] = None,
        current_ts: Optional[int] = None,
    ) -> dict[str, int]:
        """Safely purge orphaned rows/files left by previously deleted accounts and expired temp records.

        Never deletes any existing row from ``users``.
        """
        import shutil

        ts = now_ts() if current_ts is None else int(current_ts)
        cutoff = ts - 86400
        counts: dict[str, int] = {
            "sessions_orphan": 0,
            "sessions_expired": 0,
            "ai_paper_generations": 0,
            "exam_attempts": 0,
            "exam_records": 0,
            "user_ip_activity": 0,
            "user_device_activity": 0,
            "user_whitelist": 0,
            "invite_codes": 0,
            "pro_redeem_code_uses": 0,
            "email_codes_orphan": 0,
            "email_codes_expired": 0,
            "avatars": 0,
            "assistant_asset_dirs": 0,
            "feedback_files": 0,
        }
        db_removed = 0
        valid_uids: set[str] = set()
        valid_avatars: set[str] = set()

        with self._lock:
            for r in self._conn.execute("SELECT user_id, avatar_file FROM users").fetchall():
                valid_uids.add(str(r["user_id"]))
                av = r["avatar_file"]
                if av:
                    valid_avatars.add(Path(str(av)).name)

            orphan_specs = (
                ("sessions_orphan", "DELETE FROM sessions WHERE user_id NOT IN (SELECT user_id FROM users)"),
                ("sessions_expired", "DELETE FROM sessions WHERE expires_at < ? OR (revoked_at IS NOT NULL AND revoked_at < ?)"),
                ("ai_paper_generations", "DELETE FROM ai_paper_generations WHERE user_id NOT IN (SELECT user_id FROM users)"),
                ("exam_attempts", "DELETE FROM exam_attempts WHERE user_id NOT IN (SELECT user_id FROM users)"),
                ("exam_records", "DELETE FROM exam_records WHERE user_id NOT IN (SELECT user_id FROM users)"),
                ("user_ip_activity", "DELETE FROM user_ip_activity WHERE user_id NOT IN (SELECT user_id FROM users)"),
                ("user_device_activity", "DELETE FROM user_device_activity WHERE user_id NOT IN (SELECT user_id FROM users)"),
                ("user_whitelist", "DELETE FROM user_whitelist WHERE user_id NOT IN (SELECT user_id FROM users)"),
                ("invite_codes", "DELETE FROM invite_codes WHERE owner_user_id NOT IN (SELECT user_id FROM users)"),
                ("pro_redeem_code_uses", "DELETE FROM pro_redeem_code_uses WHERE user_id NOT IN (SELECT user_id FROM users)"),
                ("email_codes_orphan", "DELETE FROM email_codes WHERE user_id IS NOT NULL AND user_id NOT IN (SELECT user_id FROM users)"),
                ("email_codes_expired", "DELETE FROM email_codes WHERE expires_at < ?"),
            )
            for key, sql in orphan_specs:
                if key == "sessions_expired":
                    cur = self._conn.execute(sql, (cutoff, cutoff))
                elif key == "email_codes_expired":
                    cur = self._conn.execute(sql, (cutoff,))
                else:
                    cur = self._conn.execute(sql)
                rc = max(0, int(cur.rowcount or 0))
                counts[key] = rc
                db_removed += rc

            if db_removed > 0:
                self._conn.commit()
                try:
                    self._conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
                except sqlite3.Error:
                    pass
                try:
                    self._conn.execute("VACUUM")
                except sqlite3.Error:
                    pass

        if self.avatar_dir.is_dir():
            for p in list(self.avatar_dir.iterdir()):
                if not p.is_file():
                    continue
                if p.name not in valid_avatars:
                    try:
                        p.unlink(missing_ok=True)
                        counts["avatars"] += 1
                    except OSError:
                        pass

        if assistant_assets_dir is not None:
            assets_root = Path(assistant_assets_dir)
            if assets_root.is_dir():
                valid_hashes = {
                    hashlib.sha256(f"oc-aure:{uid}".encode("utf-8")).hexdigest()[:32]
                    for uid in valid_uids
                }
                hex32_re = re.compile(r"^[0-9a-f]{32}$")
                for p in list(assets_root.iterdir()):
                    if p.is_dir() and hex32_re.match(p.name) and p.name not in valid_hashes:
                        shutil.rmtree(p, ignore_errors=True)
                        counts["assistant_asset_dirs"] += 1

        if feedback_dir is not None:
            fb_root = Path(feedback_dir)
            if fb_root.is_dir():
                for p in list(fb_root.iterdir()):
                    if not p.is_file() or p.suffix != ".json":
                        continue
                    try:
                        rec = json.loads(p.read_text(encoding="utf-8"))
                    except (OSError, ValueError):
                        continue
                    if not isinstance(rec, dict):
                        continue
                    owner_uid = str(rec.get("owner_user_id") or "").strip()
                    if owner_uid and owner_uid not in valid_uids:
                        try:
                            p.unlink(missing_ok=True)
                            counts["feedback_files"] += 1
                        except OSError:
                            pass

        counts["total_db_removed"] = db_removed
        counts["active_users"] = len(valid_uids)
        return counts
