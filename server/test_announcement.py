import datetime as dt
import io
import json
import os
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

from server import announcement_core as core
from server import manage_announcement


class AnnouncementStoreTests(unittest.TestCase):
    def test_unconfigured_store_returns_none(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            store = core.AnnouncementStore(Path(td) / "announcement.json")
            self.assertIsNone(store.get_active())
            raw = store.get_raw()
            self.assertFalse(raw["enabled"])
            self.assertEqual(raw["title"], "")
            self.assertEqual(raw["content"], "")
            self.assertEqual(raw["ack_key"], "")

    def test_create_enable_disable_and_time_window(self) -> None:
        cst = dt.timezone(dt.timedelta(hours=8))
        t_before = dt.datetime(2026, 12, 29, 11, 59, 59, tzinfo=cst)
        t_start = dt.datetime(2026, 12, 29, 12, 0, 0, tzinfo=cst)
        t_mid = dt.datetime(2026, 12, 29, 15, 0, 0, tzinfo=cst)
        t_end = dt.datetime(2026, 12, 29, 18, 0, 0, tzinfo=cst)
        t_after = dt.datetime(2026, 12, 29, 18, 0, 1, tzinfo=cst)

        with tempfile.TemporaryDirectory() as td:
            store = core.AnnouncementStore(Path(td) / "announcement.json")
            rec = store.update(
                title="系统升级通知",
                content="今日 12:00 - 18:00 期间展示本公告",
                enabled=True,
                starts_at="2026-12-29 12:00:00",  # naive -> UTC+8
                ends_at="2026-12-29T10:00:00Z",  # 18:00:00 UTC+8
                now=t_before,
            )
            self.assertTrue(rec["id"])
            self.assertTrue(rec["ack_key"])
            self.assertIsNone(store.get_active(now=t_before))
            self.assertIsNotNone(store.get_active(now=t_start))
            self.assertIsNotNone(store.get_active(now=t_mid))
            self.assertIsNotNone(store.get_active(now=t_end))
            self.assertIsNone(store.get_active(now=t_after))

            # Reject ends_at <= starts_at
            with self.assertRaises(ValueError):
                store.update(
                    starts_at="2026-12-30 12:00:00",
                    ends_at="2026-12-30 12:00:00",
                )
            with self.assertRaises(ValueError):
                store.update(
                    starts_at="2026-12-30 13:00:00",
                    ends_at="2026-12-30 12:00:00",
                )

    def test_ack_key_stability_and_change_rules(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "announcement.json"
            store = core.AnnouncementStore(path)
            r1 = store.update(
                title="初始标题",
                content="初始内容",
                enabled=True,
                ends_at="2026-12-30 12:00:00",
            )
            k1 = r1["ack_key"]
            id1 = r1["id"]

            # Toggle off and back on without changing title/content -> same ack_key
            store.update(enabled=False)
            self.assertIsNone(store.get_active())
            r2 = store.update(enabled=True)
            self.assertEqual(r2["id"], id1)
            self.assertEqual(r2["ack_key"], k1)

            # Extend ends_at without changing title/content -> same ack_key
            r3 = store.update(ends_at="2027-01-05 12:00:00")
            self.assertEqual(r3["id"], id1)
            self.assertEqual(r3["ack_key"], k1)

            # Change title -> new id and new ack_key
            r4 = store.update(title="更新后的标题")
            self.assertNotEqual(r4["id"], id1)
            self.assertNotEqual(r4["ack_key"], k1)

            # Republish identical text -> new id and new ack_key
            r5 = store.update(republish=True)
            self.assertNotEqual(r5["id"], r4["id"])
            self.assertNotEqual(r5["ack_key"], r4["ack_key"])

            # Direct JSON file edit changing content without changing id -> new ack_key immediately
            raw_on_disk = json.loads(path.read_text(encoding="utf-8"))
            raw_on_disk["content"] = "直接改文件后的正文"
            path.write_text(json.dumps(raw_on_disk, ensure_ascii=False), encoding="utf-8")
            active = store.get_active()
            self.assertIsNotNone(active)
            assert active is not None
            self.assertEqual(active["id"], r5["id"])
            self.assertNotEqual(active["ack_key"], r5["ack_key"])
            self.assertEqual(active["content"], "直接改文件后的正文")

    def test_validation_and_env_override_and_clear(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            store = core.AnnouncementStore(Path(td) / "announcement.json")
            with self.assertRaises(ValueError):
                store.update(title="", content="", enabled=True)
            with self.assertRaises(ValueError):
                store.update(title="x" * (core.MAX_TITLE_LEN + 1))
            with self.assertRaises(ValueError):
                store.update(content="x" * (core.MAX_CONTENT_LEN + 1))
            with self.assertRaises(ValueError):
                store.update(starts_at=True)

            env_payload = json.dumps(
                {
                    "id": "env-1",
                    "title": "环境变量公告",
                    "content": "来自 ANNOUNCEMENT_JSON",
                    "enabled": True,
                }
            )
            with mock.patch.dict(os.environ, {"ANNOUNCEMENT_JSON": env_payload}):
                active = store.get_active()
                self.assertIsNotNone(active)
                assert active is not None
                self.assertEqual(active["id"], "env-1")
                self.assertEqual(active["title"], "环境变量公告")

            store.update(title="待清空", content="内容", enabled=True)
            cleared = store.clear()
            self.assertFalse(cleared["enabled"])
            self.assertEqual(cleared["title"], "")
            self.assertIsNone(store.get_active())

    def test_cli_lifecycle(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            ann_file = Path(td) / "ann.json"
            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = manage_announcement.main(
                    [
                        "--file",
                        str(ann_file),
                        "set",
                        "--title",
                        "CLI 公告",
                        "--content",
                        "CLI 正文",
                        "--enable",
                    ]
                )
            self.assertEqual(rc, 0)
            data = json.loads(buf.getvalue())
            self.assertTrue(data["is_active_now"])
            self.assertEqual(data["announcement"]["title"], "CLI 公告")

            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = manage_announcement.main(["--file", str(ann_file), "disable"])
            self.assertEqual(rc, 0)
            self.assertFalse(json.loads(buf.getvalue())["is_active_now"])

            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = manage_announcement.main(["--file", str(ann_file), "enable"])
            self.assertEqual(rc, 0)
            self.assertTrue(json.loads(buf.getvalue())["is_active_now"])

            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = manage_announcement.main(["--file", str(ann_file), "show"])
            self.assertEqual(rc, 0)
            self.assertEqual(json.loads(buf.getvalue())["announcement"]["title"], "CLI 公告")

            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = manage_announcement.main(["--file", str(ann_file), "clear"])
            self.assertEqual(rc, 0)
            self.assertFalse(json.loads(buf.getvalue())["announcement"]["enabled"])


class AnnouncementApiTests(unittest.TestCase):
    def _build_client(self):
        try:
            from fastapi import FastAPI
            from fastapi.testclient import TestClient
            from server import announcement
        except ImportError:
            self.skipTest("fastapi runtime unavailable")
        app = FastAPI()
        app.include_router(announcement.router)
        return TestClient(app)

    def test_public_and_admin_endpoints(self) -> None:
        client = self._build_client()
        with tempfile.TemporaryDirectory() as td:
            ann_file = Path(td) / "announcement.json"
            with mock.patch.dict(
                os.environ,
                {"ANNOUNCEMENT_FILE": str(ann_file)},
                clear=False,
            ):
                os.environ.pop("ANNOUNCEMENT_ADMIN_TOKEN", None)
                os.environ.pop("ADMIN_TOKEN", None)
                os.environ.pop("ANNOUNCEMENT_JSON", None)

                # Public returns empty announcement with no-store
                resp = client.get("/api/announcement")
                self.assertEqual(resp.status_code, 200)
                self.assertIn("no-store", resp.headers.get("cache-control", "").lower())
                body = resp.json()
                self.assertTrue(body["ok"])
                self.assertIsNone(body["announcement"])

                # Admin endpoints fail closed (503) when token is unset
                r503 = client.get("/api/admin/announcement")
                self.assertEqual(r503.status_code, 503)

            with mock.patch.dict(
                os.environ,
                {
                    "ANNOUNCEMENT_FILE": str(ann_file),
                    "ANNOUNCEMENT_ADMIN_TOKEN": "secret-admin-tok",
                },
                clear=False,
            ):
                os.environ.pop("ANNOUNCEMENT_JSON", None)

                # Missing / wrong token -> 401
                self.assertEqual(client.get("/api/admin/announcement").status_code, 401)
                self.assertEqual(
                    client.put(
                        "/api/admin/announcement",
                        headers={"X-Admin-Token": "wrong"},
                        json={"title": "t", "enabled": True},
                    ).status_code,
                    401,
                )

                # PUT with X-Admin-Token publishes announcement
                r_put = client.put(
                    "/api/admin/announcement",
                    headers={"X-Admin-Token": "secret-admin-tok"},
                    json={
                        "title": "新版本发布",
                        "content": "欢迎体验最新功能",
                        "enabled": True,
                    },
                )
                self.assertEqual(r_put.status_code, 200)
                self.assertTrue(r_put.json()["is_active_now"])
                first_key = r_put.json()["announcement"]["ack_key"]

                # Public GET immediately returns it
                r_pub = client.get("/api/announcement")
                self.assertEqual(r_pub.status_code, 200)
                self.assertEqual(r_pub.json()["announcement"]["ack_key"], first_key)
                self.assertEqual(r_pub.json()["announcement"]["title"], "新版本发布")

                # POST with Bearer token updates title -> new ack_key
                r_post = client.post(
                    "/api/admin/announcement",
                    headers={"Authorization": "Bearer secret-admin-tok"},
                    json={"title": "紧急维护公告"},
                )
                self.assertEqual(r_post.status_code, 200)
                second_key = r_post.json()["announcement"]["ack_key"]
                self.assertNotEqual(first_key, second_key)

                # DELETE clears & disables
                r_del = client.delete(
                    "/api/admin/announcement",
                    headers={"X-Admin-Token": "secret-admin-tok"},
                )
                self.assertEqual(r_del.status_code, 200)
                self.assertFalse(r_del.json()["is_active_now"])

                r_after = client.get("/api/announcement")
                self.assertEqual(r_after.status_code, 200)
                self.assertIsNone(r_after.json()["announcement"])

    def test_ack_key_cross_device_sync_and_content_change_reshow(self) -> None:
        try:
            from fastapi import FastAPI
            from fastapi.testclient import TestClient
        except ImportError:
            self.skipTest("fastapi/testclient not installed")
        from server import announcement as ann_mod
        from server import auth as auth_mod
        from server import auth_core

        with tempfile.TemporaryDirectory() as td:
            td_path = Path(td)
            ann_store = core.AnnouncementStore(td_path / "announcement.json")
            acc_store = auth_core.AccountStore(td_path / "accounts.db")
            user = acc_store.register_user(username="AnnSyncUser", password="Password123!")
            token = acc_store.create_session(user["user_id"])
            app = FastAPI()
            app.include_router(ann_mod.router)
            client = TestClient(app)

            with (
                mock.patch.object(ann_mod, "get_store", return_value=ann_store),
                mock.patch.object(auth_mod, "get_store", return_value=acc_store),
            ):
                r1 = ann_store.update(
                    title="维护通知",
                    content="第一版内容",
                    enabled=True,
                    ends_at="2028-01-01 00:00:00",
                )
                headers = {"Authorization": f"Bearer {token}"}
                g1 = client.get("/api/announcement", headers=headers)
                self.assertEqual(g1.status_code, 200)
                self.assertIsNotNone(g1.json()["announcement"])

                # Ack with ack_key (as client does)
                a1 = client.post("/api/announcement/ack", headers=headers, json={"id": r1["ack_key"]})
                self.assertEqual(a1.status_code, 200)
                self.assertTrue(a1.json()["acked"])

                # Second device fetches -> suppressed!
                g2 = client.get("/api/announcement", headers=headers)
                self.assertEqual(g2.status_code, 200)
                self.assertIsNone(g2.json()["announcement"])
                self.assertTrue(g2.json()["acked"])

                # Content edited -> new ack_key -> must show again!
                ann_store.update(content="第二版更新内容")
                g3 = client.get("/api/announcement", headers=headers)
                self.assertEqual(g3.status_code, 200)
                self.assertIsNotNone(g3.json()["announcement"])
                self.assertFalse(g3.json()["acked"])


if __name__ == "__main__":
    unittest.main()
