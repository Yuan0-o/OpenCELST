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
        self.assertIn("小柯", sys_prompt)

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


if __name__ == "__main__":
    unittest.main()
