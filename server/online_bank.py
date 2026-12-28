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
        self._ensure_dirs()

    def _ensure_dirs(self) -> None:
        self.base_dir.mkdir(parents=True, exist_ok=True)
        for kind in VALID_KINDS:
            (self.base_dir / kind).mkdir(parents=True, exist_ok=True)

    def _load_manifest_locked(self) -> dict[str, Any]:
        if not self.manifest_path.is_file():
            return {"version": 1, "items": []}
        try:
            data = json.loads(self.manifest_path.read_text(encoding="utf-8"))
            if isinstance(data, dict) and isinstance(data.get("items"), list):
                return data
        except Exception:
            pass
        return {"version": 1, "items": []}

    def save_manifest(self, data: dict[str, Any]) -> None:
        with self._lock:
            self._ensure_dirs()
            tmp = self.manifest_path.with_suffix(".json.tmp")
            tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
            os.replace(tmp, self.manifest_path)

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
                if zp is None:
                    continue
                iid = str(item.get("id") or "").strip()
                if not iid or iid in seen_ids:
                    continue
                seen_ids.add(iid)
                diff = str(item.get("difficulty") or "standard").strip().lower()
                out.append(
                    {
                        "id": iid,
                        "title": str(item.get("title") or iid).strip(),
                        "topic": str(item.get("topic") or "").strip(),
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
                        "sourceLabel": str(item.get("source_label") or item.get("sourceLabel") or "在线题库"),
                        "posterUrl": str(item.get("poster_url") or item.get("posterUrl") or ""),
                        "videoUrl": str(item.get("video_url") or item.get("videoUrl") or ""),
                        "category": "online_bank",
                        "isModule": norm_kind != "full",
                        "sizeBytes": zp.stat().st_size,
                    }
                )
        if shuffle and len(out) > 1:
            random.shuffle(out)
        return out[: max(1, min(50, int(limit)))]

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
