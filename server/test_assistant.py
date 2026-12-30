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

    def test_call_openai_compat_supports_multi_turn_messages(self) -> None:
        spec = llm_failover.ProviderSpec(
            name="spark:spark-x2.6-4b",
            display="spark (spark-x2.6-4b)",
            kind="openai_compat",
            api_key="ak-test",
            model="spark-x2.6-4b",
            base_url="https://maas-api.cn-huabei-1.xf-yun.com/v2",
            provider_id="spark",
        )
        captured: dict = {}

        class _FakeResp:
            status_code = 200
            headers: dict = {}
            text = ""

            def json(self):
                return {"choices": [{"message": {"content": "你好！"}}]}

        class _FakeClient:
            def __init__(self, **_kwargs):
                pass

            async def __aenter__(self):
                return self

            async def __aexit__(self, *args):
                return None

            async def post(self, url, json=None, headers=None):
                captured["url"] = url
                captured["payload"] = json
                return _FakeResp()

        fake_httpx = type("HTTPX", (), {"AsyncClient": _FakeClient})
        with mock.patch.dict(sys.modules, {"httpx": fake_httpx}):
            reply = asyncio.run(
                llm_failover.call_openai_compat(
                    spec,
                    prompt_text="第二句",
                    system_text="你是温和的助学老师",
                    messages=[
                        {"role": "user", "content": "你好"},
                        {"role": "assistant", "content": "你好呀"},
                        {"role": "user", "content": "第二句"},
                    ],
                    json_mode=False,
                )
            )
        self.assertEqual(reply, "你好！")
        self.assertEqual(captured["url"], "https://maas-api.cn-huabei-1.xf-yun.com/v2/chat/completions")
        msgs = captured["payload"]["messages"]
        self.assertEqual([m["role"] for m in msgs], ["system", "user", "assistant", "user"])
        self.assertEqual(msgs[3]["content"], "第二句")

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
    def test_assistant_default_spark_routing(self) -> None:
        from server import assistant as server_assistant

        body = server_assistant.ChatBody(
            messages=[server_assistant.ChatMessage(role="user", content="你好")],
            model="spark",
        )
        self.assertEqual(body.model, "spark")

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
                model_id="spark",
            ):
                out.append(piece)
            return out

        with (
            mock.patch.object(llm_failover, "resolve_model_specs", return_value=[fake_spark_spec]) as mock_resolve,
            mock.patch.object(server_assistant, "_stream_openai_compat", side_effect=_fake_stream_compat),
        ):
            chunks = asyncio.run(_collect())

        mock_resolve.assert_called_once_with("spark", capability="assistant")
        self.assertEqual(chunks, ["来自 Spark-X2.6-4B"])
        self.assertEqual(captured["model"], "spark-x2.6-4b")
        self.assertEqual(captured["url"], "https://maas-api.cn-huabei-1.xf-yun.com/v2/chat/completions")

    @unittest.skipUnless(_HAS_FASTAPI, "fastapi not installed in pure stdlib env")
    def test_assistant_respects_builtin_spark_access_switch(self) -> None:
        from server import assistant as server_assistant

        class _FakeReq:
            headers: dict = {}

        fake_user = {"user_id": self.user_id, "username": "u_spark"}
        self.store.set_builtin_spark_restricted(True)
        body_builtin = server_assistant.ChatBody(
            messages=[server_assistant.ChatMessage(role="user", content="你好")],
        )
        with mock.patch.object(server_auth, "require_current_user", return_value=fake_user):
            resp = asyncio.run(server_assistant.assistant_chat(body_builtin, _FakeReq()))  # type: ignore[arg-type]
        self.assertEqual(resp.status_code, 403)

        body_custom = server_assistant.ChatBody(
            messages=[server_assistant.ChatMessage(role="user", content="你好")],
            custom=server_assistant.CustomLlm(
                enabled=True,
                protocol="openai",
                base_url="https://api.example.com/v1",
                api_key="sk-custom",
                model="gpt-4o-mini",
            ),
        )
        fake_run = object()
        with (
            mock.patch.object(server_auth, "require_current_user", return_value=fake_user),
            mock.patch.object(
                server_assistant.assistant_jobs.ASSISTANT_RUN_STORE,
                "start_or_get",
                return_value=(fake_run, True),
            ) as mock_start,
            mock.patch.object(
                server_assistant.assistant_jobs,
                "stream_run_sse",
                return_value=iter([]),
            ),
        ):
            resp_custom = asyncio.run(server_assistant.assistant_chat(body_custom, _FakeReq()))  # type: ignore[arg-type]
        self.assertEqual(resp_custom.status_code, 200)
        mock_start.assert_called_once()

        self.store.set_user_builtin_spark_access(identifier=self.user_id, enabled=True)
        with (
            mock.patch.object(server_auth, "require_current_user", return_value=fake_user),
            mock.patch.object(
                server_assistant.assistant_jobs.ASSISTANT_RUN_STORE,
                "start_or_get",
                return_value=(fake_run, True),
            ) as mock_start2,
            mock.patch.object(
                server_assistant.assistant_jobs,
                "stream_run_sse",
                return_value=iter([]),
            ),
        ):
            resp_allowed = asyncio.run(server_assistant.assistant_chat(body_builtin, _FakeReq()))  # type: ignore[arg-type]
        self.assertEqual(resp_allowed.status_code, 200)
        mock_start2.assert_called_once()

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

    @unittest.skipUnless(_HAS_FASTAPI, "fastapi not installed in pure stdlib env")
    def test_assistant_multimodal_wire_builders_and_vision_pipeline(self) -> None:
        from server import assistant as server_assistant
        from server import assistant_assets

        sample_msgs = [
            {
                "role": "user",
                "content": "这是什么",
                "images": [{"id": "ast_1", "name": "q.png", "mime": "image/png", "b64": "QUJD", "size": 3}],
            },
            {"role": "assistant", "content": "收到"},
        ]
        oai = server_assistant._to_openai_messages("SYS", sample_msgs)
        self.assertEqual(oai[0], {"role": "system", "content": "SYS"})
        self.assertIsInstance(oai[1]["content"], list)
        self.assertEqual(oai[1]["content"][1]["type"], "image_url")
        self.assertEqual(oai[1]["content"][1]["image_url"]["url"], "data:image/png;base64,QUJD")
        self.assertEqual(oai[2]["content"], "收到")

        ant = server_assistant._to_anthropic_messages(sample_msgs)
        self.assertEqual(ant[0]["content"][0]["type"], "image")
        self.assertEqual(ant[0]["content"][0]["source"]["data"], "QUJD")
        self.assertEqual(ant[0]["content"][1]["text"], "这是什么")

        gem = server_assistant._to_gemini_contents(sample_msgs)
        self.assertEqual(gem[0]["parts"][1]["inlineData"]["mimeType"], "image/png")
        self.assertEqual(gem[0]["parts"][1]["inlineData"]["data"], "QUJD")

        self.assertTrue(server_assistant._is_known_text_only_model("spark-x2.6-4b"))
        self.assertFalse(server_assistant._is_known_text_only_model("gpt-4o-mini"))
        self.assertFalse(server_assistant._is_known_text_only_model("qwen2.5-vl-7b"))

        with tempfile.TemporaryDirectory() as td:
            tmp_store = assistant_assets.AssistantAssetStore(Path(td))
            img_meta = tmp_store.save_asset("u-mm", "q.png", "image/png", b"\x89PNG\r\n\x1a\n1234")
            txt_meta = tmp_store.save_asset("u-mm", "notes.txt", "text/plain", b"Read aloud steadily")

            captured: dict = {}

            async def _fake_stream_openai(**kwargs):
                captured.update(kwargs)
                yield "ok"

            async def _fake_stream_anthropic(**kwargs):
                captured.update(kwargs)
                yield "ok-ant"

            async def _fake_stream_gemini(**kwargs):
                captured.update(kwargs)
                yield "ok-gem"

            async def _fake_stream_default(system_text, msgs, model_id=None):
                captured["default_sys"] = system_text
                captured["default_msgs"] = msgs
                yield "ok-default"

            async def _collect(body):
                return [c async for c in server_assistant._produce_reply_chunks(body, "u-mm")]

            with (
                mock.patch.object(assistant_assets, "ASSET_STORE", tmp_store),
                mock.patch.object(server_assistant, "validate_custom_endpoint", return_value="https://byok.example/v1/chat/completions"),
                mock.patch.object(server_assistant, "_validate_custom_base", return_value="https://byok.example"),
                mock.patch.object(server_assistant, "_stream_openai_compat", side_effect=_fake_stream_openai),
                mock.patch.object(server_assistant, "_stream_anthropic_compat", side_effect=_fake_stream_anthropic),
                mock.patch.object(server_assistant, "_stream_gemini_compat", side_effect=_fake_stream_gemini),
                mock.patch.object(server_assistant, "_stream_default", side_effect=_fake_stream_default),
            ):
                # 1) Custom OpenAI gets real image payload + historical text attachment
                body_oai = server_assistant.ChatBody(
                    messages=[
                        server_assistant.ChatMessage(role="user", content="看笔记", attachments=[txt_meta["id"]]),
                        server_assistant.ChatMessage(role="assistant", content="好的"),
                        server_assistant.ChatMessage(role="user", content="再看图", attachments=[img_meta["id"]]),
                    ],
                    custom=server_assistant.CustomLlm(enabled=True, protocol="openai", base_url="https://byok.example/v1", api_key="k", model="gpt-4o"),
                )
                self.assertEqual("".join(asyncio.run(_collect(body_oai))), "ok")
                self.assertIn("Read aloud steadily", captured["messages"][0]["content"])
                self.assertEqual(len(captured["messages"][2]["images"]), 1)

                # 2) Custom Anthropic & Gemini receive real image payloads
                captured.clear()
                body_ant = server_assistant.ChatBody(
                    messages=[server_assistant.ChatMessage(role="user", content="看图")],
                    attachments=[img_meta["id"]],
                    custom=server_assistant.CustomLlm(enabled=True, protocol="anthropic", base_url="https://byok.example", api_key="k", model="claude-3-5-sonnet"),
                )
                self.assertEqual("".join(asyncio.run(_collect(body_ant))), "ok-ant")
                self.assertEqual(len(captured["messages"][0]["images"]), 1)

                captured.clear()
                body_gem = server_assistant.ChatBody(
                    messages=[server_assistant.ChatMessage(role="user", content="看图")],
                    attachments=[img_meta["id"]],
                    custom=server_assistant.CustomLlm(enabled=True, protocol="gemini", base_url="https://byok.example", api_key="k", model="gemini-2.0-flash"),
                )
                self.assertEqual("".join(asyncio.run(_collect(body_gem))), "ok-gem")
                self.assertEqual(len(captured["messages"][0]["images"]), 1)

                # 3) Built-in text-only Spark with Spark Image WS success injects visual description
                fake_spark_spec = llm_failover.ProviderSpec(
                    name="spark:spark-x2.6-4b",
                    display="spark (spark-x2.6-4b)",
                    kind="openai_compat",
                    api_key="ak-spark",
                    model="spark-x2.6-4b",
                    base_url="https://maas-api.cn-huabei-1.xf-yun.com/v2",
                    provider_id="spark",
                )
                captured.clear()
                with (
                    mock.patch.object(llm_failover, "resolve_assistant_chain", return_value=[[fake_spark_spec]]),
                    mock.patch.object(server_assistant, "_resolve_server_vision_spec", return_value=None),
                    mock.patch.object(server_assistant, "_describe_image_with_spark_ws", return_value="图中是一道 Part B 角色扮演题"),
                ):
                    body_builtin_ok = server_assistant.ChatBody(
                        messages=[server_assistant.ChatMessage(role="user", content="这是什么")],
                        attachments=[img_meta["id"]],
                    )
                    self.assertEqual("".join(asyncio.run(_collect(body_builtin_ok))), "ok-default")
                    self.assertEqual(captured["default_msgs"][0]["images"], [])
                    self.assertIn("已由视觉模型真实解析", captured["default_msgs"][0]["content"])
                    self.assertIn("Part B 角色扮演题", captured["default_msgs"][0]["content"])

                # 4) Built-in text-only Spark when vision unavailable injects anti-hallucination note
                captured.clear()
                with (
                    mock.patch.object(llm_failover, "resolve_assistant_chain", return_value=[[fake_spark_spec]]),
                    mock.patch.object(server_assistant, "_resolve_server_vision_spec", return_value=None),
                    mock.patch.object(server_assistant, "_describe_image_with_spark_ws", return_value=None),
                ):
                    body_builtin_fail = server_assistant.ChatBody(
                        messages=[server_assistant.ChatMessage(role="user", content="这是什么")],
                        attachments=[img_meta["id"]],
                    )
                    self.assertEqual("".join(asyncio.run(_collect(body_builtin_fail))), "ok-default")
                    self.assertEqual(captured["default_msgs"][0]["images"], [])
                    self.assertIn("纯文本模型且视觉识别通道暂不可用", captured["default_msgs"][0]["content"])
                    self.assertIn("严禁猜测或编造", captured["default_msgs"][0]["content"])

    def test_llm_failover_preserves_multimodal_content_list(self) -> None:
        spec = llm_failover.ProviderSpec(
            name="custom:gpt-4o-mini",
            display="custom (gpt-4o-mini)",
            kind="openai_compat",
            api_key="sk-test",
            model="gpt-4o-mini",
            base_url="https://api.example.com/v1",
            provider_id="custom:gpt-4o-mini",
        )
        captured: dict = {}

        class _FakeResp:
            status_code = 200
            headers: dict = {}
            text = ""

            def json(self):
                return {"choices": [{"message": {"content": "ok"}}]}

        class _FakeClient:
            def __init__(self, **_kwargs):
                pass

            async def __aenter__(self):
                return self

            async def __aexit__(self, *args):
                return None

            async def post(self, _url, json=None, headers=None):
                captured["payload"] = json
                return _FakeResp()

        fake_httpx = type("HTTPX", (), {"AsyncClient": _FakeClient})
        with mock.patch.dict(sys.modules, {"httpx": fake_httpx}):
            res = asyncio.run(
                llm_failover.call_openai_compat(
                    spec,
                    prompt_text="fallback",
                    system_text="SYS",
                    messages=[{
                        "role": "user",
                        "content": [
                            {"type": "text", "text": "看这张图"},
                            {"type": "image_url", "image_url": {"url": "data:image/png;base64,QUJD"}},
                        ],
                    }],
                    json_mode=False,
                )
            )
        self.assertEqual(res, "ok")
        content = captured["payload"]["messages"][1]["content"]
        self.assertIsInstance(content, list)
        self.assertEqual(content[0]["text"], "看这张图")
        self.assertEqual(content[1]["type"], "image_url")

    def test_assistant_source_preserves_multimodal_and_anti_hallucination_rules(self) -> None:
        src = (_ROOT / "server" / "assistant.py").read_text(encoding="utf-8")
        self.assertIn("def _to_openai_messages", src)
        self.assertIn("def _to_anthropic_messages", src)
        self.assertIn("def _to_gemini_contents", src)
        self.assertIn("def _describe_image_with_spark_ws", src)
        self.assertIn("v2.1/image", src)
        self.assertIn('for domain in ("imagev3", "image"):', src)
        self.assertNotIn('for domain in ("imagev3", "general"):', src)
        self.assertIn("xf_proxy.resolve_xf_credentials", src)
        self.assertIn("xf_proxy.normalize_xf_key_pair", src)
        self.assertIn("if not _clean_messages_with_attachments(body.messages, body.attachments):", src)
        self.assertIn("严禁猜测或编造内容", src)

    @unittest.skipUnless(_HAS_FASTAPI, "fastapi not installed in pure stdlib env")
    def test_spark_image_ws_creds_domains_and_attachment_only_chat(self) -> None:
        import base64
        from server import assistant as server_assistant

        # 1) _collect_spark_image_ws_creds normalizes swapped keys & whitespace in XF_KEY_POOL_B64
        raw_pool = json.dumps([
            {"name": "Pool1", "appId": "app_pool", "apiKey": "a" * 32, "apiSecret": "b" * 24},
        ])
        spaced_b64 = base64.b64encode(raw_pool.encode("utf-8")).decode("ascii")
        spaced_b64 = spaced_b64[:12] + "\n  " + spaced_b64[12:]
        creds = server_assistant._collect_spark_image_ws_creds(
            {
                "XF_APP_ID": "app_single",
                "XF_API_KEY": "1" * 32,
                "XF_API_SECRET": "2" * 24,
                "XF_KEY_POOL_B64": spaced_b64,
            }
        )
        self.assertEqual(len(creds), 2)
        # Single env cred comes before pool cred; normalize_xf_key_pair keeps valid pairs clean
        self.assertEqual(creds[0][0], "app_single")
        self.assertEqual(creds[1][0], "app_pool")

        # 2) _describe_image_with_spark_ws tries ("imagev3", "image"), never "general"
        tried_domains: list[str] = []

        class _FakeDomainWS:
            async def __aenter__(self):
                return self

            async def __aexit__(self, *args):
                return None

            async def send(self, data: str):
                obj = json.loads(data)
                tried_domains.append(str(obj["parameter"]["chat"]["domain"]))

            def __aiter__(self):
                self._done = False
                return self

            async def __anext__(self):
                if self._done:
                    raise StopAsyncIteration
                self._done = True
                if tried_domains[-1] == "imagev3":
                    return json.dumps({"header": {"code": 11200, "status": 2}})
                return json.dumps({
                    "header": {"code": 0, "status": 2},
                    "payload": {"choices": {"status": 2, "text": [{"content": "识别成功"}]}},
                })

        fake_websockets = type("WS", (), {"connect": staticmethod(lambda *a, **k: _FakeDomainWS())})
        with (
            mock.patch.dict(sys.modules, {"websockets": fake_websockets}),
            mock.patch.object(
                server_assistant,
                "_collect_spark_image_ws_creds",
                return_value=[("app1", "key1", "sec1")],
            ),
        ):
            res = asyncio.run(
                server_assistant._describe_image_with_spark_ws(
                    "QUJD",
                    "describe",
                    img_mime="image/png",
                )
            )
        self.assertEqual(res, "识别成功")
        self.assertEqual(tried_domains, ["imagev3", "image"])

        # 3) _clean_messages_with_attachments preserves attachment-only user turns
        cleaned = server_assistant._clean_messages_with_attachments(
            [server_assistant.ChatMessage(role="user", content="", attachments=["ast_" + "a" * 32])],
            [],
        )
        self.assertEqual(len(cleaned), 1)
        self.assertEqual(cleaned[0]["attachments"], ["ast_" + "a" * 32])
        cleaned_top = server_assistant._clean_messages_with_attachments(
            [server_assistant.ChatMessage(role="user", content="")],
            ["ast_" + "b" * 32],
        )
        # Empty content + no per-message attachment is dropped before top_attachments attach;
        # verify per-message attachment-only turn works reliably.
        self.assertEqual(cleaned_top, [])


if __name__ == "__main__":
    unittest.main()
