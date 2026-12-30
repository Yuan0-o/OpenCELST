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
import io
import json
import mimetypes
import os
import re
import threading
import time
import xml.etree.ElementTree as ET
import zipfile
import zlib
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

_DOCX_MIME = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
_PPTX_MIME = "application/vnd.openxmlformats-officedocument.presentationml.presentation"
_XLSX_MIME = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"

_MAX_ZIP_ENTRY_BYTES = 4 * 1024 * 1024
_MAX_PDF_STREAM_OUT_BYTES = 4 * 1024 * 1024
_MAX_PDF_STREAMS = 64
_PDF_STREAM_RE = re.compile(rb"stream(?:\r\n|\n|\r)(.*?)(?:\r\n|\n|\r)?endstream", re.DOTALL)
_PDF_TJ_STR_RE = re.compile(r"\(([^()\\]*(?:\\.[^()\\]*)*)\)\s*Tj")
_PDF_TJ_ARR_RE = re.compile(r"\[(.*?)\]\s*TJ", re.DOTALL)
_PDF_TOKEN_RE = re.compile(r"\(([^()\\]*(?:\\.[^()\\]*)*)\)|<([0-9A-Fa-f\s]+)>")


def _xml_local(tag: str) -> str:
    if "}" in tag:
        return tag.rsplit("}", 1)[-1]
    return tag


def _read_zip_member_capped(zf: zipfile.ZipFile, name: str, max_bytes: int = _MAX_ZIP_ENTRY_BYTES) -> Optional[bytes]:
    try:
        info = zf.getinfo(name)
        if info.file_size > max_bytes * 4:
            return None
        with zf.open(info, "r") as fh:
            data = fh.read(max_bytes + 1)
        if len(data) > max_bytes:
            return None
        return data
    except Exception:
        return None


def _extract_docx_text(path: Path, max_chars: int) -> str:
    try:
        with zipfile.ZipFile(path, "r") as zf:
            xml_bytes = _read_zip_member_capped(zf, "word/document.xml")
            if not xml_bytes:
                return ""
        root = ET.fromstring(xml_bytes)
        paragraphs: list[str] = []
        total = 0
        for elem in root.iter():
            if _xml_local(elem.tag) == "p":
                parts = [
                    node.text
                    for node in elem.iter()
                    if _xml_local(node.tag) == "t" and node.text
                ]
                line = "".join(parts).strip()
                if line:
                    paragraphs.append(line)
                    total += len(line) + 1
                    if total >= max_chars * 2:
                        break
        return "\n".join(paragraphs).strip()
    except Exception:
        return ""


def _extract_pptx_text(path: Path, max_chars: int) -> str:
    try:
        with zipfile.ZipFile(path, "r") as zf:
            slides = sorted(
                n for n in zf.namelist()
                if re.match(r"^ppt/slides/slide\d+\.xml$", n)
            )
            chunks: list[str] = []
            total = 0
            for idx, sname in enumerate(slides[:100], 1):
                xml_bytes = _read_zip_member_capped(zf, sname)
                if not xml_bytes:
                    continue
                try:
                    root = ET.fromstring(xml_bytes)
                except ET.ParseError:
                    continue
                texts = [
                    node.text.strip()
                    for node in root.iter()
                    if _xml_local(node.tag) == "t" and node.text and node.text.strip()
                ]
                if texts:
                    block = f"[第 {idx} 页] " + " ".join(texts)
                    chunks.append(block)
                    total += len(block) + 1
                    if total >= max_chars * 2:
                        break
        return "\n".join(chunks).strip()
    except Exception:
        return ""


def _extract_xlsx_text(path: Path, max_chars: int) -> str:
    try:
        with zipfile.ZipFile(path, "r") as zf:
            shared: list[str] = []
            ss_bytes = _read_zip_member_capped(zf, "xl/sharedStrings.xml")
            if ss_bytes:
                try:
                    ss_root = ET.fromstring(ss_bytes)
                    for si in ss_root.iter():
                        if _xml_local(si.tag) == "si":
                            parts = [
                                t.text for t in si.iter()
                                if _xml_local(t.tag) == "t" and t.text
                            ]
                            shared.append("".join(parts))
                except ET.ParseError:
                    pass
            sheets = sorted(
                n for n in zf.namelist()
                if re.match(r"^xl/worksheets/sheet\d+\.xml$", n)
            )
            lines: list[str] = []
            total = 0
            for idx, sname in enumerate(sheets[:20], 1):
                xml_bytes = _read_zip_member_capped(zf, sname)
                if not xml_bytes:
                    continue
                try:
                    root = ET.fromstring(xml_bytes)
                except ET.ParseError:
                    continue
                sheet_rows: list[str] = []
                for row in root.iter():
                    if _xml_local(row.tag) != "row":
                        continue
                    cells: list[str] = []
                    for c in row:
                        if _xml_local(c.tag) != "c":
                            continue
                        ctype = c.attrib.get("t", "")
                        val = ""
                        if ctype == "s":
                            for child in c:
                                if _xml_local(child.tag) == "v" and child.text is not None:
                                    try:
                                        val = shared[int(child.text.strip())]
                                    except (ValueError, IndexError):
                                        val = ""
                                    break
                        elif ctype == "inlineStr":
                            parts = [
                                t.text for t in c.iter()
                                if _xml_local(t.tag) == "t" and t.text
                            ]
                            val = "".join(parts)
                        else:
                            for child in c:
                                if _xml_local(child.tag) == "v" and child.text is not None:
                                    val = child.text.strip()
                                    break
                        if val:
                            cells.append(val.strip())
                    if cells:
                        line = " | ".join(cells)
                        sheet_rows.append(line)
                        total += len(line) + 1
                        if total >= max_chars * 2:
                            break
                if sheet_rows:
                    lines.append(f"[工作表 {idx}]\n" + "\n".join(sheet_rows))
                if total >= max_chars * 2:
                    break
        return "\n\n".join(lines).strip()
    except Exception:
        return ""


def _unescape_pdf_literal(raw: str) -> str:
    out: list[str] = []
    i = 0
    n = len(raw)
    escapes = {"n": "\n", "r": "\r", "t": "\t", "b": "\b", "f": "\f", "(": "(", ")": ")", "\\": "\\"}
    while i < n:
        ch = raw[i]
        if ch == "\\" and i + 1 < n:
            nxt = raw[i + 1]
            if nxt in escapes:
                out.append(escapes[nxt])
                i += 2
                continue
            if nxt in "01234567":
                oct_digits = nxt
                j = i + 2
                while j < n and len(oct_digits) < 3 and raw[j] in "01234567":
                    oct_digits += raw[j]
                    j += 1
                try:
                    out.append(chr(int(oct_digits, 8)))
                except ValueError:
                    pass
                i = j
                continue
            if nxt in "\r\n":
                i += 2
                continue
            out.append(nxt)
            i += 2
        else:
            out.append(ch)
            i += 1
    return "".join(out)


def _decode_pdf_hex(raw_hex: str) -> str:
    clean = re.sub(r"\s+", "", raw_hex or "")
    if len(clean) % 2 == 1:
        clean += "0"
    try:
        b = bytes.fromhex(clean)
    except ValueError:
        return ""
    if b.startswith(b"\xfe\xff"):
        return b[2:].decode("utf-16-be", errors="ignore")
    if len(b) >= 2 and b[0] == 0:
        return b.decode("utf-16-be", errors="ignore")
    return b.decode("latin-1", errors="ignore")


def _extract_pdf_text(path: Path, max_chars: int) -> str:
    # 1) Prefer pypdf if installed in runtime venv.
    try:
        from pypdf import PdfReader  # type: ignore

        reader = PdfReader(str(path))
        parts: list[str] = []
        total = 0
        for page in reader.pages[:50]:
            txt = (page.extract_text() or "").strip()
            if txt:
                parts.append(txt)
                total += len(txt) + 1
                if total >= max_chars * 2:
                    break
        joined = "\n\n".join(parts).strip()
        if joined:
            return joined
    except Exception:
        pass

    # 2) Pure-stdlib fallback: scan compressed/plain streams for Tj / TJ runs.
    try:
        raw = path.read_bytes()
    except OSError:
        return ""
    if not raw or len(raw) > MAX_FILE_BYTES:
        return ""
    pieces: list[str] = []
    total = 0
    for idx, match in enumerate(_PDF_STREAM_RE.finditer(raw)):
        if idx >= _MAX_PDF_STREAMS or total >= max_chars * 2:
            break
        blob = match.group(1)
        if not blob:
            continue
        decoded_bytes: Optional[bytes] = None
        try:
            decomp = zlib.decompressobj()
            out_b = decomp.decompress(blob, _MAX_PDF_STREAM_OUT_BYTES + 1)
            if len(out_b) <= _MAX_PDF_STREAM_OUT_BYTES:
                decoded_bytes = out_b
        except zlib.error:
            if len(blob) <= _MAX_PDF_STREAM_OUT_BYTES:
                decoded_bytes = blob
        if not decoded_bytes:
            continue
        text_src = decoded_bytes.decode("latin-1", errors="ignore")
        if "Tj" not in text_src and "TJ" not in text_src:
            continue
        line_buf: list[str] = []
        for m in _PDF_TJ_STR_RE.finditer(text_src):
            s = _unescape_pdf_literal(m.group(1))
            if s:
                line_buf.append(s)
        for m in _PDF_TJ_ARR_RE.finditer(text_src):
            arr_parts: list[str] = []
            for tm in _PDF_TOKEN_RE.finditer(m.group(1)):
                if tm.group(1) is not None:
                    arr_parts.append(_unescape_pdf_literal(tm.group(1)))
                elif tm.group(2) is not None:
                    arr_parts.append(_decode_pdf_hex(tm.group(2)))
            joined_arr = "".join(arr_parts).strip()
            if joined_arr:
                line_buf.append(joined_arr)
        chunk = " ".join(p.strip() for p in line_buf if p.strip())
        # Filter out pure binary noise
        if chunk and any(ch.isalnum() or "\u4e00" <= ch <= "\u9fff" for ch in chunk):
            pieces.append(chunk)
            total += len(chunk) + 1
    result = "\n".join(pieces).strip()
    if len(result) < 3:
        return ""
    return result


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

    def purge_owner(self, owner_id: str) -> int:
        """Delete all stored attachment files and directory for a user."""
        import shutil

        owner = str(owner_id or "").strip()
        if not owner:
            return 0
        owner_dir = self._owner_dir(owner)
        removed = 0
        with self._lock:
            if not owner_dir.is_dir():
                return 0
            try:
                removed = sum(1 for p in owner_dir.iterdir() if p.is_file())
            except OSError:
                removed = 0
            shutil.rmtree(owner_dir, ignore_errors=True)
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
        if ext == "docx" or mime == _DOCX_MIME:
            text = _extract_docx_text(path, max_chars)
            if text:
                if len(text) > max_chars:
                    text = text[:max_chars] + "\n…（内容已截断）"
                return f"[附件文件：{name} ({mime}, {size} B)]\n{text}"
            return f"[附件文件：{name} ({mime}, {size} B)]（Word 文档未能提取到可读文字）"
        if ext == "pptx" or mime == _PPTX_MIME:
            text = _extract_pptx_text(path, max_chars)
            if text:
                if len(text) > max_chars:
                    text = text[:max_chars] + "\n…（内容已截断）"
                return f"[附件文件：{name} ({mime}, {size} B)]\n{text}"
            return f"[附件文件：{name} ({mime}, {size} B)]（演示文稿未能提取到可读文字）"
        if ext == "xlsx" or mime == _XLSX_MIME:
            text = _extract_xlsx_text(path, max_chars)
            if text:
                if len(text) > max_chars:
                    text = text[:max_chars] + "\n…（内容已截断）"
                return f"[附件文件：{name} ({mime}, {size} B)]\n{text}"
            return f"[附件文件：{name} ({mime}, {size} B)]（表格未能提取到可读内容）"
        if ext == "pdf" or mime == "application/pdf":
            text = _extract_pdf_text(path, max_chars)
            if text:
                if len(text) > max_chars:
                    text = text[:max_chars] + "\n…（内容已截断）"
                return f"[附件文件：{name} ({mime}, {size} B)]\n{text}"
            return f"[附件文件：{name} ({mime}, {size} B)]（PDF 未提取到可读文字，可能为扫描件或加密文档）"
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

    def prepare_image_for_llm(
        self,
        meta: dict[str, Any],
        path: Path,
        *,
        max_bytes: int = 4 * 1024 * 1024,
        max_dim: int = 2048,
    ) -> Optional[tuple[str, str]]:
        """Return ``(mime, base64_str)`` for safe multimodal images.

        Fast-path returns safe inline image bytes directly when within ``max_bytes``.
        If oversized or another raster image type (e.g. BMP/TIFF), lazily uses Pillow
        to downscale within ``max_dim`` and re-encode as JPEG. Rejects SVG.
        """
        if not bool(meta.get("isImage")):
            return None
        mime = str(meta.get("mimeType") or "").split(";")[0].strip().lower()
        if mime == "image/svg+xml" or not mime.startswith("image/"):
            return None
        try:
            if not path.is_file() or path.stat().st_size > MAX_FILE_BYTES:
                return None
            raw = path.read_bytes()
        except OSError:
            return None
        if not raw or len(raw) > MAX_FILE_BYTES:
            return None
        if mime in _SAFE_INLINE_IMAGE_MIMES and len(raw) <= max_bytes:
            return mime, base64.b64encode(raw).decode("ascii")
        # Try downscaling / converting via Pillow when available.
        try:
            from PIL import Image, ImageOps  # type: ignore

            with Image.open(io.BytesIO(raw)) as img:
                img = ImageOps.exif_transpose(img)
                if img.mode not in ("RGB", "L"):
                    img = img.convert("RGB")
                img.thumbnail((max_dim, max_dim))
                for quality in (85, 70):
                    buf = io.BytesIO()
                    img.save(buf, format="JPEG", quality=quality, optimize=True)
                    encoded = buf.getvalue()
                    if 0 < len(encoded) <= max_bytes:
                        return "image/jpeg", base64.b64encode(encoded).decode("ascii")
        except Exception:
            return None
        return None


ASSET_STORE = AssistantAssetStore()
