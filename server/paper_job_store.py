#!/usr/bin/env python3
"""In-memory job tracker for transparent AI paper generation progress.

Pure standard library (zero external dependencies) so it can be unit tested
anywhere and keeps memory bounded on 1C1G VPS instances.
"""
from __future__ import annotations

import json
import os
import re
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Optional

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

PAPER_JOB_STEPS: tuple[tuple[str, str, int], ...] = (
    ("video_clips", "抓取 Part A 视频素材", 15),
    ("llm_script", "AI 命制全卷剧本", 35),
    ("contract_check", "校验真题结构与词数", 10),
    ("tts_packaging", "合成 Part B/C 考试配音", 20),
    ("part_a_audio", "合成 Part A 朗读与字幕时间轴", 15),
    ("zip_verify", "封装校验标准 .zip 题包", 5),
)

SECTION_JOB_STEPS: dict[str, tuple[tuple[str, str, int], ...]] = {
    "full": PAPER_JOB_STEPS,
    "part_a": (
        ("video_clips", "抓取 Part A 高清视频片段", 25),
        ("llm_script", "AI 命制 Part A 朗读短文", 25),
        ("contract_check", "校验短文结构与词数", 10),
        ("part_a_audio", "合成 Part A 朗读与字幕时间轴", 35),
        ("zip_verify", "封装校验标准 .zip 题包", 5),
    ),
    "part_b": (
        ("llm_script", "AI 命制 Part B 角色扮演", 35),
        ("contract_check", "校验对话与问答结构", 10),
        ("tts_packaging", "合成 Part B 全部考试配音", 50),
        ("zip_verify", "封装校验标准 .zip 题包", 5),
    ),
    "part_c": (
        ("llm_script", "AI 命制 Part C 故事复述", 40),
        ("contract_check", "校验故事结构与词数", 10),
        ("tts_packaging", "合成 Part C 故事配音", 45),
        ("zip_verify", "封装校验标准 .zip 题包", 5),
    ),
}

_TERMINAL_STATUSES = ("succeeded", "failed", "cancelled")

_SECRET_PATTERNS = (
    (re.compile(r"Bearer\s+\S+", re.IGNORECASE), "Bearer ***"),
    (re.compile(r"\bAIza[0-9A-Za-z\-_]{10,}"), "***"),
    (re.compile(r"\bak-[0-9A-Za-z\-_]{8,}"), "***"),
    (re.compile(r"\bcoa_[0-9A-Za-z\-_]{8,}"), "***"),
    (re.compile(r"\bsk-[0-9A-Za-z\-_]{8,}"), "***"),
    (
        re.compile(
            r"([?&](?:key|api_key|token|access_token)=)[^&\s\"']+",
            re.IGNORECASE,
        ),
        r"\1***",
    ),
)


def sanitize_error_text(text: Any, max_len: int = 800) -> str:
    msg = str(text or "").strip()
    if not msg:
        return "未知错误"
    rs = _get_rust()
    if rs is not None and hasattr(rs, "sanitize_error_text"):
        return str(rs.sanitize_error_text(msg, [], int(max_len), False))
    for pattern, repl in _SECRET_PATTERNS:
        msg = pattern.sub(repl, msg)
    if len(msg) > max_len:
        msg = msg[: max_len - 3] + "..."
    return msg


def _step_defs_for_section(section: str) -> tuple[tuple[str, str, int], ...]:
    return SECTION_JOB_STEPS.get(section, PAPER_JOB_STEPS)


def _compute_progress(
    steps: list[dict[str, Any]],
    status: str,
    prev: int,
    section: str = "full",
) -> int:
    rs = _get_rust()
    if rs is not None and hasattr(rs, "compute_job_progress"):
        step_tuples = [
            (str(s["key"]), str(s["status"]), float(s.get("progress", 0.0)))
            for s in steps
        ]
        return int(rs.compute_job_progress(step_tuples, str(status), int(prev), str(section)))
    if status == "succeeded":
        return 100
    defs = _step_defs_for_section(section)
    weight_map = {key: weight for key, _, weight in defs}
    total_weight = sum(weight_map.values()) or 100
    score = 0.0
    for step in steps:
        weight = weight_map.get(step["key"], 0)
        st = step["status"]
        if st == "done":
            score += weight
        elif st == "running":
            frac = max(0.0, min(0.99, float(step.get("progress", 0.0))))
            score += weight * frac
    pct = int(round(score * 100.0 / total_weight))
    if status in ("queued", "running"):
        pct = max(0, min(99, pct))
    return max(prev, pct)


def _rec_step_index(rec: dict[str, Any], step_key: str) -> Optional[int]:
    for idx, step in enumerate(rec["steps"]):
        if step["key"] == step_key:
            return idx
    return None


class PaperJobStore:
    """Thread-safe bounded job store with TTL eviction and monotonic progress."""

    def __init__(
        self,
        max_jobs: int = 128,
        ttl_seconds: float = 86400.0,
        persist_path: Optional[Path] = None,
    ) -> None:
        self._lock = threading.Lock()
        self._jobs: dict[str, dict[str, Any]] = {}
        self._cancelled_paper_ids: dict[str, float] = {}
        self._queue_seq = 0
        self._max_jobs = max(1, int(max_jobs))
        self._ttl_seconds = max(1.0, float(ttl_seconds))
        self._cancelled_paper_ttl_seconds = 300.0
        self._max_cancelled_paper_ids = 128
        self._persist_path: Optional[Path] = Path(persist_path) if persist_path else None
        if self._persist_path is not None:
            self._load_persisted_locked()

    def _load_persisted_locked(self) -> None:
        p = self._persist_path
        if p is None or not p.is_file():
            return
        try:
            raw = json.loads(p.read_text(encoding="utf-8"))
            if isinstance(raw, list):
                now = time.time()
                for item in raw:
                    if not isinstance(item, dict) or not item.get("job_id"):
                        continue
                    # Any in-flight job from before a server restart cannot resume execution
                    if item.get("status") in ("queued", "running"):
                        item["status"] = "failed"
                        item["error"] = "服务重启导致任务中断，请重试"
                        item["message"] = item["error"]
                    self._jobs[str(item["job_id"])] = item
                self._prune_locked(now)
        except Exception:
            pass

    def _persist_locked(self) -> None:
        p = self._persist_path
        if p is None:
            return
        try:
            p.parent.mkdir(parents=True, exist_ok=True)
            tmp = p.with_suffix(".json.tmp")
            payload = list(self._jobs.values())
            tmp.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
            os.replace(tmp, p)
        except Exception:
            pass

    def prune(self) -> None:
        now = time.time()
        with self._lock:
            self._prune_locked(now)
            self._prune_cancelled_paper_ids_locked(now)

    def _prune_cancelled_paper_ids_locked(self, now: float) -> None:
        expired = [
            pid
            for pid, ts in self._cancelled_paper_ids.items()
            if (now - ts) > self._cancelled_paper_ttl_seconds
        ]
        for pid in expired:
            self._cancelled_paper_ids.pop(pid, None)

        if len(self._cancelled_paper_ids) > self._max_cancelled_paper_ids:
            ordered = sorted(
                self._cancelled_paper_ids.items(),
                key=lambda item: item[1],
            )
            excess = len(self._cancelled_paper_ids) - self._max_cancelled_paper_ids
            for pid, _ in ordered[:excess]:
                self._cancelled_paper_ids.pop(pid, None)

    def _prune_locked(self, now: float) -> None:
        expired = [
            jid
            for jid, rec in self._jobs.items()
            if rec["status"] in _TERMINAL_STATUSES
            and (now - rec["updated_at"]) > self._ttl_seconds
        ]
        for jid in expired:
            self._jobs.pop(jid, None)

        if len(self._jobs) > self._max_jobs:
            ordered = sorted(
                self._jobs.items(),
                key=lambda item: (
                    0 if item[1]["status"] in _TERMINAL_STATUSES else 1,
                    item[1]["updated_at"],
                ),
            )
            excess = len(self._jobs) - self._max_jobs
            for jid, _ in ordered[:excess]:
                self._jobs.pop(jid, None)

    def create_job(
        self,
        *,
        paper_id: str,
        difficulty: str,
        topic: str,
        client_id: str = "",
        section: str = "full",
        user_id: str = "",
    ) -> dict[str, Any]:
        now = time.time()
        job_id = uuid.uuid4().hex
        norm_section = section if section in SECTION_JOB_STEPS else "full"
        defs = _step_defs_for_section(norm_section)
        steps = [
            {
                "key": key,
                "label": label,
                "status": "pending",
                "detail": "",
                "progress": 0.0,
            }
            for key, label, _ in defs
        ]
        rec: dict[str, Any] = {
            "job_id": job_id,
            "paper_id": paper_id,
            "section": norm_section,
            "user_id": (user_id or "").strip(),
            "client_id": (client_id or "").strip(),
            "difficulty": difficulty,
            "topic": topic,
            "status": "queued",
            "progress": 0,
            "current_step": defs[0][0],
            "message": "排队等待中，即将开始出卷...",
            "steps": steps,
            "error": None,
            "acknowledged": False,
            "headers": {},
            "zip_path": None,
            "created_at": now,
            "updated_at": now,
            "last_seen_at": now,
        }
        with self._lock:
            self._queue_seq += 1
            rec["queue_seq"] = self._queue_seq
            self._jobs[job_id] = rec
            self._prune_locked(now)
            self._persist_locked()
            return self._snapshot_locked(rec, now)

    def start_step(self, job_id: str, step_key: str, detail: str = "") -> None:
        now = time.time()
        with self._lock:
            rec = self._jobs.get(job_id)
            if rec is None or rec["status"] in _TERMINAL_STATUSES:
                return
            idx = _rec_step_index(rec, step_key)
            if idx is None:
                return
            for i, step in enumerate(rec["steps"]):
                if i < idx and step["status"] in ("pending", "running"):
                    step["status"] = "done"
                    step["progress"] = 1.0
                elif i == idx:
                    step["status"] = "running"
                    step["progress"] = max(float(step.get("progress", 0.0)), 0.05)
                    if detail:
                        step["detail"] = detail
            rec["status"] = "running"
            rec["current_step"] = step_key
            rec["message"] = detail or rec["steps"][idx]["label"]
            rec["progress"] = _compute_progress(
                rec["steps"], rec["status"], rec["progress"], rec.get("section", "full")
            )
            rec["updated_at"] = now

    def update_step_progress(
        self,
        job_id: str,
        step_key: str,
        fraction: float,
        detail: str = "",
    ) -> None:
        now = time.time()
        clamped_frac = max(0.0, min(0.99, float(fraction)))
        with self._lock:
            rec = self._jobs.get(job_id)
            if rec is None or rec["status"] in _TERMINAL_STATUSES:
                return
            idx = _rec_step_index(rec, step_key)
            if idx is None:
                return
            for i, step in enumerate(rec["steps"]):
                if i < idx and step["status"] in ("pending", "running"):
                    step["status"] = "done"
                    step["progress"] = 1.0
                elif i == idx:
                    step["status"] = "running"
                    step["progress"] = max(float(step.get("progress", 0.0)), clamped_frac)
                    if detail:
                        step["detail"] = detail
            rec["status"] = "running"
            rec["current_step"] = step_key
            if detail:
                rec["message"] = detail
            rec["progress"] = _compute_progress(
                rec["steps"], rec["status"], rec["progress"], rec.get("section", "full")
            )
            rec["updated_at"] = now

    def complete_step(self, job_id: str, step_key: str, detail: str = "") -> None:
        now = time.time()
        with self._lock:
            rec = self._jobs.get(job_id)
            if rec is None or rec["status"] in _TERMINAL_STATUSES:
                return
            idx = _rec_step_index(rec, step_key)
            if idx is None:
                return
            for i, step in enumerate(rec["steps"]):
                if i <= idx and step["status"] in ("pending", "running"):
                    step["status"] = "done"
                    step["progress"] = 1.0
                    if i == idx and detail:
                        step["detail"] = detail
                elif i == idx and detail:
                    step["detail"] = detail
            rec["status"] = "running"
            rec["current_step"] = step_key
            rec["message"] = detail or f"已完成：{rec['steps'][idx]['label']}"
            rec["progress"] = _compute_progress(
                rec["steps"], rec["status"], rec["progress"], rec.get("section", "full")
            )
            rec["updated_at"] = now

    def touch_job(self, job_id: str) -> None:
        now = time.time()
        with self._lock:
            rec = self._jobs.get(job_id)
            if rec is not None:
                rec["last_seen_at"] = now

    def active_job_ids_for_client(self, client_id: str) -> list[str]:
        target = (client_id or "").strip()
        if not target:
            return []
        with self._lock:
            return [
                jid
                for jid, rec in self._jobs.items()
                if rec.get("client_id") == target
                and rec["status"] in ("queued", "running")
            ]

    def count_active_jobs(self) -> int:
        with self._lock:
            return sum(
                1
                for rec in self._jobs.values()
                if rec["status"] in ("queued", "running")
            )

    def find_stale_active_job_ids(self, stale_seconds: float) -> list[str]:
        now = time.time()
        threshold = max(1.0, float(stale_seconds))
        with self._lock:
            return [
                jid
                for jid, rec in self._jobs.items()
                if rec["status"] in ("queued", "running")
                and (now - float(rec.get("last_seen_at", rec["created_at"]))) > threshold
            ]

    def mark_succeeded(
        self,
        job_id: str,
        *,
        zip_path: Path | str,
        headers: Optional[dict[str, str]] = None,
    ) -> None:
        now = time.time()
        with self._lock:
            rec = self._jobs.get(job_id)
            if rec is None or rec["status"] == "cancelled":
                return
            for step in rec["steps"]:
                step["status"] = "done"
                step["progress"] = 1.0
            rec["status"] = "succeeded"
            rec["progress"] = 100
            rec["current_step"] = rec["steps"][-1]["key"]
            rec["message"] = "模拟卷已生成并校验完成"
            rec["error"] = None
            rec["zip_path"] = str(zip_path)
            rec["headers"] = dict(headers or {})
            rec["updated_at"] = now
            self._persist_locked()

    def mark_failed(
        self,
        job_id: str,
        error: Any,
        *,
        step_key: Optional[str] = None,
    ) -> None:
        now = time.time()
        clean = sanitize_error_text(error)
        with self._lock:
            rec = self._jobs.get(job_id)
            if rec is None or rec["status"] == "cancelled":
                return
            idx = _rec_step_index(rec, step_key) if step_key else None
            if idx is None:
                idx = _rec_step_index(rec, rec["current_step"])
            if idx is None:
                idx = 0
            target_key = rec["steps"][idx]["key"]
            rec["steps"][idx]["status"] = "failed"
            rec["steps"][idx]["detail"] = clean
            rec["status"] = "failed"
            rec["current_step"] = target_key
            rec["message"] = clean
            rec["error"] = clean
            rec["updated_at"] = now
            self._persist_locked()

    def is_cancelled(self, job_id: str) -> bool:
        with self._lock:
            rec = self._jobs.get(job_id)
            return rec is not None and rec["status"] == "cancelled"

    def active_jobs_for_user(self, user_id: str) -> list[dict[str, Any]]:
        uid = (user_id or "").strip()
        if not uid:
            return []
        now = time.time()
        with self._lock:
            self._prune_locked(now)
            out = [
                self._snapshot_locked(rec, now)
                for rec in self._jobs.values()
                if rec.get("user_id") == uid and rec["status"] not in _TERMINAL_STATUSES
            ]
            out.sort(key=lambda j: j["created_at"], reverse=True)
            return out

    def find_job_by_paper_id(self, paper_id: str) -> Optional[dict[str, Any]]:
        target = (paper_id or "").strip()
        if not target:
            return None
        now = time.time()
        with self._lock:
            self._prune_locked(now)
            matches = [
                rec for rec in self._jobs.values() if rec.get("paper_id") == target
            ]
            if not matches:
                return None
            latest = max(matches, key=lambda rec: rec["created_at"])
            return self._snapshot_locked(latest, now)

    def record_cancelled_paper_id(self, paper_id: str) -> None:
        target = (paper_id or "").strip()
        if not target:
            return
        now = time.time()
        with self._lock:
            self._cancelled_paper_ids[target] = now
            self._prune_cancelled_paper_ids_locked(now)

    def consume_cancelled_paper_id(self, paper_id: str) -> bool:
        target = (paper_id or "").strip()
        if not target:
            return False
        now = time.time()
        with self._lock:
            self._prune_cancelled_paper_ids_locked(now)
            return self._cancelled_paper_ids.pop(target, None) is not None

    def ack_job(self, job_id: str) -> Optional[dict[str, Any]]:
        now = time.time()
        with self._lock:
            rec = self._jobs.get(job_id)
            if rec is None:
                return None
            rec["acknowledged"] = True
            rec["updated_at"] = now
            self._persist_locked()
            return self._snapshot_locked(rec, now)

    def mark_cancelled(
        self,
        job_id: str,
        reason: str = "用户已取消出卷",
    ) -> Optional[dict[str, Any]]:
        now = time.time()
        clean = sanitize_error_text(reason)
        with self._lock:
            rec = self._jobs.get(job_id)
            if rec is None:
                return None
            if rec["status"] in ("succeeded", "failed"):
                return self._snapshot_locked(rec, now)
            if rec["status"] != "cancelled":
                rec["status"] = "cancelled"
                rec["message"] = clean
                rec["error"] = clean
                rec["zip_path"] = None
                rec["updated_at"] = now
                self._persist_locked()
            return self._snapshot_locked(rec, now)

    def list_jobs_for_user(self, user_id: str, *, limit: int = 20) -> list[dict[str, Any]]:
        uid = (user_id or "").strip()
        if not uid:
            return []
        now = time.time()
        with self._lock:
            self._prune_locked(now)
            matched = [
                rec for rec in self._jobs.values()
                if str(rec.get("user_id") or "") == uid
            ]
            matched.sort(key=lambda r: float(r.get("updated_at") or r.get("created_at") or 0.0), reverse=True)
            return [self._snapshot_locked(r, now) for r in matched[: max(1, int(limit))]]

    def get_job(self, job_id: str) -> Optional[dict[str, Any]]:
        now = time.time()
        with self._lock:
            self._prune_locked(now)
            rec = self._jobs.get(job_id)
            if rec is None:
                return None
            return self._snapshot_locked(rec, now)

    def get_download_info(self, job_id: str) -> Optional[tuple[Path, dict[str, str]]]:
        now = time.time()
        with self._lock:
            self._prune_locked(now)
            rec = self._jobs.get(job_id)
            if rec is None or rec["status"] != "succeeded" or not rec["zip_path"]:
                return None
            return Path(rec["zip_path"]), dict(rec["headers"])

    def _queue_metrics_locked(self, target_job_id: str) -> tuple[int, int, int]:
        """Return (ahead_count, queue_position, queue_total) across the single unified queue."""
        active = [
            rec
            for rec in self._jobs.values()
            if rec.get("status") in ("running", "queued")
        ]
        if not active:
            return (0, 0, 0)
        active.sort(
            key=lambda r: (
                0 if r.get("status") == "running" else 1,
                int(r.get("queue_seq") or 0),
                float(r.get("created_at") or 0.0),
                str(r.get("job_id") or ""),
            )
        )
        queue_total = len(active)
        for idx, item in enumerate(active):
            if item.get("job_id") == target_job_id:
                if item.get("status") == "running":
                    return (0, 0, queue_total)
                return (idx, idx + 1, queue_total)
        return (0, 0, 0)

    def _snapshot_locked(self, rec: dict[str, Any], now: float) -> dict[str, Any]:
        status = str(rec["status"])
        ahead_count, queue_position, queue_total = self._queue_metrics_locked(str(rec["job_id"]))
        is_queued = status == "queued"
        message = str(rec["message"])
        if is_queued:
            if ahead_count > 0:
                message = f"排队等待中，前方还有 {ahead_count} 人（整卷与专项共享队列）"
            else:
                message = "排队等待中，即将开始出卷..."
        return {
            "job_id": rec["job_id"],
            "paper_id": rec["paper_id"],
            "section": rec.get("section", "full"),
            "user_id": rec.get("user_id", ""),
            "difficulty": rec["difficulty"],
            "topic": rec["topic"],
            "status": status,
            "queued": is_queued,
            "ahead_count": ahead_count,
            "queue_position": queue_position,
            "queue_total": queue_total,
            "progress": int(rec["progress"]),
            "current_step": rec["current_step"],
            "message": message,
            "created_at": int(rec.get("created_at") or now),
            "updated_at": int(rec.get("updated_at") or now),
            "elapsed_sec": max(0, int(round(now - rec["created_at"]))),
            "steps": [
                {
                    "key": s["key"],
                    "label": s["label"],
                    "status": s["status"],
                    "detail": s["detail"],
                    "progress": round(float(s.get("progress", 0.0)), 3),
                }
                for s in rec["steps"]
            ],
            "error": rec["error"],
            "acknowledged": bool(rec.get("acknowledged", False)),
            "headers": dict(rec["headers"]),
            "download_ready": status == "succeeded" and bool(rec["zip_path"]),
            "download_url": (
                f"/papers/{rec['paper_id']}.zip"
                if (status == "succeeded" and bool(rec["zip_path"]))
                else None
            ),
        }
