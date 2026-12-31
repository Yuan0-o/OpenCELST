#!/usr/bin/env python3
"""Unit tests for tools/fetch_resources.py."""
from __future__ import annotations

import hashlib
import io
import json
import os
import sys
import tarfile
import tempfile
import threading
import unittest
import urllib.error
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

TOOLS_DIR = Path(__file__).resolve().parent
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

import fetch_resources as fr  # noqa: E402


def _make_manifest(files: dict[str, dict[str, bytes]]) -> dict:
    groups: dict[str, list[dict]] = {}
    for group, mapping in files.items():
        entries = []
        for rel, data in sorted(mapping.items()):
            entries.append(
                {
                    "path": rel,
                    "size": len(data),
                    "sha256": hashlib.sha256(data).hexdigest(),
                }
            )
        groups[group] = entries
    return {"schemaVersion": 1, "groups": groups}


def _build_tar_gz(manifest: dict, files: dict[str, dict[str, bytes]], prefix: str = "OpenCELST-resources-main") -> bytes:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tf:
        manifest_bytes = json.dumps(manifest).encode("utf-8")
        info = tarfile.TarInfo(f"{prefix}/manifest.json")
        info.size = len(manifest_bytes)
        tf.addfile(info, io.BytesIO(manifest_bytes))
        for mapping in files.values():
            for rel, data in mapping.items():
                ti = tarfile.TarInfo(f"{prefix}/{rel}")
                ti.size = len(data)
                tf.addfile(ti, io.BytesIO(data))
    return buf.getvalue()


class FetchResourcesTests(unittest.TestCase):
    def test_default_repo(self) -> None:
        self.assertEqual(fr.DEFAULT_REPO, "Yuan0-o/OpenCELST-resources")

    def test_allowed_token_hosts_and_archive_url(self) -> None:
        self.assertIn("api.github.com", fr.ALLOWED_TOKEN_HOSTS)
        self.assertEqual(
            fr.build_archive_url("Yuan0-o/OpenCELST-resources", "main", token=""),
            "https://github.com/Yuan0-o/OpenCELST-resources/archive/main.tar.gz",
        )
        self.assertEqual(
            fr.build_archive_url("Yuan0-o/OpenCELST-resources", "main", token="secret-tok"),
            "https://api.github.com/repos/Yuan0-o/OpenCELST-resources/tarball/main",
        )

    def test_sanitize_error_redacts_query_token(self) -> None:
        self.assertEqual(
            fr._sanitize_error("GET https://codeload.github.com/a/b?foo=1&token=abc123&bar=2 failed"),
            "GET https://codeload.github.com/a/b?foo=1&token=***&bar=2 failed",
        )
        self.assertEqual(
            fr._sanitize_error("GET https://codeload.github.com/a/b?token=xyz999 failed"),
            "GET https://codeload.github.com/a/b?token=*** failed",
        )

    def test_download_archive_auth_headers_and_fail_fast(self) -> None:
        captured: list[object] = []

        class _FakeResp:
            status = 200

            def __enter__(self) -> "_FakeResp":
                return self

            def __exit__(self, *args: object) -> bool:
                return False

            def read(self) -> bytes:
                return b"ok-bytes"

        def _fake_urlopen(req: object, timeout: int = 120) -> _FakeResp:
            captured.append(req)
            return _FakeResp()

        with mock.patch.dict(os.environ, {"OPENCELST_RESOURCES_TOKEN": "tok-123"}, clear=True):
            with mock.patch("urllib.request.urlopen", side_effect=_fake_urlopen):
                data = fr.download_archive(
                    "https://api.github.com/repos/Yuan0-o/OpenCELST-resources/tarball/main"
                )
        self.assertEqual(data, b"ok-bytes")
        hdrs = {k.lower(): v for k, v in captured[-1].header_items()}  # type: ignore[attr-defined]
        self.assertEqual(hdrs.get("authorization"), "Bearer tok-123")
        self.assertEqual(hdrs.get("accept"), "application/vnd.github+json")
        self.assertEqual(hdrs.get("x-github-api-version"), "2022-11-28")

        captured.clear()
        with mock.patch.dict(os.environ, {"OPENCELST_RESOURCES_TOKEN": "tok-123"}, clear=True):
            with mock.patch("urllib.request.urlopen", side_effect=_fake_urlopen):
                fr.download_archive("https://example.com/archive.tar.gz")
        hdrs = {k.lower(): v for k, v in captured[-1].header_items()}  # type: ignore[attr-defined]
        self.assertNotIn("authorization", hdrs)

        captured.clear()
        with mock.patch.dict(
            os.environ,
            {"GITHUB_TOKEN": "gh-default", "GH_TOKEN": "gh-cli"},
            clear=True,
        ):
            with mock.patch("urllib.request.urlopen", side_effect=_fake_urlopen):
                fr.download_archive(
                    "https://api.github.com/repos/Yuan0-o/OpenCELST-resources/tarball/main"
                )
        hdrs = {k.lower(): v for k, v in captured[-1].header_items()}  # type: ignore[attr-defined]
        self.assertNotIn("authorization", hdrs)

        attempts = 0

        def _fake_404(req: object, timeout: int = 120) -> _FakeResp:
            nonlocal attempts
            attempts += 1
            raise urllib.error.HTTPError(
                "https://github.com/Yuan0-o/OpenCELST-resources/archive/main.tar.gz",
                404,
                "Not Found",
                None,  # type: ignore[arg-type]
                None,
            )

        with mock.patch.dict(os.environ, {}, clear=True):
            with mock.patch("urllib.request.urlopen", side_effect=_fake_404):
                with self.assertRaisesRegex(RuntimeError, "OPENCELST_RESOURCES_TOKEN"):
                    fr.download_archive(
                        "https://github.com/Yuan0-o/OpenCELST-resources/archive/main.tar.gz"
                    )
        self.assertEqual(attempts, 1)

    def test_expand_groups_and_aliases(self) -> None:
        self.assertEqual(fr.expand_groups("app"), ["fonts", "brand", "audio"])
        self.assertEqual(
            fr.expand_groups("all"), ["fonts", "brand", "audio", "server", "docs"]
        )
        self.assertEqual(
            fr.expand_groups("app,server,fonts"), ["fonts", "brand", "audio", "server"]
        )
        with self.assertRaises(ValueError):
            fr.expand_groups("unknown")
        with self.assertRaises(ValueError):
            fr.expand_groups("")

    def test_source_dir_sync_idempotent_verify_and_checksum_mismatch(self) -> None:
        sample = {
            "fonts": {"assets/fonts/dummy.otf": b"font-bytes"},
            "brand": {"assets/brand/logo.png": b"png-bytes"},
            "audio": {"assets/audio/intro.mp3": b"mp3-bytes"},
            "server": {"server/assets/bgm.mp3": b"bgm-bytes"},
            "docs": {"docs/ui-preview/01.png": b"doc-bytes"},
        }
        manifest = _make_manifest(sample)
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            src = base / "src"
            dst = base / "dst"
            dst.mkdir()
            for mapping in sample.values():
                for rel, data in mapping.items():
                    p = src / rel
                    p.parent.mkdir(parents=True, exist_ok=True)
                    p.write_bytes(data)
            (src / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")

            s1 = fr.sync_from_source_dir(dst, src, fr.expand_groups("app"))
            self.assertEqual(s1["synced"], 3)
            self.assertEqual(s1["cached"], 0)
            self.assertTrue((dst / "assets/fonts/dummy.otf").is_file())
            self.assertFalse((dst / "server/assets/bgm.mp3").exists())

            # Second sync skips already valid files
            s2 = fr.sync_from_source_dir(dst, src, fr.expand_groups("app"))
            self.assertEqual(s2["synced"], 0)
            self.assertEqual(s2["cached"], 3)

            # verify_only succeeds
            sv = fr.sync_from_source_dir(dst, src, fr.expand_groups("app"), verify_only=True)
            self.assertEqual(sv["cached"], 3)

            # Corrupt target fails verify_only
            (dst / "assets/brand/logo.png").write_bytes(b"corrupted")
            with self.assertRaises(ValueError):
                fr.sync_from_source_dir(dst, src, fr.expand_groups("app"), verify_only=True)

            # Corrupt source fails checksum validation during sync
            (src / "assets/brand/logo.png").write_bytes(b"bad-src")
            with self.assertRaises(ValueError):
                fr.sync_from_source_dir(dst, src, fr.expand_groups("app"), force=True)

    def test_remote_archive_selective_group_download(self) -> None:
        sample = {
            "fonts": {"assets/fonts/dummy.otf": b"font-bytes"},
            "server": {"server/assets/partA_bgm_default.mp3": b"bgm-bytes"},
        }
        manifest = _make_manifest(sample)
        archive = _build_tar_gz(manifest, sample)

        class _Handler(BaseHTTPRequestHandler):
            def do_GET(self) -> None:  # noqa: N802
                self.send_response(200)
                self.send_header("Content-Type", "application/gzip")
                self.send_header("Content-Length", str(len(archive)))
                self.end_headers()
                self.wfile.write(archive)

            def log_message(self, format: str, *args: object) -> None:  # noqa: A002
                pass

        server = ThreadingHTTPServer(("127.1.0.0", 0), _Handler)
        port = server.server_address[1]
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            with tempfile.TemporaryDirectory() as td:
                dst = Path(td)
                rc = fr.main(
                    [
                        "--root",
                        str(dst),
                        "--archive-url",
                        f"http://127.1.0.0:{port}/resources.tar.gz",
                        "--groups",
                        "server",
                    ]
                )
                self.assertEqual(rc, 0)
                self.assertEqual(
                    (dst / "server/assets/partA_bgm_default.mp3").read_bytes(),
                    b"bgm-bytes",
                )
                self.assertFalse((dst / "assets/fonts/dummy.otf").exists())
        finally:
            server.shutdown()
            server.server_close()

    def test_path_traversal_rejected(self) -> None:
        bad_manifest = {
            "schemaVersion": 1,
            "groups": {
                "server": [
                    {
                        "path": "../evil.sh",
                        "size": 4,
                        "sha256": hashlib.sha256(b"evil").hexdigest(),
                    }
                ]
            },
        }
        with self.assertRaises(ValueError):
            fr.load_and_select_entries(bad_manifest, ["server"])

        outside_manifest = {
            "schemaVersion": 1,
            "groups": {
                "server": [
                    {
                        "path": "lib/main.dart",
                        "size": 4,
                        "sha256": hashlib.sha256(b"evil").hexdigest(),
                    }
                ]
            },
        }
        with self.assertRaises(ValueError):
            fr.load_and_select_entries(outside_manifest, ["server"])


if __name__ == "__main__":
    unittest.main()
