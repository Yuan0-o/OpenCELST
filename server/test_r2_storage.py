#!/usr/bin/env python3
"""Unit tests for server/r2_storage.py (pure stdlib, mocks httpx)."""
from __future__ import annotations

import datetime as dt
import hashlib
import hmac
import os
import sys
import tempfile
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

        def post(self, url, *, content=b"", headers=None):
            captured.append({"method": "POST", "url": url, "content": content, "headers": dict(headers or {}), "timeout": self.timeout})
            return handler("POST", url, content, headers)

        def get(self, url, *, headers=None):
            captured.append({"method": "GET", "url": url, "headers": dict(headers or {}), "timeout": self.timeout})
            return handler("GET", url, b"", headers)

        def head(self, url, *, headers=None):
            captured.append({"method": "HEAD", "url": url, "headers": dict(headers or {}), "timeout": self.timeout})
            return handler("HEAD", url, b"", headers)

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

    def test_from_env_for_releases_and_public_base(self) -> None:
        env = {
            "R2_ACCOUNT_ID": "acct1",
            "R2_ACCESS_KEY_ID": "ak1",
            "R2_SECRET_ACCESS_KEY": "sk1",
            "R2_BUCKET": "ex-bucket",
            "R2_PUBLIC_BASE_URL": "https://r2.opencelst.cv/",
        }
        with mock.patch.dict(os.environ, env, clear=True):
            c = r2.get_release_r2_client()
            self.assertTrue(c.has_public_mirror())
            self.assertEqual(c.bucket, "ex-bucket")
            self.assertEqual(c.public_base_url, "https://r2.opencelst.cv")
            self.assertEqual(r2.get_release_public_base_url(), "https://r2.opencelst.cv")

        env_override = dict(env)
        env_override.update({
            "R2_RELEASE_BUCKET": "rel-bucket",
            "R2_RELEASE_PUBLIC_BASE_URL": "https://dl.opencelst.cv/",
        })
        with mock.patch.dict(os.environ, env_override, clear=True):
            c = r2.get_release_r2_client()
            self.assertTrue(c.has_public_mirror())
            self.assertEqual(c.bucket, "rel-bucket")
            self.assertEqual(c.public_base_url, "https://dl.opencelst.cv")
            self.assertEqual(r2.get_release_public_base_url(), "https://dl.opencelst.cv")

        with mock.patch.dict(os.environ, {"R2_PUBLIC_BASE_URL": "http://insecure.example.com"}, clear=True):
            self.assertEqual(r2.get_release_public_base_url(), "")

    def test_signed_headers_extra_metadata_and_query_params(self) -> None:
        c = r2.R2StorageClient(
            account_id="acct01",
            access_key_id="AKTEST",
            secret_access_key="SECRETKEY",
            bucket="rel-bkt",
        )
        now = dt.datetime(2026, 12, 29, 2, 3, 4, tzinfo=dt.timezone.utc)
        url, headers = c._signed_headers(
            "PUT",
            "releases/v1.0.0/app.apk",
            b"abc",
            content_type="application/vnd.android.package-archive",
            content_disposition='attachment; filename="app.apk"',
            cache_control="public, max-age=31536000, immutable",
            query_params={"uploadId": "u 1", "partNumber": "2"},
            now=now,
        )
        self.assertIn("?partNumber=2&uploadId=u%201", url)
        self.assertEqual(headers["Content-Disposition"], 'attachment; filename="app.apk"')
        self.assertEqual(headers["Cache-Control"], "public, max-age=31536000, immutable")
        self.assertIn(
            "SignedHeaders=cache-control;content-disposition;content-type;host;x-amz-content-sha256;x-amz-date",
            headers["Authorization"],
        )

    def test_head_object_and_upload_file_single_and_multipart(self) -> None:
        c = r2.R2StorageClient(
            account_id="acct",
            access_key_id="ak",
            secret_access_key="sk",
            bucket="bkt",
            public_base_url="https://dl.opencelst.cv",
        )

        class _HeadResp(_FakeResp):
            def __init__(self, status_code: int, headers=None) -> None:
                super().__init__(status_code)
                self.headers = dict(headers or {})

        mod_head, _ = _make_fake_httpx(
            lambda m, u, b, h: _HeadResp(200, {"content-length": "1234", "etag": '"etag1"'})
        )
        with mock.patch.dict(sys.modules, {"httpx": mod_head}):
            self.assertEqual(c.head_object("releases/latest/app.apk"), {"exists": True, "size": 1234, "etag": "etag1"})

        mod_head_404, _ = _make_fake_httpx(lambda m, u, b, h: _HeadResp(404))
        with mock.patch.dict(sys.modules, {"httpx": mod_head_404}):
            self.assertIsNone(c.head_object("releases/latest/missing.apk"))

        with tempfile.TemporaryDirectory() as td:
            fp = Path(td) / "app.apk"
            fp.write_bytes(b"0123456789")

            # Single PUT
            mod_put, cap_put = _make_fake_httpx(lambda m, u, b, h: _HeadResp(200))
            with mock.patch.dict(sys.modules, {"httpx": mod_put}):
                res = c.upload_file(
                    "releases/v1.0.0/app.apk",
                    fp,
                    content_type="application/vnd.android.package-archive",
                    content_disposition='attachment; filename="app.apk"',
                    cache_control="public, max-age=300",
                    multipart_threshold=100,
                )
            self.assertTrue(res["ok"])
            self.assertEqual(res["publicUrl"], "https://dl.opencelst.cv/releases/v1.0.0/app.apk")
            self.assertEqual(cap_put[0]["method"], "PUT")
            self.assertEqual(cap_put[0]["content"], b"0123456789")

            # Multipart success
            def _mp_ok(m, u, b, h):
                if m == "POST" and "uploads=" in u:
                    return _HeadResp(200) if False else type(
                        "R", (), {"status_code": 200, "text": "<Init><UploadId>uid1</UploadId></Init>", "headers": {}}
                    )()
                if m == "PUT":
                    pn = "1" if "partNumber=1" in u else ("2" if "partNumber=2" in u else "3")
                    return _HeadResp(200, {"ETag": f'"et-{pn}"'})
                if m == "POST" and "uploadId=uid1" in u:
                    return _HeadResp(200)
                raise AssertionError(f"unexpected {m} {u}")

            mod_mp, cap_mp = _make_fake_httpx(_mp_ok)
            with mock.patch.dict(sys.modules, {"httpx": mod_mp}):
                res_mp = c.upload_file(
                    "releases/v1.0.0/big.AppImage",
                    fp,
                    part_size=4,
                    multipart_threshold=5,
                )
            self.assertTrue(res_mp["ok"])
            self.assertTrue(res_mp["multipart"])
            self.assertEqual(res_mp["parts"], 3)
            self.assertIn(b"<PartNumber>3</PartNumber>", cap_mp[-1]["content"])

            # Multipart abort on part failure
            def _mp_fail(m, u, b, h):
                if m == "POST" and "uploads=" in u:
                    return type(
                        "R", (), {"status_code": 200, "text": "<Init><UploadId>uid2</UploadId></Init>", "headers": {}}
                    )()
                if m == "PUT":
                    return _HeadResp(500)
                if m == "DELETE" and "uploadId=uid2" in u:
                    return _HeadResp(204)
                raise AssertionError(f"unexpected {m} {u}")

            mod_mp_fail, cap_fail = _make_fake_httpx(_mp_fail)
            with mock.patch.dict(sys.modules, {"httpx": mod_mp_fail}):
                with mock.patch.object(r2.time, "sleep"):
                    res_fail = c.upload_file(
                        "releases/v1.0.0/big.AppImage",
                        fp,
                        part_size=4,
                        multipart_threshold=5,
                    )
            self.assertFalse(res_fail["ok"])
            self.assertTrue(any(x["method"] == "DELETE" and "uploadId=uid2" in x["url"] for x in cap_fail))

    def test_presigned_get_url_sigv4(self) -> None:
        empty = r2.R2StorageClient()
        self.assertIsNone(empty.presigned_get_url("papers/a.zip"))

        c = r2.R2StorageClient(
            account_id="acct123",
            access_key_id="ak_test",
            secret_access_key="sk_test",
            bucket="opencelst-exercises",
        )
        self.assertIsNone(c.presigned_get_url(""))
        fixed_now = dt.datetime(2026, 12, 29, 10, 0, 0, tzinfo=dt.timezone.utc)
        url = c.presigned_get_url(
            "papers/my paper 1.zip",
            expires=300,
            content_disposition='attachment; filename="paper1.zip"',
            now=fixed_now,
        )
        assert url is not None
        self.assertTrue(url.startswith("https://acct123.r2.cloudflarestorage.com/opencelst-exercises/papers/my%20paper%201.zip?"))
        self.assertIn("X-Amz-Algorithm=AWS4-HMAC-SHA256", url)
        self.assertIn("X-Amz-Expires=300", url)
        self.assertIn("X-Amz-Date=20261229T100000Z", url)
        self.assertIn("X-Amz-SignedHeaders=host", url)
        self.assertIn("X-Amz-Signature=", url)
        self.assertIn("response-content-disposition=", url)
        self.assertNotIn("sk_test", url)

    def test_presigned_put_url_sigv4(self) -> None:
        empty = r2.R2StorageClient()
        self.assertIsNone(empty.presigned_put_url("uploads/a.zip"))

        c = r2.R2StorageClient(
            account_id="acct123",
            access_key_id="ak_test",
            secret_access_key="sk_test",
            bucket="opencelst-exercises",
        )
        self.assertIsNone(c.presigned_put_url(""))
        fixed_now = dt.datetime(2026, 12, 29, 10, 0, 0, tzinfo=dt.timezone.utc)
        url_no_ct = c.presigned_put_url("uploads/a.zip", expires=120, now=fixed_now)
        assert url_no_ct is not None
        self.assertIn("X-Amz-Algorithm=AWS4-HMAC-SHA256", url_no_ct)
        self.assertIn("X-Amz-Expires=120", url_no_ct)
        self.assertIn("X-Amz-SignedHeaders=host", url_no_ct)
        self.assertNotIn("sk_test", url_no_ct)

        url_ct = c.presigned_put_url(
            "uploads/b.zip",
            expires=300,
            content_type="application/zip",
            now=fixed_now,
        )
        assert url_ct is not None
        self.assertIn("X-Amz-SignedHeaders=content-type%3Bhost", url_ct)
        self.assertIn("X-Amz-Signature=", url_ct)
        self.assertNotIn("sk_test", url_ct)

    def test_list_objects_single_paginated_and_errors(self) -> None:
        empty = r2.R2StorageClient()
        with mock.patch.dict(sys.modules, {"httpx": None}):
            self.assertEqual(empty.list_objects("exercises/"), [])

        c = r2.R2StorageClient(
            account_id="acct123",
            access_key_id="ak_test",
            secret_access_key="sk_test",
            bucket="opencelst-exercises",
        )

        # Single page response
        xml_single = (
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<ListBucketResult xmlns="http://s3.amazonaws.com/doc/2006-03-01/">'
            "<IsTruncated>false</IsTruncated>"
            "<Contents><Key>exercises/2026-12-29/a.zip</Key></Contents>"
            "<Contents><Key>exercises/2026-12-30/b.zip</Key></Contents>"
            "</ListBucketResult>"
        )
        mod_single, cap_single = _make_fake_httpx(lambda m, u, b, h: _FakeResp(200, text=xml_single))
        with mock.patch.dict(sys.modules, {"httpx": mod_single}):
            keys = c.list_objects("exercises/")
        self.assertEqual(keys, ["exercises/2026-12-29/a.zip", "exercises/2026-12-30/b.zip"])
        self.assertIn("list-type=2", cap_single[0]["url"])
        self.assertIn("prefix=exercises%2F", cap_single[0]["url"])
        self.assertIn("/opencelst-exercises/?", cap_single[0]["url"])

        # Paginated response
        def _paginated(_m, u, _b, _h):
            if "continuation-token=tok1" in u:
                return _FakeResp(
                    200,
                    text=(
                        "<ListBucketResult>"
                        "<IsTruncated>false</IsTruncated>"
                        "<Contents><Key>exercises/p2.zip</Key></Contents>"
                        "</ListBucketResult>"
                    ),
                )
            return _FakeResp(
                200,
                text=(
                    "<ListBucketResult>"
                    "<IsTruncated>true</IsTruncated>"
                    "<NextContinuationToken>tok1</NextContinuationToken>"
                    "<Contents><Key>exercises/p1.zip</Key></Contents>"
                    "</ListBucketResult>"
                ),
            )

        mod_pag, cap_pag = _make_fake_httpx(_paginated)
        with mock.patch.dict(sys.modules, {"httpx": mod_pag}):
            self.assertEqual(c.list_objects("exercises/"), ["exercises/p1.zip", "exercises/p2.zip"])
        self.assertEqual(len(cap_pag), 2)

        # HTTP error
        mod_500, _ = _make_fake_httpx(lambda m, u, b, h: _FakeResp(500, text="err"))
        with mock.patch.dict(sys.modules, {"httpx": mod_500}):
            with self.assertRaises(RuntimeError):
                c.list_objects("exercises/")

        # Transport error
        def _boom(*_args):
            raise OSError("timeout")

        mod_err, _ = _make_fake_httpx(_boom)
        with mock.patch.dict(sys.modules, {"httpx": mod_err}):
            with self.assertRaises(RuntimeError):
                c.list_objects("exercises/")


if __name__ == "__main__":
    unittest.main()
