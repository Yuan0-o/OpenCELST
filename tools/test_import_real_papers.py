#!/usr/bin/env python3
"""Unit tests for tools/import_real_papers.py and integrity checks across all 48 real papers."""
from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
TOOLS_DIR = ROOT_DIR / "tools"
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

import import_real_papers as irp  # noqa: E402


class ImportRealPapersHelpersTests(unittest.TestCase):
    def test_text_normalization_and_cleaning(self) -> None:
        self.assertEqual(irp.normalize_quotes("“Tom’s” — ‘book’–\u00a0ok"), '"Tom\'s"  -  \'book\' -  ok')
        self.assertEqual(irp.clean_english_passage("Hello (note) [x]   world!"), "Hello world!")
        self.assertEqual(irp.split_sentences_en("One. Two? Three!"), ["One.", "Two?", "Three!"])

    def test_extract_topic(self) -> None:
        self.assertEqual(irp.extract_topic({"topic": "校园环保"}), "校园环保")
        self.assertEqual(irp.extract_topic({"videoTitle": "【Part B】油纸伞 Oil-paper Umbrella"}), "油纸伞")
        self.assertEqual(irp.extract_topic({}), "情景对话")

    def test_parse_vocab_hints_and_keywords(self) -> None:
        self.assertEqual(irp.parse_vocab_hints(""), [])
        self.assertEqual(irp.parse_vocab_hints("生词：a 苹果；b 香蕉\nc 橙子"), ["a 苹果", "b 香蕉", "c 橙子"])
        kws = irp.parse_keywords([f"w{i}（中{i}）" for i in range(7)])
        self.assertEqual(len(kws), 5)
        self.assertEqual(kws[0], {"en": "w0", "zh": "中0"})

    def test_slice_2017_monologue_and_clean_sample_retell(self) -> None:
        raw = "Intro Tom’s story began. Middle (noise). It ended well. Trailing Chinese."
        sliced = irp.slice_2017_monologue(raw, "Tom's story", "ended well.")
        self.assertEqual(sliced, "Tom's story began. Middle . It ended well.")

        retell = "Version One: Tom walked home. Version Two: Another version."
        self.assertEqual(irp.clean_sample_retell(retell, "fb"), "Tom walked home.")
        self.assertEqual(irp.clean_sample_retell("", "fallback"), "fallback")

    def test_build_audio_urls(self) -> None:
        urls = irp.build_audio_urls("/2026-A/partB.m4a")
        self.assertEqual(len(urls), 2)
        self.assertTrue(all(u.endswith("/2026-A/partB.m4a") for u in urls))

    def test_validate_converted_reports_specific_errors(self) -> None:
        valid = {
            "id": "2099-A",
            "partA": {
                "text": "Hello world.",
                "bvid": "BV1xx411c7mD",
                "cid": 123,
                "videoUrl": "https://example.com/a.mp4",
                "listenStartSec": 0.0,
                "listenEndSec": 10.0,
                "recStartSec": 10.0,
                "recEndSec": 20.0,
            },
            "partB": {
                "scenarioZh": "情景",
                "audioUrls": ["u1", "u2"],
                "dialogueStartSec": 0.0,
                "dialogueEndSec": 30.0,
                "threeQuestions": [
                    {"promptZh": "q", "computerReplyTranscript": "r", "replyStartSec": 1.0, "replyEndSec": 2.0}
                    for _ in range(3)
                ],
                "fiveAnswers": [
                    {"questionEn": "Q?", "references": ["A"], "questionStartSec": 1.0, "questionEndSec": 2.0}
                    for _ in range(5)
                ],
            },
            "partC": {
                "storyHintZh": "梗概",
                "keywords": [{"en": f"k{i}", "zh": f"词{i}"} for i in range(5)],
                "storyTranscript": "Tom read a book.",
                "keyPoints": ["Tom read a book"],
                "audioUrls": ["u1", "u2"],
            },
        }
        self.assertEqual(irp.validate_converted(valid), [])

        bad = {
            "id": "bad",
            "partA": {"text": "Bad (bracket)", "listenStartSec": 5, "listenEndSec": 1, "recStartSec": 2, "recEndSec": 1},
            "partB": {"scenarioZh": "", "audioUrls": ["only-one"], "dialogueStartSec": 5, "dialogueEndSec": 1, "threeQuestions": [], "fiveAnswers": []},
            "partC": {"storyHintZh": "", "keywords": [], "storyTranscript": "English 中文 (bad)", "keyPoints": [], "audioUrls": []},
        }
        errs = "\n".join(irp.validate_converted(bad))
        self.assertIn("brackets", errs)
        self.assertIn("Chinese characters", errs)
        self.assertIn("threeQuestions len=0", errs)
        self.assertIn("fiveAnswers len=0", errs)


class RealPapersCatalogIntegrityTests(unittest.TestCase):
    def test_48_real_papers_catalog_order_and_assets_sync(self) -> None:
        papers_idx_path = ROOT_DIR / "papers" / "index.json"
        assets_idx_path = ROOT_DIR / "assets" / "papers" / "index.json"
        papers_idx = json.loads(papers_idx_path.read_text(encoding="utf-8"))
        assets_idx = json.loads(assets_idx_path.read_text(encoding="utf-8"))

        self.assertEqual(len(papers_idx), 48)
        self.assertEqual(papers_idx[0]["id"], "2026-A")
        ids = [e["id"] for e in papers_idx]
        self.assertEqual(len(ids), len(set(ids)))
        self.assertIn("2018-E", ids)

        # Ordered newest-first by (-year, set)
        sort_keys = [(-int(e["year"]), str(e["set"])) for e in papers_idx]
        self.assertEqual(sort_keys, sorted(sort_keys))

        # assets/papers/index.json matches IDs and order
        self.assertEqual([e["id"] for e in assets_idx], ids)

        for entry in papers_idx:
            pid = entry["id"]
            p_file = ROOT_DIR / "papers" / "real" / f"{pid}.json"
            a_file = ROOT_DIR / "assets" / "papers" / f"{pid}.json"
            self.assertTrue(p_file.is_file(), msg=f"missing {p_file}")
            self.assertTrue(a_file.is_file(), msg=f"missing {a_file}")
            raw_p = p_file.read_bytes()
            raw_a = a_file.read_bytes()
            self.assertEqual(raw_p, raw_a, msg=f"drift between papers/real and assets/papers for {pid}")

            raw_text = raw_p.decode("utf-8")
            self.assertNotIn(".celst" + ".zip", raw_text, msg=pid)
            self.assertNotIn(".ocelst" + ".zip", raw_text, msg=pid)

            paper = json.loads(raw_text)
            self.assertEqual(paper["id"], pid)
            flow = paper.get("flow") or {}
            self.assertEqual(flow.get("partBReplyPlayCount"), 2, msg=f"{pid} flow.partBReplyPlayCount")
            self.assertEqual(flow.get("partBReplyGapMs"), 5000, msg=f"{pid} flow.partBReplyGapMs")
            self.assertEqual(flow.get("partBAnsPlayCount"), 2, msg=f"{pid} flow.partBAnsPlayCount")
            self.assertEqual(flow.get("partBAnsGapMs"), 5000, msg=f"{pid} flow.partBAnsGapMs")
            self.assertEqual(flow.get("partBAnsLeadPauseMs"), 2700, msg=f"{pid} flow.partBAnsLeadPauseMs")
            self.assertEqual(flow.get("partBAskPrepSec"), 20, msg=f"{pid} flow.partBAskPrepSec")
            self.assertEqual(flow.get("partBAskRecordSec"), 10, msg=f"{pid} flow.partBAskRecordSec")
            self.assertEqual(flow.get("partBAnsPrepSec"), 10, msg=f"{pid} flow.partBAnsPrepSec")
            self.assertEqual(flow.get("partBAnsRecordSec"), 10, msg=f"{pid} flow.partBAnsRecordSec")
            pa, pb, pc = paper["partA"], paper["partB"], paper["partC"]

            self.assertTrue(pa.get("text", "").strip(), msg=f"{pid} empty partA.text")
            self.assertTrue(pa.get("videoUrl") or pa.get("videoSource"), msg=f"{pid} missing video")
            self.assertLess(float(pa["listenStartSec"]), float(pa["listenEndSec"]), msg=pid)
            self.assertLess(float(pa["recStartSec"]), float(pa["recEndSec"]), msg=pid)

            self.assertTrue(pb.get("scenarioZh", "").strip(), msg=f"{pid} empty scenarioZh")
            self.assertEqual(len(pb.get("threeQuestions") or []), 3, msg=pid)
            self.assertEqual(len(pb.get("fiveAnswers") or []), 5, msg=pid)
            self.assertTrue(len(pb.get("audioUrls") or []) >= 1, msg=pid)
            for idx, q in enumerate(pb["threeQuestions"]):
                self.assertEqual(q.get("replyPlayCount"), 2, msg=f"{pid} 3Q[{idx}] replyPlayCount")
                self.assertEqual(q.get("replyGapMs"), 5000, msg=f"{pid} 3Q[{idx}] replyGapMs")
                dur = float(q["replyEndSec"]) - float(q["replyStartSec"])
                self.assertTrue(10.0 <= dur <= 42.0, msg=f"{pid} 3Q[{idx}] dur={dur:.2f}s")
            for idx, a in enumerate(pb["fiveAnswers"]):
                self.assertEqual(a.get("questionPlayCount"), 2, msg=f"{pid} 5A[{idx}] questionPlayCount")
                self.assertEqual(a.get("questionGapMs"), 5000, msg=f"{pid} 5A[{idx}] questionGapMs")
                self.assertIs(a.get("includesLeadIn"), False, msg=f"{pid} 5A[{idx}] includesLeadIn")
                dur = float(a["questionEndSec"]) - float(a["questionStartSec"])
                self.assertTrue(0.8 <= dur <= 10.5, msg=f"{pid} 5A[{idx}] dur={dur:.2f}s")

            self.assertTrue(pc.get("storyHintZh", "").strip(), msg=f"{pid} empty storyHintZh")
            self.assertTrue(len(pc.get("keywords") or []) >= 1, msg=pid)
            self.assertTrue(pc.get("storyTranscript", "").strip(), msg=f"{pid} empty storyTranscript")
            self.assertTrue(len(pc.get("keyPoints") or []) >= 1, msg=pid)
            self.assertTrue(len(pc.get("audioUrls") or []) >= 1, msg=pid)


if __name__ == "__main__":
    unittest.main()
