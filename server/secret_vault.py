#!/usr/bin/env python3
"""OpenCELST unified VPS secret vault & hardened CI secret distribution API.

Architecture:
  - Single canonical secrets file on VPS: ``/etc/opencelst/secrets.env`` (dir 0700, file 0600).
    Overrideable via ``OPENCELST_SECRETS_FILE`` (falls back to ``server/.env`` in local dev).
  - ``load_runtime_env()`` strictly loads ONLY runtime application keys into ``os.environ``.
    ``VAULT_*``, ``CI_*``, ``GEMINI_*``, and ``COARENA_*`` keys are never exported into
    the FastAPI process environment or child subprocesses.
  - CI vault endpoint ``POST /api/internal/v1/{route_id}/secrets`` is hidden from OpenAPI
    and requires ALL of:
      1. Opaque HMAC-derived ``route_id = HMAC-SHA256(VAULT_API_KEY, "opencelst-vault-route-v1")[:32]``
      2. Fresh ``X-Vault-Timestamp`` (within ±90s)
      3. Single-use ``X-Vault-Nonce`` (32-64 hex chars, 300s replay cache)
      4. ``X-Vault-Signature = HMAC-SHA256(VAULT_API_KEY, f"{ts}\\n{nonce}\\n{scope}\\n{body_sha256}")``
         (the master key is never sent over the wire)
      5. Valid GitHub Actions OIDC RS256 JWT (``X-GitHub-OIDC-Token``) pinned to repository,
         owner, workflow ref, branch ref, event name, and audience (required by default)
      6. Strict scope allowlist & hard-enforced runtime secret denylist
    Every verification failure returns a plain ``404 Not Found`` and increments per-IP lockout.
"""
from __future__ import annotations

import argparse
import base64
import binascii
import hashlib
import hmac
import ipaddress
import json
import os
import re
import secrets
import sys
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Callable, Mapping, Optional

try:
    from fastapi import APIRouter, Request  # type: ignore
    from fastapi.responses import JSONResponse  # type: ignore

    HAS_FASTAPI = True
except ImportError:  # pragma: no cover - pure stdlib unit test environment
    APIRouter = None  # type: ignore[assignment]
    Request = Any  # type: ignore[assignment,misc]
    JSONResponse = None  # type: ignore[assignment]
    HAS_FASTAPI = False

SERVER_DIR = Path(__file__).resolve().parent
DEFAULT_VAULT_PATH = Path("/etc/opencelst/secrets.env")
LEGACY_ENV_PATH = SERVER_DIR / ".env"

ROUTE_DERIVATION_LABEL = b"opencelst-vault-route-v1"
DEFAULT_ALLOWED_REPO = "Yuan0-o/OpenCELST"
DEFAULT_ALLOWED_WORKFLOW = "Yuan0-o/OpenCELST/.github/workflows/build_alpha.yml"
DEFAULT_ALLOWED_WORKFLOWS = (
    "Yuan0-o/OpenCELST/.github/workflows/build_alpha.yml",
    "Yuan0-o/OpenCELST/.github/workflows/build_stable.yml",
    "Yuan0-o/OpenCELST/.github/workflows/sync_release_to_r2.yml",
    "Yuan0-o/OpenCELST/.github/workflows/job_test.yml",
    "Yuan0-o/OpenCELST/.github/workflows/job_build_web.yml",
    "Yuan0-o/OpenCELST/.github/workflows/job_build_android.yml",
    "Yuan0-o/OpenCELST/.github/workflows/job_build_windows.yml",
    "Yuan0-o/OpenCELST/.github/workflows/job_build_linux.yml",
    "Yuan0-o/OpenCELST/.github/workflows/job_build_ios.yml",
    "Yuan0-o/OpenCELST/.github/workflows/job_build_macos.yml",
    "Yuan0-o/OpenCELST/.github/workflows/job_publish_release.yml",
    "Yuan0-o/OpenCELST/.github/workflows/job_deploy_vps.yml",
    "Yuan0-o/OpenCELST/.github/workflows/job_sync_r2.yml",
)
DEFAULT_ALLOWED_REF = "refs/heads/main"
DEFAULT_OIDC_ISSUER = "https://token.actions.githubusercontent.com"
DEFAULT_OIDC_AUDIENCE = "https://api.opencelst.cv"
DEFAULT_OIDC_JWKS_URL = "https://token.actions.githubusercontent.com/.well-known/jwks"
ALLOWED_OIDC_EVENTS = frozenset({"push", "workflow_dispatch", "release"})

TIMESTAMP_SKEW_SEC = 90
NONCE_TTL_SEC = 300
JWKS_TTL_SEC = 3600
IP_FAIL_LIMIT = 5
IP_FAIL_WINDOW_SEC = 900
IP_BAN_SEC = 1800

_NONCE_RE = re.compile(r"^[0-9a-fA-F]{32,64}$")
_ENV_LINE_RE = re.compile(r"^\s*(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=(.*)$")
_MIN_VAULT_KEY_LEN = 32

_NO_STORE_HEADERS = {
    "Cache-Control": "no-store, no-cache, must-revalidate, private",
    "Pragma": "no-cache",
    "X-Robots-Tag": "noindex, nofollow",
}

_FORBIDDEN_LEGACY_PREFIXES = ("GEMINI_", "COARENA_")
_VAULT_OR_CI_PREFIXES = ("VAULT_", "CI_")

# Runtime prefixes/keys that MUST NEVER be returned by the CI vault API under any circumstance.
_RUNTIME_DENY_PREFIXES = (
    "SPARK_",
    "XF_",
    "RESEND_",
    "BREVO_",
    "SMTP2GO_",
    "MAILJET_",
    "COVERR_",
    "VIMEO_",
    "EUROPEANA_",
    "PEXELS_",
    "PIXABAY_",
    "AUTH_",
    "FEEDBACK_",
    "GH_",
    "TURNSTILE_",
    "VAULT_",
    "GEMINI_",
    "COARENA_",
    "SMTP_",
    "LLM_",
)
_RUNTIME_DENY_EXACT = frozenset({
    "ACCESS_TOKEN",
    "ADMIN_TOKEN",
    "ACCOUNT_ADMIN_TOKEN",
    "ANNOUNCEMENT_ADMIN_TOKEN",
    "THEME_ADMIN_TOKEN",
    "PRO_PLANS_ADMIN_TOKEN",
    "COMMUNITY_ADMIN_TOKEN",
    "OPENCELST_VAULT_KEY",
    "BILIBILI_SESSDATA",
    "MAIL_FROM",
    "MAIL_FROM_NOREPLY",
    "MAIL_FROM_HELLO",
    "MAIL_FROM_SUPPORT",
    "MAIL_REPLY_TO",
    "MAIL_FORWARD_TO",
})

# Non-canonical runtime env var aliases aligned to canonical names in section [3].
_RUNTIME_KEY_ALIASES: dict[str, str] = {
    "XF_APPID": "XF_APP_ID",
    "XF_APIKEY": "XF_API_KEY",
    "XF_APISECRET": "XF_API_SECRET",
    "SPARK_APPID": "SPARK_APP_ID",
    "SPARK_APIKEY": "SPARK_API_KEY",
    "SPARK_APISECRET": "SPARK_API_SECRET",
}

# Mapping from legacy GitHub Secret / bootstrap env names -> canonical vault key names.
_BOOTSTRAP_KEY_MAP: dict[str, str] = {
    "OPENCELST_VAULT_KEY": "VAULT_API_KEY",
    "VAULT_API_KEY": "VAULT_API_KEY",
    "OPENCELST_RESOURCES_TOKEN": "CI_OPENCELST_RESOURCES_TOKEN",
    "ANDROID_KEYSTORE_BASE64": "CI_ANDROID_KEYSTORE_BASE64",
    "ANDROID_KEYSTORE_PASSWORD": "CI_ANDROID_KEYSTORE_PASSWORD",
    "ANDROID_KEY_ALIAS": "CI_ANDROID_KEY_ALIAS",
    "ANDROID_KEY_PASSWORD": "CI_ANDROID_KEY_PASSWORD",
    "VPS_HOST": "CI_VPS_HOST",
    "VPS_USER": "CI_VPS_USER",
    "VPS_PORT": "CI_VPS_PORT",
    "VPS_SSH_KEY": "CI_VPS_SSH_KEY_B64",
    "VPS_SSH_KEY_B64": "CI_VPS_SSH_KEY_B64",
    "CI_VPS_SSH_KEY_B64": "CI_VPS_SSH_KEY_B64",
    "VPS_SSH_KNOWN_HOSTS": "CI_VPS_SSH_KNOWN_HOSTS_B64",
    "VPS_SSH_KNOWN_HOSTS_B64": "CI_VPS_SSH_KNOWN_HOSTS_B64",
    "CI_VPS_SSH_KNOWN_HOSTS_B64": "CI_VPS_SSH_KNOWN_HOSTS_B64",
    "VPS_APP_REPO_DIR": "CI_VPS_APP_REPO_DIR",
    "VPS_API_SERVICE": "CI_VPS_API_SERVICE",
    "VPS_APP_WEB_ROOT": "CI_VPS_APP_WEB_ROOT",
    "VPS_LANDING_ROOT": "CI_VPS_LANDING_ROOT",
    "VPS_DOWNLOAD_ROOT": "CI_VPS_DOWNLOAD_ROOT",
    "VPS_ISSUE_ROOT": "CI_VPS_ISSUE_ROOT",
    "VPS_CHANGELOG_ROOT": "CI_VPS_CHANGELOG_ROOT",
    "VPS_LICENSE_ROOT": "CI_VPS_LICENSE_ROOT",
    "VPS_LOGIN_ROOT": "CI_VPS_LOGIN_ROOT",
    "VPS_SIGNUP_ROOT": "CI_VPS_SIGNUP_ROOT",
    "VPS_EXERCISE_ROOT": "CI_VPS_EXERCISE_ROOT",
    "CF_API_TOKEN": "CI_CF_API_TOKEN",
    "CF_ACCOUNT_ID": "CI_CF_ACCOUNT_ID",
    "CF_ZONE_ID": "CI_CF_ZONE_ID",
    "R2_ACCOUNT_ID": "R2_ACCOUNT_ID",
    "R2_ACCESS_KEY_ID": "R2_ACCESS_KEY_ID",
    "R2_SECRET_ACCESS_KEY": "R2_SECRET_ACCESS_KEY",
    "R2_BUCKET": "R2_BUCKET",
    "R2_PUBLIC_BASE_URL": "R2_PUBLIC_BASE_URL",
    "R2_RELEASE_ACCOUNT_ID": "R2_RELEASE_ACCOUNT_ID",
    "R2_RELEASE_ACCESS_KEY_ID": "R2_RELEASE_ACCESS_KEY_ID",
    "R2_RELEASE_SECRET_ACCESS_KEY": "R2_RELEASE_SECRET_ACCESS_KEY",
    "R2_RELEASE_BUCKET": "R2_RELEASE_BUCKET",
    "R2_RELEASE_PUBLIC_BASE_URL": "R2_RELEASE_PUBLIC_BASE_URL",
    "FEEDBACK_GH_TOKEN": "GH_TOKEN",
}

CI_SCOPES: frozenset[str] = frozenset({
    "resources",
    "android_signing",
    "cloudflare_pages",
    "vps_deploy",
    "r2_mirror",
})

# Exact key allowlist per scope: list of (output_env_name, vault_key_name, is_b64_decoded, default_value)
_SCOPE_SPECS: dict[str, tuple[tuple[str, str, bool, str], ...]] = {
    "resources": (
        ("OPENCELST_RESOURCES_TOKEN", "CI_OPENCELST_RESOURCES_TOKEN", False, ""),
    ),
    "android_signing": (
        ("ANDROID_KEYSTORE_BASE64", "CI_ANDROID_KEYSTORE_BASE64", False, ""),
        ("ANDROID_KEYSTORE_PASSWORD", "CI_ANDROID_KEYSTORE_PASSWORD", False, ""),
        ("ANDROID_KEY_ALIAS", "CI_ANDROID_KEY_ALIAS", False, ""),
        ("ANDROID_KEY_PASSWORD", "CI_ANDROID_KEY_PASSWORD", False, ""),
    ),
    "cloudflare_pages": (
        ("CF_API_TOKEN", "CI_CF_API_TOKEN", False, ""),
        ("CF_ACCOUNT_ID", "CI_CF_ACCOUNT_ID", False, ""),
    ),
    "vps_deploy": (
        ("VPS_HOST", "CI_VPS_HOST", False, ""),
        ("VPS_USER", "CI_VPS_USER", False, ""),
        ("VPS_PORT", "CI_VPS_PORT", False, ""),
        ("VPS_SSH_KEY", "CI_VPS_SSH_KEY_B64", True, ""),
        ("VPS_SSH_KNOWN_HOSTS", "CI_VPS_SSH_KNOWN_HOSTS_B64", True, ""),
        ("VPS_APP_REPO_DIR", "CI_VPS_APP_REPO_DIR", False, ""),
        ("VPS_API_SERVICE", "CI_VPS_API_SERVICE", False, ""),
        ("VPS_APP_WEB_ROOT", "CI_VPS_APP_WEB_ROOT", False, ""),
        ("VPS_LANDING_ROOT", "CI_VPS_LANDING_ROOT", False, ""),
        ("VPS_DOWNLOAD_ROOT", "CI_VPS_DOWNLOAD_ROOT", False, ""),
        ("VPS_ISSUE_ROOT", "CI_VPS_ISSUE_ROOT", False, ""),
        ("VPS_CHANGELOG_ROOT", "CI_VPS_CHANGELOG_ROOT", False, ""),
        ("VPS_LICENSE_ROOT", "CI_VPS_LICENSE_ROOT", False, ""),
        ("VPS_LOGIN_ROOT", "CI_VPS_LOGIN_ROOT", False, ""),
        ("VPS_SIGNUP_ROOT", "CI_VPS_SIGNUP_ROOT", False, ""),
        ("VPS_EXERCISE_ROOT", "CI_VPS_EXERCISE_ROOT", False, ""),
        ("CF_API_TOKEN", "CI_CF_API_TOKEN", False, ""),
        ("CF_ZONE_ID", "CI_CF_ZONE_ID", False, ""),
    ),
    "r2_mirror": (
        ("R2_ACCOUNT_ID", "R2_ACCOUNT_ID", False, ""),
        ("R2_ACCESS_KEY_ID", "R2_ACCESS_KEY_ID", False, ""),
        ("R2_SECRET_ACCESS_KEY", "R2_SECRET_ACCESS_KEY", False, ""),
        ("R2_BUCKET", "R2_BUCKET", False, ""),
        ("R2_PUBLIC_BASE_URL", "R2_PUBLIC_BASE_URL", False, ""),
        ("R2_RELEASE_ACCOUNT_ID", "R2_RELEASE_ACCOUNT_ID", False, ""),
        ("R2_RELEASE_ACCESS_KEY_ID", "R2_RELEASE_ACCESS_KEY_ID", False, ""),
        ("R2_RELEASE_SECRET_ACCESS_KEY", "R2_RELEASE_SECRET_ACCESS_KEY", False, ""),
        ("R2_RELEASE_BUCKET", "R2_RELEASE_BUCKET", False, ""),
        ("R2_RELEASE_PUBLIC_BASE_URL", "R2_RELEASE_PUBLIC_BASE_URL", False, ""),
        ("CF_API_TOKEN", "CI_CF_API_TOKEN", False, ""),
        ("CF_ZONE_ID", "CI_CF_ZONE_ID", False, ""),
    ),
}

_SECTION_KEYS: tuple[tuple[str, tuple[str, ...]], ...] = (
    (
        "[1] CI Vault Master Key (ONLY secret mirrored into GitHub Actions as OPENCELST_VAULT_KEY)",
        (
            "VAULT_API_KEY",
            "VAULT_REQUIRE_OIDC",
            "VAULT_ALLOWED_REPO",
            "VAULT_ALLOWED_WORKFLOW",
            "VAULT_ALLOWED_REF",
            "VAULT_OIDC_AUDIENCE",
            "VAULT_IP_ALLOWLIST",
        ),
    ),
    (
        "[2] CI-Only Build & Deploy Secrets (NEVER exported into runtime os.environ)",
        (
            "CI_OPENCELST_RESOURCES_TOKEN",
            "CI_ANDROID_KEYSTORE_BASE64",
            "CI_ANDROID_KEYSTORE_PASSWORD",
            "CI_ANDROID_KEY_ALIAS",
            "CI_ANDROID_KEY_PASSWORD",
            "CI_VPS_HOST",
            "CI_VPS_USER",
            "CI_VPS_PORT",
            "CI_VPS_SSH_KEY_B64",
            "CI_VPS_SSH_KNOWN_HOSTS_B64",
            "CI_VPS_APP_REPO_DIR",
            "CI_VPS_API_SERVICE",
            "CI_VPS_APP_WEB_ROOT",
            "CI_VPS_LANDING_ROOT",
            "CI_VPS_DOWNLOAD_ROOT",
            "CI_VPS_ISSUE_ROOT",
            "CI_VPS_CHANGELOG_ROOT",
            "CI_VPS_LICENSE_ROOT",
            "CI_VPS_LOGIN_ROOT",
            "CI_VPS_SIGNUP_ROOT",
            "CI_VPS_EXERCISE_ROOT",
            "CI_CF_API_TOKEN",
            "CI_CF_ACCOUNT_ID",
            "CI_CF_ZONE_ID",
            "R2_ACCOUNT_ID",
            "R2_ACCESS_KEY_ID",
            "R2_SECRET_ACCESS_KEY",
            "R2_BUCKET",
            "R2_PUBLIC_BASE_URL",
            "R2_RELEASE_ACCOUNT_ID",
            "R2_RELEASE_ACCESS_KEY_ID",
            "R2_RELEASE_SECRET_ACCESS_KEY",
            "R2_RELEASE_BUCKET",
            "R2_RELEASE_PUBLIC_BASE_URL",
        ),
    ),
    (
        "[3] AI & Speech Services (Spark-X2.6-4B + iFlytek ISE/IAT proxy; Gemini & Spark Lite purged)",
        (
            "SPARK_APP_ID",
            "SPARK_API_KEY",
            "SPARK_API_SECRET",
            "SPARK_BASE_URL",
            "SPARK_MODEL",
            "SPARK_ENABLE_THINKING",
            "XF_KEY_POOL_B64",
            "XF_APP_ID",
            "XF_API_KEY",
            "XF_API_SECRET",
            "ACCESS_TOKEN",
            "LLM_BASE_URL",
            "LLM_API_KEY",
            "LLM_MODEL",
            "LLM_EXTRA_PROVIDERS",
            "LLM_PROVIDERS_JSON",
            "LLM_GENERATION_ORDER",
            "LLM_GRADING_ORDER",
            "LLM_GRADING_ENSEMBLE",
            "LLM_GRADING_WEIGHTS",
            "LLM_ASSISTANT_ORDER",
            "PORT",
        ),
    ),
    (
        "[4] Stock Video & Media APIs",
        (
            "PARTA_VOICE",
            "PARTA_VIDEO_HEIGHT",
            "PARTA_BGM_ENABLED",
            "PARTA_MIN_CLIP_SEC",
            "PARTA_VIDEO_PROVIDER_ORDER",
            "PARTA_VIDEO_PROVIDER_ROTATION",
            "COVERR_API_KEY",
            "COVERR_API_KEY_2",
            "COVERR_API_KEY_3",
            "COVERR_API_KEYS",
            "PEXELS_API_KEY",
            "PEXELS_API_KEY_2",
            "PEXELS_API_KEYS",
            "PIXABAY_API_KEY",
            "PIXABAY_API_KEY_2",
            "PIXABAY_API_KEYS",
            "VIMEO_ACCESS_TOKEN",
            "VIMEO_ACCESS_TOKEN_2",
            "VIMEO_ACCESS_TOKENS",
            "VIMEO_CLIENT_ID",
            "VIMEO_CLIENT_SECRET",
            "EUROPEANA_API_KEY",
            "EUROPEANA_API_KEY_2",
            "EUROPEANA_API_KEYS",
            "BILIBILI_SESSDATA",
        ),
    ),
    (
        "[5] Email Delivery Failover (Brevo -> Resend -> SMTP2GO, optional Mailjet)",
        (
            "BREVO_API_KEY",
            "RESEND_API_KEY",
            "SMTP2GO_API_KEY",
            "SMTP2GO_API_URL",
            "MAILJET_API_KEY",
            "MAILJET_API_SECRET",
            "MAIL_FROM",
            "MAIL_FROM_NOREPLY",
            "MAIL_FROM_HELLO",
            "MAIL_FROM_SUPPORT",
            "MAIL_REPLY_TO",
            "MAIL_FORWARD_TO",
            "MAIL_PROVIDER_ORDER",
            "MAIL_ROUTING_MODE",
            "BREVO_DAILY_LIMIT",
            "BREVO_MONTHLY_LIMIT",
            "RESEND_DAILY_LIMIT",
            "RESEND_MONTHLY_LIMIT",
            "SMTP2GO_DAILY_LIMIT",
            "SMTP2GO_MONTHLY_LIMIT",
            "MAILJET_DAILY_LIMIT",
            "MAILJET_MONTHLY_LIMIT",
            "MAIL_ERROR_COOLDOWN_SEC",
            "MAIL_RATE_LIMIT_COOLDOWN_SEC",
            "MAIL_AUTH_COOLDOWN_SEC",
            "MAIL_CODE_IN_SUBJECT",
            "MAIL_ASSET_BASE",
            "SMTP_HOST",
            "SMTP_PORT",
            "SMTP_USER",
            "SMTP_PASS",
            "SMTP_SSL",
        ),
    ),
    (
        "[6] Auth, Security & Community Feedback",
        (
            "ADMIN_TOKEN",
            "ACCOUNT_ADMIN_TOKEN",
            "ANNOUNCEMENT_ADMIN_TOKEN",
            "THEME_ADMIN_TOKEN",
            "PRO_PLANS_ADMIN_TOKEN",
            "COMMUNITY_ADMIN_TOKEN",
            "AUTH_SECRET",
            "AUTH_COOKIE_DOMAIN",
            "AUTH_SESSION_TTL_SEC",
            "AUTH_DB_PATH",
            "AUTH_AVATAR_DIR",
            "AUTH_RISK_IP_ALLOWLIST",
            "AUTH_RISK_IP_BLOCKLIST",
            "AUTH_RISK_ASN_LIST",
            "AUTH_RISK_ALLOW_ASN_LIST",
            "AUTH_RISK_CIDR_FILE",
            "AUTH_RISK_ALLOW_CIDR_FILE",
            "AUTH_RISK_SCORE_THRESHOLD",
            "AUTH_ANOMALY_LOGOUT_IP_LIMIT",
            "AUTH_ANOMALY_LOGOUT_USER_LIMIT",
            "IP_JUMP_BAN_ENABLED",
            "IP_JUMP_BAN_DISTINCT_BUCKETS",
            "IP_DAILY_BAN_DISTINCT_BUCKETS",
            "DEVICE_SHARE_BAN_ENABLED",
            "DEVICE_SHARE_BAN_DISTINCT",
            "ACCOUNT_CHURN_WINDOW_SEC",
            "EXTRA_ALLOWED_EMAIL_DOMAINS",
            "EXTRA_DISPOSABLE_EMAIL_DOMAINS",
            "IP_RISK_API_URL",
            "IP_RISK_API_TIMEOUT_SEC",
            "COMMUNITY_REPO",
            "FEEDBACK_REPO",
            "FEEDBACK_KEY_PEPPER",
            "FEEDBACK_ENABLED",
            "GH_TOKEN",
            "GH_WEBHOOK_SECRET",
            "GH_APP_ID",
            "GH_APP_PRIVATE_KEY_B64",
            "GH_APP_INSTALLATION_ID",
            "TURNSTILE_SITE_KEY",
            "TURNSTILE_SECRET",
        ),
    ),
)


def is_forbidden_legacy_key(key: str) -> bool:
    upper = (key or "").strip().upper()
    return any(upper.startswith(p) for p in _FORBIDDEN_LEGACY_PREFIXES)


def is_vault_or_ci_key(key: str) -> bool:
    upper = (key or "").strip().upper()
    return any(upper.startswith(p) for p in _VAULT_OR_CI_PREFIXES)


def _is_denied_output_key(key: str) -> bool:
    upper = (key or "").strip().upper()
    if upper in _RUNTIME_DENY_EXACT or upper == "ADMIN_TOKEN" or upper.endswith("_ADMIN_TOKEN"):
        return True
    return any(upper.startswith(p) for p in _RUNTIME_DENY_PREFIXES)


def resolve_vault_path(explicit: Optional[Path] = None) -> Path:
    if explicit is not None:
        return Path(explicit)
    override = os.environ.get("OPENCELST_SECRETS_FILE", "").strip()
    if override:
        return Path(override)
    if DEFAULT_VAULT_PATH.exists():
        return DEFAULT_VAULT_PATH
    if LEGACY_ENV_PATH.exists():
        return LEGACY_ENV_PATH
    return DEFAULT_VAULT_PATH


def parse_env_file(path: Path) -> dict[str, str]:
    """Parse single-line KEY=VALUE entries from an env file safely."""
    out: dict[str, str] = {}
    if not path.exists():
        return out
    try:
        raw_text = path.read_text(encoding="utf-8")
    except OSError:
        return out
    for raw_line in raw_text.splitlines():
        stripped = raw_line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        m = _ENV_LINE_RE.match(raw_line)
        if not m:
            continue
        key = m.group(1).strip()
        val = m.group(2).strip()
        if len(val) >= 2 and val[0] == val[-1] and val[0] in ('"', "'"):
            val = val[1:-1]
        out[key] = val
    return out


def _encode_b64_if_raw(val: str, *, treat_as_pem_or_multiline: bool = False) -> str:
    cleaned = val.strip()
    if not cleaned:
        return ""
    if treat_as_pem_or_multiline and (
        "-----BEGIN " in cleaned or "\n" in val or " " in cleaned
    ):
        normalized = val if val.endswith("\n") else (val + "\n")
        return base64.b64encode(normalized.encode("utf-8")).decode("ascii")
    # Already looks like base64 if it decodes cleanly and has no whitespace/headers.
    compact = re.sub(r"\s+", "", cleaned)
    try:
        raw = base64.b64decode(compact, validate=True)
        if raw and base64.b64encode(raw).decode("ascii").rstrip("=") == compact.rstrip("="):
            return compact
    except (binascii.Error, ValueError):
        pass
    normalized = val if val.endswith("\n") else (val + "\n")
    return base64.b64encode(normalized.encode("utf-8")).decode("ascii")


def _decode_b64_value(b64_val: str) -> str:
    compact = re.sub(r"\s+", "", b64_val or "")
    if not compact:
        return ""
    decoded = base64.b64decode(compact, validate=True).decode("utf-8")
    return decoded


def _format_env_value(val: str) -> str:
    # Single-line values stay unquoted unless they contain leading/trailing whitespace.
    single = val.replace("\r", "").replace("\n", "")
    if single != single.strip() or "#" in single:
        escaped = single.replace("\\", "\\\\").replace('"', '\\"')
        return f'"{escaped}"'
    return single


def _write_env_file_atomic(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(path.parent, 0o700)
    except OSError:
        pass
    tmp = path.with_suffix(path.suffix + ".tmp")
    fd = os.open(str(tmp), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(content)
            fh.flush()
            os.fsync(fh.fileno())
        os.chmod(tmp, 0o600)
        os.replace(tmp, path)
    finally:
        if tmp.exists():
            try:
                tmp.unlink()
            except OSError:
                pass


def load_runtime_env(vault_path: Optional[Path] = None) -> list[str]:
    """Load ONLY runtime keys from the VPS vault into ``os.environ``.

    Strictly excludes ``VAULT_*``, ``CI_*``, ``GEMINI_*``, and ``COARENA_*``.
    Existing non-empty environment variables win so tests and explicit overrides work cleanly.
    """
    resolved = resolve_vault_path(vault_path)
    entries = parse_env_file(resolved)
    loaded: list[str] = []
    for key, val in entries.items():
        if is_forbidden_legacy_key(key) or is_vault_or_ci_key(key):
            continue
        if key == "OPENCELST_VAULT_KEY":
            continue
        current = os.environ.get(key)
        if current is None or current == "":
            os.environ[key] = val
            loaded.append(key)
    for alias, canonical in _RUNTIME_KEY_ALIASES.items():
        alias_val = os.environ.get(alias, "").strip()
        if alias_val and os.environ.get(canonical, "").strip() == "":
            os.environ[canonical] = alias_val
            loaded.append(canonical)
    return loaded


def reorganize_vault_file(
    target_path: Path,
    *,
    legacy_env_path: Optional[Path] = None,
    bootstrap_updates: Optional[dict[str, str]] = None,
    remove_legacy_env: bool = False,
) -> dict[str, Any]:
    """Merge, purge legacy Gemini/CoArena keys, organize into 7 sections, and write atomically (0600).

    Never returns or logs any secret values.
    """
    removed_legacy: list[str] = []
    merged: dict[str, str] = {}

    def _ingest(source: Mapping[str, str], *, is_bootstrap: bool = False) -> None:
        for raw_key, raw_val in source.items():
            key = raw_key.strip()
            if not key:
                continue
            if is_forbidden_legacy_key(key):
                if key not in removed_legacy:
                    removed_legacy.append(key)
                continue
            val = raw_val
            if key == "FEEDBACK_GH_TOKEN":
                if val.strip():
                    merged["GH_TOKEN"] = val.strip()
                continue
            mapped = _BOOTSTRAP_KEY_MAP.get(key, key)
            if mapped == "CI_VPS_SSH_KEY_B64":
                if val.strip():
                    merged[mapped] = _encode_b64_if_raw(val, treat_as_pem_or_multiline=True)
                continue
            if mapped == "CI_VPS_SSH_KNOWN_HOSTS_B64":
                if val.strip():
                    merged[mapped] = _encode_b64_if_raw(val, treat_as_pem_or_multiline=True)
                continue
            if is_bootstrap:
                if val.strip():
                    merged[mapped] = val.strip()
            else:
                # Existing entries keep non-empty values; empty placeholders don't overwrite real values.
                if val.strip() or mapped not in merged:
                    merged[mapped] = val.strip()

    # When both legacy_env_path and target_path exist, ingest the older file first so
    # newer edits (e.g. credentials freshly appended to server/.env) take precedence.
    sources: list[tuple[int, int, Path]] = []
    if legacy_env_path is not None and legacy_env_path.exists():
        try:
            legacy_mtime = legacy_env_path.stat().st_mtime_ns
        except OSError:
            legacy_mtime = 0
        sources.append((legacy_mtime, 0, legacy_env_path))
    if target_path.exists():
        try:
            target_mtime = target_path.stat().st_mtime_ns
        except OSError:
            target_mtime = 0
        sources.append((target_mtime, 1, target_path))
    sources.sort(key=lambda item: (item[0], item[1]))
    for _, _, src_path in sources:
        _ingest(parse_env_file(src_path), is_bootstrap=False)
    if bootstrap_updates:
        _ingest(bootstrap_updates, is_bootstrap=True)

    # Canonicalize known runtime key aliases (e.g. XF_APPID -> XF_APP_ID) without losing distinct values.
    for alias, canonical in _RUNTIME_KEY_ALIASES.items():
        alias_val = merged.get(alias, "").strip()
        if not alias_val:
            continue
        canon_val = merged.get(canonical, "").strip()
        if not canon_val:
            merged[canonical] = merged.pop(alias)
        elif canon_val == alias_val:
            merged.pop(alias)

    # Migrate legacy default MAIL_FROM (support@) to noreply@ so automated system
    # emails are cleanly separated from support feedback/replies.
    if merged.get("MAIL_FROM", "").strip() == "OpenCELST Support <support@opencelst.cv>":
        merged["MAIL_FROM"] = "OpenCELST <noreply@opencelst.cv>"

    # Migrate legacy default MAIL_PROVIDER_ORDER (resend first) to Brevo-first priority.
    if (
        merged.get("MAIL_PROVIDER_ORDER", "").strip().lower().replace(" ", "")
        in ("resend,brevo,mailjet", "resend,brevo")
    ):
        merged["MAIL_PROVIDER_ORDER"] = "brevo,resend,smtp2go,mailjet"

    # Ensure defaults for non-secret config & missing cryptographic peppers.
    defaults = {
        "VAULT_REQUIRE_OIDC": "1",
        "VAULT_ALLOWED_REPO": DEFAULT_ALLOWED_REPO,
        "VAULT_ALLOWED_WORKFLOW": DEFAULT_ALLOWED_WORKFLOW,
        "VAULT_ALLOWED_REF": DEFAULT_ALLOWED_REF,
        "VAULT_OIDC_AUDIENCE": DEFAULT_OIDC_AUDIENCE,
        "AUTH_COOKIE_DOMAIN": ".opencelst.cv",
        "FEEDBACK_REPO": "Yuan0-o/OpenCELST-feedback",
        "MAIL_FROM": "OpenCELST <noreply@opencelst.cv>",
    }
    for k, default_val in defaults.items():
        if not merged.get(k, "").strip():
            merged[k] = default_val

    for gen_key in ("AUTH_SECRET", "FEEDBACK_KEY_PEPPER"):
        if not merged.get(gen_key, "").strip():
            merged[gen_key] = secrets.token_urlsafe(32)

    # Final defensive sweep: ensure zero forbidden keys remain.
    for key in list(merged.keys()):
        if is_forbidden_legacy_key(key):
            merged.pop(key, None)
            if key not in removed_legacy:
                removed_legacy.append(key)

    lines: list[str] = [
        "# OpenCELST Unified VPS Secret Vault",
        "# File permissions: 0600 (directory 0700). NEVER commit, log, or expose this file.",
        "# Only runtime keys (sections [3]-[7]) are loaded into the API process environment.",
        "# CI-only keys (section [2]) are distributed exclusively via the HMAC+OIDC Vault endpoint.",
        "",
    ]

    placed: set[str] = set()
    for section_title, keys in _SECTION_KEYS:
        present = [k for k in keys if k in merged and merged[k] != ""]
        if not present:
            continue
        lines.append(f"# --- {section_title} ---")
        for k in present:
            lines.append(f"{k}={_format_env_value(merged[k])}")
            placed.add(k)
        lines.append("")

    extra_keys = sorted(k for k in merged.keys() if k not in placed and merged[k] != "")
    if extra_keys:
        lines.append("# --- [7] Additional Runtime Keys ---")
        for k in extra_keys:
            lines.append(f"{k}={_format_env_value(merged[k])}")
        lines.append("")

    _write_env_file_atomic(target_path, "\n".join(lines).rstrip("\n") + "\n")

    legacy_removed = False
    if remove_legacy_env and legacy_env_path is not None and legacy_env_path.exists():
        if legacy_env_path.resolve() != target_path.resolve():
            legacy_env_path.unlink()
            legacy_removed = True

    return {
        "target_path": str(target_path),
        "total_keys": sum(1 for v in merged.values() if v != ""),
        "vault_key_configured": len(merged.get("VAULT_API_KEY", "")) >= _MIN_VAULT_KEY_LEN,
        "removed_legacy_keys": sorted(removed_legacy),
        "removed_legacy_count": len(removed_legacy),
        "legacy_env_removed": legacy_removed,
    }


def _parse_bootstrap_file(path: Path) -> dict[str, str]:
    """Parse bootstrap env file allowing multiline raw PEM values (e.g. VPS_SSH_KEY)."""
    if not path.exists():
        return {}
    text = path.read_text(encoding="utf-8")
    out: dict[str, str] = {}
    lines = text.splitlines()
    i = 0
    while i < len(lines):
        raw_line = lines[i]
        stripped = raw_line.strip()
        if not stripped or stripped.startswith("#"):
            i += 1
            continue
        m = _ENV_LINE_RE.match(raw_line)
        if not m:
            i += 1
            continue
        key = m.group(1).strip()
        val = m.group(2)
        if "-----BEGIN " in val and "-----END " not in val:
            buf = [val]
            i += 1
            while i < len(lines):
                buf.append(lines[i])
                if "-----END " in lines[i]:
                    break
                i += 1
            out[key] = "\n".join(buf) + "\n"
        else:
            cleaned = val.strip()
            if len(cleaned) >= 2 and cleaned[0] == cleaned[-1] and cleaned[0] in ('"', "'"):
                cleaned = cleaned[1:-1]
            out[key] = cleaned
        i += 1
    return out


# ---------------------------------------------------------------------------
# Cryptographic Vault Helpers & Anti-Replay / Rate-Limit Guards
# ---------------------------------------------------------------------------


def compute_route_id(vault_key: str) -> str:
    return hmac.new(
        vault_key.encode("utf-8"),
        ROUTE_DERIVATION_LABEL,
        hashlib.sha256,
    ).hexdigest()[:32]


def compute_request_signature(
    vault_key: str,
    *,
    timestamp: str,
    nonce: str,
    scope: str,
    body_bytes: bytes,
) -> str:
    body_sha256 = hashlib.sha256(body_bytes).hexdigest()
    canonical = f"{timestamp}\n{nonce}\n{scope}\n{body_sha256}".encode("utf-8")
    return hmac.new(
        vault_key.encode("utf-8"),
        canonical,
        hashlib.sha256,
    ).hexdigest()


class _VaultIpLimiter:
    """Sliding-window brute-force lockout per client IP."""

    def __init__(
        self,
        *,
        fail_limit: int = IP_FAIL_LIMIT,
        window_sec: int = IP_FAIL_WINDOW_SEC,
        ban_sec: int = IP_BAN_SEC,
    ) -> None:
        self._fail_limit = fail_limit
        self._window_sec = window_sec
        self._ban_sec = ban_sec
        self._lock = threading.Lock()
        self._failures: dict[str, list[float]] = {}
        self._banned_until: dict[str, float] = {}

    def is_banned(self, ip: str, *, now: Optional[float] = None) -> bool:
        t = time.monotonic() if now is None else now
        with self._lock:
            until = self._banned_until.get(ip)
            if until is None:
                return False
            if t >= until:
                self._banned_until.pop(ip, None)
                return False
            return True

    def record_failure(self, ip: str, *, now: Optional[float] = None) -> None:
        t = time.monotonic() if now is None else now
        with self._lock:
            cutoff = t - self._window_sec
            recent = [ts for ts in self._failures.get(ip, []) if ts >= cutoff]
            recent.append(t)
            if len(recent) >= self._fail_limit:
                self._banned_until[ip] = t + self._ban_sec
                self._failures.pop(ip, None)
            else:
                self._failures[ip] = recent

    def unban(self, ip: str = "") -> int:
        clean = str(ip or "").strip()
        with self._lock:
            if not clean:
                removed = len(self._banned_until)
                self._banned_until.clear()
                self._failures.clear()
                return removed
            had = 1 if self._banned_until.pop(clean, None) is not None else 0
            self._failures.pop(clean, None)
            return had

    def list_banned(self, *, now: Optional[float] = None) -> list[dict[str, Any]]:
        t = time.monotonic() if now is None else now
        out: list[dict[str, Any]] = []
        with self._lock:
            expired = [ip for ip, until in self._banned_until.items() if t >= until]
            for ip in expired:
                self._banned_until.pop(ip, None)
            for ip, until in self._banned_until.items():
                out.append({"ip": ip, "remaining_sec": max(0, int(until - t))})
        return out

    def reset(self) -> None:
        with self._lock:
            self._failures.clear()
            self._banned_until.clear()


class _NonceCache:
    """In-memory TTL replay cache for single-use request nonces."""

    def __init__(self, ttl_sec: int = NONCE_TTL_SEC) -> None:
        self._ttl_sec = ttl_sec
        self._lock = threading.Lock()
        self._seen: dict[str, float] = {}

    def check_and_add(self, nonce: str, *, now: Optional[float] = None) -> bool:
        t = time.monotonic() if now is None else now
        key = nonce.lower()
        with self._lock:
            if len(self._seen) > 4096:
                expired = [k for k, exp in self._seen.items() if t >= exp]
                for k in expired:
                    self._seen.pop(k, None)
            exp = self._seen.get(key)
            if exp is not None and t < exp:
                return False
            self._seen[key] = t + self._ttl_sec
            return True

    def reset(self) -> None:
        with self._lock:
            self._seen.clear()


class _VaultFileCache:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._sig: Optional[tuple[str, int, int]] = None
        self._entries: dict[str, str] = {}

    def get(self, path: Optional[Path] = None) -> dict[str, str]:
        resolved = resolve_vault_path(path)
        try:
            st = resolved.stat()
            sig = (str(resolved), st.st_mtime_ns, st.st_size)
        except OSError:
            return {}
        with self._lock:
            if self._sig == sig:
                return dict(self._entries)
            entries = parse_env_file(resolved)
            self._sig = sig
            self._entries = entries
            return dict(entries)

    def reset(self) -> None:
        with self._lock:
            self._sig = None
            self._entries.clear()


class _JwksCache:
    def __init__(self, url: str = DEFAULT_OIDC_JWKS_URL, ttl_sec: int = JWKS_TTL_SEC) -> None:
        self._url = url
        self._ttl_sec = ttl_sec
        self._lock = threading.Lock()
        self._keys: dict[str, dict[str, Any]] = {}
        self._expires_at: float = 0.0

    def _fetch(self) -> dict[str, dict[str, Any]]:
        req = urllib.request.Request(
            self._url,
            headers={"User-Agent": "OpenCELST-Vault-OIDC/1.0"},
        )
        with urllib.request.urlopen(req, timeout=8) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        out: dict[str, dict[str, Any]] = {}
        for jwk in data.get("keys") or []:
            if isinstance(jwk, dict) and jwk.get("kid"):
                out[str(jwk["kid"])] = jwk
        return out

    def get_jwk(self, kid: str, *, force_refresh: bool = False) -> Optional[dict[str, Any]]:
        now = time.monotonic()
        with self._lock:
            if not force_refresh and now < self._expires_at and kid in self._keys:
                return self._keys[kid]
        try:
            fetched = self._fetch()
        except Exception:
            with self._lock:
                return self._keys.get(kid)
        with self._lock:
            self._keys = fetched
            self._expires_at = time.monotonic() + self._ttl_sec
            return self._keys.get(kid)

    def reset(self) -> None:
        with self._lock:
            self._keys.clear()
            self._expires_at = 0.0


_IP_LIMITER = _VaultIpLimiter()
_NONCE_CACHE = _NonceCache()
_VAULT_CACHE = _VaultFileCache()
_JWKS_CACHE = _JwksCache()

# Optional test hook overriding JWKS lookup: callable(kid: str) -> Optional[dict[str, Any]]
_JWKS_OVERRIDE: Optional[Callable[[str], Optional[dict[str, Any]]]] = None
# Optional DB IP whitelist checker hook wired by app.py without circular imports.
_IP_WHITELIST_CHECKER: Optional[Callable[[str], bool]] = None


def set_jwks_override_for_tests(fn: Optional[Callable[[str], Optional[dict[str, Any]]]]) -> None:
    global _JWKS_OVERRIDE
    _JWKS_OVERRIDE = fn


def set_ip_whitelist_checker(fn: Optional[Callable[[str], bool]]) -> None:
    global _IP_WHITELIST_CHECKER
    _IP_WHITELIST_CHECKER = fn


def unban_vault_ip(ip: str = "") -> int:
    return _IP_LIMITER.unban(ip)


def list_vault_banned_ips() -> list[dict[str, Any]]:
    return _IP_LIMITER.list_banned()


def _is_vault_ip_whitelisted(ip: str, entries: Mapping[str, str]) -> bool:
    clean = str(ip or "").strip()
    if not clean or clean == "unknown":
        return False
    raw_allow = (
        str(entries.get("VAULT_IP_ALLOWLIST") or "").strip()
        or str(os.environ.get("VAULT_IP_ALLOWLIST") or "").strip()
    )
    if raw_allow:
        try:
            ip_obj = ipaddress.ip_address(clean)
        except ValueError:
            ip_obj = None
        if ip_obj is not None:
            for part in re.split(r"[,;\s]+", raw_allow):
                tok = part.strip()
                if not tok:
                    continue
                try:
                    if "/" in tok:
                        net = ipaddress.ip_network(tok, strict=False)
                        if ip_obj.version == net.version and ip_obj in net:
                            return True
                    else:
                        if ip_obj == ipaddress.ip_address(tok):
                            return True
                except ValueError:
                    continue
    if _IP_WHITELIST_CHECKER is not None:
        try:
            if _IP_WHITELIST_CHECKER(clean):
                return True
        except Exception:
            pass
    return False


def reset_vault_state_for_tests() -> None:
    _IP_LIMITER.reset()
    _NONCE_CACHE.reset()
    _VAULT_CACHE.reset()
    _JWKS_CACHE.reset()


def _client_ip(request: Request) -> str:
    h = request.headers
    ip = (
        (h.get("cf-connecting-ip") or "").strip()
        or (h.get("x-forwarded-for") or "").split(",")[0].strip()
    )
    if not ip and request.client:
        ip = request.client.host
    return ip or "unknown"


def _not_found():
    if JSONResponse is None:  # pragma: no cover
        return (404, {"detail": "Not Found"}, dict(_NO_STORE_HEADERS))
    return JSONResponse(
        {"detail": "Not Found"},
        status_code=404,
        headers=_NO_STORE_HEADERS,
    )


def _verify_oidc_jwt(token: str, entries: Mapping[str, str]) -> bool:
    if not token:
        return False
    try:
        import jwt  # type: ignore
        from jwt.algorithms import RSAAlgorithm  # type: ignore
    except ImportError:
        return False

    try:
        header = jwt.get_unverified_header(token)
    except Exception:
        return False
    if str(header.get("alg") or "") != "RS256":
        return False
    kid = str(header.get("kid") or "").strip()
    if not kid:
        return False

    if _JWKS_OVERRIDE is not None:
        jwk = _JWKS_OVERRIDE(kid)
    else:
        jwk = _JWKS_CACHE.get_jwk(kid, force_refresh=False)
        if jwk is None:
            jwk = _JWKS_CACHE.get_jwk(kid, force_refresh=True)
    if not isinstance(jwk, dict):
        return False

    audience = (entries.get("VAULT_OIDC_AUDIENCE") or DEFAULT_OIDC_AUDIENCE).strip()
    allowed_repo = (entries.get("VAULT_ALLOWED_REPO") or DEFAULT_ALLOWED_REPO).strip()
    allowed_workflow = (entries.get("VAULT_ALLOWED_WORKFLOW") or DEFAULT_ALLOWED_WORKFLOW).strip()
    allowed_ref = (entries.get("VAULT_ALLOWED_REF") or DEFAULT_ALLOWED_REF).strip()
    allowed_owner = allowed_repo.split("/", 1)[0]

    try:
        public_key = RSAAlgorithm.from_jwk(json.dumps(jwk))
        claims = jwt.decode(
            token,
            key=public_key,
            algorithms=["RS256"],
            audience=audience,
            issuer=DEFAULT_OIDC_ISSUER,
            leeway=60,
            options={
                "require": [
                    "exp",
                    "iat",
                    "iss",
                    "aud",
                    "sub",
                    "repository",
                    "job_workflow_ref",
                    "event_name",
                ]
            },
        )
    except Exception:
        return False

    if str(claims.get("repository") or "") != allowed_repo:
        return False
    if str(claims.get("repository_owner") or allowed_owner) != allowed_owner:
        return False
    if str(claims.get("event_name") or "") not in ALLOWED_OIDC_EVENTS:
        return False
    claim_ref = str(claims.get("ref") or "")
    if claim_ref != allowed_ref and not (
        claim_ref.startswith("refs/tags/v") and allowed_ref == DEFAULT_ALLOWED_REF
    ):
        return False
    wf_ref = str(claims.get("job_workflow_ref") or "")
    allowed_set = set(DEFAULT_ALLOWED_WORKFLOWS)
    for item in allowed_workflow.split(","):
        s = item.strip()
        if s:
            allowed_set.add(s)
    if not any(wf_ref.startswith(f"{w}@") for w in allowed_set):
        return False
    return True


def resolve_scope_secrets(scope: str, entries: Mapping[str, str]) -> dict[str, str]:
    """Return ONLY allowlisted CI secrets for ``scope``, enforcing runtime denylist."""
    specs = _SCOPE_SPECS.get(scope)
    if not specs:
        return {}
    out: dict[str, str] = {}
    for out_name, vault_key, is_b64, default_val in specs:
        if _is_denied_output_key(out_name):
            raise RuntimeError(f"Refusing to expose runtime key via CI vault: {out_name}")
        raw = entries.get(vault_key, "").strip()
        if not raw:
            if default_val:
                out[out_name] = default_val
            continue
        if is_b64:
            try:
                decoded = _decode_b64_value(raw)
            except Exception:
                continue
            if out_name == "VPS_SSH_KEY" and decoded and not decoded.endswith("\n"):
                decoded += "\n"
            out[out_name] = decoded
        else:
            out[out_name] = raw

    if scope == "vps_deploy" and out.get("VPS_HOST"):
        out.setdefault("VPS_USER", "root")
        out.setdefault("VPS_PORT", "22")
    return out


def vault_health_status() -> dict[str, Any]:
    """Public non-sensitive health status (never leaks paths, routes, key names, or counts)."""
    entries = _VAULT_CACHE.get()
    vault_key = entries.get("VAULT_API_KEY", "").strip()
    oidc_required = entries.get("VAULT_REQUIRE_OIDC", "1").strip() != "0"
    return {
        "enabled": len(vault_key) >= _MIN_VAULT_KEY_LEN,
        "oidc_required": oidc_required,
    }


async def fetch_vault_secrets(route_id: str, request: Request):
    ip = _client_ip(request)
    entries = _VAULT_CACHE.get()
    whitelisted = _is_vault_ip_whitelisted(ip, entries)
    if not whitelisted and _IP_LIMITER.is_banned(ip):
        return _not_found()

    def _fail():
        if not whitelisted:
            _IP_LIMITER.record_failure(ip)
        return _not_found()

    vault_key = entries.get("VAULT_API_KEY", "").strip()
    if len(vault_key) < _MIN_VAULT_KEY_LEN:
        return _fail()

    expected_route = compute_route_id(vault_key)
    if not hmac.compare_digest(route_id.strip(), expected_route):
        return _fail()

    ts_raw = (request.headers.get("x-vault-timestamp") or "").strip()
    nonce = (request.headers.get("x-vault-nonce") or "").strip()
    sig = (request.headers.get("x-vault-signature") or "").strip().lower()
    if not ts_raw or not nonce or not sig:
        return _fail()

    try:
        ts_val = int(ts_raw)
    except ValueError:
        return _fail()
    if abs(time.time() - ts_val) > TIMESTAMP_SKEW_SEC:
        return _fail()

    if not _NONCE_RE.match(nonce):
        return _fail()
    if not _NONCE_CACHE.check_and_add(nonce):
        return _fail()

    body_bytes = await request.body()
    try:
        payload = json.loads(body_bytes.decode("utf-8"))
    except Exception:
        return _fail()
    if not isinstance(payload, dict):
        return _fail()
    scope = str(payload.get("scope") or "").strip()
    if scope not in CI_SCOPES:
        return _fail()

    expected_sig = compute_request_signature(
        vault_key,
        timestamp=ts_raw,
        nonce=nonce,
        scope=scope,
        body_bytes=body_bytes,
    )
    if not hmac.compare_digest(sig, expected_sig):
        return _fail()

    oidc_required = entries.get("VAULT_REQUIRE_OIDC", "1").strip() != "0"
    if oidc_required:
        oidc_token = (request.headers.get("x-github-oidc-token") or "").strip()
        if not _verify_oidc_jwt(oidc_token, entries):
            return _fail()

    scoped_secrets = resolve_scope_secrets(scope, entries)
    return JSONResponse(
        {"scope": scope, "secrets": scoped_secrets},
        status_code=200,
        headers=_NO_STORE_HEADERS,
    )


router = APIRouter(include_in_schema=False) if HAS_FASTAPI else None
if router is not None:
    router.add_api_route(
        "/api/internal/v1/{route_id}/secrets",
        fetch_vault_secrets,
        methods=["POST"],
        include_in_schema=False,
    )


def _main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="OpenCELST VPS secret vault manager")
    parser.add_argument("--reorganize", action="store_true", help="Reorganize & secure vault file")
    parser.add_argument("--target", default=str(DEFAULT_VAULT_PATH), help="Target vault path")
    parser.add_argument("--legacy-env", default="", help="Optional legacy server/.env to merge")
    parser.add_argument("--bootstrap-file", default="", help="Optional CI bootstrap secrets file")
    parser.add_argument("--remove-legacy-env", action="store_true", help="Remove legacy env after merge")
    parser.add_argument("--check", action="store_true", help="Check vault permissions and Gemini hygiene")
    args = parser.parse_args(argv)

    target = Path(args.target)
    if args.reorganize:
        legacy = Path(args.legacy_env) if args.legacy_env else None
        bootstrap = _parse_bootstrap_file(Path(args.bootstrap_file)) if args.bootstrap_file else None
        summary = reorganize_vault_file(
            target,
            legacy_env_path=legacy,
            bootstrap_updates=bootstrap,
            remove_legacy_env=args.remove_legacy_env,
        )
        print(json.dumps(summary, ensure_ascii=False))
        return 0

    if args.check:
        if not target.exists():
            print(json.dumps({"ok": False, "error": "vault_missing"}))
            return 1
        entries = parse_env_file(target)
        gemini_left = [k for k in entries if is_forbidden_legacy_key(k)]
        mode = oct(target.stat().st_mode & 0o777)
        print(
            json.dumps({
                "ok": len(gemini_left) == 0 and len(entries.get("VAULT_API_KEY", "")) >= _MIN_VAULT_KEY_LEN,
                "mode": mode,
                "vault_key_configured": len(entries.get("VAULT_API_KEY", "")) >= _MIN_VAULT_KEY_LEN,
                "forbidden_legacy_count": len(gemini_left),
            })
        )
        return 0 if (not gemini_left and len(entries.get("VAULT_API_KEY", "")) >= _MIN_VAULT_KEY_LEN) else 1

    parser.print_help()
    return 2


if __name__ == "__main__":
    sys.exit(_main())
