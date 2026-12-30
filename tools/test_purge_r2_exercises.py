#!/usr/bin/env python3
"""Unit tests for tools/purge_r2_exercises.py (offline, zero real network/R2 calls)."""
from __future__ import annotations

import io
import json
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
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
    def __init__(
        self,
        *,
        configured: bool = True,
        keys=None,
        objects=None,
        fail_keys=None,
        fail_download_keys=None,
        fail_upload_keys=None,
    ) -> None:
        self._configured = configured
        self.bucket = "opencelst-exercises"
        self.objects: dict[str, bytes] = dict(objects or {})
        for k in keys or []:
            self.objects.setdefault(k, f"payload:{k}".encode("utf-8"))
        self._fail_keys = set(fail_keys or [])
        self._fail_download_keys = set(fail_download_keys or [])
        self._fail_upload_keys = set(fail_upload_keys or [])
        self.deleted: list[str] = []
        self.uploaded: list[str] = []

    def is_configured(self) -> bool:
        return self._configured

    def list_objects(self, prefix: str = "", **_kwargs):
        return sorted(k for k in self.objects if k.startswith(prefix))

    def download_bytes(self, key: str, **_kwargs):
        if key in self._fail_download_keys:
            return None
        return self.objects.get(key)

    def upload_bytes(self, key: str, data: bytes, **_kwargs):
        if key in self._fail_upload_keys:
            return {"ok": False, "error": "injected_upload_failure"}
        self.objects[key] = bytes(data)
        self.uploaded.append(key)
        return {"ok": True, "key": key}

    def delete_object(self, key: str, **_kwargs) -> bool:
        if key in self._fail_keys:
            return False
        self.deleted.append(key)
        self.objects.pop(key, None)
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

    def _seed_sample_state(self, root: Path):
        data_dir = root / "data"
        gen_dir = root / "generated_papers"
        (data_dir / "online_bank" / "full").mkdir(parents=True)
        (data_dir / "online_bank" / "full" / "bank-001.zip").write_bytes(b"bank-001-bytes")
        (data_dir / "online_bank" / "manifest.json").write_text('{"version":1,"items":[{"id":"bank-001"}]}', encoding="utf-8")
        (data_dir / "online_feed" / "zips").mkdir(parents=True)
        (data_dir / "online_feed" / "zips" / "online-2026-12-29-1.zip").write_bytes(b"old-feed-bytes")
        (data_dir / "exercises").mkdir(parents=True)
        (data_dir / "exercises" / "custom-teacher-paper.zip").write_bytes(b"custom-local-zip")
        catalog = {
            "version": 1,
            "items": [
                {"id": "bank-001", "title": "Bank 1"},
                {"id": "custom-teacher-paper", "title": "Teacher Paper"},
                {"id": "ci-verify-1", "title": "CI Check"},
            ],
        }
        (data_dir / "exercise_catalog.json").write_text(json.dumps(catalog), encoding="utf-8")
        (data_dir / "keep.db").write_bytes(b"keep-db")
        gen_dir.mkdir(parents=True)
        (gen_dir / "user-ai-paper.zip").write_bytes(b"user-ai-zip")
        (gen_dir / "index.json").write_text('[{"id":"user-ai-paper"}]', encoding="utf-8")
        (gen_dir / "note.txt").write_text("untouched", encoding="utf-8")
        r2_objects = {
            "exercises/2026-12-29/bank-001.zip": b"r2-bank-001",
            "exercises/2026-12-30/custom-ai-99.zip": b"r2-custom-99",
            "releases/latest/app.apk": b"release-apk-must-stay",
        }
        return data_dir, gen_dir, r2_objects

    def test_backup_snapshot_covers_local_and_r2_and_tracks_custom_resources(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            data_dir, gen_dir, r2_objects = self._seed_sample_state(root)
            backup_dir = data_dir / "backups" / "snap-1"
            r2 = _FakeR2(objects=r2_objects)

            bres = pre.backup_online_resources(
                r2,
                backup_dir=backup_dir,
                data_dir=data_dir,
                generated_dir=gen_dir,
            )
            self.assertTrue(bres["ok"])
            self.assertEqual(bres["r2_objects_count"], 2)
            self.assertEqual(bres["custom_r2_keys"], ["exercises/2026-12-30/custom-ai-99.zip"])
            self.assertEqual(
                sorted(bres["custom_local_files"]),
                ["data/exercises/custom-teacher-paper.zip", "generated_papers/user-ai-paper.zip"],
            )
            self.assertEqual(bres["custom_catalog_ids"], ["custom-teacher-paper"])
            self.assertTrue((backup_dir / pre.BACKUP_MANIFEST_NAME).is_file())
            self.assertFalse((backup_dir / "r2" / "releases/latest/app.apk").exists())

            manifest, errs = pre.verify_backup_snapshot(backup_dir)
            self.assertEqual(errs, [])
            self.assertEqual(manifest["custom_r2_keys"], ["exercises/2026-12-30/custom-ai-99.zip"])

    def test_backup_rejects_unsafe_or_non_empty_backup_dir(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            data_dir, gen_dir, r2_objects = self._seed_sample_state(root)
            r2 = _FakeR2(objects=r2_objects)
            for bad_dir in (
                data_dir,
                data_dir / "online_bank",
                data_dir / "online_bank" / "nested",
                data_dir / "exercises" / "snap",
                gen_dir / "snap",
            ):
                with self.assertRaises(ValueError, msg=str(bad_dir)):
                    pre.backup_online_resources(
                        r2,
                        backup_dir=bad_dir,
                        data_dir=data_dir,
                        generated_dir=gen_dir,
                    )

            non_empty = root / "existing_backup"
            non_empty.mkdir()
            (non_empty / "marker.txt").write_text("x", encoding="utf-8")
            with self.assertRaises(ValueError):
                pre.backup_online_resources(
                    r2,
                    backup_dir=non_empty,
                    data_dir=data_dir,
                    generated_dir=gen_dir,
                )

    def test_apply_with_backup_dir_fails_closed_when_r2_backup_download_fails(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            data_dir, gen_dir, r2_objects = self._seed_sample_state(root)
            backup_dir = root / "backups" / "fail-snap"
            r2 = _FakeR2(
                objects=r2_objects,
                fail_download_keys={"exercises/2026-12-30/custom-ai-99.zip"},
            )
            err_buf = io.StringIO()
            with (
                mock.patch.object(pre.secret_vault, "load_runtime_env", return_value=None),
                mock.patch.object(pre.r2_storage, "get_r2_client", return_value=r2),
                redirect_stderr(err_buf),
            ):
                rc = pre.main(
                    [
                        "--apply",
                        "--also-purge-local-online-data",
                        "--backup-dir",
                        str(backup_dir),
                        "--data-dir",
                        str(data_dir),
                        "--generated-dir",
                        str(gen_dir),
                    ]
                )
            self.assertEqual(rc, 1)
            self.assertIn("Nothing was deleted", err_buf.getvalue())
            self.assertEqual(r2.deleted, [])
            self.assertIn("exercises/2026-12-30/custom-ai-99.zip", r2.objects)
            self.assertTrue((data_dir / "exercises" / "custom-teacher-paper.zip").is_file())
            self.assertTrue((gen_dir / "user-ai-paper.zip").is_file())
            self.assertFalse((backup_dir / pre.BACKUP_MANIFEST_NAME).exists())

    def test_restore_from_snapshot_recovers_after_purge_and_partial_rebuild(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            data_dir, gen_dir, r2_objects = self._seed_sample_state(root)
            backup_dir = root / "backups" / "good-snap"
            r2 = _FakeR2(objects=r2_objects)

            bres = pre.backup_online_resources(
                r2,
                backup_dir=backup_dir,
                data_dir=data_dir,
                generated_dir=gen_dir,
            )
            self.assertTrue(bres["ok"])

            # Simulate purge + partial broken rebuild
            pre.purge_r2_exercises(r2, apply=True)
            pre.purge_local_online_data(data_dir, gen_dir)
            r2.objects["exercises/2026-12-31/partial-bank-002.zip"] = b"partial"
            (data_dir / "online_bank" / "partial-bank-002.zip").write_bytes(b"partial-local")

            # Restore via CLI (default removes partial extras)
            out_buf = io.StringIO()
            with (
                mock.patch.object(pre.secret_vault, "load_runtime_env", return_value=None),
                mock.patch.object(pre.r2_storage, "get_r2_client", return_value=r2),
                redirect_stdout(out_buf),
            ):
                rc = pre.main(
                    [
                        "--restore-from",
                        str(backup_dir),
                        "--data-dir",
                        str(data_dir),
                        "--generated-dir",
                        str(gen_dir),
                    ]
                )
            self.assertEqual(rc, 0)
            self.assertIn("restore ok", out_buf.getvalue())
            self.assertEqual(r2.objects, r2_objects)
            self.assertNotIn("exercises/2026-12-31/partial-bank-002.zip", r2.objects)
            self.assertFalse((data_dir / "online_bank" / "partial-bank-002.zip").exists())
            self.assertEqual((data_dir / "online_bank" / "full" / "bank-001.zip").read_bytes(), b"bank-001-bytes")
            self.assertEqual((data_dir / "exercises" / "custom-teacher-paper.zip").read_bytes(), b"custom-local-zip")
            self.assertEqual((gen_dir / "user-ai-paper.zip").read_bytes(), b"user-ai-zip")
            self.assertEqual((data_dir / "keep.db").read_bytes(), b"keep-db")

            # Test --keep-extra-on-restore preserves extra objects/files
            r2.objects["exercises/2026-12-31/keep-me.zip"] = b"keep-extra-r2"
            (data_dir / "exercises" / "keep-extra.zip").write_bytes(b"keep-extra-local")
            with (
                mock.patch.object(pre.secret_vault, "load_runtime_env", return_value=None),
                mock.patch.object(pre.r2_storage, "get_r2_client", return_value=r2),
                redirect_stdout(io.StringIO()),
            ):
                rc2 = pre.main(
                    [
                        "--restore-from",
                        str(backup_dir),
                        "--keep-extra-on-restore",
                        "--data-dir",
                        str(data_dir),
                        "--generated-dir",
                        str(gen_dir),
                    ]
                )
            self.assertEqual(rc2, 0)
            self.assertIn("exercises/2026-12-31/keep-me.zip", r2.objects)
            self.assertTrue((data_dir / "exercises" / "keep-extra.zip").is_file())

    def test_restore_rejects_corrupted_backup_without_touching_live_state(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            data_dir, gen_dir, r2_objects = self._seed_sample_state(root)
            backup_dir = root / "backups" / "tampered-snap"
            r2 = _FakeR2(objects=r2_objects)
            self.assertTrue(
                pre.backup_online_resources(r2, backup_dir=backup_dir, data_dir=data_dir, generated_dir=gen_dir)["ok"]
            )

            # Corrupt a backed-up R2 file with same length so SHA-256 check catches it
            (backup_dir / "r2" / "exercises/2026-12-29/bank-001.zip").write_bytes(b"X" * len(b"r2-bank-001"))
            r2.objects["exercises/2026-12-29/bank-001.zip"] = b"live-unchanged"
            (data_dir / "online_bank" / "full" / "bank-001.zip").write_bytes(b"live-local-unchanged")

            res = pre.restore_online_resources(
                r2,
                backup_dir=backup_dir,
                data_dir=data_dir,
                generated_dir=gen_dir,
            )
            self.assertFalse(res["ok"])
            self.assertEqual(res["reason"], "invalid_backup")
            self.assertTrue(any("sha256 mismatch" in e for e in res["errors"]))
            self.assertEqual(r2.objects["exercises/2026-12-29/bank-001.zip"], b"live-unchanged")
            self.assertEqual((data_dir / "online_bank" / "full" / "bank-001.zip").read_bytes(), b"live-local-unchanged")

    def test_backup_only_cli_configured_and_unconfigured_modes(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            data_dir, gen_dir, r2_objects = self._seed_sample_state(root)
            r2_ok = _FakeR2(objects=r2_objects)
            snap_ok = root / "snap-ok"
            buf_ok = io.StringIO()
            with (
                mock.patch.object(pre.secret_vault, "load_runtime_env", return_value=None),
                mock.patch.object(pre.r2_storage, "get_r2_client", return_value=r2_ok),
                redirect_stdout(buf_ok),
            ):
                rc_ok = pre.main(
                    [
                        "--backup-only",
                        "--backup-dir",
                        str(snap_ok),
                        "--data-dir",
                        str(data_dir),
                        "--generated-dir",
                        str(gen_dir),
                    ]
                )
            self.assertEqual(rc_ok, 0)
            self.assertIn("backup ok", buf_ok.getvalue())
            self.assertEqual(r2_ok.deleted, [])
            self.assertTrue((snap_ok / pre.BACKUP_MANIFEST_NAME).is_file())

            r2_off = _FakeR2(configured=False)
            snap_off_fail = root / "snap-off-fail"
            snap_off_ok = root / "snap-off-ok"
            with (
                mock.patch.object(pre.secret_vault, "load_runtime_env", return_value=None),
                mock.patch.object(pre.r2_storage, "get_r2_client", return_value=r2_off),
                mock.patch.dict(pre.os.environ, {}, clear=True),
                redirect_stderr(io.StringIO()),
                redirect_stdout(io.StringIO()),
            ):
                rc_fail = pre.main(
                    [
                        "--backup-only",
                        "--backup-dir",
                        str(snap_off_fail),
                        "--data-dir",
                        str(data_dir),
                        "--generated-dir",
                        str(gen_dir),
                    ]
                )
                rc_local_ok = pre.main(
                    [
                        "--backup-only",
                        "--allow-unconfigured",
                        "--backup-dir",
                        str(snap_off_ok),
                        "--data-dir",
                        str(data_dir),
                        "--generated-dir",
                        str(gen_dir),
                    ]
                )
            self.assertEqual(rc_fail, 1)
            self.assertFalse(snap_off_fail.exists())
            self.assertEqual(rc_local_ok, 0)
            self.assertTrue((snap_off_ok / pre.BACKUP_MANIFEST_NAME).is_file())


if __name__ == "__main__":
    unittest.main()
