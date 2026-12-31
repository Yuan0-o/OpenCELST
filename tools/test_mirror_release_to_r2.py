#!/usr/bin/env python3
"""Unit tests for tools/mirror_release_to_r2.py (pure stdlib)."""
from __future__ import annotations

import datetime as dt
import hashlib
import io
import json
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

TOOLS_DIR = Path(__file__).resolve().parent
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

import mirror_release_to_r2 as mr2  # noqa: E402


class MirrorReleaseToR2Tests(unittest.TestCase):
    def test_content_types_and_cache_control(self) -> None:
        self.assertEqual(mr2.guess_content_type("app-arm64-v8a-release.apk"), "application/vnd.android.package-archive")
        self.assertEqual(mr2.guess_content_type("OpenCELST-Setup-x64.exe"), "application/x-msdownload")
        self.assertEqual(mr2.guess_content_type("OpenCELST-MacOS-Universal.dmg"), "application/x-apple-diskimage")
        self.assertEqual(mr2.guess_content_type("OpenCELST-iOS-unsigned.ipa"), "application/octet-stream")
        self.assertEqual(mr2.guess_content_type("OpenCELST-x86_64.AppImage"), "application/octet-stream")
        self.assertEqual(mr2.guess_content_type("manifest.json"), "application/json; charset=utf-8")

        self.assertEqual(mr2.cache_control_for_tag("latest"), "public, max-age=300")
        self.assertEqual(mr2.cache_control_for_tag("preview"), "public, max-age=300")
        self.assertEqual(mr2.cache_control_for_tag("v1.0.0"), "public, max-age=31536000, immutable")
        self.assertEqual(mr2.cache_control_for_tag("v1.0.0", is_manifest=True), "public, no-cache, max-age=60")

    def test_build_signed_request_includes_headers_and_query(self) -> None:
        now = dt.datetime(2026, 12, 29, 3, 4, 5, tzinfo=dt.timezone.utc)
        url, headers = mr2.build_signed_request(
            account_id="acct01",
            access_key_id="AK1",
            secret_access_key="SK1",
            bucket="opencelst-releases",
            method="PUT",
            key="releases/v1.0.0/OpenCELST-Setup-x64.exe",
            payload=b"exe-bytes",
            content_type="application/x-msdownload",
            content_disposition='attachment; filename="OpenCELST-Setup-x64.exe"',
            cache_control="public, max-age=31536000, immutable",
            now=now,
        )
        self.assertEqual(
            url,
            "https://acct01.r2.cloudflarestorage.com/opencelst-releases/releases/v1.0.0/OpenCELST-Setup-x64.exe",
        )
        self.assertEqual(headers["Host"], "acct01.r2.cloudflarestorage.com")
        self.assertEqual(headers["Content-Type"], "application/x-msdownload")
        self.assertEqual(headers["Content-Disposition"], 'attachment; filename="OpenCELST-Setup-x64.exe"')
        self.assertIn("AWS4-HMAC-SHA256 Credential=AK1/20261229/auto/s3/aws4_request", headers["Authorization"])

        url_qs, _ = mr2.build_signed_request(
            account_id="acct01",
            access_key_id="AK1",
            secret_access_key="SK1",
            bucket="bkt",
            method="POST",
            key="releases/v1.0.0/big.AppImage",
            payload=b"",
            query_params={"uploads": ""},
            now=now,
        )
        self.assertTrue(url_qs.endswith("?uploads="))

    def test_mirror_directory_single_and_multipart_with_verify_and_purge(self) -> None:
        calls: list[tuple[str, str, bytes, dict[str, str]]] = []

        def fake_req(method, url, *, body=b"", headers=None, timeout=180.0):
            calls.append((method, url, body, dict(headers or {})))
            if method == "POST" and "uploads=" in url:
                return 200, {}, b"<InitiateMultipartUploadResult><UploadId>up1</UploadId></InitiateMultipartUploadResult>"
            if method == "POST" and "uploadId=up1" in url:
                return 200, {}, b"<CompleteMultipartUploadResult/>"
            if method == "POST" and "purge_cache" in url:
                return 200, {}, json.dumps({"success": True}).encode("utf-8")
            if method == "PUT":
                return 200, {"etag": '"etag-part"'}, b""
            if method == "HEAD":
                if "app-arm64-v8a-release.apk" in url:
                    return 200, {"content-length": "5"}, b""
                return 200, {"content-length": "12"}, b""
            raise AssertionError(f"unexpected {method} {url}")

        client = mr2.StdlibR2MirrorClient(
            account_id="acct",
            access_key_id="ak",
            secret_access_key="sk",
            bucket="rel-bkt",
            public_base_url="https://dl.opencelst.cv",
            requester=fake_req,
            sleep_fn=lambda _: None,
        )

        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            (d / "app-arm64-v8a-release.apk").write_bytes(b"12345")
            (d / "OpenCELST-x86_64.AppImage").write_bytes(b"abcdefghijkl")
            (d / "ignore.txt").write_text("nope", encoding="utf-8")

            with mock.patch.object(mr2, "DEFAULT_MULTIPART_THRESHOLD", 10), mock.patch.object(
                mr2, "DEFAULT_PART_SIZE", 5
            ):
                manifest = mr2.mirror_directory(
                    client=client,
                    artifact_dir=d,
                    tag="latest",
                    channel="stable",
                    repo="Yuan0-o/OpenCELST",
                    version="1.0.0",
                    build_number=240,
                    build_id="R20261229120000",
                    verify_public=True,
                    purge_cf=True,
                    cf_api_token="cf-tok",
                    cf_zone_id="cf-zone",
                )

            self.assertEqual(manifest["channel"], "stable")
            self.assertEqual(manifest["tag_name"], "latest")
            self.assertEqual(len(manifest["assets"]), 2)
            names = {a["name"] for a in manifest["assets"]}
            self.assertEqual(names, {"app-arm64-v8a-release.apk", "OpenCELST-x86_64.AppImage"})
            apk_entry = next(a for a in manifest["assets"] if a["name"].endswith(".apk"))
            self.assertEqual(apk_entry["digest"], f"sha256:{hashlib.sha256(b'12345').hexdigest()}")
            self.assertEqual(apk_entry["mirror_url"], "https://dl.opencelst.cv/releases/latest/app-arm64-v8a-release.apk")

            # Verify multipart uploaded 3 parts (5 + 5 + 2)
            mp_puts = [c for c in calls if c[0] == "PUT" and "uploadId=up1" in c[1]]
            self.assertEqual(len(mp_puts), 3)
            # Verify manifests uploaded
            self.assertTrue(any(c[0] == "PUT" and c[1].endswith("/releases/latest/manifest.json") for c in calls))
            self.assertTrue(any(c[0] == "PUT" and c[1].endswith("/releases/stable/latest.json") for c in calls))
            # Verify CF purge called
            self.assertTrue(any(c[0] == "POST" and "purge_cache" in c[1] for c in calls))

    def test_optional_missing_creds_exits_zero_and_sync_github_tag(self) -> None:
        buf = io.StringIO()
        with mock.patch.dict(os.environ, {}, clear=True), redirect_stdout(buf):
            rc = mr2.main(["--dir", "/tmp", "--tag", "latest", "--optional"])
        self.assertEqual(rc, 0)
        self.assertIn("skipping R2 installer mirror", buf.getvalue())

        # --sync-github-tag verifies SHA-256 and calls mirror_directory
        payload = b"installer-bytes"
        sha = hashlib.sha256(payload).hexdigest()
        fake_rel = {
            "tag_name": "v1.0.0",
            "name": "OpenCELST v1.0.0",
            "html_url": "https://github.com/Yuan0-o/OpenCELST/releases/tag/v1.0.0",
            "published_at": "2026-12-29T08:00:00Z",
            "body": "<!-- opencelst-app-version:1.0.0 -->\n<!-- opencelst-build-number:300 -->\n<!-- opencelst-build-id:R20261229080000 -->",
            "assets": [
                {
                    "name": "OpenCELST-Setup-x64.exe",
                    "browser_download_url": "https://github.com/Yuan0-o/OpenCELST/releases/download/v1.0.0/OpenCELST-Setup-x64.exe",
                    "digest": f"sha256:{sha}",
                    "updated_at": "2026-12-29T08:05:00Z",
                }
            ],
        }
        env = {
            "R2_ACCOUNT_ID": "acct",
            "R2_ACCESS_KEY_ID": "ak",
            "R2_SECRET_ACCESS_KEY": "sk",
            "R2_BUCKET": "rel-bkt",
            "R2_PUBLIC_BASE_URL": "https://dl.opencelst.cv",
        }
        captured = {}

        def fake_dl(url, dest, token=""):
            Path(dest).write_bytes(payload)

        def fake_mirror(**kwargs):
            captured.update(kwargs)
            return {}

        with mock.patch.dict(os.environ, env, clear=True), mock.patch.object(
            mr2, "_fetch_github_release", return_value=fake_rel
        ), mock.patch.object(mr2, "_download_url_to_file", side_effect=fake_dl), mock.patch.object(
            mr2, "mirror_directory", side_effect=fake_mirror
        ):
            rc2 = mr2.main(["--sync-github-tag", "v1.0.0", "--channel", "stable", "--no-verify-public"])

        self.assertEqual(rc2, 0)
        self.assertEqual(captured["tag"], "v1.0.0")
        self.assertEqual(captured["version"], "1.0.0")
        self.assertEqual(captured["build_number"], 300)
        self.assertEqual(captured["build_id"], "R20261229080000")
        self.assertEqual(captured["published_at"], "2026-12-29T08:05:00Z")

    def test_list_delete_and_prune_release_mirror(self) -> None:
        objects: dict[str, bytes] = {
            "releases/v1.0.0/OpenCELST-Setup-x64.exe": b"old-exe",
            "releases/v1.0.0/manifest.json": b"{}",
            "releases/v1.1.0/OpenCELST-Setup-x64.exe": b"new-exe",
            "releases/v1.1.0/obsolete-old.exe": b"stale-exe",
            "releases/v1.1.0/manifest.json": b"{}",
            "releases/preview/app-arm64-v8a-release.apk": b"prev-apk",
            "releases/preview/manifest.json": b"{}",
            "releases/stable/latest.json": json.dumps({"tag_name": "v1.1.0"}).encode("utf-8"),
            "releases/preview/latest.json": json.dumps({"tag_name": "preview"}).encode("utf-8"),
        }
        deleted_keys: list[str] = []

        def fake_req(method, url, *, body=b"", headers=None, timeout=60.0):
            from urllib.parse import parse_qs, urlparse
            u = urlparse(url)
            rel_path = u.path.split("/rel-bkt/", 1)[-1]
            if method == "GET" and rel_path == "":
                qs = parse_qs(u.query)
                prefix = (qs.get("prefix") or [""])[0]
                matched = sorted(k for k in objects if k.startswith(prefix))
                items = "".join(f"<Contents><Key>{k}</Key></Contents>" for k in matched)
                xml = (
                    '<ListBucketResult xmlns="http://s3.amazonaws.com/doc/2006-03-01/">'
                    f'<IsTruncated>false</IsTruncated>{items}</ListBucketResult>'
                ).encode("utf-8")
                return 200, {}, xml
            if method == "GET":
                if rel_path in objects:
                    return 200, {}, objects[rel_path]
                return 404, {}, b""
            if method == "DELETE":
                deleted_keys.append(rel_path)
                objects.pop(rel_path, None)
                return 204, {}, b""
            return 405, {}, b""

        client = mr2.StdlibR2MirrorClient(
            account_id="acct",
            access_key_id="ak",
            secret_access_key="sk",
            bucket="rel-bkt",
            public_base_url="https://dl.opencelst.cv",
            requester=fake_req,
        )
        pruned = mr2.prune_release_mirror(
            client,
            current_tag="v1.1.0",
            current_channel="stable",
            uploaded_names=["OpenCELST-Setup-x64.exe"],
        )
        self.assertEqual(
            sorted(pruned),
            [
                "releases/v1.0.0/OpenCELST-Setup-x64.exe",
                "releases/v1.0.0/manifest.json",
                "releases/v1.1.0/obsolete-old.exe",
            ],
        )
        self.assertEqual(sorted(deleted_keys), sorted(pruned))
        self.assertIn("releases/v1.1.0/OpenCELST-Setup-x64.exe", objects)
        self.assertIn("releases/preview/app-arm64-v8a-release.apk", objects)
        self.assertIn("releases/stable/latest.json", objects)
        self.assertIn("releases/preview/latest.json", objects)

    def test_release_classification_and_pick_latest(self) -> None:
        media_rel = {
            "tag_name": "media-2016-2026",
            "name": "Media Archive",
            "draft": False,
            "prerelease": True,
            "assets": [{"name": "media-2016-2026.tar.zst"}],
        }
        draft_rel = {
            "tag_name": "v2.0.0",
            "name": "OpenCELST v2.0.0",
            "draft": True,
            "prerelease": False,
            "assets": [{"name": "OpenCELST-Setup-x64.exe"}],
        }
        alpha_rel = {
            "tag_name": "v1.2.0-alpha",
            "name": "OpenCELST v1.2.0-alpha",
            "draft": False,
            "prerelease": False,
            "assets": [{"name": "OpenCELST-Setup-x64.exe"}],
        }
        old_stable = {
            "tag_name": "v1.0.0",
            "name": "OpenCELST v1.0.0",
            "draft": False,
            "prerelease": False,
            "body": "<!-- opencelst-build-id:R20261220000000 -->\n<!-- opencelst-build-number:100 -->",
            "assets": [{"name": "OpenCELST-Setup-x64.exe"}],
        }
        new_stable = {
            "tag_name": "v1.1.0",
            "name": "OpenCELST v1.1.0",
            "draft": False,
            "prerelease": False,
            "body": "<!-- opencelst-build-id:R20261229000000 -->\n<!-- opencelst-build-number:200 -->",
            "assets": [{"name": "OpenCELST-Setup-x64.exe"}],
        }
        preview_rel = {
            "tag_name": "preview",
            "name": "OpenCELST Preview",
            "draft": False,
            "prerelease": True,
            "body": "<!-- opencelst-build-id:P20261229120000 -->",
            "assets": [{"name": "app-arm64-v8a-release.apk"}],
        }
        empty_stable = {
            "tag_name": "v9.9.9",
            "name": "OpenCELST v9.9.9",
            "draft": False,
            "prerelease": False,
            "body": "<!-- opencelst-build-id:R20261230000000 -->",
            "assets": [],
        }

        self.assertFalse(mr2.is_stable_release(media_rel))
        self.assertFalse(mr2.is_stable_release(draft_rel))
        self.assertFalse(mr2.is_stable_release(alpha_rel))
        self.assertFalse(mr2.is_stable_release(preview_rel))
        self.assertTrue(mr2.is_stable_release(old_stable))
        self.assertTrue(mr2.is_stable_release(new_stable))

        self.assertFalse(mr2.is_preview_release(media_rel))
        self.assertFalse(mr2.is_preview_release(draft_rel))
        self.assertFalse(mr2.is_preview_release(new_stable))
        self.assertTrue(mr2.is_preview_release(preview_rel))

        picked_stable = mr2.pick_latest_stable_release(
            [media_rel, draft_rel, alpha_rel, old_stable, new_stable, preview_rel, empty_stable]
        )
        self.assertIsNotNone(picked_stable)
        self.assertEqual(picked_stable["tag_name"], "v1.1.0")
        picked_preview = mr2.pick_latest_preview_release(
            [media_rel, draft_rel, alpha_rel, old_stable, new_stable, preview_rel]
        )
        self.assertIsNotNone(picked_preview)
        self.assertEqual(picked_preview["tag_name"], "preview")

    def test_sync_github_release_skips_unchanged_and_sync_latest_both_preserves_non_release_keys(self) -> None:
        exe_bytes = b"stable-exe-v110"
        exe_sha = hashlib.sha256(exe_bytes).hexdigest()
        apk_bytes = b"preview-apk-bytes"
        apk_sha = hashlib.sha256(apk_bytes).hexdigest()

        objects: dict[str, bytes] = {
            "exercises/2026-A.zip": b"keep-exercise",
            "releases/v1.0.0/OpenCELST-Setup-x64.exe": b"old-v100",
            "releases/v1.0.0/manifest.json": b"{}",
            "releases/latest/OpenCELST-Setup-x64.exe": b"old-latest",
            "releases/v1.1.0/obsolete.exe": b"stale-in-v110",
            "releases/v1.1.0/OpenCELST-Setup-x64.exe": exe_bytes,
            "releases/v1.1.0/manifest.json": json.dumps({
                "tag_name": "v1.1.0",
                "assets": [
                    {
                        "name": "OpenCELST-Setup-x64.exe",
                        "size": len(exe_bytes),
                        "digest": f"sha256:{exe_sha}",
                    }
                ],
            }).encode("utf-8"),
            "releases/stable/latest.json": json.dumps({"tag_name": "v1.1.0"}).encode("utf-8"),
        }
        download_calls: list[str] = []

        def fake_req(method, url, *, body=b"", headers=None, timeout=60.0):
            from urllib.parse import parse_qs, urlparse
            u = urlparse(url)
            if "purge_cache" in url:
                return 200, {}, json.dumps({"success": True}).encode("utf-8")
            rel_path = u.path.split("/rel-bkt/", 1)[-1]
            if method == "GET" and rel_path == "":
                qs = parse_qs(u.query)
                prefix = (qs.get("prefix") or [""])[0]
                matched = sorted(k for k in objects if k.startswith(prefix))
                items = "".join(f"<Contents><Key>{k}</Key></Contents>" for k in matched)
                xml = (
                    '<ListBucketResult xmlns="http://s3.amazonaws.com/doc/2006-03-01/">'
                    f'<IsTruncated>false</IsTruncated>{items}</ListBucketResult>'
                ).encode("utf-8")
                return 200, {}, xml
            if method == "GET":
                if rel_path in objects:
                    return 200, {}, objects[rel_path]
                return 404, {}, b""
            if method == "HEAD":
                if rel_path in objects:
                    return 200, {"content-length": str(len(objects[rel_path])), "etag": '"et"'}, b""
                return 404, {}, b""
            if method == "PUT":
                objects[rel_path] = body
                return 200, {"etag": '"et"'}, b""
            if method == "DELETE":
                objects.pop(rel_path, None)
                return 204, {}, b""
            return 405, {}, b""

        fake_stable = {
            "tag_name": "v1.1.0",
            "name": "OpenCELST v1.1.0",
            "html_url": "https://github.com/Yuan0-o/OpenCELST/releases/tag/v1.1.0",
            "published_at": "2026-12-29T08:00:00Z",
            "body": "<!-- opencelst-app-version:1.1.0 -->\n<!-- opencelst-build-id:R20261229080000 -->",
            "assets": [
                {
                    "name": "OpenCELST-Setup-x64.exe",
                    "size": len(exe_bytes),
                    "digest": f"sha256:{exe_sha}",
                    "browser_download_url": "https://github.com/Yuan0-o/OpenCELST/releases/download/v1.1.0/OpenCELST-Setup-x64.exe",
                }
            ],
        }
        fake_preview = {
            "tag_name": "preview",
            "name": "OpenCELST Preview",
            "prerelease": True,
            "html_url": "https://github.com/Yuan0-o/OpenCELST/releases/tag/preview",
            "published_at": "2026-12-29T12:00:00Z",
            "body": "<!-- opencelst-app-version:1.0.0-alpha -->\n<!-- opencelst-build-id:P20261229120000 -->",
            "assets": [
                {
                    "name": "app-arm64-v8a-release.apk",
                    "size": len(apk_bytes),
                    "digest": f"sha256:{apk_sha}",
                    "browser_download_url": "https://github.com/Yuan0-o/OpenCELST/releases/download/preview/app-arm64-v8a-release.apk",
                }
            ],
        }

        def fake_fetch_channel(repo, channel, token=""):
            return fake_stable if channel == "stable" else fake_preview

        def fake_dl(url, dest, token=""):
            download_calls.append(url)
            Path(dest).write_bytes(apk_bytes if url.endswith(".apk") else exe_bytes)

        fake_client = mr2.StdlibR2MirrorClient(
            account_id="acct",
            access_key_id="ak",
            secret_access_key="sk",
            bucket="rel-bkt",
            public_base_url="https://dl.opencelst.cv",
            requester=fake_req,
            sleep_fn=lambda _: None,
        )
        env = {
            "R2_ACCOUNT_ID": "acct",
            "R2_ACCESS_KEY_ID": "ak",
            "R2_SECRET_ACCESS_KEY": "sk",
            "R2_BUCKET": "rel-bkt",
            "R2_PUBLIC_BASE_URL": "https://dl.opencelst.cv",
            "CF_API_TOKEN": "tok",
            "CF_ZONE_ID": "zone",
        }
        with mock.patch.dict(os.environ, env, clear=True), mock.patch.object(
            mr2.StdlibR2MirrorClient, "from_env", return_value=fake_client
        ), mock.patch.object(mr2, "fetch_latest_channel_release", side_effect=fake_fetch_channel), mock.patch.object(
            mr2, "_download_url_to_file", side_effect=fake_dl
        ):
            rc = mr2.main(["--sync-latest-both", "--prune-stale", "--no-verify-public"])

        self.assertEqual(rc, 0)
        # Stable v1.1.0 was already up to date, so only preview APK should be downloaded.
        self.assertEqual(len(download_calls), 1)
        self.assertTrue(download_calls[0].endswith("/app-arm64-v8a-release.apk"))
        # Non-release prefix must NEVER be touched.
        self.assertIn("exercises/2026-A.zip", objects)
        # Old tags & stale files must be deleted.
        self.assertNotIn("releases/v1.0.0/OpenCELST-Setup-x64.exe", objects)
        self.assertNotIn("releases/v1.0.0/manifest.json", objects)
        self.assertNotIn("releases/latest/OpenCELST-Setup-x64.exe", objects)
        self.assertNotIn("releases/v1.1.0/obsolete.exe", objects)
        # Active stable + preview must remain.
        self.assertIn("releases/v1.1.0/OpenCELST-Setup-x64.exe", objects)
        self.assertIn("releases/preview/app-arm64-v8a-release.apk", objects)
        self.assertIn("releases/stable/latest.json", objects)
        self.assertIn("releases/preview/latest.json", objects)

    def test_dir_with_also_sync_other_channel_and_prune(self) -> None:
        exe_bytes = b"stable-exe-v110"
        exe_sha = hashlib.sha256(exe_bytes).hexdigest()
        objects: dict[str, bytes] = {
            "releases/v1.0.0/OpenCELST-Setup-x64.exe": b"old-v100",
            "releases/v1.0.0/manifest.json": b"{}",
        }

        def fake_req(method, url, *, body=b"", headers=None, timeout=60.0):
            from urllib.parse import parse_qs, urlparse
            u = urlparse(url)
            rel_path = u.path.split("/rel-bkt/", 1)[-1]
            if method == "GET" and rel_path == "":
                qs = parse_qs(u.query)
                prefix = (qs.get("prefix") or [""])[0]
                matched = sorted(k for k in objects if k.startswith(prefix))
                items = "".join(f"<Contents><Key>{k}</Key></Contents>" for k in matched)
                xml = (
                    '<ListBucketResult xmlns="http://s3.amazonaws.com/doc/2006-03-01/">'
                    f'<IsTruncated>false</IsTruncated>{items}</ListBucketResult>'
                ).encode("utf-8")
                return 200, {}, xml
            if method == "GET":
                if rel_path in objects:
                    return 200, {}, objects[rel_path]
                return 404, {}, b""
            if method == "HEAD":
                if rel_path in objects:
                    return 200, {"content-length": str(len(objects[rel_path]))}, b""
                return 404, {}, b""
            if method == "PUT":
                objects[rel_path] = body
                return 200, {"etag": '"et"'}, b""
            if method == "DELETE":
                objects.pop(rel_path, None)
                return 204, {}, b""
            return 405, {}, b""

        fake_client = mr2.StdlibR2MirrorClient(
            account_id="acct",
            access_key_id="ak",
            secret_access_key="sk",
            bucket="rel-bkt",
            public_base_url="https://dl.opencelst.cv",
            requester=fake_req,
            sleep_fn=lambda _: None,
        )
        fake_stable = {
            "tag_name": "v1.1.0",
            "name": "OpenCELST v1.1.0",
            "html_url": "https://github.com/Yuan0-o/OpenCELST/releases/tag/v1.1.0",
            "published_at": "2026-12-29T08:00:00Z",
            "assets": [
                {
                    "name": "OpenCELST-Setup-x64.exe",
                    "size": len(exe_bytes),
                    "digest": f"sha256:{exe_sha}",
                    "browser_download_url": "https://github.com/Yuan0-o/OpenCELST/releases/download/v1.1.0/OpenCELST-Setup-x64.exe",
                }
            ],
        }
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            (d / "app-arm64-v8a-release.apk").write_bytes(b"preview-apk")
            with mock.patch.object(
                mr2.StdlibR2MirrorClient, "from_env", return_value=fake_client
            ), mock.patch.object(
                mr2, "fetch_latest_channel_release", return_value=fake_stable
            ), mock.patch.object(
                mr2, "_download_url_to_file", side_effect=lambda url, dest, token="": Path(dest).write_bytes(exe_bytes)
            ):
                rc = mr2.main([
                    "--dir", str(d),
                    "--tag", "preview",
                    "--channel", "preview",
                    "--also-sync-other-channel",
                    "--prune-stale",
                    "--no-verify-public",
                ])
        self.assertEqual(rc, 0)
        self.assertNotIn("releases/v1.0.0/OpenCELST-Setup-x64.exe", objects)
        self.assertNotIn("releases/v1.0.0/manifest.json", objects)
        self.assertIn("releases/preview/app-arm64-v8a-release.apk", objects)
        self.assertIn("releases/v1.1.0/OpenCELST-Setup-x64.exe", objects)

    def test_local_cache_reuses_installer_and_prunes_missing_preview(self) -> None:
        exe_bytes = b"stable-exe-v200"
        exe_sha = hashlib.sha256(exe_bytes).hexdigest()
        objects: dict[str, bytes] = {
            "exercises/2026-A.zip": b"keep-exercise",
            "releases/v1.0.0/OpenCELST-Setup-x64.exe": b"old-stable",
            "releases/preview/app-arm64-v8a-release.apk": b"old-preview-apk",
            "releases/preview/latest.json": json.dumps({"tag_name": "preview"}).encode("utf-8"),
        }
        download_calls: list[str] = []

        def fake_req(method, url, *, body=b"", headers=None, timeout=60.0):
            from urllib.parse import parse_qs, urlparse
            u = urlparse(url)
            rel_path = u.path.split("/rel-bkt/", 1)[-1]
            if method == "GET" and rel_path == "":
                qs = parse_qs(u.query)
                prefix = (qs.get("prefix") or [""])[0]
                matched = sorted(k for k in objects if k.startswith(prefix))
                items = "".join(f"<Contents><Key>{k}</Key></Contents>" for k in matched)
                xml = (
                    '<ListBucketResult xmlns="http://s3.amazonaws.com/doc/2006-03-01/">'
                    f'<IsTruncated>false</IsTruncated>{items}</ListBucketResult>'
                ).encode("utf-8")
                return 200, {}, xml
            if method == "GET":
                if rel_path in objects:
                    return 200, {}, objects[rel_path]
                return 404, {}, b""
            if method == "HEAD":
                if rel_path in objects:
                    return 200, {"content-length": str(len(objects[rel_path])), "etag": '"et"'}, b""
                return 404, {}, b""
            if method == "PUT":
                objects[rel_path] = body
                return 200, {"etag": '"et"'}, b""
            if method == "DELETE":
                objects.pop(rel_path, None)
                return 204, {}, b""
            return 405, {}, b""

        fake_client = mr2.StdlibR2MirrorClient(
            account_id="acct",
            access_key_id="ak",
            secret_access_key="sk",
            bucket="rel-bkt",
            public_base_url="https://dl.opencelst.cv",
            requester=fake_req,
            sleep_fn=lambda _: None,
        )
        fake_stable = {
            "tag_name": "v2.0.0",
            "name": "OpenCELST v2.0.0",
            "html_url": "https://github.com/Yuan0-o/OpenCELST/releases/tag/v2.0.0",
            "published_at": "2026-12-30T10:00:00Z",
            "assets": [
                {
                    "name": "OpenCELST-Setup-x64.exe",
                    "size": len(exe_bytes),
                    "digest": f"sha256:{exe_sha}",
                    "browser_download_url": "https://github.com/Yuan0-o/OpenCELST/releases/download/v2.0.0/OpenCELST-Setup-x64.exe",
                }
            ],
        }

        def fake_fetch(_repo, ch, token=""):
            if ch == "preview":
                raise mr2.ChannelNotFoundError("no preview release")
            return fake_stable

        with tempfile.TemporaryDirectory() as td:
            cache_dir = Path(td)
            tag_dir = cache_dir / "v2.0.0"
            tag_dir.mkdir(parents=True)
            (tag_dir / "OpenCELST-Setup-x64.exe").write_bytes(exe_bytes)
            with mock.patch.object(
                mr2.StdlibR2MirrorClient, "from_env", return_value=fake_client
            ), mock.patch.object(
                mr2, "fetch_latest_channel_release", side_effect=fake_fetch
            ), mock.patch.object(
                mr2, "_download_url_to_file", side_effect=lambda u, d, token="": download_calls.append(u)
            ):
                rc = mr2.main([
                    "--sync-latest-both",
                    "--local-cache-dir", str(cache_dir),
                    "--prune-stale",
                    "--no-verify-public",
                ])

        self.assertEqual(rc, 0)
        self.assertEqual(download_calls, [])
        self.assertIn("exercises/2026-A.zip", objects)
        self.assertIn("releases/v2.0.0/OpenCELST-Setup-x64.exe", objects)
        self.assertIn("releases/stable/latest.json", objects)
        self.assertNotIn("releases/v1.0.0/OpenCELST-Setup-x64.exe", objects)
        self.assertNotIn("releases/preview/app-arm64-v8a-release.apk", objects)
        self.assertNotIn("releases/preview/latest.json", objects)


if __name__ == "__main__":
    unittest.main()
