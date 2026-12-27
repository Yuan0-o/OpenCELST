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
import json
import os
import re
import secrets
import sqlite3
import threading
import time
from collections import deque
from pathlib import Path
from typing import Any, Optional

SHANGHAI_TZ = _dt.timezone(_dt.timedelta(hours=8))

EMAIL_CODE_TTL_SEC = 30 * 60  # 30 分钟
EMAIL_REBIND_COOLDOWN_SEC = 15 * 86400  # 15 天
PASSWORD_CHANGE_COOLDOWN_SEC = 7 * 86400  # 7 天
SESSION_DEFAULT_TTL_SEC = 30 * 86400  # 30 天
CHALLENGE_TTL_SEC = 300  # 5 分钟
CHALLENGE_DEFAULT_DIFFICULTY = 16
MAX_AVATAR_BYTES = 2 * 1024 * 1024  # 2 MB
MAX_CODE_ATTEMPTS = 5

# 常见一次性/临时邮箱域名（防滥注册）
DISPOSABLE_EMAIL_DOMAINS: frozenset[str] = frozenset(
    {
        "10minutemail.com",
        "10minutemail.net",
        "20minutemail.com",
        "guerrillamail.com",
        "guerrillamail.net",
        "guerrillamail.org",
        "mailinator.com",
        "maildrop.cc",
        "temp-mail.org",
        "tempmail.com",
        "tempmail.plus",
        "tempmailo.com",
        "throwawaymail.com",
        "trashmail.com",
        "yopmail.com",
        "yopmail.fr",
        "sharklasers.com",
        "grr.la",
        "getnada.com",
        "mohmal.com",
        "dispostable.com",
        "fakeinbox.com",
        "mailnesia.com",
        "mintemail.com",
        "emailondeck.com",
        "bccto.me",
        "linshi-email.com",
        "chacuo.net",
        "027168.com",
    }
)

_USERNAME_CTRL_RE = re.compile(r"[\x00-\x1f\x7f]")
_USERNAME_ALLOWED_RE = re.compile(r"^[A-Za-z0-9_\-.\u4e00-\u9fff ]+$")
_EIGHT_DIGIT_RE = re.compile(r"^\d{8}$")
_EMAIL_RE = re.compile(r"^[A-Za-z0-9._%+\-]{1,64}@[A-Za-z0-9.\-]{1,180}\.[A-Za-z]{2,24}$")
_CODE_6_RE = re.compile(r"^\d{6}$")

# 可选依赖：argon2-cffi（1C1G 调优参数：19 MiB, t=2, p=1）与模块级串行锁防内存尖峰
_HASH_LOCK = threading.Semaphore(1)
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

try:
    from PIL import Image as _PILImage  # type: ignore
    from PIL import ImageOps as _PILImageOps  # type: ignore

    HAS_PILLOW = True
except Exception:  # pragma: no cover - fallback when Pillow not installed
    _PILImage = None
    _PILImageOps = None
    HAS_PILLOW = False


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


def remaining_days_label(target_ts: int, current_ts: int) -> str:
    diff = max(0, int(target_ts) - int(current_ts))
    days = diff // 86400
    hours = (diff % 86400 + 3599) // 3600
    if days >= 1:
        return f"{days} 天"
    if hours >= 1:
        return f"{hours} 小时"
    return "不到 1 小时"


class SlidingWindowLimiter:
    """线程安全的内存滑动窗口限流器（单进程 uvicorn，控制最大 key 数防内存增长）。"""

    def __init__(self, limit: int, window_sec: float) -> None:
        self.limit = limit
        self.window = window_sec
        self._hits: dict[str, deque[float]] = {}
        self._lock = threading.Lock()

    def hit(self, key: str, now: Optional[float] = None) -> bool:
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

    def clear(self) -> None:
        with self._lock:
            self._hits.clear()


def hash_ip(ip: str, secret: str = "") -> str:
    return hmac.new(
        (secret or "oc-auth-ip").encode("utf-8"),
        (ip or "unknown").encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()[:24]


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


def validate_email(raw: Any) -> str:
    em = str(raw or "").strip().lower()
    if not em or len(em) > 120 or not _EMAIL_RE.match(em):
        raise AuthError("请输入有效的邮箱地址")
    domain = em.rsplit("@", 1)[1]
    if domain in DISPOSABLE_EMAIL_DOMAINS:
        raise AuthError("不支持使用临时邮箱，请更换常用邮箱")
    return em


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
    with _HASH_LOCK:
        if HAS_ARGON2 and _ARGON2_HASHER is not None:
            return _ARGON2_HASHER.hash(pw)
        salt = secrets.token_bytes(16)
        dk = hashlib.scrypt(pw.encode("utf-8"), salt=salt, n=2**14, r=8, p=1, dklen=32)
        return "scrypt$16384$8$1$" + base64.b64encode(salt).decode("ascii") + "$" + base64.b64encode(dk).decode("ascii")


def verify_password(password: str, stored_hash: str) -> bool:
    if not password or not stored_hash:
        return False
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

    def mark_if_unused(self, token: str, exp_ts: int, current_ts: int) -> bool:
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
# 邮件模板（严格按需求包含全部要素）
# ---------------------------------------------------------------------------


def render_verification_email(code: str, nickname: str = "", purpose: str = "bind") -> tuple[str, str, str]:
    """返回 (subject, html, text)。"""
    safe_code = _html.escape(code)
    clean_nick = (nickname or "").strip()
    greet = f"你好，{clean_nick}！" if clean_nick else "你好！"
    safe_greet = _html.escape(greet)
    if purpose == "reset_password":
        subject = "【OpenCELST】重置密码验证码"
        lead = "欢迎回到 OpenCELST。我们收到了你的密码重置请求，请使用下方 6 位数字验证码确认你的邮箱："
    elif purpose == "bind_account":
        subject = "【OpenCELST】绑定邮箱验证码"
        lead = "欢迎使用 OpenCELST。请使用下方 6 位数字验证码完成邮箱绑定与确认："
    else:
        subject = "【OpenCELST】欢迎注册 · 邮箱验证码"
        lead = "欢迎注册 OpenCELST！请使用下方 6 位数字验证码完成邮箱确认："
    safe_lead = _html.escape(lead)
    ignore_note = "如果这不是你本人操作，或本邮件误发至你的邮箱，请直接忽略此邮件，无需任何操作。"
    text = (
        f"{greet}\n\n"
        f"{lead}\n\n"
        f"验证码：{code}\n"
        "该验证码 30 分钟内有效，请勿向他人泄露。\n\n"
        f"{ignore_note}\n\n"
        "— OpenCELST 团队\n"
    )
    html_body = f"""<!DOCTYPE html>
<html lang="zh-CN">
<body style="margin:0;padding:24px;background:#F2F2F7;font-family:-apple-system,BlinkMacSystemFont,'PingFang SC','Microsoft YaHei',sans-serif;color:#1C1C1E;">
  <div style="max-width:520px;margin:0 auto;background:#FFFFFF;border-radius:20px;padding:32px 28px;border:1px solid rgba(60,60,67,0.12);">
    <div style="font-size:13px;font-weight:700;color:#007AFF;letter-spacing:0.06em;">OPENCELST</div>
    <h1 style="font-size:22px;margin:10px 0 14px;color:#000000;">{safe_greet}</h1>
    <p style="font-size:15px;line-height:1.65;color:#3C3C43;margin:0 0 20px;">{safe_lead}</p>
    <div style="text-align:center;margin:20px 0;padding:18px 16px;border-radius:16px;background:#F2F2F7;border:1px solid rgba(0,122,255,0.22);">
      <div style="font-size:12px;color:#6E6E73;margin-bottom:6px;">6 位数字验证码</div>
      <div style="font-size:34px;font-weight:700;letter-spacing:0.24em;color:#007AFF;font-variant-numeric:tabular-nums;">{safe_code}</div>
      <div style="font-size:13px;color:#3C3C43;margin-top:8px;">验证码 <strong>30 分钟</strong> 内有效</div>
    </div>
    <p style="font-size:13px;line-height:1.6;color:#6E6E73;margin:18px 0 0;">{_html.escape(ignore_note)}</p>
    <hr style="border:none;border-top:1px solid rgba(60,60,67,0.14);margin:24px 0 16px;">
    <div style="font-size:12px;color:#8E8E93;">OpenCELST · support@opencelst.cv</div>
  </div>
</body>
</html>"""
    return subject, html_body, text


def render_welcome_email(nickname: str, user_id: str) -> tuple[str, str, str]:
    """成功绑定邮箱后自动发送的欢迎邮件（含两位创始人署名）。"""
    clean_nick = (nickname or "同学").strip() or "同学"
    safe_nick = _html.escape(clean_nick)
    safe_uid = _html.escape(user_id)
    subject = f"欢迎加入 OpenCELST，{clean_nick}！"
    intro = "OpenCELST 是一个开源的非营利性非公益项目，致力于广东英语听说高效备考。"
    feedback = "使用过程中若遇到问题、题目纠错或有功能建议，欢迎随时在 App 内「账号 → 问题反馈」提交工单，或直接联系 support@opencelst.cv。"
    sign = "祝你备考顺利、口语进步！\nEvander Y.Zhao、Kevin Lin"
    text = (
        f"你好，{clean_nick}：\n\n"
        "欢迎你！你的邮箱已成功绑定至 OpenCELST 账号。\n"
        f"你的专属用户 ID：{user_id}\n\n"
        f"{intro}\n"
        f"{feedback}\n\n"
        f"{sign}\n"
        "— OpenCELST\n"
    )
    html_body = f"""<!DOCTYPE html>
<html lang="zh-CN">
<body style="margin:0;padding:24px;background:#F2F2F7;font-family:-apple-system,BlinkMacSystemFont,'PingFang SC','Microsoft YaHei',sans-serif;color:#1C1C1E;">
  <div style="max-width:520px;margin:0 auto;background:#FFFFFF;border-radius:20px;padding:32px 28px;border:1px solid rgba(60,60,67,0.12);">
    <div style="font-size:13px;font-weight:700;color:#007AFF;letter-spacing:0.06em;">OPENCELST</div>
    <h1 style="font-size:22px;margin:10px 0 14px;color:#000000;">你好，{safe_nick}！</h1>
    <p style="font-size:15px;line-height:1.7;color:#3C3C43;margin:0 0 14px;">欢迎加入 OpenCELST！你的邮箱已成功绑定，专属用户 ID 为 <strong style="color:#007AFF;font-variant-numeric:tabular-nums;">{safe_uid}</strong>。</p>
    <div style="padding:16px 18px;border-radius:16px;background:#F2F2F7;margin:18px 0;">
      <p style="font-size:14.5px;line-height:1.7;color:#1C1C1E;margin:0;"><strong>关于我们</strong>：{_html.escape(intro)}</p>
    </div>
    <p style="font-size:14.5px;line-height:1.7;color:#3C3C43;margin:0 0 18px;">{_html.escape(feedback)}</p>
    <p style="font-size:15px;line-height:1.8;color:#1C1C1E;margin:20px 0 0;">祝你备考顺利！<br><strong>Evander Y.Zhao、Kevin Lin</strong></p>
    <hr style="border:none;border-top:1px solid rgba(60,60,67,0.14);margin:24px 0 16px;">
    <div style="font-size:12px;color:#8E8E93;">OpenCELST · https://opencelst.cv · support@opencelst.cv</div>
  </div>
</body>
</html>"""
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
    if HAS_PILLOW and _PILImage is not None and _PILImageOps is not None:
        try:
            with _PILImage.open(io.BytesIO(raw)) as img:
                img = _PILImageOps.exif_transpose(img)
                if img.mode not in ("RGB", "RGBA"):
                    img = img.convert("RGBA" if "A" in img.getbands() else "RGB")
                w, h = img.size
                side = min(w, h)
                left = (w - side) // 2
                top = (h - side) // 2
                img = img.crop((left, top, left + side, top + side))
                img = img.resize((256, 256), _PILImage.Resampling.LANCZOS)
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
        self._conn = sqlite3.connect(str(self.db_path), check_same_thread=False, timeout=15.0)
        self._conn.row_factory = sqlite3.Row
        try:
            os.chmod(self.db_path, 0o600)
        except OSError:
            pass
        self._init_schema()

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    def _init_schema(self) -> None:
        with self._lock:
            self._conn.execute("PRAGMA journal_mode=WAL;")
            self._conn.execute("PRAGMA foreign_keys=ON;")
            self._conn.execute("PRAGMA busy_timeout=5000;")
            self._conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS users (
                    user_id TEXT PRIMARY KEY,
                    username TEXT NOT NULL,
                    username_lower TEXT NOT NULL UNIQUE,
                    password_hash TEXT NOT NULL,
                    email TEXT,
                    email_lower TEXT UNIQUE,
                    email_bound_at INTEGER,
                    password_changed_at INTEGER,
                    avatar_file TEXT,
                    avatar_version INTEGER NOT NULL DEFAULT 0,
                    created_at INTEGER NOT NULL,
                    updated_at INTEGER NOT NULL
                );

                CREATE TABLE IF NOT EXISTS sessions (
                    token_hash TEXT PRIMARY KEY,
                    user_id TEXT NOT NULL,
                    created_at INTEGER NOT NULL,
                    expires_at INTEGER NOT NULL,
                    ip_hash TEXT,
                    ua TEXT,
                    FOREIGN KEY (user_id) REFERENCES users(user_id) ON DELETE CASCADE
                );
                CREATE INDEX IF NOT EXISTS idx_sessions_user_id ON sessions(user_id);

                CREATE TABLE IF NOT EXISTS email_codes (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    purpose TEXT NOT NULL,
                    user_id TEXT,
                    email TEXT NOT NULL,
                    email_lower TEXT NOT NULL,
                    code_hash TEXT NOT NULL,
                    attempts INTEGER NOT NULL DEFAULT 0,
                    created_at INTEGER NOT NULL,
                    expires_at INTEGER NOT NULL,
                    consumed_at INTEGER
                );
                CREATE INDEX IF NOT EXISTS idx_email_codes_lookup ON email_codes(email_lower, purpose, created_at DESC);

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
                """
            )
            self._conn.commit()

    def public_user_dict(self, row: sqlite3.Row | dict[str, Any], *, avatar_base_url: str = "") -> dict[str, Any]:
        uid = str(row["user_id"])
        username = str(row["username"])
        email = row["email"]
        email_bound_at = int(row["email_bound_at"]) if row["email_bound_at"] else None
        password_changed_at = int(row["password_changed_at"]) if row["password_changed_at"] else None
        avatar_file = row["avatar_file"]
        avatar_ver = int(row["avatar_version"] or 0)
        avatar_url = ""
        if avatar_file:
            prefix = avatar_base_url.rstrip("/")
            avatar_url = f"{prefix}/api/account/avatar/{uid}?v={avatar_ver}"
        return {
            "user_id": uid,
            "username": username,
            "email": email or None,
            "email_bound_at": email_bound_at,
            "email_rebind_available_at": (email_bound_at + EMAIL_REBIND_COOLDOWN_SEC) if email_bound_at else None,
            "password_changed_at": password_changed_at,
            "password_change_available_at": (password_changed_at + PASSWORD_CHANGE_COOLDOWN_SEC) if password_changed_at else None,
            "avatar_url": avatar_url or None,
            "avatar_initial": avatar_initial(username),
            "created_at": int(row["created_at"]),
        }

    def count_users(self) -> int:
        with self._lock:
            row = self._conn.execute("SELECT COUNT(*) AS c FROM users").fetchone()
            return int(row["c"]) if row else 0

    def get_user_row(self, user_id: str) -> Optional[sqlite3.Row]:
        with self._lock:
            return self._conn.execute("SELECT * FROM users WHERE user_id = ?", (str(user_id),)).fetchone()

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
                row = self._conn.execute("SELECT * FROM users WHERE email_lower = ?", (ident.lower(),)).fetchone()
                if row:
                    return row
            return self._conn.execute("SELECT * FROM users WHERE username_lower = ?", (ident.lower(),)).fetchone()

    def find_user_by_email(self, email: str) -> Optional[sqlite3.Row]:
        em = str(email or "").strip().lower()
        if not em:
            return None
        with self._lock:
            return self._conn.execute("SELECT * FROM users WHERE email_lower = ?", (em,)).fetchone()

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
        current_ts: Optional[int] = None,
    ) -> str:
        if purpose not in ("bind_signup", "bind_account", "reset_password"):
            raise AuthError("无效的验证码用途")
        clean_email = validate_email(email)
        ts = now_ts() if current_ts is None else int(current_ts)
        code = generate_email_code()
        code_h = hash_email_code(clean_email, purpose, code, self.secret)
        with self._lock:
            # 作废同一邮箱同用途的旧未使用验证码
            self._conn.execute(
                "UPDATE email_codes SET consumed_at = ? WHERE email_lower = ? AND purpose = ? AND consumed_at IS NULL",
                (ts, clean_email, purpose),
            )
            self._conn.execute(
                """
                INSERT INTO email_codes (purpose, user_id, email, email_lower, code_hash, attempts, created_at, expires_at)
                VALUES (?, ?, ?, ?, ?, 0, ?, ?)
                """,
                (purpose, user_id, clean_email, clean_email, code_h, ts, ts + EMAIL_CODE_TTL_SEC),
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

    def register_user(
        self,
        *,
        username: str,
        password: str,
        email: Optional[str] = None,
        email_code: Optional[str] = None,
        current_ts: Optional[int] = None,
    ) -> sqlite3.Row:
        clean_name = validate_username(username)
        clean_pw = validate_password(password)
        ts = now_ts() if current_ts is None else int(current_ts)
        clean_email: Optional[str] = None
        if email and str(email).strip():
            clean_email = validate_email(email)
            if not email_code or not str(email_code).strip():
                raise AuthError("请输入邮箱收到的 6 位验证码")
        pw_hash = hash_password(clean_pw)
        with self._lock:
            if self._conn.execute(
                "SELECT 1 FROM users WHERE username_lower = ?", (clean_name.lower(),)
            ).fetchone():
                raise ConflictError("该用户名已被使用，请换一个昵称")
            if clean_email:
                if self._conn.execute(
                    "SELECT 1 FROM users WHERE email_lower = ?", (clean_email,)
                ).fetchone():
                    raise ConflictError("该邮箱已被其他账号绑定")
                self._consume_email_code_locked(
                    email_lower=clean_email,
                    purpose="bind_signup",
                    code=str(email_code),
                    user_id=None,
                    current_ts=ts,
                )
            user_id = self._allocate_user_id_locked()
            self._conn.execute(
                """
                INSERT INTO users (
                    user_id, username, username_lower, password_hash,
                    email, email_lower, email_bound_at, password_changed_at,
                    avatar_file, avatar_version, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, NULL, NULL, 0, ?, ?)
                """,
                (
                    user_id,
                    clean_name,
                    clean_name.lower(),
                    pw_hash,
                    clean_email,
                    clean_email,
                    ts if clean_email else None,
                    ts,
                    ts,
                ),
            )
            self._conn.commit()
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
        """创建唯一会话：同时吊销旧 Cookie 会话与该账号的历史会话。"""
        ts = now_ts() if current_ts is None else int(current_ts)
        token = secrets.token_urlsafe(32)
        tok_h = hash_token(token)
        with self._lock:
            self._conn.execute("DELETE FROM sessions WHERE expires_at <= ?", (ts,))
            if revoke_token:
                self._conn.execute("DELETE FROM sessions WHERE token_hash = ?", (hash_token(revoke_token),))
            # 单账号唯一在线
            self._conn.execute("DELETE FROM sessions WHERE user_id = ?", (str(user_id),))
            self._conn.execute(
                """
                INSERT INTO sessions (token_hash, user_id, created_at, expires_at, ip_hash, ua)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (tok_h, str(user_id), ts, ts + ttl_sec, ip_hash[:24], (ua or "")[:160]),
            )
            self._conn.commit()
        return token

    def revoke_session(self, token: Optional[str]) -> None:
        if not token:
            return
        with self._lock:
            self._conn.execute("DELETE FROM sessions WHERE token_hash = ?", (hash_token(token),))
            self._conn.commit()

    def revoke_user_sessions(self, user_id: str) -> None:
        with self._lock:
            self._conn.execute("DELETE FROM sessions WHERE user_id = ?", (str(user_id),))
            self._conn.commit()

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
                WHERE s.token_hash = ? AND s.expires_at > ?
                """,
                (tok_h, ts),
            ).fetchone()
            return row

    def verify_login(self, identifier: str, password: str) -> sqlite3.Row:
        row = self.find_user_by_identifier(identifier)
        if not row or not verify_password(password, str(row["password_hash"])):
            raise UnauthorizedError("用户名/ID/邮箱或密码错误")
        return row

    # ---- 邮箱绑定 / 换绑（15 天冷却）----

    def check_email_bind_allowed(self, user_id: str, new_email: str, *, current_ts: Optional[int] = None) -> str:
        clean_email = validate_email(new_email)
        ts = now_ts() if current_ts is None else int(current_ts)
        with self._lock:
            user = self._conn.execute("SELECT * FROM users WHERE user_id = ?", (str(user_id),)).fetchone()
            if not user:
                raise UnauthorizedError()
            if user["email_lower"] == clean_email:
                raise ConflictError("该邮箱已绑定在当前账号")
            bound_at = user["email_bound_at"]
            if bound_at:
                avail = int(bound_at) + EMAIL_REBIND_COOLDOWN_SEC
                if ts < avail:
                    rem = remaining_days_label(avail, ts)
                    raise CooldownError(
                        f"邮箱每 15 天可换绑一次，还需等待 {rem}（{format_shanghai_time(avail)} 后可操作）",
                        available_at=avail,
                    )
            taken = self._conn.execute(
                "SELECT 1 FROM users WHERE email_lower = ? AND user_id != ?",
                (clean_email, str(user_id)),
            ).fetchone()
            if taken:
                raise ConflictError("该邮箱已被其他账号绑定")
        return clean_email

    def bind_email(
        self,
        *,
        user_id: str,
        email: str,
        code: str,
        current_ts: Optional[int] = None,
    ) -> sqlite3.Row:
        ts = now_ts() if current_ts is None else int(current_ts)
        clean_email = self.check_email_bind_allowed(user_id, email, current_ts=ts)
        with self._lock:
            self._consume_email_code_locked(
                email_lower=clean_email,
                purpose="bind_account",
                code=code,
                user_id=str(user_id),
                current_ts=ts,
            )
            self._conn.execute(
                """
                UPDATE users
                SET email = ?, email_lower = ?, email_bound_at = ?, updated_at = ?
                WHERE user_id = ?
                """,
                (clean_email, clean_email, ts, ts, str(user_id)),
            )
            self._conn.commit()
            row = self._conn.execute("SELECT * FROM users WHERE user_id = ?", (str(user_id),)).fetchone()
            assert row is not None
            return row

    # ---- 修改密码（校验原密码 + 禁止相同 + 7 天冷却）& 邮箱找回 ----

    def change_password(
        self,
        *,
        user_id: str,
        current_password: str,
        new_password: str,
        current_ts: Optional[int] = None,
    ) -> sqlite3.Row:
        ts = now_ts() if current_ts is None else int(current_ts)
        clean_new = validate_password(new_password)
        with self._lock:
            user = self._conn.execute("SELECT * FROM users WHERE user_id = ?", (str(user_id),)).fetchone()
            if not user:
                raise UnauthorizedError()
            if not verify_password(current_password, str(user["password_hash"])):
                raise AuthError("原密码不正确", status_code=400)
            changed_at = user["password_changed_at"]
            if changed_at:
                avail = int(changed_at) + PASSWORD_CHANGE_COOLDOWN_SEC
                if ts < avail:
                    rem = remaining_days_label(avail, ts)
                    raise CooldownError(
                        f"密码每 7 天可修改一次，还需等待 {rem}（{format_shanghai_time(avail)} 后可操作）",
                        available_at=avail,
                    )
            if verify_password(clean_new, str(user["password_hash"])):
                raise AuthError("新密码不能与原密码相同", status_code=400)
            new_hash = hash_password(clean_new)
            self._conn.execute(
                "UPDATE users SET password_hash = ?, password_changed_at = ?, updated_at = ? WHERE user_id = ?",
                (new_hash, ts, ts, str(user_id)),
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
        clean_email = validate_email(email)
        clean_new = validate_password(new_password)
        with self._lock:
            user = self._conn.execute("SELECT * FROM users WHERE email_lower = ?", (clean_email,)).fetchone()
            if not user:
                raise AuthError("该邮箱未绑定任何账号", status_code=404)
            self._consume_email_code_locked(
                email_lower=clean_email,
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
            self._conn.execute("DELETE FROM sessions WHERE user_id = ?", (str(user["user_id"]),))
            self._conn.commit()
            updated = self._conn.execute("SELECT * FROM users WHERE user_id = ?", (str(user["user_id"]),)).fetchone()
            assert updated is not None
            return updated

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
        if len(raw_json) > 65536:
            raise AuthError("成绩详情过大")
        with self._lock:
            # 防止覆盖其他用户的同 id 记录
            existing = self._conn.execute("SELECT user_id FROM exam_records WHERE id = ?", (rec_id,)).fetchone()
            if existing and existing["user_id"] != str(user_id):
                rec_id = f"{user_id}-{secrets.token_hex(8)}"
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
