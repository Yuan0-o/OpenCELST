#!/usr/bin/env python3
"""Unit tests for server/online_bank.py."""
from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

_ROOT = Path(__file__).resolve().parent.parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from server import online_bank as ob  # noqa: E402


class OnlineBankManagerTests(unittest.TestCase):
    def test_init_creates_four_isolated_buckets(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            base = Path(td) / "bank"
            ob.OnlineBankManager(base)
            for kind in ("full", "part_a", "part_b", "part_c"):
                self.assertTrue((base / kind).is_dir(), msg=kind)

    def test_add_item_validation_dedup_and_remove(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            base = Path(td) / "bank"
            mgr = ob.OnlineBankManager(base)

            # Rejections
            self.assertIsNone(mgr.add_item(item_meta={"id": "", "kind": "full"}, zip_bytes=b"pk"))
            self.assertIsNone(mgr.add_item(item_meta={"id": "x", "filename": "bad.tar"}, zip_bytes=b"pk"))
            for bad_fn in ("../evil.zip", "sub/a.zip", "sub\\a.zip"):
                self.assertIsNone(mgr.add_item(item_meta={"id": "x", "filename": bad_fn}, zip_bytes=b"pk"), msg=bad_fn)
            self.assertIsNone(mgr.add_item(item_meta={"id": "x", "kind": "full"}))
            self.assertIsNone(mgr.add_item(item_meta={"id": "x", "kind": "full"}, zip_path=Path(td) / "missing.zip"))

            # Unknown kind normalized to full; zip_bytes written
            added = mgr.add_item(
                item_meta={"id": "p1", "kind": "weird", "title": "First"},
                zip_bytes=b"zip-1",
            )
            self.assertIsNotNone(added)
            assert added is not None
            self.assertEqual(added["kind"], "full")
            self.assertTrue((base / "full" / "p1.zip").is_file())

            # Add via zip_path and same-path copy no-op
            src_zip = Path(td) / "external.zip"
            src_zip.write_bytes(b"zip-2")
            mgr.add_item(item_meta={"id": "p2", "kind": "part_a", "title": "Second"}, zip_path=src_zip)
            same_dst = base / "part_a" / "p2.zip"
            self.assertEqual(same_dst.read_bytes(), b"zip-2")
            mgr.add_item(item_meta={"id": "p2", "kind": "part_a", "title": "Second v2"}, zip_path=same_dst)
            self.assertEqual(same_dst.read_bytes(), b"zip-2")

            # Re-adding p1 moves it to front without duplicating
            mgr.add_item(item_meta={"id": "p3", "kind": "full", "title": "Third"}, zip_bytes=b"zip-3")
            mgr.add_item(item_meta={"id": "p1", "kind": "full", "title": "First updated"}, zip_bytes=b"zip-1b")
            full_items = mgr.list_items(kind="full", shuffle=False)
            self.assertEqual([x["id"] for x in full_items], ["p1", "p3"])
            self.assertEqual(full_items[0]["title"], "First updated")

            # remove_item
            self.assertFalse(mgr.remove_item(""))
            self.assertFalse(mgr.remove_item("nonexistent"))
            self.assertTrue(mgr.remove_item("p1"))
            self.assertFalse((base / "full" / "p1.zip").exists())
            self.assertEqual([x["id"] for x in mgr.list_items(kind="full", shuffle=False)], ["p3"])

    def test_zip_path_for_security_checks(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            base = Path(td) / "bank"
            mgr = ob.OnlineBankManager(base)
            mgr.add_item(item_meta={"id": "ok1", "kind": "part_b"}, zip_bytes=b"pk")

            self.assertIsNotNone(mgr.zip_path_for("part_b", "ok1.zip"))
            self.assertIsNone(mgr.zip_path_for("invalid_kind", "ok1.zip"))
            self.assertIsNone(mgr.zip_path_for("part_b", "../ok1.zip"))
            self.assertIsNone(mgr.zip_path_for("part_b", "sub/ok1.zip"))
            self.assertIsNone(mgr.zip_path_for("part_b", "sub\\ok1.zip"))
            self.assertIsNone(mgr.zip_path_for("part_b", "ok1.mp3"))
            self.assertIsNone(mgr.zip_path_for("part_b", "missing.zip"))

    def test_source_labels_difficulty_limits_and_response_shape(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            base = Path(td) / "bank"
            mgr = ob.OnlineBankManager(base)

            providers = [
                ("coverr", "https://cdn.coverr.co/v1.mp4", "Coverr"),
                ("pexels", "https://videos.pexels.com/v2.mp4", "Pexels"),
                ("pixabay", "https://cdn.pixabay.com/v3.mp4", "Pixabay"),
                ("vimeo", "https://player.vimeo.com/video/4", "Vimeo"),
                ("wikimedia", "https://upload.wikimedia.org/v5.ogv", "Wikimedia"),
                ("europeana", "https://api.europeana.eu/v6.mp4", "Europeana"),
                ("fallback", "https://example.com/v7.mp4", "AI 模拟卷"),
            ]
            diffs = ["basic", "standard", "advanced", "challenge", "unknown_diff"]
            for idx, (pid, vurl, _) in enumerate(providers):
                mgr.add_item(
                    item_meta={
                        "id": pid,
                        "kind": "part_a",
                        "video_url": vurl,
                        "source_label": "在线题库" if idx % 2 == 0 else "",
                        "difficulty": diffs[idx % len(diffs)],
                    },
                    zip_bytes=b"pk" * (idx + 1),
                )

            # Explicit custom label preserved & missing zip skipped
            mgr.add_item(
                item_meta={"id": "custom", "kind": "part_a", "source_label": "名师精选", "created_at": "2026-12-20"},
                zip_bytes=b"abc",
            )
            manifest = mgr._load_manifest_locked()
            manifest["items"].append({"id": "ghost", "kind": "part_a", "filename": "ghost.zip"})
            manifest["items"].append({"id": "custom", "kind": "part_a", "filename": "custom.zip"})
            mgr.save_manifest(manifest)

            items = mgr.list_items(kind="part_a", shuffle=False, limit=50)
            by_id = {x["id"]: x for x in items}
            self.assertNotIn("ghost", by_id)
            self.assertEqual(len(items), len(providers) + 1)
            for pid, _, expected_label in providers:
                self.assertEqual(by_id[pid]["sourceLabel"], expected_label, msg=pid)
                self.assertTrue(by_id[pid]["isModule"])
                self.assertRegex(by_id[pid]["createdAt"], r"^\d{4}-\d{2}-\d{2}$")
            self.assertEqual(by_id["custom"]["sourceLabel"], "名师精选")
            self.assertEqual(by_id["custom"]["createdAt"], "2026-12-20")
            self.assertEqual(by_id["coverr"]["difficultyLabel"], "基础入门")
            self.assertEqual(by_id["pexels"]["difficultyLabel"], "标准实战")
            self.assertEqual(by_id["pixabay"]["difficultyLabel"], "进阶突破")
            self.assertEqual(by_id["vimeo"]["difficultyLabel"], "极限挑战")
            self.assertEqual(by_id["wikimedia"]["difficultyLabel"], "标准实战")

            # Limit clamped to [1, 50]
            self.assertEqual(len(mgr.list_items(kind="part_a", shuffle=False, limit=0)), 1)
            self.assertEqual(len(mgr.list_items(kind="part_a", shuffle=False, limit=2)), 2)

            # get_public_response unknown kind normalizes to full
            resp = mgr.get_public_response(kind="bogus", shuffle=False, limit=10)
            self.assertTrue(resp["ok"])
            self.assertEqual(resp["kind"], "full")
            self.assertEqual(resp["count"], 0)
            self.assertEqual(resp["items"], [])

    def test_mtime_cache_invalidation_and_corrupt_manifest(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            base = Path(td) / "bank"
            mgr = ob.OnlineBankManager(base)
            mgr.add_item(item_meta={"id": "a1", "kind": "full", "title": "V1"}, zip_bytes=b"123")
            self.assertEqual(mgr.list_items(kind="full", shuffle=False)[0]["title"], "V1")

            # External overwrite with bumped mtime invalidates cache
            mp = base / "manifest.json"
            raw = json.loads(mp.read_text(encoding="utf-8"))
            raw["items"][0]["title"] = "V2-External"
            mp.write_text(json.dumps(raw, ensure_ascii=False), encoding="utf-8")
            st = mp.stat()
            os.utime(mp, ns=(st.st_atime_ns, st.st_mtime_ns + 5_000_000))
            self.assertEqual(mgr.list_items(kind="full", shuffle=False)[0]["title"], "V2-External")

            # Corrupt manifest does not crash; retains last good cache
            mp.write_text("{broken json", encoding="utf-8")
            st2 = mp.stat()
            os.utime(mp, ns=(st2.st_atime_ns, st2.st_mtime_ns + 5_000_000))
            self.assertEqual(mgr.list_items(kind="full", shuffle=False)[0]["title"], "V2-External")

    def test_list_items_includes_r2_offloaded_entries_without_local_zip(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            base = Path(td) / "bank"
            mgr = ob.OnlineBankManager(base)
            mgr.save_manifest(
                {
                    "version": 1,
                    "items": [
                        {
                            "id": "bank-r2-only",
                            "kind": "full",
                            "section": "all",
                            "title": "R2 Offloaded Exam",
                            "filename": "bank-r2-only.zip",
                            "r2_key": "exercises/2026-12-31/bank-r2-only.zip",
                            "r2_url": "https://dl.example.com/exercises/2026-12-31/bank-r2-only.zip",
                            "size_bytes": 654321,
                            "created_at": "2026-12-31",
                        },
                        {
                            "id": "bank-missing-no-r2",
                            "kind": "full",
                            "section": "all",
                            "title": "Ghost",
                            "filename": "bank-missing-no-r2.zip",
                        },
                    ],
                }
            )
            items = mgr.list_items(kind="full", shuffle=False, limit=10)
            self.assertEqual(len(items), 1)
            self.assertEqual(items[0]["id"], "bank-r2-only")
            self.assertEqual(items[0]["sizeBytes"], 654321)
            self.assertEqual(items[0]["createdAt"], "2026-12-31")


if __name__ == "__main__":
    unittest.main()
