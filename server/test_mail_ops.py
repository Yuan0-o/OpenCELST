#!/usr/bin/env python3
"""Pure stdlib unit tests for announcement email template and server/tools/mail_ops.py."""
from __future__ import annotations

import asyncio
import json
import shutil
import subprocess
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
    def test_build_email_forwarder_worker_js_rejects_noreply_and_forwards_support_hello(self) -> None:
        targets = mail_ops.parse_forward_targets(None)
        self.assertEqual(
            targets,
            ["yuan47578@gmail.com", "yilec8529@gmail.com", "polesmini1@gmail.com"],
        )
        self.assertEqual(
            mail_ops.parse_forward_targets("yuan47578+yilec8529+polesmini1"),
            ["yuan47578", "yilec8529", "polesmini1"],
        )
        self.assertEqual(
            mail_ops.parse_forward_targets("yuan47578+ops@gmail.com,yilec8529@gmail.com"),
            ["yuan47578+ops@gmail.com", "yilec8529@gmail.com"],
        )
        js = mail_ops.build_email_forwarder_worker_js(targets)
        self.assertIn("noreply@opencelst.cv", js)
        self.assertIn("support@opencelst.cv", js)
        self.assertIn("hello@opencelst.cv", js)
        self.assertIn("yuan47578@gmail.com", js)
        self.assertIn("yilec8529@gmail.com", js)
        self.assertIn("polesmini1@gmail.com", js)
        self.assertIn("Promise.allSettled", js)
        self.assertIn("message.forward(addr)", js)
        self.assertIn("message.setReject(", js)

        node_bin = shutil.which("node")
        if node_bin:
            with tempfile.TemporaryDirectory() as tmp:
                worker_path = Path(tmp) / "worker.mjs"
                worker_path.write_text(js, encoding="utf-8")
                chk = subprocess.run([node_bin, "--check", str(worker_path)], capture_output=True, text=True)
                self.assertEqual(chk.returncode, 0, chk.stderr)
                harness_path = Path(tmp) / "harness.mjs"
                harness_path.write_text(
                    """
import assert from "node:assert/strict";
import worker from "./worker.mjs";

async function runCase(to, failAddrs = []) {
  const forwarded = [];
  let rejected = null;
  const msg = {
    to,
    setReject(reason) { rejected = reason; },
    async forward(addr) {
      if (failAddrs.includes(addr)) throw new Error("unverified:" + addr);
      forwarded.push(addr);
    },
  };
  await worker.email(msg, {}, {});
  return { forwarded, rejected };
}

const rNr = await runCase("OpenCELST <noreply@opencelst.cv>");
assert.deepEqual(rNr.forwarded, []);
assert.ok(rNr.rejected && rNr.rejected.includes("noreply@opencelst.cv"));

const rSup = await runCase("support@opencelst.cv");
assert.equal(rSup.rejected, null);
assert.deepEqual(rSup.forwarded, ["yuan47578@gmail.com", "yilec8529@gmail.com", "polesmini1@gmail.com"]);

const rHel = await runCase("Hello <hello@opencelst.cv>");
assert.equal(rHel.rejected, null);
assert.deepEqual(rHel.forwarded, ["yuan47578@gmail.com", "yilec8529@gmail.com", "polesmini1@gmail.com"]);

const rPartial = await runCase("support@opencelst.cv", ["polesmini1@gmail.com"]);
assert.equal(rPartial.rejected, null);
assert.deepEqual(rPartial.forwarded, ["yuan47578@gmail.com", "yilec8529@gmail.com"]);

const rAllFail = await runCase("support@opencelst.cv", ["yuan47578@gmail.com", "yilec8529@gmail.com", "polesmini1@gmail.com"]);
assert.deepEqual(rAllFail.forwarded, []);
assert.ok(rAllFail.rejected && rAllFail.rejected.includes("Forwarding failed"));

const rUnknown = await runCase("other@opencelst.cv");
assert.deepEqual(rUnknown.forwarded, []);
assert.ok(rUnknown.rejected);
""",
                    encoding="utf-8",
                )
                run = subprocess.run([node_bin, str(harness_path)], capture_output=True, text=True)
                self.assertEqual(run.returncode, 0, run.stderr)

    def test_setup_cloudflare_drops_noreply_and_forwards_support_hello_via_worker(self) -> None:
        env = {"CF_API_TOKEN": "cf_tok_dummy", "CF_ZONE_ID": "zone_123"}
        rules = [
            {
                "id": "r_sup",
                "enabled": True,
                "matchers": [{"type": "literal", "field": "to", "value": "support@opencelst.cv"}],
                "actions": [{"type": "forward", "value": ["yuan47578@gmail.com"]}],
            },
            {
                "id": "r_nr",
                "enabled": True,
                "matchers": [{"type": "literal", "field": "to", "value": "noreply@opencelst.cv"}],
                "actions": [{"type": "worker", "value": ["opencelst-mail-forwarder"]}],
            },
        ]
        http_calls: list[tuple[str, str, dict | None]] = []
        upload_calls: list[tuple[str, list]] = []

        def fake_http(method, url, *, headers, body=None, timeout=20.0):
            http_calls.append((method, url, body))
            if method == "GET" and url.endswith("/zones/zone_123"):
                return 200, {"success": True, "result": {"id": "zone_123", "account": {"id": "acct_999"}}}
            if method == "GET" and "/email/routing/addresses" in url:
                return 200, {
                    "success": True,
                    "result": [
                        {"email": "yuan47578@gmail.com", "verified": "2026-01-01T00:00:00Z"},
                        {"email": "yilec8529@qq.com", "verified": "2026-01-02T00:00:00Z"},
                    ],
                }
            if method == "POST" and url.endswith("/email/routing/addresses"):
                return 200, {"success": True, "result": body}
            if method == "GET" and url.endswith("/email/routing/rules"):
                return 200, {"success": True, "result": rules}
            return 200, {"success": True, "result": body}

        def fake_upload(url, *, headers, parts, timeout=20.0):
            upload_calls.append((url, list(parts)))
            return 200, {"success": True, "result": {"id": "opencelst-mail-forwarder"}}

        res = mail_ops.setup_cloudflare_routing(env, http_fn=fake_http, upload_fn=fake_upload)
        self.assertTrue(res["ok"])
        self.assertEqual(res["drop_mailboxes"], ["noreply@opencelst.cv"])
        self.assertEqual(res["forward_mailboxes"], ["support@opencelst.cv", "hello@opencelst.cv"])
        self.assertEqual(res["noreply_action"], "drop")
        self.assertEqual(res["worker"]["status"], "deployed")
        self.assertTrue(res["worker"]["multi_forward_ready"])
        self.assertEqual(
            res["forward_targets"],
            ["yuan47578@gmail.com", "yilec8529@qq.com", "polesmini1@gmail.com"],
        )
        self.assertEqual(res["destinations"]["yuan47578@gmail.com"], "verified")
        self.assertEqual(res["destinations"]["yilec8529@qq.com"], "verified")
        self.assertEqual(res["destinations"]["polesmini1@gmail.com"], "created_pending_verification")
        self.assertEqual(res["results"]["noreply@opencelst.cv"], "updated_drop")
        self.assertEqual(res["results"]["support@opencelst.cv"], "updated")
        self.assertEqual(res["results"]["hello@opencelst.cv"], "created")

        nr_puts = [c for c in http_calls if c[0] == "PUT" and c[1].endswith("/r_nr")]
        self.assertEqual(len(nr_puts), 1)
        self.assertEqual(nr_puts[0][2]["actions"], [{"type": "drop"}])
        self.assertNotIn("value", nr_puts[0][2]["actions"][0])

        sup_puts = [c for c in http_calls if c[0] == "PUT" and c[1].endswith("/r_sup")]
        self.assertEqual(len(sup_puts), 1)
        self.assertEqual(sup_puts[0][2]["actions"], [{"type": "worker", "value": ["opencelst-mail-forwarder"]}])

        hl_posts = [c for c in http_calls if c[0] == "POST" and c[1].endswith("/email/routing/rules")]
        self.assertEqual(len(hl_posts), 1)
        self.assertEqual(hl_posts[0][2]["matchers"], [{"type": "literal", "field": "to", "value": "hello@opencelst.cv"}])
        self.assertEqual(hl_posts[0][2]["actions"], [{"type": "worker", "value": ["opencelst-mail-forwarder"]}])

        self.assertEqual(len(upload_calls), 1)
        self.assertTrue(upload_calls[0][0].endswith("/accounts/acct_999/workers/scripts/opencelst-mail-forwarder"))
        worker_js = upload_calls[0][1][1][3].decode("utf-8")
        self.assertIn("yilec8529@qq.com", worker_js)
        self.assertIn("polesmini1@gmail.com", worker_js)
        self.assertIn("noreply@opencelst.cv", worker_js)
        self.assertNotIn("cf_tok_dummy", json.dumps(res))

    def test_setup_cloudflare_drop_and_worker_rules_are_idempotent(self) -> None:
        env = {"CF_API_TOKEN": "cf_tok_dummy", "CF_ZONE_ID": "zone_123", "CF_ACCOUNT_ID": "acct_1"}
        rules = [
            {
                "id": "r_nr",
                "enabled": True,
                "matchers": [{"type": "literal", "field": "to", "value": "noreply@opencelst.cv"}],
                "actions": [{"type": "drop", "value": []}],
            },
            {
                "id": "r_sup",
                "enabled": True,
                "matchers": [{"type": "literal", "field": "to", "value": "support@opencelst.cv"}],
                "actions": [{"type": "worker", "value": ["opencelst-mail-forwarder"]}],
            },
            {
                "id": "r_hl",
                "enabled": True,
                "matchers": [{"type": "literal", "field": "to", "value": "hello@opencelst.cv"}],
                "actions": [{"type": "worker", "value": ["opencelst-mail-forwarder"]}],
            },
        ]
        calls: list[tuple[str, str]] = []

        def fake_http(method, url, *, headers, body=None, timeout=20.0):
            calls.append((method, url))
            if "/email/routing/addresses" in url:
                return 200, {"success": True, "result": []}
            if method == "POST" and url.endswith("/email/routing/addresses"):
                return 200, {"success": True, "result": body}
            if method == "GET" and url.endswith("/email/routing/rules"):
                return 200, {"success": True, "result": rules}
            return 200, {"success": True, "result": body}

        def fake_upload(url, *, headers, parts, timeout=20.0):
            return 200, {"success": True, "result": {"id": "opencelst-mail-forwarder"}}

        res = mail_ops.setup_cloudflare_routing(env, dry_run=True, http_fn=fake_http, upload_fn=fake_upload)
        self.assertTrue(res["ok"])
        self.assertEqual(res["results"]["noreply@opencelst.cv"], "unchanged_drop")
        self.assertEqual(res["results"]["support@opencelst.cv"], "unchanged")
        self.assertEqual(res["results"]["hello@opencelst.cv"], "unchanged")
        self.assertEqual([c for c in calls if c[0] != "GET"], [])

    def test_setup_cloudflare_fallback_drops_noreply_and_clones_support_to_hello_only(self) -> None:
        env = {"CF_API_TOKEN": "cf_tok_dummy", "CF_ZONE_ID": "zone_123", "CF_ACCOUNT_ID": "acct_1"}
        rules = [
            {
                "id": "r_sup",
                "enabled": True,
                "matchers": [{"type": "literal", "field": "to", "value": "support@opencelst.cv"}],
                "actions": [{"type": "forward", "value": ["yuan47578@gmail.com"]}],
            },
            {
                "id": "r_nr",
                "enabled": True,
                "matchers": [{"type": "literal", "field": "to", "value": "noreply@opencelst.cv"}],
                "actions": [{"type": "forward", "value": ["yuan47578@gmail.com"]}],
            },
        ]
        calls: list[tuple[str, str, dict | None]] = []

        def fake_http(method, url, *, headers, body=None, timeout=20.0):
            calls.append((method, url, body))
            if "/email/routing/addresses" in url:
                return 403, {"success": False}
            if method == "GET":
                return 200, {"success": True, "result": rules}
            return 200, {"success": True, "result": body}

        def fake_upload_403(url, *, headers, parts, timeout=20.0):
            return 403, {"success": False}

        res = mail_ops.setup_cloudflare_routing(env, http_fn=fake_http, upload_fn=fake_upload_403)
        self.assertTrue(res["ok"])
        self.assertFalse(res["worker"]["multi_forward_ready"])
        self.assertIn("Workers Scripts: Edit", res.get("warning", ""))
        self.assertEqual(res["results"]["noreply@opencelst.cv"], "updated_drop")
        self.assertEqual(res["results"]["hello@opencelst.cv"], "created")
        self.assertNotIn("support@opencelst.cv", res["results"])
        nr_puts = [c for c in calls if c[0] == "PUT" and c[1].endswith("/r_nr")]
        self.assertEqual(len(nr_puts), 1)
        self.assertEqual(nr_puts[0][2]["actions"], [{"type": "drop"}])
        posts = [c for c in calls if c[0] == "POST" and "/rules" in c[1]]
        self.assertEqual(len(posts), 1)
        self.assertEqual(
            posts[0][2]["matchers"],
            [{"type": "literal", "field": "to", "value": "hello@opencelst.cv"}],
        )
        self.assertEqual(
            posts[0][2]["actions"],
            [{"type": "forward", "value": ["yuan47578@gmail.com"]}],
        )

    def test_setup_cloudflare_single_recipient_drops_noreply_and_forwards_support_hello(self) -> None:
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
        calls: list[tuple[str, str, dict | None]] = []

        def fake_http(method, url, *, headers, body=None, timeout=20.0):
            calls.append((method, url, body))
            if method == "GET":
                return 200, {"success": True, "result": rules}
            return 200, {"success": True, "result": body}

        res = mail_ops.setup_cloudflare_routing(env, forward_to="a@example.com", http_fn=fake_http)
        self.assertTrue(res["ok"])
        self.assertEqual(res["results"]["noreply@opencelst.cv"], "updated_drop")
        self.assertEqual(res["results"]["support@opencelst.cv"], "unchanged")
        self.assertEqual(res["results"]["hello@opencelst.cv"], "updated")
        self.assertEqual(calls[1][0], "PUT")
        self.assertTrue(calls[1][1].endswith("/r_nr"))
        self.assertEqual(calls[1][2]["actions"], [{"type": "drop"}])
        self.assertEqual(calls[2][0], "PUT")
        self.assertTrue(calls[2][1].endswith("/r_hl"))

    def test_setup_cloudflare_noreply_reject_mode_and_dry_run(self) -> None:
        env = {"CF_API_TOKEN": "cf_tok_dummy", "CF_ZONE_ID": "zone_123", "CF_ACCOUNT_ID": "acct_1"}
        rules = [
            {
                "id": "r_sup",
                "enabled": True,
                "matchers": [{"type": "literal", "field": "to", "value": "support@opencelst.cv"}],
                "actions": [{"type": "forward", "value": ["yuan47578@gmail.com"]}],
            },
            {
                "id": "r_nr",
                "enabled": True,
                "matchers": [{"type": "literal", "field": "to", "value": "noreply@opencelst.cv"}],
                "actions": [{"type": "drop"}],
            },
        ]
        http_calls: list[tuple[str, str, dict | None]] = []
        upload_calls: list[str] = []

        def fake_http(method, url, *, headers, body=None, timeout=20.0):
            http_calls.append((method, url, body))
            if method == "GET" and "/email/routing/addresses" in url:
                return 200, {"success": True, "result": []}
            if method == "GET" and url.endswith("/email/routing/rules"):
                return 200, {"success": True, "result": rules}
            return 200, {"success": True, "result": body}

        def fake_upload(url, *, headers, parts, timeout=20.0):
            upload_calls.append(url)
            return 200, {"success": True, "result": {"id": "opencelst-mail-forwarder"}}

        dry = mail_ops.setup_cloudflare_routing(
            env,
            dry_run=True,
            noreply_action="reject",
            http_fn=fake_http,
            upload_fn=fake_upload,
        )
        self.assertTrue(dry["ok"])
        self.assertEqual(dry["worker"]["status"], "would_deploy")
        self.assertEqual(dry["results"]["noreply@opencelst.cv"], "would_update_reject")
        self.assertEqual(dry["results"]["support@opencelst.cv"], "would_update")
        self.assertEqual(dry["results"]["hello@opencelst.cv"], "would_create")
        self.assertEqual([c for c in http_calls if c[0] != "GET"], [])
        self.assertEqual(upload_calls, [])

        live = mail_ops.setup_cloudflare_routing(
            env,
            dry_run=False,
            noreply_action="reject",
            http_fn=fake_http,
            upload_fn=fake_upload,
        )
        self.assertTrue(live["ok"])
        self.assertEqual(live["results"]["noreply@opencelst.cv"], "updated_reject")
        nr_puts = [c for c in http_calls if c[0] == "PUT" and c[1].endswith("/r_nr")]
        self.assertEqual(len(nr_puts), 1)
        self.assertEqual(nr_puts[0][2]["actions"], [{"type": "worker", "value": ["opencelst-mail-forwarder"]}])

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
        self.assertEqual(
            res["resend"]["authorized_senders"],
            ["support@opencelst.cv", "noreply@opencelst.cv", "hello@opencelst.cv"],
        )
        self.assertTrue(res["brevo"]["ok"])
        self.assertEqual(res["brevo"]["results"]["support@opencelst.cv"], "created")
        self.assertEqual(res["brevo"]["results"]["noreply@opencelst.cv"], "exists_active")
        self.assertEqual(res["brevo"]["results"]["hello@opencelst.cv"], "created")
        posts = [c for c in calls if c[0] == "POST"]
        self.assertEqual(len(posts), 2)
        self.assertEqual(posts[0][2], {"name": "OpenCELST Support", "email": "support@opencelst.cv"})
        self.assertEqual(posts[1][2], {"name": "OpenCELST", "email": "hello@opencelst.cv"})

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

    def test_smtp2go_nested_domain_schema_and_verify_retries(self) -> None:
        nested_payload = {
            "data": {
                "domains": [
                    {
                        "domain": {
                            "fulldomain": "opencelst.cv",
                            "dkim_selector": "s999",
                            "dkim_expected": "s999.dkim.smtp2go.net",
                            "dkim_verified": False,
                            "rpath_selector": "em999",
                            "returnpath_expected": "return.smtp2go.net",
                            "rpath_verified": False,
                        },
                        "trackers": [
                            {"subdomain": "link", "cname_expected": "track.smtp2go.net"}
                        ],
                    }
                ]
            }
        }
        dom = mail_ops._find_smtp2go_domain(nested_payload, "opencelst.cv")
        self.assertIsNotNone(dom)
        assert dom is not None
        self.assertFalse(mail_ops._is_smtp2go_domain_verified(dom))
        cnames = mail_ops._smtp2go_domain_cnames(dom, "opencelst.cv")
        self.assertEqual(
            [(r["purpose"], r["name"], r["content"]) for r in cnames],
            [
                ("return_path_spf", "em999.opencelst.cv", "return.smtp2go.net"),
                ("dkim", "s999._domainkey.opencelst.cv", "s999.dkim.smtp2go.net"),
                ("tracking", "link.opencelst.cv", "track.smtp2go.net"),
            ],
        )

        verify_attempts = 0
        sleeps: list[float] = []

        def fake_http(method, url, *, headers, body=None, timeout=20.0):
            nonlocal verify_attempts
            if "smtp2go.com/v3/domain/view" in url:
                return 200, nested_payload
            if "dns_records?per_page=100" in url and method == "GET":
                return 200, {"success": True, "result": []}
            if "smtp2go.com/v3/domain/verify" in url:
                verify_attempts += 1
                if verify_attempts < 3:
                    return 200, {
                        "data": {
                            "domains": [
                                {
                                    "domain": {
                                        "fulldomain": "opencelst.cv",
                                        "dkim_verified": True,
                                        "rpath_verified": False,
                                    }
                                }
                            ]
                        }
                    }
                return 200, {
                    "data": {
                        "domains": [
                            {
                                "domain": {
                                    "fulldomain": "opencelst.cv",
                                    "dkim_verified": True,
                                    "rpath_verified": True,
                                }
                            }
                        ]
                    }
                }
            return 200, {"success": True, "result": body or {}}

        res = mail_ops.setup_smtp2go_dns(
            {
                "SMTP2GO_API_KEY": "api-s2g-nested-secret",
                "CF_API_TOKEN": "cf_tok_nested",
                "CF_ZONE_ID": "zone_nested",
            },
            verify_retries=3,
            verify_delay_sec=1.0,
            sleep_fn=sleeps.append,
            http_fn=fake_http,
        )
        self.assertTrue(res["ok"])
        self.assertTrue(res["verified"])
        self.assertEqual(verify_attempts, 3)
        self.assertEqual(sleeps, [1.0, 1.0])
        self.assertEqual(res["dns"]["s999._domainkey.opencelst.cv"], "created")
        self.assertEqual(res["dns"]["em999.opencelst.cv"], "created")
        self.assertEqual(res["dns"]["link.opencelst.cv"], "created")
        self.assertNotIn("api-s2g-nested-secret", json.dumps(res))
        self.assertNotIn("cf_tok_nested", json.dumps(res))

    def test_setup_smtp2go_dns_returns_cnames_on_cf_403_without_leaking_secrets(self) -> None:
        env = {
            "SMTP2GO_API_KEY": "api-s2g-secret-403",
            "CF_API_TOKEN": "cf_tok_secret_403",
            "CF_ZONE_ID": "zone_403",
        }

        def fake_http(method, url, *, headers, body=None, timeout=20.0):
            if "smtp2go.com/v3/domain/view" in url:
                return 200, {
                    "data": [
                        {
                            "domain": "opencelst.cv",
                            "verified": False,
                            "dkim_selector": "s403",
                            "returnpath_subdomain": "em403",
                        }
                    ]
                }
            if "dns_records?per_page=100" in url:
                return 403, {"success": False, "errors": [{"code": 10000, "message": "Authentication error"}]}
            return 500, {}

        res = mail_ops.setup_smtp2go_dns(env, http_fn=fake_http)
        self.assertFalse(res["ok"])
        self.assertIn("http=403", res["error"])
        self.assertEqual(
            [r["name"] for r in res["cname_records"]],
            ["em403.opencelst.cv", "s403._domainkey.opencelst.cv"],
        )
        self.assertEqual(res["cf_errors"], [{"code": 10000, "message": "Authentication error"}])
        dumped = json.dumps(res)
        self.assertNotIn("api-s2g-secret-403", dumped)
        self.assertNotIn("cf_tok_secret_403", dumped)

    def test_run_failover_test_full_chain(self) -> None:
        env = {
            "BREVO_API_KEY": "bv_dummy",
            "RESEND_API_KEY": "rs_dummy",
            "SMTP2GO_API_KEY": "api-s2g-dummy",
        }
        called_urls: list[str] = []

        class _FakeClient:
            def __init__(self, **kwargs):
                pass

            async def __aenter__(self):
                return self

            async def __aexit__(self, *args):
                return False

            async def post(self, url, headers=None, json=None):
                called_urls.append(url)
                if "api.smtp2go.com" in url:
                    payload = {"data": {"succeeded": 1, "failed": 0, "failures": []}}
                else:
                    payload = {"id": "ok"}
                return type(
                    "_Resp",
                    (),
                    {
                        "status_code": 200,
                        "headers": {},
                        "text": _json.dumps(payload),
                        "json": lambda self, p=payload: p,
                    },
                )()

        import types
        _json = json

        with mock.patch.object(mail_router, "httpx", types.SimpleNamespace(AsyncClient=_FakeClient)):
            res = asyncio.run(
                mail_ops.run_failover_test("tester@example.com", env=env, full_chain=True)
            )
        self.assertTrue(res["ok"])
        self.assertTrue(res["brevo_primary_ok"])
        self.assertEqual(res["brevo_primary_provider"], "brevo")
        self.assertTrue(res["failover_to_resend_ok"])
        self.assertEqual(res["failover_to_resend_provider"], "resend")
        self.assertTrue(res["failover_to_smtp2go_ok"])
        self.assertEqual(res["failover_to_smtp2go_provider"], "smtp2go")
        self.assertTrue(res["smtp2go_direct_ok"])
        self.assertEqual(res["smtp2go_direct_provider"], "smtp2go")
        self.assertEqual(len(called_urls), 4)
        self.assertIn("api.brevo.com", called_urls[0])
        self.assertIn("api.resend.com", called_urls[1])
        self.assertIn("api.smtp2go.com", called_urls[2])
        self.assertIn("api.smtp2go.com", called_urls[3])

    def test_setup_providers_surfaces_smtp2go_api_error_without_secrets(self) -> None:
        env = {
            "RESEND_API_KEY": "rs_dummy",
            "BREVO_API_KEY": "bv_dummy",
            "SMTP2GO_API_KEY": "api-s2g-secret-400",
        }

        def fake_http(method, url, *, headers, body=None, timeout=20.0):
            if "api.resend.com/domains" in url:
                return 403, {}
            if "api.brevo.com/v3/senders" in url:
                return 200, {"senders": [{"email": m, "active": True} for m in mail_ops.ALL_MAILBOXES]}
            if "smtp2go.com/v3/domain/view" in url:
                return 400, {
                    "data": {
                        "error_code": "E_ApiResponseCodes_PERMISSION_DENIED",
                        "error": "Permission denied",
                    }
                }
            return 500, {}

        res = mail_ops.setup_providers(env, http_fn=fake_http)
        self.assertFalse(res["ok"])
        self.assertEqual(res["smtp2go"]["status"], "view_domain_http_400")
        self.assertEqual(res["smtp2go"]["api_error_code"], "E_ApiResponseCodes_PERMISSION_DENIED")
        self.assertEqual(res["smtp2go"]["api_error"], "Permission denied")
        dumped = json.dumps(res)
        self.assertNotIn("api-s2g-secret-400", dumped)
        self.assertNotIn("rs_dummy", dumped)
        self.assertNotIn("bv_dummy", dumped)

    def test_setup_cloudflare_missing_creds_fails_cleanly_without_secrets(self) -> None:
        res = mail_ops.setup_cloudflare_routing({})
        self.assertFalse(res["ok"])
        self.assertIn("missing CF_API_TOKEN", res["error"])


if __name__ == "__main__":
    unittest.main()
