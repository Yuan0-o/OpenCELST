#!/usr/bin/env python3
"""Persistent date-grouped exam exercise catalog for `exercise.opencelst.cv`.

- Registers every newly generated AI paper, online bank item, and hourly feed item.
- Automatically uploads `.zip` packages to Cloudflare R2 when R2 env vars are configured;
  keeps local VPS fallback under `server/data/exercises/` otherwise.
- Serves fast mtime-cached date-grouped pagination for `GET /api/exercises`.
"""
from __future__ import annotations

import datetime as _dt
import json
import math
import os
import re
import shutil
import threading
from pathlib import Path
from typing import Any, Optional

from server import r2_storage

SHANGHAI_TZ = _dt.timezone(_dt.timedelta(hours=8))

SECTION_LABELS: dict[str, str] = {
    "all": "全真整卷",
    "full": "全真整卷",
    "part_a": "Part A · 模仿朗读",
    "part_b": "Part B · 角色扮演",
    "part_c": "Part C · 故事复述",
}

_SAFE_ID_RE = re.compile(r"^[a-zA-Z0-9._-]{1,120}$")


def _today_shanghai() -> str:
    return _dt.datetime.now(SHANGHAI_TZ).strftime("%Y-%m-%d")


def _norm_section(raw: str) -> str:
    s = (raw or "all").strip().lower()
    if s in ("full", "all", ""):
        return "all"
    if s in ("part_a", "part_b", "part_c"):
        return s
    return "all"


def _norm_filter_section(raw: str) -> str:
    s = (raw or "all").strip().lower()
    if s in ("all", ""):
        return "all"
    if s in ("full", "part_a", "part_b", "part_c"):
        return s
    return "all"


def _extract_date(raw: str) -> str:
    s = (raw or "").strip()
    m = re.match(r"^(\d{4}-\d{2}-\d{2})", s)
    if m:
        return m.group(1)
    return _today_shanghai()


class ExerciseCatalog:
    def __init__(self, base_dir: Path) -> None:
        self.base_dir = Path(base_dir)
        self.catalog_path = self.base_dir / "exercise_catalog.json"
        self.zips_dir = self.base_dir / "exercises"
        self._lock = threading.RLock()
        self._cached_mtime_ns: int = -1
        self._cached_items: list[dict[str, Any]] = []
        self._ensure_dirs()

    def _ensure_dirs(self) -> None:
        self.base_dir.mkdir(parents=True, exist_ok=True)
        self.zips_dir.mkdir(parents=True, exist_ok=True)

    def _load_items_locked(self) -> list[dict[str, Any]]:
        if not self.catalog_path.is_file():
            self._cached_mtime_ns = -1
            self._cached_items = []
            return []
        try:
            st = self.catalog_path.stat()
            if st.st_mtime_ns == self._cached_mtime_ns:
                return self._cached_items
            raw = json.loads(self.catalog_path.read_text(encoding="utf-8"))
            items = raw.get("items") if isinstance(raw, dict) else (raw if isinstance(raw, list) else [])
            clean = [x for x in (items or []) if isinstance(x, dict) and x.get("id")]
            self._cached_mtime_ns = st.st_mtime_ns
            self._cached_items = clean
            return clean
        except Exception:
            return self._cached_items

    def _save_items_locked(self, items: list[dict[str, Any]]) -> None:
        self._ensure_dirs()
        tmp = self.catalog_path.with_suffix(".json.tmp")
        payload = {"version": 1, "items": items}
        tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, self.catalog_path)
        try:
            self._cached_mtime_ns = self.catalog_path.stat().st_mtime_ns
        except OSError:
            self._cached_mtime_ns = -1
        self._cached_items = list(items)

    def register_paper(
        self,
        *,
        paper_id: str,
        title: str,
        section: str = "all",
        source_label: str = "AI 模拟卷",
        topic: str = "",
        summary: str = "",
        created_at: str = "",
        poster_url: str = "",
        video_url: str = "",
        zip_path: Optional[Path] = None,
        zip_bytes: Optional[bytes] = None,
        r2_client: Optional[r2_storage.R2StorageClient] = None,
        prune_local_on_r2: bool = False,
    ) -> dict[str, Any]:
        pid = str(paper_id or "").strip()
        if not pid or not _SAFE_ID_RE.match(pid):
            raise ValueError("Invalid paper_id")
        norm_sec = _norm_section(section)
        iso_created = (created_at or "").strip() or _dt.datetime.now(SHANGHAI_TZ).isoformat(timespec="seconds")
        date_str = _extract_date(iso_created)
        filename = f"{pid}.zip"
        size_bytes = 0
        raw_bytes: Optional[bytes] = zip_bytes
        local_copy_path = ""
        if zip_path is not None and Path(zip_path).is_file():
            zp = Path(zip_path)
            size_bytes = zp.stat().st_size
            local_copy_path = str(zp)
            if raw_bytes is None:
                try:
                    raw_bytes = zp.read_bytes()
                except OSError:
                    raw_bytes = None
        elif raw_bytes is not None:
            size_bytes = len(raw_bytes)

        r2 = r2_client if r2_client is not None else r2_storage.get_r2_client()
        r2_key = ""
        r2_url = ""
        if raw_bytes and r2.is_configured():
            target_key = f"exercises/{date_str}/{filename}"
            res = r2.upload_bytes(target_key, raw_bytes, content_type="application/zip")
            if res.get("ok"):
                r2_key = str(res.get("key") or target_key)
                r2_url = str(res.get("publicUrl") or "")

        if r2_key:
            cached_dst = self.zips_dir / filename
            if cached_dst.is_file():
                same_as_caller = False
                if zip_path is not None:
                    try:
                        same_as_caller = cached_dst.resolve() == Path(zip_path).resolve()
                    except OSError:
                        same_as_caller = False
                if prune_local_on_r2 or not same_as_caller:
                    try:
                        cached_dst.unlink(missing_ok=True)
                    except OSError:
                        pass
            if prune_local_on_r2:
                if zip_path is not None and Path(zip_path).is_file():
                    try:
                        Path(zip_path).unlink(missing_ok=True)
                    except OSError:
                        pass
                local_copy_path = ""

        if raw_bytes and not r2_key and not local_copy_path:
            self._ensure_dirs()
            dst = self.zips_dir / filename
            dst.write_bytes(raw_bytes)
            local_copy_path = str(dst)
        elif zip_path is not None and not r2_key and Path(zip_path).is_file():
            self._ensure_dirs()
            dst = self.zips_dir / filename
            if Path(zip_path).resolve() != dst.resolve():
                try:
                    shutil.copy2(str(zip_path), str(dst))
                    local_copy_path = str(dst)
                except OSError:
                    pass

        entry: dict[str, Any] = {
            "id": pid,
            "title": str(title or pid).strip(),
            "date": date_str,
            "createdAt": iso_created,
            "section": norm_sec,
            "sectionLabel": SECTION_LABELS.get(norm_sec, "全真整卷"),
            "sourceLabel": str(source_label or "在线题库").strip(),
            "topic": str(topic or "").strip(),
            "summary": str(summary or "").strip(),
            "filename": filename,
            "sizeBytes": int(size_bytes),
            "r2Key": r2_key,
            "r2Url": r2_url,
            "posterUrl": str(poster_url or "").strip(),
            "videoUrl": str(video_url or "").strip(),
            "localPath": local_copy_path,
            "downloadUrl": f"/api/exercises/{pid}/download",
        }
        old_r2_key = ""
        with self._lock:
            items = list(self._load_items_locked())
            for x in items:
                if str(x.get("id")) == pid:
                    old_r2_key = str(x.get("r2Key") or "").strip()
                    break
            items = [x for x in items if str(x.get("id")) != pid]
            items.append(entry)
            items.sort(key=lambda x: (str(x.get("date") or ""), str(x.get("createdAt") or ""), str(x.get("id") or "")), reverse=True)
            self._save_items_locked(items)
        if old_r2_key and r2_key and old_r2_key != r2_key:
            try:
                r2.delete_object(old_r2_key)
            except Exception:
                pass
        return self._public_entry(entry)

    def register_r2_object(
        self,
        *,
        paper_id: str,
        title: str,
        r2_key: str,
        size_bytes: int,
        section: str = "all",
        source_label: str = "AI 模拟卷",
        topic: str = "",
        summary: str = "",
        created_at: str = "",
        poster_url: str = "",
        video_url: str = "",
        r2_url: str = "",
        r2_client: Optional[r2_storage.R2StorageClient] = None,
    ) -> dict[str, Any]:
        """Register an already-uploaded R2 object under `exercises/` with zero VPS disk storage."""
        pid = str(paper_id or "").strip()
        if not pid or not _SAFE_ID_RE.match(pid):
            raise ValueError("Invalid paper_id")
        clean_key = str(r2_key or "").strip().lstrip("/")
        if not clean_key.startswith("exercises/") or ".." in clean_key or "\\" in clean_key:
            raise ValueError("Invalid r2_key")
        sz = int(size_bytes or 0)
        if sz <= 0:
            raise ValueError("size_bytes must be positive")
        norm_sec = _norm_section(section)
        iso_created = (created_at or "").strip() or _dt.datetime.now(SHANGHAI_TZ).isoformat(timespec="seconds")
        date_str = _extract_date(iso_created)
        filename = f"{pid}.zip"
        r2 = r2_client if r2_client is not None else r2_storage.get_r2_client()
        resolved_url = str(r2_url or "").strip()
        if not resolved_url and r2.is_configured():
            resolved_url = str(r2.public_url_for(clean_key) or "")

        cached_dst = self.zips_dir / filename
        if cached_dst.is_file():
            try:
                cached_dst.unlink(missing_ok=True)
            except OSError:
                pass

        entry: dict[str, Any] = {
            "id": pid,
            "title": str(title or pid).strip(),
            "date": date_str,
            "createdAt": iso_created,
            "section": norm_sec,
            "sectionLabel": SECTION_LABELS.get(norm_sec, "全真整卷"),
            "sourceLabel": str(source_label or "在线题库").strip(),
            "topic": str(topic or "").strip(),
            "summary": str(summary or "").strip(),
            "filename": filename,
            "sizeBytes": sz,
            "r2Key": clean_key,
            "r2Url": resolved_url,
            "posterUrl": str(poster_url or "").strip(),
            "videoUrl": str(video_url or "").strip(),
            "localPath": "",
            "downloadUrl": f"/api/exercises/{pid}/download",
        }
        old_r2_key = ""
        with self._lock:
            items = list(self._load_items_locked())
            for x in items:
                if str(x.get("id")) == pid:
                    old_r2_key = str(x.get("r2Key") or "").strip()
                    break
            items = [x for x in items if str(x.get("id")) != pid]
            items.append(entry)
            items.sort(
                key=lambda x: (str(x.get("date") or ""), str(x.get("createdAt") or ""), str(x.get("id") or "")),
                reverse=True,
            )
            self._save_items_locked(items)
        if old_r2_key and old_r2_key != clean_key and r2.is_configured():
            try:
                r2.delete_object(old_r2_key)
            except Exception:
                pass
        return self._public_entry(entry)

    def unregister_paper(
        self,
        paper_id: str,
        *,
        r2_client: Optional[r2_storage.R2StorageClient] = None,
    ) -> bool:
        pid = str(paper_id or "").strip()
        if not pid:
            return False
        removed_entry: Optional[dict[str, Any]] = None
        with self._lock:
            items = list(self._load_items_locked())
            kept: list[dict[str, Any]] = []
            for x in items:
                if str(x.get("id")) == pid:
                    removed_entry = x
                else:
                    kept.append(x)
            if removed_entry is None:
                return False
            self._save_items_locked(kept)
        dst = self.zips_dir / f"{pid}.zip"
        if dst.is_file():
            try:
                dst.unlink()
            except OSError:
                pass
        r2_key = str(removed_entry.get("r2Key") or "").strip()
        if r2_key:
            r2 = r2_client if r2_client is not None else r2_storage.get_r2_client()
            if r2.is_configured():
                r2.delete_object(r2_key)
        return True

    def _public_entry(self, item: dict[str, Any]) -> dict[str, Any]:
        return {
            "id": str(item.get("id") or ""),
            "title": str(item.get("title") or ""),
            "date": str(item.get("date") or ""),
            "createdAt": str(item.get("createdAt") or ""),
            "section": str(item.get("section") or "all"),
            "sectionLabel": str(item.get("sectionLabel") or SECTION_LABELS.get(str(item.get("section") or "all"), "全真整卷")),
            "sourceLabel": str(item.get("sourceLabel") or "在线题库"),
            "topic": str(item.get("topic") or ""),
            "summary": str(item.get("summary") or ""),
            "filename": str(item.get("filename") or f"{item.get('id')}.zip"),
            "sizeBytes": int(item.get("sizeBytes") or 0),
            "storage": "r2" if item.get("r2Key") else "local",
            "r2Url": str(item.get("r2Url") or ""),
            "downloadUrl": f"/api/exercises/{item.get('id')}/download",
        }

    def get_item_raw(self, paper_id: str) -> Optional[dict[str, Any]]:
        pid = str(paper_id or "").strip()
        with self._lock:
            for item in self._load_items_locked():
                if str(item.get("id")) == pid:
                    return dict(item)
        return None

    def get_item(self, paper_id: str) -> Optional[dict[str, Any]]:
        raw = self.get_item_raw(paper_id)
        return self._public_entry(raw) if raw else None

    def list_grouped_by_date(
        self,
        *,
        page: int = 1,
        page_size: int = 24,
        section: str = "all",
        q: str = "",
    ) -> dict[str, Any]:
        filter_sec = _norm_filter_section(section)
        query = (q or "").strip().lower()
        p = max(1, int(page))
        ps = max(1, min(60, int(page_size)))
        with self._lock:
            raw_items = list(self._load_items_locked())
        filtered: list[dict[str, Any]] = []
        for it in raw_items:
            item_sec = _norm_section(str(it.get("section") or "all"))
            if filter_sec == "full":
                if item_sec != "all":
                    continue
            elif filter_sec != "all" and item_sec != filter_sec:
                continue
            if query:
                hay = " ".join(
                    [
                        str(it.get("title") or ""),
                        str(it.get("topic") or ""),
                        str(it.get("sourceLabel") or ""),
                        str(it.get("id") or ""),
                    ]
                ).lower()
                if query not in hay:
                    continue
            filtered.append(self._public_entry(it))
        filtered.sort(key=lambda x: (x["date"], x["createdAt"], x["id"]), reverse=True)
        total_items = len(filtered)
        total_pages = max(1, math.ceil(total_items / ps))
        p = min(p, total_pages)
        start = (p - 1) * ps
        slice_items = filtered[start : start + ps]
        groups_map: dict[str, list[dict[str, Any]]] = {}
        for it in slice_items:
            groups_map.setdefault(it["date"], []).append(it)
        groups = [
            {"date": d, "count": len(groups_map[d]), "items": groups_map[d]}
            for d in sorted(groups_map.keys(), reverse=True)
        ]
        return {
            "ok": True,
            "page": p,
            "pageSize": ps,
            "totalItems": total_items,
            "totalPages": total_pages,
            "groups": groups,
        }

    def count_r2_full_papers(self) -> int:
        """Count unique R2-backed full papers (section == 'all'), excluding ci-verify items."""
        with self._lock:
            raw_items = list(self._load_items_locked())
        seen: set[str] = set()
        for item in raw_items:
            if not isinstance(item, dict):
                continue
            pid = str(item.get("id") or "").strip()
            if not pid or pid in seen or pid.startswith("ci-verify-"):
                continue
            if _norm_section(str(item.get("section") or "all")) != "all":
                continue
            if not (str(item.get("r2Key") or "").strip() or str(item.get("r2Url") or "").strip()):
                continue
            seen.add(pid)
        return len(seen)

    def list_items_for_online_bank(
        self,
        *,
        kind: str = "full",
        limit: int = 60,
    ) -> list[dict[str, Any]]:
        """Return downloadable persistent catalog items formatted for ``/api/papers/online-bank``."""
        norm_kind = (kind or "full").strip().lower()
        if norm_kind not in ("full", "part_a", "part_b", "part_c"):
            norm_kind = "full"
        target_section = "all" if norm_kind == "full" else norm_kind
        with self._lock:
            raw_items = list(self._load_items_locked())
        out: list[dict[str, Any]] = []
        seen_ids: set[str] = set()
        for item in raw_items:
            if not isinstance(item, dict):
                continue
            pid = str(item.get("id") or "").strip()
            if not pid or pid in seen_ids or pid.startswith("ci-verify-"):
                continue
            if _norm_section(str(item.get("section") or "all")) != target_section:
                continue
            r2_url = str(item.get("r2Url") or "").strip()
            r2_key = str(item.get("r2Key") or "").strip()
            fn = str(item.get("filename") or f"{pid}.zip").strip()
            local_path = str(item.get("localPath") or "").strip()
            has_local = (bool(local_path) and Path(local_path).is_file()) or (
                self.zips_dir / fn
            ).is_file()
            if not (r2_url or r2_key or has_local):
                continue
            raw_source = str(item.get("sourceLabel") or "").strip()
            if not raw_source or raw_source.lower() == "gradient_fallback":
                raw_source = "AI 模拟卷"
            seen_ids.add(pid)
            out.append(
                {
                    "id": pid,
                    "title": str(item.get("title") or pid).strip(),
                    "topic": str(item.get("topic") or "").strip(),
                    "summary": str(item.get("summary") or "").strip(),
                    "kind": norm_kind,
                    "section": target_section,
                    "filename": fn,
                    "url": f"/api/exercises/{pid}/download.zip",
                    "sourceLabel": raw_source,
                    "posterUrl": str(item.get("posterUrl") or ""),
                    "videoUrl": str(item.get("videoUrl") or ""),
                    "createdAt": str(item.get("createdAt") or item.get("date") or ""),
                    "category": "online_bank",
                    "isModule": norm_kind != "full",
                    "sizeBytes": int(item.get("sizeBytes") or 0),
                }
            )
            if len(out) >= max(1, min(100, int(limit))):
                break
        return out

    def sync_from_online_bank_and_feed(
        self,
        bank_manager: Any,
        feed_manager: Any,
        *,
        r2_client: Optional[r2_storage.R2StorageClient] = None,
    ) -> int:
        added = 0
        with self._lock:
            existing_by_id = {str(x.get("id")): x for x in self._load_items_locked()}
        r2 = r2_client if r2_client is not None else r2_storage.get_r2_client()
        r2_ready = r2.is_configured()

        def _needs_sync(pid: str) -> bool:
            prev = existing_by_id.get(pid)
            if prev is None:
                return True
            if r2_ready and not str(prev.get("r2Key") or "").strip():
                return True
            return False

        for kind in ("full", "part_a", "part_b", "part_c"):
            try:
                items = bank_manager.list_items(kind=kind, shuffle=False, limit=100)
            except Exception:
                items = []
            for it in items:
                pid = str(it.get("id") or "").strip()
                if not pid or not _needs_sync(pid):
                    continue
                fn = str(it.get("filename") or "").strip()
                zp = bank_manager.zip_path_for(kind, fn)
                if zp is None:
                    continue
                self.register_paper(
                    paper_id=pid,
                    title=str(it.get("title") or pid),
                    section="all" if kind == "full" else kind,
                    source_label=str(it.get("sourceLabel") or "在线题库"),
                    topic=str(it.get("topic") or ""),
                    summary=str(it.get("summary") or ""),
                    created_at=str(it.get("createdAt") or ""),
                    poster_url=str(it.get("posterUrl") or ""),
                    video_url=str(it.get("videoUrl") or ""),
                    zip_path=zp,
                    r2_client=r2,
                )
                existing_by_id[pid] = self.get_item_raw(pid) or {"id": pid}
                added += 1
        try:
            feed_items = (feed_manager.get_public_feed().get("items") or [])
        except Exception:
            feed_items = []
        for fi in feed_items:
            pid = str(fi.get("id") or "").strip()
            if not pid or not _needs_sync(pid):
                continue
            fn = str(fi.get("filename") or f"{pid}.zip").strip()
            zp = feed_manager.zip_path_for(fn) if hasattr(feed_manager, "zip_path_for") else None
            if zp is None or not Path(zp).is_file():
                continue
            self.register_paper(
                paper_id=pid,
                title=str(fi.get("title") or pid),
                section=str(fi.get("section") or "all"),
                source_label=str(fi.get("sourceLabel") or "在线题库"),
                topic=str(fi.get("topic") or ""),
                summary=str(fi.get("summary") or ""),
                created_at=str(fi.get("createdAt") or ""),
                poster_url=str(fi.get("posterUrl") or ""),
                video_url=str(fi.get("videoUrl") or ""),
                zip_path=Path(zp),
                r2_client=r2,
            )
            existing_by_id[pid] = self.get_item_raw(pid) or {"id": pid}
            added += 1
        return added

    def remove_item(
        self,
        paper_id: str,
        *,
        delete_r2: bool = False,
        delete_local: bool = True,
        r2_client: Optional[r2_storage.R2StorageClient] = None,
    ) -> dict[str, Any]:
        pid = str(paper_id or "").strip()
        if not pid or not _SAFE_ID_RE.match(pid):
            return {"removed": False, "paper_id": pid, "deleted_local": False, "deleted_r2": False}
        removed_item: Optional[dict[str, Any]] = None
        with self._lock:
            items = list(self._load_items_locked())
            kept: list[dict[str, Any]] = []
            for it in items:
                if str(it.get("id") or "").strip() == pid and removed_item is None:
                    removed_item = dict(it)
                else:
                    kept.append(it)
            if removed_item is not None:
                self._save_items_locked(kept)
        if removed_item is None:
            return {"removed": False, "paper_id": pid, "deleted_local": False, "deleted_r2": False}
        deleted_local = False
        if delete_local:
            fn = str(removed_item.get("filename") or f"{pid}.zip").strip()
            local_path = str(removed_item.get("localPath") or "").strip()
            candidates: list[Path] = []
            if local_path:
                candidates.append(Path(local_path))
            if fn and "/" not in fn and "\\" not in fn and ".." not in fn:
                candidates.append(self.zips_dir / fn)
            try:
                base_resolved = self.base_dir.resolve()
            except OSError:
                base_resolved = self.base_dir
            for cand in candidates:
                try:
                    resolved = cand.resolve()
                except OSError:
                    continue
                # Catalog data must never steer deletion outside the catalog tree.
                if resolved != base_resolved and base_resolved not in resolved.parents:
                    continue
                if resolved.is_file():
                    try:
                        resolved.unlink()
                        deleted_local = True
                    except OSError:
                        pass
        deleted_r2 = False
        if delete_r2:
            r2_key = str(removed_item.get("r2Key") or "").strip().lstrip("/")
            if r2_key.startswith("exercises/") and ".." not in r2_key and "\\" not in r2_key:
                r2 = r2_client if r2_client is not None else r2_storage.get_r2_client()
                if r2.is_configured() and hasattr(r2, "delete_object"):
                    try:
                        res = r2.delete_object(r2_key)
                        deleted_r2 = bool(res.get("ok") if isinstance(res, dict) else res)
                    except Exception:
                        deleted_r2 = False
        return {
            "removed": True,
            "paper_id": pid,
            "deleted_local": deleted_local,
            "deleted_r2": deleted_r2,
        }

    def migrate_local_items_to_r2(
        self,
        *,
        r2_client: Optional[r2_storage.R2StorageClient] = None,
        extra_zip_dirs: Optional[list[Path]] = None,
        prune_local: bool = True,
    ) -> int:
        """Upload any remaining local-only catalog items to R2."""
        r2 = r2_client if r2_client is not None else r2_storage.get_r2_client()
        if not r2.is_configured():
            return 0
        with self._lock:
            raw_items = list(self._load_items_locked())
        migrated = 0
        pruned_changed = False
        for item in raw_items:
            if not isinstance(item, dict):
                continue
            pid = str(item.get("id") or "").strip()
            fn = str(item.get("filename") or f"{pid}.zip").strip()
            local_path = str(item.get("localPath") or "").strip()
            candidates: list[Path] = []
            if local_path:
                candidates.append(Path(local_path))
            if fn:
                candidates.append(self.zips_dir / fn)
            for extra_dir in extra_zip_dirs or []:
                if fn:
                    candidates.append(Path(extra_dir) / fn)
            if str(item.get("r2Key") or "").strip():
                if prune_local:
                    for cand in candidates:
                        if cand.is_file():
                            try:
                                cand.unlink(missing_ok=True)
                            except OSError:
                                pass
                    if local_path:
                        item["localPath"] = ""
                        pruned_changed = True
                continue
            if not pid or pid.startswith("ci-verify-"):
                continue
            found_zip = next((cand for cand in candidates if cand.is_file()), None)
            if found_zip is None:
                continue
            entry = self.register_paper(
                paper_id=pid,
                title=str(item.get("title") or pid),
                section=str(item.get("section") or "all"),
                source_label=str(item.get("sourceLabel") or "在线题库"),
                topic=str(item.get("topic") or ""),
                summary=str(item.get("summary") or ""),
                created_at=str(item.get("createdAt") or ""),
                poster_url=str(item.get("posterUrl") or ""),
                video_url=str(item.get("videoUrl") or ""),
                zip_path=found_zip,
                r2_client=r2,
                prune_local_on_r2=prune_local,
            )
            if entry.get("storage") == "r2":
                migrated += 1
        if pruned_changed:
            with self._lock:
                cur_items = list(self._load_items_locked())
                cleared_ids = {
                    str(it.get("id") or "").strip()
                    for it in raw_items
                    if isinstance(it, dict) and str(it.get("r2Key") or "").strip() and not str(it.get("localPath") or "").strip()
                }
                changed = False
                for ci in cur_items:
                    if (
                        isinstance(ci, dict)
                        and str(ci.get("id") or "").strip() in cleared_ids
                        and str(ci.get("r2Key") or "").strip()
                        and str(ci.get("localPath") or "").strip()
                    ):
                        ci["localPath"] = ""
                        changed = True
                if changed:
                    self._save_items_locked(cur_items)
        return migrated
