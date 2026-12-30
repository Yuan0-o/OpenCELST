#!/usr/bin/env python3
"""Zero-dependency Cloudflare R2 release mirror & GitHub backfill CLI (pure Python 3 stdlib).

Uploads native OpenCELST installers to Cloudflare R2 under:
  - ``releases/{tag}/{filename}``
  - ``releases/{tag}/manifest.json``
  - ``releases/{channel}/latest.json``

Environment variables (never printed):
  - ``R2_RELEASE_ACCOUNT_ID`` (fallback ``R2_ACCOUNT_ID``)
  - ``R2_RELEASE_ACCESS_KEY_ID`` (fallback ``R2_ACCESS_KEY_ID``)
  - ``R2_RELEASE_SECRET_ACCESS_KEY`` (fallback ``R2_SECRET_ACCESS_KEY``)
  - ``R2_RELEASE_BUCKET`` (fallback ``R2_BUCKET``, default ``opencelst-exercises``)
  - ``R2_RELEASE_PUBLIC_BASE_URL`` (fallback ``R2_PUBLIC_BASE_URL``)
  - Optional: ``GH_TOKEN``, ``CF_API_TOKEN``, ``CF_ZONE_ID``
"""
from __future__ import annotations

import argparse
import datetime as _dt
import hashlib
import hmac
import http.client
import json
import os
import re
import shutil
import ssl
import sys
import tempfile
import time
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any, Callable, Optional
from urllib.parse import quote, urlparse

NATIVE_ASSET_EXT_RE = re.compile(r"\.(?:apk|ipa|exe|msi|dmg|AppImage|appimage)$")
PREVIEW_TAG_RE = re.compile(
    r"(?:^|[-_.])(?:alpha|beta|rc|pre|preview|dev|canary|nightly|media)(?:[-_.\d]|$)",
    re.I,
)
PREVIEW_NAME_RE = re.compile(
    r"(?:\bv?\d+\.\d+\.\d+-(?:alpha|beta|rc|pre|preview|dev)\b|预览版|\bpreview\b)",
    re.I,
)
_BUILD_ID_MARKER_RE = re.compile(r"<!--\s*opencelst-build-id:([RP]\d{12,14})\s*-->")
_BUILD_ID_FALLBACK_RE = re.compile(r"\b([RP]\d{12,14})\b")
_BUILD_ID_PARSE_RE = re.compile(r"^([RP])(\d{12}|\d{14})$")
_BUILD_NUMBER_MARKER_RE = re.compile(r"<!--\s*opencelst-build-number:(\d+)\s*-->")
_SEMVER_EXTRACT_RE = re.compile(r"v?(\d+)\.(\d+)\.(\d+)(?:[-+][A-Za-z0-9.-]+)?")
MUTABLE_TAGS = frozenset({"latest", "preview"})
DEFAULT_MULTIPART_THRESHOLD = 50 * 1024 * 1024
DEFAULT_PART_SIZE = 16 * 1024 * 1024
SHA256_DIGEST_RE = re.compile(r"^sha256:([0-9a-fA-F]{64})$")


class ChannelNotFoundError(RuntimeError):
    """Raised when a GitHub Release channel genuinely has no release with native assets."""


def _parse_iso_ts(raw: str) -> str:
    s = (raw or "").strip()
    if not s:
        return ""
    try:
        dt = _dt.datetime.fromisoformat(s.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=_dt.timezone.utc)
        return dt.astimezone(_dt.timezone.utc).strftime("%Y%m%d%H%M%S")
    except ValueError:
        return ""


def _effective_release_time(rel: dict[str, Any]) -> str:
    best = ""
    best_key = ""
    has_asset_ts = False
    for a in rel.get("assets") or []:
        if not isinstance(a, dict):
            continue
        ts = str(a.get("updated_at") or a.get("created_at") or "").strip()
        key = _parse_iso_ts(ts)
        if key:
            has_asset_ts = True
            if key > best_key:
                best_key = key
                best = ts
    for field in ("published_at", "created_at") if has_asset_ts else ("updated_at", "published_at", "created_at"):
        ts = str(rel.get(field) or "").strip()
        key = _parse_iso_ts(ts)
        if key and key > best_key:
            best_key = key
            best = ts
    return best


def _extract_explicit_build_id(rel: Optional[dict[str, Any]]) -> str:
    if not isinstance(rel, dict):
        return ""
    body = str(rel.get("body") or "")
    if not body:
        return ""
    matches = _BUILD_ID_MARKER_RE.findall(body) or _BUILD_ID_FALLBACK_RE.findall(body)
    best = ""
    best_digits = ""
    for cand in matches:
        m = _BUILD_ID_PARSE_RE.match(cand)
        if not m:
            continue
        digits = m.group(2).ljust(14, "0")
        if digits > best_digits:
            best = cand
            best_digits = digits
    return best


def _extract_build_id_ts(rel: dict[str, Any]) -> str:
    bid = _extract_explicit_build_id(rel)
    m = _BUILD_ID_PARSE_RE.match(bid) if bid else None
    if m:
        return m.group(2).ljust(14, "0")
    return _parse_iso_ts(_effective_release_time(rel))


def _extract_build_number(rel: dict[str, Any]) -> int:
    body = str(rel.get("body") or "")
    if not body:
        return 0
    matches = [int(x) for x in _BUILD_NUMBER_MARKER_RE.findall(body)]
    return max(matches) if matches else 0


def _extract_semver_tuple(rel: dict[str, Any]) -> tuple[int, int, int]:
    body = str(rel.get("body") or "")
    m_ver = re.search(r"<!--\s*opencelst-app-version:([^\s>]+)\s*-->", body)
    if m_ver:
        m = _SEMVER_EXTRACT_RE.search(m_ver.group(1))
        if m:
            return (int(m.group(1)), int(m.group(2)), int(m.group(3)))
    for field in ("name", "tag_name"):
        m = _SEMVER_EXTRACT_RE.search(str(rel.get(field) or ""))
        if m:
            return (int(m.group(1)), int(m.group(2)), int(m.group(3)))
    return (0, 0, 0)


def has_native_asset(rel: Optional[dict[str, Any]]) -> bool:
    if not isinstance(rel, dict):
        return False
    for asset in rel.get("assets") or []:
        if isinstance(asset, dict) and NATIVE_ASSET_EXT_RE.search(str(asset.get("name") or "")):
            return True
    return False


def is_stable_release(rel: Optional[dict[str, Any]]) -> bool:
    if not isinstance(rel, dict):
        return False
    if rel.get("draft") or rel.get("prerelease"):
        return False
    if _extract_explicit_build_id(rel).startswith("P"):
        return False
    tag = str(rel.get("tag_name") or "").strip()
    name = str(rel.get("name") or "").strip()
    if tag and PREVIEW_TAG_RE.search(tag):
        return False
    if name and PREVIEW_NAME_RE.search(name):
        return False
    return True


def is_preview_release(rel: Optional[dict[str, Any]]) -> bool:
    if not isinstance(rel, dict):
        return False
    if rel.get("draft"):
        return False
    if not has_native_asset(rel):
        return False
    explicit_bid = _extract_explicit_build_id(rel)
    if explicit_bid.startswith("R"):
        return False
    tag = str(rel.get("tag_name") or "").strip()
    name = str(rel.get("name") or "").strip()
    return bool(
        explicit_bid.startswith("P")
        or rel.get("prerelease")
        or (tag and PREVIEW_TAG_RE.search(tag))
        or (name and PREVIEW_NAME_RE.search(name))
    )


def _release_sort_key(rel: dict[str, Any]) -> tuple[str, int, tuple[int, int, int], str]:
    return (
        _extract_build_id_ts(rel),
        _extract_build_number(rel),
        _extract_semver_tuple(rel),
        _parse_iso_ts(_effective_release_time(rel)),
    )


def pick_latest_stable_release(releases: list[dict[str, Any]]) -> Optional[dict[str, Any]]:
    stable = [rel for rel in (releases or []) if is_stable_release(rel)]
    if not stable:
        return None
    with_assets = [rel for rel in stable if has_native_asset(rel)]
    pool = with_assets or stable
    return max(pool, key=_release_sort_key)


def pick_latest_preview_release(releases: list[dict[str, Any]]) -> Optional[dict[str, Any]]:
    previews = [rel for rel in (releases or []) if is_preview_release(rel)]
    if not previews:
        return None
    for rel in previews:
        if str(rel.get("tag_name") or "").strip() == "preview":
            return rel
    return max(previews, key=_release_sort_key)


def guess_content_type(filename: str) -> str:
    low = (filename or "").strip().lower()
    if low.endswith(".apk"):
        return "application/vnd.android.package-archive"
    if low.endswith(".exe") or low.endswith(".msi"):
        return "application/x-msdownload"
    if low.endswith(".dmg"):
        return "application/x-apple-diskimage"
    if low.endswith(".ipa"):
        return "application/octet-stream"
    if low.endswith(".appimage"):
        return "application/octet-stream"
    if low.endswith(".zip"):
        return "application/zip"
    if low.endswith(".json"):
        return "application/json; charset=utf-8"
    return "application/octet-stream"


def cache_control_for_tag(tag: str, *, is_manifest: bool = False) -> str:
    if is_manifest:
        return "public, no-cache, max-age=60"
    clean = (tag or "").strip().lower()
    if clean in MUTABLE_TAGS:
        return "public, max-age=300"
    return "public, max-age=31536000, immutable"


def safe_disposition_filename(filename: str) -> str:
    base = Path(filename).name
    cleaned = re.sub(r'["\\\r\n;]', "_", base).strip()
    return cleaned or "download.bin"


def compute_sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        while True:
            chunk = fh.read(1024 * 1024)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def _hmac_sha256(key: bytes, msg: str) -> bytes:
    return hmac.new(key, msg.encode("utf-8"), hashlib.sha256).digest()


def _signing_key(secret_key: str, date_stamp: str, region: str = "auto", service: str = "s3") -> bytes:
    k_date = _hmac_sha256(("AWS4" + secret_key).encode("utf-8"), date_stamp)
    k_region = _hmac_sha256(k_date, region)
    k_service = _hmac_sha256(k_region, service)
    return _hmac_sha256(k_service, "aws4_request")


def _canonical_uri(bucket: str, key: str) -> str:
    parts = [quote(p, safe="-_.~") for p in key.lstrip("/").split("/") if p]
    return f"/{quote(bucket, safe='-_.~')}/" + "/".join(parts)


def _canonical_query(query_params: Optional[dict[str, str]]) -> str:
    if not query_params:
        return ""
    pairs = sorted(
        (quote(str(k), safe="-_.~"), quote(str(v), safe="-_.~"))
        for k, v in query_params.items()
    )
    return "&".join(f"{k}={v}" for k, v in pairs)


def build_signed_request(
    *,
    account_id: str,
    access_key_id: str,
    secret_access_key: str,
    bucket: str,
    method: str,
    key: str,
    payload: bytes,
    content_type: str = "",
    content_disposition: str = "",
    cache_control: str = "",
    query_params: Optional[dict[str, str]] = None,
    now: Optional[_dt.datetime] = None,
) -> tuple[str, dict[str, str]]:
    host = f"{account_id}.r2.cloudflarestorage.com"
    t = now or _dt.datetime.now(_dt.timezone.utc)
    amz_date = t.strftime("%Y%m%dT%H%M%SZ")
    date_stamp = t.strftime("%Y%m%d")
    payload_hash = hashlib.sha256(payload).hexdigest()
    uri = _canonical_uri(bucket, key)
    qs = _canonical_query(query_params)
    headers: dict[str, str] = {
        "host": host,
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
        [method.upper(), uri, qs, canonical_headers, signed_headers, payload_hash]
    )
    scope = f"{date_stamp}/auto/s3/aws4_request"
    string_to_sign = "\n".join(
        ["AWS4-HMAC-SHA256", amz_date, scope, hashlib.sha256(canonical_request.encode("utf-8")).hexdigest()]
    )
    sk = _signing_key(secret_access_key, date_stamp)
    sig = hmac.new(sk, string_to_sign.encode("utf-8"), hashlib.sha256).hexdigest()
    auth = (
        f"AWS4-HMAC-SHA256 Credential={access_key_id}/{scope}, "
        f"SignedHeaders={signed_headers}, Signature={sig}"
    )
    req_headers: dict[str, str] = {
        "Host": host,
        "x-amz-content-sha256": payload_hash,
        "x-amz-date": amz_date,
        "Authorization": auth,
    }
    if content_type:
        req_headers["Content-Type"] = content_type
    if content_disposition:
        req_headers["Content-Disposition"] = content_disposition
    if cache_control:
        req_headers["Cache-Control"] = cache_control
    url = f"https://{host}{uri}"
    if qs:
        url = f"{url}?{qs}"
    return url, req_headers


def _default_http_request(
    method: str,
    url: str,
    *,
    body: bytes = b"",
    headers: Optional[dict[str, str]] = None,
    timeout: float = 180.0,
) -> tuple[int, dict[str, str], bytes]:
    parsed = urlparse(url)
    host = parsed.hostname or ""
    port = parsed.port or (443 if parsed.scheme == "https" else 80)
    path = parsed.path or "/"
    if parsed.query:
        path = f"{path}?{parsed.query}"
    ctx = ssl.create_default_context() if parsed.scheme == "https" else None
    conn: http.client.HTTPConnection
    if parsed.scheme == "https":
        conn = http.client.HTTPSConnection(host, port=port, timeout=timeout, context=ctx)
    else:
        conn = http.client.HTTPConnection(host, port=port, timeout=timeout)
    try:
        req_headers = dict(headers or {})
        if body:
            req_headers["Content-Length"] = str(len(body))
        elif method.upper() in ("PUT", "POST"):
            req_headers["Content-Length"] = "0"
        conn.request(method.upper(), path, body=body if body else None, headers=req_headers)
        resp = conn.getresponse()
        data = b"" if method.upper() == "HEAD" else resp.read()
        resp_headers = {k.lower(): v for k, v in resp.getheaders()}
        return resp.status, resp_headers, data
    finally:
        conn.close()


class StdlibR2MirrorClient:
    def __init__(
        self,
        *,
        account_id: str,
        access_key_id: str,
        secret_access_key: str,
        bucket: str,
        public_base_url: str = "",
        requester: Callable[..., tuple[int, dict[str, str], bytes]] = _default_http_request,
        sleep_fn: Callable[[float], None] = time.sleep,
    ) -> None:
        self.account_id = account_id.strip()
        self.access_key_id = access_key_id.strip()
        self.secret_access_key = secret_access_key.strip()
        self.bucket = bucket.strip()
        self.public_base_url = public_base_url.strip().rstrip("/")
        self._request = requester
        self._sleep = sleep_fn

    @classmethod
    def from_env(cls, env: Optional[dict[str, str]] = None) -> "StdlibR2MirrorClient":
        src = os.environ if env is None else env
        return cls(
            account_id=(src.get("R2_RELEASE_ACCOUNT_ID") or src.get("R2_ACCOUNT_ID") or ""),
            access_key_id=(src.get("R2_RELEASE_ACCESS_KEY_ID") or src.get("R2_ACCESS_KEY_ID") or ""),
            secret_access_key=(src.get("R2_RELEASE_SECRET_ACCESS_KEY") or src.get("R2_SECRET_ACCESS_KEY") or ""),
            bucket=(src.get("R2_RELEASE_BUCKET") or src.get("R2_BUCKET") or "opencelst-exercises"),
            public_base_url=(src.get("R2_RELEASE_PUBLIC_BASE_URL") or src.get("R2_PUBLIC_BASE_URL") or ""),
        )

    def is_configured(self) -> bool:
        return bool(
            self.account_id
            and self.access_key_id
            and self.secret_access_key
            and self.bucket
        )

    def public_url_for(self, key: str) -> str:
        if not self.public_base_url:
            return ""
        clean = "/".join(quote(p, safe="-_.~") for p in key.lstrip("/").split("/") if p)
        return f"{self.public_base_url}/{clean}"

    def upload_bytes(
        self,
        key: str,
        data: bytes,
        *,
        content_type: str = "application/octet-stream",
        content_disposition: str = "",
        cache_control: str = "",
        timeout: float = 180.0,
    ) -> dict[str, Any]:
        last_err = ""
        for attempt in range(3):
            url, headers = build_signed_request(
                account_id=self.account_id,
                access_key_id=self.access_key_id,
                secret_access_key=self.secret_access_key,
                bucket=self.bucket,
                method="PUT",
                key=key,
                payload=data,
                content_type=content_type,
                content_disposition=content_disposition,
                cache_control=cache_control,
            )
            try:
                st, _rh, body = self._request("PUT", url, body=data, headers=headers, timeout=timeout)
                if 200 <= st < 300:
                    return {"ok": True, "key": key.lstrip("/"), "public_url": self.public_url_for(key)}
                last_err = f"HTTP {st}: {body[:200].decode('utf-8', errors='replace')}"
            except Exception as exc:  # noqa: BLE001
                last_err = f"{type(exc).__name__}: {exc}"
            if attempt < 2:
                self._sleep(1.5 * (attempt + 1))
        raise RuntimeError(f"R2 PUT failed for {key}: {last_err}")

    def upload_file(
        self,
        key: str,
        file_path: Path,
        *,
        content_type: str = "",
        content_disposition: str = "",
        cache_control: str = "",
        part_size: Optional[int] = None,
        multipart_threshold: Optional[int] = None,
        timeout: float = 300.0,
    ) -> dict[str, Any]:
        fp = Path(file_path)
        size = fp.stat().st_size
        ct = content_type or guess_content_type(fp.name)
        eff_threshold = DEFAULT_MULTIPART_THRESHOLD if multipart_threshold is None else multipart_threshold
        eff_part_size = DEFAULT_PART_SIZE if part_size is None else part_size
        if size <= eff_threshold:
            return self.upload_bytes(
                key,
                fp.read_bytes(),
                content_type=ct,
                content_disposition=content_disposition,
                cache_control=cache_control,
                timeout=timeout,
            )

        init_url, init_headers = build_signed_request(
            account_id=self.account_id,
            access_key_id=self.access_key_id,
            secret_access_key=self.secret_access_key,
            bucket=self.bucket,
            method="POST",
            key=key,
            payload=b"",
            content_type=ct,
            content_disposition=content_disposition,
            cache_control=cache_control,
            query_params={"uploads": ""},
        )
        st, _rh, body = self._request("POST", init_url, body=b"", headers=init_headers, timeout=60.0)
        if not (200 <= st < 300):
            raise RuntimeError(f"R2 multipart init failed for {key}: HTTP {st}")
        upload_id = ""
        root = ET.fromstring(body.decode("utf-8", errors="replace"))
        for elem in root.iter():
            if elem.tag.endswith("UploadId") and elem.text:
                upload_id = elem.text.strip()
                break
        if not upload_id:
            raise RuntimeError(f"R2 multipart init missing UploadId for {key}")

        parts: list[tuple[int, str]] = []
        try:
            part_num = 1
            with fp.open("rb") as fh:
                while True:
                    chunk = fh.read(eff_part_size)
                    if not chunk:
                        break
                    etag = ""
                    last_err = ""
                    for attempt in range(3):
                        p_url, p_headers = build_signed_request(
                            account_id=self.account_id,
                            access_key_id=self.access_key_id,
                            secret_access_key=self.secret_access_key,
                            bucket=self.bucket,
                            method="PUT",
                            key=key,
                            payload=chunk,
                            query_params={"partNumber": str(part_num), "uploadId": upload_id},
                        )
                        try:
                            p_st, p_rh, _p_body = self._request("PUT", p_url, body=chunk, headers=p_headers, timeout=timeout)
                            if 200 <= p_st < 300:
                                etag = (p_rh.get("etag") or "").strip('"')
                                if etag:
                                    break
                                last_err = "missing ETag"
                            else:
                                last_err = f"HTTP {p_st}"
                        except Exception as exc:  # noqa: BLE001
                            last_err = f"{type(exc).__name__}: {exc}"
                        if attempt < 2:
                            self._sleep(1.5 * (attempt + 1))
                    if not etag:
                        raise RuntimeError(f"part {part_num} failed: {last_err}")
                    parts.append((part_num, etag))
                    part_num += 1

            parts_xml = "".join(
                f'<Part><PartNumber>{num}</PartNumber><ETag>"{et}"</ETag></Part>'
                for num, et in parts
            )
            complete_body = f"<CompleteMultipartUpload>{parts_xml}</CompleteMultipartUpload>".encode("utf-8")
            c_url, c_headers = build_signed_request(
                account_id=self.account_id,
                access_key_id=self.access_key_id,
                secret_access_key=self.secret_access_key,
                bucket=self.bucket,
                method="POST",
                key=key,
                payload=complete_body,
                content_type="application/xml",
                query_params={"uploadId": upload_id},
            )
            c_st, _c_rh, c_body = self._request("POST", c_url, body=complete_body, headers=c_headers, timeout=60.0)
            if not (200 <= c_st < 300):
                raise RuntimeError(
                    f"multipart complete failed: HTTP {c_st}: {c_body[:200].decode('utf-8', errors='replace')}"
                )
            return {
                "ok": True,
                "key": key.lstrip("/"),
                "public_url": self.public_url_for(key),
                "multipart": True,
                "parts": len(parts),
            }
        except Exception:
            try:
                a_url, a_headers = build_signed_request(
                    account_id=self.account_id,
                    access_key_id=self.access_key_id,
                    secret_access_key=self.secret_access_key,
                    bucket=self.bucket,
                    method="DELETE",
                    key=key,
                    payload=b"",
                    query_params={"uploadId": upload_id},
                )
                self._request("DELETE", a_url, body=b"", headers=a_headers, timeout=20.0)
            except Exception:  # noqa: BLE001
                pass
            raise

    def head_object(self, key: str, *, timeout: float = 20.0) -> Optional[dict[str, Any]]:
        url, headers = build_signed_request(
            account_id=self.account_id,
            access_key_id=self.access_key_id,
            secret_access_key=self.secret_access_key,
            bucket=self.bucket,
            method="HEAD",
            key=key,
            payload=b"",
        )
        st, rh, _body = self._request("HEAD", url, body=b"", headers=headers, timeout=timeout)
        if st == 404:
            return None
        if not (200 <= st < 300):
            raise RuntimeError(f"R2 HEAD failed for {key}: HTTP {st}")
        raw_len = rh.get("content-length") or "0"
        size = int(raw_len) if raw_len.isdigit() else 0
        etag = (rh.get("etag") or "").strip('"')
        return {"exists": True, "size": size, "etag": etag}

    def get_bytes(self, key: str, *, timeout: float = 30.0) -> Optional[bytes]:
        url, headers = build_signed_request(
            account_id=self.account_id,
            access_key_id=self.access_key_id,
            secret_access_key=self.secret_access_key,
            bucket=self.bucket,
            method="GET",
            key=key,
            payload=b"",
        )
        st, _rh, body = self._request("GET", url, body=b"", headers=headers, timeout=timeout)
        if st == 404:
            return None
        if not (200 <= st < 300):
            raise RuntimeError(f"R2 GET failed for {key}: HTTP {st}")
        return body

    def list_objects(self, prefix: str = "", *, timeout: float = 60.0) -> list[str]:
        keys: list[str] = []
        token = ""
        for _ in range(100):
            q: dict[str, str] = {"list-type": "2"}
            if prefix:
                q["prefix"] = prefix
            if token:
                q["continuation-token"] = token
            url, headers = build_signed_request(
                account_id=self.account_id,
                access_key_id=self.access_key_id,
                secret_access_key=self.secret_access_key,
                bucket=self.bucket,
                method="GET",
                key="",
                payload=b"",
                query_params=q,
            )
            st, _rh, body = self._request("GET", url, body=b"", headers=headers, timeout=timeout)
            if not (200 <= st < 300):
                raise RuntimeError(f"R2 ListObjectsV2 failed for prefix '{prefix}': HTTP {st}")
            root = ET.fromstring(body)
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
        return keys

    def delete_object(self, key: str, *, timeout: float = 30.0) -> bool:
        url, headers = build_signed_request(
            account_id=self.account_id,
            access_key_id=self.access_key_id,
            secret_access_key=self.secret_access_key,
            bucket=self.bucket,
            method="DELETE",
            key=key,
            payload=b"",
        )
        st, _rh, _body = self._request("DELETE", url, body=b"", headers=headers, timeout=timeout)
        if st in (200, 204, 404):
            return True
        raise RuntimeError(f"R2 DELETE failed for {key}: HTTP {st}")


def prune_release_mirror(
    client: StdlibR2MirrorClient,
    *,
    current_tag: str,
    current_channel: str,
    uploaded_names: list[str],
    keep_tags: Optional[list[str]] = None,
    allow_prune_missing_other: bool = False,
    purge_cf: bool = False,
    cf_api_token: str = "",
    cf_zone_id: str = "",
) -> list[str]:
    """Delete stale assets under releases/{current_tag}/ and old tags beyond active channels."""
    deleted: list[str] = []
    clean_tag = current_tag.strip()
    keep_files = set(uploaded_names) | {"manifest.json"}
    if clean_tag in ("stable", "preview"):
        keep_files.add("latest.json")
    tag_prefix = f"releases/{clean_tag}/"
    for obj_key in client.list_objects(tag_prefix):
        if not obj_key.startswith("releases/"):
            continue
        rel = obj_key[len(tag_prefix):]
        if rel and "/" not in rel and rel not in keep_files:
            client.delete_object(obj_key)
            deleted.append(obj_key)
            print(f"[r2 pruned asset] {obj_key}")

    resolved_keep = {clean_tag}
    explicit_keep = {t.strip() for t in (keep_tags or []) if t and t.strip()}
    resolved_keep.update(explicit_keep)
    other_channel = "preview" if current_channel == "stable" else "stable"
    other_tag_known = bool(explicit_keep - {clean_tag})
    if not allow_prune_missing_other and not other_tag_known:
        try:
            raw_other = client.get_bytes(f"releases/{other_channel}/latest.json")
            if raw_other:
                meta = json.loads(raw_other.decode("utf-8"))
                ot = str(meta.get("tag_name") or "").strip() if isinstance(meta, dict) else ""
                if ot:
                    resolved_keep.add(ot)
                    other_tag_known = True
        except Exception as exc:  # noqa: BLE001
            print(f"[r2 prune warn] could not read releases/{other_channel}/latest.json: {exc}")

    if other_tag_known or allow_prune_missing_other:
        allowed_roots = set(resolved_keep) | {current_channel}
        if not allow_prune_missing_other:
            allowed_roots.add(other_channel)
        for obj_key in client.list_objects("releases/"):
            if not obj_key.startswith("releases/"):
                continue
            parts = obj_key.split("/")
            if len(parts) < 3 or parts[0] != "releases":
                continue
            seg = parts[1]
            if seg and seg not in allowed_roots:
                client.delete_object(obj_key)
                deleted.append(obj_key)
                print(f"[r2 pruned old tag] {obj_key}")

    if deleted and purge_cf and cf_api_token and cf_zone_id and client.public_base_url:
        purge_urls = [client.public_url_for(k) for k in deleted]
        ok = purge_cloudflare_urls(
            purge_urls,
            cf_api_token=cf_api_token,
            cf_zone_id=cf_zone_id,
            requester=client._request,
        )
        print(f"[cf purge pruned] ok={ok} count={len(purge_urls)}")
    return deleted


def build_manifest(
    *,
    channel: str,
    tag_name: str,
    release_name: str,
    version: str,
    build_number: int,
    build_id: str,
    published_at: str,
    html_url: str,
    mirror_base_url: str,
    assets: list[dict[str, Any]],
) -> dict[str, Any]:
    return {
        "schema": 1,
        "channel": channel,
        "tag_name": tag_name,
        "name": release_name,
        "version": version,
        "build_number": build_number,
        "build_id": build_id,
        "published_at": published_at,
        "released_at": published_at,
        "html_url": html_url,
        "mirror_base_url": mirror_base_url.rstrip("/"),
        "assets": assets,
    }


def verify_public_asset(
    url: str,
    expected_size: int,
    *,
    requester: Callable[..., tuple[int, dict[str, str], bytes]] = _default_http_request,
) -> None:
    last_err = ""
    for attempt in range(3):
        try:
            st, rh, _body = requester(
                "HEAD",
                url,
                headers={"User-Agent": "OpenCELST-R2-Mirror-Verify/1.0"},
                timeout=20.0,
            )
            if st == 200:
                raw_len = rh.get("content-length") or "0"
                actual = int(raw_len) if raw_len.isdigit() else 0
                if expected_size > 0 and actual != expected_size:
                    last_err = f"content-length mismatch: actual={actual}, expected={expected_size}"
                else:
                    return
            else:
                last_err = f"HTTP {st}"
        except Exception as exc:  # noqa: BLE001
            last_err = f"{type(exc).__name__}: {exc}"
        if attempt < 2:
            time.sleep(2.0 * (attempt + 1))
    raise RuntimeError(f"Public mirror verification failed for {url}: {last_err}")


def purge_cloudflare_urls(
    urls: list[str],
    *,
    cf_api_token: str,
    cf_zone_id: str,
    requester: Callable[..., tuple[int, dict[str, str], bytes]] = _default_http_request,
) -> bool:
    clean_urls = [u for u in urls if u.startswith("https://")]
    if not clean_urls or not cf_api_token or not cf_zone_id:
        return False
    for i in range(0, len(clean_urls), 30):
        batch = clean_urls[i : i + 30]
        body = json.dumps({"files": batch}).encode("utf-8")
        url = f"https://api.cloudflare.com/client/v4/zones/{cf_zone_id}/purge_cache"
        st, _rh, resp = requester(
            "POST",
            url,
            body=body,
            headers={
                "Authorization": f"Bearer {cf_api_token}",
                "Content-Type": "application/json",
            },
            timeout=20.0,
        )
        if st != 200:
            sys.stderr.write(f"WARN: Cloudflare purge returned HTTP {st}\n")
            return False
        parsed = json.loads(resp.decode("utf-8", errors="replace"))
        if not parsed.get("success"):
            sys.stderr.write("WARN: Cloudflare purge returned success=false\n")
            return False
    return True


def _fetch_github_release(repo: str, tag: str, token: str = "") -> dict[str, Any]:
    headers = {
        "Accept": "application/vnd.github+json",
        "User-Agent": "OpenCELST-R2-Mirror/1.0",
        "X-GitHub-Api-Version": "2022-11-28",
    }
    if token:
        headers["Authorization"] = f"Bearer {token}"
    api_path = "releases/latest" if tag == "latest" else f"releases/tags/{quote(tag, safe='-_.~')}"
    req = urllib.request.Request(f"https://api.github.com/repos/{repo}/{api_path}", headers=headers)
    with urllib.request.urlopen(req, timeout=30) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _fetch_github_releases_list(repo: str, token: str = "") -> list[dict[str, Any]]:
    headers = {
        "Accept": "application/vnd.github+json",
        "User-Agent": "OpenCELST-R2-Mirror/1.0",
        "X-GitHub-Api-Version": "2022-11-28",
    }
    if token:
        headers["Authorization"] = f"Bearer {token}"
    req = urllib.request.Request(
        f"https://api.github.com/repos/{repo}/releases?per_page=30",
        headers=headers,
    )
    with urllib.request.urlopen(req, timeout=30) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    return [item for item in data if isinstance(item, dict)] if isinstance(data, list) else []


def fetch_latest_channel_release(repo: str, channel: str, token: str = "") -> dict[str, Any]:
    norm = (channel or "").strip().lower()
    if norm == "preview":
        try:
            cand = _fetch_github_release(repo, "preview", token=token)
            if is_preview_release(cand) and has_native_asset(cand):
                return cand
        except Exception:  # noqa: BLE001
            pass
        picked = pick_latest_preview_release(_fetch_github_releases_list(repo, token=token))
        if picked is not None:
            return picked
        raise ChannelNotFoundError(f"No preview release with native assets found for {repo}")

    try:
        cand = _fetch_github_release(repo, "latest", token=token)
        if is_stable_release(cand) and has_native_asset(cand):
            return cand
    except Exception:  # noqa: BLE001
        pass
    picked = pick_latest_stable_release(_fetch_github_releases_list(repo, token=token))
    if picked is not None:
        return picked
    raise ChannelNotFoundError(f"No stable release with native assets found for {repo}")


def _download_url_to_file(url: str, dest: Path, token: str = "") -> None:
    headers = {"User-Agent": "OpenCELST-R2-Mirror/1.0"}
    if token and "api.github.com" in url:
        headers["Authorization"] = f"Bearer {token}"
    req = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(req, timeout=300) as resp, dest.open("wb") as fh:
        while True:
            chunk = resp.read(1024 * 1024)
            if not chunk:
                break
            fh.write(chunk)


def mirror_directory(
    *,
    client: StdlibR2MirrorClient,
    artifact_dir: Path,
    tag: str,
    channel: str,
    repo: str,
    release_name: str = "",
    version: str = "",
    build_number: int = 0,
    build_id: str = "",
    published_at: str = "",
    html_url: str = "",
    verify_public: bool = True,
    purge_cf: bool = False,
    cf_api_token: str = "",
    cf_zone_id: str = "",
    asset_overrides: Optional[dict[str, dict[str, Any]]] = None,
    prune_stale: bool = False,
    keep_tags: Optional[list[str]] = None,
    skip_unchanged_assets: bool = True,
) -> dict[str, Any]:
    files = sorted(
        p for p in Path(artifact_dir).iterdir() if p.is_file() and NATIVE_ASSET_EXT_RE.search(p.name)
    )
    if not files:
        raise RuntimeError(f"No native installer files found in {artifact_dir}")

    existing_manifest_assets: dict[str, dict[str, Any]] = {}
    if skip_unchanged_assets:
        try:
            raw_m = client.get_bytes(f"releases/{tag}/manifest.json")
            if raw_m:
                parsed_m = json.loads(raw_m.decode("utf-8"))
                if isinstance(parsed_m, dict) and isinstance(parsed_m.get("assets"), list):
                    for item in parsed_m["assets"]:
                        if isinstance(item, dict) and item.get("name"):
                            existing_manifest_assets[str(item["name"]).strip()] = item
        except Exception:  # noqa: BLE001
            pass

    ts = published_at or _dt.datetime.now(_dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    rel_html_url = html_url or f"https://github.com/{repo}/releases/tag/{quote(tag, safe='-_.~')}"
    manifest_assets: list[dict[str, Any]] = []
    purge_urls: list[str] = []

    for fp in files:
        r2_key = f"releases/{tag}/{fp.name}"
        sha = compute_sha256_file(fp)
        digest_str = f"sha256:{sha}"
        size = fp.stat().st_size
        ct = guess_content_type(fp.name)
        disp = f'attachment; filename="{safe_disposition_filename(fp.name)}"'
        cc = cache_control_for_tag(tag, is_manifest=False)

        override = (asset_overrides or {}).get(fp.name) or {}
        gh_url = str(override.get("github_url") or "") or (
            f"https://github.com/{repo}/releases/download/{quote(tag, safe='-_.~')}/{quote(fp.name, safe='-_.~')}"
        )
        updated_at = str(override.get("updated_at") or "") or ts

        prev_asset = existing_manifest_assets.get(fp.name)
        asset_unchanged = False
        if skip_unchanged_assets and prev_asset is not None:
            if (
                int(prev_asset.get("size") or 0) == size
                and str(prev_asset.get("digest") or "").strip().lower() == digest_str.lower()
            ):
                try:
                    head = client.head_object(r2_key)
                    if head and int(head.get("size") or 0) == size:
                        asset_unchanged = True
                except Exception:  # noqa: BLE001
                    asset_unchanged = False

        if asset_unchanged:
            mirror_url = str(prev_asset.get("mirror_url") or "") or client.public_url_for(r2_key)
            print(f"[r2 skip asset] {fp.name} ({size} bytes) already up-to-date -> {r2_key}")
        else:
            up = client.upload_file(
                r2_key,
                fp,
                content_type=ct,
                content_disposition=disp,
                cache_control=cc,
            )
            mirror_url = up.get("public_url") or client.public_url_for(r2_key)
            print(f"[r2 OK] {fp.name} ({size} bytes) -> {r2_key}")
            if verify_public and mirror_url:
                verify_public_asset(mirror_url, size, requester=client._request)
                print(f"[r2 verify OK] {mirror_url}")
            if mirror_url and tag.lower() in MUTABLE_TAGS:
                purge_urls.append(mirror_url)

        manifest_assets.append(
            {
                "name": fp.name,
                "size": size,
                "digest": digest_str,
                "updated_at": updated_at,
                "r2_key": r2_key,
                "mirror_url": mirror_url,
                "github_url": gh_url,
            }
        )

    manifest = build_manifest(
        channel=channel,
        tag_name=tag,
        release_name=release_name or f"OpenCELST {version or tag}",
        version=version,
        build_number=build_number,
        build_id=build_id,
        published_at=ts,
        html_url=rel_html_url,
        mirror_base_url=client.public_base_url,
        assets=manifest_assets,
    )
    manifest_bytes = json.dumps(manifest, ensure_ascii=False, indent=2).encode("utf-8")
    manifest_cc = cache_control_for_tag(tag, is_manifest=True)

    for m_key in (f"releases/{tag}/manifest.json", f"releases/{channel}/latest.json"):
        up_m = client.upload_bytes(
            m_key,
            manifest_bytes,
            content_type="application/json; charset=utf-8",
            cache_control=manifest_cc,
        )
        m_url = up_m.get("public_url") or client.public_url_for(m_key)
        print(f"[r2 manifest OK] {m_key}")
        if m_url:
            purge_urls.append(m_url)

    if purge_cf and cf_api_token and cf_zone_id and purge_urls:
        ok = purge_cloudflare_urls(purge_urls, cf_api_token=cf_api_token, cf_zone_id=cf_zone_id, requester=client._request)
        print(f"[cf purge] ok={ok} count={len(purge_urls)}")

    if prune_stale:
        prune_release_mirror(
            client,
            current_tag=tag,
            current_channel=channel,
            uploaded_names=[fp.name for fp in files],
            keep_tags=keep_tags,
            purge_cf=purge_cf,
            cf_api_token=cf_api_token,
            cf_zone_id=cf_zone_id,
        )

    return manifest


def _is_remote_manifest_up_to_date(
    client: StdlibR2MirrorClient,
    *,
    channel: str,
    target_tag: str,
    gh_assets: list[dict[str, Any]],
) -> Optional[dict[str, Any]]:
    try:
        raw_latest = client.get_bytes(f"releases/{channel}/latest.json")
        raw_tag_m = client.get_bytes(f"releases/{target_tag}/manifest.json")
        if not raw_latest or not raw_tag_m:
            return None
        latest_m = json.loads(raw_latest.decode("utf-8"))
        tag_m = json.loads(raw_tag_m.decode("utf-8"))
        if not isinstance(latest_m, dict) or not isinstance(tag_m, dict):
            return None
        if str(latest_m.get("tag_name") or "").strip() != target_tag:
            return None
        remote_assets = tag_m.get("assets")
        if not isinstance(remote_assets, list):
            return None
        remote_map: dict[str, dict[str, Any]] = {}
        for item in remote_assets:
            if isinstance(item, dict) and item.get("name"):
                remote_map[str(item["name"]).strip()] = item
        expected_names = {str(a.get("name") or "").strip() for a in gh_assets}
        if set(remote_map.keys()) != expected_names:
            return None
        for a in gh_assets:
            name = str(a.get("name") or "").strip()
            exp_size = int(a.get("size") or 0)
            exp_digest = str(a.get("digest") or "").strip().lower()
            rem = remote_map.get(name) or {}
            rem_size = int(rem.get("size") or 0)
            rem_digest = str(rem.get("digest") or "").strip().lower()
            if exp_size > 0 and rem_size != exp_size:
                return None
            if not exp_digest or not rem_digest or rem_digest != exp_digest:
                return None
            head = client.head_object(f"releases/{target_tag}/{name}")
            if not head or (exp_size > 0 and int(head.get("size") or 0) != exp_size):
                return None
        return tag_m
    except Exception:  # noqa: BLE001
        return None


def sync_github_release(
    *,
    client: StdlibR2MirrorClient,
    repo: str,
    channel: str,
    tag: str = "",
    gh_token: str = "",
    release_name: str = "",
    version: str = "",
    build_number: int = 0,
    build_id: str = "",
    published_at: str = "",
    html_url: str = "",
    verify_public: bool = True,
    purge_cf: bool = False,
    cf_api_token: str = "",
    cf_zone_id: str = "",
    prune_stale: bool = False,
    keep_tags: Optional[list[str]] = None,
    skip_unchanged: bool = True,
    local_cache_dir: Optional[Path] = None,
) -> dict[str, Any]:
    if tag.strip():
        rel = _fetch_github_release(repo, tag.strip(), token=gh_token)
    else:
        rel = fetch_latest_channel_release(repo, channel, token=gh_token)
    meta = _extract_release_meta_from_github(rel)
    target_tag = tag.strip() or meta["tag_name"]
    if not target_tag:
        raise RuntimeError(f"Could not determine release tag for channel '{channel}'")
    assets = [
        a for a in (rel.get("assets") or [])
        if isinstance(a, dict) and NATIVE_ASSET_EXT_RE.search(str(a.get("name") or ""))
    ]
    if not assets:
        raise RuntimeError(f"No native installer assets found on GitHub Release '{target_tag}'.")

    asset_names = [str(a.get("name") or "").strip() for a in assets if str(a.get("name") or "").strip()]
    if skip_unchanged:
        existing_manifest = _is_remote_manifest_up_to_date(
            client,
            channel=channel,
            target_tag=target_tag,
            gh_assets=assets,
        )
        if existing_manifest is not None:
            print(f"[r2 skip] channel={channel} tag={target_tag} already up-to-date ({len(asset_names)} assets)")
            if prune_stale:
                prune_release_mirror(
                    client,
                    current_tag=target_tag,
                    current_channel=channel,
                    uploaded_names=asset_names,
                    keep_tags=keep_tags,
                    purge_cf=purge_cf,
                    cf_api_token=cf_api_token,
                    cf_zone_id=cf_zone_id,
                )
            return existing_manifest

    with tempfile.TemporaryDirectory(prefix="opencelst-r2-sync-") as td:
        tmp_dir = Path(td)
        overrides: dict[str, dict[str, Any]] = {}
        for a in assets:
            name = str(a.get("name") or "").strip()
            url = str(a.get("browser_download_url") or "").strip()
            if not name or not url.startswith("https://"):
                continue
            dest = tmp_dir / name
            raw_digest = str(a.get("digest") or "").strip()
            dm = SHA256_DIGEST_RE.match(raw_digest)
            expected_sha = dm.group(1).lower() if dm else ""
            expected_size = int(a.get("size") or 0)
            reused_local = False
            if local_cache_dir is not None:
                cached = Path(local_cache_dir) / target_tag / name
                if cached.is_file() and (expected_size <= 0 or cached.stat().st_size == expected_size):
                    if not expected_sha or compute_sha256_file(cached).lower() == expected_sha:
                        shutil.copy2(str(cached), str(dest))
                        reused_local = True
                        print(f"[local cache hit] {target_tag}/{name} (skipped GitHub download)")
            if not reused_local:
                print(f"[github download] {name} ...")
                _download_url_to_file(url, dest, token=gh_token)
                if expected_sha:
                    actual_sha = compute_sha256_file(dest)
                    if actual_sha != expected_sha:
                        raise RuntimeError(
                            f"SHA-256 mismatch for {name}: actual={actual_sha}, expected={expected_sha}"
                        )
            overrides[name] = {
                "github_url": url,
                "updated_at": str(a.get("updated_at") or a.get("created_at") or ""),
            }
        return mirror_directory(
            client=client,
            artifact_dir=tmp_dir,
            tag=target_tag,
            channel=channel,
            repo=repo,
            release_name=release_name or meta["name"],
            version=version or meta["version"],
            build_number=build_number or meta["build_number"],
            build_id=build_id or meta["build_id"],
            published_at=published_at or meta["published_at"],
            html_url=html_url or meta["html_url"],
            verify_public=verify_public,
            purge_cf=purge_cf,
            cf_api_token=cf_api_token,
            cf_zone_id=cf_zone_id,
            asset_overrides=overrides,
            prune_stale=prune_stale,
            keep_tags=keep_tags,
        )


def _extract_release_meta_from_github(rel: dict[str, Any]) -> dict[str, Any]:
    body = str(rel.get("body") or "")
    m_ver = re.search(r"<!--\s*opencelst-app-version:([^\s>]+)\s*-->", body)
    version = m_ver.group(1).strip() if m_ver else ""
    if not version:
        for field in ("name", "tag_name"):
            m = re.search(r"v?(\d+\.\d+\.\d+(?:[-+][A-Za-z0-9.-]+)?)", str(rel.get(field) or ""))
            if m:
                version = m.group(1)
                break
    m_bn = re.search(r"<!--\s*opencelst-build-number:(\d+)\s*-->", body)
    build_number = int(m_bn.group(1)) if m_bn else 0
    m_bid = re.search(r"<!--\s*opencelst-build-id:([PR]\d{12,14})\s*-->", body)
    build_id = m_bid.group(1) if m_bid else ""
    ts = str(rel.get("published_at") or rel.get("updated_at") or rel.get("created_at") or "")
    for a in rel.get("assets") or []:
        if isinstance(a, dict):
            a_ts = str(a.get("updated_at") or a.get("created_at") or "")
            if a_ts and a_ts > ts:
                ts = a_ts
    return {
        "tag_name": str(rel.get("tag_name") or ""),
        "name": str(rel.get("name") or ""),
        "version": version,
        "build_number": build_number,
        "build_id": build_id,
        "published_at": ts,
        "html_url": str(rel.get("html_url") or ""),
    }


def _write_step_summary(msg: str) -> None:
    summary_path = os.environ.get("GITHUB_STEP_SUMMARY", "").strip()
    if not summary_path:
        return
    try:
        with open(summary_path, "a", encoding="utf-8") as fh:
            fh.write(msg.rstrip("\n") + "\n")
    except OSError:
        pass


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Mirror OpenCELST native installers to Cloudflare R2")
    src_group = parser.add_mutually_exclusive_group(required=True)
    src_group.add_argument("--dir", help="Local directory containing release installer files")
    src_group.add_argument("--sync-github-tag", help="Backfill from a GitHub Release tag (e.g. latest, preview, v1.0.0)")
    src_group.add_argument("--sync-latest-stable", action="store_true", help="Auto-fetch latest official stable release from GitHub into R2")
    src_group.add_argument("--sync-latest-both", action="store_true", help="Auto-fetch both latest official stable and latest preview releases, then prune all old versions")
    parser.add_argument("--tag", default="", help="Target release tag under releases/{tag}/ (required with --dir)")
    parser.add_argument("--channel", choices=("stable", "preview"), default="stable")
    parser.add_argument("--repo", default="Yuan0-o/OpenCELST")
    parser.add_argument("--release-name", default="")
    parser.add_argument("--version", default="")
    parser.add_argument("--build-number", type=int, default=0)
    parser.add_argument("--build-id", default="")
    parser.add_argument("--published-at", default="")
    parser.add_argument("--html-url", default="")
    parser.add_argument("--optional", action="store_true", help="Exit 0 with notice if R2 credentials are absent")
    parser.add_argument("--verify-public", action="store_true", help="HEAD-verify public URLs and Content-Length")
    parser.add_argument("--no-verify-public", action="store_true", help="Disable public URL verification")
    parser.add_argument("--purge-cf", action="store_true", help="Purge Cloudflare cache for updated manifest/mutable URLs")
    parser.add_argument("--prune-stale", action="store_true", help="Delete stale assets and old release tags beyond latest stable + preview")
    parser.add_argument("--keep-tag", action="append", default=[], help="Additional release tag to retain during --prune-stale")
    parser.add_argument("--also-sync-other-channel", action="store_true", help="After syncing the primary channel, auto-sync the other channel (skipping unchanged) before pruning")
    parser.add_argument("--force", action="store_true", help="Force re-download/re-upload even when remote manifest and sizes match")
    parser.add_argument("--local-cache-dir", default="", help="Optional local releases directory (<dir>/<tag>/<file>) to reuse verified installers without re-downloading")
    args = parser.parse_args(argv)

    client = StdlibR2MirrorClient.from_env()
    if not client.is_configured():
        if args.optional:
            notice = (
                "[r2 mirror] R2 credentials not configured; skipping R2 installer mirror "
                "(set R2_ACCOUNT_ID / R2_ACCESS_KEY_ID / R2_SECRET_ACCESS_KEY / R2_BUCKET / R2_PUBLIC_BASE_URL "
                "or R2_RELEASE_* overrides to enable)."
            )
            print(notice)
            _write_step_summary(
                "### Cloudflare R2 Installer Mirror Skipped (Awaiting R2 Credentials)\n\n"
                "Configure `R2_ACCOUNT_ID`, `R2_ACCESS_KEY_ID`, `R2_SECRET_ACCESS_KEY`, "
                "`R2_BUCKET` (or `R2_RELEASE_BUCKET`), and `R2_PUBLIC_BASE_URL` "
                "(or `R2_RELEASE_PUBLIC_BASE_URL`, e.g. `https://dl.opencelst.cv`) to enable automatic R2 mirroring.\n"
            )
            return 0
        sys.stderr.write("ERROR: Cloudflare R2 credentials are not configured.\n")
        return 1

    should_verify = (not args.no_verify_public) and (args.verify_public or bool(client.public_base_url))
    cf_token = (os.environ.get("CF_API_TOKEN") or "").strip()
    cf_zone = (os.environ.get("CF_ZONE_ID") or "").strip()
    gh_token = (os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN") or "").strip()
    local_cache_path = Path(args.local_cache_dir) if args.local_cache_dir.strip() else None

    if args.sync_latest_both:
        manifests: dict[str, dict[str, Any]] = {}
        resolved_tags: dict[str, str] = {}
        missing_channels: set[str] = set()
        for ch in ("stable", "preview"):
            try:
                m = sync_github_release(
                    client=client,
                    repo=args.repo,
                    channel=ch,
                    gh_token=gh_token,
                    verify_public=should_verify,
                    purge_cf=args.purge_cf,
                    cf_api_token=cf_token,
                    cf_zone_id=cf_zone,
                    prune_stale=False,
                    skip_unchanged=not args.force,
                    local_cache_dir=local_cache_path,
                )
                manifests[ch] = m
                t = str(m.get("tag_name") or "").strip()
                if t:
                    resolved_tags[ch] = t
            except ChannelNotFoundError as exc:
                missing_channels.add(ch)
                print(f"[r2 sync info] channel={ch} absent: {exc}")
            except Exception as exc:  # noqa: BLE001
                sys.stderr.write(f"[r2 sync warn] channel={ch} failed: {exc}\n")
        all_channels_resolved = (set(resolved_tags.keys()) | missing_channels) == {"stable", "preview"}
        if args.prune_stale and resolved_tags and all_channels_resolved:
            for ch in ("stable", "preview"):
                if ch not in resolved_tags:
                    continue
                t = resolved_tags[ch]
                uploaded = [
                    str(a.get("name") or "").strip()
                    for a in (manifests[ch].get("assets") or [])
                    if isinstance(a, dict) and a.get("name")
                ]
                other_ch = "preview" if ch == "stable" else "stable"
                extra_keep = [resolved_tags[other_ch], *args.keep_tag] if other_ch in resolved_tags else list(args.keep_tag)
                prune_release_mirror(
                    client,
                    current_tag=t,
                    current_channel=ch,
                    uploaded_names=uploaded,
                    keep_tags=extra_keep,
                    allow_prune_missing_other=(other_ch in missing_channels),
                    purge_cf=args.purge_cf,
                    cf_api_token=cf_token,
                    cf_zone_id=cf_zone,
                )
        return 0 if resolved_tags else 1

    if args.sync_latest_stable:
        sync_github_release(
            client=client,
            repo=args.repo,
            channel="stable",
            gh_token=gh_token,
            release_name=args.release_name,
            version=args.version,
            build_number=args.build_number,
            build_id=args.build_id,
            published_at=args.published_at,
            html_url=args.html_url,
            verify_public=should_verify,
            purge_cf=args.purge_cf,
            cf_api_token=cf_token,
            cf_zone_id=cf_zone,
            prune_stale=args.prune_stale,
            keep_tags=args.keep_tag,
            skip_unchanged=not args.force,
            local_cache_dir=local_cache_path,
        )
        return 0

    if args.dir:
        if not args.tag.strip():
            sys.stderr.write("ERROR: --tag is required with --dir.\n")
            return 1
        primary_tag = args.tag.strip()
        keep_tags = list(args.keep_tag)
        mirror_directory(
            client=client,
            artifact_dir=Path(args.dir),
            tag=primary_tag,
            channel=args.channel,
            repo=args.repo,
            release_name=args.release_name,
            version=args.version,
            build_number=args.build_number,
            build_id=args.build_id,
            published_at=args.published_at,
            html_url=args.html_url,
            verify_public=should_verify,
            purge_cf=args.purge_cf,
            cf_api_token=cf_token,
            cf_zone_id=cf_zone,
            prune_stale=args.prune_stale and not args.also_sync_other_channel,
            keep_tags=keep_tags,
        )
        if args.also_sync_other_channel:
            other_ch = "preview" if args.channel == "stable" else "stable"
            try:
                other_m = sync_github_release(
                    client=client,
                    repo=args.repo,
                    channel=other_ch,
                    gh_token=gh_token,
                    verify_public=should_verify,
                    purge_cf=args.purge_cf,
                    cf_api_token=cf_token,
                    cf_zone_id=cf_zone,
                    prune_stale=False,
                    skip_unchanged=not args.force,
                )
                other_tag = str(other_m.get("tag_name") or "").strip()
                if other_tag:
                    keep_tags.append(other_tag)
            except Exception as exc:  # noqa: BLE001
                print(f"[r2 sync warn] optional other channel ({other_ch}) sync failed: {exc}")
            if args.prune_stale:
                uploaded_names = [
                    p.name for p in sorted(Path(args.dir).iterdir())
                    if p.is_file() and NATIVE_ASSET_EXT_RE.search(p.name)
                ]
                prune_release_mirror(
                    client,
                    current_tag=primary_tag,
                    current_channel=args.channel,
                    uploaded_names=uploaded_names,
                    keep_tags=keep_tags,
                    purge_cf=args.purge_cf,
                    cf_api_token=cf_token,
                    cf_zone_id=cf_zone,
                )
        return 0

    rel = _fetch_github_release(args.repo, args.sync_github_tag.strip(), token=gh_token)
    meta = _extract_release_meta_from_github(rel)
    target_tag = args.tag.strip() or meta["tag_name"] or args.sync_github_tag.strip()
    assets = [
        a for a in (rel.get("assets") or [])
        if isinstance(a, dict) and NATIVE_ASSET_EXT_RE.search(str(a.get("name") or ""))
    ]
    if not assets:
        sys.stderr.write(f"ERROR: No native installer assets found on GitHub Release '{target_tag}'.\n")
        return 1

    keep_tags = list(args.keep_tag)
    with tempfile.TemporaryDirectory(prefix="opencelst-r2-sync-") as td:
        tmp_dir = Path(td)
        overrides: dict[str, dict[str, Any]] = {}
        for a in assets:
            name = str(a.get("name") or "").strip()
            url = str(a.get("browser_download_url") or "").strip()
            if not name or not url.startswith("https://"):
                continue
            dest = tmp_dir / name
            raw_digest = str(a.get("digest") or "").strip()
            dm = SHA256_DIGEST_RE.match(raw_digest)
            expected_sha = dm.group(1).lower() if dm else ""
            expected_size = int(a.get("size") or 0)
            reused_local = False
            if local_cache_path is not None:
                cached = Path(local_cache_path) / target_tag / name
                if cached.is_file() and (expected_size <= 0 or cached.stat().st_size == expected_size):
                    if not expected_sha or compute_sha256_file(cached).lower() == expected_sha:
                        shutil.copy2(str(cached), str(dest))
                        reused_local = True
                        print(f"[local cache hit] {target_tag}/{name} (skipped GitHub download)")
            if not reused_local:
                print(f"[github download] {name} ...")
                _download_url_to_file(url, dest, token=gh_token)
                if expected_sha:
                    actual_sha = compute_sha256_file(dest)
                    if actual_sha != expected_sha:
                        raise RuntimeError(
                            f"SHA-256 mismatch for {name}: actual={actual_sha}, expected={expected_sha}"
                        )
            overrides[name] = {
                "github_url": url,
                "updated_at": str(a.get("updated_at") or a.get("created_at") or ""),
            }
        mirror_directory(
            client=client,
            artifact_dir=tmp_dir,
            tag=target_tag,
            channel=args.channel,
            repo=args.repo,
            release_name=args.release_name or meta["name"],
            version=args.version or meta["version"],
            build_number=args.build_number or meta["build_number"],
            build_id=args.build_id or meta["build_id"],
            published_at=args.published_at or meta["published_at"],
            html_url=args.html_url or meta["html_url"],
            verify_public=should_verify,
            purge_cf=args.purge_cf,
            cf_api_token=cf_token,
            cf_zone_id=cf_zone,
            asset_overrides=overrides,
            prune_stale=args.prune_stale and not args.also_sync_other_channel,
            keep_tags=keep_tags,
        )
        if args.also_sync_other_channel:
            other_ch = "preview" if args.channel == "stable" else "stable"
            try:
                other_m = sync_github_release(
                    client=client,
                    repo=args.repo,
                    channel=other_ch,
                    gh_token=gh_token,
                    verify_public=should_verify,
                    purge_cf=args.purge_cf,
                    cf_api_token=cf_token,
                    cf_zone_id=cf_zone,
                    prune_stale=False,
                    skip_unchanged=not args.force,
                )
                other_tag = str(other_m.get("tag_name") or "").strip()
                if other_tag:
                    keep_tags.append(other_tag)
            except Exception as exc:  # noqa: BLE001
                print(f"[r2 sync warn] optional other channel ({other_ch}) sync failed: {exc}")
            if args.prune_stale:
                prune_release_mirror(
                    client,
                    current_tag=target_tag,
                    current_channel=args.channel,
                    uploaded_names=[str(a.get("name") or "").strip() for a in assets if str(a.get("name") or "").strip()],
                    keep_tags=keep_tags,
                    purge_cf=args.purge_cf,
                    cf_api_token=cf_token,
                    cf_zone_id=cf_zone,
                )
    return 0


if __name__ == "__main__":
    sys.exit(main())
