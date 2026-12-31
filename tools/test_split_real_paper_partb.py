#!/usr/bin/env python3
"""Unit tests for tools/split_real_paper_partb.py envelope splitting helpers."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

try:
    import numpy as np
except ImportError:
    np = None  # type: ignore[assignment]

ROOT_DIR = Path(__file__).resolve().parent.parent
TOOLS_DIR = ROOT_DIR / "tools"
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

if np is not None:
    import split_real_paper_partb as sp  # noqa: E402
else:
    sp = None  # type: ignore[assignment]


def _make_speech_pattern(duration_sec: float, seed: int) -> "np.ndarray":
    rng = np.random.default_rng(seed)
    n = int(round(duration_sec * sp.FRAME_HZ))
    # Build modulated syllabic energy with pauses
    env = np.zeros(n, dtype=np.float32)
    t = 0
    while t < n:
        burst = int(rng.integers(12, 45))
        pause = int(rng.integers(4, 18))
        b_end = min(n, t + burst)
        x = np.linspace(0, np.pi, max(1, b_end - t), dtype=np.float32)
        amp = float(rng.uniform(0.35, 1.0))
        env[t:b_end] = amp * np.sin(x)
        t = b_end + pause
    # Ensure non-silent start/end edges
    if n >= 5:
        env[:3] = np.maximum(env[:3], 0.4)
        env[-3:] = np.maximum(env[-3:], 0.4)
    return env


def _concat_with_silence(*segments: tuple[str, float, "np.ndarray | None"]) -> "np.ndarray":
    chunks = []
    for kind, dur, data in segments:
        if kind == "sil":
            chunks.append(np.full(int(round(dur * sp.FRAME_HZ)), 0.001, dtype=np.float32))
        else:
            assert data is not None
            chunks.append(data)
    return np.concatenate(chunks)


@unittest.skipUnless(np is not None, "numpy not installed in CI stdlib env")
class SplitRealPaperPartBTests(unittest.TestCase):
    def test_split_3q_normal(self) -> None:
        reply = _make_speech_pattern(25.0, seed=1)
        env = _concat_with_silence(
            ("sil", 2.0, None),
            ("sp", 25.0, reply),
            ("sil", 2.7, None),
            ("sp", 25.0, reply),
            ("sil", 2.0, None),
        )
        res = sp.split_three_question_reply(env, 1.5, 55.2, len(env) / sp.FRAME_HZ)
        self.assertGreaterEqual(res["corr"], 0.95)
        self.assertAlmostEqual(res["play1DurSec"], 25.0, delta=0.3)
        self.assertAlmostEqual(res["gapDurSec"], 2.7, delta=0.3)
        rep, _, _ = sp.has_internal_repeat(env, res["startSec"], res["endSec"])
        self.assertFalse(rep)
        self.assertLessEqual(res["endSec"], 27.5)

    def test_split_3q_trailing_prompt_leakage(self) -> None:
        reply = _make_speech_pattern(22.0, seed=2)
        leaked_prompt = _make_speech_pattern(11.0, seed=99)
        env = _concat_with_silence(
            ("sil", 1.0, None),
            ("sp", 22.0, reply),
            ("sil", 2.6, None),
            ("sp", 22.0, reply),
            ("sil", 1.2, None),
            ("sp", 11.0, leaked_prompt),
            ("sil", 1.0, None),
        )
        res = sp.split_three_question_reply(env, 0.8, len(env) / sp.FRAME_HZ, len(env) / sp.FRAME_HZ)
        self.assertGreaterEqual(res["corr"], 0.95)
        self.assertAlmostEqual(res["play1DurSec"], 22.0, delta=0.3)
        self.assertLess(res["endSec"], 24.0)

    def test_split_5a_leading_prompt_leakage(self) -> None:
        lead = _make_speech_pattern(3.2, seed=10)
        q = _make_speech_pattern(3.5, seed=11)
        env = _concat_with_silence(
            ("sil", 5.0, None),
            ("sp", 3.2, lead),
            ("sil", 2.7, None),
            ("sp", 3.5, q),
            ("sil", 2.6, None),
            ("sp", 3.5, q),
            ("sil", 10.0, None),
        )
        orig_end = 5.0 + 3.2 + 2.7 + 3.5 + 2.6 + 3.5
        res = sp.split_five_answer_question(env, 4.5, orig_end, 0.0, len(env) / sp.FRAME_HZ)
        self.assertGreaterEqual(res["corr"], 0.95)
        self.assertAlmostEqual(res["qDurSec"], 3.5, delta=0.25)
        self.assertAlmostEqual(res["gapDurSec"], 2.6, delta=0.25)
        # Should pick Play 2 cleanly isolated after gap
        self.assertGreater(res["startSec"], 14.5)
        self.assertLess(res["startSec"], 17.1)
        self.assertAlmostEqual(res["endSec"], orig_end + 0.9, delta=0.25)

    def test_split_5a_preserves_soft_tail_and_clipped_orig_end(self) -> None:
        lead = _make_speech_pattern(2.8, seed=30)
        q = _make_speech_pattern(2.6, seed=31)
        # Append a 0.30s soft trailing consonant decaying around -44 dB relative to peak
        soft_len = int(round(0.30 * sp.FRAME_HZ))
        peak = float(np.max(q))
        soft_amp = peak * (10.0 ** (-44.0 / 20.0))
        soft_tail = np.full(soft_len, soft_amp, dtype=np.float32)
        q_with_tail = np.concatenate([q, soft_tail])
        later_burst = _make_speech_pattern(2.0, seed=32)

        env = _concat_with_silence(
            ("sil", 4.0, None),
            ("sp", 2.8, lead),
            ("sil", 2.0, None),
            ("sp", 2.9, q_with_tail),
            ("sil", 1.8, None),
            ("sp", 2.9, q_with_tail),
            ("sil", 2.5, None),
            ("sp", 2.0, later_burst),
            ("sil", 2.0, None),
        )
        p2_start = 4.0 + 2.8 + 2.0 + 2.9 + 1.8
        true_speech_end = p2_start + 2.9
        clipped_orig_end = true_speech_end - 0.50
        res = sp.split_five_answer_question(env, p2_start, clipped_orig_end, 0.0, len(env) / sp.FRAME_HZ)
        self.assertGreaterEqual(res["corr"], 0.85)
        self.assertGreaterEqual(res["endSec"], true_speech_end + 0.85)
        self.assertLess(res["endSec"], true_speech_end + 2.25)

    def test_refine_tail_ignores_single_frame_click(self) -> None:
        q = _make_speech_pattern(2.5, seed=41)
        env = _concat_with_silence(
            ("sil", 2.0, None),
            ("sp", 2.5, q),
            ("sil", 3.0, None),
        )
        s_frame = int(round(2.0 * sp.FRAME_HZ))
        e_frame = int(round(4.5 * sp.FRAME_HZ))
        speech_end = 4.5
        peak = float(np.max(q))
        click_amp = peak * (10.0 ** (-38.0 / 20.0))
        click_frame = e_frame + int(round(0.30 * sp.FRAME_HZ))
        env[click_frame : click_frame + 2] = click_amp

        end_sec = sp.refine_speech_tail_end(env, s_frame, e_frame, len(env) / sp.FRAME_HZ)
        self.assertGreaterEqual(end_sec, speech_end + 0.85)

    def test_split_5a_play2_only_original_window(self) -> None:
        lead = _make_speech_pattern(2.8, seed=20)
        q = _make_speech_pattern(2.9, seed=21)
        env = _concat_with_silence(
            ("sil", 5.0, None),
            ("sp", 2.8, lead),
            ("sil", 1.5, None),
            ("sp", 2.9, q),
            ("sil", 1.3, None),
            ("sp", 2.9, q),
            ("sil", 10.0, None),
        )
        p2_start = 5.0 + 2.8 + 1.5 + 2.9 + 1.3
        orig_end = p2_start + 2.9
        # Old JSON only stored Play 2 start..end
        res = sp.split_five_answer_question(env, p2_start, orig_end, 0.0, len(env) / sp.FRAME_HZ)
        self.assertGreaterEqual(res["corr"], 0.95)
        self.assertAlmostEqual(res["qDurSec"], 2.9, delta=0.25)
        self.assertAlmostEqual(res["p2StartSec"], p2_start, delta=0.2)
        rep, _, _ = sp.has_internal_repeat(env, res["startSec"], res["endSec"])
        self.assertFalse(rep)


if __name__ == "__main__":
    unittest.main()
