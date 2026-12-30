#!/usr/bin/env python3
"""Pure-stdlib async integration tests for bidirectional feedback sync in server.community."""
from __future__ import annotations

import asyncio
import hashlib
import hmac
import importlib
import json
import os
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

ROOT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT_DIR))

from server import community_core as core  # noqa: E402


class _StubResponse:
    def __init__(self, status_code: int, json_data=None, headers: dict | None = None, text: str = "") -> None:
        self.status_code = status_code
        self._json = json_data
        self.headers = headers or {}
        self.text = text

    def json(self):
        return self._json

    def raise_for_status(self) -> None:
        if self.status_code >= 400:
            raise _StubHTTPStatusError(self)


class _StubHTTPStatusError(Exception):
    def __init__(self, response: _StubResponse) -> None:
        super().__init__(f"HTTP {response.status_code}")
        self.response = response


class _StubJSONResponse:
    def __init__(self, content, status_code: int = 200, headers: dict | None = None) -> None:
        self.content = content
        self.status_code = status_code
        self.headers = headers or {}

    def json(self):
        return self.content


class _StubRedirectResponse:
    def __init__(self, url: str, status_code: int = 302, headers: dict | None = None) -> None:
        self.url = url
        self.status_code = status_code
        self.headers = headers or {}


class _StubResponseObj:
    def __init__(self, content=None, status_code: int = 200, headers: dict | None = None) -> None:
        self.content = content
        self.status_code = status_code
        self.headers = headers or {}


class _StubRouter:
    def __init__(self, prefix: str = "", tags=None) -> None:
        self.prefix = prefix
        self.tags = tags

    def get(self, _path: str, *_args, **_kwargs):
        return lambda fn: fn

    def head(self, _path: str, *_args, **_kwargs):
        return lambda fn: fn

    def post(self, _path: str, *_args, **_kwargs):
        return lambda fn: fn

    def put(self, _path: str, *_args, **_kwargs):
        return lambda fn: fn

    def delete(self, _path: str, *_args, **_kwargs):
        return lambda fn: fn


class _StubRequest:
    def __init__(self, *, json_data=None, body: bytes = b"", headers: dict | None = None, client_host: str = "1.2.3.4"):
        self._json = json_data
        self._body = body if body else (json.dumps(json_data).encode("utf-8") if json_data is not None else b"")
        self.headers = {k.lower(): v for k, v in (headers or {}).items()}
        self.client = types.SimpleNamespace(host=client_host)

    async def json(self):
        if self._json is None:
            return json.loads(self._body.decode("utf-8"))
        return self._json

    async def body(self) -> bytes:
        return self._body


def _load_community_module():
    """Import server.community using lightweight stdlib stubs when httpx/fastapi aren't installed."""
    stubs: dict[str, types.ModuleType] = {}

    if "httpx" not in sys.modules:
        httpx_mod = types.ModuleType("httpx")
        httpx_mod.Response = _StubResponse
        httpx_mod.HTTPStatusError = _StubHTTPStatusError
        httpx_mod.AsyncClient = object
        stubs["httpx"] = httpx_mod

    if "fastapi" not in sys.modules:
        fa_mod = types.ModuleType("fastapi")
        fa_mod.APIRouter = _StubRouter
        fa_mod.Depends = lambda dep=None: dep
        fa_mod.HTTPException = Exception
        fa_mod.Header = lambda default="": default
        fa_mod.Query = lambda default=None, **_kw: default
        fa_mod.Request = _StubRequest
        stubs["fastapi"] = fa_mod

        fa_resp = types.ModuleType("fastapi.responses")
        fa_resp.JSONResponse = _StubJSONResponse
        fa_resp.FileResponse = _StubJSONResponse
        fa_resp.RedirectResponse = _StubRedirectResponse
        fa_resp.Response = _StubResponseObj
        stubs["fastapi.responses"] = fa_resp

    patcher = mock.patch.dict(sys.modules, stubs)
    patcher.start()
    prev_comm = sys.modules.pop("server.community", None)
    try:
        mod = importlib.import_module("server.community")
    except Exception:
        if prev_comm is not None:
            sys.modules["server.community"] = prev_comm
        patcher.stop()
        raise
    return mod, patcher, prev_comm


class _FakeGitHub:
    def __init__(self, *, private: bool = True, fail_get_thread: bool = False) -> None:
        self.private = private
        self.fail_get_thread = fail_get_thread
        self.issues: dict[int, dict] = {}
        self.comments: dict[int, list[dict]] = {}
        self.next_issue_number = 1
        self.next_comment_id = 1
        self.posts_to_issues = 0
        self.posts_to_comments = 0

    def seed_issue(self, number: int, title: str, body: str, *, state: str = "open", state_reason=None):
        self.issues[number] = {
            "number": number,
            "title": title,
            "body": body,
            "state": state,
            "state_reason": state_reason,
        }
        self.comments.setdefault(number, [])
        self.next_issue_number = max(self.next_issue_number, number + 1)

    def seed_comment(
        self,
        number: int,
        body: str,
        *,
        author_association: str = "OWNER",
        user_type: str = "User",
        at: str = "2026-12-27T08:40:53Z",
    ):
        cid = self.next_comment_id
        self.next_comment_id += 1
        self.comments.setdefault(number, []).append(
            {
                "id": cid,
                "body": body,
                "body_text": body,
                "user": {"type": user_type, "login": "Yuan0-o"},
                "author_association": author_association,
                "created_at": at,
            }
        )

    async def request(self, method: str, path: str, *, token=None, json_body=None, etag=None, accept=None, params=None):
        del token, etag, accept, params
        if method == "GET" and path == "/repos/Yuan0-o/OpenCELST-feedback":
            return _StubResponse(200, {"private": self.private})
        if method == "GET" and path == "/repos/Yuan0-o/OpenCELST-feedback/issues":
            return _StubResponse(200, list(self.issues.values()))
        if method == "POST" and path == "/repos/Yuan0-o/OpenCELST-feedback/issues":
            self.posts_to_issues += 1
            num = self.next_issue_number
            self.next_issue_number += 1
            self.issues[num] = {
                "number": num,
                "title": json_body["title"],
                "body": json_body["body"],
                "state": "open",
                "state_reason": None,
            }
            self.comments[num] = []
            return _StubResponse(201, self.issues[num])
        if path.startswith("/repos/Yuan0-o/OpenCELST-feedback/issues/"):
            rest = path[len("/repos/Yuan0-o/OpenCELST-feedback/issues/") :]
            parts = rest.split("/")
            num = int(parts[0])
            if len(parts) == 1 and method == "GET":
                if self.fail_get_thread:
                    return _StubResponse(503, {"message": "down"})
                return _StubResponse(200, self.issues[num]) if num in self.issues else _StubResponse(404, {})
            if len(parts) == 2 and parts[1] == "comments":
                if method == "GET":
                    if self.fail_get_thread:
                        return _StubResponse(503, {"message": "down"})
                    return _StubResponse(200, self.comments.get(num, []))
                if method == "POST":
                    self.posts_to_comments += 1
                    self.seed_comment(
                        num,
                        json_body["body"],
                        author_association="NONE",
                        user_type="Bot",
                        at="2026-12-27T09:05:00Z",
                    )
                    return _StubResponse(201, self.comments[num][-1])
        return _StubResponse(404, {"message": f"unmocked {method} {path}"})


def _sign(secret: str, body: bytes) -> str:
    return "sha256=" + hmac.new(secret.encode("utf-8"), body, hashlib.sha256).hexdigest()


class CommunitySyncTests(unittest.TestCase):
    def setUp(self) -> None:
        self.community, self._sys_patch, self._prev_comm = _load_community_module()
        self.tmp = tempfile.TemporaryDirectory()
        self.feedback_dir = Path(self.tmp.name) / "feedback"
        self.feedback_dir.mkdir(parents=True, exist_ok=True)
        self.env = {
            "FEEDBACK_REPO": "Yuan0-o/OpenCELST-feedback",
            "FEEDBACK_GH_TOKEN": "tok-test-dummy",
            "FEEDBACK_KEY_PEPPER": "test-pepper-123",
            "GH_WEBHOOK_SECRET": "wh-secret-xyz",
            "FEEDBACK_ENABLED": "1",
            "TURNSTILE_SECRET": "",
            "GH_APP_ID": "",
            "GH_APP_PRIVATE_KEY_B64": "",
        }
        self.env_patch = mock.patch.dict(os.environ, self.env, clear=False)
        self.env_patch.start()
        self.dir_patch = mock.patch.object(self.community, "FEEDBACK_DIR", self.feedback_dir)
        self.dir_patch.start()
        self.community._privacy_cache.update(repo=None, tok_fp="", private=False, at=0.0)
        self.community._thread_cache.clear()
        self.community._ticket_locks.clear()
        self.community.LIMIT_CREATE_IP._hits.clear()
        self.community.LIMIT_CREATE_GLOBAL._hits.clear()
        self.community.LIMIT_REPLY_IP._hits.clear()
        self.community.LIMIT_LOOKUP_IP._hits.clear()
        self.community.LIMIT_BADKEY_IP._hits.clear()

    def tearDown(self) -> None:
        self.dir_patch.stop()
        self.env_patch.stop()
        self.tmp.cleanup()
        if self._prev_comm is not None:
            sys.modules["server.community"] = self._prev_comm
        else:
            sys.modules.pop("server.community", None)
        self._sys_patch.stop()

    def test_submit_creates_private_issue_and_marks_synced(self) -> None:
        c = self.community
        fake = _FakeGitHub(private=True)
        user_a = {"user_id": "10000001", "username": "ZZY"}
        user_b = {"user_id": "10000002", "username": "LZD"}

        async def run():
            with mock.patch.object(c, "gh", side_effect=fake.request):
                r = await c.create_feedback(
                    _StubRequest(
                        json_data={
                            "category": "bug",
                            "title": "播放没有声音",
                            "body": "在 Part B 点击播放时没有声音输出。",
                            "contact": "private@example.com",
                        }
                    ),
                    user=user_a,
                )
                self.assertEqual(r.status_code, 200)
                data = r.json()
                ticket = data["ticket"]
                self.assertNotIn("key", data)
                rec = json.loads((self.feedback_dir / f"{ticket}.json").read_text(encoding="utf-8"))
                self.assertEqual(rec["owner_user_id"], "10000001")
                self.assertEqual(rec["sync"], "synced")
                self.assertEqual(rec["issue_number"], 1)
                self.assertEqual(fake.posts_to_issues, 1)
                self.assertNotIn("private@example.com", fake.issues[1]["body"])
                self.assertIn("ZZY", fake.issues[1]["body"])
                self.assertIn("10000001", fake.issues[1]["body"])

                # Owner can view list and thread without access key
                lst_a = await c.list_my_feedback(user=user_a)
                self.assertEqual(lst_a.status_code, 200)
                self.assertEqual(len(lst_a.json()["items"]), 1)
                self.assertEqual(lst_a.json()["items"][0]["ticket"], ticket)

                view = await c.get_feedback(_StubRequest(), ticket, refresh=False, user=user_a)
                self.assertEqual(view.status_code, 200)
                self.assertEqual(view.json()["status"], "open")

                # Another user is strictly isolated (cannot list or read)
                lst_b = await c.list_my_feedback(user=user_b)
                self.assertEqual(lst_b.json()["items"], [])
                denied = await c.get_feedback(_StubRequest(), ticket, refresh=False, user=user_b)
                self.assertEqual(denied.status_code, 404)

        asyncio.run(run())

    def test_reconcile_existing_issue_without_duplicate_and_sweep_pending(self) -> None:
        c = self.community
        fake = _FakeGitHub(private=True)
        fake.seed_issue(1, "测试功能 (OC-R8BAQV9R)", "Muse，是我，我在测试反馈功能")
        fake.seed_comment(1, "收到，反馈功能正常。", author_association="OWNER", user_type="User")

        ticket = "OC-R8BAQV9R"
        user_a = {"user_id": "10000001", "username": "ZZY"}
        rec = {
            "category": "other",
            "title": "测试功能",
            "body": "Muse，是我，我在测试反馈功能",
            "paper": "",
            "nickname": "ZZY",
            "contact": "",
            "device": "",
            "source": "",
            "url_count": 0,
            "ticket": ticket,
            "owner_user_id": "10000001",
            "created_at": "2026-12-27T08:40:00Z",
            "ip_hash": "h",
            "issue_number": None,
            "sync": "pending",
            "local_replies": [],
        }
        (self.feedback_dir / f"{ticket}.json").write_text(json.dumps(rec, ensure_ascii=False), encoding="utf-8")

        async def run():
            with mock.patch.object(c, "gh", side_effect=fake.request):
                self.assertEqual(c.count_pending_feedback(), 1)
                res = await c.sync_all_pending_feedback()
                self.assertEqual(res, {"checked": 1, "synced": 1, "pending": 0})
                self.assertEqual(c.count_pending_feedback(), 0)
                self.assertEqual(fake.posts_to_issues, 0)

                saved = json.loads((self.feedback_dir / f"{ticket}.json").read_text(encoding="utf-8"))
                self.assertEqual(saved["issue_number"], 1)
                self.assertEqual(saved["sync"], "synced")

                view = await c.get_feedback(_StubRequest(), ticket, refresh=False, user=user_a)
                self.assertEqual(view.status_code, 200)
                vj = view.json()
                self.assertEqual(vj["status"], "replied")
                self.assertTrue(
                    any(m["role"] == "maintainer" and "收到，反馈功能正常。" in m["text"] for m in vj["messages"])
                )

        asyncio.run(run())

    def test_webhook_updates_snapshot_and_fallback_serves_reply(self) -> None:
        c = self.community
        fake = _FakeGitHub(private=True)
        user_a = {"user_id": "10000001", "username": "ZZY"}

        async def run():
            with mock.patch.object(c, "gh", side_effect=fake.request):
                r = await c.create_feedback(
                    _StubRequest(
                        json_data={
                            "category": "feature",
                            "title": "增加自动同步功能",
                            "body": "希望能自动同步开发者在私有仓库的回复。",
                        }
                    ),
                    user=user_a,
                )
                ticket = r.json()["ticket"]

                # Warm thread cache before developer replies
                v1 = await c.get_feedback(_StubRequest(), ticket, refresh=False, user=user_a)
                self.assertEqual(v1.json()["status"], "open")

                # Developer replies on GitHub issue #1
                fake.seed_comment(
                    1,
                    "已收到，正在处理中。",
                    author_association="OWNER",
                    user_type="User",
                    at="2026-12-27T09:02:00Z",
                )

                # Deliver signed webhook and await scheduled task
                wh_body = json.dumps({"action": "created", "issue": fake.issues[1]}).encode("utf-8")
                wh_resp = await c.github_webhook(
                    _StubRequest(
                        body=wh_body,
                        headers={
                            "X-GitHub-Event": "issue_comment",
                            "X-Hub-Signature-256": _sign("wh-secret-xyz", wh_body),
                        },
                    )
                )
                self.assertEqual(wh_resp.status_code, 200)
                if c._webhook_tasks:
                    await asyncio.gather(*list(c._webhook_tasks))

                # Even if GitHub temporarily fails with 503, snapshot must serve the reply!
                fake.fail_get_thread = True
                v2 = await c.get_feedback(_StubRequest(), ticket, refresh=True, user=user_a)
                self.assertEqual(v2.status_code, 200)
                vj2 = v2.json()
                self.assertEqual(vj2["status"], "replied")
                self.assertTrue(
                    any(m["role"] == "maintainer" and "已收到，正在处理中。" in m["text"] for m in vj2["messages"])
                )

                # User follow-up reply posts to GitHub and shows without pending flag
                fake.fail_get_thread = False
                rep = await c.reply_feedback(
                    _StubRequest(json_data={"text": "好的，谢谢开发者！"}),
                    ticket,
                    user=user_a,
                )
                self.assertEqual(rep.status_code, 200)
                self.assertEqual(fake.posts_to_comments, 1)
                user_msgs = [m for m in rep.json()["messages"] if m["role"] == "user"]
                self.assertTrue(any("好的，谢谢开发者！" in m["text"] and not m.get("pending") for m in user_msgs))

        asyncio.run(run())

    def test_non_private_repo_refuses_sync_and_leaves_pending(self) -> None:
        c = self.community
        fake = _FakeGitHub(private=False)
        user_a = {"user_id": "10000001", "username": "ZZY"}

        async def run():
            with mock.patch.object(c, "gh", side_effect=fake.request):
                r = await c.create_feedback(
                    _StubRequest(
                        json_data={
                            "category": "bug",
                            "title": "隐私闸门测试标题",
                            "body": "如果目标仓库不是私有的，绝对不能同步。",
                        }
                    ),
                    user=user_a,
                )
                self.assertEqual(r.status_code, 200)
                ticket = r.json()["ticket"]
                rec = json.loads((self.feedback_dir / f"{ticket}.json").read_text(encoding="utf-8"))
                self.assertEqual(rec["sync"], "pending")
                self.assertIsNone(rec["issue_number"])
                self.assertEqual(fake.posts_to_issues, 0)
                status = await c.feedback_health_status()
                self.assertTrue(status["feedback_private_repo"])
                self.assertTrue(status["feedback_auth_configured"])
                self.assertFalse(status["feedback_sync_ready"])
                self.assertEqual(status["feedback_sync_reason"], "private=False")
                self.assertTrue(status["feedback_webhook_configured"])
                self.assertEqual(status["feedback_pending_count"], 1)

        asyncio.run(run())

    def test_rate_limited_repo_privacy_check_keeps_gate_closed_and_reports_reason(self) -> None:
        c = self.community

        async def _rate_limited_gh(method, path, **kwargs):
            return _StubResponse(
                403,
                json_data={"message": "API rate limit exceeded"},
                headers={"x-ratelimit-remaining": "0"},
                text="API rate limit exceeded",
            )

        async def run():
            c._privacy_cache.update(repo=None, tok_fp="", private=False, reason="", at=0.0)
            with mock.patch.object(c, "gh", side_effect=_rate_limited_gh):
                status = await c.feedback_health_status()
                self.assertFalse(status["feedback_sync_ready"])
                self.assertEqual(status["feedback_sync_reason"], "rate_limited")

        asyncio.run(run())

    def test_webhook_ping_and_bad_signature(self) -> None:
        c = self.community
        body = b'{"zen":"ok"}'

        async def run():
            bad = await c.github_webhook(
                _StubRequest(
                    body=body,
                    headers={"X-GitHub-Event": "ping", "X-Hub-Signature-256": "sha256=deadbeef"},
                )
            )
            self.assertEqual(bad.status_code, 401)
            ok = await c.github_webhook(
                _StubRequest(
                    body=body,
                    headers={"X-GitHub-Event": "ping", "X-Hub-Signature-256": _sign("wh-secret-xyz", body)},
                )
            )
            self.assertEqual(ok.status_code, 200)
            self.assertEqual(ok.json(), {"ok": True, "event": "ping"})

        asyncio.run(run())

    def test_load_thread_reconciles_local_only_missing_issue_number(self) -> None:
        c = self.community
        fake = _FakeGitHub(private=True)
        fake.seed_issue(1, "测试功能 (OC-R8BAQV9R)", "Muse，是我，我在测试反馈功能")
        fake.seed_comment(1, "收到，反馈功能正常。", author_association="OWNER", user_type="User")

        ticket = "OC-R8BAQV9R"
        user_a = {"user_id": "10000001", "username": "ZZY"}
        rec = {
            "category": "other",
            "title": "测试功能",
            "body": "Muse，是我，我在测试反馈功能",
            "paper": "",
            "nickname": "ZZY",
            "contact": "",
            "device": "",
            "source": "",
            "url_count": 0,
            "ticket": ticket,
            "owner_user_id": "10000001",
            "created_at": "2026-12-27T08:40:00Z",
            "ip_hash": "h",
            "issue_number": None,
            "sync": "local_only",
            "local_replies": [],
        }
        (self.feedback_dir / f"{ticket}.json").write_text(json.dumps(rec, ensure_ascii=False), encoding="utf-8")

        async def run():
            with mock.patch.object(c, "gh", side_effect=fake.request):
                view = await c.get_feedback(_StubRequest(), ticket, refresh=True, user=user_a)
                self.assertEqual(view.status_code, 200)
                vj = view.json()
                self.assertEqual(vj["status"], "replied")
                self.assertTrue(
                    any(m["role"] == "maintainer" and "收到，反馈功能正常。" in m["text"] for m in vj["messages"])
                )
                saved = json.loads((self.feedback_dir / f"{ticket}.json").read_text(encoding="utf-8"))
                self.assertEqual(saved["issue_number"], 1)
                self.assertEqual(saved["sync"], "synced")
                self.assertEqual(fake.posts_to_issues, 0)

        asyncio.run(run())

    def test_load_thread_preserves_snapshot_comments_and_skips_cache_on_partial_failure(self) -> None:
        c = self.community
        fake = _FakeGitHub(private=True)
        user_a = {"user_id": "10000001", "username": "ZZY"}

        async def run():
            with mock.patch.object(c, "gh", side_effect=fake.request):
                r = await c.create_feedback(
                    _StubRequest(
                        json_data={
                            "category": "bug",
                            "title": "评论接口抖动测试",
                            "body": "模拟评论接口短暂返回失败时的快照保护逻辑。",
                        }
                    ),
                    user=user_a,
                )
                ticket = r.json()["ticket"]
                fake.seed_comment(1, "第一条开发者回复", author_association="OWNER", user_type="User")

                # Populate snapshot with developer reply
                v1 = await c.get_feedback(_StubRequest(), ticket, refresh=True, user=user_a)
                self.assertEqual(v1.json()["status"], "replied")
                c._thread_cache.clear()

                # Simulate issue fetch succeeding while comments fetch fails (503)
                orig_req = fake.request

                async def partial_fail(method, path, **kw):
                    if method == "GET" and path.endswith("/comments"):
                        return _StubResponse(503, {"message": "comments down"})
                    return await orig_req(method, path, **kw)

                with mock.patch.object(c, "gh", side_effect=partial_fail):
                    v2 = await c.get_feedback(_StubRequest(), ticket, refresh=True, user=user_a)
                    self.assertEqual(v2.status_code, 200)
                    self.assertEqual(v2.json()["status"], "replied")
                    self.assertTrue(
                        any(m["role"] == "maintainer" and "第一条开发者回复" in m["text"] for m in v2.json()["messages"])
                    )
                    self.assertNotIn(ticket, c._thread_cache)

                # Once comments recover, next non-forced load fetches live and updates cache
                fake.seed_comment(
                    1,
                    "第二条开发者回复",
                    author_association="OWNER",
                    user_type="User",
                    at="2026-12-27T09:10:00Z",
                )
                v3 = await c.get_feedback(_StubRequest(), ticket, refresh=False, user=user_a)
                self.assertEqual(v3.status_code, 200)
                self.assertTrue(
                    any(m["role"] == "maintainer" and "第二条开发者回复" in m["text"] for m in v3.json()["messages"])
                )
                self.assertIn(ticket, c._thread_cache)

        asyncio.run(run())

    def test_purge_user_feedback_removes_only_target_user_tickets(self) -> None:
        c = self.community
        rec_a1 = {"ticket": "OC-AAA22222", "owner_user_id": "10000001", "title": "a1"}
        rec_a2 = {"ticket": "OC-AAA33333", "owner_user_id": "10000001", "title": "a2"}
        rec_b1 = {"ticket": "OC-BBB22222", "owner_user_id": "10000002", "title": "b1"}
        for rec in (rec_a1, rec_a2, rec_b1):
            (self.feedback_dir / f"{rec['ticket']}.json").write_text(
                json.dumps(rec, ensure_ascii=False), encoding="utf-8"
            )
            c._thread_cache[rec["ticket"]] = (1.0, {"ticket": rec["ticket"]})

        removed = c.purge_user_feedback("10000001")
        self.assertEqual(removed, 2)
        self.assertFalse((self.feedback_dir / "OC-AAA22222.json").exists())
        self.assertFalse((self.feedback_dir / "OC-AAA33333.json").exists())
        self.assertTrue((self.feedback_dir / "OC-BBB22222.json").exists())
        self.assertNotIn("OC-AAA22222", c._thread_cache)
        self.assertNotIn("OC-AAA33333", c._thread_cache)
        self.assertIn("OC-BBB22222", c._thread_cache)

    def test_get_release_stable_cache_and_force_cooldown(self) -> None:
        c = self.community
        c._cl["release_at"] = ""
        c._cl["release_fetched"] = 0.0
        c._release_cache["stable"] = {"data": None, "fetched": 0.0}
        calls: list[str] = []

        async def fake_gh(method, path, **kw):
            calls.append(f"{method} {path}")
            return _StubResponse(
                200,
                {
                    "tag_name": "latest",
                    "name": "OpenCELST v0.0.2 全平台原生客户端",
                    "html_url": "https://github.com/Yuan0-o/OpenCELST/releases/tag/latest",
                    "published_at": "2026-12-27T05:00:00Z",
                    "draft": False,
                    "prerelease": False,
                    "body": "<!-- opencelst-build-number:12 -->",
                    "assets": [
                        {
                            "name": "app-arm64-v8a-release.apk",
                            "browser_download_url": "https://example.com/app-arm64.apk",
                            "updated_at": "2026-12-27T06:00:00Z",
                        },
                        {
                            "name": "OpenCELST-Setup-x64.exe",
                            "browser_download_url": "https://example.com/setup.exe",
                        },
                    ],
                },
            )

        async def run():
            with mock.patch.object(c, "gh", side_effect=fake_gh):
                r1 = await c.get_release(channel="stable", force=False)
                self.assertEqual(r1.status_code, 200)
                body = r1.json()
                self.assertTrue(body["ok"])
                self.assertEqual(body["channel"], "stable")
                self.assertEqual(body["version"], "0.0.2")
                self.assertEqual(body["build_number"], 12)
                self.assertEqual(body["download_page_url"], "https://opencelst.cv/download")
                self.assertEqual(
                    body["assets"]["android"],
                    "https://api.opencelst.cv/api/community/release/download/latest/app-arm64-v8a-release.apk",
                )
                self.assertEqual(
                    body["assets"]["windows"],
                    "https://api.opencelst.cv/api/community/release/download/latest/OpenCELST-Setup-x64.exe",
                )
                self.assertEqual(body["fallback_assets"]["android"], "https://example.com/app-arm64.apk")
                self.assertEqual(body["fallback_assets"]["windows"], "https://example.com/setup.exe")
                self.assertEqual(len(calls), 1)

                # Non-forced call hits cache
                r2 = await c.get_release(channel="stable", force=False)
                self.assertEqual(r2.status_code, 200)
                self.assertEqual(len(calls), 1)

                # Forced call within cooldown window also reuses cache
                r3 = await c.get_release(channel="stable", force=True)
                self.assertEqual(r3.status_code, 200)
                self.assertEqual(r3.headers.get("Cache-Control"), "no-store")
                self.assertEqual(len(calls), 1)

                # Once cooldown expires, force refresh queries GitHub again
                c._release_cache["stable"]["fetched"] -= c.FORCE_RELEASE_COOLDOWN + 1.0
                r4 = await c.get_release(channel="stable", force=True)
                self.assertEqual(r4.status_code, 200)
                self.assertEqual(len(calls), 2)

        asyncio.run(run())

    def test_get_release_preview_skips_media_only_prerelease(self) -> None:
        c = self.community
        c._release_cache["preview"] = {"data": None, "fetched": 0.0}

        async def fake_gh(method, path, **kw):
            if path.endswith("/releases/tags/preview"):
                return _StubResponse(404, {"message": "Not Found"})
            if path.endswith("/releases"):
                return _StubResponse(
                    200,
                    [
                        {
                            "tag_name": "media-2016-2026",
                            "name": "Media pack",
                            "draft": False,
                            "prerelease": True,
                            "assets": [{"name": "media-2016-2026.zip", "browser_download_url": "https://example.com/m.zip"}],
                        },
                        {
                            "tag_name": "preview",
                            "name": "OpenCELST v0.0.3-alpha 预览版",
                            "html_url": "https://github.com/Yuan0-o/OpenCELST/releases/tag/preview",
                            "draft": False,
                            "prerelease": True,
                            "body": "Build #25",
                            "assets": [
                                {
                                    "name": "OpenCELST-x86_64.AppImage",
                                    "browser_download_url": "https://example.com/app.AppImage",
                                }
                            ],
                        },
                    ],
                )
            raise AssertionError(f"unexpected {method} {path}")

        async def run():
            with mock.patch.object(c, "gh", side_effect=fake_gh):
                r = await c.get_release(channel="preview", force=False)
                self.assertEqual(r.status_code, 200)
                body = r.json()
                self.assertTrue(body["ok"])
                self.assertEqual(body["channel"], "preview")
                self.assertEqual(body["version"], "0.0.3-alpha")
                self.assertEqual(body["build_number"], 25)
                self.assertEqual(
                    body["assets"]["linux"],
                    "https://api.opencelst.cv/api/community/release/download/preview/OpenCELST-x86_64.AppImage",
                )
                self.assertEqual(body["fallback_assets"]["linux"], "https://example.com/app.AppImage")

        asyncio.run(run())

    def test_get_release_alpha_alias_and_webhook_invalidation(self) -> None:
        c = self.community
        c._cl["release_fetched"] = 12345.0
        c._release_cache["stable"] = {"data": {"version": "1.0.0"}, "fetched": 12345.0}
        c._release_cache["preview"] = {"data": None, "fetched": 0.0}

        async def fake_gh(method, path, **kw):
            return _StubResponse(
                200,
                {
                    "tag_name": "preview",
                    "name": "OpenCELST v1.0.0-alpha 预览版",
                    "html_url": "https://github.com/Yuan0-o/OpenCELST/releases/tag/preview",
                    "draft": False,
                    "prerelease": True,
                    "body": "<!-- opencelst-build-number:30 -->\n<!-- opencelst-build-id:P20261229150000 -->",
                    "assets": [
                        {
                            "name": "OpenCELST-Setup-x64.exe",
                            "browser_download_url": "https://example.com/setup.exe",
                        }
                    ],
                },
            )

        async def run():
            with mock.patch.object(c, "gh", side_effect=fake_gh):
                r = await c.get_release(channel="alpha", force=False)
                self.assertEqual(r.status_code, 200)
                body = r.json()
                self.assertEqual(body["channel"], "preview")
                self.assertEqual(body["build_id"], "P20261229150000")

            # Verify release webhook invalidates both stable and preview caches
            c._release_cache["stable"]["fetched"] = 99999.0
            c._release_cache["preview"]["fetched"] = 99999.0
            c._cl["release_fetched"] = 99999.0

            class _FakeReq:
                headers = {"x-github-event": "release", "x-hub-signature-256": "sig"}

                async def body(self):
                    return b"{}"

            with mock.patch.object(c.core, "verify_github_signature", return_value=True):
                wr = await c.github_webhook(_FakeReq())
                self.assertEqual(wr.status_code, 200)
            self.assertEqual(c._cl["release_fetched"], 0.0)
            self.assertEqual(c._release_cache["stable"]["fetched"], 0.0)
            self.assertEqual(c._release_cache["preview"]["fetched"], 0.0)

        asyncio.run(run())

    def test_get_release_returns_503_when_upstream_fails_without_cache(self) -> None:
        c = self.community
        c._cl["release_fetched"] = 0.0
        c._release_cache["stable"] = {"data": None, "fetched": 0.0}

        async def fail_gh(method, path, **kw):
            raise RuntimeError("network down")

        async def run():
            with mock.patch.object(c, "gh", side_effect=fail_gh):
                r = await c.get_release(channel="stable", force=False)
                self.assertEqual(r.status_code, 503)
                body = r.json()
                self.assertFalse(body["ok"])
                self.assertIn("暂时无法获取", body["error"])

        asyncio.run(run())

    def test_download_release_mirror_latest_alias_and_head(self) -> None:
        c = self.community
        c._release_cache["stable"] = {
            "data": {
                "tag_name": "0.0.1",
                "assets_list": [
                    {
                        "name": "OpenCELST-Setup-x64.exe",
                        "size": 12,
                        "digest": "",
                        "fallback_download_url": "https://github.com/Yuan0-o/OpenCELST/releases/download/0.0.1/OpenCELST-Setup-x64.exe",
                    }
                ],
            },
            "fetched": 9999999999.0,
        }

        class _HeadReq:
            method = "HEAD"

        async def run():
            with tempfile.TemporaryDirectory() as td:
                mirror_root = Path(td)
                with (
                    mock.patch.object(c, "RELEASES_MIRROR_DIR", mirror_root),
                    mock.patch.object(c, "_resolve_release_mirror_base", return_value=""),
                ):
                    # Missing locally: HEAD falls back via 302 without downloading.
                    r_miss = await c.download_release_mirror("latest", "OpenCELST-Setup-x64.exe", _HeadReq())
                    self.assertEqual(r_miss.status_code, 302)
                    self.assertIn("github.com/Yuan0-o/OpenCELST/releases/download/0.0.1/", r_miss.url)

                    # Present locally under resolved tag 0.0.1: HEAD returns 200.
                    dest = mirror_root / "0.0.1" / "OpenCELST-Setup-x64.exe"
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    dest.write_bytes(b"0123456789ab")
                    r_hit = await c.download_release_mirror("latest", "OpenCELST-Setup-x64.exe", _HeadReq())
                    self.assertEqual(r_hit.status_code, 200)
                    self.assertEqual(r_hit.headers.get("Content-Length"), "12")

        asyncio.run(run())

    def test_prune_stale_release_mirror_dirs_keeps_stable_and_preview_only(self) -> None:
        c = self.community
        with tempfile.TemporaryDirectory() as td:
            mirror_root = Path(td)
            (mirror_root / "0.0.1").mkdir()
            (mirror_root / "v1.0.0").mkdir()
            (mirror_root / "preview").mkdir()
            (mirror_root / "0.0.1" / "old.exe").write_bytes(b"old")
            (mirror_root / "v1.0.0" / "new.exe").write_bytes(b"new")
            (mirror_root / "preview" / "prev.apk").write_bytes(b"prev")

            c._release_cache["stable"] = {"data": {"tag_name": "v1.0.0"}, "fetched": 9999999999.0}
            c._release_cache["preview"] = {"data": {"tag_name": "preview"}, "fetched": 9999999999.0}
            with mock.patch.object(c, "RELEASES_MIRROR_DIR", mirror_root):
                removed = c._prune_stale_release_mirror_dirs()
            self.assertEqual(removed, ["0.0.1"])
            self.assertFalse((mirror_root / "0.0.1").exists())
            self.assertTrue((mirror_root / "v1.0.0").exists())
            self.assertTrue((mirror_root / "preview").exists())

    def test_sync_release_mirrors_updates_skips_and_prunes_old_tags(self) -> None:
        c = self.community
        exe_bytes = b"stable-exe-v110"
        exe_sha = hashlib.sha256(exe_bytes).hexdigest()
        apk_bytes = b"preview-apk-bytes"
        apk_sha = hashlib.sha256(apk_bytes).hexdigest()
        downloads: list[str] = []

        stable_rel = {
            "tag_name": "v1.1.0",
            "name": "OpenCELST v1.1.0",
            "html_url": "https://github.com/Yuan0-o/OpenCELST/releases/tag/v1.1.0",
            "draft": False,
            "prerelease": False,
            "published_at": "2026-12-29T08:00:00Z",
            "body": "<!-- opencelst-app-version:1.1.0 -->\n<!-- opencelst-build-id:R20261229080000 -->",
            "assets": [
                {
                    "name": "OpenCELST-Setup-x64.exe",
                    "size": len(exe_bytes),
                    "digest": f"sha256:{exe_sha}",
                    "browser_download_url": "https://github.com/Yuan0-o/OpenCELST/releases/download/v1.1.0/OpenCELST-Setup-x64.exe",
                }
            ],
        }
        preview_rel = {
            "tag_name": "preview",
            "name": "OpenCELST Preview",
            "html_url": "https://github.com/Yuan0-o/OpenCELST/releases/tag/preview",
            "draft": False,
            "prerelease": True,
            "published_at": "2026-12-29T12:00:00Z",
            "body": "<!-- opencelst-app-version:0.0.1-alpha -->\n<!-- opencelst-build-id:P20261229120000 -->",
            "assets": [
                {
                    "name": "app-arm64-v8a-release.apk",
                    "size": len(apk_bytes),
                    "digest": f"sha256:{apk_sha}",
                    "browser_download_url": "https://github.com/Yuan0-o/OpenCELST/releases/download/preview/app-arm64-v8a-release.apk",
                }
            ],
        }

        async def fake_gh(method, path, **_kwargs):
            if path.endswith("/releases/latest"):
                return _StubResponse(200, stable_rel)
            if path.endswith("/releases/tags/preview"):
                return _StubResponse(200, preview_rel)
            return _StubResponse(404, {})

        class _FakeStreamResp:
            def __init__(self, payload: bytes, status_code: int = 200) -> None:
                self._payload = payload
                self.status_code = status_code

            async def __aenter__(self):
                return self

            async def __aexit__(self, *_args):
                return False

            async def aiter_bytes(self, chunk_size: int = 262144):
                yield self._payload

        class _FakeAsyncClient:
            def __init__(self, **_kwargs) -> None:
                pass

            async def __aenter__(self):
                return self

            async def __aexit__(self, *_args):
                return False

            def stream(self, _method: str, url: str, headers=None):
                downloads.append(url)
                return _FakeStreamResp(apk_bytes if url.endswith(".apk") else exe_bytes)

        async def run():
            with tempfile.TemporaryDirectory() as td:
                mirror_root = Path(td)
                (mirror_root / "0.0.1").mkdir()
                (mirror_root / "0.0.1" / "old.exe").write_bytes(b"old")
                (mirror_root / "v1.0.0").mkdir()
                (mirror_root / "v1.0.0" / "old.exe").write_bytes(b"old")
                (mirror_root / "v1.1.0").mkdir()
                (mirror_root / "v1.1.0" / "stale.exe").write_bytes(b"stale")
                with (
                    mock.patch.object(c, "RELEASES_MIRROR_DIR", mirror_root),
                    mock.patch.object(c, "gh", side_effect=fake_gh),
                    mock.patch.object(c, "_resolve_release_mirror_base", return_value=""),
                    mock.patch.object(c.httpx, "AsyncClient", _FakeAsyncClient),
                ):
                    res1 = await c.sync_release_mirrors(force=False)
                    self.assertTrue(res1["ok"])
                    self.assertEqual(sorted(res1["pruned_tags"]), ["0.0.1", "v1.0.0"])
                    self.assertEqual(res1["pruned_files"], ["v1.1.0/stale.exe"])
                    self.assertEqual(len(downloads), 2)
                    self.assertFalse((mirror_root / "0.0.1").exists())
                    self.assertFalse((mirror_root / "v1.0.0").exists())
                    self.assertFalse((mirror_root / "v1.1.0" / "stale.exe").exists())
                    self.assertTrue((mirror_root / "v1.1.0" / "OpenCELST-Setup-x64.exe").is_file())
                    self.assertTrue((mirror_root / "preview" / "app-arm64-v8a-release.apk").is_file())
                    self.assertEqual(
                        c._release_cache["stable"]["data"]["assets"]["windows"],
                        "https://api.opencelst.cv/releases/v1.1.0/OpenCELST-Setup-x64.exe",
                    )

                    # Second sync must skip downloading already-synced files
                    res2 = await c.sync_release_mirrors(force=False)
                    self.assertTrue(res2["ok"])
                    self.assertEqual(res2["downloaded"], [])
                    self.assertEqual(len(downloads), 2)

        asyncio.run(run())

    def test_sync_release_mirrors_does_not_prune_on_partial_failure(self) -> None:
        c = self.community
        exe_bytes = b"stable-exe-v110"
        exe_sha = hashlib.sha256(exe_bytes).hexdigest()

        stable_rel = {
            "tag_name": "v1.1.0",
            "name": "OpenCELST v1.1.0",
            "draft": False,
            "prerelease": False,
            "assets": [
                {
                    "name": "OpenCELST-Setup-x64.exe",
                    "size": len(exe_bytes),
                    "digest": f"sha256:{exe_sha}",
                    "browser_download_url": "https://github.com/Yuan0-o/OpenCELST/releases/download/v1.1.0/OpenCELST-Setup-x64.exe",
                }
            ],
        }
        preview_rel = {
            "tag_name": "preview",
            "name": "OpenCELST Preview",
            "draft": False,
            "prerelease": True,
            "assets": [
                {
                    "name": "app-arm64-v8a-release.apk",
                    "size": 100,
                    "digest": "",
                    "browser_download_url": "https://github.com/Yuan0-o/OpenCELST/releases/download/preview/app-arm64-v8a-release.apk",
                }
            ],
        }

        async def fake_gh(_method, path, **_kwargs):
            if path.endswith("/releases/latest"):
                return _StubResponse(200, stable_rel)
            if path.endswith("/releases/tags/preview"):
                return _StubResponse(200, preview_rel)
            return _StubResponse(404, {})

        class _FakeStreamResp:
            def __init__(self, payload: bytes, status_code: int) -> None:
                self._payload = payload
                self.status_code = status_code

            async def __aenter__(self):
                return self

            async def __aexit__(self, *_args):
                return False

            async def aiter_bytes(self, chunk_size: int = 262144):
                yield self._payload

        class _PartialFailClient:
            def __init__(self, **_kwargs) -> None:
                pass

            async def __aenter__(self):
                return self

            async def __aexit__(self, *_args):
                return False

            def stream(self, _method: str, url: str, headers=None):
                if url.endswith(".apk"):
                    return _FakeStreamResp(b"", status_code=503)
                return _FakeStreamResp(exe_bytes, status_code=200)

        async def run():
            with tempfile.TemporaryDirectory() as td:
                mirror_root = Path(td)
                (mirror_root / "v1.0.0").mkdir()
                (mirror_root / "v1.0.0" / "old.exe").write_bytes(b"old")
                with (
                    mock.patch.object(c, "RELEASES_MIRROR_DIR", mirror_root),
                    mock.patch.object(c, "gh", side_effect=fake_gh),
                    mock.patch.object(c, "_resolve_release_mirror_base", return_value=""),
                    mock.patch.object(c.httpx, "AsyncClient", _PartialFailClient),
                ):
                    res = await c.sync_release_mirrors(force=False)
                    self.assertFalse(res["ok"])
                    self.assertEqual(res["pruned_tags"], [])
                    self.assertTrue((mirror_root / "v1.0.0").exists())

        asyncio.run(run())

    def test_release_webhook_schedules_mirror_sync(self) -> None:
        c = self.community

        async def run():
            headers = {"x-github-event": "release", "x-hub-signature-256": "sig"}
            req = _StubRequest(json_data={"action": "published"}, headers=headers)
            with (
                mock.patch.dict(os.environ, {"GH_WEBHOOK_SECRET": "sec"}, clear=False),
                mock.patch.object(core, "verify_github_signature", return_value=True),
                mock.patch.object(c, "_schedule_release_mirror_sync") as sched_mock,
            ):
                resp = await c.github_webhook(req)
                self.assertEqual(resp.status_code, 200)
                sched_mock.assert_called_once_with(force=True)

        asyncio.run(run())

    def test_resolve_release_mirror_base_fallback(self) -> None:
        c = self.community
        full_env = {
            "R2_ACCOUNT_ID": "acct123",
            "R2_ACCESS_KEY_ID": "ak123",
            "R2_SECRET_ACCESS_KEY": "sk123",
            "R2_BUCKET": "opencelst",
            "R2_PUBLIC_BASE_URL": "https://download.opencelst.cv/",
        }
        with mock.patch.dict(os.environ, full_env, clear=True):
            self.assertEqual(c._resolve_release_mirror_base(), "https://download.opencelst.cv")

        missing_ak = dict(full_env)
        missing_ak.pop("R2_ACCESS_KEY_ID")
        with mock.patch.dict(os.environ, missing_ak, clear=True):
            self.assertEqual(c._resolve_release_mirror_base(), "")

        missing_sk = dict(full_env)
        missing_sk.pop("R2_SECRET_ACCESS_KEY")
        with mock.patch.dict(os.environ, missing_sk, clear=True):
            self.assertEqual(c._resolve_release_mirror_base(), "")

    def test_sync_r2_release_mirrors_prunes_when_one_channel_missing_but_not_on_error(self) -> None:
        c = self.community
        import sys as _sys

        tools_dir = str(ROOT_DIR / "tools")
        if tools_dir not in _sys.path:
            _sys.path.insert(0, tools_dir)
        import mirror_release_to_r2 as mr2  # type: ignore

        fake_client = mock.Mock()
        fake_client.is_configured.return_value = True
        fake_client.public_base_url = "https://download.opencelst.cv"

        # Case 1: stable exists, preview raises ChannelNotFoundError -> must prune with allow_prune_missing_other=True
        def sync_stable_only(*, channel, **_kwargs):
            if channel == "preview":
                raise mr2.ChannelNotFoundError("no preview")
            return {"tag_name": "v1.2.0", "assets": [{"name": "OpenCELST-Setup-x64.exe"}]}

        with (
            mock.patch.object(mr2.StdlibR2MirrorClient, "from_env", return_value=fake_client),
            mock.patch.object(mr2, "sync_github_release", side_effect=sync_stable_only),
            mock.patch.object(mr2, "prune_release_mirror") as prune_mock,
        ):
            c._sync_r2_release_mirrors_sync(force=False)
            prune_mock.assert_called_once()
            self.assertEqual(prune_mock.call_args.kwargs["current_tag"], "v1.2.0")
            self.assertEqual(prune_mock.call_args.kwargs["current_channel"], "stable")
            self.assertTrue(prune_mock.call_args.kwargs["allow_prune_missing_other"])

        # Case 2: stable exists, preview raises transient RuntimeError -> must NOT prune
        def sync_transient_err(*, channel, **_kwargs):
            if channel == "preview":
                raise RuntimeError("github 502")
            return {"tag_name": "v1.2.0", "assets": [{"name": "OpenCELST-Setup-x64.exe"}]}

        with (
            mock.patch.object(mr2.StdlibR2MirrorClient, "from_env", return_value=fake_client),
            mock.patch.object(mr2, "sync_github_release", side_effect=sync_transient_err),
            mock.patch.object(mr2, "prune_release_mirror") as prune_mock2,
        ):
            c._sync_r2_release_mirrors_sync(force=False)
            prune_mock2.assert_not_called()

    def test_sync_release_mirrors_r2_only_skips_vps_disk_and_prunes_local_dirs(self) -> None:
        c = self.community
        stable_rel = {
            "tag_name": "latest",
            "name": "OpenCELST Stable",
            "draft": False,
            "prerelease": False,
            "assets": [
                {
                    "name": "OpenCELST-Setup-x64.exe",
                    "size": 123,
                    "digest": "",
                    "browser_download_url": "https://github.com/Yuan0-o/OpenCELST/releases/download/latest/OpenCELST-Setup-x64.exe",
                }
            ],
        }
        preview_rel = {
            "tag_name": "preview",
            "name": "OpenCELST Preview",
            "draft": False,
            "prerelease": True,
            "assets": [
                {
                    "name": "app-arm64-v8a-release.apk",
                    "size": 456,
                    "digest": "",
                    "browser_download_url": "https://github.com/Yuan0-o/OpenCELST/releases/download/preview/app-arm64-v8a-release.apk",
                }
            ],
        }

        async def fake_gh(_method, path, **_kwargs):
            if path.endswith("/releases/latest"):
                return _StubResponse(200, stable_rel)
            if path.endswith("/releases/tags/preview"):
                return _StubResponse(200, preview_rel)
            return _StubResponse(404, {})

        class _ForbidDownloadClient:
            def __init__(self, **_kwargs) -> None:
                raise AssertionError("must not download to VPS disk in R2-only mode")

        async def run():
            for env_patch in ({"VPS_LOCAL_RELEASE_MIRROR": "0"}, {}):
                with tempfile.TemporaryDirectory() as td:
                    mirror_root = Path(td)
                    (mirror_root / "latest").mkdir()
                    (mirror_root / "latest" / "old.exe").write_bytes(b"old")
                    (mirror_root / "preview").mkdir()
                    (mirror_root / "preview" / "old.apk").write_bytes(b"old")
                    env_clean = {k: v for k, v in os.environ.items() if k != "VPS_LOCAL_RELEASE_MIRROR"}
                    env_clean.update(env_patch)
                    with (
                        mock.patch.dict(os.environ, env_clean, clear=True),
                        mock.patch.object(c, "RELEASES_MIRROR_DIR", mirror_root),
                        mock.patch.object(c, "gh", side_effect=fake_gh),
                        mock.patch.object(c, "_resolve_release_mirror_base", return_value="https://download.opencelst.cv"),
                        mock.patch.object(c, "_sync_r2_release_mirrors_sync") as r2_sync_mock,
                        mock.patch.object(c.httpx, "AsyncClient", _ForbidDownloadClient),
                    ):
                        res = await c.sync_release_mirrors(force=False)
                        self.assertTrue(res["ok"])
                        self.assertTrue(res["r2_only"])
                        self.assertEqual(res["downloaded"], [])
                        self.assertEqual(sorted(res["pruned_tags"]), ["latest", "preview"])
                        self.assertFalse((mirror_root / "latest").exists())
                        self.assertFalse((mirror_root / "preview").exists())
                        r2_sync_mock.assert_called_once_with(False)
                        self.assertFalse(c._release_mirror_needs_sync("stable"))
                        self.assertFalse(c._release_mirror_needs_sync("preview"))

        asyncio.run(run())


if __name__ == "__main__":
    unittest.main()
