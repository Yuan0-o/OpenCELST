#!/usr/bin/env python3
"""Unit tests for tools/purge_r2_exercises.py (offline, zero real network/R2 calls)."""
from __future__ import annotations

import io
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parent.parent
TOOLS_DIR = REPO_ROOT / "tools"
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

import purge_r2_exercises as pre  # noqa: E402


class _FakeR2:
    def __init__(self, *, configured: bool = True, keys=None, fail_keys=None) -> None:
        self._configured = configured
        self.bucket = "opencelst-exercises"
        self._keys = list(keys or [])
        self._fail_keys = set(fail_keys or [])
        self.deleted: list[str] = []

    def is_configured(self) -> bool:
        return self._configured

    def list_objects(self, prefix: str = "", **_kwargs):
        return [k for k in self._keys if k.startswith(prefix)]

    def delete_object(self, key: str, **_kwargs) -> bool:
        if key in self._fail_keys:
            return False
        self.deleted.append(key)
        return True


class PurgeR2ExercisesTests(unittest.TestCase):
    def test_validate_safe_prefix_blocks_non_exercises(self) -> None:
        self.assertEqual(pre.validate_safe_prefix("exercises/"), "exercises/")
        self.assertEqual(pre.validate_safe_prefix("/exercises/2026-12-30/"), "exercises/2026-12-30/")
        for bad in ("", "releases/", "releases/latest/", "../exercises/", "exercises/../releases/", "other/"):
            with self.assertRaises(ValueError, msg=bad):
                pre.validate_safe_prefix(bad)

    def test_dry_run_and_apply_only_delete_exercises(self) -> None:
        keys = [
            "exercises/2026-12-29/bank-001.zip",
            "exercises/2026-12-30/bank-002.zip",
            "releases/latest/app.apk",
        ]
        r2 = _FakeR2(keys=keys)
        dry = pre.purge_r2_exercises(r2, prefix="exercises/", apply=False)
        self.assertTrue(dry["ok"])
        self.assertEqual(dry["mode"], "dry-run")
        self.assertEqual(dry["found"], 2)
        self.assertEqual(dry["deleted"], 0)
        self.assertEqual(r2.deleted, [])

        applied = pre.purge_r2_exercises(r2, prefix="exercises/", apply=True)
        self.assertTrue(applied["ok"])
        self.assertEqual(applied["deleted"], 2)
        self.assertEqual(applied["failed"], 0)
        self.assertEqual(r2.deleted, keys[:2])
        self.assertNotIn("releases/latest/app.apk", r2.deleted)

    def test_apply_reports_partial_failures(self) -> None:
        r2 = _FakeR2(
            keys=["exercises/a.zip", "exercises/b.zip"],
            fail_keys={"exercises/b.zip"},
        )
        res = pre.purge_r2_exercises(r2, apply=True)
        self.assertFalse(res["ok"])
        self.assertEqual(res["deleted"], 1)
        self.assertEqual(res["failed"], 1)
        self.assertEqual(res["failed_keys"], ["exercises/b.zip"])

    def test_unconfigured_cli_diagnostic(self) -> None:
        r2 = _FakeR2(configured=False)
        buf = io.StringIO()
        with (
            mock.patch.object(pre.secret_vault, "load_runtime_env", return_value=None),
            mock.patch.object(pre.r2_storage, "get_r2_client", return_value=r2),
            mock.patch.dict(pre.os.environ, {}, clear=True),
            redirect_stdout(buf),
        ):
            rc = pre.main(["--dry-run"])
            rc_ok = pre.main(["--dry-run", "--allow-unconfigured"])
        self.assertEqual(rc, 1)
        self.assertEqual(rc_ok, 0)
        out = buf.getvalue()
        self.assertIn("not configured", out)
        self.assertIn("R2_ACCOUNT_ID", out)

    def test_cli_rejects_releases_prefix(self) -> None:
        with mock.patch.object(pre.secret_vault, "load_runtime_env", return_value=None):
            rc = pre.main(["--prefix", "releases/", "--apply"])
        self.assertEqual(rc, 2)

    def test_purge_local_online_data(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            data_dir = Path(td) / "data"
            gen_dir = Path(td) / "generated_papers"
            (data_dir / "online_bank" / "full").mkdir(parents=True)
            (data_dir / "online_bank" / "full" / "bank-001.zip").write_bytes(b"zip")
            (data_dir / "online_feed" / "zips").mkdir(parents=True)
            (data_dir / "online_feed" / "zips" / "online-1.zip").write_bytes(b"zip")
            (data_dir / "exercises").mkdir(parents=True)
            (data_dir / "exercises" / "old.zip").write_bytes(b"zip")
            (data_dir / "exercise_catalog.json").write_text('{"items":[]}', encoding="utf-8")
            (data_dir / "keep.db").write_bytes(b"keep")
            gen_dir.mkdir(parents=True)
            (gen_dir / "gen-1.zip").write_bytes(b"zip")
            (gen_dir / "index.json").write_text("[]", encoding="utf-8")
            (gen_dir / "note.txt").write_text("keep", encoding="utf-8")

            res = pre.purge_local_online_data(data_dir, gen_dir)
            self.assertTrue(res["ok"])
            self.assertEqual(res["removed_dirs"], 3)
            self.assertGreaterEqual(res["removed_files"], 6)
            self.assertTrue((data_dir / "online_bank").is_dir())
            self.assertEqual(list((data_dir / "online_bank").iterdir()), [])
            self.assertFalse((data_dir / "exercise_catalog.json").exists())
            self.assertTrue((data_dir / "keep.db").is_file())
            self.assertFalse((gen_dir / "gen-1.zip").exists())
            self.assertFalse((gen_dir / "index.json").exists())
            self.assertTrue((gen_dir / "note.txt").is_file())


if __name__ == "__main__":
    unittest.main()
