"""FastAPI router for OpenCELST server announcements.

Public:
  - GET /api/announcement

Admin (requires ANNOUNCEMENT_ADMIN_TOKEN or ADMIN_TOKEN):
  - GET    /api/admin/announcement
  - PUT    /api/admin/announcement
  - POST   /api/admin/announcement
  - DELETE /api/admin/announcement
"""
from __future__ import annotations

import datetime as dt
import hmac
import os
from typing import Any

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse

try:
    from server import announcement_core as core
except ImportError:
    import announcement_core as core  # type: ignore

router = APIRouter(tags=["announcement"])

_ANNOUNCEMENT_NO_CACHE_HEADERS = {
    "Cache-Control": "no-store, no-cache, must-revalidate",
    "Pragma": "no-cache",
    "Cloudflare-CDN-Cache-Control": "no-store",
    "CDN-Cache-Control": "no-store",
}


def get_store() -> core.AnnouncementStore:
    return core.AnnouncementStore()


def _extract_admin_token(request: Request) -> str:
    header_tok = (request.headers.get("x-admin-token") or "").strip()
    if header_tok:
        return header_tok
    auth_hdr = (request.headers.get("authorization") or "").strip()
    if auth_hdr.lower().startswith("bearer "):
        return auth_hdr[7:].strip()
    return ""


def _require_admin(request: Request) -> None:
    expected = (
        os.environ.get("ANNOUNCEMENT_ADMIN_TOKEN")
        or os.environ.get("ADMIN_TOKEN")
        or ""
    ).strip()
    if not expected:
        raise HTTPException(
            status_code=503,
            detail="未配置公告管理密钥（ANNOUNCEMENT_ADMIN_TOKEN / ADMIN_TOKEN），请通过服务端 CLI 管理公告或配置密钥",
        )
    provided = _extract_admin_token(request)
    if not provided or not hmac.compare_digest(provided, expected):
        raise HTTPException(status_code=401, detail="管理员口令无效或缺失")


def _json_response(payload: dict[str, Any], status_code: int = 200) -> JSONResponse:
    return JSONResponse(
        payload,
        status_code=status_code,
        headers=_ANNOUNCEMENT_NO_CACHE_HEADERS,
    )


def _today_shanghai_str(now: dt.datetime) -> str:
    tz = dt.timezone(dt.timedelta(hours=8))
    return now.astimezone(tz).strftime("%Y-%m-%d")


def _resolve_optional_user_id(request: Request) -> str | None:
    try:
        try:
            from server import auth as _auth_mod
        except ImportError:
            import auth as _auth_mod  # type: ignore
        tok = _auth_mod._extract_token(request)
        if not tok:
            return None
        row = _auth_mod.get_store().verify_session(tok)
        if not row:
            return None
        return str(row["user_id"])
    except Exception:
        return None


@router.get("/api/announcement")
def get_public_announcement(request: Request):
    now = dt.datetime.now(dt.timezone.utc)
    active = get_store().get_active(now=now)
    acked = False
    if active and active.get("id"):
        uid = _resolve_optional_user_id(request)
        if uid:
            try:
                try:
                    from server import auth as _auth_mod
                except ImportError:
                    import auth as _auth_mod  # type: ignore
                today = _today_shanghai_str(now)
                auth_store = _auth_mod.get_store()
                ack_key = str(active.get("ack_key") or "").strip()
                ann_id = str(active["id"])
                if (ack_key and auth_store.is_announcement_acked(uid, ack_key, today)) or (
                    auth_store.is_announcement_acked(uid, ann_id, today)
                ):
                    active = None
                    acked = True
            except Exception:
                pass
    return _json_response(
        {
            "ok": True,
            "server_time": core.format_shanghai_iso(now),
            "announcement": active,
            "acked": acked,
        }
    )


@router.post("/api/announcement/ack")
async def ack_public_announcement(request: Request):
    uid = _resolve_optional_user_id(request)
    if not uid:
        raise HTTPException(status_code=401, detail="请先登录后再同步不再显示状态")
    try:
        body = await request.json()
    except Exception:
        body = {}
    ann_id = str((body or {}).get("id") or (body or {}).get("announcement_id") or "").strip()
    if not ann_id:
        active = get_store().get_active(now=dt.datetime.now(dt.timezone.utc))
        ann_id = str((active or {}).get("ack_key") or (active or {}).get("id") or "").strip()
    if not ann_id:
        return _json_response({"ok": True, "acked": False})
    today = _today_shanghai_str(dt.datetime.now(dt.timezone.utc))
    try:
        from server import auth as _auth_mod
    except ImportError:
        import auth as _auth_mod  # type: ignore
    _auth_mod.get_store().ack_announcement(uid, ann_id, today)
    return _json_response({"ok": True, "acked": True, "id": ann_id, "ack_date": today})


@router.get("/api/admin/announcement")
def get_admin_announcement(request: Request):
    _require_admin(request)
    now = dt.datetime.now(dt.timezone.utc)
    store = get_store()
    raw = store.get_raw()
    return _json_response(
        {
            "ok": True,
            "server_time": core.format_shanghai_iso(now),
            "is_active_now": store.is_active(raw, now=now),
            "announcement": raw,
        }
    )


async def _upsert_admin_announcement(request: Request) -> JSONResponse:
    _require_admin(request)
    try:
        body = await request.json()
    except Exception as exc:
        raise HTTPException(status_code=400, detail="请求体必须是有效的 JSON 对象") from exc
    if not isinstance(body, dict):
        raise HTTPException(status_code=400, detail="请求体必须是 JSON 对象")

    kwargs: dict[str, Any] = {}
    if "title" in body:
        kwargs["title"] = body["title"]
    if "content" in body:
        kwargs["content"] = body["content"]
    if "enabled" in body:
        kwargs["enabled"] = body["enabled"]
    if "starts_at" in body:
        kwargs["starts_at"] = body["starts_at"]
    if "ends_at" in body:
        kwargs["ends_at"] = body["ends_at"]
    if "id" in body:
        kwargs["ann_id"] = body["id"]
    if "republish" in body:
        kwargs["republish"] = bool(body["republish"])

    now = dt.datetime.now(dt.timezone.utc)
    store = get_store()
    try:
        updated = store.update(now=now, **kwargs)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    return _json_response(
        {
            "ok": True,
            "server_time": core.format_shanghai_iso(now),
            "is_active_now": store.is_active(updated, now=now),
            "announcement": updated,
        }
    )


@router.put("/api/admin/announcement")
async def put_admin_announcement(request: Request):
    return await _upsert_admin_announcement(request)


@router.post("/api/admin/announcement")
async def post_admin_announcement(request: Request):
    return await _upsert_admin_announcement(request)


@router.delete("/api/admin/announcement")
def delete_admin_announcement(request: Request):
    _require_admin(request)
    now = dt.datetime.now(dt.timezone.utc)
    cleared = get_store().clear(now=now)
    return _json_response(
        {
            "ok": True,
            "server_time": core.format_shanghai_iso(now),
            "is_active_now": False,
            "announcement": cleared,
        }
    )
