#!/usr/bin/env python3
"""/api/community/* —— app.opencelst.cv/issue（私密反馈）与 opencelst.cv/changelog（更新日志）的后端。

* 更新日志：只读镜像公开仓库 main 分支 commits（ETag + 内存/落盘缓存），按 Conventional Commits
  过滤后，用**讯飞星火**（llm_failover.resolve_spark_provider）改写成面向学生的中文，按 sha 永久缓存。
* 私密反馈：网站没有任何「列表」接口。提交后返回 工单号 + 查看密钥，只能凭这对凭证看自己的那一条。
  数据先落 VPS 本地，再（可选）由 GitHub App / PAT 同步到 **私有** 仓库 issue，维护者在 GitHub 回复，
  回复只会展示给持有密钥的提交者本人。目标仓库若不是 private，服务端拒绝同步。

全部凭证只放 server/.env，见 .env.example 中 COMMUNITY 段。
"""
from __future__ import annotations

import asyncio
import datetime as _dt
import hashlib
import hmac
import json
import logging
import os
import re
import shutil
import time
from pathlib import Path
from typing import Any, Optional
from urllib.parse import quote

import httpx
from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse, Response

from server import auth
from server import community_core as core
from server import llm_failover
from server import r2_storage

log = logging.getLogger("opencelst.community")

router = APIRouter(prefix="/api/community", tags=["community"])
admin_router = APIRouter(prefix="/api/admin/community", tags=["community_admin"])

SERVER_DIR = Path(__file__).resolve().parent
ROOT_DIR = SERVER_DIR.parent
DATA_DIR = Path(os.environ.get("COMMUNITY_DATA_DIR", "") or (SERVER_DIR / "data"))
FEEDBACK_DIR = DATA_DIR / "feedback"
COMMUNITY_CONFIG_FILE = Path(os.environ.get("COMMUNITY_CONFIG_FILE", "") or (DATA_DIR / "community_config.json"))
CHANGELOG_COMMITS_FILE = DATA_DIR / "changelog-commits.json"
CHANGELOG_ZH_FILE = DATA_DIR / "changelog-zh.json"
OVERRIDES_FILE = ROOT_DIR / "docs" / "changelog-overrides.json"
RELEASES_MIRROR_DIR = Path(os.environ.get("VPS_RELEASES_ROOT", "") or "/var/www/opencelst-releases")
_SAFE_RELEASE_SEG_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")
_release_dl_locks: dict[str, asyncio.Lock] = {}

GH_API = "https://api.github.com"
CHANGELOG_TTL = 600.0
RELEASE_TTL = 1800.0
FORCE_RELEASE_COOLDOWN = 60.0
RELEASE_SYNC_INTERVAL = float(os.environ.get("RELEASE_SYNC_INTERVAL_SEC", "900") or 900)
THREAD_TTL = 30.0
PRIVACY_TTL = 600.0
PRIVACY_FAIL_TTL = 30.0
PENDING_SYNC_INTERVAL = 60.0
SPARK_BATCH = 12
SPARK_MAX_ATTEMPTS = 3

_release_mirror_sync_lock = asyncio.Lock()
_release_mirror_sync_task: Optional[asyncio.Task] = None
_release_sync_loop_task: Optional[asyncio.Task] = None
_release_mirror_state: dict[str, Any] = {
    "last_sync_at": "",
    "stable_tag": "",
    "preview_tag": "",
    "pruned_tags": [],
    "pruned_files": [],
    "last_error": "",
}


def _autosync_enabled() -> bool:
    return os.environ.get("RELEASE_MIRROR_AUTOSYNC", "1").strip().lower() not in ("0", "false", "no")


def _env(key: str, default: str = "") -> str:
    return str(os.environ.get(key, default) or default).strip()


def public_repo() -> str:
    return _env("COMMUNITY_REPO", "Yuan0-o/OpenCELST")


def feedback_repo() -> str:
    return _env("FEEDBACK_REPO")


def _pat_token() -> Optional[str]:
    return _env("FEEDBACK_GH_TOKEN") or _env("GH_TOKEN") or _env("GITHUB_TOKEN") or None


def feedback_auth_configured() -> bool:
    return AUTH.app_configured() or bool(_pat_token())


def webhook_configured() -> bool:
    return bool(_env("GH_WEBHOOK_SECRET"))


def _pepper() -> str:
    return _env("FEEDBACK_KEY_PEPPER")


# 限流（单进程 uvicorn）
LIMIT_CREATE_IP = core.SlidingWindowLimiter(3, 600)
LIMIT_CREATE_GLOBAL = core.SlidingWindowLimiter(60, 3600)
LIMIT_REPLY_IP = core.SlidingWindowLimiter(10, 600)
LIMIT_LOOKUP_IP = core.SlidingWindowLimiter(60, 600)
LIMIT_BADKEY_IP = core.SlidingWindowLimiter(20, 600)


def _client_ip(request: Request) -> str:
    h = request.headers
    ip = h.get("cf-connecting-ip") or (h.get("x-forwarded-for") or "").split(",")[0].strip()
    if not ip and request.client:
        ip = request.client.host
    return ip or "unknown"


def _json(data: Any, status: int = 200, *, cache: str = "no-store") -> JSONResponse:
    return JSONResponse(data, status_code=status, headers={"Cache-Control": cache})


def _err(msg: str, status: int) -> JSONResponse:
    return _json({"ok": False, "error": msg}, status)


def _atomic_write(path: Path, data: Any, *, private: bool = False) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    if private:
        try:
            os.chmod(tmp, 0o600)
        except OSError:
            pass
    os.replace(tmp, path)


def _read_json(path: Path, default: Any) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def _now_iso() -> str:
    return _dt.datetime.now(_dt.timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


# ---------------------------------------------------------------------------
# GitHub 访问与身份（GitHub App 优先，其次 PAT）
# ---------------------------------------------------------------------------


class GitHubAuth:
    def __init__(self) -> None:
        self._token: Optional[str] = None
        self._exp: float = 0.0
        self._installation_id: Optional[str] = None
        self._lock = asyncio.Lock()

    @staticmethod
    def app_configured() -> bool:
        return bool(_env("GH_APP_ID") and _env("GH_APP_PRIVATE_KEY_B64"))

    def _app_jwt(self) -> str:
        import base64

        import jwt  # PyJWT[crypto]，仅在配置了 GitHub App 时才需要

        pem = base64.b64decode(_env("GH_APP_PRIVATE_KEY_B64")).decode("utf-8")
        now = int(time.time())
        return jwt.encode({"iat": now - 60, "exp": now + 540, "iss": _env("GH_APP_ID")}, pem, algorithm="RS256")

    async def token(self) -> Optional[str]:
        if not self.app_configured():
            return _pat_token()
        async with self._lock:
            if self._token and time.time() < self._exp - 120:
                return self._token
            app_jwt = self._app_jwt()
            headers = {"Authorization": f"Bearer {app_jwt}", "Accept": "application/vnd.github+json"}
            async with httpx.AsyncClient(timeout=15) as client:
                inst = self._installation_id or _env("GH_APP_INSTALLATION_ID")
                if not inst:
                    repo = feedback_repo()
                    r = await client.get(f"{GH_API}/repos/{repo}/installation", headers=headers)
                    r.raise_for_status()
                    inst = str(r.json()["id"])
                self._installation_id = inst
                r = await client.post(f"{GH_API}/app/installations/{inst}/access_tokens", headers=headers)
                r.raise_for_status()
                data = r.json()
            self._token = data["token"]
            try:
                self._exp = _dt.datetime.fromisoformat(data["expires_at"].replace("Z", "+00:00")).timestamp()
            except (KeyError, ValueError):
                self._exp = time.time() + 3000
            return self._token


AUTH = GitHubAuth()


async def gh(
    method: str,
    path: str,
    *,
    token: Optional[str] = None,
    json_body: Any = None,
    etag: Optional[str] = None,
    accept: str = "application/vnd.github+json",
    params: Optional[dict] = None,
) -> httpx.Response:
    headers = {"Accept": accept, "X-GitHub-Api-Version": "2022-11-28", "User-Agent": "opencelst-community"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    if etag:
        headers["If-None-Match"] = etag
    async with httpx.AsyncClient(timeout=20) as client:
        return await client.request(method, f"{GH_API}{path}", headers=headers, json=json_body, params=params)


async def _write_token() -> Optional[str]:
    try:
        return await AUTH.token()
    except Exception as e:  # noqa: BLE001
        log.warning("GitHub auth failed: %s", type(e).__name__)
        return None


_privacy_cache: dict[str, Any] = {"repo": None, "tok_fp": "", "private": False, "reason": "", "at": 0.0}


def _token_fingerprint(token: str) -> str:
    return hashlib.sha256((token or "").encode("utf-8")).hexdigest()[:12]


async def feedback_repo_is_private(token: str) -> bool:
    """隐私闸门：只有确认目标仓库 private=true 才允许同步。"""
    repo = feedback_repo()
    if not repo or not token:
        return False
    tok_fp = _token_fingerprint(token)
    c = _privacy_cache
    ttl = PRIVACY_TTL if c["private"] else PRIVACY_FAIL_TTL
    if c["repo"] == repo and c["tok_fp"] == tok_fp and time.time() - c["at"] < ttl:
        return bool(c["private"])
    private = False
    reason = ""
    try:
        r = await gh("GET", f"/repos/{repo}", token=token)
        if r.status_code == 200:
            private = r.json().get("private") is True
            reason = "ok" if private else "private=False"
        elif r.status_code in (403, 429) and (
            (r.headers.get("x-ratelimit-remaining") or "").strip() == "0"
            or "rate limit" in (r.text or "").lower()
        ):
            reason = "rate_limited"
        else:
            reason = f"status={r.status_code}"
    except Exception as e:  # noqa: BLE001
        reason = type(e).__name__
    if not private:
        log.error("FEEDBACK_REPO %s is not confirmed private (%s); refusing to sync feedback", repo, reason or "unknown")
    c.update(repo=repo, tok_fp=tok_fp, private=private, reason=reason, at=time.time())
    return private


# ---------------------------------------------------------------------------
# Changelog
# ---------------------------------------------------------------------------

_cl: dict[str, Any] = {
    "etag": None,
    "commits": None,
    "fetched": 0.0,
    "stale": False,
    "release_at": "",
    "release_fetched": 0.0,
}
_release_cache: dict[str, dict[str, Any]] = {
    "stable": {"data": None, "fetched": 0.0},
    "preview": {"data": None, "fetched": 0.0},
}
_rewrite_lock = asyncio.Lock()
_rewrite_state: dict[str, Any] = {"running": False, "attempts": {}}


def _slim_commit(c: dict) -> dict:
    commit = c.get("commit") or {}
    return {
        "sha": c.get("sha"),
        "parents": [{"sha": p.get("sha")} for p in (c.get("parents") or [])],
        "commit": {
            "message": commit.get("message", ""),
            "committer": {"date": (commit.get("committer") or {}).get("date", "")},
            "author": {"date": (commit.get("author") or {}).get("date", "")},
        },
    }


async def _read_token() -> Optional[str]:
    # 公开仓库只读：有 PAT 就用（5000/h），否则匿名（ETag 304 不计额度，10 分钟一次足够）
    return _pat_token()


async def _refresh_commits() -> None:
    if _cl["commits"] is None:
        disk = _read_json(CHANGELOG_COMMITS_FILE, {})
        _cl["commits"] = disk.get("commits") or []
        _cl["etag"] = disk.get("etag")
    if time.time() - _cl["fetched"] < CHANGELOG_TTL and _cl["commits"]:
        return
    repo = public_repo()
    token = await _read_token()
    try:
        r = await gh(
            "GET",
            f"/repos/{repo}/commits",
            token=token,
            etag=_cl["etag"] if _cl["commits"] else None,
            params={"sha": "main", "per_page": 100},
        )
        if r.status_code == 304:
            _cl.update(fetched=time.time(), stale=False)
            return
        r.raise_for_status()
        commits = [_slim_commit(c) for c in r.json()]
        for page in (2, 3):
            if len(commits) < 100 * (page - 1):
                break
            r2 = await gh(
                "GET", f"/repos/{repo}/commits", token=token, params={"sha": "main", "per_page": 100, "page": page}
            )
            if r2.status_code != 200:
                break
            batch = r2.json()
            commits.extend(_slim_commit(c) for c in batch)
            if len(batch) < 100:
                break
        _cl.update(commits=commits, etag=r.headers.get("etag"), fetched=time.time(), stale=False)
        _atomic_write(CHANGELOG_COMMITS_FILE, {"etag": _cl["etag"], "commits": commits, "at": _now_iso()})
    except Exception as e:  # noqa: BLE001
        log.warning("changelog fetch failed: %s", e)
        _cl.update(fetched=time.time() - CHANGELOG_TTL + 60, stale=True)  # 1 分钟后重试


def _resolve_release_mirror_base() -> str:
    explicit = (
        os.environ.get("R2_RELEASE_PUBLIC_BASE_URL", "").strip()
        or os.environ.get("R2_PUBLIC_BASE_URL", "").strip()
    ).rstrip("/")
    if not explicit.startswith("https://"):
        return ""
    try:
        client = r2_storage.R2StorageClient.from_env_for_releases()
        if client.has_public_mirror():
            return client.public_base_url
    except Exception:  # noqa: BLE001
        pass
    return ""


def _local_release_mirror_enabled() -> bool:
    if os.environ.get("VPS_LOCAL_RELEASE_MIRROR", "0").strip().lower() in ("1", "true", "yes"):
        return True
    return not bool(_resolve_release_mirror_base())


def _sha256_file_sync(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        while True:
            chunk = fh.read(1024 * 1024)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def _list_disk_release_tags() -> list[str]:
    if not RELEASES_MIRROR_DIR.is_dir():
        return []
    return sorted(
        child.name
        for child in RELEASES_MIRROR_DIR.iterdir()
        if child.is_dir() and _SAFE_RELEASE_SEG_RE.match(child.name)
    )


def _prune_stale_release_mirror_dirs() -> list[str]:
    """Keep only the active stable and preview tag directories in RELEASES_MIRROR_DIR."""
    stable_info = _release_cache["stable"].get("data")
    preview_info = _release_cache["preview"].get("data")
    stable_tag = str(stable_info.get("tag_name") or "").strip() if isinstance(stable_info, dict) else ""
    preview_tag = str(preview_info.get("tag_name") or "").strip() if isinstance(preview_info, dict) else ""
    if not stable_tag or not preview_tag:
        return []
    keep = {stable_tag, preview_tag}
    removed: list[str] = []
    if not RELEASES_MIRROR_DIR.is_dir():
        return removed
    for child in list(RELEASES_MIRROR_DIR.iterdir()):
        if child.is_dir() and child.name not in keep:
            shutil.rmtree(child, ignore_errors=True)
            removed.append(child.name)
            log.info("pruned stale release mirror dir: %s", child.name)
    return removed


def _release_mirror_needs_sync(channel: str) -> bool:
    if not _local_release_mirror_enabled():
        return False
    if not _autosync_enabled() or not RELEASES_MIRROR_DIR.is_dir():
        return False
    info = _release_cache.get(channel, {}).get("data")
    if not isinstance(info, dict):
        return False
    tag = str(info.get("tag_name") or "").strip()
    if not tag or not _SAFE_RELEASE_SEG_RE.match(tag):
        return False
    tag_dir = RELEASES_MIRROR_DIR / tag
    for item in info.get("assets_list") or []:
        if not isinstance(item, dict):
            continue
        name = str(item.get("name") or "").strip()
        if not name or not _SAFE_RELEASE_SEG_RE.match(name):
            continue
        dest = tag_dir / name
        expected_size = int(item.get("size") or 0)
        if not dest.is_file() or (expected_size > 0 and dest.stat().st_size != expected_size):
            return True
    stable_info = _release_cache["stable"].get("data")
    preview_info = _release_cache["preview"].get("data")
    s_tag = str(stable_info.get("tag_name") or "").strip() if isinstance(stable_info, dict) else ""
    p_tag = str(preview_info.get("tag_name") or "").strip() if isinstance(preview_info, dict) else ""
    if s_tag and p_tag:
        keep = {s_tag, p_tag}
        if any(t not in keep for t in _list_disk_release_tags()):
            return True
    return False


async def _fetch_channel_release_raw(channel: str, token: Optional[str]) -> Optional[dict[str, Any]]:
    repo = public_repo()
    if channel == "preview":
        r = await gh("GET", f"/repos/{repo}/releases/tags/preview", token=token)
        if r.status_code == 200:
            cand = r.json()
            if core.is_preview_release(cand):
                return cand
        if r.status_code in (200, 404):
            r2 = await gh("GET", f"/repos/{repo}/releases", token=token, params={"per_page": 30})
            if r2.status_code == 200:
                picked = core.pick_latest_preview_release(r2.json())
                return dict(picked) if isinstance(picked, dict) else None
        return None

    r = await gh("GET", f"/repos/{repo}/releases/latest", token=token)
    if r.status_code == 200:
        cand = r.json()
        if core.is_stable_release(cand) and core._has_native_asset(cand):
            return cand
    if r.status_code in (200, 404):
        r2 = await gh("GET", f"/repos/{repo}/releases", token=token, params={"per_page": 30})
        if r2.status_code == 200:
            picked = core.pick_latest_stable_release(r2.json())
            return dict(picked) if isinstance(picked, dict) else None
    return None


async def _purge_cf_release_urls(urls: list[str]) -> bool:
    cf_token = _env("CF_API_TOKEN")
    cf_zone = _env("CF_ZONE_ID")
    clean = [u for u in dict.fromkeys(urls) if u.startswith("https://")]
    if not clean or not cf_token or not cf_zone:
        return False
    ok = True
    try:
        async with httpx.AsyncClient(timeout=20.0) as client:
            for i in range(0, len(clean), 30):
                batch = clean[i : i + 30]
                resp = await client.post(
                    f"https://api.cloudflare.com/client/v4/zones/{cf_zone}/purge_cache",
                    headers={"Authorization": f"Bearer {cf_token}", "Content-Type": "application/json"},
                    json={"files": batch},
                )
                if resp.status_code != 200 or not (resp.json() or {}).get("success"):
                    log.warning("CF release purge failed: status=%s", resp.status_code)
                    ok = False
    except Exception as exc:  # noqa: BLE001
        log.warning("CF release purge error: %s", exc)
        ok = False
    return ok


def _sync_r2_release_mirrors_sync(force: bool = False) -> None:
    tools_dir = ROOT_DIR / "tools"
    if not (tools_dir / "mirror_release_to_r2.py").is_file():
        return
    import sys

    if str(tools_dir) not in sys.path:
        sys.path.insert(0, str(tools_dir))
    import mirror_release_to_r2 as mr2  # type: ignore

    r2_client = mr2.StdlibR2MirrorClient.from_env()
    if not r2_client.is_configured():
        return
    gh_token = _pat_token() or ""
    cf_token = _env("CF_API_TOKEN")
    cf_zone = _env("CF_ZONE_ID")
    repo = public_repo()
    manifests: dict[str, dict[str, Any]] = {}
    tags: dict[str, str] = {}
    missing_channels: set[str] = set()
    for ch in ("stable", "preview"):
        try:
            m = mr2.sync_github_release(
                client=r2_client,
                repo=repo,
                channel=ch,
                gh_token=gh_token,
                verify_public=bool(r2_client.public_base_url),
                purge_cf=bool(cf_token and cf_zone),
                cf_api_token=cf_token,
                cf_zone_id=cf_zone,
                prune_stale=False,
                skip_unchanged=not force,
            )
            manifests[ch] = m
            t = str(m.get("tag_name") or "").strip()
            if t:
                tags[ch] = t
        except mr2.ChannelNotFoundError:
            missing_channels.add(ch)
            log.info("R2 release channel absent on GitHub: %s", ch)
        except Exception as exc:  # noqa: BLE001
            log.warning("R2 release sync failed for %s: %s", ch, exc)
    all_channels_resolved = (set(tags.keys()) | missing_channels) == {"stable", "preview"}
    if tags and all_channels_resolved:
        for ch in ("stable", "preview"):
            if ch not in tags:
                continue
            other_ch = "preview" if ch == "stable" else "stable"
            uploaded = [
                str(a.get("name") or "").strip()
                for a in (manifests[ch].get("assets") or [])
                if isinstance(a, dict) and a.get("name")
            ]
            mr2.prune_release_mirror(
                r2_client,
                current_tag=tags[ch],
                current_channel=ch,
                uploaded_names=uploaded,
                keep_tags=([tags[other_ch]] if other_ch in tags else []),
                allow_prune_missing_other=(other_ch in missing_channels),
                purge_cf=bool(cf_token and cf_zone),
                cf_api_token=cf_token,
                cf_zone_id=cf_zone,
            )


async def sync_release_mirrors(force: bool = False) -> dict[str, Any]:
    """Serialize low-memory sync of latest official stable + latest preview installers and prune old tags."""
    async with _release_mirror_sync_lock:
        now = time.time()
        token = await _read_token()
        downloaded: list[str] = []
        pruned_files: list[str] = []
        pruned_tags: list[str] = []
        resolved_tags: dict[str, str] = {}
        channel_ok: dict[str, bool] = {"stable": False, "preview": False}
        purge_urls: list[str] = []
        errors: list[str] = []

        if not _local_release_mirror_enabled():
            r2_base = _resolve_release_mirror_base()
            for ch in ("stable", "preview"):
                try:
                    rel = await _fetch_channel_release_raw(ch, token)
                except Exception as exc:  # noqa: BLE001
                    err_msg = f"fetch {ch} failed: {type(exc).__name__}"
                    log.warning("release mirror %s", err_msg)
                    errors.append(err_msg)
                    continue
                if not isinstance(rel, dict):
                    continue
                tag = str(rel.get("tag_name") or "").strip()
                if not tag or not _SAFE_RELEASE_SEG_RE.match(tag) or ".." in tag:
                    errors.append(f"invalid {ch} tag: {tag!r}")
                    continue
                resolved_tags[ch] = tag
                if ch == "stable":
                    _cl["release_at"] = core.effective_release_time(rel)
                    _cl["release_fetched"] = now
                _release_cache[ch] = {
                    "data": core.summarize_release(
                        rel,
                        channel=ch,
                        mirror_base_url=r2_base,
                        local_mirror_root=RELEASES_MIRROR_DIR,
                    ),
                    "fetched": now,
                }
            if RELEASES_MIRROR_DIR.is_dir():
                for child in list(RELEASES_MIRROR_DIR.iterdir()):
                    if child.is_dir():
                        shutil.rmtree(child, ignore_errors=True)
                        pruned_tags.append(child.name)
                        log.info("release mirror (R2-only) removed leftover local dir: %s", child.name)
            try:
                await asyncio.to_thread(_sync_r2_release_mirrors_sync, force)
            except Exception as exc:  # noqa: BLE001
                err_msg = f"r2 sync error: {type(exc).__name__}: {exc}"
                log.warning("release mirror %s", err_msg)
                errors.append(err_msg)
            _release_mirror_state.update(
                {
                    "last_sync_at": _now_iso(),
                    "stable_tag": resolved_tags.get("stable", ""),
                    "preview_tag": resolved_tags.get("preview", ""),
                    "pruned_tags": pruned_tags,
                    "pruned_files": pruned_files,
                    "last_error": "; ".join(errors[:5]),
                }
            )
            return {
                "ok": not errors,
                "stable_tag": resolved_tags.get("stable", ""),
                "preview_tag": resolved_tags.get("preview", ""),
                "downloaded": [],
                "pruned_files": [],
                "pruned_tags": pruned_tags,
                "errors": errors,
                "r2_only": True,
            }

        try:
            RELEASES_MIRROR_DIR.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            msg = f"mkdir failed: {exc}"
            _release_mirror_state["last_error"] = msg
            return {
                "ok": False,
                "stable_tag": "",
                "preview_tag": "",
                "downloaded": [],
                "pruned_files": [],
                "pruned_tags": [],
                "error": msg,
            }

        for ch in ("stable", "preview"):
            try:
                rel = await _fetch_channel_release_raw(ch, token)
            except Exception as exc:  # noqa: BLE001
                err_msg = f"fetch {ch} failed: {type(exc).__name__}"
                log.warning("release mirror %s", err_msg)
                errors.append(err_msg)
                continue
            if not isinstance(rel, dict):
                continue
            tag = str(rel.get("tag_name") or "").strip()
            if not tag or not _SAFE_RELEASE_SEG_RE.match(tag) or ".." in tag:
                errors.append(f"invalid {ch} tag: {tag!r}")
                continue
            resolved_tags[ch] = tag
            tag_dir = RELEASES_MIRROR_DIR / tag
            tag_dir.mkdir(parents=True, exist_ok=True)
            keep_names: set[str] = set()
            ok = True

            for asset in rel.get("assets") or []:
                if not isinstance(asset, dict):
                    continue
                name = str(asset.get("name") or "").strip()
                url = str(asset.get("browser_download_url") or "").strip()
                if (
                    not name
                    or not url.startswith("https://")
                    or not core._NATIVE_ASSET_EXT_RE.search(name)
                    or not _SAFE_RELEASE_SEG_RE.match(name)
                    or ".." in name
                ):
                    continue
                keep_names.add(name)
                dest = tag_dir / name
                expected_size = int(asset.get("size") or 0)
                digest_raw = str(asset.get("digest") or "").strip()
                expected_sha = digest_raw[7:].lower() if digest_raw.lower().startswith("sha256:") else ""

                up_to_date = False
                if dest.is_file() and (expected_size <= 0 or dest.stat().st_size == expected_size):
                    if expected_sha:
                        actual_sha = await asyncio.to_thread(_sha256_file_sync, dest)
                        up_to_date = actual_sha.lower() == expected_sha
                    else:
                        up_to_date = True
                if up_to_date:
                    continue

                tmp_path = dest.with_suffix(dest.suffix + ".part")
                try:
                    hasher = hashlib.sha256()
                    dl_headers = {"User-Agent": "OpenCELST-Release-Mirror/1.0"}
                    if token:
                        dl_headers["Authorization"] = f"Bearer {token}"
                    async with httpx.AsyncClient(follow_redirects=True, timeout=180.0) as client:
                        async with client.stream("GET", url, headers=dl_headers) as resp:
                            if resp.status_code != 200:
                                raise RuntimeError(f"upstream HTTP {resp.status_code}")
                            with tmp_path.open("wb") as fh:
                                async for chunk in resp.aiter_bytes(chunk_size=1024 * 256):
                                    hasher.update(chunk)
                                    fh.write(chunk)
                    actual_size = tmp_path.stat().st_size
                    if actual_size <= 0:
                        raise RuntimeError("downloaded empty file")
                    if expected_sha and hasher.hexdigest().lower() != expected_sha:
                        raise RuntimeError("sha256 mismatch")
                    os.replace(tmp_path, dest)
                    try:
                        os.chmod(dest, 0o644)
                    except OSError:
                        pass
                    downloaded.append(f"{tag}/{name}")
                    q_tag = quote(tag, safe="-_.~")
                    q_name = quote(name, safe="-_.~")
                    purge_urls.append(f"https://api.opencelst.cv/releases/{q_tag}/{q_name}")
                    purge_urls.append(f"https://opencelst.cv/releases/{q_tag}/{q_name}")
                    log.info("release mirror synced %s/%s (%d bytes)", tag, name, actual_size)
                except Exception as exc:  # noqa: BLE001
                    ok = False
                    errors.append(f"{tag}/{name}: {exc}")
                    log.warning("release mirror download failed (%s/%s): %s", tag, name, exc)
                    try:
                        if tmp_path.exists():
                            tmp_path.unlink()
                    except OSError:
                        pass

            channel_ok[ch] = ok and bool(keep_names)
            if channel_ok[ch]:
                for existing in list(tag_dir.iterdir()):
                    if existing.is_file() and existing.name not in keep_names:
                        try:
                            existing.unlink(missing_ok=True)
                            pruned_files.append(f"{tag}/{existing.name}")
                            log.info("release mirror pruned stale file %s/%s", tag, existing.name)
                        except OSError:
                            pass
                if ch == "stable":
                    _cl["release_at"] = core.effective_release_time(rel)
                    _cl["release_fetched"] = now
                _release_cache[ch] = {
                    "data": core.summarize_release(
                        rel,
                        channel=ch,
                        mirror_base_url=_resolve_release_mirror_base(),
                        local_mirror_root=RELEASES_MIRROR_DIR,
                    ),
                    "fetched": now,
                }
                purge_urls.append(f"https://api.opencelst.cv/api/community/release?channel={ch}")

        # Strictly keep ONLY latest stable + latest preview when BOTH channels succeeded cleanly
        if channel_ok["stable"] and channel_ok["preview"]:
            keep_dirs = {resolved_tags["stable"], resolved_tags["preview"]}
            for child in list(RELEASES_MIRROR_DIR.iterdir()):
                if child.is_dir() and child.name not in keep_dirs:
                    shutil.rmtree(child, ignore_errors=True)
                    pruned_tags.append(child.name)
                    log.info("release mirror pruned old tag dir: %s", child.name)

        # Optional R2 mirror sync when R2 release mirror is configured
        try:
            r2_cli = r2_storage.R2StorageClient.from_env_for_releases()
            if r2_cli.has_public_mirror() and (force or downloaded or pruned_files or pruned_tags):
                await asyncio.to_thread(_sync_r2_release_mirrors_sync, force)
        except Exception as exc:  # noqa: BLE001
            log.warning("optional R2 mirror sync error: %s", exc)

        if (downloaded or pruned_files or pruned_tags) and purge_urls:
            await _purge_cf_release_urls(purge_urls)

        _release_mirror_state.update(
            {
                "last_sync_at": _now_iso(),
                "stable_tag": resolved_tags.get("stable", ""),
                "preview_tag": resolved_tags.get("preview", ""),
                "pruned_tags": pruned_tags,
                "pruned_files": pruned_files,
                "last_error": "; ".join(errors[:5]),
            }
        )
        return {
            "ok": channel_ok["stable"] and channel_ok["preview"],
            "stable_tag": resolved_tags.get("stable", ""),
            "preview_tag": resolved_tags.get("preview", ""),
            "downloaded": downloaded,
            "pruned_files": pruned_files,
            "pruned_tags": pruned_tags,
            "errors": errors,
        }


def _schedule_release_mirror_sync(*, force: bool = False) -> None:
    global _release_mirror_sync_task
    if _release_mirror_sync_task is not None and not _release_mirror_sync_task.done():
        return
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        return
    task = loop.create_task(sync_release_mirrors(force=force))
    _release_mirror_sync_task = task
    _webhook_tasks.add(task)
    task.add_done_callback(_webhook_tasks.discard)


async def _release_mirror_sync_loop() -> None:
    try:
        await asyncio.sleep(15.0)
        while True:
            try:
                res = await sync_release_mirrors(force=False)
                if res.get("downloaded") or res.get("pruned_tags") or res.get("pruned_files"):
                    log.info("release mirror auto-sync: %s", res)
            except Exception as exc:  # noqa: BLE001
                log.warning("release mirror auto-sync error: %s", type(exc).__name__)
            await asyncio.sleep(max(60.0, RELEASE_SYNC_INTERVAL))
    except asyncio.CancelledError:
        return


async def _refresh_release(force: bool = False) -> None:
    now = time.time()
    cached = _release_cache["stable"]
    if not force and now - _cl["release_fetched"] < RELEASE_TTL and cached["data"] is not None:
        return
    if force and now - cached["fetched"] < FORCE_RELEASE_COOLDOWN and cached["data"] is not None:
        return
    try:
        token = await _read_token()
        chosen = await _fetch_channel_release_raw("stable", token)
        if chosen is not None:
            _cl["release_at"] = core.effective_release_time(chosen)
            _release_cache["stable"] = {
                "data": core.summarize_release(
                    chosen,
                    channel="stable",
                    mirror_base_url=_resolve_release_mirror_base(),
                    local_mirror_root=RELEASES_MIRROR_DIR,
                ),
                "fetched": now,
            }
            if _release_mirror_needs_sync("stable"):
                _schedule_release_mirror_sync(force=False)
        _cl["release_fetched"] = now
    except Exception:  # noqa: BLE001
        _cl["release_fetched"] = now - RELEASE_TTL + 120


async def _refresh_preview_release(force: bool = False) -> None:
    now = time.time()
    cached = _release_cache["preview"]
    if not force and now - cached["fetched"] < RELEASE_TTL and cached["data"] is not None:
        return
    if force and now - cached["fetched"] < FORCE_RELEASE_COOLDOWN and cached["data"] is not None:
        return
    try:
        token = await _read_token()
        chosen = await _fetch_channel_release_raw("preview", token)
        if chosen is not None:
            _release_cache["preview"] = {
                "data": core.summarize_release(
                    chosen,
                    channel="preview",
                    mirror_base_url=_resolve_release_mirror_base(),
                    local_mirror_root=RELEASES_MIRROR_DIR,
                ),
                "fetched": now,
            }
            if _release_mirror_needs_sync("preview"):
                _schedule_release_mirror_sync(force=False)
    except Exception:  # noqa: BLE001
        if cached["data"] is not None:
            _release_cache["preview"]["fetched"] = now - RELEASE_TTL + 120


def _find_release_asset_entry(tag: str, filename: str) -> Optional[dict[str, Any]]:
    candidates: tuple[str, ...] = ("stable",) if tag == "latest" else ("preview", "stable")
    for ch in candidates:
        info = _release_cache[ch].get("data")
        if not isinstance(info, dict):
            continue
        info_tag = str(info.get("tag_name") or "").strip()
        if tag != "latest" and info_tag != tag:
            continue
        for item in info.get("assets_list") or []:
            if isinstance(item, dict) and str(item.get("name") or "").strip() == filename:
                return item
    return None


@router.get("/release/download/{tag}/{filename}")
@router.head("/release/download/{tag}/{filename}")
async def download_release_mirror(tag: str, filename: str, request: Request):
    clean_tag = (tag or "").strip()
    clean_name = (filename or "").strip()
    if (
        not _SAFE_RELEASE_SEG_RE.match(clean_tag)
        or not _SAFE_RELEASE_SEG_RE.match(clean_name)
        or ".." in clean_tag
        or ".." in clean_name
    ):
        return _err("无效的下载路径", 400)

    entry = _find_release_asset_entry(clean_tag, clean_name)
    if entry is None:
        if clean_tag == "latest":
            await _refresh_release(force=False)
        else:
            await _refresh_preview_release(force=False)
            await _refresh_release(force=False)
        entry = _find_release_asset_entry(clean_tag, clean_name)
    if entry is None:
        return _err("未找到对应的安装包资源", 404)

    gh_url = str(entry.get("fallback_download_url") or "").strip()
    if not gh_url.startswith("https://"):
        return _err("安装包源地址无效", 404)

    resolved_tag = clean_tag
    if clean_tag == "latest":
        stable_info = _release_cache["stable"].get("data")
        if isinstance(stable_info, dict) and str(stable_info.get("tag_name") or "").strip():
            resolved_tag = str(stable_info.get("tag_name") or "").strip()

    r2_base = _resolve_release_mirror_base()
    if r2_base:
        q_tag = quote(resolved_tag, safe="-_.~")
        q_name = quote(clean_name, safe="-_.~")
        return RedirectResponse(url=f"{r2_base}/releases/{q_tag}/{q_name}", status_code=302)

    dest = RELEASES_MIRROR_DIR / resolved_tag / clean_name
    expected_size = int(entry.get("size") or 0)
    digest_raw = str(entry.get("digest") or "").strip()
    expected_sha = digest_raw[7:].lower() if digest_raw.lower().startswith("sha256:") else ""

    def _headers() -> dict[str, str]:
        return {
            "Content-Disposition": f'attachment; filename="{clean_name}"',
            "Cache-Control": "public, max-age=300",
            "Access-Control-Allow-Origin": "*",
            "X-Content-Type-Options": "nosniff",
        }

    is_head = (getattr(request, "method", "GET") or "GET").upper() == "HEAD"

    if dest.is_file() and (expected_size <= 0 or dest.stat().st_size == expected_size):
        if is_head:
            hdrs = _headers()
            hdrs["Content-Length"] = str(dest.stat().st_size)
            return Response(status_code=200, headers=hdrs)
        return FileResponse(path=str(dest), filename=clean_name, headers=_headers())

    if is_head:
        return RedirectResponse(url=gh_url, status_code=302)

    if os.environ.get("VPS_LOCAL_RELEASE_MIRROR", "0").strip().lower() not in ("1", "true", "yes"):
        return RedirectResponse(url=gh_url, status_code=302)

    lock_key = f"{resolved_tag}/{clean_name}"
    if len(_release_dl_locks) > 16:
        for k in list(_release_dl_locks.keys()):
            if k != lock_key and not _release_dl_locks[k].locked():
                _release_dl_locks.pop(k, None)
    lock = _release_dl_locks.setdefault(lock_key, asyncio.Lock())
    async with lock:
        if dest.is_file() and (expected_size <= 0 or dest.stat().st_size == expected_size):
            return FileResponse(path=str(dest), filename=clean_name, headers=_headers())
        try:
            dest.parent.mkdir(parents=True, exist_ok=True)
            tmp_path = dest.with_suffix(dest.suffix + ".part")
            hasher = hashlib.sha256()
            dl_headers = {"User-Agent": "OpenCELST-Release-Mirror/1.0"}
            token = await _read_token()
            if token:
                dl_headers["Authorization"] = f"Bearer {token}"
            async with httpx.AsyncClient(follow_redirects=True, timeout=180.0) as client:
                async with client.stream("GET", gh_url, headers=dl_headers) as resp:
                    if resp.status_code != 200:
                        raise RuntimeError(f"upstream HTTP {resp.status_code}")
                    with tmp_path.open("wb") as fh:
                        async for chunk in resp.aiter_bytes(chunk_size=1024 * 256):
                            hasher.update(chunk)
                            fh.write(chunk)
            if expected_sha and hasher.hexdigest().lower() != expected_sha:
                tmp_path.unlink(missing_ok=True)
                raise RuntimeError("sha256 mismatch")
            os.replace(tmp_path, dest)
            try:
                os.chmod(dest, 0o644)
            except OSError:
                pass
            _prune_stale_release_mirror_dirs()
            return FileResponse(path=str(dest), filename=clean_name, headers=_headers())
        except Exception as exc:  # noqa: BLE001
            log.warning("release mirror cache fallback to GitHub (%s/%s): %s", clean_tag, clean_name, exc)
            try:
                tmp_path = dest.with_suffix(dest.suffix + ".part")
                if tmp_path.exists():
                    tmp_path.unlink()
            except OSError:
                pass
            return RedirectResponse(url=gh_url, status_code=302)
        finally:
            if not lock.locked():
                _release_dl_locks.pop(lock_key, None)


@router.get("/release")
async def get_release(
    channel: str = Query("stable", max_length=16),
    force: bool = Query(False),
):
    raw_ch = (channel or "").strip().lower()
    ch = "preview" if raw_ch in ("preview", "alpha") else "stable"
    if ch == "preview":
        await _refresh_preview_release(force=force)
    else:
        await _refresh_release(force=force)
    info = _release_cache[ch]["data"]
    if info is None:
        return _err("暂时无法获取最新版本信息，请稍后重试", 503)
    return _json(
        {"ok": True, **info},
        cache="no-store" if force else "public, max-age=60, s-maxage=300",
    )


async def _rewrite_pending(entries: list[dict]) -> None:
    """后台：把尚未改写的条目分批交给星火（单链路）。"""
    spec = llm_failover.resolve_spark_provider()
    if spec is None:
        return
    async with _rewrite_lock:
        _rewrite_state["running"] = True
        try:
            done = _read_json(CHANGELOG_ZH_FILE, {})
            attempts = _rewrite_state["attempts"]
            todo = [
                e for e in entries if e["sha"] not in done and attempts.get(e["sha"], 0) < SPARK_MAX_ATTEMPTS
            ]
            for i in range(0, min(len(todo), SPARK_BATCH * 5), SPARK_BATCH):
                batch = todo[i : i + SPARK_BATCH]
                for e in batch:
                    attempts[e["sha"]] = attempts.get(e["sha"], 0) + 1
                try:
                    raw = await llm_failover.call_openai_compat(
                        spec,
                        prompt_text=core.build_spark_rewrite_prompt(batch),
                        system_text=core.SPARK_REWRITE_SYSTEM,
                        temperature=0.2,
                        timeout=90.0,
                    )
                except Exception as e:  # noqa: BLE001
                    log.warning("spark changelog rewrite failed: %s", llm_failover.sanitize_error_text(str(e)))
                    break
                got = core.parse_spark_rewrite(raw, batch)
                if got:
                    done.update(got)
                    _atomic_write(CHANGELOG_ZH_FILE, done)
        finally:
            _rewrite_state["running"] = False


def _schedule_rewrite(entries: list[dict]) -> None:
    if _rewrite_state["running"] or llm_failover.resolve_spark_provider() is None:
        return
    done = _read_json(CHANGELOG_ZH_FILE, {})
    attempts = _rewrite_state["attempts"]
    if any(e["sha"] not in done and attempts.get(e["sha"], 0) < SPARK_MAX_ATTEMPTS for e in entries):
        asyncio.get_running_loop().create_task(_rewrite_pending(entries))


@router.get("/changelog")
async def get_changelog(
    days: int = Query(30, ge=1, le=3650),
    before: str = Query("", max_length=10),
):
    await asyncio.gather(_refresh_commits(), _refresh_release())
    entries = core.extract_entries(_cl["commits"] or [])
    _schedule_rewrite(entries)
    rewrites = _read_json(CHANGELOG_ZH_FILE, {})
    overrides = _read_json(OVERRIDES_FILE, {})
    if not isinstance(overrides, dict):
        overrides = {}
    shown = core.apply_overrides(entries, rewrites, overrides)
    all_grouped = core.group_changelog(shown, _cl["release_at"])
    grouped = [d for d in all_grouped if d["date"] < before] if before else all_grouped
    page = grouped[:days]
    spark_ready = llm_failover.resolve_spark_provider() is not None
    attempts = _rewrite_state["attempts"]
    pending = (
        sum(1 for e in shown if e["source"] == "raw" and attempts.get(e["sha"], 0) < SPARK_MAX_ATTEMPTS)
        if spark_ready
        else 0
    )
    cache_hdr = (
        "public, max-age=10, s-maxage=15"
        if (pending > 0 or _cl["stale"])
        else "public, max-age=60, s-maxage=300, stale-while-revalidate=600"
    )
    return _json(
        {
            "ok": True,
            "days": page,
            "has_more": len(grouped) > len(page),
            "total_days": len(all_grouped),
            "earliest_date": all_grouped[-1]["date"] if all_grouped else "",
            "latest_date": all_grouped[0]["date"] if all_grouped else "",
            "released_at": _cl["release_at"],
            "stale": bool(_cl["stale"]),
            "rewrite_pending": pending,
            "updated_at": _now_iso(),
        },
        cache=cache_hdr,
    )


# ---------------------------------------------------------------------------
# 私密反馈
# ---------------------------------------------------------------------------

_thread_cache: dict[str, tuple[float, Any]] = {}
_ticket_locks: dict[str, asyncio.Lock] = {}
_bg_sync_task: Optional[asyncio.Task] = None
_webhook_tasks: set[asyncio.Task] = set()


def _record_path(ticket: str) -> Path:
    return FEEDBACK_DIR / f"{ticket}.json"


def _load_record(ticket: str) -> Optional[dict]:
    if not core.TICKET_RE.match(ticket or ""):
        return None
    rec = _read_json(_record_path(ticket), None)
    return rec if isinstance(rec, dict) else None


def _save_record(rec: dict) -> None:
    _atomic_write(_record_path(rec["ticket"]), rec, private=True)


async def _turnstile_ok(token: str, ip: str) -> bool:
    secret = _env("TURNSTILE_SECRET")
    if not secret:
        return True  # 未开通 Turnstile 时仅靠限流 + 蜜罐（见 DEPLOY 文档，生产必须配置）
    if not token:
        return False
    try:
        async with httpx.AsyncClient(timeout=10) as client:
            r = await client.post(
                "https://challenges.cloudflare.com/turnstile/v0/siteverify",
                data={"secret": secret, "response": token, "remoteip": ip},
            )
        return bool(r.json().get("success"))
    except Exception:  # noqa: BLE001
        return False


def _ticket_lock(ticket: str) -> asyncio.Lock:
    lock = _ticket_locks.get(ticket)
    if lock is None:
        lock = asyncio.Lock()
        _ticket_locks[ticket] = lock
    return lock


def _iter_feedback_files() -> list[Path]:
    if not FEEDBACK_DIR.is_dir():
        return []
    return sorted(p for p in FEEDBACK_DIR.iterdir() if p.is_file() and p.suffix == ".json" and core.TICKET_RE.match(p.stem))


def count_pending_feedback() -> int:
    count = 0
    for path in _iter_feedback_files():
        rec = _read_json(path, None)
        if isinstance(rec, dict) and rec.get("sync") == "pending":
            count += 1
    return count


async def _find_existing_issue_number(repo: str, token: str, ticket: str) -> Optional[int]:
    """在创建新 issue 前先按工单号查找已有 issue，避免重复建单。"""
    try:
        r = await gh(
            "GET",
            f"/repos/{repo}/issues",
            token=token,
            params={"state": "all", "per_page": 100, "sort": "updated", "direction": "desc"},
        )
        if r.status_code == 200:
            items = r.json()
            if isinstance(items, list):
                found = core.find_matching_issue_number(items, ticket)
                if found is not None:
                    return found
                if len(items) == 100:
                    rs = await gh(
                        "GET",
                        "/search/issues",
                        token=token,
                        params={"q": f'repo:{repo} "{ticket}" is:issue', "per_page": 5},
                    )
                    if rs.status_code == 200:
                        s_items = (rs.json() or {}).get("items") or []
                        return core.find_matching_issue_number(s_items, ticket)
    except Exception as e:  # noqa: BLE001
        log.warning("feedback existing-issue lookup failed for %s: %s", ticket, type(e).__name__)
    return None


async def _fetch_github_thread(repo: str, token: str, issue_number: int) -> tuple[Optional[dict], Optional[list]]:
    try:
        ri, rc = await asyncio.gather(
            gh("GET", f"/repos/{repo}/issues/{issue_number}", token=token),
            gh(
                "GET",
                f"/repos/{repo}/issues/{issue_number}/comments",
                token=token,
                accept="application/vnd.github.full+json",
                params={"per_page": 100},
            ),
        )
        issue = ri.json() if ri.status_code == 200 else None
        comments = rc.json() if rc.status_code == 200 else None
        return (issue if isinstance(issue, dict) else None, comments if isinstance(comments, list) else None)
    except Exception as e:  # noqa: BLE001
        log.warning("feedback thread fetch failed for issue #%s: %s", issue_number, type(e).__name__)
        return None, None


def _snapshot_changed(old_snap: Any, new_snap: Optional[dict]) -> bool:
    if not new_snap:
        return False
    if not isinstance(old_snap, dict):
        return True
    return (old_snap.get("issue") != new_snap.get("issue")) or (old_snap.get("comments") != new_snap.get("comments"))


def _merge_record_state(base: dict, latest: Optional[dict]) -> dict:
    if not isinstance(latest, dict):
        return base
    if not base.get("issue_number") and latest.get("issue_number"):
        base["issue_number"] = latest["issue_number"]
    if not base.get("github_snapshot") and latest.get("github_snapshot"):
        base["github_snapshot"] = latest["github_snapshot"]
    return base


async def _sync_record_unlocked(rec: dict) -> dict:
    """把本地记录同步到私有仓库 issue（幂等，调用方需持有 _ticket_lock）。"""
    latest = _load_record(rec.get("ticket", ""))
    rec = _merge_record_state(rec, latest)
    if not feedback_repo():
        rec["sync"] = "local_only"
        return rec
    token = await _write_token()
    if not token or not await feedback_repo_is_private(token):
        rec["sync"] = "pending"
        return rec
    repo = feedback_repo()
    ticket = rec.get("ticket", "")
    try:
        if not rec.get("issue_number"):
            existing_num = await _find_existing_issue_number(repo, token, ticket)
            if existing_num is not None:
                rec["issue_number"] = existing_num
                log.info("reconciled feedback %s -> issue #%s", ticket, existing_num)
            else:
                label = core.FEEDBACK_CATEGORIES[rec["category"]][1]
                labels = [label, "from-web"] + (["needs-review"] if rec.get("url_count", 0) > 3 else [])
                body = {"title": core.format_issue_title(rec), "body": core.format_issue_body(rec), "labels": labels}
                r = await gh("POST", f"/repos/{repo}/issues", token=token, json_body=body)
                if r.status_code == 422:
                    body.pop("labels")
                    r = await gh("POST", f"/repos/{repo}/issues", token=token, json_body=body)
                r.raise_for_status()
                rec["issue_number"] = r.json()["number"]
        left = []
        for rep in rec.get("local_replies") or []:
            r = await gh(
                "POST",
                f"/repos/{repo}/issues/{rec['issue_number']}/comments",
                token=token,
                json_body={"body": core.format_user_reply(rec, rep["text"])},
            )
            if r.status_code >= 300:
                log.warning("feedback reply sync failed for %s: status=%s", ticket, r.status_code)
                left.append(rep)
        rec["local_replies"] = left
        rec["sync"] = "synced" if not left else "pending"
        if rec["sync"] == "synced" and rec.get("issue_number"):
            issue, comments = await _fetch_github_thread(repo, token, rec["issue_number"])
            if issue is not None:
                snap = core.compact_github_snapshot(issue, comments, _now_iso())
                if snap is not None:
                    rec["github_snapshot"] = snap
            _thread_cache.pop(ticket, None)
    except httpx.HTTPStatusError as e:
        log.warning("feedback sync failed for %s: status=%s", ticket, e.response.status_code)
        rec["sync"] = "pending"
    except Exception as e:  # noqa: BLE001
        log.warning("feedback sync failed for %s: %s", ticket, type(e).__name__)
        rec["sync"] = "pending"
    return rec


async def _sync_record(rec: dict) -> dict:
    """把本地记录同步到私有仓库 issue（按工单串行化，防并发重复建单）。"""
    ticket = rec.get("ticket", "")
    if not ticket:
        return await _sync_record_unlocked(rec)
    async with _ticket_lock(ticket):
        return await _sync_record_unlocked(rec)


async def sync_all_pending_feedback() -> dict[str, int]:
    """扫描本地待同步工单并尝试补同步到 GitHub 私有仓库。"""
    checked = synced = pending = 0
    if not feedback_repo():
        return {"checked": 0, "synced": 0, "pending": count_pending_feedback()}
    for path in _iter_feedback_files():
        rec = _read_json(path, None)
        if not isinstance(rec, dict) or not rec.get("ticket"):
            continue
        if rec.get("sync") != "pending" and rec.get("issue_number"):
            continue
        checked += 1
        ticket = rec["ticket"]
        async with _ticket_lock(ticket):
            latest = _load_record(ticket) or rec
            if latest.get("sync") != "pending" and latest.get("issue_number"):
                continue
            updated = await _sync_record_unlocked(latest)
            _save_record(updated)
            if updated.get("sync") == "synced":
                synced += 1
            else:
                pending += 1
    return {"checked": checked, "synced": synced, "pending": pending}


async def _pending_sync_loop() -> None:
    try:
        while True:
            try:
                res = await sync_all_pending_feedback()
                if res["checked"] > 0:
                    log.info("feedback pending sweep: %s", res)
            except Exception as e:  # noqa: BLE001
                log.warning("feedback pending sweep error: %s", type(e).__name__)
            await asyncio.sleep(PENDING_SYNC_INTERVAL)
    except asyncio.CancelledError:
        return


def start_background_sync() -> asyncio.Task:
    global _bg_sync_task, _release_sync_loop_task
    loop = asyncio.get_running_loop()
    if _autosync_enabled() and (_release_sync_loop_task is None or _release_sync_loop_task.done()):
        _release_sync_loop_task = loop.create_task(_release_mirror_sync_loop())
    if _bg_sync_task is not None and not _bg_sync_task.done():
        return _bg_sync_task
    _bg_sync_task = loop.create_task(_pending_sync_loop())
    return _bg_sync_task


async def stop_background_sync() -> None:
    global _bg_sync_task, _release_sync_loop_task, _release_mirror_sync_task
    for task in (_bg_sync_task, _release_sync_loop_task, _release_mirror_sync_task):
        if task is not None and not task.done():
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass
    _bg_sync_task = None
    _release_sync_loop_task = None
    _release_mirror_sync_task = None
    for wt in list(_webhook_tasks):
        if not wt.done():
            wt.cancel()
    _webhook_tasks.clear()


async def feedback_health_status() -> dict[str, Any]:
    repo_set = bool(feedback_repo())
    auth_ok = feedback_auth_configured()
    sync_ready = False
    if repo_set and auth_ok:
        try:
            token = await asyncio.wait_for(_write_token(), timeout=5.0)
            if token:
                sync_ready = bool(await asyncio.wait_for(feedback_repo_is_private(token), timeout=5.0))
        except Exception:  # noqa: BLE001
            sync_ready = False
    stable_info = _release_cache["stable"].get("data")
    preview_info = _release_cache["preview"].get("data")
    r2_enabled = False
    try:
        r2_enabled = bool(r2_storage.R2StorageClient.from_env_for_releases().has_public_mirror())
    except Exception:  # noqa: BLE001
        r2_enabled = False
    return {
        "changelog_rewrite": bool(llm_failover.resolve_spark_provider()),
        "feedback_private_repo": repo_set,
        "feedback_auth_configured": auth_ok,
        "feedback_sync_ready": sync_ready,
        "feedback_sync_reason": str(_privacy_cache.get("reason") or ""),
        "feedback_webhook_configured": webhook_configured(),
        "feedback_pending_count": count_pending_feedback(),
        "turnstile": bool(_env("TURNSTILE_SECRET")),
        "release_mirror": {
            "stable_tag": str(stable_info.get("tag_name") or "").strip() if isinstance(stable_info, dict) else _release_mirror_state.get("stable_tag", ""),
            "preview_tag": str(preview_info.get("tag_name") or "").strip() if isinstance(preview_info, dict) else _release_mirror_state.get("preview_tag", ""),
            "disk_tags": _list_disk_release_tags(),
            "autosync_enabled": _autosync_enabled(),
            "r2_enabled": r2_enabled,
            "last_sync_at": _release_mirror_state.get("last_sync_at", ""),
        },
    }


def _community_config_path() -> Path:
    raw = os.environ.get("COMMUNITY_CONFIG_FILE", "").strip()
    if raw:
        return Path(raw)
    return COMMUNITY_CONFIG_FILE


def _load_community_runtime_config() -> dict[str, Any]:
    path = _community_config_path()
    data = _read_json(path, {})
    return data if isinstance(data, dict) else {}


def _save_community_runtime_config(patch: dict[str, Any]) -> dict[str, Any]:
    path = _community_config_path()
    cur = _load_community_runtime_config()
    cur.update(patch)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(cur, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, path)
    return cur


def is_feedback_enabled() -> bool:
    cfg = _load_community_runtime_config()
    if isinstance(cfg.get("feedback_enabled"), bool):
        return bool(cfg["feedback_enabled"])
    return _env("FEEDBACK_ENABLED", "1") != "0"


def _extract_community_admin_token(request: Request) -> str:
    header_tok = (request.headers.get("x-admin-token") or "").strip()
    if header_tok:
        return header_tok
    auth_hdr = (request.headers.get("authorization") or "").strip()
    if auth_hdr.lower().startswith("bearer "):
        return auth_hdr[7:].strip()
    return ""


def _require_community_admin(request: Request) -> Optional[JSONResponse]:
    expected = (
        _env("COMMUNITY_ADMIN_TOKEN")
        or _env("ACCOUNT_ADMIN_TOKEN")
        or _env("ANNOUNCEMENT_ADMIN_TOKEN")
        or _env("ADMIN_TOKEN")
    )
    if not expected:
        return _err(
            "未配置社区管理密钥（COMMUNITY_ADMIN_TOKEN / ACCOUNT_ADMIN_TOKEN / ANNOUNCEMENT_ADMIN_TOKEN / ADMIN_TOKEN）",
            503,
        )
    provided = _extract_community_admin_token(request)
    if not provided or not hmac.compare_digest(provided, expected):
        return _err("管理员口令无效或缺失", 401)
    return None


@router.get("/config")
async def community_config():
    return _json(
        {
            "ok": True,
            "turnstile_site_key": _env("TURNSTILE_SITE_KEY"),
            "turnstile_enabled": bool(_env("TURNSTILE_SECRET") and _env("TURNSTILE_SITE_KEY")),
            "feedback_enabled": is_feedback_enabled(),
            "private": True,
        },
        cache="public, max-age=60, s-maxage=300",
    )


@router.get("/feedback")
async def list_my_feedback(user: dict[str, Any] = Depends(auth.require_current_user)):
    """只返回当前登录账号自己的工单列表（按创建时间倒序，严禁跨账号泄露）。"""
    uid = str(user["user_id"])
    items: list[dict[str, Any]] = []
    for path in _iter_feedback_files():
        rec = _read_json(path, None)
        if not isinstance(rec, dict):
            continue
        if str(rec.get("owner_user_id") or "") != uid:
            continue
        snap = rec.get("github_snapshot") if isinstance(rec.get("github_snapshot"), dict) else None
        issue = snap.get("issue") if snap else None
        comments = snap.get("comments") if snap else None
        view = core.thread_view(rec, issue, comments)
        last_at = view["messages"][-1].get("at") if view["messages"] else rec.get("created_at", "")
        items.append(
            {
                "ticket": view["ticket"],
                "category": view["category"],
                "category_label": view["category_label"],
                "title": view["title"],
                "status": view["status"],
                "created_at": view["created_at"],
                "updated_at": last_at or view["created_at"],
                "message_count": len(view["messages"]),
            }
        )
    items.sort(key=lambda x: str(x.get("created_at") or ""), reverse=True)
    return _json({"ok": True, "items": items}, cache="private, no-store")


@router.post("/feedback")
async def create_feedback(request: Request, user: dict[str, Any] = Depends(auth.require_current_user)):
    if not is_feedback_enabled():
        return _err("反馈功能暂时关闭", 503)
    uid = str(user["user_id"])
    ip = _client_ip(request)
    iph = core.hash_ip(ip, _pepper())
    try:
        payload = await request.json()
    except ValueError:
        return _err("请求格式错误", 400)
    if not isinstance(payload, dict):
        return _err("请求格式错误", 400)
    if str(payload.get("website") or "").strip():
        return _err("请求异常", 400)
    # 若前端未显式传入 nickname，默认使用当前登录账号昵称
    merged = dict(payload)
    if not str(merged.get("nickname") or "").strip():
        merged["nickname"] = str(user.get("username") or "")[:24]
    try:
        clean = core.validate_feedback(merged)
    except core.FeedbackError as e:
        return _err(str(e), 400)
    if not LIMIT_CREATE_IP.hit(f"u:{uid}"):
        return _err("提交太频繁，请 10 分钟后再试", 429)
    if not LIMIT_CREATE_GLOBAL.hit("global"):
        return _err("当前反馈较多，请稍后再试", 429)
    if not await _turnstile_ok(str(payload.get("turnstile") or ""), ip):
        return _err("人机验证失败，请刷新后重试", 403)
    if not clean["device"]:
        clean["device"] = core.summarize_user_agent(request.headers.get("user-agent", ""), request.headers) if payload.get(
            "include_device", True
        ) else ""
    ticket = core.new_ticket_id()
    while _record_path(ticket).exists():
        ticket = core.new_ticket_id()
    rec = {
        **clean,
        "ticket": ticket,
        "owner_user_id": uid,
        "created_at": _now_iso(),
        "ip_hash": iph,
        "issue_number": None,
        "sync": "pending",
        "local_replies": [],
    }
    _save_record(rec)  # 先落盘，保证不丢
    rec = await _sync_record(rec)
    _save_record(rec)
    return _json(
        {
            "ok": True,
            "ticket": ticket,
            "created_at": rec["created_at"],
            "status": "received",
        }
    )


def _auth_record(request: Request, ticket: str, user: dict[str, Any]) -> tuple[Optional[dict], Optional[JSONResponse]]:
    uid = str(user["user_id"])
    if not LIMIT_LOOKUP_IP.hit(f"u:{uid}"):
        return None, _err("请求太频繁，请稍后再试", 429)
    rec = _load_record(ticket)
    if rec is None or str(rec.get("owner_user_id") or "") != uid:
        return None, _err("工单不存在或无权访问", 404)
    return rec, None


async def _load_thread(rec: dict, *, force_refresh: bool = False) -> dict:
    ticket = rec["ticket"]
    if not force_refresh:
        hit = _thread_cache.get(ticket)
        if hit and time.time() - hit[0] < THREAD_TTL:
            return hit[1]
    if rec.get("sync") == "pending" or (feedback_repo() and not rec.get("issue_number")):
        rec = await _sync_record(rec)
        _save_record(rec)
    else:
        latest = _load_record(ticket)
        if isinstance(latest, dict):
            rec = latest
    issue = comments = None
    live_issue = live_comments = None
    has_remote = bool(rec.get("issue_number") and feedback_repo())
    if has_remote:
        token = await _write_token()
        if token and await feedback_repo_is_private(token):
            repo, n = feedback_repo(), rec["issue_number"]
            live_issue, live_comments = await _fetch_github_thread(repo, token, n)
            if live_issue is not None:
                issue = live_issue
                if live_comments is not None:
                    comments = live_comments
                    snap = core.compact_github_snapshot(live_issue, live_comments, _now_iso())
                    if _snapshot_changed(rec.get("github_snapshot"), snap):
                        rec["github_snapshot"] = snap
                        _save_record(rec)
                elif isinstance(rec.get("github_snapshot"), dict):
                    comments = rec["github_snapshot"].get("comments")
    if issue is None and isinstance(rec.get("github_snapshot"), dict):
        snap = rec["github_snapshot"]
        issue = snap.get("issue")
        comments = snap.get("comments")
    view = core.thread_view(rec, issue, comments)
    if (live_issue is not None and live_comments is not None) or not has_remote:
        _thread_cache[ticket] = (time.time(), view)
    return view


@router.get("/feedback/export")
async def export_my_feedback(user: dict[str, Any] = Depends(auth.require_current_user)):
    """导出当前登录账号的全部工单（含完整消息记录）。"""
    uid = str(user["user_id"])
    items: list[dict[str, Any]] = []
    for path in _iter_feedback_files():
        rec = _read_json(path, None)
        if not isinstance(rec, dict):
            continue
        if str(rec.get("owner_user_id") or "") != uid:
            continue
        snap = rec.get("github_snapshot") if isinstance(rec.get("github_snapshot"), dict) else None
        issue = snap.get("issue") if snap else None
        comments = snap.get("comments") if snap else None
        items.append(core.thread_view(rec, issue, comments))
    items.sort(key=lambda x: str(x.get("created_at") or ""), reverse=True)
    return _json(
        {"ok": True, "exported_at": _now_iso(), "count": len(items), "items": items},
        cache="private, no-store",
    )


@router.delete("/feedback")
async def clear_my_feedback(user: dict[str, Any] = Depends(auth.require_current_user)):
    """清空当前登录账号的全部本地工单记录。"""
    uid = str(user["user_id"])
    removed = purge_user_feedback(uid)
    return _json({"ok": True, "deleted": removed}, cache="private, no-store")


@router.delete("/feedback/{ticket}")
async def delete_my_feedback_ticket(
    request: Request,
    ticket: str,
    user: dict[str, Any] = Depends(auth.require_current_user),
):
    rec, err = _auth_record(request, ticket, user)
    if err:
        return err
    t = str(rec.get("ticket") or ticket).strip()
    _thread_cache.pop(t, None)
    try:
        _record_path(t).unlink(missing_ok=True)
    except OSError:
        return _err("删除失败，请稍后重试", 500)
    return _json({"ok": True, "ticket": t}, cache="private, no-store")


@router.get("/feedback/{ticket}")
async def get_feedback(
    request: Request,
    ticket: str,
    refresh: bool = Query(False),
    user: dict[str, Any] = Depends(auth.require_current_user),
):
    rec, err = _auth_record(request, ticket, user)
    if err:
        return err
    return _json({"ok": True, **(await _load_thread(rec, force_refresh=refresh))}, cache="private, no-store")


@router.post("/feedback/{ticket}/reply")
async def reply_feedback(
    request: Request,
    ticket: str,
    user: dict[str, Any] = Depends(auth.require_current_user),
):
    rec, err = _auth_record(request, ticket, user)
    if err:
        return err
    uid = str(user["user_id"])
    try:
        payload = await request.json()
        text = core._clean_text(payload.get("text"), field="补充内容", lo=2, hi=3000, required=True)
    except core.FeedbackError as e:
        return _err(str(e), 400)
    except (ValueError, AttributeError):
        return _err("请求格式错误", 400)
    if not LIMIT_REPLY_IP.hit(f"u:{uid}"):
        return _err("补充太频繁，请稍后再试", 429)
    rec.setdefault("local_replies", []).append({"text": text, "at": _now_iso()})
    rec["sync"] = "pending"
    _save_record(rec)
    rec = await _sync_record(rec)
    _save_record(rec)
    _thread_cache.pop(ticket, None)
    return _json({"ok": True, **(await _load_thread(rec, force_refresh=True))}, cache="private, no-store")


# ---------------------------------------------------------------------------
# GitHub webhook（可选，加速同步）
# ---------------------------------------------------------------------------


async def _sync_from_issue_webhook(issue_payload: dict) -> None:
    if not isinstance(issue_payload, dict):
        return
    issue_num = issue_payload.get("number")
    if not isinstance(issue_num, int):
        issue_num = None
    mentioned = set(core.extract_ticket_ids(f"{issue_payload.get('title') or ''}\n{issue_payload.get('body') or ''}"))
    matched_tickets: list[str] = []
    for path in _iter_feedback_files():
        rec = _read_json(path, None)
        if not isinstance(rec, dict) or not rec.get("ticket"):
            continue
        ticket = rec["ticket"]
        if (issue_num is not None and rec.get("issue_number") == issue_num) or (ticket in mentioned):
            matched_tickets.append(ticket)
    if not matched_tickets:
        return
    repo = feedback_repo()
    token = await _write_token() if repo else None
    private_ok = bool(token and await feedback_repo_is_private(token)) if token else False
    live_issue = live_comments = None
    if private_ok and issue_num is not None and token:
        live_issue, live_comments = await _fetch_github_thread(repo, token, issue_num)
    for ticket in matched_tickets:
        async with _ticket_lock(ticket):
            rec = _load_record(ticket)
            if not isinstance(rec, dict):
                continue
            changed = False
            if not rec.get("issue_number") and issue_num is not None:
                rec["issue_number"] = issue_num
                changed = True
                if not rec.get("local_replies") and rec.get("sync") == "pending":
                    rec["sync"] = "synced"
                    changed = True
            target_issue = live_issue if live_issue is not None else issue_payload
            target_comments = live_comments if live_issue is not None else (
                (rec.get("github_snapshot") or {}).get("comments") if isinstance(rec.get("github_snapshot"), dict) else None
            )
            snap = core.compact_github_snapshot(target_issue, target_comments, _now_iso())
            if _snapshot_changed(rec.get("github_snapshot"), snap):
                rec["github_snapshot"] = snap
                changed = True
            if changed:
                _save_record(rec)
            _thread_cache.pop(ticket, None)


def _schedule_webhook_sync(issue_payload: dict) -> None:
    try:
        task = asyncio.get_running_loop().create_task(_sync_from_issue_webhook(issue_payload))
    except RuntimeError:
        return
    _webhook_tasks.add(task)
    task.add_done_callback(_webhook_tasks.discard)


@router.post("/webhook")
async def github_webhook(request: Request):
    secret = _env("GH_WEBHOOK_SECRET")
    body = await request.body()
    if not core.verify_github_signature(secret, body, request.headers.get("x-hub-signature-256", "")):
        return _err("bad signature", 401)
    event = request.headers.get("x-github-event", "")
    if event == "ping":
        return _json({"ok": True, "event": "ping"})
    if event == "push":
        _cl["fetched"] = 0.0
    elif event == "release":
        _cl["release_fetched"] = 0.0
        _release_cache["stable"]["fetched"] = 0.0
        _release_cache["preview"]["fetched"] = 0.0
        _schedule_release_mirror_sync(force=True)
    elif event in ("issues", "issue_comment"):
        _thread_cache.clear()
        try:
            payload = json.loads(body.decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            payload = {}
        issue = payload.get("issue") if isinstance(payload, dict) else None
        if isinstance(issue, dict):
            _schedule_webhook_sync(issue)
    return _json({"ok": True, "event": event})


# ---------------------------------------------------------------------------
# 管理后台接口（/api/admin/community/*，需 X-Admin-Token）
# ---------------------------------------------------------------------------


@admin_router.get("/feedback")
async def admin_list_feedback(
    request: Request,
    limit: int = Query(100),
    status: str = Query("all"),
):
    denied = _require_community_admin(request)
    if denied is not None:
        return denied
    lim = max(1, min(int(limit), 500))
    st_filter = str(status or "all").strip().lower()
    items: list[dict[str, Any]] = []
    for path in _iter_feedback_files():
        rec = _read_json(path, None)
        if not isinstance(rec, dict):
            continue
        snap = rec.get("github_snapshot") if isinstance(rec.get("github_snapshot"), dict) else None
        issue = snap.get("issue") if snap else None
        comments = snap.get("comments") if snap else None
        view = core.thread_view(rec, issue, comments)
        if st_filter != "all" and view["status"] != st_filter:
            continue
        last_at = view["messages"][-1].get("at") if view["messages"] else rec.get("created_at", "")
        items.append(
            {
                "ticket": view["ticket"],
                "owner_user_id": str(rec.get("owner_user_id") or ""),
                "nickname": str(rec.get("nickname") or ""),
                "contact": str(rec.get("contact") or ""),
                "category": view["category"],
                "category_label": view["category_label"],
                "title": view["title"],
                "status": view["status"],
                "sync": str(rec.get("sync") or ""),
                "issue_number": rec.get("issue_number"),
                "created_at": view["created_at"],
                "updated_at": last_at or view["created_at"],
                "message_count": len(view["messages"]),
            }
        )
    items.sort(key=lambda x: str(x.get("created_at") or ""), reverse=True)
    return _json({"ok": True, "total": len(items), "items": items[:lim]}, cache="private, no-store")


@admin_router.get("/feedback/{ticket}")
async def admin_get_feedback(request: Request, ticket: str):
    denied = _require_community_admin(request)
    if denied is not None:
        return denied
    rec = _load_record(ticket)
    if not isinstance(rec, dict):
        return _err("工单不存在", 404)
    snap = rec.get("github_snapshot") if isinstance(rec.get("github_snapshot"), dict) else None
    issue = snap.get("issue") if snap else None
    comments = snap.get("comments") if snap else None
    view = core.thread_view(rec, issue, comments)
    return _json(
        {
            "ok": True,
            **view,
            "owner_user_id": str(rec.get("owner_user_id") or ""),
            "nickname": str(rec.get("nickname") or ""),
            "contact": str(rec.get("contact") or ""),
            "device": str(rec.get("device") or ""),
            "paper": str(rec.get("paper") or ""),
            "sync": str(rec.get("sync") or ""),
            "issue_number": rec.get("issue_number"),
        },
        cache="private, no-store",
    )


@admin_router.post("/feedback/{ticket}/reply")
async def admin_reply_feedback(request: Request, ticket: str):
    denied = _require_community_admin(request)
    if denied is not None:
        return denied
    rec = _load_record(ticket)
    if not isinstance(rec, dict):
        return _err("工单不存在", 404)
    try:
        payload = await request.json()
    except ValueError:
        return _err("请求格式错误", 400)
    if not isinstance(payload, dict):
        return _err("请求格式错误", 400)
    try:
        text = core._clean_text(payload.get("text"), field="回复内容", lo=1, hi=3000, required=True)
    except core.FeedbackError as exc:
        return _err(str(exc), 400)
    author = str(payload.get("author") or "维护者").strip()[:40] or "维护者"
    now_iso = _now_iso()
    rec.setdefault("admin_replies", []).append({"text": text, "at": now_iso, "author": author})
    _save_record(rec)
    _thread_cache.pop(ticket, None)

    synced_github = False
    if bool(payload.get("sync_github", True)) and rec.get("issue_number") and feedback_repo():
        try:
            token = await _write_token()
            if token and await feedback_repo_is_private(token):
                r = await _gh(
                    "POST",
                    f"/repos/{feedback_repo()}/issues/{rec['issue_number']}/comments",
                    token,
                    json_body={"body": text},
                )
                synced_github = r.status_code in (200, 201)
        except Exception:
            synced_github = False

    snap = rec.get("github_snapshot") if isinstance(rec.get("github_snapshot"), dict) else None
    issue = snap.get("issue") if snap else None
    comments = snap.get("comments") if snap else None
    view = core.thread_view(rec, issue, comments)
    return _json(
        {"ok": True, "synced_github": synced_github, **view},
        cache="private, no-store",
    )


@admin_router.delete("/feedback/{ticket}")
async def admin_delete_feedback(request: Request, ticket: str):
    denied = _require_community_admin(request)
    if denied is not None:
        return denied
    rec = _load_record(ticket)
    if not isinstance(rec, dict):
        return _err("工单不存在", 404)
    t = str(rec.get("ticket") or ticket).strip()
    _thread_cache.pop(t, None)
    try:
        _record_path(t).unlink(missing_ok=True)
    except OSError:
        return _err("删除失败，请稍后重试", 500)
    return _json({"ok": True, "deleted": True, "ticket": t}, cache="private, no-store")


@admin_router.get("/config")
async def admin_get_community_config(request: Request):
    denied = _require_community_admin(request)
    if denied is not None:
        return denied
    raw = _load_community_runtime_config()
    return _json(
        {
            "ok": True,
            "feedback_enabled": is_feedback_enabled(),
            "has_override_file": _community_config_path().is_file(),
            "override": raw,
        },
        cache="private, no-store",
    )


async def _admin_set_community_config_impl(request: Request) -> JSONResponse:
    denied = _require_community_admin(request)
    if denied is not None:
        return denied
    try:
        payload = await request.json()
    except ValueError:
        return _err("请求格式错误", 400)
    if not isinstance(payload, dict):
        return _err("请求格式错误", 400)
    patch: dict[str, Any] = {}
    if "feedback_enabled" in payload:
        if not isinstance(payload["feedback_enabled"], bool):
            return _err("feedback_enabled 必须是布尔值", 400)
        patch["feedback_enabled"] = payload["feedback_enabled"]
    if not patch:
        return _err("请提供至少一个配置字段（如 feedback_enabled）", 400)
    saved = _save_community_runtime_config(patch)
    return _json(
        {
            "ok": True,
            "feedback_enabled": is_feedback_enabled(),
            "override": saved,
        },
        cache="private, no-store",
    )


@admin_router.put("/config")
async def admin_put_community_config(request: Request):
    return await _admin_set_community_config_impl(request)


@admin_router.post("/config")
async def admin_post_community_config(request: Request):
    return await _admin_set_community_config_impl(request)


@admin_router.post("/refresh")
async def admin_refresh_community(request: Request):
    denied = _require_community_admin(request)
    if denied is not None:
        return denied
    refresh_changelog = True
    refresh_release = True
    try:
        payload = await request.json()
        if isinstance(payload, dict):
            if isinstance(payload.get("changelog"), bool):
                refresh_changelog = payload["changelog"]
            if isinstance(payload.get("release"), bool):
                refresh_release = payload["release"]
    except ValueError:
        pass
    if refresh_changelog:
        _cl["fetched"] = 0.0
    if refresh_release:
        _cl["release_fetched"] = 0.0
        _release_cache["stable"]["fetched"] = 0.0
        _release_cache["preview"]["fetched"] = 0.0
        _schedule_release_mirror_sync(force=True)
    return _json(
        {
            "ok": True,
            "refreshed_changelog": refresh_changelog,
            "refreshed_release": refresh_release,
        },
        cache="private, no-store",
    )


def purge_user_feedback(user_id: str) -> int:
    """删除指定用户所属的本地反馈工单文件并清理缓存，返回删除数量。"""
    uid = str(user_id or "").strip()
    if not uid:
        return 0
    removed = 0
    for path in list(_iter_feedback_files()):
        rec = _read_json(path, None)
        if not isinstance(rec, dict):
            continue
        if str(rec.get("owner_user_id") or "") != uid:
            continue
        ticket = str(rec.get("ticket") or "").strip()
        if ticket:
            _thread_cache.pop(ticket, None)
        try:
            path.unlink(missing_ok=True)
            removed += 1
        except OSError:
            pass
    return removed

