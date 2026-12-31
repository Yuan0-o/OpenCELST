#!/usr/bin/env python3
"""Unit tests for tools/check_font_coverage.py and tools/mirror_fallback_fonts.py."""
from __future__ import annotations

import functools
import http.server
import sys
import tempfile
import threading
import unittest
from pathlib import Path

TOOLS_DIR = Path(__file__).resolve().parent
ROOT_DIR = TOOLS_DIR.parent
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

import check_font_coverage as cov_mod  # noqa: E402
import mirror_fallback_fonts as mirror_mod  # noqa: E402


class FontCoverageAndMirrorTests(unittest.TestCase):
    def test_repo_font_coverage_passes(self) -> None:
        total, bmp = cov_mod.verify_font_coverage(ROOT_DIR)
        self.assertGreater(total, 8000)
        self.assertGreater(bmp, 8000)

        # Spot check critical IPA, circled digits, and dingbat characters in bitmap
        bitmap_cps = cov_mod.load_coverage_bitmap(
            ROOT_DIR / "assets" / "fonts" / "core_coverage.bin"
        )
        for ch in "§ŋɒɔəɜɪʃʊʌʒː✔✓✗①②③广东省高考英语听说模拟":
            self.assertIn(ord(ch), bitmap_cps, f"Missing {ch!r} (U+{ord(ch):04X}) in core_coverage.bin")

    def test_extract_and_mirror_fallback_fonts_from_local_server(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            upstream = tmp / "upstream"
            web_dir = tmp / "web"
            cache_dir = tmp / "cache"
            web_dir.mkdir()

            sample_rel = "notosanssc/v39/sample_shard.woff2"
            sym_rel = "notosanssymbols2/v25/sample_sym.woff2"
            ignored_rel = "notosanscarian/v17/ignored.woff2"

            for rel, payload in (
                (sample_rel, b"wOF2-cjk-shard"),
                (sym_rel, b"wOF2-sym-shard"),
            ):
                p = upstream / rel
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_bytes(payload)

            (web_dir / "main.dart.js").write_text(
                f'var a=["{sample_rel}","{sym_rel}","{ignored_rel}"];',
                encoding="utf-8",
            )

            extracted = mirror_mod.extract_fallback_font_paths(web_dir / "main.dart.js")
            self.assertEqual(extracted, sorted([sample_rel, sym_rel]))

            handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=str(upstream))

            class _QuietServer(http.server.ThreadingHTTPServer):
                allow_reuse_address = True

            class _QuietHandler(http.server.SimpleHTTPRequestHandler):
                def log_message(self, format: str, *args: object) -> None:  # noqa: A002
                    pass

            quiet_handler = functools.partial(_QuietHandler, directory=str(upstream))
            server = _QuietServer(("127.1.0.0", 0), quiet_handler)
            port = server.server_address[1]
            t = threading.Thread(target=server.serve_forever, daemon=True)
            t.start()
            try:
                counts = mirror_mod.mirror_fallback_fonts(
                    web_dir,
                    cache_dir=cache_dir,
                    base_url=f"http://127.1.0.0:{port}/",
                    workers=2,
                )
                self.assertEqual(counts["total"], 2)
                self.assertEqual(counts["downloaded"], 2)
                self.assertEqual(
                    (web_dir / "fonts" / "fallback" / sample_rel).read_bytes(),
                    b"wOF2-cjk-shard",
                )
                self.assertEqual(
                    (web_dir / "fonts" / "fallback" / sym_rel).read_bytes(),
                    b"wOF2-sym-shard",
                )

                # Second mirror into fresh web_dir hits local cache
                web_dir2 = tmp / "web2"
                web_dir2.mkdir()
                (web_dir2 / "main.dart.js").write_text(
                    f'var a=["{sample_rel}","{sym_rel}"];',
                    encoding="utf-8",
                )
                counts2 = mirror_mod.mirror_fallback_fonts(
                    web_dir2,
                    cache_dir=cache_dir,
                    base_url="http://127.1.0.0:1/",
                    workers=2,
                )
                self.assertEqual(counts2["cache"], 2)
                self.assertEqual(counts2["downloaded"], 0)
            finally:
                server.shutdown()
                server.server_close()


if __name__ == "__main__":
    unittest.main()
