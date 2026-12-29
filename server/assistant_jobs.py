#!/usr/bin/env python3
"""Decoupled background run buffer for OpenCELST AI assistant replies.

Pure standard library + asyncio so unit tests run everywhere without FastAPI/httpx.
When a client disconnects (app backgrounded, tab switched, flaky mobile network),
the upstream LLM producer keeps running to completion and appends into the run's
character buffer. Clients re-attach via SSE or JSON polling from their last offset.
"""
from __future__ import annotations

import asyncio
import os
import re
import time
import uuid
from typing import Any, AsyncIterator, Callable, Optional

_TERMINAL_STATUSES = ("completed", "failed", "cancelled")
_SPLIT_TAG_RE = re.compile(r"\[\[\s*split\s*\]\]", re.IGNORECASE)


def strip_split_markers(text: str) -> str:
    """Remove ``[[split]]`` markers, normalizing adjacent blank lines."""
    if not text:
        return ""
    cleaned = _SPLIT_TAG_RE.sub("\n\n", text)
    cleaned = re.sub(r"\n{3,}", "\n\n", cleaned)
    return cleaned.strip()


def merge_consecutive_messages(
    raw_messages: list[dict[str, str]],
    *,
    max_chars: int = 4000,
    max_messages: int = 24,
) -> list[dict[str, str]]:
    """Strip ``[[split]]`` markers and merge consecutive same-role messages.

    Ensures multi-bubble assistant replies serialize cleanly as a single turn
    for upstream providers (Spark, Anthropic, Gemini, OpenAI-compatible).
    """
    merged: list[dict[str, str]] = []
    limit_msgs = max(1, int(max_messages))
    limit_chars = max(1, int(max_chars))

    for m in raw_messages:
        role = "assistant" if str(m.get("role") or "") == "assistant" else "user"
        text = strip_split_markers(str(m.get("content") or ""))
        if not text:
            continue
        if merged and merged[-1]["role"] == role:
            combined = f"{merged[-1]['content']}\n\n{text}"
            merged[-1]["content"] = combined[-limit_chars:] if len(combined) > limit_chars else combined
        else:
            merged.append({"role": role, "content": text[:limit_chars]})

    while merged and merged[0]["role"] != "user":
        merged.pop(0)

    if len(merged) > limit_msgs:
        merged = merged[-limit_msgs:]
        while merged and merged[0]["role"] != "user":
            merged.pop(0)

    return merged


class AssistantRun:
    """Single decoupled assistant generation run with append-only char buffer."""

    def __init__(
        self,
        *,
        run_id: str,
        user_id: str,
        request_id: str = "",
        max_chars: int = 65536,
    ) -> None:
        now = time.time()
        self.run_id = run_id
        self.user_id = user_id
        self.request_id = request_id
        self.status = "running"  # running | completed | failed | cancelled
        self.error: Optional[str] = None
        self.created_at = now
        self.updated_at = now
        self.task: Optional[asyncio.Task[None]] = None

        self._parts: list[str] = []
        self._joined: Optional[str] = ""
        self._total_chars = 0
        self._max_chars = max(1024, int(max_chars))
        self._waiters: set[asyncio.Event] = set()

    @property
    def is_terminal(self) -> bool:
        return self.status in _TERMINAL_STATUSES

    @property
    def total_chars(self) -> int:
        return self._total_chars

    def _wake_all(self) -> None:
        for ev in list(self._waiters):
            ev.set()

    def get_text(self) -> str:
        if self._joined is None:
            self._joined = "".join(self._parts)
            self._parts = [self._joined] if self._joined else []
        return self._joined

    def slice_from(self, offset: int) -> tuple[str, int]:
        clamped = max(0, min(int(offset), self._total_chars))
        if clamped >= self._total_chars:
            return "", self._total_chars
        return self.get_text()[clamped:], self._total_chars

    def append(self, piece: str) -> int:
        if not piece or self.is_terminal:
            return self._total_chars
        remaining = self._max_chars - self._total_chars
        if remaining <= 0:
            return self._total_chars
        chunk = piece if len(piece) <= remaining else piece[:remaining]
        self._parts.append(chunk)
        self._joined = None
        self._total_chars += len(chunk)
        self.updated_at = time.time()
        self._wake_all()
        return self._total_chars

    def complete(self) -> None:
        if self.is_terminal:
            return
        self.status = "completed"
        self.updated_at = time.time()
        self._wake_all()

    def fail(self, error: str) -> None:
        if self.is_terminal:
            return
        self.status = "failed"
        self.error = (error or "助手暂时不可用").strip()[:300]
        self.updated_at = time.time()
        self._wake_all()

    def cancel(self) -> bool:
        if self.is_terminal:
            return False
        self.status = "cancelled"
        self.updated_at = time.time()
        if self.task is not None and not self.task.done():
            self.task.cancel()
        self._wake_all()
        return True

    async def wait_next(
        self,
        offset: int,
        *,
        timeout: float = 15.0,
    ) -> tuple[str, int, str, Optional[str]]:
        clamped = max(0, min(int(offset), self._total_chars))
        if self._total_chars > clamped or self.is_terminal:
            delta, new_offset = self.slice_from(clamped)
            return delta, new_offset, self.status, self.error

        ev = asyncio.Event()
        self._waiters.add(ev)
        try:
            if self._total_chars > clamped or self.is_terminal:
                delta, new_offset = self.slice_from(clamped)
                return delta, new_offset, self.status, self.error
            try:
                await asyncio.wait_for(ev.wait(), timeout=timeout)
            except asyncio.TimeoutError:
                pass
            delta, new_offset = self.slice_from(clamped)
            return delta, new_offset, self.status, self.error
        finally:
            self._waiters.discard(ev)

    def snapshot(self, offset: int = 0) -> dict[str, Any]:
        delta, new_offset = self.slice_from(offset)
        return {
            "ok": True,
            "run_id": self.run_id,
            "status": self.status,
            "delta": delta,
            "offset": new_offset,
            "done": self.is_terminal,
            "cancelled": self.status == "cancelled",
            "error": self.error,
        }


class AssistantRunStore:
    """In-memory store of active and recent assistant runs with bounded capacity."""

    def __init__(
        self,
        *,
        max_runs: int = 64,
        max_per_user: int = 8,
        ttl_seconds: float = 1800.0,
        max_chars_per_run: int = 65536,
    ) -> None:
        self._runs: dict[str, AssistantRun] = {}
        self._req_index: dict[tuple[str, str], str] = {}
        self._max_runs = max(1, int(max_runs))
        self._max_per_user = max(1, int(max_per_user))
        self._ttl_seconds = max(1.0, float(ttl_seconds))
        self._max_chars_per_run = max(1024, int(max_chars_per_run))

    def _drop_run(self, run_id: str) -> None:
        run = self._runs.pop(run_id, None)
        if run is not None and run.request_id:
            key = (run.user_id, run.request_id)
            if self._req_index.get(key) == run_id:
                self._req_index.pop(key, None)

    def prune(self) -> None:
        now = time.time()
        expired = [
            rid
            for rid, run in self._runs.items()
            if run.is_terminal and (now - run.updated_at) > self._ttl_seconds
        ]
        for rid in expired:
            self._drop_run(rid)

        # Enforce per-user cap (evict oldest terminal runs first).
        by_user: dict[str, list[AssistantRun]] = {}
        for run in self._runs.values():
            by_user.setdefault(run.user_id, []).append(run)
        for uid, items in by_user.items():
            if len(items) <= self._max_per_user:
                continue
            items.sort(key=lambda r: (0 if r.is_terminal else 1, r.updated_at))
            excess = len(items) - self._max_per_user
            for run in items:
                if excess <= 0:
                    break
                if run.is_terminal:
                    self._drop_run(run.run_id)
                    excess -= 1

        # Enforce global cap (evict oldest terminal runs first).
        if len(self._runs) > self._max_runs:
            ordered = sorted(
                self._runs.values(),
                key=lambda r: (0 if r.is_terminal else 1, r.updated_at),
            )
            excess = len(self._runs) - self._max_runs
            for run in ordered:
                if excess <= 0:
                    break
                if run.is_terminal:
                    self._drop_run(run.run_id)
                    excess -= 1
            # If still above cap (all running), evict oldest regardless.
            if len(self._runs) > self._max_runs:
                for run in ordered:
                    if len(self._runs) <= self._max_runs:
                        break
                    if run.run_id in self._runs:
                        run.cancel()
                        self._drop_run(run.run_id)

        # Clean stale request index pointers.
        stale_keys = [k for k, rid in self._req_index.items() if rid not in self._runs]
        for k in stale_keys:
            self._req_index.pop(k, None)

    def get_by_request(self, user_id: str, request_id: str) -> Optional[AssistantRun]:
        req_id = (request_id or "").strip()
        if not req_id:
            return None
        self.prune()
        rid = self._req_index.get((str(user_id), req_id))
        if not rid:
            return None
        run = self._runs.get(rid)
        if run is None or run.user_id != str(user_id):
            return None
        return run

    def get(self, user_id: str, run_id: str) -> Optional[AssistantRun]:
        self.prune()
        run = self._runs.get(str(run_id or "").strip())
        if run is None or run.user_id != str(user_id):
            return None
        return run

    def cancel(self, user_id: str, run_id: str) -> bool:
        run = self.get(user_id, run_id)
        if run is None:
            return False
        return run.cancel()

    def start_or_get(
        self,
        user_id: str,
        producer_factory: Callable[[], AsyncIterator[str]],
        *,
        request_id: str = "",
        error_sanitizer: Optional[Callable[[Exception], str]] = None,
    ) -> tuple[AssistantRun, bool]:
        """Start a decoupled background LLM run, or re-attach to an existing one."""
        uid = str(user_id)
        req_id = (request_id or "").strip()
        existing = self.get_by_request(uid, req_id)
        if existing is not None:
            return existing, False

        self.prune()
        run_id = f"ar_{uuid.uuid4().hex[:20]}"
        run = AssistantRun(
            run_id=run_id,
            user_id=uid,
            request_id=req_id,
            max_chars=self._max_chars_per_run,
        )
        self._runs[run_id] = run
        if req_id:
            self._req_index[(uid, req_id)] = run_id

        async def _runner() -> None:
            try:
                async for piece in producer_factory():
                    if run.is_terminal:
                        return
                    if piece:
                        run.append(str(piece))
                run.complete()
            except asyncio.CancelledError:
                if not run.is_terminal:
                    run.status = "cancelled"
                    run.updated_at = time.time()
                    run._wake_all()
                raise
            except Exception as exc:  # noqa: BLE001
                if error_sanitizer is not None:
                    msg = error_sanitizer(exc)
                else:
                    msg = str(exc) or exc.__class__.__name__
                run.fail(msg)

        run.task = asyncio.create_task(_runner())
        return run, True


def _sse_json(payload: dict[str, Any]) -> str:
    import json

    return "data: " + json.dumps(payload, ensure_ascii=False) + "\n\n"


async def stream_run_sse(
    run: AssistantRun,
    request: Any,
    *,
    start_offset: int = 0,
    ping_interval: float = 15.0,
) -> AsyncIterator[str]:
    """Stream SSE events from ``run`` starting at ``start_offset``.

    Crucially, client disconnect stops *only* this HTTP subscriber generator
    and NEVER cancels ``run.task``.
    """
    offset = max(0, min(int(start_offset), run.total_chars))
    yield _sse_json({"run_id": run.run_id, "offset": offset})

    while True:
        if request is not None and await request.is_disconnected():
            return
        delta, new_offset, status, err = await run.wait_next(offset, timeout=ping_interval)
        if delta:
            offset = new_offset
            yield _sse_json({"delta": delta, "offset": offset})
            continue
        if status == "completed":
            yield _sse_json({"done": True, "offset": offset})
            return
        if status == "cancelled":
            yield _sse_json({"done": True, "cancelled": True, "offset": offset})
            return
        if status == "failed":
            yield _sse_json({"error": err or "助手回复中断，请重试", "offset": offset})
            return
        # Idle keepalive ping so proxies/mobile NAT keep the SSE connection warm.
        yield ": ping\n\n"


ASSISTANT_RUN_STORE = AssistantRunStore(
    max_runs=max(1, int(os.environ.get("ASSISTANT_MAX_RUNS", "16"))),
    max_per_user=max(1, int(os.environ.get("ASSISTANT_MAX_RUNS_PER_USER", "2"))),
    ttl_seconds=max(10.0, float(os.environ.get("ASSISTANT_RUN_TTL_SEC", "300"))),
    max_chars_per_run=max(1024, int(os.environ.get("ASSISTANT_MAX_CHARS_PER_RUN", "32768"))),
)
