#!/usr/bin/env python3
"""OpenCELST 多通道邮件故障转移路由器（Brevo → Resend → SMTP2GO，可选 Mailjet，用户无感知）。

设计原则：
  * 多通道共享完全一致的发件人（按角色区分：noreply/hello/support）与回复地址（MAIL_REPLY_TO=support@opencelst.cv），用户端无感知切换
  * 系统自动邮件默认使用 noreply@opencelst.cv，公告邮件使用 hello@opencelst.cv，support@opencelst.cv 仅用于反馈与回复
  * 仅依赖 Python 标准库（httpx 惰性/可选导入），保证 CI 无 pip 依赖即可完整单测
  * 默认严格优先级模式（priority）：Brevo → Resend → SMTP2GO（可选 Mailjet），失败/限流/额度耗尽立刻切换至下一通道不丢邮件；也支持 MAIL_ROUTING_MODE=round_robin 轮询均衡
  * 支持：本地日/月额度与远端额度耗尽切换、临时冷却与恢复、可选 SMTP 兜底
  * 持久化状态文件仅记录计数与时间戳，绝不写入任何密钥、收件人邮箱或验证码正文
"""
from __future__ import annotations

import asyncio
import base64
import datetime as _dt
import email.utils
import json
import logging
import os
import smtplib
import threading
import time
import urllib.error
import urllib.request
from email.message import EmailMessage
from pathlib import Path
from typing import Any, Mapping, Optional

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

try:
    import httpx  # type: ignore
except ImportError:  # pragma: no cover - pure stdlib CI environment
    httpx = None  # type: ignore

log = logging.getLogger("opencelst.mail")

SERVER_DIR = Path(__file__).resolve().parent
DATA_DIR = Path(os.environ.get("COMMUNITY_DATA_DIR", "") or (SERVER_DIR / "data"))

ALL_PROVIDERS: tuple[str, ...] = ("brevo", "resend", "smtp2go", "mailjet")
DEFAULT_SMTP2GO_API_URL = "https://api.smtp2go.com/v3/email/send"
DEFAULT_ROUTING_MODE = "priority"

DEFAULT_MAIL_FROM_NOREPLY = "OpenCELST <noreply@opencelst.cv>"
DEFAULT_MAIL_FROM_HELLO = "OpenCELST <hello@opencelst.cv>"
DEFAULT_MAIL_FROM_SUPPORT = "OpenCELST Support <support@opencelst.cv>"
DEFAULT_MAIL_FROM = DEFAULT_MAIL_FROM_NOREPLY
DEFAULT_MAIL_REPLY_TO = "support@opencelst.cv"
LEGACY_DEFAULT_MAIL_FROM = "OpenCELST Support <support@opencelst.cv>"

DEFAULT_DAILY_LIMITS: dict[str, int] = {
    "brevo": 300,
    "resend": 100,
    "smtp2go": 200,
    "mailjet": 200,
}
DEFAULT_MONTHLY_LIMITS: dict[str, int] = {
    "brevo": 0,
    "resend": 3000,
    "smtp2go": 1000,
    "mailjet": 6000,
}

DEFAULT_ERROR_COOLDOWN_SEC = 120
DEFAULT_RATE_LIMIT_COOLDOWN_SEC = 300
DEFAULT_AUTH_COOLDOWN_SEC = 1800
HTTP_TIMEOUT_SEC = 15.0

_DAILY_LIMIT_ENV = {
    "brevo": "BREVO_DAILY_LIMIT",
    "resend": "RESEND_DAILY_LIMIT",
    "smtp2go": "SMTP2GO_DAILY_LIMIT",
    "mailjet": "MAILJET_DAILY_LIMIT",
}
_MONTHLY_LIMIT_ENV = {
    "brevo": "BREVO_MONTHLY_LIMIT",
    "resend": "RESEND_MONTHLY_LIMIT",
    "smtp2go": "SMTP2GO_MONTHLY_LIMIT",
    "mailjet": "MAILJET_MONTHLY_LIMIT",
}

_MONTHLY_KEYWORDS = (
    "monthly_quota",
    "monthly limit",
    "monthly quota",
    "month limit",
    "month quota",
)
_MONTHLY_PAIR_WORDS = ("quota", "limit", "credit", "exceeded", "reached")
_DAILY_QUOTA_KEYWORDS = (
    "daily_quota",
    "daily limit",
    "daily quota",
    "quota",
    "not_enough_credits",
    "out_of_credits",
    "credit",
    "exceeded",
    "plan limit",
    "limit reached",
    "maximum number of emails",
)
_AUTH_BODY_KEYWORDS = (
    "account_under_validation",
    "under validation",
    "under review",
    "unvalidated sender",
    "sender not verified",
    "sender is not valid",
    "unauthorized",
    "invalid api key",
    "api key is invalid",
    "domain is not verified",
)


def _get_env(key: str, env: Optional[Mapping[str, str]] = None, default: str = "") -> str:
    source = os.environ if env is None else env
    raw = source.get(key, default)
    return str(raw if raw is not None else default).strip()


def _get_int_env(key: str, default: int, env: Optional[Mapping[str, str]] = None) -> int:
    raw = _get_env(key, env, "")
    if not raw:
        return default
    try:
        return int(raw)
    except ValueError:
        return default


def _strip_bearer(value: str) -> str:
    s = value.strip()
    if s.lower().startswith("bearer "):
        return s[7:].strip()
    return s


def _provider_order(env: Optional[Mapping[str, str]] = None) -> list[str]:
    raw = _get_env("MAIL_PROVIDER_ORDER", env, "")
    if not raw:
        return list(ALL_PROVIDERS)
    seen: set[str] = set()
    ordered: list[str] = []
    for part in raw.replace(";", ",").split(","):
        name = part.strip().lower()
        if name in ALL_PROVIDERS and name not in seen:
            ordered.append(name)
            seen.add(name)
    return ordered or list(ALL_PROVIDERS)


def _routing_mode(env: Optional[Mapping[str, str]] = None) -> str:
    raw = _get_env("MAIL_ROUTING_MODE", env, "").lower()
    if raw in ("round_robin", "round-robin", "rr"):
        return "round_robin"
    return DEFAULT_ROUTING_MODE


def _provider_credentials(
    provider: str, env: Optional[Mapping[str, str]] = None
) -> Optional[dict[str, str]]:
    if provider == "resend":
        key = _strip_bearer(_get_env("RESEND_API_KEY", env))
        if key:
            return {"api_key": key}
        return None
    if provider == "brevo":
        key = _get_env("BREVO_API_KEY", env)
        if key:
            return {"api_key": key}
        return None
    if provider == "smtp2go":
        key = _strip_bearer(_get_env("SMTP2GO_API_KEY", env))
        if key:
            return {"api_key": key}
        return None
    if provider == "mailjet":
        key = _get_env("MAILJET_API_KEY", env)
        secret = (
            _get_env("MAILJET_API_SECRET", env)
            or _get_env("MAILJET_SECRET", env)
            or _get_env("MAILJET_SECRET_KEY", env)
        )
        if key and secret:
            return {"api_key": key, "api_secret": secret}
        return None
    return None


def _smtp_configured(env: Optional[Mapping[str, str]] = None) -> bool:
    return bool(
        _get_env("SMTP_HOST", env)
        and _get_env("SMTP_USER", env)
        and _get_env("SMTP_PASS", env)
    )


def _parse_sender(
    env: Optional[Mapping[str, str]] = None,
    *,
    sender: Optional[str] = None,
    reply_to: Optional[str] = None,
) -> tuple[str, str, str, str, str]:
    role = (sender or "").strip().lower()
    if role in ("noreply", "system"):
        explicit_noreply = _get_env("MAIL_FROM_NOREPLY", env)
        if explicit_noreply:
            mail_from = explicit_noreply
        else:
            env_from = _get_env("MAIL_FROM", env)
            _, env_from_email = email.utils.parseaddr(env_from)
            if env_from and env_from_email.strip().lower() != "support@opencelst.cv":
                mail_from = env_from
            else:
                mail_from = DEFAULT_MAIL_FROM_NOREPLY
    elif role in ("hello", "announcement"):
        mail_from = (
            _get_env("MAIL_FROM_HELLO", env)
            or _get_env("MAIL_FROM_ANNOUNCEMENT", env)
            or DEFAULT_MAIL_FROM_HELLO
        )
    elif role == "support":
        mail_from = _get_env("MAIL_FROM_SUPPORT", env) or DEFAULT_MAIL_FROM_SUPPORT
    elif sender and "@" in sender:
        mail_from = sender.strip()
    else:
        mail_from = _get_env("MAIL_FROM", env) or DEFAULT_MAIL_FROM_NOREPLY

    from_name, from_email = email.utils.parseaddr(mail_from)
    from_email = (from_email or "").strip() or "noreply@opencelst.cv"
    from_name = (from_name or "").strip()

    raw_reply = (reply_to or "").strip() or _get_env("MAIL_REPLY_TO", env) or DEFAULT_MAIL_REPLY_TO
    reply_name, reply_email = email.utils.parseaddr(raw_reply)
    reply_email = (reply_email or "").strip() or DEFAULT_MAIL_REPLY_TO
    reply_name = (reply_name or "").strip()
    if not reply_name:
        if reply_email.lower() == from_email.lower() and from_name:
            reply_name = from_name
        elif reply_email.lower() == "support@opencelst.cv":
            reply_name = "OpenCELST Support"

    return mail_from, from_name, from_email, reply_email, reply_name


def resolve_sender_info(
    sender: Optional[str] = None,
    *,
    reply_to: Optional[str] = None,
    env: Optional[Mapping[str, str]] = None,
) -> dict[str, str]:
    mail_from, from_name, from_email, reply_email, reply_name = _parse_sender(
        env=env, sender=sender, reply_to=reply_to
    )
    return {
        "from": mail_from,
        "from_name": from_name,
        "from_email": from_email,
        "reply_to": reply_email,
        "reply_to_name": reply_name,
    }


def _utc_dt(ts: float) -> _dt.datetime:
    return _dt.datetime.fromtimestamp(ts, tz=_dt.timezone.utc)


def _utc_day_key(ts: float) -> str:
    return _utc_dt(ts).strftime("%Y-%m-%d")


def _utc_month_key(ts: float) -> str:
    return _utc_dt(ts).strftime("%Y-%m")


def next_utc_day_ts(now: float) -> float:
    rs = _get_rust()
    if rs is not None and hasattr(rs, "next_utc_day_ts"):
        return float(rs.next_utc_day_ts(float(now)))
    dt = _utc_dt(now)
    tomorrow = _dt.datetime(dt.year, dt.month, dt.day, tzinfo=_dt.timezone.utc) + _dt.timedelta(days=1)
    return tomorrow.timestamp()


def next_utc_month_ts(now: float) -> float:
    rs = _get_rust()
    if rs is not None and hasattr(rs, "next_utc_month_ts"):
        return float(rs.next_utc_month_ts(float(now)))
    dt = _utc_dt(now)
    if dt.month == 12:
        nxt = _dt.datetime(dt.year + 1, 1, 1, tzinfo=_dt.timezone.utc)
    else:
        nxt = _dt.datetime(dt.year, dt.month + 1, 1, tzinfo=_dt.timezone.utc)
    return nxt.timestamp()


def _parse_retry_after(headers: Optional[Mapping[str, Any]], default_sec: int) -> int:
    if not headers:
        return default_sec
    raw = ""
    for k, v in headers.items():
        if str(k).lower() == "retry-after":
            raw = str(v or "").strip()
            break
    if not raw:
        return default_sec
    try:
        secs = int(float(raw))
    except ValueError:
        return default_sec
    return max(15, min(3600, secs))


def classify_http_failure(
    status_code: int,
    body_text: str = "",
    headers: Optional[Mapping[str, Any]] = None,
    *,
    env: Optional[Mapping[str, str]] = None,
    now: Optional[float] = None,
) -> tuple[str, float]:
    """分类 HTTP 失败原因，返回 (kind, until_ts)。

    kind 取值：quota_monthly | quota_daily | rate_limit | auth | transient
    """
    ts = time.time() if now is None else float(now)
    err_cd = max(1, _get_int_env("MAIL_ERROR_COOLDOWN_SEC", DEFAULT_ERROR_COOLDOWN_SEC, env))
    rate_cd = max(1, _get_int_env("MAIL_RATE_LIMIT_COOLDOWN_SEC", DEFAULT_RATE_LIMIT_COOLDOWN_SEC, env))
    auth_cd = max(1, _get_int_env("MAIL_AUTH_COOLDOWN_SEC", DEFAULT_AUTH_COOLDOWN_SEC, env))
    rs = _get_rust()
    if rs is not None and hasattr(rs, "classify_http_failure"):
        retry_raw = ""
        if headers:
            for k, v in headers.items():
                if str(k).lower() == "retry-after":
                    retry_raw = str(v or "").strip()
                    break
        kind, until_ts = rs.classify_http_failure(
            int(status_code),
            str(body_text or ""),
            retry_raw,
            err_cd,
            rate_cd,
            auth_cd,
            ts,
        )
        return str(kind), float(until_ts)
    body = (body_text or "").lower()

    # 1. 月额度耗尽
    if status_code in (400, 402, 429):
        if any(kw in body for kw in _MONTHLY_KEYWORDS) or (
            "monthly" in body and any(w in body for w in _MONTHLY_PAIR_WORDS)
        ):
            return "quota_monthly", next_utc_month_ts(ts)

    # 2. 日额度 / 余额耗尽
    if status_code == 402:
        return "quota_daily", next_utc_day_ts(ts)
    if status_code in (400, 429):
        has_quota_signal = any(kw in body for kw in _DAILY_QUOTA_KEYWORDS)
        has_burst_signal = ("rate_limit" in body or "rate limit" in body or "too many requests" in body)
        has_strong_quota = any(
            kw in body
            for kw in (
                "daily_quota",
                "daily limit",
                "daily quota",
                "quota",
                "not_enough_credits",
                "out_of_credits",
                "credit",
                "plan limit",
                "limit reached",
                "maximum number of emails",
            )
        )
        if has_strong_quota or (has_quota_signal and not has_burst_signal):
            return "quota_daily", next_utc_day_ts(ts)

    # 3. 突发限流（非日/月额度）
    if status_code == 429:
        wait_sec = _parse_retry_after(headers, rate_cd)
        return "rate_limit", ts + wait_sec

    # 4. 鉴权失败 / 账号审核中 / 发件人未验证
    if status_code in (401, 403) or any(kw in body for kw in _AUTH_BODY_KEYWORDS):
        return "auth", ts + auth_cd

    # 5. 其他错误（5xx / 408 / 其他 4xx）
    return "transient", ts + err_cd


def _build_request(
    provider: str,
    creds: Mapping[str, str],
    to_email: str,
    subject: str,
    html_body: str,
    text_body: str,
    env: Optional[Mapping[str, str]] = None,
    *,
    sender: Optional[str] = None,
    reply_to: Optional[str] = None,
) -> tuple[str, dict[str, str], dict[str, Any]]:
    mail_from, from_name, from_email, reply_email, reply_name = _parse_sender(
        env, sender=sender, reply_to=reply_to
    )

    if provider == "resend":
        headers = {
            "Authorization": f"Bearer {creds['api_key']}",
            "Content-Type": "application/json",
        }
        payload: dict[str, Any] = {
            "from": mail_from,
            "to": [to_email],
            "reply_to": reply_email,
            "subject": subject,
            "html": html_body,
            "text": text_body,
        }
        return "https://api.resend.com/emails", headers, payload

    if provider == "brevo":
        sender_obj: dict[str, str] = {"email": from_email}
        reply_obj: dict[str, str] = {"email": reply_email}
        if from_name:
            sender_obj["name"] = from_name
        if reply_name:
            reply_obj["name"] = reply_name
        headers = {
            "api-key": creds["api_key"],
            "Content-Type": "application/json",
            "Accept": "application/json",
        }
        payload = {
            "sender": sender_obj,
            "to": [{"email": to_email}],
            "replyTo": reply_obj,
            "subject": subject,
        }
        if html_body:
            payload["htmlContent"] = html_body
        if text_body:
            payload["textContent"] = text_body
        return "https://api.brevo.com/v3/smtp/email", headers, payload

    if provider == "smtp2go":
        url = _get_env("SMTP2GO_API_URL", env) or DEFAULT_SMTP2GO_API_URL
        headers = {
            "X-Smtp2go-Api-Key": creds["api_key"],
            "Content-Type": "application/json",
            "Accept": "application/json",
        }
        reply_header_val = f"{reply_name} <{reply_email}>" if reply_name else reply_email
        payload = {
            "sender": mail_from,
            "to": [to_email],
            "subject": subject,
            "custom_headers": [{"header": "Reply-To", "value": reply_header_val}],
        }
        if html_body:
            payload["html_body"] = html_body
        if text_body:
            payload["text_body"] = text_body
        return url, headers, payload

    if provider == "mailjet":
        raw_basic = f"{creds['api_key']}:{creds['api_secret']}".encode("utf-8")
        basic_b64 = base64.b64encode(raw_basic).decode("ascii")
        from_obj: dict[str, str] = {"Email": from_email}
        reply_mj: dict[str, str] = {"Email": reply_email}
        if from_name:
            from_obj["Name"] = from_name
        if reply_name:
            reply_mj["Name"] = reply_name
        msg: dict[str, Any] = {
            "From": from_obj,
            "To": [{"Email": to_email}],
            "ReplyTo": reply_mj,
            "Subject": subject,
        }
        if html_body:
            msg["HTMLPart"] = html_body
        if text_body:
            msg["TextPart"] = text_body
        headers = {
            "Authorization": f"Basic {basic_b64}",
            "Content-Type": "application/json",
            "Accept": "application/json",
        }
        return "https://api.mailjet.com/v3.1/send", headers, {"Messages": [msg]}

    raise ValueError(f"Unsupported mail provider: {provider}")


def _extract_mailjet_error(response: Any) -> Optional[tuple[int, str]]:
    """检查 Mailjet HTTP 200 响应体中的 Messages[0].Status 是否为 error。"""
    try:
        data = response.json()
    except Exception:  # noqa: BLE001
        return None
    if not isinstance(data, dict):
        return None
    messages = data.get("Messages")
    if not isinstance(messages, list) or not messages:
        return None
    first = messages[0]
    if not isinstance(first, dict):
        return None
    status = str(first.get("Status") or "").strip().lower()
    if status != "error":
        return None
    errors = first.get("Errors")
    err_status = 400
    err_parts: list[str] = []
    if isinstance(errors, list):
        for item in errors:
            if not isinstance(item, dict):
                continue
            code = item.get("StatusCode")
            if isinstance(code, int) and code >= 400:
                err_status = code
            msg = str(item.get("ErrorMessage") or item.get("ErrorCode") or "").strip()
            if msg:
                err_parts.append(msg)
    return err_status, " | ".join(err_parts) or "mailjet message error"


def _extract_smtp2go_error(response: Any) -> Optional[tuple[int, str]]:
    """检查 SMTP2GO HTTP 200 响应体中的 error / error_code / data.failed / failures。"""
    try:
        payload = response.json()
    except Exception:  # noqa: BLE001
        return None
    if not isinstance(payload, dict):
        return None

    data = payload.get("data")
    data_dict = data if isinstance(data, dict) else {}

    top_err = str(payload.get("error") or "").strip()
    top_code = str(payload.get("error_code") or "").strip()
    data_err = str(data_dict.get("error") or "").strip()
    data_code = str(data_dict.get("error_code") or "").strip()

    failures = data_dict.get("failures")
    failure_msgs: list[str] = []
    if isinstance(failures, list):
        for item in failures:
            s = str(item or "").strip()
            if s:
                failure_msgs.append(s)

    failed_count = 0
    if "failed" in data_dict:
        try:
            failed_count = int(data_dict.get("failed") or 0)
        except (TypeError, ValueError):
            failed_count = 0

    succeeded_zero = False
    if "succeeded" in data_dict:
        try:
            succeeded_zero = int(data_dict.get("succeeded") or 0) <= 0
        except (TypeError, ValueError):
            succeeded_zero = False

    has_error = bool(top_err or top_code or data_err or data_code or failure_msgs or failed_count > 0 or succeeded_zero)
    if not has_error:
        return None

    parts: list[str] = []
    for p in (top_code, top_err, data_code, data_err, *failure_msgs):
        if p and p not in parts:
            parts.append(p)
    err_msg = " | ".join(parts)[:400] or "smtp2go send failed"
    low = err_msg.lower()
    if any(kw in low for kw in ("monthly", "quota", "limit", "credit", "exceeded")):
        err_status = 429
    elif any(
        kw in low
        for kw in (
            "api_key",
            "api key",
            "unauthorized",
            "invalid_api",
            "auth",
            "unverified",
            "not verified",
            "sender",
            "domain",
        )
    ):
        err_status = 401
    else:
        err_status = 400
    return err_status, err_msg


def _send_smtp_sync(
    to_email: str,
    subject: str,
    html_body: str,
    text_body: str,
    env: Optional[Mapping[str, str]] = None,
    *,
    sender: Optional[str] = None,
    reply_to: Optional[str] = None,
) -> None:
    host = _get_env("SMTP_HOST", env)
    port = _get_int_env("SMTP_PORT", 587, env)
    user = _get_env("SMTP_USER", env)
    password = _get_env("SMTP_PASS", env)
    mail_from, _, _, reply_email, _ = _parse_sender(env, sender=sender, reply_to=reply_to)
    use_ssl = _get_env("SMTP_SSL", env, "0") == "1" or port == 465

    msg = EmailMessage()
    msg["From"] = mail_from
    msg["To"] = to_email
    msg["Subject"] = subject
    msg["Reply-To"] = reply_email
    msg.set_content(text_body)
    if html_body:
        msg.add_alternative(html_body, subtype="html")

    if use_ssl:
        with smtplib.SMTP_SSL(host, port, timeout=15) as smtp:
            smtp.login(user, password)
            smtp.send_message(msg)
    else:
        with smtplib.SMTP(host, port, timeout=15) as smtp:
            smtp.starttls()
            smtp.login(user, password)
            smtp.send_message(msg)


class _StdlibHttpResponse:
    """Minimal httpx-compatible response wrapper for urllib.request fallback."""

    def __init__(self, status_code: int, headers: Mapping[str, str], text: str) -> None:
        self.status_code = int(status_code)
        self.headers = dict(headers)
        self.text = text

    def json(self) -> Any:
        return json.loads(self.text) if self.text.strip() else {}


def _post_json_stdlib(
    url: str,
    headers: Mapping[str, str],
    payload: dict[str, Any],
    timeout: float = HTTP_TIMEOUT_SEC,
) -> _StdlibHttpResponse:
    data = json.dumps(payload).encode("utf-8")
    req_headers = dict(headers)
    if not any(k.lower() == "content-type" for k in req_headers):
        req_headers["Content-Type"] = "application/json"
    if not any(k.lower() == "accept" for k in req_headers):
        req_headers["Accept"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=req_headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            status_code = int(getattr(resp, "status", 200))
            resp_headers = dict(resp.headers.items()) if getattr(resp, "headers", None) else {}
            raw = resp.read().decode("utf-8", errors="replace")
            return _StdlibHttpResponse(status_code, resp_headers, raw)
    except urllib.error.HTTPError as exc:
        resp_headers = dict(exc.headers.items()) if exc.headers else {}
        raw = exc.read().decode("utf-8", errors="replace") if exc.fp is not None else ""
        return _StdlibHttpResponse(int(exc.code), resp_headers, raw)


def _response_text_snippet(response: Any) -> str:
    try:
        text = getattr(response, "text", "") or ""
        return str(text)[:500]
    except Exception:  # noqa: BLE001
        return ""


def _empty_provider_state(day_key: str, month_key: str) -> dict[str, Any]:
    return {
        "day": day_key,
        "day_count": 0,
        "month": month_key,
        "month_count": 0,
        "cooldown_until": 0.0,
        "remote_exhausted_until": 0.0,
        "last_error_kind": "",
        "last_status": 0,
        "last_success_ts": 0.0,
    }


def _default_state_path() -> Path:
    raw = os.environ.get("MAIL_STATE_PATH", "").strip()
    if raw:
        return Path(raw)
    data_raw = os.environ.get("COMMUNITY_DATA_DIR", "").strip()
    base = Path(data_raw) if data_raw else (SERVER_DIR / "data")
    return base / "mail_quota.json"


class MailRouter:
    """线程安全的邮件多通道轮换与故障/额度切换路由器。"""

    def __init__(self, state_path: Optional[Path | str] = None) -> None:
        self._state_path: Optional[Path] = Path(state_path) if state_path is not None else None
        self._lock = threading.Lock()
        self._next_index = 0
        self._providers: dict[str, dict[str, Any]] = {}
        self._load_state_locked()

    def _load_state_locked(self) -> None:
        if self._state_path is None or not self._state_path.exists():
            return
        try:
            data = json.loads(self._state_path.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            return
        if not isinstance(data, dict):
            return
        idx = data.get("next_index", 0)
        if isinstance(idx, int) and idx >= 0:
            self._next_index = idx
        provs = data.get("providers")
        if isinstance(provs, dict):
            for name in ALL_PROVIDERS:
                raw = provs.get(name)
                if not isinstance(raw, dict):
                    continue
                self._providers[name] = {
                    "day": str(raw.get("day") or ""),
                    "day_count": max(0, int(raw.get("day_count") or 0)),
                    "month": str(raw.get("month") or ""),
                    "month_count": max(0, int(raw.get("month_count") or 0)),
                    "cooldown_until": float(raw.get("cooldown_until") or 0.0),
                    "remote_exhausted_until": float(raw.get("remote_exhausted_until") or 0.0),
                    "last_error_kind": str(raw.get("last_error_kind") or ""),
                    "last_status": int(raw.get("last_status") or 0),
                    "last_success_ts": float(raw.get("last_success_ts") or 0.0),
                }

    def _persist_state_locked(self) -> None:
        if self._state_path is None:
            return
        try:
            self._state_path.parent.mkdir(parents=True, exist_ok=True)
            payload = {
                "next_index": self._next_index,
                "providers": {
                    name: {
                        "day": str(st.get("day") or ""),
                        "day_count": int(st.get("day_count") or 0),
                        "month": str(st.get("month") or ""),
                        "month_count": int(st.get("month_count") or 0),
                        "cooldown_until": float(st.get("cooldown_until") or 0.0),
                        "remote_exhausted_until": float(st.get("remote_exhausted_until") or 0.0),
                        "last_error_kind": str(st.get("last_error_kind") or ""),
                        "last_status": int(st.get("last_status") or 0),
                        "last_success_ts": float(st.get("last_success_ts") or 0.0),
                    }
                    for name, st in self._providers.items()
                },
            }
            tmp = self._state_path.with_suffix(self._state_path.suffix + ".tmp")
            fd = os.open(str(tmp), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump(payload, fh, ensure_ascii=False, separators=(",", ":"))
            os.chmod(tmp, 0o600)
            os.replace(tmp, self._state_path)
        except Exception as exc:  # noqa: BLE001
            log.warning("failed to persist mail quota state: %s", type(exc).__name__)

    def _ensure_state_locked(self, provider: str, now: float) -> dict[str, Any]:
        day_key = _utc_day_key(now)
        month_key = _utc_month_key(now)
        st = self._providers.get(provider)
        if st is None:
            st = _empty_provider_state(day_key, month_key)
            self._providers[provider] = st
            return st
        if st.get("day") != day_key:
            st["day"] = day_key
            st["day_count"] = 0
        if st.get("month") != month_key:
            st["month"] = month_key
            st["month_count"] = 0
        if float(st.get("remote_exhausted_until") or 0.0) <= now:
            st["remote_exhausted_until"] = 0.0
            if str(st.get("last_error_kind") or "").startswith("quota_"):
                st["last_error_kind"] = ""
        if float(st.get("cooldown_until") or 0.0) <= now:
            st["cooldown_until"] = 0.0
        return st

    def _limits(self, provider: str, env: Optional[Mapping[str, str]] = None) -> tuple[int, int]:
        daily = _get_int_env(_DAILY_LIMIT_ENV[provider], DEFAULT_DAILY_LIMITS[provider], env)
        monthly = _get_int_env(_MONTHLY_LIMIT_ENV[provider], DEFAULT_MONTHLY_LIMITS[provider], env)
        return daily, monthly

    def configured_providers(self, env: Optional[Mapping[str, str]] = None) -> list[str]:
        return [p for p in _provider_order(env) if _provider_credentials(p, env) is not None]

    def mail_configured(self, env: Optional[Mapping[str, str]] = None) -> bool:
        return bool(self.configured_providers(env)) or _smtp_configured(env)

    def _select_candidates(
        self, env: Optional[Mapping[str, str]] = None, now: Optional[float] = None
    ) -> list[str]:
        ts = time.time() if now is None else float(now)
        configured = self.configured_providers(env)
        if not configured:
            return []
        mode = _routing_mode(env)
        with self._lock:
            if mode == "round_robin":
                start = self._next_index % len(configured)
                ordered = configured[start:] + configured[:start]
                self._next_index = (self._next_index + 1) % max(1, len(configured))
            else:
                ordered = configured

            tier1: list[str] = []
            tier2: list[tuple[float, str]] = []
            for name in ordered:
                st = self._ensure_state_locked(name, ts)
                daily_limit, monthly_limit = self._limits(name, env)
                if daily_limit > 0 and int(st["day_count"]) >= daily_limit:
                    continue
                if monthly_limit > 0 and int(st["month_count"]) >= monthly_limit:
                    continue
                if float(st["remote_exhausted_until"]) > ts:
                    continue
                cd_until = float(st["cooldown_until"])
                if cd_until > ts:
                    tier2.append((cd_until, name))
                else:
                    tier1.append(name)

            tier2.sort(key=lambda pair: pair[0])
            return tier1 + [name for _, name in tier2]

    def _record_success(self, provider: str, status_code: int, now: Optional[float] = None) -> None:
        ts = time.time() if now is None else float(now)
        with self._lock:
            st = self._ensure_state_locked(provider, ts)
            st["day_count"] = int(st["day_count"]) + 1
            st["month_count"] = int(st["month_count"]) + 1
            st["cooldown_until"] = 0.0
            st["remote_exhausted_until"] = 0.0
            st["last_error_kind"] = ""
            st["last_status"] = int(status_code)
            st["last_success_ts"] = ts
            self._persist_state_locked()

    def _record_failure(
        self,
        provider: str,
        kind: str,
        until_ts: float,
        status_code: int = 0,
        now: Optional[float] = None,
    ) -> None:
        ts = time.time() if now is None else float(now)
        with self._lock:
            st = self._ensure_state_locked(provider, ts)
            st["last_error_kind"] = kind
            st["last_status"] = int(status_code)
            if kind in ("quota_daily", "quota_monthly"):
                st["remote_exhausted_until"] = max(float(st["remote_exhausted_until"]), float(until_ts))
            else:
                st["cooldown_until"] = max(float(st["cooldown_until"]), float(until_ts))
            self._persist_state_locked()

    def health_status(
        self, env: Optional[Mapping[str, str]] = None, now: Optional[float] = None
    ) -> dict[str, Any]:
        ts = time.time() if now is None else float(now)
        order = _provider_order(env)
        active = [p for p in order if _provider_credentials(p, env) is not None]
        reserved = [p for p in order if p not in active]
        smtp_ok = _smtp_configured(env)
        channels: dict[str, dict[str, Any]] = {}

        with self._lock:
            for name in order:
                st = self._ensure_state_locked(name, ts)
                is_conf = name in active
                daily_limit, monthly_limit = self._limits(name, env)
                day_used = int(st["day_count"])
                month_used = int(st["month_count"])
                local_daily_full = daily_limit > 0 and day_used >= daily_limit
                local_monthly_full = monthly_limit > 0 and month_used >= monthly_limit
                remote_full = float(st["remote_exhausted_until"]) > ts
                cooling = float(st["cooldown_until"]) > ts

                if not is_conf:
                    status = "reserved"
                    available = False
                elif remote_full or local_daily_full or local_monthly_full:
                    status = "quota_exhausted"
                    available = False
                elif cooling:
                    status = "cooldown"
                    available = False
                else:
                    status = "ready"
                    available = True

                channels[name] = {
                    "configured": is_conf,
                    "available": available,
                    "status": status,
                    "day": st["day"],
                    "day_used": day_used,
                    "day_limit": daily_limit,
                    "month": st["month"],
                    "month_used": month_used,
                    "month_limit": monthly_limit,
                }

        return {
            "configured": bool(active) or smtp_ok,
            "routing_mode": _routing_mode(env),
            "primary_provider": active[0] if active else "",
            "provider_order": order,
            "active_providers": active,
            "reserved_providers": reserved,
            "smtp_fallback": smtp_ok,
            "senders": {
                "noreply": resolve_sender_info("noreply", env=env)["from_email"],
                "hello": resolve_sender_info("hello", env=env)["from_email"],
                "support": resolve_sender_info("support", env=env)["from_email"],
                "reply_to": resolve_sender_info("noreply", env=env)["reply_to"],
            },
            "channels": channels,
        }

    async def send_email(
        self,
        to_email: str,
        subject: str,
        html_body: str,
        text_body: str,
        *,
        env: Optional[Mapping[str, str]] = None,
        now: Optional[float] = None,
        sender: Optional[str] = None,
        reply_to: Optional[str] = None,
        provider: Optional[str] = None,
    ) -> bool:
        ts = time.time() if now is None else float(now)
        pinned = (provider or "").strip().lower()
        if pinned:
            candidates = (
                [pinned]
                if (pinned in ALL_PROVIDERS and _provider_credentials(pinned, env) is not None)
                else []
            )
        else:
            candidates = self._select_candidates(env=env, now=ts)

        if candidates:
            async def _dispatch_candidates(post_fn) -> bool:
                for prov in candidates:
                    creds = _provider_credentials(prov, env)
                    if creds is None:
                        continue
                    url, headers, payload = _build_request(
                        prov,
                        creds,
                        to_email,
                        subject,
                        html_body,
                        text_body,
                        env=env,
                        sender=sender,
                        reply_to=reply_to,
                    )
                    try:
                        resp = await post_fn(url, headers, payload)
                    except Exception as exc:  # noqa: BLE001
                        kind, until_ts = classify_http_failure(0, "", None, env=env, now=ts)
                        self._record_failure(prov, kind, until_ts, status_code=0, now=ts)
                        log.warning(
                            "mail send error via %s (%s): %s; failing over",
                            prov,
                            kind,
                            type(exc).__name__,
                        )
                        continue

                    status_code = int(getattr(resp, "status_code", 0))
                    resp_headers = getattr(resp, "headers", None)
                    if 200 <= status_code < 300:
                        if prov == "mailjet":
                            mj_err = _extract_mailjet_error(resp)
                            if mj_err is not None:
                                err_status, err_msg = mj_err
                                kind, until_ts = classify_http_failure(
                                    err_status, err_msg, resp_headers, env=env, now=ts
                                )
                                self._record_failure(
                                    prov, kind, until_ts, status_code=err_status, now=ts
                                )
                                log.warning(
                                    "mail send failed via %s (http=%s, err_status=%s, kind=%s); failing over",
                                    prov,
                                    status_code,
                                    err_status,
                                    kind,
                                )
                                continue
                        elif prov == "smtp2go":
                            s2g_err = _extract_smtp2go_error(resp)
                            if s2g_err is not None:
                                err_status, err_msg = s2g_err
                                kind, until_ts = classify_http_failure(
                                    err_status, err_msg, resp_headers, env=env, now=ts
                                )
                                self._record_failure(
                                    prov, kind, until_ts, status_code=err_status, now=ts
                                )
                                log.warning(
                                    "mail send failed via %s (http=%s, err_status=%s, kind=%s); failing over",
                                    prov,
                                    status_code,
                                    err_status,
                                    kind,
                                )
                                continue
                        self._record_success(prov, status_code, now=ts)
                        log.info("email sent via %s (status=%s)", prov, status_code)
                        return True

                    body_snip = _response_text_snippet(resp)
                    kind, until_ts = classify_http_failure(
                        status_code, body_snip, resp_headers, env=env, now=ts
                    )
                    self._record_failure(prov, kind, until_ts, status_code=status_code, now=ts)
                    log.warning(
                        "mail send failed via %s (status=%s, kind=%s); failing over",
                        prov,
                        status_code,
                        kind,
                    )
                return False

            if httpx is not None:
                async with httpx.AsyncClient(timeout=HTTP_TIMEOUT_SEC) as client:
                    if await _dispatch_candidates(
                        lambda u, h, p: client.post(u, headers=h, json=p)
                    ):
                        return True
            else:
                if await _dispatch_candidates(
                    lambda u, h, p: asyncio.to_thread(_post_json_stdlib, u, h, p, HTTP_TIMEOUT_SEC)
                ):
                    return True

        if not pinned and _smtp_configured(env):
            try:
                await asyncio.to_thread(
                    _send_smtp_sync,
                    to_email,
                    subject,
                    html_body,
                    text_body,
                    env,
                    sender=sender,
                    reply_to=reply_to,
                )
                log.info("email sent via smtp fallback")
                return True
            except Exception as exc:  # noqa: BLE001
                log.warning("smtp fallback email error: %s", type(exc).__name__)
                return False

        if not candidates:
            log.warning("mail provider not available (no active channel or quota exhausted)")
        return False


_DEFAULT_ROUTER = MailRouter(state_path=_default_state_path())


def configured_providers(env: Optional[Mapping[str, str]] = None) -> list[str]:
    return _DEFAULT_ROUTER.configured_providers(env=env)


def mail_configured(env: Optional[Mapping[str, str]] = None) -> bool:
    return _DEFAULT_ROUTER.mail_configured(env=env)


def mail_health_status(
    env: Optional[Mapping[str, str]] = None, now: Optional[float] = None
) -> dict[str, Any]:
    return _DEFAULT_ROUTER.health_status(env=env, now=now)


async def send_email(
    to_email: str,
    subject: str,
    html_body: str,
    text_body: str,
    *,
    env: Optional[Mapping[str, str]] = None,
    sender: Optional[str] = None,
    reply_to: Optional[str] = None,
    provider: Optional[str] = None,
) -> bool:
    return await _DEFAULT_ROUTER.send_email(
        to_email,
        subject,
        html_body,
        text_body,
        env=env,
        sender=sender,
        reply_to=reply_to,
        provider=provider,
    )
