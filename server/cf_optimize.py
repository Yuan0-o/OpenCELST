#!/usr/bin/env python3
"""Cloudflare preferred IP candidate feed & validation helpers.

Provides a lightweight, public (zero-secret) endpoint payload so native OpenCELST
clients can benchmark Cloudflare Anycast edge IPs and connect with strict TLS SNI
verification while keeping full automatic failover to system DNS.
"""
from __future__ import annotations

import datetime
import ipaddress
import os
import re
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


def build_cf_ip_config(env: Optional[Mapping[str, str]] = None) -> dict[str, Any]:
    """Build the public JSON payload for ``GET /api/network/cf-ips``."""
    cfg = os.environ if env is None else env
    enabled = _parse_bool(cfg.get("CF_ACCELERATION_ENABLED"), default=True)

    custom_ips = [
        tok for tok in _parse_tokens(cfg.get("CF_PREFERRED_IPS")) if is_cloudflare_ipv4(tok)
    ]
    ips = _dedupe(custom_ips + list(DEFAULT_CF_PREFERRED_IPS))

    custom_domains = [
        tok.strip().rstrip(".").lower()
        for tok in _parse_tokens(cfg.get("CF_PREFERRED_DOMAINS"))
        if _is_valid_hostname(tok)
    ]
    domains = _dedupe(custom_domains + list(DEFAULT_CF_PREFERRED_DOMAINS))

    override_hosts = _dedupe(
        [
            tok.strip().rstrip(".").lower()
            for tok in _parse_tokens(cfg.get("CF_ACCELERATION_HOSTS"))
            if _is_valid_hostname(tok)
        ]
    )
    hosts = override_hosts if override_hosts else list(DEFAULT_ACCELERATED_HOSTS)

    ttl_sec = _parse_ttl(cfg.get("CF_IP_TTL_SEC"))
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
