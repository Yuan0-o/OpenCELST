#!/usr/bin/env python3
"""Edge-case unit tests for server/mail_router.py."""
from __future__ import annotations

import datetime as dt
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from server import mail_router as mr


class _JsonResp:
    def __init__(self, payload: object, raise_json: bool = False) -> None:
        self._payload = payload
        self._raise = raise_json

    def json(self) -> object:
        if self._raise:
            raise ValueError("bad json")
        return self._payload


class MailRouterEdgeTests(unittest.TestCase):
    def test_env_order_mode_creds_and_sender_helpers(self) -> None:
        self.assertEqual(mr._strip_bearer("  Bearer tok123 "), "tok123")
        self.assertEqual(mr._provider_order({}), list(mr.ALL_PROVIDERS))
        self.assertEqual(
            mr._provider_order({"MAIL_PROVIDER_ORDER": "brevo; invalid, resend, brevo"}),
            ["brevo", "resend"],
        )
        self.assertEqual(mr._provider_order({"MAIL_PROVIDER_ORDER": "bad"}), list(mr.ALL_PROVIDERS))
        self.assertEqual(mr._routing_mode({"MAIL_ROUTING_MODE": "rr"}), "round_robin")
        self.assertEqual(mr._routing_mode({}), mr.DEFAULT_ROUTING_MODE)

        self.assertEqual(mr._provider_credentials("resend", {"RESEND_API_KEY": "Bearer rk"}), {"api_key": "rk"})
        self.assertEqual(mr._provider_credentials("brevo", {"BREVO_API_KEY": "bk"}), {"api_key": "bk"})
        self.assertEqual(mr._provider_credentials("smtp2go", {"SMTP2GO_API_KEY": "Bearer sk"}), {"api_key": "sk"})
        self.assertIsNone(mr._provider_credentials("mailjet", {"MAILJET_API_KEY": "mk"}))
        self.assertEqual(
            mr._provider_credentials("mailjet", {"MAILJET_API_KEY": "mk", "MAILJET_SECRET_KEY": "ms"}),
            {"api_key": "mk", "api_secret": "ms"},
        )
        self.assertIsNone(mr._provider_credentials("unknown", {}))

        self.assertTrue(mr._smtp_configured({"SMTP_HOST": "h", "SMTP_USER": "u", "SMTP_PASS": "p"}))
        self.assertFalse(mr._smtp_configured({"SMTP_HOST": "h"}))

        info_noreply = mr.resolve_sender_info("noreply", env={})
        self.assertIn("noreply@opencelst.cv", info_noreply["from_email"])
        info_hello = mr.resolve_sender_info("hello", env={"MAIL_FROM_HELLO": "Hello <hello@opencelst.cv>"})
        self.assertEqual(info_hello["from_email"], "hello@opencelst.cv")
        info_support = mr.resolve_sender_info("support", env={})
        self.assertEqual(info_support["from_email"], "support@opencelst.cv")
        info_custom = mr.resolve_sender_info("Custom <custom@opencelst.cv>", reply_to="r@opencelst.cv", env={})
        self.assertEqual(info_custom["from_email"], "custom@opencelst.cv")
        self.assertEqual(info_custom["reply_to"], "r@opencelst.cv")

    def test_time_retry_classify_and_build_requests(self) -> None:
        dec_ts = dt.datetime(2026, 12, 31, 23, 59, 0, tzinfo=dt.timezone.utc).timestamp()
        next_day = dt.datetime.fromtimestamp(mr.next_utc_day_ts(dec_ts), tz=dt.timezone.utc)
        next_month = dt.datetime.fromtimestamp(mr.next_utc_month_ts(dec_ts), tz=dt.timezone.utc)
        self.assertEqual((next_day.year, next_day.month, next_day.day), (2027, 1, 1))
        self.assertEqual((next_month.year, next_month.month, next_month.day), (2027, 1, 1))

        self.assertEqual(mr._parse_retry_after(None, 60), 60)
        self.assertEqual(mr._parse_retry_after({"Retry-After": "5"}, 60), 15)
        self.assertEqual(mr._parse_retry_after({"retry-after": "99999"}, 60), 3600)
        self.assertEqual(mr._parse_retry_after({"Retry-After": "bad"}, 60), 60)

        kind_m, _ = mr.classify_http_failure(429, "monthly limit reached", now=dec_ts)
        self.assertEqual(kind_m, "quota_monthly")
        kind_d, _ = mr.classify_http_failure(402, "insufficient balance", now=dec_ts)
        self.assertEqual(kind_d, "quota_daily")
        kind_r, _ = mr.classify_http_failure(429, "too many requests", {"Retry-After": "30"}, now=dec_ts)
        self.assertEqual(kind_r, "rate_limit")
        kind_a, _ = mr.classify_http_failure(401, "invalid api key", now=dec_ts)
        self.assertEqual(kind_a, "auth")
        kind_t, _ = mr.classify_http_failure(503, "service unavailable", now=dec_ts)
        self.assertEqual(kind_t, "transient")

        url, hdrs, body = mr._build_request("resend", {"api_key": "rk"}, "u@example.com", "Sub", "<p>hi</p>", "hi", {})
        self.assertEqual(url, "https://api.resend.com/emails")
        self.assertEqual(hdrs["Authorization"], "Bearer rk")
        self.assertEqual(body["to"], ["u@example.com"])

        url, hdrs, body = mr._build_request("brevo", {"api_key": "bk"}, "u@example.com", "Sub", "<p>hi</p>", "hi", {})
        self.assertEqual(url, "https://api.brevo.com/v3/smtp/email")
        self.assertEqual(hdrs["api-key"], "bk")

        url, hdrs, body = mr._build_request("smtp2go", {"api_key": "sk"}, "u@example.com", "Sub", "<p>hi</p>", "hi", {})
        self.assertEqual(hdrs["X-Smtp2go-Api-Key"], "sk")
        self.assertEqual(body["html_body"], "<p>hi</p>")

        url, hdrs, body = mr._build_request(
            "mailjet", {"api_key": "mk", "api_secret": "ms"}, "u@example.com", "Sub", "<p>hi</p>", "hi", {}
        )
        self.assertEqual(url, "https://api.mailjet.com/v3.1/send")
        self.assertTrue(hdrs["Authorization"].startswith("Basic "))

        with self.assertRaises(ValueError):
            mr._build_request("bad", {}, "u@example.com", "S", "", "", {})

    def test_extract_provider_errors_and_state_persistence(self) -> None:
        self.assertIsNone(mr._extract_mailjet_error(_JsonResp({}, raise_json=True)))
        self.assertIsNone(mr._extract_mailjet_error(_JsonResp({"Messages": [{"Status": "success"}]})))
        self.assertEqual(
            mr._extract_mailjet_error(
                _JsonResp({"Messages": [{"Status": "error", "Errors": [{"StatusCode": 401, "ErrorMessage": "bad key"}]}]})
            ),
            (401, "bad key"),
        )

        self.assertIsNone(mr._extract_smtp2go_error(_JsonResp({"data": {"succeeded": 1, "failed": 0}})))
        st_q, _ = mr._extract_smtp2go_error(_JsonResp({"data": {"error": "monthly quota exceeded", "failed": 1}}))
        self.assertEqual(st_q, 429)
        st_a, _ = mr._extract_smtp2go_error(_JsonResp({"data": {"error": "invalid api_key", "failed": 1}}))
        self.assertEqual(st_a, 401)
        st_g, _ = mr._extract_smtp2go_error(_JsonResp({"data": {"succeeded": 0}}))
        self.assertEqual(st_g, 400)

        with tempfile.TemporaryDirectory() as td:
            state_file = Path(td) / "mail_quota.json"
            router = mr.MailRouter(state_path=state_file)
            router._providers["brevo"] = mr._empty_provider_state("2026-12-29", "2026-12")
            router._providers["brevo"]["day_count"] = 7
            router._persist_state_locked()

            reloaded = mr.MailRouter(state_path=state_file)
            self.assertEqual(reloaded._providers["brevo"]["day_count"], 7)

            # Corrupt state file safely ignored
            state_file.write_text("{broken", encoding="utf-8")
            corrupt = mr.MailRouter(state_path=state_file)
            self.assertEqual(corrupt._providers, {})

        with mock.patch("smtplib.SMTP") as m_smtp:
            fake_srv = m_smtp.return_value.__enter__.return_value
            mr._send_smtp_sync(
                "user@example.com",
                "Subject",
                "<p>Hello</p>",
                "Hello",
                env={"SMTP_HOST": "smtp.test", "SMTP_PORT": "587", "SMTP_USER": "u", "SMTP_PASS": "p"},
            )
            fake_srv.send_message.assert_called_once()

    def test_stdlib_fallback_and_top_level_env_passthrough(self) -> None:
        import asyncio
        import io
        import urllib.error

        class _FakeUrlResp:
            def __init__(self, status: int, body: bytes, headers: dict[str, str] | None = None) -> None:
                self.status = status
                self._body = body
                self.headers = headers or {}

            def read(self) -> bytes:
                return self._body

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

        # 1. Success via stdlib urllib when httpx is None
        seen_urls: list[str] = []

        def _urlopen_ok(req, timeout=15.0):
            seen_urls.append(req.full_url)
            return _FakeUrlResp(200, b'{"messageId":"ok"}')

        env = {"BREVO_API_KEY": "bk", "RESEND_API_KEY": "rk"}
        router = mr.MailRouter(state_path=None)
        with mock.patch.object(mr, "httpx", None), \
             mock.patch("urllib.request.urlopen", side_effect=_urlopen_ok):
            ok = asyncio.run(
                router.send_email("u@example.com", "Sub", "<p>hi</p>", "hi", env=env, sender="noreply")
            )
        self.assertTrue(ok)
        self.assertEqual(seen_urls, ["https://api.brevo.com/v3/smtp/email"])

        # 2. 503 HTTPError on Brevo fails over to Resend via stdlib urllib
        seen_urls.clear()

        def _urlopen_failover(req, timeout=15.0):
            seen_urls.append(req.full_url)
            if "brevo" in req.full_url:
                raise urllib.error.HTTPError(
                    req.full_url,
                    503,
                    "Service Unavailable",
                    {"Retry-After": "120"},
                    io.BytesIO(b"service unavailable"),
                )
            return _FakeUrlResp(200, b'{"id":"re_ok"}')

        router2 = mr.MailRouter(state_path=None)
        with mock.patch.object(mr, "httpx", None), \
             mock.patch("urllib.request.urlopen", side_effect=_urlopen_failover):
            ok2 = asyncio.run(
                router2.send_email("u@example.com", "Sub", "<p>hi</p>", "hi", env=env, sender="noreply")
            )
        self.assertTrue(ok2)
        self.assertEqual(
            seen_urls,
            ["https://api.brevo.com/v3/smtp/email", "https://api.resend.com/emails"],
        )

        # 3. Top-level send_email forwards env mapping to _DEFAULT_ROUTER.send_email
        with mock.patch.object(mr._DEFAULT_ROUTER, "send_email", new=mock.AsyncMock(return_value=True)) as m_send:
            ok3 = asyncio.run(
                mr.send_email("u@example.com", "Sub", "<p>hi</p>", "hi", env={"BREVO_API_KEY": "k"}, sender="noreply")
            )
        self.assertTrue(ok3)
        m_send.assert_awaited_once_with(
            "u@example.com",
            "Sub",
            "<p>hi</p>",
            "hi",
            env={"BREVO_API_KEY": "k"},
            sender="noreply",
            reply_to=None,
            provider=None,
        )


if __name__ == "__main__":
    unittest.main(verbosity=2)
