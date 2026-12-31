"""FastAPI router for OpenCELST backend-configurable Pro membership plans.

Public:
  - GET /api/pro/plans

Admin (requires PRO_PLANS_ADMIN_TOKEN, ACCOUNT_ADMIN_TOKEN, ANNOUNCEMENT_ADMIN_TOKEN, or ADMIN_TOKEN):
  - GET    /api/admin/pro/plans
  - PUT    /api/admin/pro/plans
  - POST   /api/admin/pro/plans
  - DELETE /api/admin/pro/plans
"""
from __future__ import annotations

import datetime as dt
import hmac
import os
from typing import Any

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse

try:
    from server import pro_plans_core as core
except ImportError:
    import pro_plans_core as core  # type: ignore

router = APIRouter(tags=["pro_plans"])

_PRO_PLANS_NO_CACHE_HEADERS = {
    "Cache-Control": "no-store, no-cache, must-revalidate",
    "Pragma": "no-cache",
    "Cloudflare-CDN-Cache-Control": "no-store",
    "CDN-Cache-Control": "no-store",
}


def get_store() -> core.ProPlansStore:
    return core.ProPlansStore()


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
        os.environ.get("PRO_PLANS_ADMIN_TOKEN")
        or os.environ.get("ACCOUNT_ADMIN_TOKEN")
        or os.environ.get("ANNOUNCEMENT_ADMIN_TOKEN")
        or os.environ.get("ADMIN_TOKEN")
        or ""
    ).strip()
    if not expected:
        raise HTTPException(
            status_code=503,
            detail="未配置套餐管理密钥（PRO_PLANS_ADMIN_TOKEN / ACCOUNT_ADMIN_TOKEN / ANNOUNCEMENT_ADMIN_TOKEN / ADMIN_TOKEN），请通过服务端 CLI 管理套餐或配置密钥",
        )
    provided = _extract_admin_token(request)
    if not provided or not hmac.compare_digest(provided, expected):
        raise HTTPException(status_code=401, detail="管理员口令无效或缺失")


def _json_response(payload: dict[str, Any], status_code: int = 200) -> JSONResponse:
    return JSONResponse(
        payload,
        status_code=status_code,
        headers=_PRO_PLANS_NO_CACHE_HEADERS,
    )


@router.get("/api/pro/plans")
def get_public_pro_plans():
    now = dt.datetime.now(dt.timezone.utc)
    cfg = get_store().get_public()
    return _json_response(
        {
            "ok": True,
            "server_time": core.format_shanghai_iso(now),
            "config": cfg,
            "plans": cfg["plans"],
        }
    )


@router.get("/api/admin/pro/plans")
def get_admin_pro_plans(request: Request):
    _require_admin(request)
    now = dt.datetime.now(dt.timezone.utc)
    store = get_store()
    raw = store.get_raw()
    pub = store.get_public()
    return _json_response(
        {
            "ok": True,
            "server_time": core.format_shanghai_iso(now),
            "config": raw,
            "public_config": pub,
            "plans": pub["plans"],
            "presets": core.list_pro_plan_presets(),
            "override_file": str(store.path),
            "has_override_file": store.path.is_file(),
        }
    )


async def _upsert_admin_pro_plans(request: Request) -> JSONResponse:
    _require_admin(request)
    try:
        body = await request.json()
    except Exception as exc:
        raise HTTPException(status_code=400, detail="请求体必须是有效的 JSON 对象") from exc
    if not isinstance(body, dict):
        raise HTTPException(status_code=400, detail="请求体必须是 JSON 对象")

    now = dt.datetime.now(dt.timezone.utc)
    store = get_store()
    try:
        if (
            isinstance(body.get("upsert_plan"), dict)
            and len(body) == 1
        ):
            updated = store.upsert_plan(body["upsert_plan"], now=now)
        elif (
            "delete_plan_id" in body
            and len(body) == 1
        ):
            updated = store.delete_plan(str(body.get("delete_plan_id") or ""), now=now)
        else:
            updated = store.update(body, now=now)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    pub = store.get_public()
    return _json_response(
        {
            "ok": True,
            "server_time": core.format_shanghai_iso(now),
            "config": updated,
            "public_config": pub,
            "plans": pub["plans"],
        }
    )


@router.put("/api/admin/pro/plans")
async def put_admin_pro_plans(request: Request):
    return await _upsert_admin_pro_plans(request)


@router.post("/api/admin/pro/plans")
async def post_admin_pro_plans(request: Request):
    return await _upsert_admin_pro_plans(request)


@router.delete("/api/admin/pro/plans")
def delete_admin_pro_plans(request: Request):
    _require_admin(request)
    now = dt.datetime.now(dt.timezone.utc)
    store = get_store()
    pub = store.reset(now=now)
    return _json_response(
        {
            "ok": True,
            "server_time": core.format_shanghai_iso(now),
            "config": pub,
            "plans": pub["plans"],
            "reset": True,
        }
    )
