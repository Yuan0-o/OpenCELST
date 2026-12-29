#!/usr/bin/env python3
"""Edge-case unit tests for server/secret_vault.py."""
from __future__ import annotations

import base64
import os
import stat
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from server import secret_vault as sv


class SecretVaultEdgeTests(unittest.TestCase):
    def tearDown(self) -> None:
        sv.reset_vault_state_for_tests()

    def test_key_classifiers_env_parsing_and_base64_helpers(self) -> None:
        self.assertTrue(sv.is_forbidden_legacy_key("GEMINI_API_KEY"))
        self.assertFalse(sv.is_forbidden_legacy_key("BREVO_API_KEY"))
        self.assertTrue(sv.is_vault_or_ci_key("VAULT_API_KEY"))
        self.assertTrue(sv.is_vault_or_ci_key("CI_VPS_HOST"))
        self.assertTrue(sv._is_denied_output_key("AUTH_SECRET"))
        self.assertTrue(sv._is_denied_output_key("XF_API_SECRET"))
        self.assertFalse(sv._is_denied_output_key("VPS_HOST"))

        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "secrets.env"
            p.write_text(
                '# header\nFOO=bar\nQUOTED="hello world"\nSINGLE=\'abc\'\nINVALID\n',
                encoding="utf-8",
            )
            self.assertEqual(sv.parse_env_file(p), {"FOO": "bar", "QUOTED": "hello world", "SINGLE": "abc"})
            self.assertEqual(sv.parse_env_file(Path(td) / "missing.env"), {})
            self.assertEqual(sv.resolve_vault_path(p), p)
            with mock.patch.dict(os.environ, {"OPENCELST_SECRETS_FILE": str(p)}):
                self.assertEqual(sv.resolve_vault_path(), p)

            out = Path(td) / "sub" / "vault.env"
            sv._write_env_file_atomic(out, "K=V\n")
            self.assertEqual(out.read_text(encoding="utf-8"), "K=V\n")
            mode = stat.S_IMODE(os.stat(out).st_mode)
            self.assertEqual(mode, 0o600)

        self.assertEqual(sv._encode_b64_if_raw(""), "")
        already_b64 = base64.b64encode(b"hello").decode("ascii")
        self.assertEqual(sv._encode_b64_if_raw(already_b64), already_b64)
        pem = "-----BEGIN PRIVATE KEY-----\nABC\n-----END PRIVATE KEY-----\n"
        enc = sv._encode_b64_if_raw(pem, treat_as_pem_or_multiline=True)
        self.assertEqual(sv._decode_b64_value(enc), pem)
        self.assertEqual(sv._decode_b64_value(""), "")
        self.assertEqual(sv._format_env_value("plain"), "plain")
        self.assertEqual(sv._format_env_value("a#b"), '"a#b"')

    def test_crypto_limiter_nonce_cache_and_vault_file_cache(self) -> None:
        r1 = sv.compute_route_id("k" * 40)
        r2 = sv.compute_route_id("x" * 40)
        self.assertEqual(len(r1), 32)
        self.assertNotEqual(r1, r2)

        sig1 = sv.compute_request_signature("k" * 40, timestamp="1", nonce="n1", scope="vps_deploy", body_bytes=b"{}")
        sig2 = sv.compute_request_signature("k" * 40, timestamp="1", nonce="n2", scope="vps_deploy", body_bytes=b"{}")
        self.assertEqual(len(sig1), 64)
        self.assertNotEqual(sig1, sig2)

        limiter = sv._VaultIpLimiter(fail_limit=2, window_sec=60, ban_sec=30)
        self.assertFalse(limiter.is_banned("1.2.3.4", now=100.0))
        limiter.record_failure("1.2.3.4", now=100.0)
        self.assertFalse(limiter.is_banned("1.2.3.4", now=101.0))
        limiter.record_failure("1.2.3.4", now=102.0)
        self.assertTrue(limiter.is_banned("1.2.3.4", now=110.0))
        self.assertFalse(limiter.is_banned("1.2.3.4", now=135.0))

        nonces = sv._NonceCache(ttl_sec=10)
        self.assertTrue(nonces.check_and_add("AbCd", now=100.0))
        self.assertFalse(nonces.check_and_add("abcd", now=105.0))
        self.assertTrue(nonces.check_and_add("abcd", now=111.0))

        with tempfile.TemporaryDirectory() as td:
            vf = Path(td) / "v.env"
            vf.write_text("A=1\n", encoding="utf-8")
            cache = sv._VaultFileCache()
            self.assertEqual(cache.get(vf), {"A": "1"})
            vf.write_text("A=22\n", encoding="utf-8")
            self.assertEqual(cache.get(vf), {"A": "22"})
            cache.reset()
            self.assertEqual(cache.get(Path(td) / "nope.env"), {})

    def test_resolve_scope_secrets_and_health_status(self) -> None:
        self.assertEqual(sv.resolve_scope_secrets("nonexistent", {}), {})
        ssh_b64 = base64.b64encode(b"KEY-NO-NEWLINE").decode("ascii")
        out = sv.resolve_scope_secrets(
            "vps_deploy",
            {
                "CI_VPS_HOST": "vps.example.com",
                "CI_VPS_SSH_KEY_B64": ssh_b64,
            },
        )
        self.assertEqual(out["VPS_HOST"], "vps.example.com")
        self.assertEqual(out["VPS_USER"], "root")
        self.assertEqual(out["VPS_PORT"], "22")
        self.assertTrue(out["VPS_SSH_KEY"].endswith("\n"))

        with tempfile.TemporaryDirectory() as td:
            vf = Path(td) / "vault.env"
            vf.write_text(f"VAULT_API_KEY={'a' * 40}\nVAULT_REQUIRE_OIDC=0\n", encoding="utf-8")
            with mock.patch.dict(os.environ, {"OPENCELST_SECRETS_FILE": str(vf)}):
                sv.reset_vault_state_for_tests()
                status = sv.vault_health_status()
            self.assertEqual(status, {"enabled": True, "oidc_required": False})


if __name__ == "__main__":
    unittest.main(verbosity=2)
