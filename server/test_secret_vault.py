#!/usr/bin/env python3
"""Unit tests for server/secret_vault.py and app.py vault/auth hardening."""
from __future__ import annotations

import base64
import importlib
import json
import os
import secrets
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from server import secret_vault as sv

try:
    import jwt  # type: ignore
    from cryptography.hazmat.primitives.asymmetric import rsa  # type: ignore
    from jwt.algorithms import RSAAlgorithm  # type: ignore

    HAS_CRYPTO_JWT = True
except ImportError:
    HAS_CRYPTO_JWT = False

try:
    from fastapi import FastAPI  # type: ignore
    from fastapi.testclient import TestClient  # type: ignore

    HAS_FASTAPI = True
except ImportError:
    HAS_FASTAPI = False


class SecretVaultStorageTests(unittest.TestCase):
    def test_parse_and_reorganize_purges_gemini_and_protects_mode(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            legacy_env = tmp_path / "legacy.env"
            target = tmp_path / "etc_opencelst" / "secrets.env"
            raw_pem = "-----BEGIN OPENSSH PRIVATE KEY-----\nAAAA-dummy-key-line-1\nBBBB-dummy-key-line-2\n-----END OPENSSH PRIVATE KEY-----\n"

            legacy_env.write_text(
                "\n".join([
                    "# old comment",
                    "SPARK_API_KEY=spark-dummy-12345",
                    "XF_KEY_POOL_B64=W3sibmFtZSI6IkEifV0=",
                    "GEMINI_API_KEY=gem-deleted-1",
                    "GEMINI_API_KEY_2=gem-deleted-2",
                    "COARENA_API_KEY=legacy-del-1",
                    "VIMEO_ACCESS_TOKEN=vimeo_keep_me_secret",
                    "EUROPEANA_API_KEY=euro_keep_me_secret",
                    "CUSTOM_FUTURE_TOKEN=keep_future_val",
                    "RESEND_API_KEY=re_keep_me_secret",
                    "export BREVO_API_KEY='bv_keep_me_secret'",
                    "FEEDBACK_GH_TOKEN=ghp_legacy_fb_token",
                    "",
                ]),
                encoding="utf-8",
            )
            bootstrap = {
                "OPENCELST_VAULT_KEY": "ocv_" + "v" * 48,
                "OPENCELST_RESOURCES_TOKEN": "ghp_res_dummy_tok",
                "ANDROID_KEYSTORE_BASE64": "YW5kcm9pZC1rcw==",
                "ANDROID_KEYSTORE_PASSWORD": "ks-pw",
                "ANDROID_KEY_ALIAS": "opencelst",
                "ANDROID_KEY_PASSWORD": "key-pw",
                "VPS_HOST": "203.0.113.10",
                "VPS_USER": "root",
                "VPS_SSH_KEY": raw_pem,
            }

            summary = sv.reorganize_vault_file(
                target,
                legacy_env_path=legacy_env,
                bootstrap_updates=bootstrap,
                remove_legacy_env=True,
            )
            self.assertFalse(legacy_env.exists())
            self.assertTrue(summary["legacy_env_removed"])
            self.assertTrue(summary["vault_key_configured"])
            self.assertEqual(
                summary["removed_legacy_keys"],
                ["COARENA_API_KEY", "GEMINI_API_KEY", "GEMINI_API_KEY_2"],
            )
            self.assertEqual(summary["removed_legacy_count"], 3)

            # Summary must never contain secret values
            summary_json = json.dumps(summary)
            for secret_val in (
                "spark-dummy-12345",
                "gem-deleted-1",
                "vimeo_keep_me_secret",
                "ghp_res_dummy_tok",
                "ocv_" + "v" * 48,
            ):
                self.assertNotIn(secret_val, summary_json)

            self.assertEqual(oct(target.stat().st_mode & 0o777), "0o600")
            self.assertEqual(oct(target.parent.stat().st_mode & 0o777), "0o700")

            parsed = sv.parse_env_file(target)
            # Purged legacy keys gone
            for forbidden in ("GEMINI_API_KEY", "GEMINI_API_KEY_2", "COARENA_API_KEY"):
                self.assertNotIn(forbidden, parsed)
            # Runtime keys preserved
            self.assertEqual(parsed["SPARK_API_KEY"], "spark-dummy-12345")
            self.assertEqual(parsed["XF_KEY_POOL_B64"], "W3sibmFtZSI6IkEifV0=")
            self.assertEqual(parsed["VIMEO_ACCESS_TOKEN"], "vimeo_keep_me_secret")
            self.assertEqual(parsed["EUROPEANA_API_KEY"], "euro_keep_me_secret")
            self.assertEqual(parsed["CUSTOM_FUTURE_TOKEN"], "keep_future_val")
            self.assertEqual(parsed["RESEND_API_KEY"], "re_keep_me_secret")
            self.assertEqual(parsed["BREVO_API_KEY"], "bv_keep_me_secret")
            self.assertEqual(parsed["GH_TOKEN"], "ghp_legacy_fb_token")
            self.assertTrue(len(parsed["AUTH_SECRET"]) >= 32)
            self.assertTrue(len(parsed["FEEDBACK_KEY_PEPPER"]) >= 32)

            # CI-only keys mapped & VPS_SSH_KEY base64-encoded
            self.assertEqual(parsed["CI_OPENCELST_RESOURCES_TOKEN"], "ghp_res_dummy_tok")
            self.assertEqual(parsed["CI_ANDROID_KEYSTORE_BASE64"], "YW5kcm9pZC1rcw==")
            decoded_pem = base64.b64decode(parsed["CI_VPS_SSH_KEY_B64"]).decode("utf-8")
            self.assertEqual(decoded_pem, raw_pem)

            # Scope resolution round-trips SSH key cleanly and never leaks runtime keys
            vps_scope = sv.resolve_scope_secrets("vps_deploy", parsed)
            self.assertEqual(vps_scope["VPS_HOST"], "203.0.113.10")
            self.assertEqual(vps_scope["VPS_USER"], "root")
            self.assertEqual(vps_scope["VPS_PORT"], "22")
            self.assertEqual(vps_scope["VPS_SSH_KEY"], raw_pem)
            self.assertNotIn("SPARK_API_KEY", vps_scope)
            self.assertNotIn("VAULT_API_KEY", vps_scope)

            # Section formatting present
            raw_text = target.read_text(encoding="utf-8")
            self.assertIn("[1] CI Vault Master Key", raw_text)
            self.assertIn("[2] CI-Only Build & Deploy Secrets", raw_text)
            self.assertIn("[3] AI & Speech Services", raw_text)
            self.assertIn("[4] Stock Video & Media APIs", raw_text)
            self.assertIn("[5] Email Delivery Failover", raw_text)
            self.assertIn("[6] Auth, Security & Community Feedback", raw_text)
            self.assertIn("[7] Additional Runtime Keys", raw_text)

    def test_newer_legacy_env_overrides_older_vault_and_spark_ws_keys_runtime_only(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            target = tmp_path / "secrets.env"
            legacy_env = tmp_path / "server.env"
            target.write_text(
                "\n".join([
                    "SPARK_APP_ID=old_app",
                    "SPARK_API_KEY=old_key",
                    "SPARK_API_SECRET=old_sec",
                    "VIMEO_ACCESS_TOKEN=keep_vimeo",
                    "",
                ]),
                encoding="utf-8",
            )
            legacy_env.write_text(
                "\n".join([
                    "SPARK_APP_ID=new_app",
                    "SPARK_API_KEY=new_key",
                    "SPARK_API_SECRET=new_sec",
                    "",
                ]),
                encoding="utf-8",
            )
            now = time.time()
            os.utime(target, (now - 100, now - 100))
            os.utime(legacy_env, (now, now))

            sv.reorganize_vault_file(target, legacy_env_path=legacy_env)
            parsed = sv.parse_env_file(target)
            self.assertEqual(parsed["SPARK_APP_ID"], "new_app")
            self.assertEqual(parsed["SPARK_API_KEY"], "new_key")
            self.assertEqual(parsed["SPARK_API_SECRET"], "new_sec")
            self.assertEqual(parsed["VIMEO_ACCESS_TOKEN"], "keep_vimeo")

            with mock.patch.dict(os.environ, {}, clear=True):
                loaded = sv.load_runtime_env(target)
                self.assertIn("SPARK_APP_ID", loaded)
                self.assertIn("SPARK_API_SECRET", loaded)
                self.assertEqual(os.environ.get("SPARK_APP_ID"), "new_app")

    def test_load_runtime_env_excludes_vault_ci_and_gemini(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            vault = Path(tmp) / "secrets.env"
            vault.write_text(
                "\n".join([
                    "VAULT_API_KEY=ocv_" + "a" * 48,
                    "CI_VPS_SSH_KEY_B64=c2VjcmV0",
                    "CI_OPENCELST_RESOURCES_TOKEN=ghp_ci_only",
                    "GEMINI_API_KEY=gem_ignored",
                    "COARENA_API_KEY=legacy_ignored",
                    "SPARK_API_KEY=spark-runtime-ok",
                    "VIMEO_ACCESS_TOKEN=vimeo-runtime-ok",
                    "EXPLICIT_OVERRIDE=from-file",
                    "",
                ]),
                encoding="utf-8",
            )
            with mock.patch.dict(os.environ, {"EXPLICIT_OVERRIDE": "from-proc"}, clear=True):
                loaded = sv.load_runtime_env(vault)
                self.assertIn("SPARK_API_KEY", loaded)
                self.assertIn("VIMEO_ACCESS_TOKEN", loaded)
                self.assertEqual(os.environ.get("SPARK_API_KEY"), "spark-runtime-ok")
                self.assertEqual(os.environ.get("VIMEO_ACCESS_TOKEN"), "vimeo-runtime-ok")
                self.assertEqual(os.environ.get("EXPLICIT_OVERRIDE"), "from-proc")
                for excluded in (
                    "VAULT_API_KEY",
                    "CI_VPS_SSH_KEY_B64",
                    "CI_OPENCELST_RESOURCES_TOKEN",
                    "GEMINI_API_KEY",
                    "COARENA_API_KEY",
                ):
                    self.assertNotIn(excluded, os.environ)

    def test_runtime_aliases_canonicalized_and_mirrored_safely(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            target = tmp_path / "secrets.env"
            target.write_text(
                "\n".join([
                    "XF_APPID=87067154",
                    "XF_APIKEY=alias_xf_key",
                    "XF_APISECRET=alias_xf_sec",
                    "",
                ]),
                encoding="utf-8",
            )
            # load_runtime_env mirrors alias -> canonical when canonical is absent
            with mock.patch.dict(os.environ, {}, clear=True):
                loaded = sv.load_runtime_env(target)
                self.assertIn("XF_APP_ID", loaded)
                self.assertEqual(os.environ.get("XF_APP_ID"), "87067154")
                self.assertEqual(os.environ.get("XF_API_KEY"), "alias_xf_key")
                self.assertEqual(os.environ.get("XF_API_SECRET"), "alias_xf_sec")

            # reorganize_vault_file canonicalizes aliases into section [3]
            sv.reorganize_vault_file(target)
            parsed = sv.parse_env_file(target)
            self.assertEqual(parsed.get("XF_APP_ID"), "87067154")
            self.assertEqual(parsed.get("XF_API_KEY"), "alias_xf_key")
            self.assertEqual(parsed.get("XF_API_SECRET"), "alias_xf_sec")
            self.assertNotIn("XF_APPID", parsed)

            # Distinct canonical + alias values are both preserved so neither credential is lost
            target_both = tmp_path / "secrets_both.env"
            target_both.write_text(
                "\n".join([
                    "XF_APP_ID=old_app_id",
                    "XF_APPID=87067154",
                    "SPARK_APP_ID=same_spark",
                    "SPARK_APPID=same_spark",
                    "",
                ]),
                encoding="utf-8",
            )
            sv.reorganize_vault_file(target_both)
            parsed_both = sv.parse_env_file(target_both)
            self.assertEqual(parsed_both.get("XF_APP_ID"), "old_app_id")
            self.assertEqual(parsed_both.get("XF_APPID"), "87067154")
            self.assertEqual(parsed_both.get("SPARK_APP_ID"), "same_spark")
            self.assertNotIn("SPARK_APPID", parsed_both)

            # Both canonical and alias remain blocked from CI vault responses
            for k in ("XF_APP_ID", "XF_APPID", "SPARK_APP_ID", "SPARK_APPID"):
                self.assertTrue(sv._is_denied_output_key(k), f"{k} should be denied in CI vault output")

    def test_mail_from_legacy_migration_and_role_env_deny_list(self) -> None:
        for k in (
            "MAIL_FROM",
            "MAIL_FROM_NOREPLY",
            "MAIL_FROM_HELLO",
            "MAIL_FROM_SUPPORT",
            "MAIL_REPLY_TO",
            "MAIL_FORWARD_TO",
        ):
            self.assertTrue(sv._is_denied_output_key(k), f"{k} must never be exported via CI vault")

        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "secrets.env"
            target.write_text(
                "MAIL_FROM=OpenCELST Support <support@opencelst.cv>\n"
                "MAIL_FORWARD_TO=yuan47578@gmail.com,yilec8529@gmail.com,polesmini1@gmail.com\n",
                encoding="utf-8",
            )
            sv.reorganize_vault_file(target)
            parsed = sv.parse_env_file(target)
            self.assertEqual(parsed.get("MAIL_FROM"), "OpenCELST <noreply@opencelst.cv>")
            self.assertEqual(
                parsed.get("MAIL_FORWARD_TO"),
                "yuan47578@gmail.com,yilec8529@gmail.com,polesmini1@gmail.com",
            )

    def test_mail_provider_order_legacy_migration(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            for legacy_val in ("resend,brevo,mailjet", "resend,brevo", "resend, brevo, mailjet"):
                target = Path(tmp) / "secrets.env"
                target.write_text(f"MAIL_PROVIDER_ORDER={legacy_val}\n", encoding="utf-8")
                sv.reorganize_vault_file(target)
                parsed = sv.parse_env_file(target)
                self.assertEqual(parsed.get("MAIL_PROVIDER_ORDER"), "brevo,resend,smtp2go,mailjet")

            # Custom non-legacy order must be preserved untouched.
            custom = Path(tmp) / "custom.env"
            custom.write_text("MAIL_PROVIDER_ORDER=mailjet,brevo,resend\n", encoding="utf-8")
            sv.reorganize_vault_file(custom)
            self.assertEqual(
                sv.parse_env_file(custom).get("MAIL_PROVIDER_ORDER"),
                "mailjet,brevo,resend",
            )


@unittest.skipUnless(HAS_CRYPTO_JWT and HAS_FASTAPI, "Requires PyJWT[crypto] and FastAPI")
class SecretVaultApiSecurityTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.vault_path = Path(self._tmp.name) / "secrets.env"
        self.vault_key = "ocv_" + secrets.token_urlsafe(40)
        self.route_id = sv.compute_route_id(self.vault_key)
        self.raw_pem = "-----BEGIN OPENSSH PRIVATE KEY-----\nLINE1\nLINE2\n-----END OPENSSH PRIVATE KEY-----\n"

        sv.reorganize_vault_file(
            self.vault_path,
            bootstrap_updates={
                "OPENCELST_VAULT_KEY": self.vault_key,
                "OPENCELST_RESOURCES_TOKEN": "ghp_res_vault_test",
                "ANDROID_KEYSTORE_BASE64": "a3MtYjY0",
                "ANDROID_KEYSTORE_PASSWORD": "ks-password",
                "ANDROID_KEY_ALIAS": "oc-alias",
                "ANDROID_KEY_PASSWORD": "key-password",
                "VPS_HOST": "198.51.100.7",
                "VPS_USER": "deploy",
                "VPS_PORT": "2222",
                "VPS_SSH_KEY": self.raw_pem,
                "SPARK_API_KEY": "spark-must-never-leak",
                "XF_KEY_POOL_B64": "W10=",
                "RESEND_API_KEY": "re_must_never_leak",
                "SMTP2GO_API_KEY": "api_s2g_must_never_leak",
                "VIMEO_ACCESS_TOKEN": "vimeo_must_never_leak",
                "EUROPEANA_API_KEY": "euro_must_never_leak",
                "ACCESS_TOKEN": "access_must_never_leak",
            },
        )
        self.rsa_priv = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        self.rsa_pub_jwk = json.loads(RSAAlgorithm.to_jwk(self.rsa_priv.public_key()))
        self.rsa_pub_jwk["kid"] = "test-kid-1"
        self.rsa_pub_jwk["use"] = "sig"
        self.rsa_pub_jwk["alg"] = "RS256"

        sv.reset_vault_state_for_tests()
        sv.set_jwks_override_for_tests(lambda kid: self.rsa_pub_jwk if kid == "test-kid-1" else None)

        app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
        app.include_router(sv.router)
        self.client = TestClient(app)
        self._env_patch = mock.patch.dict(
            os.environ,
            {"OPENCELST_SECRETS_FILE": str(self.vault_path)},
            clear=False,
        )
        self._env_patch.start()

    def tearDown(self) -> None:
        self._env_patch.stop()
        sv.set_jwks_override_for_tests(None)
        sv.reset_vault_state_for_tests()
        self._tmp.cleanup()

    def _make_oidc(self, **overrides) -> str:
        now = int(time.time())
        claims = {
            "iss": sv.DEFAULT_OIDC_ISSUER,
            "aud": sv.DEFAULT_OIDC_AUDIENCE,
            "sub": "repo:Yuan0-o/OpenCELST:ref:refs/heads/main",
            "repository": sv.DEFAULT_ALLOWED_REPO,
            "repository_owner": "Yuan0-o",
            "event_name": "push",
            "ref": sv.DEFAULT_ALLOWED_REF,
            "job_workflow_ref": f"{sv.DEFAULT_ALLOWED_WORKFLOW}@refs/heads/main",
            "iat": now - 5,
            "exp": now + 300,
        }
        claims.update(overrides)
        return jwt.encode(
            claims,
            self.rsa_priv,
            algorithm="RS256",
            headers={"kid": "test-kid-1"},
        )

    def _signed_post(
        self,
        scope: str,
        *,
        route_id: str | None = None,
        ts: str | None = None,
        nonce: str | None = None,
        sig: str | None = None,
        oidc: str | None = None,
        ip: str = "10.0.0.1",
    ):
        rid = self.route_id if route_id is None else route_id
        body_bytes = json.dumps({"scope": scope}, separators=(",", ":")).encode("utf-8")
        ts_val = str(int(time.time())) if ts is None else ts
        nonce_val = secrets.token_hex(16) if nonce is None else nonce
        sig_val = (
            sv.compute_request_signature(
                self.vault_key,
                timestamp=ts_val,
                nonce=nonce_val,
                scope=scope,
                body_bytes=body_bytes,
            )
            if sig is None
            else sig
        )
        headers = {
            "Content-Type": "application/json",
            "CF-Connecting-IP": ip,
            "X-Vault-Timestamp": ts_val,
            "X-Vault-Nonce": nonce_val,
            "X-Vault-Signature": sig_val,
        }
        if oidc is not None:
            headers["X-GitHub-OIDC-Token"] = oidc
        return self.client.post(f"/api/internal/v1/{rid}/secrets", content=body_bytes, headers=headers)

    def test_valid_scopes_succeed_and_never_leak_runtime_secrets(self) -> None:
        token = self._make_oidc()
        r1 = self._signed_post("resources", oidc=token)
        self.assertEqual(r1.status_code, 200)
        self.assertIn("no-store", r1.headers.get("cache-control", ""))
        self.assertIn("noindex", r1.headers.get("x-robots-tag", ""))
        self.assertEqual(r1.json()["secrets"], {"OPENCELST_RESOURCES_TOKEN": "ghp_res_vault_test"})

        r2 = self._signed_post("android_signing", oidc=token)
        self.assertEqual(r2.status_code, 200)
        self.assertEqual(
            set(r2.json()["secrets"].keys()),
            {
                "ANDROID_KEYSTORE_BASE64",
                "ANDROID_KEYSTORE_PASSWORD",
                "ANDROID_KEY_ALIAS",
                "ANDROID_KEY_PASSWORD",
            },
        )

        r3 = self._signed_post("vps_deploy", oidc=token)
        self.assertEqual(r3.status_code, 200)
        vps_sec = r3.json()["secrets"]
        self.assertEqual(vps_sec["VPS_HOST"], "198.51.100.7")
        self.assertEqual(vps_sec["VPS_USER"], "deploy")
        self.assertEqual(vps_sec["VPS_PORT"], "2222")
        self.assertEqual(vps_sec["VPS_SSH_KEY"], self.raw_pem)
        for forbidden in (
            "SPARK_API_KEY",
            "XF_KEY_POOL_B64",
            "RESEND_API_KEY",
            "SMTP2GO_API_KEY",
            "VIMEO_ACCESS_TOKEN",
            "EUROPEANA_API_KEY",
            "ACCESS_TOKEN",
            "VAULT_API_KEY",
        ):
            self.assertNotIn(forbidden, vps_sec)
            self.assertNotIn(forbidden, r1.text)
            self.assertNotIn(forbidden, r2.text)

    def test_all_attacks_return_404(self) -> None:
        token = self._make_oidc()
        # Wrong route ID
        self.assertEqual(self._signed_post("resources", route_id="0" * 32, oidc=token, ip="10.0.1.1").status_code, 404)
        # Missing/bad signature
        self.assertEqual(self._signed_post("resources", sig="deadbeef" * 8, oidc=token, ip="10.0.1.2").status_code, 404)
        # Expired timestamp
        self.assertEqual(
            self._signed_post("resources", ts=str(int(time.time()) - 180), oidc=token, ip="10.0.1.3").status_code,
            404,
        )
        # Replayed nonce
        nonce = secrets.token_hex(16)
        self.assertEqual(self._signed_post("resources", nonce=nonce, oidc=token, ip="10.0.1.4").status_code, 200)
        self.assertEqual(self._signed_post("resources", nonce=nonce, oidc=token, ip="10.0.1.4").status_code, 404)
        # Invalid scope
        self.assertEqual(self._signed_post("spark", oidc=token, ip="10.0.1.5").status_code, 404)
        # Missing OIDC token
        self.assertEqual(self._signed_post("resources", oidc=None, ip="10.0.1.6").status_code, 404)
        # Wrong repo / ref / event / expired OIDC
        self.assertEqual(
            self._signed_post("resources", oidc=self._make_oidc(repository="evil/repo"), ip="10.0.1.7").status_code,
            404,
        )
        self.assertEqual(
            self._signed_post("resources", oidc=self._make_oidc(ref="refs/heads/evil"), ip="10.0.1.8").status_code,
            404,
        )
        self.assertEqual(
            self._signed_post("resources", oidc=self._make_oidc(event_name="pull_request"), ip="10.0.1.9").status_code,
            404,
        )
        self.assertEqual(
            self._signed_post(
                "resources",
                oidc=self._make_oidc(job_workflow_ref="Yuan0-o/OpenCELST/.github/workflows/evil.yml@refs/heads/main"),
                ip="10.0.1.10",
            ).status_code,
            404,
        )

    def test_ip_brute_force_lockout(self) -> None:
        token = self._make_oidc()
        bad_ip = "198.51.100.99"
        for _ in range(sv.IP_FAIL_LIMIT):
            r = self._signed_post("resources", sig="0" * 64, oidc=token, ip=bad_ip)
            self.assertEqual(r.status_code, 404)
        # Even a valid request from the banned IP must return 404
        r_after = self._signed_post("resources", oidc=token, ip=bad_ip)
        self.assertEqual(r_after.status_code, 404)

    def test_openapi_disabled_and_check_token_allows_logged_in_user(self) -> None:
        from server import app as server_app

        self.assertIsNone(server_app.app.openapi_url)
        self.assertIsNone(server_app.app.docs_url)
        self.assertIsNone(server_app.app.redoc_url)

        with mock.patch.dict(os.environ, {"ACCESS_TOKEN": "server-secret-token"}, clear=False):
            # Unauthenticated without header -> 401
            with mock.patch.object(server_app.auth, "get_optional_user", return_value=None):
                with self.assertRaises(server_app.HTTPException) as ctx:
                    server_app._check_token(None, request=object())  # type: ignore[arg-type]
                self.assertEqual(ctx.exception.status_code, 401)

                # Valid X-Access-Token still allowed
                server_app._check_token("server-secret-token", request=object())  # type: ignore[arg-type]

            # Authenticated user session bypasses static X-Access-Token
            with mock.patch.object(server_app.auth, "get_optional_user", return_value={"user_id": "u1"}):
                server_app._check_token(None, request=object())  # type: ignore[arg-type]

        # Health status never leaks secret paths, routes, or counts
        hs = sv.vault_health_status()
        self.assertEqual(set(hs.keys()), {"enabled", "oidc_required"})
        self.assertTrue(hs["enabled"])
        self.assertTrue(hs["oidc_required"])


    def test_vault_ip_whitelist_unban_and_admin_token_denylist(self) -> None:
        self.assertTrue(sv._is_denied_output_key("ADMIN_TOKEN"))
        self.assertTrue(sv._is_denied_output_key("ACCOUNT_ADMIN_TOKEN"))
        self.assertTrue(sv._is_denied_output_key("COMMUNITY_ADMIN_TOKEN"))
        self.assertTrue(sv._is_vault_ip_whitelisted("203.0.113.5", {"VAULT_IP_ALLOWLIST": "203.0.113.0/24"}))
        self.assertFalse(sv._is_vault_ip_whitelisted("198.51.100.5", {"VAULT_IP_ALLOWLIST": "203.0.113.0/24"}))

        sv.set_ip_whitelist_checker(lambda ip: ip == "198.51.100.77")
        try:
            self.assertTrue(sv._is_vault_ip_whitelisted("198.51.100.77", {}))
            self.assertFalse(sv._is_vault_ip_whitelisted("198.51.100.78", {}))
        finally:
            sv.set_ip_whitelist_checker(None)

        sv.reset_vault_state_for_tests()
        for _ in range(sv.IP_FAIL_LIMIT):
            sv._IP_LIMITER.record_failure("203.0.113.88")
        self.assertTrue(sv._IP_LIMITER.is_banned("203.0.113.88"))
        self.assertEqual(len(sv.list_vault_banned_ips()), 1)
        self.assertEqual(sv.unban_vault_ip("203.0.113.88"), 1)
        self.assertFalse(sv._IP_LIMITER.is_banned("203.0.113.88"))


if __name__ == "__main__":
    unittest.main()
