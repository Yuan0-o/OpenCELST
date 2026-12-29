#!/usr/bin/env python3
"""OpenCELST 三邮箱运维与实测 CLI（纯标准库）。

职责分工：
  * noreply@opencelst.cv  — 系统自动邮件（验证码 / 欢迎 / 注销 / 换绑 / 解绑 / Premium 感谢 / 邀请奖励）；Cloudflare 入站拒收不转发（默认 drop，可选 --noreply-action reject）
  * hello@opencelst.cv    — 官方公告邮件；Cloudflare 入站转发至 yuan47578+yilec8529+polesmini1
  * support@opencelst.cv  — 仅用于用户反馈与回复（同时作为系统/公告邮件的 Reply-To）；Cloudflare 入站转发至 yuan47578+yilec8529+polesmini1

子命令：
  * setup-cloudflare   — 将 noreply@opencelst.cv 设为拒收不转发（默认 drop，可选 --noreply-action reject），并将 support@opencelst.cv 与 hello@opencelst.cv 转发至三邮箱（通过 Cloudflare Email Worker 扇出）
  * setup-providers    — 校验 Resend 域名验证状态，在 Brevo 幂等注册发件人，并检查/添加/验证 SMTP2GO 域名
  * setup-smtp2go-dns  — 通过 Cloudflare DNS API 配置 SMTP2GO DKIM/Return-Path/Tracking CNAME 并合并重复 SPF 记录
  * save-smtp2go-key   — 无回显保存 SMTP2GO_API_KEY 到 VPS secrets.env/.env（同时设置默认优先级顺序 Brevo→Resend→SMTP2GO）
  * failover-test      — 实测 SMTP2GO 直发及 Brevo/Resend 冷却时无缝切换到 SMTP2GO
  * smoke-test         — 实测发送三封邮件（noreply 验证码 / hello 公告 / support 回复测试）
  * send-announcement  — 使用 hello@opencelst.cv 发送单封官方公告邮件
  * all                — 依次执行 setup-cloudflare、setup-providers 与 smoke-test

安全铁律：
  * 自动从进程环境变量或 /etc/opencelst/secrets.env / server/.env 读取配置（显式环境变量优先）
  * 绝不打印任何 API Key、Token 或密钥明文
"""
from __future__ import annotations

import argparse
import asyncio
import getpass
import json
import os
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Callable, Mapping, Optional, Sequence

TOOLS_DIR = Path(__file__).resolve().parent
SERVER_DIR = TOOLS_DIR.parent
ROOT_DIR = SERVER_DIR.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from server import auth_core as core  # noqa: E402
from server import mail_router  # noqa: E402
from server import secret_vault  # noqa: E402

SOURCE_EMAIL = "support@opencelst.cv"
NOREPLY_EMAIL = "noreply@opencelst.cv"
HELLO_EMAIL = "hello@opencelst.cv"
TARGET_EMAILS: tuple[str, ...] = (NOREPLY_EMAIL, HELLO_EMAIL)
DROP_MAILBOXES: tuple[str, ...] = (NOREPLY_EMAIL,)
DROP_ACTIONS: list[dict[str, Any]] = [{"type": "drop"}]
FORWARD_MAILBOXES: tuple[str, ...] = (SOURCE_EMAIL, HELLO_EMAIL)
ALL_MAILBOXES: tuple[str, ...] = (
    SOURCE_EMAIL,
    NOREPLY_EMAIL,
    HELLO_EMAIL,
)
SENDER_DISPLAY_NAMES: dict[str, str] = {
    "support@opencelst.cv": "OpenCELST Support",
    "noreply@opencelst.cv": "OpenCELST",
    "hello@opencelst.cv": "OpenCELST",
}
DEFAULT_FORWARD_TARGETS: tuple[str, ...] = (
    "yuan47578@gmail.com",
    "yilec8529@gmail.com",
    "polesmini1@gmail.com",
)
DEFAULT_EMAIL_WORKER_NAME = "opencelst-mail-forwarder"
TARGET_DOMAIN = "opencelst.cv"
DEFAULT_SENDER_NAME = "OpenCELST"
DEFAULT_ENV_PATHS: tuple[Path, ...] = (
    Path("/etc/opencelst/secrets.env"),
    SERVER_DIR / ".env",
)


def load_env(env_file: Optional[Path] = None) -> dict[str, str]:
    """Load env from explicit file or default vault/.env, overlaid by os.environ."""
    merged: dict[str, str] = {}
    candidates = [env_file] if env_file is not None else list(DEFAULT_ENV_PATHS)
    for path in candidates:
        if path is not None and path.is_file():
            try:
                parsed = secret_vault.parse_env_file(path)
                merged.update(parsed)
                if env_file is not None:
                    break
            except OSError:
                continue
    for k, v in os.environ.items():
        if v:
            merged[k] = v
    return merged


def _http_json(
    method: str,
    url: str,
    *,
    headers: Mapping[str, str],
    body: Optional[dict[str, Any]] = None,
    timeout: float = 20.0,
) -> tuple[int, Any]:
    data = None
    req_headers = dict(headers)
    if body is not None:
        data = json.dumps(body).encode("utf-8")
        req_headers.setdefault("Content-Type", "application/json")
    req_headers.setdefault("Accept", "application/json")
    req = urllib.request.Request(url, data=data, headers=req_headers, method=method.upper())
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            status = int(getattr(resp, "status", 200))
            raw = resp.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as exc:
        status = int(exc.code)
        raw = exc.read().decode("utf-8", errors="replace") if exc.fp is not None else ""
    try:
        parsed = json.loads(raw) if raw.strip() else {}
    except ValueError:
        parsed = {"raw": raw[:300]}
    return status, parsed


def parse_forward_targets(
    raw: Optional[str | Sequence[str]],
    env: Optional[Mapping[str, str]] = None,
) -> list[str]:
    """Parse forwarding destination emails, falling back to MAIL_FORWARD_TO then defaults.

    Supports '+' shorthand (e.g. 'yuan47578+yilec8529+polesmini1') when a token
    does not contain '@', while keeping Gmail '+tag@gmail.com' addresses intact.
    """
    raw_entries: list[str] = []
    if raw is None:
        env_raw = (env or {}).get("MAIL_FORWARD_TO", "").strip() if env is not None else ""
        if env_raw:
            raw_entries = [env_raw]
        else:
            raw_entries = list(DEFAULT_FORWARD_TARGETS)
    elif isinstance(raw, str):
        raw_entries = [raw]
    else:
        raw_entries = [str(entry) for entry in raw]

    items: list[str] = []
    for entry in raw_entries:
        for part in entry.replace(";", ",").split(","):
            token = part.strip()
            if not token:
                continue
            if "@" not in token and "+" in token:
                for sub in token.split("+"):
                    addr = sub.strip()
                    if addr:
                        items.append(addr)
            else:
                items.append(token)
    if not items:
        items = list(DEFAULT_FORWARD_TARGETS)
    deduped: list[str] = []
    seen: set[str] = set()
    for addr in items:
        low = addr.lower()
        if low not in seen:
            deduped.append(addr)
            seen.add(low)
    return deduped


def build_email_forwarder_worker_js(
    recipients: Sequence[str],
    *,
    reject_mailboxes: Sequence[str] = DROP_MAILBOXES,
    forward_mailboxes: Sequence[str] = FORWARD_MAILBOXES,
) -> str:
    """Return ES-module Cloudflare Email Worker JS that rejects noreply@ and forwards support@/hello@."""
    clean_recipients = [str(r).strip() for r in recipients if str(r).strip()]
    clean_reject = [str(m).strip().lower() for m in reject_mailboxes if str(m).strip()]
    clean_forward = [str(m).strip().lower() for m in forward_mailboxes if str(m).strip()]
    recipients_json = json.dumps(clean_recipients, ensure_ascii=False)
    reject_json = json.dumps(clean_reject, ensure_ascii=False)
    forward_json = json.dumps(clean_forward, ensure_ascii=False)
    return (
        "// Managed by OpenCELST server/tools/mail_ops.py\n"
        f"const RECIPIENTS = {recipients_json};\n"
        f"const REJECT_MAILBOXES = {reject_json};\n"
        f"const FORWARD_MAILBOXES = {forward_json};\n"
        "function extractAddress(raw) {\n"
        '  const text = String(raw || "").trim();\n'
        "  const match = text.match(/<([^>]+)>/);\n"
        "  return (match ? match[1] : text).trim().toLowerCase();\n"
        "}\n"
        "export default {\n"
        "  async email(message, env, ctx) {\n"
        "    const to = extractAddress(message.to);\n"
        "    if (REJECT_MAILBOXES.includes(to)) {\n"
        '      message.setReject("noreply@opencelst.cv does not accept incoming email. Please contact support@opencelst.cv.");\n'
        "      return;\n"
        "    }\n"
        "    if (FORWARD_MAILBOXES.length > 0 && !FORWARD_MAILBOXES.includes(to)) {\n"
        '      message.setReject("Recipient address is not enabled for forwarding.");\n'
        "      return;\n"
        "    }\n"
        "    const results = await Promise.allSettled(\n"
        "      RECIPIENTS.map((addr) => message.forward(addr))\n"
        "    );\n"
        '    const okCount = results.filter((r) => r.status === "fulfilled").length;\n'
        "    if (okCount === 0) {\n"
        '      const firstErr = results.find((r) => r.status === "rejected");\n'
        '      const reason = firstErr && firstErr.reason ? String(firstErr.reason) : "all forwards failed";\n'
        '      message.setReject("Forwarding failed: " + reason);\n'
        "    }\n"
        "  },\n"
        "};\n"
    )


def _http_multipart_put(
    url: str,
    *,
    headers: Mapping[str, str],
    parts: Sequence[tuple[str, Optional[str], str, bytes]],
    timeout: float = 20.0,
) -> tuple[int, Any]:
    """Send an RFC 7578 multipart/form-data PUT request using stdlib urllib."""
    boundary = f"----OpenCELSTBoundary{os.urandom(12).hex()}"
    chunks: list[bytes] = []
    for field_name, filename, content_type, data_bytes in parts:
        chunks.append(f"--{boundary}\r\n".encode("utf-8"))
        disp = f'form-data; name="{field_name}"'
        if filename:
            disp += f'; filename="{filename}"'
        chunks.append(f"Content-Disposition: {disp}\r\n".encode("utf-8"))
        if content_type:
            chunks.append(f"Content-Type: {content_type}\r\n".encode("utf-8"))
        chunks.append(b"\r\n")
        chunks.append(data_bytes)
        chunks.append(b"\r\n")
    chunks.append(f"--{boundary}--\r\n".encode("utf-8"))
    body = b"".join(chunks)

    req_headers = dict(headers)
    req_headers["Content-Type"] = f"multipart/form-data; boundary={boundary}"
    req_headers.setdefault("Accept", "application/json")
    req = urllib.request.Request(url, data=body, headers=req_headers, method="PUT")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            status = int(getattr(resp, "status", 200))
            raw = resp.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as exc:
        status = int(exc.code)
        raw = exc.read().decode("utf-8", errors="replace") if exc.fp is not None else ""
    try:
        parsed = json.loads(raw) if raw.strip() else {}
    except ValueError:
        parsed = {"raw": raw[:300]}
    return status, parsed


def _resolve_cf_account_id(
    env: Mapping[str, str],
    zone_id: str,
    headers: Mapping[str, str],
    http_fn: Callable[..., tuple[int, Any]] = _http_json,
) -> str:
    account_id = (env.get("CF_ACCOUNT_ID") or env.get("CI_CF_ACCOUNT_ID") or "").strip()
    if account_id:
        return account_id
    st, data = http_fn(
        "GET",
        f"https://api.cloudflare.com/client/v4/zones/{zone_id}",
        headers=headers,
    )
    if 200 <= st < 300 and isinstance(data, dict) and data.get("success", True):
        res = data.get("result")
        if isinstance(res, dict):
            acct = res.get("account")
            if isinstance(acct, dict):
                return str(acct.get("id") or "").strip()
    return ""


def _reconcile_cf_destinations(
    account_id: str,
    targets: Sequence[str],
    headers: Mapping[str, str],
    *,
    dry_run: bool = False,
    http_fn: Callable[..., tuple[int, Any]] = _http_json,
) -> tuple[list[str], dict[str, str]]:
    """Resolve and register Cloudflare Email Routing destination addresses.

    Matches exact email first, then falls back to local-part match so addresses
    already registered on Cloudflare under a different domain are reused cleanly.
    """
    base_url = f"https://api.cloudflare.com/client/v4/accounts/{account_id}/email/routing/addresses"
    st, data = http_fn("GET", f"{base_url}?per_page=100", headers=headers)
    if not (200 <= st < 300) or not isinstance(data, dict) or not data.get("success", True):
        fallback_targets = [
            t.strip() if "@" in t else f"{t.strip()}@gmail.com"
            for t in targets
            if t.strip()
        ]
        return fallback_targets, {t: f"lookup_http_{st}" for t in fallback_targets}
    raw_items = data.get("result")
    if not isinstance(raw_items, list):
        fallback_targets = [
            t.strip() if "@" in t else f"{t.strip()}@gmail.com"
            for t in targets
            if t.strip()
        ]
        return fallback_targets, {t: "unexpected_payload" for t in fallback_targets}

    by_email: dict[str, dict[str, Any]] = {}
    by_local: dict[str, list[dict[str, Any]]] = {}
    for item in raw_items:
        if not isinstance(item, dict):
            continue
        addr = str(item.get("email") or "").strip()
        if not addr:
            continue
        addr_low = addr.lower()
        by_email[addr_low] = item
        local = addr_low.split("@", 1)[0]
        by_local.setdefault(local, []).append(item)

    resolved: list[str] = []
    seen_resolved: set[str] = set()
    statuses: dict[str, str] = {}

    for target in targets:
        t_clean = target.strip()
        if not t_clean:
            continue
        t_low = t_clean.lower()
        t_local = t_low.split("@", 1)[0]
        matched = by_email.get(t_low)
        if matched is None:
            local_candidates = by_local.get(t_local) or []
            if local_candidates:
                matched = next(
                    (c for c in local_candidates if bool(c.get("verified"))),
                    local_candidates[0],
                )
        if matched is not None:
            actual_email = str(matched.get("email") or t_clean).strip()
            is_verified = bool(matched.get("verified"))
            statuses[actual_email] = "verified" if is_verified else "pending_verification"
            if actual_email.lower() not in seen_resolved:
                resolved.append(actual_email)
                seen_resolved.add(actual_email.lower())
            continue

        create_email = t_clean if "@" in t_clean else f"{t_clean}@gmail.com"
        if dry_run:
            statuses[create_email] = "would_create"
        else:
            pst, pdata = http_fn("POST", base_url, headers=headers, body={"email": create_email})
            if 200 <= pst < 300 and isinstance(pdata, dict) and pdata.get("success", True):
                statuses[create_email] = "created_pending_verification"
            else:
                statuses[create_email] = f"error_create_http_{pst}"
        if create_email.lower() not in seen_resolved:
            resolved.append(create_email)
            seen_resolved.add(create_email.lower())

    return resolved, statuses


def _find_literal_to_rule(rules: list[dict[str, Any]], address: str) -> Optional[dict[str, Any]]:
    addr_low = address.strip().lower()
    for rule in rules:
        if not isinstance(rule, dict):
            continue
        matchers = rule.get("matchers")
        if not isinstance(matchers, list):
            continue
        for m in matchers:
            if not isinstance(m, dict):
                continue
            if (
                str(m.get("type") or "").lower() == "literal"
                and str(m.get("field") or "").lower() == "to"
                and str(m.get("value") or "").strip().lower() == addr_low
            ):
                return rule
    return None


def _normalize_actions(actions: Any) -> list[dict[str, Any]]:
    if not isinstance(actions, list):
        return []
    normalized: list[dict[str, Any]] = []
    for item in actions:
        if not isinstance(item, dict):
            continue
        atype = str(item.get("type") or "").strip().lower()
        vals = item.get("value")
        norm_item: dict[str, Any] = {"type": atype}
        if atype == "drop" and (vals is None or (isinstance(vals, list) and len(vals) == 0)):
            pass
        elif isinstance(vals, list):
            norm_item["value"] = sorted(str(v).strip() for v in vals)
        elif vals is not None:
            norm_item["value"] = vals
        normalized.append(norm_item)
    normalized.sort(key=lambda d: (d.get("type", ""), json.dumps(d.get("value", ""), sort_keys=True)))
    return normalized


def _upsert_routing_rule(
    base_url: str,
    headers: Mapping[str, str],
    rules: list[dict[str, Any]],
    *,
    mailbox: str,
    name: str,
    desired_actions: list[dict[str, Any]],
    dry_run: bool,
    http_fn: Callable[..., tuple[int, Any]],
    status_suffix: str = "",
) -> tuple[str, bool]:
    desired_actions_norm = _normalize_actions(desired_actions)
    existing = _find_literal_to_rule(rules, mailbox)
    desired_body = {
        "name": name,
        "enabled": True,
        "matchers": [{"type": "literal", "field": "to", "value": mailbox}],
        "actions": desired_actions,
    }
    if existing is None:
        if dry_run:
            return f"would_create{status_suffix}", True
        post_status, post_data = http_fn("POST", base_url, headers=headers, body=desired_body)
        if 200 <= post_status < 300 and isinstance(post_data, dict) and post_data.get("success", True):
            return f"created{status_suffix}", True
        return f"error_create_http_{post_status}", False

    existing_norm = _normalize_actions(existing.get("actions"))
    is_enabled = bool(existing.get("enabled", True))
    if existing_norm == desired_actions_norm and is_enabled:
        return f"unchanged{status_suffix}", True

    rule_id = str(existing.get("id") or existing.get("tag") or "").strip()
    if not rule_id:
        return "error_missing_rule_id", False
    if dry_run:
        return f"would_update{status_suffix}", True
    put_status, put_data = http_fn(
        "PUT", f"{base_url}/{rule_id}", headers=headers, body=desired_body
    )
    if 200 <= put_status < 300 and isinstance(put_data, dict) and put_data.get("success", True):
        return f"updated{status_suffix}", True
    return f"error_update_http_{put_status}", False


def setup_cloudflare_routing(
    env: Mapping[str, str],
    *,
    dry_run: bool = False,
    http_fn: Callable[..., tuple[int, Any]] = _http_json,
    upload_fn: Callable[..., tuple[int, Any]] = _http_multipart_put,
    forward_to: Optional[str | Sequence[str]] = None,
    worker_name: str = DEFAULT_EMAIL_WORKER_NAME,
    noreply_action: str = "drop",
) -> dict[str, Any]:
    action_mode = (noreply_action or "drop").strip().lower()
    if action_mode not in ("drop", "reject"):
        return {
            "ok": False,
            "error": f"invalid noreply_action: {action_mode}",
            "results": {},
        }

    token = (env.get("CF_API_TOKEN") or env.get("CI_CF_API_TOKEN") or "").strip()
    zone_id = (env.get("CF_ZONE_ID") or env.get("CI_CF_ZONE_ID") or "").strip()
    if not token or not zone_id:
        return {
            "ok": False,
            "error": "missing CF_API_TOKEN/CI_CF_API_TOKEN or CF_ZONE_ID/CI_CF_ZONE_ID",
            "results": {},
        }

    base_url = f"https://api.cloudflare.com/client/v4/zones/{zone_id}/email/routing/rules"
    headers = {"Authorization": f"Bearer {token}"}
    status, data = http_fn("GET", base_url, headers=headers)
    if not (200 <= status < 300) or not isinstance(data, dict) or not data.get("success", True):
        return {
            "ok": False,
            "error": f"failed to list Cloudflare Email Routing rules (http={status})",
            "results": {},
        }
    rules = data.get("result")
    if not isinstance(rules, list):
        return {"ok": False, "error": "unexpected Cloudflare rules payload", "results": {}}

    targets = parse_forward_targets(forward_to, env=env)
    resolved_targets = [t if "@" in t else f"{t}@gmail.com" for t in targets]
    dest_statuses: dict[str, str] = {}
    worker_status = "not_needed"
    worker_deployed = False
    multi_forward_ready = True
    warning = ""
    forward_actions: list[dict[str, Any]] = []
    forward_sync_mailboxes: tuple[str, ...] = FORWARD_MAILBOXES
    fallback_error = ""

    if len(targets) > 1 or action_mode == "reject":
        account_id = _resolve_cf_account_id(env, zone_id, headers, http_fn=http_fn)
        if account_id:
            resolved_targets, dest_statuses = _reconcile_cf_destinations(
                account_id,
                targets,
                headers,
                dry_run=dry_run,
                http_fn=http_fn,
            )
            if dry_run:
                worker_status = "would_deploy"
                worker_deployed = True
                forward_actions = [{"type": "worker", "value": [worker_name]}]
                forward_sync_mailboxes = FORWARD_MAILBOXES
                multi_forward_ready = True
            else:
                worker_js = build_email_forwarder_worker_js(
                    resolved_targets,
                    reject_mailboxes=DROP_MAILBOXES,
                    forward_mailboxes=FORWARD_MAILBOXES,
                )
                metadata_json = json.dumps(
                    {
                        "main_module": "worker.mjs",
                        "compatibility_date": "2025-01-01",
                    }
                ).encode("utf-8")
                w_url = f"https://api.cloudflare.com/client/v4/accounts/{account_id}/workers/scripts/{worker_name}"
                w_status, w_data = upload_fn(
                    w_url,
                    headers=headers,
                    parts=[
                        ("metadata", None, "application/json", metadata_json),
                        ("worker.mjs", "worker.mjs", "application/javascript+module", worker_js.encode("utf-8")),
                    ],
                )
                if 200 <= w_status < 300 and isinstance(w_data, dict) and w_data.get("success", True):
                    worker_status = "deployed"
                    worker_deployed = True
                    forward_actions = [{"type": "worker", "value": [worker_name]}]
                    forward_sync_mailboxes = FORWARD_MAILBOXES
                    multi_forward_ready = True
                else:
                    src_rule = _find_literal_to_rule(rules, SOURCE_EMAIL)
                    src_actions = src_rule.get("actions") if src_rule is not None else None
                    if not isinstance(src_actions, list) or not src_actions:
                        fallback_error = (
                            f"failed to deploy Email Worker {worker_name} (http={w_status}) "
                            f"and source rule for {SOURCE_EMAIL} has no actions to clone"
                        )
                    else:
                        forward_actions = src_actions
                        forward_sync_mailboxes = (HELLO_EMAIL,)
                        multi_forward_ready = False
                        worker_status = f"fallback_cloned_from_support (worker_http={w_status})"
                        warning = (
                            f"Cloudflare Email Worker upload returned HTTP {w_status}; "
                            "grant CF_API_TOKEN 'Workers Scripts: Edit' to auto-deploy 3-recipient forwarding."
                        )
        else:
            src_rule = _find_literal_to_rule(rules, SOURCE_EMAIL)
            src_actions = src_rule.get("actions") if src_rule is not None else None
            if not isinstance(src_actions, list) or not src_actions:
                fallback_error = (
                    "missing CF_ACCOUNT_ID/CI_CF_ACCOUNT_ID and could not resolve account id from zone; "
                    f"source rule for {SOURCE_EMAIL} also missing"
                )
            else:
                forward_actions = src_actions
                forward_sync_mailboxes = (HELLO_EMAIL,)
                multi_forward_ready = False
                worker_status = "fallback_cloned_no_account_id"
                warning = (
                    "Could not resolve Cloudflare account ID for Email Worker deploy; "
                    "set CF_ACCOUNT_ID and grant 'Workers Scripts: Edit' for 3-recipient forwarding."
                )
    else:
        forward_actions = [{"type": "forward", "value": [resolved_targets[0]]}]
        forward_sync_mailboxes = FORWARD_MAILBOXES

    results: dict[str, str] = {}
    all_ok = True

    # Always enforce noreply@ never forwards (default: drop; optional: Worker SMTP 550 reject).
    if action_mode == "reject" and worker_deployed:
        nr_status, nr_ok = _upsert_routing_rule(
            base_url,
            headers,
            rules,
            mailbox=NOREPLY_EMAIL,
            name=f"Reject {NOREPLY_EMAIL} via OpenCELST Worker (no forwarding)",
            desired_actions=[{"type": "worker", "value": [worker_name]}],
            dry_run=dry_run,
            http_fn=http_fn,
            status_suffix="_reject",
        )
    else:
        nr_status, nr_ok = _upsert_routing_rule(
            base_url,
            headers,
            rules,
            mailbox=NOREPLY_EMAIL,
            name=f"Drop {NOREPLY_EMAIL} (no forwarding)",
            desired_actions=DROP_ACTIONS,
            dry_run=dry_run,
            http_fn=http_fn,
            status_suffix="_drop",
        )
    results[NOREPLY_EMAIL] = nr_status
    if not nr_ok:
        all_ok = False

    if fallback_error:
        return {
            "ok": False,
            "error": fallback_error,
            "results": results,
        }

    for mailbox in forward_sync_mailboxes:
        mb_status, mb_ok = _upsert_routing_rule(
            base_url,
            headers,
            rules,
            mailbox=mailbox,
            name=f"Forward {mailbox} via OpenCELST",
            desired_actions=forward_actions,
            dry_run=dry_run,
            http_fn=http_fn,
        )
        results[mailbox] = mb_status
        if not mb_ok:
            all_ok = False

    payload: dict[str, Any] = {
        "ok": all_ok,
        "mailboxes": list(ALL_MAILBOXES),
        "drop_mailboxes": list(DROP_MAILBOXES),
        "forward_mailboxes": list(FORWARD_MAILBOXES),
        "noreply_action": action_mode,
        "forward_targets": resolved_targets,
        "destinations": dest_statuses,
        "worker": {
            "name": worker_name,
            "status": worker_status,
            "multi_forward_ready": multi_forward_ready,
        },
        "results": results,
    }
    if warning:
        payload["warning"] = warning
    return payload


def _strip_bearer(value: str) -> str:
    s = value.strip()
    if s.lower().startswith("bearer "):
        return s[7:].strip()
    return s


def _as_bool(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    return str(value or "").strip().lower() in ("true", "1", "yes", "verified", "pass")


def _normalize_smtp2go_domain_entry(item: Mapping[str, Any]) -> dict[str, Any]:
    inner = item.get("domain")
    if isinstance(inner, dict):
        merged = dict(inner)
        if "trackers" in item and "trackers" not in merged:
            merged["trackers"] = item["trackers"]
        if "verified" in item and item["verified"] is not None and merged.get("verified") is None:
            merged["verified"] = item["verified"]
        return merged
    return dict(item)


def _smtp2go_domain_cnames(domain_obj: Mapping[str, Any], domain: str = TARGET_DOMAIN) -> list[dict[str, str]]:
    records: list[dict[str, str]] = []
    seen_names: set[str] = set()
    dom_clean = domain.strip().strip(".")
    dom_low = dom_clean.lower()

    def _add(purpose: str, host: str, content: str) -> None:
        h = host.strip().strip(".")
        c = content.strip().strip(".")
        if not h or not c:
            return
        h_low = h.lower()
        if h_low in seen_names:
            return
        seen_names.add(h_low)
        records.append({"purpose": purpose, "type": "CNAME", "name": h, "content": c})

    def _qualify_host(raw_host: str) -> str:
        h = raw_host.strip().strip(".")
        if not h:
            return ""
        if h.lower() == dom_low or h.lower().endswith(f".{dom_low}"):
            return h
        return f"{h}.{dom_clean}"

    spf_obj = domain_obj.get("spf") if isinstance(domain_obj.get("spf"), dict) else {}
    rp_raw = str(
        domain_obj.get("returnpath_subdomain")
        or domain_obj.get("rpath_selector")
        or domain_obj.get("subdomain")
        or domain_obj.get("returnpath")
        or domain_obj.get("cname_subdomain")
        or spf_obj.get("host")
        or ""
    ).strip()
    if rp_raw:
        rp_target = str(
            domain_obj.get("returnpath_expected")
            or domain_obj.get("rpath_expected")
            or domain_obj.get("cname_expected")
            or spf_obj.get("value")
            or "return.smtp2go.net"
        ).strip()
        _add("return_path_spf", _qualify_host(rp_raw), rp_target)

    dkim_obj = domain_obj.get("dkim") if isinstance(domain_obj.get("dkim"), dict) else {}
    dkim_raw = str(
        domain_obj.get("dkim_record_name")
        or dkim_obj.get("host")
        or domain_obj.get("dkim_selector")
        or ""
    ).strip().strip(".")
    if dkim_raw:
        dkim_low = dkim_raw.lower()
        if "._domainkey" not in dkim_low:
            dkim_name = f"{dkim_raw}._domainkey.{dom_clean}"
        elif dkim_low.endswith("._domainkey"):
            dkim_name = f"{dkim_raw}.{dom_clean}"
        elif not dkim_low.endswith(f".{dom_low}"):
            dkim_name = f"{dkim_raw}.{dom_clean}"
        else:
            dkim_name = dkim_raw
        dkim_target = str(
            domain_obj.get("dkim_expected")
            or domain_obj.get("dkim_record_value")
            or dkim_obj.get("value")
            or "dkim.smtp2go.net"
        ).strip()
        _add("dkim", dkim_name, dkim_target)

    tracking_obj = domain_obj.get("tracking") if isinstance(domain_obj.get("tracking"), dict) else {}
    trk_raw = str(
        domain_obj.get("tracking_subdomain")
        or tracking_obj.get("host")
        or ""
    ).strip()
    if trk_raw:
        trk_target = str(
            domain_obj.get("tracking_expected")
            or tracking_obj.get("value")
            or "track.smtp2go.net"
        ).strip()
        _add("tracking", _qualify_host(trk_raw), trk_target)

    trackers = domain_obj.get("trackers")
    if isinstance(trackers, list):
        for trk in trackers:
            if not isinstance(trk, dict):
                continue
            thost = str(trk.get("full_domain") or trk.get("subdomain") or "").strip()
            if not thost:
                continue
            ttarget = str(trk.get("cname_expected") or trk.get("target") or "track.smtp2go.net").strip()
            _add("tracking", _qualify_host(thost), ttarget)

    return records


def _extract_smtp2go_domain_list(payload: Any) -> list[dict[str, Any]]:
    if not isinstance(payload, dict):
        return []
    data = payload.get("data")
    if isinstance(data, list):
        return [_normalize_smtp2go_domain_entry(d) for d in data if isinstance(d, dict)]
    if isinstance(data, dict):
        domains = data.get("domains")
        if isinstance(domains, list):
            return [_normalize_smtp2go_domain_entry(d) for d in domains if isinstance(d, dict)]
        if data.get("domain") or data.get("fulldomain"):
            return [_normalize_smtp2go_domain_entry(data)]
    return []


def _find_smtp2go_domain(payload: Any, target: str = TARGET_DOMAIN) -> Optional[dict[str, Any]]:
    target_low = target.strip().lower().rstrip(".")
    for item in _extract_smtp2go_domain_list(payload):
        candidates: list[str] = []
        if isinstance(item.get("fulldomain"), str):
            candidates.append(item["fulldomain"])
        if isinstance(item.get("domain"), str):
            candidates.append(item["domain"])
        if isinstance(item.get("name"), str):
            candidates.append(item["name"])
        dname = str(item.get("domain_name") or "").strip()
        tld = str(item.get("tld") or "").strip()
        if dname and tld:
            candidates.append(f"{dname}.{tld}")
        elif dname and "." in dname:
            candidates.append(dname)
        for cand in candidates:
            if cand.strip().lower().rstrip(".") == target_low:
                return item
    return None


def _is_smtp2go_domain_verified(domain_obj: Mapping[str, Any]) -> bool:
    if "verified" in domain_obj and domain_obj.get("verified") is not None:
        return _as_bool(domain_obj.get("verified"))
    if "dkim_verified" in domain_obj:
        if not _as_bool(domain_obj.get("dkim_verified")):
            return False
        rp_keys = [
            k
            for k in ("rpath_verified", "returnpath_verified", "cname_verified")
            if k in domain_obj and domain_obj.get(k) is not None
        ]
        if rp_keys:
            return any(_as_bool(domain_obj.get(k)) for k in rp_keys)
        return True
    dkim_obj = domain_obj.get("dkim")
    spf_obj = domain_obj.get("spf")
    if isinstance(dkim_obj, dict) and isinstance(spf_obj, dict):
        return _as_bool(dkim_obj.get("status")) and _as_bool(spf_obj.get("status"))
    return False


def _extract_smtp2go_error_info(payload: Any) -> dict[str, str]:
    info: dict[str, str] = {}
    if not isinstance(payload, dict):
        return info
    data = payload.get("data")
    data_dict = data if isinstance(data, dict) else {}
    code = str(data_dict.get("error_code") or payload.get("error_code") or "").strip()[:200]
    err = str(data_dict.get("error") or payload.get("error") or "").strip()[:200]
    if code:
        info["api_error_code"] = code
    if err:
        info["api_error"] = err
    return info


def _smtp2go_view_domain(
    http_fn: Callable[..., tuple[int, Any]],
    headers: Mapping[str, str],
    domain: str = TARGET_DOMAIN,
) -> tuple[int, Any]:
    st, data = http_fn(
        "POST",
        "https://api.smtp2go.com/v3/domain/view",
        headers=headers,
        body={"domain": domain},
    )
    if st == 400:
        st, data = http_fn(
            "POST",
            "https://api.smtp2go.com/v3/domain/view",
            headers=headers,
            body={},
        )
    return st, data


def _merge_spf_records(spf_values: list[str]) -> str:
    tokens: list[str] = []
    qualifier = "~all"
    for raw in spf_values:
        cleaned = raw.strip().strip('"').strip()
        for part in cleaned.split():
            low = part.lower()
            if low == "v=spf1":
                continue
            if low in ("-all", "~all", "?all", "+all"):
                if low == "-all" or (qualifier != "-all" and low == "~all"):
                    qualifier = low
                continue
            if part not in tokens:
                tokens.append(part)
    parts = ["v=spf1", *tokens, qualifier]
    return " ".join(parts)


def setup_providers(
    env: Mapping[str, str],
    *,
    dry_run: bool = False,
    http_fn: Callable[..., tuple[int, Any]] = _http_json,
) -> dict[str, Any]:
    out: dict[str, Any] = {"ok": True, "resend": {}, "brevo": {}, "smtp2go": {}}

    # 1. Resend: domain-level authorization covers all *@opencelst.cv addresses.
    resend_key = _strip_bearer(env.get("RESEND_API_KEY") or "")
    if not resend_key:
        out["resend"] = {"ok": False, "status": "missing_api_key"}
        out["ok"] = False
    else:
        st, data = http_fn(
            "GET",
            "https://api.resend.com/domains",
            headers={"Authorization": f"Bearer {resend_key}"},
        )
        if not (200 <= st < 300) or not isinstance(data, dict):
            out["resend"] = {"ok": False, "status": f"list_domains_http_{st}"}
            out["ok"] = False
        else:
            domains = data.get("data") if isinstance(data.get("data"), list) else []
            matched = next(
                (
                    d
                    for d in domains
                    if isinstance(d, dict) and str(d.get("name") or "").strip().lower() == TARGET_DOMAIN
                ),
                None,
            )
            if matched is None:
                out["resend"] = {"ok": False, "status": "domain_not_found", "domain": TARGET_DOMAIN}
                out["ok"] = False
            else:
                dom_status = str(matched.get("status") or "").strip().lower()
                is_verified = dom_status == "verified"
                out["resend"] = {
                    "ok": is_verified,
                    "domain": TARGET_DOMAIN,
                    "status": dom_status or "unknown",
                    "authorized_senders": list(ALL_MAILBOXES),
                }
                if not is_verified:
                    out["ok"] = False

    # 2. Brevo: register explicit senders if missing.
    brevo_key = (env.get("BREVO_API_KEY") or "").strip()
    if not brevo_key:
        out["brevo"] = {"ok": False, "status": "missing_api_key", "results": {}}
        out["ok"] = False
    else:
        bv_headers = {"api-key": brevo_key}
        st, data = http_fn("GET", "https://api.brevo.com/v3/senders", headers=bv_headers)
        if not (200 <= st < 300) or not isinstance(data, dict):
            out["brevo"] = {"ok": False, "status": f"list_senders_http_{st}", "results": {}}
            out["ok"] = False
        else:
            existing_senders = data.get("senders") if isinstance(data.get("senders"), list) else []
            existing_by_email: dict[str, dict[str, Any]] = {}
            for item in existing_senders:
                if isinstance(item, dict) and item.get("email"):
                    existing_by_email[str(item["email"]).strip().lower()] = item

            bv_results: dict[str, str] = {}
            bv_ok = True
            for target in ALL_MAILBOXES:
                found = existing_by_email.get(target.lower())
                if found is not None:
                    active = bool(found.get("active", True))
                    bv_results[target] = "exists_active" if active else "exists_inactive"
                    continue
                if dry_run:
                    bv_results[target] = "would_create"
                    continue
                cst, _ = http_fn(
                    "POST",
                    "https://api.brevo.com/v3/senders",
                    headers=bv_headers,
                    body={
                        "name": SENDER_DISPLAY_NAMES.get(target, DEFAULT_SENDER_NAME),
                        "email": target,
                    },
                )
                if 200 <= cst < 300:
                    bv_results[target] = "created"
                else:
                    bv_results[target] = f"error_create_http_{cst}"
                    bv_ok = False
            out["brevo"] = {"ok": bv_ok, "results": bv_results}
            if not bv_ok:
                out["ok"] = False

    # 3. SMTP2GO: optional until SMTP2GO_API_KEY is configured; verifies/adds sender domain.
    s2g_key = _strip_bearer(env.get("SMTP2GO_API_KEY") or "")
    if not s2g_key:
        out["smtp2go"] = {"ok": True, "configured": False, "status": "not_configured"}
    else:
        s2g_headers = {"X-Smtp2go-Api-Key": s2g_key}
        st, data = _smtp2go_view_domain(http_fn, s2g_headers, TARGET_DOMAIN)
        if not (200 <= st < 300):
            s2g_err = {
                "ok": False,
                "configured": True,
                "domain": TARGET_DOMAIN,
                "verified": False,
                "status": f"view_domain_http_{st}",
            }
            s2g_err.update(_extract_smtp2go_error_info(data))
            out["smtp2go"] = s2g_err
            out["ok"] = False
        else:
            dom_obj = _find_smtp2go_domain(data, TARGET_DOMAIN)
            if dom_obj is None:
                if dry_run:
                    out["smtp2go"] = {
                        "ok": False,
                        "configured": True,
                        "domain": TARGET_DOMAIN,
                        "verified": False,
                        "status": "would_add_domain",
                        "cname_records": [],
                    }
                    out["ok"] = False
                    return out
                ast, adata = http_fn(
                    "POST",
                    "https://api.smtp2go.com/v3/domain/add",
                    headers=s2g_headers,
                    body={"domain": TARGET_DOMAIN, "auto_verify": True},
                )
                if not (200 <= ast < 300):
                    s2g_add_err = {
                        "ok": False,
                        "configured": True,
                        "domain": TARGET_DOMAIN,
                        "verified": False,
                        "status": f"add_domain_http_{ast}",
                    }
                    s2g_add_err.update(_extract_smtp2go_error_info(adata))
                    out["smtp2go"] = s2g_add_err
                    out["ok"] = False
                    return out
                dom_obj = _find_smtp2go_domain(adata, TARGET_DOMAIN)
                if dom_obj is None:
                    _, rdata = _smtp2go_view_domain(http_fn, s2g_headers, TARGET_DOMAIN)
                    dom_obj = _find_smtp2go_domain(rdata, TARGET_DOMAIN) or {}

            is_verified = _is_smtp2go_domain_verified(dom_obj)
            if not is_verified and not dry_run:
                vst, vdata = http_fn(
                    "POST",
                    "https://api.smtp2go.com/v3/domain/verify",
                    headers=s2g_headers,
                    body={"domain": TARGET_DOMAIN},
                )
                if 200 <= vst < 300:
                    vdom = _find_smtp2go_domain(vdata, TARGET_DOMAIN)
                    if vdom is not None:
                        is_verified = _is_smtp2go_domain_verified(vdom)
                        if not _smtp2go_domain_cnames(dom_obj) and _smtp2go_domain_cnames(vdom):
                            dom_obj = vdom

            cnames = _smtp2go_domain_cnames(dom_obj, TARGET_DOMAIN)
            out["smtp2go"] = {
                "ok": is_verified,
                "configured": True,
                "domain": TARGET_DOMAIN,
                "verified": is_verified,
                "cname_records": cnames,
            }
            if not is_verified:
                out["ok"] = False

    return out


def setup_smtp2go_dns(
    env: Mapping[str, str],
    *,
    dry_run: bool = False,
    fix_duplicate_spf: bool = True,
    verify_retries: int = 6,
    verify_delay_sec: float = 5.0,
    sleep_fn: Callable[[float], None] = time.sleep,
    http_fn: Callable[..., tuple[int, Any]] = _http_json,
) -> dict[str, Any]:
    s2g_key = _strip_bearer(env.get("SMTP2GO_API_KEY") or "")
    cf_token = (env.get("CF_API_TOKEN") or env.get("CI_CF_API_TOKEN") or "").strip()
    cf_zone = (env.get("CF_ZONE_ID") or env.get("CI_CF_ZONE_ID") or "").strip()
    if not s2g_key:
        return {"ok": False, "error": "missing SMTP2GO_API_KEY", "dns": {}, "spf": {}}
    if not cf_token or not cf_zone:
        return {
            "ok": False,
            "error": "missing CF_API_TOKEN/CI_CF_API_TOKEN or CF_ZONE_ID/CI_CF_ZONE_ID",
            "dns": {},
            "spf": {},
        }

    s2g_headers = {"X-Smtp2go-Api-Key": s2g_key}
    st, data = _smtp2go_view_domain(http_fn, s2g_headers, TARGET_DOMAIN)
    if not (200 <= st < 300):
        err_res = {"ok": False, "error": f"smtp2go view domain failed (http={st})", "dns": {}, "spf": {}}
        err_res.update(_extract_smtp2go_error_info(data))
        return err_res
    dom_obj = _find_smtp2go_domain(data, TARGET_DOMAIN)
    if dom_obj is None:
        if dry_run:
            return {
                "ok": False,
                "error": "smtp2go domain not added yet (re-run without --dry-run to add)",
                "dns": {},
                "spf": {},
            }
        ast, adata = http_fn(
            "POST",
            "https://api.smtp2go.com/v3/domain/add",
            headers=s2g_headers,
            body={"domain": TARGET_DOMAIN, "auto_verify": True},
        )
        if not (200 <= ast < 300):
            err_res = {"ok": False, "error": f"smtp2go add domain failed (http={ast})", "dns": {}, "spf": {}}
            err_res.update(_extract_smtp2go_error_info(adata))
            return err_res
        dom_obj = _find_smtp2go_domain(adata, TARGET_DOMAIN)
        if dom_obj is None:
            _, rdata = _smtp2go_view_domain(http_fn, s2g_headers, TARGET_DOMAIN)
            dom_obj = _find_smtp2go_domain(rdata, TARGET_DOMAIN) or {}

    cnames = _smtp2go_domain_cnames(dom_obj, TARGET_DOMAIN)
    if not cnames:
        return {
            "ok": False,
            "error": "smtp2go did not return CNAME records for domain",
            "domain_keys": sorted(dom_obj.keys()),
            "dns": {},
            "spf": {},
        }

    cf_base = f"https://api.cloudflare.com/client/v4/zones/{cf_zone}/dns_records"
    cf_headers = {"Authorization": f"Bearer {cf_token}"}
    cst, cdata = http_fn("GET", f"{cf_base}?per_page=100", headers=cf_headers)
    if not (200 <= cst < 300) or not isinstance(cdata, dict) or not cdata.get("success", True):
        err_out: dict[str, Any] = {
            "ok": False,
            "error": f"failed to list Cloudflare DNS records (http={cst})",
            "dns": {},
            "spf": {},
            "cname_records": cnames,
        }
        if isinstance(cdata, dict) and cdata.get("errors"):
            err_out["cf_errors"] = [
                {"code": e.get("code"), "message": str(e.get("message") or "")[:200]}
                for e in (cdata.get("errors") or [])
                if isinstance(e, dict)
            ]
        return err_out
    records = cdata.get("result")
    if not isinstance(records, list):
        return {
            "ok": False,
            "error": "unexpected Cloudflare DNS records payload",
            "dns": {},
            "spf": {},
            "cname_records": cnames,
        }

    dns_results: dict[str, str] = {}
    all_ok = True
    for rec in cnames:
        name = rec["name"]
        content = rec["content"]
        existing = next(
            (
                r
                for r in records
                if isinstance(r, dict)
                and str(r.get("type") or "").upper() == "CNAME"
                and str(r.get("name") or "").strip().lower().rstrip(".") == name.lower().rstrip(".")
            ),
            None,
        )
        payload = {"type": "CNAME", "name": name, "content": content, "ttl": 1, "proxied": False}
        if existing is None:
            if dry_run:
                dns_results[name] = "would_create"
                continue
            pst, pdata = http_fn("POST", cf_base, headers=cf_headers, body=payload)
            if 200 <= pst < 300 and isinstance(pdata, dict) and pdata.get("success", True):
                dns_results[name] = "created"
            else:
                dns_results[name] = f"error_create_http_{pst}"
                all_ok = False
        else:
            ex_content = str(existing.get("content") or "").strip().lower().rstrip(".")
            ex_proxied = bool(existing.get("proxied", False))
            if ex_content == content.lower().rstrip(".") and not ex_proxied:
                dns_results[name] = "unchanged"
                continue
            rec_id = str(existing.get("id") or "").strip()
            if not rec_id:
                dns_results[name] = "error_missing_record_id"
                all_ok = False
                continue
            if dry_run:
                dns_results[name] = "would_update"
                continue
            ust, udata = http_fn("PUT", f"{cf_base}/{rec_id}", headers=cf_headers, body=payload)
            if 200 <= ust < 300 and isinstance(udata, dict) and udata.get("success", True):
                dns_results[name] = "updated"
            else:
                dns_results[name] = f"error_update_http_{ust}"
                all_ok = False

    spf_info: dict[str, Any] = {"action": "skipped"}
    if fix_duplicate_spf:
        spf_recs = [
            r
            for r in records
            if isinstance(r, dict)
            and str(r.get("type") or "").upper() == "TXT"
            and str(r.get("name") or "").strip().lower().rstrip(".") == TARGET_DOMAIN.lower()
            and str(r.get("content") or "").strip().strip('"').lower().startswith("v=spf1")
        ]
        if len(spf_recs) <= 1:
            spf_info = {
                "action": "unchanged",
                "count": len(spf_recs),
                "merged": str(spf_recs[0].get("content") or "").strip().strip('"') if spf_recs else "",
            }
        else:
            merged_spf = _merge_spf_records([str(r.get("content") or "") for r in spf_recs])
            primary = spf_recs[0]
            primary_id = str(primary.get("id") or "").strip()
            duplicates = spf_recs[1:]
            if dry_run:
                spf_info = {
                    "action": "would_merge",
                    "count": len(spf_recs),
                    "merged": merged_spf,
                    "would_delete": len(duplicates),
                }
            elif not primary_id:
                spf_info = {"action": "error_missing_record_id", "count": len(spf_recs)}
                all_ok = False
            else:
                ust, udata = http_fn(
                    "PUT",
                    f"{cf_base}/{primary_id}",
                    headers=cf_headers,
                    body={"type": "TXT", "name": TARGET_DOMAIN, "content": merged_spf, "ttl": 1},
                )
                deleted = 0
                del_ok = 200 <= ust < 300 and isinstance(udata, dict) and udata.get("success", True)
                if del_ok:
                    for dup in duplicates:
                        dup_id = str(dup.get("id") or "").strip()
                        if not dup_id:
                            del_ok = False
                            continue
                        dst, ddata = http_fn("DELETE", f"{cf_base}/{dup_id}", headers=cf_headers)
                        if 200 <= dst < 300 and isinstance(ddata, dict) and ddata.get("success", True):
                            deleted += 1
                        else:
                            del_ok = False
                if not del_ok:
                    all_ok = False
                spf_info = {
                    "action": "merged" if del_ok else "error_merge",
                    "count": len(spf_recs),
                    "merged": merged_spf,
                    "deleted": deleted,
                }

    verified = _is_smtp2go_domain_verified(dom_obj)
    latest_dom = dom_obj
    if not dry_run and not verified:
        attempts = max(1, int(verify_retries))
        for attempt in range(attempts):
            vst, vdata = http_fn(
                "POST",
                "https://api.smtp2go.com/v3/domain/verify",
                headers=s2g_headers,
                body={"domain": TARGET_DOMAIN},
            )
            vdom = _find_smtp2go_domain(vdata, TARGET_DOMAIN) if 200 <= vst < 300 else None
            if vdom is None:
                rst, rdata = _smtp2go_view_domain(http_fn, s2g_headers, TARGET_DOMAIN)
                if 200 <= rst < 300:
                    vdom = _find_smtp2go_domain(rdata, TARGET_DOMAIN)
            if vdom is not None:
                latest_dom = vdom
                verified = _is_smtp2go_domain_verified(vdom)
                if verified:
                    break
            if attempt + 1 < attempts and verify_delay_sec > 0:
                sleep_fn(verify_delay_sec)

    result: dict[str, Any] = {
        "ok": bool(all_ok and (dry_run or verified)),
        "domain": TARGET_DOMAIN,
        "verified": verified,
        "dns": dns_results,
        "spf": spf_info,
        "cname_records": cnames,
    }
    if not verified and not dry_run:
        result["domain_keys"] = sorted(latest_dom.keys())
        result["dkim_verified"] = latest_dom.get("dkim_verified")
        result["rpath_verified"] = latest_dom.get("rpath_verified")
        result["cname_verified"] = latest_dom.get("cname_verified")
    return result


def save_smtp2go_key(api_key: str, *, target_path: Optional[Path] = None) -> dict[str, Any]:
    cleaned = _strip_bearer(api_key or "")
    if not cleaned:
        return {"ok": False, "error": "empty SMTP2GO API key"}
    resolved = Path(target_path) if target_path is not None else secret_vault.resolve_vault_path()
    updates = {
        "SMTP2GO_API_KEY": cleaned,
        "MAIL_PROVIDER_ORDER": "brevo,resend,smtp2go",
        "MAIL_ROUTING_MODE": "priority",
    }
    secret_vault.reorganize_vault_file(resolved, bootstrap_updates=updates)
    return {
        "ok": True,
        "path": str(resolved),
        "updated_keys": sorted(updates.keys()),
    }


async def run_smoke_test(
    to_email: str,
    *,
    env: Mapping[str, str],
    provider: str = "auto",
    router: Optional[mail_router.MailRouter] = None,
) -> dict[str, Any]:
    target_router = router if router is not None else mail_router.MailRouter(state_path=None)
    pinned = None if (provider or "auto").strip().lower() == "auto" else provider.strip().lower()

    v_subj, v_html, v_text = core.render_verification_email(
        "123456",
        nickname="OpenCELST",
        purpose="email_login",
        email=to_email,
        device="Mail Ops Smoke Test",
        location="Verification",
    )
    a_subj, a_html, a_text = core.render_announcement_email(
        "[实测] OpenCELST 官方公告通道 (hello@opencelst.cv)",
        [
            "这是一封来自 hello@opencelst.cv 的公告通道实测邮件。",
            "如需反馈或联系我们，请直接回复本邮件（Reply-To 已指向 support@opencelst.cv）。",
        ],
        nickname="OpenCELST",
        cta_label="访问 OpenCELST",
        cta_url="https://opencelst.cv",
    )
    s_subj = "[实测] OpenCELST 反馈与回复通道 (support@opencelst.cv)"
    s_text = (
        "这是一封来自 support@opencelst.cv 的实测邮件。\n\n"
        "support@opencelst.cv 现仅用于接收用户反馈与人工回复。\n"
        "系统自动邮件已切换至 noreply@opencelst.cv，公告邮件使用 hello@opencelst.cv。"
    )
    s_html = (
        '<!DOCTYPE html><html lang="zh-CN"><body style="font-family:-apple-system,BlinkMacSystemFont,'
        "'PingFang SC',sans-serif;line-height:1.6;color:#1C1C1E;padding:24px;\">"
        "<h2 style=\"margin:0 0 12px;\">OpenCELST Support 通道实测</h2>"
        "<p style=\"margin:0 0 10px;\">这是一封来自 <strong>support@opencelst.cv</strong> 的实测邮件。</p>"
        "<p style=\"margin:0;\">support@opencelst.cv 现仅用于接收用户反馈与人工回复。"
        "系统自动邮件已切换至 noreply@opencelst.cv，公告邮件使用 hello@opencelst.cv。</p>"
        "</body></html>"
    )

    specs = [
        ("noreply", f"[实测] {v_subj}", v_html, v_text),
        ("hello", a_subj, a_html, a_text),
        ("support", s_subj, s_html, s_text),
    ]

    results: list[dict[str, Any]] = []
    all_ok = True
    for role, subj, html_body, text_body in specs:
        info = mail_router.resolve_sender_info(role, env=env)
        ok = await target_router.send_email(
            to_email,
            subj,
            html_body,
            text_body,
            env=env,
            sender=role,
            provider=pinned,
        )
        results.append(
            {
                "role": role,
                "sender": info["from"],
                "reply_to": info["reply_to"],
                "provider": pinned or "auto",
                "ok": bool(ok),
            }
        )
        if not ok:
            all_ok = False
    return {"ok": all_ok, "to": to_email, "results": results}


async def send_announcement_cmd(
    to_email: str,
    title: str,
    paragraphs: list[str],
    *,
    env: Mapping[str, str],
    nickname: str = "",
    cta_label: str = "",
    cta_url: str = "",
    provider: str = "auto",
    router: Optional[mail_router.MailRouter] = None,
) -> dict[str, Any]:
    target_router = router if router is not None else mail_router.MailRouter(state_path=None)
    pinned = None if (provider or "auto").strip().lower() == "auto" else provider.strip().lower()
    subj, html_body, text_body = core.render_announcement_email(
        title,
        paragraphs,
        nickname=nickname,
        cta_label=cta_label,
        cta_url=cta_url,
    )
    info = mail_router.resolve_sender_info("hello", env=env)
    ok = await target_router.send_email(
        to_email,
        subj,
        html_body,
        text_body,
        env=env,
        sender="hello",
        provider=pinned,
    )
    return {
        "ok": bool(ok),
        "to": to_email,
        "sender": info["from"],
        "reply_to": info["reply_to"],
        "provider": pinned or "auto",
    }


def _snapshot_provider_counts(target_router: mail_router.MailRouter) -> dict[str, int]:
    return {
        name: int((st or {}).get("day_count") or 0)
        for name, st in target_router._providers.items()
    }


def _detect_used_provider(target_router: mail_router.MailRouter, before_counts: Mapping[str, int]) -> str:
    for name, st in target_router._providers.items():
        after = int((st or {}).get("day_count") or 0)
        if after > int(before_counts.get(name, 0)):
            return name
    return ""


async def run_failover_test(
    to_email: str,
    *,
    env: Mapping[str, str],
    router: Optional[mail_router.MailRouter] = None,
    full_chain: bool = False,
) -> dict[str, Any]:
    now_ts = time.time()
    if full_chain:
        meta_router = router if router is not None else mail_router.MailRouter(state_path=None)
        hs = meta_router.health_status(env=env)

        # 1. Tier 1: Brevo primary (all channels healthy)
        r_brevo = router if router is not None else mail_router.MailRouter(state_path=None)
        before = _snapshot_provider_counts(r_brevo)
        brevo_ok = await r_brevo.send_email(
            to_email,
            "[实测 1/4] OpenCELST 邮件主通道 (Brevo)",
            "<p>第一通道 <strong>Brevo</strong> 正常投递验证（Brevo→Resend→SMTP2GO）。</p>",
            "第一通道 Brevo 正常投递验证（Brevo→Resend→SMTP2GO）。",
            env=env,
            sender="noreply",
        )
        brevo_prov = _detect_used_provider(r_brevo, before)

        # 2. Tier 2: Brevo quota exhausted (402) -> Resend
        r_resend = router if router is not None else mail_router.MailRouter(state_path=None)
        r_resend._record_failure(
            "brevo", "quota_daily", mail_router.next_utc_day_ts(now_ts), status_code=402, now=now_ts
        )
        before = _snapshot_provider_counts(r_resend)
        resend_ok = await r_resend.send_email(
            to_email,
            "[实测 2/4] OpenCELST 故障切换 (Brevo→Resend)",
            "<p>模拟 Brevo 日额度耗尽 (402)，本邮件已无缝切换至 <strong>Resend</strong>。</p>",
            "模拟 Brevo 日额度耗尽 (402)，本邮件已无缝切换至 Resend。",
            env=env,
            sender="noreply",
        )
        resend_prov = _detect_used_provider(r_resend, before)

        # 3. Tier 3: Brevo exhausted (402) + Resend failed (503) -> SMTP2GO
        r_s2g_fo = router if router is not None else mail_router.MailRouter(state_path=None)
        r_s2g_fo._record_failure(
            "brevo", "quota_daily", mail_router.next_utc_day_ts(now_ts), status_code=402, now=now_ts
        )
        r_s2g_fo._record_failure("resend", "transient", now_ts + 300, status_code=503, now=now_ts)
        before = _snapshot_provider_counts(r_s2g_fo)
        s2g_fo_ok = await r_s2g_fo.send_email(
            to_email,
            "[实测 3/4] OpenCELST 故障切换 (Brevo→Resend→SMTP2GO)",
            "<p>模拟 Brevo 耗尽 (402) 且 Resend 冷却 (503)，本邮件已无缝切换至 <strong>SMTP2GO</strong>。</p>",
            "模拟 Brevo 耗尽 (402) 且 Resend 冷却 (503)，本邮件已无缝切换至 SMTP2GO。",
            env=env,
            sender="noreply",
        )
        s2g_fo_prov = _detect_used_provider(r_s2g_fo, before)

        # 4. Direct SMTP2GO check
        r_s2g_dir = router if router is not None else mail_router.MailRouter(state_path=None)
        before = _snapshot_provider_counts(r_s2g_dir)
        s2g_direct_ok = await r_s2g_dir.send_email(
            to_email,
            "[实测 4/4] OpenCELST SMTP2GO 第三通道直发验证",
            "<p>这是一封通过 <strong>SMTP2GO</strong> 第三通道直接发出的测试邮件。</p>",
            "这是一封通过 SMTP2GO 第三通道直接发出的测试邮件。",
            env=env,
            sender="noreply",
            provider="smtp2go",
        )
        s2g_direct_prov = _detect_used_provider(r_s2g_dir, before)

        diagnostics: dict[str, dict[str, Any]] = {}
        for stage_name, stage_ok, stage_prov, expected_prov, stage_router in (
            ("brevo_primary", brevo_ok, brevo_prov, "brevo", r_brevo),
            ("failover_to_resend", resend_ok, resend_prov, "resend", r_resend),
            ("failover_to_smtp2go", s2g_fo_ok, s2g_fo_prov, "smtp2go", r_s2g_fo),
            ("smtp2go_direct", s2g_direct_ok, s2g_direct_prov, "smtp2go", r_s2g_dir),
        ):
            if not (stage_ok and stage_prov == expected_prov):
                st_entry = stage_router._providers.get(expected_prov) or {}
                diagnostics[stage_name] = {
                    "last_status": int(st_entry.get("last_status") or 0),
                    "last_error_kind": str(st_entry.get("last_error_kind") or ""),
                }

        out_ft: dict[str, Any] = {
            "ok": bool(
                brevo_ok
                and brevo_prov == "brevo"
                and resend_ok
                and resend_prov == "resend"
                and s2g_fo_ok
                and s2g_fo_prov == "smtp2go"
                and s2g_direct_ok
                and s2g_direct_prov == "smtp2go"
            ),
            "to": to_email,
            "provider_order": hs.get("provider_order", []),
            "active_providers": hs.get("active_providers", []),
            "routing_mode": hs.get("routing_mode", "priority"),
            "brevo_primary_ok": bool(brevo_ok and brevo_prov == "brevo"),
            "brevo_primary_provider": brevo_prov,
            "failover_to_resend_ok": bool(resend_ok and resend_prov == "resend"),
            "failover_to_resend_provider": resend_prov,
            "failover_to_smtp2go_ok": bool(s2g_fo_ok and s2g_fo_prov == "smtp2go"),
            "failover_to_smtp2go_provider": s2g_fo_prov,
            "smtp2go_direct_ok": bool(s2g_direct_ok and s2g_direct_prov == "smtp2go"),
            "smtp2go_direct_provider": s2g_direct_prov,
        }
        if diagnostics:
            out_ft["diagnostics"] = diagnostics
        return out_ft

    direct_router = router if router is not None else mail_router.MailRouter(state_path=None)
    hs = direct_router.health_status(env=env)
    s2g_direct_ok = await direct_router.send_email(
        to_email,
        "[实测] OpenCELST SMTP2GO 第三通道直发验证",
        "<p>这是一封通过 <strong>SMTP2GO</strong> 第三通道直接发出的测试邮件。</p>",
        "这是一封通过 SMTP2GO 第三通道直接发出的测试邮件。",
        env=env,
        sender="noreply",
        provider="smtp2go",
    )

    failover_router = router if router is not None else mail_router.MailRouter(state_path=None)
    failover_router._record_failure("brevo", "transient", now_ts + 300, status_code=503, now=now_ts)
    failover_router._record_failure("resend", "transient", now_ts + 300, status_code=503, now=now_ts)
    failover_to_s2g_ok = await failover_router.send_email(
        to_email,
        "[实测] OpenCELST 邮件通道故障切换 (Brevo→Resend→SMTP2GO)",
        "<p>当 Brevo 与 Resend 同时冷却时，本邮件已自动切换至 <strong>SMTP2GO</strong> 成功投递。</p>",
        "当 Brevo 与 Resend 同时冷却时，本邮件已自动切换至 SMTP2GO 成功投递。",
        env=env,
        sender="noreply",
    )

    return {
        "ok": bool(s2g_direct_ok and failover_to_s2g_ok),
        "to": to_email,
        "provider_order": hs.get("provider_order", []),
        "routing_mode": hs.get("routing_mode", "priority"),
        "smtp2go_direct_ok": bool(s2g_direct_ok),
        "failover_to_smtp2go_ok": bool(failover_to_s2g_ok),
    }


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="OpenCELST three-mailbox ops & smoke-test CLI")
    parser.add_argument(
        "--env-file",
        type=Path,
        default=None,
        help="Optional env/vault file path (default: /etc/opencelst/secrets.env then server/.env)",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_cf = sub.add_parser("setup-cloudflare", help="Set noreply@ to drop (no forward); forward support@ & hello@ to multi-recipient targets")
    p_cf.add_argument("--dry-run", action="store_true")
    p_cf.add_argument("--forward-to", default=None, help="Comma-separated destination emails (defaults to MAIL_FORWARD_TO or 3 built-in recipients)")
    p_cf.add_argument("--noreply-action", choices=["drop", "reject"], default="drop", help="Action for noreply@opencelst.cv (default: drop; reject uses Worker SMTP 550 reject)")

    p_pv = sub.add_parser("setup-providers", help="Verify Resend/SMTP2GO domains & register Brevo senders")
    p_pv.add_argument("--dry-run", action="store_true")

    p_dns = sub.add_parser("setup-smtp2go-dns", help="Upsert SMTP2GO DKIM/SPF CNAMEs in Cloudflare & merge duplicate SPF")
    p_dns.add_argument("--dry-run", action="store_true")
    p_dns.add_argument("--no-fix-spf", action="store_true", help="Do not merge duplicate root SPF TXT records")

    p_save = sub.add_parser("save-smtp2go-key", help="Save SMTP2GO_API_KEY without echoing it")
    p_save.add_argument("--target", type=Path, default=None, help="Target vault/.env path")

    p_ft = sub.add_parser("failover-test", help="Test SMTP2GO direct send and Brevo->Resend->SMTP2GO failover")
    p_ft.add_argument("--to", required=True, help="Recipient email address")
    p_ft.add_argument("--full-chain", action="store_true", help="Verify all 3 tiers (Brevo, Brevo->Resend, Brevo+Resend->SMTP2GO, direct SMTP2GO)")

    p_sm = sub.add_parser("smoke-test", help="Send 3 test emails (noreply, hello, support)")
    p_sm.add_argument("--to", required=True, help="Recipient email address")
    p_sm.add_argument("--provider", choices=["auto", "brevo", "resend", "smtp2go", "mailjet"], default="auto")

    p_an = sub.add_parser("send-announcement", help="Send an announcement email from hello@opencelst.cv")
    p_an.add_argument("--to", required=True, help="Recipient email address")
    p_an.add_argument("--title", required=True, help="Announcement title/subject")
    p_an.add_argument("--body", "--paragraph", dest="paragraphs", action="append", required=True, help="Body paragraph (repeatable)")
    p_an.add_argument("--nickname", default="")
    p_an.add_argument("--cta-label", default="")
    p_an.add_argument("--cta-url", default="")
    p_an.add_argument("--provider", choices=["auto", "brevo", "resend", "smtp2go", "mailjet"], default="auto")

    p_all = sub.add_parser("all", help="Run setup-cloudflare, setup-providers, and smoke-test")
    p_all.add_argument("--to", required=True, help="Recipient email address for smoke-test")
    p_all.add_argument("--provider", choices=["auto", "brevo", "resend", "smtp2go", "mailjet"], default="auto")
    p_all.add_argument("--dry-run", action="store_true", help="Dry-run Cloudflare/provider mutations (skips smoke-test)")
    p_all.add_argument("--forward-to", default=None, help="Comma-separated destination emails (defaults to MAIL_FORWARD_TO or 3 built-in recipients)")
    p_all.add_argument("--noreply-action", choices=["drop", "reject"], default="drop", help="Action for noreply@opencelst.cv (default: drop; reject uses Worker SMTP 550 reject)")

    return parser


def main(argv: Optional[list[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    env = load_env(args.env_file)

    if args.command == "setup-cloudflare":
        res = setup_cloudflare_routing(
            env,
            dry_run=bool(args.dry_run),
            forward_to=args.forward_to,
            noreply_action=args.noreply_action,
        )
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return 0 if res.get("ok") else 1

    if args.command == "setup-providers":
        res = setup_providers(env, dry_run=bool(args.dry_run))
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return 0 if res.get("ok") else 1

    if args.command == "setup-smtp2go-dns":
        res = setup_smtp2go_dns(
            env,
            dry_run=bool(args.dry_run),
            fix_duplicate_spf=not bool(args.no_fix_spf),
        )
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return 0 if res.get("ok") else 1

    if args.command == "save-smtp2go-key":
        if sys.stdin.isatty():
            raw_key = getpass.getpass("SMTP2GO API Key: ")
        else:
            raw_key = sys.stdin.read()
        res = save_smtp2go_key(raw_key, target_path=args.target)
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return 0 if res.get("ok") else 1

    if args.command == "failover-test":
        res = asyncio.run(run_failover_test(args.to, env=env, full_chain=bool(args.full_chain)))
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return 0 if res.get("ok") else 1

    if args.command == "smoke-test":
        res = asyncio.run(run_smoke_test(args.to, env=env, provider=args.provider))
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return 0 if res.get("ok") else 1

    if args.command == "send-announcement":
        res = asyncio.run(
            send_announcement_cmd(
                args.to,
                args.title,
                list(args.paragraphs),
                env=env,
                nickname=args.nickname,
                cta_label=args.cta_label,
                cta_url=args.cta_url,
                provider=args.provider,
            )
        )
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return 0 if res.get("ok") else 1

    if args.command == "all":
        cf_res = setup_cloudflare_routing(
            env,
            dry_run=bool(args.dry_run),
            forward_to=args.forward_to,
            noreply_action=args.noreply_action,
        )
        pv_res = setup_providers(env, dry_run=bool(args.dry_run))
        if args.dry_run:
            summary: dict[str, Any] = {
                "ok": bool(cf_res.get("ok") and pv_res.get("ok")),
                "cloudflare": cf_res,
                "providers": pv_res,
                "smoke_test": {"skipped": True, "reason": "dry_run"},
            }
        else:
            sm_res = asyncio.run(run_smoke_test(args.to, env=env, provider=args.provider))
            summary = {
                "ok": bool(cf_res.get("ok") and pv_res.get("ok") and sm_res.get("ok")),
                "cloudflare": cf_res,
                "providers": pv_res,
                "smoke_test": sm_res,
            }
        print(json.dumps(summary, ensure_ascii=False, indent=2))
        return 0 if summary["ok"] else 1

    return 2


if __name__ == "__main__":
    raise SystemExit(main())
