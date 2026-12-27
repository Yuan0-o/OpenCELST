#!/usr/bin/env python3
"""/api/community/* —— issue.opencelst.cv（私密反馈）与 changelog.opencelst.cv（更新日志）的后端。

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
import json
import logging
import os
import time
from pathlib import Path
from typing import Any, Optional

import httpx
from fastapi import APIRouter, Header, Query, Request
from fastapi.responses import JSONResponse

from server import community_core as core
from server import llm_failover

log = logging.getLogger("opencelst.community")

router = APIRouter(prefix="/api/community", tags=["community"])

SERVER_DIR = Path(__file__).resolve().parent
ROOT_DIR = SERVER_DIR.parent
DATA_DIR = Path(os.environ.get("COMMUNITY_DATA_DIR", "") or (SERVER_DIR / "data"))
FEEDBACK_DIR = DATA_DIR / "feedback"
CHANGELOG_COMMITS_FILE = DATA_DIR / "changelog-commits.json"
CHANGELOG_ZH_FILE = DATA_DIR / "changelog-zh.json"
OVERRIDES_FILE = ROOT_DIR / "docs" / "changelog-overrides.json"

GH_API = "https://api.github.com"
CHANGELOG_TTL = 600.0
RELEASE_TTL = 1800.0
THREAD_TTL = 30.0
PRIVACY_TTL = 600.0
SPARK_BATCH = 12
SPARK_MAX_ATTEMPTS = 3


def _env(key: str, default: str = "") -> str:
    return str(os.environ.get(key, default) or default).strip()


def public_repo() -> str:
    return _env("COMMUNITY_REPO", "Yuan0-o/OpenCELST")


def feedback_repo() -> str:
    return _env("FEEDBACK_REPO")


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
            return _env("GH_TOKEN") or None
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


_privacy_cache: dict[str, Any] = {"repo": None, "private": False, "at": 0.0}


async def feedback_repo_is_private(token: str) -> bool:
    """隐私闸门：只有确认目标仓库 private=true 才允许同步。"""
    repo = feedback_repo()
    if not repo or not token:
        return False
    c = _privacy_cache
    if c["repo"] == repo and time.time() - c["at"] < PRIVACY_TTL:
        return bool(c["private"])
    try:
        r = await gh("GET", f"/repos/{repo}", token=token)
        private = r.status_code == 200 and r.json().get("private") is True
    except Exception:  # noqa: BLE001
        private = False
    if not private:
        log.error("FEEDBACK_REPO %s is not confirmed private; refusing to sync feedback", repo)
    c.update(repo=repo, private=private, at=time.time())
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
    return _env("GH_TOKEN") or None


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


async def _refresh_release() -> None:
    if time.time() - _cl["release_fetched"] < RELEASE_TTL:
        return
    try:
        r = await gh("GET", f"/repos/{public_repo()}/releases/latest", token=await _read_token())
        if r.status_code == 200:
            _cl["release_at"] = core.effective_release_time(r.json())
        _cl["release_fetched"] = time.time()
    except Exception:  # noqa: BLE001
        _cl["release_fetched"] = time.time() - RELEASE_TTL + 120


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


async def _sync_record(rec: dict) -> dict:
    """把本地记录同步到私有仓库 issue（幂等）。失败不影响用户，下次查看时重试。"""
    if not feedback_repo():
        rec["sync"] = "local_only"
        return rec
    token = await _write_token()
    if not token or not await feedback_repo_is_private(token):
        rec["sync"] = "pending"
        return rec
    repo = feedback_repo()
    try:
        if not rec.get("issue_number"):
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
                left.append(rep)
        rec["local_replies"] = left
        rec["sync"] = "synced" if not left else "pending"
    except Exception as e:  # noqa: BLE001
        log.warning("feedback sync failed for %s: %s", rec.get("ticket"), type(e).__name__)
        rec["sync"] = "pending"
    return rec


@router.get("/config")
async def community_config():
    return _json(
        {
            "ok": True,
            "turnstile_site_key": _env("TURNSTILE_SITE_KEY"),
            "turnstile_enabled": bool(_env("TURNSTILE_SECRET") and _env("TURNSTILE_SITE_KEY")),
            "feedback_enabled": _env("FEEDBACK_ENABLED", "1") != "0",
            "private": True,
        },
        cache="public, max-age=60, s-maxage=300",
    )


@router.post("/feedback")
async def create_feedback(request: Request):
    if _env("FEEDBACK_ENABLED", "1") == "0":
        return _err("反馈功能暂时关闭", 503)
    ip = _client_ip(request)
    iph = core.hash_ip(ip, _pepper())
    try:
        payload = await request.json()
    except ValueError:
        return _err("请求格式错误", 400)
    if not isinstance(payload, dict):
        return _err("请求格式错误", 400)
    if core.is_probably_bot(payload):
        # 静默丢弃：返回看似成功的假工单，不落盘
        return _json({"ok": True, "ticket": core.new_ticket_id(), "key": core.new_access_key()})
    try:
        clean = core.validate_feedback(payload)
    except core.FeedbackError as e:
        return _err(str(e), 400)
    if not LIMIT_CREATE_IP.hit(iph):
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
    key = core.new_access_key()
    rec = {
        **clean,
        "ticket": ticket,
        "key_hash": core.hash_access_key(key, _pepper()),
        "created_at": _now_iso(),
        "ip_hash": iph,
        "issue_number": None,
        "sync": "pending",
        "local_replies": [],
    }
    _save_record(rec)  # 先落盘，保证不丢
    rec = await _sync_record(rec)
    _save_record(rec)
    return _json({"ok": True, "ticket": ticket, "key": key, "created_at": rec["created_at"]})


def _auth_record(request: Request, ticket: str, key: str) -> tuple[Optional[dict], Optional[JSONResponse]]:
    iph = core.hash_ip(_client_ip(request), _pepper())
    if not LIMIT_LOOKUP_IP.hit(iph):
        return None, _err("请求太频繁，请稍后再试", 429)
    rec = _load_record(ticket)
    if rec is None or not core.verify_access_key(key, rec.get("key_hash", ""), _pepper()):
        if not LIMIT_BADKEY_IP.hit(iph):
            return None, _err("尝试次数过多，请稍后再试", 429)
        return None, _err("工单不存在或查看密钥错误", 404)
    return rec, None


async def _load_thread(rec: dict) -> dict:
    ticket = rec["ticket"]
    hit = _thread_cache.get(ticket)
    if hit and time.time() - hit[0] < THREAD_TTL:
        return hit[1]
    if rec.get("sync") == "pending":
        rec = await _sync_record(rec)
        _save_record(rec)
    issue = comments = None
    if rec.get("issue_number") and feedback_repo():
        token = await _write_token()
        if token and await feedback_repo_is_private(token):
            repo, n = feedback_repo(), rec["issue_number"]
            try:
                ri, rc = await asyncio.gather(
                    gh("GET", f"/repos/{repo}/issues/{n}", token=token),
                    gh(
                        "GET",
                        f"/repos/{repo}/issues/{n}/comments",
                        token=token,
                        accept="application/vnd.github.full+json",
                        params={"per_page": 100},
                    ),
                )
                if ri.status_code == 200:
                    issue = ri.json()
                if rc.status_code == 200:
                    comments = rc.json()
            except Exception:  # noqa: BLE001
                pass
    view = core.thread_view(rec, issue, comments)
    _thread_cache[ticket] = (time.time(), view)
    return view


@router.get("/feedback/{ticket}")
async def get_feedback(request: Request, ticket: str, x_feedback_key: str = Header("")):
    rec, err = _auth_record(request, ticket, x_feedback_key)
    if err:
        return err
    return _json({"ok": True, **(await _load_thread(rec))}, cache="private, no-store")


@router.post("/feedback/{ticket}/reply")
async def reply_feedback(request: Request, ticket: str, x_feedback_key: str = Header("")):
    rec, err = _auth_record(request, ticket, x_feedback_key)
    if err:
        return err
    iph = core.hash_ip(_client_ip(request), _pepper())
    try:
        payload = await request.json()
        text = core._clean_text(payload.get("text"), field="补充内容", lo=2, hi=3000, required=True)
    except core.FeedbackError as e:
        return _err(str(e), 400)
    except (ValueError, AttributeError):
        return _err("请求格式错误", 400)
    if not LIMIT_REPLY_IP.hit(iph):
        return _err("补充太频繁，请稍后再试", 429)
    rec.setdefault("local_replies", []).append({"text": text, "at": _now_iso()})
    rec["sync"] = "pending"
    _save_record(rec)
    rec = await _sync_record(rec)
    _save_record(rec)
    _thread_cache.pop(ticket, None)
    return _json({"ok": True, **(await _load_thread(rec))}, cache="private, no-store")


# ---------------------------------------------------------------------------
# GitHub webhook（可选，加速同步）
# ---------------------------------------------------------------------------


@router.post("/webhook")
async def github_webhook(request: Request):
    secret = _env("GH_WEBHOOK_SECRET")
    body = await request.body()
    if not core.verify_github_signature(secret, body, request.headers.get("x-hub-signature-256", "")):
        return _err("bad signature", 401)
    event = request.headers.get("x-github-event", "")
    if event == "push":
        _cl["fetched"] = 0.0
    elif event == "release":
        _cl["release_fetched"] = 0.0
    elif event in ("issues", "issue_comment"):
        _thread_cache.clear()
    return _json({"ok": True, "event": event})

