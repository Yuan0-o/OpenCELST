"""In-process async queue for speech evaluation uploads (max 2 concurrent, max 50 queued).

Existing direct `/api/xf/*` endpoints stay untouched for backward compatibility.
Clients enqueue a job ticket to wait for a grading slot, poll their real-time
queue position (`ahead`), upload audio when admitted, and ack the completion
prompt so dismissing on one device can also be synced across sessions.
"""
from __future__ import annotations

import asyncio
import secrets
import time
import uuid
from dataclasses import dataclass, field
from typing import Any, Optional

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse

try:
    from server import auth as _auth_mod
except ImportError:
    import auth as _auth_mod  # type: ignore

MAX_CONCURRENT_SPEECH_JOBS = 2
MAX_QUEUED_SPEECH_JOBS = 50
TICKET_TTL_SEC = 1800
ACTIVE_LEASE_SEC = 180

router = APIRouter(tags=["speech-queue"])


@dataclass
class SpeechQueueTicket:
    ticket_id: str
    user_id: str
    paper_id: str
    paper_title: str
    status: str  # queued | active | completed | failed | cancelled
    created_at: float
    updated_at: float
    active_since: Optional[float] = None
    record_id: Optional[str] = None
    error: str = ""
    acknowledged: bool = False
    meta: dict[str, Any] = field(default_factory=dict)


class SpeechGradingQueue:
    def __init__(
        self,
        *,
        max_concurrent: int = MAX_CONCURRENT_SPEECH_JOBS,
        max_queue: int = MAX_QUEUED_SPEECH_JOBS,
        ttl_sec: int = TICKET_TTL_SEC,
        active_lease_sec: int = ACTIVE_LEASE_SEC,
    ) -> None:
        self.max_concurrent = max(1, int(max_concurrent))
        self.max_queue = max(1, int(max_queue))
        self.ttl_sec = max(60, int(ttl_sec))
        self.active_lease_sec = max(30, int(active_lease_sec))
        self._lock = asyncio.Lock()
        self._tickets: dict[str, SpeechQueueTicket] = {}
        self._wait_order: list[str] = []
        self._active_ids: list[str] = []

    def _prune_locked(self, now: float) -> None:
        expired_active = [
            tid
            for tid in self._active_ids
            if (t := self._tickets.get(tid)) is None
            or t.status != "active"
            or (t.active_since is not None and now - t.active_since > self.active_lease_sec)
        ]
        for tid in expired_active:
            if tid in self._active_ids:
                self._active_ids.remove(tid)
            t = self._tickets.get(tid)
            if t and t.status == "active":
                t.status = "failed"
                t.error = "评分超时，请重试"
                t.updated_at = now

        dead_ids = [
            tid
            for tid, t in self._tickets.items()
            if now - t.updated_at > self.ttl_sec
            and t.status in ("completed", "failed", "cancelled")
        ]
        for tid in dead_ids:
            self._tickets.pop(tid, None)
            if tid in self._wait_order:
                self._wait_order.remove(tid)
            if tid in self._active_ids:
                self._active_ids.remove(tid)

        self._wait_order = [
            tid
            for tid in self._wait_order
            if (t := self._tickets.get(tid)) is not None and t.status == "queued"
        ]

    def _promote_locked(self, now: float) -> None:
        while len(self._active_ids) < self.max_concurrent and self._wait_order:
            tid = self._wait_order.pop(0)
            t = self._tickets.get(tid)
            if not t or t.status != "queued":
                continue
            t.status = "active"
            t.active_since = now
            t.updated_at = now
            self._active_ids.append(tid)

    def _snapshot_locked(self, t: SpeechQueueTicket) -> dict[str, Any]:
        ahead = 0
        position = 0
        if t.status == "queued":
            try:
                idx = self._wait_order.index(t.ticket_id)
                ahead = idx
                position = idx + 1
            except ValueError:
                ahead = 0
                position = 0
        return {
            "ticket_id": t.ticket_id,
            "paper_id": t.paper_id,
            "paper_title": t.paper_title,
            "status": t.status,
            "queue_ahead": ahead,
            "queue_position": position,
            "active_count": len(self._active_ids),
            "queued_count": len(self._wait_order),
            "max_concurrent": self.max_concurrent,
            "max_queue": self.max_queue,
            "record_id": t.record_id,
            "error": t.error,
            "acknowledged": t.acknowledged,
            "created_at": int(t.created_at),
            "updated_at": int(t.updated_at),
        }

    async def enqueue(
        self,
        *,
        user_id: str,
        paper_id: str = "",
        paper_title: str = "",
        meta: Optional[dict[str, Any]] = None,
    ) -> tuple[Optional[dict[str, Any]], Optional[str]]:
        now = time.monotonic()
        wall = time.time()
        async with self._lock:
            self._prune_locked(now)
            # Reuse existing active/queued ticket for same user & paper if still alive
            for t in self._tickets.values():
                if (
                    t.user_id == user_id
                    and t.paper_id == paper_id
                    and t.status in ("queued", "active")
                ):
                    self._promote_locked(now)
                    return self._snapshot_locked(t), None

            if len(self._active_ids) >= self.max_concurrent and len(self._wait_order) >= self.max_queue:
                return None, "当前排队评分人数已满（50人），请稍后再试"

            tid = f"sq-{uuid.uuid4().hex[:12]}-{secrets.token_hex(3)}"
            t = SpeechQueueTicket(
                ticket_id=tid,
                user_id=str(user_id),
                paper_id=str(paper_id or "")[:120],
                paper_title=str(paper_title or "")[:160],
                status="queued",
                created_at=wall,
                updated_at=wall,
                meta=dict(meta or {}),
            )
            self._tickets[tid] = t
            self._wait_order.append(tid)
            self._promote_locked(now)
            return self._snapshot_locked(t), None

    async def get_status(self, *, user_id: str, ticket_id: str) -> Optional[dict[str, Any]]:
        now = time.monotonic()
        async with self._lock:
            self._prune_locked(now)
            self._promote_locked(now)
            t = self._tickets.get(str(ticket_id))
            if not t or t.user_id != str(user_id):
                return None
            return self._snapshot_locked(t)

    async def complete(
        self,
        *,
        user_id: str,
        ticket_id: str,
        record_id: str = "",
        error: str = "",
        ok: bool = True,
    ) -> Optional[dict[str, Any]]:
        now = time.monotonic()
        wall = time.time()
        async with self._lock:
            self._prune_locked(now)
            t = self._tickets.get(str(ticket_id))
            if not t or t.user_id != str(user_id):
                return None
            if t.ticket_id in self._active_ids:
                self._active_ids.remove(t.ticket_id)
            if t.ticket_id in self._wait_order:
                self._wait_order.remove(t.ticket_id)
            t.status = "completed" if ok else "failed"
            t.record_id = str(record_id or "")[:64] or t.record_id
            t.error = str(error or "")[:240]
            t.updated_at = wall
            self._promote_locked(now)
            return self._snapshot_locked(t)

    async def cancel(self, *, user_id: str, ticket_id: str) -> Optional[dict[str, Any]]:
        now = time.monotonic()
        wall = time.time()
        async with self._lock:
            self._prune_locked(now)
            t = self._tickets.get(str(ticket_id))
            if not t or t.user_id != str(user_id):
                return None
            if t.ticket_id in self._active_ids:
                self._active_ids.remove(t.ticket_id)
            if t.ticket_id in self._wait_order:
                self._wait_order.remove(t.ticket_id)
            t.status = "cancelled"
            t.updated_at = wall
            self._promote_locked(now)
            return self._snapshot_locked(t)

    async def ack(self, *, user_id: str, ticket_id: str) -> Optional[dict[str, Any]]:
        now = time.monotonic()
        wall = time.time()
        async with self._lock:
            self._prune_locked(now)
            t = self._tickets.get(str(ticket_id))
            if not t or t.user_id != str(user_id):
                return None
            t.acknowledged = True
            t.updated_at = wall
            return self._snapshot_locked(t)

    async def list_user_pending(self, *, user_id: str) -> list[dict[str, Any]]:
        now = time.monotonic()
        async with self._lock:
            self._prune_locked(now)
            self._promote_locked(now)
            return [
                self._snapshot_locked(t)
                for t in self._tickets.values()
                if t.user_id == str(user_id)
                and not t.acknowledged
                and t.status in ("queued", "active", "completed", "failed")
            ]


_QUEUE = SpeechGradingQueue()


def get_speech_queue() -> SpeechGradingQueue:
    return _QUEUE


@router.post("/api/speech/queue/enqueue")
async def speech_queue_enqueue(
    request: Request,
    user: dict[str, Any] = Depends(_auth_mod.require_current_user),
):
    try:
        payload = await request.json()
    except Exception:
        payload = {}
    if not isinstance(payload, dict):
        payload = {}
    snap, err = await get_speech_queue().enqueue(
        user_id=str(user["user_id"]),
        paper_id=str(payload.get("paper_id") or ""),
        paper_title=str(payload.get("paper_title") or ""),
    )
    if err is not None:
        return JSONResponse({"ok": False, "error": err}, status_code=429)
    return JSONResponse({"ok": True, "ticket": snap}, headers={"Cache-Control": "no-store"})


@router.get("/api/speech/queue/status/{ticket_id}")
async def speech_queue_status(
    ticket_id: str,
    user: dict[str, Any] = Depends(_auth_mod.require_current_user),
):
    snap = await get_speech_queue().get_status(
        user_id=str(user["user_id"]),
        ticket_id=ticket_id,
    )
    if snap is None:
        return JSONResponse({"ok": False, "error": "排队任务不存在"}, status_code=404)
    return JSONResponse({"ok": True, "ticket": snap}, headers={"Cache-Control": "no-store"})


@router.get("/api/speech/queue/jobs")
async def speech_queue_jobs(
    user: dict[str, Any] = Depends(_auth_mod.require_current_user),
):
    jobs = await get_speech_queue().list_user_pending(user_id=str(user["user_id"]))
    return JSONResponse({"ok": True, "jobs": jobs}, headers={"Cache-Control": "no-store"})


@router.post("/api/speech/queue/complete/{ticket_id}")
async def speech_queue_complete(
    ticket_id: str,
    request: Request,
    user: dict[str, Any] = Depends(_auth_mod.require_current_user),
):
    try:
        payload = await request.json()
    except Exception:
        payload = {}
    if not isinstance(payload, dict):
        payload = {}
    snap = await get_speech_queue().complete(
        user_id=str(user["user_id"]),
        ticket_id=ticket_id,
        record_id=str(payload.get("record_id") or ""),
        error=str(payload.get("error") or ""),
        ok=bool(payload.get("ok", True)),
    )
    if snap is None:
        return JSONResponse({"ok": False, "error": "排队任务不存在"}, status_code=404)
    return JSONResponse({"ok": True, "ticket": snap}, headers={"Cache-Control": "no-store"})


@router.post("/api/speech/queue/cancel/{ticket_id}")
async def speech_queue_cancel(
    ticket_id: str,
    user: dict[str, Any] = Depends(_auth_mod.require_current_user),
):
    snap = await get_speech_queue().cancel(
        user_id=str(user["user_id"]),
        ticket_id=ticket_id,
    )
    if snap is None:
        return JSONResponse({"ok": False, "error": "排队任务不存在"}, status_code=404)
    return JSONResponse({"ok": True, "ticket": snap}, headers={"Cache-Control": "no-store"})


@router.post("/api/speech/queue/ack/{ticket_id}")
async def speech_queue_ack(
    ticket_id: str,
    user: dict[str, Any] = Depends(_auth_mod.require_current_user),
):
    snap = await get_speech_queue().ack(
        user_id=str(user["user_id"]),
        ticket_id=ticket_id,
    )
    if snap is None:
        return JSONResponse({"ok": False, "error": "排队任务不存在"}, status_code=404)
    return JSONResponse({"ok": True, "ticket": snap}, headers={"Cache-Control": "no-store"})
