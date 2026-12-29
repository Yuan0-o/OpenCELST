#!/usr/bin/env python3
"""Zero-dependency Cloudflare R2 (S3-compatible AWS SigV4) client built on httpx + stdlib."""
from __future__ import annotations

import datetime as _dt
import hashlib
import hmac
import logging
import os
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

    def is_configured(self) -> bool:
        return bool(
            self.account_id
            and self.access_key_id
            and self.secret_access_key
            and self.bucket
        )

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

    def _signed_headers(
        self,
        method: str,
        key: str,
        payload: bytes,
        *,
        content_type: str = "",
        now: Optional[_dt.datetime] = None,
    ) -> tuple[str, dict[str, str]]:
        t = now or _dt.datetime.now(_dt.timezone.utc)
        amz_date = t.strftime("%Y%m%dT%H%M%SZ")
        date_stamp = t.strftime("%Y%m%d")
        region = "auto"
        service = "s3"
        payload_hash = _sha256_hex(payload)
        canonical_uri = self._canonical_uri(key)
        headers: dict[str, str] = {
            "host": self._host,
            "x-amz-content-sha256": payload_hash,
            "x-amz-date": amz_date,
        }
        if content_type:
            headers["content-type"] = content_type
        sorted_names = sorted(headers.keys())
        canonical_headers = "".join(f"{k}:{headers[k]}\n" for k in sorted_names)
        signed_headers = ";".join(sorted_names)
        canonical_request = "\n".join(
            [method.upper(), canonical_uri, "", canonical_headers, signed_headers, payload_hash]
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
        url = f"https://{self._host}{canonical_uri}"
        return url, req_headers

    def upload_bytes(
        self,
        key: str,
        data: bytes,
        *,
        content_type: str = "application/zip",
        timeout: float = 30.0,
    ) -> dict[str, Any]:
        if not self.is_configured():
            return {"ok": False, "reason": "not_configured"}
        import httpx  # type: ignore

        url, headers = self._signed_headers("PUT", key, data, content_type=content_type)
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


def get_r2_client() -> R2StorageClient:
    return R2StorageClient.from_env()
