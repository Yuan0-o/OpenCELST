#!/usr/bin/env python3
"""Unit tests for tools/release_channel.py."""
from __future__ import annotations

from datetime import datetime, timezone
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

FIXED_NOW = datetime(2026, 12, 29, 5, 6, 7, tzinfo=timezone.utc)
FIXED_STABLE_BID = "R20261229050607"
FIXED_PREVIEW_BID = "P20261229050607"


class ReleaseChannelTest(unittest.TestCase):
    def test_default_stable(self) -> None:
        self.assertEqual(
            mod.resolve_release_target(now=FIXED_NOW),
            {
                "channel": "stable",
                "app_version": "0.0.1",
                "numeric_version": "0.0.1",
                "release_tag": "v0.0.1",
                "is_prerelease": False,
                "build_id": FIXED_STABLE_BID,
                "deploy_production": True,
            },
        )

    def test_explicit_stable_version(self) -> None:
        self.assertEqual(
            mod.resolve_release_target("1.1.2", "stable", now=FIXED_NOW),
            {
                "channel": "stable",
                "app_version": "1.1.2",
                "numeric_version": "1.1.2",
                "release_tag": "v1.1.2",
                "is_prerelease": False,
                "build_id": FIXED_STABLE_BID,
                "deploy_production": True,
            },
        )

    def test_preview_adds_alpha_suffix(self) -> None:
        self.assertEqual(
            mod.resolve_release_target("1.1.2", "preview", now=FIXED_NOW),
            {
                "channel": "preview",
                "app_version": "1.1.2-alpha",
                "numeric_version": "1.1.2",
                "release_tag": "preview",
                "is_prerelease": True,
                "build_id": FIXED_PREVIEW_BID,
                "deploy_production": False,
            },
        )

    def test_alpha_channel_alias_normalizes_to_preview(self) -> None:
        self.assertEqual(
            mod.resolve_release_target("1.1.2", "alpha", now=FIXED_NOW),
            {
                "channel": "preview",
                "app_version": "1.1.2-alpha",
                "numeric_version": "1.1.2",
                "release_tag": "preview",
                "is_prerelease": True,
                "build_id": FIXED_PREVIEW_BID,
                "deploy_production": False,
            },
        )

    def test_preview_with_alpha_is_idempotent(self) -> None:
        self.assertEqual(
            mod.resolve_release_target("1.1.2-alpha", "preview", now=FIXED_NOW),
            {
                "channel": "preview",
                "app_version": "1.1.2-alpha",
                "numeric_version": "1.1.2",
                "release_tag": "preview",
                "is_prerelease": True,
                "build_id": FIXED_PREVIEW_BID,
                "deploy_production": False,
            },
        )

    def test_alpha_suffix_auto_routes_even_if_channel_is_stable(self) -> None:
        self.assertEqual(
            mod.resolve_release_target("v1.1.2-alpha", "stable", now=FIXED_NOW),
            {
                "channel": "preview",
                "app_version": "1.1.2-alpha",
                "numeric_version": "1.1.2",
                "release_tag": "preview",
                "is_prerelease": True,
                "build_id": FIXED_PREVIEW_BID,
                "deploy_production": False,
            },
        )

    def test_alpha_dot_number_preserved(self) -> None:
        self.assertEqual(
            mod.resolve_release_target("1.1.2-alpha.2", "preview", now=FIXED_NOW),
            {
                "channel": "preview",
                "app_version": "1.1.2-alpha.2",
                "numeric_version": "1.1.2",
                "release_tag": "preview",
                "is_prerelease": True,
                "build_id": FIXED_PREVIEW_BID,
                "deploy_production": False,
            },
        )

    def test_push_main_routes_to_preview_and_deploys_production(self) -> None:
        self.assertEqual(
            mod.resolve_release_target(
                "0.0.1",
                "preview",
                event_name="push",
                ref="refs/heads/main",
                now=FIXED_NOW,
            ),
            {
                "channel": "preview",
                "app_version": "0.0.1-alpha",
                "numeric_version": "0.0.1",
                "release_tag": "preview",
                "is_prerelease": True,
                "build_id": FIXED_PREVIEW_BID,
                "deploy_production": True,
            },
        )

    def test_push_main_empty_channel_routes_to_preview_and_deploys_production(self) -> None:
        self.assertEqual(
            mod.resolve_release_target(
                "0.0.1",
                "",
                event_name="push",
                ref="refs/heads/main",
                now=FIXED_NOW,
            ),
            {
                "channel": "preview",
                "app_version": "0.0.1-alpha",
                "numeric_version": "0.0.1",
                "release_tag": "preview",
                "is_prerelease": True,
                "build_id": FIXED_PREVIEW_BID,
                "deploy_production": True,
            },
        )

    def test_push_stable_tag_routes_to_versioned_release_even_with_preview_default(self) -> None:
        self.assertEqual(
            mod.resolve_release_target(
                "0.0.1",
                "preview",
                event_name="push",
                ref="refs/tags/v1.0.0",
                now=FIXED_NOW,
            ),
            {
                "channel": "stable",
                "app_version": "1.0.0",
                "numeric_version": "1.0.0",
                "release_tag": "v1.0.0",
                "is_prerelease": False,
                "build_id": FIXED_STABLE_BID,
                "deploy_production": True,
            },
        )

    def test_push_alpha_tag_routes_to_preview_without_prod_deploy(self) -> None:
        self.assertEqual(
            mod.resolve_release_target(
                "0.0.1",
                "preview",
                event_name="push",
                ref="refs/tags/v1.0.0-alpha",
                now=FIXED_NOW,
            ),
            {
                "channel": "preview",
                "app_version": "1.0.0-alpha",
                "numeric_version": "1.0.0",
                "release_tag": "preview",
                "is_prerelease": True,
                "build_id": FIXED_PREVIEW_BID,
                "deploy_production": False,
            },
        )

    def test_workflow_dispatch_preview_skips_production_deploy(self) -> None:
        self.assertEqual(
            mod.resolve_release_target(
                "1.0.0",
                "preview",
                event_name="workflow_dispatch",
                ref="refs/heads/main",
                now=FIXED_NOW,
            ),
            {
                "channel": "preview",
                "app_version": "1.0.0-alpha",
                "numeric_version": "1.0.0",
                "release_tag": "preview",
                "is_prerelease": True,
                "build_id": FIXED_PREVIEW_BID,
                "deploy_production": False,
            },
        )

    def test_workflow_dispatch_stable_creates_versioned_tag(self) -> None:
        self.assertEqual(
            mod.resolve_release_target(
                "1.0.0",
                "stable",
                event_name="workflow_dispatch",
                ref="refs/heads/main",
                now=FIXED_NOW,
            ),
            {
                "channel": "stable",
                "app_version": "1.0.0",
                "numeric_version": "1.0.0",
                "release_tag": "v1.0.0",
                "is_prerelease": False,
                "build_id": FIXED_STABLE_BID,
                "deploy_production": True,
            },
        )

    def test_explicit_build_id_validation(self) -> None:
        ok = mod.resolve_release_target("1.0.0", "preview", build_id="P20261229010203")
        self.assertEqual(ok["build_id"], "P20261229010203")
        ok_stable = mod.resolve_release_target("1.0.0", "stable", build_id="R202612290102")
        self.assertEqual(ok_stable["build_id"], "R202612290102")
        with self.assertRaises(ValueError):
            mod.resolve_release_target("1.0.0", "preview", build_id="bad-id")
        with self.assertRaises(ValueError):
            mod.resolve_release_target("1.0.0", "preview", build_id="R20261229010203")
        with self.assertRaises(ValueError):
            mod.resolve_release_target("1.0.0", "stable", build_id="P20261229010203")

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
                    "--event-name", "workflow_dispatch",
                    "--ref", "refs/heads/main",
                    "--build-id", "P20261229050607",
                    "--github-output", str(out_file),
                ])
            self.assertEqual(rc, 0)
            payload = json.loads(buf.getvalue())
            self.assertEqual(payload["app_version"], "1.1.2-alpha")
            self.assertEqual(payload["build_id"], "P20261229050607")
            self.assertFalse(payload["deploy_production"])
            content = out_file.read_text(encoding="utf-8")
            self.assertIn("channel=preview\n", content)
            self.assertIn("app_version=1.1.2-alpha\n", content)
            self.assertIn("numeric_version=1.1.2\n", content)
            self.assertIn("release_tag=preview\n", content)
            self.assertIn("is_prerelease=true\n", content)
            self.assertIn("build_id=P20261229050607\n", content)
            self.assertIn("deploy_production=false\n", content)

    def test_next_patch_version_base10_carry(self) -> None:
        self.assertEqual(mod.next_patch_version("1.0.0"), "1.0.1")
        self.assertEqual(mod.next_patch_version("1.0.9"), "1.1.0")
        self.assertEqual(mod.next_patch_version("1.9.9"), "2.0.0")

    def test_auto_next_from_repo_resolves_alpha_patch(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "pubspec.yaml").write_text("name: opencelst\nversion: 1.0.9+5\n", encoding="utf-8")
            target = mod.resolve_release_target(
                version="",
                channel="preview",
                event_name="push",
                ref="refs/heads/main",
                auto_next_from_repo=True,
                repo_root=root,
            )
            self.assertEqual(target["channel"], "preview")
            self.assertEqual(target["app_version"], "1.1.0-alpha")
            self.assertEqual(target["numeric_version"], "1.1.0")
            self.assertTrue(target["deploy_production"])


if __name__ == "__main__":
    unittest.main()
