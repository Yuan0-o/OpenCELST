#!/usr/bin/env python3
"""/api/auth/* 与 /api/account/* —— OpenCELST 统一账号系统 FastAPI 路由。

* Web：跨子域 HttpOnly; Secure; SameSite=Lax; Domain=.opencelst.cv Cookie `oc_session` + 存在标识 `oc_auth_hint=1`
* 原生客户端（Android/iOS/Windows/MacOS/Linux）：Authorization: Bearer <token>
* 单账号唯一在线：登录/注册会吊销传入的旧 Cookie 会话与目标账号的全部历史会话
* 邮件发送：优先级故障转移（Brevo → Resend → SMTP2GO，可选 Mailjet；系统自动邮件默认发件人 noreply@opencelst.cv、公告 hello@opencelst.cv、回复/反馈 support@opencelst.cv），可选 SMTP 兜底
"""
from __future__ import annotations

import asyncio
import hmac
import logging
import os
import sqlite3
from pathlib import Path
from typing import Any, Optional

import httpx
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import FileResponse, JSONResponse

from server import auth_core as core
from server import auth_security as sec
from server import mail_router

log = logging.getLogger("opencelst.auth")

router = APIRouter(tags=["auth"])

SERVER_DIR = Path(__file__).resolve().parent
DATA_DIR = Path(os.environ.get("COMMUNITY_DATA_DIR", "") or (SERVER_DIR / "data"))

SESSION_COOKIE_NAME = "oc_session"
AUTH_HINT_COOKIE_NAME = "oc_auth_hint"

# 防滥注册 / 防爆破 / 验证码限流
LIMIT_REG_IP_10M = core.SlidingWindowLimiter(2, 600)
LIMIT_REG_IP_1H = core.SlidingWindowLimiter(2, 3600)
LIMIT_REG_IP_24H = core.SlidingWindowLimiter(5, 86400)
LIMIT_REG_GLOBAL_1H = core.SlidingWindowLimiter(30, 3600)
LIMIT_INVITE_APPLY_USER_10M = core.SlidingWindowLimiter(6, 600)
LIMIT_LOGIN_FAIL_ACCT = core.SlidingWindowLimiter(5, 900)
LIMIT_LOGIN_FAIL_IP = core.SlidingWindowLimiter(10, 900)
LIMIT_OTP_EMAIL_60S = core.SlidingWindowLimiter(1, core.EMAIL_CODE_RESEND_COOLDOWN_SEC)
LIMIT_OTP_EMAIL_1H = core.SlidingWindowLimiter(5, 3600)
LIMIT_OTP_IP_1H = core.SlidingWindowLimiter(8, 3600)
LIMIT_REDEEM_USER_10M = core.SlidingWindowLimiter(6, 600)
LIMIT_REDEEM_IP_10M = core.SlidingWindowLimiter(12, 600)
LIMIT_USERNAME_USER_10M = core.SlidingWindowLimiter(6, 600)
LIMIT_DELETE_FAIL_USER = core.SlidingWindowLimiter(5, 900)
LIMIT_DELETE_FAIL_IP = core.SlidingWindowLimiter(10, 900)
LIMIT_PW_CHANGE_FAIL_USER = core.SlidingWindowLimiter(5, 900)
LIMIT_PW_CHANGE_FAIL_IP = core.SlidingWindowLimiter(10, 900)
LIMIT_RESET_FAIL_IP = core.SlidingWindowLimiter(10, 900)
LIMIT_ABUSE_NOTIFY_EMAIL_1H = core.SlidingWindowLimiter(2, 3600)
LIMIT_CAPTCHA_IP_1M = core.SlidingWindowLimiter(20, 60)
LIMIT_CAPTCHA_VERIFY_IP_10M = core.SlidingWindowLimiter(25, 600)
LIMIT_HV_IP_1M = core.SlidingWindowLimiter(30, 60)
REPLAY_GUARD = core.ChallengeReplayGuard()
CAPTCHA_REPLAY_GUARD = core.ChallengeReplayGuard()
HUMAN_CHALLENGE_REPLAY_GUARD = core.ChallengeReplayGuard()
HUMAN_TOKEN_REPLAY_GUARD = core.ChallengeReplayGuard()
RISK_ENGINE = sec.AuthRiskEngine()

_STORE: Optional[core.AccountStore] = None


def _env(key: str, default: str = "") -> str:
    return str(os.environ.get(key, default) or default).strip()


def _auth_secret() -> str:
    return _env("AUTH_SECRET") or _env("FEEDBACK_KEY_PEPPER") or "oc-auth-local-dev-secret"


def _session_ttl() -> int:
    try:
        return max(3600, int(_env("AUTH_SESSION_TTL_SEC", str(core.SESSION_DEFAULT_TTL_SEC))))
    except ValueError:
        return core.SESSION_DEFAULT_TTL_SEC


def get_store() -> core.AccountStore:
    global _STORE
    if _STORE is None:
        db_raw = _env("AUTH_DB_PATH")
        db_path = Path(db_raw) if db_raw else (DATA_DIR / "accounts.db")
        av_raw = _env("AUTH_AVATAR_DIR")
        av_dir = Path(av_raw) if av_raw else (db_path.parent / "avatars")
        _STORE = core.AccountStore(db_path, avatar_dir=av_dir, secret=_auth_secret())
    return _STORE


def reset_store_for_tests(store: Optional[core.AccountStore]) -> None:
    global _STORE
    _STORE = store


_ALL_RATE_LIMITERS = (
    LIMIT_CAPTCHA_IP_1M,
    LIMIT_CAPTCHA_VERIFY_IP_10M,
    LIMIT_HV_IP_1M,
    LIMIT_REG_IP_10M,
    LIMIT_REG_IP_1H,
    LIMIT_REG_IP_24H,
    LIMIT_REG_GLOBAL_1H,
    LIMIT_INVITE_APPLY_USER_10M,
    LIMIT_LOGIN_FAIL_ACCT,
    LIMIT_LOGIN_FAIL_IP,
    LIMIT_PW_CHANGE_FAIL_USER,
    LIMIT_PW_CHANGE_FAIL_IP,
    LIMIT_RESET_FAIL_IP,
    LIMIT_OTP_EMAIL_60S,
    LIMIT_OTP_EMAIL_1H,
    LIMIT_OTP_IP_1H,
    LIMIT_ABUSE_NOTIFY_EMAIL_1H,
    LIMIT_REDEEM_USER_10M,
    LIMIT_REDEEM_IP_10M,
    LIMIT_USERNAME_USER_10M,
    LIMIT_DELETE_FAIL_USER,
    LIMIT_DELETE_FAIL_IP,
)


def reset_rate_limiters() -> None:
    """Clear risk state and every rate limiter. Replay guards stay intact."""
    RISK_ENGINE.clear()
    for limiter in _ALL_RATE_LIMITERS:
        limiter.clear()
    try:
        from server import community as _community

        for limiter in (
            _community.LIMIT_CREATE_IP,
            _community.LIMIT_CREATE_GLOBAL,
            _community.LIMIT_REPLY_IP,
            _community.LIMIT_LOOKUP_IP,
            _community.LIMIT_BADKEY_IP,
        ):
            limiter.clear()
    except Exception:
        pass


def reset_security_state_for_tests() -> None:
    reset_rate_limiters()
    CAPTCHA_REPLAY_GUARD._used.clear()
    HUMAN_CHALLENGE_REPLAY_GUARD._used.clear()
    HUMAN_TOKEN_REPLAY_GUARD._used.clear()
    REPLAY_GUARD._used.clear()


def mail_configured() -> bool:
    return mail_router.mail_configured()


def auth_health_status() -> dict[str, Any]:
    try:
        user_count = get_store().count_users()
    except Exception:
        user_count = -1
    return {
        "enabled": True,
        "hash_backend": (
            "argon2id-rust"
            if core.HAS_RUST_NATIVE
            else ("argon2id" if core.HAS_ARGON2 else "scrypt")
        ),
        "avatar_backend": (
            "rust"
            if core.HAS_RUST_NATIVE
            else ("pillow" if core.HAS_PILLOW else "raw")
        ),
        "rust_native": bool(core.HAS_RUST_NATIVE),
        "pillow_enabled": bool(core.HAS_PILLOW),
        "mail_configured": mail_configured(),
        "mail_providers": mail_router.configured_providers(),
        "mail_rotation": mail_router.mail_health_status(),
        "turnstile": bool(_env("TURNSTILE_SECRET") and _env("TURNSTILE_SITE_KEY")),
        "human_verify_enabled": True,
        "graphic_captcha_enabled": True,
        "graphic_captcha_always_enabled": True,
        "graphic_captcha_length": sec.GRAPHIC_CAPTCHA_LENGTH,
        "pro_enabled": True,
        "user_count": user_count,
    }


def _client_ip(request: Request) -> str:
    h = request.headers
    ip = (
        h.get("cf-connecting-ip")
        or (h.get("x-forwarded-for") or "").split(",")[0].strip()
        or (h.get("x-real-ip") or "").strip()
    )
    if not ip and request.client:
        ip = request.client.host
    return ip or "unknown"


def _request_location(request: Request) -> str:
    h = request.headers
    country = (h.get("cf-ipcountry") or "").strip().upper()
    city_or_region = (h.get("cf-ipcity") or h.get("cf-region") or "").strip()
    return core.format_email_location(country, city_or_region)


def _is_https(request: Request) -> bool:
    proto = (request.headers.get("x-forwarded-proto") or "").split(",")[0].strip().lower()
    if proto:
        return proto == "https"
    return request.url.scheme.lower() == "https"


def _cookie_domain(request: Request) -> Optional[str]:
    host = (request.headers.get("x-forwarded-host") or request.headers.get("host") or "").split(":")[0].strip().lower()
    configured = _env("AUTH_COOKIE_DOMAIN", ".opencelst.cv")
    if not host or host in ("localhost", "127.0.0.1"):
        return None
    if host.endswith(".opencelst.cv") or host == "opencelst.cv":
        return configured or ".opencelst.cv"
    return None


def _extract_token(request: Request) -> Optional[str]:
    auth_hdr = (request.headers.get("authorization") or "").strip()
    if auth_hdr.lower().startswith("bearer "):
        tok = auth_hdr[7:].strip()
        if tok:
            return tok
    cookie_tok = (request.cookies.get(SESSION_COOKIE_NAME) or "").strip()
    return cookie_tok or None


def _set_auth_cookies(response: JSONResponse, token: str, request: Request) -> None:
    domain = _cookie_domain(request)
    secure = _is_https(request) or bool(domain)
    ttl = _session_ttl()
    kwargs: dict[str, Any] = {
        "max_age": ttl,
        "path": "/",
        "secure": secure,
        "samesite": "lax",
    }
    if domain:
        kwargs["domain"] = domain
    response.set_cookie(SESSION_COOKIE_NAME, token, httponly=True, **kwargs)
    response.set_cookie(AUTH_HINT_COOKIE_NAME, "1", httponly=False, **kwargs)


def _clear_auth_cookies(response: JSONResponse, request: Request) -> None:
    domain = _cookie_domain(request)
    secure = _is_https(request) or bool(domain)
    kwargs: dict[str, Any] = {
        "path": "/",
        "secure": secure,
        "samesite": "lax",
    }
    if domain:
        kwargs["domain"] = domain
    response.delete_cookie(SESSION_COOKIE_NAME, httponly=True, **kwargs)
    response.delete_cookie(AUTH_HINT_COOKIE_NAME, httponly=False, **kwargs)


def _json(data: Any, status: int = 200, *, cache: str = "no-store") -> JSONResponse:
    return JSONResponse(data, status_code=status, headers={"Cache-Control": cache, "Pragma": "no-cache"})


def _err(message: str, status: int = 400, extra: Optional[dict[str, Any]] = None) -> JSONResponse:
    body: dict[str, Any] = {"ok": False, "error": message}
    if extra:
        body.update(extra)
    return _json(body, status)


def _public_api_base(request: Request) -> str:
    env_base = _env("PUBLIC_API_BASE_URL")
    if env_base:
        return env_base.rstrip("/")
    proto = "https" if _is_https(request) else request.url.scheme
    host = (request.headers.get("x-forwarded-host") or request.headers.get("host") or "").strip()
    host_only = host.split(":")[0].lower()
    if host_only == "opencelst.cv" or host_only.endswith(".opencelst.cv"):
        return f"https://{host}"
    if host_only in ("127.0.0.1", "localhost"):
        origin = (request.headers.get("origin") or request.headers.get("referer") or "").lower()
        if "opencelst.cv" in origin:
            return "https://api.opencelst.cv"
    if host:
        return f"{proto}://{host}"
    return "https://api.opencelst.cv"


async def _turnstile_ok(token: str, ip: str) -> bool:
    secret = _env("TURNSTILE_SECRET")
    if not secret:
        return True
    if not token:
        return False
    try:
        async with httpx.AsyncClient(timeout=10) as client:
            r = await client.post(
                "https://challenges.cloudflare.com/turnstile/v0/siteverify",
                data={"secret": secret, "response": token, "remoteip": ip},
            )
        return bool(r.json().get("success"))
    except Exception:  # noqa: BLE001
        return False


async def _verify_human_proof(
    payload: dict[str, Any],
    ip: str,
    iph: str,
    *,
    purpose: str,
) -> bool:
    """校验单次人机验证凭证（优先内置滑块令牌，其次已配置的 Turnstile）。

    绝不在 TURNSTILE_SECRET 为空时静默放行。
    """
    human_token = str(payload.get("human_token") or "").strip()
    if human_token and sec.verify_human_token(
        _auth_secret(),
        iph,
        human_token,
        expected_purpose=purpose,
        replay_guard=HUMAN_TOKEN_REPLAY_GUARD,
    ):
        return True
    if _env("TURNSTILE_SECRET"):
        turnstile = str(payload.get("turnstile") or "").strip()
        if turnstile and await _turnstile_ok(turnstile, ip):
            return True
    return False


def _is_ip_whitelisted(ip: str) -> bool:
    try:
        return bool(get_store().is_ip_whitelisted(ip))
    except Exception:
        return False


def _ip_limiter_hit(limiter: core.SlidingWindowLimiter, ip: str, iph: str) -> bool:
    if _is_ip_whitelisted(ip):
        return True
    return limiter.hit(iph)


def _ip_limiter_retry_after(limiter: core.SlidingWindowLimiter, ip: str, iph: str) -> int:
    if _is_ip_whitelisted(ip):
        return 0
    return limiter.retry_after(iph)


def _check_graphic_captcha(payload: dict[str, Any], iph: str, *, proof_purpose: str = "register", ip: str = "") -> Optional[JSONResponse]:
    """校验四位图形数字字母验证码（始终启用；错码立即销毁防爆破，正确则延迟至业务成功后消费；也接受同目的签名 proof）。"""
    captcha_proof = str(payload.get("captcha_proof") or "").strip()
    if captcha_proof and sec.verify_captcha_proof(
        _auth_secret(), iph, captcha_proof, expected_purpose=proof_purpose
    ):
        return None
    if not _ip_limiter_hit(LIMIT_CAPTCHA_VERIFY_IP_10M, ip, iph):
        return _err("图形验证码尝试过于频繁，请稍后再试", 429)
    captcha_ok, captcha_err = sec.verify_graphic_captcha(
        _auth_secret(),
        str(payload.get("captcha_token") or ""),
        str(payload.get("captcha_code") or ""),
        replay_guard=CAPTCHA_REPLAY_GUARD,
        consume_on_success=False,
    )
    if not captcha_ok:
        return _err(
            captcha_err or "图形验证码不正确，请重新输入",
            400,
            {"code": "captcha_invalid", "field": "captcha"},
        )
    return None


def _consume_graphic_captcha(payload: dict[str, Any]) -> None:
    """在受保护操作成功后消费图形验证码令牌，防止重放。"""
    token = str(payload.get("captcha_token") or "").strip()
    if token:
        sec.consume_graphic_captcha(_auth_secret(), token, CAPTCHA_REPLAY_GUARD)


async def _evaluate_request_risk(
    request: Request,
    ip: str,
    iph: str,
    *,
    scene: str,
    user_id: str = "",
    account_key: str = "",
) -> sec.RiskAssessment:
    ext_risk: Optional[bool] = None
    intel_url = _env("IP_RISK_API_URL")
    if intel_url:
        try:
            timeout_sec = float(_env("IP_RISK_API_TIMEOUT_SEC", "1.5"))
        except ValueError:
            timeout_sec = 1.5
        ext_risk = await asyncio.to_thread(
            sec.check_external_ip_intel,
            ip,
            api_url=intel_url,
            timeout_sec=timeout_sec,
        )
    store = get_store()
    ip_wl = False
    user_wl = False
    risk_overrides: dict[str, list[str]] = {}
    try:
        ip_wl = store.is_ip_whitelisted(ip)
        if user_id:
            user_wl = store.is_user_whitelisted(user_id)
        risk_overrides = store.get_risk_policy_overrides()
    except Exception:
        pass
    return RISK_ENGINE.evaluate(
        ip,
        iph,
        request.headers,
        scene=scene,
        user_id=user_id,
        account_key=account_key,
        external_risk=ext_risk,
        ip_whitelisted=ip_wl,
        user_whitelisted=user_wl,
        extra_allow_ips=risk_overrides.get("ip_allow_cidrs"),
        extra_block_ips=risk_overrides.get("ip_block_cidrs"),
        extra_allow_asns=risk_overrides.get("asn_allow"),
        extra_block_asns=risk_overrides.get("asn_block"),
    )


def verify_captcha_payload(
    payload: dict[str, Any],
    *,
    required: bool = False,
) -> Optional[JSONResponse]:
    """兼容调用方（如 community.py）的图形验证码校验适配器。"""
    captcha_token = str(payload.get("captcha_token") or "").strip()
    captcha_code = str(payload.get("captcha_code") or "").strip()
    if not required and not captcha_token and not captcha_code:
        return None
    ok, err_msg = sec.verify_graphic_captcha(
        _auth_secret(),
        captcha_token,
        captcha_code,
        replay_guard=CAPTCHA_REPLAY_GUARD,
    )
    if ok:
        return None
    return _err(
        err_msg or "图形验证码不正确，请刷新重试",
        400,
        {"code": "captcha_invalid", "field": "captcha"},
    )


async def verify_human_payload(
    request: Request,
    payload: dict[str, Any],
    ip: str,
    iph: str,
    *,
    scene: str = "login",
    required: bool = False,
) -> Optional[JSONResponse]:
    """兼容调用方（如 community.py）的人机验证校验适配器。"""
    risk = await _evaluate_request_risk(request, ip, iph, scene=scene)
    must_verify = required or risk.require_human_verify or bool(_env("TURNSTILE_SECRET"))
    if not must_verify:
        return None
    if await _verify_human_proof(payload, ip, iph, purpose=scene):
        return None
    return _err(
        risk.summary or "人机验证失败，请刷新后重试",
        403,
        {
            "code": "human_verification_required",
            "require_human_verify": True,
            "risk_reasons": list(risk.reasons),
            "risk_summary": risk.summary,
            "human_challenge": sec.issue_human_challenge(
                _auth_secret(), iph, purpose=scene
            ),
        },
    )


# ---------------------------------------------------------------------------
# 邮件发送（Brevo → Resend → SMTP2GO 优先级故障转移，可选 Mailjet 与 SMTP 兜底）
# ---------------------------------------------------------------------------


async def send_email(
    to_email: str,
    subject: str,
    html_body: str,
    text_body: str,
    *,
    sender: str = "noreply",
    reply_to: Optional[str] = None,
) -> bool:
    return await mail_router.send_email(
        to_email,
        subject,
        html_body,
        text_body,
        sender=sender,
        reply_to=reply_to,
    )


async def send_announcement_email(
    to_email: str,
    title: str,
    body_paragraphs: list[str],
    *,
    nickname: str = "",
    cta_label: str = "",
    cta_url: str = "",
    preheader: str = "",
) -> bool:
    subject, html_body, text_body = core.render_announcement_email(
        title,
        body_paragraphs,
        nickname=nickname,
        cta_label=cta_label,
        cta_url=cta_url,
        preheader=preheader,
    )
    return await mail_router.send_email(
        to_email,
        subject,
        html_body,
        text_body,
        sender="hello",
    )


_bg_mail_tasks: set[asyncio.Task] = set()


def _schedule_welcome_email(to_email: str, nickname: str, user_id: str) -> None:
    subject, html_body, text_body = core.render_welcome_email(nickname, user_id)

    async def _run() -> None:
        await send_email(to_email, subject, html_body, text_body)

    try:
        task = asyncio.get_running_loop().create_task(_run())
        _bg_mail_tasks.add(task)
        task.add_done_callback(_bg_mail_tasks.discard)
    except RuntimeError:
        pass


def _schedule_account_deleted_email(to_email: str, nickname: str, user_id: str) -> None:
    subject, html_body, text_body = core.render_account_deleted_email(nickname, user_id, to_email)

    async def _run() -> None:
        await send_email(to_email, subject, html_body, text_body)

    try:
        task = asyncio.get_running_loop().create_task(_run())
        _bg_mail_tasks.add(task)
        task.add_done_callback(_bg_mail_tasks.discard)
    except RuntimeError:
        pass


def _schedule_email_changed_email(to_email: str, nickname: str, user_id: str) -> None:
    subject, html_body, text_body = core.render_email_changed_email(nickname, user_id, to_email)

    async def _run() -> None:
        await send_email(to_email, subject, html_body, text_body)

    try:
        task = asyncio.get_running_loop().create_task(_run())
        _bg_mail_tasks.add(task)
        task.add_done_callback(_bg_mail_tasks.discard)
    except RuntimeError:
        pass


def _schedule_password_changed_email(
    to_email: str,
    nickname: str,
    user_id: str,
    *,
    method: str = "change",
    ip: str = "",
    device: str = "",
    location: str = "",
) -> None:
    subject, html_body, text_body = core.render_password_changed_email(
        nickname,
        user_id,
        method=method,
        ip=ip,
        device=device,
        location=location,
    )

    async def _run() -> None:
        await send_email(to_email, subject, html_body, text_body)

    try:
        task = asyncio.get_running_loop().create_task(_run())
        _bg_mail_tasks.add(task)
        task.add_done_callback(_bg_mail_tasks.discard)
    except RuntimeError:
        pass


def _schedule_premium_thank_you_email(
    to_email: str,
    nickname: str,
    user_id: str,
    *,
    duration_days: int = 0,
    expires_at: Optional[int] = None,
    stacked: bool = False,
) -> None:
    subject, html_body, text_body = core.render_premium_thank_you_email(
        nickname,
        user_id,
        duration_days=duration_days,
        expires_at=expires_at,
        stacked=stacked,
    )

    async def _run() -> None:
        await send_email(to_email, subject, html_body, text_body)

    try:
        task = asyncio.get_running_loop().create_task(_run())
        _bg_mail_tasks.add(task)
        task.add_done_callback(_bg_mail_tasks.discard)
    except RuntimeError:
        pass


def _schedule_invite_reward_email(
    to_email: str,
    nickname: str,
    user_id: str,
    *,
    role: str,
    partner_nickname: str,
    reward_days: int = core.INVITE_REWARD_DAYS,
    voucher_code: str = "",
    invite_code: str = "",
    redemption_id: Optional[int] = None,
    expires_at: Optional[int] = None,
) -> None:
    subject, html_body, text_body = core.render_invite_reward_email(
        nickname,
        user_id,
        role=role,
        partner_nickname=partner_nickname,
        reward_days=reward_days,
        voucher_code=voucher_code,
        invite_code=invite_code,
        expires_at=expires_at,
    )

    async def _run() -> None:
        ok = await send_email(to_email, subject, html_body, text_body)
        if ok and redemption_id is not None:
            try:
                get_store().mark_invite_reward_email_sent(redemption_id=redemption_id, role=role)
            except Exception:  # noqa: BLE001
                log.warning(
                    "failed to record invite reward email sent (redemption=%s role=%s)",
                    redemption_id,
                    role,
                )
        elif not ok:
            log.warning(
                "invite reward voucher email failed (redemption=%s role=%s uid=%s)",
                redemption_id,
                role,
                user_id,
            )

    try:
        task = asyncio.get_running_loop().create_task(_run())
        _bg_mail_tasks.add(task)
        task.add_done_callback(_bg_mail_tasks.discard)
    except RuntimeError:
        pass


def _schedule_invite_reward_bundle(bundle: Optional[dict[str, Any]]) -> None:
    if not bundle:
        return
    inviter = bundle.get("inviter")
    invitee = bundle.get("invitee")
    if not isinstance(inviter, dict) or not isinstance(invitee, dict):
        return
    inviter_email = str(inviter.get("email") or "").strip()
    invitee_email = str(invitee.get("email") or "").strip()
    inviter_voucher = str(inviter.get("voucher_code") or "").strip()
    invitee_voucher = str(invitee.get("voucher_code") or "").strip()
    if not inviter_email or not invitee_email or not inviter_voucher or not invitee_voucher:
        return
    redemption_id = bundle.get("redemption_id")
    rid = int(redemption_id) if redemption_id is not None else None
    invite_code = str(bundle.get("invite_code") or "")
    days = int(bundle.get("reward_days") or core.INVITE_REWARD_DAYS)
    _schedule_invite_reward_email(
        inviter_email,
        str(inviter.get("username") or ""),
        str(inviter.get("user_id") or ""),
        role="inviter",
        partner_nickname=str(invitee.get("username") or ""),
        reward_days=days,
        voucher_code=inviter_voucher,
        invite_code=invite_code,
        redemption_id=rid,
    )
    _schedule_invite_reward_email(
        invitee_email,
        str(invitee.get("username") or ""),
        str(invitee.get("user_id") or ""),
        role="invitee",
        partner_nickname=str(inviter.get("username") or ""),
        reward_days=days,
        voucher_code=invitee_voucher,
        invite_code=invite_code,
        redemption_id=rid,
    )


def _schedule_account_banned_email(
    to_email: str,
    nickname: str,
    user_id: str,
    *,
    reason: str = "",
    banned_at: Optional[int] = None,
) -> None:
    if not to_email:
        return
    subject, html_body, text_body = core.render_account_banned_email(
        nickname,
        user_id,
        reason=reason,
        banned_at=banned_at,
    )

    async def _run() -> None:
        try:
            ok = await send_email(to_email, subject, html_body, text_body)
            if not ok:
                log.warning("account_banned email delivery returned False for user_id=%s", user_id)
        except Exception:
            log.exception("account_banned email delivery failed for user_id=%s", user_id)

    try:
        task = asyncio.get_running_loop().create_task(_run())
        _bg_mail_tasks.add(task)
        task.add_done_callback(_bg_mail_tasks.discard)
    except RuntimeError:
        pass


def _schedule_account_unbanned_email(
    to_email: str,
    nickname: str,
    user_id: str,
    *,
    unbanned_at: Optional[int] = None,
) -> None:
    if not to_email:
        return
    subject, html_body, text_body = core.render_account_unbanned_email(
        nickname,
        user_id,
        unbanned_at=unbanned_at,
    )

    async def _run() -> None:
        try:
            ok = await send_email(to_email, subject, html_body, text_body)
            if not ok:
                log.warning("account_unbanned email delivery returned False for user_id=%s", user_id)
        except Exception:
            log.exception("account_unbanned email delivery failed for user_id=%s", user_id)

    try:
        task = asyncio.get_running_loop().create_task(_run())
        _bg_mail_tasks.add(task)
        task.add_done_callback(_bg_mail_tasks.discard)
    except RuntimeError:
        pass


def _schedule_abuse_blacklisted_email(
    to_email: str,
    *,
    reason: str = core.ACCOUNT_CHURN_REASON,
    ip_masked: str = "",
    ip_blacklisted: bool = True,
    email_blacklisted: bool = True,
    blacklisted_at: Optional[int] = None,
) -> bool:
    clean = str(to_email or "").strip().lower()
    if not clean or "@" not in clean:
        return False
    canon = core.canonicalize_email(clean)
    if not LIMIT_ABUSE_NOTIFY_EMAIL_1H.hit(canon):
        return False
    subject, html_body, text_body = core.render_abuse_blacklisted_email(
        clean,
        reason=reason,
        ip_masked=ip_masked,
        ip_blacklisted=ip_blacklisted,
        email_blacklisted=email_blacklisted,
        blacklisted_at=blacklisted_at,
    )

    async def _run() -> None:
        try:
            ok = await send_email(clean, subject, html_body, text_body)
            if not ok:
                log.warning("abuse_blacklisted email delivery returned False")
        except Exception:
            log.exception("abuse_blacklisted email delivery failed")

    try:
        task = asyncio.get_running_loop().create_task(_run())
        _bg_mail_tasks.add(task)
        task.add_done_callback(_bg_mail_tasks.discard)
        return True
    except RuntimeError:
        return False


def _handle_churn_blacklist_error(exc: core.AuthError) -> JSONResponse:
    raw_extra = dict(exc.extra or {})
    notify_emails = raw_extra.pop("notify_emails", None) or []
    ip_masked = str(raw_extra.get("ip_masked") or "")
    ip_bl = bool(raw_extra.get("ip_blacklisted", False))
    em_bl = bool(raw_extra.get("email_blacklisted", False))
    blacklisted_at = raw_extra.get("blacklisted_at")
    for addr in notify_emails:
        _schedule_abuse_blacklisted_email(
            str(addr),
            reason=core.ACCOUNT_CHURN_REASON,
            ip_masked=ip_masked,
            ip_blacklisted=ip_bl,
            email_blacklisted=em_bl,
            blacklisted_at=int(blacklisted_at) if isinstance(blacklisted_at, (int, float)) else None,
        )
    return _err(str(exc), exc.status_code, raw_extra)


def _reject_if_ip_blacklisted(request: Request) -> Optional[JSONResponse]:
    ip = _client_ip(request)
    if get_store().is_ip_blacklisted(ip):
        return _err(
            core.IP_BLACKLISTED_MSG,
            403,
            {"code": "ip_blacklisted", "appeal_email": core.SUPPORT_APPEAL_EMAIL},
        )
    return None


def _schedule_email_unbound_email(to_email: str, nickname: str, user_id: str) -> None:
    subject, html_body, text_body = core.render_email_unbound_email(nickname, user_id, to_email)

    async def _run() -> None:
        await send_email(to_email, subject, html_body, text_body)

    try:
        task = asyncio.get_running_loop().create_task(_run())
        _bg_mail_tasks.add(task)
        task.add_done_callback(_bg_mail_tasks.discard)
    except RuntimeError:
        pass


# ---------------------------------------------------------------------------
# FastAPI 鉴权依赖
# ---------------------------------------------------------------------------


class SessionInvalidatedError(HTTPException):
    def __init__(self, code: str, message: str) -> None:
        self.code = code
        self.message = message
        self.status_code = 401
        self.detail = message
        self.headers = {"X-Auth-Invalid-Code": code}
        try:
            super().__init__(status_code=401, detail=message, headers=self.headers)
        except TypeError:
            super().__init__(message)


def get_revoked_session_error(request: Request) -> Optional[SessionInvalidatedError]:
    tok = _extract_token(request)
    if not tok:
        return None
    detail = get_store().get_session_revocation_detail(tok)
    if not detail:
        return None
    reason = str(detail.get("reason") or "")
    if reason == core.SESSION_REVOKED_REASON_BANNED:
        return SessionInvalidatedError(
            "session_revoked_banned",
            core.format_account_banned_message(
                str(detail.get("user_id") or ""),
                str(detail.get("ban_reason") or ""),
            ),
        )
    if reason == core.SESSION_REVOKED_REASON_PASSWORD_RESET:
        return SessionInvalidatedError(
            "session_revoked_password_reset",
            core.SESSION_REVOKED_PASSWORD_RESET_MSG,
        )
    if reason == core.SESSION_REVOKED_REASON_PASSWORD_CHANGE:
        return SessionInvalidatedError(
            "session_revoked_password_change",
            core.SESSION_REVOKED_PASSWORD_CHANGE_MSG,
        )
    return None


def get_optional_user(request: Request) -> Optional[dict[str, Any]]:
    token = _extract_token(request)
    if not token:
        return None
    store = get_store()
    row = store.get_user_by_session(token)
    if not row:
        return None
    ban_event = store.record_user_ip_and_check_jump(
        user_id=str(row["user_id"]),
        ip=_client_ip(request),
        ua=request.headers.get("user-agent", ""),
        device_id=request.headers.get("x-device-id", ""),
    )
    if ban_event is not None:
        if ban_event.get("email"):
            _schedule_account_banned_email(
                str(ban_event["email"]),
                str(ban_event.get("username") or ""),
                str(ban_event.get("user_id") or ""),
                reason=str(ban_event.get("reason") or ""),
                banned_at=ban_event.get("banned_at"),
            )
        return None
    return store.public_user_dict(row, avatar_base_url=_public_api_base(request))


def get_current_user(request: Request) -> Optional[dict[str, Any]]:
    return get_optional_user(request)


def require_current_user(request: Request) -> dict[str, Any]:
    user = get_optional_user(request)
    if not user:
        revoked_err = get_revoked_session_error(request)
        if revoked_err is not None:
            raise revoked_err
        raise HTTPException(status_code=401, detail="请先登录")
    return user


# ---------------------------------------------------------------------------
# 公开认证接口（/api/auth/*）
# ---------------------------------------------------------------------------


@router.get("/api/auth/config")
async def auth_config():
    return _json(
        {
            "ok": True,
            "turnstile_site_key": _env("TURNSTILE_SITE_KEY"),
            "turnstile_enabled": bool(_env("TURNSTILE_SECRET") and _env("TURNSTILE_SITE_KEY")),
            "human_verify_enabled": True,
            "graphic_captcha_enabled": True,
            "graphic_captcha_always_enabled": True,
            "graphic_captcha_length": sec.GRAPHIC_CAPTCHA_LENGTH,
            "mail_enabled": mail_configured(),
        },
        cache="public, max-age=60, s-maxage=300",
    )


@router.get("/api/auth/captcha")
@router.get("/api/auth/captcha/", include_in_schema=False)
async def auth_graphic_captcha(request: Request, theme: str = Query("light")):
    ip = _client_ip(request)
    iph = core.hash_ip(ip, _auth_secret())
    if not _ip_limiter_hit(LIMIT_CAPTCHA_IP_1M, ip, iph):
        return _err("图形验证码刷新过于频繁，请稍后再试", 429)
    dark = str(theme or "").strip().lower() == "dark"
    cap = sec.issue_graphic_captcha(_auth_secret(), dark=dark)
    return _json({"ok": True, **cap})


@router.post("/api/auth/captcha/verify")
async def auth_graphic_captcha_verify(request: Request):
    try:
        payload = await request.json()
    except ValueError:
        return _err("请求格式错误", 400)
    if not isinstance(payload, dict):
        return _err("请求格式错误", 400)
    ip = _client_ip(request)
    iph = core.hash_ip(ip, _auth_secret())
    purpose = str(payload.get("purpose") or "register").strip()
    if purpose not in sec.VALID_HUMAN_PURPOSES:
        purpose = "register"
    err = _check_graphic_captcha(payload, iph, proof_purpose=purpose, ip=ip)
    if err is not None:
        return err
    _consume_graphic_captcha(payload)
    proof = sec.issue_captcha_proof(_auth_secret(), iph, purpose=purpose)
    return _json({"ok": True, "captcha_proof": proof, "expires_in": 600})


@router.get("/api/auth/human-verify/challenge")
async def auth_human_verify_challenge(request: Request, purpose: str = Query("login")):
    ip = _client_ip(request)
    iph = core.hash_ip(ip, _auth_secret())
    if not _ip_limiter_hit(LIMIT_HV_IP_1M, ip, iph):
        return _err("人机验证请求过于频繁，请稍后再试", 429)
    ch = sec.issue_human_challenge(_auth_secret(), iph, purpose=purpose)
    return _json({"ok": True, **ch})


@router.post("/api/auth/human-verify/verify")
async def auth_human_verify_submit(request: Request):
    try:
        payload = await request.json()
    except ValueError:
        return _err("请求格式错误", 400)
    if not isinstance(payload, dict):
        return _err("请求格式错误", 400)

    ip = _client_ip(request)
    iph = core.hash_ip(ip, _auth_secret())
    if not _ip_limiter_hit(LIMIT_HV_IP_1M, ip, iph):
        return _err("人机验证尝试过于频繁，请稍后再试", 429)

    hv_token = str(payload.get("hv_token") or "").strip()
    raw_purpose = str(payload.get("purpose") or "").strip()
    if not raw_purpose and hv_token.startswith("hvch."):
        parts = hv_token.split(".")
        if len(parts) == 6:
            raw_purpose = parts[2]
    norm_purpose = raw_purpose if raw_purpose in sec.VALID_HUMAN_PURPOSES else "login"

    ok, err_msg, human_token = sec.verify_human_slider(
        _auth_secret(),
        iph,
        hv_token,
        position=payload.get("position", -1),
        duration_ms=payload.get("duration_ms", 0),
        trail=payload.get("trail"),
        challenge_replay_guard=HUMAN_CHALLENGE_REPLAY_GUARD,
    )
    if not ok or not human_token:
        next_ch = sec.issue_human_challenge(_auth_secret(), iph, purpose=norm_purpose)
        return _err(
            err_msg or "人机验证未通过，请重试",
            400,
            {"code": "human_verify_failed", "next_challenge": next_ch},
        )
    return _json(
        {
            "ok": True,
            "human_token": human_token,
            "expires_in": sec.HUMAN_TOKEN_TTL_SEC,
            "purpose": norm_purpose,
        }
    )


@router.get("/api/auth/risk-status")
async def auth_risk_status(request: Request, scene: str = Query("login")):
    ip = _client_ip(request)
    iph = core.hash_ip(ip, _auth_secret())
    current_user = get_optional_user(request)
    uid = str(current_user["user_id"]) if current_user else ""
    norm_scene = scene if scene in sec.VALID_HUMAN_PURPOSES else "login"
    risk = await _evaluate_request_risk(request, ip, iph, scene=norm_scene, user_id=uid)
    return _json(
        {
            "ok": True,
            "scene": norm_scene,
            "require_human_verify": risk.require_human_verify,
            "require_graphic_captcha": True,
            "risk_score": risk.score,
            "risk_level": risk.level,
            "risk_reasons": list(risk.reasons),
            "risk_summary": risk.summary,
            "is_risk_ip": risk.is_risk_ip,
            "is_behavioral_anomaly": risk.is_behavioral_anomaly,
            "turnstile_enabled": bool(_env("TURNSTILE_SECRET") and _env("TURNSTILE_SITE_KEY")),
            "turnstile_site_key": _env("TURNSTILE_SITE_KEY"),
            "human_challenge": (
                sec.issue_human_challenge(_auth_secret(), iph, purpose=norm_scene)
                if risk.require_human_verify
                else None
            ),
        }
    )


@router.get("/api/auth/challenge")
async def auth_challenge():
    ch = core.issue_challenge(_auth_secret(), difficulty=core.CHALLENGE_DEFAULT_DIFFICULTY)
    return _json({"ok": True, **ch})


@router.post("/api/auth/email/send-code")
async def send_email_code(request: Request):
    try:
        payload = await request.json()
    except ValueError:
        return _err("请求格式错误", 400)
    if not isinstance(payload, dict):
        return _err("请求格式错误", 400)
    if not mail_configured():
        return _err("邮件发送服务尚未配置，请联系管理员配置邮件发送通道", 503)

    bl_resp = _reject_if_ip_blacklisted(request)
    if bl_resp is not None:
        return bl_resp

    ip = _client_ip(request)
    iph = core.hash_ip(ip, _auth_secret())
    purpose = str(payload.get("purpose") or "bind_signup").strip()
    if purpose not in ("bind_signup", "bind_account", "change_email", "unbind_email", "reset_password", "delete_account", "email_login"):
        return _err("无效的验证码用途", 400)

    store = get_store()
    current_user = get_optional_user(request)
    target_uid: Optional[str] = None
    nickname = ""
    rate_key = ""

    try:
        if purpose in ("delete_account", "unbind_email"):
            if not current_user:
                return _err("请先登录后再操作", 401)
            user_row = store.get_user_row(str(current_user["user_id"]))
            if not user_row:
                return _err("请先登录", 401)
            bound_email = str(user_row["email_lower"] or "").strip()
            if not bound_email:
                msg = (
                    "当前账号未绑定邮箱，无需发送邮箱验证码"
                    if purpose == "delete_account"
                    else "当前账号尚未绑定邮箱，无需解绑"
                )
                return _err(msg, 400)
            raw_email = str(payload.get("email") or "").strip()
            if raw_email:
                validated = core.validate_email_syntax(raw_email)
                if (
                    validated != bound_email
                    and core.canonicalize_email(validated) != core.canonicalize_email(bound_email)
                ):
                    return _err("邮箱与当前账号绑定邮箱不一致", 400)
            email = bound_email
            rate_key = core.canonicalize_email(bound_email)
            target_uid = str(user_row["user_id"])
            nickname = str(user_row["username"])
        else:
            if purpose in ("reset_password", "email_login"):
                input_email = core.validate_email_syntax(payload.get("email"))
                found = store.find_user_by_email(input_email)
                if not found:
                    return _err("该邮箱未绑定任何账号", 404)
                if found["banned_at"] is not None:
                    return _err(
                        core.format_account_banned_message(str(found["user_id"]), str(found["ban_reason"] or "")),
                        403,
                        {"code": "account_banned", "user_id": str(found["user_id"]), "appeal_email": core.SUPPORT_APPEAL_EMAIL},
                    )
                # 强制投递到账号实际绑定的小写邮箱地址，防止跨同源域名泄露验证码
                email = str(found["email_lower"] or input_email).strip().lower()
                rate_key = core.canonicalize_email(email)
                target_uid = str(found["user_id"])
                nickname = str(found["username"])
            else:
                email = store.validate_email_for_policy(payload.get("email"))
                rate_key = core.canonicalize_email(email)
                if purpose in ("bind_account", "change_email"):
                    if not current_user:
                        return _err("请先登录后再绑定邮箱", 401)
                    target_uid = str(current_user["user_id"])
                    nickname = str(current_user["username"])
                    store.check_email_bind_allowed(target_uid, email)
                elif purpose == "bind_signup":
                    store.check_register_churn(ip=ip, email=email)
                    if store.is_email_blacklisted(email):
                        return _err(
                            core.EMAIL_BLACKLISTED_MSG,
                            403,
                            {"code": "email_blacklisted", "field": "email"},
                        )
                    raw_username = str(payload.get("username") or "").strip()[:24]
                    email_taken = bool(store.find_user_by_email(email))
                    username_taken = bool(raw_username and store.find_user_by_username(raw_username))
                    if username_taken and email_taken:
                        return _err(
                            core.USERNAME_AND_EMAIL_TAKEN_MSG,
                            409,
                            {"code": "username_and_email_taken", "fields": ["username", "email"]},
                        )
                    if email_taken:
                        return _err(core.EMAIL_ALREADY_BOUND_MSG, 409, {"code": "email_taken", "field": "email"})
                    if username_taken:
                        return _err(core.USERNAME_ALREADY_TAKEN_MSG, 409, {"code": "username_taken", "field": "username"})
                    nickname = raw_username
    except core.AuthError as exc:
        if exc.extra and exc.extra.get("churn_blacklisted"):
            return _handle_churn_blacklist_error(exc)
        return _err(str(exc), exc.status_code, exc.extra)

    issued_captcha_proof = ""
    if purpose == "bind_signup":
        cap_tok = str(payload.get("captcha_token") or "").strip()
        cap_code = str(payload.get("captcha_code") or "").strip()
        cap_proof = str(payload.get("captcha_proof") or "").strip()
        if not cap_proof and (not cap_tok or not cap_code):
            return _err(
                "请先通过图形验证码验证后再发送验证码邮件",
                400,
                {"code": "captcha_required", "field": "captcha"},
            )
        cap_err = _check_graphic_captcha(payload, iph, proof_purpose="register", ip=ip)
        if cap_err is not None:
            return cap_err
        issued_captcha_proof = cap_proof or sec.issue_captcha_proof(
            _auth_secret(), iph, purpose="register"
        )

    if purpose in ("bind_signup", "reset_password", "email_login"):
        risk = await _evaluate_request_risk(
            request, ip, iph, scene="send_code", user_id=target_uid or "", account_key=rate_key or email
        )
        if risk.require_human_verify:
            if not await _verify_human_proof(payload, ip, iph, purpose="send_code"):
                return _err(
                    risk.summary or "请先完成人机验证",
                    403,
                    {
                        "code": "human_verification_required",
                        "require_human_verify": True,
                        "risk_reasons": list(risk.reasons),
                        "risk_summary": risk.summary,
                        "human_challenge": sec.issue_human_challenge(
                            _auth_secret(), iph, purpose="send_code"
                        ),
                    },
                )
        RISK_ENGINE.record_auth_velocity(iph)

    limit_key = rate_key or core.canonicalize_email(email)
    if not LIMIT_OTP_EMAIL_60S.hit(limit_key):
        wait_sec = max(1, LIMIT_OTP_EMAIL_60S.retry_after(limit_key))
        return _err(f"发送太频繁，请 {wait_sec} 秒后再试", 429, {"retry_after": wait_sec})
    if not LIMIT_OTP_EMAIL_1H.hit(limit_key):
        return _err("该邮箱本小时验证码发送次数已达上限", 429)
    if not _ip_limiter_hit(LIMIT_OTP_IP_1H, ip, iph):
        return _err("当前网络请求验证码过于频繁，请稍后再试", 429)

    try:
        code = store.create_email_code(email=email, purpose=purpose, user_id=target_uid, ip=ip)
    except core.AuthError as exc:
        LIMIT_OTP_EMAIL_60S.release_last(limit_key)
        LIMIT_OTP_EMAIL_1H.release_last(limit_key)
        LIMIT_OTP_IP_1H.release_last(iph)
        if exc.extra and exc.extra.get("churn_blacklisted"):
            return _handle_churn_blacklist_error(exc)
        return _err(str(exc), exc.status_code, exc.extra)
    device = core.summarize_device_from_ua(
        request.headers.get("user-agent", ""),
        request.headers,
        client_platform=str(payload.get("client_platform") or ""),
    )
    location = _request_location(request)
    subject, html_body, text_body = core.render_verification_email(
        code,
        nickname=nickname,
        purpose=purpose,
        email=email,
        user_id=target_uid or "",
        ip=ip,
        device=device,
        location=location,
    )
    sent = await send_email(email, subject, html_body, text_body)
    if not sent:
        LIMIT_OTP_EMAIL_60S.release_last(limit_key)
        LIMIT_OTP_EMAIL_1H.release_last(limit_key)
        LIMIT_OTP_IP_1H.release_last(iph)
        return _err("验证码邮件发送失败，请稍后重试", 503)
    resp_body: dict[str, Any] = {
        "ok": True,
        "expires_in": core.EMAIL_CODE_TTL_SEC,
        "resend_cooldown": core.EMAIL_CODE_RESEND_COOLDOWN_SEC,
    }
    if issued_captcha_proof:
        _consume_graphic_captcha(payload)
        resp_body["captcha_proof"] = issued_captcha_proof
    return _json(resp_body)


@router.post("/api/auth/register")
async def register(request: Request):
    try:
        payload = await request.json()
    except ValueError:
        return _err("请求格式错误", 400)
    if not isinstance(payload, dict):
        return _err("请求格式错误", 400)

    # 蜜罐防机器人
    if str(payload.get("website") or "").strip():
        return _err("请求异常，请刷新后重试", 400)

    bl_resp = _reject_if_ip_blacklisted(request)
    if bl_resp is not None:
        return bl_resp

    ip = _client_ip(request)
    try:
        get_store().check_register_churn(ip=ip, email=None)
    except core.AuthError as exc:
        if exc.extra and exc.extra.get("churn_blacklisted"):
            return _handle_churn_blacklist_error(exc)
        return _err(str(exc), exc.status_code, exc.extra)
    iph = core.hash_ip(ip, _auth_secret())
    if not _ip_limiter_hit(LIMIT_REG_IP_1H, ip, iph):
        return _err("同一 IP 每小时最多注册 2 个账号，请稍后再试", 429, {"code": "register_ip_hourly_limit"})
    if not _ip_limiter_hit(LIMIT_REG_IP_10M, ip, iph):
        if not _is_ip_whitelisted(ip):
            LIMIT_REG_IP_1H.release_last(iph)
        return _err("注册过于频繁，请 10 分钟后再试", 429)
    if not _ip_limiter_hit(LIMIT_REG_IP_24H, ip, iph):
        if not _is_ip_whitelisted(ip):
            LIMIT_REG_IP_1H.release_last(iph)
            LIMIT_REG_IP_10M.release_last(iph)
        return _err("当前网络今日注册次数已达上限", 429)
    if not LIMIT_REG_GLOBAL_1H.hit("global"):
        if not _is_ip_whitelisted(ip):
            LIMIT_REG_IP_1H.release_last(iph)
            LIMIT_REG_IP_10M.release_last(iph)
            LIMIT_REG_IP_24H.release_last(iph)
        return _err("当前注册人数较多，请稍后再试", 429)

    def _release_reg_limiters(*, include_10m: bool = False) -> None:
        if not _is_ip_whitelisted(ip):
            if include_10m:
                LIMIT_REG_IP_10M.release_last(iph)
                LIMIT_REG_IP_1H.release_last(iph)
            LIMIT_REG_IP_24H.release_last(iph)
        LIMIT_REG_GLOBAL_1H.release_last("global")

    # 注册必做：四位图形数字字母验证码
    captcha_err_resp = _check_graphic_captcha(payload, iph, ip=ip)
    if captcha_err_resp is not None:
        _release_reg_limiters(include_10m=True)
        return captcha_err_resp

    # 注册必做：人机验证（滑块或已配置的 Turnstile）
    if not await _verify_human_proof(payload, ip, iph, purpose="register"):
        _release_reg_limiters(include_10m=True)
        return _err(
            "请先完成人机验证",
            403,
            {
                "code": "human_verification_required",
                "require_human_verify": True,
                "human_challenge": sec.issue_human_challenge(
                    _auth_secret(), iph, purpose="register"
                ),
            },
        )

    RISK_ENGINE.record_auth_velocity(iph)

    challenge = str(payload.get("challenge") or "").strip()
    nonce = str(payload.get("nonce") or "").strip()
    if not core.verify_challenge(_auth_secret(), challenge, nonce, replay_guard=REPLAY_GUARD):
        _release_reg_limiters(include_10m=False)
        return _err("安全校验未通过，请刷新页面后重试", 403)

    store = get_store()
    out_rewards: list[dict[str, Any]] = []
    try:
        row = await asyncio.to_thread(
            store.register_user,
            username=str(payload.get("username") or ""),
            password=str(payload.get("password") or ""),
            email=payload.get("email"),
            email_code=payload.get("email_code"),
            invite_code=payload.get("invite_code"),
            ip=ip,
            out_rewards=out_rewards,
        )
    except core.AuthError as exc:
        _release_reg_limiters(include_10m=True)
        if exc.extra and exc.extra.get("churn_blacklisted"):
            return _handle_churn_blacklist_error(exc)
        return _err(str(exc), exc.status_code, exc.extra)
    except sqlite3.IntegrityError:
        _release_reg_limiters(include_10m=True)
        return _err("用户名或邮箱已被占用，请更换后重试", 409, {"code": "conflict"})

    _consume_graphic_captcha(payload)
    old_tok = _extract_token(request)
    token = store.create_session(
        str(row["user_id"]),
        revoke_token=old_tok,
        ip_hash=iph,
        ua=request.headers.get("user-agent", ""),
        ttl_sec=_session_ttl(),
    )
    user_dict = store.public_user_dict(row, avatar_base_url=_public_api_base(request))
    if user_dict.get("email"):
        _schedule_welcome_email(str(user_dict["email"]), str(user_dict["username"]), str(user_dict["user_id"]))
    for bundle in out_rewards:
        _schedule_invite_reward_bundle(bundle)

    resp = _json({"ok": True, "user": user_dict, "token": token}, status=201)
    _set_auth_cookies(resp, token, request)
    return resp


@router.post("/api/auth/login")
async def login(request: Request):
    try:
        payload = await request.json()
    except ValueError:
        return _err("请求格式错误", 400)
    if not isinstance(payload, dict):
        return _err("请求格式错误", 400)

    identifier = str(payload.get("identifier") or payload.get("username") or "").strip()
    password = str(payload.get("password") or "")
    if not identifier or not password:
        return _err("请输入用户名/ID/邮箱与密码", 400)

    bl_resp = _reject_if_ip_blacklisted(request)
    if bl_resp is not None:
        return bl_resp

    ip = _client_ip(request)
    iph = core.hash_ip(ip, _auth_secret())
    acct_key = (core.canonicalize_email(identifier) if "@" in identifier else identifier)[:64]

    risk = await _evaluate_request_risk(request, ip, iph, scene="login", account_key=acct_key)
    human_verified = False
    if risk.require_human_verify:
        if not await _verify_human_proof(payload, ip, iph, purpose="login"):
            return _err(
                risk.summary or "检测到异常行为或风险网络，请先完成人机验证",
                403,
                {
                    "code": "human_verification_required",
                    "require_human_verify": True,
                    "risk_reasons": list(risk.reasons),
                    "risk_summary": risk.summary,
                    "human_challenge": sec.issue_human_challenge(
                        _auth_secret(), iph, purpose="login"
                    ),
                },
            )
        human_verified = True

    # 登录必做：四位图形数字字母验证码（置于风险人机验证之后，避免触发滑块弹窗时提前消耗图形码）
    captcha_err_resp = _check_graphic_captcha(payload, iph, ip=ip)
    if captcha_err_resp is not None:
        return captcha_err_resp

    RISK_ENGINE.record_auth_velocity(iph)

    store = get_store()
    try:
        row = await asyncio.to_thread(store.verify_login, identifier, password)
    except core.UnauthorizedError as exc:
        RISK_ENGINE.record_login_failure(iph, acct_key)
        if not LIMIT_LOGIN_FAIL_ACCT.hit(acct_key) or not _ip_limiter_hit(LIMIT_LOGIN_FAIL_IP, ip, iph):
            return _err("登录失败次数过多，请 15 分钟后再试", 429)
        next_risk = await _evaluate_request_risk(
            request, ip, iph, scene="login", account_key=acct_key
        )
        extra = (
            {
                "require_human_verify": True,
                "risk_reasons": list(next_risk.reasons),
                "risk_summary": next_risk.summary,
            }
            if next_risk.require_human_verify
            else None
        )
        return _err(str(exc), 401, extra)
    except core.AuthError as exc:
        return _err(str(exc), exc.status_code, exc.extra)

    store.record_user_ip_event(user_id=str(row["user_id"]), ip=ip, event_type="login")
    ban_event = store.record_user_ip_and_check_jump(
        user_id=str(row["user_id"]),
        ip=ip,
        ua=request.headers.get("user-agent", ""),
        device_id=request.headers.get("x-device-id", ""),
    )
    if ban_event is not None:
        if ban_event.get("email"):
            _schedule_account_banned_email(
                str(ban_event["email"]),
                str(ban_event.get("username") or ""),
                str(ban_event.get("user_id") or ""),
                reason=str(ban_event.get("reason") or ""),
                banned_at=ban_event.get("banned_at"),
            )
        resp = _err(
            core.format_account_banned_message(str(ban_event["user_id"]), str(ban_event.get("reason") or "")),
            403,
            {
                "code": "account_banned",
                "user_id": str(ban_event["user_id"]),
                "ban_reason": str(ban_event.get("reason") or ""),
                "appeal_email": core.SUPPORT_APPEAL_EMAIL,
            },
        )
        _clear_auth_cookies(resp, request)
        return resp

    _consume_graphic_captcha(payload)
    RISK_ENGINE.record_login_success(
        iph,
        str(row["user_id"]),
        verified_human=human_verified,
        account_key=acct_key,
    )
    old_tok = _extract_token(request)
    token = store.create_session(
        str(row["user_id"]),
        revoke_token=old_tok,
        ip_hash=iph,
        ua=request.headers.get("user-agent", ""),
        ttl_sec=_session_ttl(),
    )
    user_dict = store.public_user_dict(row, avatar_base_url=_public_api_base(request))
    resp = _json({"ok": True, "user": user_dict, "token": token})
    _set_auth_cookies(resp, token, request)
    return resp


@router.post("/api/auth/login-email-code")
async def login_with_email_code(request: Request):
    try:
        payload = await request.json()
    except ValueError:
        return _err("请求格式错误", 400)
    if not isinstance(payload, dict):
        return _err("请求格式错误", 400)

    email = str(payload.get("email") or "").strip().lower()
    code = str(payload.get("code") or "").strip()
    if not email or not code:
        return _err("请输入邮箱与 6 位验证码", 400)

    bl_resp = _reject_if_ip_blacklisted(request)
    if bl_resp is not None:
        return bl_resp

    ip = _client_ip(request)
    iph = core.hash_ip(ip, _auth_secret())
    acct_key = core.canonicalize_email(email)[:64]

    risk = await _evaluate_request_risk(request, ip, iph, scene="login", account_key=acct_key)
    human_verified = False
    if risk.require_human_verify:
        if not await _verify_human_proof(payload, ip, iph, purpose="login"):
            return _err(
                risk.summary or "检测到异常行为或风险网络，请先完成人机验证",
                403,
                {
                    "code": "human_verification_required",
                    "require_human_verify": True,
                    "risk_reasons": list(risk.reasons),
                    "risk_summary": risk.summary,
                    "human_challenge": sec.issue_human_challenge(
                        _auth_secret(), iph, purpose="login"
                    ),
                },
            )
        human_verified = True

    captcha_err_resp = _check_graphic_captcha(payload, iph, ip=ip)
    if captcha_err_resp is not None:
        return captcha_err_resp

    RISK_ENGINE.record_auth_velocity(iph)
    store = get_store()
    try:
        row = await asyncio.to_thread(store.verify_email_code_login, email=email, code=code)
    except core.AuthError as exc:
        if exc.status_code != 403:
            RISK_ENGINE.record_login_failure(iph, acct_key)
        return _err(str(exc), exc.status_code, exc.extra)

    store.record_user_ip_event(user_id=str(row["user_id"]), ip=ip, event_type="login")
    ban_event = store.record_user_ip_and_check_jump(
        user_id=str(row["user_id"]),
        ip=ip,
        ua=request.headers.get("user-agent", ""),
        device_id=request.headers.get("x-device-id", ""),
    )
    if ban_event is not None:
        if ban_event.get("email"):
            _schedule_account_banned_email(
                str(ban_event["email"]),
                str(ban_event.get("username") or ""),
                str(ban_event.get("user_id") or ""),
                reason=str(ban_event.get("reason") or ""),
                banned_at=ban_event.get("banned_at"),
            )
        resp = _err(
            core.format_account_banned_message(str(ban_event["user_id"]), str(ban_event.get("reason") or "")),
            403,
            {
                "code": "account_banned",
                "user_id": str(ban_event["user_id"]),
                "ban_reason": str(ban_event.get("reason") or ""),
                "appeal_email": core.SUPPORT_APPEAL_EMAIL,
            },
        )
        _clear_auth_cookies(resp, request)
        return resp

    _consume_graphic_captcha(payload)
    RISK_ENGINE.record_login_success(
        iph,
        str(row["user_id"]),
        verified_human=human_verified,
        account_key=acct_key,
    )
    old_tok = _extract_token(request)
    token = store.create_session(
        str(row["user_id"]),
        revoke_token=old_tok,
        ip_hash=iph,
        ua=request.headers.get("user-agent", ""),
        ttl_sec=_session_ttl(),
    )
    user_dict = store.public_user_dict(row, avatar_base_url=_public_api_base(request))
    resp = _json({"ok": True, "user": user_dict, "token": token})
    _set_auth_cookies(resp, token, request)
    return resp


@router.post("/api/auth/logout")
async def logout(request: Request):
    tok = _extract_token(request)
    store = get_store()
    row = store.get_user_by_session(tok) if tok else None
    uid = str(row["user_id"]) if row else ""
    ip = _client_ip(request)
    iph = core.hash_ip(ip, _auth_secret())
    RISK_ENGINE.record_logout(iph, user_id=uid)
    store.revoke_session(tok)
    risk = await _evaluate_request_risk(request, ip, iph, scene="login", user_id=uid)
    resp = _json(
        {
            "ok": True,
            "require_human_verify": risk.require_human_verify,
            "risk_reasons": list(risk.reasons),
            "risk_summary": risk.summary,
        }
    )
    _clear_auth_cookies(resp, request)
    return resp


@router.get("/api/auth/me")
async def auth_me(request: Request):
    user = get_optional_user(request)
    if not user:
        revoked_err = get_revoked_session_error(request)
        if revoked_err is not None:
            resp = _err(
                revoked_err.message,
                401,
                {
                    "detail": revoked_err.message,
                    "code": revoked_err.code,
                    "session_invalidated": True,
                },
            )
            _clear_auth_cookies(resp, request)
            return resp
        resp = _err("请先登录", 401)
        if request.cookies.get(SESSION_COOKIE_NAME):
            _clear_auth_cookies(resp, request)
        return resp
    tok = _extract_token(request)
    resp = _json({"ok": True, "user": user}, cache="private, no-store")
    if tok and get_store().refresh_session_if_needed(tok, ttl_sec=_session_ttl()):
        _set_auth_cookies(resp, tok, request)
    return resp


@router.post("/api/auth/password-reset")
async def password_reset(request: Request):
    try:
        payload = await request.json()
    except ValueError:
        return _err("请求格式错误", 400)
    if not isinstance(payload, dict):
        return _err("请求格式错误", 400)
    bl_resp = _reject_if_ip_blacklisted(request)
    if bl_resp is not None:
        return bl_resp
    ip = _client_ip(request)
    iph = core.hash_ip(ip, _auth_secret())
    if _ip_limiter_retry_after(LIMIT_RESET_FAIL_IP, ip, iph) > 0:
        return _err("密码重置失败次数过多，请 15 分钟后再试", 429)
    email = str(payload.get("email") or "").strip().lower()
    acct_key = core.canonicalize_email(email)[:64]
    risk = await _evaluate_request_risk(
        request, ip, iph, scene="reset_password", account_key=acct_key
    )
    if risk.require_human_verify:
        if not await _verify_human_proof(payload, ip, iph, purpose="reset_password"):
            return _err(
                risk.summary or "检测到异常操作，请先完成人机验证",
                403,
                {
                    "code": "human_verification_required",
                    "require_human_verify": True,
                    "risk_reasons": list(risk.reasons),
                    "risk_summary": risk.summary,
                    "human_challenge": sec.issue_human_challenge(
                        _auth_secret(), iph, purpose="reset_password"
                    ),
                },
            )
    # 重置密码必做：四位图形数字字母验证码（置于风险人机验证之后，避免触发滑块弹窗时提前消耗图形码）
    captcha_err_resp = _check_graphic_captcha(payload, iph, ip=ip)
    if captcha_err_resp is not None:
        return captcha_err_resp

    RISK_ENGINE.record_auth_velocity(iph)
    try:
        row = await asyncio.to_thread(
            get_store().reset_password_with_email,
            email=str(payload.get("email") or ""),
            code=str(payload.get("code") or ""),
            new_password=str(payload.get("new_password") or ""),
        )
    except core.AuthError as exc:
        if not _is_ip_whitelisted(ip):
            LIMIT_RESET_FAIL_IP.hit(iph)
            RISK_ENGINE.record_reset_failure(iph)
        return _err(str(exc), exc.status_code, exc.extra)
    _consume_graphic_captcha(payload)
    row_email = str((row["email"] if row is not None else "") or email or "").strip().lower()
    if row is not None and row_email:
        device = core.summarize_device_from_ua(
            request.headers.get("user-agent", ""),
            request.headers,
            client_platform=str(payload.get("client_platform") or ""),
        )
        location = _request_location(request)
        _schedule_password_changed_email(
            row_email,
            str(row["username"]),
            str(row["user_id"]),
            method="reset",
            ip=ip,
            device=device,
            location=location,
        )
    resp = _json({"ok": True, "sessions_revoked": True})
    _clear_auth_cookies(resp, request)
    return resp


# ---------------------------------------------------------------------------
# 账号管理与用户隔离数据（/api/account/*）
# ---------------------------------------------------------------------------


@router.post("/api/account/email/bind")
async def account_bind_email(request: Request, user: dict[str, Any] = Depends(require_current_user)):
    try:
        payload = await request.json()
    except ValueError:
        return _err("请求格式错误", 400)
    if not isinstance(payload, dict):
        return _err("请求格式错误", 400)
    had_email = bool(str(user.get("email") or "").strip())
    out_rewards: list[dict[str, Any]] = []
    try:
        row = get_store().bind_email(
            user_id=str(user["user_id"]),
            email=str(payload.get("email") or ""),
            code=str(payload.get("code") or ""),
            out_rewards=out_rewards,
        )
    except core.AuthError as exc:
        return _err(str(exc), exc.status_code, exc.extra)

    updated = get_store().public_user_dict(row, avatar_base_url=_public_api_base(request))
    if updated.get("email") and had_email:
        _schedule_email_changed_email(str(updated["email"]), str(updated["username"]), str(updated["user_id"]))
    for bundle in out_rewards:
        _schedule_invite_reward_bundle(bundle)
    return _json({"ok": True, "user": updated})


@router.post("/api/account/email/unbind")
async def account_unbind_email(request: Request, user: dict[str, Any] = Depends(require_current_user)):
    try:
        payload = await request.json()
    except ValueError:
        return _err("请求格式错误", 400)
    if not isinstance(payload, dict):
        return _err("请求格式错误", 400)
    try:
        row, old_email = get_store().unbind_email(
            user_id=str(user["user_id"]),
            code=str(payload.get("code") or ""),
        )
    except core.AuthError as exc:
        return _err(str(exc), exc.status_code, exc.extra)

    updated = get_store().public_user_dict(row, avatar_base_url=_public_api_base(request))
    if old_email:
        _schedule_email_unbound_email(old_email, str(updated["username"]), str(updated["user_id"]))
    return _json({"ok": True, "user": updated})


@router.post("/api/account/username")
async def account_change_username(request: Request, user: dict[str, Any] = Depends(require_current_user)):
    try:
        payload = await request.json()
    except ValueError:
        return _err("请求格式错误", 400)
    if not isinstance(payload, dict):
        return _err("请求格式错误", 400)
    uid = str(user["user_id"])
    if not LIMIT_USERNAME_USER_10M.hit(uid):
        return _err("修改昵称过于频繁，请稍后再试", 429)
    try:
        row = get_store().change_username(
            user_id=uid,
            new_username=str(payload.get("username") or ""),
        )
    except core.AuthError as exc:
        return _err(str(exc), exc.status_code, exc.extra)
    updated = get_store().public_user_dict(row, avatar_base_url=_public_api_base(request))
    return _json({"ok": True, "user": updated})


@router.post("/api/account/password")
async def account_change_password(request: Request, user: dict[str, Any] = Depends(require_current_user)):
    try:
        payload = await request.json()
    except ValueError:
        return _err("请求格式错误", 400)
    if not isinstance(payload, dict):
        return _err("请求格式错误", 400)
    store = get_store()
    uid = str(user["user_id"])
    ip = _client_ip(request)
    iph = core.hash_ip(ip, _auth_secret())
    if LIMIT_PW_CHANGE_FAIL_USER.retry_after(uid) > 0 or _ip_limiter_retry_after(LIMIT_PW_CHANGE_FAIL_IP, ip, iph) > 0:
        return _err("密码验证失败次数过多，请 15 分钟后再试", 429)
    human_verified = False
    if store.requires_password_change_human_verify(uid):
        if not await _verify_human_proof(payload, ip, iph, purpose="change_password"):
            return _err(
                "连续修改密码次数较多，请先完成人机验证",
                403,
                {
                    "code": "human_verification_required",
                    "require_human_verify": True,
                    "risk_summary": "连续修改密码次数较多，请先完成人机验证",
                    "human_challenge": sec.issue_human_challenge(
                        _auth_secret(), iph, purpose="change_password"
                    ),
                },
            )
        human_verified = True
    try:
        row = await asyncio.to_thread(
            store.change_password,
            user_id=uid,
            current_password=str(payload.get("current_password") or ""),
            new_password=str(payload.get("new_password") or ""),
            human_verified=human_verified,
        )
    except core.AuthError as exc:
        LIMIT_PW_CHANGE_FAIL_USER.hit(uid)
        if not _is_ip_whitelisted(ip):
            LIMIT_PW_CHANGE_FAIL_IP.hit(iph)
        return _err(str(exc), exc.status_code, exc.extra)

    token = store.create_session(
        str(row["user_id"]),
        revoke_token=_extract_token(request),
        ip_hash=iph,
        ua=request.headers.get("user-agent", ""),
        ttl_sec=_session_ttl(),
    )
    updated = store.public_user_dict(row, avatar_base_url=_public_api_base(request))
    if updated.get("email"):
        device = core.summarize_device_from_ua(
            request.headers.get("user-agent", ""),
            request.headers,
            client_platform=str(payload.get("client_platform") or ""),
        )
        location = _request_location(request)
        _schedule_password_changed_email(
            str(updated["email"]),
            str(updated["username"]),
            str(updated["user_id"]),
            method="change",
            ip=ip,
            device=device,
            location=location,
        )
    resp = _json({"ok": True, "user": updated, "token": token, "other_sessions_revoked": True})
    _set_auth_cookies(resp, token, request)
    return resp


@router.post("/api/account/delete")
async def account_delete(request: Request, user: dict[str, Any] = Depends(require_current_user)):
    try:
        payload = await request.json()
    except ValueError:
        return _err("请求格式错误", 400)
    if not isinstance(payload, dict):
        return _err("请求格式错误", 400)

    uid = str(user["user_id"])
    ip = _client_ip(request)
    iph = core.hash_ip(ip, _auth_secret())
    if LIMIT_DELETE_FAIL_USER.retry_after(uid) > 0 or _ip_limiter_retry_after(LIMIT_DELETE_FAIL_IP, ip, iph) > 0:
        return _err("验证失败次数过多，请 15 分钟后再试", 429)

    try:
        deleted_info = get_store().delete_account(
            user_id=uid,
            password=str(payload.get("password") or ""),
            email_code=payload.get("email_code"),
            ip=ip,
        )
    except core.AuthError as exc:
        LIMIT_DELETE_FAIL_USER.hit(uid)
        if not _is_ip_whitelisted(ip):
            LIMIT_DELETE_FAIL_IP.hit(iph)
        return _err(str(exc), exc.status_code, exc.extra)

    try:
        from server import community as _community

        _community.purge_user_feedback(uid)
    except Exception:  # noqa: BLE001
        log.warning("failed to purge feedback records for deleted user")

    try:
        from server import assistant_assets as _assistant_assets

        _assistant_assets.ASSET_STORE.purge_owner(uid)
    except Exception:  # noqa: BLE001
        log.warning("failed to purge assistant assets for deleted user")

    if deleted_info.get("email"):
        _schedule_account_deleted_email(
            str(deleted_info["email"]),
            str(deleted_info.get("username") or ""),
            str(deleted_info.get("user_id") or uid),
        )

    resp = _json({"ok": True, "deleted": True})
    _clear_auth_cookies(resp, request)
    return resp


@router.post("/api/account/avatar")
async def account_upload_avatar(request: Request, user: dict[str, Any] = Depends(require_current_user)):
    try:
        payload = await request.json()
    except ValueError:
        return _err("请求格式错误", 400)
    if not isinstance(payload, dict):
        return _err("请求格式错误", 400)
    try:
        row = get_store().set_avatar(str(user["user_id"]), str(payload.get("data_b64") or ""))
    except core.AuthError as exc:
        return _err(str(exc), exc.status_code, exc.extra)
    updated = get_store().public_user_dict(row, avatar_base_url=_public_api_base(request))
    return _json({"ok": True, "user": updated})


@router.delete("/api/account/avatar")
async def account_delete_avatar(request: Request, user: dict[str, Any] = Depends(require_current_user)):
    try:
        row = get_store().remove_avatar(str(user["user_id"]))
    except core.AuthError as exc:
        return _err(str(exc), exc.status_code, exc.extra)
    updated = get_store().public_user_dict(row, avatar_base_url=_public_api_base(request))
    return _json({"ok": True, "user": updated})


@router.get("/api/account/avatar/{user_id}")
async def account_get_avatar(user_id: str, request: Request):
    path = get_store().get_avatar_path(user_id)
    if not path:
        return _err("头像不存在", 404)
    media = "image/png"
    if path.suffix.lower() in (".jpg", ".jpeg"):
        media = "image/jpeg"
    elif path.suffix.lower() == ".webp":
        media = "image/webp"
    headers = {
        "Cache-Control": "public, max-age=86400",
        "Cross-Origin-Resource-Policy": "cross-origin",
        "Vary": "Origin",
    }
    if not (request.headers.get("origin") or "").strip():
        headers["Access-Control-Allow-Origin"] = "*"
    return FileResponse(path, media_type=media, headers=headers)


@router.get("/api/account/history")
async def account_list_history(
    limit: int = Query(100, ge=1, le=200),
    user: dict[str, Any] = Depends(require_current_user),
):
    uid = str(user["user_id"])
    store = get_store()
    items = store.list_exam_records(uid, limit=limit)
    deleted_ids = store.list_exam_record_tombstones(uid)
    return _json({"ok": True, "records": items, "deleted_ids": deleted_ids}, cache="private, no-store")


@router.post("/api/account/history")
async def account_save_history(request: Request, user: dict[str, Any] = Depends(require_current_user)):
    try:
        payload = await request.json()
    except ValueError:
        return _err("请求格式错误", 400)
    if not isinstance(payload, dict):
        return _err("请求格式错误", 400)
    try:
        saved = get_store().save_exam_record(str(user["user_id"]), payload)
    except core.AuthError as exc:
        return _err(str(exc), exc.status_code, exc.extra)
    return _json({"ok": True, "record": saved}, status=201)


@router.delete("/api/account/history/{record_id}")
async def account_delete_history(record_id: str, user: dict[str, Any] = Depends(require_current_user)):
    get_store().delete_exam_record(str(user["user_id"]), record_id)
    return _json({"ok": True})


@router.get("/api/assistant/conversations")
async def assistant_list_conversations(
    limit: int = Query(100, ge=1, le=200),
    user: dict[str, Any] = Depends(require_current_user),
):
    items = get_store().list_assistant_conversations(str(user["user_id"]), limit=limit)
    return _json({"ok": True, "conversations": items}, cache="private, no-store")


@router.post("/api/assistant/conversations")
async def assistant_upsert_conversation(
    request: Request,
    user: dict[str, Any] = Depends(require_current_user),
):
    try:
        payload = await request.json()
    except ValueError:
        return _err("请求格式错误", 400)
    if not isinstance(payload, dict):
        return _err("请求格式错误", 400)
    try:
        saved = get_store().upsert_assistant_conversation(str(user["user_id"]), payload)
    except core.AuthError as exc:
        return _err(str(exc), exc.status_code, exc.extra)
    return _json({"ok": True, "conversation": saved}, cache="private, no-store")


@router.delete("/api/assistant/conversations/{conv_id}")
async def assistant_delete_conversation(
    conv_id: str,
    user: dict[str, Any] = Depends(require_current_user),
):
    get_store().delete_assistant_conversation(str(user["user_id"]), conv_id)
    return _json({"ok": True})


@router.post("/api/assistant/sync-attachments")
async def assistant_upload_sync_attachment(
    request: Request,
    user: dict[str, Any] = Depends(require_current_user),
):
    import base64
    from pathlib import Path
    try:
        payload = await request.json()
    except ValueError:
        return _err("请求格式错误", 400)
    if not isinstance(payload, dict):
        return _err("请求格式错误", 400)
    filename = str(payload.get("filename") or "attachment").strip()[:200]
    mime_type = str(payload.get("mime_type") or "application/octet-stream").strip()[:120]
    raw_b64 = str(payload.get("data_base64") or "").strip()
    if not raw_b64:
        return _err("附件内容为空", 400)
    try:
        data = base64.b64decode(raw_b64)
    except Exception:
        return _err("附件编码无效", 400)
    if len(data) > 10 * 1024 * 1024:
        return _err("单个附件不能超过 10MB", 413)
    att_id = f"att-{secrets.token_hex(12)}"
    uid = str(user["user_id"])
    storage_dir = Path(os.environ.get("DATA_DIR", "/var/lib/opencelst")) / "assistant_attachments" / uid
    storage_dir.mkdir(parents=True, exist_ok=True)
    target = storage_dir / att_id
    target.write_bytes(data)
    meta = get_store().register_assistant_attachment(
        user_id=uid,
        att_id=att_id,
        filename=filename,
        mime_type=mime_type,
        size_bytes=len(data),
        storage_key=str(target),
    )
    meta["url"] = f"/api/assistant/sync-attachments/{att_id}"
    return _json({"ok": True, "attachment": meta}, status=201, cache="private, no-store")


@router.get("/api/assistant/sync-attachments/{att_id}")
async def assistant_download_sync_attachment(
    att_id: str,
    user: dict[str, Any] = Depends(require_current_user),
):
    from pathlib import Path
    from fastapi.responses import FileResponse
    meta = get_store().get_assistant_attachment(str(user["user_id"]), att_id)
    if not meta:
        return _err("附件不存在", 404)
    path = Path(meta["storage_key"])
    if not path.is_file():
        return _err("附件文件已丢失", 404)
    return FileResponse(
        str(path),
        media_type=meta["mime_type"] or "application/octet-stream",
        filename=meta["filename"] or att_id,
        headers={"Cache-Control": "private, max-age=86400"},
    )


# ---------------------------------------------------------------------------
# Pro 会员兑换码与模考配额（/api/account/pro/*、/api/account/exam/*）
# ---------------------------------------------------------------------------


@router.get("/api/account/invites")
async def account_list_invites(user: dict[str, Any] = Depends(require_current_user)):
    data = get_store().list_user_invite_codes(str(user["user_id"]))
    return _json({"ok": True, **data}, cache="private, no-store")


@router.post("/api/account/invites/apply")
async def account_apply_invite_code(request: Request, user: dict[str, Any] = Depends(require_current_user)):
    try:
        payload = await request.json()
    except ValueError:
        return _err("请求格式错误", 400)
    if not isinstance(payload, dict):
        return _err("请求格式错误", 400)
    store = get_store()
    uid = str(user["user_id"])
    if not LIMIT_INVITE_APPLY_USER_10M.hit(uid):
        return _err("邀请码尝试过于频繁，请稍后再试", 429)
    try:
        result = store.apply_invite_code(user_id=uid, code=str(payload.get("code") or ""))
    except core.AuthError as exc:
        return _err(str(exc), exc.status_code, exc.extra)
    invitee_pub = store.public_user_dict(result["invitee_row"], avatar_base_url=_public_api_base(request))
    days = int(result["reward_days"])
    bundle = result.get("reward_bundle")
    _schedule_invite_reward_bundle(bundle)
    invites = store.list_user_invite_codes(uid)
    return _json(
        {
            "ok": True,
            "user": invitee_pub,
            "reward_days": days,
            "reward_mode": "email_voucher",
            "voucher_emailed": bool(bundle),
            "invites": invites,
        }
    )


@router.post("/api/account/pro/redeem")
async def account_redeem_pro_code(request: Request, user: dict[str, Any] = Depends(require_current_user)):
    try:
        payload = await request.json()
    except ValueError:
        return _err("请求格式错误", 400)
    if not isinstance(payload, dict):
        return _err("请求格式错误", 400)

    uid = str(user["user_id"])
    ip = _client_ip(request)
    iph = core.hash_ip(ip, _auth_secret())
    if not LIMIT_REDEEM_USER_10M.hit(uid) or not _ip_limiter_hit(LIMIT_REDEEM_IP_10M, ip, iph):
        return _err("兑换尝试过于频繁，请 10 分钟后再试", 429)

    store = get_store()
    try:
        row, info = store.redeem_pro_code(user_id=uid, code=str(payload.get("code") or ""))
    except core.AuthError as exc:
        return _err(str(exc), exc.status_code, exc.extra)

    updated = store.public_user_dict(row, avatar_base_url=_public_api_base(request))
    if updated.get("email"):
        _schedule_premium_thank_you_email(
            str(updated["email"]),
            str(updated["username"]),
            str(updated["user_id"]),
            duration_days=int(info.get("duration_days") or 0),
            expires_at=info.get("pro_expires_at"),
            stacked=bool(info.get("stacked", False)),
        )
    return _json(
        {
            "ok": True,
            "user": updated,
            "duration_days": info["duration_days"],
            "pro_expires_at": info["pro_expires_at"],
            "previous_expires_at": info.get("previous_expires_at"),
            "stackable": bool(info.get("stackable", True)),
            "stacked": bool(info.get("stacked", False)),
        }
    )


@router.post("/api/account/exam/start")
async def account_exam_start(request: Request, user: dict[str, Any] = Depends(require_current_user)):
    try:
        payload = await request.json()
    except ValueError:
        return _err("请求格式错误", 400)
    if not isinstance(payload, dict):
        return _err("请求格式错误", 400)

    paper_id = str(payload.get("paper_id") or "").strip()
    consume = bool(payload.get("consume", True))
    store = get_store()
    try:
        row = store.check_and_record_exam_start(
            user_id=str(user["user_id"]),
            paper_id=paper_id,
            consume=consume,
        )
    except core.AuthError as exc:
        return _err(str(exc), exc.status_code, exc.extra)

    updated = store.public_user_dict(row, avatar_base_url=_public_api_base(request))
    return _json({"ok": True, "user": updated})


def _extract_admin_token(request: Request) -> str:
    header_tok = (request.headers.get("x-admin-token") or "").strip()
    if header_tok:
        return header_tok
    auth_hdr = (request.headers.get("authorization") or "").strip()
    if auth_hdr.lower().startswith("bearer "):
        return auth_hdr[7:].strip()
    return ""


def _require_account_admin(request: Request) -> Optional[JSONResponse]:
    expected = (
        os.environ.get("ACCOUNT_ADMIN_TOKEN")
        or os.environ.get("ADMIN_TOKEN")
        or ""
    ).strip()
    if not expected:
        return _err(
            "未配置账号管理密钥（ACCOUNT_ADMIN_TOKEN / ADMIN_TOKEN），请通过服务端 CLI 管理或配置密钥",
            503,
        )
    provided = _extract_admin_token(request)
    if not provided or not hmac.compare_digest(provided, expected):
        return _err("管理员口令无效或缺失", 401)
    return None


@router.post("/api/admin/account/unban")
async def admin_unban_account(request: Request):
    denied = _require_account_admin(request)
    if denied is not None:
        return denied
    try:
        payload = await request.json()
    except ValueError:
        return _err("请求格式错误", 400)
    if not isinstance(payload, dict):
        return _err("请求格式错误", 400)
    identifier = str(payload.get("user") or "").strip()
    if not identifier:
        return _err("请提供 user（用户名、8 位 ID 或邮箱）", 400)
    should_send_email = bool(payload.get("send_email", True))

    store = get_store()
    row = store.find_user_by_identifier(identifier)
    if not row:
        return _err(f"未找到用户：{identifier}", 404)
    try:
        res = store.unban_user(user_id=str(row["user_id"]), actor="admin:api")
    except core.AuthError as exc:
        return _err(str(exc), exc.status_code, exc.extra)

    email_scheduled = False
    if should_send_email and res.get("was_banned") and res.get("email"):
        _schedule_account_unbanned_email(
            str(res["email"]),
            str(res["username"]),
            str(res["user_id"]),
            unbanned_at=res["unbanned_at"],
        )
        email_scheduled = True
    return _json({"ok": True, **res, "email_scheduled": email_scheduled})


@router.post("/api/admin/account/ban")
async def admin_ban_account(request: Request):
    denied = _require_account_admin(request)
    if denied is not None:
        return denied
    try:
        payload = await request.json()
    except ValueError:
        return _err("请求格式错误", 400)
    if not isinstance(payload, dict):
        return _err("请求格式错误", 400)
    identifier = str(payload.get("user") or "").strip()
    if not identifier:
        return _err("请提供 user（用户名、8 位 ID 或邮箱）", 400)
    reason = str(payload.get("reason") or "违反使用规范").strip()
    trigger_ip = str(payload.get("ip") or "").strip()
    should_send_email = bool(payload.get("send_email", True))

    store = get_store()
    row = store.find_user_by_identifier(identifier)
    if not row:
        return _err(f"未找到用户：{identifier}", 404)
    try:
        res = store.ban_user(
            user_id=str(row["user_id"]),
            reason=reason,
            actor="admin:api",
            trigger_ip=trigger_ip,
        )
    except core.AuthError as exc:
        return _err(str(exc), exc.status_code, exc.extra)

    email_scheduled = False
    if should_send_email and not res.get("already_banned") and res.get("email"):
        _schedule_account_banned_email(
            str(res["email"]),
            str(res["username"]),
            str(res["user_id"]),
            reason=str(res.get("reason") or ""),
            banned_at=res.get("banned_at"),
        )
        email_scheduled = True
    return _json({"ok": True, **res, "email_scheduled": email_scheduled})


@router.get("/api/admin/blacklist")
async def admin_list_blacklist(request: Request, limit: int = Query(100)):
    denied = _require_account_admin(request)
    if denied is not None:
        return denied
    parsed_limit, err = _parse_admin_int(limit, "limit")
    if err is not None:
        return err
    assert parsed_limit is not None
    data = get_store().list_bans_and_blacklists(limit=parsed_limit)
    return _json({"ok": True, **data}, cache="private, no-store")


@router.post("/api/admin/blacklist/ip")
async def admin_blacklist_ip(request: Request):
    denied = _require_account_admin(request)
    if denied is not None:
        return denied
    try:
        payload = await request.json()
    except ValueError:
        return _err("请求格式错误", 400)
    if not isinstance(payload, dict):
        return _err("请求格式错误", 400)
    ip = str(payload.get("ip") or "").strip()
    reason = str(payload.get("reason") or "manual_blacklist").strip()
    notify_email = str(payload.get("notify_email") or "").strip()
    try:
        res = get_store().blacklist_ip(ip, reason=reason)
    except core.AuthError as exc:
        return _err(str(exc), exc.status_code, exc.extra)
    email_scheduled = False
    if notify_email and not res.get("whitelisted"):
        email_scheduled = _schedule_abuse_blacklisted_email(
            notify_email,
            reason=str(res.get("reason") or reason),
            ip_masked=str(res.get("ip_masked") or ""),
            ip_blacklisted=True,
            email_blacklisted=False,
            blacklisted_at=res.get("created_at"),
        )
    return _json({"ok": True, **res, "email_scheduled": email_scheduled}, cache="private, no-store")


async def _admin_unblacklist_ip_impl(request: Request) -> JSONResponse:
    denied = _require_account_admin(request)
    if denied is not None:
        return denied
    try:
        payload = await request.json()
    except ValueError:
        return _err("请求格式错误", 400)
    if not isinstance(payload, dict):
        return _err("请求格式错误", 400)
    ip = str(payload.get("ip") or payload.get("ip_hash") or "").strip()
    try:
        removed = get_store().unblacklist_ip(ip)
    except core.AuthError as exc:
        return _err(str(exc), exc.status_code, exc.extra)
    return _json({"ok": True, "removed": removed}, cache="private, no-store")


@router.delete("/api/admin/blacklist/ip")
async def admin_delete_blacklist_ip(request: Request):
    return await _admin_unblacklist_ip_impl(request)


@router.post("/api/admin/blacklist/ip/remove")
async def admin_remove_blacklist_ip(request: Request):
    return await _admin_unblacklist_ip_impl(request)


@router.post("/api/admin/blacklist/email")
async def admin_blacklist_email(request: Request):
    denied = _require_account_admin(request)
    if denied is not None:
        return denied
    try:
        payload = await request.json()
    except ValueError:
        return _err("请求格式错误", 400)
    if not isinstance(payload, dict):
        return _err("请求格式错误", 400)
    email = str(payload.get("email") or "").strip()
    reason = str(payload.get("reason") or "manual_blacklist").strip()
    should_send_email = bool(payload.get("send_email", False))
    try:
        res = get_store().blacklist_email(email, reason=reason)
    except core.AuthError as exc:
        return _err(str(exc), exc.status_code, exc.extra)
    email_scheduled = False
    if should_send_email and not res.get("whitelisted"):
        email_scheduled = _schedule_abuse_blacklisted_email(
            str(res["email_lower"]),
            reason=str(res.get("reason") or reason),
            ip_blacklisted=False,
            email_blacklisted=True,
            blacklisted_at=res.get("created_at"),
        )
    return _json({"ok": True, **res, "email_scheduled": email_scheduled}, cache="private, no-store")


async def _admin_unblacklist_email_impl(request: Request) -> JSONResponse:
    denied = _require_account_admin(request)
    if denied is not None:
        return denied
    try:
        payload = await request.json()
    except ValueError:
        return _err("请求格式错误", 400)
    if not isinstance(payload, dict):
        return _err("请求格式错误", 400)
    email = str(payload.get("email") or "").strip()
    try:
        removed = get_store().unblacklist_email(email)
    except core.AuthError as exc:
        return _err(str(exc), exc.status_code, exc.extra)
    return _json({"ok": True, "removed": removed}, cache="private, no-store")


@router.delete("/api/admin/blacklist/email")
async def admin_delete_blacklist_email(request: Request):
    return await _admin_unblacklist_email_impl(request)


@router.post("/api/admin/blacklist/email/remove")
async def admin_remove_blacklist_email(request: Request):
    return await _admin_unblacklist_email_impl(request)


@router.get("/api/admin/whitelist")
async def admin_list_whitelist(request: Request, limit: int = Query(100)):
    denied = _require_account_admin(request)
    if denied is not None:
        return denied
    parsed_limit, err = _parse_admin_int(limit, "limit")
    if err is not None:
        return err
    assert parsed_limit is not None
    data = get_store().list_whitelists(limit=parsed_limit)
    return _json({"ok": True, **data}, cache="private, no-store")


@router.post("/api/admin/whitelist/ip")
async def admin_whitelist_ip(request: Request):
    denied = _require_account_admin(request)
    if denied is not None:
        return denied
    try:
        payload = await request.json()
    except ValueError:
        return _err("请求格式错误", 400)
    if not isinstance(payload, dict):
        return _err("请求格式错误", 400)
    ip = str(payload.get("ip") or "").strip()
    note = str(payload.get("note") or "manual_whitelist").strip()
    try:
        res = get_store().whitelist_ip(ip, note=note)
    except core.AuthError as exc:
        return _err(str(exc), exc.status_code, exc.extra)
    return _json({"ok": True, **res}, cache="private, no-store")


async def _admin_unwhitelist_ip_impl(request: Request) -> JSONResponse:
    denied = _require_account_admin(request)
    if denied is not None:
        return denied
    try:
        payload = await request.json()
    except ValueError:
        return _err("请求格式错误", 400)
    if not isinstance(payload, dict):
        return _err("请求格式错误", 400)
    ip = str(payload.get("ip") or payload.get("ip_hash") or "").strip()
    try:
        removed = get_store().unwhitelist_ip(ip)
    except core.AuthError as exc:
        return _err(str(exc), exc.status_code, exc.extra)
    return _json({"ok": True, "removed": removed}, cache="private, no-store")


@router.delete("/api/admin/whitelist/ip")
async def admin_delete_whitelist_ip(request: Request):
    return await _admin_unwhitelist_ip_impl(request)


@router.post("/api/admin/whitelist/ip/remove")
async def admin_remove_whitelist_ip(request: Request):
    return await _admin_unwhitelist_ip_impl(request)


@router.post("/api/admin/whitelist/email")
async def admin_whitelist_email(request: Request):
    denied = _require_account_admin(request)
    if denied is not None:
        return denied
    try:
        payload = await request.json()
    except ValueError:
        return _err("请求格式错误", 400)
    if not isinstance(payload, dict):
        return _err("请求格式错误", 400)
    email = str(payload.get("email") or "").strip()
    note = str(payload.get("note") or "manual_whitelist").strip()
    try:
        res = get_store().whitelist_email(email, note=note)
    except core.AuthError as exc:
        return _err(str(exc), exc.status_code, exc.extra)
    return _json({"ok": True, **res}, cache="private, no-store")


async def _admin_unwhitelist_email_impl(request: Request) -> JSONResponse:
    denied = _require_account_admin(request)
    if denied is not None:
        return denied
    try:
        payload = await request.json()
    except ValueError:
        return _err("请求格式错误", 400)
    if not isinstance(payload, dict):
        return _err("请求格式错误", 400)
    email = str(payload.get("email") or "").strip()
    try:
        removed = get_store().unwhitelist_email(email)
    except core.AuthError as exc:
        return _err(str(exc), exc.status_code, exc.extra)
    return _json({"ok": True, "removed": removed}, cache="private, no-store")


@router.delete("/api/admin/whitelist/email")
async def admin_delete_whitelist_email(request: Request):
    return await _admin_unwhitelist_email_impl(request)


@router.post("/api/admin/whitelist/email/remove")
async def admin_remove_whitelist_email(request: Request):
    return await _admin_unwhitelist_email_impl(request)


@router.post("/api/admin/whitelist/user")
async def admin_whitelist_user(request: Request):
    denied = _require_account_admin(request)
    if denied is not None:
        return denied
    try:
        payload = await request.json()
    except ValueError:
        return _err("请求格式错误", 400)
    if not isinstance(payload, dict):
        return _err("请求格式错误", 400)
    identifier = str(payload.get("user") or payload.get("user_id") or "").strip()
    note = str(payload.get("note") or "manual_whitelist").strip()
    unban = bool(payload.get("unban", False))
    try:
        res = get_store().whitelist_user(identifier, note=note, unban=unban)
    except core.AuthError as exc:
        return _err(str(exc), exc.status_code, exc.extra)
    return _json({"ok": True, **res}, cache="private, no-store")


async def _admin_unwhitelist_user_impl(request: Request) -> JSONResponse:
    denied = _require_account_admin(request)
    if denied is not None:
        return denied
    try:
        payload = await request.json()
    except ValueError:
        return _err("请求格式错误", 400)
    if not isinstance(payload, dict):
        return _err("请求格式错误", 400)
    identifier = str(payload.get("user") or payload.get("user_id") or "").strip()
    try:
        removed = get_store().unwhitelist_user(identifier)
    except core.AuthError as exc:
        return _err(str(exc), exc.status_code, exc.extra)
    return _json({"ok": True, "removed": removed}, cache="private, no-store")


@router.delete("/api/admin/whitelist/user")
async def admin_delete_whitelist_user(request: Request):
    return await _admin_unwhitelist_user_impl(request)


@router.post("/api/admin/whitelist/user/remove")
async def admin_remove_whitelist_user(request: Request):
    return await _admin_unwhitelist_user_impl(request)


@router.get("/api/admin/spark/policy")
async def admin_get_spark_policy(request: Request):
    denied = _require_account_admin(request)
    if denied is not None:
        return denied
    return _json({"ok": True, **get_store().list_builtin_spark_overrides(limit=200)})


async def _admin_set_spark_policy_impl(request: Request) -> JSONResponse:
    denied = _require_account_admin(request)
    if denied is not None:
        return denied
    try:
        payload = await request.json()
    except ValueError:
        return _err("请求格式错误", 400)
    if not isinstance(payload, dict) or not isinstance(payload.get("restricted"), bool):
        return _err("请提供布尔字段 restricted（true=仅白名单可用，false=默认全员开放）", 400)
    store = get_store()
    res = store.set_builtin_spark_restricted(bool(payload["restricted"]), actor="admin:api")
    return _json({"ok": True, **res, **store.list_builtin_spark_overrides(limit=200)})


@router.put("/api/admin/spark/policy")
async def admin_put_spark_policy(request: Request):
    return await _admin_set_spark_policy_impl(request)


@router.post("/api/admin/spark/policy")
async def admin_post_spark_policy(request: Request):
    return await _admin_set_spark_policy_impl(request)


async def _admin_set_spark_access_impl(request: Request) -> JSONResponse:
    denied = _require_account_admin(request)
    if denied is not None:
        return denied
    try:
        payload = await request.json()
    except ValueError:
        return _err("请求格式错误", 400)
    if not isinstance(payload, dict):
        return _err("请求格式错误", 400)
    identifier = str(payload.get("user") or "").strip()
    if not identifier:
        return _err("请提供 user（用户名、8 位 ID 或邮箱）", 400)
    if "mode" in payload and "enabled" not in payload:
        mode = str(payload.get("mode") or "").strip().lower()
        if mode in ("on", "allow", "true", "1"):
            enabled: Optional[bool] = True
        elif mode in ("off", "deny", "false", "0"):
            enabled = False
        elif mode in ("default", "reset", "inherit", "null", "none"):
            enabled = None
        else:
            return _err("mode 仅支持 on / off / default", 400)
    elif "enabled" in payload:
        raw_enabled = payload.get("enabled")
        if raw_enabled is None:
            enabled = None
        elif isinstance(raw_enabled, bool):
            enabled = raw_enabled
        else:
            return _err("enabled 必须是布尔值或 null", 400)
    else:
        return _err("请提供 enabled（true / false / null）或 mode（on / off / default）", 400)
    try:
        res = get_store().set_user_builtin_spark_access(
            identifier=identifier,
            enabled=enabled,
            actor="admin:api",
        )
    except core.AuthError as exc:
        return _err(str(exc), exc.status_code, exc.extra)
    return _json({"ok": True, **res})


@router.post("/api/admin/account/spark-access")
async def admin_post_account_spark_access(request: Request):
    return await _admin_set_spark_access_impl(request)


@router.put("/api/admin/account/spark-access")
async def admin_put_account_spark_access(request: Request):
    return await _admin_set_spark_access_impl(request)


def _parse_admin_int(value: Any, field_name: str) -> tuple[Optional[int], Optional[JSONResponse]]:
    if isinstance(value, bool):
        return None, _err(f"字段 {field_name} 必须是整数", 400)
    try:
        return int(value), None
    except (TypeError, ValueError):
        return None, _err(f"字段 {field_name} 必须是整数", 400)


@router.get("/api/admin/pro/codes")
async def admin_list_pro_codes(
    request: Request,
    status: str = Query("all"),
    limit: int = Query(100),
):
    denied = _require_account_admin(request)
    if denied is not None:
        return denied
    st = str(status or "all").strip().lower()
    if st not in ("all", "unused", "redeemed", "revoked"):
        return _err("status 仅支持 all / unused / redeemed / revoked", 400)
    parsed_limit, err = _parse_admin_int(limit, "limit")
    if err is not None:
        return err
    assert parsed_limit is not None
    codes = get_store().list_redeem_codes(status=st, limit=parsed_limit)
    return _json({"ok": True, "codes": codes}, cache="private, no-store")


@router.post("/api/admin/pro/codes")
async def admin_create_pro_codes(request: Request):
    denied = _require_account_admin(request)
    if denied is not None:
        return denied
    try:
        payload = await request.json()
    except ValueError:
        return _err("请求格式错误", 400)
    if not isinstance(payload, dict):
        return _err("请求格式错误", 400)
    if "days" not in payload:
        return _err("请提供 days（1–3650）", 400)
    days, err = _parse_admin_int(payload.get("days"), "days")
    if err is not None:
        return err
    assert days is not None

    count = 1
    if "count" in payload and payload.get("count") is not None:
        parsed_count, err = _parse_admin_int(payload.get("count"), "count")
        if err is not None:
            return err
        assert parsed_count is not None
        count = parsed_count

    max_uses: Optional[int] = None
    if "max_uses" in payload and payload.get("max_uses") is not None:
        parsed_max, err = _parse_admin_int(payload.get("max_uses"), "max_uses")
        if err is not None:
            return err
        max_uses = parsed_max

    raw_reusable = payload.get("reusable", False)
    if not isinstance(raw_reusable, bool):
        return _err("字段 reusable 必须是布尔值", 400)
    raw_stackable = payload.get("stackable", True)
    if not isinstance(raw_stackable, bool):
        return _err("字段 stackable 必须是布尔值", 400)
    note = str(payload.get("note") or "").strip()

    try:
        codes = get_store().create_redeem_codes(
            count=count,
            duration_days=days,
            note=note,
            reusable=raw_reusable,
            max_uses=max_uses,
            stackable=raw_stackable,
        )
    except core.AuthError as exc:
        return _err(str(exc), exc.status_code, exc.extra)
    return _json({"ok": True, "codes": codes}, cache="private, no-store")


@router.post("/api/admin/pro/codes/detail")
async def admin_get_pro_code_detail(request: Request):
    denied = _require_account_admin(request)
    if denied is not None:
        return denied
    try:
        payload = await request.json()
    except ValueError:
        return _err("请求格式错误", 400)
    if not isinstance(payload, dict):
        return _err("请求格式错误", 400)
    code = str(payload.get("code") or "").strip()
    if not code:
        return _err("请提供 code（兑换码明文或至少 8 位哈希前缀）", 400)
    limit = 200
    if "limit" in payload and payload.get("limit") is not None:
        parsed_limit, err = _parse_admin_int(payload.get("limit"), "limit")
        if err is not None:
            return err
        assert parsed_limit is not None
        limit = parsed_limit
    try:
        detail = get_store().get_redeem_code_detail(code, uses_limit=limit)
    except core.AuthError as exc:
        return _err(str(exc), exc.status_code, exc.extra)
    return _json({"ok": True, "code": detail}, cache="private, no-store")


async def _admin_set_pro_code_max_uses_impl(request: Request) -> JSONResponse:
    denied = _require_account_admin(request)
    if denied is not None:
        return denied
    try:
        payload = await request.json()
    except ValueError:
        return _err("请求格式错误", 400)
    if not isinstance(payload, dict):
        return _err("请求格式错误", 400)
    code = str(payload.get("code") or "").strip()
    if not code:
        return _err("请提供 code（兑换码明文或至少 8 位哈希前缀）", 400)
    if "max_uses" not in payload or payload.get("max_uses") is None:
        return _err("请提供 max_uses（0=不限，1=一次性，>=2=最多 N 个账号）", 400)
    max_uses, err = _parse_admin_int(payload.get("max_uses"), "max_uses")
    if err is not None:
        return err
    assert max_uses is not None
    try:
        updated = get_store().update_redeem_code_max_uses(code, max_uses=max_uses)
    except core.AuthError as exc:
        return _err(str(exc), exc.status_code, exc.extra)
    return _json({"ok": True, "code": updated}, cache="private, no-store")


@router.put("/api/admin/pro/codes/max-uses")
async def admin_put_pro_code_max_uses(request: Request):
    return await _admin_set_pro_code_max_uses_impl(request)


@router.post("/api/admin/pro/codes/max-uses")
async def admin_post_pro_code_max_uses(request: Request):
    return await _admin_set_pro_code_max_uses_impl(request)


@router.post("/api/admin/pro/codes/revoke")
async def admin_revoke_pro_code(request: Request):
    denied = _require_account_admin(request)
    if denied is not None:
        return denied
    try:
        payload = await request.json()
    except ValueError:
        return _err("请求格式错误", 400)
    if not isinstance(payload, dict):
        return _err("请求格式错误", 400)
    code = str(payload.get("code") or "").strip()
    if not code:
        return _err("请提供 code（兑换码明文或至少 8 位哈希前缀）", 400)
    try:
        ok = get_store().revoke_redeem_code(code)
    except core.AuthError as exc:
        return _err(str(exc), exc.status_code, exc.extra)
    if not ok:
        return _err("未找到可用的未使用兑换码（可能不存在、已兑换或已作废）", 404)
    return _json({"ok": True, "revoked": True}, cache="private, no-store")


# ---------------------------------------------------------------------------
# 扩展后台管理 API（域名/ASN 黑白名单、用户查询、会员管理、安全策略、审计日志、维护）
# ---------------------------------------------------------------------------


@router.get("/api/admin/users")
async def admin_list_users(
    request: Request,
    q: str = Query(""),
    limit: int = Query(50),
    offset: int = Query(0),
    pro_only: bool = Query(False),
    banned_only: bool = Query(False),
):
    denied = _require_account_admin(request)
    if denied is not None:
        return denied
    parsed_limit, err = _parse_admin_int(limit, "limit")
    if err is not None:
        return err
    parsed_offset, err = _parse_admin_int(offset, "offset")
    if err is not None:
        return err
    assert parsed_limit is not None and parsed_offset is not None
    data = get_store().list_users(
        query=q,
        limit=parsed_limit,
        offset=parsed_offset,
        pro_only=bool(pro_only),
        banned_only=bool(banned_only),
        avatar_base_url=_public_api_base(request),
    )
    return _json({"ok": True, **data}, cache="private, no-store")


@router.get("/api/admin/account")
async def admin_get_account(request: Request, user: str = Query("")):
    denied = _require_account_admin(request)
    if denied is not None:
        return denied
    identifier = str(user or "").strip()
    if not identifier:
        return _err("请提供 user（用户名、8 位 ID 或邮箱）", 400)
    try:
        detail = get_store().get_admin_user_detail(
            identifier,
            avatar_base_url=_public_api_base(request),
        )
    except core.AuthError as exc:
        return _err(str(exc), exc.status_code, exc.extra)
    return _json({"ok": True, "user": detail}, cache="private, no-store")


async def _admin_set_account_pro_impl(request: Request) -> JSONResponse:
    denied = _require_account_admin(request)
    if denied is not None:
        return denied
    try:
        payload = await request.json()
    except ValueError:
        return _err("请求格式错误", 400)
    if not isinstance(payload, dict):
        return _err("请求格式错误", 400)
    identifier = str(payload.get("user") or "").strip()
    if not identifier:
        return _err("请提供 user（用户名、8 位 ID 或邮箱）", 400)
    clear = bool(payload.get("clear", False))
    permanent = True if payload.get("permanent") is True else None
    add_days: Optional[int] = None
    if "days" in payload and payload.get("days") is not None:
        parsed_days, err = _parse_admin_int(payload.get("days"), "days")
        if err is not None:
            return err
        add_days = parsed_days
    if not clear and permanent is None and add_days is None:
        return _err("请至少指定 days、permanent 或 clear 之一", 400)
    stack = payload.get("stack", True)
    if not isinstance(stack, bool):
        return _err("字段 stack 必须是布尔值", 400)
    store = get_store()
    try:
        row = store.set_user_pro(
            identifier=identifier,
            permanent=permanent,
            add_days=add_days,
            clear=clear,
            stack=stack,
        )
    except core.AuthError as exc:
        return _err(str(exc), exc.status_code, exc.extra)
    return _json(
        {"ok": True, "user": store.public_user_dict(row, avatar_base_url=_public_api_base(request))},
        cache="private, no-store",
    )


@router.post("/api/admin/account/pro")
async def admin_post_account_pro(request: Request):
    return await _admin_set_account_pro_impl(request)


@router.put("/api/admin/account/pro")
async def admin_put_account_pro(request: Request):
    return await _admin_set_account_pro_impl(request)


@router.post("/api/admin/account/reset-email-bind")
async def admin_reset_email_bind(request: Request):
    denied = _require_account_admin(request)
    if denied is not None:
        return denied
    try:
        payload = await request.json()
    except ValueError:
        return _err("请求格式错误", 400)
    if not isinstance(payload, dict):
        return _err("请求格式错误", 400)
    identifier = str(payload.get("user") or "").strip()
    if not identifier:
        return _err("请提供 user（用户名、8 位 ID 或邮箱）", 400)
    count = 0
    if "count" in payload and payload.get("count") is not None:
        parsed_count, err = _parse_admin_int(payload.get("count"), "count")
        if err is not None:
            return err
        assert parsed_count is not None
        count = parsed_count
    store = get_store()
    row = store.find_user_by_identifier(identifier)
    if not row:
        return _err(f"未找到用户：{identifier}", 404)
    try:
        updated = store.reset_email_bind_quota(str(row["user_id"]), count=count)
    except core.AuthError as exc:
        return _err(str(exc), exc.status_code, exc.extra)
    return _json(
        {"ok": True, "user": store.public_user_dict(updated, avatar_base_url=_public_api_base(request))},
        cache="private, no-store",
    )


@router.post("/api/admin/account/revoke-sessions")
async def admin_revoke_sessions(request: Request):
    denied = _require_account_admin(request)
    if denied is not None:
        return denied
    try:
        payload = await request.json()
    except ValueError:
        return _err("请求格式错误", 400)
    if not isinstance(payload, dict):
        return _err("请求格式错误", 400)
    identifier = str(payload.get("user") or "").strip()
    if not identifier:
        return _err("请提供 user（用户名、8 位 ID 或邮箱）", 400)
    reason_raw = payload.get("reason")
    reason = str(reason_raw).strip() if reason_raw is not None and str(reason_raw).strip() else None
    store = get_store()
    row = store.find_user_by_identifier(identifier)
    if not row:
        return _err(f"未找到用户：{identifier}", 404)
    uid = str(row["user_id"])
    revoked_count = store.revoke_user_sessions(uid, reason=reason)
    return _json(
        {"ok": True, "user_id": uid, "username": str(row["username"]), "revoked_count": revoked_count},
        cache="private, no-store",
    )


@router.post("/api/admin/blacklist/email-domain")
async def admin_blacklist_email_domain(request: Request):
    denied = _require_account_admin(request)
    if denied is not None:
        return denied
    try:
        payload = await request.json()
    except ValueError:
        return _err("请求格式错误", 400)
    if not isinstance(payload, dict):
        return _err("请求格式错误", 400)
    domain = str(payload.get("domain") or "").strip()
    reason = str(payload.get("reason") or "manual_blacklist").strip()
    try:
        res = get_store().blacklist_email_domain(domain, reason=reason)
    except core.AuthError as exc:
        return _err(str(exc), exc.status_code, exc.extra)
    return _json({"ok": True, **res}, cache="private, no-store")


async def _admin_unblacklist_email_domain_impl(request: Request) -> JSONResponse:
    denied = _require_account_admin(request)
    if denied is not None:
        return denied
    try:
        payload = await request.json()
    except ValueError:
        return _err("请求格式错误", 400)
    if not isinstance(payload, dict):
        return _err("请求格式错误", 400)
    domain = str(payload.get("domain") or "").strip()
    try:
        removed = get_store().unblacklist_email_domain(domain)
    except core.AuthError as exc:
        return _err(str(exc), exc.status_code, exc.extra)
    return _json({"ok": True, "removed": removed}, cache="private, no-store")


@router.delete("/api/admin/blacklist/email-domain")
async def admin_delete_blacklist_email_domain(request: Request):
    return await _admin_unblacklist_email_domain_impl(request)


@router.post("/api/admin/blacklist/email-domain/remove")
async def admin_remove_blacklist_email_domain(request: Request):
    return await _admin_unblacklist_email_domain_impl(request)


@router.post("/api/admin/whitelist/email-domain")
async def admin_whitelist_email_domain(request: Request):
    denied = _require_account_admin(request)
    if denied is not None:
        return denied
    try:
        payload = await request.json()
    except ValueError:
        return _err("请求格式错误", 400)
    if not isinstance(payload, dict):
        return _err("请求格式错误", 400)
    domain = str(payload.get("domain") or "").strip()
    note = str(payload.get("note") or "manual_whitelist").strip()
    try:
        res = get_store().whitelist_email_domain(domain, note=note)
    except core.AuthError as exc:
        return _err(str(exc), exc.status_code, exc.extra)
    return _json({"ok": True, **res}, cache="private, no-store")


async def _admin_unwhitelist_email_domain_impl(request: Request) -> JSONResponse:
    denied = _require_account_admin(request)
    if denied is not None:
        return denied
    try:
        payload = await request.json()
    except ValueError:
        return _err("请求格式错误", 400)
    if not isinstance(payload, dict):
        return _err("请求格式错误", 400)
    domain = str(payload.get("domain") or "").strip()
    try:
        removed = get_store().unwhitelist_email_domain(domain)
    except core.AuthError as exc:
        return _err(str(exc), exc.status_code, exc.extra)
    return _json({"ok": True, "removed": removed}, cache="private, no-store")


@router.delete("/api/admin/whitelist/email-domain")
async def admin_delete_whitelist_email_domain(request: Request):
    return await _admin_unwhitelist_email_domain_impl(request)


@router.post("/api/admin/whitelist/email-domain/remove")
async def admin_remove_whitelist_email_domain(request: Request):
    return await _admin_unwhitelist_email_domain_impl(request)


@router.post("/api/admin/blacklist/asn")
async def admin_blacklist_asn(request: Request):
    denied = _require_account_admin(request)
    if denied is not None:
        return denied
    try:
        payload = await request.json()
    except ValueError:
        return _err("请求格式错误", 400)
    if not isinstance(payload, dict):
        return _err("请求格式错误", 400)
    asn = payload.get("asn")
    reason = str(payload.get("reason") or "manual_blacklist").strip()
    try:
        res = get_store().blacklist_asn(asn, reason=reason)
    except core.AuthError as exc:
        return _err(str(exc), exc.status_code, exc.extra)
    return _json({"ok": True, **res}, cache="private, no-store")


async def _admin_unblacklist_asn_impl(request: Request) -> JSONResponse:
    denied = _require_account_admin(request)
    if denied is not None:
        return denied
    try:
        payload = await request.json()
    except ValueError:
        return _err("请求格式错误", 400)
    if not isinstance(payload, dict):
        return _err("请求格式错误", 400)
    try:
        removed = get_store().unblacklist_asn(payload.get("asn"))
    except core.AuthError as exc:
        return _err(str(exc), exc.status_code, exc.extra)
    return _json({"ok": True, "removed": removed}, cache="private, no-store")


@router.delete("/api/admin/blacklist/asn")
async def admin_delete_blacklist_asn(request: Request):
    return await _admin_unblacklist_asn_impl(request)


@router.post("/api/admin/blacklist/asn/remove")
async def admin_remove_blacklist_asn(request: Request):
    return await _admin_unblacklist_asn_impl(request)


@router.post("/api/admin/whitelist/asn")
async def admin_whitelist_asn(request: Request):
    denied = _require_account_admin(request)
    if denied is not None:
        return denied
    try:
        payload = await request.json()
    except ValueError:
        return _err("请求格式错误", 400)
    if not isinstance(payload, dict):
        return _err("请求格式错误", 400)
    asn = payload.get("asn")
    note = str(payload.get("note") or "manual_whitelist").strip()
    try:
        res = get_store().whitelist_asn(asn, note=note)
    except core.AuthError as exc:
        return _err(str(exc), exc.status_code, exc.extra)
    return _json({"ok": True, **res}, cache="private, no-store")


async def _admin_unwhitelist_asn_impl(request: Request) -> JSONResponse:
    denied = _require_account_admin(request)
    if denied is not None:
        return denied
    try:
        payload = await request.json()
    except ValueError:
        return _err("请求格式错误", 400)
    if not isinstance(payload, dict):
        return _err("请求格式错误", 400)
    try:
        removed = get_store().unwhitelist_asn(payload.get("asn"))
    except core.AuthError as exc:
        return _err(str(exc), exc.status_code, exc.extra)
    return _json({"ok": True, "removed": removed}, cache="private, no-store")


@router.delete("/api/admin/whitelist/asn")
async def admin_delete_whitelist_asn(request: Request):
    return await _admin_unwhitelist_asn_impl(request)


@router.post("/api/admin/whitelist/asn/remove")
async def admin_remove_whitelist_asn(request: Request):
    return await _admin_unwhitelist_asn_impl(request)


@router.get("/api/admin/security/policy")
async def admin_get_security_policy(request: Request):
    denied = _require_account_admin(request)
    if denied is not None:
        return denied
    from server import secret_vault as _sv

    return _json(
        {
            "ok": True,
            "policy": get_store().get_security_policy(),
            "vault_banned_ips": _sv.list_vault_banned_ips(),
        },
        cache="private, no-store",
    )


async def _admin_set_security_policy_impl(request: Request) -> JSONResponse:
    denied = _require_account_admin(request)
    if denied is not None:
        return denied
    try:
        payload = await request.json()
    except ValueError:
        return _err("请求格式错误", 400)
    if not isinstance(payload, dict):
        return _err("请求格式错误", 400)
    try:
        updated = get_store().set_security_policy(payload, actor="admin:api")
    except core.AuthError as exc:
        return _err(str(exc), exc.status_code, exc.extra)
    return _json({"ok": True, "policy": updated}, cache="private, no-store")


@router.put("/api/admin/security/policy")
async def admin_put_security_policy(request: Request):
    return await _admin_set_security_policy_impl(request)


@router.post("/api/admin/security/policy")
async def admin_post_security_policy(request: Request):
    return await _admin_set_security_policy_impl(request)


@router.delete("/api/admin/security/policy")
async def admin_delete_security_policy(request: Request):
    denied = _require_account_admin(request)
    if denied is not None:
        return denied
    policy = get_store().reset_security_policy(actor="admin:api")
    return _json({"ok": True, "policy": policy, "reset": True}, cache="private, no-store")


@router.post("/api/admin/security/reset-rate-limits")
async def admin_reset_rate_limits(request: Request):
    denied = _require_account_admin(request)
    if denied is not None:
        return denied
    ip = ""
    try:
        payload = await request.json()
        if isinstance(payload, dict):
            ip = str(payload.get("ip") or "").strip()
    except ValueError:
        pass
    from server import secret_vault as _sv

    reset_rate_limiters()
    vault_unbanned = _sv.unban_vault_ip(ip)
    return _json(
        {
            "ok": True,
            "rate_limits_cleared": True,
            "vault_unbanned_count": vault_unbanned,
            "ip": ip or None,
        },
        cache="private, no-store",
    )


@router.get("/api/admin/audit-log")
async def admin_audit_log(
    request: Request,
    limit: int = Query(100),
    action: str = Query(""),
    user: str = Query(""),
):
    denied = _require_account_admin(request)
    if denied is not None:
        return denied
    parsed_limit, err = _parse_admin_int(limit, "limit")
    if err is not None:
        return err
    assert parsed_limit is not None
    logs = get_store().list_security_audit_logs(
        limit=parsed_limit,
        action=action,
        user_id=user,
    )
    return _json({"ok": True, "logs": logs}, cache="private, no-store")


@router.post("/api/admin/maintenance/purge-orphans")
async def admin_purge_orphans(request: Request):
    denied = _require_account_admin(request)
    if denied is not None:
        return denied
    assets_dir: Optional[Path] = None
    feedback_dir: Optional[Path] = None
    try:
        from server import assistant_assets as _aa

        assets_dir = _aa.ASSET_STORE.base_dir
    except Exception:
        assets_dir = None
    try:
        from server import community as _cm

        feedback_dir = _cm.FEEDBACK_DIR
    except Exception:
        feedback_dir = None
    counts = get_store().purge_orphaned_account_data(
        assistant_assets_dir=assets_dir,
        feedback_dir=feedback_dir,
    )
    return _json({"ok": True, "purged": counts}, cache="private, no-store")
