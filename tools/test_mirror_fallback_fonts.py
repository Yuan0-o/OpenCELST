#!/usr/bin/env python3
"""Unit tests for tools/mirror_fallback_fonts.py (pure stdlib, mocked network)."""
from __future__ import annotations

import io
import sys
import tempfile
import unittest
import urllib.error
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

ROOT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT_DIR / "tools"))

import mirror_fallback_fonts as mff  # noqa: E402


class _FakeResponse:
    def __init__(self, data: bytes) -> None:
        self._data = data

    def read(self) -> bytes:
        return self._data

    def __enter__(self) -> _FakeResponse:
        return self

    def __exit__(self, *args: object) -> None:
        return None


class MirrorFallbackFontsTests(unittest.TestCase):
    def test_extract_fallback_font_paths_filters_dedups_and_sorts(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            js = Path(td) / "main.dart.js"
            js.write_text(
                "\n".join(
                    [
                        'a="notosanssc/v36/k3kCo84MPvpLmixcA63oeALhLIiP-Q.ttf";',
                        'b="notosanssc/v36/k3kCo84MPvpLmixcA63oeALhLIiP-Q.ttf";',
                        "c='notosans/latest/NotoSans-Regular.woff2';",
                        'd="e/notoemoji/15.1.0/emoji.otf";',
                        'e="notosansarabic/v18/ignored.ttf";',
                        'f="notosans/v1/badext.eot";',
                        'g="notosansmath/v15/math.ttf";',
                        'h="notosanssymbols2/v24/sym2.ttf";',
                    ]
                ),
                encoding="utf-8",
            )
            paths = mff.extract_fallback_font_paths(js)
            self.assertEqual(
                paths,
                [
                    "e/notoemoji/15.1.0/emoji.otf",
                    "notosans/latest/NotoSans-Regular.woff2",
                    "notosansmath/v15/math.ttf",
                    "notosanssc/v36/k3kCo84MPvpLmixcA63oeALhLIiP-Q.ttf",
                    "notosanssymbols2/v24/sym2.ttf",
                ],
            )
            custom = mff.extract_fallback_font_paths(js, prefixes=("notosansarabic/",))
            self.assertEqual(custom, ["notosansarabic/v18/ignored.ttf"])

    def test_download_one_exists_cache_downloaded_and_retry(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            dest_root = Path(td) / "out"
            cache_dir = Path(td) / "cache"
            rel_exists = "notosans/v1/exists.ttf"
            existing = dest_root / rel_exists
            existing.parent.mkdir(parents=True, exist_ok=True)
            existing.write_bytes(b"already-here")
            with mock.patch("urllib.request.urlopen") as m_open:
                self.assertEqual(
                    mff._download_one(rel_exists, dest_root, cache_dir, "https://example.test/s/", 5),
                    (rel_exists, "exists"),
                )
                m_open.assert_not_called()

            rel_cached = "notosans/v1/cached.ttf"
            cached = cache_dir / rel_cached
            cached.parent.mkdir(parents=True, exist_ok=True)
            cached.write_bytes(b"cached-font-bytes")
            with mock.patch("urllib.request.urlopen") as m_open:
                self.assertEqual(
                    mff._download_one(rel_cached, dest_root, cache_dir, "https://example.test/s/", 5),
                    (rel_cached, "cache"),
                )
                self.assertEqual((dest_root / rel_cached).read_bytes(), b"cached-font-bytes")
                m_open.assert_not_called()

            rel_dl = "notosans/v1/new.ttf"
            calls = {"n": 0}

            def _flaky_open(req: object, timeout: int = 5) -> _FakeResponse:
                calls["n"] += 1
                if calls["n"] == 1:
                    raise urllib.error.URLError("transient reset")
                if calls["n"] == 2:
                    return _FakeResponse(b"")  # empty response triggers retry
                return _FakeResponse(b"fresh-font-data")

            with mock.patch("urllib.request.urlopen", side_effect=_flaky_open):
                res = mff._download_one(rel_dl, dest_root, cache_dir, "https://example.test/s/", 5)
            self.assertEqual(res, (rel_dl, "downloaded"))
            self.assertEqual(calls["n"], 3)
            self.assertEqual((dest_root / rel_dl).read_bytes(), b"fresh-font-data")
            self.assertEqual((cache_dir / rel_dl).read_bytes(), b"fresh-font-data")
            self.assertFalse((dest_root / "notosans/v1/new.ttf.tmp").exists())

            rel_fail = "notosans/v1/fail.ttf"
            with mock.patch("urllib.request.urlopen", side_effect=urllib.error.URLError("down")):
                with self.assertRaises(RuntimeError) as ctx:
                    mff._download_one(rel_fail, dest_root, None, "https://example.test/s/", 5)
            self.assertIn("Failed to mirror", str(ctx.exception))

    def test_mirror_fallback_fonts_missing_empty_and_mixed(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            web_dir = Path(td) / "web"
            web_dir.mkdir()
            with self.assertRaises(FileNotFoundError):
                mff.mirror_fallback_fonts(web_dir)

            main_js = web_dir / "main.dart.js"
            main_js.write_text('var x = "roboto/v1/skip.ttf";', encoding="utf-8")
            self.assertEqual(
                mff.mirror_fallback_fonts(web_dir),
                {"total": 0, "downloaded": 0, "cache": 0, "exists": 0},
            )

            cache_dir = Path(td) / "cache"
            main_js.write_text(
                'a="notosans/v1/a.ttf"; b="notosans/v1/b.ttf"; c="notosans/v1/c.ttf";',
                encoding="utf-8",
            )
            a_dest = web_dir / "fonts" / "fallback" / "notosans/v1/a.ttf"
            a_dest.parent.mkdir(parents=True, exist_ok=True)
            a_dest.write_bytes(b"a")

            b_cache = cache_dir / "notosans/v1/b.ttf"
            b_cache.parent.mkdir(parents=True, exist_ok=True)
            b_cache.write_bytes(b"b")

            with mock.patch("urllib.request.urlopen", return_value=_FakeResponse(b"c")):
                counts = mff.mirror_fallback_fonts(
                    web_dir,
                    cache_dir=cache_dir,
                    base_url="https://fonts.example/s",
                    workers=2,
                    timeout=5,
                )
            self.assertEqual(counts, {"total": 3, "downloaded": 1, "cache": 1, "exists": 1})
            self.assertEqual((web_dir / "fonts/fallback/notosans/v1/c.ttf").read_bytes(), b"c")

    def test_main_cli_prints_summary(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            web_dir = Path(td) / "web"
            web_dir.mkdir()
            cache_dir = Path(td) / "cache"
            (web_dir / "main.dart.js").write_text('x="notosanssc/v1/font.otf";', encoding="utf-8")
            buf = io.StringIO()
            with mock.patch("urllib.request.urlopen", return_value=_FakeResponse(b"otf-bytes")):
                with redirect_stdout(buf):
                    rc = mff.main(
                        [
                            "--web-dir",
                            str(web_dir),
                            "--cache-dir",
                            str(cache_dir),
                            "--base-url",
                            "https://mirror.example/s",
                            "--workers",
                            "1",
                            "--timeout",
                            "7",
                        ]
                    )
            self.assertEqual(rc, 0)
            self.assertIn("[mirror_fallback_fonts OK] total=1 downloaded=1 cache=0 exists=0", buf.getvalue())


if __name__ == "__main__":
    unittest.main(verbosity=2)
