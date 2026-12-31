#!/usr/bin/env python3
"""Unit tests for server/cf_optimize.py and /api/network/cf-ips endpoint."""
from __future__ import annotations

import ipaddress
import unittest

from server import cf_optimize

try:
    from fastapi.testclient import TestClient  # type: ignore
    from server import app as server_app  # type: ignore

    HAS_TESTCLIENT = True
except Exception:
    TestClient = None  # type: ignore
    server_app = None  # type: ignore
    HAS_TESTCLIENT = False


class CfOptimizeTests(unittest.TestCase):
    def test_all_15_cloudflare_ipv4_cidrs_accepted(self) -> None:
        self.assertEqual(len(cf_optimize.CLOUDFLARE_IPV4_CIDRS), 15)
        for cidr in cf_optimize.CLOUDFLARE_IPV4_CIDRS:
            net = ipaddress.IPv4Network(cidr, strict=True)
            sample_ip = str(net.network_address + 1)
            self.assertTrue(
                cf_optimize.is_cloudflare_ipv4(sample_ip),
                msg=f"expected {sample_ip} in {cidr} to be accepted",
            )

    def test_default_ips_all_valid_cloudflare_ipv4(self) -> None:
        self.assertGreaterEqual(len(cf_optimize.DEFAULT_CF_PREFERRED_IPS), 10)
        self.assertEqual(
            len(cf_optimize.DEFAULT_CF_PREFERRED_IPS),
            len(set(cf_optimize.DEFAULT_CF_PREFERRED_IPS)),
        )
        for ip in cf_optimize.DEFAULT_CF_PREFERRED_IPS:
            self.assertTrue(cf_optimize.is_cloudflare_ipv4(ip), msg=f"bad default IP: {ip}")

    def test_rejects_non_cf_private_loopback_and_malformed(self) -> None:
        rejected = [
            "",
            "   ",
            " 104.16.132.229",
            "104.16.132.229 ",
            "127.0.0.1",
            "10.0.0.1",
            "172.16.0.1",
            "192.168.1.1",
            "8.8.8.8",
            "1.1.1.1",
            "104.16.132.229:443",
            "999.16.132.229",
            "not-an-ip",
            "2606:4700:3030::ac43:9377",
        ]
        for bad in rejected:
            self.assertFalse(cf_optimize.is_cloudflare_ipv4(bad), msg=f"should reject {bad!r}")

    def test_build_cf_ip_config_defaults(self) -> None:
        cfg = cf_optimize.build_cf_ip_config(env={})
        self.assertTrue(cfg["ok"])
        self.assertTrue(cfg["enabled"])
        self.assertEqual(cfg["probe_host"], "api.opencelst.cv")
        self.assertEqual(cfg["probe_path"], "/health")
        self.assertEqual(cfg["ttl_sec"], 21600)
        self.assertEqual(cfg["ips"], list(cf_optimize.DEFAULT_CF_PREFERRED_IPS))
        self.assertEqual(cfg["domains"], list(cf_optimize.DEFAULT_CF_PREFERRED_DOMAINS))
        self.assertEqual(cfg["hosts"], list(cf_optimize.DEFAULT_ACCELERATED_HOSTS))
        self.assertTrue(cfg["updated_at"].endswith("Z"))

    def test_build_cf_ip_config_env_overrides_and_dedupe(self) -> None:
        cfg = cf_optimize.build_cf_ip_config(
            env={
                "CF_ACCELERATION_ENABLED": "false",
                "CF_PREFERRED_IPS": "104.16.132.229, 8.8.8.8; 172.64.80.1 192.168.0.1 172.64.80.1",
                "CF_PREFERRED_DOMAINS": "Custom.Example.com., localhost, bad host, cf.090227.xyz, 1.2.3.4",
                "CF_ACCELERATION_HOSTS": "api.opencelst.cv, app.opencelst.cv, api.opencelst.cv, invalid",
                "CF_IP_TTL_SEC": "10",
            }
        )
        self.assertFalse(cfg["enabled"])
        # Custom valid CF IPs prepended & deduplicated; invalid/non-CF filtered out
        self.assertEqual(cfg["ips"][:2], ["104.16.132.229", "172.64.80.1"])
        self.assertNotIn("8.8.8.8", cfg["ips"])
        self.assertNotIn("192.168.0.1", cfg["ips"])
        self.assertEqual(len(cfg["ips"]), len(set(cfg["ips"])))
        self.assertEqual(cfg["domains"][:2], ["custom.example.com", "cf.090227.xyz"])
        self.assertNotIn("localhost", cfg["domains"])
        self.assertEqual(cfg["hosts"], ["api.opencelst.cv", "app.opencelst.cv"])
        self.assertEqual(cfg["ttl_sec"], 60)

        cfg_high = cf_optimize.build_cf_ip_config(env={"CF_IP_TTL_SEC": "999999"})
        self.assertEqual(cfg_high["ttl_sec"], 86400)

        cfg_bad_ttl = cf_optimize.build_cf_ip_config(env={"CF_IP_TTL_SEC": "abc"})
        self.assertEqual(cfg_bad_ttl["ttl_sec"], 21600)

    def test_cf_health_summary(self) -> None:
        summary = cf_optimize.cf_health_summary(env={"CF_ACCELERATION_ENABLED": "1"})
        self.assertEqual(
            summary,
            {
                "enabled": True,
                "candidate_ip_count": len(cf_optimize.DEFAULT_CF_PREFERRED_IPS),
                "candidate_domain_count": len(cf_optimize.DEFAULT_CF_PREFERRED_DOMAINS),
                "hosts": list(cf_optimize.DEFAULT_ACCELERATED_HOSTS),
            },
        )

    @unittest.skipUnless(HAS_TESTCLIENT, "fastapi TestClient unavailable")
    def test_endpoints_cf_ips_and_health(self) -> None:
        client = TestClient(server_app.app)
        resp = client.get("/api/network/cf-ips")
        self.assertEqual(resp.status_code, 200)
        self.assertIn("no-cache", resp.headers.get("cache-control", "").lower())
        data = resp.json()
        self.assertTrue(data["ok"])
        self.assertTrue(data["enabled"])
        self.assertGreaterEqual(len(data["ips"]), 10)
        for ip in data["ips"]:
            self.assertTrue(cf_optimize.is_cloudflare_ipv4(ip))

        h = client.get("/health")
        self.assertEqual(h.status_code, 200)
        hd = h.json()
        self.assertIn("cf_acceleration", hd)
        self.assertTrue(hd["cf_acceleration"]["enabled"])
        self.assertEqual(hd["cf_acceleration"]["candidate_ip_count"], len(data["ips"]))


    def test_cf_ip_override_save_load_and_clear(self) -> None:
        import tempfile
        from pathlib import Path

        with tempfile.TemporaryDirectory() as td:
            cfg_path = Path(td) / "cf_ips.json"
            saved = cf_optimize.save_cf_ip_override(
                {
                    "enabled": False,
                    "ips": "104.16.132.229,172.64.80.1",
                    "domains": ["cf.example.com"],
                    "hosts": ["api.opencelst.cv"],
                    "ttl_sec": 300,
                },
                config_path=cfg_path,
            )
            self.assertFalse(saved["enabled"])
            cfg = cf_optimize.build_cf_ip_config(env={}, config_path=cfg_path)
            self.assertFalse(cfg["enabled"])
            self.assertEqual(cfg["ips"][:2], ["104.16.132.229", "172.64.80.1"])
            self.assertEqual(cfg["domains"][0], "cf.example.com")
            self.assertEqual(cfg["hosts"], ["api.opencelst.cv"])
            self.assertEqual(cfg["ttl_sec"], 300)

            with self.assertRaises(ValueError):
                cf_optimize.save_cf_ip_override({"ips": ["8.8.8.8"]}, config_path=cfg_path)

            # Explicit env without config_path ignores default on-disk file
            self.assertTrue(cf_optimize.build_cf_ip_config(env={})["enabled"])
            self.assertTrue(cf_optimize.clear_cf_ip_override(config_path=cfg_path))
            self.assertFalse(cf_optimize.clear_cf_ip_override(config_path=cfg_path))


if __name__ == "__main__":
    unittest.main()
