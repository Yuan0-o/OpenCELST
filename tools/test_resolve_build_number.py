#!/usr/bin/env python3
"""Unit tests for tools/resolve_build_number.py."""
from __future__ import annotations

import io
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

TOOLS_DIR = Path(__file__).resolve().parent
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

import resolve_build_number as mod  # noqa: E402


class ResolveBuildNumberTest(unittest.TestCase):
    def test_normal_increment(self) -> None:
        self.assertEqual(mod.resolve_build_number(run_number=72, prev_build=1), 72)

    def test_rerun_strictly_increments(self) -> None:
        self.assertEqual(mod.resolve_build_number(run_number=72, prev_build=72), 73)
        self.assertEqual(mod.resolve_build_number(run_number=5, prev_build=100), 101)

    def test_minimum_is_two(self) -> None:
        self.assertEqual(mod.resolve_build_number(run_number=1, prev_build=1), 2)
        self.assertEqual(mod.resolve_build_number(run_number=0, prev_build=0), 2)

    def test_extract_marker_from_notes(self) -> None:
        notes = "Release notes\n<!-- opencelst-build-number:88 -->\n"
        self.assertEqual(mod.extract_prev_build_from_notes(notes), 88)

    def test_extract_fallback_build_hash(self) -> None:
        notes = "OpenCELST v0.0.1 (Build #42)"
        self.assertEqual(mod.extract_prev_build_from_notes(notes), 42)

    def test_extract_defaults_to_one_when_absent(self) -> None:
        self.assertEqual(mod.extract_prev_build_from_notes("No marker here."), 1)
        self.assertEqual(mod.extract_prev_build_from_notes(""), 1)

    def test_upper_bound_validation(self) -> None:
        with self.assertRaises(ValueError):
            mod.resolve_build_number(run_number=65001, prev_build=1)
        with self.assertRaises(ValueError):
            mod.resolve_build_number(run_number=10, prev_build=65000)
        self.assertEqual(mod.resolve_build_number(run_number=65000, prev_build=1), 65000)

    def test_github_output_written(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            out_file = Path(td) / "gh_output.txt"
            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = mod.main([
                    "--run-number", "72",
                    "--prev-notes", "hello <!-- opencelst-build-number:72 -->",
                    "--github-output", str(out_file),
                ])
            self.assertEqual(rc, 0)
            self.assertEqual(buf.getvalue().strip(), "73")
            content = out_file.read_text(encoding="utf-8")
            self.assertIn("build_number=73\n", content)
            self.assertIn("prev_build_number=72\n", content)

    def test_repo_query_fallback_when_gh_fails(self) -> None:
        failed = mock.Mock(returncode=1, stdout="", stderr="release not found")
        with mock.patch.object(mod.subprocess, "run", return_value=failed):
            notes = mod.query_latest_release_notes("Yuan0-o/OpenCELST")
        self.assertEqual(notes, "")
        self.assertEqual(mod.extract_prev_build_from_notes(notes), 1)

    def test_query_max_prev_build_across_tags(self) -> None:
        def fake_query(repo: str, tag: str = "latest") -> str:
            if tag == "latest":
                return "<!-- opencelst-build-number:146 -->"
            if tag == "preview":
                return "<!-- opencelst-build-number:150 -->"
            return ""

        with mock.patch.object(mod, "query_release_notes", side_effect=fake_query):
            self.assertEqual(mod.query_max_prev_build("Yuan0-o/OpenCELST", ["latest", "preview"]), 150)

        with mock.patch.object(
            mod,
            "query_release_notes",
            side_effect=lambda repo, tag="latest": "<!-- opencelst-build-number:146 -->" if tag == "latest" else "",
        ):
            self.assertEqual(mod.query_max_prev_build("Yuan0-o/OpenCELST", ["latest", "preview"]), 146)

        self.assertEqual(mod.query_max_prev_build("Yuan0-o/OpenCELST", []), 1)

    def test_cli_uses_release_tags(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            out_file = Path(td) / "gh_output.txt"
            buf = io.StringIO()
            with mock.patch.object(mod, "query_max_prev_build", return_value=150) as mocked:
                with redirect_stdout(buf):
                    rc = mod.main([
                        "--run-number", "120",
                        "--repo", "Yuan0-o/OpenCELST",
                        "--release-tag", "latest",
                        "--release-tag", "preview",
                        "--github-output", str(out_file),
                    ])
            self.assertEqual(rc, 0)
            mocked.assert_called_once_with("Yuan0-o/OpenCELST", ["latest", "preview"])
            self.assertEqual(buf.getvalue().strip(), "151")
            content = out_file.read_text(encoding="utf-8")
            self.assertIn("build_number=151\n", content)
            self.assertIn("prev_build_number=150\n", content)


if __name__ == "__main__":
    unittest.main()
