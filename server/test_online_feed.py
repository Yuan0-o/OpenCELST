import asyncio
import datetime as dt
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from server import online_feed, part_a_video


class OnlineFeedTests(unittest.TestCase):
    def test_working_hours_gate_cst(self) -> None:
        cst = dt.timezone(dt.timedelta(hours=8))
        self.assertFalse(online_feed.is_working_hour(dt.datetime(2026, 12, 28, 7, 59, tzinfo=cst)))
        self.assertTrue(online_feed.is_working_hour(dt.datetime(2026, 12, 28, 8, 0, tzinfo=cst)))
        self.assertTrue(online_feed.is_working_hour(dt.datetime(2026, 12, 28, 17, 59, tzinfo=cst)))
        self.assertFalse(online_feed.is_working_hour(dt.datetime(2026, 12, 28, 18, 0, tzinfo=cst)))
        self.assertFalse(online_feed.is_working_hour(dt.datetime(2026, 12, 28, 23, 30, tzinfo=cst)))

    def test_same_day_dedup_hourly_rotation_and_20_card_cap(self) -> None:
        cst = dt.timezone(dt.timedelta(hours=8))
        t_9 = dt.datetime(2026, 12, 28, 9, 10, tzinfo=cst)
        t_10 = dt.datetime(2026, 12, 28, 10, 5, tzinfo=cst)
        t_next_day = dt.datetime(2026, 12, 29, 9, 0, tzinfo=cst)
        with tempfile.TemporaryDirectory() as td:
            mgr = online_feed.OnlineFeedManager(Path(td), max_cards=20)
            for i in range(25):
                ok = mgr.record_entry(
                    {"id": f"online-9-{i}", "title": f"Paper {i}", "topic": f"topic-{i}"},
                    slot=online_feed.hour_slot_for(t_9),
                    video_keys=[f"coverr:vid-{i}"],
                    topic_key=f"topic-{i}",
                    now=t_9,
                )
                self.assertEqual(ok, i < 20)
            self.assertEqual(mgr.slot_count(now=t_9), 20)
            # Duplicate video key on same day rejected in next hour slot
            dup_ok = mgr.record_entry(
                {"id": "online-10-dup", "title": "Dup", "topic": "fresh-topic"},
                slot=online_feed.hour_slot_for(t_10),
                video_keys=["coverr:vid-0"],
                topic_key="fresh-topic",
                now=t_10,
            )
            self.assertFalse(dup_ok)
            # New video + topic accepted in next hour slot and rotates feed
            fresh_ok = mgr.record_entry(
                {"id": "online-10-1", "title": "Fresh 1", "topic": "fresh-topic-1"},
                slot=online_feed.hour_slot_for(t_10),
                video_keys=["vimeo:v-100"],
                topic_key="fresh-topic-1",
                now=t_10,
            )
            self.assertTrue(fresh_ok)
            feed_10 = mgr.get_public_feed(now=t_10)
            self.assertEqual(len(feed_10["items"]), 1)
            self.assertEqual(feed_10["items"][0]["id"], "online-10-1")
            # Next day resets dedup sets so vid-0 is allowed again
            next_ok = mgr.record_entry(
                {"id": "online-day2-0", "title": "Day2 0", "topic": "topic-0"},
                slot=online_feed.hour_slot_for(t_next_day),
                video_keys=["coverr:vid-0"],
                topic_key="topic-0",
                now=t_next_day,
            )
            self.assertTrue(next_ok)

    def test_vimeo_and_europeana_key_resolution_and_provider_order(self) -> None:
        env = {
            "VIMEO_ACCESS_TOKEN": "tok-a",
            "VIMEO_ACCESS_TOKEN_2": "tok-b",
            "EUROPEANA_API_KEY": "eu-1",
        }
        self.assertEqual(part_a_video.resolve_vimeo_tokens(env), ["tok-a", "tok-b"])
        self.assertEqual(part_a_video.resolve_europeana_keys(env), ["eu-1"])
        self.assertIn("coverr", part_a_video.DEFAULT_STOCK_PROVIDER_ORDER)
        self.assertIn("vimeo", part_a_video.DEFAULT_STOCK_PROVIDER_ORDER)
        self.assertIn("europeana", part_a_video.DEFAULT_STOCK_PROVIDER_ORDER)

    def test_next_rotation_iso_inside_and_outside_hours(self) -> None:
        cst = dt.timezone(dt.timedelta(hours=8))
        r1 = online_feed.next_rotation_iso(dt.datetime(2026, 12, 28, 9, 30, tzinfo=cst))
        self.assertIn("T10:00:00+08:00", r1)
        r2 = online_feed.next_rotation_iso(dt.datetime(2026, 12, 28, 19, 0, tzinfo=cst))
        self.assertIn("2026-12-29T08:00:00+08:00", r2)
        with mock.patch.dict("os.environ", {"COVERR_API_KEY": "c1"}):
            self.assertEqual(part_a_video.resolve_coverr_keys(), ["c1"])

    def test_build_one_online_feed_paper_does_not_deadlock_and_passes_prefetched(self) -> None:
        import json
        import zipfile
        try:
            from server import app as server_app
        except ImportError:
            self.skipTest("fastapi runtime unavailable")

        with tempfile.TemporaryDirectory() as td:
            mgr = online_feed.OnlineFeedManager(Path(td), max_cards=20)
            captured: dict[str, object] = {}
            fake_clips = {
                "theme": "ocean",
                "clips": [
                    {
                        "source": "vimeo",
                        "asset_id": "vm-42",
                        "url": "https://player.vimeo.com/video/42",
                        "poster_url": "https://i.vimeocdn.com/42.jpg",
                        "title": "Ocean",
                    }
                ],
            }
            fake_zip = Path(td) / "src.zip"
            with zipfile.ZipFile(fake_zip, "w") as zf:
                zf.writestr(
                    "manifest.json",
                    json.dumps(
                        {
                            "title": "Ocean Paper",
                            "partA": {
                                "videoSource": {
                                    "clips": [
                                        {
                                            "provider": "vimeo",
                                            "assetId": "vm-42",
                                            "url": "https://player.vimeo.com/video/42",
                                            "posterUrl": "https://i.vimeocdn.com/42.jpg",
                                        }
                                    ]
                                }
                            },
                        }
                    ),
                )

            async def _fake_prefetch(**_kw):
                return fake_clips

            async def _fake_run(**kw):
                # Re-acquire semaphore just like real _run_paper_generation does;
                # would deadlock immediately if caller still held GEN_SEMAPHORE.
                async with server_app.GEN_SEMAPHORE:
                    captured.update(kw)
                    return fake_zip, {"X-Paper-Title": "Ocean Paper"}

            with (
                mock.patch.object(server_app, "GEN_SEMAPHORE", asyncio.Semaphore(1)),
                mock.patch.object(server_app, "FEED_MANAGER", mgr),
                mock.patch.object(server_app.part_a_video, "prefetch_random_part_a_clips", side_effect=_fake_prefetch),
                mock.patch.object(server_app.llm_failover, "resolve_providers", return_value=[object()]),
                mock.patch.object(server_app, "_run_paper_generation", side_effect=_fake_run),
            ):
                result = asyncio.run(
                    asyncio.wait_for(
                        server_app._build_one_online_feed_paper("2026122815", set(), set()),
                        timeout=3.0,
                    )
                )

            self.assertIsNotNone(result)
            self.assertIs(captured.get("prefetched_override"), fake_clips)
            self.assertEqual(result["entry"]["sourceProvider"], "vimeo")


if __name__ == "__main__":
    unittest.main()
