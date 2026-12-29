#!/usr/bin/env python3
"""Stdlib-only unit tests for server.assistant_jobs decoupled background runs."""
from __future__ import annotations

import asyncio
import json
import sys
import time
import unittest
from pathlib import Path

_ROOT = Path(__file__).resolve().parent.parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from server import assistant_jobs as aj


class _FakeRequest:
    def __init__(self, *, disconnect_after: int | None = None) -> None:
        self._checks = 0
        self._disconnect_after = disconnect_after
        self.disconnected = False

    async def is_disconnected(self) -> bool:
        self._checks += 1
        if self._disconnect_after is not None and self._checks > self._disconnect_after:
            self.disconnected = True
        return self.disconnected


def _parse_sse_events(frames: list[str]) -> list[dict]:
    events: list[dict] = []
    for frame in frames:
        for line in frame.splitlines():
            if not line.startswith("data:"):
                continue
            raw = line[5:].strip()
            if raw:
                events.append(json.loads(raw))
    return events


class AssistantJobsTests(unittest.TestCase):
    def test_run_continues_after_disconnect_and_resumes_exact_chars_with_emoji(self) -> None:
        async def _scenario() -> None:
            store = aj.AssistantRunStore()
            gate = asyncio.Event()
            chunks = ["你好👋", "[[split]]", "第二句：继续🚀", "[[split]]", "最后一句！"]

            async def _producer():
                yield chunks[0]
                await gate.wait()
                for c in chunks[1:]:
                    yield c
                    await asyncio.sleep(0.005)

            run, created = store.start_or_get("u1", _producer, request_id="req-1")
            self.assertTrue(created)

            # First subscriber receives first chunk, then simulates app background disconnect.
            req1 = _FakeRequest()
            frames1: list[str] = []
            async for frame in aj.stream_run_sse(run, req1, start_offset=0, ping_interval=0.5):
                frames1.append(frame)
                ev_list = _parse_sse_events([frame])
                if ev_list and ev_list[0].get("delta"):
                    req1.disconnected = True

            evs1 = _parse_sse_events(frames1)
            self.assertEqual(evs1[0]["run_id"], run.run_id)
            received1 = "".join(e.get("delta", "") for e in evs1)
            offset1 = evs1[-1]["offset"]
            self.assertEqual(received1, chunks[0])
            self.assertEqual(offset1, len(chunks[0]))
            self.assertFalse(run.is_terminal)

            # Let background LLM run finish while NO client is connected!
            gate.set()
            assert run.task is not None
            await run.task
            self.assertEqual(run.status, "completed")
            full_expected = "".join(chunks)
            self.assertEqual(run.get_text(), full_expected)

            # Second subscriber resumes from exact offset and receives the rest with zero loss/duplication.
            req2 = _FakeRequest()
            frames2: list[str] = []
            async for frame in aj.stream_run_sse(run, req2, start_offset=offset1, ping_interval=0.5):
                frames2.append(frame)
            evs2 = _parse_sse_events(frames2)
            received2 = "".join(e.get("delta", "") for e in evs2)
            self.assertEqual(received1 + received2, full_expected)
            self.assertTrue(evs2[-1].get("done"))
            self.assertEqual(evs2[-1]["offset"], len(full_expected))

        asyncio.run(_scenario())

    def test_idempotent_request_id_does_not_spawn_duplicate_run(self) -> None:
        async def _scenario() -> None:
            store = aj.AssistantRunStore()
            calls = 0

            async def _producer():
                nonlocal calls
                calls += 1
                yield "hello"

            run1, created1 = store.start_or_get("u1", _producer, request_id="same-req")
            run2, created2 = store.start_or_get("u1", _producer, request_id="same-req")
            self.assertTrue(created1)
            self.assertFalse(created2)
            self.assertIs(run1, run2)
            assert run1.task is not None
            await run1.task
            self.assertEqual(calls, 1)

            # Different user with same request_id gets an independent run.
            run3, created3 = store.start_or_get("u2", _producer, request_id="same-req")
            self.assertTrue(created3)
            self.assertIsNot(run1, run3)
            assert run3.task is not None
            await run3.task
            self.assertEqual(calls, 2)

        asyncio.run(_scenario())

    def test_explicit_cancel_stops_background_task_and_emits_cancelled(self) -> None:
        async def _scenario() -> None:
            store = aj.AssistantRunStore()
            started = asyncio.Event()

            async def _producer():
                yield "开始"
                started.set()
                await asyncio.sleep(30)
                yield "不应出现"

            run, _ = store.start_or_get("u1", _producer, request_id="cancel-req")
            await asyncio.wait_for(started.wait(), timeout=2.0)

            self.assertTrue(store.cancel("u1", run.run_id))
            assert run.task is not None
            with self.assertRaises(asyncio.CancelledError):
                await run.task
            self.assertEqual(run.status, "cancelled")

            frames = [f async for f in aj.stream_run_sse(run, _FakeRequest(), start_offset=0)]
            evs = _parse_sse_events(frames)
            self.assertEqual("".join(e.get("delta", "") for e in evs), "开始")
            self.assertTrue(evs[-1].get("done"))
            self.assertTrue(evs[-1].get("cancelled"))

        asyncio.run(_scenario())

    def test_snapshot_user_isolation_and_error_sanitizer(self) -> None:
        async def _scenario() -> None:
            store = aj.AssistantRunStore()

            async def _failing():
                yield "部分输出"
                raise RuntimeError("boom secret-key-123")

            run, _ = store.start_or_get(
                "alice",
                _failing,
                error_sanitizer=lambda e: str(e).replace("secret-key-123", "***"),
            )
            assert run.task is not None
            await run.task

            # Another user cannot read or cancel Alice's run.
            self.assertIsNone(store.get("bob", run.run_id))
            self.assertFalse(store.cancel("bob", run.run_id))

            snap = run.snapshot(offset=2)
            self.assertTrue(snap["ok"])
            self.assertEqual(snap["delta"], "输出")
            self.assertEqual(snap["offset"], 4)
            self.assertTrue(snap["done"])
            self.assertFalse(snap["cancelled"])
            self.assertEqual(snap["status"], "failed")
            self.assertIn("***", snap["error"])
            self.assertNotIn("secret-key-123", snap["error"])

        asyncio.run(_scenario())

    def test_prune_ttl_and_capacity_limits(self) -> None:
        async def _scenario() -> None:
            store = aj.AssistantRunStore(max_runs=4, max_per_user=2, ttl_seconds=10.0)

            async def _quick():
                yield "ok"

            runs = []
            for i in range(4):
                r, _ = store.start_or_get("u1", _quick, request_id=f"r-{i}")
                assert r.task is not None
                await r.task
                r.updated_at = time.time() - (10 - i)
                runs.append(r)

            store.prune()
            # Per-user cap of 2 keeps only the 2 newest terminal runs.
            self.assertIsNone(store.get("u1", runs[0].run_id))
            self.assertIsNone(store.get("u1", runs[1].run_id))
            self.assertIsNotNone(store.get("u1", runs[2].run_id))
            self.assertIsNotNone(store.get("u1", runs[3].run_id))

            # Expired terminal run is evicted.
            runs[2].updated_at = time.time() - 60.0
            store.prune()
            self.assertIsNone(store.get("u1", runs[2].run_id))
            self.assertIsNotNone(store.get("u1", runs[3].run_id))

        asyncio.run(_scenario())

    def test_merge_consecutive_messages_strips_split_and_drops_leading_assistant(self) -> None:
        merged = aj.merge_consecutive_messages([
            {"role": "assistant", "content": "欢迎语"},
            {"role": "user", "content": "你好"},
            {"role": "assistant", "content": "第一句[[split]]第二句"},
            {"role": "assistant", "content": "第三句"},
            {"role": "user", "content": "继续"},
        ])
        self.assertEqual(len(merged), 3)
        self.assertEqual(merged[0], {"role": "user", "content": "你好"})
        self.assertEqual(merged[1], {"role": "assistant", "content": "第一句\n\n第二句\n\n第三句"})
        self.assertEqual(merged[2], {"role": "user", "content": "继续"})
        self.assertNotIn("[[split]]", merged[1]["content"])

    def test_stream_sse_emits_ping_on_idle(self) -> None:
        async def _scenario() -> None:
            store = aj.AssistantRunStore()
            gate = asyncio.Event()

            async def _slow():
                await gate.wait()
                yield "完成"

            run, _ = store.start_or_get("u1", _slow)
            frames: list[str] = []
            async for frame in aj.stream_run_sse(run, _FakeRequest(), start_offset=0, ping_interval=0.03):
                frames.append(frame)
                if frame == ": ping\n\n":
                    gate.set()
            self.assertIn(": ping\n\n", frames)
            evs = _parse_sse_events(frames)
            self.assertEqual("".join(e.get("delta", "") for e in evs), "完成")
            self.assertTrue(evs[-1].get("done"))

        asyncio.run(_scenario())


if __name__ == "__main__":
    unittest.main()
