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
        notes = "OpenCELST v1.0.0 (Build #42)"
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

    def test_extract_max_build_from_releases(self) -> None:
        releases = [
            {"tag_name": "draft-v2", "draft": True, "body": "<!-- opencelst-build-number:999 -->"},
            {"tag_name": "preview", "draft": False, "body": "<!-- opencelst-build-number:240 -->"},
            {"tag_name": "v1.0.0", "draft": False, "body": "Build #235"},
            {"tag_name": "latest", "draft": False, "body": "<!-- opencelst-build-number:226 -->"},
            {"tag_name": "media-2016-2026", "draft": False, "body": "Media assets"},
        ]
        self.assertEqual(mod.extract_max_build_from_releases(releases), 240)
        self.assertEqual(mod.extract_max_build_from_releases([]), 1)

    def test_resolve_prev_release_tag(self) -> None:
        media_only = {
            "tag_name": "media-2016-2026",
            "name": "OpenCELST Media Pack",
            "draft": False,
            "prerelease": True,
            "assets": [{"name": "media-2016-2026.zip"}],
        }
        empty_preview = {
            "tag_name": "preview",
            "name": "OpenCELST Preview",
            "draft": False,
            "prerelease": True,
            "assets": [],
        }
        populated_preview = {
            "tag_name": "preview",
            "name": "OpenCELST v1.0.0-alpha",
            "draft": False,
            "prerelease": True,
            "assets": [{"name": "app-arm64-v8a-release.apk"}],
        }
        draft_v1 = {
            "tag_name": "v1.0.0",
            "name": "OpenCELST v1.0.0",
            "draft": True,
            "prerelease": False,
            "assets": [{"name": "app-arm64-v8a-release.apk"}],
        }
        legacy_latest = {
            "tag_name": "latest",
            "name": "OpenCELST v1.0.0",
            "draft": False,
            "prerelease": False,
            "assets": [{"name": "app-arm64-v8a-release.apk"}],
        }
        v1_stable = {
            "tag_name": "v1.0.0",
            "name": "OpenCELST v1.0.0",
            "draft": False,
            "prerelease": False,
            "assets": [{"name": "OpenCELST-Setup-x64.exe"}],
        }

        self.assertEqual(
            mod.resolve_prev_release_tag(
                [media_only, populated_preview, legacy_latest],
                channel="preview",
                target_tag="preview",
            ),
            "preview",
        )
        self.assertEqual(
            mod.resolve_prev_release_tag(
                [media_only, empty_preview, legacy_latest],
                channel="preview",
                target_tag="preview",
            ),
            "latest",
        )
        self.assertEqual(
            mod.resolve_prev_release_tag(
                [media_only, empty_preview, draft_v1, legacy_latest],
                channel="stable",
                target_tag="v1.0.0",
            ),
            "latest",
        )
        self.assertEqual(
            mod.resolve_prev_release_tag(
                [v1_stable, legacy_latest],
                channel="stable",
                target_tag="v1.1.0",
            ),
            "v1.0.0",
        )
        self.assertEqual(
            mod.resolve_prev_release_tag(
                [media_only, empty_preview, draft_v1],
                channel="stable",
                target_tag="v1.0.0",
            ),
            "",
        )

    def test_cli_scan_recent_outputs_prev_release_tag(self) -> None:
        recent = [
            {
                "tag_name": "preview",
                "name": "OpenCELST Preview",
                "draft": False,
                "prerelease": True,
                "body": "<!-- opencelst-build-number:250 -->",
                "assets": [],
            },
            {
                "tag_name": "v1.0.0",
                "name": "OpenCELST v1.0.0",
                "draft": False,
                "prerelease": False,
                "body": "<!-- opencelst-build-number:248 -->",
                "assets": [{"name": "app-arm64-v8a-release.apk"}],
            },
        ]
        with tempfile.TemporaryDirectory() as td:
            out_file = Path(td) / "gh_output.txt"
            buf = io.StringIO()
            with (
                mock.patch.object(mod, "query_recent_releases", return_value=recent) as q_recent,
                mock.patch.object(mod, "query_max_prev_build", return_value=226) as q_tags,
            ):
                with redirect_stdout(buf):
                    rc = mod.main([
                        "--run-number", "120",
                        "--repo", "Yuan0-o/OpenCELST",
                        "--release-tag", "latest",
                        "--release-tag", "preview",
                        "--scan-recent",
                        "--channel", "stable",
                        "--target-tag", "v1.1.0",
                        "--github-output", str(out_file),
                    ])
            self.assertEqual(rc, 0)
            q_recent.assert_called_once_with("Yuan0-o/OpenCELST")
            q_tags.assert_called_once_with("Yuan0-o/OpenCELST", ["latest"])
            self.assertEqual(buf.getvalue().strip(), "251")
            content = out_file.read_text(encoding="utf-8")
            self.assertIn("build_number=251\n", content)
            self.assertIn("prev_build_number=250\n", content)
            self.assertIn("prev_release_tag=v1.0.0\n", content)


if __name__ == "__main__":
    unittest.main()
