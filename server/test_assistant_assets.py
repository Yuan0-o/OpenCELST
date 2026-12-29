#!/usr/bin/env python3
"""Comprehensive unit tests for server/assistant_assets.py."""
from __future__ import annotations

import base64
import json
import os
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

_ROOT = Path(__file__).resolve().parent.parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from server import assistant_assets as aa  # noqa: E402


class AssistantAssetsHelpersTests(unittest.TestCase):
    def test_sanitize_filename_edge_cases(self) -> None:
        self.assertEqual(aa.sanitize_filename("../../etc/passwd"), "passwd")
        self.assertEqual(aa.sanitize_filename(r"C:\foo\bar\report.pdf"), "report.pdf")
        self.assertEqual(
            aa.sanitize_filename('a\x00b\x1fc\x7f<>:"|?*d.txt'),
            "a_b_c_d.txt",
        )
        self.assertEqual(aa.sanitize_filename(""), "attachment")
        self.assertEqual(aa.sanitize_filename("   ...  "), "attachment")
        self.assertEqual(aa.sanitize_filename("", fallback="file.bin"), "file.bin")
        # CJK / Unicode preserved
        self.assertEqual(aa.sanitize_filename("听力笔记_2026.md"), "听力笔记_2026.md")

        # >120 chars with short ext (<=12) preserves ext
        long_short_ext = "a" * 130 + ".markdown"
        res_short = aa.sanitize_filename(long_short_ext)
        self.assertTrue(res_short.endswith(".markdown"))
        self.assertEqual(len(res_short), 100 + 1 + len("markdown"))

        # >120 chars with long ext (>12) truncates to 120
        long_ext = "b" * 120 + ".superlongext123"
        res_long_ext = aa.sanitize_filename(long_ext)
        self.assertEqual(len(res_long_ext), 120)

        # >120 chars with no ext truncates to 120
        long_no_ext = "c" * 150
        self.assertEqual(len(aa.sanitize_filename(long_no_ext)), 120)

    def test_sanitize_mime(self) -> None:
        self.assertEqual(aa.sanitize_mime("Text/Plain; charset=utf-8", "note.txt"), "text/plain")
        self.assertEqual(aa.sanitize_mime("", "photo.png"), "image/png")
        self.assertEqual(aa.sanitize_mime("application/octet-stream", "doc.pdf"), "application/pdf")
        # Malformed or >100 chars falls back to guessed or octet-stream
        self.assertEqual(aa.sanitize_mime("notamime", "clip.mp4"), "video/mp4")
        self.assertEqual(aa.sanitize_mime("x" * 101 + "/y", "unknown.zzzzzz"), "x" * 101 + "/y")
        self.assertEqual(aa.sanitize_mime("", "unknown.zzzzzz"), "application/octet-stream")

    def test_is_safe_inline_mime(self) -> None:
        for safe in (
            "image/png",
            "image/jpeg",
            "image/gif",
            "image/webp",
            "image/avif",
            "application/pdf",
            "text/plain",
            "text/plain; charset=utf-8",
            "IMAGE/PNG; foo=bar",
        ):
            self.assertTrue(aa.is_safe_inline_mime(safe), msg=safe)
        for unsafe in (
            "text/html",
            "image/svg+xml",
            "application/javascript",
            "application/octet-stream",
            "",
        ):
            self.assertFalse(aa.is_safe_inline_mime(unsafe), msg=unsafe)

    def test_content_disposition_header(self) -> None:
        att = aa.content_disposition_header("中文报告.pdf", download=True)
        self.assertTrue(att.startswith('attachment; filename="'))
        self.assertIn("filename*=UTF-8''%E4%B8%AD%E6%96%87%E6%8A%A5%E5%91%8A.pdf", att)

        inl = aa.content_disposition_header('a"b.png', download=False)
        self.assertTrue(inl.startswith("inline; filename=\""))
        self.assertIn('filename="a_b.png"', inl)
        self.assertIn("filename*=UTF-8''a_b.png", inl)


class AssistantAssetStoreTests(unittest.TestCase):
    def test_save_get_delete_and_user_isolation(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            store = aa.AssistantAssetStore(Path(td))
            meta = store.save_asset("user-A", "note.txt", "text/plain", b"hello world")
            aid = meta["id"]
            self.assertRegex(aid, r"^ast_[a-f0-9]{32}$")
            self.assertNotIn("owner", meta)
            self.assertEqual(meta["url"], f"/api/assistant/attachments/{aid}")
            self.assertEqual(meta["downloadUrl"], f"/api/assistant/attachments/{aid}?download=1")
            self.assertFalse(meta["isImage"])

            got = store.get_asset("user-A", aid)
            self.assertIsNotNone(got)
            assert got is not None
            raw_meta, bin_path = got
            self.assertEqual(bin_path.read_bytes(), b"hello world")
            self.assertIn("owner", raw_meta)
            self.assertNotIn("owner", store.public_meta(raw_meta))

            # Another user cannot read or delete
            self.assertIsNone(store.get_asset("user-B", aid))
            self.assertFalse(store.delete_asset("user-B", aid))

            # Invalid / traversal asset IDs rejected
            for bad_id in ("", "../" + aid, "ast_short", "ast_" + "z" * 32):
                self.assertIsNone(store.get_asset("user-A", bad_id), msg=bad_id)
                self.assertFalse(store.delete_asset("user-A", bad_id), msg=bad_id)

            self.assertTrue(store.delete_asset("user-A", aid))
            self.assertIsNone(store.get_asset("user-A", aid))
            self.assertFalse(store.delete_asset("user-A", aid))

    def test_save_asset_validation_errors(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            store = aa.AssistantAssetStore(Path(td))
            with self.assertRaises(ValueError):
                store.save_asset("   ", "a.txt", "text/plain", b"hi")
            with self.assertRaises(ValueError):
                store.save_asset("u1", "a.txt", "text/plain", "not-bytes")  # type: ignore[arg-type]
            with self.assertRaises(ValueError):
                store.save_asset("u1", "a.txt", "text/plain", b"")
            with mock.patch.object(aa, "MAX_FILE_BYTES", 64):
                with self.assertRaises(ValueError):
                    store.save_asset("u1", "big.bin", "application/octet-stream", b"x" * 65)
                ok = store.save_asset("u1", "fit.bin", "application/octet-stream", b"x" * 64)
                self.assertEqual(ok["size"], 64)

    def test_ttl_expiry_and_orphan_and_corrupt_meta_cleanup(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            store = aa.AssistantAssetStore(Path(td))
            meta = store.save_asset("u1", "old.txt", "text/plain", b"stale")
            aid = meta["id"]
            owner_dir = store._owner_dir("u1")
            meta_path = owner_dir / f"{aid}.json"
            bin_path = owner_dir / f"{aid}.bin"

            # Backdate beyond ASSET_TTL_SEC -> get_asset deletes and returns None
            data = json.loads(meta_path.read_text(encoding="utf-8"))
            data["createdAtEpoch"] = time.time() - aa.ASSET_TTL_SEC - 10
            meta_path.write_text(json.dumps(data), encoding="utf-8")
            self.assertIsNone(store.get_asset("u1", aid))
            self.assertFalse(meta_path.exists())
            self.assertFalse(bin_path.exists())

            # Create orphan json (no .bin) and corrupt json -> cleaned up without crashing
            orphan_meta = owner_dir / f"ast_{'0' * 32}.json"
            orphan_meta.write_text(json.dumps({"createdAtEpoch": time.time()}), encoding="utf-8")
            corrupt_meta = owner_dir / f"ast_{'1' * 32}.json"
            corrupt_meta.write_text("{not-json", encoding="utf-8")
            corrupt_bin = owner_dir / f"ast_{'1' * 32}.bin"
            corrupt_bin.write_bytes(b"corrupt")

            with store._lock:
                store._evict_user_locked(owner_dir, incoming_size=0)
            self.assertFalse(orphan_meta.exists())
            self.assertFalse(corrupt_meta.exists())
            self.assertFalse(corrupt_bin.exists())

    def test_lru_quota_eviction(self) -> None:
        with tempfile.TemporaryDirectory() as td, mock.patch.object(aa, "MAX_BYTES_PER_USER", 100):
            store = aa.AssistantAssetStore(Path(td))
            owner_dir = store._owner_dir("u1")

            m1 = store.save_asset("u1", "f1.txt", "text/plain", b"1" * 45)
            p1 = owner_dir / f"{m1['id']}.json"
            d1 = json.loads(p1.read_text(encoding="utf-8"))
            d1["createdAtEpoch"] = time.time() - 300
            p1.write_text(json.dumps(d1), encoding="utf-8")

            m2 = store.save_asset("u1", "f2.txt", "text/plain", b"2" * 45)
            p2 = owner_dir / f"{m2['id']}.json"
            d2 = json.loads(p2.read_text(encoding="utf-8"))
            d2["createdAtEpoch"] = time.time() - 200
            p2.write_text(json.dumps(d2), encoding="utf-8")

            # Third 45-byte upload pushes total to 135 > 100 -> oldest (m1) must be evicted
            m3 = store.save_asset("u1", "f3.txt", "text/plain", b"3" * 45)
            self.assertIsNone(store.get_asset("u1", m1["id"]))
            self.assertIsNotNone(store.get_asset("u1", m2["id"]))
            self.assertIsNotNone(store.get_asset("u1", m3["id"]))

    def test_extract_text_for_llm_and_image_data_uri(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            store = aa.AssistantAssetStore(Path(td))

            # Text / code extensions + invalid UTF-8 + truncation
            m_py = store.save_asset("u1", "script.py", "application/octet-stream", b"print('hi')\xff\xfe")
            raw_py, path_py = store.get_asset("u1", m_py["id"])  # type: ignore[misc]
            out_py = store.extract_text_for_llm(raw_py, path_py)
            self.assertIn("script.py", out_py)
            self.assertIn("print('hi')", out_py)

            m_long = store.save_asset("u1", "essay.txt", "text/plain", ("word " * 200).encode("utf-8"))
            raw_long, path_long = store.get_asset("u1", m_long["id"])  # type: ignore[misc]
            out_long = store.extract_text_for_llm(raw_long, path_long, max_chars=50)
            self.assertIn("…（内容已截断）", out_long)

            # Missing file OSError fallback
            out_missing = store.extract_text_for_llm(raw_py, Path(td) / "nope.bin")
            self.assertIn("读取失败", out_missing)

            # Safe image vs SVG vs opaque binary
            png_bytes = b"\x89PNG\r\n\x1a\nfake"
            m_img = store.save_asset("u1", "pic.png", "image/png", png_bytes)
            raw_img, path_img = store.get_asset("u1", m_img["id"])  # type: ignore[misc]
            self.assertIn("图片附件：pic.png", store.extract_text_for_llm(raw_img, path_img))
            uri = store.image_data_uri(raw_img, path_img)
            self.assertEqual(uri, f"data:image/png;base64,{base64.b64encode(png_bytes).decode('ascii')}")
            self.assertIsNone(store.image_data_uri(raw_img, path_img, max_bytes=4))
            self.assertIsNone(store.image_data_uri(raw_img, Path(td) / "missing.png"))

            # SVG rejected by image_data_uri
            m_svg = store.save_asset("u1", "vec.svg", "image/svg+xml", b"<svg/>")
            raw_svg, path_svg = store.get_asset("u1", m_svg["id"])  # type: ignore[misc]
            self.assertIsNone(store.image_data_uri(raw_svg, path_svg))

            # Non-image binary
            m_bin = store.save_asset("u1", "data.bin", "application/octet-stream", b"\x00\x01\x02")
            raw_bin, path_bin = store.get_asset("u1", m_bin["id"])  # type: ignore[misc]
            self.assertEqual(
                store.extract_text_for_llm(raw_bin, path_bin),
                "[附件：data.bin (application/octet-stream, 3 B)]",
            )
            self.assertIsNone(store.image_data_uri(raw_bin, path_bin))

    def test_extract_office_and_pdf_documents_and_prepare_image(self) -> None:
        import io
        import zipfile
        import zlib

        with tempfile.TemporaryDirectory() as td:
            store = aa.AssistantAssetStore(Path(td))

            # DOCX
            docx_buf = io.BytesIO()
            with zipfile.ZipFile(docx_buf, "w") as zf:
                zf.writestr(
                    "word/document.xml",
                    '<?xml version="1.0" encoding="UTF-8"?>'
                    '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
                    '<w:body><w:p><w:r><w:t>Hello Word</w:t></w:r></w:p>'
                    '<w:p><w:r><w:t>高考英语听说</w:t></w:r></w:p></w:body></w:document>',
                )
            m_docx = store.save_asset(
                "u1",
                "essay.docx",
                "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                docx_buf.getvalue(),
            )
            out_docx = store.extract_text_for_llm(*store.get_asset("u1", m_docx["id"]))  # type: ignore[misc]
            self.assertIn("Hello Word", out_docx)
            self.assertIn("高考英语听说", out_docx)

            # PPTX
            pptx_buf = io.BytesIO()
            with zipfile.ZipFile(pptx_buf, "w") as zf:
                zf.writestr(
                    "ppt/slides/slide1.xml",
                    '<?xml version="1.0" encoding="UTF-8"?>'
                    '<p:sld xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main" '
                    'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main">'
                    '<p:cSld><p:spTree><p:sp><p:txBody><a:p><a:r><a:t>Slide One Tips</a:t></a:r></a:p>'
                    '</p:txBody></p:sp></p:spTree></p:cSld></p:sld>',
                )
            m_pptx = store.save_asset(
                "u1",
                "deck.pptx",
                "application/vnd.openxmlformats-officedocument.presentationml.presentation",
                pptx_buf.getvalue(),
            )
            out_pptx = store.extract_text_for_llm(*store.get_asset("u1", m_pptx["id"]))  # type: ignore[misc]
            self.assertIn("[第 1 页]", out_pptx)
            self.assertIn("Slide One Tips", out_pptx)

            # XLSX
            xlsx_buf = io.BytesIO()
            with zipfile.ZipFile(xlsx_buf, "w") as zf:
                zf.writestr(
                    "xl/sharedStrings.xml",
                    '<?xml version="1.0" encoding="UTF-8"?>'
                    '<sst xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
                    '<si><t>Part A</t></si><si><t>Score</t></si></sst>',
                )
                zf.writestr(
                    "xl/worksheets/sheet1.xml",
                    '<?xml version="1.0" encoding="UTF-8"?>'
                    '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
                    '<sheetData><row><c r="A1" t="s"><v>0</v></c><c r="B1" t="s"><v>1</v></c></row>'
                    '<row><c r="A2" t="inlineStr"><is><t>Mock 1</t></is></c><c r="B2"><v>18.5</v></c></row>'
                    '</sheetData></worksheet>',
                )
            m_xlsx = store.save_asset(
                "u1",
                "scores.xlsx",
                "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                xlsx_buf.getvalue(),
            )
            out_xlsx = store.extract_text_for_llm(*store.get_asset("u1", m_xlsx["id"]))  # type: ignore[misc]
            self.assertIn("[工作表 1]", out_xlsx)
            self.assertIn("Part A | Score", out_xlsx)
            self.assertIn("Mock 1 | 18.5", out_xlsx)

            # PDF (FlateDecode stream with Tj / TJ)
            pdf_stream = zlib.compress(b"BT /F1 12 Tf (Hello PDF World) Tj [(Exam) -20 (Tips)] TJ ET")
            pdf_bytes = b"%PDF-1.4\n1 0 obj<<>>stream\n" + pdf_stream + b"\nendstream\n%%EOF"
            m_pdf = store.save_asset("u1", "guide.pdf", "application/pdf", pdf_bytes)
            out_pdf = store.extract_text_for_llm(*store.get_asset("u1", m_pdf["id"]))  # type: ignore[misc]
            self.assertIn("Hello PDF World", out_pdf)
            self.assertIn("ExamTips", out_pdf)

            # Scanned / empty PDF fallback message
            m_pdf_empty = store.save_asset("u1", "scan.pdf", "application/pdf", b"%PDF-1.4\n%%EOF")
            out_pdf_empty = store.extract_text_for_llm(*store.get_asset("u1", m_pdf_empty["id"]))  # type: ignore[misc]
            self.assertIn("未提取到可读文字", out_pdf_empty)

            # prepare_image_for_llm: valid PNG, SVG rejected, oversized returns None without PIL
            png_bytes = b"\x89PNG\r\n\x1a\nfakeimg"
            m_png = store.save_asset("u1", "shot.png", "image/png", png_bytes)
            raw_png, path_png = store.get_asset("u1", m_png["id"])  # type: ignore[misc]
            prepared = store.prepare_image_for_llm(raw_png, path_png)
            self.assertIsNotNone(prepared)
            assert prepared is not None
            self.assertEqual(prepared[0], "image/png")
            self.assertEqual(base64.b64decode(prepared[1]), png_bytes)

            m_svg = store.save_asset("u1", "icon.svg", "image/svg+xml", b"<svg/>")
            self.assertIsNone(store.prepare_image_for_llm(*store.get_asset("u1", m_svg["id"])))  # type: ignore[misc]

            self.assertIsNone(store.prepare_image_for_llm(raw_png, path_png, max_bytes=4))

    def test_concurrent_operations_smoke(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            store = aa.AssistantAssetStore(Path(td))
            errors: list[Exception] = []

            def worker(idx: int) -> None:
                try:
                    for j in range(5):
                        meta = store.save_asset("shared", f"w{idx}_{j}.txt", "text/plain", f"{idx}-{j}".encode())
                        self.assertIsNotNone(store.get_asset("shared", meta["id"]))
                        self.assertTrue(store.delete_asset("shared", meta["id"]))
                except Exception as exc:  # noqa: BLE001
                    errors.append(exc)

            threads = [threading.Thread(target=worker, args=(i,)) for i in range(6)]
            for t in threads:
                t.start()
            for t in threads:
                t.join()
            self.assertEqual(errors, [])


if __name__ == "__main__":
    unittest.main()
