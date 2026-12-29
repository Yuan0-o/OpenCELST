#!/usr/bin/env python3
"""Per-user persistent attachment store for Aure AI assistant.

Adapted from `Yuan0-o/gemini-to-gemini`'s `user-asset-store.mjs`:
- Per-user hashed directory isolation: `<base>/<sha256(owner)[:32]>/<asset_id>.{bin,json}`
- Hard caps: max 3 attachments per chat turn, 20 MiB per file, 200 MiB per user
- 30-day TTL with LRU eviction
- Safe MIME serving: inline only for safe image/pdf/text types; forced attachment otherwise
"""
from __future__ import annotations

import base64
import hashlib
import json
import mimetypes
import os
import re
import threading
import time
from pathlib import Path
from typing import Any, Optional
from urllib.parse import quote

MAX_ATTACHMENTS_PER_MESSAGE = 3
MAX_FILE_BYTES = 20 * 1024 * 1024
MAX_BYTES_PER_USER = 200 * 1024 * 1024
ASSET_TTL_SEC = 30 * 86400

_ASSET_ID_RE = re.compile(r"^ast_[a-f0-9]{32}$")
_SAFE_INLINE_IMAGE_MIMES = frozenset(
    {"image/png", "image/jpeg", "image/gif", "image/webp", "image/avif"}
)
_TEXT_EXTS = frozenset(
    {
        "txt", "md", "markdown", "csv", "tsv", "json", "xml", "yaml", "yml",
        "py", "dart", "js", "mjs", "ts", "tsx", "jsx", "css", "html", "htm",
        "java", "kt", "swift", "c", "cpp", "h", "hpp", "rs", "go", "sh",
        "sql", "toml", "ini", "cfg", "log", "env", "tex", "srt", "vtt",
    }
)
_UNSAFE_CHARS_RE = re.compile(r'[\x00-\x1f\x7f\\/:*?"<>|]+')


def sanitize_filename(raw: str, fallback: str = "attachment") -> str:
    base = (raw or "").replace("\\", "/").split("/")[-1].strip()
    base = _UNSAFE_CHARS_RE.sub("_", base).strip(". ")
    if not base:
        return fallback
    if len(base) > 120:
        stem, dot, ext = base.rpartition(".")
        if dot and len(ext) <= 12:
            base = f"{stem[:100]}.{ext}"
        else:
            base = base[:120]
    return base


def sanitize_mime(raw: str, filename: str = "") -> str:
    mime = (raw or "").split(";")[0].strip().lower()
    if mime and "/" in mime and len(mime) <= 100 and mime != "application/octet-stream":
        return mime
    guessed, _ = mimetypes.guess_type(filename or "")
    if guessed:
        return guessed.lower()
    return mime or "application/octet-stream"


def is_safe_inline_mime(mime: str) -> bool:
    m = (mime or "").split(";")[0].strip().lower()
    if m in _SAFE_INLINE_IMAGE_MIMES:
        return True
    if m in ("application/pdf", "text/plain"):
        return True
    return False


def content_disposition_header(filename: str, *, download: bool) -> str:
    clean = sanitize_filename(filename)
    ascii_fallback = re.sub(r"[^\x20-\x7e]", "_", clean).replace('"', "'")
    encoded = quote(clean, safe="")
    kind = "attachment" if download else "inline"
    return f"{kind}; filename=\"{ascii_fallback}\"; filename*=UTF-8''{encoded}"


def _owner_hash(owner_id: str) -> str:
    return hashlib.sha256(f"oc-aure:{owner_id}".encode("utf-8")).hexdigest()[:32]


def _make_asset_id(owner_id: str, seed: str) -> str:
    digest = hashlib.sha256(f"{owner_id}|{seed}".encode("utf-8")).hexdigest()[:32]
    return f"ast_{digest}"


def _default_dir() -> Path:
    raw = os.environ.get("ASSISTANT_ASSETS_DIR", "").strip()
    if raw:
        return Path(raw)
    return Path(__file__).resolve().parent / "data" / "assistant_assets"


class AssistantAssetStore:
    def __init__(self, base_dir: Optional[Path] = None) -> None:
        self.base_dir = Path(base_dir) if base_dir is not None else _default_dir()
        self._lock = threading.RLock()

    def _owner_dir(self, owner_id: str) -> Path:
        return self.base_dir / _owner_hash(str(owner_id).strip())

    def _evict_user_locked(self, owner_dir: Path, incoming_size: int = 0) -> None:
        if not owner_dir.is_dir():
            return
        now = time.time()
        records: list[tuple[float, Path, Path, int]] = []
        total = 0
        for meta_path in owner_dir.glob("ast_*.json"):
            bin_path = meta_path.with_suffix(".bin")
            try:
                meta = json.loads(meta_path.read_text(encoding="utf-8"))
                created = float(meta.get("createdAtEpoch") or meta_path.stat().st_mtime)
                size = bin_path.stat().st_size if bin_path.is_file() else 0
            except Exception:
                created = 0.0
                size = 0
            if (now - created) > ASSET_TTL_SEC or not bin_path.is_file():
                for p in (meta_path, bin_path):
                    try:
                        if p.exists():
                            p.unlink()
                    except OSError:
                        pass
                continue
            total += size
            records.append((created, meta_path, bin_path, size))
        records.sort(key=lambda r: r[0])
        while records and (total + incoming_size) > MAX_BYTES_PER_USER:
            _, mp, bp, sz = records.pop(0)
            for p in (mp, bp):
                try:
                    if p.exists():
                        p.unlink()
                except OSError:
                    pass
            total -= sz

    def save_asset(
        self,
        owner_id: str,
        filename: str,
        mime_type: str,
        data: bytes,
    ) -> dict[str, Any]:
        owner = str(owner_id or "").strip()
        if not owner:
            raise ValueError("缺少用户信息")
        if not isinstance(data, (bytes, bytearray)):
            raise ValueError("附件内容无效")
        raw = bytes(data)
        if not raw:
            raise ValueError("不能上传空文件")
        if len(raw) > MAX_FILE_BYTES:
            raise ValueError(f"单个附件不能超过 {MAX_FILE_BYTES // (1024 * 1024)} MB")
        clean_name = sanitize_filename(filename)
        clean_mime = sanitize_mime(mime_type, clean_name)
        seed = f"{time.time_ns()}:{len(raw)}:{hashlib.sha256(raw[:4096]).hexdigest()}"
        asset_id = _make_asset_id(owner, seed)
        owner_dir = self._owner_dir(owner)
        with self._lock:
            owner_dir.mkdir(parents=True, exist_ok=True)
            self._evict_user_locked(owner_dir, incoming_size=len(raw))
            bin_path = owner_dir / f"{asset_id}.bin"
            meta_path = owner_dir / f"{asset_id}.json"
            tmp_bin = owner_dir / f".{asset_id}.bin.tmp"
            tmp_meta = owner_dir / f".{asset_id}.json.tmp"
            tmp_bin.write_bytes(raw)
            os.replace(tmp_bin, bin_path)
            is_image = clean_mime in _SAFE_INLINE_IMAGE_MIMES or clean_mime.startswith("image/")
            meta: dict[str, Any] = {
                "id": asset_id,
                "owner": _owner_hash(owner),
                "name": clean_name,
                "mimeType": clean_mime,
                "size": len(raw),
                "isImage": is_image,
                "createdAtEpoch": time.time(),
                "url": f"/api/assistant/attachments/{asset_id}",
                "downloadUrl": f"/api/assistant/attachments/{asset_id}?download=1",
            }
            tmp_meta.write_text(json.dumps(meta, ensure_ascii=False), encoding="utf-8")
            os.replace(tmp_meta, meta_path)
        return self.public_meta(meta)

    def save_asset_from_file(
        self,
        owner_id: str,
        filename: str,
        mime_type: str,
        src_path: Path,
    ) -> dict[str, Any]:
        """Store an uploaded attachment from a temp file without buffering whole bytes in RAM."""
        import shutil

        owner = str(owner_id or "").strip()
        if not owner:
            raise ValueError("缺少用户信息")
        src = Path(src_path)
        if not src.is_file():
            raise ValueError("附件内容无效")
        size = src.stat().st_size
        if size <= 0:
            raise ValueError("不能上传空文件")
        if size > MAX_FILE_BYTES:
            raise ValueError(f"单个附件不能超过 {MAX_FILE_BYTES // (1024 * 1024)} MB")
        with src.open("rb") as fh:
            head = fh.read(4096)
        clean_name = sanitize_filename(filename)
        clean_mime = sanitize_mime(mime_type, clean_name)
        seed = f"{time.time_ns()}:{size}:{hashlib.sha256(head).hexdigest()}"
        asset_id = _make_asset_id(owner, seed)
        owner_dir = self._owner_dir(owner)
        with self._lock:
            owner_dir.mkdir(parents=True, exist_ok=True)
            self._evict_user_locked(owner_dir, incoming_size=size)
            bin_path = owner_dir / f"{asset_id}.bin"
            meta_path = owner_dir / f"{asset_id}.json"
            tmp_bin = owner_dir / f".{asset_id}.bin.tmp"
            tmp_meta = owner_dir / f".{asset_id}.json.tmp"
            try:
                os.replace(src, tmp_bin)
            except OSError:
                shutil.move(str(src), str(tmp_bin))
            os.replace(tmp_bin, bin_path)
            is_image = clean_mime in _SAFE_INLINE_IMAGE_MIMES or clean_mime.startswith("image/")
            meta: dict[str, Any] = {
                "id": asset_id,
                "owner": _owner_hash(owner),
                "name": clean_name,
                "mimeType": clean_mime,
                "size": size,
                "isImage": is_image,
                "createdAtEpoch": time.time(),
                "url": f"/api/assistant/attachments/{asset_id}",
                "downloadUrl": f"/api/assistant/attachments/{asset_id}?download=1",
            }
            tmp_meta.write_text(json.dumps(meta, ensure_ascii=False), encoding="utf-8")
            os.replace(tmp_meta, meta_path)
        return self.public_meta(meta)

    def public_meta(self, meta: dict[str, Any]) -> dict[str, Any]:
        return {
            "id": str(meta.get("id") or ""),
            "name": str(meta.get("name") or "attachment"),
            "mimeType": str(meta.get("mimeType") or "application/octet-stream"),
            "size": int(meta.get("size") or 0),
            "isImage": bool(meta.get("isImage")),
            "url": str(meta.get("url") or ""),
            "downloadUrl": str(meta.get("downloadUrl") or ""),
        }

    def get_asset(self, owner_id: str, asset_id: str) -> Optional[tuple[dict[str, Any], Path]]:
        owner = str(owner_id or "").strip()
        aid = str(asset_id or "").strip()
        if not owner or not _ASSET_ID_RE.match(aid):
            return None
        owner_dir = self._owner_dir(owner)
        meta_path = owner_dir / f"{aid}.json"
        bin_path = owner_dir / f"{aid}.bin"
        with self._lock:
            if not meta_path.is_file() or not bin_path.is_file():
                return None
            try:
                meta = json.loads(meta_path.read_text(encoding="utf-8"))
                if meta.get("owner") != _owner_hash(owner):
                    return None
                created = float(meta.get("createdAtEpoch") or 0.0)
                if created > 0 and (time.time() - created) > ASSET_TTL_SEC:
                    self.delete_asset(owner, aid)
                    return None
            except Exception:
                return None
        return meta, bin_path

    def delete_asset(self, owner_id: str, asset_id: str) -> bool:
        owner = str(owner_id or "").strip()
        aid = str(asset_id or "").strip()
        if not owner or not _ASSET_ID_RE.match(aid):
            return False
        owner_dir = self._owner_dir(owner)
        removed = False
        with self._lock:
            for p in (owner_dir / f"{aid}.json", owner_dir / f"{aid}.bin"):
                if p.is_file():
                    try:
                        p.unlink()
                        removed = True
                    except OSError:
                        pass
        return removed

    def extract_text_for_llm(self, meta: dict[str, Any], path: Path, *, max_chars: int = 4000) -> str:
        name = str(meta.get("name") or "attachment")
        mime = str(meta.get("mimeType") or "application/octet-stream")
        size = int(meta.get("size") or 0)
        ext = name.rsplit(".", 1)[-1].lower() if "." in name else ""
        if mime.startswith("text/") or ext in _TEXT_EXTS or mime in ("application/json", "application/xml"):
            try:
                raw = path.read_bytes()[: max_chars * 4]
                text = raw.decode("utf-8", errors="replace").strip()
                if len(text) > max_chars:
                    text = text[:max_chars] + "\n…（内容已截断）"
                return f"[附件文件：{name} ({mime}, {size} B)]\n{text}"
            except OSError:
                return f"[附件文件：{name} ({mime}, {size} B)]（读取失败）"
        if bool(meta.get("isImage")):
            return f"[图片附件：{name} ({mime}, {size} B)]（用户已上传图片）"
        return f"[附件：{name} ({mime}, {size} B)]"

    def image_data_uri(self, meta: dict[str, Any], path: Path, *, max_bytes: int = 5 * 1024 * 1024) -> Optional[str]:
        if not bool(meta.get("isImage")):
            return None
        mime = str(meta.get("mimeType") or "").lower()
        if mime not in _SAFE_INLINE_IMAGE_MIMES:
            return None
        try:
            raw = path.read_bytes()
            if not raw or len(raw) > max_bytes:
                return None
            return f"data:{mime};base64,{base64.b64encode(raw).decode('ascii')}"
        except OSError:
            return None


ASSET_STORE = AssistantAssetStore()
