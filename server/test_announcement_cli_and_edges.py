#!/usr/bin/env python3
"""Edge-case unit tests for server/announcement_core.py and server/manage_announcement.py."""
from __future__ import annotations

import datetime as dt
import io
import json
import os
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

from server import announcement_core as core
from server import manage_announcement as cli


class AnnouncementCliAndEdgeTests(unittest.TestCase):
    def test_parse_timestamp_and_format_helpers(self) -> None:
        self.assertIsNone(core.parse_timestamp(None))
        self.assertIsNone(core.parse_timestamp("   "))
        with self.assertRaises(ValueError):
            core.parse_timestamp(True)
        with self.assertRaises(ValueError):
            core.parse_timestamp(10**20)
        with self.assertRaises(ValueError):
            core.parse_timestamp("not-a-date")
        with self.assertRaises(ValueError):
            core.parse_timestamp(["2026-12-29"])

        unix_dt = core.parse_timestamp(0)
        assert unix_dt is not None
        self.assertEqual(unix_dt.tzinfo, dt.timezone.utc)
        self.assertEqual(unix_dt.year, 1970)

        z_dt = core.parse_timestamp("2026-12-29T04:00:00Z")
        naive_dt = core.parse_timestamp("2026-12-29 12:00:00")
        self.assertEqual(z_dt, naive_dt)
        self.assertEqual(core.format_shanghai_iso(z_dt), "2026-12-29T12:00:00+08:00")
        self.assertIsNone(core.format_shanghai_iso(None))

        k1 = core.compute_ack_key("id-1", " Title ", " Body ")
        k2 = core.compute_ack_key("id-1", "Title", "Body")
        self.assertEqual(k1, k2)
        self.assertTrue(k1.startswith("id-1:"))
        self.assertNotIn(":", core.compute_ack_key("", "Title", "Body"))

    def test_normalize_record_and_is_record_active(self) -> None:
        empty = core._normalize_record("not-a-dict")
        self.assertFalse(empty["enabled"])
        self.assertEqual(empty["ack_key"], "")

        bad_ts = core._normalize_record(
            {
                "id": "a1",
                "title": "Hello",
                "content": "World",
                "enabled": True,
                "starts_at": "invalid",
                "ends_at": "invalid",
            }
        )
        self.assertIsNone(bad_ts["starts_at"])
        self.assertIsNone(bad_ts["ends_at"])

        self.assertFalse(core.is_record_active({"enabled": False, "title": "T", "content": "C"}))
        self.assertFalse(core.is_record_active({"enabled": True, "title": " ", "content": " "}))
        self.assertFalse(core.is_record_active({"enabled": True, "title": "T", "starts_at": "bad"}))
        self.assertFalse(core.is_record_active({"enabled": True, "title": "T", "ends_at": "bad"}))

        now = dt.datetime(2026, 12, 29, 12, 0, 0, tzinfo=dt.timezone.utc)
        rec = {"enabled": True, "title": "T", "starts_at": now.isoformat(), "ends_at": now.isoformat()}
        self.assertTrue(core.is_record_active(rec, now=now))

    def test_store_env_override_corrupt_file_and_clear(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "ann.json"
            store = core.AnnouncementStore(path=path)

            # Corrupt file gracefully falls back to default disabled record
            path.write_text("{broken json", encoding="utf-8")
            self.assertIsNone(store.get_active())

            # Env override takes precedence over file
            payload = json.dumps({"id": "env1", "title": "Env", "content": "Notice", "enabled": True})
            with mock.patch.dict(os.environ, {"ANNOUNCEMENT_JSON": payload}):
                active = store.get_active()
            self.assertIsNotNone(active)
            assert active is not None
            self.assertEqual(active["id"], "env1")

            # Invalid env override falls back to disk
            with mock.patch.dict(os.environ, {"ANNOUNCEMENT_JSON": "{bad"}):
                self.assertIsNone(store.get_active())

            # Clear disables and empties record
            store.update(title="T", content="C", enabled=True)
            cleared = store.clear()
            self.assertFalse(cleared["enabled"])
            self.assertEqual(cleared["title"], "")
            self.assertIsNone(store.get_active())

    def test_manage_announcement_cli_full_lifecycle(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            env_path = Path(td) / ".env"
            env_path.write_text('# comment\nANNOUNCEMENT_FILE="/tmp/test_ann.json"\nBADLINE\n', encoding="utf-8")
            self.assertEqual(cli._load_env_file(env_path), {"ANNOUNCEMENT_FILE": "/tmp/test_ann.json"})
            self.assertEqual(cli._resolve_file_path("/explicit.json"), Path("/explicit.json"))

            ann_file = Path(td) / "announcement.json"

            def _run_cli(args: list[str]) -> tuple[int, str, str]:
                out = io.StringIO()
                err = io.StringIO()
                with redirect_stdout(out), redirect_stderr(err):
                    rc = cli.main(["--file", str(ann_file), *args])
                return rc, out.getvalue(), err.getvalue()

            rc, out, _ = _run_cli(["show"])
            self.assertEqual(rc, 0)
            self.assertFalse(json.loads(out)["is_active_now"])

            rc, out, _ = _run_cli(
                [
                    "set",
                    "--title",
                    "维护公告",
                    "--content",
                    "今晚升级",
                    "--enable",
                    "--starts-at",
                    "2026-01-01 00:00:00",
                    "--ends-at",
                    "2030-01-01 00:00:00",
                    "--id",
                    "ann-42",
                ]
            )
            self.assertEqual(rc, 0)
            data = json.loads(out)
            self.assertEqual(data["announcement"]["id"], "ann-42")
            self.assertTrue(data["announcement"]["enabled"])

            rc, out, _ = _run_cli(["set", "--clear-starts-at", "--clear-ends-at", "--republish"])
            self.assertEqual(rc, 0)
            repub = json.loads(out)["announcement"]
            self.assertIsNone(repub["starts_at"])
            self.assertIsNone(repub["ends_at"])
            self.assertNotEqual(repub["id"], "ann-42")

            rc, out, _ = _run_cli(["disable"])
            self.assertEqual(rc, 0)
            self.assertFalse(json.loads(out)["announcement"]["enabled"])

            rc, out, _ = _run_cli(["enable"])
            self.assertEqual(rc, 0)
            self.assertTrue(json.loads(out)["announcement"]["enabled"])

            rc, out, _ = _run_cli(["clear"])
            self.assertEqual(rc, 0)
            self.assertFalse(json.loads(out)["announcement"]["enabled"])
            self.assertEqual(json.loads(out)["announcement"]["title"], "")

            rc, _, err = _run_cli(["set", "--starts-at", "bad-timestamp"])
            self.assertEqual(rc, 1)
            self.assertIn("错误：", err)


if __name__ == "__main__":
    unittest.main(verbosity=2)
