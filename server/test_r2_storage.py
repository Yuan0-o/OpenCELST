#!/usr/bin/env python3
"""Unit tests for server/r2_storage.py (pure stdlib, mocks httpx)."""
from __future__ import annotations

import datetime as dt
import hashlib
import hmac
import os
import sys
import types
import unittest
from pathlib import Path
from unittest import mock

_ROOT = Path(__file__).resolve().parent.parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from server import r2_storage as r2  # noqa: E402


class _FakeResp:
    def __init__(self, status_code: int, content: bytes = b"", text: str = "") -> None:
        self.status_code = status_code
        self.content = content
        self.text = text


def _make_fake_httpx(handler):
    captured: list[dict] = []

    class _FakeClient:
        def __init__(self, timeout: float = 30.0) -> None:
            self.timeout = timeout

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return None

        def put(self, url, *, content=b"", headers=None):
            captured.append({"method": "PUT", "url": url, "content": content, "headers": dict(headers or {}), "timeout": self.timeout})
            return handler("PUT", url, content, headers)

        def get(self, url, *, headers=None):
            captured.append({"method": "GET", "url": url, "headers": dict(headers or {}), "timeout": self.timeout})
            return handler("GET", url, b"", headers)

        def delete(self, url, *, headers=None):
            captured.append({"method": "DELETE", "url": url, "headers": dict(headers or {}), "timeout": self.timeout})
            return handler("DELETE", url, b"", headers)

    mod = types.ModuleType("httpx")
    mod.Client = _FakeClient  # type: ignore[attr-defined]
    return mod, captured


class R2StorageTests(unittest.TestCase):
    def test_from_env_and_is_configured(self) -> None:
        with mock.patch.dict(os.environ, {}, clear=True):
            c = r2.R2StorageClient.from_env()
            self.assertEqual(c.bucket, "opencelst-exercises")
            self.assertFalse(c.is_configured())

        base = {
            "R2_ACCOUNT_ID": "  acct123  ",
            "R2_ACCESS_KEY_ID": " akid ",
            "R2_SECRET_ACCESS_KEY": " skey ",
            "R2_BUCKET": " my-bucket ",
            "R2_PUBLIC_BASE_URL": " https://r2.opencelst.cv/ ",
        }
        with mock.patch.dict(os.environ, base, clear=True):
            c = r2.R2StorageClient.from_env()
            self.assertTrue(c.is_configured())
            self.assertEqual(c.account_id, "acct123")
            self.assertEqual(c.public_base_url, "https://r2.opencelst.cv")
            self.assertEqual(c._host, "acct123.r2.cloudflarestorage.com")
            self.assertEqual(c.public_url_for("/exercises/a.zip"), "https://r2.opencelst.cv/exercises/a.zip")

        # Missing any single required field -> False
        for drop_key in ("R2_ACCOUNT_ID", "R2_ACCESS_KEY_ID", "R2_SECRET_ACCESS_KEY", "R2_BUCKET"):
            env = dict(base)
            env[drop_key] = ""
            with mock.patch.dict(os.environ, env, clear=True):
                self.assertFalse(r2.R2StorageClient.from_env().is_configured(), msg=drop_key)

    def test_canonical_uri_and_public_url(self) -> None:
        c = r2.R2StorageClient(
            account_id="acct",
            access_key_id="ak",
            secret_access_key="sk",
            bucket="my_bucket-1.0~x",
            public_base_url="",
        )
        self.assertIsNone(c.public_url_for("a/b.zip"))
        self.assertEqual(
            c._canonical_uri("///dir/my file-1_.~测试.zip"),
            "/my_bucket-1.0~x/dir/my%20file-1_.~%E6%B5%8B%E8%AF%95.zip",
        )

    def test_signed_headers_exact_sigv4_vector(self) -> None:
        c = r2.R2StorageClient(
            account_id="acct01",
            access_key_id="AKTEST",
            secret_access_key="SECRETKEY",
            bucket="ex-bucket",
        )
        now = dt.datetime(2026, 12, 29, 1, 2, 3, tzinfo=dt.timezone.utc)
        payload = b"zip-payload"
        url, headers = c._signed_headers("PUT", "exercises/2026-12-29/p1.zip", payload, content_type="application/zip", now=now)

        # Independently recompute SigV4
        payload_hash = hashlib.sha256(payload).hexdigest()
        amz_date = "20261229T010203Z"
        date_stamp = "20261229"
        canonical_uri = "/ex-bucket/exercises/2026-12-29/p1.zip"
        canonical_headers = (
            "content-type:application/zip\n"
            "host:acct01.r2.cloudflarestorage.com\n"
            f"x-amz-content-sha256:{payload_hash}\n"
            f"x-amz-date:{amz_date}\n"
        )
        signed_headers = "content-type;host;x-amz-content-sha256;x-amz-date"
        canonical_request = "\n".join(["PUT", canonical_uri, "", canonical_headers, signed_headers, payload_hash])
        scope = f"{date_stamp}/auto/s3/aws4_request"
        string_to_sign = "\n".join(
            ["AWS4-HMAC-SHA256", amz_date, scope, hashlib.sha256(canonical_request.encode()).hexdigest()]
        )
        k = hmac.new(b"AWS4SECRETKEY", date_stamp.encode(), hashlib.sha256).digest()
        k = hmac.new(k, b"auto", hashlib.sha256).digest()
        k = hmac.new(k, b"s3", hashlib.sha256).digest()
        k = hmac.new(k, b"aws4_request", hashlib.sha256).digest()
        sig = hmac.new(k, string_to_sign.encode(), hashlib.sha256).hexdigest()

        self.assertEqual(url, "https://acct01.r2.cloudflarestorage.com/ex-bucket/exercises/2026-12-29/p1.zip")
        self.assertEqual(headers["x-amz-date"], amz_date)
        self.assertEqual(headers["x-amz-content-sha256"], payload_hash)
        self.assertEqual(headers["Content-Type"], "application/zip")
        self.assertEqual(
            headers["Authorization"],
            f"AWS4-HMAC-SHA256 Credential=AKTEST/{scope}, SignedHeaders={signed_headers}, Signature={sig}",
        )

        # Without content_type -> omitted from headers and SignedHeaders
        _, h_get = c._signed_headers("GET", "exercises/p1.zip", b"", content_type="", now=now)
        self.assertNotIn("Content-Type", h_get)
        self.assertIn("SignedHeaders=host;x-amz-content-sha256;x-amz-date", h_get["Authorization"])

    def test_unconfigured_operations_do_not_require_httpx(self) -> None:
        c = r2.R2StorageClient()
        with mock.patch.dict(sys.modules, {"httpx": None}):
            self.assertEqual(c.upload_bytes("a.zip", b"123"), {"ok": False, "reason": "not_configured"})
            self.assertIsNone(c.download_bytes("a.zip"))
            self.assertFalse(c.delete_object("a.zip"))

    def test_upload_download_delete_with_mock_httpx(self) -> None:
        c = r2.R2StorageClient(
            account_id="acct",
            access_key_id="ak",
            secret_access_key="sk",
            bucket="bkt",
            public_base_url="https://cdn.example.com",
        )

        # Upload 200 / 500 / exception
        mod_ok, cap = _make_fake_httpx(lambda m, u, b, h: _FakeResp(200))
        with mock.patch.dict(sys.modules, {"httpx": mod_ok}):
            res = c.upload_bytes("/exercises/p1.zip", b"PK\x03\x04", content_type="application/zip")
        self.assertEqual(
            res,
            {"ok": True, "key": "exercises/p1.zip", "publicUrl": "https://cdn.example.com/exercises/p1.zip"},
        )
        self.assertEqual(cap[0]["method"], "PUT")
        self.assertEqual(cap[0]["content"], b"PK\x03\x04")

        mod_500, _ = _make_fake_httpx(lambda m, u, b, h: _FakeResp(500, text="boom"))
        with mock.patch.dict(sys.modules, {"httpx": mod_500}):
            self.assertEqual(c.upload_bytes("k", b"d"), {"ok": False, "status": 500})

        def _raise(*_args):
            raise RuntimeError("net down")

        mod_err, _ = _make_fake_httpx(_raise)
        with mock.patch.dict(sys.modules, {"httpx": mod_err}):
            r_err = c.upload_bytes("k", b"d")
            self.assertFalse(r_err["ok"])
            self.assertIn("net down", r_err["error"])
            self.assertIsNone(c.download_bytes("k"))
            self.assertFalse(c.delete_object("k"))

        # Download 200 / 404
        mod_dl, _ = _make_fake_httpx(lambda m, u, b, h: _FakeResp(200, content=b"zipdata"))
        with mock.patch.dict(sys.modules, {"httpx": mod_dl}):
            self.assertEqual(c.download_bytes("k"), b"zipdata")
        mod_404, _ = _make_fake_httpx(lambda m, u, b, h: _FakeResp(404))
        with mock.patch.dict(sys.modules, {"httpx": mod_404}):
            self.assertIsNone(c.download_bytes("k"))

        # Delete 204 / 404 / 500
        mod_204, _ = _make_fake_httpx(lambda m, u, b, h: _FakeResp(204))
        with mock.patch.dict(sys.modules, {"httpx": mod_204}):
            self.assertTrue(c.delete_object("k"))
        with mock.patch.dict(sys.modules, {"httpx": mod_404}):
            self.assertTrue(c.delete_object("k"))
        with mock.patch.dict(sys.modules, {"httpx": mod_500}):
            self.assertFalse(c.delete_object("k"))


if __name__ == "__main__":
    unittest.main()
