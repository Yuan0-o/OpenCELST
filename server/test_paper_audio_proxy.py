#!/usr/bin/env python3
"""Regression tests for /api/media/paper-audio/{paper_id}/{part} canonical part routing."""
from __future__ import annotations

import ast
import sys
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
APP_PY = REPO_ROOT / "server" / "app.py"


def _load_helper(name: str):
    """Load a pure helper function from server/app.py without requiring FastAPI/optional deps."""
    tree = ast.parse(APP_PY.read_text(encoding="utf-8"), filename=str(APP_PY))
    for node in tree.body:
        if isinstance(node, ast.FunctionDef) and node.name == name:
            mod = ast.Module(body=[node], type_ignores=[])
            ns: dict = {}
            exec(compile(mod, str(APP_PY), "exec"), ns)
            return ns[name]
    raise AssertionError(f"{name} not found in server/app.py")


class PaperAudioProxyPartRoutingTest(unittest.TestCase):
    def test_append_r2_cache_buster(self) -> None:
        fn = _load_helper("_append_r2_cache_buster")
        self.assertEqual(
            fn("https://download.opencelst.cv/exercises/2026-12-30/a.zip", {"sizeBytes": 1268318}),
            "https://download.opencelst.cv/exercises/2026-12-30/a.zip?v=1268318",
        )
        self.assertEqual(
            fn("https://download.opencelst.cv/exercises/a.zip?sig=1", {"sizeBytes": 123}),
            "https://download.opencelst.cv/exercises/a.zip?sig=1",
        )
        self.assertEqual(
            fn("https://download.opencelst.cv/exercises/a.zip", {"sizeBytes": 0}),
            "https://download.opencelst.cv/exercises/a.zip",
        )

    def test_canonical_part_mapping_exact(self) -> None:
        fn = _load_helper("_canonical_paper_audio_part")
        self.assertEqual(fn("partA"), "partA")
        self.assertEqual(fn("parta"), "partA")
        self.assertEqual(fn("part_a"), "partA")
        self.assertEqual(fn("partB"), "partB")
        self.assertEqual(fn("partb"), "partB")
        self.assertEqual(fn("part_b"), "partB")
        self.assertEqual(fn("partC"), "partC")
        self.assertEqual(fn("partc"), "partC")
        self.assertEqual(fn("part_c"), "partC")
        self.assertEqual(fn("  PartB  "), "partB")
        for bad in ("", "partD", "part_ab", "all", "../partA", "audio"):
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError):
                    fn(bad)

    def test_route_serves_partb_and_partc_instead_of_parta(self) -> None:
        try:
            from fastapi.testclient import TestClient  # type: ignore
        except Exception:
            self.skipTest("fastapi TestClient not installed")
        if str(REPO_ROOT) not in sys.path:
            sys.path.insert(0, str(REPO_ROOT))
        import os
        import tempfile
        from unittest import mock

        from server import app as server_app  # type: ignore

        with tempfile.TemporaryDirectory() as td:
            media_root = Path(td)
            pdir = media_root / "papers" / "2023-A"
            pdir.mkdir(parents=True, exist_ok=True)
            b_bytes = b"\x00\x00\x00\x1cftypM4A " + b"B" * 2048
            c_bytes = b"\x00\x00\x00\x1cftypM4A " + b"C" * 2048
            (pdir / "partB.m4a").write_bytes(b_bytes)
            (pdir / "partC.m4a").write_bytes(c_bytes)

            with mock.patch.dict(os.environ, {"OPENCELST_MEDIA_DIR": str(media_root)}):
                client = TestClient(server_app.app)
                rb = client.get("/api/media/paper-audio/2023-A/partB")
                self.assertEqual(rb.status_code, 200)
                self.assertEqual(rb.content, b_bytes)

                rc = client.get("/api/media/paper-audio/2023-A/partC")
                self.assertEqual(rc.status_code, 200)
                self.assertEqual(rc.content, c_bytes)

                rbad = client.get("/api/media/paper-audio/2023-A/partD")
                self.assertEqual(rbad.status_code, 400)


if __name__ == "__main__":
    unittest.main()
