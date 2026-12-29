"""Scheduled online scraped exam paper feed (08:00-18:00 CST, hourly 20-card rotation).

Maintains up to 20 pre-packaged .zip papers per hour slot under `server/data/online_feed/`.
Guarantees no video/asset/topic repeats within the same calendar day (UTC+8).
Videos are never downloaded or stored on the VPS; only streaming URLs & metadata are
embedded into `manifest.json`.
"""
from __future__ import annotations

import asyncio
import datetime as _dt
import json
import logging
import os
import threading
from pathlib import Path
from typing import Any, Callable, Optional

log = logging.getLogger("opencelst.online_feed")

SHANGHAI_TZ = _dt.timezone(_dt.timedelta(hours=8))
WORK_START_HOUR = 8
WORK_END_HOUR = 18  # exclusive: works 08:00..17:59 CST
MAX_CARDS_PER_SLOT = 20

SOURCE_LABELS: dict[str, str] = {
    "coverr": "Coverr",
    "vimeo": "Vimeo",
    "europeana": "Europeana",
    "pexels": "Pexels",
    "pixabay": "Pixabay",
    "wikimedia": "Wikimedia",
    "gradient_fallback": "AI 模拟卷",
}


def now_shanghai(now: Optional[_dt.datetime] = None) -> _dt.datetime:
    if now is None:
        return _dt.datetime.now(tz=_dt.timezone.utc).astimezone(SHANGHAI_TZ)
    if now.tzinfo is None:
        return now.replace(tzinfo=SHANGHAI_TZ)
    return now.astimezone(SHANGHAI_TZ)


def is_working_hour(now: Optional[_dt.datetime] = None) -> bool:
    cur = now_shanghai(now)
    return WORK_START_HOUR <= cur.hour < WORK_END_HOUR


def day_key_for(now: Optional[_dt.datetime] = None) -> str:
    return now_shanghai(now).strftime("%Y-%m-%d")


def hour_slot_for(now: Optional[_dt.datetime] = None) -> str:
    return now_shanghai(now).strftime("%Y-%m-%d-%H")


def next_rotation_iso(now: Optional[_dt.datetime] = None) -> str:
    cur = now_shanghai(now)
    if WORK_START_HOUR <= cur.hour < WORK_END_HOUR - 1:
        nxt = cur.replace(minute=0, second=0, microsecond=0) + _dt.timedelta(hours=1)
    else:
        base_day = cur.date() if cur.hour < WORK_START_HOUR else (cur.date() + _dt.timedelta(days=1))
        nxt = _dt.datetime(base_day.year, base_day.month, base_day.day, WORK_START_HOUR, 0, tzinfo=SHANGHAI_TZ)
    return nxt.isoformat()


class OnlineFeedManager:
    """Thread-safe JSON-backed state store & scheduler for online scraped papers."""

    def __init__(self, base_dir: Path, *, max_cards: int = MAX_CARDS_PER_SLOT) -> None:
        self.base_dir = Path(base_dir)
        self.zips_dir = self.base_dir / "zips"
        self.state_path = self.base_dir / "state.json"
        self.max_cards = max(1, min(20, int(max_cards)))
        self._lock = threading.RLock()
        self._task: Optional[asyncio.Task[None]] = None
        self._stop_event: Optional[asyncio.Event] = None
        self._cached_mtime_ns: int = -1
        self._cached_state: Optional[dict[str, Any]] = None
        self._ensure_dirs()

    def _ensure_dirs(self) -> None:
        self.base_dir.mkdir(parents=True, exist_ok=True)
        self.zips_dir.mkdir(parents=True, exist_ok=True)

    def _load_state_locked(self) -> dict[str, Any]:
        if not self.state_path.is_file():
            self._cached_mtime_ns = -1
            self._cached_state = None
            return {"day_key": "", "used_video_keys": [], "used_topics": [], "slots": {}}
        try:
            st = self.state_path.stat()
            if st.st_mtime_ns == self._cached_mtime_ns and self._cached_state is not None:
                return self._cached_state
            data = json.loads(self.state_path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                data.setdefault("day_key", "")
                data.setdefault("used_video_keys", [])
                data.setdefault("used_topics", [])
                data.setdefault("slots", {})
                self._cached_mtime_ns = st.st_mtime_ns
                self._cached_state = data
                return data
        except Exception:
            pass
        return self._cached_state or {"day_key": "", "used_video_keys": [], "used_topics": [], "slots": {}}

    def _save_state_locked(self, state: dict[str, Any]) -> None:
        self._ensure_dirs()
        tmp = self.state_path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, self.state_path)
        try:
            self._cached_mtime_ns = self.state_path.stat().st_mtime_ns
            self._cached_state = state
        except OSError:
            self._cached_mtime_ns = -1

    def _rollover_day_locked(self, state: dict[str, Any], cur_day: str) -> bool:
        if state.get("day_key") == cur_day:
            return False
        # Clean up stale previous-day ZIP files
        for p in list(self.zips_dir.glob("*.zip")):
            try:
                p.unlink(missing_ok=True)
            except OSError:
                pass
        state["day_key"] = cur_day
        state["used_video_keys"] = []
        state["used_topics"] = []
        state["slots"] = {}
        return True

    def _cleanup_old_slots_locked(self, state: dict[str, Any], keep_slots: set[str]) -> None:
        slots = state.get("slots") or {}
        keep_files: set[str] = set()
        for sk in list(slots.keys()):
            if sk in keep_slots:
                for item in slots[sk]:
                    fn = str(item.get("filename") or "").strip()
                    if fn:
                        keep_files.add(fn)
            else:
                slots.pop(sk, None)
        for zp in list(self.zips_dir.glob("*.zip")):
            if zp.name not in keep_files:
                try:
                    zp.unlink(missing_ok=True)
                except OSError:
                    pass

    def get_used_sets(self, now: Optional[_dt.datetime] = None) -> tuple[set[str], set[str]]:
        cur_day = day_key_for(now)
        with self._lock:
            state = self._load_state_locked()
            if state.get("day_key") != cur_day:
                return set(), set()
            return set(state.get("used_video_keys") or []), set(state.get("used_topics") or [])

    def record_entry(
        self,
        entry: dict[str, Any],
        *,
        slot: Optional[str] = None,
        video_keys: Optional[list[str]] = None,
        topic_key: str = "",
        now: Optional[_dt.datetime] = None,
    ) -> bool:
        """Record a packaged paper into the slot while enforcing same-day deduplication."""
        cur_day = day_key_for(now)
        cur_slot = slot or hour_slot_for(now)
        norm_vkeys = [str(k).strip().lower() for k in (video_keys or []) if str(k).strip()]
        norm_topic = str(topic_key or entry.get("topic") or "").strip().lower()
        with self._lock:
            state = self._load_state_locked()
            self._rollover_day_locked(state, cur_day)
            used_v = set(str(k).lower() for k in (state.get("used_video_keys") or []))
            used_t = set(str(t).lower() for t in (state.get("used_topics") or []))
            if any(k in used_v for k in norm_vkeys):
                return False
            if norm_topic and norm_topic in used_t:
                return False
            slots: dict[str, list[dict[str, Any]]] = state.setdefault("slots", {})
            bucket = slots.setdefault(cur_slot, [])
            if len(bucket) >= self.max_cards:
                return False
            if any(str(x.get("id")) == str(entry.get("id")) for x in bucket):
                return False
            bucket.append(entry)
            used_v.update(norm_vkeys)
            if norm_topic:
                used_t.add(norm_topic)
            state["used_video_keys"] = sorted(used_v)
            state["used_topics"] = sorted(used_t)
            # Keep active + latest 2 slots on disk
            sorted_slots = sorted(slots.keys())
            keep = set(sorted_slots[-2:]) | {cur_slot}
            self._cleanup_old_slots_locked(state, keep)
            self._save_state_locked(state)
            return True

    def slot_count(self, slot: Optional[str] = None, now: Optional[_dt.datetime] = None) -> int:
        cur_day = day_key_for(now)
        cur_slot = slot or hour_slot_for(now)
        with self._lock:
            state = self._load_state_locked()
            if state.get("day_key") != cur_day:
                return 0
            return len((state.get("slots") or {}).get(cur_slot) or [])

    def get_public_feed(self, now: Optional[_dt.datetime] = None) -> dict[str, Any]:
        cur = now_shanghai(now)
        cur_day = day_key_for(cur)
        cur_slot = hour_slot_for(cur)
        with self._lock:
            state = self._load_state_locked()
            slots: dict[str, list[dict[str, Any]]] = state.get("slots") or {}
            items: list[dict[str, Any]] = []
            active_slot = cur_slot
            if state.get("day_key") == cur_day and slots:
                if slots.get(cur_slot):
                    items = list(slots[cur_slot])[: self.max_cards]
                    active_slot = cur_slot
                else:
                    # Fall back to the most recent populated slot of the same day while the new hour fills
                    for sk in sorted(slots.keys(), reverse=True):
                        if slots[sk]:
                            items = list(slots[sk])[: self.max_cards]
                            active_slot = sk
                            break
            elif slots:
                # Outside day rollover before 08:00, return empty or most recent available
                for sk in sorted(slots.keys(), reverse=True):
                    if slots[sk]:
                        items = list(slots[sk])[: self.max_cards]
                        active_slot = sk
                        break
        return {
            "ok": True,
            "hour_slot": active_slot,
            "next_rotation_at": next_rotation_iso(cur),
            "working_hours": f"{WORK_START_HOUR:02d}:00-{WORK_END_HOUR:02d}:00",
            "working_now": is_working_hour(cur),
            "max_cards": self.max_cards,
            "items": [
                {
                    **it,
                    "createdAt": str(it.get("createdAt") or cur_day),
                }
                for it in items[: self.max_cards]
                if isinstance(it, dict)
            ],
        }

    def start_background_loop(
        self,
        builder_coro: Callable[[str, set[str], set[str]], Any],
        *,
        poll_interval_sec: float = 90.0,
    ) -> None:
        if os.environ.get("ONLINE_FEED_ENABLED", "1").strip().lower() in ("0", "false", "no", "off"):
            return
        if self._task is not None and not self._task.done():
            return
        self._stop_event = asyncio.Event()

        async def _runner() -> None:
            stop = self._stop_event
            assert stop is not None
            await asyncio.sleep(5.0)
            while not stop.is_set():
                try:
                    cur = now_shanghai()
                    if is_working_hour(cur):
                        slot = hour_slot_for(cur)
                        if self.slot_count(slot, cur) < self.max_cards:
                            used_v, used_t = self.get_used_sets(cur)
                            built = await builder_coro(slot, used_v, used_t)
                            if isinstance(built, dict) and built.get("entry"):
                                self.record_entry(
                                    built["entry"],
                                    slot=slot,
                                    video_keys=built.get("video_keys") or [],
                                    topic_key=str(built.get("topic_key") or ""),
                                    now=cur,
                                )
                                # Pace gently on 1C1G VPS
                                await asyncio.wait_for(stop.wait(), timeout=20.0)
                                continue
                except asyncio.TimeoutError:
                    continue
                except asyncio.CancelledError:
                    break
                except Exception as exc:  # noqa: BLE001
                    log.warning("online_feed background tick failed: %s", exc)
                try:
                    await asyncio.wait_for(stop.wait(), timeout=poll_interval_sec)
                except asyncio.TimeoutError:
                    continue

        self._task = asyncio.create_task(_runner())

    async def stop_background_loop(self) -> None:
        if self._stop_event is not None:
            self._stop_event.set()
        if self._task is not None:
            self._task.cancel()
            try:
                await self._task
            except (asyncio.CancelledError, Exception):
                pass
            self._task = None
