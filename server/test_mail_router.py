#!/usr/bin/env python3
"""Pure stdlib unit tests for priority-failover email routing (Brevo -> Resend -> SMTP2GO, optional Mailjet)."""
from __future__ import annotations

import asyncio
import base64
import datetime as dt
import json
import os
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

ROOT_DIR = Path(__file__).resolve().parent.parent
SERVER_DIR = ROOT_DIR / "server"
sys.path.insert(0, str(ROOT_DIR))

from server import mail_router as mr  # noqa: E402


class _FakeResponse:
    def __init__(
        self,
        status_code: int = 200,
        body=None,
        *,
        text: str = "",
        headers: dict | None = None,
    ) -> None:
        self.status_code = status_code
        self._body = body
        self.text = text if text else (json.dumps(body) if isinstance(body, (dict, list)) else "")
        self.headers = headers or {}

    def json(self):
        if self._body is None:
            raise ValueError("no json")
        return self._body


def _make_fake_httpx(handler):
    calls: list[dict] = []

    class _FakeAsyncClient:
        def __init__(self, **kwargs) -> None:
            self.kwargs = kwargs

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def post(self, url, headers=None, json=None):
            rec = {
                "url": url,
                "headers": dict(headers or {}),
                "json": json,
            }
            calls.append(rec)
            result = handler(url, dict(headers or {}), json)
            if isinstance(result, Exception):
                raise result
            return result

    return types.SimpleNamespace(AsyncClient=_FakeAsyncClient), calls


def _ts(year: int, month: int, day: int, hour: int = 12, minute: int = 0) -> float:
    return dt.datetime(year, month, day, hour, minute, tzinfo=dt.timezone.utc).timestamp()


class MailRouterConfigTests(unittest.TestCase):
    def test_provider_detection_and_mailjet_requires_both_key_and_secret(self) -> None:
        router = mr.MailRouter(state_path=None)

        self.assertEqual(router.configured_providers({}), [])
        self.assertFalse(router.mail_configured({}))

        self.assertEqual(router.configured_providers({"RESEND_API_KEY": "Bearer rs_1"}), ["resend"])
        self.assertTrue(router.mail_configured({"RESEND_API_KEY": "rs_1"}))
        self.assertEqual(router.configured_providers({"SMTP2GO_API_KEY": "Bearer api-s2g_1"}), ["smtp2go"])

        env_rb_partial = {
            "RESEND_API_KEY": "rs_1",
            "BREVO_API_KEY": "bv_1",
            "MAILJET_API_KEY": "mj_only_key",
        }
        self.assertEqual(router.configured_providers(env_rb_partial), ["brevo", "resend"])
        hs = router.health_status(env_rb_partial, now=_ts(2026, 12, 28))
        self.assertEqual(hs["routing_mode"], "priority")
        self.assertEqual(hs["primary_provider"], "brevo")
        self.assertEqual(hs["provider_order"], ["brevo", "resend", "smtp2go", "mailjet"])
        self.assertEqual(hs["active_providers"], ["brevo", "resend"])
        self.assertEqual(hs["reserved_providers"], ["smtp2go", "mailjet"])
        self.assertEqual(hs["channels"]["smtp2go"]["status"], "reserved")
        self.assertEqual(hs["channels"]["mailjet"]["status"], "reserved")

        # Default 3-channel priority order is Brevo -> Resend -> SMTP2GO
        env_brs = {
            "RESEND_API_KEY": "rs_1",
            "BREVO_API_KEY": "bv_1",
            "SMTP2GO_API_KEY": "api-s2g_1",
        }
        self.assertEqual(router.configured_providers(env_brs), ["brevo", "resend", "smtp2go"])

        # Secret alias MAILJET_SECRET works when paired with MAILJET_API_KEY
        env_alias = {
            "RESEND_API_KEY": "rs_1",
            "BREVO_API_KEY": "bv_1",
            "SMTP2GO_API_KEY": "api-s2g_1",
            "MAILJET_API_KEY": "mj_key",
            "MAILJET_SECRET": "mj_sec",
        }
        self.assertEqual(router.configured_providers(env_alias), ["brevo", "resend", "smtp2go", "mailjet"])

        # MAILJET_API_SECRET works as primary and custom order is respected
        env_full = {
            "RESEND_API_KEY": "rs_1",
            "BREVO_API_KEY": "bv_1",
            "SMTP2GO_API_KEY": "api-s2g_1",
            "MAILJET_API_KEY": "mj_key",
            "MAILJET_API_SECRET": "mj_sec",
            "MAIL_PROVIDER_ORDER": "brevo, bogus, mailjet, brevo, resend, smtp2go",
        }
        self.assertEqual(router.configured_providers(env_full), ["brevo", "mailjet", "resend", "smtp2go"])

        # SMTP-only fallback still marks mail_configured=True
        smtp_env = {"SMTP_HOST": "smtp.example.com", "SMTP_USER": "u", "SMTP_PASS": "p"}
        self.assertEqual(router.configured_providers(smtp_env), [])
        self.assertTrue(router.mail_configured(smtp_env))
        self.assertTrue(router.health_status(smtp_env)["smtp_fallback"])

    def test_health_status_contains_no_secrets(self) -> None:
        router = mr.MailRouter(state_path=None)
        env = {
            "RESEND_API_KEY": "rs_super_secret_token",
            "BREVO_API_KEY": "bv_super_secret_token",
            "SMTP2GO_API_KEY": "api-s2g_super_secret_token",
            "MAILJET_API_KEY": "mj_super_secret_key",
            "MAILJET_API_SECRET": "mj_super_secret_val",
        }
        hs = router.health_status(env, now=_ts(2026, 12, 28))
        self.assertEqual(
            hs["senders"],
            {
                "noreply": "noreply@opencelst.cv",
                "hello": "hello@opencelst.cv",
                "support": "support@opencelst.cv",
                "reply_to": "support@opencelst.cv",
            },
        )
        serialized = json.dumps(hs)
        for secret in env.values():
            self.assertNotIn(secret, serialized)


class MailRouterPayloadTests(unittest.TestCase):
    def test_identical_sender_and_content_across_all_providers(self) -> None:
        env = {
            "RESEND_API_KEY": "Bearer rs_tok_123",
            "BREVO_API_KEY": "bv_tok_456",
            "SMTP2GO_API_KEY": "api-s2g_tok_333",
            "MAILJET_API_KEY": "mj_key_789",
            "MAILJET_API_SECRET": "mj_sec_012",
            "MAIL_ROUTING_MODE": "round_robin",
            "MAIL_PROVIDER_ORDER": "resend,brevo,smtp2go,mailjet",
            "MAIL_FROM": "OpenCELST <noreply@opencelst.cv>",
            "MAIL_REPLY_TO": "support@opencelst.cv",
        }
        router = mr.MailRouter(state_path=None)
        fake_httpx, calls = _make_fake_httpx(
            lambda url, headers, body: _FakeResponse(
                200,
                {"Messages": [{"Status": "success"}]}
                if "mailjet" in url
                else ({"data": {"succeeded": 1, "failed": 0, "failures": []}} if "smtp2go" in url else {"id": "ok"}),
            )
        )
        with mock.patch.object(mr, "httpx", fake_httpx):
            for _ in range(4):
                ok = asyncio.run(
                    router.send_email(
                        "user@example.com",
                        "验证码 123456",
                        "<p>Hi</p>",
                        "Hi",
                        env=env,
                        now=_ts(2026, 12, 28),
                    )
                )
                self.assertTrue(ok)

        self.assertEqual(len(calls), 4)
        # 1. Resend
        c_resend = calls[0]
        self.assertEqual(c_resend["url"], "https://api.resend.com/emails")
        self.assertEqual(c_resend["headers"]["Authorization"], "Bearer rs_tok_123")
        self.assertEqual(c_resend["json"]["from"], "OpenCELST <noreply@opencelst.cv>")
        self.assertEqual(c_resend["json"]["to"], ["user@example.com"])
        self.assertEqual(c_resend["json"]["reply_to"], "support@opencelst.cv")
        self.assertEqual(c_resend["json"]["subject"], "验证码 123456")
        self.assertEqual(c_resend["json"]["html"], "<p>Hi</p>")
        self.assertEqual(c_resend["json"]["text"], "Hi")

        # 2. Brevo
        c_brevo = calls[1]
        self.assertEqual(c_brevo["url"], "https://api.brevo.com/v3/smtp/email")
        self.assertEqual(c_brevo["headers"]["api-key"], "bv_tok_456")
        self.assertEqual(
            c_brevo["json"]["sender"],
            {"name": "OpenCELST", "email": "noreply@opencelst.cv"},
        )
        self.assertEqual(c_brevo["json"]["to"], [{"email": "user@example.com"}])
        self.assertEqual(
            c_brevo["json"]["replyTo"],
            {"name": "OpenCELST Support", "email": "support@opencelst.cv"},
        )
        self.assertEqual(c_brevo["json"]["subject"], "验证码 123456")
        self.assertEqual(c_brevo["json"]["htmlContent"], "<p>Hi</p>")
        self.assertEqual(c_brevo["json"]["textContent"], "Hi")

        # 3. SMTP2GO (auth via header only; Reply-To in custom_headers)
        c_s2g = calls[2]
        self.assertEqual(c_s2g["url"], "https://api.smtp2go.com/v3/email/send")
        self.assertEqual(c_s2g["headers"]["X-Smtp2go-Api-Key"], "api-s2g_tok_333")
        self.assertNotIn("api_key", c_s2g["json"])
        self.assertNotIn("reply_to", c_s2g["json"])
        self.assertEqual(c_s2g["json"]["sender"], "OpenCELST <noreply@opencelst.cv>")
        self.assertEqual(c_s2g["json"]["to"], ["user@example.com"])
        self.assertEqual(c_s2g["json"]["subject"], "验证码 123456")
        self.assertEqual(c_s2g["json"]["html_body"], "<p>Hi</p>")
        self.assertEqual(c_s2g["json"]["text_body"], "Hi")
        self.assertEqual(
            c_s2g["json"]["custom_headers"],
            [{"header": "Reply-To", "value": "OpenCELST Support <support@opencelst.cv>"}],
        )

        # 4. Mailjet
        c_mj = calls[3]
        self.assertEqual(c_mj["url"], "https://api.mailjet.com/v3.1/send")
        expected_basic = base64.b64encode(b"mj_key_789:mj_sec_012").decode("ascii")
        self.assertEqual(c_mj["headers"]["Authorization"], f"Basic {expected_basic}")
        msg = c_mj["json"]["Messages"][0]
        self.assertEqual(msg["From"], {"Name": "OpenCELST", "Email": "noreply@opencelst.cv"})
        self.assertEqual(msg["To"], [{"Email": "user@example.com"}])
        self.assertEqual(msg["ReplyTo"], {"Name": "OpenCELST Support", "Email": "support@opencelst.cv"})
        self.assertEqual(msg["Subject"], "验证码 123456")
        self.assertEqual(msg["HTMLPart"], "<p>Hi</p>")
        self.assertEqual(msg["TextPart"], "Hi")

    def test_role_based_senders_legacy_mail_from_guard_and_provider_pinning(self) -> None:
        legacy_env = {
            "RESEND_API_KEY": "rs_tok_123",
            "BREVO_API_KEY": "bv_tok_456",
            "MAIL_FROM": "OpenCELST Support <support@opencelst.cv>",
        }
        # Legacy MAIL_FROM pointing to support@ must NOT hijack noreply role.
        nr = mr.resolve_sender_info("noreply", env=legacy_env)
        self.assertEqual(nr["from"], "OpenCELST <noreply@opencelst.cv>")
        self.assertEqual(nr["from_email"], "noreply@opencelst.cv")
        self.assertEqual(nr["reply_to"], "support@opencelst.cv")
        self.assertEqual(nr["reply_to_name"], "OpenCELST Support")

        hl = mr.resolve_sender_info("hello", env=legacy_env)
        self.assertEqual(hl["from"], "OpenCELST <hello@opencelst.cv>")
        self.assertEqual(hl["reply_to"], "support@opencelst.cv")

        an = mr.resolve_sender_info("announcement", env=legacy_env)
        self.assertEqual(an["from"], "OpenCELST <hello@opencelst.cv>")

        sp = mr.resolve_sender_info("support", env=legacy_env)
        self.assertEqual(sp["from"], "OpenCELST Support <support@opencelst.cv>")
        self.assertEqual(sp["reply_to"], "support@opencelst.cv")

        explicit = mr.resolve_sender_info("Custom <custom@opencelst.cv>", env=legacy_env)
        self.assertEqual(explicit["from"], "Custom <custom@opencelst.cv>")
        self.assertEqual(explicit["from_email"], "custom@opencelst.cv")

        # Per-provider pinning routes strictly to requested provider.
        router = mr.MailRouter(state_path=None)
        fake_httpx, calls = _make_fake_httpx(lambda u, h, b: _FakeResponse(200, {"id": "ok"}))
        with mock.patch.object(mr, "httpx", fake_httpx):
            self.assertTrue(
                asyncio.run(
                    router.send_email(
                        "user@example.com",
                        "Announcement",
                        "<p>Hi</p>",
                        "Hi",
                        env=legacy_env,
                        sender="hello",
                        provider="brevo",
                        now=_ts(2026, 12, 28),
                    )
                )
            )
            self.assertTrue(
                asyncio.run(
                    router.send_email(
                        "user@example.com",
                        "System",
                        "<p>Hi</p>",
                        "Hi",
                        env=legacy_env,
                        sender="noreply",
                        provider="resend",
                        now=_ts(2026, 12, 28),
                    )
                )
            )
        self.assertEqual([c["url"].split("/")[2] for c in calls], ["api.brevo.com", "api.resend.com"])
        self.assertEqual(calls[0]["json"]["sender"], {"name": "OpenCELST", "email": "hello@opencelst.cv"})
        self.assertEqual(calls[0]["json"]["replyTo"], {"name": "OpenCELST Support", "email": "support@opencelst.cv"})
        self.assertEqual(calls[1]["json"]["from"], "OpenCELST <noreply@opencelst.cv>")
        self.assertEqual(calls[1]["json"]["reply_to"], "support@opencelst.cv")

        # Pinning to an unconfigured provider returns False without falling back to another.
        calls.clear()
        with mock.patch.object(mr, "httpx", fake_httpx):
            self.assertFalse(
                asyncio.run(
                    router.send_email(
                        "user@example.com",
                        "X",
                        "",
                        "X",
                        env=legacy_env,
                        provider="mailjet",
                        now=_ts(2026, 12, 28),
                    )
                )
            )
        self.assertEqual(calls, [])


class MailRouterFailoverAndQuotaTests(unittest.TestCase):
    def test_default_priority_mode_brevo_resend_smtp2go_and_immediate_failover(self) -> None:
        env = {
            "BREVO_API_KEY": "b1",
            "RESEND_API_KEY": "r1",
            "SMTP2GO_API_KEY": "api-s2g1",
        }
        router = mr.MailRouter(state_path=None)

        # Healthy sends ALWAYS use Brevo (1st priority) without burning Resend/SMTP2GO quota.
        fake_ok, calls_ok = _make_fake_httpx(lambda u, h, b: _FakeResponse(200, {"id": "ok"}))
        with mock.patch.object(mr, "httpx", fake_ok):
            for _ in range(3):
                self.assertTrue(
                    asyncio.run(router.send_email("u@e.com", "s", "<p/>", "t", env=env, now=_ts(2026, 12, 28)))
                )
        self.assertEqual([c["url"].split("/")[2] for c in calls_ok], ["api.brevo.com"] * 3)

        # Brevo fails -> immediately fails over to Resend in the same call.
        r_br = mr.MailRouter(state_path=None)
        fake_br, calls_br = _make_fake_httpx(
            lambda u, h, b: _FakeResponse(503, text="down") if "brevo" in u else _FakeResponse(200, {"id": "ok"})
        )
        with mock.patch.object(mr, "httpx", fake_br):
            self.assertTrue(
                asyncio.run(r_br.send_email("u@e.com", "s", "<p/>", "t", env=env, now=_ts(2026, 12, 28)))
            )
        self.assertEqual([c["url"].split("/")[2] for c in calls_br], ["api.brevo.com", "api.resend.com"])

        # Brevo + Resend both fail -> immediately fails over to SMTP2GO in the same call.
        r_all = mr.MailRouter(state_path=None)

        def handler_all(url, headers, body):
            if "brevo" in url:
                return _FakeResponse(429, text='{"code":"not_enough_credits"}')
            if "resend" in url:
                return RuntimeError("connection reset")
            return _FakeResponse(200, {"data": {"succeeded": 1, "failed": 0, "failures": []}})

        fake_all, calls_all = _make_fake_httpx(handler_all)
        with mock.patch.object(mr, "httpx", fake_all):
            self.assertTrue(
                asyncio.run(r_all.send_email("u@e.com", "s", "<p/>", "t", env=env, now=_ts(2026, 12, 28)))
            )
        self.assertEqual(
            [c["url"].split("/")[2] for c in calls_all],
            ["api.brevo.com", "api.resend.com", "api.smtp2go.com"],
        )
        hs = r_all.health_status(env, now=_ts(2026, 12, 28))
        self.assertEqual(hs["channels"]["brevo"]["status"], "quota_exhausted")
        self.assertEqual(hs["channels"]["resend"]["status"], "cooldown")
        self.assertEqual(hs["channels"]["smtp2go"]["status"], "ready")
        self.assertEqual(hs["channels"]["smtp2go"]["day_used"], 1)
        self.assertEqual(hs["channels"]["smtp2go"]["month_used"], 1)

    def test_brevo_local_daily_quota_switches_to_resend_and_recovers_next_utc_day(self) -> None:
        env = {
            "BREVO_API_KEY": "b1",
            "RESEND_API_KEY": "r1",
            "BREVO_DAILY_LIMIT": "2",
            "RESEND_DAILY_LIMIT": "10",
        }
        router = mr.MailRouter(state_path=None)
        t_day1 = _ts(2026, 12, 28, 10, 0)
        t_day2 = _ts(2026, 12, 29, 10, 0)
        fake_ok, calls = _make_fake_httpx(lambda u, h, b: _FakeResponse(200, {"id": "ok"}))

        with mock.patch.object(mr, "httpx", fake_ok):
            for _ in range(4):
                self.assertTrue(
                    asyncio.run(router.send_email("u@e.com", "s", "<p/>", "t", env=env, now=t_day1))
                )
        self.assertEqual(
            [c["url"].split("/")[2] for c in calls],
            ["api.brevo.com", "api.brevo.com", "api.resend.com", "api.resend.com"],
        )
        hs_day1 = router.health_status(env, now=t_day1)
        self.assertEqual(hs_day1["channels"]["brevo"]["status"], "quota_exhausted")
        self.assertEqual(hs_day1["channels"]["brevo"]["day_used"], 2)
        self.assertEqual(hs_day1["channels"]["resend"]["day_used"], 2)

        hs_day2 = router.health_status(env, now=t_day2)
        self.assertEqual(hs_day2["channels"]["brevo"]["status"], "ready")
        self.assertEqual(hs_day2["channels"]["brevo"]["day_used"], 0)
        calls.clear()
        with mock.patch.object(mr, "httpx", fake_ok):
            for _ in range(2):
                self.assertTrue(
                    asyncio.run(router.send_email("u@e.com", "s", "<p/>", "t", env=env, now=t_day2))
                )
        self.assertEqual([c["url"].split("/")[2] for c in calls], ["api.brevo.com", "api.brevo.com"])

    def test_brevo_cooldown_switches_to_resend_and_recovers_after_expiry(self) -> None:
        env = {
            "BREVO_API_KEY": "b1",
            "RESEND_API_KEY": "r1",
            "MAIL_ERROR_COOLDOWN_SEC": "120",
        }
        router = mr.MailRouter(state_path=None)
        t0 = _ts(2026, 12, 28, 12, 0)

        fake_503, calls_503 = _make_fake_httpx(
            lambda u, h, b: _FakeResponse(503, text="service unavailable") if "brevo" in u else _FakeResponse(200, {"id": "ok"})
        )
        with mock.patch.object(mr, "httpx", fake_503):
            self.assertTrue(
                asyncio.run(router.send_email("u@e.com", "s", "<p/>", "t", env=env, now=t0))
            )
        self.assertEqual([c["url"].split("/")[2] for c in calls_503], ["api.brevo.com", "api.resend.com"])
        self.assertEqual(router.health_status(env, now=t0)["channels"]["brevo"]["status"], "cooldown")

        fake_ok, calls_ok = _make_fake_httpx(lambda u, h, b: _FakeResponse(200, {"id": "ok"}))
        with mock.patch.object(mr, "httpx", fake_ok):
            self.assertTrue(
                asyncio.run(router.send_email("u@e.com", "s", "<p/>", "t", env=env, now=t0 + 30))
            )
        self.assertEqual([c["url"].split("/")[2] for c in calls_ok], ["api.resend.com"])

        calls_ok.clear()
        with mock.patch.object(mr, "httpx", fake_ok):
            self.assertTrue(
                asyncio.run(router.send_email("u@e.com", "s", "<p/>", "t", env=env, now=t0 + 121))
            )
        self.assertEqual([c["url"].split("/")[2] for c in calls_ok], ["api.brevo.com"])
        self.assertEqual(router.health_status(env, now=t0 + 121)["channels"]["brevo"]["status"], "ready")

    def test_smtp2go_200_error_classification_and_failover(self) -> None:
        env = {
            "SMTP2GO_API_KEY": "api-s2g1",
            "BREVO_API_KEY": "b1",
            "MAIL_PROVIDER_ORDER": "smtp2go,brevo",
        }
        router = mr.MailRouter(state_path=None)

        def handler_quota(url, headers, body):
            if "smtp2go" in url:
                return _FakeResponse(
                    200,
                    {"data": {"error": "Monthly email quota exceeded", "error_code": "E_Quota", "failed": 1, "failures": ["quota"]}},
                )
            return _FakeResponse(200, {"messageId": "ok"})

        fake_q, calls_q = _make_fake_httpx(handler_quota)
        with mock.patch.object(mr, "httpx", fake_q):
            self.assertTrue(
                asyncio.run(router.send_email("u@e.com", "s", "<p/>", "t", env=env, now=_ts(2026, 12, 28)))
            )
        self.assertEqual([c["url"].split("/")[2] for c in calls_q], ["api.smtp2go.com", "api.brevo.com"])
        self.assertEqual(router.health_status(env, now=_ts(2026, 12, 29))["channels"]["smtp2go"]["status"], "quota_exhausted")
        self.assertEqual(router.health_status(env, now=_ts(2027, 1, 1))["channels"]["smtp2go"]["status"], "ready")

        # Auth error in HTTP 200 payload cools down smtp2go and fails over to brevo
        r_auth = mr.MailRouter(state_path=None)
        fake_a, calls_a = _make_fake_httpx(
            lambda u, h, b: _FakeResponse(
                200,
                {"error": "Sender domain is not verified", "error_code": "E_Sender"},
            )
            if "smtp2go" in u
            else _FakeResponse(200, {"messageId": "ok"})
        )
        with mock.patch.object(mr, "httpx", fake_a):
            self.assertTrue(
                asyncio.run(r_auth.send_email("u@e.com", "s", "<p/>", "t", env=env, now=_ts(2026, 12, 28)))
            )
        self.assertEqual([c["url"].split("/")[2] for c in calls_a], ["api.smtp2go.com", "api.brevo.com"])
        self.assertEqual(r_auth.health_status(env, now=_ts(2026, 12, 28))["channels"]["smtp2go"]["status"], "cooldown")

    def test_round_robin_mode_two_and_three_channels(self) -> None:
        env2 = {
            "RESEND_API_KEY": "r1",
            "BREVO_API_KEY": "b1",
            "MAIL_ROUTING_MODE": "round_robin",
            "MAIL_PROVIDER_ORDER": "resend,brevo",
        }
        r2 = mr.MailRouter(state_path=None)
        fake_httpx, calls = _make_fake_httpx(lambda u, h, b: _FakeResponse(200, {"id": "ok"}))
        with mock.patch.object(mr, "httpx", fake_httpx):
            for _ in range(4):
                self.assertTrue(asyncio.run(r2.send_email("u@e.com", "s", "<p/>", "t", env=env2, now=_ts(2026, 12, 28))))
        hosts = [c["url"].split("/")[2] for c in calls]
        self.assertEqual(hosts, ["api.resend.com", "api.brevo.com", "api.resend.com", "api.brevo.com"])

        env3 = {
            "RESEND_API_KEY": "r1",
            "BREVO_API_KEY": "b1",
            "MAILJET_API_KEY": "mk",
            "MAILJET_API_SECRET": "ms",
            "MAIL_ROUTING_MODE": "round_robin",
            "MAIL_PROVIDER_ORDER": "resend,brevo,mailjet",
        }
        r3 = mr.MailRouter(state_path=None)
        fake_httpx3, calls3 = _make_fake_httpx(
            lambda u, h, b: _FakeResponse(200, {"Messages": [{"Status": "success"}]})
        )
        with mock.patch.object(mr, "httpx", fake_httpx3):
            for _ in range(4):
                self.assertTrue(asyncio.run(r3.send_email("u@e.com", "s", "<p/>", "t", env=env3, now=_ts(2026, 12, 28))))
        hosts3 = [c["url"].split("/")[2] for c in calls3]
        self.assertEqual(
            hosts3,
            ["api.resend.com", "api.brevo.com", "api.mailjet.com", "api.resend.com"],
        )

    def test_failover_on_5xx_network_auth_and_mailjet_200_error(self) -> None:
        env = {
            "RESEND_API_KEY": "r1",
            "BREVO_API_KEY": "b1",
            "MAILJET_API_KEY": "mk",
            "MAILJET_API_SECRET": "ms",
        }
        router = mr.MailRouter(state_path=None)

        def handler(url, headers, body):
            if "resend" in url:
                return _FakeResponse(503, text="service unavailable")
            if "brevo" in url:
                return RuntimeError("network timeout")
            return _FakeResponse(200, {"Messages": [{"Status": "success"}]})

        fake_httpx, calls = _make_fake_httpx(handler)
        with mock.patch.object(mr, "httpx", fake_httpx):
            self.assertTrue(asyncio.run(router.send_email("u@e.com", "s", "<p/>", "t", env=env, now=_ts(2026, 12, 28))))
        self.assertEqual(len(calls), 3)
        hs = router.health_status(env, now=_ts(2026, 12, 28))
        self.assertEqual(hs["channels"]["resend"]["status"], "cooldown")
        self.assertEqual(hs["channels"]["brevo"]["status"], "cooldown")
        self.assertEqual(hs["channels"]["mailjet"]["status"], "ready")

        # Mailjet HTTP 200 with Status=error fails over to Brevo (after auth cooldown on Resend)
        r_mj = mr.MailRouter(state_path=None)
        env_mr = {"MAILJET_API_KEY": "mk", "MAILJET_API_SECRET": "ms", "RESEND_API_KEY": "r1", "MAIL_PROVIDER_ORDER": "mailjet,resend"}

        def handler_mj(url, headers, body):
            if "mailjet" in url:
                return _FakeResponse(
                    200,
                    {"Messages": [{"Status": "error", "Errors": [{"StatusCode": 401, "ErrorMessage": "account under validation"}]}]},
                )
            return _FakeResponse(200, {"id": "ok"})

        fake_httpx_mj, calls_mj = _make_fake_httpx(handler_mj)
        with mock.patch.object(mr, "httpx", fake_httpx_mj):
            self.assertTrue(asyncio.run(r_mj.send_email("u@e.com", "s", "<p/>", "t", env=env_mr, now=_ts(2026, 12, 28))))
        self.assertEqual([c["url"].split("/")[2] for c in calls_mj], ["api.mailjet.com", "api.resend.com"])
        self.assertEqual(r_mj.health_status(env_mr, now=_ts(2026, 12, 28))["channels"]["mailjet"]["status"], "cooldown")

    def test_local_daily_and_monthly_quota_exhaustion_and_utc_rollover(self) -> None:
        env = {
            "RESEND_API_KEY": "r1",
            "BREVO_API_KEY": "b1",
            "RESEND_DAILY_LIMIT": "1",
            "RESEND_MONTHLY_LIMIT": "2",
            "BREVO_DAILY_LIMIT": "10",
            "MAIL_ROUTING_MODE": "round_robin",
            "MAIL_PROVIDER_ORDER": "resend,brevo",
        }
        router = mr.MailRouter(state_path=None)
        fake_httpx, calls = _make_fake_httpx(lambda u, h, b: _FakeResponse(200, {"id": "ok"}))
        t_day1 = _ts(2026, 12, 28, 10, 0)
        t_day2 = _ts(2026, 12, 29, 10, 0)
        t_day3 = _ts(2026, 12, 30, 10, 0)
        t_next_month = _ts(2027, 1, 1, 1, 0)

        with mock.patch.object(mr, "httpx", fake_httpx):
            # Day 1: resend (1/1 daily), then brevo
            self.assertTrue(asyncio.run(router.send_email("u@e.com", "s", "", "t", env=env, now=t_day1)))
            self.assertTrue(asyncio.run(router.send_email("u@e.com", "s", "", "t", env=env, now=t_day1)))
            self.assertTrue(asyncio.run(router.send_email("u@e.com", "s", "", "t", env=env, now=t_day1)))
            self.assertEqual(
                [c["url"].split("/")[2] for c in calls],
                ["api.resend.com", "api.brevo.com", "api.brevo.com"],
            )
            # Day 2: daily resets, round-robin index=1 picks brevo first, then resend hits 2/2 monthly
            calls.clear()
            self.assertTrue(asyncio.run(router.send_email("u@e.com", "s", "", "t", env=env, now=t_day2)))
            self.assertTrue(asyncio.run(router.send_email("u@e.com", "s", "", "t", env=env, now=t_day2)))
            self.assertEqual(
                [c["url"].split("/")[2] for c in calls],
                ["api.brevo.com", "api.resend.com"],
            )
            # Day 3: still same month, resend skipped due to monthly limit even when round-robin starts at resend
            calls.clear()
            self.assertTrue(asyncio.run(router.send_email("u@e.com", "s", "", "t", env=env, now=t_day3)))
            self.assertTrue(asyncio.run(router.send_email("u@e.com", "s", "", "t", env=env, now=t_day3)))
            self.assertEqual(
                [c["url"].split("/")[2] for c in calls],
                ["api.brevo.com", "api.brevo.com"],
            )
            # Next month: resend unlocked again (check health_status and send until resend is picked)
            hs_nm = router.health_status(env, now=t_next_month)
            self.assertEqual(hs_nm["channels"]["resend"]["status"], "ready")
            self.assertEqual(hs_nm["channels"]["resend"]["month_used"], 0)
            calls.clear()
            self.assertTrue(asyncio.run(router.send_email("u@e.com", "s", "", "t", env=env, now=t_next_month)))
            self.assertTrue(asyncio.run(router.send_email("u@e.com", "s", "", "t", env=env, now=t_next_month)))
            self.assertIn("api.resend.com", [c["url"].split("/")[2] for c in calls])

    def test_remote_quota_exhaustion_and_burst_retry_after(self) -> None:
        env = {"RESEND_API_KEY": "r1", "BREVO_API_KEY": "b1", "MAILJET_API_KEY": "mk", "MAILJET_API_SECRET": "ms"}
        t0 = _ts(2026, 12, 28, 12, 0)
        router = mr.MailRouter(state_path=None)

        def handler(url, headers, body):
            if "resend" in url:
                return _FakeResponse(429, text='{"name":"monthly_quota_exceeded"}')
            if "brevo" in url:
                return _FakeResponse(402, text='{"code":"not_enough_credits","message":"Not enough credits"}')
            return _FakeResponse(200, {"Messages": [{"Status": "success"}]})

        fake_httpx, calls = _make_fake_httpx(handler)
        with mock.patch.object(mr, "httpx", fake_httpx):
            self.assertTrue(asyncio.run(router.send_email("u@e.com", "s", "", "t", env=env, now=t0)))
        self.assertEqual(len(calls), 3)
        hs_next_day = router.health_status(env, now=_ts(2026, 12, 29, 1, 0))
        # Resend monthly exhaustion persists across day boundary
        self.assertEqual(hs_next_day["channels"]["resend"]["status"], "quota_exhausted")
        # Brevo daily/credit exhaustion resets on next UTC day
        self.assertEqual(hs_next_day["channels"]["brevo"]["status"], "ready")
        # Next month unlocks Resend
        hs_next_month = router.health_status(env, now=_ts(2027, 1, 1, 0, 1))
        self.assertEqual(hs_next_month["channels"]["resend"]["status"], "ready")

        # Burst 429 with Retry-After uses short cooldown (NOT quota exhaustion)
        kind, until_ts = mr.classify_http_failure(
            429,
            '{"name":"rate_limit_exceeded","message":"Too many requests"}',
            {"Retry-After": "45"},
            env={},
            now=t0,
        )
        self.assertEqual(kind, "rate_limit")
        self.assertEqual(until_ts, t0 + 45)

    def test_tier2_cooldown_recovery_and_smtp_fallback(self) -> None:
        env = {"RESEND_API_KEY": "r1", "BREVO_API_KEY": "b1"}
        t0 = _ts(2026, 12, 28, 12, 0)
        router = mr.MailRouter(state_path=None)
        router._record_failure("resend", "transient", t0 + 60, status_code=500, now=t0)
        router._record_failure("brevo", "transient", t0 + 20, status_code=500, now=t0)

        # Tier 2 tries earliest cooldown expiry first (brevo before resend)
        fake_httpx, calls = _make_fake_httpx(lambda u, h, b: _FakeResponse(200, {"id": "ok"}))
        with mock.patch.object(mr, "httpx", fake_httpx):
            self.assertTrue(asyncio.run(router.send_email("u@e.com", "s", "", "t", env=env, now=t0 + 5)))
        self.assertEqual([c["url"].split("/")[2] for c in calls], ["api.brevo.com"])
        self.assertEqual(router.health_status(env, now=t0 + 6)["channels"]["brevo"]["status"], "ready")

        # When HTTP channels are exhausted/fail, SMTP fallback runs
        smtp_env = {
            "RESEND_API_KEY": "r1",
            "RESEND_DAILY_LIMIT": "1",
            "SMTP_HOST": "smtp.example.com",
            "SMTP_USER": "u",
            "SMTP_PASS": "p",
        }
        r_smtp = mr.MailRouter(state_path=None)
        r_smtp._record_success("resend", 200, now=t0)
        with mock.patch.object(mr, "_send_smtp_sync") as smtp_mock:
            self.assertTrue(asyncio.run(r_smtp.send_email("u@e.com", "s", "<p>h</p>", "t", env=smtp_env, now=t0)))
            smtp_mock.assert_called_once()

        # Without SMTP, returns False
        with mock.patch.object(mr, "_send_smtp_sync") as smtp_mock:
            self.assertFalse(
                asyncio.run(
                    r_smtp.send_email(
                        "u@e.com",
                        "s",
                        "<p>h</p>",
                        "t",
                        env={"RESEND_API_KEY": "r1", "RESEND_DAILY_LIMIT": "1"},
                        now=t0,
                    )
                )
            )
            smtp_mock.assert_not_called()

    def test_state_persistence_and_permissions(self) -> None:
        env = {"RESEND_API_KEY": "r1", "BREVO_API_KEY": "b1", "SMTP2GO_API_KEY": "api-s2g-secret"}
        t0 = _ts(2026, 12, 28, 12, 0)
        with tempfile.TemporaryDirectory() as tmp:
            state_file = Path(tmp) / "mail_quota.json"
            r1 = mr.MailRouter(state_path=state_file)
            fake_httpx, _ = _make_fake_httpx(lambda u, h, b: _FakeResponse(200, {"id": "ok"}))
            with mock.patch.object(mr, "httpx", fake_httpx):
                self.assertTrue(asyncio.run(r1.send_email("secret-user@example.com", "OTP 999999", "", "t", env=env, now=t0)))
            self.assertTrue(state_file.exists())
            self.assertEqual(oct(state_file.stat().st_mode & 0o777), "0o600")
            raw = state_file.read_text(encoding="utf-8")
            self.assertNotIn("secret-user@example.com", raw)
            self.assertNotIn("OTP 999999", raw)
            self.assertNotIn("api-s2g-secret", raw)
            self.assertNotIn("r1", raw)

            r2 = mr.MailRouter(state_path=state_file)
            hs = r2.health_status(env, now=t0)
            self.assertEqual(hs["channels"]["brevo"]["day_used"], 1)
            self.assertEqual(hs["channels"]["resend"]["day_used"], 0)
            # In default priority mode, next send stays on brevo
            calls_env = _make_fake_httpx(lambda u, h, b: _FakeResponse(200, {"id": "ok"}))
            with mock.patch.object(mr, "httpx", calls_env[0]):
                self.assertTrue(asyncio.run(r2.send_email("u@e.com", "s", "", "t", env=env, now=t0)))
            self.assertEqual(calls_env[1][0]["url"], "https://api.brevo.com/v3/smtp/email")


class MailRouterWiringContractTests(unittest.TestCase):
    def test_auth_env_deploy_and_ci_wiring(self) -> None:
        auth_src = (SERVER_DIR / "auth.py").read_text(encoding="utf-8")
        self.assertIn("from server import mail_router", auth_src)
        self.assertIn("mail_router.mail_configured()", auth_src)
        self.assertIn("mail_router.configured_providers()", auth_src)
        self.assertIn("mail_router.mail_health_status()", auth_src)
        self.assertIn("mail_router.send_email(", auth_src)
        self.assertIn('sender: str = "noreply"', auth_src)
        self.assertIn('sender="hello"', auth_src)
        self.assertIn("def send_announcement_email(", auth_src)
        self.assertNotIn("https://api.resend.com/emails", auth_src)

        env_ex = (SERVER_DIR / ".env.example").read_text(encoding="utf-8")
        for key in (
            "BREVO_API_KEY=",
            "RESEND_API_KEY=",
            "SMTP2GO_API_KEY=",
            "MAILJET_API_KEY=",
            "MAILJET_API_SECRET=",
            "MAIL_FROM=",
            "MAIL_PROVIDER_ORDER=brevo,resend,smtp2go",
            "MAIL_ROUTING_MODE=priority",
            "SMTP2GO_MONTHLY_LIMIT=1000",
        ):
            self.assertIn(key, env_ex)

        deploy_sh = (SERVER_DIR / "deploy_remote.sh").read_text(encoding="utf-8")
        for key in ("RESEND_API_KEY", "BREVO_API_KEY", "SMTP2GO_API_KEY", "MAILJET_API_KEY", "MAILJET_API_SECRET"):
            self.assertIn(f'"{key}"', deploy_sh)

        vault_src = (SERVER_DIR / "secret_vault.py").read_text(encoding="utf-8")
        self.assertIn('"SMTP2GO_"', vault_src)
        self.assertIn('"SMTP2GO_API_KEY"', vault_src)

        wf_src = (ROOT_DIR / ".github" / "workflows" / "job_deploy_vps.yml").read_text(encoding="utf-8")
        for key in ("BREVO_API_KEY", "SMTP2GO_API_KEY", "MAILJET_API_KEY", "MAILJET_API_SECRET"):
            self.assertIn(f"secrets.{key}", wf_src)
            self.assertNotIn(f"--dart-define={key}=", wf_src)


if __name__ == "__main__":
    unittest.main()
