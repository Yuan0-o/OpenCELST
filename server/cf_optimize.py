#!/usr/bin/env python3
"""Cloudflare preferred IP candidate feed & validation helpers.

Provides a lightweight, public (zero-secret) endpoint payload so native OpenCELST
clients can benchmark Cloudflare Anycast edge IPs and connect with strict TLS SNI
verification while keeping full automatic failover to system DNS.
"""
from __future__ import annotations

import datetime
import ipaddress
import json
import os
import re
from pathlib import Path
from typing import Any, Mapping, Optional

# Official Cloudflare IPv4 Anycast ranges (https://www.cloudflare.com/ips-v4)
CLOUDFLARE_IPV4_CIDRS: tuple[str, ...] = (
    "173.245.48.0/20",
    "103.21.244.0/22",
    "103.22.200.0/22",
    "103.31.4.0/22",
    "141.101.64.0/18",
    "108.162.192.0/18",
    "190.93.240.0/20",
    "188.114.96.0/20",
    "197.234.240.0/22",
    "198.41.128.0/17",
    "162.158.0.0/15",
    "104.16.0.0/13",
    "104.24.0.0/14",
    "172.64.0.0/13",
    "131.0.72.0/22",
)

_CLOUDFLARE_NETWORKS: tuple[ipaddress.IPv4Network, ...] = tuple(
    ipaddress.IPv4Network(cidr, strict=True) for cidr in CLOUDFLARE_IPV4_CIDRS
)

DEFAULT_CF_PREFERRED_IPS: tuple[str, ...] = (
    "104.16.132.229",
    "104.16.133.229",
    "104.17.148.22",
    "104.17.149.22",
    "104.18.2.161",
    "104.18.3.161",
    "104.19.193.29",
    "162.159.135.42",
    "162.159.136.42",
    "162.159.137.42",
    "162.159.138.42",
    "172.64.32.10",
    "172.64.36.1",
    "198.41.214.162",
)

DEFAULT_CF_PREFERRED_DOMAINS: tuple[str, ...] = (
    "cf.090227.xyz",
    "icook.hk",
    "visa.cn",
    "shopify.com",
    "time.is",
)

DEFAULT_ACCELERATED_HOSTS: tuple[str, ...] = (
    "opencelst.cv",
    "app.opencelst.cv",
    "api.opencelst.cv",
    "exercise.opencelst.cv",
    "dl.opencelst.cv",
)

DEFAULT_PROBE_HOST = "api.opencelst.cv"
DEFAULT_PROBE_PATH = "/health"
DEFAULT_TTL_SEC = 21600
_MIN_TTL_SEC = 60
_MAX_TTL_SEC = 86400

_HOSTNAME_RE = re.compile(
    r"^[a-z0-9](?:[a-z0-9-]*[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]*[a-z0-9])?)+$"
)
_SPLIT_RE = re.compile(r"[\s,;]+")


def is_cloudflare_ipv4(ip: str) -> bool:
    """Return True iff *ip* is a strict IPv4 literal inside an official Cloudflare range."""
    if not isinstance(ip, str):
        return False
    raw = ip.strip()
    if not raw or raw != ip:
        return False
    try:
        addr = ipaddress.IPv4Address(raw)
    except (ipaddress.AddressValueError, ValueError):
        return False
    if addr.is_private or addr.is_loopback or addr.is_multicast or addr.is_reserved:
        return False
    return any(addr in net for net in _CLOUDFLARE_NETWORKS)


def _is_valid_hostname(raw: str) -> bool:
    h = raw.strip().rstrip(".").lower()
    if not h or len(h) > 253:
        return False
    if h == "localhost":
        return False
    try:
        ipaddress.ip_address(h)
        return False
    except ValueError:
        pass
    return bool(_HOSTNAME_RE.fullmatch(h))


def _parse_bool(raw: Optional[str], default: bool = True) -> bool:
    if raw is None:
        return default
    val = raw.strip().lower()
    if not val:
        return default
    if val in ("0", "false", "no", "off"):
        return False
    if val in ("1", "true", "yes", "on"):
        return True
    return default


def _parse_tokens(raw: Optional[str]) -> list[str]:
    if not raw:
        return []
    return [tok for tok in _SPLIT_RE.split(raw.strip()) if tok]


def _dedupe(items: list[str]) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for item in items:
        if item not in seen:
            seen.add(item)
            out.append(item)
    return out


def _parse_ttl(raw: Optional[str]) -> int:
    if raw is None or not raw.strip():
        return DEFAULT_TTL_SEC
    try:
        val = int(raw.strip())
    except ValueError:
        return DEFAULT_TTL_SEC
    return max(_MIN_TTL_SEC, min(_MAX_TTL_SEC, val))


def cf_ip_config_path() -> Path:
    raw = os.environ.get("CF_IPS_CONFIG_FILE", "").strip()
    if raw:
        return Path(raw)
    return Path(__file__).resolve().parent / "data" / "cf_ips.json"


def load_cf_ip_override(config_path: Optional[Path] = None) -> Optional[dict[str, Any]]:
    path = Path(config_path) if config_path is not None else cf_ip_config_path()
    if not path.is_file():
        return None
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return raw if isinstance(raw, dict) else None


def save_cf_ip_override(
    patch: Mapping[str, Any],
    config_path: Optional[Path] = None,
) -> dict[str, Any]:
    if not isinstance(patch, Mapping):
        raise ValueError("CF IP 配置必须为 JSON 对象")
    unknown = sorted(str(k) for k in patch if k not in ("enabled", "ips", "domains", "hosts", "ttl_sec"))
    if unknown:
        raise ValueError(f"不支持的 CF IP 配置字段：{', '.join(unknown)}")
    if not patch:
        raise ValueError("请至少提供一个 CF IP 配置字段（enabled/ips/domains/hosts/ttl_sec）")
    path = Path(config_path) if config_path is not None else cf_ip_config_path()
    current = load_cf_ip_override(path) or {}
    merged: dict[str, Any] = dict(current)

    if "enabled" in patch:
        val = patch["enabled"]
        if not isinstance(val, bool):
            raise ValueError("enabled 必须是布尔值")
        merged["enabled"] = val

    if "ips" in patch:
        raw_ips = patch["ips"]
        if isinstance(raw_ips, str):
            tokens = _parse_tokens(raw_ips)
        elif isinstance(raw_ips, list):
            tokens = [str(x).strip() for x in raw_ips if str(x).strip()]
        else:
            raise ValueError("ips 必须是 IP 字符串数组或逗号分隔字符串")
        valid_ips: list[str] = []
        for tok in tokens:
            if not is_cloudflare_ipv4(tok):
                raise ValueError(f"非法 Cloudflare IPv4 地址：{tok}")
            valid_ips.append(tok)
        merged["ips"] = _dedupe(valid_ips)

    if "domains" in patch:
        raw_domains = patch["domains"]
        if isinstance(raw_domains, str):
            tokens = _parse_tokens(raw_domains)
        elif isinstance(raw_domains, list):
            tokens = [str(x).strip() for x in raw_domains if str(x).strip()]
        else:
            raise ValueError("domains 必须是域名数组或逗号分隔字符串")
        valid_domains: list[str] = []
        for tok in tokens:
            h = tok.strip().rstrip(".").lower()
            if not _is_valid_hostname(h):
                raise ValueError(f"非法优选域名：{tok}")
            valid_domains.append(h)
        merged["domains"] = _dedupe(valid_domains)

    if "hosts" in patch:
        raw_hosts = patch["hosts"]
        if isinstance(raw_hosts, str):
            tokens = _parse_tokens(raw_hosts)
        elif isinstance(raw_hosts, list):
            tokens = [str(x).strip() for x in raw_hosts if str(x).strip()]
        else:
            raise ValueError("hosts 必须是域名数组或逗号分隔字符串")
        valid_hosts: list[str] = []
        for tok in tokens:
            h = tok.strip().rstrip(".").lower()
            if not _is_valid_hostname(h):
                raise ValueError(f"非法加速域名：{tok}")
            valid_hosts.append(h)
        merged["hosts"] = _dedupe(valid_hosts)

    if "ttl_sec" in patch:
        raw_ttl = patch["ttl_sec"]
        if isinstance(raw_ttl, bool):
            raise ValueError("ttl_sec 必须是整数")
        try:
            ttl_val = int(raw_ttl)
        except (TypeError, ValueError) as exc:
            raise ValueError("ttl_sec 必须是整数") from exc
        merged["ttl_sec"] = max(_MIN_TTL_SEC, min(_MAX_TTL_SEC, ttl_val))

    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(merged, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, path)
    return merged


def clear_cf_ip_override(config_path: Optional[Path] = None) -> bool:
    path = Path(config_path) if config_path is not None else cf_ip_config_path()
    if not path.is_file():
        return False
    try:
        path.unlink()
        return True
    except OSError:
        return False


def build_cf_ip_config(
    env: Optional[Mapping[str, str]] = None,
    *,
    config_path: Optional[Path] = None,
) -> dict[str, Any]:
    """Build the public JSON payload for ``GET /api/network/cf-ips``."""
    cfg = os.environ if env is None else env
    override = (
        load_cf_ip_override(config_path)
        if (config_path is not None or env is None)
        else None
    )
    enabled = _parse_bool(cfg.get("CF_ACCELERATION_ENABLED"), default=True)
    if override and isinstance(override.get("enabled"), bool):
        enabled = bool(override["enabled"])

    custom_ips = [
        tok for tok in _parse_tokens(cfg.get("CF_PREFERRED_IPS")) if is_cloudflare_ipv4(tok)
    ]
    override_ips = [
        str(tok).strip()
        for tok in (override.get("ips") or [])
        if is_cloudflare_ipv4(str(tok).strip())
    ] if (override and isinstance(override.get("ips"), list)) else []
    ips = _dedupe(override_ips + custom_ips + list(DEFAULT_CF_PREFERRED_IPS))

    custom_domains = [
        tok.strip().rstrip(".").lower()
        for tok in _parse_tokens(cfg.get("CF_PREFERRED_DOMAINS"))
        if _is_valid_hostname(tok)
    ]
    override_domains = [
        str(tok).strip().rstrip(".").lower()
        for tok in (override.get("domains") or [])
        if _is_valid_hostname(str(tok).strip())
    ] if (override and isinstance(override.get("domains"), list)) else []
    domains = _dedupe(override_domains + custom_domains + list(DEFAULT_CF_PREFERRED_DOMAINS))

    override_hosts = _dedupe(
        [
            tok.strip().rstrip(".").lower()
            for tok in _parse_tokens(cfg.get("CF_ACCELERATION_HOSTS"))
            if _is_valid_hostname(tok)
        ]
    )
    file_hosts = _dedupe(
        [
            str(tok).strip().rstrip(".").lower()
            for tok in (override.get("hosts") or [])
            if _is_valid_hostname(str(tok).strip())
        ]
    ) if (override and isinstance(override.get("hosts"), list)) else []
    hosts = file_hosts or override_hosts or list(DEFAULT_ACCELERATED_HOSTS)

    ttl_sec = _parse_ttl(cfg.get("CF_IP_TTL_SEC"))
    if override and override.get("ttl_sec") is not None and not isinstance(override.get("ttl_sec"), bool):
        ttl_sec = _parse_ttl(str(override.get("ttl_sec")))
    updated_at = (
        datetime.datetime.now(datetime.timezone.utc)
        .replace(microsecond=0)
        .isoformat()
        .replace("+00:00", "Z")
    )

    return {
        "ok": True,
        "enabled": enabled,
        "hosts": hosts,
        "ips": ips,
        "domains": domains,
        "probe_host": DEFAULT_PROBE_HOST,
        "probe_path": DEFAULT_PROBE_PATH,
        "ttl_sec": ttl_sec,
        "updated_at": updated_at,
    }


def cf_health_summary(env: Optional[Mapping[str, str]] = None) -> dict[str, Any]:
    """Compact summary embedded into ``GET /health``."""
    payload = build_cf_ip_config(env=env)
    return {
        "enabled": bool(payload["enabled"]),
        "candidate_ip_count": len(payload["ips"]),
        "candidate_domain_count": len(payload["domains"]),
        "hosts": list(payload["hosts"]),
    }
