#!/usr/bin/env python3
"""Unit tests for tools/fetch_ci_secrets.py."""
from __future__ import annotations

import io
import json
import os
import secrets
import sys
import tempfile
import unittest
import urllib.error
from pathlib import Path
from unittest import mock

ROOT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT_DIR))
sys.path.insert(0, str(ROOT_DIR / "tools"))

import fetch_ci_secrets as fcs  # noqa: E402
from server import secret_vault as sv  # noqa: E402


class _FakeResp:
    def __init__(self, payload: dict) -> None:
        self._bytes = json.dumps(payload).encode("utf-8")

    def read(self) -> bytes:
        return self._bytes

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False


class FetchCiSecretsTests(unittest.TestCase):
    def test_route_and_signature_parity_with_server(self) -> None:
        key = "ocv_" + secrets.token_urlsafe(40)
        self.assertEqual(fcs.compute_route_id(key), sv.compute_route_id(key))
        body = b'{"scope":"resources"}'
        self.assertEqual(
            fcs.compute_request_signature(
                key,
                timestamp="1700000000",
                nonce="a" * 32,
                scope="resources",
                body_bytes=body,
            ),
            sv.compute_request_signature(
                key,
                timestamp="1700000000",
                nonce="a" * 32,
                scope="resources",
                body_bytes=body,
            ),
        )

    def test_fetch_masks_route_oidc_and_multiline_ssh_key(self) -> None:
        vault_key = "ocv_" + secrets.token_urlsafe(40)
        oidc_tok = "eyJ.oidc.dummy-secret-token"
        pem_val = "-----BEGIN OPENSSH PRIVATE KEY-----\nSECRET_LINE_A\nSECRET_LINE_B\n-----END OPENSSH PRIVATE KEY-----\n"
        captured_reqs = []

        def fake_opener(req, timeout=20):
            captured_reqs.append(req)
            if "actions-oidc.example" in req.full_url:
                return _FakeResp({"value": oidc_tok})
            if "/api/internal/v1/" in req.full_url:
                body = json.loads(req.data.decode("utf-8"))
                self.assertEqual(body["scope"], "vps_deploy")
                self.assertEqual(req.get_header("X-github-oidc-token"), oidc_tok)
                # Ensure master vault key is NEVER sent on the wire
                self.assertNotIn(vault_key, str(dict(req.header_items())))
                self.assertNotIn(vault_key, req.full_url)
                return _FakeResp({
                    "scope": "vps_deploy",
                    "secrets": {
                        "VPS_HOST": "203.0.113.5",
                        "VPS_USER": "root",
                        "VPS_SSH_KEY": pem_val,
                    },
                })
            raise AssertionError(f"Unexpected URL: {req.full_url}")

        with tempfile.TemporaryDirectory() as tmp:
            gh_env = Path(tmp) / "github_env"
            gh_out = Path(tmp) / "github_output"
            stdout = io.StringIO()
            env = {
                "OPENCELST_VAULT_KEY": vault_key,
                "ACTIONS_ID_TOKEN_REQUEST_URL": "https://actions-oidc.example/token",
                "ACTIONS_ID_TOKEN_REQUEST_TOKEN": "req-tok-123",
            }
            with mock.patch.dict(os.environ, env, clear=True), mock.patch.object(
                fcs.urllib.request, "urlopen", side_effect=fake_opener
            ):
                rc = fcs.main(
                    [
                        "--scope",
                        "vps_deploy",
                        "--github-env",
                        str(gh_env),
                        "--github-output",
                        str(gh_out),
                    ],
                    stream=stdout,
                )
            self.assertEqual(rc, 0)
            out_text = stdout.getvalue()
            route_id = fcs.compute_route_id(vault_key)
            self.assertIn(f"::add-mask::{route_id}", out_text)
            self.assertIn(f"::add-mask::{oidc_tok}", out_text)
            self.assertIn("::add-mask::203.0.113.5", out_text)
            self.assertIn("::add-mask::SECRET_LINE_A", out_text)
            self.assertIn("::add-mask::SECRET_LINE_B", out_text)
            # Summary line must list names, never values
            self.assertIn("loaded_keys=VPS_HOST,VPS_SSH_KEY,VPS_USER", out_text)
            self.assertNotIn("SECRET_LINE_A\n", out_text.split("[vault OK]")[1])

            env_content = gh_env.read_text(encoding="utf-8")
            self.assertIn("VPS_HOST<<__OC_EOF_", env_content)
            self.assertIn("VPS_SSH_KEY<<__OC_EOF_", env_content)
            self.assertIn(pem_val, env_content)

            out_content = gh_out.read_text(encoding="utf-8")
            self.assertIn("has_secrets=true", out_content)
            self.assertIn("vps_ready=true", out_content)

    def test_optional_empty_scope_and_retry_on_503(self) -> None:
        vault_key = "ocv_" + secrets.token_urlsafe(40)
        attempts = {"vault": 0}

        def fake_opener(req, timeout=20):
            if "actions-oidc.example" in req.full_url:
                return _FakeResp({"value": "oidc-tok"})
            attempts["vault"] += 1
            if attempts["vault"] == 1:
                raise urllib.error.HTTPError(req.full_url, 503, "unavailable", {}, None)
            return _FakeResp({"scope": "cloudflare_pages", "secrets": {}})

        with tempfile.TemporaryDirectory() as tmp:
            gh_env = Path(tmp) / "github_env"
            gh_out = Path(tmp) / "github_output"
            stdout = io.StringIO()
            env = {
                "OPENCELST_VAULT_KEY": vault_key,
                "ACTIONS_ID_TOKEN_REQUEST_URL": "https://actions-oidc.example/token",
                "ACTIONS_ID_TOKEN_REQUEST_TOKEN": "req-tok-123",
            }
            with mock.patch.dict(os.environ, env, clear=True), mock.patch.object(
                fcs.urllib.request, "urlopen", side_effect=fake_opener
            ), mock.patch.object(fcs.time, "sleep", return_value=None):
                rc = fcs.main(
                    [
                        "--scope",
                        "cloudflare_pages",
                        "--optional",
                        "--github-env",
                        str(gh_env),
                        "--github-output",
                        str(gh_out),
                    ],
                    stream=stdout,
                )
            self.assertEqual(rc, 0)
            self.assertEqual(attempts["vault"], 2)
            self.assertFalse(gh_env.exists())
            self.assertIn("has_secrets=false", gh_out.read_text(encoding="utf-8"))

    def test_error_never_leaks_secret_values(self) -> None:
        vault_key = "ocv_" + secrets.token_urlsafe(40)

        def fail_opener(req, timeout=20):
            if "actions-oidc.example" in req.full_url:
                return _FakeResp({"value": "super-secret-oidc"})
            raise urllib.error.HTTPError(req.full_url, 404, "Not Found", {}, None)

        stderr = io.StringIO()
        stdout = io.StringIO()
        env = {
            "OPENCELST_VAULT_KEY": vault_key,
            "ACTIONS_ID_TOKEN_REQUEST_URL": "https://actions-oidc.example/token",
            "ACTIONS_ID_TOKEN_REQUEST_TOKEN": "req-tok-123",
        }
        with mock.patch.dict(os.environ, env, clear=True), mock.patch.object(
            fcs.urllib.request, "urlopen", side_effect=fail_opener
        ), mock.patch("sys.stderr", stderr):
            rc = fcs.main(["--scope", "resources"], stream=stdout)
        self.assertEqual(rc, 1)
        combined = stderr.getvalue()
        self.assertNotIn(vault_key, combined)
        self.assertNotIn("super-secret-oidc", combined)
        self.assertNotIn(fcs.compute_route_id(vault_key), combined)


if __name__ == "__main__":
    unittest.main()
