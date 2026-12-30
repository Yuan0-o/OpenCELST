#!/usr/bin/env python3
"""Unit tests for tools/import_extracted_papers.py (pure stdlib, mocked ffmpeg/ffprobe)."""
from __future__ import annotations

import copy
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT_DIR / "tools"))

import import_extracted_papers as iep  # noqa: E402


def _make_valid_paper(pid: str = "2026-Z") -> dict:
    return {
        "schemaVersion": 2,
        "id": pid,
        "title": "2026年广东高考英语听说考试 Z卷",
        "description": "test paper",
        "partA": {
            "title": "Part A",
            "videoUrl": f"{iep.MEDIA_PRIMARY_BASE}/{pid}/partA.mp4",
            "text": "Today we visit a quiet library near the river.",
            "listenStartSec": 0.0,
            "listenEndSec": 60.0,
            "recStartSec": 60.0,
            "recEndSec": 120.0,
            "videoSource": {
                "provider": "direct_url",
                "mode": "single_stream",
                "url": f"{iep.MEDIA_PRIMARY_BASE}/{pid}/partA.mp4",
                "backupUrls": [f"{iep.MEDIA_BACKUP_BASE}/{pid}/partA.mp4"],
            },
        },
        "partB": {
            "title": "Part B",
            "scenarioZh": "情景介绍",
            "audioUrls": [
                f"{iep.MEDIA_PRIMARY_BASE}/{pid}/partB.m4a",
                f"{iep.MEDIA_BACKUP_BASE}/{pid}/partB.m4a",
            ],
            "dialogueStartSec": 0.0,
            "dialogueEndSec": 55.0,
            "threeQuestions": [
                {
                    "promptZh": f"问题{i}",
                    "computerReplyTranscript": f"Reply {i}",
                    "replyStartSec": 60.0 + i * 30,
                    "replyEndSec": 85.0 + i * 30,
                }
                for i in range(3)
            ],
            "fiveAnswers": [
                {
                    "questionEn": f"Question {i}?",
                    "references": [f"Answer {i}."],
                    "questionStartSec": 160.0 + i * 15,
                    "questionEndSec": 170.0 + i * 15,
                }
                for i in range(5)
            ],
        },
        "partC": {
            "title": "Part C",
            "storyHintZh": "梗概：故事",
            "keywords": [{"en": f"word{i}", "zh": f"词{i}"} for i in range(5)],
            "storyTranscript": "Tom walked home under a bright moon.",
            "keyPoints": ["Tom walked home."],
            "audioUrls": [
                f"{iep.MEDIA_PRIMARY_BASE}/{pid}/partC.m4a",
                f"{iep.MEDIA_BACKUP_BASE}/{pid}/partC.m4a",
            ],
        },
    }


class ImportExtractedPapersUnitTests(unittest.TestCase):
    def test_text_and_keyword_helpers(self) -> None:
        self.assertEqual(
            iep.normalize_quotes("\u2018hi\u2019 \u201cA\u201d\u2014B\u2013C\u00a0end"),
            "'hi' \"A\" - B - C end",
        )
        self.assertEqual(
            iep.clean_english_passage("Hello (note) [x]   world\u2019s ] end"),
            "Hello world's end",
        )
        self.assertEqual(
            iep.split_sentences_en("One!  Two? Three."),
            ["One!", "Two?", "Three."],
        )
        kws = iep.parse_keywords_from_legacy(
            [
                "library（图书馆）",
                "river (河流)",
                "invalid item",
                "a(甲)",
                "b(乙)",
                "c(丙)",
                "d(丁)",
            ]
        )
        self.assertEqual(len(kws), 5)
        self.assertEqual(kws[0], {"en": "library", "zh": "图书馆"})
        self.assertEqual(kws[1], {"en": "river", "zh": "河流"})

        self.assertEqual(iep.make_keypoints(""), [])
        many_sents = " ".join(f"Sent{i}." for i in range(18))
        kps = iep.make_keypoints(many_sents)
        self.assertEqual(len(kps), 9)

        words = iep._extract_word_keypoints(["The library is very interesting and peaceful near the river."])
        self.assertIn("library", words)
        self.assertIn("peaceful", words)
        self.assertNotIn("the", words)
        self.assertNotIn("very", words)
        self.assertLessEqual(len(words), 8)

    def test_window_analysis_and_validation(self) -> None:
        self.assertEqual(iep._frame_mad(b"\x00\x0a", b"\x0a\x00"), 10.0)
        self.assertEqual(iep._frame_mad(b"", b""), 0.0)

        silences = [
            (0.0, 5.0, 5.0),
            (10.0, 30.0, 20.0),
            (31.0, 43.0, 12.0),
            (60.0, 81.0, 21.0),
            (83.0, 95.0, 12.0),
            (100.0, 122.0, 22.0),
            (123.0, 134.0, 11.0),
        ]
        pairs = iep._find_contiguous_pairs(
            silences, prep_lo=18.5, prep_hi=28.0, rec_lo=9.5, rec_hi=17.0, count=3, max_gap_between_pair=5.0
        )
        self.assertEqual(len(pairs), 3)
        self.assertEqual(
            iep._find_contiguous_pairs(
                silences, prep_lo=18.5, prep_hi=28.0, rec_lo=9.5, rec_hi=17.0, count=4
            ),
            [],
        )

        self.assertEqual(
            iep.validate_part_a_window({"pid": "p1", "listenDur": 60.0, "recDur": 62.0}),
            [],
        )
        pa_errs = iep.validate_part_a_window({"pid": "p1", "listenDur": 40.0, "recDur": 80.0})
        self.assertEqual(len(pa_errs), 3)

        valid_bc = {
            "partB": {
                "dialogueEndSec": 55.0,
                "threeQuestions": [
                    {"replyStartSec": 60.0, "replyEndSec": 85.0},
                    {"replyStartSec": 90.0, "replyEndSec": 120.0},
                    {"replyStartSec": 125.0, "replyEndSec": 150.0},
                ],
                "fiveAnswers": [
                    {"questionStartSec": 160.0 + i * 12, "questionEndSec": 168.0 + i * 12}
                    for i in range(5)
                ],
            },
            "partC": {
                "firstPlayStartSec": 0.0,
                "firstPlayEndSec": 90.0,
                "secondPlayStartSec": 95.0,
                "secondPlayEndSec": 185.0,
            },
        }
        self.assertEqual(iep.validate_part_bc_windows("p1", valid_bc), [])
        bad_bc = copy.deepcopy(valid_bc)
        bad_bc["partB"]["dialogueEndSec"] = 10.0
        bad_bc["partC"]["secondPlayStartSec"] = 80.0
        bad_bc["partC"]["secondPlayEndSec"] = 110.0
        bc_errs = iep.validate_part_bc_windows("p1", bad_bc)
        self.assertTrue(any("dialogueEndSec" in e for e in bc_errs))
        self.assertTrue(any("play2" in e for e in bc_errs))

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "videos-2026").mkdir()
            (root / "videos-2026" / "2026-A.mp4").write_bytes(b"mp4")
            (root / "videos-2020").mkdir()
            (root / "videos-2020" / "2020-B.mp4").write_bytes(b"mp4")
            found = iep.find_all_extracted_videos(root)
            self.assertEqual([pid for pid, _ in found], ["2020-B", "2026-A"])

    def test_builders_and_validate_paper_json(self) -> None:
        self.assertEqual(iep.validate_paper_json(_make_valid_paper()), [])

        banned = _make_valid_paper()
        banned["description"] = "from bilibili"
        self.assertTrue(any("banned" in e for e in iep.validate_paper_json(banned)))

        bad = _make_valid_paper()
        bad["partA"]["text"] = "Hello (world)"
        bad["partA"]["videoSource"]["provider"] = "youtube"
        bad["partA"]["videoSource"]["backupUrls"] = []
        bad["partB"]["threeQuestions"] = []
        bad["partB"]["fiveAnswers"] = bad["partB"]["fiveAnswers"][:4]
        bad["partC"]["keywords"] = [{"en": "only1", "zh": ""}]
        bad["partC"]["storyTranscript"] = "Contains 中文 (bad)"
        errs = iep.validate_paper_json(bad)
        self.assertGreaterEqual(len(errs), 7)

        fields = iep._build_vps_part_a_fields(
            "2026-Z",
            "Short. A longer sentence here (ignored note).",
            {"listenEndSec": 58.2, "recStartSec": 58.2, "recEndSec": 116.5},
            {},
        )
        self.assertEqual(fields["videoUrl"], f"{iep.MEDIA_PRIMARY_BASE}/2026-Z/partA.mp4")
        self.assertEqual(fields["videoSource"]["backupUrls"], [f"{iep.MEDIA_BACKUP_BASE}/2026-Z/partA.mp4"])
        self.assertEqual(fields["videoSource"]["window"]["recordEndMs"], 116500)
        self.assertNotIn("(", fields["text"])

        with tempfile.TemporaryDirectory() as td:
            ext_dir = Path(td)
            pdir = ext_dir / "celst-papers-2016-2026" / "papers"
            pdir.mkdir(parents=True)
            ext_paper = {
                "year": 2025,
                "test": "Z",
                "partA": {"text": "First sentence. Second sentence here."},
                "partB": {
                    "role": "Alice",
                    "scenario": "和朋友讨论社区活动",
                    "dialogueTranscript": "M: Hi.\nF: Hello.",
                    "threeQuestions": [
                        {"promptZh": f"提问{i}", "referenceQuestions": [f"What is topic {i}?"], "computerAnswer": f"Reply {i}."}
                        for i in range(3)
                    ],
                    "fiveAnswers": [
                        {"question": f"Where {i}?", "referenceAnswers": [f"At school {i}."]}
                        for i in range(5)
                    ],
                },
                "partC": {
                    "summaryZh": "一个小故事",
                    "transcript": "Tom went to school early today. He met his friend.",
                    "sampleRetelling": "Tom went early and met his friend.",
                    "keywords": ["school", "early", "friend", "today", "happy"],
                },
            }
            (pdir / "2025-Z.json").write_text(json.dumps(ext_paper, ensure_ascii=False), encoding="utf-8")
            manifest_entry = {
                "partA_media": {"listenEndSec": 55.0, "recStartSec": 55.0, "recEndSec": 110.0},
                "partBC_window": {
                    "partB": {
                        "dialogueStartSec": 0.0,
                        "dialogueEndSec": 50.0,
                        "threeQuestions": [
                            {"replyStartSec": 60.0 + i * 25, "replyEndSec": 80.0 + i * 25} for i in range(3)
                        ],
                        "fiveAnswers": [
                            {"questionStartSec": 150.0 + i * 12, "questionEndSec": 158.0 + i * 12} for i in range(5)
                        ],
                    },
                    "partC": {
                        "firstPlayStartSec": 0.0,
                        "firstPlayEndSec": 80.0,
                        "secondPlayStartSec": 85.0,
                        "secondPlayEndSec": 165.0,
                    },
                },
            }
            paper_obj, idx_entry = iep._build_new_paper("2025-Z", ext_dir, manifest_entry, {})
            self.assertEqual(iep.validate_paper_json(paper_obj), [])
            self.assertEqual(idx_entry["id"], "2025-Z")
            self.assertEqual(idx_entry["year"], 2025)
            self.assertTrue(paper_obj["partC"]["storyHintZh"].startswith("梗概"))

    def test_mocked_ffmpeg_and_ffprobe_wrappers(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            src = Path(td) / "src.mp4"
            src.write_bytes(b"src")
            out_mp4 = Path(td) / "out" / "partA.mp4"
            out_m4a = Path(td) / "out" / "partB.m4a"

            fake_probe = {
                "format": {"duration": "120.5", "size": "4096"},
                "streams": [{"codec_type": "video", "width": 1280, "height": 720}],
            }
            with mock.patch("subprocess.check_output", return_value=json.dumps(fake_probe)):
                self.assertEqual(iep.ffprobe_json(src)["format"]["size"], "4096")

            fake_run = subprocess.CompletedProcess(
                args=[],
                returncode=0,
                stdout="",
                stderr=(
                    "[silencedetect] silence_end: 15.5 | silence_duration: 5.5\n"
                    "[silencedetect] silence_end: 40.0 | silence_duration: 10.0\n"
                ),
            )
            with mock.patch("subprocess.run", return_value=fake_run) as m_run:
                sils = iep.detect_silences(src, noise_db=-30, min_dur=4.0, start_sec=10.0, duration_sec=60.0)
            self.assertEqual(sils, [(20.0, 25.5, 5.5), (40.0, 50.0, 10.0)])
            cmd_used = m_run.call_args.args[0]
            self.assertIn("-ss", cmd_used)
            self.assertIn("-t", cmd_used)

            def _fake_ffmpeg(cmd: list[str], check: bool = False) -> subprocess.CompletedProcess:
                Path(cmd[-1]).write_bytes(b"encoded-bytes")
                return subprocess.CompletedProcess(args=cmd, returncode=0)

            with (
                mock.patch("subprocess.run", side_effect=_fake_ffmpeg),
                mock.patch.object(iep, "ffprobe_json", return_value=fake_probe),
            ):
                info = iep.transcode_part_a_mp4(src, out_mp4, 10.0, 70.0, 120.0, 180.5)
            self.assertTrue(out_mp4.is_file())
            self.assertEqual(info["listenEndSec"], 60.0)
            self.assertEqual(info["width"], 1280)
            self.assertEqual(info["sizeBytes"], 4096)

            with mock.patch("subprocess.run", side_effect=_fake_ffmpeg):
                size = iep.extract_m4a_slice(src, out_m4a, 20.0, 45.0)
            self.assertTrue(out_m4a.is_file())
            self.assertEqual(size, len(b"encoded-bytes"))

    def test_detect_exact_part_a_listen_start_breaks_on_first_transition(self) -> None:
        # 5fps over [70, 83] => 65 frames.
        # Static intro slide (value 10) for frames 0..37 (t=70.0..77.4).
        # Video starts at frame 38 (t=77.6, value 80) and has a later scene cut at frame 55 (t=81.0, value 200).
        fsz = 64 * 36
        frames = [bytes([10]) * fsz] * 38 + [bytes([80]) * fsz] * 17 + [bytes([200]) * fsz] * 10
        with tempfile.TemporaryDirectory() as td:
            src = Path(td) / "src.mp4"
            src.write_bytes(b"src")
            # Case 1: v_start=77.6, silence gap [76.13, 77.65] -> pulls back to 77.25 (>= 0.40s lead silence)
            with (
                mock.patch.object(iep, "_sample_gray_frames_fps", return_value=(frames, 64, 36)),
                mock.patch.object(iep, "detect_silences", return_value=[(76.13, 77.65, 1.52)]),
            ):
                ls, meta = iep.detect_exact_part_a_listen_start(src, listen_end=143.0, rec_dur=65.0)
            self.assertEqual(meta["vStartSec"], 77.6)
            self.assertAlmostEqual(ls, 77.25, places=2)
            self.assertGreaterEqual(meta["leadSilenceSec"], 0.40)
            self.assertGreaterEqual(meta["introMarginSec"], 0.15)

            # Case 2: silence gap [76.13, 78.25] -> keeps v_start=77.6 (already has 0.65s lead silence)
            with (
                mock.patch.object(iep, "_sample_gray_frames_fps", return_value=(frames, 64, 36)),
                mock.patch.object(iep, "detect_silences", return_value=[(76.13, 78.25, 2.12)]),
            ):
                ls2, meta2 = iep.detect_exact_part_a_listen_start(src, listen_end=143.0, rec_dur=65.0)
            self.assertAlmostEqual(ls2, 77.6, places=2)
            self.assertGreaterEqual(meta2["leadSilenceSec"], 0.60)
            self.assertGreaterEqual(meta2["introMarginSec"], 0.15)

            # Case 3: very short gap where v_start is near sil_start -> stays >= sil_start + 0.15
            with (
                mock.patch.object(iep, "_sample_gray_frames_fps", return_value=(frames, 64, 36)),
                mock.patch.object(iep, "detect_silences", return_value=[(77.55, 77.95, 0.40)]),
            ):
                ls3, meta3 = iep.detect_exact_part_a_listen_start(src, listen_end=143.0, rec_dur=65.0)
            self.assertAlmostEqual(ls3, 77.7, places=2)
            self.assertGreaterEqual(meta3["introMarginSec"], 0.15)

            # Case 4: no visual transition detected (v_start is None) -> still snaps into silence gap
            static_frames = [bytes([10]) * fsz] * 65
            with (
                mock.patch.object(iep, "_sample_gray_frames_fps", return_value=(static_frames, 64, 36)),
                mock.patch.object(iep, "detect_silences", return_value=[(76.13, 77.65, 1.52)]),
            ):
                ls4, meta4 = iep.detect_exact_part_a_listen_start(src, listen_end=143.0, rec_dur=65.0)
            self.assertIsNone(meta4["vStartSec"])
            self.assertAlmostEqual(ls4, 77.25, places=2)
            self.assertGreaterEqual(meta4["leadSilenceSec"], 0.40)
            self.assertGreaterEqual(meta4["introMarginSec"], 0.15)

    def test_verify_part_a_leading_audio(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            mp4 = Path(td) / "partA.mp4"
            mp4.write_bytes(b"mp4")

            ok_vol = subprocess.CompletedProcess([], 0, "", "max_volume: -48.5 dB\n")
            ok_sil = subprocess.CompletedProcess(
                [],
                0,
                "",
                "silence_start: 0\nsilence_end: 0.42 | silence_duration: 0.42\n",
            )
            with mock.patch("subprocess.run", side_effect=[ok_vol, ok_sil]):
                self.assertEqual(iep.verify_part_a_leading_audio(mp4), [])

            bad_vol = subprocess.CompletedProcess([], 0, "", "max_volume: -8.2 dB\n")
            bad_sil = subprocess.CompletedProcess([], 0, "", "silence_start: 1.2\n")
            with mock.patch("subprocess.run", side_effect=[bad_vol, bad_sil]):
                errs = iep.verify_part_a_leading_audio(mp4)
            self.assertEqual(len(errs), 2)
            self.assertTrue(any("max_volume" in e for e in errs))
            self.assertTrue(any("<=0.05s" in e for e in errs))

            inf_vol = subprocess.CompletedProcess([], 0, "", "max_volume: -inf dB\n")
            short_sil = subprocess.CompletedProcess(
                [],
                0,
                "",
                "silence_start: 0\nsilence_end: 0.12 | silence_duration: 0.12\n",
            )
            with mock.patch("subprocess.run", side_effect=[inf_vol, short_sil]):
                errs2 = iep.verify_part_a_leading_audio(mp4)
            self.assertEqual(len(errs2), 1)
            self.assertIn("leading silence", errs2[0])

    def test_load_raw_2018_e_timeline_prefers_legacy(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            legacy = Path(td) / "papers.json"
            legacy.write_text(
                json.dumps(
                    {
                        "papers": [
                            {
                                "id": "2018-E",
                                "partA": {
                                    "timeline": {
                                        "prepStartSec": 77.8,
                                        "recStartSec": 221.1,
                                        "recEndSec": 283.0,
                                    }
                                },
                            }
                        ]
                    }
                ),
                encoding="utf-8",
            )
            with mock.patch.object(iep, "CELST_LEGACY_JSON", legacy):
                tl = iep._load_raw_2018_e_timeline()
            self.assertEqual(tl["listenEndSec"], 77.8)
            self.assertEqual(tl["recStartSec"], 221.1)
            self.assertEqual(tl["recEndSec"], 283.0)


if __name__ == "__main__":
    unittest.main(verbosity=2)
