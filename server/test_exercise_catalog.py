#!/usr/bin/env python3
"""Unit tests for server/exercise_catalog.py."""
from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

_ROOT = Path(__file__).resolve().parent.parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from server import exercise_catalog as ec  # noqa: E402
from server import online_bank as ob  # noqa: E402


class _FakeR2:
    def __init__(self, *, configured: bool = True, upload_ok: bool = True) -> None:
        self.configured = configured
        self.upload_ok = upload_ok
        self.uploaded: list[tuple[str, bytes]] = []
        self.deleted: list[str] = []

    def is_configured(self) -> bool:
        return self.configured

    def upload_bytes(self, key: str, data: bytes, *, content_type: str = "application/zip", timeout: float = 30.0):
        self.uploaded.append((key, data))
        if self.upload_ok:
            return {"ok": True, "key": key, "publicUrl": f"https://r2.example.com/{key}"}
        return {"ok": False, "status": 500}

    def delete_object(self, key: str, *, timeout: float = 15.0) -> bool:
        self.deleted.append(key)
        return True


class _FakeFeed:
    def __init__(self, items: list[dict], files: dict[str, Path]) -> None:
        self._items = items
        self._files = files

    def get_public_feed(self):
        return {"items": self._items}

    def zip_path_for(self, filename: str):
        return self._files.get(filename)


class ExerciseCatalogTests(unittest.TestCase):
    def test_helpers(self) -> None:
        self.assertEqual(ec._norm_section(""), "all")
        self.assertEqual(ec._norm_section("full"), "all")
        self.assertEqual(ec._norm_section("ALL"), "all")
        self.assertEqual(ec._norm_section("part_a"), "part_a")
        self.assertEqual(ec._norm_section("part_b"), "part_b")
        self.assertEqual(ec._norm_section("part_c"), "part_c")
        self.assertEqual(ec._norm_section("something_else"), "all")

        self.assertEqual(ec._extract_date("2026-12-28T09:10:11+08:00"), "2026-12-28")
        self.assertEqual(ec._extract_date("2026-01-02"), "2026-01-02")
        self.assertEqual(ec._extract_date("not-a-date"), ec._today_shanghai())
        self.assertEqual(ec._extract_date(""), ec._today_shanghai())

    def test_register_local_r2_fallback_upsert_and_unregister(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            cat = ec.ExerciseCatalog(Path(td) / "data")

            # Invalid paper IDs raise ValueError
            for bad in ("", "../evil", "a/b", "x" * 121, "bad id"):
                with self.assertRaises(ValueError, msg=bad):
                    cat.register_paper(paper_id=bad, title="Bad", zip_bytes=b"1", r2_client=_FakeR2(configured=False))

            # Unconfigured R2 + zip_bytes -> local storage
            unconf = _FakeR2(configured=False)
            e1 = cat.register_paper(
                paper_id="paper-local",
                title="本地试卷",
                section="part_a",
                created_at="2026-12-27T10:00:00+08:00",
                zip_bytes=b"local-zip",
                r2_client=unconf,
            )
            self.assertEqual(e1["storage"], "local")
            self.assertEqual(e1["sizeBytes"], len(b"local-zip"))
            self.assertEqual(e1["sectionLabel"], "Part A · 模仿朗读")
            self.assertTrue((cat.zips_dir / "paper-local.zip").is_file())
            self.assertNotIn("r2Key", e1)
            self.assertNotIn("localPath", e1)
            raw1 = cat.get_item_raw("paper-local")
            self.assertIsNotNone(raw1)
            assert raw1 is not None
            self.assertTrue(raw1["localPath"].endswith("paper-local.zip"))

            # Unconfigured R2 + zip_path copies into zips_dir
            ext_zip = Path(td) / "ext.zip"
            ext_zip.write_bytes(b"ext-content")
            e2 = cat.register_paper(
                paper_id="paper-copy",
                title="复制试卷",
                created_at="2026-12-28T10:00:00+08:00",
                zip_path=ext_zip,
                r2_client=unconf,
            )
            self.assertEqual(e2["storage"], "local")
            self.assertEqual((cat.zips_dir / "paper-copy.zip").read_bytes(), b"ext-content")

            # Configured R2 succeeding with zip_bytes only -> no local copy written
            r2_ok = _FakeR2(configured=True, upload_ok=True)
            e3 = cat.register_paper(
                paper_id="paper-r2",
                title="R2试卷",
                created_at="2026-12-29T10:00:00+08:00",
                zip_bytes=b"r2-bytes",
                r2_client=r2_ok,
            )
            self.assertEqual(e3["storage"], "r2")
            self.assertEqual(e3["r2Url"], "https://r2.example.com/exercises/2026-12-29/paper-r2.zip")
            self.assertFalse((cat.zips_dir / "paper-r2.zip").exists())
            self.assertEqual(len(r2_ok.uploaded), 1)

            # Configured R2 failing -> falls back to local storage
            r2_fail = _FakeR2(configured=True, upload_ok=False)
            e4 = cat.register_paper(
                paper_id="paper-r2-fallback",
                title="回退本地",
                created_at="2026-12-29T09:00:00+08:00",
                zip_bytes=b"fb-bytes",
                r2_client=r2_fail,
            )
            self.assertEqual(e4["storage"], "local")
            self.assertTrue((cat.zips_dir / "paper-r2-fallback.zip").is_file())

            # Upsert replaces existing entry without duplication
            e1_upd = cat.register_paper(
                paper_id="paper-local",
                title="本地试卷-新版",
                section="part_b",
                created_at="2026-12-27T11:00:00+08:00",
                zip_bytes=b"new",
                r2_client=unconf,
            )
            self.assertEqual(e1_upd["title"], "本地试卷-新版")
            self.assertEqual(cat.get_item("paper-local")["section"], "part_b")  # type: ignore[index]

            # Unregister removes entry, local zip, and triggers R2 delete
            self.assertFalse(cat.unregister_paper(""))
            self.assertFalse(cat.unregister_paper("missing"))
            self.assertTrue(cat.unregister_paper("paper-local", r2_client=r2_ok))
            self.assertFalse((cat.zips_dir / "paper-local.zip").exists())
            self.assertTrue(cat.unregister_paper("paper-r2", r2_client=r2_ok))
            self.assertEqual(r2_ok.deleted, ["exercises/2026-12-29/paper-r2.zip"])

    def test_list_grouped_by_date_filter_search_and_pagination(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            cat = ec.ExerciseCatalog(Path(td) / "data")
            empty = cat.list_grouped_by_date()
            self.assertEqual(empty, {"ok": True, "page": 1, "pageSize": 24, "totalItems": 0, "totalPages": 1, "groups": []})

            unconf = _FakeR2(configured=False)
            specs = [
                ("p1", "Solar Roof", "part_a", "Coverr", "green", "2026-12-27T08:00:00+08:00"),
                ("p2", "Night Library", "part_b", "AI 模拟卷", "books", "2026-12-28T09:00:00+08:00"),
                ("p3", "Ocean Plastic", "part_c", "Pexels", "ocean", "2026-12-28T11:00:00+08:00"),
                ("p4", "Full Mock", "all", "AI 模拟卷", "solar energy", "2026-12-29T10:00:00+08:00"),
            ]
            for pid, title, sec, src, topic, ts in specs:
                cat.register_paper(
                    paper_id=pid,
                    title=title,
                    section=sec,
                    source_label=src,
                    topic=topic,
                    created_at=ts,
                    zip_bytes=b"pk",
                    r2_client=unconf,
                )

            # All items grouped desc by date
            res_all = cat.list_grouped_by_date(page=1, page_size=24)
            self.assertEqual(res_all["totalItems"], 4)
            self.assertEqual([g["date"] for g in res_all["groups"]], ["2026-12-29", "2026-12-28", "2026-12-27"])
            self.assertEqual(res_all["groups"][1]["count"], 2)
            self.assertEqual([x["id"] for x in res_all["groups"][1]["items"]], ["p3", "p2"])

            # Section filter
            res_b = cat.list_grouped_by_date(section="part_b")
            self.assertEqual(res_b["totalItems"], 1)
            self.assertEqual(res_b["groups"][0]["items"][0]["id"], "p2")

            # Case-insensitive search across title/topic/sourceLabel/id
            self.assertEqual(cat.list_grouped_by_date(q="SOLAR")["totalItems"], 2)
            self.assertEqual(cat.list_grouped_by_date(q="pexels")["totalItems"], 1)
            self.assertEqual(cat.list_grouped_by_date(q="p2")["totalItems"], 1)

            # Pagination clamping
            p1 = cat.list_grouped_by_date(page=0, page_size=2)
            self.assertEqual(p1["page"], 1)
            self.assertEqual(p1["totalPages"], 2)
            p_over = cat.list_grouped_by_date(page=99, page_size=2)
            self.assertEqual(p_over["page"], 2)
            self.assertEqual(cat.list_grouped_by_date(page=1, page_size=999)["pageSize"], 60)

    def test_sync_from_online_bank_and_feed_is_idempotent_and_resilient(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            bank = ob.OnlineBankManager(Path(td) / "bank")
            bank.add_item(item_meta={"id": "b-full", "kind": "full", "title": "Bank Full"}, zip_bytes=b"f")
            bank.add_item(item_meta={"id": "b-a", "kind": "part_a", "title": "Bank A"}, zip_bytes=b"a")

            feed_zip = Path(td) / "feed-1.zip"
            feed_zip.write_bytes(b"feed")
            feed = _FakeFeed(
                items=[
                    {"id": "f-1", "title": "Feed 1", "filename": "feed-1.zip", "section": "all"},
                    {"id": "f-missing", "title": "Missing", "filename": "nope.zip", "section": "all"},
                ],
                files={"feed-1.zip": feed_zip},
            )
            cat = ec.ExerciseCatalog(Path(td) / "cat")
            with mock.patch.object(ec.r2_storage, "get_r2_client", return_value=_FakeR2(configured=False)):
                added_first = cat.sync_from_online_bank_and_feed(bank, feed)
                added_second = cat.sync_from_online_bank_and_feed(bank, feed)
            self.assertEqual(added_first, 3)
            self.assertEqual(added_second, 0)
            self.assertIsNotNone(cat.get_item("b-full"))
            self.assertIsNotNone(cat.get_item("b-a"))
            self.assertIsNotNone(cat.get_item("f-1"))
            self.assertIsNone(cat.get_item("f-missing"))

            # Broken managers do not raise
            class _Broken:
                def list_items(self, **_kw):
                    raise RuntimeError("boom")

                def get_public_feed(self):
                    raise RuntimeError("boom")

            self.assertEqual(cat.sync_from_online_bank_and_feed(_Broken(), _Broken()), 0)

    def test_list_items_for_online_bank_filters_and_normalizes(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            cat = ec.ExerciseCatalog(Path(td) / "cat")
            unconf = _FakeR2(configured=False)
            cat.register_paper(
                paper_id="full-1",
                title="Full Paper 1",
                section="all",
                source_label="Gradient_Fallback",
                zip_bytes=b"pk-1",
                r2_client=unconf,
            )
            cat.register_paper(
                paper_id="full-2",
                title="Full Paper 2",
                section="all",
                source_label="Coverr",
                zip_bytes=b"pk-2",
                r2_client=unconf,
            )
            cat.register_paper(
                paper_id="ci-verify-full-smoke",
                title="Smoke Paper",
                section="all",
                source_label="AI 模拟卷",
                zip_bytes=b"pk-smoke",
                r2_client=unconf,
            )
            cat.register_paper(
                paper_id="part-a-only",
                title="Module A",
                section="part_a",
                source_label="Pexels",
                zip_bytes=b"pk-a",
                r2_client=unconf,
            )
            # Item without downloadable zip/R2 must be excluded
            cat.register_paper(
                paper_id="full-missing-zip",
                title="No File",
                section="all",
                source_label="Coverr",
                r2_client=unconf,
            )

            full_items = cat.list_items_for_online_bank(kind="full", limit=48)
            ids = {x["id"] for x in full_items}
            self.assertEqual(ids, {"full-1", "full-2"})
            by_id = {x["id"]: x for x in full_items}
            self.assertEqual(by_id["full-1"]["sourceLabel"], "AI 模拟卷")
            self.assertEqual(by_id["full-1"]["url"], "/api/exercises/full-1/download.zip")
            self.assertEqual(by_id["full-2"]["sourceLabel"], "Coverr")
            self.assertEqual(by_id["full-2"]["category"], "online_bank")
            self.assertFalse(by_id["full-2"]["isModule"])

            part_a_items = cat.list_items_for_online_bank(kind="part_a", limit=48)
            self.assertEqual([x["id"] for x in part_a_items], ["part-a-only"])
            self.assertTrue(part_a_items[0]["isModule"])

    def test_exercise_download_routes_serve_zip_with_and_without_extension(self) -> None:
        try:
            from fastapi.testclient import TestClient
            from server import app as server_app
        except Exception as exc:  # pragma: no cover - optional dev deps
            self.skipTest(f"FastAPI TestClient unavailable: {exc}")

        payload = b"PK\x03\x04dummy-zip-bytes"
        with tempfile.TemporaryDirectory() as td:
            cat = ec.ExerciseCatalog(Path(td))
            unconf = _FakeR2(configured=False)
            cat.register_paper(
                paper_id="ai-dl-test-1",
                title="AI Download Route Test",
                section="all",
                source_label="AI 模拟卷",
                zip_bytes=payload,
                r2_client=unconf,
            )
            client = TestClient(server_app.app)
            with mock.patch.object(server_app, "EXERCISE_CATALOG", cat):
                for path in (
                    "/api/exercises/ai-dl-test-1/download",
                    "/api/exercises/ai-dl-test-1/download.zip",
                ):
                    resp = client.get(path)
                    self.assertEqual(resp.status_code, 200, path)
                    self.assertEqual(resp.headers.get("content-type"), "application/zip", path)
                    self.assertEqual(resp.content, payload, path)

    def test_video_metadata_r2_auto_upgrade_and_old_key_cleanup(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            bank = ob.OnlineBankManager(Path(td) / "bank")
            bank.add_item(
                item_meta={
                    "id": "b-vid-1",
                    "kind": "full",
                    "title": "Video Paper",
                    "poster_url": "https://img.example.com/p1.jpg",
                    "video_url": "https://vid.example.com/v1.mp4",
                    "created_at": "2026-12-29",
                },
                zip_bytes=b"zip-v1",
            )
            feed = _FakeFeed(items=[], files={})
            cat = ec.ExerciseCatalog(Path(td) / "cat")

            # Initial sync without R2 persists local + video metadata
            r2_off = _FakeR2(configured=False)
            added_local = cat.sync_from_online_bank_and_feed(bank, feed, r2_client=r2_off)
            self.assertEqual(added_local, 1)
            self.assertEqual(cat.sync_from_online_bank_and_feed(bank, feed, r2_client=r2_off), 0)
            listed_local = cat.list_items_for_online_bank(kind="full")
            self.assertEqual(listed_local[0]["posterUrl"], "https://img.example.com/p1.jpg")
            self.assertEqual(listed_local[0]["videoUrl"], "https://vid.example.com/v1.mp4")
            self.assertEqual(cat.get_item("b-vid-1")["storage"], "local")  # type: ignore[index]

            # Once R2 becomes configured, sync automatically upgrades local entries to R2
            r2_on = _FakeR2(configured=True, upload_ok=True)
            upgraded = cat.sync_from_online_bank_and_feed(bank, feed, r2_client=r2_on)
            self.assertEqual(upgraded, 1)
            self.assertEqual(cat.get_item("b-vid-1")["storage"], "r2")  # type: ignore[index]
            self.assertEqual(len(r2_on.uploaded), 1)
            # Subsequent sync is idempotent (already on R2)
            self.assertEqual(cat.sync_from_online_bank_and_feed(bank, feed, r2_client=r2_on), 0)

            # Re-registering under a new date/r2Key deletes the replaced old R2 object
            old_key = r2_on.uploaded[0][0]
            cat.register_paper(
                paper_id="b-vid-1",
                title="Video Paper v2",
                section="all",
                created_at="2026-12-30T10:00:00+08:00",
                poster_url="https://img.example.com/p2.jpg",
                video_url="https://vid.example.com/v2.mp4",
                zip_bytes=b"zip-v2",
                r2_client=r2_on,
            )
            self.assertEqual(r2_on.deleted, [old_key])
            raw_after = cat.get_item_raw("b-vid-1")
            self.assertIsNotNone(raw_after)
            assert raw_after is not None
            self.assertEqual(raw_after["r2Key"], "exercises/2026-12-30/b-vid-1.zip")
            self.assertEqual(raw_after["posterUrl"], "https://img.example.com/p2.jpg")
            self.assertEqual(raw_after["videoUrl"], "https://vid.example.com/v2.mp4")

    def test_migrate_local_items_to_r2_upgrades_generated_papers(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            cat_dir = root / "data"
            gen_dir = root / "generated_papers"
            gen_dir.mkdir(parents=True, exist_ok=True)
            zp = gen_dir / "celst-ai-local-1.zip"
            zp.write_bytes(b"PK\x03\x04local-ai-paper")

            cat = ec.ExerciseCatalog(cat_dir)
            r2_off = _FakeR2(configured=False)
            cat.register_paper(
                paper_id="celst-ai-local-1",
                title="Local AI Paper",
                section="all",
                source_label="AI 模拟卷",
                topic="Community",
                created_at="2026-12-30T10:00:00+08:00",
                zip_path=zp,
                r2_client=r2_off,
            )
            self.assertEqual(cat.get_item("celst-ai-local-1")["storage"], "local")  # type: ignore[index]
            self.assertEqual(cat.migrate_local_items_to_r2(r2_client=r2_off), 0)

            # Remove cached copy under catalog/exercises to verify extra_zip_dirs fallback
            cached_copy = cat.zips_dir / "celst-ai-local-1.zip"
            if cached_copy.is_file():
                cached_copy.unlink()
            # Also clear localPath so extra_zip_dirs is exercised directly
            with cat._lock:
                items = list(cat._load_items_locked())
                items[0]["localPath"] = ""
                cat._save_items_locked(items)

            r2_on = _FakeR2(configured=True, upload_ok=True)
            migrated = cat.migrate_local_items_to_r2(r2_client=r2_on, extra_zip_dirs=[gen_dir])
            self.assertEqual(migrated, 1)
            item = cat.get_item("celst-ai-local-1")
            self.assertIsNotNone(item)
            assert item is not None
            self.assertEqual(item["storage"], "r2")
            self.assertTrue(str(item.get("r2Url") or "").startswith("https://"))
            self.assertEqual(len(r2_on.uploaded), 1)

            # Idempotent on repeat run
            self.assertEqual(cat.migrate_local_items_to_r2(r2_client=r2_on, extra_zip_dirs=[gen_dir]), 0)
            self.assertEqual(len(r2_on.uploaded), 1)


if __name__ == "__main__":
    unittest.main()
