#!/usr/bin/env python3
"""Pure stdlib unit tests for server.community_core (changelog + private feedback)."""
from __future__ import annotations

import ast
import json
import re
import sys
import tempfile
import unittest
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT_DIR))

from server import community_core as core  # noqa: E402


def _commit(sha: str, msg: str, date: str = "2026-12-26T03:00:00Z", parents: int = 1) -> dict:
    return {
        "sha": sha,
        "parents": [{"sha": f"p{i}"} for i in range(parents)],
        "commit": {"message": msg, "committer": {"date": date}, "author": {"date": date}},
    }


class ChangelogTests(unittest.TestCase):
    def test_classify_keeps_user_facing_types(self):
        self.assertEqual(core.classify_commit("feat(server): add X")["category"], "feature")
        self.assertEqual(core.classify_commit("fix(eval): y")["category"], "fix")
        self.assertEqual(core.classify_commit("perf: faster")["category"], "improve")
        self.assertEqual(core.classify_commit("feat(papers): new paper")["category"], "papers")

    def test_classify_drops_internal(self):
        for msg in (
            "test(eval): set header",
            "ci: bump",
            "chore: tidy",
            "docs: readme",
            "fix(ci,tools): pillow",
            "refactor: internal",
            "Merge pull request #3 from x/y",
            "Revert \"feat: x\"",
            "random message",
            "",
        ):
            self.assertIsNone(core.classify_commit(msg), msg)

    def test_refactor_with_user_scope_kept(self):
        self.assertEqual(core.classify_commit("refactor(ui): cleaner menu")["category"], "improve")

    def test_extract_skips_merge_commits_and_uses_shanghai_date(self):
        commits = [
            _commit("a" * 40, "feat: late night", "2026-12-25T17:30:00Z"),  # 01:30 +08 next day
            _commit("b" * 40, "feat: merged", parents=2),
            _commit("c" * 40, "test: nope"),
        ]
        out = core.extract_entries(commits)
        self.assertEqual(len(out), 1)
        self.assertEqual(out[0]["date"], "2026-12-26")
        self.assertEqual(out[0]["raw"], "late night")

    def test_overrides_priority_and_hide(self):
        entries = core.extract_entries(
            [_commit("a" * 40, "feat: one"), _commit("b" * 40, "fix: two"), _commit("c" * 40, "fix: three")]
        )
        shown = core.apply_overrides(
            entries, {"a" * 40: "新增一", "b" * 40: "修复二"}, {"b" * 40: "人工二", "c" * 40: None}
        )
        self.assertEqual([(e["text"], e["source"]) for e in shown], [("新增一", "spark"), ("人工二", "manual")])

    def test_group_released_flag(self):
        entries = core.apply_overrides(
            core.extract_entries(
                [
                    _commit("a" * 40, "feat: new", "2026-12-26T05:00:00Z"),
                    _commit("b" * 40, "fix: old", "2026-12-24T05:00:00Z"),
                    _commit("c" * 40, "feat: old2", "2026-12-24T04:00:00Z"),
                ]
            ),
            {},
            {},
        )
        days = core.group_changelog(entries, "2026-12-25T00:00:00Z")
        self.assertEqual([d["date"] for d in days], ["2026-12-26", "2026-12-24"])
        self.assertFalse(days[0]["released"])
        self.assertTrue(days[1]["released"])
        self.assertEqual([g["category"] for g in days[1]["groups"]], ["feature", "fix"])
        self.assertIsNone(core.group_changelog(entries, "")[0]["released"])

    def test_effective_release_time(self):
        # Rolling release: published_at stays old, assets updated_at moves forward
        self.assertEqual(
            core.effective_release_time(
                {
                    "published_at": "2026-12-25T23:52:39Z",
                    "updated_at": "2026-12-27T00:51:30Z",
                    "assets": [
                        {"created_at": "2026-12-27T00:51:01Z", "updated_at": "2026-12-27T00:51:06Z"},
                        {"created_at": "2026-12-27T00:51:16Z", "updated_at": "2026-12-27T00:51:30Z"},
                    ],
                }
            ),
            "2026-12-27T00:51:30Z",
        )
        # New release: published_at newer than asset updated_at
        self.assertEqual(
            core.effective_release_time(
                {
                    "published_at": "2026-12-28T01:00:00Z",
                    "assets": [{"updated_at": "2026-12-28T00:55:00Z"}],
                }
            ),
            "2026-12-28T01:00:00Z",
        )
        # Asset with only created_at
        self.assertEqual(
            core.effective_release_time(
                {
                    "published_at": "2026-12-25T00:00:00Z",
                    "assets": [{"created_at": "2026-12-26T12:00:00Z"}],
                }
            ),
            "2026-12-26T12:00:00Z",
        )
        # Manual notes edit on release with assets must not advance release timestamp
        self.assertEqual(
            core.effective_release_time(
                {
                    "published_at": "2026-12-25T23:52:39Z",
                    "updated_at": "2026-12-30T10:00:00Z",
                    "assets": [{"updated_at": "2026-12-27T00:51:30Z"}],
                }
            ),
            "2026-12-27T00:51:30Z",
        )
        # No assets: falls back to max(updated_at, published_at, created_at)
        self.assertEqual(
            core.effective_release_time(
                {
                    "created_at": "2026-12-24T00:00:00Z",
                    "published_at": "2026-12-25T00:00:00Z",
                    "updated_at": "2026-12-27T08:00:00Z",
                    "assets": [],
                }
            ),
            "2026-12-27T08:00:00Z",
        )
        # Empty / invalid / None inputs
        self.assertEqual(core.effective_release_time(None), "")
        self.assertEqual(core.effective_release_time({}), "")
        self.assertEqual(
            core.effective_release_time({"published_at": "not-a-date", "assets": [{"updated_at": "bad"}]}),
            "",
        )

    def test_is_stable_release_and_pick_latest_stable(self):
        self.assertTrue(
            core.is_stable_release({"tag_name": "latest", "name": "OpenCELST v0.0.1", "prerelease": False, "draft": False})
        )
        self.assertTrue(
            core.is_stable_release({"tag_name": "v1.1.2", "name": "OpenCELST v1.1.2", "prerelease": False, "draft": False})
        )
        for bad in (
            None,
            {"tag_name": "preview", "name": "OpenCELST Preview", "prerelease": True, "draft": False},
            {"tag_name": "preview", "name": "OpenCELST v1.1.2", "prerelease": False, "draft": False},
            {"tag_name": "1.1.2-alpha", "name": "OpenCELST v1.1.2-alpha", "prerelease": True, "draft": False},
            {"tag_name": "v1.1.2-alpha", "name": "OpenCELST v1.1.2-alpha", "prerelease": False, "draft": False},
            {"tag_name": "v1.1.2-beta.1", "name": "OpenCELST v1.1.2-beta.1", "prerelease": False, "draft": False},
            {"tag_name": "v1.1.2", "name": "OpenCELST v1.1.2", "prerelease": False, "draft": True},
            {"tag_name": "v1.1.2", "name": "OpenCELST 预览版", "prerelease": False, "draft": False},
        ):
            self.assertFalse(core.is_stable_release(bad), f"expected unstable: {bad!r}")

        picked = core.pick_latest_stable_release([
            {"tag_name": "preview", "name": "OpenCELST v1.1.2-alpha 预览版", "prerelease": True, "draft": False, "assets": [{"name": "app-arm64-v8a-release.apk"}]},
            {"tag_name": "v1.1.2-alpha", "name": "OpenCELST v1.1.2-alpha", "prerelease": False, "draft": False, "assets": [{"name": "app-arm64-v8a-release.apk"}]},
            {"tag_name": "v1.1.2", "name": "OpenCELST v1.1.2", "prerelease": False, "draft": True, "assets": [{"name": "app-arm64-v8a-release.apk"}]},
            {"tag_name": "v1.1.1", "name": "OpenCELST v1.1.1", "prerelease": False, "draft": False, "assets": []},
            {"tag_name": "latest", "name": "OpenCELST v0.0.1", "prerelease": False, "draft": False, "assets": [{"name": "app-arm64-v8a-release.apk"}]},
        ])
        self.assertIsNotNone(picked)
        self.assertEqual(picked["tag_name"], "latest")
        self.assertIsNone(core.pick_latest_stable_release([{"tag_name": "preview", "prerelease": True}]))

    def test_spark_prompt_and_parse(self):
        items = [
            {"sha": "a" * 40, "category": "fix", "scopes": ["eval"], "raw": "remove null op"},
            {"sha": "b" * 40, "category": "feature", "scopes": [], "raw": "add rotation"},
            {"sha": "c" * 40, "category": "feature", "scopes": [], "raw": "x"},
            {"sha": "d" * 40, "category": "feature", "scopes": [], "raw": "y"},
        ]
        prompt = core.build_spark_rewrite_prompt(items)
        self.assertIn("id=" + "a" * 12, prompt)
        raw = "```json\n" + json.dumps(
            {
                "a" * 12: "修复评分偶尔出错的问题",
                "id=" + "b" * 12: "新增 Gemini 轮换",  # 供应商名 → 丢弃
                "c" * 12: "see https://x.y 新增",  # URL → 丢弃
                "d" * 12: "English only",  # 无中文 → 丢弃
                "e" * 12: "未知",
            },
            ensure_ascii=False,
        ) + "\n```"
        got = core.parse_spark_rewrite(raw, items)
        self.assertEqual(got, {"a" * 40: "修复评分偶尔出错的问题"})
        self.assertEqual(core.parse_spark_rewrite("not json", items), {})


class FeedbackTests(unittest.TestCase):
    def _payload(self, **kw):
        p = {"category": "bug", "title": "没有声音的问题", "body": "Part B 第三问播放时没有声音。", "elapsed_ms": 9000}
        p.update(kw)
        return p

    def test_validate_ok(self):
        clean = core.validate_feedback(self._payload(contact="qq 123456", nickname="小明"))
        self.assertEqual(clean["category"], "bug")
        self.assertEqual(clean["contact"], "qq 123456")

    def test_validate_errors(self):
        for kw in ({"category": "x"}, {"title": "ab"}, {"body": "short"}, {"body": "x" * 5001}):
            with self.assertRaises(core.FeedbackError):
                core.validate_feedback(self._payload(**kw))
        with self.assertRaises(core.FeedbackError):
            core.validate_feedback("nope")  # type: ignore[arg-type]

    def test_bot_detection(self):
        self.assertTrue(core.is_probably_bot(self._payload(website="http://spam")))
        self.assertTrue(core.is_probably_bot(self._payload(elapsed_ms=500)))
        self.assertTrue(core.is_probably_bot(self._payload(elapsed_ms="bad")))
        self.assertFalse(core.is_probably_bot(self._payload()))

    def test_ticket_and_key(self):
        t = core.new_ticket_id()
        self.assertRegex(t, core.TICKET_RE)
        k = core.new_access_key()
        h = core.hash_access_key(k, "pep")
        self.assertTrue(core.verify_access_key(k, h, "pep"))
        self.assertFalse(core.verify_access_key(k, h, "other"))
        self.assertFalse(core.verify_access_key("", h, "pep"))
        self.assertFalse(core.verify_access_key(k, "", "pep"))
        self.assertIsNone(core.TICKET_RE.match("OC-../../etc"))

    def test_issue_body_never_contains_contact(self):
        rec = core.validate_feedback(self._payload(contact="secret@mail.com", body="@octocat 见 #12 <script>x</script>"))
        rec["ticket"] = "OC-ABCDEFGH"
        body = core.format_issue_body(rec)
        self.assertNotIn("secret@mail.com", body)
        self.assertIn("提交者留了联系方式", body)
        self.assertNotIn("@octocat", body)
        self.assertNotIn("<script>", body)
        self.assertNotIn(" #12", body.replace("#\u200b12", ""))
        self.assertTrue(core.format_issue_title(rec).startswith("[Bug] "))

    def test_thread_view_filters_to_maintainer_and_own_replies(self):
        rec = core.validate_feedback(self._payload())
        rec.update(ticket="OC-ABCDEFGH", created_at="2026-12-26T01:00:00Z", local_replies=[])
        comments = [
            {
                "body": core.format_user_reply(rec, "补充 @someone"),
                "user": {"type": "Bot"},
                "author_association": "NONE",
                "created_at": "2026-12-26T02:00:00Z",
            },
            {
                "body": "收到，已修复",
                "body_text": "收到，已修复",
                "user": {"type": "User"},
                "author_association": "OWNER",
                "created_at": "2026-12-26T03:00:00Z",
            },
            {"body": "路人评论", "user": {"type": "User"}, "author_association": "NONE", "created_at": "2026-12-26T04:00:00Z"},
        ]
        view = core.thread_view(rec, {"state": "open"}, comments)
        self.assertEqual([m["role"] for m in view["messages"]], ["user", "user", "maintainer"])
        self.assertEqual(view["messages"][1]["text"], "补充 @someone")
        self.assertEqual(view["status"], "replied")
        self.assertNotIn("contact", json.dumps(view, ensure_ascii=False))
        self.assertEqual(core.thread_view(rec, {"state": "closed", "state_reason": "completed"}, [])["status"], "resolved")
        self.assertEqual(core.thread_view(rec, {"state": "closed", "state_reason": "not_planned"}, [])["status"], "not_planned")
        self.assertEqual(core.thread_view(rec, None, None)["status"], "received")

    def test_thread_view_local_only_reply_not_marked_pending(self):
        rec = core.validate_feedback(self._payload())
        rec.update(
            ticket="OC-ABCDEFGH",
            created_at="2026-12-26T01:00:00Z",
            local_replies=[{"text": "补充说明", "at": "2026-12-26T02:00:00Z"}],
        )
        rec["sync"] = "local_only"
        view_local = core.thread_view(rec, None, None)
        self.assertFalse(view_local["messages"][1]["pending"])
        rec["sync"] = "pending"
        view_pending = core.thread_view(rec, None, None)
        self.assertTrue(view_pending["messages"][1]["pending"])

    def test_thread_view_replied_without_issue_metadata(self):
        rec = core.validate_feedback(self._payload())
        rec.update(ticket="OC-ABCDEFGH", created_at="2026-12-26T01:00:00Z", local_replies=[])
        user_comment = {
            "body": core.format_user_reply(rec, "补充一点"),
            "user": {"type": "Bot"},
            "author_association": "NONE",
            "created_at": "2026-12-26T02:00:00Z",
        }
        dev_comment = {
            "body": "已收到并回复",
            "body_text": "已收到并回复",
            "user": {"type": "User"},
            "author_association": "OWNER",
            "created_at": "2026-12-26T03:00:00Z",
        }
        self.assertEqual(core.thread_view(rec, None, [user_comment])["status"], "received")
        self.assertEqual(core.thread_view(rec, {"state": "open"}, [user_comment])["status"], "open")
        self.assertEqual(core.thread_view(rec, None, [dev_comment])["status"], "replied")
        self.assertEqual(
            core.thread_view(rec, {"state": "closed", "state_reason": "completed"}, [dev_comment])["status"],
            "resolved",
        )
        self.assertEqual(
            core.thread_view(rec, {"state": "closed", "state_reason": "not_planned"}, [dev_comment])["status"],
            "not_planned",
        )

    def test_thread_view_user_followup_reverts_replied_to_open(self):
        rec = core.validate_feedback(self._payload())
        rec.update(ticket="OC-FOLLOWUP", created_at="2026-12-26T01:00:00Z", local_replies=[])
        dev1 = {
            "body": "首次回复",
            "body_text": "首次回复",
            "user": {"type": "User"},
            "author_association": "OWNER",
            "created_at": "2026-12-26T02:00:00Z",
        }
        user_followup = {
            "body": core.format_user_reply(rec, "追问一个细节"),
            "user": {"type": "Bot"},
            "author_association": "NONE",
            "created_at": "2026-12-26T03:00:00Z",
        }
        dev2 = {
            "body": "二次回复",
            "body_text": "二次回复",
            "user": {"type": "User"},
            "author_association": "OWNER",
            "created_at": "2026-12-26T04:00:00Z",
        }
        self.assertEqual(core.thread_view(rec, {"state": "open"}, [dev1])["status"], "replied")
        self.assertEqual(core.thread_view(rec, {"state": "open"}, [dev1, user_followup])["status"], "open")
        self.assertEqual(
            core.thread_view(rec, {"state": "open"}, [dev1, user_followup, dev2])["status"],
            "replied",
        )

    def test_extract_ticket_ids_and_find_matching_issue(self):
        self.assertEqual(
            core.extract_ticket_ids("测试功能 (OC-R8BAQV9R) 与 OC-R8BAQV9R 和 XOC-R8BAQV9R / OC-R8BAQV9RX"),
            ["OC-R8BAQV9R"],
        )
        issues = [
            {"number": 9, "title": "PR mentioning OC-R8BAQV9R", "body": "", "pull_request": {}},
            {"number": 2, "title": "Other OC-ABCDEFGH", "body": "unrelated"},
            {"number": 1, "title": "测试功能 (OC-R8BAQV9R)", "body": "Muse，是我，我在测试反馈功能"},
        ]
        self.assertEqual(core.find_matching_issue_number(issues, "OC-R8BAQV9R"), 1)
        self.assertIsNone(core.find_matching_issue_number(issues, "OC-ZZZZZZZZ"))
        self.assertIsNone(core.find_matching_issue_number(issues, "bad-id"))

    def test_compact_github_snapshot_keeps_only_safe_fields(self):
        snap = core.compact_github_snapshot(
            {"number": 1, "state": "open", "state_reason": None, "user": {"email": "nope@example.com"}},
            [
                {
                    "id": 10,
                    "body": "收到，已修复",
                    "body_text": "收到，已修复",
                    "user": {"type": "User", "login": "owner", "avatar_url": "https://example.com"},
                    "author_association": "OWNER",
                    "created_at": "2026-12-27T08:40:53Z",
                }
            ],
            "2026-12-27T09:00:00Z",
        )
        self.assertIsNotNone(snap)
        self.assertEqual(snap["issue"], {"number": 1, "state": "open", "state_reason": None})
        self.assertEqual(snap["comments"][0]["user"], {"type": "User"})
        self.assertNotIn("email", json.dumps(snap))
        self.assertNotIn("avatar_url", json.dumps(snap))
        self.assertIsNone(core.compact_github_snapshot(None, [], "2026-12-27T09:00:00Z"))


class CommunityContractTests(unittest.TestCase):
    def test_community_router_privacy_and_spark_only_contracts(self):
        comm_path = ROOT_DIR / "server" / "community.py"
        src = comm_path.read_text(encoding="utf-8")
        tree = ast.parse(src, filename=str(comm_path))

        get_routes: set[str] = set()
        post_routes: set[str] = set()
        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                for dec in node.decorator_list:
                    if (
                        isinstance(dec, ast.Call)
                        and isinstance(dec.func, ast.Attribute)
                        and isinstance(dec.func.value, ast.Name)
                        and dec.func.value.id == "router"
                        and dec.args
                        and isinstance(dec.args[0], ast.Constant)
                        and isinstance(dec.args[0].value, str)
                    ):
                        if dec.func.attr == "get":
                            get_routes.add(dec.args[0].value)
                        elif dec.func.attr == "post":
                            post_routes.add(dec.args[0].value)

        self.assertEqual(get_routes, {"/changelog", "/config", "/feedback", "/feedback/export", "/feedback/{ticket}", "/release", "/release/download/{tag}/{filename}"})
        self.assertNotIn("/issues", get_routes)
        self.assertEqual(post_routes, {"/feedback", "/feedback/{ticket}/reply", "/webhook"})
        self.assertIn("require_current_user", src)

        self.assertIn("resolve_spark_provider", src)
        self.assertIn("call_openai_compat", src)
        self.assertNotIn("call_gemini", src)
        self.assertNotIn("generate_with_failover", src)
        self.assertIn("core.effective_release_time", src)
        self.assertNotIn('.get("published_at")', src)
        self.assertIn("_record_path(t).unlink", src)
        self.assertNotIn("_feedback_path(", src)

    def test_app_mounts_community_router(self):
        app_src = (ROOT_DIR / "server" / "app.py").read_text(encoding="utf-8")
        self.assertIn("from server import community", app_src)
        self.assertIn("app.include_router(community.router)", app_src)

    def test_env_example_keeps_community_secrets_empty(self):
        env_src = (ROOT_DIR / "server" / ".env.example").read_text(encoding="utf-8")
        for key in (
            "GH_TOKEN",
            "GH_APP_PRIVATE_KEY_B64",
            "FEEDBACK_KEY_PEPPER",
            "TURNSTILE_SECRET",
            "GH_WEBHOOK_SECRET",
        ):
            m = re.search(rf"^{key}=(.*)$", env_src, flags=re.MULTILINE)
            self.assertIsNotNone(m, f"Missing {key} in server/.env.example")
            self.assertEqual(m.group(1).strip(), "", f"{key} must be empty in server/.env.example")


class UtilTests(unittest.TestCase):
    def test_limiter(self):
        lim = core.SlidingWindowLimiter(2, 10)
        self.assertTrue(lim.hit("a", 0))
        self.assertTrue(lim.hit("a", 1))
        self.assertFalse(lim.hit("a", 2))
        self.assertTrue(lim.hit("b", 2))
        self.assertTrue(lim.hit("a", 10.5))

    def test_signature(self):
        import hashlib
        import hmac

        body = b'{"x":1}'
        sig = "sha256=" + hmac.new(b"s3", body, hashlib.sha256).hexdigest()
        self.assertTrue(core.verify_github_signature("s3", body, sig))
        self.assertFalse(core.verify_github_signature("", body, sig))
        self.assertFalse(core.verify_github_signature("s3", body, "sha256=00"))

    def test_user_agent(self):
        ua = "Mozilla/5.0 (Linux; Android 15; Pixel) AppleWebKit/537.36 Chrome/131.0 Mobile Safari/537.36"
        self.assertEqual(core.summarize_user_agent(ua), "Android 15 · Chrome 131")
        self.assertEqual(core.summarize_user_agent(""), "")
        # Chrome UA 精简：Android 版本冻结为 10，必须以 Client Hints 为准
        reduced = "Mozilla/5.0 (Linux; Android 10; K) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/159.0.0.0 Mobile Safari/537.36"
        self.assertEqual(core.summarize_user_agent(reduced), "Android 10+ · Chrome 159")
        hints = {"sec-ch-ua-platform": '"Android"', "sec-ch-ua-platform-version": '"17.0.0"', "sec-ch-ua-model": '"Pixel 11"'}
        self.assertEqual(core.summarize_user_agent(reduced, hints), "Android 17 (Pixel 11) · Chrome 159")
        win = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/159.0.0.0 Safari/537.36"
        self.assertEqual(core.summarize_user_agent(win), "Windows · Chrome 159")
        self.assertEqual(core.summarize_user_agent(win, {"sec-ch-ua-platform-version": '"15.0.0"'}), "Windows 11 · Chrome 159")
        self.assertEqual(core.summarize_user_agent(win, {"sec-ch-ua-platform-version": '"10.0.0"'}), "Windows 10 · Chrome 159")
        self.assertNotEqual(core.hash_ip("1.1.1.1", "a"), core.hash_ip("1.1.1.1", "b"))


class ReleaseSummaryTests(unittest.TestCase):
    def test_extract_version_and_build_number(self):
        rel = {
            "tag_name": "latest",
            "name": "OpenCELST v1.2.3 全平台原生客户端",
            "body": "Notes (Build #42)\n\n<!-- opencelst-build-number:57 -->",
        }
        self.assertEqual(core.extract_release_version(rel), "1.2.3")
        self.assertEqual(core.extract_release_build_number(rel), 57)

        fallback_rel = {
            "tag_name": "v0.0.2-alpha",
            "name": "Preview build",
            "body": "Preview Build #18 released",
        }
        self.assertEqual(core.extract_release_version(fallback_rel), "0.0.2-alpha")
        self.assertEqual(core.extract_release_build_number(fallback_rel), 18)

        empty_rel = {"tag_name": "latest", "name": "No version", "body": ""}
        self.assertEqual(core.extract_release_version(empty_rel), "")
        self.assertEqual(core.extract_release_build_number(empty_rel), 0)

    def test_is_preview_release_ignores_media_only_prerelease(self):
        media_rel = {
            "tag_name": "media-2016-2026",
            "name": "OpenCELST Media Pack",
            "draft": False,
            "prerelease": True,
            "assets": [{"name": "media-2016-2026.zip"}],
        }
        preview_rel = {
            "tag_name": "preview",
            "name": "OpenCELST v0.0.2-alpha 预览版",
            "draft": False,
            "prerelease": True,
            "assets": [{"name": "app-arm64-v8a-release.apk"}],
        }
        draft_preview = {
            "tag_name": "preview",
            "name": "OpenCELST v0.0.3-alpha 预览版",
            "draft": True,
            "prerelease": True,
            "assets": [{"name": "app-arm64-v8a-release.apk"}],
        }
        stable_rel = {
            "tag_name": "latest",
            "name": "OpenCELST v0.0.1",
            "draft": False,
            "prerelease": False,
            "assets": [{"name": "app-arm64-v8a-release.apk"}],
        }
        self.assertFalse(core.is_preview_release(media_rel))
        self.assertFalse(core.is_preview_release(draft_preview))
        self.assertFalse(core.is_preview_release(stable_rel))
        self.assertTrue(core.is_preview_release(preview_rel))
        picked = core.pick_latest_preview_release([media_rel, draft_preview, stable_rel, preview_rel])
        self.assertIs(picked, preview_rel)
        self.assertIsNone(core.pick_latest_preview_release([media_rel, stable_rel]))

    def test_pick_platform_download_urls_and_summarize_release(self):
        sha_arm64 = "a" * 64
        sha_v7a = "b" * 64
        sha_exe = "c" * 64
        rel = {
            "tag_name": "latest",
            "name": "OpenCELST v1.0.0",
            "html_url": "https://github.com/Yuan0-o/OpenCELST/releases/tag/latest",
            "published_at": "2026-12-27T01:00:00Z",
            "body": "<!-- opencelst-build-number:99 -->",
            "assets": [
                {
                    "name": "app-armeabi-v7a-release.apk",
                    "browser_download_url": "https://example.com/v7a.apk",
                    "updated_at": "2026-12-27T02:00:00Z",
                    "size": 28000000,
                    "digest": f"sha256:{sha_v7a}",
                },
                {
                    "name": "app-arm64-v8a-release.apk",
                    "browser_download_url": "https://example.com/arm64.apk",
                    "updated_at": "2026-12-27T02:00:00Z",
                    "size": 29000000,
                    "digest": f"sha256:{sha_arm64}",
                },
                {
                    "name": "OpenCELST-iOS-unsigned.ipa",
                    "browser_download_url": "https://example.com/app.ipa",
                    "size": 27000000,
                },
                {
                    "name": "OpenCELST-Setup-x64.exe",
                    "browser_download_url": "https://example.com/setup.exe",
                    "size": 36000000,
                    "digest": f"sha256:{sha_exe}",
                },
                {
                    "name": "OpenCELST-MacOS-Universal.dmg",
                    "browser_download_url": "https://example.com/app.dmg",
                    "size": 42000000,
                },
                {
                    "name": "OpenCELST-x86_64.AppImage",
                    "browser_download_url": "https://example.com/app.AppImage",
                    "size": 105000000,
                },
                {
                    "name": "insecure.exe",
                    "browser_download_url": "http://example.com/bad.exe",
                },
            ],
        }
        urls = core.pick_platform_download_urls(rel)
        self.assertEqual(
            urls,
            {
                "android": "https://example.com/arm64.apk",
                "ios": "https://example.com/app.ipa",
                "windows": "https://example.com/setup.exe",
                "macos": "https://example.com/app.dmg",
                "linux": "https://example.com/app.AppImage",
            },
        )
        summary = core.summarize_release(rel, channel="stable")
        self.assertEqual(summary["channel"], "stable")
        self.assertEqual(summary["version"], "1.0.0")
        self.assertEqual(summary["build_number"], 99)
        self.assertEqual(summary["build_id"], "R20261227020000")
        self.assertEqual(summary["tag_name"], "latest")
        self.assertEqual(summary["published_at"], "2026-12-27T02:00:00Z")
        self.assertEqual(summary["download_page_url"], "https://opencelst.cv/download")
        self.assertEqual(summary["changelog_url"], "https://opencelst.cv/changelog")
        self.assertEqual(
            summary["assets"]["android"],
            "https://api.opencelst.cv/api/community/release/download/latest/app-arm64-v8a-release.apk",
        )
        self.assertEqual(summary["fallback_assets"]["android"], "https://example.com/arm64.apk")
        self.assertEqual(
            summary["android_abis"],
            {
                "armeabi-v7a": "https://api.opencelst.cv/api/community/release/download/latest/app-armeabi-v7a-release.apk",
                "arm64-v8a": "https://api.opencelst.cv/api/community/release/download/latest/app-arm64-v8a-release.apk",
            },
        )
        self.assertEqual(
            summary["fallback_android_abis"],
            {
                "armeabi-v7a": "https://example.com/v7a.apk",
                "arm64-v8a": "https://example.com/arm64.apk",
            },
        )
        self.assertEqual(summary["asset_sizes"]["android"], 29000000)
        self.assertEqual(summary["asset_sizes"]["android_armeabi-v7a"], 28000000)
        self.assertEqual(summary["asset_sizes"]["windows"], 36000000)
        self.assertEqual(summary["asset_sha256"]["android"], sha_arm64)
        self.assertEqual(summary["asset_sha256"]["android_armeabi-v7a"], sha_v7a)
        self.assertEqual(summary["asset_sha256"]["windows"], sha_exe)
        self.assertEqual(summary["asset_names"]["android"], "app-arm64-v8a-release.apk")
        self.assertEqual(summary["asset_names"]["windows"], "OpenCELST-Setup-x64.exe")

        generic_preview = {
            "tag_name": "preview",
            "name": "OpenCELST Preview 预览版（测试通道）",
            "body": "唯一测试预览版发布通道。\n<!-- opencelst-app-version:1.2.3-alpha -->\n<!-- opencelst-build-id:P20261229120000 -->",
        }
        self.assertEqual(core.extract_release_version(generic_preview), "1.2.3-alpha")

    def test_build_id_parsing_comparison_and_track_isolation(self):
        self.assertEqual(core.parse_build_id("P20261229051234"), ("P", "20261229051234"))
        self.assertEqual(core.parse_build_id("R202612290512"), ("R", "202612290512"))
        self.assertIsNone(core.parse_build_id("X20261229051234"))
        self.assertIsNone(core.parse_build_id("P20261229"))

        self.assertGreater(core.compare_build_ids("P20261229120000", "P20261229090000"), 0)
        self.assertLess(core.compare_build_ids("P20261229090000", "R20261229120000"), 0)
        self.assertGreater(core.compare_build_ids("R20261229120000", "P202612291200"), 0)
        self.assertGreater(core.compare_build_ids("R202612291200", "P20261229115959"), 0)
        self.assertEqual(core.compare_build_ids("nope", "bad"), 0)
        self.assertGreater(core.compare_build_ids("P20261229120000", "nope"), 0)

        self.assertTrue(core.is_newer_build_id("P20261229120000", "R20261229110000"))
        self.assertFalse(core.is_newer_build_id("P20261229100000", "R20261229110000"))
        self.assertFalse(core.is_newer_build_id("bad", "R20261229110000"))

        self.assertEqual(
            core.extract_release_build_id(
                {"body": "notes\n<!-- opencelst-build-id:P20261229051234 -->"},
                channel="preview",
            ),
            "P20261229051234",
        )
        self.assertEqual(
            core.extract_release_build_id(
                {"body": "- Build-ID: R20261229080000"},
                channel="stable",
            ),
            "R20261229080000",
        )
        self.assertEqual(
            core.extract_release_build_id(
                {"published_at": "2026-12-29T05:12:34Z"},
                channel="alpha",
            ),
            "P20261229051234",
        )

        # Explicit Build-ID enforces track isolation
        asset = [{"name": "OpenCELST-Setup-x64.exe", "browser_download_url": "https://dl.test/s.exe"}]
        alpha_in_disguise = {
            "tag_name": "v1.0.0",
            "name": "OpenCELST v1.0.0",
            "prerelease": False,
            "draft": False,
            "body": "<!-- opencelst-build-id:P20261229090000 -->",
            "assets": asset,
        }
        stable_in_disguise = {
            "tag_name": "preview",
            "name": "OpenCELST v1.0.0",
            "prerelease": True,
            "draft": False,
            "body": "<!-- opencelst-build-id:R20261229090000 -->",
            "assets": asset,
        }
        self.assertFalse(core.is_stable_release(alpha_in_disguise))
        self.assertTrue(core.is_preview_release(alpha_in_disguise))
        self.assertFalse(core.is_preview_release(stable_in_disguise))

        older_preview = {
            "tag_name": "preview-old",
            "name": "OpenCELST v1.0.0-alpha",
            "prerelease": True,
            "draft": False,
            "body": "<!-- opencelst-build-id:P20261229080000 -->",
            "assets": asset,
        }
        newer_preview = {
            "tag_name": "preview-new",
            "name": "OpenCELST v1.0.0-alpha",
            "prerelease": True,
            "draft": False,
            "body": "<!-- opencelst-build-id:P20261229150000 -->",
            "assets": asset,
        }
        self.assertIs(core.pick_latest_preview_release([older_preview, newer_preview]), newer_preview)
        self.assertIs(core.pick_latest_preview_release([newer_preview, older_preview]), newer_preview)


    def test_release_mirror_url_and_summarize_release(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            local_root = Path(td)
            tag_dir = local_root / "preview"
            tag_dir.mkdir(parents=True)
            local_apk = tag_dir / "app-arm64-v8a-release.apk"
            local_apk.write_bytes(b"apk-data")

            # Priority 1: R2 public base URL
            self.assertEqual(
                core.build_release_mirror_url(
                    "preview",
                    "app-arm64-v8a-release.apk",
                    mirror_base_url="https://dl.opencelst.cv/",
                    local_mirror_root=local_root,
                ),
                "https://dl.opencelst.cv/releases/preview/app-arm64-v8a-release.apk",
            )
            # Priority 2: Local VPS mirror file served directly by Nginx /releases/
            self.assertEqual(
                core.build_release_mirror_url(
                    "preview",
                    "app-arm64-v8a-release.apk",
                    mirror_base_url="",
                    local_mirror_root=local_root,
                ),
                "https://api.opencelst.cv/releases/preview/app-arm64-v8a-release.apk",
            )
            # Priority 3: On-demand API mirror endpoint
            self.assertEqual(
                core.build_release_mirror_url(
                    "preview",
                    "OpenCELST-MacOS-Universal.dmg",
                    mirror_base_url="",
                    local_mirror_root=local_root,
                ),
                "https://api.opencelst.cv/api/community/release/download/preview/OpenCELST-MacOS-Universal.dmg",
            )

            rel = {
                "tag_name": "preview",
                "name": "OpenCELST Preview",
                "html_url": "https://github.com/Yuan0-o/OpenCELST/releases/tag/preview",
                "published_at": "2026-12-29T10:00:00Z",
                "body": "<!-- opencelst-app-version:0.0.1-alpha -->\n<!-- opencelst-build-number:250 -->\n<!-- opencelst-build-id:P20261229100000 -->",
                "assets": [
                    {
                        "name": "app-arm64-v8a-release.apk",
                        "size": 8,
                        "digest": "sha256:" + ("a" * 64),
                        "browser_download_url": "https://github.com/Yuan0-o/OpenCELST/releases/download/preview/app-arm64-v8a-release.apk",
                    },
                    {
                        "name": "OpenCELST-MacOS-Universal.dmg",
                        "size": 20,
                        "digest": "sha256:" + ("b" * 64),
                        "browser_download_url": "https://github.com/Yuan0-o/OpenCELST/releases/download/preview/OpenCELST-MacOS-Universal.dmg",
                    },
                ],
            }
            summary = core.summarize_release(rel, channel="preview", local_mirror_root=local_root)
            self.assertTrue(summary["mirror_enabled"])
            self.assertEqual(
                summary["assets"]["android"],
                "https://api.opencelst.cv/releases/preview/app-arm64-v8a-release.apk",
            )
            self.assertEqual(
                summary["assets"]["macos"],
                "https://api.opencelst.cv/api/community/release/download/preview/OpenCELST-MacOS-Universal.dmg",
            )
            self.assertIn("github.com/", summary["fallback_assets"]["android"])
            self.assertIn("github.com/", summary["fallback_assets"]["macos"])
            self.assertEqual(len(summary["assets_list"]), 2)
            self.assertEqual(
                summary["assets_list"][0]["fallback_download_url"],
                "https://github.com/Yuan0-o/OpenCELST/releases/download/preview/app-arm64-v8a-release.apk",
            )

    def test_windows_portable_does_not_hijack_installer_asset(self) -> None:
        rel = {
            "tag_name": "v1.0.1",
            "name": "OpenCELST v1.0.1",
            "html_url": "https://github.com/Yuan0-o/OpenCELST/releases/tag/v1.0.1",
            "published_at": "2027-01-02T05:00:00Z",
            "body": "<!-- opencelst-app-version:1.0.1 -->\n<!-- opencelst-build-number:420 -->\n<!-- opencelst-build-id:R20270102050000 -->",
            "assets": [
                {
                    "name": "OpenCELST-Portable-x64.exe",
                    "size": 100,
                    "digest": "sha256:" + ("c" * 64),
                    "browser_download_url": "https://github.com/Yuan0-o/OpenCELST/releases/download/v1.0.1/OpenCELST-Portable-x64.exe",
                },
                {
                    "name": "OpenCELST-Setup-x64.exe",
                    "size": 200,
                    "digest": "sha256:" + ("d" * 64),
                    "browser_download_url": "https://github.com/Yuan0-o/OpenCELST/releases/download/v1.0.1/OpenCELST-Setup-x64.exe",
                },
            ],
        }
        summary = core.summarize_release(
            rel,
            channel="stable",
            mirror_base_url="https://download.opencelst.cv",
        )
        self.assertEqual(
            summary["assets"]["windows"],
            "https://download.opencelst.cv/releases/v1.0.1/OpenCELST-Setup-x64.exe",
        )
        self.assertEqual(
            summary["assets"]["windows_portable"],
            "https://download.opencelst.cv/releases/v1.0.1/OpenCELST-Portable-x64.exe",
        )
        self.assertEqual(summary["asset_names"]["windows"], "OpenCELST-Setup-x64.exe")
        self.assertEqual(summary["asset_names"]["windows_portable"], "OpenCELST-Portable-x64.exe")
        self.assertEqual(summary["asset_sizes"]["windows"], 200)
        self.assertEqual(summary["asset_sizes"]["windows_portable"], 100)
        self.assertEqual(len(summary["assets_list"]), 2)
        self.assertEqual(
            {a["name"] for a in summary["assets_list"]},
            {"OpenCELST-Portable-x64.exe", "OpenCELST-Setup-x64.exe"},
        )


    def test_thread_view_includes_and_deduplicates_admin_replies(self) -> None:
        rec = {
            "ticket": "OC-TEST123",
            "category": "bug",
            "title": "测试工单",
            "body": "复现步骤",
            "created_at": "2026-12-31T01:00:00Z",
            "sync": "local_only",
            "admin_replies": [
                {"text": "已定位问题，正在修复", "at": "2026-12-31T02:00:00Z", "author": "维护者"},
                {"text": "已同步到 GitHub 的回复", "at": "2026-12-31T03:00:00Z", "author": "维护者"},
            ],
        }
        comments = [
            {
                "body": "已同步到 GitHub 的回复",
                "author_association": "OWNER",
                "created_at": "2026-12-31T03:00:05Z",
                "user": {"type": "User"},
            }
        ]
        view = core.thread_view(rec, {"state": "open"}, comments)
        self.assertEqual(view["status"], "replied")
        maintainer_msgs = [m for m in view["messages"] if m["role"] == "maintainer"]
        self.assertEqual(len(maintainer_msgs), 2)
        self.assertEqual(maintainer_msgs[0]["text"], "已定位问题，正在修复")
        self.assertEqual(maintainer_msgs[1]["text"], "已同步到 GitHub 的回复")


if __name__ == "__main__":
    unittest.main()
