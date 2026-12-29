#!/usr/bin/env python3
"""Unit tests for auth.get_current_user, AI assistant endpoints, and SSRF protection."""
from __future__ import annotations

import asyncio
import importlib.util
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

_ROOT = Path(__file__).resolve().parent.parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from server import auth_core as ac
from server import llm_failover

_HAS_FASTAPI = (
    importlib.util.find_spec("fastapi") is not None
    and importlib.util.find_spec("httpx") is not None
)


class _FakeRequest:
    def __init__(self, payload: dict | None = None, headers: dict | None = None):
        self._payload = payload if payload is not None else {}
        self.headers = headers or {}
        self.cookies: dict[str, str] = {}
        self.url = type("U", (), {"scheme": "https"})()

    async def json(self):
        return self._payload


class AssistantAndAuthAliasTests(unittest.TestCase):
    def setUp(self) -> None:
        self._td = tempfile.TemporaryDirectory()
        self.db_path = Path(self._td.name) / "accounts.db"
        self.store = ac.AccountStore(self.db_path, secret="test-secret-round239")
        user = self.store.register_user(username="AgentTester", password="password123")
        tok = str(self.store.create_session(str(user["user_id"]))[0])
        self.headers = {"authorization": f"Bearer {tok}"}
        self.user_id = str(user["user_id"])
        if _HAS_FASTAPI:
            from server import auth as server_auth

            server_auth.reset_store_for_tests(self.store)
            server_auth.reset_security_state_for_tests()

    def tearDown(self) -> None:
        if _HAS_FASTAPI:
            from server import auth as server_auth

            server_auth.reset_store_for_tests(None)
        self._td.cleanup()

    def test_auth_get_current_user_exists_in_source(self) -> None:
        src = (_ROOT / "server" / "auth.py").read_text(encoding="utf-8")
        self.assertIn("def get_current_user(request: Request)", src)
        if _HAS_FASTAPI:
            from server import auth as server_auth

            req = _FakeRequest(headers=self.headers)
            user = server_auth.get_current_user(req)  # type: ignore[arg-type]
            self.assertIsNotNone(user)
            assert user is not None
            self.assertEqual(str(user["user_id"]), self.user_id)
            anon = server_auth.get_current_user(_FakeRequest(headers={}))  # type: ignore[arg-type]
            self.assertIsNone(anon)

    def test_call_spark_ws_and_openai_compat_support_multi_turn_messages(self) -> None:
        spec = llm_failover.ProviderSpec(
            name="spark_ws:lite",
            display="spark_ws (lite)",
            kind="spark_ws",
            api_key="k",
            api_secret="s",
            app_id="a",
            model="lite",
            base_url="wss://spark-api.xf-yun.com/v1.1/chat",
        )
        captured: dict = {}

        class _FakeWS:
            async def __aenter__(self):
                return self

            async def __aexit__(self, *args):
                return None

            async def send(self, data: str):
                captured["payload"] = json.loads(data)

            def __aiter__(self):
                self._sent = False
                return self

            async def __anext__(self):
                if self._sent:
                    raise StopAsyncIteration
                self._sent = True
                return json.dumps({
                    "header": {"code": 0, "status": 2},
                    "payload": {"choices": {"status": 2, "text": [{"content": "你好！"}]}},
                })

        fake_websockets = type("WS", (), {"connect": staticmethod(lambda *a, **k: _FakeWS())})
        with mock.patch.dict(sys.modules, {"websockets": fake_websockets}):
            reply = asyncio.run(
                llm_failover.call_spark_ws(
                    spec,
                    prompt_text="第二句",
                    system_text="你是温和的助学老师",
                    messages=[
                        {"role": "user", "content": "你好"},
                        {"role": "assistant", "content": "你好呀"},
                        {"role": "user", "content": "第二句"},
                    ],
                )
            )
        self.assertEqual(reply, "你好！")
        text_msgs = captured["payload"]["payload"]["message"]["text"]
        self.assertEqual(len(text_msgs), 3)
        self.assertIn("你是温和的助学老师", text_msgs[0]["content"])
        self.assertEqual(text_msgs[1]["role"], "assistant")
        self.assertEqual(text_msgs[2]["content"], "第二句")

    @unittest.skipUnless(_HAS_FASTAPI, "fastapi not installed in pure stdlib env")
    def test_assistant_endpoints_and_ssrf_protection(self) -> None:
        from server import app as server_app

        for bad_url in (
            "file:///etc/passwd",
            "ftp://example.com/file",
            "http://127.0.0.1/secret",
            "http://localhost:8080/internal",
            "http://169.254.169.254/latest/meta-data/",
            "http://10.0.0.1/admin",
            "http://user:pass@example.com/",
        ):
            with self.assertRaises(ValueError, msg=bad_url):
                server_app._validate_public_fetch_url(bad_url)

        title, content = server_app._extract_readable_html(
            "<html><head><title>CELST Tips</title><script>alert(1)</script></head>"
            "<body><h1>Guide</h1><p>Read clearly &amp; steadily.</p></body></html>"
        )
        self.assertEqual(title, "CELST Tips")
        self.assertIn("Guide", content)
        self.assertIn("Read clearly & steadily.", content)
        self.assertNotIn("alert(1)", content)

        from server import assistant as server_assistant

        flt = server_assistant.ThinkFilter()
        vis = flt.feed("你好<thi") + flt.feed("nk>秘密推理</think>世界") + flt.flush()
        self.assertEqual(vis, "你好世界")

        sys_prompt = server_assistant.build_system_prompt("用户昵称：Alice")
        self.assertIn("Alice", sys_prompt)
        self.assertIn("Aure", sys_prompt)

        cleaned = server_assistant.clean_messages([
            server_assistant.ChatMessage(role="assistant", content="开场白"),
            server_assistant.ChatMessage(role="user", content="你好"),
            server_assistant.ChatMessage(role="assistant", content="你好呀"),
        ])
        self.assertEqual(len(cleaned), 2)
        self.assertEqual(cleaned[0]["role"], "user")

        self.assertEqual(
            server_assistant.extract_actions("好的\n[[open:https://example.com]] [[goto:history]]"),
            [("open", "https://example.com"), ("goto", "history")],
        )

    @unittest.skipUnless(_HAS_FASTAPI, "fastapi not installed in pure stdlib env")
    def test_assistant_legacy_spark_lite_routes_to_spark(self) -> None:
        from server import assistant as server_assistant

        body = server_assistant.ChatBody(
            messages=[server_assistant.ChatMessage(role="user", content="你好")],
            model="spark_lite",
        )
        self.assertEqual(body.model, "spark_lite")

        fake_spark_spec = llm_failover.ProviderSpec(
            name="spark:spark-x2.6-4b",
            display="spark (spark-x2.6-4b)",
            kind="openai_compat",
            api_key="ak-spark",
            model="spark-x2.6-4b",
            base_url="https://maas-api.cn-huabei-1.xf-yun.com/v2",
            provider_id="spark",
        )
        captured: dict = {}

        async def _fake_stream_compat(**kwargs):
            captured.update(kwargs)
            yield "来自 Spark-X2.6-4B"

        async def _collect():
            out = []
            async for piece in server_assistant._stream_default(
                "sys",
                [{"role": "user", "content": "hi"}],
                model_id="spark_lite",
            ):
                out.append(piece)
            return out

        with (
            mock.patch.object(llm_failover, "resolve_model_specs", return_value=[fake_spark_spec]) as mock_resolve,
            mock.patch.object(server_assistant, "_stream_openai_compat", side_effect=_fake_stream_compat),
        ):
            chunks = asyncio.run(_collect())

        mock_resolve.assert_called_once_with("spark_lite", capability="assistant")
        self.assertEqual(chunks, ["来自 Spark-X2.6-4B"])
        self.assertEqual(captured["model"], "spark-x2.6-4b")
        self.assertEqual(captured["url"], "https://maas-api.cn-huabei-1.xf-yun.com/v2/chat/completions")

    def test_assistant_search_triggers_and_query_extraction(self) -> None:
        from server import assistant_search as asearch

        for prompt in (
            "你用浏览器搜一下Gemini",
            "帮我搜下天气",
            "查一下2026报名时间",
            "打开浏览器查Claude",
            "search Gemini",
            "查天气",
        ):
            self.assertTrue(asearch.should_silent_search(prompt), msg=f"should trigger: {prompt}")

        for prompt in (
            "帮我分析最近的成绩",
            "给我制定今天的练习计划",
            "Part B 怎么快速提分？",
            "你好",
        ):
            self.assertFalse(asearch.should_silent_search(prompt), msg=f"should NOT trigger: {prompt}")

        self.assertEqual(asearch.extract_search_query("你用浏览器搜一下Gemini"), "Gemini")
        self.assertEqual(asearch.extract_search_query("帮我用必应浏览器搜索一下 OpenCELST"), "OpenCELST")
        self.assertEqual(
            asearch.extract_search_query("上网查一下广东高考英语听说考试时间"),
            "广东高考英语听说考试时间",
        )

    def test_assistant_search_parsers_and_ssrf_guard(self) -> None:
        import base64
        from server import assistant_search as asearch

        rss = (
            '<?xml version="1.0" encoding="utf-8"?>'
            "<rss><channel>"
            "<item><title>Google &lt;b&gt;Gemini&lt;/b&gt;</title>"
            "<link>https://gemini.google.com/</link>"
            "<description>AI assistant by Google.</description></item>"
            "<item><title>Placeholder</title>"
            "<link>https://example.com/fake</link>"
            "<description>Skip me</description></item>"
            "</channel></rss>"
        )
        rss_items = asearch.parse_bing_rss(rss, max_results=5)
        self.assertEqual(len(rss_items), 1)
        self.assertEqual(rss_items[0]["title"], "Google Gemini")
        self.assertEqual(rss_items[0]["url"], "https://gemini.google.com/")

        target = "https://deepmind.google/models/gemini/"
        b64 = base64.urlsafe_b64encode(target.encode("utf-8")).decode("ascii").rstrip("=")
        bing_html = (
            '<ol id="b_results">'
            f'<li class="b_algo"><h2><a href="https://www.bing.com/ck/a?!&amp;&amp;p=1&amp;u=a1{b64}">'
            "Gemini — DeepMind</a></h2>"
            '<div class="b_caption"><p>Multimodal model family.</p></div></li>'
            '<li class="b_ad"><h2><a href="https://ads.example.com/">Ad</a></h2></li>'
            "</ol>"
        )
        html_items = asearch.parse_bing_html(bing_html, max_results=5)
        self.assertEqual(len(html_items), 1)
        self.assertEqual(html_items[0]["url"], target)
        self.assertIn("Multimodal", html_items[0]["snippet"])

        ddg_html = (
            '<a class="result__a" href="https://duckduckgo.com/l/?uddg=https%3A%2F%2Fai.google.dev%2F">'
            "Google AI for Developers</a>"
            '<a class="result__snippet">Build with Gemini.</a>'
        )
        ddg_items = asearch.parse_ddg_html(ddg_html, max_results=5)
        self.assertEqual(len(ddg_items), 1)
        self.assertEqual(ddg_items[0]["url"], "https://ai.google.dev/")

        ctx = asearch.format_search_context("Gemini", rss_items)
        self.assertIn("内置必应引擎静默完成检索", ctx)
        self.assertIn("https://gemini.google.com/", ctx)

        # SSRF rejection for fetch_public_url_snippet
        for bad_url in (
            "http://127.0.0.1/",
            "https://127.0.0.1/secret",
            "https://localhost/admin",
            "https://169.254.169.254/latest/meta-data/",
            "https://10.0.0.1/internal",
            "https://user:pass@gemini.google.com/",
        ):
            self.assertIsNone(asyncio.run(asearch.fetch_public_url_snippet(bad_url)), msg=bad_url)

    def test_assistant_source_is_completely_silent_on_search(self) -> None:
        src = (_ROOT / "server" / "assistant.py").read_text(encoding="utf-8")
        self.assertNotIn("正在静默检索网络资料...", src)
        self.assertIn("assistant_search.silent_web_search", src)
        self.assertIn("assistant_search.extract_search_query", src)

    def test_assistant_supports_background_runs_and_multi_message_prompt(self) -> None:
        src = (_ROOT / "server" / "assistant.py").read_text(encoding="utf-8")
        self.assertIn("assistant_jobs", src)
        self.assertIn("[[split]]", src)
        self.assertIn("/runs/{run_id}/stream", src)
        self.assertIn("/runs/{run_id}", src)
        self.assertIn("/runs/{run_id}/cancel", src)
        self.assertIn("request_id", src)
        self.assertIn("stream_run_sse", src)
        # Producer must not abort when the client socket disconnects.
        prod_start = src.index("async def _produce_reply_chunks")
        prod_end = src.index("def _sse_headers")
        self.assertNotIn("is_disconnected", src[prod_start:prod_end])

    def test_assistant_inline_attachments_rate_prune_and_stream_upload(self) -> None:
        from server import assistant_assets

        src = (_ROOT / "server" / "assistant.py").read_text(encoding="utf-8")
        self.assertIn("inline_attachments", src)
        self.assertIn("inline_search_context", src)
        self.assertIn("[:3500]", src)
        self.assertIn("elif last_user_text and _should_silent_search(last_user_text):", src)
        self.assertIn("save_asset_from_file", src)
        self.assertIn("request.stream()", src)
        self.assertIn("len(_rate_hits) > 128", src)

        with tempfile.TemporaryDirectory() as td:
            store = assistant_assets.AssistantAssetStore(Path(td))
            sample = Path(td) / "note.txt"
            sample.write_text("hello local attachment", encoding="utf-8")
            meta = store.save_asset_from_file("u1", "note.txt", "text/plain", sample)
            self.assertTrue(meta["id"].startswith("ast_"))
            self.assertFalse(sample.exists())
            found = store.get_asset("u1", meta["id"])
            self.assertIsNotNone(found)
            assert found is not None
            self.assertIn("hello local attachment", store.extract_text_for_llm(*found))


if __name__ == "__main__":
    unittest.main()
