#!/usr/bin/env python3
"""Zero-dependency Cloudflare R2 (S3-compatible AWS SigV4) client built on httpx + stdlib."""
from __future__ import annotations

import datetime as _dt
import hashlib
import hmac
import logging
import os
import time
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any, Optional
from urllib.parse import quote

log = logging.getLogger("opencelst.r2")


def _sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _hmac_sha256(key: bytes, msg: str) -> bytes:
    return hmac.new(key, msg.encode("utf-8"), hashlib.sha256).digest()


def _signing_key(secret_key: str, date_stamp: str, region: str, service: str) -> bytes:
    k_date = _hmac_sha256(("AWS4" + secret_key).encode("utf-8"), date_stamp)
    k_region = _hmac_sha256(k_date, region)
    k_service = _hmac_sha256(k_region, service)
    return _hmac_sha256(k_service, "aws4_request")


class R2StorageClient:
    def __init__(
        self,
        *,
        account_id: str = "",
        access_key_id: str = "",
        secret_access_key: str = "",
        bucket: str = "",
        public_base_url: str = "",
    ) -> None:
        self.account_id = account_id.strip()
        self.access_key_id = access_key_id.strip()
        self.secret_access_key = secret_access_key.strip()
        self.bucket = bucket.strip()
        self.public_base_url = public_base_url.strip().rstrip("/")

    @classmethod
    def from_env(cls) -> "R2StorageClient":
        return cls(
            account_id=os.environ.get("R2_ACCOUNT_ID", ""),
            access_key_id=os.environ.get("R2_ACCESS_KEY_ID", ""),
            secret_access_key=os.environ.get("R2_SECRET_ACCESS_KEY", ""),
            bucket=os.environ.get("R2_BUCKET", "opencelst-exercises"),
            public_base_url=os.environ.get("R2_PUBLIC_BASE_URL", ""),
        )

    @classmethod
    def from_env_for_releases(cls) -> "R2StorageClient":
        return cls(
            account_id=os.environ.get("R2_RELEASE_ACCOUNT_ID", "") or os.environ.get("R2_ACCOUNT_ID", ""),
            access_key_id=os.environ.get("R2_RELEASE_ACCESS_KEY_ID", "") or os.environ.get("R2_ACCESS_KEY_ID", ""),
            secret_access_key=os.environ.get("R2_RELEASE_SECRET_ACCESS_KEY", "") or os.environ.get("R2_SECRET_ACCESS_KEY", ""),
            bucket=os.environ.get("R2_RELEASE_BUCKET", "") or os.environ.get("R2_BUCKET", "opencelst-exercises"),
            public_base_url=os.environ.get("R2_RELEASE_PUBLIC_BASE_URL", "") or os.environ.get("R2_PUBLIC_BASE_URL", ""),
        )

    def is_configured(self) -> bool:
        return bool(
            self.account_id
            and self.access_key_id
            and self.secret_access_key
            and self.bucket
        )

    def has_public_mirror(self) -> bool:
        return self.is_configured() and self.public_base_url.startswith("https://")

    @property
    def _host(self) -> str:
        return f"{self.account_id}.r2.cloudflarestorage.com"

    def _canonical_uri(self, key: str) -> str:
        parts = [quote(p, safe="-_.~") for p in key.lstrip("/").split("/") if p]
        return f"/{quote(self.bucket, safe='-_.~')}/" + "/".join(parts)

    def public_url_for(self, key: str) -> Optional[str]:
        if not self.public_base_url:
            return None
        clean = key.lstrip("/")
        return f"{self.public_base_url}/{clean}"

    def presigned_get_url(
        self,
        key: str,
        *,
        expires: int = 300,
        content_disposition: str = "",
        now: Optional[_dt.datetime] = None,
    ) -> Optional[str]:
        """Generate an AWS SigV4 presigned GET URL so clients download directly from R2 (zero VPS RAM)."""
        if not self.is_configured():
            return None
        clean_key = (key or "").lstrip("/")
        if not clean_key:
            return None
        t = now or _dt.datetime.now(_dt.timezone.utc)
        amz_date = t.strftime("%Y%m%dT%H%M%SZ")
        date_stamp = t.strftime("%Y%m%d")
        region = "auto"
        service = "s3"
        ttl = max(1, min(604800, int(expires)))
        credential_scope = f"{date_stamp}/{region}/{service}/aws4_request"
        query_params: dict[str, str] = {
            "X-Amz-Algorithm": "AWS4-HMAC-SHA256",
            "X-Amz-Credential": f"{self.access_key_id}/{credential_scope}",
            "X-Amz-Date": amz_date,
            "X-Amz-Expires": str(ttl),
            "X-Amz-SignedHeaders": "host",
        }
        if content_disposition:
            query_params["response-content-disposition"] = content_disposition
        canonical_uri = self._canonical_uri(clean_key)
        canonical_qs = self._canonical_query_string(query_params)
        canonical_headers = f"host:{self._host}\n"
        canonical_request = "\n".join(
            [
                "GET",
                canonical_uri,
                canonical_qs,
                canonical_headers,
                "host",
                "UNSIGNED-PAYLOAD",
            ]
        )
        string_to_sign = "\n".join(
            [
                "AWS4-HMAC-SHA256",
                amz_date,
                credential_scope,
                _sha256_hex(canonical_request.encode("utf-8")),
            ]
        )
        sk = _signing_key(self.secret_access_key, date_stamp, region, service)
        sig = hmac.new(sk, string_to_sign.encode("utf-8"), hashlib.sha256).hexdigest()
        return f"https://{self._host}{canonical_uri}?{canonical_qs}&X-Amz-Signature={sig}"

    def presigned_put_url(
        self,
        key: str,
        *,
        expires: int = 300,
        content_type: str = "",
        now: Optional[_dt.datetime] = None,
    ) -> Optional[str]:
        """Generate an AWS SigV4 presigned PUT URL so clients upload directly to R2 without any secret key."""
        if not self.is_configured():
            return None
        clean_key = (key or "").lstrip("/")
        if not clean_key:
            return None
        t = now or _dt.datetime.now(_dt.timezone.utc)
        amz_date = t.strftime("%Y%m%dT%H%M%SZ")
        date_stamp = t.strftime("%Y%m%d")
        region = "auto"
        service = "s3"
        ttl = max(1, min(604800, int(expires)))
        credential_scope = f"{date_stamp}/{region}/{service}/aws4_request"
        headers_to_sign: dict[str, str] = {"host": self._host}
        clean_ct = (content_type or "").strip()
        if clean_ct:
            headers_to_sign["content-type"] = clean_ct
        sorted_names = sorted(headers_to_sign.keys())
        signed_headers = ";".join(sorted_names)
        canonical_headers = "".join(f"{k}:{headers_to_sign[k]}\n" for k in sorted_names)
        query_params: dict[str, str] = {
            "X-Amz-Algorithm": "AWS4-HMAC-SHA256",
            "X-Amz-Credential": f"{self.access_key_id}/{credential_scope}",
            "X-Amz-Date": amz_date,
            "X-Amz-Expires": str(ttl),
            "X-Amz-SignedHeaders": signed_headers,
        }
        canonical_uri = self._canonical_uri(clean_key)
        canonical_qs = self._canonical_query_string(query_params)
        canonical_request = "\n".join(
            [
                "PUT",
                canonical_uri,
                canonical_qs,
                canonical_headers,
                signed_headers,
                "UNSIGNED-PAYLOAD",
            ]
        )
        string_to_sign = "\n".join(
            [
                "AWS4-HMAC-SHA256",
                amz_date,
                credential_scope,
                _sha256_hex(canonical_request.encode("utf-8")),
            ]
        )
        sk = _signing_key(self.secret_access_key, date_stamp, region, service)
        sig = hmac.new(sk, string_to_sign.encode("utf-8"), hashlib.sha256).hexdigest()
        return f"https://{self._host}{canonical_uri}?{canonical_qs}&X-Amz-Signature={sig}"

    @staticmethod
    def _canonical_query_string(query_params: Optional[dict[str, str]]) -> str:
        if not query_params:
            return ""
        pairs = sorted(
            (quote(str(k), safe="-_.~"), quote(str(v), safe="-_.~"))
            for k, v in query_params.items()
        )
        return "&".join(f"{k}={v}" for k, v in pairs)

    def _signed_headers(
        self,
        method: str,
        key: str,
        payload: bytes,
        *,
        content_type: str = "",
        content_disposition: str = "",
        cache_control: str = "",
        query_params: Optional[dict[str, str]] = None,
        now: Optional[_dt.datetime] = None,
    ) -> tuple[str, dict[str, str]]:
        t = now or _dt.datetime.now(_dt.timezone.utc)
        amz_date = t.strftime("%Y%m%dT%H%M%SZ")
        date_stamp = t.strftime("%Y%m%d")
        region = "auto"
        service = "s3"
        payload_hash = _sha256_hex(payload)
        canonical_uri = self._canonical_uri(key)
        canonical_qs = self._canonical_query_string(query_params)
        headers: dict[str, str] = {
            "host": self._host,
            "x-amz-content-sha256": payload_hash,
            "x-amz-date": amz_date,
        }
        if cache_control:
            headers["cache-control"] = cache_control
        if content_disposition:
            headers["content-disposition"] = content_disposition
        if content_type:
            headers["content-type"] = content_type
        sorted_names = sorted(headers.keys())
        canonical_headers = "".join(f"{k}:{headers[k]}\n" for k in sorted_names)
        signed_headers = ";".join(sorted_names)
        canonical_request = "\n".join(
            [method.upper(), canonical_uri, canonical_qs, canonical_headers, signed_headers, payload_hash]
        )
        credential_scope = f"{date_stamp}/{region}/{service}/aws4_request"
        string_to_sign = "\n".join(
            ["AWS4-HMAC-SHA256", amz_date, credential_scope, _sha256_hex(canonical_request.encode("utf-8"))]
        )
        sk = _signing_key(self.secret_access_key, date_stamp, region, service)
        sig = hmac.new(sk, string_to_sign.encode("utf-8"), hashlib.sha256).hexdigest()
        auth_header = (
            f"AWS4-HMAC-SHA256 Credential={self.access_key_id}/{credential_scope}, "
            f"SignedHeaders={signed_headers}, Signature={sig}"
        )
        req_headers = {
            "x-amz-content-sha256": payload_hash,
            "x-amz-date": amz_date,
            "Authorization": auth_header,
        }
        if content_type:
            req_headers["Content-Type"] = content_type
        if content_disposition:
            req_headers["Content-Disposition"] = content_disposition
        if cache_control:
            req_headers["Cache-Control"] = cache_control
        url = f"https://{self._host}{canonical_uri}"
        if canonical_qs:
            url = f"{url}?{canonical_qs}"
        return url, req_headers

    def upload_bytes(
        self,
        key: str,
        data: bytes,
        *,
        content_type: str = "application/zip",
        content_disposition: str = "",
        cache_control: str = "",
        timeout: float = 30.0,
    ) -> dict[str, Any]:
        if not self.is_configured():
            return {"ok": False, "reason": "not_configured"}
        import httpx  # type: ignore

        url, headers = self._signed_headers(
            "PUT",
            key,
            data,
            content_type=content_type,
            content_disposition=content_disposition,
            cache_control=cache_control,
        )
        try:
            with httpx.Client(timeout=timeout) as client:
                resp = client.put(url, content=data, headers=headers)
            if 200 <= resp.status_code < 300:
                return {
                    "ok": True,
                    "key": key.lstrip("/"),
                    "publicUrl": self.public_url_for(key),
                }
            log.warning("R2 upload failed (%s): %s", resp.status_code, resp.text[:200])
            return {"ok": False, "status": resp.status_code}
        except Exception as exc:  # noqa: BLE001
            log.warning("R2 upload error: %s", exc)
            return {"ok": False, "error": str(exc)}

    def head_object(self, key: str, *, timeout: float = 10.0) -> Optional[dict[str, Any]]:
        if not self.is_configured():
            return None
        import httpx  # type: ignore

        url, headers = self._signed_headers("HEAD", key, b"")
        try:
            with httpx.Client(timeout=timeout) as client:
                resp = client.head(url, headers=headers)
            if resp.status_code == 200:
                raw_len = resp.headers.get("content-length") or resp.headers.get("Content-Length") or "0"
                try:
                    size = int(raw_len)
                except ValueError:
                    size = 0
                etag = (resp.headers.get("etag") or resp.headers.get("ETag") or "").strip('"')
                return {"exists": True, "size": size, "etag": etag}
            return None
        except Exception as exc:  # noqa: BLE001
            log.warning("R2 head error: %s", exc)
            return None

    def _upload_file_multipart(
        self,
        key: str,
        file_path: Path,
        *,
        content_type: str,
        content_disposition: str,
        cache_control: str,
        timeout: float,
        part_size: int,
    ) -> dict[str, Any]:
        import httpx  # type: ignore

        upload_id = ""
        try:
            with httpx.Client(timeout=timeout) as client:
                init_url, init_headers = self._signed_headers(
                    "POST",
                    key,
                    b"",
                    content_type=content_type,
                    content_disposition=content_disposition,
                    cache_control=cache_control,
                    query_params={"uploads": ""},
                )
                init_resp = client.post(init_url, content=b"", headers=init_headers)
                if not (200 <= init_resp.status_code < 300):
                    log.warning("R2 multipart init failed (%s): %s", init_resp.status_code, init_resp.text[:200])
                    return {"ok": False, "status": init_resp.status_code}
                root = ET.fromstring(init_resp.text)
                for elem in root.iter():
                    if elem.tag.endswith("UploadId") and elem.text:
                        upload_id = elem.text.strip()
                        break
                if not upload_id:
                    return {"ok": False, "error": "missing_upload_id"}

                parts: list[tuple[int, str]] = []
                part_num = 1
                with file_path.open("rb") as fh:
                    while True:
                        chunk = fh.read(part_size)
                        if not chunk:
                            break
                        etag = ""
                        last_err = ""
                        for attempt in range(3):
                            part_url, part_headers = self._signed_headers(
                                "PUT",
                                key,
                                chunk,
                                query_params={"partNumber": str(part_num), "uploadId": upload_id},
                            )
                            try:
                                p_resp = client.put(part_url, content=chunk, headers=part_headers)
                                if 200 <= p_resp.status_code < 300:
                                    etag = (p_resp.headers.get("etag") or p_resp.headers.get("ETag") or "").strip('"')
                                    if etag:
                                        break
                                    last_err = "missing_part_etag"
                                else:
                                    last_err = f"status_{p_resp.status_code}"
                            except Exception as exc:  # noqa: BLE001
                                last_err = str(exc)
                            if attempt < 2:
                                time.sleep(1.5 * (attempt + 1))
                        if not etag:
                            raise RuntimeError(f"part {part_num} upload failed: {last_err}")
                        parts.append((part_num, etag))
                        part_num += 1

                xml_parts = "".join(
                    f'<Part><PartNumber>{num}</PartNumber><ETag>"{et}"</ETag></Part>'
                    for num, et in parts
                )
                complete_body = f"<CompleteMultipartUpload>{xml_parts}</CompleteMultipartUpload>".encode("utf-8")
                comp_url, comp_headers = self._signed_headers(
                    "POST",
                    key,
                    complete_body,
                    content_type="application/xml",
                    query_params={"uploadId": upload_id},
                )
                comp_resp = client.post(comp_url, content=complete_body, headers=comp_headers)
                if 200 <= comp_resp.status_code < 300:
                    return {
                        "ok": True,
                        "key": key.lstrip("/"),
                        "publicUrl": self.public_url_for(key),
                        "multipart": True,
                        "parts": len(parts),
                    }
                log.warning("R2 multipart complete failed (%s): %s", comp_resp.status_code, comp_resp.text[:200])
                raise RuntimeError(f"complete_status_{comp_resp.status_code}")
        except Exception as exc:  # noqa: BLE001
            log.warning("R2 multipart upload error for %s: %s", key, exc)
            if upload_id:
                try:
                    abort_url, abort_headers = self._signed_headers(
                        "DELETE",
                        key,
                        b"",
                        query_params={"uploadId": upload_id},
                    )
                    with httpx.Client(timeout=15.0) as client:
                        client.delete(abort_url, headers=abort_headers)
                except Exception:  # noqa: BLE001
                    pass
            return {"ok": False, "error": str(exc)}

    def upload_file(
        self,
        key: str,
        file_path: Path,
        *,
        content_type: str = "application/octet-stream",
        content_disposition: str = "",
        cache_control: str = "",
        timeout: float = 300.0,
        part_size: int = 16 * 1024 * 1024,
        multipart_threshold: int = 50 * 1024 * 1024,
    ) -> dict[str, Any]:
        if not self.is_configured():
            return {"ok": False, "reason": "not_configured"}
        fp = Path(file_path)
        if not fp.is_file():
            return {"ok": False, "error": "file_not_found"}
        size = fp.stat().st_size
        if size > multipart_threshold:
            return self._upload_file_multipart(
                key,
                fp,
                content_type=content_type,
                content_disposition=content_disposition,
                cache_control=cache_control,
                timeout=timeout,
                part_size=part_size,
            )
        return self.upload_bytes(
            key,
            fp.read_bytes(),
            content_type=content_type,
            content_disposition=content_disposition,
            cache_control=cache_control,
            timeout=timeout,
        )

    def download_bytes(self, key: str, *, timeout: float = 30.0) -> Optional[bytes]:
        if not self.is_configured():
            return None
        import httpx  # type: ignore

        url, headers = self._signed_headers("GET", key, b"")
        try:
            with httpx.Client(timeout=timeout) as client:
                resp = client.get(url, headers=headers)
            if resp.status_code == 200:
                return resp.content
            return None
        except Exception as exc:  # noqa: BLE001
            log.warning("R2 download error: %s", exc)
            return None

    def list_objects(
        self,
        prefix: str = "",
        *,
        timeout: float = 30.0,
        max_pages: int = 100,
    ) -> list[str]:
        """List object keys in the bucket via S3 ListObjectsV2."""
        if not self.is_configured():
            return []
        import httpx  # type: ignore

        keys: list[str] = []
        token = ""
        try:
            with httpx.Client(timeout=timeout) as client:
                for _ in range(max(1, int(max_pages))):
                    query: dict[str, str] = {"list-type": "2", "max-keys": "1000"}
                    if prefix:
                        query["prefix"] = prefix
                    if token:
                        query["continuation-token"] = token
                    url, headers = self._signed_headers(
                        "GET",
                        "",
                        b"",
                        query_params=query,
                    )
                    resp = client.get(url, headers=headers)
                    if not (200 <= resp.status_code < 300):
                        raise RuntimeError(
                            f"R2 ListObjectsV2 failed for prefix '{prefix}': HTTP {resp.status_code}"
                        )
                    root = ET.fromstring(resp.text)
                    is_truncated = False
                    next_token = ""
                    for elem in root.iter():
                        local = elem.tag.rsplit("}", 1)[-1]
                        if local == "Key" and elem.text:
                            keys.append(elem.text)
                        elif local == "IsTruncated" and elem.text:
                            is_truncated = elem.text.strip().lower() == "true"
                        elif local == "NextContinuationToken" and elem.text:
                            next_token = elem.text.strip()
                    if not is_truncated or not next_token:
                        break
                    token = next_token
        except RuntimeError:
            raise
        except Exception as exc:  # noqa: BLE001
            log.warning("R2 list_objects error: %s", exc)
            raise RuntimeError(f"R2 ListObjectsV2 error: {exc}") from exc
        return keys

    def delete_object(self, key: str, *, timeout: float = 15.0) -> bool:
        if not self.is_configured():
            return False
        import httpx  # type: ignore

        url, headers = self._signed_headers("DELETE", key, b"")
        try:
            with httpx.Client(timeout=timeout) as client:
                resp = client.delete(url, headers=headers)
            return 200 <= resp.status_code < 300 or resp.status_code == 404
        except Exception as exc:  # noqa: BLE001
            log.warning("R2 delete error: %s", exc)
            return False

    def put_bucket_cors(
        self,
        allowed_origins: Optional[list[str]] = None,
        *,
        timeout: float = 20.0,
    ) -> dict[str, Any]:
        """Configure S3 CORS rules on the R2 bucket so Web clients can fetch redirected ZIPs/media."""
        if not self.is_configured():
            return {"ok": False, "error": "r2_not_configured"}
        import base64
        import httpx  # type: ignore

        origins = allowed_origins or [
            "https://app.opencelst.cv",
            "https://opencelst.cv",
            "https://exercise.opencelst.cv",
            "http://localhost:8080",
            "http://127.0.0.1:8080",
        ]
        origin_xml = "".join(
            f"<AllowedOrigin>{o.strip()}</AllowedOrigin>" for o in origins if o.strip()
        )
        cors_xml = (
            '<?xml version="1.0" encoding="UTF-8"?>'
            "<CORSConfiguration>"
            "<CORSRule>"
            f"{origin_xml}"
            "<AllowedMethod>GET</AllowedMethod>"
            "<AllowedMethod>HEAD</AllowedMethod>"
            "<AllowedHeader>*</AllowedHeader>"
            "<ExposeHeader>Content-Length</ExposeHeader>"
            "<ExposeHeader>Content-Range</ExposeHeader>"
            "<ExposeHeader>Accept-Ranges</ExposeHeader>"
            "<ExposeHeader>ETag</ExposeHeader>"
            "<ExposeHeader>Content-Disposition</ExposeHeader>"
            "<MaxAgeSeconds>86400</MaxAgeSeconds>"
            "</CORSRule>"
            "</CORSConfiguration>"
        ).encode("utf-8")
        content_md5 = base64.b64encode(hashlib.md5(cors_xml).digest()).decode("ascii")
        url, headers = self._signed_headers(
            "PUT",
            "",
            cors_xml,
            content_type="application/xml",
            query_params={"cors": ""},
        )
        headers["Content-MD5"] = content_md5
        # Re-sign including content-md5 header
        t = _dt.datetime.now(_dt.timezone.utc)
        amz_date = t.strftime("%Y%m%dT%H%M%SZ")
        date_stamp = t.strftime("%Y%m%d")
        region = "auto"
        service = "s3"
        payload_hash = _sha256_hex(cors_xml)
        sign_headers = {
            "host": self._host,
            "content-md5": content_md5,
            "content-type": "application/xml",
            "x-amz-content-sha256": payload_hash,
            "x-amz-date": amz_date,
        }
        sorted_keys = sorted(sign_headers.keys())
        canonical_headers = "".join(f"{k}:{sign_headers[k]}\n" for k in sorted_keys)
        signed_headers_str = ";".join(sorted_keys)
        canonical_request = "\n".join(
            [
                "PUT",
                f"/{quote(self.bucket, safe='-_.~')}/",
                "cors=",
                canonical_headers,
                signed_headers_str,
                payload_hash,
            ]
        )
        scope = f"{date_stamp}/{region}/{service}/aws4_request"
        string_to_sign = "\n".join(
            ["AWS4-HMAC-SHA256", amz_date, scope, _sha256_hex(canonical_request.encode("utf-8"))]
        )
        sk = _signing_key(self.secret_access_key, date_stamp, region, service)
        sig = hmac.new(sk, string_to_sign.encode("utf-8"), hashlib.sha256).hexdigest()
        req_headers = {
            "Host": self._host,
            "Content-MD5": content_md5,
            "Content-Type": "application/xml",
            "x-amz-content-sha256": payload_hash,
            "x-amz-date": amz_date,
            "Authorization": (
                f"AWS4-HMAC-SHA256 Credential={self.access_key_id}/{scope}, "
                f"SignedHeaders={signed_headers_str}, Signature={sig}"
            ),
        }
        try:
            with httpx.Client(timeout=timeout) as client:
                resp = client.put(url, content=cors_xml, headers=req_headers)
            if 200 <= resp.status_code < 300:
                return {"ok": True, "status": resp.status_code, "origins": origins}
            return {
                "ok": False,
                "status": resp.status_code,
                "error": resp.text[:300],
            }
        except Exception as exc:  # noqa: BLE001
            log.warning("R2 put_bucket_cors error: %s", exc)
            return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}


def get_r2_client() -> R2StorageClient:
    return R2StorageClient.from_env()


def get_release_r2_client() -> R2StorageClient:
    return R2StorageClient.from_env_for_releases()


def get_release_public_base_url() -> str:
    raw = (
        os.environ.get("R2_RELEASE_PUBLIC_BASE_URL", "")
        or os.environ.get("R2_PUBLIC_BASE_URL", "")
    ).strip().rstrip("/")
    if raw.startswith("https://"):
        return raw
    return ""
