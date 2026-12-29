#!/usr/bin/env python3
"""Unit tests for server/paper_job_store.py."""
from __future__ import annotations

import contextlib
import json
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

_ROOT = Path(__file__).resolve().parent.parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from server import paper_job_store as pjs  # noqa: E402


class PaperJobStoreTests(unittest.TestCase):
    def test_sanitize_error_text_both_rust_and_python_fallback(self) -> None:
        fake_ak = "ak" + "-1234567890"
        fake_aiza = "AIza" + "SyAbCdEfGhIjKl"
        fake_coa = "coa" + "_abcdef1234"
        fake_sk = "sk" + "-9876543210"
        dirty = (
            f"HTTP 401 Bearer secret-tok-123 {fake_aiza} "
            f"{fake_ak} {fake_coa} {fake_sk} "
            "https://api.example.com/v1?key=k1&api_key=k2&token=t1&access_token=t2"
        )
        for use_py in (False, True):
            ctx = mock.patch.object(pjs, "_get_rust", return_value=None) if use_py else contextlib.nullcontext()
            with ctx:
                self.assertEqual(pjs.sanitize_error_text(""), "未知错误")
                self.assertEqual(pjs.sanitize_error_text(None), "未知错误")
                clean = pjs.sanitize_error_text(dirty)
                for leak in (
                    "secret-tok-123",
                    fake_aiza,
                    fake_ak,
                    fake_coa,
                    fake_sk,
                    "=k1",
                    "=k2",
                    "=t1",
                    "=t2",
                ):
                    self.assertNotIn(leak, clean, msg=f"use_py={use_py} leaked {leak}")
                trunc = pjs.sanitize_error_text("a" * 50, max_len=20)
                self.assertEqual(len(trunc), 20)
                self.assertTrue(trunc.endswith("..."))

    def test_section_lifecycle_and_monotonic_progress(self) -> None:
        for sec, expected_steps in (
            ("full", 6),
            ("part_a", 5),
            ("part_b", 4),
            ("part_c", 4),
            ("unknown_sec", 6),
        ):
            store = pjs.PaperJobStore()
            snap = store.create_job(
                paper_id=f"p-{sec}",
                difficulty="standard",
                topic="campus",
                client_id="c1",
                user_id="u1",
                section=sec,
            )
            jid = snap["job_id"]
            self.assertEqual(len(snap["steps"]), expected_steps)
            self.assertEqual(snap["section"], "full" if sec == "unknown_sec" else sec)
            self.assertEqual(snap["status"], "queued")
            self.assertEqual(snap["progress"], 0)
            self.assertFalse(snap["download_ready"])
            self.assertIsNone(snap["download_url"])

            keys = [s["key"] for s in snap["steps"]]
            # Unknown step key is a no-op
            store.start_step(jid, "nonexistent_step", "nope")
            self.assertEqual(store.get_job(jid)["status"], "queued")  # type: ignore[index]

            # Start second step auto-completes first step
            store.start_step(jid, keys[1], "working on step 2")
            s1 = store.get_job(jid)
            assert s1 is not None
            self.assertEqual(s1["status"], "running")
            self.assertEqual(s1["steps"][0]["status"], "done")
            self.assertEqual(s1["steps"][1]["status"], "running")
            p_after_start = s1["progress"]

            # Progress clamping & monotonicity
            store.update_step_progress(jid, keys[1], 1.5, "almost")
            s2 = store.get_job(jid)
            assert s2 is not None
            self.assertEqual(s2["steps"][1]["progress"], 0.99)
            self.assertGreaterEqual(s2["progress"], p_after_start)
            self.assertLess(s2["progress"], 100)

            store.update_step_progress(jid, keys[1], 0.1, "regression ignored")
            s3 = store.get_job(jid)
            assert s3 is not None
            self.assertEqual(s3["steps"][1]["progress"], 0.99)
            self.assertGreaterEqual(s3["progress"], s2["progress"])

            store.complete_step(jid, keys[1], "done step 2")
            self.assertEqual(store.get_job(jid)["steps"][1]["status"], "done")  # type: ignore[index]

            store.mark_succeeded(jid, zip_path=f"/tmp/{sec}.zip", headers={"X-Test": "1"})
            sf = store.get_job(jid)
            assert sf is not None
            self.assertEqual(sf["status"], "succeeded")
            self.assertEqual(sf["progress"], 100)
            self.assertTrue(sf["download_ready"])
            self.assertEqual(sf["download_url"], f"/papers/p-{sec}.zip")
            self.assertTrue(all(st["status"] == "done" for st in sf["steps"]))
            dl = store.get_download_info(jid)
            self.assertIsNotNone(dl)
            assert dl is not None
            self.assertEqual(str(dl[0]), f"/tmp/{sec}.zip")
            self.assertEqual(dl[1], {"X-Test": "1"})

    def test_failed_and_cancelled_transitions(self) -> None:
        store = pjs.PaperJobStore()
        j_fail = store.create_job(paper_id="pf", difficulty="basic", topic="t", user_id="u1")["job_id"]
        store.start_step(j_fail, "llm_script")
        store.mark_failed(j_fail, "Upstream Bearer my-secret-token error")
        snap_f = store.get_job(j_fail)
        assert snap_f is not None
        self.assertEqual(snap_f["status"], "failed")
        self.assertNotIn("my-secret-token", snap_f["error"])
        self.assertIsNone(store.get_download_info(j_fail))
        # Cannot cancel an already failed job
        self.assertEqual(store.mark_cancelled(j_fail)["status"], "failed")  # type: ignore[index]

        # Explicit step_key on mark_failed
        j_fail2 = store.create_job(paper_id="pf2", difficulty="basic", topic="t", user_id="u1")["job_id"]
        store.mark_failed(j_fail2, "zip error", step_key="zip_verify")
        self.assertEqual(store.get_job(j_fail2)["current_step"], "zip_verify")  # type: ignore[index]

        # Cannot cancel already succeeded job
        j_ok = store.create_job(paper_id="pok", difficulty="basic", topic="t")["job_id"]
        store.mark_succeeded(j_ok, zip_path="/tmp/ok.zip")
        self.assertEqual(store.mark_cancelled(j_ok)["status"], "succeeded")  # type: ignore[index]

        # Cancel missing job -> None
        self.assertIsNone(store.mark_cancelled("missing-job-id"))

        # Cancel running job -> ignores all subsequent updates
        j_c = store.create_job(paper_id="pc", difficulty="basic", topic="t")["job_id"]
        store.start_step(j_c, "video_clips")
        store.mark_cancelled(j_c, "stopped by user")
        self.assertTrue(store.is_cancelled(j_c))
        store.start_step(j_c, "llm_script")
        store.update_step_progress(j_c, "llm_script", 0.5)
        store.complete_step(j_c, "llm_script")
        store.mark_succeeded(j_c, zip_path="/tmp/should-not-stick.zip")
        store.mark_failed(j_c, "late failure")
        sc = store.get_job(j_c)
        assert sc is not None
        self.assertEqual(sc["status"], "cancelled")
        self.assertIsNone(store.get_download_info(j_c))

    def test_queries_stale_tracking_and_cancelled_paper_ids(self) -> None:
        store = pjs.PaperJobStore()
        j1 = store.create_job(paper_id="dup", difficulty="basic", topic="t1", client_id="c1", user_id="u1")["job_id"]
        time.sleep(0.002)
        j2 = store.create_job(paper_id="dup", difficulty="basic", topic="t2", client_id="c1", user_id="u1")["job_id"]
        j3 = store.create_job(paper_id="other", difficulty="basic", topic="t3", client_id="c2", user_id="u2")["job_id"]
        store.mark_succeeded(j1, zip_path="/tmp/1.zip")

        self.assertEqual(store.active_job_ids_for_client("c1"), [j2])
        self.assertEqual(store.active_job_ids_for_client(""), [])
        self.assertEqual(store.count_active_jobs(), 2)
        self.assertEqual([x["job_id"] for x in store.active_jobs_for_user("u1")], [j2])
        self.assertEqual(store.active_jobs_for_user(""), [])
        self.assertEqual(len(store.list_jobs_for_user("u1", limit=1)), 1)
        self.assertEqual(store.list_jobs_for_user(""), [])
        self.assertEqual(store.find_job_by_paper_id("dup")["job_id"], j2)  # type: ignore[index]
        self.assertIsNone(store.find_job_by_paper_id("nope"))

        # Stale active job detection & touch_job
        with store._lock:
            store._jobs[j2]["last_seen_at"] = time.time() - 120
            store._jobs[j3]["last_seen_at"] = time.time() - 120
        self.assertEqual(set(store.find_stale_active_job_ids(60.0)), {j2, j3})
        store.touch_job(j2)
        self.assertEqual(store.find_stale_active_job_ids(60.0), [j3])

        # Cancelled paper ID registry (one-shot consume + TTL pruning)
        store.record_cancelled_paper_id("pc-1")
        self.assertTrue(store.consume_cancelled_paper_id("pc-1"))
        self.assertFalse(store.consume_cancelled_paper_id("pc-1"))
        store.record_cancelled_paper_id("pc-old")
        with store._lock:
            store._cancelled_paper_ids["pc-old"] = time.time() - 999
        store.prune()
        self.assertFalse(store.consume_cancelled_paper_id("pc-old"))

    def test_persistence_restart_recovery_and_eviction(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "jobs.json"
            s1 = pjs.PaperJobStore(persist_path=p)
            jq = s1.create_job(paper_id="q", difficulty="basic", topic="t")["job_id"]
            jr = s1.create_job(paper_id="r", difficulty="basic", topic="t")["job_id"]
            js = s1.create_job(paper_id="s", difficulty="basic", topic="t")["job_id"]
            jc = s1.create_job(paper_id="c", difficulty="basic", topic="t")["job_id"]
            s1.start_step(jr, "llm_script")
            s1.mark_succeeded(js, zip_path="/tmp/s.zip")
            s1.mark_cancelled(jc, "bye")

            # Reloading simulates server restart: queued/running -> failed
            s2 = pjs.PaperJobStore(persist_path=p)
            self.assertEqual(s2.get_job(jq)["status"], "failed")  # type: ignore[index]
            self.assertIn("服务重启", s2.get_job(jq)["error"])  # type: ignore[index]
            self.assertEqual(s2.get_job(jr)["status"], "failed")  # type: ignore[index]
            self.assertEqual(s2.get_job(js)["status"], "succeeded")  # type: ignore[index]
            self.assertEqual(s2.get_job(jc)["status"], "cancelled")  # type: ignore[index]

            # Corrupt persist file does not crash startup
            bad_p = Path(td) / "corrupt.json"
            bad_p.write_text("{bad json", encoding="utf-8")
            s3 = pjs.PaperJobStore(persist_path=bad_p)
            self.assertEqual(s3.count_active_jobs(), 0)

        # Max-jobs eviction prefers oldest terminal job over active job
        s_cap = pjs.PaperJobStore(max_jobs=2, ttl_seconds=1.0)
        ja = s_cap.create_job(paper_id="active", difficulty="basic", topic="t")["job_id"]
        jt = s_cap.create_job(paper_id="term", difficulty="basic", topic="t")["job_id"]
        s_cap.mark_succeeded(jt, zip_path="/tmp/t.zip")
        jn = s_cap.create_job(paper_id="new", difficulty="basic", topic="t")["job_id"]
        self.assertIsNone(s_cap.get_job(jt))
        self.assertIsNotNone(s_cap.get_job(ja))
        self.assertIsNotNone(s_cap.get_job(jn))

        # TTL eviction removes expired terminal jobs while keeping active ones
        s_ttl = pjs.PaperJobStore(max_jobs=10, ttl_seconds=5.0)
        j_act = s_ttl.create_job(paper_id="a", difficulty="basic", topic="t")["job_id"]
        j_exp = s_ttl.create_job(paper_id="e", difficulty="basic", topic="t")["job_id"]
        s_ttl.mark_succeeded(j_exp, zip_path="/tmp/e.zip")
        with s_ttl._lock:
            s_ttl._jobs[j_exp]["updated_at"] = time.time() - 60
            s_ttl._jobs[j_act]["updated_at"] = time.time() - 60
        self.assertIsNone(s_ttl.get_job(j_exp))
        self.assertIsNotNone(s_ttl.get_job(j_act))

    def test_unified_single_concurrency_queue_metrics_across_sections(self) -> None:
        store = pjs.PaperJobStore(max_jobs=16, ttl_seconds=60.0)
        j1 = store.create_job(paper_id="p1", difficulty="standard", topic="t1", section="full", user_id="u1")["job_id"]
        j2 = store.create_job(paper_id="p2", difficulty="standard", topic="t2", section="part_a", user_id="u2")["job_id"]
        j3 = store.create_job(paper_id="p3", difficulty="standard", topic="t3", section="part_b", user_id="u3")["job_id"]

        store.start_step(j1, "video_clips", "starting")
        s1 = store.get_job(j1)
        s2 = store.get_job(j2)
        s3 = store.get_job(j3)
        self.assertIsNotNone(s1)
        self.assertIsNotNone(s2)
        self.assertIsNotNone(s3)
        self.assertFalse(s1["queued"])
        self.assertEqual(s1["ahead_count"], 0)
        self.assertEqual(s1["queue_total"], 3)

        self.assertTrue(s2["queued"])
        self.assertEqual(s2["ahead_count"], 1)
        self.assertEqual(s2["queue_position"], 2)
        self.assertEqual(s2["queue_total"], 3)
        self.assertIn("前方还有 1 人", s2["message"])

        self.assertTrue(s3["queued"])
        self.assertEqual(s3["ahead_count"], 2)
        self.assertEqual(s3["queue_position"], 3)
        self.assertEqual(s3["queue_total"], 3)
        self.assertIn("前方还有 2 人", s3["message"])

        # Cancelling j2 immediately shifts j3 forward in the unified queue
        store.mark_cancelled(j2)
        s3_after = store.get_job(j3)
        self.assertIsNotNone(s3_after)
        self.assertEqual(s3_after["ahead_count"], 1)
        self.assertEqual(s3_after["queue_position"], 2)
        self.assertEqual(s3_after["queue_total"], 2)

        # Completing j1 leaves j3 next in line
        store.mark_succeeded(j1, zip_path="/tmp/p1.zip")
        s3_next = store.get_job(j3)
        self.assertIsNotNone(s3_next)
        self.assertEqual(s3_next["ahead_count"], 0)
        self.assertEqual(s3_next["queue_position"], 1)
        self.assertEqual(s3_next["queue_total"], 1)


if __name__ == "__main__":
    unittest.main()
