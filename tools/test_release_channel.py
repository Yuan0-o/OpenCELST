#!/usr/bin/env python3
"""Unit tests for tools/release_channel.py."""
from __future__ import annotations

import io
import json
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

TOOLS_DIR = Path(__file__).resolve().parent
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

import release_channel as mod  # noqa: E402


class ReleaseChannelTest(unittest.TestCase):
    def test_default_stable(self) -> None:
        self.assertEqual(
            mod.resolve_release_target(),
            {
                "channel": "stable",
                "app_version": "0.0.1",
                "numeric_version": "0.0.1",
                "release_tag": "latest",
                "is_prerelease": False,
            },
        )

    def test_explicit_stable_version(self) -> None:
        self.assertEqual(
            mod.resolve_release_target("1.1.2", "stable"),
            {
                "channel": "stable",
                "app_version": "1.1.2",
                "numeric_version": "1.1.2",
                "release_tag": "latest",
                "is_prerelease": False,
            },
        )

    def test_preview_adds_alpha_suffix(self) -> None:
        self.assertEqual(
            mod.resolve_release_target("1.1.2", "preview"),
            {
                "channel": "preview",
                "app_version": "1.1.2-alpha",
                "numeric_version": "1.1.2",
                "release_tag": "preview",
                "is_prerelease": True,
            },
        )

    def test_preview_with_alpha_is_idempotent(self) -> None:
        self.assertEqual(
            mod.resolve_release_target("1.1.2-alpha", "preview"),
            {
                "channel": "preview",
                "app_version": "1.1.2-alpha",
                "numeric_version": "1.1.2",
                "release_tag": "preview",
                "is_prerelease": True,
            },
        )

    def test_alpha_suffix_auto_routes_even_if_channel_is_stable(self) -> None:
        self.assertEqual(
            mod.resolve_release_target("v1.1.2-alpha", "stable"),
            {
                "channel": "preview",
                "app_version": "1.1.2-alpha",
                "numeric_version": "1.1.2",
                "release_tag": "preview",
                "is_prerelease": True,
            },
        )

    def test_alpha_dot_number_preserved(self) -> None:
        self.assertEqual(
            mod.resolve_release_target("1.1.2-alpha.2", "preview"),
            {
                "channel": "preview",
                "app_version": "1.1.2-alpha.2",
                "numeric_version": "1.1.2",
                "release_tag": "preview",
                "is_prerelease": True,
            },
        )

    def test_invalid_inputs_raise_value_error(self) -> None:
        for ver, ch in (
            ("not-a-version", "stable"),
            ("1.2", "stable"),
            ("1.1.2", "nightly"),
        ):
            with self.assertRaises(ValueError):
                mod.resolve_release_target(ver, ch)

    def test_github_output_written(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            out_file = Path(td) / "gh_output.txt"
            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = mod.main([
                    "--version", "1.1.2",
                    "--channel", "preview",
                    "--github-output", str(out_file),
                ])
            self.assertEqual(rc, 0)
            payload = json.loads(buf.getvalue())
            self.assertEqual(payload["app_version"], "1.1.2-alpha")
            content = out_file.read_text(encoding="utf-8")
            self.assertIn("channel=preview\n", content)
            self.assertIn("app_version=1.1.2-alpha\n", content)
            self.assertIn("numeric_version=1.1.2\n", content)
            self.assertIn("release_tag=preview\n", content)
            self.assertIn("is_prerelease=true\n", content)


if __name__ == "__main__":
    unittest.main()
