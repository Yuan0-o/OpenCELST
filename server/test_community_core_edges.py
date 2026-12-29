#!/usr/bin/env python3
"""Edge-case unit tests for server/community_core.py."""
from __future__ import annotations

import hashlib
import hmac
import unittest

from server import community_core as cc


class CommunityCoreEdgeTests(unittest.TestCase):
    def test_release_version_build_preview_stable_and_downloads(self) -> None:
        self.assertEqual(cc.extract_release_version(None), "")
        self.assertEqual(cc.extract_release_version({"tag_name": "v1.2.3-alpha"}), "1.2.3-alpha")
        self.assertEqual(cc.extract_release_version({"name": "OpenCELST 2.4.0"}), "2.4.0")

        self.assertEqual(cc.extract_release_build_number({"body": "no build here"}), 0)
        self.assertEqual(cc.extract_release_build_number({"body": "build #12 and build #15"}), 15)

        preview_rel = {
            "tag_name": "preview",
            "name": "Preview 0.0.2-alpha",
            "prerelease": True,
            "draft": False,
            "assets": [
                {"name": "OpenCELST-arm64-v8a.apk", "browser_download_url": "https://dl.test/arm64.apk"},
                {"name": "OpenCELST-universal.apk", "browser_download_url": "https://dl.test/uni.apk"},
                {"name": "OpenCELST.ipa", "browser_download_url": "https://dl.test/app.ipa"},
                {"name": "OpenCELST-Setup.exe", "browser_download_url": "https://dl.test/win.exe"},
                {"name": "OpenCELST.dmg", "browser_download_url": "https://dl.test/mac.dmg"},
                {"name": "OpenCELST.AppImage", "browser_download_url": "https://dl.test/lin.AppImage"},
                {"name": "insecure.apk", "browser_download_url": "http://bad.test/a.apk"},
            ],
        }
        media_only_rel = {
            "tag_name": "media-2016-2026",
            "prerelease": True,
            "draft": False,
            "assets": [{"name": "media-bundle.zip", "browser_download_url": "https://dl.test/media-bundle.zip"}],
        }
        stable_rel = {
            "tag_name": "v0.0.1",
            "name": "OpenCELST 0.0.1",
            "prerelease": False,
            "draft": False,
            "published_at": "2026-12-20T00:00:00Z",
            "html_url": "https://github.com/Yuan0-o/OpenCELST/releases/tag/v0.0.1",
            "assets": [
                {
                    "name": "OpenCELST-Setup.exe",
                    "browser_download_url": "https://dl.test/s.exe",
                    "updated_at": "2026-12-29T01:00:00Z",
                }
            ],
        }

        self.assertTrue(cc.is_preview_release(preview_rel))
        self.assertFalse(cc.is_preview_release(media_only_rel))
        self.assertFalse(cc.is_preview_release({**preview_rel, "draft": True}))
        self.assertEqual(cc.pick_latest_preview_release([media_only_rel, preview_rel]), preview_rel)

        self.assertTrue(cc.is_stable_release(stable_rel))
        self.assertFalse(cc.is_stable_release(preview_rel))
        self.assertEqual(cc.pick_latest_stable_release([preview_rel, stable_rel]), stable_rel)
        self.assertIsNone(cc.pick_latest_stable_release([preview_rel]))

        urls = cc.pick_platform_download_urls(preview_rel)
        self.assertEqual(urls["android"], "https://dl.test/arm64.apk")
        self.assertEqual(urls["ios"], "https://dl.test/app.ipa")
        self.assertEqual(urls["windows"], "https://dl.test/win.exe")
        self.assertEqual(urls["macos"], "https://dl.test/mac.dmg")
        self.assertEqual(urls["linux"], "https://dl.test/lin.AppImage")

        summary = cc.summarize_release(stable_rel, channel="stable")
        self.assertEqual(summary["version"], "0.0.1")
        self.assertEqual(summary["channel"], "stable")
        self.assertEqual(summary["build_id"], "R20261229010000")
        self.assertEqual(summary["published_at"], "2026-12-29T01:00:00Z")

    def test_limiter_ip_hash_signature_and_user_agent(self) -> None:
        lim = cc.SlidingWindowLimiter(limit=2, window_sec=10.0)
        self.assertTrue(lim.hit("u1", now=100.0))
        self.assertTrue(lim.hit("u1", now=101.0))
        self.assertFalse(lim.hit("u1", now=102.0))
        self.assertTrue(lim.hit("u1", now=111.0))

        h1 = cc.hash_ip("1.2.3.4", "pep")
        h2 = cc.hash_ip("1.2.3.4", "pep2")
        self.assertEqual(len(h1), 24)
        self.assertNotEqual(h1, h2)

        body = b'{"event":"ping"}'
        sig = "sha256=" + hmac.new(b"sec", body, hashlib.sha256).hexdigest()
        self.assertTrue(cc.verify_github_signature("sec", body, sig))
        self.assertFalse(cc.verify_github_signature("sec", body, "sha256=bad"))
        self.assertFalse(cc.verify_github_signature("", body, sig))

        self.assertIn(
            "Android 17",
            cc.summarize_user_agent(
                "Mozilla/5.0 (Linux; Android 10; K) Chrome/130.0",
                hints={"sec-ch-ua-platform": '"Android"', "sec-ch-ua-platform-version": '"17.0.0"', "sec-ch-ua-model": '"Pixel 9"'},
            ),
        )
        self.assertIn("iOS 18", cc.summarize_user_agent("iPhone OS 18_1 Version/18.1 Safari/605"))
        self.assertIn(
            "Windows 11",
            cc.summarize_user_agent(
                "Mozilla/5.0 (Windows NT 10.0) Edg/131.0",
                hints={"sec-ch-ua-platform": '"Windows"', "sec-ch-ua-platform-version": '"15.0.0"'},
            ),
        )
        self.assertIn("macOS", cc.summarize_user_agent("Macintosh; Intel Mac OS X 10_15_7 Firefox/132.0"))
        self.assertIn("ChromeOS", cc.summarize_user_agent("CrOS x86_64 Chrome/129.0"))
        self.assertIn("Linux", cc.summarize_user_agent("X11; Linux x86_64 Chrome/129.0"))

    def test_ticket_and_access_key_helpers(self) -> None:
        tid = cc.new_ticket_id()
        key = cc.new_access_key()
        hashed = cc.hash_access_key(key, pepper="p")
        self.assertTrue(cc.verify_access_key(key, hashed, pepper="p"))
        self.assertFalse(cc.verify_access_key("wrong-key", hashed, pepper="p"))
        self.assertTrue(tid)
        self.assertIn(tid, cc.extract_ticket_ids(f"Issue title [{tid}] duplicate {tid}"))


if __name__ == "__main__":
    unittest.main(verbosity=2)
