#!/usr/bin/env python3
"""Unit tests for tools/rearrange_r2_papers.py (pure stdlib, offline)."""
from __future__ import annotations

import io
import json
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parent.parent
TOOLS_DIR = REPO_ROOT / "tools"
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

import rearrange_r2_papers as rrp  # noqa: E402
import validate_pack  # noqa: E402


def _make_legacy_zip(*, section: str = "full", legacy_kind: str = "bank") -> bytes:
    flow = {
        "partAPrepSec": 60,
        "partAListenAgainCountdownSec": 5,
        "partARecordCountdownSec": 5,
        "partBScenarioReadSec": 30,
        "partBCountdownSec": 3,
        "partBAskPrepSec": 20,
        "partBAskRecordSec": 10,
        "partBReplyPlayCount": 2,
        "partBReplyGapMs": 2700 if legacy_kind == "bank" else 5000,
        "partBAnsLeadPauseMs": 2700,
        "partBAnsPlayCount": 1,
        "partBAnsPrepSec": 10,
        "partBAnsRecordSec": 10,
        "partCSynopsisReadSec": 15,
        "partCInterPlayGapSec": 5,
        "partCPrepSec": 60,
        "partCRetellCountdownSec": 5,
        "partCRecordSec": 120,
    }
    manifest: dict = {
        "id": "legacy-001",
        "section": section,
        "title": "Legacy Test Pack",
        "flow": flow,
    }
    if legacy_kind == "bank":
        manifest["schemaVersion"] = 2
    if section in ("full", "part_a"):
        manifest["partA"] = {
            "title": "Part A",
            "modelAudio": "media/partA/audio.mp3",
            "text": "Hello world this is a short sample reading passage.",
        }
    if section in ("full", "part_b"):
        three_qs = []
        five_as = []
        for i in range(1, 4):
            item = {
                "promptZh": f"提问{i}",
                "prepareSec": 20,
                "recordSec": 10,
                "computerReplyAudio": f"media/partB/reply{i}.mp3",
                "computerReplyTranscript": f"Reply {i}.",
            }
            if legacy_kind == "bank":
                item["replyPlayCount"] = 2
                item["replyGapMs"] = 2700
            three_qs.append(item)
        for i in range(1, 6):
            q_text = (
                "Please get ready to answer the first question. When did Tom go?"
                if i == 1
                else f"Question {i}?"
            )
            item = {
                "questionAudio": f"media/partB/question{i}.mp3",
                "questionEn": q_text,
                "prepareSec": 10,
                "recordSec": 10,
            }
            if legacy_kind == "bank":
                item["questionPlayCount"] = 1
                item["includesLeadIn"] = False
            five_as.append(item)
        manifest["partB"] = {
            "title": "Part B",
            "scenarioZh": "你是Mary。",
            "dialogueAudio": "media/partB/dialogue.mp3",
            "dialoguePlayCount": 1,
            "threeQuestions": three_qs,
            "fiveAnswers": five_as,
        }
    if section in ("full", "part_c"):
        manifest["partC"] = {
            "title": "Part C",
            "storyHintZh": "故事梗概",
            "keywords": [{"en": "book", "zh": "书"}],
            "storyAudio": "media/partC/story.mp3",
            "storyTranscript": "Tom read a book yesterday.",
            "keyPoints": ["Tom read a book"],
        }

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as z:
        z.writestr("manifest.json", json.dumps(manifest, ensure_ascii=False).encode("utf-8"))
        for rel in validate_pack.referenced_audio(manifest, section=section):
            z.writestr(rel, b"\x42" * 2048)
    return buf.getvalue()


class _FakeR2:
    def __init__(self, objects: dict[str, bytes], configured: bool = True) -> None:
        self.objects = dict(objects)
        self.configured = configured
        self.uploaded: list[str] = []
        self.public_base_url = "https://download.opencelst.cv"

    def is_configured(self) -> bool:
        return self.configured

    def list_objects(self, prefix: str = "") -> list[str]:
        return [k for k in self.objects if k.startswith(prefix)]

    def download_bytes(self, key: str) -> bytes | None:
        return self.objects.get(key)

    def upload_bytes(self, key: str, data: bytes, **_kwargs):
        self.objects[key] = data
        self.uploaded.append(key)
        return {"ok": True, "key": key, "publicUrl": f"{self.public_base_url}/{key}"}


class RearrangeR2PapersTests(unittest.TestCase):
    def test_prefix_guard_rejects_releases_and_empty(self) -> None:
        for bad in ("", "releases/", "../exercises/", "exercises/../releases/a.zip", "media/"):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                rrp.validate_safe_prefix(bad)
        self.assertEqual(rrp.validate_safe_prefix("exercises/"), "exercises/")
        self.assertEqual(rrp.validate_safe_prefix("/exercises/2026-12-30/"), "exercises/2026-12-30/")

    def test_rearrange_legacy_bank_and_ai_zips_idempotent(self) -> None:
        for kind in ("bank", "ai"):
            with self.subTest(kind=kind):
                raw = _make_legacy_zip(section="full", legacy_kind=kind)
                new_bytes, changed, errs = rrp.rearrange_zip_bytes(raw)
                self.assertEqual(errs, [])
                self.assertTrue(changed)

                with zipfile.ZipFile(io.BytesIO(new_bytes), "r") as z:
                    m = json.loads(z.read("manifest.json").decode("utf-8"))
                    self.assertNotIn("schemaVersion", m)
                    self.assertEqual(m["flow"], rrp.CANONICAL_FLOW)
                    self.assertEqual(m["partB"]["dialoguePlayCount"], 1)
                    for q in m["partB"]["threeQuestions"]:
                        self.assertEqual(q["replyPlayCount"], 2)
                        self.assertEqual(q["replyGapMs"], 5000)
                        self.assertEqual(q["prepareSec"], 20)
                        self.assertEqual(q["recordSec"], 10)
                    for q in m["partB"]["fiveAnswers"]:
                        self.assertEqual(q["questionPlayCount"], 2)
                        self.assertEqual(q["questionGapMs"], 5000)
                        self.assertIs(q["includesLeadIn"], False)
                        self.assertEqual(q["prepareSec"], 10)
                        self.assertEqual(q["recordSec"], 10)
                    self.assertEqual(m["partB"]["fiveAnswers"][0]["questionEn"], "When did Tom go?")
                    self.assertEqual(z.read("media/partB/reply1.mp3"), b"\x42" * 2048)

                # Second pass must be idempotent
                _, changed2, errs2 = rrp.rearrange_zip_bytes(new_bytes)
                self.assertEqual(errs2, [])
                self.assertFalse(changed2)

    def test_local_catalog_sizes_and_r2_reupload_and_cf_purge(self) -> None:
        bank_zip = _make_legacy_zip(section="full", legacy_kind="bank")
        ai_zip = _make_legacy_zip(section="part_b", legacy_kind="ai")
        with tempfile.TemporaryDirectory() as td:
            data_dir = Path(td) / "data"
            local_bank = data_dir / "online_bank" / "full" / "bank-001.zip"
            local_bank.parent.mkdir(parents=True, exist_ok=True)
            local_bank.write_bytes(bank_zip)
            cat_path = data_dir / "exercise_catalog.json"
            cat_path.write_text(
                json.dumps(
                    {
                        "version": 1,
                        "items": [
                            {"id": "bank-001", "filename": "bank-001.zip", "sizeBytes": len(bank_zip)},
                        ],
                    }
                ),
                encoding="utf-8",
            )

            dry = rrp.rearrange_local_zips(data_dir, apply=False)
            self.assertEqual((dry["checked"], dry["changed"]), (1, 1))
            self.assertEqual(local_bank.read_bytes(), bank_zip)

            applied = rrp.rearrange_local_zips(data_dir, apply=True)
            self.assertTrue(applied["ok"])
            self.assertEqual(applied["changed"], 1)
            cat_after = json.loads(cat_path.read_text(encoding="utf-8"))
            self.assertEqual(cat_after["items"][0]["sizeBytes"], local_bank.stat().st_size)

            fake_r2 = _FakeR2(
                {
                    "exercises/2026-12-30/bank-001.zip": bank_zip,
                    "exercises/2026-12-30/ai-001.zip": ai_zip,
                    "releases/latest/app.apk": b"protected",
                }
            )
            r2_res = rrp.rearrange_r2_prefix(fake_r2, prefix="exercises/", apply=True, data_dir=data_dir)
            self.assertTrue(r2_res["ok"])
            self.assertEqual(r2_res["checked"], 2)
            self.assertEqual(r2_res["changed"], 2)
            self.assertEqual(r2_res["uploaded"], 2)
            self.assertEqual(fake_r2.objects["releases/latest/app.apk"], b"protected")

            # Re-run is a no-op
            r2_again = rrp.rearrange_r2_prefix(fake_r2, prefix="exercises/", apply=True, data_dir=data_dir)
            self.assertEqual(r2_again["changed"], 0)
            self.assertEqual(r2_again["uploaded"], 0)

        # Verify CF purge batches at <= 30 URLs
        calls: list[list[str]] = []

        class _FakeResp:
            status = 200

            def read(self):
                return b'{"success": true}'

            def __enter__(self):
                return self

            def __exit__(self, *_):
                return False

        def _fake_urlopen(req, timeout=None):
            payload = json.loads(req.data.decode("utf-8"))
            calls.append(payload["files"])
            return _FakeResp()

        urls = [f"https://download.opencelst.cv/exercises/d/{i}.zip" for i in range(65)]
        with mock.patch.object(rrp.urllib.request, "urlopen", side_effect=_fake_urlopen):
            cf = rrp.purge_cf_urls(urls, cf_api_token="tok", cf_zone_id="zone")
        self.assertTrue(cf["ok"])
        self.assertEqual(cf["purged"], 65)
        self.assertEqual([len(b) for b in calls], [30, 30, 5])


if __name__ == "__main__":
    unittest.main()
