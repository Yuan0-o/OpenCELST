#!/usr/bin/env python3
"""Persistent VPS Online Question Bank manager (`server/data/online_bank/`).

Stores non-builtin-48 curated/generated exam packages in 4 isolated buckets:
  - `full`: complete CELST exam `.zip` packages (Part A + B + C)
  - `part_a`: module-only Part A `.zip` packages (audio + 1-to-1 online videoUrl)
  - `part_b`: module-only Part B `.zip` packages (audio + dialogue/questions only)
  - `part_c`: module-only Part C `.zip` packages (audio + story retell only)

Unlike `online_feed` (hourly rotation wiped daily), `online_bank` is persistent
across days and off-hours, guarantees strict 1-to-1 video mapping (zero
crosstalk across papers), and serves randomized card views for Home and
Section Training "更多在线资源".
"""
from __future__ import annotations

import json
import os
import random
import threading
from pathlib import Path
from typing import Any, Optional

VALID_KINDS: tuple[str, ...] = ("full", "part_a", "part_b", "part_c")

DIFFICULTY_LABELS: dict[str, str] = {
    "basic": "基础入门",
    "standard": "标准实战",
    "advanced": "进阶突破",
    "challenge": "极限挑战",
}


class OnlineBankManager:
    """Thread-safe persistent online question bank backed by `manifest.json`."""

    def __init__(self, base_dir: Path) -> None:
        self.base_dir = Path(base_dir)
        self.manifest_path = self.base_dir / "manifest.json"
        self._lock = threading.RLock()
        self._cached_mtime_ns: int = -1
        self._cached_raw_items: list[dict[str, Any]] = []
        self._ensure_dirs()

    def _ensure_dirs(self) -> None:
        self.base_dir.mkdir(parents=True, exist_ok=True)
        for kind in VALID_KINDS:
            (self.base_dir / kind).mkdir(parents=True, exist_ok=True)

    def _load_manifest_locked(self) -> dict[str, Any]:
        if not self.manifest_path.is_file():
            self._cached_mtime_ns = -1
            self._cached_raw_items = []
            return {"version": 1, "items": []}
        try:
            st = self.manifest_path.stat()
            if st.st_mtime_ns == self._cached_mtime_ns:
                return {"version": 1, "items": list(self._cached_raw_items)}
            data = json.loads(self.manifest_path.read_text(encoding="utf-8"))
            if isinstance(data, dict) and isinstance(data.get("items"), list):
                self._cached_mtime_ns = st.st_mtime_ns
                self._cached_raw_items = list(data["items"])
                return data
        except Exception:
            pass
        return {"version": 1, "items": list(self._cached_raw_items)}

    def save_manifest(self, data: dict[str, Any]) -> None:
        with self._lock:
            self._ensure_dirs()
            tmp = self.manifest_path.with_suffix(".json.tmp")
            tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
            os.replace(tmp, self.manifest_path)
            try:
                self._cached_mtime_ns = self.manifest_path.stat().st_mtime_ns
                self._cached_raw_items = list(data.get("items") or [])
            except OSError:
                self._cached_mtime_ns = -1

    def add_item(
        self,
        *,
        item_meta: dict[str, Any],
        zip_path: Optional[Path] = None,
        zip_bytes: Optional[bytes] = None,
    ) -> Optional[dict[str, Any]]:
        import shutil

        norm_kind = str(item_meta.get("kind") or "full").strip().lower()
        if norm_kind not in VALID_KINDS:
            norm_kind = "full"
        iid = str(item_meta.get("id") or "").strip()
        fn = str(item_meta.get("filename") or f"{iid}.zip").strip()
        if not iid or not fn.endswith(".zip") or "/" in fn or "\\" in fn or ".." in fn:
            return None
        with self._lock:
            self._ensure_dirs()
            dst = self.base_dir / norm_kind / fn
            if zip_bytes is not None:
                dst.write_bytes(zip_bytes)
            elif zip_path is not None and Path(zip_path).is_file():
                if Path(zip_path).resolve() != dst.resolve():
                    shutil.copy2(str(zip_path), str(dst))
            else:
                return None
            manifest = self._load_manifest_locked()
            items = [
                x
                for x in (manifest.get("items") or [])
                if isinstance(x, dict) and str(x.get("id") or "") != iid
            ]
            new_entry = dict(item_meta)
            new_entry["id"] = iid
            new_entry["kind"] = norm_kind
            new_entry["filename"] = fn
            items.insert(0, new_entry)
            manifest["items"] = items
            self.save_manifest(manifest)
            return new_entry

    def remove_item(self, paper_id: str) -> bool:
        pid = str(paper_id or "").strip()
        if not pid:
            return False
        removed = False
        with self._lock:
            manifest = self._load_manifest_locked()
            raw_items = manifest.get("items") or []
            kept = []
            for x in raw_items:
                if isinstance(x, dict) and str(x.get("id") or "") == pid:
                    removed = True
                    kind = str(x.get("kind") or "full").strip().lower()
                    fn = str(x.get("filename") or "").strip()
                    if kind in VALID_KINDS and fn:
                        zp = self.base_dir / kind / fn
                        if zp.is_file():
                            try:
                                zp.unlink()
                            except OSError:
                                pass
                else:
                    kept.append(x)
            if removed:
                manifest["items"] = kept
                self.save_manifest(manifest)
        return removed

    def zip_path_for(self, kind: str, filename: str) -> Optional[Path]:
        norm_kind = (kind or "").strip().lower()
        if norm_kind not in VALID_KINDS:
            return None
        clean_name = (filename or "").strip()
        if not clean_name or "/" in clean_name or "\\" in clean_name or ".." in clean_name:
            return None
        if not clean_name.endswith(".zip"):
            return None
        p = self.base_dir / norm_kind / clean_name
        return p if p.is_file() else None

    def list_items(
        self,
        *,
        kind: str = "full",
        shuffle: bool = True,
        limit: int = 20,
    ) -> list[dict[str, Any]]:
        norm_kind = (kind or "full").strip().lower()
        if norm_kind not in VALID_KINDS:
            norm_kind = "full"
        with self._lock:
            manifest = self._load_manifest_locked()
            raw_items = manifest.get("items") or []
            out: list[dict[str, Any]] = []
            seen_ids: set[str] = set()
            for item in raw_items:
                if not isinstance(item, dict):
                    continue
                item_kind = str(item.get("kind") or "").strip().lower()
                if item_kind != norm_kind:
                    continue
                fn = str(item.get("filename") or "").strip()
                zp = self.zip_path_for(norm_kind, fn)
                r2_ref = str(
                    item.get("r2_key")
                    or item.get("r2Key")
                    or item.get("r2_url")
                    or item.get("r2Url")
                    or ""
                ).strip()
                if zp is None and not r2_ref:
                    continue
                iid = str(item.get("id") or "").strip()
                if not iid or iid in seen_ids:
                    continue
                seen_ids.add(iid)
                diff = str(item.get("difficulty") or "standard").strip().lower()
                if zp is not None:
                    st = zp.stat()
                    size_bytes = st.st_size
                    fallback_created = ""
                else:
                    try:
                        size_bytes = int(item.get("size_bytes") or item.get("sizeBytes") or 0)
                    except (TypeError, ValueError):
                        size_bytes = 0
                    fallback_created = ""
                created_at = str(item.get("created_at") or item.get("createdAt") or "").strip()
                if not created_at and zp is not None:
                    import datetime as _dt

                    created_at = _dt.datetime.fromtimestamp(
                        st.st_mtime, tz=_dt.timezone(_dt.timedelta(hours=8))
                    ).strftime("%Y-%m-%d")
                elif not created_at:
                    created_at = fallback_created
                raw_source = str(item.get("source_label") or item.get("sourceLabel") or "").strip()
                if not raw_source or raw_source == "在线题库":
                    vid_u = str(item.get("video_url") or item.get("videoUrl") or "").lower()
                    if "coverr" in vid_u:
                        raw_source = "Coverr"
                    elif "pexels" in vid_u:
                        raw_source = "Pexels"
                    elif "pixabay" in vid_u:
                        raw_source = "Pixabay"
                    elif "vimeo" in vid_u:
                        raw_source = "Vimeo"
                    elif "wikimedia" in vid_u:
                        raw_source = "Wikimedia"
                    elif "europeana" in vid_u:
                        raw_source = "Europeana"
                    else:
                        raw_source = "AI 模拟卷"
                out.append(
                    {
                        "id": iid,
                        "title": str(item.get("title") or iid).strip(),
                        "topic": str(item.get("topic") or "").strip(),
                        "summary": str(item.get("summary") or "").strip(),
                        "difficulty": diff,
                        "difficultyLabel": str(
                            item.get("difficulty_label")
                            or item.get("difficultyLabel")
                            or DIFFICULTY_LABELS.get(diff, "标准实战")
                        ),
                        "kind": norm_kind,
                        "section": str(item.get("section") or ("all" if norm_kind == "full" else norm_kind)),
                        "filename": fn,
                        "url": f"/api/papers/online-bank/download/{norm_kind}/{fn}",
                        "sourceLabel": raw_source,
                        "posterUrl": str(item.get("poster_url") or item.get("posterUrl") or ""),
                        "videoUrl": str(item.get("video_url") or item.get("videoUrl") or ""),
                        "createdAt": created_at,
                        "category": "online_bank",
                        "isModule": norm_kind != "full",
                        "sizeBytes": size_bytes,
                    }
                )
        if shuffle and len(out) > 1:
            random.shuffle(out)
        return out[: max(1, min(100, int(limit)))]

    def get_public_response(
        self,
        *,
        kind: str = "full",
        shuffle: bool = True,
        limit: int = 20,
    ) -> dict[str, Any]:
        norm_kind = (kind or "full").strip().lower()
        if norm_kind not in VALID_KINDS:
            norm_kind = "full"
        items = self.list_items(kind=norm_kind, shuffle=shuffle, limit=limit)
        return {
            "ok": True,
            "kind": norm_kind,
            "count": len(items),
            "items": items,
        }
