#!/usr/bin/env python3
"""OpenCELST 社区站点（app.opencelst.cv/issue / opencelst.cv/changelog）纯逻辑层。

只依赖标准库，便于在 CI 中直接 `python3 -m unittest` 测试；所有网络 I/O 在 server/community.py。

隐私铁律（反馈）：
  * 网站上**没有任何**列出他人反馈的接口；只能凭「工单号 + 查看密钥」查看自己的那一条。
  * 联系方式只存 VPS 本地，绝不写进 GitHub issue。
  * 只允许把反馈同步到**私有**仓库；目标仓库若是公开的，服务端拒绝同步（只保留在 VPS）。
"""
from __future__ import annotations

import datetime as _dt
import hashlib
import hmac
import json
import re
import secrets
import time
from collections import deque
from pathlib import Path
from typing import Any, Iterable, Mapping, Optional

try:
    from server import rust_accel as _rust_accel
except Exception:
    try:
        import rust_accel as _rust_accel  # type: ignore
    except Exception:
        _rust_accel = None  # type: ignore


def _get_rust():
    if _rust_accel is not None and getattr(_rust_accel, "HAS_RUST_NATIVE", False):
        return _rust_accel.RUST
    return None

SHANGHAI_TZ = _dt.timezone(_dt.timedelta(hours=8))

# ---------------------------------------------------------------------------
# Changelog
# ---------------------------------------------------------------------------

_CC_RE = re.compile(r"^(?P<type>[a-zA-Z]+)(?:\((?P<scope>[^)]*)\))?(?P<bang>!)?:\s*(?P<subject>.+)$")
_MERGE_RE = re.compile(r"^Merge (pull request|branch|remote-tracking branch)\b", re.I)
_REVERT_RE = re.compile(r"^Revert\b", re.I)

# 对普通用户无意义的 scope：一条提交的 scope 全部落在这里时整条隐藏
INTERNAL_SCOPES = {"test", "tests", "ci", "lint", "deps", "build", "docs", "chore", "style", "tools"}
DROP_TYPES = {"test", "ci", "chore", "build", "style", "docs", "revert"}

CATEGORY_ORDER = ["feature", "fix", "improve", "papers"]
CATEGORY_LABELS = {
    "feature": "新功能",
    "fix": "修复",
    "improve": "优化",
    "papers": "题库",
}


def parse_conventional(message: str) -> Optional[dict]:
    """解析 Conventional Commits 首行；不符合格式返回 None。"""
    rs = _get_rust()
    if rs is not None and hasattr(rs, "parse_conventional"):
        res = rs.parse_conventional(str(message or ""))
        if res is None:
            return None
        c_type, scopes, breaking, subject = res
        return {
            "type": str(c_type),
            "scopes": list(scopes),
            "breaking": bool(breaking),
            "subject": str(subject),
        }
    first = (message or "").strip().splitlines()[0].strip() if (message or "").strip() else ""
    if not first or _MERGE_RE.match(first) or _REVERT_RE.match(first):
        return None
    m = _CC_RE.match(first)
    if not m:
        return None
    scopes = [s.strip().lower() for s in (m.group("scope") or "").split(",") if s.strip()]
    return {
        "type": m.group("type").lower(),
        "scopes": scopes,
        "breaking": bool(m.group("bang")),
        "subject": m.group("subject").strip(),
    }


def classify_commit(message: str) -> Optional[dict]:
    """返回 {category, scopes, subject}；对用户不可见的提交返回 None。"""
    rs = _get_rust()
    if rs is not None and hasattr(rs, "classify_commit"):
        res = rs.classify_commit(str(message or ""))
        if res is None:
            return None
        cat, scopes, subject, breaking = res
        return {
            "category": str(cat),
            "scopes": list(scopes),
            "subject": str(subject),
            "breaking": bool(breaking),
        }
    cc = parse_conventional(message)
    if cc is None:
        return None
    t = cc["type"]
    scopes = cc["scopes"]
    if t in DROP_TYPES:
        return None
    if scopes and all(s in INTERNAL_SCOPES for s in scopes):
        return None
    if t == "feat":
        cat = "feature"
    elif t == "fix":
        cat = "fix"
    elif t == "perf":
        cat = "improve"
    elif t == "refactor":
        # 纯重构默认不展示，除非显式标了用户可见的 scope
        if not scopes or not (set(scopes) & {"ui", "ux", "app", "partA", "parta", "partb", "partc", "eval"}):
            return None
        cat = "improve"
    else:
        return None
    if "papers" in scopes or "paper" in scopes:
        cat = "papers"
    return {"category": cat, "scopes": scopes, "subject": cc["subject"], "breaking": cc["breaking"]}


def commit_date_shanghai(iso: str) -> str:
    """GitHub ISO 时间 → 上海时区日期 YYYY-MM-DD。"""
    try:
        dt = _dt.datetime.fromisoformat((iso or "").replace("Z", "+00:00"))
    except ValueError:
        return ""
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=_dt.timezone.utc)
    return dt.astimezone(SHANGHAI_TZ).strftime("%Y-%m-%d")


def _parse_iso(iso: str) -> Optional[_dt.datetime]:
    try:
        dt = _dt.datetime.fromisoformat((iso or "").replace("Z", "+00:00"))
    except ValueError:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=_dt.timezone.utc)


_PREVIEW_TAG_RE = re.compile(r"(?:^|[-_.])(?:alpha|beta|rc|pre|preview|dev|canary|nightly)(?:[-_.\d]|$)", re.I)
_PREVIEW_NAME_RE = re.compile(r"(?:\bv?\d+\.\d+\.\d+-(?:alpha|beta|rc|pre|preview|dev)\b|预览版|\bpreview\b)", re.I)
_NATIVE_ASSET_EXT_RE = re.compile(r"\.(?:apk|ipa|exe|msi|msix|dmg|pkg|AppImage|deb|rpm|tar\.gz)$", re.I)
_RELEASE_SEMVER_RE = re.compile(r"\bv?(\d+\.\d+\.\d+(?:-[0-9A-Za-z.-]+)?)\b")
_APP_VERSION_MARKER_RE = re.compile(
    r"<!--\s*opencelst-app-version:v?(\d+\.\d+\.\d+(?:-[0-9A-Za-z.-]+)?)\s*-->"
)
_SHA256_DIGEST_RE = re.compile(r"^(?:sha256:)?([0-9a-fA-F]{64})$")
_BUILD_MARKER_RE = re.compile(r"<!--\s*opencelst-build-number:(\d+)\s*-->")
_BUILD_FALLBACK_RE = re.compile(r"\bBuild\s*#(\d+)\b", re.I)
_BUILD_ID_MARKER_RE = re.compile(r"<!--\s*opencelst-build-id:([RP]\d{12,14})\s*-->")
_BUILD_ID_FALLBACK_RE = re.compile(r"(?m)^(?:-\s*)?Build-ID:\s*([RP]\d{12,14})\b")
_BUILD_ID_VALID_RE = re.compile(r"^([RP])(\d{12}|\d{14})$")


def parse_build_id(raw: str) -> Optional[tuple[str, str]]:
    """解析 Build-ID（P/R + 12 或 14 位 UTC 时间戳）。"""
    m = _BUILD_ID_VALID_RE.match((raw or "").strip())
    if not m:
        return None
    return m.group(1), m.group(2)


def compare_build_ids(a: str, b: str) -> int:
    """比较两个 Build-ID 的构建时间（忽略 P/R 前缀，对齐 Lucent UpdateChecker）。"""
    pa = parse_build_id(a)
    pb = parse_build_id(b)
    if (pa is not None) != (pb is not None):
        return 1 if pa is not None else -1
    if pa is None or pb is None:
        return 0
    da, db = pa[1], pb[1]
    head_len = min(len(da), len(db))
    ha = int(da[:head_len])
    hb = int(db[:head_len])
    if ha != hb:
        return 1 if ha > hb else -1
    if len(da) == len(db):
        return 0
    return 1 if len(da) > len(db) else -1


def is_newer_build_id(candidate: str, current: str) -> bool:
    """判断 candidate Build-ID 是否严格晚于 current Build-ID。"""
    if parse_build_id(candidate) is None or parse_build_id(current) is None:
        return False
    return compare_build_ids(candidate, current) > 0


def extract_explicit_build_id(release: Optional[Mapping[str, Any]]) -> str:
    """从 GitHub Release 正文中解析显式 Build-ID 标记。"""
    if not isinstance(release, Mapping):
        return ""
    body = str(release.get("body") or "")
    if not body:
        return ""
    raw_matches = _BUILD_ID_MARKER_RE.findall(body) or _BUILD_ID_FALLBACK_RE.findall(body)
    best = ""
    for cand in raw_matches:
        if parse_build_id(cand) is None:
            continue
        if not best or compare_build_ids(cand, best) > 0:
            best = cand
    return best


def extract_release_build_id(release: Optional[Mapping[str, Any]], *, channel: str = "") -> str:
    """提取 Release 的 Build-ID；历史旧版无标记时按有效发布时间推导 UTC 时间戳。"""
    if not isinstance(release, Mapping):
        return ""
    explicit = extract_explicit_build_id(release)
    if explicit:
        return explicit
    ts = effective_release_time(release)
    dt = _parse_iso(ts) if ts else None
    if dt is None:
        return ""
    norm_ch = (channel or "").strip().lower()
    if norm_ch in ("preview", "alpha"):
        prefix = "P"
    elif norm_ch == "stable":
        prefix = "R"
    else:
        tag = str(release.get("tag_name") or "").strip()
        name = str(release.get("name") or "").strip()
        looks_preview = bool(
            release.get("prerelease")
            or (tag and _PREVIEW_TAG_RE.search(tag))
            or (name and _PREVIEW_NAME_RE.search(name))
        )
        prefix = "P" if looks_preview else "R"
    return f"{prefix}{dt.astimezone(_dt.timezone.utc).strftime('%Y%m%d%H%M%S')}"


def extract_release_version(release: Optional[Mapping[str, Any]]) -> str:
    """从 GitHub Release 正文标记、name 或 tag_name 中提取语义化版本号。"""
    if not isinstance(release, Mapping):
        return ""
    body = str(release.get("body") or "")
    if body:
        marker_matches = _APP_VERSION_MARKER_RE.findall(body)
        if marker_matches:
            return marker_matches[-1].strip()
    for field in ("name", "tag_name"):
        raw = str(release.get(field) or "").strip()
        if not raw:
            continue
        m = _RELEASE_SEMVER_RE.search(raw)
        if m:
            return m.group(1)
    if body:
        m = _RELEASE_SEMVER_RE.search(body)
        if m:
            return m.group(1)
    return ""


def extract_release_build_number(release: Optional[Mapping[str, Any]]) -> int:
    """从 GitHub Release 正文中解析单调递增的构建号。"""
    if not isinstance(release, Mapping):
        return 0
    body = str(release.get("body") or "")
    if not body:
        return 0
    matches = [int(x) for x in _BUILD_MARKER_RE.findall(body)]
    if matches:
        return max(matches)
    fallback = [int(x) for x in _BUILD_FALLBACK_RE.findall(body)]
    if fallback:
        return max(fallback)
    return 0


def _pick_newest_release(
    candidates: list[Mapping[str, Any]],
    *,
    channel: str,
) -> Optional[Mapping[str, Any]]:
    if not candidates:
        return None
    best = candidates[0]
    best_bid = extract_release_build_id(best, channel=channel)
    for cand in candidates[1:]:
        cand_bid = extract_release_build_id(cand, channel=channel)
        if compare_build_ids(cand_bid, best_bid) > 0:
            best = cand
            best_bid = cand_bid
    return best


def is_preview_release(release: Optional[Mapping[str, Any]]) -> bool:
    """判断 GitHub Release 是否为包含原生安装包的预览版（排除 draft 与纯资源预发布如 media-*）。"""
    if not isinstance(release, Mapping):
        return False
    if release.get("draft"):
        return False
    if not _has_native_asset(release):
        return False
    explicit_bid = extract_explicit_build_id(release)
    if explicit_bid.startswith("R"):
        return False
    tag = str(release.get("tag_name") or "").strip()
    name = str(release.get("name") or "").strip()
    return bool(
        explicit_bid.startswith("P")
        or release.get("prerelease")
        or (tag and _PREVIEW_TAG_RE.search(tag))
        or (name and _PREVIEW_NAME_RE.search(name))
    )


def pick_latest_preview_release(releases: Iterable[Mapping[str, Any]]) -> Optional[Mapping[str, Any]]:
    """从 /releases 列表中选出最新包含原生安装包的预览版。"""
    previews = [rel for rel in (releases or []) if is_preview_release(rel)]
    return _pick_newest_release(previews, channel="preview")


def pick_platform_download_urls(release: Optional[Mapping[str, Any]]) -> dict[str, str]:
    """从 Release assets 中提取各平台原生安装包 HTTPS 下载链接。"""
    if not isinstance(release, Mapping):
        return {}
    assets = release.get("assets")
    if not isinstance(assets, list):
        return {}
    urls: dict[str, str] = {}
    fallback_apk = ""
    fallback_windows_exe = ""
    for asset in assets:
        if not isinstance(asset, Mapping):
            continue
        name = str(asset.get("name") or "").strip()
        url = str(asset.get("browser_download_url") or "").strip()
        if not name or not url.startswith("https://"):
            continue
        low = name.lower()
        if low.endswith(".apk"):
            if "arm64-v8a" in low:
                urls.setdefault("android", url)
            elif not fallback_apk:
                fallback_apk = url
        elif low.endswith(".ipa"):
            urls.setdefault("ios", url)
        elif low.endswith(".exe") or low.endswith(".msi"):
            if "portable" in low:
                urls.setdefault("windows_portable", url)
                if not fallback_windows_exe:
                    fallback_windows_exe = url
            else:
                urls.setdefault("windows", url)
        elif low.endswith(".dmg"):
            urls.setdefault("macos", url)
        elif name.endswith(".AppImage") or low.endswith(".appimage"):
            urls.setdefault("linux", url)
    if "android" not in urls and fallback_apk:
        urls["android"] = fallback_apk
    if "windows" not in urls and fallback_windows_exe:
        urls["windows"] = fallback_windows_exe
    return urls


def pick_release_asset_metadata(release: Optional[Mapping[str, Any]]) -> dict[str, dict[str, Any]]:
    """从 Release assets 中提取 ABI 分包 URL、文件大小、SHA-256 与文件名。"""
    empty: dict[str, dict[str, Any]] = {
        "android_abis": {},
        "asset_sizes": {},
        "asset_sha256": {},
        "asset_names": {},
    }
    if not isinstance(release, Mapping):
        return empty
    assets = release.get("assets")
    if not isinstance(assets, list):
        return empty

    android_abis: dict[str, str] = {}
    asset_sizes: dict[str, int] = {}
    asset_sha256: dict[str, str] = {}
    asset_names: dict[str, str] = {}

    fallback_apk_meta: Optional[tuple[str, int, str]] = None
    primary_apk_meta: Optional[tuple[str, int, str]] = None
    primary_win_meta: Optional[tuple[str, int, str]] = None
    fallback_win_meta: Optional[tuple[str, int, str]] = None

    def _record_meta(key: str, name: str, size: int, sha: str) -> None:
        if key not in asset_names and name:
            asset_names[key] = name
        if key not in asset_sizes and size > 0:
            asset_sizes[key] = size
        if key not in asset_sha256 and sha:
            asset_sha256[key] = sha

    for asset in assets:
        if not isinstance(asset, Mapping):
            continue
        name = str(asset.get("name") or "").strip()
        url = str(asset.get("browser_download_url") or "").strip()
        if not name or not url.startswith("https://"):
            continue
        raw_size = asset.get("size")
        size = int(raw_size) if isinstance(raw_size, (int, float)) and raw_size > 0 else 0
        raw_digest = str(asset.get("digest") or "").strip()
        dm = _SHA256_DIGEST_RE.match(raw_digest)
        sha = dm.group(1).lower() if dm else ""

        low = name.lower()
        if low.endswith(".apk"):
            if "arm64-v8a" in low:
                android_abis.setdefault("arm64-v8a", url)
                _record_meta("android_arm64-v8a", name, size, sha)
                if primary_apk_meta is None:
                    primary_apk_meta = (name, size, sha)
            elif "armeabi-v7a" in low:
                android_abis.setdefault("armeabi-v7a", url)
                _record_meta("android_armeabi-v7a", name, size, sha)
                if fallback_apk_meta is None:
                    fallback_apk_meta = (name, size, sha)
            elif "x86_64" in low or "x64" in low:
                android_abis.setdefault("x86_64", url)
                _record_meta("android_x86_64", name, size, sha)
                if fallback_apk_meta is None:
                    fallback_apk_meta = (name, size, sha)
            elif fallback_apk_meta is None:
                fallback_apk_meta = (name, size, sha)
        elif low.endswith(".ipa"):
            _record_meta("ios", name, size, sha)
        elif low.endswith(".exe") or low.endswith(".msi"):
            if "portable" in low:
                _record_meta("windows_portable", name, size, sha)
                if fallback_win_meta is None:
                    fallback_win_meta = (name, size, sha)
            else:
                _record_meta("windows", name, size, sha)
                if primary_win_meta is None:
                    primary_win_meta = (name, size, sha)
        elif low.endswith(".dmg"):
            _record_meta("macos", name, size, sha)
        elif name.endswith(".AppImage") or low.endswith(".appimage"):
            _record_meta("linux", name, size, sha)

    chosen_apk = primary_apk_meta or fallback_apk_meta
    if chosen_apk is not None:
        _record_meta("android", chosen_apk[0], chosen_apk[1], chosen_apk[2])
    if primary_win_meta is None and fallback_win_meta is not None:
        _record_meta("windows", fallback_win_meta[0], fallback_win_meta[1], fallback_win_meta[2])

    return {
        "android_abis": android_abis,
        "asset_sizes": asset_sizes,
        "asset_sha256": asset_sha256,
        "asset_names": asset_names,
    }


def build_release_mirror_url(
    tag: str,
    filename: str,
    *,
    mirror_base_url: str = "",
    fallback_api_base: str = "https://api.opencelst.cv",
    local_mirror_root: Optional[Path] = None,
) -> str:
    """构造优先国内镜像的安装包下载 URL（R2 → VPS Nginx 静态 → API 按需镜像）。"""
    from urllib.parse import quote

    clean_tag = (tag or "").strip()
    clean_name = Path(filename or "").name.strip()
    if not clean_tag or not clean_name:
        return ""
    q_tag = quote(clean_tag, safe="-_.~")
    q_name = quote(clean_name, safe="-_.~")
    r2_base = (mirror_base_url or "").strip().rstrip("/")
    if r2_base.startswith("https://"):
        return f"{r2_base}/releases/{q_tag}/{q_name}"
    api_base = (fallback_api_base or "https://api.opencelst.cv").strip().rstrip("/")
    if local_mirror_root is not None:
        try:
            candidate = Path(local_mirror_root) / clean_tag / clean_name
            if candidate.is_file() and candidate.stat().st_size > 0:
                return f"{api_base}/releases/{q_tag}/{q_name}"
        except OSError:
            pass
    return f"{api_base}/api/community/release/download/{q_tag}/{q_name}"


def summarize_release(
    release: Mapping[str, Any],
    *,
    channel: str = "stable",
    mirror_base_url: str = "",
    api_base_url: str = "https://api.opencelst.cv",
    local_mirror_root: Optional[Path] = None,
    enable_mirror: bool = True,
) -> dict[str, Any]:
    """构造 /api/community/release 返回的精简版本元数据（默认国内镜像优先，保留 GitHub 回退）。"""
    tag_name = str(release.get("tag_name") or "").strip()
    raw_assets = pick_platform_download_urls(release)
    meta = pick_release_asset_metadata(release)
    raw_android_abis = dict(meta["android_abis"])

    url_to_name: dict[str, str] = {}
    raw_asset_items = release.get("assets")
    if isinstance(raw_asset_items, list):
        for asset in raw_asset_items:
            if not isinstance(asset, Mapping):
                continue
            aname = str(asset.get("name") or "").strip()
            aurl = str(asset.get("browser_download_url") or "").strip()
            if aname and aurl:
                url_to_name[aurl] = aname

    def _rewrite(url: str) -> str:
        if not enable_mirror or not tag_name or not url:
            return url
        fname = url_to_name.get(url) or Path(url.split("?", 1)[0]).name
        if not fname:
            return url
        mirrored = build_release_mirror_url(
            tag_name,
            fname,
            mirror_base_url=mirror_base_url,
            fallback_api_base=api_base_url,
            local_mirror_root=local_mirror_root,
        )
        return mirrored or url

    mirrored_assets = {k: _rewrite(v) for k, v in raw_assets.items()}
    mirrored_abis = {k: _rewrite(v) for k, v in raw_android_abis.items()}

    assets_list: list[dict[str, Any]] = []
    if isinstance(raw_asset_items, list):
        for asset in raw_asset_items:
            if not isinstance(asset, Mapping):
                continue
            name = str(asset.get("name") or "").strip()
            gh_url = str(asset.get("browser_download_url") or "").strip()
            if not name or not gh_url.startswith("https://"):
                continue
            if not _NATIVE_ASSET_EXT_RE.search(name):
                continue
            raw_size = asset.get("size")
            size = int(raw_size) if isinstance(raw_size, (int, float)) and raw_size > 0 else 0
            mirror_url = (
                build_release_mirror_url(
                    tag_name,
                    name,
                    mirror_base_url=mirror_base_url,
                    fallback_api_base=api_base_url,
                    local_mirror_root=local_mirror_root,
                )
                if (enable_mirror and tag_name)
                else gh_url
            )
            assets_list.append(
                {
                    "name": name,
                    "size": size,
                    "digest": str(asset.get("digest") or "").strip(),
                    "updated_at": str(asset.get("updated_at") or asset.get("created_at") or "").strip(),
                    "browser_download_url": mirror_url or gh_url,
                    "fallback_download_url": gh_url,
                }
            )

    return {
        "channel": channel,
        "version": extract_release_version(release),
        "build_number": extract_release_build_number(release),
        "build_id": extract_release_build_id(release, channel=channel),
        "tag_name": tag_name,
        "name": str(release.get("name") or ""),
        "published_at": effective_release_time(release),
        "release_url": str(release.get("html_url") or ""),
        "download_page_url": "https://opencelst.cv/download",
        "changelog_url": "https://opencelst.cv/changelog",
        "mirror_enabled": bool(enable_mirror and tag_name),
        "assets": mirrored_assets,
        "android_abis": mirrored_abis,
        "fallback_assets": raw_assets,
        "fallback_android_abis": raw_android_abis,
        "assets_list": assets_list,
        "asset_sizes": meta["asset_sizes"],
        "asset_sha256": meta["asset_sha256"],
        "asset_names": meta["asset_names"],
    }


def is_stable_release(release: Optional[Mapping[str, Any]]) -> bool:
    """判断 GitHub Release 是否为稳定版（排除 draft、prerelease、preview、alpha 等）。"""
    if not isinstance(release, Mapping):
        return False
    if release.get("draft") or release.get("prerelease"):
        return False
    explicit_bid = extract_explicit_build_id(release)
    if explicit_bid.startswith("P"):
        return False
    tag = str(release.get("tag_name") or "").strip()
    name = str(release.get("name") or "").strip()
    if tag and _PREVIEW_TAG_RE.search(tag):
        return False
    if name and _PREVIEW_NAME_RE.search(name):
        return False
    return True


def _has_native_asset(release: Mapping[str, Any]) -> bool:
    assets = release.get("assets")
    if not isinstance(assets, list):
        return False
    for asset in assets:
        if isinstance(asset, Mapping) and _NATIVE_ASSET_EXT_RE.search(str(asset.get("name") or "")):
            return True
    return False


def pick_latest_stable_release(releases: Iterable[Mapping[str, Any]]) -> Optional[Mapping[str, Any]]:
    """从 /releases 列表中选出最新稳定版（优先包含原生安装包资产的条目）。"""
    stable = [rel for rel in (releases or []) if is_stable_release(rel)]
    if not stable:
        return None
    with_assets = [rel for rel in stable if _has_native_asset(rel)]
    return _pick_newest_release(with_assets or stable, channel="stable")


def effective_release_time(release: Optional[Mapping[str, Any]]) -> str:
    """推导滚动 release 的真实发布时间。

    滚动更新 `latest` release 时，GitHub 不会刷新 release.published_at，但会刷新每个
    asset 的 updated_at / created_at。若存在有效 asset 时间戳，则取 assets 与
    published_at 中的最新值（忽略仅改说明文字导致的 release.updated_at 变化）；
    无 asset 时间戳时再回退到 release.updated_at / published_at / created_at。
    """
    if not isinstance(release, Mapping):
        return ""

    best_iso = ""
    best_dt: Optional[_dt.datetime] = None
    has_asset_ts = False

    def consider(raw: Any) -> bool:
        nonlocal best_iso, best_dt
        if not isinstance(raw, str):
            return False
        s = raw.strip()
        if not s:
            return False
        dt = _parse_iso(s)
        if dt is None:
            return False
        if best_dt is None or dt > best_dt:
            best_dt = dt
            best_iso = s
        return True

    assets = release.get("assets")
    if isinstance(assets, list):
        for asset in assets:
            if not isinstance(asset, Mapping):
                continue
            ts = asset.get("updated_at") or asset.get("created_at")
            if consider(ts):
                has_asset_ts = True

    consider(release.get("published_at"))
    if not has_asset_ts:
        consider(release.get("updated_at"))
        consider(release.get("created_at"))
    return best_iso


def extract_entries(commits: Iterable[dict]) -> list[dict]:
    """把 GitHub /commits 返回值转成可展示条目（已过滤）。"""
    out: list[dict] = []
    for c in commits or []:
        if not isinstance(c, dict):
            continue
        parents = c.get("parents") or []
        if len(parents) > 1:
            continue  # merge commit
        commit = c.get("commit") or {}
        msg = str(commit.get("message") or "")
        info = classify_commit(msg)
        if info is None:
            continue
        when = ((commit.get("committer") or {}).get("date")) or ((commit.get("author") or {}).get("date")) or ""
        out.append(
            {
                "sha": str(c.get("sha") or ""),
                "date": commit_date_shanghai(when),
                "time": when,
                "category": info["category"],
                "scopes": info["scopes"],
                "raw": info["subject"],
            }
        )
    return out


def apply_overrides(entries: list[dict], rewrites: dict, overrides: dict) -> list[dict]:
    """overrides（人工，最高优先级，null=隐藏）> rewrites（星火）> 英文原文。"""
    out = []
    for e in entries:
        sha = e["sha"]
        if sha in overrides:
            ov = overrides[sha]
            if ov is None:
                continue
            text, source = str(ov), "manual"
        elif rewrites.get(sha):
            text, source = str(rewrites[sha]), "spark"
        else:
            text, source = e["raw"], "raw"
        out.append({**e, "text": text, "source": source})
    return out


def group_changelog(entries: list[dict], released_at: str = "") -> list[dict]:
    """按日期分组，组内按 CATEGORY_ORDER 分类；released: True 已发布 / False 即将发布 / None 未知。"""
    rel = _parse_iso(released_at) if released_at else None
    days: dict[str, dict] = {}
    for e in entries:
        d = e.get("date") or ""
        if not d:
            continue
        day = days.setdefault(d, {"date": d, "released": True if rel is not None else None, "groups": {}})
        t = _parse_iso(e.get("time") or "")
        if rel is not None and t is not None and t > rel:
            day["released"] = False
        day["groups"].setdefault(e["category"], []).append(
            {"text": e["text"], "raw": e["raw"], "scopes": e["scopes"], "source": e.get("source", "raw")}
        )
    result = []
    for d in sorted(days, reverse=True):
        day = days[d]
        groups = [
            {"category": cat, "label": CATEGORY_LABELS[cat], "items": day["groups"][cat]}
            for cat in CATEGORY_ORDER
            if cat in day["groups"]
        ]
        result.append({"date": d, "released": day["released"], "groups": groups})
    return result


SPARK_REWRITE_SYSTEM = (
    "你是 OpenCELST（广东高考英语听说模拟练习软件）的更新日志编辑。"
    "把开发者写的英文提交说明改写成面向高中生的简体中文更新说明。"
)


def build_spark_rewrite_prompt(items: list[dict]) -> str:
    lines = [
        "请逐条改写下列提交说明，要求：",
        "1. 每条只输出一句简体中文，不超过 40 个汉字，以动词开头（如「新增」「修复」「优化」）；",
        "2. 面向高中生，不出现任何技术术语、API 名称、文件名、供应商/模型名称、密钥、HTTP 状态码；",
        "3. 涉及安全、密钥、权限的修改统一写成「修复安全问题」或「增强安全性」；",
        "4. 不要编造原文没有的内容；",
        "5. 只输出一个 JSON 对象，键为下面给出的 id，值为中文句子，不要 Markdown 代码块，不要解释。",
        "",
        "待改写：",
    ]
    for it in items:
        cat = CATEGORY_LABELS.get(it.get("category", ""), "")
        scope = ",".join(it.get("scopes") or [])
        lines.append(f'- id={it["sha"][:12]} [{cat}{"/" + scope if scope else ""}] {it["raw"]}')
    return "\n".join(lines)


_URL_RE = re.compile(r"https?://|www\.", re.I)
_BAD_REWRITE_RE = re.compile(r"(api[_ ]?key|secret|token|gemini|spark|星火|讯飞|iflytek|openai|http\s*\d{3})", re.I)


def parse_spark_rewrite(raw: str, items: list[dict]) -> dict:
    """解析星火返回，按 sha 前缀映射回完整 sha；不合格的句子丢弃（回退英文原文）。"""
    text = (raw or "").strip()
    text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text, flags=re.I | re.M).strip()
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end <= start:
        return {}
    try:
        obj = json.loads(text[start : end + 1])
    except (ValueError, TypeError):
        return {}
    if not isinstance(obj, dict):
        return {}
    by_prefix = {it["sha"][:12]: it["sha"] for it in items}
    out: dict[str, str] = {}
    for k, v in obj.items():
        key = str(k).strip().replace("id=", "")
        sha = by_prefix.get(key[:12])
        if not sha or not isinstance(v, str):
            continue
        sent = re.sub(r"\s+", " ", v).strip().strip("“”\"'")
        if not sent or len(sent) > 60 or _URL_RE.search(sent) or _BAD_REWRITE_RE.search(sent):
            continue
        if not re.search(r"[\u4e00-\u9fff]", sent):
            continue
        out[sha] = sent
    return out


# ---------------------------------------------------------------------------
# Feedback（私密）
# ---------------------------------------------------------------------------

FEEDBACK_CATEGORIES = {
    "bug": ("Bug", "bug"),
    "paper": ("题目纠错", "paper"),
    "feature": ("功能建议", "enhancement"),
    "other": ("其他", "question"),
}

_TICKET_ALPHABET = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"
TICKET_RE = re.compile(r"^OC-[A-HJ-NP-Z2-9]{8}$")
_TICKET_FIND_RE = re.compile(r"(?<![A-Z0-9-])OC-[A-HJ-NP-Z2-9]{8}(?![A-Z0-9-])")
_CTRL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_URL_COUNT_RE = re.compile(r"https?://", re.I)


def extract_ticket_ids(text: str) -> list[str]:
    """从文本中提取去重保序的工单号列表。"""
    rs = _get_rust()
    if rs is not None and hasattr(rs, "extract_ticket_ids"):
        return list(rs.extract_ticket_ids(str(text or "")))
    seen: set[str] = set()
    out: list[str] = []
    for m in _TICKET_FIND_RE.findall(str(text or "")):
        if m not in seen:
            seen.add(m)
            out.append(m)
    return out


def find_matching_issue_number(issues: Iterable[dict], ticket: str) -> Optional[int]:
    """在 GitHub issues 列表中查找标题或正文包含精确工单号的非 PR issue。"""
    if not TICKET_RE.match(ticket or ""):
        return None
    for item in issues or []:
        if not isinstance(item, dict) or "pull_request" in item:
            continue
        num = item.get("number")
        if not isinstance(num, int):
            continue
        hay = f"{item.get('title') or ''}\n{item.get('body') or ''}"
        if ticket in extract_ticket_ids(hay):
            return num
    return None


def compact_github_snapshot(issue: Optional[dict], comments: Optional[list], synced_at: str) -> Optional[dict]:
    """保留 thread_view 所需的最小安全字段，作为 GitHub 瞬时失败时的本地快照。"""
    if not isinstance(issue, dict):
        return None
    snap_issue = {
        "number": issue.get("number"),
        "state": issue.get("state"),
        "state_reason": issue.get("state_reason"),
    }
    snap_comments: list[dict] = []
    for c in comments or []:
        if not isinstance(c, dict):
            continue
        user = c.get("user") or {}
        snap_comments.append(
            {
                "id": c.get("id"),
                "body": c.get("body") or "",
                "body_text": c.get("body_text") or "",
                "user": {"type": user.get("type") or ""},
                "author_association": c.get("author_association") or "",
                "created_at": c.get("created_at") or "",
            }
        )
    return {"issue": snap_issue, "comments": snap_comments, "synced_at": synced_at}


class FeedbackError(ValueError):
    """面向用户的校验错误（中文 message 直接返回前端）。"""


def new_ticket_id() -> str:
    return "OC-" + "".join(secrets.choice(_TICKET_ALPHABET) for _ in range(8))


def new_access_key() -> str:
    return secrets.token_urlsafe(24)


def hash_access_key(key: str, pepper: str = "") -> str:
    rs = _get_rust()
    if rs is not None and hasattr(rs, "hash_access_key"):
        return str(rs.hash_access_key(str(key or ""), str(pepper or "")))
    return hashlib.sha256((pepper + "|" + (key or "")).encode("utf-8")).hexdigest()


def verify_access_key(key: str, stored_hash: str, pepper: str = "") -> bool:
    rs = _get_rust()
    if rs is not None and hasattr(rs, "verify_access_key"):
        return bool(rs.verify_access_key(str(key or ""), str(stored_hash or ""), str(pepper or "")))
    if not key or not stored_hash:
        return False
    return hmac.compare_digest(hash_access_key(key, pepper), stored_hash)


def _clean_text(v: Any, *, field: str, lo: int, hi: int, required: bool) -> str:
    s = _CTRL_RE.sub("", str(v or "")).replace("\r\n", "\n").strip()
    if not s:
        if required:
            raise FeedbackError(f"{field}不能为空")
        return ""
    if len(s) < lo:
        raise FeedbackError(f"{field}至少 {lo} 个字")
    if len(s) > hi:
        raise FeedbackError(f"{field}最多 {hi} 个字")
    return s


def validate_feedback(payload: dict) -> dict:
    """校验并清洗提交内容；返回干净的 dict，或抛 FeedbackError。"""
    if not isinstance(payload, dict):
        raise FeedbackError("请求格式错误")
    cat = str(payload.get("category") or "").strip()
    if cat not in FEEDBACK_CATEGORIES:
        raise FeedbackError("请选择反馈分类")
    title = _clean_text(payload.get("title"), field="标题", lo=4, hi=80, required=True)
    title = re.sub(r"\s+", " ", title)
    body = _clean_text(payload.get("body"), field="描述", lo=10, hi=5000, required=True)
    paper = _clean_text(payload.get("paper"), field="卷号", lo=1, hi=40, required=False)
    nickname = _clean_text(payload.get("nickname"), field="昵称", lo=1, hi=24, required=False)
    contact = _clean_text(payload.get("contact"), field="联系方式", lo=3, hi=100, required=False)
    device = _clean_text(payload.get("device"), field="设备信息", lo=1, hi=200, required=False)
    source = _clean_text(payload.get("source"), field="来源", lo=1, hi=100, required=False)
    return {
        "category": cat,
        "title": title,
        "body": body,
        "paper": paper,
        "nickname": nickname,
        "contact": contact,
        "device": device,
        "source": source,
        "url_count": len(_URL_COUNT_RE.findall(body)),
    }


def is_probably_bot(payload: dict, *, min_elapsed_ms: int = 3000) -> bool:
    """蜜罐字段有值，或从打开表单到提交不足 3 秒（若传入 elapsed_ms）。"""
    if str(payload.get("website") or "").strip():
        return True
    if "elapsed_ms" not in payload or payload.get("elapsed_ms") is None:
        return False
    try:
        elapsed = int(payload.get("elapsed_ms") or 0)
    except (TypeError, ValueError):
        elapsed = 0
    return elapsed < min_elapsed_ms


def neutralize_markdown(text: str) -> str:
    """防止 @提及无关用户、#数字 误关联、HTML 注入；保留换行。"""
    rs = _get_rust()
    if rs is not None and hasattr(rs, "neutralize_markdown"):
        return str(rs.neutralize_markdown(str(text or "")))
    s = (text or "").replace("<", "&lt;").replace(">", "&gt;")
    s = re.sub(r"@(?=[A-Za-z0-9-])", "@\u200b", s)
    s = re.sub(r"(?<![&\w])#(?=\d)", "#\u200b", s)
    s = re.sub(r"(?i)\b(gh-\d)", lambda m: m.group(1)[:2] + "\u200b" + m.group(1)[2:], s)
    return s


def format_issue_title(rec: dict) -> str:
    label = FEEDBACK_CATEGORIES[rec["category"]][0]
    return f"[{label}] {rec['title']}"[:120]


def format_issue_body(rec: dict) -> str:
    """私有仓库 issue 正文。联系方式绝不写入，只标记「留了联系方式」。"""
    nick = neutralize_markdown(rec.get("nickname") or "用户")
    owner_uid = str(rec.get("owner_user_id") or "").strip()
    uid_note = f" (ID: {neutralize_markdown(owner_uid)})" if owner_uid else ""
    lines = [
        f"> 来自 OpenCELST 应用内反馈 · 工单 `{rec['ticket']}` · 提交者：{nick}{uid_note}",
        "",
        neutralize_markdown(rec["body"]),
        "",
        "---",
        "<details><summary>附加信息</summary>",
        "",
    ]
    if rec.get("paper"):
        lines.append(f"- 卷号：{neutralize_markdown(rec['paper'])}")
    if rec.get("device"):
        lines.append(f"- 设备：{neutralize_markdown(rec['device'])}")
    if rec.get("source"):
        lines.append(f"- 来源：{neutralize_markdown(rec['source'])}")
    lines.append(f"- 联系方式：{'提交者留了联系方式（仅存于服务器）' if rec.get('contact') else '未留'}")
    lines.append("")
    lines.append("</details>")
    lines.append("")
    lines.append("<!-- 在此 issue 下的回复会显示给提交者本人（仅凭工单密钥可见）。不要在回复中写入他人信息。 -->")
    return "\n".join(lines)


REPLY_MARKER = "<!-- oc-user-reply -->"


def format_user_reply(rec: dict, text: str) -> str:
    nick = neutralize_markdown(rec.get("nickname") or "匿名用户")
    return f"{REPLY_MARKER}\n**{nick}** 补充：\n\n{neutralize_markdown(text)}"


MAINTAINER_ASSOC = {"OWNER", "MEMBER", "COLLABORATOR"}


def thread_view(rec: dict, issue: Optional[dict], comments: Optional[list]) -> dict:
    """提交者本人看到的视图：自己的原文 + 维护者回复 + 自己的补充。绝不包含联系方式以外的他人数据。"""
    initial_msg: dict = {
        "role": "user",
        "text": rec["body"],
        "at": rec.get("created_at", ""),
    }
    replies: list[dict] = []
    status = "received"
    if issue:
        state = issue.get("state")
        reason = issue.get("state_reason")
        if state == "closed":
            status = "not_planned" if reason == "not_planned" else "resolved"
        else:
            status = "open"
    for c in comments or []:
        if not isinstance(c, dict):
            continue
        body = str(c.get("body") or "")
        user = c.get("user") or {}
        if body.startswith(REPLY_MARKER):
            txt = body.split("补充：", 1)[-1].strip()
            txt = txt.replace("@\u200b", "@").replace("#\u200b", "#").replace("&lt;", "<").replace("&gt;", ">")
            replies.append({"role": "user", "text": txt, "at": c.get("created_at", "")})
        elif str(c.get("author_association") or "") in MAINTAINER_ASSOC and user.get("type") != "Bot":
            text = str(c.get("body_text") or body).strip()
            if text:
                replies.append({"role": "maintainer", "text": text, "at": c.get("created_at", "")})
    for r in rec.get("admin_replies") or []:
        if not isinstance(r, dict):
            continue
        txt = str(r.get("text") or "").strip()
        at = str(r.get("at") or "")
        if not txt:
            continue
        # Deduplicate against already-synced GitHub maintainer comments with same text
        if any(m.get("role") == "maintainer" and m.get("text", "").strip() == txt for m in replies):
            continue
        msg_obj: dict = {"role": "maintainer", "text": txt, "at": at}
        author = str(r.get("author") or "").strip()
        if author:
            msg_obj["author"] = author
        replies.append(msg_obj)
    for r in rec.get("local_replies") or []:
        replies.append(
            {"role": "user", "text": r.get("text", ""), "at": r.get("at", ""), "pending": rec.get("sync") != "local_only"}
        )
    replies.sort(key=lambda m: m.get("at") or "")
    messages: list[dict] = [initial_msg, *replies]
    if status in ("received", "open") and replies:
        if replies[-1].get("role") == "maintainer":
            status = "replied"
        elif any(m.get("role") == "maintainer" for m in replies):
            status = "open"
    return {
        "ticket": rec["ticket"],
        "category": rec["category"],
        "category_label": FEEDBACK_CATEGORIES[rec["category"]][0],
        "title": rec["title"],
        "created_at": rec.get("created_at", ""),
        "status": status,
        "messages": messages,
    }


# ---------------------------------------------------------------------------
# 通用工具
# ---------------------------------------------------------------------------


class SlidingWindowLimiter:
    """内存滑动窗口限流（单进程 uvicorn 足够）。"""

    def __init__(self, limit: int, window_sec: float) -> None:
        self.limit = limit
        self.window = window_sec
        self._hits: dict[str, deque] = {}
        rs = _get_rust()
        self._rust = (
            rs.RustSlidingWindowLimiter(int(limit), float(window_sec))
            if (rs is not None and hasattr(rs, "RustSlidingWindowLimiter"))
            else None
        )

    def hit(self, key: str, now: Optional[float] = None) -> bool:
        """记录一次；超限返回 False（不计入）。"""
        if self._rust is not None:
            return bool(self._rust.hit(key, now))
        t = time.monotonic() if now is None else now
        q = self._hits.setdefault(key, deque())
        while q and t - q[0] >= self.window:
            q.popleft()
        if len(q) >= self.limit:
            return False
        q.append(t)
        if len(self._hits) > 20000:  # 防止内存无限增长
            for k in list(self._hits)[:5000]:
                if not self._hits[k] or t - self._hits[k][-1] >= self.window:
                    self._hits.pop(k, None)
        return True

    def clear(self) -> None:
        if self._rust is not None and hasattr(self._rust, "clear"):
            self._rust.clear()
            return
        self._hits.clear()


def hash_ip(ip: str, pepper: str = "") -> str:
    rs = _get_rust()
    if rs is not None and hasattr(rs, "hash_community_ip"):
        return str(rs.hash_community_ip(str(ip or ""), str(pepper or "")))
    return hashlib.sha256(("ip|" + pepper + "|" + (ip or "")).encode()).hexdigest()[:24]


def verify_github_signature(secret: str, body: bytes, header: str) -> bool:
    rs = _get_rust()
    if rs is not None and hasattr(rs, "verify_github_signature"):
        return bool(rs.verify_github_signature(str(secret or ""), bytes(body), str(header or "")))
    if not secret or not header or not header.startswith("sha256="):
        return False
    mac = hmac.new(secret.encode("utf-8"), body, hashlib.sha256).hexdigest()
    return hmac.compare_digest("sha256=" + mac, header)


def _ch_value(hints: Mapping[str, str] | None, name: str) -> str:
    """读取 UA Client Hints 头（结构化字段，字符串值带双引号）。"""
    if not hints:
        return ""
    raw = hints.get(name) or hints.get(name.lower()) or ""
    return str(raw).strip().strip('"').strip()


def _major(v: str) -> int | None:
    m = re.match(r"\s*(\d+)", v or "")
    return int(m.group(1)) if m else None


def summarize_user_agent(ua: str, hints: Mapping[str, str] | None = None) -> str:
    """把 UA（+ 可选的 Sec-CH-UA-* 头）压成「Android 17 · Chrome 159」这类短文本。

    Chrome 系 UA 精简后系统版本被冻结（Android 恒为 ``Android 10; K``，Windows 恒为
    ``Windows NT 10.0``），因此优先采用 ``Sec-CH-UA-Platform-Version``，没有时对冻结值
    不再给出具体版本，避免把 Android 17 误报成 Android 10。
    """
    rs = _get_rust()
    if rs is not None and hasattr(rs, "summarize_user_agent"):
        return str(
            rs.summarize_user_agent(
                str(ua or ""),
                _ch_value(hints, "sec-ch-ua-platform"),
                _ch_value(hints, "sec-ch-ua-platform-version"),
                _ch_value(hints, "sec-ch-ua-model"),
            )
        )
    ua = ua or ""
    plat = _ch_value(hints, "sec-ch-ua-platform")
    pv = _major(_ch_value(hints, "sec-ch-ua-platform-version"))
    model = _ch_value(hints, "sec-ch-ua-model")
    os_name = ""
    m = re.search(r"Android (\d+)", ua)
    if plat == "Android" or "Android" in ua:
        frozen = bool(re.search(r"Android 10; K[;)]", ua))
        if pv:
            os_name = f"Android {pv}"
        elif m and not frozen:
            os_name = f"Android {m.group(1)}"
        else:
            os_name = "Android 10+" if frozen else "Android"
        if model and model != "K":
            os_name += f" ({model[:40]})"
    elif re.search(r"iPhone|iPad|iPod", ua):
        m = re.search(r"OS (\d+)[_.]?(\d+)?", ua)
        os_name = f"iOS {m.group(1)}" if m else "iOS"
    elif plat == "Windows" or "Windows" in ua:
        os_name = "Windows" + (" 11" if pv and pv >= 13 else " 10" if pv else "")
    elif plat.lower() == "macos" or "Mac OS X" in ua or "Macintosh" in ua:
        os_name = "MacOS" + (f" {pv}" if pv and pv != 10 else "")
    elif plat == "Chrome OS" or "CrOS" in ua:
        os_name = "ChromeOS"
    elif plat == "Linux" or "Linux" in ua:
        os_name = "Linux"
    browser = ""
    for name, pat in (
        ("Edge", r"Edg/(\d+)"),
        ("微信", r"MicroMessenger/(\d+)"),
        ("QQ", r"QQ/(\d+)"),
        ("Firefox", r"Firefox/(\d+)"),
        ("Chrome", r"Chrome/(\d+)"),
        ("Safari", r"Version/(\d+).*Safari"),
    ):
        m = re.search(pat, ua)
        if m:
            browser = f"{name} {m.group(1)}"
            break
    return " · ".join(p for p in (os_name, browser) if p)[:120]
