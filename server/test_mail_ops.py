#!/usr/bin/env python3
"""Pure stdlib unit tests for announcement email template and server/tools/mail_ops.py."""
from __future__ import annotations

import asyncio
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT_DIR))

from server import auth_core as ac  # noqa: E402
from server import mail_router  # noqa: E402
from server.tools import mail_ops  # noqa: E402


class AnnouncementEmailTests(unittest.TestCase):
    def test_render_announcement_email_light_dark_footer_and_xss_escape(self) -> None:
        subj, html_body, text_body = ac.render_announcement_email(
            "版本更新 <script>alert(1)</script>",
            ["第一段 <b>说明</b>", "第二段：感谢使用 OpenCELST。"],
            nickname="Alice & Bob",
            cta_label="查看详情",
            cta_url="https://opencelst.cv/changelog",
        )
        self.assertIn("版本更新", subj)
        self.assertNotIn("<script>", html_body)
        self.assertIn("&lt;script&gt;alert(1)&lt;/script&gt;", html_body)
        self.assertIn("&lt;b&gt;说明&lt;/b&gt;", html_body)
        self.assertIn("Alice &amp; Bob", html_body)
        self.assertIn("prefers-color-scheme: dark", html_body)
        self.assertIn("hello@opencelst.cv", html_body)
        self.assertIn("support@opencelst.cv", html_body)
        self.assertIn("https://opencelst.cv/changelog", html_body)
        self.assertIn("hello@opencelst.cv", text_body)
        self.assertIn("support@opencelst.cv", text_body)
        self.assertIn("查看详情：https://opencelst.cv/changelog", text_body)


class MailOpsTests(unittest.TestCase):
    def test_setup_cloudflare_clones_support_actions_idempotently(self) -> None:
        env = {"CF_API_TOKEN": "cf_tok_dummy", "CF_ZONE_ID": "zone_123"}
        rules = [
            {
                "id": "r_sup",
                "enabled": True,
                "matchers": [{"type": "literal", "field": "to", "value": "support@opencelst.cv"}],
                "actions": [{"type": "forward", "value": ["a@example.com", "b@example.com"]}],
            },
            {
                "id": "r_nr",
                "enabled": True,
                "matchers": [{"type": "literal", "field": "to", "value": "noreply@opencelst.cv"}],
                "actions": [{"type": "forward", "value": ["b@example.com", "a@example.com"]}],
            },
        ]
        calls: list[tuple[str, str, dict | None]] = []

        def fake_http(method, url, *, headers, body=None, timeout=20.0):
            calls.append((method, url, body))
            if method == "GET":
                return 200, {"success": True, "result": rules}
            return 200, {"success": True, "result": body}

        res = mail_ops.setup_cloudflare_routing(env, http_fn=fake_http)
        self.assertTrue(res["ok"])
        self.assertEqual(res["results"]["noreply@opencelst.cv"], "unchanged")
        self.assertEqual(res["results"]["hello@opencelst.cv"], "created")
        self.assertEqual(len(calls), 2)
        self.assertEqual(calls[1][0], "POST")
        created_body = calls[1][2] or {}
        self.assertEqual(
            created_body["matchers"],
            [{"type": "literal", "field": "to", "value": "hello@opencelst.cv"}],
        )
        self.assertEqual(
            created_body["actions"],
            [{"type": "forward", "value": ["a@example.com", "b@example.com"]}],
        )

    def test_setup_cloudflare_updates_mismatched_rule(self) -> None:
        env = {"CF_API_TOKEN": "cf_tok_dummy", "CF_ZONE_ID": "zone_123"}
        rules = [
            {
                "id": "r_sup",
                "enabled": True,
                "matchers": [{"type": "literal", "field": "to", "value": "support@opencelst.cv"}],
                "actions": [{"type": "forward", "value": ["a@example.com"]}],
            },
            {
                "id": "r_nr",
                "enabled": True,
                "matchers": [{"type": "literal", "field": "to", "value": "noreply@opencelst.cv"}],
                "actions": [{"type": "forward", "value": ["old@example.com"]}],
            },
            {
                "id": "r_hl",
                "enabled": False,
                "matchers": [{"type": "literal", "field": "to", "value": "hello@opencelst.cv"}],
                "actions": [{"type": "forward", "value": ["a@example.com"]}],
            },
        ]
        calls: list[tuple[str, str]] = []

        def fake_http(method, url, *, headers, body=None, timeout=20.0):
            calls.append((method, url))
            if method == "GET":
                return 200, {"success": True, "result": rules}
            return 200, {"success": True, "result": body}

        res = mail_ops.setup_cloudflare_routing(env, http_fn=fake_http)
        self.assertTrue(res["ok"])
        self.assertEqual(res["results"]["noreply@opencelst.cv"], "updated")
        self.assertEqual(res["results"]["hello@opencelst.cv"], "updated")
        self.assertEqual(calls[1][0], "PUT")
        self.assertTrue(calls[1][1].endswith("/r_nr"))
        self.assertEqual(calls[2][0], "PUT")
        self.assertTrue(calls[2][1].endswith("/r_hl"))

    def test_setup_providers_verifies_resend_and_registers_brevo_senders(self) -> None:
        env = {"RESEND_API_KEY": "Bearer rs_dummy", "BREVO_API_KEY": "bv_dummy"}
        calls: list[tuple[str, str, dict | None]] = []

        def fake_http(method, url, *, headers, body=None, timeout=20.0):
            calls.append((method, url, body))
            if "resend.com/domains" in url:
                return 200, {"data": [{"name": "opencelst.cv", "status": "verified"}]}
            if "brevo.com/v3/senders" in url and method == "GET":
                return 200, {
                    "senders": [
                        {"email": "support@opencelst.cv", "active": True},
                        {"email": "noreply@opencelst.cv", "active": True},
                    ]
                }
            if "brevo.com/v3/senders" in url and method == "POST":
                return 201, {"id": 99}
            return 404, {}

        res = mail_ops.setup_providers(env, http_fn=fake_http)
        self.assertTrue(res["ok"])
        self.assertTrue(res["resend"]["ok"])
        self.assertEqual(res["resend"]["status"], "verified")
        self.assertTrue(res["brevo"]["ok"])
        self.assertEqual(res["brevo"]["results"]["noreply@opencelst.cv"], "exists_active")
        self.assertEqual(res["brevo"]["results"]["hello@opencelst.cv"], "created")
        posts = [c for c in calls if c[0] == "POST"]
        self.assertEqual(len(posts), 1)
        self.assertEqual(posts[0][2], {"name": "OpenCELST", "email": "hello@opencelst.cv"})

    def test_smoke_test_sends_three_distinct_roles(self) -> None:
        env = {"RESEND_API_KEY": "rs_dummy"}
        sent_calls: list[dict] = []

        class _FakeRouter:
            async def send_email(self, to_email, subject, html_body, text_body, **kwargs):
                sent_calls.append(
                    {
                        "to": to_email,
                        "subject": subject,
                        "sender": kwargs.get("sender"),
                        "provider": kwargs.get("provider"),
                    }
                )
                return True

        res = asyncio.run(
            mail_ops.run_smoke_test(
                "tester@example.com",
                env=env,
                provider="resend",
                router=_FakeRouter(),
            )
        )
        self.assertTrue(res["ok"])
        self.assertEqual(len(sent_calls), 3)
        self.assertEqual([c["sender"] for c in sent_calls], ["noreply", "hello", "support"])
        self.assertTrue(all(c["provider"] == "resend" for c in sent_calls))
        self.assertEqual(
            [r["sender"] for r in res["results"]],
            [
                "OpenCELST <noreply@opencelst.cv>",
                "OpenCELST <hello@opencelst.cv>",
                "OpenCELST Support <support@opencelst.cv>",
            ],
        )
        self.assertTrue(all(r["reply_to"] == "support@opencelst.cv" for r in res["results"]))

    def test_setup_providers_verifies_smtp2go_domain_and_adds_if_missing(self) -> None:
        env = {
            "RESEND_API_KEY": "rs_dummy",
            "BREVO_API_KEY": "bv_dummy",
            "SMTP2GO_API_KEY": "api-s2g-secret-val",
        }
        calls: list[tuple[str, str, dict | None]] = []

        def fake_http(method, url, *, headers, body=None, timeout=20.0):
            calls.append((method, url, body))
            if "resend.com/domains" in url:
                return 200, {"data": [{"name": "opencelst.cv", "status": "verified"}]}
            if "brevo.com/v3/senders" in url:
                return 200, {
                    "senders": [
                        {"email": "noreply@opencelst.cv", "active": True},
                        {"email": "hello@opencelst.cv", "active": True},
                    ]
                }
            if "smtp2go.com/v3/domain/view" in url:
                return 200, {"data": []}
            if "smtp2go.com/v3/domain/add" in url:
                return 200, {
                    "data": [
                        {
                            "domain": "opencelst.cv",
                            "verified": False,
                            "dkim_selector": "s12345",
                            "returnpath_subdomain": "em12345",
                            "tracking_subdomain": "link",
                        }
                    ]
                }
            if "smtp2go.com/v3/domain/verify" in url:
                return 200, {"data": [{"domain": "opencelst.cv", "verified": True}]}
            return 404, {}

        res = mail_ops.setup_providers(env, http_fn=fake_http)
        self.assertTrue(res["ok"])
        self.assertTrue(res["smtp2go"]["configured"])
        self.assertTrue(res["smtp2go"]["verified"])
        self.assertNotIn("api-s2g-secret-val", json.dumps(res))
        self.assertEqual(
            [r["content"] for r in res["smtp2go"]["cname_records"]],
            ["return.smtp2go.net", "dkim.smtp2go.net", "track.smtp2go.net"],
        )
        urls = [c[1] for c in calls]
        self.assertIn("https://api.smtp2go.com/v3/domain/add", urls)
        self.assertIn("https://api.smtp2go.com/v3/domain/verify", urls)

    def test_setup_smtp2go_dns_upserts_cnames_and_merges_duplicate_spf(self) -> None:
        env = {
            "SMTP2GO_API_KEY": "api-s2g-secret-val",
            "CF_API_TOKEN": "cf_tok_dummy",
            "CF_ZONE_ID": "zone_123",
        }
        existing_dns = [
            {
                "id": "c_rp",
                "type": "CNAME",
                "name": "em12345.opencelst.cv",
                "content": "wrong.example.net",
                "proxied": True,
            },
            {
                "id": "t_spf1",
                "type": "TXT",
                "name": "opencelst.cv",
                "content": "v=spf1 include:_spf.mx.cloudflare.net ~all",
            },
            {
                "id": "t_spf2",
                "type": "TXT",
                "name": "opencelst.cv",
                "content": "v=spf1 include:spf.mailjet.com include:_spf.mx.cloudflare.net ~all",
            },
        ]
        calls: list[tuple[str, str, dict | None]] = []

        def fake_http(method, url, *, headers, body=None, timeout=20.0):
            calls.append((method, url, body))
            if "smtp2go.com/v3/domain/view" in url:
                return 200, {
                    "data": [
                        {
                            "domain": "opencelst.cv",
                            "verified": False,
                            "dkim_selector": "s12345",
                            "returnpath_subdomain": "em12345",
                            "tracking_subdomain": "link",
                        }
                    ]
                }
            if "smtp2go.com/v3/domain/verify" in url:
                return 200, {"data": [{"domain": "opencelst.cv", "verified": True}]}
            if "dns_records?per_page=100" in url and method == "GET":
                return 200, {"success": True, "result": existing_dns}
            return 200, {"success": True, "result": body or {}}

        res = mail_ops.setup_smtp2go_dns(env, http_fn=fake_http)
        self.assertTrue(res["ok"])
        self.assertTrue(res["verified"])
        self.assertEqual(res["dns"]["em12345.opencelst.cv"], "updated")
        self.assertEqual(res["dns"]["s12345._domainkey.opencelst.cv"], "created")
        self.assertEqual(res["dns"]["link.opencelst.cv"], "created")
        self.assertEqual(res["spf"]["action"], "merged")
        self.assertEqual(res["spf"]["deleted"], 1)
        self.assertEqual(
            res["spf"]["merged"],
            "v=spf1 include:_spf.mx.cloudflare.net include:spf.mailjet.com ~all",
        )
        # All SMTP2GO CNAME records must be DNS-only (proxied=False)
        cname_writes = [c for c in calls if c[2] and c[2].get("type") == "CNAME"]
        self.assertEqual(len(cname_writes), 3)
        self.assertTrue(all(c[2]["proxied"] is False for c in cname_writes))
        # Redundant SPF deleted
        self.assertTrue(any(c[0] == "DELETE" and c[1].endswith("/t_spf2") for c in calls))
        self.assertNotIn("api-s2g-secret-val", json.dumps(res))
        self.assertNotIn("cf_tok_dummy", json.dumps(res))

    def test_save_smtp2go_key_writes_0600_without_echo(self) -> None:
        secret_val = "api-s2g-super-secret-value-12345"
        with tempfile.TemporaryDirectory() as tmp:
            vault = Path(tmp) / "secrets.env"
            res = mail_ops.save_smtp2go_key(secret_val, target_path=vault)
            self.assertTrue(res["ok"])
            self.assertNotIn(secret_val, json.dumps(res))
            self.assertEqual(oct(vault.stat().st_mode & 0o777), "0o600")
            content = vault.read_text(encoding="utf-8")
            self.assertIn(f"SMTP2GO_API_KEY={secret_val}", content)
            self.assertIn("MAIL_PROVIDER_ORDER=brevo,resend,smtp2go", content)
            self.assertIn("MAIL_ROUTING_MODE=priority", content)

    def test_run_failover_test_and_smtp2go_smoke_test(self) -> None:
        env = {
            "BREVO_API_KEY": "bv_dummy",
            "RESEND_API_KEY": "rs_dummy",
            "SMTP2GO_API_KEY": "api-s2g-dummy",
        }
        router = mail_router.MailRouter(state_path=None)
        fake_calls: list[dict] = []

        class _FakeClient:
            def __init__(self, **kwargs):
                pass

            async def __aenter__(self):
                return self

            async def __aexit__(self, *args):
                return False

            async def post(self, url, headers=None, json=None):
                fake_calls.append({"url": url, "headers": headers, "json": json})
                return type(
                    "_Resp",
                    (),
                    {
                        "status_code": 200,
                        "headers": {},
                        "text": '{"data":{"succeeded":1,"failed":0,"failures":[]}}',
                        "json": lambda self: {"data": {"succeeded": 1, "failed": 0, "failures": []}},
                    },
                )()

        import types

        with mock.patch.object(mail_router, "httpx", types.SimpleNamespace(AsyncClient=_FakeClient)):
            res = asyncio.run(mail_ops.run_failover_test("tester@example.com", env=env, router=router))
        self.assertTrue(res["ok"])
        self.assertTrue(res["smtp2go_direct_ok"])
        self.assertTrue(res["failover_to_smtp2go_ok"])
        self.assertEqual(len(fake_calls), 2)
        self.assertTrue(all("api.smtp2go.com" in c["url"] for c in fake_calls))

        # Smoke test accepts smtp2go provider pinning
        sent_calls: list[dict] = []

        class _FakeRouter:
            async def send_email(self, to_email, subject, html_body, text_body, **kwargs):
                sent_calls.append(kwargs)
                return True

        sm = asyncio.run(mail_ops.run_smoke_test("t@e.com", env=env, provider="smtp2go", router=_FakeRouter()))
        self.assertTrue(sm["ok"])
        self.assertTrue(all(c.get("provider") == "smtp2go" for c in sent_calls))

    def test_setup_cloudflare_missing_creds_fails_cleanly_without_secrets(self) -> None:
        res = mail_ops.setup_cloudflare_routing({})
        self.assertFalse(res["ok"])
        self.assertIn("missing CF_API_TOKEN", res["error"])


if __name__ == "__main__":
    unittest.main()
