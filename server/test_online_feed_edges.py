#!/usr/bin/env python3
"""Edge-case unit tests for server/online_feed.py."""
from __future__ import annotations

import datetime as dt
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from server import online_feed


class OnlineFeedEdgeTests(unittest.TestCase):
    def test_time_helpers_timezone_conversion_and_rotation(self) -> None:
        naive = dt.datetime(2026, 12, 28, 9, 15, 0)
        sh = online_feed.now_shanghai(naive)
        self.assertEqual(sh.utcoffset(), dt.timedelta(hours=8))
        self.assertEqual(sh.hour, 9)

        utc = dt.datetime(2026, 12, 28, 1, 30, 0, tzinfo=dt.timezone.utc)
        self.assertEqual(online_feed.hour_slot_for(utc), "2026-12-28-09")
        self.assertEqual(online_feed.day_key_for(utc), "2026-12-28")
        self.assertTrue(online_feed.is_working_hour(utc))

        cst = dt.timezone(dt.timedelta(hours=8))
        self.assertIn("2026-12-28T08:00:00+08:00", online_feed.next_rotation_iso(dt.datetime(2026, 12, 28, 6, 0, tzinfo=cst)))
        self.assertIn("2026-12-28T17:00:00+08:00", online_feed.next_rotation_iso(dt.datetime(2026, 12, 28, 16, 45, tzinfo=cst)))
        self.assertIn("2026-12-29T08:00:00+08:00", online_feed.next_rotation_iso(dt.datetime(2026, 12, 28, 17, 15, tzinfo=cst)))

    def test_max_cards_clamping_corrupt_state_and_external_reload(self) -> None:
        cst = dt.timezone(dt.timedelta(hours=8))
        now = dt.datetime(2026, 12, 28, 9, 0, tzinfo=cst)
        with tempfile.TemporaryDirectory() as td:
            m_low = online_feed.OnlineFeedManager(Path(td) / "low", max_cards=0)
            self.assertEqual(m_low.max_cards, 1)
            m_high = online_feed.OnlineFeedManager(Path(td) / "high", max_cards=999)
            self.assertEqual(m_high.max_cards, 20)

            base = Path(td) / "main"
            mgr = online_feed.OnlineFeedManager(base, max_cards=5)
            mgr.state_path.write_text("{corrupt", encoding="utf-8")
            self.assertEqual(mgr.get_used_sets(now), (set(), set()))
            self.assertEqual(mgr.slot_count(now=now), 0)

            # Record entry & verify duplicate id and topic dedup
            ok1 = mgr.record_entry(
                {"id": "p1", "title": "One", "filename": "p1.zip"},
                video_keys=["coverr:v1"],
                topic_key="Ocean",
                now=now,
            )
            self.assertTrue(ok1)
            self.assertFalse(
                mgr.record_entry(
                    {"id": "p1", "title": "DupId", "filename": "p1.zip"},
                    video_keys=["coverr:v2"],
                    topic_key="Forest",
                    now=now,
                )
            )
            self.assertFalse(
                mgr.record_entry(
                    {"id": "p2", "title": "DupTopic", "filename": "p2.zip"},
                    video_keys=["coverr:v2"],
                    topic_key="ocean",
                    now=now,
                )
            )
            self.assertEqual(mgr.get_used_sets(now), ({"coverr:v1"}, {"ocean"}))

            # External write with new mtime triggers reload
            raw = json.loads(mgr.state_path.read_text(encoding="utf-8"))
            raw["used_topics"].append("space")
            mgr.state_path.write_text(json.dumps(raw), encoding="utf-8")
            st = mgr.state_path.stat()
            os.utime(mgr.state_path, ns=(st.st_atime_ns, st.st_mtime_ns + 5_000_000))
            _, topics = mgr.get_used_sets(now)
            self.assertIn("space", topics)

    def test_slot_cleanup_fallback_and_day_rollover_deletes_zips(self) -> None:
        cst = dt.timezone(dt.timedelta(hours=8))
        with tempfile.TemporaryDirectory() as td:
            mgr = online_feed.OnlineFeedManager(Path(td), max_cards=5)
            for hour in (8, 9, 10, 11):
                t = dt.datetime(2026, 12, 28, hour, 5, tzinfo=cst)
                zf = mgr.zips_dir / f"h{hour}.zip"
                zf.write_bytes(b"zip")
                self.assertTrue(
                    mgr.record_entry(
                        {"id": f"id-{hour}", "filename": f"h{hour}.zip"},
                        video_keys=[f"pexels:{hour}"],
                        topic_key=f"t-{hour}",
                        now=t,
                    )
                )
            # Only latest slots kept (10, 11) + cleanup removed 8, 9
            self.assertFalse((mgr.zips_dir / "h8.zip").exists())
            self.assertTrue((mgr.zips_dir / "h11.zip").exists())

            # Empty current hour falls back to latest populated slot
            t_12 = dt.datetime(2026, 12, 28, 12, 5, tzinfo=cst)
            feed = mgr.get_public_feed(now=t_12)
            self.assertEqual(feed["hour_slot"], "2026-12-28-11")
            self.assertEqual(feed["items"][0]["id"], "id-11")

            # Next day rollover clears old zips & dedup sets
            t_next = dt.datetime(2026, 12, 29, 9, 0, tzinfo=cst)
            self.assertEqual(mgr.get_used_sets(now=t_next), (set(), set()))
            self.assertEqual(mgr.slot_count(now=t_next), 0)
            self.assertTrue(
                mgr.record_entry(
                    {"id": "day2-1", "filename": "day2.zip"},
                    video_keys=["pexels:8"],
                    topic_key="t-8",
                    now=t_next,
                )
            )
            self.assertFalse((mgr.zips_dir / "h11.zip").exists())

    def test_start_background_loop_disabled_env_is_noop(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            mgr = online_feed.OnlineFeedManager(Path(td))
            with mock.patch.dict(os.environ, {}, clear=True):
                mgr.start_background_loop(lambda *a: None)
            self.assertIsNone(mgr._task)
            with mock.patch.dict(os.environ, {"ONLINE_FEED_ENABLED": "0"}):
                mgr.start_background_loop(lambda *a: None)
            self.assertIsNone(mgr._task)


if __name__ == "__main__":
    unittest.main(verbosity=2)
