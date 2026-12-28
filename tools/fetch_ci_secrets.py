#!/usr/bin/env python3
"""Fetch scoped CI secrets from the OpenCELST hardened VPS vault (pure Python 3 stdlib).

Security guarantees:
  - ``OPENCELST_VAULT_KEY`` is never sent over the wire; only an HMAC-SHA256 signature and
    opaque HMAC-derived route ID leave the runner.
  - Authenticates every request with a fresh GitHub Actions OIDC RS256 token.
  - Masks the derived route ID, OIDC token, and every returned secret line via ``::add-mask::``
    (flushed to stdout) BEFORE writing to ``$GITHUB_ENV``.
  - Never prints secret values, keys, or tokens on success or failure.
"""
from __future__ import annotations

import argparse
import hashlib
import hmac
import json
import os
import secrets
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Callable, Optional

DEFAULT_API_BASE = "https://api.opencelst.cv"
DEFAULT_AUDIENCE = "https://api.opencelst.cv"
ROUTE_DERIVATION_LABEL = b"opencelst-vault-route-v1"
MAX_ATTEMPTS = 3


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


def _emit_mask(value: str, stream=None) -> None:
    if not value:
        return
    out = sys.stdout if stream is None else stream
    out.write(f"::add-mask::{value}\n")
    out.flush()


def mask_secret_value(value: str, stream=None) -> None:
    if not value:
        return
    # Emit full value if single-line, and every non-empty line for multiline secrets (e.g. PEM keys).
    if "\n" not in value and "\r" not in value:
        _emit_mask(value, stream=stream)
        return
    for line in value.splitlines():
        stripped = line.strip()
        if stripped:
            _emit_mask(stripped, stream=stream)


def fetch_github_oidc_token(
    *,
    audience: str = DEFAULT_AUDIENCE,
    env: Optional[dict[str, str]] = None,
    opener: Optional[Callable[..., object]] = None,
) -> str:
    src = os.environ if env is None else env
    req_url = (src.get("ACTIONS_ID_TOKEN_REQUEST_URL") or "").strip()
    req_tok = (src.get("ACTIONS_ID_TOKEN_REQUEST_TOKEN") or "").strip()
    if not req_url or not req_tok:
        raise RuntimeError(
            "Missing ACTIONS_ID_TOKEN_REQUEST_URL or ACTIONS_ID_TOKEN_REQUEST_TOKEN "
            "(ensure workflow has permissions: id-token: write)"
        )
    sep = "&" if "?" in req_url else "?"
    full_url = f"{req_url}{sep}audience={urllib.parse.quote(audience, safe='')}"
    req = urllib.request.Request(
        full_url,
        headers={
            "Authorization": f"bearer {req_tok}",
            "Accept": "application/json",
            "User-Agent": "OpenCELST-CI-Vault/1.0",
        },
        method="GET",
    )
    open_fn = urllib.request.urlopen if opener is None else opener
    try:
        with open_fn(req, timeout=15) as resp:  # type: ignore[attr-defined]
            data = json.loads(resp.read().decode("utf-8"))
    except Exception as exc:
        raise RuntimeError(f"Failed to acquire GitHub OIDC token ({type(exc).__name__})") from None
    token = str(data.get("value") or "").strip()
    if not token:
        raise RuntimeError("GitHub OIDC response missing token value")
    return token


def fetch_scope_secrets(
    *,
    vault_key: str,
    scope: str,
    oidc_token: str,
    api_base: str = DEFAULT_API_BASE,
    opener: Optional[Callable[..., object]] = None,
    sleep_fn: Callable[[float], None] = time.sleep,
) -> dict[str, str]:
    base = api_base.rstrip("/")
    route_id = compute_route_id(vault_key)
    url = f"{base}/api/internal/v1/{route_id}/secrets"
    body_bytes = json.dumps({"scope": scope}, separators=(",", ":")).encode("utf-8")
    open_fn = urllib.request.urlopen if opener is None else opener

    last_error = "unknown"
    for attempt in range(1, MAX_ATTEMPTS + 1):
        ts = str(int(time.time()))
        nonce = secrets.token_hex(16)
        sig = compute_request_signature(
            vault_key,
            timestamp=ts,
            nonce=nonce,
            scope=scope,
            body_bytes=body_bytes,
        )
        req = urllib.request.Request(
            url,
            data=body_bytes,
            headers={
                "Content-Type": "application/json",
                "Accept": "application/json",
                "User-Agent": "OpenCELST-CI-Vault/1.0",
                "X-Vault-Timestamp": ts,
                "X-Vault-Nonce": nonce,
                "X-Vault-Signature": sig,
                "X-GitHub-OIDC-Token": oidc_token,
            },
            method="POST",
        )
        try:
            with open_fn(req, timeout=20) as resp:  # type: ignore[attr-defined]
                raw = resp.read().decode("utf-8")
            parsed = json.loads(raw)
            sec_map = parsed.get("secrets")
            if not isinstance(sec_map, dict):
                raise RuntimeError("Vault response missing secrets object")
            return {str(k): str(v) for k, v in sec_map.items() if str(v) != ""}
        except urllib.error.HTTPError as he:
            last_error = f"HTTP {he.code}"
            if he.code in (500, 502, 503, 504, 429) and attempt < MAX_ATTEMPTS:
                sleep_fn(1.5 * attempt)
                continue
            break
        except Exception as exc:
            last_error = type(exc).__name__
            if attempt < MAX_ATTEMPTS:
                sleep_fn(1.5 * attempt)
                continue
            break

    raise RuntimeError(f"Vault fetch failed for scope '{scope}' ({last_error})")


def write_github_env(env_path: Path, values: dict[str, str]) -> None:
    if not values:
        return
    env_path.parent.mkdir(parents=True, exist_ok=True)
    with env_path.open("a", encoding="utf-8", newline="\n") as fh:
        for key, val in values.items():
            delimiter = f"__OC_EOF_{secrets.token_hex(12)}__"
            while delimiter in val:
                delimiter = f"__OC_EOF_{secrets.token_hex(12)}__"
            fh.write(f"{key}<<{delimiter}\n{val}\n{delimiter}\n")


def write_github_output(output_path: Path, values: dict[str, str]) -> None:
    if not values:
        return
    output_path.parent.mkdir(parents=True, exist_ok=True)
    with output_path.open("a", encoding="utf-8", newline="\n") as fh:
        for key, val in values.items():
            fh.write(f"{key}={val}\n")


def main(argv: Optional[list[str]] = None, *, stream=None) -> int:
    parser = argparse.ArgumentParser(description="Fetch scoped CI secrets from OpenCELST VPS vault")
    parser.add_argument(
        "--scope",
        action="append",
        required=True,
        help="Secret scope to fetch (may be repeated)",
    )
    parser.add_argument("--api-base", default=DEFAULT_API_BASE)
    parser.add_argument("--audience", default=DEFAULT_AUDIENCE)
    parser.add_argument("--optional", action="store_true", help="Allow empty secret results")
    parser.add_argument("--github-env", default=os.environ.get("GITHUB_ENV", ""))
    parser.add_argument("--github-output", default=os.environ.get("GITHUB_OUTPUT", ""))
    args = parser.parse_args(argv)

    out = sys.stdout if stream is None else stream
    vault_key = (os.environ.get("OPENCELST_VAULT_KEY") or "").strip()
    if not vault_key:
        if args.optional:
            if args.github_output:
                outputs = {"has_secrets": "false"}
                if "vps_deploy" in args.scope:
                    outputs["vps_ready"] = "false"
                write_github_output(Path(args.github_output), outputs)
            out.write("[vault] OPENCELST_VAULT_KEY not set; optional fetch skipped.\n")
            out.flush()
            return 0
        sys.stderr.write("ERROR: OPENCELST_VAULT_KEY environment variable is required.\n")
        return 1

    # Mask the derived route ID immediately so it can never leak into logs.
    route_id = compute_route_id(vault_key)
    _emit_mask(route_id, stream=out)

    try:
        oidc_token = fetch_github_oidc_token(audience=args.audience)
    except Exception as exc:
        sys.stderr.write(f"ERROR: {exc}\n")
        return 1
    _emit_mask(oidc_token, stream=out)

    collected: dict[str, str] = {}
    for scope in args.scope:
        try:
            scoped = fetch_scope_secrets(
                vault_key=vault_key,
                scope=scope,
                oidc_token=oidc_token,
                api_base=args.api_base,
            )
        except Exception as exc:
            sys.stderr.write(f"ERROR: {exc}\n")
            return 1
        if not scoped and not args.optional:
            sys.stderr.write(f"ERROR: Vault returned no secrets for required scope '{scope}'.\n")
            return 1
        for k, v in scoped.items():
            mask_secret_value(v, stream=out)
            collected[k] = v

    if args.github_env and collected:
        write_github_env(Path(args.github_env), collected)

    if args.github_output:
        outputs = {"has_secrets": "true" if collected else "false"}
        if "vps_deploy" in args.scope:
            vps_ready = bool(collected.get("VPS_HOST", "").strip() and collected.get("VPS_SSH_KEY", "").strip())
            outputs["vps_ready"] = "true" if vps_ready else "false"
        write_github_output(Path(args.github_output), outputs)

    out.write(
        f"[vault OK] scopes={','.join(args.scope)} loaded_keys={','.join(sorted(collected.keys())) or '<none>'}\n"
    )
    out.flush()
    return 0


if __name__ == "__main__":
    sys.exit(main())
