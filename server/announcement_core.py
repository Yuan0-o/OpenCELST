"""OpenCELST 服务器公告核心模块（纯标准库，无 FastAPI 依赖）。

设计要点：
- 支持标题、内容、开关（enabled）、可选起止时间（starts_at / ends_at）动态更新，
  无需重启后端进程，每次读取都会直接从文件（或环境变量 ANNOUNCEMENT_JSON）获取最新配置。
- 使用 `ack_key = f"{id}:{sha256(title\\ncontent)[:12]}"` 作为客户端确认去重键：
  - 同一公告仅延长/缩短时间或临时关开（标题、内容、id 均未变）→ ack_key 不变，已确认用户不再弹窗；
  - 修改标题或内容（无论通过管理 API、CLI 还是直接编辑 JSON 文件）→ ack_key 变化，所有用户重新弹窗；
  - 显式传入新的 id 或 republish=True → ack_key 变化，所有用户重新弹窗。
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import os
import secrets
import tempfile
import threading
from pathlib import Path
from typing import Any, Optional

SHANGHAI_TZ = dt.timezone(dt.timedelta(hours=8))
MAX_TITLE_LEN = 120
MAX_CONTENT_LEN = 4000
DEFAULT_ANNOUNCEMENT_PATH = Path(__file__).resolve().parent / "data" / "announcement.json"

_UNSET: Any = object()


def _normalize_now(now: Optional[dt.datetime]) -> dt.datetime:
    if now is None:
        return dt.datetime.now(dt.timezone.utc)
    if now.tzinfo is None:
        return now.replace(tzinfo=SHANGHAI_TZ).astimezone(dt.timezone.utc)
    return now.astimezone(dt.timezone.utc)


def parse_timestamp(value: Any) -> Optional[dt.datetime]:
    """解析时间字段（支持 None、空串、Unix 秒级时间戳或 ISO-8601 字符串）。

    无时区信息的字符串按北京时间（UTC+8）解释。返回带 UTC 时区的 datetime。
    """
    if value is None:
        return None
    if isinstance(value, bool):
        raise ValueError("时间格式无效")
    if isinstance(value, (int, float)):
        try:
            return dt.datetime.fromtimestamp(float(value), tz=dt.timezone.utc)
        except (OverflowError, OSError, ValueError) as exc:
            raise ValueError("时间戳超出有效范围") from exc
    if isinstance(value, str):
        raw = value.strip()
        if not raw:
            return None
        normalized = raw
        if normalized.endswith(("Z", "z")):
            normalized = normalized[:-1] + "+00:00"
        try:
            parsed = dt.datetime.fromisoformat(normalized)
        except ValueError as exc:
            raise ValueError(f"时间格式无效：{raw}（请使用 ISO-8601，如 2026-12-29T12:00:00+08:00）") from exc
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=SHANGHAI_TZ)
        return parsed.astimezone(dt.timezone.utc)
    raise ValueError("时间格式无效")


def format_shanghai_iso(dt_val: Optional[dt.datetime]) -> Optional[str]:
    if dt_val is None:
        return None
    return _normalize_now(dt_val).astimezone(SHANGHAI_TZ).isoformat(timespec="seconds")


def compute_ack_key(ann_id: str, title: str, content: str) -> str:
    payload = f"{title.strip()}\n{content.strip()}".encode("utf-8")
    digest = hashlib.sha256(payload).hexdigest()[:12]
    clean_id = ann_id.strip()
    return f"{clean_id}:{digest}" if clean_id else digest


def _default_record() -> dict[str, Any]:
    return {
        "id": "",
        "title": "",
        "content": "",
        "enabled": False,
        "starts_at": None,
        "ends_at": None,
        "updated_at": None,
    }


def _safe_normalize_timestamp_str(value: Any) -> Optional[str]:
    try:
        parsed = parse_timestamp(value)
    except ValueError:
        return None
    return format_shanghai_iso(parsed)


def _normalize_record(raw: Any) -> dict[str, Any]:
    base = _default_record()
    if not isinstance(raw, dict):
        base["ack_key"] = ""
        return base
    ann_id = str(raw.get("id") or "").strip()
    title = str(raw.get("title") or "").strip()
    content = str(raw.get("content") or "").strip()
    enabled = bool(raw.get("enabled", False))
    starts_at = _safe_normalize_timestamp_str(raw.get("starts_at"))
    ends_at = _safe_normalize_timestamp_str(raw.get("ends_at"))
    updated_at = _safe_normalize_timestamp_str(raw.get("updated_at"))
    ack_key = compute_ack_key(ann_id, title, content) if (title or content) else ""
    return {
        "id": ann_id,
        "ack_key": ack_key,
        "title": title,
        "content": content,
        "enabled": enabled,
        "starts_at": starts_at,
        "ends_at": ends_at,
        "updated_at": updated_at,
    }


def is_record_active(record: dict[str, Any], now: Optional[dt.datetime] = None) -> bool:
    if not isinstance(record, dict) or not bool(record.get("enabled", False)):
        return False
    title = str(record.get("title") or "").strip()
    content = str(record.get("content") or "").strip()
    if not title and not content:
        return False
    now_utc = _normalize_now(now)
    raw_start = record.get("starts_at")
    if raw_start not in (None, ""):
        try:
            starts_dt = parse_timestamp(raw_start)
        except ValueError:
            return False
        if starts_dt is not None and now_utc < starts_dt:
            return False
    raw_end = record.get("ends_at")
    if raw_end not in (None, ""):
        try:
            ends_dt = parse_timestamp(raw_end)
        except ValueError:
            return False
        if ends_dt is not None and now_utc > ends_dt:
            return False
    return True


def _atomic_write_json(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(data, ensure_ascii=False, indent=2) + "\n"
    fd, tmp_name = tempfile.mkstemp(prefix=".announcement.", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_name, path)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


class AnnouncementStore:
    def __init__(self, path: Optional[Path] = None) -> None:
        if path is not None:
            self.path = Path(path)
        else:
            env_path = os.environ.get("ANNOUNCEMENT_FILE", "").strip()
            self.path = Path(env_path) if env_path else DEFAULT_ANNOUNCEMENT_PATH
        self._lock = threading.Lock()

    def get_raw(self) -> dict[str, Any]:
        env_raw = os.environ.get("ANNOUNCEMENT_JSON", "").strip()
        if env_raw:
            try:
                parsed = json.loads(env_raw)
                if isinstance(parsed, dict):
                    return _normalize_record(parsed)
            except ValueError:
                pass
        with self._lock:
            if not self.path.is_file():
                return _normalize_record(_default_record())
            try:
                data = json.loads(self.path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                return _normalize_record(_default_record())
            return _normalize_record(data)

    def is_active(self, record: dict[str, Any], now: Optional[dt.datetime] = None) -> bool:
        return is_record_active(record, now=now)

    def get_active(self, now: Optional[dt.datetime] = None) -> Optional[dict[str, Any]]:
        rec = self.get_raw()
        if not self.is_active(rec, now=now):
            return None
        ack_key = rec["ack_key"] or compute_ack_key(rec["id"], rec["title"], rec["content"])
        ann_id = rec["id"] or ack_key
        return {
            "id": ann_id,
            "ack_key": ack_key,
            "title": rec["title"],
            "content": rec["content"],
            "enabled": True,
            "starts_at": rec["starts_at"],
            "ends_at": rec["ends_at"],
            "updated_at": rec["updated_at"],
        }

    def update(
        self,
        *,
        title: Any = _UNSET,
        content: Any = _UNSET,
        enabled: Any = _UNSET,
        starts_at: Any = _UNSET,
        ends_at: Any = _UNSET,
        ann_id: Any = _UNSET,
        republish: bool = False,
        now: Optional[dt.datetime] = None,
    ) -> dict[str, Any]:
        now_utc = _normalize_now(now)
        now_cst = now_utc.astimezone(SHANGHAI_TZ)

        with self._lock:
            current = _default_record()
            if self.path.is_file():
                try:
                    loaded = json.loads(self.path.read_text(encoding="utf-8"))
                    if isinstance(loaded, dict):
                        current.update(_normalize_record(loaded))
                except (OSError, ValueError):
                    pass

            prev_id = str(current.get("id") or "").strip()
            prev_title = str(current.get("title") or "").strip()
            prev_content = str(current.get("content") or "").strip()

            new_title = prev_title if title is _UNSET else str("" if title is None else title).strip()
            new_content = prev_content if content is _UNSET else str("" if content is None else content).strip()
            new_enabled = bool(current.get("enabled", False)) if enabled is _UNSET else bool(enabled)

            if len(new_title) > MAX_TITLE_LEN:
                raise ValueError(f"公告标题不能超过 {MAX_TITLE_LEN} 个字符")
            if len(new_content) > MAX_CONTENT_LEN:
                raise ValueError(f"公告内容不能超过 {MAX_CONTENT_LEN} 个字符")

            if starts_at is _UNSET:
                starts_dt = parse_timestamp(current.get("starts_at"))
            else:
                starts_dt = parse_timestamp(starts_at)

            if ends_at is _UNSET:
                ends_dt = parse_timestamp(current.get("ends_at"))
            else:
                ends_dt = parse_timestamp(ends_at)

            if starts_dt is not None and ends_dt is not None and ends_dt <= starts_dt:
                raise ValueError("结束时间必须晚于开始时间")

            if new_enabled and not new_title and not new_content:
                raise ValueError("启用公告时标题和内容不能同时为空")

            explicit_id = "" if ann_id is _UNSET or ann_id is None else str(ann_id).strip()
            text_changed = (new_title != prev_title) or (new_content != prev_content)
            if explicit_id:
                new_id = explicit_id
            elif republish or (not prev_id and (new_title or new_content)) or text_changed:
                new_id = f"ann-{now_cst.strftime('%Y%m%d%H%M%S')}-{secrets.token_hex(4)}"
            else:
                new_id = prev_id

            stored = {
                "id": new_id,
                "title": new_title,
                "content": new_content,
                "enabled": new_enabled,
                "starts_at": format_shanghai_iso(starts_dt),
                "ends_at": format_shanghai_iso(ends_dt),
                "updated_at": format_shanghai_iso(now_utc),
            }
            _atomic_write_json(self.path, stored)
            return _normalize_record(stored)

    def clear(self, now: Optional[dt.datetime] = None) -> dict[str, Any]:
        now_utc = _normalize_now(now)
        stored = {
            "id": "",
            "title": "",
            "content": "",
            "enabled": False,
            "starts_at": None,
            "ends_at": None,
            "updated_at": format_shanghai_iso(now_utc),
        }
        with self._lock:
            _atomic_write_json(self.path, stored)
        return _normalize_record(stored)
