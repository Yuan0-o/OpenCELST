#!/usr/bin/env python3
"""OpenCELST 洛杉矶服务器 AI 出卷与真人配音 API 服务（FastAPI）。

阶段性最终规则：
  1. 当前默认使用讯飞星火 Spark-X2.6-4B (spark-x2.6-4b) 为唯一内置模型（已下线不稳定的 Gemini/CoArena 与 Spark Lite）；
     同时保留可扩展多供应商注册与分能力通道（出卷单 AI、评分支持未来多 AI 加权集成、预留 AI 助手）
  2. 直接复用仓库现成的 tools/tts_packager.py（edge-tts 英音男女双声道 + ffmpeg 64k 单声道）
     和 tools/validate_pack.py 校验，输出标准 .zip 二进制包
  4. 缓存已生成的模拟卷并暴露 /papers/index.json 与 /papers/{filename}
  5. 内置并发保护（Semaphore(2)）保护 1C1G 小内存 VPS

启动：
  uvicorn server.app:app --host 127.0.0.1 --port 8000
"""
import asyncio
import base64
import datetime
import gc
import hashlib
import hmac
import json
import os
import random
import re
import secrets
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import zipfile
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, Callable, Optional

import httpx
from fastapi import FastAPI, Header, HTTPException, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, Response
from pydantic import BaseModel

ROOT_DIR = Path(__file__).resolve().parent.parent
TOOLS_DIR = ROOT_DIR / "tools"
GENERATED_DIR = Path(__file__).resolve().parent / "generated_papers"
GENERATED_DIR.mkdir(parents=True, exist_ok=True)

from server import secret_vault  # noqa: E402

secret_vault.load_runtime_env()

sys.path.insert(0, str(TOOLS_DIR))
import ai_paper_generator as apg  # noqa: E402
import validate_pack  # noqa: E402
from server import announcement  # noqa: E402
from server import speech_queue  # noqa: E402
from server import assistant  # noqa: E402
from server import auth  # noqa: E402
from server import cf_optimize  # noqa: E402
from server import community  # noqa: E402
from server import featured_theme_core  # noqa: E402
from server import lightweight_tts  # noqa: E402
from server import llm_failover  # noqa: E402
from server import online_bank  # noqa: E402
from server import online_feed  # noqa: E402
from server import paper_job_store  # noqa: E402
from server import part_a_video  # noqa: E402
from server import pro_plans  # noqa: E402
from server import exercise_catalog  # noqa: E402
from server import r2_storage  # noqa: E402
from server import rust_accel  # noqa: E402
from server import video_resolver  # noqa: E402
from server import xf_proxy  # noqa: E402

ONLINE_FEED_DIR = Path(os.environ.get("ONLINE_FEED_DIR", str(Path(__file__).resolve().parent / "data" / "online_feed")))
ONLINE_BANK_DIR = Path(os.environ.get("ONLINE_BANK_DIR", str(Path(__file__).resolve().parent / "data" / "online_bank")))
EXERCISE_DATA_DIR = Path(os.environ.get("EXERCISE_DATA_DIR", str(Path(__file__).resolve().parent / "data")))
FEED_MANAGER = online_feed.OnlineFeedManager(ONLINE_FEED_DIR)
BANK_MANAGER = online_bank.OnlineBankManager(ONLINE_BANK_DIR)
EXERCISE_CATALOG = exercise_catalog.ExerciseCatalog(EXERCISE_DATA_DIR)

_DEFAULT_FEATURED_THEME = featured_theme_core.DEFAULT_FEATURED_THEME
_featured_theme_file_path = featured_theme_core.featured_theme_file_path
_save_featured_theme_file = featured_theme_core.save_featured_theme_file
_load_featured_theme = featured_theme_core.load_featured_theme


def _extract_theme_admin_token(request: Request) -> str:
    header_tok = (request.headers.get("x-admin-token") or "").strip()
    if header_tok:
        return header_tok
    auth_hdr = (request.headers.get("authorization") or "").strip()
    if auth_hdr.lower().startswith("bearer "):
        return auth_hdr[7:].strip()
    return ""


def _require_theme_admin(request: Request) -> None:
    expected = (
        os.environ.get("THEME_ADMIN_TOKEN")
        or os.environ.get("ACCOUNT_ADMIN_TOKEN")
        or os.environ.get("ANNOUNCEMENT_ADMIN_TOKEN")
        or os.environ.get("ADMIN_TOKEN")
        or ""
    ).strip()
    if not expected:
        raise HTTPException(
            status_code=503,
            detail="未配置主题管理密钥（THEME_ADMIN_TOKEN / ACCOUNT_ADMIN_TOKEN / ANNOUNCEMENT_ADMIN_TOKEN / ADMIN_TOKEN），请通过服务端 CLI 管理主题或配置密钥",
        )
    provided = _extract_theme_admin_token(request)
    if not provided or not hmac.compare_digest(provided, expected):
        raise HTTPException(status_code=401, detail="管理员口令无效或缺失")


async def _build_one_online_feed_paper(
    slot: str,
    used_video_keys: set[str],
    used_topics: set[str],
) -> Optional[dict[str, Any]]:
    if GEN_SEMAPHORE.locked():
        return None
    clips_res = await part_a_video.prefetch_random_part_a_clips(target_duration_sec=60.0)
    clips = clips_res.get("clips") or []
    if not clips:
        return None
    primary_clip = clips[0]
    provider = str(primary_clip.get("source") or primary_clip.get("provider") or "coverr").lower()
    asset_id = str(primary_clip.get("asset_id") or "")
    clip_url = str(primary_clip.get("url") or "")
    vkeys = [k for k in (f"{provider}:{asset_id}" if asset_id else "", clip_url) if k]
    if any(k.lower() in used_video_keys for k in vkeys):
        return None
    topic_name = str(clips_res.get("theme") or primary_clip.get("title") or "daily life").strip()
    if topic_name.lower() in used_topics:
        topic_name = f"{topic_name} {slot[-2:]}"
    # Skip heavy LLM/TTS if no LLM key configured in dev/test
    if not llm_failover.resolve_providers():
        return None
    paper_id = f"online-{slot}-{len(used_video_keys) + 1:02d}"
    out_zip = FEED_MANAGER.zips_dir / f"{paper_id}.zip"
    try:
        src_zip, meta_headers = await _run_paper_generation(
            paper_id=paper_id,
            difficulty="standard",
            topic=topic_name,
            section="full",
            prefetched_override=clips_res,
        )
        if src_zip and Path(src_zip).is_file() and Path(src_zip) != out_zip:
            shutil.copy2(src_zip, out_zip)
        if not out_zip.is_file():
            return None
        # Read title & primary source directly from generated manifest.json inside ZIP
        title_val = str(meta_headers.get("X-Paper-Title") or topic_name)
        try:
            with zipfile.ZipFile(out_zip, "r") as zf:
                m = json.loads(zf.read("manifest.json").decode("utf-8"))
                if isinstance(m, dict):
                    title_val = str(m.get("title") or title_val)
                    clips_m = ((m.get("partA") or {}).get("videoSource") or {}).get("clips") or []
                    if clips_m and isinstance(clips_m[0], dict):
                        provider = str(clips_m[0].get("provider") or provider).lower()
                        aid = str(clips_m[0].get("assetId") or asset_id)
                        url_m = str(clips_m[0].get("url") or clip_url)
                        vkeys = [k for k in (f"{provider}:{aid}" if aid else "", url_m) if k]
                        poster_val = str(clips_m[0].get("posterUrl") or primary_clip.get("poster_url") or "")
                    else:
                        poster_val = str(primary_clip.get("poster_url") or "")
                else:
                    poster_val = str(primary_clip.get("poster_url") or "")
        except Exception:
            poster_val = str(primary_clip.get("poster_url") or "")
        if any(k.lower() in used_video_keys for k in vkeys):
            out_zip.unlink(missing_ok=True)
            return None
        entry = {
            "id": paper_id,
            "title": title_val,
            "topic": topic_name,
            "category": "online_feed",
            "sourceProvider": provider,
            "sourceLabel": online_feed.SOURCE_LABELS.get(provider, provider.title()),
            "posterUrl": poster_val,
            "filename": out_zip.name,
            "url": f"/api/papers/online-feed/{out_zip.name}",
            "hourSlot": slot,
            "hasPartAVideo": True,
            "isRealExam": False,
            "createdAt": datetime.datetime.now(tz=datetime.timezone.utc).isoformat(),
        }
        return {"entry": entry, "video_keys": vkeys, "topic_key": topic_name}
    except Exception:
        return None


@asynccontextmanager
async def _lifespan(_app: FastAPI):
    community.start_background_sync()
    FEED_MANAGER.start_background_loop(_build_one_online_feed_paper)
    try:
        yield
    finally:
        await FEED_MANAGER.stop_background_loop()
        await community.stop_background_sync()


_ENABLE_DOCS = os.environ.get("OPENCELST_ENABLE_DOCS", "").strip() == "1"
app = FastAPI(
    title="OpenCELST AI Paper Generator API",
    version="1.0.0",
    lifespan=_lifespan,
    docs_url="/docs" if _ENABLE_DOCS else None,
    redoc_url="/redoc" if _ENABLE_DOCS else None,
    openapi_url="/openapi.json" if _ENABLE_DOCS else None,
)

_ALLOWED_ORIGIN_REGEX = re.compile(
    r"^https://([a-z0-9-]+\.)?opencelst\.cv$|^http://(localhost|127\.0\.0\.1)(:\d+)?$"
)

app.add_middleware(
    CORSMiddleware,
    allow_origin_regex=_ALLOWED_ORIGIN_REGEX.pattern,
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=["*"],
    expose_headers=[
        "Content-Disposition",
        "X-Paper-Id",
        "X-Paper-Title",
        "X-Paper-Section",
        "X-LLM-Provider",
        "X-LLM-Fallback-From",
        "X-LLM-Fallback-Reason",
        "X-Paper-Difficulty",
        "X-PartA-Words",
        "X-PartA-Voice",
        "X-PartA-Video-Source",
    ],
)

_NO_CACHE_HEADERS = {
    "Cache-Control": "no-store, no-cache, must-revalidate",
    "Pragma": "no-cache",
}


@app.middleware("http")
async def _security_headers_middleware(request: Request, call_next):
    path = request.url.path or ""
    ip = auth._client_ip(request)
    is_local_health = path == "/health" and ip in ("127.0.0.1", "::1", "localhost")
    is_internal_ip_check = path == "/internal/ip-blacklist-check"
    is_cors_preflight = request.method == "OPTIONS"
    if not is_local_health and not is_internal_ip_check and not is_cors_preflight:
        try:
            if auth.get_store().is_ip_blacklisted(ip):
                headers = dict(_NO_CACHE_HEADERS)
                origin = (request.headers.get("origin") or "").strip()
                if origin and _ALLOWED_ORIGIN_REGEX.match(origin):
                    headers["Access-Control-Allow-Origin"] = origin
                    headers["Access-Control-Allow-Credentials"] = "true"
                    headers["Vary"] = "Origin"
                return JSONResponse(
                    {
                        "ok": False,
                        "code": "ip_blacklisted",
                        "detail": auth.core.IP_BLACKLISTED_MSG,
                        "error": auth.core.IP_BLACKLISTED_MSG,
                        "appeal_email": auth.core.SUPPORT_APPEAL_EMAIL,
                    },
                    status_code=403,
                    headers=headers,
                )
        except Exception:
            pass
    response = await call_next(request)
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("Referrer-Policy", "no-referrer")
    return response


@app.get("/internal/ip-blacklist-check")
async def _internal_ip_blacklist_check(request: Request):
    client_host = request.client.host if request.client else ""
    if client_host not in ("127.0.0.1", "::1", "localhost", "testclient"):
        return Response(status_code=403, headers=_NO_CACHE_HEADERS)
    orig_uri = (request.headers.get("x-original-uri") or "").strip()
    if orig_uri.startswith("/.well-known/"):
        return Response(status_code=204, headers=_NO_CACHE_HEADERS)
    h = request.headers
    target_ip = (
        (h.get("x-client-cf-ip") or "").strip()
        or (h.get("cf-connecting-ip") or "").strip()
        or (h.get("x-client-xff") or "").split(",")[0].strip()
        or (h.get("x-forwarded-for") or "").split(",")[0].strip()
        or (h.get("x-client-real-ip") or "").strip()
        or (h.get("x-real-ip") or "").strip()
    )
    if not target_ip or target_ip in ("127.0.0.1", "::1", "localhost"):
        return Response(status_code=204, headers=_NO_CACHE_HEADERS)
    if auth.get_store().is_ip_blacklisted(target_ip):
        return Response(status_code=403, headers=_NO_CACHE_HEADERS)
    return Response(status_code=204, headers=_NO_CACHE_HEADERS)


@app.exception_handler(auth.SessionInvalidatedError)
async def _session_invalidated_handler(request: Request, exc: auth.SessionInvalidatedError):
    origin = (request.headers.get("origin") or "").strip()
    headers = dict(_NO_CACHE_HEADERS)
    headers["X-Auth-Invalid-Code"] = exc.code
    if origin and _ALLOWED_ORIGIN_REGEX.match(origin):
        headers["Access-Control-Allow-Origin"] = origin
        headers["Access-Control-Allow-Credentials"] = "true"
        headers["Vary"] = "Origin"
    resp = JSONResponse(
        {
            "ok": False,
            "error": exc.message,
            "detail": exc.message,
            "code": exc.code,
            "session_invalidated": True,
        },
        status_code=401,
        headers=headers,
    )
    if request.cookies.get(auth.SESSION_COOKIE_NAME):
        auth._clear_auth_cookies(resp, request)
    return resp


@app.exception_handler(Exception)
async def _unhandled_exception_handler(request: Request, exc: Exception):
    origin = (request.headers.get("origin") or "").strip()
    headers = dict(_NO_CACHE_HEADERS)
    if origin and _ALLOWED_ORIGIN_REGEX.match(origin):
        headers["Access-Control-Allow-Origin"] = origin
        headers["Access-Control-Allow-Credentials"] = "true"
        headers["Vary"] = "Origin"
    msg = paper_job_store.sanitize_error_text(exc)
    return JSONResponse(
        {"ok": False, "error": msg, "detail": msg},
        status_code=500,
        headers=headers,
    )


app.include_router(auth.router)
app.include_router(community.router)
app.include_router(community.admin_router)
app.include_router(assistant.router)
app.include_router(announcement.router)
app.include_router(speech_queue.router)
app.include_router(pro_plans.router)
app.include_router(secret_vault.router)
secret_vault.set_ip_whitelist_checker(lambda ip: auth.get_store().is_ip_whitelisted(ip))

MAX_CONCURRENT_PAPER_JOBS = max(1, int(os.environ.get("MAX_CONCURRENT_PAPER_JOBS", "1")))
MAX_QUEUED_PAPER_JOBS = max(1, int(os.environ.get("MAX_QUEUED_PAPER_JOBS", "50")))
JOB_CLIENT_STALE_SEC = max(60.0, float(os.environ.get("JOB_CLIENT_STALE_SEC", "120")))
GEN_SEMAPHORE = asyncio.Semaphore(MAX_CONCURRENT_PAPER_JOBS)
XF_MAX_CONCURRENT = max(1, int(os.environ.get("XF_MAX_CONCURRENT", "2")))
XF_MAX_QUEUE = max(0, int(os.environ.get("XF_MAX_QUEUE", "6")))
XF_QUEUE_WAIT_SEC = max(1.0, float(os.environ.get("XF_QUEUE_WAIT_SEC", "25")))
XF_USER_MAX_CONCURRENT = max(1, int(os.environ.get("XF_USER_MAX_CONCURRENT", "2")))
XF_LIMITER = xf_proxy.BoundedConcurrencyLimiter(
    name="xf_speech",
    max_concurrent=XF_MAX_CONCURRENT,
    max_queue=XF_MAX_QUEUE,
    queue_wait_sec=XF_QUEUE_WAIT_SEC,
    per_caller_max_inflight=XF_USER_MAX_CONCURRENT,
    retry_after_sec=3,
    busy_message="语音评测队列繁忙，请稍后重试",
)
GRADE_OPEN_MAX_CONCURRENT = max(1, int(os.environ.get("GRADE_OPEN_MAX_CONCURRENT", "3")))
GRADE_OPEN_MAX_QUEUE = max(0, int(os.environ.get("GRADE_OPEN_MAX_QUEUE", "12")))
GRADE_OPEN_QUEUE_WAIT_SEC = max(1.0, float(os.environ.get("GRADE_OPEN_QUEUE_WAIT_SEC", "25")))
GRADE_OPEN_USER_MAX_CONCURRENT = max(1, int(os.environ.get("GRADE_OPEN_USER_MAX_CONCURRENT", "2")))
GRADE_OPEN_LIMITER = xf_proxy.BoundedConcurrencyLimiter(
    name="grade_open",
    max_concurrent=GRADE_OPEN_MAX_CONCURRENT,
    max_queue=GRADE_OPEN_MAX_QUEUE,
    queue_wait_sec=GRADE_OPEN_QUEUE_WAIT_SEC,
    per_caller_max_inflight=GRADE_OPEN_USER_MAX_CONCURRENT,
    retry_after_sec=2,
    busy_message="开放题判分队列繁忙，请稍后重试",
)
PAPER_JOBS_FILE = Path(os.environ.get("PAPER_JOBS_FILE", str(Path(__file__).resolve().parent / "data" / "paper_jobs.json")))
PAPER_JOBS = paper_job_store.PaperJobStore(
    max_jobs=max(1, int(os.environ.get("PAPER_JOBS_MAX", "64"))),
    ttl_seconds=max(60.0, float(os.environ.get("PAPER_JOBS_TTL_SEC", "3600"))),
    persist_path=PAPER_JOBS_FILE,
)


def _use_lightweight_tts() -> bool:
    return os.environ.get("VPS_LIGHTWEIGHT_TTS", "1").strip().lower() not in (
        "0",
        "false",
        "no",
        "off",
    )
_BACKGROUND_JOB_TASKS: set[asyncio.Task] = set()
_BACKGROUND_JOB_TASKS_BY_ID: dict[str, asyncio.Task] = {}
_GENERATED_INDEX_LOCK = threading.Lock()
_PARTA_EXTRACT_LOCKS: dict[str, asyncio.Lock] = {}
MAX_XF_PCM_BYTES = 12 * 1024 * 1024  # 12 MB (~6+ min @ 16kHz/16-bit mono)


DIFFICULTY_GUIDANCE = {
    "basic": (
        "基础入门",
        "保持英语听说三部分（Part A/B/C）标准题型结构不变，优先选用常用基础高频词，句子结构简明流畅，Part B 对话与五答线索直接明了，Part C 故事脉络清晰、便于抓点复述。",
    ),
    "standard": (
        "标准实战",
        "严格对标标准英语听说测试的难度、语篇长度、词频与设问逻辑，句式自然规范，兼顾基础信息提取与区分度设问。",
    ),
    "advanced": (
        "进阶突破",
        "在标准英语听说题型基础上适度提高挑战性，自然融入复合长句、同义替换、数字/时间干扰信息与轻微推理设问，强化细节抓取与精准表达能力。",
    ),
    "challenge": (
        "极限挑战",
        "保持英语听说三部分题型结构与规定词数不变，显著提升语篇信息密度与词汇广度，灵活运用复杂长难句、多处同义改写、数字/时间/因果多重干扰项及深层推理设问，全面考验听力辨析与口语组织上限。",
    ),
}

DIFFICULTY_ALIASES = {"easy": "basic", "hard": "advanced"}


RANDOM_TOPICS = [
    "舞狮传承", "维修咖啡馆", "古扇展览", "老年时装模特", "生态办公楼", "校园马拉松",
    "夜间学习夜校", "乡村墙画", "年轻人租住养老院", "学校图书馆改造", "拍摄自然摄影", "行走丝绸之路",
    "中国茶文化讲座", "乌镇戏剧节", "慢旅行", "打工度假", "电子作业系统", "植树造林",
    "野生动物保护", "校园园艺", "垃圾分类志愿活动", "智能机器人", "手工陶瓷作坊", "科学实验室开放日",
]


def count_english_words(text: str) -> int:
    return len(re.findall(r"[A-Za-z]+(?:['-][A-Za-z]+)*", text or ""))


VALID_SECTIONS = ("full", "part_a", "part_b", "part_c")


def _normalize_section(raw: Optional[str]) -> str:
    key = (raw or "full").strip().lower()
    return key if key in VALID_SECTIONS else "full"


class CustomLlmPayload(BaseModel):
    protocol: str = "openai"
    base_url: str
    api_key: str
    model: str = ""


class GenerateRequest(BaseModel):
    topic: Optional[str] = None
    paper_id: Optional[str] = None
    difficulty: str = "standard"
    section: str = "full"
    client_id: Optional[str] = None
    model: Optional[str] = None
    custom_llm: Optional[CustomLlmPayload] = None


class CancelPaperJobRequest(BaseModel):
    job_id: Optional[str] = None
    paper_id: Optional[str] = None
    access_token: Optional[str] = None


class GradeOpenRequest(BaseModel):
    task_type: str
    prompt: str
    student_transcript: str
    key_points: list[str] = []
    full_score: float = 2.0
    reference_answer: str = ""
    grading_weights: Optional[dict[str, float]] = None
    custom_llm: Optional[CustomLlmPayload] = None


class XfIseRequest(BaseModel):
    text: str
    category: str = "read_chapter"
    pcm_b64: str


class XfIatRequest(BaseModel):
    pcm_b64: str


def _build_open_grade_prompt(req: GradeOpenRequest) -> str:
    sample_score = "2.0" if req.full_score <= 2.5 else "18.5"
    transcript_text = req.student_transcript.strip() or "(空，未检测到作答)"
    if "提问" in req.task_type:
        task_rule = (
            f"评分细则（Part B 角色扮演-三问，满分 {req.full_score}，整板块三问共 6 分 + 五答共 10 分 = 16 分）：\n"
            "- 本题严格按「语言 1.0 分 + 信息 1.0 分」拆分评判，最小计分刻度 0.5：\n"
            "  1) 语言维度（1.0 分）：语法、选词正确，疑问句型结构完整。高频失分点：疑问句型错误、语序错误、时态错误、人称和数错误、语法结构不完整。\n"
            "  2) 信息维度（1.0 分）：完整传递中文提示中的所有信息要素。高频失分点：疑问词后名词漏译、频率词漏译、选择疑问句选项漏译、修饰成分漏译。\n"
            f"- 语义准确且语法正确给满分 {req.full_score}；任一维度轻微瑕疵扣 0.5；明显失分按维度各扣 0.5~1.0；答非所问、未作答或完全无法理解给 0.0；\n"
            "- 参考答案中以 \" / \" 分隔的多个句子为等价问法，命中任一或语义等价即可；\n"
            "- 下方「参考关键词」仅是多个等价表达的词池，绝不要求全部命中；\n"
            "- 考生转写来自语音识别（ASR），请容忍标点缺失、大小写、数字/英文拼写差异（如 2 与 two）及轻微同音误差。"
        )
    elif "回答" in req.task_type:
        task_rule = (
            f"评分细则（Part B 角色扮演-五答，满分 {req.full_score}，整板块三问共 6 分 + 五答共 10 分 = 16 分）：\n"
            "- 本题严格按「语言 1.0 分 + 信息 1.0 分」拆分评判，最小计分刻度 0.5：\n"
            "  1) 语言维度（1.0 分）：语法、选词不影响信息理解。高频失分点：人称和数错误、语序错误、语法结构不完整、语音错误。简短回答（如 \"For two years.\" / \"A friend.\"）同样满分，不要求完整长句。\n"
            "  2) 信息维度（1.0 分）：准确抓取并传递计算机回答中的关键信息。高频失分点：信息抓取错误、笔记方法不当导致漏听、无法还原信息、听不懂提问。\n"
            f"- 信息准确且语法不影响理解给满分 {req.full_score}；任一维度轻微瑕疵扣 0.5；仅答出部分关键信息或表达有明显错误给 0.5~1.0；答非所问、未作答或核心信息错误给 0.0；\n"
            "- 参考答案中以 \" / \" 分隔的多个句子为等价表达，命中任一或语义等价即可；\n"
            "- 下方「参考关键词」仅是多个等价表达的词池，绝不要求全部命中；\n"
            "- 考生转写来自语音识别（ASR），请容忍标点缺失、大小写、数字/英文拼写差异（如 2 与 two）及轻微同音误差。"
        )
    else:
        task_rule = (
            f"评分细则（{req.task_type}，满分 {req.full_score}）：\n"
            "- 按要点覆盖（约 60%）与语言表达/连贯性（约 40%）综合给分，最小计分刻度 0.5；\n"
            "- 考生转写来自语音识别（ASR），请容忍标点缺失、大小写、数字/英文拼写差异（如 2 与 two）及轻微同音误差；\n"
            "- 若核心情节与参考答案一致，即使换用同义表达也应正常给分。"
        )
    return (
        "你是广东高考英语听说考试（CELST）阅卷老师。请按以下评分标准为考生转写回答打分，并只输出一个合法 JSON 对象（不要包含 Markdown 代码块或多余说明）。\n"
        f"题型: {req.task_type}\n"
        f"题目要求: {req.prompt}\n"
        f"满分: {req.full_score}\n"
        f"参考答案（等价表达以 \" / \" 分隔）: {req.reference_answer}\n"
        f"参考关键词（仅作词池参考，勿机械要求全部命中）: {json.dumps(req.key_points, ensure_ascii=False)}\n"
        f"考生语音转写: {transcript_text}\n\n"
        "评分铁律：若考生语音转写为空、仅含无意义噪音/标点或未作答，必须严格给 0.0 分（score 必须为 0，hit 必须为空数组）。\n\n"
        f"{task_rule}\n\n"
        "输出格式（严格 JSON，分值按 0.5 刻度）:\n"
        f"{{\"score\": {sample_score}, \"hit\": [\"命中的要点\"], \"missed\": [\"遗漏的要点\"], \"feedback\": \"一句简短中文语法与改进建议\"}}\n"
    )


def _parse_grade_payload(raw: str, full_score: float, key_points: list[str]) -> dict:
    obj = apg.extract_json(raw)
    raw_score = obj.get("score", 0)
    try:
        numeric_score = float(raw_score)
    except (TypeError, ValueError):
        numeric_score = 0.0
    max_score = max(0.0, float(full_score))
    clamped = round(min(max(numeric_score, 0.0), max_score) * 2.0) / 2.0
    hit_raw = obj.get("hit") if isinstance(obj.get("hit"), list) else []
    missed_raw = obj.get("missed") if isinstance(obj.get("missed"), list) else []
    return {
        "score": clamped,
        "hit": [str(e) for e in hit_raw],
        "missed": [str(e) for e in missed_raw] if missed_raw else (list(key_points) if not hit_raw and clamped == 0.0 else []),
        "feedback": str(obj.get("feedback") or "已按要点完成评估"),
    }


def _check_token(
    x_access_token: Optional[str],
    request: Optional[Request] = None,
) -> None:
    if request is not None:
        if auth.get_optional_user(request) is not None:
            return
        revoked_fn = getattr(auth, "get_revoked_session_error", None)
        if callable(revoked_fn):
            revoked_err = revoked_fn(request)
            if revoked_err is not None:
                raise revoked_err
    expected = os.environ.get("ACCESS_TOKEN", "").strip()
    if expected and not hmac.compare_digest((x_access_token or "").strip(), expected):
        raise HTTPException(status_code=401, detail="访问口令无效或缺失（X-Access-Token）")


DEFAULT_SPARK_BASE_URL = "https://maas-api.cn-huabei-1.xf-yun.com/v2"
DEFAULT_SPARK_MODEL = "spark-x2.6-4b"


def _spark_config() -> tuple[str, str, str]:
    api_key = os.environ.get("SPARK_API_KEY", "").strip()
    base_url = os.environ.get("SPARK_BASE_URL", "").strip() or DEFAULT_SPARK_BASE_URL
    model = os.environ.get("SPARK_MODEL", "").strip() or DEFAULT_SPARK_MODEL
    return api_key, base_url, model


def _active_providers() -> list[str]:
    try:
        from server import llm_failover as _lf  # type: ignore
    except ImportError:
        import sys as _sys
        from pathlib import Path as _Path

        _root = str(_Path(__file__).resolve().parent.parent)
        if _root not in _sys.path:
            _sys.path.insert(0, _root)
        from server import llm_failover as _lf  # type: ignore
    return _lf.active_provider_labels(os.environ)


def _normalize_difficulty(raw: Optional[str]) -> str:
    key = (raw or "standard").strip().lower()
    key = DIFFICULTY_ALIASES.get(key, key)
    return key if key in DIFFICULTY_GUIDANCE else "standard"


def _format_clip_descriptions(prefetched: dict) -> str:
    lines = [f"随机纪录片视觉主题：{prefetched.get('theme', 'nature & daily life')}"]
    for i, clip in enumerate(prefetched.get("clips") or [], 1):
        desc = clip.get("description") or clip.get("title") or clip.get("query") or "scenic view"
        tags = ", ".join(clip.get("tags") or [])
        dur_val = part_a_video._safe_float(clip.get("duration_sec"), 0.0)
        dur_hint = f" [时长约 {int(round(dur_val))}s]" if dur_val > 0 else ""
        extra = f" (tags: {tags})" if tags else ""
        lines.append(f"  视频片段 {i}{dur_hint}: {desc}{extra}")
    return "\n".join(lines)


def _build_user_prompt(topic: str, paper_id: str, difficulty: str, prefetched: Optional[dict] = None) -> str:
    label, guidance = DIFFICULTY_GUIDANCE[difficulty]
    clip_block = ""
    if prefetched:
        clip_block = (
            "\n\n【Part A 随机抓取的真实视频素材描述】\n"
            f"{_format_clip_descriptions(prefetched)}\n"
            "硬性要求：partA.text 必须紧紧围绕以上视频素材画面编写旁白字幕，"
            "总词数严格控制在 95~110 词（建议 98~106 词，共 7~9 句简洁短句，每句约 10~17 词，避免超长复合句以保证单句字幕不超过两行），严禁超出范围！"
        )
    return (
        f"Part B/C 随机主题：{topic}\n"
        f"难度要求（{label}）：{guidance}\n"
        f"试卷ID：{paper_id}\n"
        f"标题格式要求：title 请直接写 \"AI 模拟卷 · {topic}\"，不要加 \"广东高考英语听说模拟卷\" 前缀。\n"
        f"真题量化要求（对标 2016–2025 共 40 套真题）：Part B 初始对话 85~115 词（6~8 轮），"
        f"三问电脑回答 45~70 词，五答按信息顺序（第 1~2 题考对话，第 3~5 题依次考三问回答）；"
        f"Part C storyTranscript 严格 185~210 词（约 90~100 秒），recordSec 设为 120。"
        f"{clip_block}\n"
        "请命制完整模拟卷，只输出 JSON。"
    )


def _parse_dialogue_lines_from_transcript(transcript: str) -> list[dict]:
    """从 dialogueTranscript 中提取 M:/W:/F:/Man:/Woman: 行作为 dialogueLines 兜底。"""
    pattern = re.compile(r"^\s*(M|W|F|Man|Woman|Male|Female|Boy|Girl)\s*[:：]\s*(.+?)\s*$", re.IGNORECASE)
    lines: list[dict] = []
    for raw_line in (transcript or "").splitlines():
        m = pattern.match(raw_line)
        if not m:
            continue
        tag = m.group(1).lower()
        text = m.group(2).strip()
        if not text:
            continue
        speaker = "M" if tag in ("m", "man", "male", "boy") else "F"
        lines.append({"speaker": speaker, "text": text})
    return lines


def _sanitize_dialogue_lines(raw_lines: Any, transcript: str = "") -> list[dict]:
    """规范化 dialogueLines 为 [{'speaker': 'M'|'F', 'text': '...'}]，必要时从 transcript 提取兜底。"""
    lines: list[dict] = []
    if isinstance(raw_lines, list):
        for item in raw_lines:
            if not isinstance(item, dict):
                continue
            text = str(item.get("text") or "").strip()
            if not text:
                continue
            raw_sp = str(item.get("speaker") or "F").strip().lower()
            speaker = "M" if raw_sp in ("m", "man", "male", "boy") else "F"
            lines.append({"speaker": speaker, "text": text})
    if not lines and transcript:
        lines = _parse_dialogue_lines_from_transcript(transcript)
    return lines


def _pick_alias(d: dict, canonical: str, aliases: tuple[str, ...]) -> None:
    if canonical not in d or d[canonical] is None:
        for alt in aliases:
            if alt in d and d[alt] is not None:
                d[canonical] = d[alt]
                break


def _normalize_str_list(raw: Any) -> list[str]:
    if not isinstance(raw, list):
        return []
    out: list[str] = []
    for item in raw:
        s = str(item or "").strip()
        if s:
            out.append(s)
    return out


def _coerce_dict_list(raw_val) -> list[dict]:
    if isinstance(raw_val, list):
        return [item for item in raw_val if isinstance(item, dict)]
    if isinstance(raw_val, dict):
        def _sort_key(k):
            sk = str(k)
            m = re.search(r"(\d+)", sk)
            return (0, int(m.group(1)), sk) if m else (1, 0, sk)

        return [v for _, v in sorted(raw_val.items(), key=lambda kv: _sort_key(kv[0])) if isinstance(v, dict)]
    return []


def _normalize_part_b(part_b: dict) -> None:
    _pick_alias(part_b, "scenarioZh", ("scenario_zh",))
    _pick_alias(part_b, "vocabHints", ("vocab_hints",))
    _pick_alias(part_b, "dialogueAudio", ("dialogue_audio",))
    _pick_alias(part_b, "dialoguePlayCount", ("dialogue_play_count",))
    _pick_alias(part_b, "dialogueTranscript", ("dialogue_transcript",))
    _pick_alias(part_b, "dialogueLines", ("dialogue_lines", "DialogueLines"))
    _pick_alias(
        part_b,
        "threeQuestions",
        ("three_questions", "ThreeQuestions", "questions", "askQuestions", "ask_questions"),
    )
    _pick_alias(
        part_b,
        "fiveAnswers",
        ("five_answers", "FiveAnswers", "answers", "answerQuestions", "answer_questions"),
    )
    part_b.setdefault("title", "Part B Role Play（角色扮演）")
    part_b.setdefault("fullScore", 16)
    part_b["scenarioZh"] = str(part_b.get("scenarioZh") or "").strip()
    if not isinstance(part_b.get("vocabHints"), list):
        part_b["vocabHints"] = []
    raw_three_q = part_b.get("threeQuestions")
    if isinstance(raw_three_q, (list, dict)):
        three_q = _coerce_dict_list(raw_three_q)
        for q in three_q:
            _pick_alias(q, "promptZh", ("prompt_zh", "questionZh", "question_zh", "prompt"))
            _pick_alias(
                q,
                "computerReplyTranscript",
                (
                    "computer_reply_transcript",
                    "computerReply",
                    "computer_reply",
                    "replyTranscript",
                    "reply_transcript",
                    "reply",
                ),
            )
            _pick_alias(q, "computerReplyAudio", ("computer_reply_audio",))
            _pick_alias(q, "keyPoints", ("key_points",))
            _pick_alias(q, "prepareSec", ("prepare_sec",))
            _pick_alias(q, "recordSec", ("record_sec",))
            q.setdefault("prepareSec", 20)
            q.setdefault("recordSec", 10)
            if not isinstance(q.get("keyPoints"), list):
                q["keyPoints"] = []
            if not isinstance(q.get("references"), list):
                q["references"] = []
        valid_three = [
            q
            for q in three_q
            if str(q.get("promptZh") or "").strip() and str(q.get("computerReplyTranscript") or "").strip()
        ]
        part_b["threeQuestions"] = valid_three[:3] if len(valid_three) >= 3 else three_q
    raw_five_a = part_b.get("fiveAnswers")
    if isinstance(raw_five_a, (list, dict)):
        five_a = _coerce_dict_list(raw_five_a)
        for q in five_a:
            _pick_alias(q, "questionEn", ("question_en", "question", "promptEn", "prompt_en"))
            _pick_alias(q, "questionAudio", ("question_audio",))
            _pick_alias(q, "keyPoints", ("key_points",))
            _pick_alias(q, "prepareSec", ("prepare_sec",))
            _pick_alias(q, "recordSec", ("record_sec",))
            q.setdefault("prepareSec", 10)
            q.setdefault("recordSec", 10)
            if not isinstance(q.get("keyPoints"), list):
                q["keyPoints"] = []
            if not isinstance(q.get("references"), list):
                q["references"] = []
        valid_five = [q for q in five_a if str(q.get("questionEn") or "").strip()]
        part_b["fiveAnswers"] = valid_five[:5] if len(valid_five) >= 5 else five_a


def _normalize_part_c(part_c: dict) -> None:
    _pick_alias(part_c, "storyTranscript", ("story_transcript",))
    _pick_alias(part_c, "storyHintZh", ("story_hint_zh",))
    _pick_alias(part_c, "storyAudio", ("story_audio",))
    _pick_alias(part_c, "keyPoints", ("key_points",))
    _pick_alias(part_c, "sampleAnswer", ("sample_answer",))
    _pick_alias(part_c, "playCount", ("play_count",))
    _pick_alias(part_c, "prepareSec", ("prepare_sec",))
    _pick_alias(part_c, "recordSec", ("record_sec",))
    part_c.setdefault("title", "Part C Retelling（故事复述）")
    part_c.setdefault("fullScore", 24)
    part_c.setdefault("storyAudio", "media/partC/story.mp3")
    part_c.setdefault("playCount", 2)
    part_c.setdefault("prepareSec", 60)
    part_c.setdefault("recordSec", 120)
    part_c.setdefault("sampleAnswer", "")
    part_c["storyHintZh"] = str(part_c.get("storyHintZh") or "").strip()
    part_c["storyTranscript"] = str(part_c.get("storyTranscript") or "").strip()
    part_c["keyPoints"] = _normalize_str_list(part_c.get("keyPoints"))


def _parse_paper_response(raw: str) -> tuple[dict, list]:
    """解析并校验大模型返回的试卷结构（兼容顶层 partA/B/C 与常见蛇形键名，词数留给后续自动改写环节修正）。"""
    parsed = apg.extract_json(raw)
    if not isinstance(parsed, dict):
        raise ValueError("返回内容不是 JSON 对象")
    _pick_alias(parsed, "partA", ("PartA", "part_a", "part_A"))
    _pick_alias(parsed, "partB", ("PartB", "part_b", "part_B"))
    _pick_alias(parsed, "partC", ("PartC", "part_c", "part_C"))
    _pick_alias(parsed, "dialogueLines", ("dialogue_lines", "DialogueLines"))

    manifest = parsed.get("manifest")
    dialogue_lines = parsed.get("dialogueLines")
    if isinstance(manifest, dict):
        _pick_alias(manifest, "partA", ("PartA", "part_a", "part_A"))
        _pick_alias(manifest, "partB", ("PartB", "part_b", "part_B"))
        _pick_alias(manifest, "partC", ("PartC", "part_c", "part_C"))
        for k in ("partA", "partB", "partC"):
            if not isinstance(manifest.get(k), dict) and isinstance(parsed.get(k), dict):
                manifest[k] = parsed[k]
    elif isinstance(parsed.get("partA"), dict) or isinstance(parsed.get("partB"), dict) or isinstance(parsed.get("partC"), dict):
        manifest = {
            k: v
            for k, v in parsed.items()
            if k not in ("dialogueLines", "dialogue_lines", "DialogueLines")
        }
    else:
        raise ValueError("缺少 manifest 对象")

    part_a = manifest.get("partA")
    part_b = manifest.get("partB")
    part_c = manifest.get("partC")
    if not isinstance(part_a, dict) or not isinstance(part_b, dict) or not isinstance(part_c, dict):
        raise ValueError("manifest 缺少 partA/partB/partC 对象")

    _normalize_part_b(part_b)
    _normalize_part_c(part_c)

    raw_dialogue_lines = dialogue_lines or manifest.get("dialogueLines") or part_b.get("dialogueLines")
    dialogue_lines = _sanitize_dialogue_lines(
        raw_dialogue_lines,
        str(part_b.get("dialogueTranscript") or ""),
    )
    if not dialogue_lines:
        raise ValueError("缺少有效的 dialogueLines 数组")
    if not str(part_a.get("text") or "").strip():
        raise ValueError("partA.text 为空")
    if not str(part_b.get("scenarioZh") or "").strip():
        raise ValueError("partB.scenarioZh 为空")
    three_q = part_b.get("threeQuestions") or []
    five_a = part_b.get("fiveAnswers") or []
    if len(three_q) != 3:
        raise ValueError(f"partB.threeQuestions 必须正好 3 题（当前 {len(three_q)} 题）")
    for idx, q in enumerate(three_q, 1):
        if not isinstance(q, dict) or not str(q.get("promptZh") or "").strip() or not str(q.get("computerReplyTranscript") or "").strip():
            raise ValueError(f"partB.threeQuestions[{idx}] 缺少 promptZh 或 computerReplyTranscript")
    if len(five_a) != 5:
        raise ValueError(f"partB.fiveAnswers 必须正好 5 题（当前 {len(five_a)} 题）")
    for idx, q in enumerate(five_a, 1):
        if not isinstance(q, dict) or not str(q.get("questionEn") or "").strip():
            raise ValueError(f"partB.fiveAnswers[{idx}] 缺少 questionEn")
    if not str(part_c.get("storyHintZh") or "").strip():
        raise ValueError("partC.storyHintZh 为空")
    if not str(part_c.get("storyTranscript") or "").strip():
        raise ValueError("partC.storyTranscript 为空")
    if len(part_c.get("keywords") or []) != 5:
        raise ValueError("partC.keywords 必须正好 5 个")
    if not part_c.get("keyPoints"):
        raise ValueError("partC.keyPoints 不能为空")
    return manifest, dialogue_lines


async def _resolve_custom_spec_if_requested(
    model: Optional[str],
    custom_llm: Optional[CustomLlmPayload],
) -> Optional[llm_failover.ProviderSpec]:
    mid = llm_failover.normalize_model_id(model)
    if not mid.startswith("custom:"):
        return None
    if custom_llm is None:
        raise HTTPException(status_code=400, detail="使用自定义模型时缺少 custom_llm 接口配置")
    try:
        return await llm_failover.build_custom_provider_spec(
            custom_llm.model_dump(),
            model_override=mid[7:].strip(),
        )
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"自定义大模型接口配置无效：{exc}")


async def _generate_with_failover(
    topic: str,
    paper_id: str,
    difficulty: str,
    prefetched: Optional[dict] = None,
    override_prompt: Optional[str] = None,
    system_text: Optional[str] = None,
    parse_fn=None,
    on_progress: Optional[Callable[[float, str], None]] = None,
    model: Optional[str] = None,
    custom_spec: Optional[llm_failover.ProviderSpec] = None,
) -> llm_failover.FailoverResult:
    prompt_text = override_prompt or _build_user_prompt(topic, paper_id, difficulty, prefetched)
    keyframes_b64 = None
    if prefetched and not override_prompt:
        keyframes_b64 = (prefetched.get("keyframes_b64") or [])[:4]
    try:
        return await llm_failover.generate_with_failover(
            prompt_text=prompt_text,
            system_text=system_text or apg.SYSTEM_PROMPT,
            keyframes_b64=keyframes_b64,
            parse_fn=parse_fn,
            on_progress=on_progress,
            model_id=model,
            custom_spec=custom_spec,
        )
    except llm_failover.NoProvidersConfiguredError as e:
        raise HTTPException(status_code=503, detail=str(e))
    except llm_failover.AllProvidersFailedError as e:
        raise HTTPException(status_code=503, detail=str(e))


def _enforce_builtin_spark_access(
    request: Request,
    *,
    user: Optional[dict] = None,
    model: Optional[str] = None,
    grading_weights: Optional[dict] = None,
    custom_active: bool = False,
    capability: str = "generation",
) -> Optional[JSONResponse]:
    if not llm_failover.uses_builtin_spark(
        model_id=model,
        model_weights=grading_weights,
        custom_llm_active=custom_active,
        capability=capability,
    ):
        return None
    store = auth.get_store()
    if user is not None:
        allowed = store.can_user_use_builtin_spark(str(user["user_id"]))
    else:
        resolved = auth.get_current_user(request)
        if resolved is not None:
            allowed = store.can_user_use_builtin_spark(str(resolved["user_id"]))
        else:
            allowed = not store.is_builtin_spark_restricted()
    if allowed:
        return None
    return JSONResponse(
        {
            "ok": False,
            "code": "builtin_spark_access_denied",
            "error": auth.core.BUILTIN_SPARK_ACCESS_DENIED_MSG,
            "detail": auth.core.BUILTIN_SPARK_ACCESS_DENIED_MSG,
        },
        status_code=403,
        headers=_NO_CACHE_HEADERS,
    )


async def _adjust_part_a_text_length(
    text: str,
    prefetched: dict,
    topic: str,
    paper_id: str,
    difficulty: str,
    *,
    model: Optional[str] = None,
    custom_spec: Optional[llm_failover.ProviderSpec] = None,
) -> str:
    """Rewrites Part A narration if outside 94~115 words while staying faithful to the video clips (up to 3 attempts)."""
    def _distance(wc_val: int) -> int:
        if wc_val < 94:
            return 94 - wc_val
        if wc_val > 115:
            return wc_val - 115
        return 0

    def _parse_adjusted_text(raw_text: str) -> str:
        obj = apg.extract_json(raw_text)
        cleaned = re.sub(r"\s+", " ", re.sub(r"[()\[\]]", " ", str(obj.get("text", "")))).strip()
        if not cleaned:
            raise ValueError("改写结果缺少 text")
        return cleaned

    current = text
    best = text
    best_dist = _distance(count_english_words(text))
    if best_dist == 0:
        return text

    clip_desc = _format_clip_descriptions(prefetched)
    for attempt in range(3):
        cur_wc = count_english_words(current)
        if cur_wc < 94:
            delta = max(12, 104 - cur_wc)
            direction = f"当前仅 {cur_wc} 词（偏短，必须增加约 {delta} 个英文单词，补充 1~2 句画面细节，使总词数落在 100~108 词之间）"
        else:
            delta = max(10, cur_wc - 104)
            direction = f"当前 {cur_wc} 词（偏长，必须删减约 {delta} 个英文单词，使总词数落在 100~108 词之间）"
        prompt = (
            f"请将下面基于视频素材的英语朗读短文改写为严格 100~108 个英文单词（绝对不能少于 94 词或多于 115 词），"
            f"写成 7~9 句简洁短句（每句约 10~17 词，避免超长复合句），保留视频画面信息，严禁出现任何括号或方括号。只输出 JSON：{{\"text\": \"...\"}}。\n\n"
            f"第 {attempt + 1} 次改写要求：{direction}\n视频素材：\n{clip_desc}\n\n原稿：{current}"
        )
        try:
            gen_kwargs: dict[str, Any] = {}
            if model:
                gen_kwargs["model"] = model
            if custom_spec is not None:
                gen_kwargs["custom_spec"] = custom_spec
            res = await _generate_with_failover(
                topic,
                paper_id,
                difficulty,
                override_prompt=prompt,
                system_text="You are an expert English editor. Output only valid JSON with key \"text\".",
                parse_fn=_parse_adjusted_text,
                **gen_kwargs,
            )
            candidate = res.parsed
            if not candidate:
                continue
            cand_dist = _distance(count_english_words(candidate))
            if cand_dist == 0:
                return candidate
            if cand_dist < best_dist:
                best = candidate
                best_dist = cand_dist
                current = candidate
        except asyncio.CancelledError:
            raise
        except Exception:
            continue

    # Fallback when full rewrites still miss 94~115 slightly (small LLMs often miscount by a few words).
    best_wc = count_english_words(best)
    if best_wc > 115:
        sents = part_a_video.split_sentences(best)
        while len(sents) > 2:
            trimmed = " ".join(sents[:-1]).strip()
            t_wc = count_english_words(trimmed)
            if 94 <= t_wc <= 115:
                return trimmed
            if t_wc < 94:
                break
            sents = sents[:-1]
        best_wc = count_english_words(best)

    if best_wc < 94:
        def _parse_extra_sentence(raw_text: str) -> str:
            obj = apg.extract_json(raw_text)
            cleaned = re.sub(r"\s+", " ", re.sub(r"[()\[\]]", " ", str(obj.get("extraSentence", "")))).strip()
            if not cleaned:
                raise ValueError("改写结果缺少 extraSentence")
            if cleaned[-1] not in ".!?":
                cleaned += "."
            return cleaned

        for _ in range(2):
            cur_wc = count_english_words(best)
            need_min = max(1, 94 - cur_wc)
            need_max = max(need_min, 115 - cur_wc)
            target_n = min(need_max, max(need_min, 104 - cur_wc))
            append_prompt = (
                f"下面英语朗读短文目前为 {cur_wc} 词，略短于 94~115 词要求。"
                f"请严格只写 1 句自然衔接的结尾英文句子（词数必须在 {need_min}~{need_max} 词之间，目标约 {target_n} 词），"
                f"内容需与原稿和视频画面一致，严禁出现括号或方括号。"
                f"只输出 JSON：{{\"extraSentence\": \"...\"}}。\n\n"
                f"视频素材：\n{clip_desc}\n\n原稿：{best}"
            )
            try:
                gen_kwargs: dict[str, Any] = {}
                if model:
                    gen_kwargs["model"] = model
                if custom_spec is not None:
                    gen_kwargs["custom_spec"] = custom_spec
                res = await _generate_with_failover(
                    topic,
                    paper_id,
                    difficulty,
                    override_prompt=append_prompt,
                    system_text="You are an expert English editor. Output only valid JSON with key \"extraSentence\".",
                    parse_fn=_parse_extra_sentence,
                    **gen_kwargs,
                )
                extra = res.parsed
                if not extra:
                    continue
                candidate = f"{best.rstrip()} {extra}".strip()
                cand_dist = _distance(count_english_words(candidate))
                if cand_dist == 0:
                    return candidate
                if cand_dist < best_dist:
                    best = candidate
                    best_dist = cand_dist
            except asyncio.CancelledError:
                raise
            except Exception:
                continue

    return best


async def _adjust_part_c_story_length(
    story: str,
    topic: str,
    paper_id: str,
    difficulty: str,
    *,
    model: Optional[str] = None,
    custom_spec: Optional[llm_failover.ProviderSpec] = None,
) -> str:
    """Rewrites Part C story transcript if outside 160~240 words (up to 3 attempts)."""
    def _distance(wc_val: int) -> int:
        if wc_val < 160:
            return 160 - wc_val
        if wc_val > 240:
            return wc_val - 240
        return 0

    def _parse_adjusted_story(raw_text: str) -> str:
        obj = apg.extract_json(raw_text)
        cleaned = re.sub(r"\s+", " ", re.sub(r"[()\[\]]", " ", str(obj.get("storyTranscript", "")))).strip()
        if not cleaned:
            raise ValueError("改写结果缺少 storyTranscript")
        return cleaned

    current = story
    best = story
    best_dist = _distance(count_english_words(story))
    if best_dist == 0:
        return story

    for attempt in range(3):
        cur_wc = count_english_words(current)
        if cur_wc < 160:
            delta = max(35, 198 - cur_wc)
            direction = (
                f"当前仅 {cur_wc} 词（偏短，必须至少增加 {delta} 个英文单词，"
                f"补充 2~3 句具体的经过、细节或人物反应，使总词数落在 190~215 词之间）"
            )
        else:
            delta = max(25, cur_wc - 200)
            direction = f"当前 {cur_wc} 词（偏长，必须删减约 {delta} 个英文单词，使总词数落在 185~210 词之间）"
        prompt = (
            f"请将下面第三人称过去时英语记叙文故事改写为严格 185~215 个英文单词（绝对不能少于 160 词或多于 240 词），"
            f"保留核心人物、冲突与结局，严禁出现任何括号或方括号。只输出 JSON：{{\"storyTranscript\": \"...\"}}。\n\n"
            f"第 {attempt + 1} 次改写要求：{direction}\n原稿：{current}"
        )
        try:
            gen_kwargs: dict[str, Any] = {}
            if model:
                gen_kwargs["model"] = model
            if custom_spec is not None:
                gen_kwargs["custom_spec"] = custom_spec
            res = await _generate_with_failover(
                topic,
                paper_id,
                difficulty,
                override_prompt=prompt,
                system_text="You are an expert English editor. Output only valid JSON with key \"storyTranscript\".",
                parse_fn=_parse_adjusted_story,
                **gen_kwargs,
            )
            candidate = res.parsed
            if not candidate:
                continue
            cand_dist = _distance(count_english_words(candidate))
            if cand_dist == 0:
                return candidate
            if cand_dist < best_dist:
                best = candidate
                best_dist = cand_dist
                current = candidate
        except asyncio.CancelledError:
            raise
        except Exception:
            continue
    return best


def _sanitize_id(raw_id: Optional[str]) -> str:
    if raw_id:
        cleaned = re.sub(r"[^a-zA-Z0-9_-]", "-", raw_id.strip())[:48].strip("-")
        if cleaned:
            return cleaned
    return "celst-srv-" + datetime.datetime.utcnow().strftime("%Y%m%d%H%M%S")


def _read_generated_index() -> list:
    idx_file = GENERATED_DIR / "index.json"
    if not idx_file.exists():
        return []
    try:
        data = json.loads(idx_file.read_text(encoding="utf-8"))
        return data if isinstance(data, list) else []
    except Exception:
        return []


@app.get("/health")
async def health():
    count = len(_read_generated_index())
    return {
        "status": "ok",
        "server_utc_ts": int(datetime.datetime.now(datetime.timezone.utc).timestamp()),
        "version": app.version,
        "difficulties": list(DIFFICULTY_GUIDANCE.keys()),
        "providers": _active_providers(),
        "ffmpeg": bool(shutil.which("ffmpeg")),
        "part_a_voice": part_a_video.active_voice_engine(),
        "part_a_voice_presets": part_a_video.PARTA_VOICES,
        "stock_video_source": part_a_video.active_video_source(),
        "vps_video_storage": part_a_video.is_r2_part_a_hosting_ready(),
        "part_a_video_hosting": "r2_self_hosted" if part_a_video.is_r2_part_a_hosting_ready() else "disabled",
        "video_resolvers": ["bilibili", "youtube", "vimeo", "europeana", "pexels", "pixabay", "coverr", "wikimedia"],
        "generated_papers": count,
        "auth_required": bool(os.environ.get("ACCESS_TOKEN", "").strip()),
        "xf_speech_proxy": bool(xf_proxy.resolve_xf_credentials()),
        "xf_concurrency": XF_LIMITER.snapshot(),
        "grade_open_concurrency": GRADE_OPEN_LIMITER.snapshot(),
        "rust_native": rust_accel.rust_health_info(),
        "generate_paper_jobs": True,
        "generate_paper_job_cancel": True,
        "generation_strategy": llm_failover.describe_generation_strategy(),
        "grading_strategy": llm_failover.describe_grading_strategy(),
        "assistant_strategy": llm_failover.describe_assistant_strategy(),
        "auth": auth.auth_health_status(),
        "community": await community.feedback_health_status(),
        "secret_vault": secret_vault.vault_health_status(),
        "cf_acceleration": cf_optimize.cf_health_summary(),
    }


@app.get("/api/network/cf-ips")
async def get_cf_preferred_ips():
    """Return curated Cloudflare Anycast IPv4 candidates for native client acceleration."""
    return JSONResponse(cf_optimize.build_cf_ip_config(), headers=_NO_CACHE_HEADERS)


@app.get("/api/admin/network/cf-ips")
def get_admin_cf_ips(request: Request):
    _require_theme_admin(request)
    path = cf_optimize.cf_ip_config_path()
    return JSONResponse(
        {
            "ok": True,
            "config": cf_optimize.build_cf_ip_config(),
            "override": cf_optimize.load_cf_ip_override(path),
            "override_file": str(path),
            "has_override_file": path.is_file(),
        },
        headers=_NO_CACHE_HEADERS,
    )


async def _upsert_admin_cf_ips(request: Request) -> JSONResponse:
    _require_theme_admin(request)
    try:
        body = await request.json()
    except Exception as exc:
        raise HTTPException(status_code=400, detail="请求体必须是有效的 JSON 对象") from exc
    if not isinstance(body, dict):
        raise HTTPException(status_code=400, detail="请求体必须是 JSON 对象")
    try:
        override = cf_optimize.save_cf_ip_override(body)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return JSONResponse(
        {"ok": True, "override": override, "config": cf_optimize.build_cf_ip_config()},
        headers=_NO_CACHE_HEADERS,
    )


@app.put("/api/admin/network/cf-ips")
async def put_admin_cf_ips(request: Request):
    return await _upsert_admin_cf_ips(request)


@app.post("/api/admin/network/cf-ips")
async def post_admin_cf_ips(request: Request):
    return await _upsert_admin_cf_ips(request)


@app.delete("/api/admin/network/cf-ips")
def delete_admin_cf_ips(request: Request):
    _require_theme_admin(request)
    cleared = cf_optimize.clear_cf_ip_override()
    return JSONResponse(
        {"ok": True, "cleared": cleared, "config": cf_optimize.build_cf_ip_config()},
        headers=_NO_CACHE_HEADERS,
    )


@app.get("/api/llm/probe")
async def probe_llm_providers(
    live_ping: bool = Query(default=False),
    x_access_token: Optional[str] = Header(default=None),
):
    _check_token(x_access_token)
    results = await llm_failover.probe_all_providers(live_ping=live_ping)
    return JSONResponse(
        {
            "status": "ok",
            "generation_strategy": llm_failover.describe_generation_strategy(),
            "grading_strategy": llm_failover.describe_grading_strategy(),
            "assistant_strategy": llm_failover.describe_assistant_strategy(),
            "providers": results,
        },
        headers=_NO_CACHE_HEADERS,
    )


@app.get("/api/llm/models")
async def list_llm_models(request: Request):
    """Return available base models for Advanced Settings (contains no secrets)."""
    models = llm_failover.list_available_models()
    store = auth.get_store()
    restricted = store.is_builtin_spark_restricted()
    user = auth.get_current_user(request)
    spark_allowed = (
        store.can_user_use_builtin_spark(str(user["user_id"]))
        if user is not None
        else (not restricted)
    )
    for item in models:
        if item.get("id") == "spark":
            item["restricted"] = restricted
            item["accessible"] = spark_allowed
    return JSONResponse(
        {
            "ok": True,
            "status": "ok",
            "models": models,
        },
        headers=_NO_CACHE_HEADERS,
    )


@app.get("/api/video/resolve")
async def resolve_video(
    provider: str = Query(..., description="bilibili | youtube | vimeo | europeana | pexels | pixabay | coverr | wikimedia"),
    bvid: Optional[str] = Query(default=None),
    cid: Optional[int] = Query(default=None),
    page: int = Query(default=1, ge=1),
    qn: int = Query(default=64),
    video_id: Optional[str] = Query(default=None),
    query: Optional[str] = Query(default=None),
    count: int = Query(default=1, ge=1, le=10),
    min_duration: float = Query(default=45.0, ge=0.0, le=300.0),
    origin: Optional[str] = Query(default=None),
):
    """无状态视频直链 / 元数据解析接口（零视频下载、零视频字节经过 VPS）。"""
    kind = (provider or "").strip().lower()
    try:
        if kind == "bilibili":
            if not bvid:
                raise HTTPException(status_code=400, detail="bilibili 模式缺少 bvid 参数")
            return await video_resolver.resolve_bilibili(bvid=bvid, cid=cid, page=page, qn=qn)
        if kind == "youtube":
            if not video_id:
                raise HTTPException(status_code=400, detail="youtube 模式缺少 video_id 参数")
            return await video_resolver.resolve_youtube(video_id=video_id, origin=origin)
        if kind == "vimeo" and video_id:
            return await video_resolver.resolve_vimeo(video_id=video_id, origin=origin)
        if kind in ("pexels", "coverr", "vimeo", "europeana", "stock", "pixabay", "wikimedia"):
            return await video_resolver.resolve_stock_clips(
                query=query or "nature park",
                count=count,
                min_duration=min_duration,
                preferred_provider=None if kind == "stock" else kind,
            )
        raise HTTPException(status_code=400, detail=f"不支持的视频平台: {provider}")
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=503, detail=f"视频解析失败: {e}")


@app.get("/videos/{filename}")
def get_video_file(filename: str):
    del filename
    raise HTTPException(
        status_code=410,
        detail="本服务不存储或分发视频文件，请通过 /api/video/resolve 或客户端直连平台拉流。",
    )


@app.get("/api/theme/featured")
def get_featured_theme():
    return JSONResponse(
        {"ok": True, "theme": _load_featured_theme()},
        headers=_NO_CACHE_HEADERS,
    )


@app.get("/api/admin/theme/featured")
def get_admin_featured_theme(request: Request):
    _require_theme_admin(request)
    path = _featured_theme_file_path()
    return JSONResponse(
        {
            "ok": True,
            "theme": _load_featured_theme(),
            "presets": featured_theme_core.list_featured_theme_presets(),
            "builtin_shapes": list(featured_theme_core.BUILTIN_PARTICLE_SHAPES),
            "draw_capabilities": featured_theme_core.CUSTOM_DRAW_SCHEMA,
            "override_file": str(path),
            "has_override_file": path.is_file(),
        },
        headers=_NO_CACHE_HEADERS,
    )


async def _upsert_admin_featured_theme(request: Request) -> JSONResponse:
    _require_theme_admin(request)
    try:
        body = await request.json()
    except Exception as exc:
        raise HTTPException(status_code=400, detail="请求体必须是有效的 JSON 对象") from exc
    if not isinstance(body, dict):
        raise HTTPException(status_code=400, detail="请求体必须是 JSON 对象")

    try:
        updated = featured_theme_core.upsert_featured_theme(body)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return JSONResponse(
        {"ok": True, "theme": updated},
        headers=_NO_CACHE_HEADERS,
    )


@app.put("/api/admin/theme/featured")
async def put_admin_featured_theme(request: Request):
    return await _upsert_admin_featured_theme(request)


@app.post("/api/admin/theme/featured")
async def post_admin_featured_theme(request: Request):
    return await _upsert_admin_featured_theme(request)


@app.delete("/api/admin/theme/featured")
def delete_admin_featured_theme(request: Request):
    _require_theme_admin(request)
    cleared, _ = featured_theme_core.clear_featured_theme_file()
    return JSONResponse(
        {"ok": True, "cleared": cleared, "theme": _load_featured_theme()},
        headers=_NO_CACHE_HEADERS,
    )


@app.get("/api/exercises")
def list_exercises(
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=24, ge=1, le=60),
    section: str = Query(default="all"),
    q: str = Query(default=""),
):
    if page == 1 and not q and section == "all":
        try:
            EXERCISE_CATALOG.sync_from_online_bank_and_feed(BANK_MANAGER, FEED_MANAGER)
        except Exception:
            pass
    payload = EXERCISE_CATALOG.list_grouped_by_date(
        page=page,
        page_size=page_size,
        section=section,
        q=q,
    )
    return JSONResponse(payload, headers={"Cache-Control": "public, max-age=30"})


@app.get("/api/exercises/stats")
def get_exercise_stats():
    builtin_real = 48
    try:
        idx_path = ROOT_DIR / "assets" / "papers" / "index.json"
        raw_idx = json.loads(idx_path.read_text(encoding="utf-8"))
        if isinstance(raw_idx, list) and raw_idx:
            builtin_real = len(raw_idx)
    except Exception:
        builtin_real = 48
    r2_full = EXERCISE_CATALOG.count_r2_full_papers()
    return JSONResponse(
        {
            "ok": True,
            "builtinRealCount": builtin_real,
            "r2FullCount": r2_full,
            "totalPaperCount": builtin_real + r2_full,
        },
        headers=_NO_CACHE_HEADERS,
    )


@app.delete("/api/admin/exercises/{paper_id}")
def admin_delete_exercise(
    paper_id: str,
    request: Request,
    delete_r2: bool = Query(default=False),
):
    _require_theme_admin(request)
    cat_res = EXERCISE_CATALOG.remove_item(paper_id, delete_r2=delete_r2, delete_local=True)
    bank_removed = BANK_MANAGER.remove_item(paper_id)
    if not cat_res["removed"] and not bank_removed:
        raise HTTPException(status_code=404, detail=f"未找到试卷资源：{paper_id}")
    return JSONResponse(
        {
            "ok": True,
            **cat_res,
            "removed_from_bank": bool(bank_removed),
        },
        headers=_NO_CACHE_HEADERS,
    )


@app.post("/api/admin/exercises/sync")
def admin_sync_exercises(request: Request):
    _require_theme_admin(request)
    added = EXERCISE_CATALOG.sync_from_online_bank_and_feed(BANK_MANAGER, FEED_MANAGER)
    return JSONResponse({"ok": True, "added": added}, headers=_NO_CACHE_HEADERS)


@app.get("/api/exercises/{paper_id}")
def get_exercise_detail(paper_id: str):
    item = EXERCISE_CATALOG.get_item(paper_id)
    if item is None:
        try:
            EXERCISE_CATALOG.sync_from_online_bank_and_feed(BANK_MANAGER, FEED_MANAGER)
        except Exception:
            pass
        item = EXERCISE_CATALOG.get_item(paper_id)
    if item is None:
        raise HTTPException(status_code=404, detail="试卷资源不存在")
    return JSONResponse({"ok": True, "item": item}, headers={"Cache-Control": "public, max-age=60"})


def _append_r2_cache_buster(r2_url: str, raw: dict) -> str:
    """Append ?v=<sizeBytes> to public R2 URLs so in-place ZIP updates bypass stale CDN cache."""
    url = (r2_url or "").strip()
    if not url or "?" in url:
        return url
    try:
        size = int(raw.get("sizeBytes") or 0)
    except (TypeError, ValueError):
        size = 0
    if size > 0:
        return f"{url}?v={size}"
    return url


@app.get("/api/exercises/{paper_id}/download")
@app.get("/api/exercises/{paper_id}/download.zip")
def download_exercise_zip(
    paper_id: str,
    proxy: int = Query(0, ge=0, le=1),
):
    from fastapi.responses import RedirectResponse

    raw = EXERCISE_CATALOG.get_item_raw(paper_id)
    if raw is None:
        try:
            EXERCISE_CATALOG.sync_from_online_bank_and_feed(BANK_MANAGER, FEED_MANAGER)
        except Exception:
            pass
        raw = EXERCISE_CATALOG.get_item_raw(paper_id)
    if raw is None:
        raise HTTPException(status_code=404, detail="试卷资源不存在")
    r2_url = str(raw.get("r2Url") or "").strip()
    r2_key = str(raw.get("r2Key") or "").strip()
    filename = str(raw.get("filename") or f"{paper_id}.zip")
    if proxy == 1:
        if r2_key:
            r2 = r2_storage.get_r2_client()
            data = r2.download_bytes(r2_key)
            if data:
                return Response(
                    content=data,
                    media_type="application/zip",
                    headers={
                        "Content-Disposition": f'attachment; filename="{filename}"',
                        "Cache-Control": "public, max-age=3600",
                    },
                )
        if r2_url:
            import httpx  # type: ignore

            try:
                with httpx.Client(timeout=30.0, follow_redirects=True) as client:
                    rr = client.get(_append_r2_cache_buster(r2_url, raw))
                if rr.status_code == 200 and rr.content:
                    return Response(
                        content=rr.content,
                        media_type="application/zip",
                        headers={
                            "Content-Disposition": f'attachment; filename="{filename}"',
                            "Cache-Control": "public, max-age=3600",
                        },
                    )
            except Exception as exc:
                log.warning("proxy download_exercise_zip fallback failed for %s: %s", paper_id, exc)
    else:
        if r2_url:
            return RedirectResponse(url=_append_r2_cache_buster(r2_url, raw), status_code=302)
        if r2_key:
            r2 = r2_storage.get_r2_client()
            presigned = r2.presigned_get_url(
                r2_key,
                expires=300,
                content_disposition=f'attachment; filename="{filename}"',
            )
            if presigned:
                return RedirectResponse(url=presigned, status_code=302)
            data = r2.download_bytes(r2_key)
            if data:
                return Response(
                    content=data,
                    media_type="application/zip",
                    headers={"Content-Disposition": f'attachment; filename="{filename}"'},
                )
    local_path = str(raw.get("localPath") or "").strip()
    candidates = [
        Path(local_path) if local_path else None,
        EXERCISE_CATALOG.zips_dir / filename,
        GENERATED_DIR / filename,
    ]
    for cand in candidates:
        if cand is not None and cand.is_file():
            return FileResponse(cand, media_type="application/zip", filename=filename)
    raise HTTPException(status_code=404, detail="试卷压缩包暂不可用")


_CONTRIBUTE_FALLBACK_SECRET = secrets.token_bytes(32)
_CONTRIBUTE_MIN_BYTES = 1024
_CONTRIBUTE_MAX_BYTES = 64 * 1024 * 1024
_CONTRIBUTE_ID_RE = re.compile(r"^[a-zA-Z0-9._-]{1,120}$")


def _contribute_signing_secret() -> bytes:
    raw = (
        os.environ.get("AUTH_SECRET", "").strip()
        or os.environ.get("FEEDBACK_KEY_PEPPER", "").strip()
    )
    if raw:
        return hashlib.sha256(raw.encode("utf-8")).digest()
    return _CONTRIBUTE_FALLBACK_SECRET


def _sign_contribute_token(payload: dict[str, Any]) -> str:
    body = json.dumps(payload, ensure_ascii=False, separators=(",", ":"), sort_keys=True).encode("utf-8")
    b64_body = base64.urlsafe_b64encode(body).decode("ascii").rstrip("=")
    sig = hmac.new(_contribute_signing_secret(), b64_body.encode("ascii"), hashlib.sha256).digest()
    b64_sig = base64.urlsafe_b64encode(sig).decode("ascii").rstrip("=")
    return f"{b64_body}.{b64_sig}"


def _verify_contribute_token(token: str) -> dict[str, Any]:
    raw = str(token or "").strip()
    if "." not in raw:
        raise ValueError("invalid commit_token format")
    b64_body, b64_sig = raw.split(".", 1)
    if not b64_body or not b64_sig:
        raise ValueError("invalid commit_token format")
    expected_sig = hmac.new(_contribute_signing_secret(), b64_body.encode("ascii"), hashlib.sha256).digest()
    expected_b64 = base64.urlsafe_b64encode(expected_sig).decode("ascii").rstrip("=")
    if not hmac.compare_digest(b64_sig, expected_b64):
        raise ValueError("invalid commit_token signature")
    pad = "=" * ((4 - len(b64_body) % 4) % 4)
    try:
        payload = json.loads(base64.urlsafe_b64decode(b64_body + pad).decode("utf-8"))
    except Exception as exc:
        raise ValueError("invalid commit_token payload") from exc
    if not isinstance(payload, dict):
        raise ValueError("invalid commit_token payload")
    try:
        exp = float(payload.get("exp") or 0)
    except (TypeError, ValueError) as exc:
        raise ValueError("invalid commit_token exp") from exc
    if exp < time.time():
        raise ValueError("commit_token expired")
    return payload


@app.post("/api/exercises/contribute/presign")
async def presign_exercise_contribution(
    request: Request,
    x_access_token: Optional[str] = Header(default=None),
):
    _check_token(x_access_token, request=request)
    user = auth.require_current_user(request)
    try:
        body = await request.json()
    except Exception as exc:
        raise HTTPException(status_code=400, detail="请求体必须是有效的 JSON 对象") from exc
    if not isinstance(body, dict):
        raise HTTPException(status_code=400, detail="请求体必须是 JSON 对象")

    paper_id = str(body.get("paper_id") or "").strip()
    if not paper_id or not _CONTRIBUTE_ID_RE.match(paper_id):
        raise HTTPException(status_code=400, detail="非法的 paper_id")
    title = str(body.get("title") or "").strip()[:160]
    if not title:
        raise HTTPException(status_code=400, detail="title 不能为空")
    raw_section = str(body.get("section") or "all").strip().lower()
    section = "all" if raw_section in ("full", "all", "") else raw_section
    if section not in ("all", "part_a", "part_b", "part_c"):
        raise HTTPException(status_code=400, detail="非法的 section")
    try:
        size_bytes = int(body.get("size_bytes") or 0)
    except (TypeError, ValueError) as exc:
        raise HTTPException(status_code=400, detail="非法的 size_bytes") from exc
    if size_bytes <= _CONTRIBUTE_MIN_BYTES or size_bytes > _CONTRIBUTE_MAX_BYTES:
        raise HTTPException(status_code=400, detail="题包大小须在 1KB 到 64MB 之间")

    r2 = r2_storage.get_r2_client()
    if not r2.is_configured():
        return JSONResponse(
            {"ok": False, "detail": "R2 对象存储未配置"},
            status_code=503,
            headers=_NO_CACHE_HEADERS,
        )

    now_sh = datetime.datetime.now(datetime.timezone(datetime.timedelta(hours=8)))
    date_str = now_sh.strftime("%Y-%m-%d")
    created_at = now_sh.isoformat(timespec="seconds")
    r2_key = f"exercises/{date_str}/{paper_id}.zip"
    upload_url = r2.presigned_put_url(
        r2_key,
        expires=300,
        content_type="application/zip",
    )
    if not upload_url:
        return JSONResponse(
            {"ok": False, "detail": "无法生成 R2 上传签名地址"},
            status_code=503,
            headers=_NO_CACHE_HEADERS,
        )

    topic = str(body.get("topic") or "").strip()[:120]
    summary = str(body.get("summary") or "").strip()[:300]
    source_label = str(body.get("source_label") or "AI 模拟卷").strip()[:60] or "AI 模拟卷"
    poster_url = str(body.get("poster_url") or "").strip()[:500]
    video_url = str(body.get("video_url") or "").strip()[:500]
    commit_token = _sign_contribute_token(
        {
            "user_id": str(user["user_id"]),
            "paper_id": paper_id,
            "r2_key": r2_key,
            "title": title,
            "section": section,
            "topic": topic,
            "summary": summary,
            "source_label": source_label,
            "poster_url": poster_url,
            "video_url": video_url,
            "created_at": created_at,
            "exp": int(time.time()) + 600,
        }
    )
    return JSONResponse(
        {
            "ok": True,
            "paper_id": paper_id,
            "r2_key": r2_key,
            "upload_url": upload_url,
            "content_type": "application/zip",
            "expires_in": 300,
            "commit_token": commit_token,
        },
        headers=_NO_CACHE_HEADERS,
    )


@app.post("/api/exercises/contribute/commit")
async def commit_exercise_contribution(
    request: Request,
    x_access_token: Optional[str] = Header(default=None),
):
    _check_token(x_access_token, request=request)
    user = auth.require_current_user(request)
    try:
        body = await request.json()
    except Exception as exc:
        raise HTTPException(status_code=400, detail="请求体必须是有效的 JSON 对象") from exc
    if not isinstance(body, dict):
        raise HTTPException(status_code=400, detail="请求体必须是 JSON 对象")

    try:
        payload = _verify_contribute_token(str(body.get("commit_token") or ""))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=f"无效的提交凭证: {exc}") from exc

    if str(payload.get("user_id") or "") != str(user["user_id"]):
        raise HTTPException(status_code=403, detail="无权提交其他账号的试卷")

    r2 = r2_storage.get_r2_client()
    if not r2.is_configured():
        return JSONResponse(
            {"ok": False, "detail": "R2 对象存储未配置"},
            status_code=503,
            headers=_NO_CACHE_HEADERS,
        )

    r2_key = str(payload.get("r2_key") or "").strip()
    meta = r2.head_object(r2_key)
    if not isinstance(meta, dict) or not meta.get("exists"):
        raise HTTPException(status_code=400, detail="R2 上未找到已上传的题包对象")
    actual_size = int(meta.get("size") or 0)
    if actual_size <= _CONTRIBUTE_MIN_BYTES or actual_size > _CONTRIBUTE_MAX_BYTES:
        raise HTTPException(status_code=400, detail="已上传题包大小不合法")

    entry = EXERCISE_CATALOG.register_r2_object(
        paper_id=str(payload["paper_id"]),
        title=str(payload["title"]),
        r2_key=r2_key,
        size_bytes=actual_size,
        section=str(payload.get("section") or "all"),
        source_label=str(payload.get("source_label") or "AI 模拟卷"),
        topic=str(payload.get("topic") or ""),
        summary=str(payload.get("summary") or ""),
        created_at=str(payload.get("created_at") or ""),
        poster_url=str(payload.get("poster_url") or ""),
        video_url=str(payload.get("video_url") or ""),
        r2_client=r2,
    )
    return JSONResponse({"ok": True, "item": entry}, headers=_NO_CACHE_HEADERS)


@app.get("/api/papers/online-feed")
def get_online_papers_feed():
    payload = FEED_MANAGER.get_public_feed()
    if not payload.get("items"):
        bank_items = BANK_MANAGER.list_items(kind="full", shuffle=True, limit=20)
        if bank_items:
            payload = dict(payload)
            payload["items"] = bank_items
            payload["count"] = len(bank_items)
            payload["source"] = "online_bank"
    return JSONResponse(
        payload,
        headers={"Cache-Control": "public, max-age=60, s-maxage=120"},
    )


@app.get("/api/papers/online-bank")
def get_online_papers_bank(
    kind: str = Query(default="full", description="full | part_a | part_b | part_c"),
    shuffle: int = Query(default=1),
    limit: int = Query(default=20, ge=1, le=50),
):
    resp = BANK_MANAGER.get_public_response(kind=kind, shuffle=bool(shuffle), limit=max(limit, 50))
    seen = {str(x.get("id")) for x in resp["items"]}
    # Merge live hourly rotated full papers if available
    if resp["kind"] == "full":
        feed_items = (FEED_MANAGER.get_public_feed().get("items") or [])
        for fi in feed_items:
            fid = str(fi.get("id") or "")
            if fid and fid not in seen:
                seen.add(fid)
                resp["items"].append(fi)
    # Merge persistent downloadable items from EXERCISE_CATALOG so the home bank stays rich (16+ cards)
    catalog_items = EXERCISE_CATALOG.list_items_for_online_bank(
        kind=resp["kind"],
        limit=max(limit, 60),
    )
    for ci in catalog_items:
        cid = str(ci.get("id") or "")
        if cid and cid not in seen:
            seen.add(cid)
            resp["items"].append(ci)
    if shuffle and len(resp["items"]) > 1:
        random.shuffle(resp["items"])
    resp["items"] = resp["items"][:limit]
    resp["count"] = len(resp["items"])
    return JSONResponse(resp, headers=_NO_CACHE_HEADERS)


def _r2_redirect_for_filename(filename: str) -> Optional[Response]:
    """Redirect ZIP downloads to public R2 URL or short-lived presigned GET URL (zero VPS bandwidth/RAM)."""
    from fastapi.responses import RedirectResponse

    stem = Path(filename).stem
    if not stem:
        return None
    raw = EXERCISE_CATALOG.get_item_raw(stem)
    if not isinstance(raw, dict):
        return None
    r2_url = str(raw.get("r2Url") or "").strip()
    if r2_url:
        return RedirectResponse(url=_append_r2_cache_buster(r2_url, raw), status_code=302)
    r2_key = str(raw.get("r2Key") or "").strip()
    if r2_key:
        r2 = r2_storage.get_r2_client()
        presigned = r2.presigned_get_url(
            r2_key,
            expires=300,
            content_disposition=f'attachment; filename="{filename}"',
        )
        if presigned:
            return RedirectResponse(url=presigned, status_code=302)
    return None


@app.get("/api/papers/online-bank/download/{kind}/{filename}")
def download_online_bank_file(
    kind: str,
    filename: str,
    proxy: int = Query(0, ge=0, le=1),
):
    if "/" not in filename and "\\" not in filename and ".." not in filename and filename.endswith(".zip"):
        if proxy == 1:
            stem = Path(filename).stem
            raw = EXERCISE_CATALOG.get_item_raw(stem) if stem else None
            if isinstance(raw, dict):
                r2_key = str(raw.get("r2Key") or "").strip()
                if r2_key:
                    r2 = r2_storage.get_r2_client()
                    data = r2.download_bytes(r2_key)
                    if data:
                        return Response(
                            content=data,
                            media_type="application/zip",
                            headers={
                                "Content-Disposition": f'attachment; filename="{filename}"',
                                "Cache-Control": "public, max-age=3600",
                            },
                        )
        else:
            redirect = _r2_redirect_for_filename(filename)
            if redirect is not None:
                return redirect
    target = BANK_MANAGER.zip_path_for(kind, filename)
    if target is None:
        raise HTTPException(status_code=404, detail="在线题库资源不存在")
    return FileResponse(target, media_type="application/zip", filename=filename)


def _canonical_paper_audio_part(part: str) -> str:
    """Map raw paper audio route part names strictly to canonical partA/partB/partC."""
    part_norm = (part or "").strip().lower()
    if part_norm in ("parta", "part_a"):
        return "partA"
    if part_norm in ("partb", "part_b"):
        return "partB"
    if part_norm in ("partc", "part_c"):
        return "partC"
    raise ValueError("不支持的音频分卷")


@app.get("/api/media/paper-audio/{paper_id}/{part}")
async def proxy_real_paper_audio(paper_id: str, part: str):
    """Cached VPS audio endpoint for real papers (Part A / B / C) to avoid jsDelivr/GitHub blocks."""
    pid = _sanitize_id(paper_id)
    try:
        canon_part = _canonical_paper_audio_part(part)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    # 1) Check pre-synced VPS media directory first
    media_root = Path(os.environ.get("OPENCELST_MEDIA_DIR", "/var/www/opencelst-media"))
    for ext in ("m4a", "mp3"):
        local_candidate = media_root / "papers" / pid / f"{canon_part}.{ext}"
        if local_candidate.is_file() and local_candidate.stat().st_size > 1024:
            mime = "audio/mp4" if ext == "m4a" else "audio/mpeg"
            return FileResponse(
                local_candidate,
                media_type=mime,
                headers={"Accept-Ranges": "bytes", "Cache-Control": "public, max-age=86400"},
            )
    cache_dir = Path(os.environ.get("PAPER_AUDIO_CACHE_DIR", str(Path(__file__).resolve().parent / "data" / "paper_audio_cache")))
    cache_dir.mkdir(parents=True, exist_ok=True)
    cached_m4a = cache_dir / f"{pid}_{canon_part}.m4a"
    cached_mp3 = cache_dir / f"{pid}_{canon_part}.mp3"
    for cpath, mime in ((cached_mp3, "audio/mpeg"), (cached_m4a, "audio/mp4")):
        if cpath.is_file() and cpath.stat().st_size > 1024:
            return FileResponse(
                cpath,
                media_type=mime,
                headers={"Accept-Ranges": "bytes", "Cache-Control": "public, max-age=86400"},
            )
    # 1b) On-demand ffmpeg audio extraction for Part A with per-paper single-flight lock
    if canon_part == "partA" and os.environ.get("ALLOW_ON_DEMAND_FFMPEG_AUDIO", "1").strip() == "1":
        local_mp4 = media_root / "papers" / pid / "partA.mp4"
        if local_mp4.is_file() and local_mp4.stat().st_size > 1024:
            lock = _PARTA_EXTRACT_LOCKS.setdefault(pid, asyncio.Lock())
            async with lock:
                if cached_mp3.is_file() and cached_mp3.stat().st_size > 1024:
                    return FileResponse(
                        cached_mp3,
                        media_type="audio/mpeg",
                        headers={"Accept-Ranges": "bytes", "Cache-Control": "public, max-age=86400"},
                    )
                tmp = cached_mp3.with_suffix(".mp3.tmp")
                try:
                    proc = await asyncio.to_thread(
                        subprocess.run,
                        ["ffmpeg", "-y", "-i", str(local_mp4), "-vn", "-acodec", "libmp3lame", "-b:a", "64k", "-ac", "1", "-ar", "24000", str(tmp)],
                        capture_output=True,
                        timeout=30,
                    )
                    if proc.returncode == 0 and tmp.is_file() and tmp.stat().st_size > 1024:
                        os.replace(tmp, cached_mp3)
                        return FileResponse(
                            cached_mp3,
                            media_type="audio/mpeg",
                            headers={"Accept-Ranges": "bytes", "Cache-Control": "public, max-age=86400"},
                        )
                except Exception:
                    pass
                finally:
                    if tmp.exists():
                        try:
                            tmp.unlink()
                        except Exception:
                            pass
    # 2) Lookup real paper JSON manifest for upstream audio URLs
    paper_json = Path(__file__).resolve().parent.parent / "assets" / "papers" / f"{pid}.json"
    if not paper_json.is_file():
        raise HTTPException(status_code=404, detail="真题音频配置不存在")
    try:
        manifest = json.loads(paper_json.read_text(encoding="utf-8"))
        urls = list((manifest.get(canon_part) or {}).get("audioUrls") or [])
    except Exception:
        raise HTTPException(status_code=500, detail="真题音频配置解析失败")
    if not urls:
        raise HTTPException(status_code=404, detail="真题暂无远程音频")
    # 4) Fetch upstream once and cache atomically on VPS
    import httpx  # type: ignore

    for u in urls:
        us = str(u or "").strip()
        if not us.startswith(("https://", "http://")):
            continue
        if "api.opencelst.cv/api/media/paper-audio/" in us:
            continue
        try:
            async with httpx.AsyncClient(timeout=25.0, follow_redirects=True) as client:
                async with client.stream("GET", us) as r:
                    if r.status_code != 200:
                        continue
                    is_mp3 = ".mp3" in us.lower() or "mpeg" in r.headers.get("content-type", "").lower()
                    dest = cached_mp3 if is_mp3 else cached_m4a
                    tmp = dest.with_suffix(dest.suffix + ".tmp")
                    written = 0
                    try:
                        with tmp.open("wb") as fh:
                            async for chunk in r.aiter_bytes(chunk_size=65536):
                                if chunk:
                                    fh.write(chunk)
                                    written += len(chunk)
                        if written > 1024:
                            os.replace(tmp, dest)
                            return FileResponse(
                                dest,
                                media_type="audio/mpeg" if is_mp3 else "audio/mp4",
                                headers={"Accept-Ranges": "bytes", "Cache-Control": "public, max-age=86400"},
                            )
                    finally:
                        if tmp.exists():
                            try:
                                tmp.unlink()
                            except OSError:
                                pass
        except Exception:
            continue
    raise HTTPException(status_code=503, detail="上游真题音频暂时不可达")


@app.get("/api/papers/online-feed/{filename}")
def get_online_feed_paper_file(filename: str):
    if "/" in filename or ".." in filename or not filename.endswith(".zip"):
        raise HTTPException(status_code=400, detail="非法文件名")
    redirect = _r2_redirect_for_filename(filename)
    if redirect is not None:
        return redirect
    target = FEED_MANAGER.zips_dir / filename
    if not target.exists():
        raise HTTPException(status_code=404, detail="在线试卷不存在")
    return FileResponse(target, media_type="application/zip", filename=filename)


@app.get("/papers/index.json")
def list_papers():
    return JSONResponse(_read_generated_index())


def _fetch_r2_zip_bytes(raw: dict[str, Any]) -> Optional[bytes]:
    """Download ZIP bytes from R2 by key, falling back to public r2Url when available."""
    r2_key = str(raw.get("r2Key") or "").strip()
    if r2_key:
        data = r2_storage.get_r2_client().download_bytes(r2_key)
        if data and data[:2] == b"PK":
            return data
    r2_url = str(raw.get("r2Url") or "").strip()
    if r2_url:
        try:
            resp = httpx.get(
                _append_r2_cache_buster(r2_url, raw),
                timeout=30.0,
                follow_redirects=True,
            )
            if resp.status_code == 200 and resp.content[:2] == b"PK":
                return resp.content
        except Exception:
            return None
    return None


@app.get("/papers/{filename}")
def get_paper_file(
    filename: str,
    request: Request,
    proxy: Optional[str] = Query(default=None),
):
    if "/" in filename or "\\" in filename or ".." in filename or not filename.endswith(".zip"):
        raise HTTPException(status_code=400, detail="非法文件名")
    want_proxy = str(proxy or "").strip().lower() in ("1", "true", "yes")
    if not want_proxy:
        redirect = _r2_redirect_for_filename(filename)
        if redirect is not None:
            return redirect
    origin = (request.headers.get("origin") or "").strip()
    cors_headers: dict[str, str] = {}
    if want_proxy and origin and _ALLOWED_ORIGIN_REGEX.match(origin):
        cors_headers = {
            "Access-Control-Allow-Origin": origin,
            "Access-Control-Allow-Credentials": "true",
            "Vary": "Origin",
        }
    target = GENERATED_DIR / filename
    if target.exists():
        return FileResponse(
            target,
            media_type="application/zip",
            filename=filename,
            headers={**_NO_CACHE_HEADERS, **cors_headers} if want_proxy else None,
        )
    if want_proxy:
        raw = EXERCISE_CATALOG.get_item_raw(Path(filename).stem)
        if isinstance(raw, dict):
            data = _fetch_r2_zip_bytes(raw)
            if data:
                return Response(
                    content=data,
                    media_type="application/zip",
                    headers={
                        **_NO_CACHE_HEADERS,
                        **cors_headers,
                        "Content-Disposition": f'attachment; filename="{filename}"',
                    },
                )
    raise HTTPException(status_code=404, detail="试卷不存在")


def _decode_xf_pcm(pcm_b64: str) -> bytes:
    if rust_accel.HAS_RUST_NATIVE and rust_accel.RUST is not None:
        try:
            return rust_accel.RUST.decode_pcm_b64(pcm_b64 or "", MAX_XF_PCM_BYTES)
        except ValueError as exc:
            if str(exc) == "too_large":
                raise HTTPException(status_code=400, detail="音频体积超出上限（最大 12 MB）")
            raise HTTPException(status_code=400, detail="无效的 pcm_b64 音频数据")
    cleaned = re.sub(r"\s+", "", pcm_b64 or "")
    if not cleaned:
        return b""
    try:
        pcm = base64.b64decode(cleaned, validate=True)
    except Exception:
        raise HTTPException(status_code=400, detail="无效的 pcm_b64 音频数据")
    if len(pcm) > MAX_XF_PCM_BYTES:
        raise HTTPException(status_code=400, detail="音频体积超出上限（最大 12 MB）")
    return pcm


def _scoring_caller_key(request: Request) -> Optional[str]:
    user = auth.get_optional_user(request)
    uid = str((user or {}).get("user_id") or "").strip()
    return f"user:{uid}" if uid else None


def _scoring_busy_response(exc: xf_proxy.ConcurrencyLimitError) -> JSONResponse:
    headers = dict(_NO_CACHE_HEADERS)
    headers["Retry-After"] = str(exc.retry_after)
    return JSONResponse(
        {
            "detail": str(exc),
            "error": str(exc),
            "reason": exc.reason,
            "retry_after": exc.retry_after,
        },
        status_code=429,
        headers=headers,
    )


def _check_xf_pcm_b64_bounds(pcm_b64: str) -> None:
    max_encoded_len = (MAX_XF_PCM_BYTES * 4 // 3) + 65536
    if len(pcm_b64 or "") > max_encoded_len:
        raise HTTPException(status_code=400, detail="音频体积超出上限（最大 12 MB）")


@app.post("/api/xf/ise")
async def xf_ise_proxy(
    req: XfIseRequest,
    request: Request,
    x_access_token: Optional[str] = Header(default=None),
):
    _check_token(x_access_token, request=request)
    category = (req.category or "read_chapter").strip() or "read_chapter"
    if category not in ("read_chapter", "read_sentence", "read_word"):
        raise HTTPException(status_code=400, detail=f"不支持的评测题型: {category}")
    if not (req.pcm_b64 or "").strip():
        raise HTTPException(status_code=400, detail="pcm_b64 不能为空")
    _check_xf_pcm_b64_bounds(req.pcm_b64)
    try:
        async with XF_LIMITER.acquire(caller_key=_scoring_caller_key(request)):
            pcm_bytes: Optional[bytes] = None
            try:
                pcm_bytes = _decode_xf_pcm(req.pcm_b64)
                if not pcm_bytes:
                    raise HTTPException(status_code=400, detail="pcm_b64 不能为空")
                xml_str = await xf_proxy.evaluate_ise_pcm(
                    pcm_bytes,
                    text=req.text,
                    category=category,
                )
            except xf_proxy.NoXfCredentialsError as e:
                raise HTTPException(status_code=503, detail=str(e))
            except xf_proxy.XfUpstreamError as e:
                raise HTTPException(status_code=503, detail=str(e))
            finally:
                del pcm_bytes
    except xf_proxy.ConcurrencyLimitError as e:
        return _scoring_busy_response(e)
    return JSONResponse({"xml": xml_str})


@app.post("/api/xf/iat")
async def xf_iat_proxy(
    req: XfIatRequest,
    request: Request,
    x_access_token: Optional[str] = Header(default=None),
):
    _check_token(x_access_token, request=request)
    if not (req.pcm_b64 or "").strip():
        return JSONResponse({"transcript": ""})
    _check_xf_pcm_b64_bounds(req.pcm_b64)
    try:
        async with XF_LIMITER.acquire(caller_key=_scoring_caller_key(request)):
            pcm_bytes: Optional[bytes] = None
            try:
                pcm_bytes = _decode_xf_pcm(req.pcm_b64)
                if not pcm_bytes:
                    return JSONResponse({"transcript": ""})
                transcript = await xf_proxy.transcribe_iat_pcm(pcm_bytes)
            except xf_proxy.NoXfCredentialsError as e:
                raise HTTPException(status_code=503, detail=str(e))
            except xf_proxy.XfUpstreamError as e:
                raise HTTPException(status_code=503, detail=str(e))
            finally:
                del pcm_bytes
    except xf_proxy.ConcurrencyLimitError as e:
        return _scoring_busy_response(e)
    return JSONResponse({"transcript": transcript})


@app.post("/api/grade-open")
async def grade_open(
    req: GradeOpenRequest,
    request: Request,
    x_access_token: Optional[str] = Header(default=None),
):
    _check_token(x_access_token, request=request)
    if not re.search(r"[A-Za-z0-9]", req.student_transcript or ""):
        return JSONResponse({
            "score": 0.0,
            "hit": [],
            "missed": list(req.key_points),
            "feedback": "未检测到朗读或有效语音，本题计 0 分",
            "provider": "local",
        })

    denied = _enforce_builtin_spark_access(
        request,
        user=None,
        grading_weights=req.grading_weights,
        custom_active=False,
        capability="grading",
    )
    if denied is not None:
        return denied

    try:
        async with GRADE_OPEN_LIMITER.acquire(caller_key=_scoring_caller_key(request)):
            weighted = await llm_failover.grade_open_weighted(
                prompt_text=_build_open_grade_prompt(req),
                system_text="你是广东高考英语听说考试（CELST）阅卷老师。只输出一个合法 JSON 对象，不要包含 Markdown 代码块或多余说明。",
                parse_fn=lambda raw: _parse_grade_payload(raw, req.full_score, req.key_points),
                full_score=req.full_score,
                key_points=req.key_points,
                model_weights=req.grading_weights,
                custom_llm=req.custom_llm.model_dump() if req.custom_llm else None,
            )
    except xf_proxy.ConcurrencyLimitError as e:
        return _scoring_busy_response(e)
    except llm_failover.NoProvidersConfiguredError as e:
        raise HTTPException(status_code=503, detail=str(e))
    except llm_failover.AllProvidersFailedError as e:
        raise HTTPException(status_code=503, detail=str(e))
    return JSONResponse({
        "score": weighted.score,
        "hit": weighted.hit,
        "missed": weighted.missed,
        "feedback": weighted.feedback,
        "provider": weighted.provider,
        "strategy": weighted.strategy,
        "weights": weighted.weights,
        "components": weighted.components,
    })


def _build_fallback_part_a_meta(
    zip_path: Path,
    part_a_text: str,
    prefetched: dict,
    tmpdir: Path,
) -> Optional[dict]:
    """当 build_part_a_audio_and_playlist 失败时，基于已打包的 Part A 音频和 prefetched 素材兜底组装 videoSource 与字幕。"""
    sentences = part_a_video.split_sentences(part_a_text)
    if not sentences:
        return None
    extracted_audio = tmpdir / "fallback_partA.mp3"
    with zipfile.ZipFile(zip_path, "r") as zin:
        names = set(zin.namelist())
        candidate_path = None
        if "manifest.json" in names:
            try:
                m = json.loads(zin.read("manifest.json").decode("utf-8"))
                ma = str((m.get("partA") or {}).get("modelAudio") or "").strip()
                if ma and ma in names:
                    candidate_path = ma
            except Exception:
                pass
        if not candidate_path:
            for fallback_name in ("media/partA/audio.mp3", "audio/partA.mp3"):
                if fallback_name in names:
                    candidate_path = fallback_name
                    break
        if not candidate_path:
            return None
        extracted_audio.write_bytes(zin.read(candidate_path))
    try:
        total_sec = float(part_a_video.probe_duration(extracted_audio))
    except Exception:
        total_sec = 60.0
    total_sec = max(10.0, total_sec)

    word_counts = [max(1, count_english_words(s)) for s in sentences]
    total_words = sum(word_counts)
    total_ms = int(round(total_sec * 1000))
    gap_ms = min(600, max(200, int(total_ms * 0.015)))
    usable_ms = max(len(sentences) * 500, total_ms - gap_ms * max(0, len(sentences) - 1))

    slots: list[dict] = []
    subtitles: list[dict] = []
    cursor_ms = 0
    for i, (sent, wc) in enumerate(zip(sentences, word_counts)):
        if i == len(sentences) - 1:
            speech_ms = max(500, total_ms - cursor_ms)
        else:
            speech_ms = max(500, int(round(usable_ms * wc / total_words)))
        end_ms = min(total_ms, cursor_ms + speech_ms)
        slot_gap = gap_ms if i < len(sentences) - 1 else 0
        slots.append({
            "speech_start_ms": cursor_ms,
            "speech_end_ms": end_ms,
            "speech_sec": (end_ms - cursor_ms) / 1000.0,
            "gap_sec": slot_gap / 1000.0,
            "slot_sec": (end_ms - cursor_ms + slot_gap) / 1000.0,
        })
        segs = part_a_video.split_subtitle_segments(sent)
        subtitles.extend(part_a_video.align_sub_cues(segs, cursor_ms, end_ms))
        cursor_ms = min(total_ms, end_ms + slot_gap)

    video_source_obj = part_a_video.assemble_clip_playlist_source(
        slots,
        prefetched.get("clips") or [],
        total_sec,
    )
    return {
        "video_source": video_source_obj,
        "subtitles": subtitles,
        "duration_sec": round(total_sec, 2),
        "voice_engine": part_a_video.active_voice_engine(),
        "video_source_name": str(prefetched.get("video_source") or "gradient_fallback"),
    }


def _repack_part_a_metadata(
    zip_path: Path,
    tmpdir: Path,
    paper_id: str,
    video_meta: dict,
    *,
    replace_audio: bool = True,
) -> bool:
    repack_path = tmpdir / f"{paper_id}.repack.zip"
    _rs_mod = globals().get("rust_accel")
    if _rs_mod is not None and _rs_mod.HAS_RUST_NATIVE and _rs_mod.RUST is not None:
        with zipfile.ZipFile(zip_path, "r") as zin:
            updated_manifest = json.loads(zin.read("manifest.json").decode("utf-8"))
        model_audio_path = str((updated_manifest.get("partA") or {}).get("modelAudio") or "").strip() or "media/partA/audio.mp3"
        skip = {"manifest.json", "video/partA.mp4", "media/partA/video.mp4"}
        if replace_audio and video_meta.get("audio_path"):
            skip.add(model_audio_path)
            skip.add("audio/partA.mp3")
            skip.add("media/partA/audio.mp3")
        updated_manifest["partA"].pop("videoAsset", None)
        hosted_url = str(video_meta.get("hosted_video_url") or "").strip()
        if hosted_url:
            updated_manifest["partA"]["videoUrl"] = hosted_url
        else:
            updated_manifest["partA"].pop("videoUrl", None)
        updated_manifest["partA"]["modelAudio"] = model_audio_path
        updated_manifest["partA"]["videoSource"] = video_meta["video_source"]
        updated_manifest["partA"]["subtitles"] = video_meta["subtitles"]
        updated_manifest["partA"]["recordSec"] = int(round(video_meta["duration_sec"]))
        if isinstance(updated_manifest.get("partC"), dict):
            updated_manifest["partC"]["recordSec"] = 120
        manifest_bytes = json.dumps(updated_manifest, ensure_ascii=False, indent=2).encode("utf-8")
        disk_files = (
            [(model_audio_path, str(video_meta["audio_path"]))]
            if (replace_audio and video_meta.get("audio_path"))
            else []
        )
        _rs_mod.RUST.repack_zip_with_overrides(
            str(zip_path),
            str(repack_path),
            sorted(skip),
            [("manifest.json", manifest_bytes)],
            disk_files,
        )
    else:
        with zipfile.ZipFile(zip_path, "r") as zin, zipfile.ZipFile(
            repack_path, "w", compression=zipfile.ZIP_DEFLATED
        ) as zout:
            updated_manifest = json.loads(zin.read("manifest.json").decode("utf-8"))
            model_audio_path = str((updated_manifest.get("partA") or {}).get("modelAudio") or "").strip() or "media/partA/audio.mp3"
            skip = {"manifest.json", "video/partA.mp4", "media/partA/video.mp4"}
            if replace_audio and video_meta.get("audio_path"):
                skip.add(model_audio_path)
                skip.add("audio/partA.mp3")
                skip.add("media/partA/audio.mp3")
            for item in zin.infolist():
                if item.filename in skip:
                    continue
                zout.writestr(item, zin.read(item.filename))
            updated_manifest["partA"].pop("videoAsset", None)
            hosted_url = str(video_meta.get("hosted_video_url") or "").strip()
            if hosted_url:
                updated_manifest["partA"]["videoUrl"] = hosted_url
            else:
                updated_manifest["partA"].pop("videoUrl", None)
            updated_manifest["partA"]["modelAudio"] = model_audio_path
            updated_manifest["partA"]["videoSource"] = video_meta["video_source"]
            updated_manifest["partA"]["subtitles"] = video_meta["subtitles"]
            updated_manifest["partA"]["recordSec"] = int(round(video_meta["duration_sec"]))
            if isinstance(updated_manifest.get("partC"), dict):
                updated_manifest["partC"]["recordSec"] = 120
            zout.writestr(
                "manifest.json",
                json.dumps(updated_manifest, ensure_ascii=False, indent=2).encode("utf-8"),
            )
            if replace_audio and video_meta.get("audio_path"):
                zout.write(video_meta["audio_path"], arcname=model_audio_path)

    repack_errors = validate_pack.validate(str(repack_path))
    if not repack_errors:
        shutil.move(str(repack_path), str(zip_path))
        return True
    return False


def _publish_generated_paper(staged_zip: Path, manifest: dict, topic: str) -> Path:
    paper_id = str(manifest["id"])
    GENERATED_DIR.mkdir(parents=True, exist_ok=True)
    final_zip = GENERATED_DIR / f"{paper_id}.zip"
    tmp_zip = GENERATED_DIR / f".{paper_id}.zip.tmp.{os.getpid()}.{random.randint(1000, 9999)}"
    try:
        shutil.copy2(str(staged_zip), str(tmp_zip))
        os.replace(str(tmp_zip), str(final_zip))
    except Exception:
        if tmp_zip.exists():
            try:
                tmp_zip.unlink()
            except OSError:
                pass
        raise

    with _GENERATED_INDEX_LOCK:
        index_path = GENERATED_DIR / "index.json"
        index: list = []
        if index_path.exists():
            try:
                loaded = json.loads(index_path.read_text(encoding="utf-8"))
                if isinstance(loaded, list):
                    index = loaded
            except Exception:
                index = []
        entry = {
            "id": paper_id,
            "section": str(manifest.get("section") or "full"),
            "title": manifest["title"],
            "url": f"papers/{paper_id}.zip",
            "topic": topic,
            "createdAt": datetime.date.today().isoformat(),
        }
        index = [e for e in index if isinstance(e, dict) and e.get("id") != paper_id] + [entry]
        index.sort(key=lambda e: str(e.get("id") or ""))
        tmp_idx = GENERATED_DIR / f".index.json.tmp.{os.getpid()}.{random.randint(1000, 9999)}"
        try:
            tmp_idx.write_text(
                json.dumps(index, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
            os.replace(str(tmp_idx), str(index_path))
        except Exception:
            if tmp_idx.exists():
                try:
                    tmp_idx.unlink()
                except OSError:
                    pass
            raise
    try:
        sec_raw = str(manifest.get("section") or "full").strip().lower()
        bank_kind = sec_raw if sec_raw in ("part_a", "part_b", "part_c") else "full"
        poster_url = ""
        video_url = ""
        part_a = manifest.get("partA")
        if isinstance(part_a, dict):
            video_url = str(part_a.get("videoUrl") or "").strip()
            vs = part_a.get("videoSource")
            if isinstance(vs, dict):
                if not video_url:
                    video_url = str(vs.get("url") or "").strip()
                clips = vs.get("clips")
                if isinstance(clips, list) and clips and isinstance(clips[0], dict):
                    if not video_url:
                        video_url = str(clips[0].get("url") or "").strip()
                    if str(vs.get("provider") or "").lower() != "r2":
                        poster_url = str(clips[0].get("posterUrl") or "").strip()
                if not poster_url and str(vs.get("provider") or "").lower() != "r2":
                    poster_url = str(vs.get("posterUrl") or "").strip()
        EXERCISE_CATALOG.register_paper(
            paper_id=paper_id,
            title=str(manifest.get("title") or paper_id),
            section="all" if bank_kind == "full" else bank_kind,
            source_label="AI 模拟卷",
            topic=str(topic or ""),
            summary=str(manifest.get("subtitle") or topic or ""),
            created_at=datetime.datetime.now(
                datetime.timezone(datetime.timedelta(hours=8))
            ).isoformat(timespec="seconds"),
            poster_url=poster_url,
            video_url=video_url,
            zip_path=final_zip,
            prune_local_on_r2=True,
        )
    except Exception:
        pass
    return final_zip


def _unpublish_generated_paper(paper_id: str) -> None:
    target_id = str(paper_id or "").strip()
    if not target_id:
        return
    try:
        EXERCISE_CATALOG.unregister_paper(target_id)
    except Exception:
        pass
    with _GENERATED_INDEX_LOCK:
        final_zip = GENERATED_DIR / f"{target_id}.zip"
        if final_zip.exists():
            try:
                final_zip.unlink()
            except OSError:
                pass
        index_path = GENERATED_DIR / "index.json"
        if index_path.exists():
            try:
                loaded = json.loads(index_path.read_text(encoding="utf-8"))
            except Exception:
                return
            if not isinstance(loaded, list):
                return
            filtered = [e for e in loaded if not (isinstance(e, dict) and e.get("id") == target_id)]
            if len(filtered) != len(loaded):
                tmp_idx = GENERATED_DIR / f".index.json.tmp.{os.getpid()}.{random.randint(1000, 9999)}"
                try:
                    tmp_idx.write_text(
                        json.dumps(filtered, ensure_ascii=False, indent=2),
                        encoding="utf-8",
                    )
                    os.replace(str(tmp_idx), str(index_path))
                except Exception:
                    if tmp_idx.exists():
                        try:
                            tmp_idx.unlink()
                        except OSError:
                            pass


_SECTION_SYSTEM_PROMPTS = {
    "part_a": (
        "你是广东省高考英语听说考试（CELST）命题专家。请仅命制 Part A 模仿朗读专项题目，"
        "只输出一个合法 JSON 对象，禁止解释文字或 Markdown 代码块：\n"
        '{"partA":{"title":"Part A Reading Aloud（模仿朗读）","fullScore":20,'
        '"modelAudio":"media/partA/audio.mp3",'
        '"text":"95~110词（7~9句简洁纪录片旁白短句，每句约10~17词，避免超长复合句以保证单句字幕不超过两行），紧扣视频画面，严禁括号或方括号",'
        '"highlightSentence":"从text原样截取一句代表性长句",'
        '"speakerHint":"British English · 约 135 词/分钟","prepareSec":60,"recordSec":58}}'
    ),
    "part_b": (
        "你是广东省高考英语听说考试（CELST）命题专家。请仅命制 Part B 角色扮演专项题目，"
        "只输出一个合法 JSON 对象，禁止解释文字或 Markdown 代码块：\n"
        '{"partB":{"title":"Part B Role Play（角色扮演）","fullScore":16,'
        '"scenarioZh":"角色：你是Mary。\\n任务：(1) 与朋友Tom谈论<具体话题>；\\n(2) 根据谈话内容回答另一朋友的提问。",'
        '"vocabHints":["word（中文）"],"dialogueAudio":"media/partB/dialogue.mp3","dialoguePlayCount":1,'
        '"dialogueTranscript":"双人对话英文全文（85~115词，6~8轮），每句以 W: 或 M: 开头",'
        '"threeQuestions":[{"promptZh":"10~18字中文提问提示","prepareSec":20,"recordSec":10,'
        '"keyPoints":["关键词"],"references":["参考问句1","参考问句2"],'
        '"computerReplyAudio":"media/partB/reply1.mp3",'
        '"computerReplyTranscript":"45~70词（4~5句）自然口语回答（仅单遍，严禁重复）",'
        '"replyPlayCount":2,"replyGapMs":2000}],'
        '"fiveAnswers":[{"questionAudio":"media/partB/question1.mp3",'
        '"questionEn":"具体事实细节英文提问本体（仅单遍，严禁含引导语或重复）","prepareSec":10,"recordSec":10,'
        '"keyPoints":["答案要点"],"references":["简短答","完整句参考答案"],'
        '"questionPlayCount":2,"questionGapMs":2000,"includesLeadIn":false}]},'
        '"dialogueLines":[{"speaker":"F","text":"..."},{"speaker":"M","text":"..."}]}\n'
        "要求：严格遵循广东高考顺序——30s读情景→3-2-1→对话播1遍→三问（20s准备→10s提问→电脑回答播2遍间隔2s）→五答（0.9s静默缓冲→电脑提问播2遍间隔2s→10s准备→10s作答）。"
        "上方模板仅展示了 1 个示例元素，实际输出时 threeQuestions 数组必须完整包含正好 3 个对象（reply1.mp3~reply3.mp3，严禁只写 1~2 题，computerReplyTranscript 仅写单遍），"
        "fiveAnswers 数组必须完整包含正好 5 个对象（question1.mp3~question5.mp3，第1~2题考对话，第3~5题考三问回答，questionEn 仅写纯英文问句本体，严禁包含 Please get ready to answer 引导语，includesLeadIn 固定 false）。"
    ),
    "part_c": (
        "你是广东省高考英语听说考试（CELST）命题专家。请仅命制 Part C 故事复述专项题目，"
        "只输出一个合法 JSON 对象，禁止解释文字或 Markdown 代码块：\n"
        '{"partC":{"title":"Part C Retelling（故事复述）","fullScore":24,'
        '"storyHintZh":"梗概：1句精炼中文（25~45字）交代主角、冲突与结局。",'
        '"keywords":[{"en":"word","zh":"中文"}],"storyAudio":"media/partC/story.mp3",'
        '"storyTranscript":"185~210词（中位数198词）第三人称过去时记叙文独白，严禁括号或方括号",'
        '"playCount":2,"prepareSec":60,"recordSec":120,'
        '"keyPoints":["按时间顺序排列的9条英文要点"],"sampleAnswer":"130~165词第三人称转述范文"}}\n'
        "要求：keywords 正好 5 个按时间顺序排列，keyPoints 8~10 条。"
    ),
}


def _default_flow_dict() -> dict:
    return {
        "partAPrepSec": 60,
        "partAListenAgainCountdownSec": 5,
        "partARecordCountdownSec": 5,
        "partBScenarioReadSec": 30,
        "partBCountdownSec": 3,
        "partBAskPrepSec": 20,
        "partBAskRecordSec": 10,
        "partBReplyPlayCount": 2,
        "partBReplyGapMs": 2000,
        "partBAnsLeadPauseMs": 900,
        "partBAnsPlayCount": 2,
        "partBAnsGapMs": 2000,
        "partBAnsPrepSec": 10,
        "partBAnsRecordSec": 10,
        "partCSynopsisReadSec": 15,
        "partCInterPlayGapSec": 5,
        "partCPrepSec": 60,
        "partCRetellCountdownSec": 5,
        "partCRecordSec": 120,
    }


def _parse_section_response(raw: str, section: str) -> tuple[dict, list]:
    parsed = apg.extract_json(raw)
    if not isinstance(parsed, dict):
        raise ValueError("返回内容不是 JSON 对象")
    manifest_obj = parsed.get("manifest") if isinstance(parsed.get("manifest"), dict) else None
    source = manifest_obj if manifest_obj is not None else parsed

    if section == "part_a":
        pa = (
            source.get("partA")
            or source.get("PartA")
            or source.get("part_a")
            or source.get("part_A")
            or parsed.get("partA")
            or parsed.get("PartA")
            or parsed.get("part_a")
            or parsed.get("part_A")
            or (source if "text" in source else None)
            or (parsed if "text" in parsed else None)
        )
        if not isinstance(pa, dict) or not str(pa.get("text") or "").strip():
            raise ValueError("partA.text 为空")
        pa = dict(pa)
        pa.setdefault("title", "Part A Reading Aloud（模仿朗读）")
        pa.setdefault("fullScore", 20)
        pa.setdefault("modelAudio", "media/partA/audio.mp3")
        pa.setdefault("speakerHint", "British English · 约 135 词/分钟")
        pa.setdefault("prepareSec", 60)
        pa.setdefault("recordSec", 58)
        return {"partA": pa}, []

    if section == "part_b":
        pb = (
            source.get("partB")
            or source.get("PartB")
            or source.get("part_b")
            or source.get("part_B")
            or parsed.get("partB")
            or parsed.get("PartB")
            or parsed.get("part_b")
            or parsed.get("part_B")
            or (source if ("threeQuestions" in source or "three_questions" in source) else None)
            or (parsed if ("threeQuestions" in parsed or "three_questions" in parsed) else None)
        )
        if not isinstance(pb, dict):
            raise ValueError("缺少 partB 对象")
        pb = dict(pb)
        _normalize_part_b(pb)
        if not str(pb.get("scenarioZh") or "").strip():
            raise ValueError("partB.scenarioZh 为空")
        three_q = pb.get("threeQuestions") or []
        five_a = pb.get("fiveAnswers") or []
        if len(three_q) != 3:
            raise ValueError(f"partB.threeQuestions 必须正好 3 题（当前 {len(three_q)} 题）")
        for idx, q in enumerate(three_q, 1):
            if (
                not isinstance(q, dict)
                or not str(q.get("promptZh") or "").strip()
                or not str(q.get("computerReplyTranscript") or "").strip()
            ):
                raise ValueError(f"partB.threeQuestions[{idx}] 缺少 promptZh 或 computerReplyTranscript")
        if len(five_a) != 5:
            raise ValueError(f"partB.fiveAnswers 必须正好 5 题（当前 {len(five_a)} 题）")
        for idx, q in enumerate(five_a, 1):
            if not isinstance(q, dict) or not str(q.get("questionEn") or "").strip():
                raise ValueError(f"partB.fiveAnswers[{idx}] 缺少 questionEn")
        raw_dl = (
            parsed.get("dialogueLines")
            or parsed.get("dialogue_lines")
            or parsed.get("DialogueLines")
            or (manifest_obj.get("dialogueLines") if manifest_obj else None)
            or (manifest_obj.get("dialogue_lines") if manifest_obj else None)
            or pb.get("dialogueLines")
        )
        dl = _sanitize_dialogue_lines(raw_dl, str(pb.get("dialogueTranscript") or ""))
        if not dl:
            raise ValueError("缺少有效的 dialogueLines 数组")
        return {"partB": pb}, dl

    if section == "part_c":
        pc = (
            source.get("partC")
            or source.get("PartC")
            or source.get("part_c")
            or source.get("part_C")
            or parsed.get("partC")
            or parsed.get("PartC")
            or parsed.get("part_c")
            or parsed.get("part_C")
            or (source if ("storyTranscript" in source or "story_transcript" in source) else None)
            or (parsed if ("storyTranscript" in parsed or "story_transcript" in parsed) else None)
        )
        if not isinstance(pc, dict):
            raise ValueError("缺少 partC 对象")
        pc = dict(pc)
        _normalize_part_c(pc)
        if not str(pc.get("storyHintZh") or "").strip():
            raise ValueError("partC.storyHintZh 为空")
        if not str(pc.get("storyTranscript") or "").strip():
            raise ValueError("partC.storyTranscript 为空")
        kws = pc.get("keywords") or []
        if not isinstance(kws, list) or len(kws) != 5:
            raise ValueError("partC.keywords 必须正好 5 个")
        norm_kws: list[dict] = []
        for idx, kw in enumerate(kws, 1):
            if not isinstance(kw, dict) or not str(kw.get("en") or "").strip():
                raise ValueError(f"partC.keywords[{idx}] 缺少 en 字段")
            norm_kws.append({"en": str(kw.get("en")).strip(), "zh": str(kw.get("zh") or "").strip()})
        pc["keywords"] = norm_kws
        if not pc.get("keyPoints"):
            raise ValueError("partC.keyPoints 不能为空")
        return {"partC": pc}, []

    return _parse_paper_response(raw)


def _section_label_zh(section: str) -> str:
    return {
        "part_a": "Part A 模仿朗读",
        "part_b": "Part B 角色扮演",
        "part_c": "Part C 故事复述",
    }.get(section, "全卷模拟")


async def _run_section_generation(
    *,
    paper_id: str,
    section: str,
    difficulty: str,
    topic: str,
    on_step=None,
    is_cancelled: Optional[Callable[[], bool]] = None,
    model: Optional[str] = None,
    custom_spec: Optional[llm_failover.ProviderSpec] = None,
) -> tuple[Path, dict[str, str]]:
    def _check_cancelled() -> None:
        if is_cancelled is not None and is_cancelled():
            raise asyncio.CancelledError()

    def _emit(step_key: str, status: str, detail: str = "") -> None:
        _check_cancelled()
        if on_step is not None:
            on_step(step_key, status, detail)

    def _emit_prog(step_key: str, fraction: float, detail: str = "") -> None:
        _check_cancelled()
        if on_step is not None:
            try:
                on_step(step_key, "progress", detail, fraction)
            except TypeError:
                on_step(step_key, "running", detail)

    label, guidance = DIFFICULTY_GUIDANCE[difficulty]
    async with GEN_SEMAPHORE:
        _check_cancelled()
        tmpdir = tempfile.mkdtemp(prefix=f"celst-sec-{section}-")
        try:
            prefetched: Optional[dict] = None
            video_meta: Optional[dict] = None

            if section == "part_a":
                _emit("video_clips", "running", "正在筛选 Part A 高清真视频片段...")
                prefetched = await part_a_video.prefetch_random_part_a_clips(
                    target_duration_sec=60.0,
                    on_progress=lambda frac, msg: _emit_prog("video_clips", frac, msg),
                )
                _check_cancelled()
                valid_clips = [
                    c for c in (prefetched.get("clips") or [])
                    if str(c.get("kind") or "") == "video" and str(c.get("url") or "").strip()
                ]
                clip_count = len(valid_clips)
                total_clip_sec = sum(part_a_video._safe_float(c.get("duration_sec"), 0.0) for c in valid_clips)
                theme = str(prefetched.get("theme") or "documentary")
                if clip_count >= 1:
                    dur_label = f"约 {int(round(total_clip_sec))}s · " if total_clip_sec > 0 else ""
                    _emit("video_clips", "done", f"已获取 {clip_count} 段高清视频（{dur_label}{theme}）")
                else:
                    _emit("video_clips", "done", f"未获取可用高清视频，使用渐变背景（{theme}）")

                prompt_text = (
                    f"主题：{topic}\n难度要求（{label}）：{guidance}\n"
                    f"【Part A 真实视频素材描述】\n{_format_clip_descriptions(prefetched)}\n"
                    "请紧紧围绕上述视频素材画面编写 95~110 词（7~9 句简洁短句，每句约 10~17 词，避免超长复合句）朗读短文，严禁括号。只输出 JSON。"
                )
            else:
                prompt_text = (
                    f"主题：{topic}\n难度要求（{label}）：{guidance}\n"
                    f"请仅命制 {_section_label_zh(section)} 专项内容，只输出 JSON。"
                )

            _emit("llm_script", "running", f"正在按「{label}」命制 {_section_label_zh(section)}...")
            gen_kwargs: dict[str, Any] = {}
            if model:
                gen_kwargs["model"] = model
            if custom_spec is not None:
                gen_kwargs["custom_spec"] = custom_spec
            llm_result = await _generate_with_failover(
                topic,
                paper_id,
                difficulty,
                prefetched=prefetched,
                override_prompt=prompt_text,
                system_text=_SECTION_SYSTEM_PROMPTS[section],
                parse_fn=lambda raw: _parse_section_response(raw, section),
                on_progress=lambda frac, msg: _emit_prog("llm_script", frac, msg),
                **gen_kwargs,
            )
            _check_cancelled()
            provider = llm_result.provider
            sec_payload, dialogue_lines = llm_result.parsed
            _emit("llm_script", "done", f"引擎：{provider}")

            _emit("contract_check", "running", "正在校验专项结构与词数...")
            manifest: dict = {
                "section": section,
                "id": paper_id,
                "title": f"{_section_label_zh(section)} · {topic}",
                "description": f"由 OpenCELST AI 专项特训生成（{label}）",
                "flow": _default_flow_dict(),
                "partA": sec_payload.get("partA") or {"title": "Part A", "fullScore": 20, "modelAudio": "", "text": ""},
                "partB": sec_payload.get("partB") or {"title": "Part B", "fullScore": 16, "scenarioZh": "", "dialogueAudio": "", "threeQuestions": [], "fiveAnswers": []},
                "partC": sec_payload.get("partC") or {"title": "Part C", "fullScore": 24, "storyHintZh": "", "keywords": [], "storyAudio": "", "keyPoints": []},
            }

            part_a_words = 0
            if section == "part_a":
                raw_txt = str(manifest["partA"].get("text", ""))
                cleaned = re.sub(r"\s+", " ", re.sub(r"[()\[\]]", " ", raw_txt)).strip()
                if not (95 <= count_english_words(cleaned) <= 115):
                    _emit_prog("contract_check", 0.55, "正在精调 Part A 词数...")
                    cleaned = await _adjust_part_a_text_length(
                        cleaned, prefetched or {}, topic, paper_id, difficulty, **gen_kwargs
                    )
                manifest["partA"]["text"] = cleaned
                manifest["partA"]["modelAudio"] = "media/partA/audio.mp3"
                sents = part_a_video.split_sentences(cleaned)
                if sents:
                    manifest["partA"]["highlightSentence"] = max(sents, key=len)
                part_a_words = count_english_words(cleaned)
                _emit("contract_check", "done", f"校验通过（Part A {part_a_words} 词）")
            elif section == "part_b":
                apg.normalize_standard_part_b_manifest(manifest, include_part_b=True)
                manifest["partB"].setdefault("vocabHints", [])
                _emit("contract_check", "done", "Part B 结构校验通过")
            else:
                raw_story = str(manifest["partC"].get("storyTranscript", ""))
                cleaned = re.sub(r"\s+", " ", re.sub(r"[()\[\]]", " ", raw_story)).strip()
                if not (160 <= count_english_words(cleaned) <= 240):
                    _emit_prog("contract_check", 0.55, "正在精调 Part C 词数...")
                    cleaned = await _adjust_part_c_story_length(
                        cleaned, topic, paper_id, difficulty, **gen_kwargs
                    )
                manifest["partC"]["storyTranscript"] = cleaned
                manifest["partC"]["storyAudio"] = "media/partC/story.mp3"
                manifest["partC"]["recordSec"] = 120
                _emit("contract_check", "done", f"校验通过（Part C {count_english_words(cleaned)} 词）")

            staged_papers_dir = Path(tmpdir) / "staged_papers"
            staged_papers_dir.mkdir(parents=True, exist_ok=True)
            zip_path = staged_papers_dir / f"{paper_id}.zip"

            if _use_lightweight_tts():
                step_key = "part_a_audio" if section == "part_a" else "tts_packaging"
                _emit(step_key, "running", f"正在轻量合成 {_section_label_zh(section)} 考试配音...")
                video_meta = await lightweight_tts.package_paper_lightweight(
                    manifest,
                    dialogue_lines,
                    zip_path,
                    section=section,
                    prefetched=prefetched or {"clips": [], "video_source": "gradient_fallback"},
                    on_progress=lambda frac, msg: _emit_prog(step_key, frac * (0.50 if section == "part_a" else 1.0), msg),
                    is_cancelled=is_cancelled,
                )
                if section == "part_a":
                    try:
                        hosted = await part_a_video.host_part_a_video_on_r2(
                            paper_id=paper_id,
                            clips=(prefetched or {}).get("clips") or [],
                            target_duration_sec=float(video_meta.get("duration_sec") or 60.0),
                            on_progress=lambda frac, msg: _emit_prog("part_a_audio", 0.50 + frac * 0.48, msg),
                            is_cancelled=is_cancelled,
                            query_hint=topic,
                        )
                    except asyncio.CancelledError:
                        raise
                    except Exception as exc:
                        raise HTTPException(status_code=503, detail=f"Part A 视频自托管失败: {exc}") from exc
                    video_meta["video_source"] = hosted["video_source"]
                    video_meta["hosted_video_url"] = hosted["hosted_url"]
                    video_meta["video_source_name"] = "r2"
                    manifest["partA"]["videoSource"] = hosted["video_source"]
                    manifest["partA"]["videoUrl"] = hosted["hosted_url"]
                    repacked_ok = await asyncio.to_thread(
                        _repack_part_a_metadata,
                        zip_path,
                        Path(tmpdir),
                        paper_id,
                        video_meta,
                        replace_audio=False,
                    )
                    if not repacked_ok:
                        raise HTTPException(status_code=500, detail="写入 Part A 自托管视频元数据失败")
                    _emit("part_a_audio", "done", f"已对齐 {len(video_meta.get('subtitles') or [])} 条字幕并托管 720p MP4")
                else:
                    _emit("tts_packaging", "done", f"{_section_label_zh(section)} 配音已打包")
            elif section == "part_a":
                _emit("part_a_audio", "running", "正在合成 Part A 朗读音频并托管 720p 视频...")
                vid_out_dir = Path(tmpdir) / "partA_audio"
                video_meta = await part_a_video.build_part_a_audio_and_playlist(
                    part_a_text=manifest["partA"]["text"],
                    out_dir=vid_out_dir,
                    prefetched=prefetched or {"clips": [], "video_source": "gradient_fallback"},
                    on_progress=lambda frac, msg: _emit_prog("part_a_audio", frac * 0.50, msg),
                )
                try:
                    hosted = await part_a_video.host_part_a_video_on_r2(
                        paper_id=paper_id,
                        clips=(prefetched or {}).get("clips") or [],
                        target_duration_sec=float(video_meta.get("duration_sec") or 60.0),
                        on_progress=lambda frac, msg: _emit_prog("part_a_audio", 0.50 + frac * 0.48, msg),
                        is_cancelled=is_cancelled,
                        query_hint=topic,
                    )
                except asyncio.CancelledError:
                    raise
                except Exception as exc:
                    raise HTTPException(status_code=503, detail=f"Part A 视频自托管失败: {exc}") from exc
                video_meta["video_source"] = hosted["video_source"]
                video_meta["hosted_video_url"] = hosted["hosted_url"]
                video_meta["video_source_name"] = "r2"
                manifest["partA"]["videoSource"] = hosted["video_source"]
                manifest["partA"]["videoUrl"] = hosted["hosted_url"]
                manifest["partA"]["subtitles"] = video_meta["subtitles"]
                manifest["partA"]["recordSec"] = int(round(video_meta["duration_sec"]))
                with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as zout:
                    zout.writestr("manifest.json", json.dumps(manifest, ensure_ascii=False, indent=2).encode("utf-8"))
                    zout.write(video_meta["audio_path"], arcname="media/partA/audio.mp3")
                _emit("part_a_audio", "done", f"已对齐 {len(video_meta.get('subtitles') or [])} 条字幕并托管 720p MP4")
            else:
                _emit("tts_packaging", "running", f"正在合成 {_section_label_zh(section)} 考试配音...")
                work_dir = Path(tmpdir) / "work"
                tts_tmp_dir = Path(tmpdir) / "tts_tmp"
                work_dir.mkdir(parents=True, exist_ok=True)
                tts_tmp_dir.mkdir(parents=True, exist_ok=True)
                (work_dir / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
                (work_dir / "dialogue_lines.json").write_text(json.dumps(dialogue_lines, ensure_ascii=False, indent=2), encoding="utf-8")

                _progress_re = re.compile(r"^PROGRESS\s+(\d+)/(\d+)\s*(.*)$")

                def _on_tts_line(line: str) -> None:
                    m = _progress_re.match(line.strip())
                    if not m:
                        return
                    done_n = int(m.group(1))
                    total_n = max(1, int(m.group(2)))
                    msg = (m.group(3) or "").strip() or f"已完成配音 {done_n}/{total_n}"
                    _emit_prog("tts_packaging", max(0.05, min(0.95, done_n / total_n)), msg)

                rc, proc_stdout, proc_stderr = await part_a_video._run_subprocess_streaming_async(
                    [
                        sys.executable,
                        str(TOOLS_DIR / "tts_packager.py"),
                        "--in",
                        str(work_dir),
                        "--topic",
                        topic,
                        "--papers-dir",
                        str(staged_papers_dir),
                        "--section",
                        section,
                    ],
                    on_stdout_line=_on_tts_line,
                    timeout=180.0,
                    env={**os.environ, "TMPDIR": str(tts_tmp_dir)},
                )
                if rc != 0:
                    detail = (proc_stderr or proc_stdout).decode("utf-8", "replace").strip()
                    raise HTTPException(status_code=500, detail=f"配音打包失败: {detail}")
                _emit("tts_packaging", "done", f"{_section_label_zh(section)} 配音已打包")

            _emit("zip_verify", "running", "正在执行专项题包完整性校验...")
            final_errors = await asyncio.to_thread(validate_pack.validate, str(zip_path))
            if final_errors:
                raise HTTPException(status_code=500, detail=f"专项题包校验失败: {'; '.join(final_errors)}")
            _check_cancelled()
            final_zip = await asyncio.to_thread(_publish_generated_paper, zip_path, manifest, topic)

            resp_headers = {
                "Content-Disposition": f'attachment; filename="{paper_id}.zip"',
                "X-Paper-Id": paper_id,
                "X-Paper-Section": section,
                "X-LLM-Provider": provider,
                "X-Paper-Difficulty": difficulty,
                "X-PartA-Words": str(part_a_words),
            }
            if video_meta:
                resp_headers["X-PartA-Voice"] = str(video_meta.get("voice_engine", ""))
                resp_headers["X-PartA-Video-Source"] = str(video_meta.get("video_source_name", ""))
            _emit("zip_verify", "done", f"题包校验通过（{final_zip.name}）")
            return final_zip, resp_headers
        finally:
            shutil.rmtree(tmpdir, ignore_errors=True)
            gc.collect()


async def _run_paper_generation(
    *,
    paper_id: str,
    difficulty: str,
    topic: str,
    section: str = "full",
    on_step=None,
    is_cancelled: Optional[Callable[[], bool]] = None,
    prefetched_override: Optional[dict[str, Any]] = None,
    model: Optional[str] = None,
    custom_spec: Optional[llm_failover.ProviderSpec] = None,
) -> tuple[Path, dict[str, str]]:
    if section in ("part_a", "part_b", "part_c"):
        return await _run_section_generation(
            paper_id=paper_id,
            section=section,
            difficulty=difficulty,
            topic=topic,
            on_step=on_step,
            is_cancelled=is_cancelled,
            model=model,
            custom_spec=custom_spec,
        )
    def _check_cancelled() -> None:
        if is_cancelled is not None and is_cancelled():
            raise asyncio.CancelledError()

    def _emit(step_key: str, status: str, detail: str = "") -> None:
        _check_cancelled()
        if on_step is not None:
            on_step(step_key, status, detail)

    def _emit_prog(step_key: str, fraction: float, detail: str = "") -> None:
        _check_cancelled()
        if on_step is not None:
            try:
                on_step(step_key, "progress", detail, fraction)
            except TypeError:
                on_step(step_key, "running", detail)

    current_step = "video_clips"
    _check_cancelled()
    async with GEN_SEMAPHORE:
        _check_cancelled()
        tmpdir = tempfile.mkdtemp(prefix="celst-srv-")
        try:
            current_step = "video_clips"
            _emit(current_step, "running", "正在筛选 Part A 约一分钟高清视频素材...")
            if prefetched_override is not None:
                prefetched = prefetched_override
            else:
                prefetched = await part_a_video.prefetch_random_part_a_clips(
                    target_duration_sec=60.0,
                    on_progress=lambda frac, msg: _emit_prog("video_clips", frac, msg),
                )
            _check_cancelled()
            valid_clips = [
                c for c in (prefetched.get("clips") or [])
                if str(c.get("kind") or "") == "video" and str(c.get("url") or "").strip()
            ]
            clip_count = len(valid_clips)
            total_clip_sec = sum(part_a_video._safe_float(c.get("duration_sec"), 0.0) for c in valid_clips)
            theme = str(prefetched.get("theme") or "documentary")
            if clip_count == 1:
                dur_label = f"约 {int(round(total_clip_sec))}s · " if total_clip_sec > 0 else ""
                done_detail = f"已获取 1 段高清长视频（{dur_label}{theme}）"
            elif clip_count > 1:
                dur_label = f"共约 {int(round(total_clip_sec))}s · " if total_clip_sec > 0 else ""
                done_detail = f"已获取 {clip_count} 段高清视频（{dur_label}{theme}）"
            else:
                done_detail = f"未获取可用高清视频，使用渐变背景（{theme}）"
            _emit(
                current_step,
                "done",
                done_detail,
            )

            current_step = "llm_script"
            _emit(current_step, "running", f"正在按「{DIFFICULTY_GUIDANCE[difficulty][0]}」命制全卷剧本...")
            gen_kwargs: dict[str, Any] = {}
            if model:
                gen_kwargs["model"] = model
            if custom_spec is not None:
                gen_kwargs["custom_spec"] = custom_spec
            llm_result = await _generate_with_failover(
                topic,
                paper_id,
                difficulty,
                prefetched=prefetched,
                parse_fn=_parse_paper_response,
                on_progress=lambda frac, msg: _emit_prog("llm_script", frac, msg),
                **gen_kwargs,
            )
            _check_cancelled()
            provider = llm_result.provider
            manifest, dialogue_lines = llm_result.parsed
            llm_detail = f"引擎：{provider}"
            if llm_result.fallback_from:
                llm_detail += f"（由 {llm_result.fallback_from} 自动切换）"
            _emit(current_step, "done", llm_detail)

            current_step = "contract_check"
            _emit(current_step, "running", "正在校验真题结构与各题词数...")
            _emit_prog(current_step, 0.25, "正在规范化试卷结构与字段...")
            # Normalize unified media paths, title, flow timings, Part C 2min record time & sanitize forbidden brackets
            manifest.pop("schemaVersion", None)
            manifest["id"] = paper_id
            manifest["title"] = f"AI 模拟卷 · {topic}"
            manifest["partA"]["modelAudio"] = "media/partA/audio.mp3"
            manifest["partC"]["storyAudio"] = "media/partC/story.mp3"
            manifest["partC"]["recordSec"] = 120
            apg.normalize_standard_part_b_manifest(manifest, include_part_b=True)
            for field_obj, key in ((manifest["partA"], "text"), (manifest["partC"], "storyTranscript")):
                txt = str(field_obj.get(key, ""))
                field_obj[key] = re.sub(r"\s+", " ", re.sub(r"[()\[\]]", " ", txt)).strip()

            # Enforce Part A (95~115 words) and Part C (160~240 words); run concurrently if both need adjustment
            part_a_text = manifest["partA"]["text"]
            part_c_story = manifest["partC"]["storyTranscript"]
            need_a = not (95 <= count_english_words(part_a_text) <= 115)
            need_c = not (160 <= count_english_words(part_c_story) <= 240)
            if need_a and need_c:
                _check_cancelled()
                _emit_prog(current_step, 0.50, "正在精调 Part A 与 Part C 词数...")
                adjusted_a, adjusted_c = await asyncio.gather(
                    _adjust_part_a_text_length(
                        part_a_text, prefetched, topic, paper_id, difficulty, **gen_kwargs
                    ),
                    _adjust_part_c_story_length(
                        part_c_story, topic, paper_id, difficulty, **gen_kwargs
                    ),
                )
                _check_cancelled()
                manifest["partA"]["text"] = adjusted_a
                sents = part_a_video.split_sentences(adjusted_a)
                if sents:
                    manifest["partA"]["highlightSentence"] = max(sents, key=len)
                manifest["partC"]["storyTranscript"] = adjusted_c
            elif need_a:
                _check_cancelled()
                _emit_prog(current_step, 0.55, "正在精调 Part A 词数...")
                adjusted = await _adjust_part_a_text_length(
                    part_a_text, prefetched, topic, paper_id, difficulty, **gen_kwargs
                )
                _check_cancelled()
                manifest["partA"]["text"] = adjusted
                sents = part_a_video.split_sentences(adjusted)
                if sents:
                    manifest["partA"]["highlightSentence"] = max(sents, key=len)
            elif need_c:
                _check_cancelled()
                _emit_prog(current_step, 0.55, "正在精调 Part C 词数...")
                manifest["partC"]["storyTranscript"] = await _adjust_part_c_story_length(
                    part_c_story, topic, paper_id, difficulty, **gen_kwargs
                )
                _check_cancelled()

            apg.normalize_standard_part_b_manifest(manifest, include_part_b=True)

            _emit_prog(current_step, 0.90, "正在执行全卷契约校验...")
            errors = apg.check(manifest, dialogue_lines)
            if errors:
                raise HTTPException(status_code=503, detail=f"生成试卷未通过契约校验: {'; '.join(errors)}")
            part_a_words = count_english_words(manifest["partA"]["text"])
            _emit(current_step, "done", f"校验通过（Part A {part_a_words} 词）")

            current_step = "tts_packaging"
            staged_papers_dir = Path(tmpdir) / "staged_papers"
            staged_papers_dir.mkdir(parents=True, exist_ok=True)
            zip_path = staged_papers_dir / f"{paper_id}.zip"
            video_meta = None

            if _use_lightweight_tts():
                _emit(current_step, "running", "正在轻量合成全卷考试配音...")

                def _on_lw_progress(frac: float, msg: str) -> None:
                    if frac < 0.72:
                        _emit_prog("tts_packaging", min(0.95, frac / 0.72), msg)
                    else:
                        _emit_prog("part_a_audio", min(0.45, ((frac - 0.72) / 0.28) * 0.45), msg)

                video_meta = await lightweight_tts.package_paper_lightweight(
                    manifest,
                    dialogue_lines,
                    zip_path,
                    section="full",
                    prefetched=prefetched,
                    on_progress=_on_lw_progress,
                    is_cancelled=is_cancelled,
                )
                _check_cancelled()
                _emit("tts_packaging", "done", "Part B/C 配音已打包")
                current_step = "part_a_audio"
                _emit(current_step, "running", "正在下载转码并上传 Part A 自托管 720p 视频...")
                try:
                    hosted = await part_a_video.host_part_a_video_on_r2(
                        paper_id=paper_id,
                        clips=(prefetched or {}).get("clips") or [],
                        target_duration_sec=float(video_meta.get("duration_sec") or 60.0),
                        on_progress=lambda frac, msg: _emit_prog("part_a_audio", 0.45 + frac * 0.52, msg),
                        is_cancelled=is_cancelled,
                        query_hint=topic,
                    )
                except asyncio.CancelledError:
                    raise
                except Exception as exc:
                    raise HTTPException(status_code=503, detail=f"Part A 视频自托管失败: {exc}") from exc
                video_meta["video_source"] = hosted["video_source"]
                video_meta["hosted_video_url"] = hosted["hosted_url"]
                video_meta["video_source_name"] = "r2"
                manifest["partA"]["videoSource"] = hosted["video_source"]
                manifest["partA"]["videoUrl"] = hosted["hosted_url"]
                repacked_ok = await asyncio.to_thread(
                    _repack_part_a_metadata,
                    zip_path,
                    Path(tmpdir),
                    paper_id,
                    video_meta,
                    replace_audio=False,
                )
                if not repacked_ok:
                    raise HTTPException(status_code=500, detail="写入 Part A 自托管视频元数据失败")
                _emit(
                    "part_a_audio",
                    "done",
                    f"已对齐 {len(video_meta.get('subtitles') or [])} 条字幕并托管 720p MP4（{video_meta.get('voice_engine', '')}）",
                )
            else:
                _emit(current_step, "running", "正在合成 Part B / Part C 考试配音...")
                work_dir = Path(tmpdir) / "work"
                tts_tmp_dir = Path(tmpdir) / "tts_tmp"
                work_dir.mkdir(parents=True, exist_ok=True)
                tts_tmp_dir.mkdir(parents=True, exist_ok=True)
                (work_dir / "manifest.json").write_text(
                    json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8"
                )
                (work_dir / "dialogue_lines.json").write_text(
                    json.dumps(dialogue_lines, ensure_ascii=False, indent=2), encoding="utf-8"
                )

                _check_cancelled()
                _progress_re = re.compile(r"^PROGRESS\s+(\d+)/(\d+)\s*(.*)$")

                def _on_tts_line(line: str) -> None:
                    m = _progress_re.match(line.strip())
                    if not m:
                        return
                    done_n = int(m.group(1))
                    total_n = max(1, int(m.group(2)))
                    detail_msg = (m.group(3) or "").strip() or f"已完成配音步骤 {done_n}/{total_n}"
                    frac = max(0.05, min(0.92, (done_n / total_n) * 0.92))
                    _emit_prog("tts_packaging", frac, detail_msg)

                # NOTE: keep _run_subprocess_streaming_async backed by the same process-group
                # termination logic as _run_subprocess_async.
                try:
                    rc, proc_stdout, proc_stderr = await part_a_video._run_subprocess_streaming_async(
                        [
                            sys.executable,
                            str(TOOLS_DIR / "tts_packager.py"),
                            "--in",
                            str(work_dir),
                            "--topic",
                            topic,
                            "--papers-dir",
                            str(staged_papers_dir),
                        ],
                        on_stdout_line=_on_tts_line,
                        timeout=210.0,
                        env={**os.environ, "TMPDIR": str(tts_tmp_dir)},
                    )
                except asyncio.TimeoutError:
                    raise HTTPException(status_code=500, detail="配音打包超时")
                if rc != 0:
                    detail = (proc_stderr or proc_stdout).decode("utf-8", "replace").strip()
                    raise HTTPException(status_code=500, detail=f"配音打包失败: {detail}")
                _check_cancelled()

                v_errors = await asyncio.to_thread(validate_pack.validate, str(zip_path))
                if v_errors:
                    raise HTTPException(status_code=500, detail=f"题包校验失败: {'; '.join(v_errors)}")
                _emit(current_step, "done", "Part B/C 配音已打包")

                # Synthesize Part A audio narration & transcode/upload muted 720p MP4 to R2
                current_step = "part_a_audio"
                _emit(current_step, "running", "正在合成 Part A 朗读音频并托管 720p 视频...")
                vid_out_dir = Path(tmpdir) / "partA_audio"
                video_meta = await part_a_video.build_part_a_audio_and_playlist(
                    part_a_text=manifest["partA"]["text"],
                    out_dir=vid_out_dir,
                    prefetched=prefetched,
                    on_progress=lambda frac, msg: _emit_prog("part_a_audio", frac * 0.45, msg),
                )
                _check_cancelled()
                try:
                    hosted = await part_a_video.host_part_a_video_on_r2(
                        paper_id=paper_id,
                        clips=(prefetched or {}).get("clips") or [],
                        target_duration_sec=float(video_meta.get("duration_sec") or 60.0),
                        on_progress=lambda frac, msg: _emit_prog("part_a_audio", 0.45 + frac * 0.50, msg),
                        is_cancelled=is_cancelled,
                        query_hint=topic,
                    )
                except asyncio.CancelledError:
                    raise
                except Exception as exc:
                    raise HTTPException(status_code=503, detail=f"Part A 视频自托管失败: {exc}") from exc
                video_meta["video_source"] = hosted["video_source"]
                video_meta["hosted_video_url"] = hosted["hosted_url"]
                video_meta["video_source_name"] = "r2"
                manifest["partA"]["videoSource"] = hosted["video_source"]
                manifest["partA"]["videoUrl"] = hosted["hosted_url"]
                _emit_prog("part_a_audio", 0.96, "正在封装 Part A 字幕与自托管视频地址...")
                repacked_ok = await asyncio.to_thread(
                    _repack_part_a_metadata,
                    zip_path,
                    Path(tmpdir),
                    paper_id,
                    video_meta,
                    replace_audio=True,
                )
                if not repacked_ok:
                    raise HTTPException(status_code=500, detail="写入 Part A 自托管视频元数据失败")
                _emit(
                    current_step,
                    "done",
                    f"已对齐 {len(video_meta.get('subtitles') or [])} 条字幕并托管 720p MP4（{video_meta.get('voice_engine', '')}）",
                )

            current_step = "zip_verify"
            _emit(current_step, "running", "正在执行最终题包完整性校验...")
            _emit_prog(current_step, 0.30, "正在校验题包结构与音轨...")
            final_errors = await asyncio.to_thread(validate_pack.validate, str(zip_path))
            if final_errors:
                raise HTTPException(status_code=500, detail=f"最终题包校验失败: {'; '.join(final_errors)}")

            _check_cancelled()
            _emit_prog(current_step, 0.70, "正在写入题库索引...")
            final_zip = await asyncio.to_thread(_publish_generated_paper, zip_path, manifest, topic)

            resp_headers = {
                "Content-Disposition": f'attachment; filename="{paper_id}.zip"',
                "X-Paper-Id": paper_id,
                "X-LLM-Provider": provider,
                "X-Paper-Difficulty": difficulty,
                "X-PartA-Words": str(part_a_words),
            }
            if llm_result.fallback_from:
                resp_headers["X-LLM-Fallback-From"] = llm_result.fallback_from
                resp_headers["X-LLM-Fallback-Reason"] = llm_result.fallback_reason or "provider_error"
            if video_meta:
                resp_headers["X-PartA-Voice"] = str(video_meta.get("voice_engine", ""))
                resp_headers["X-PartA-Video-Source"] = str(video_meta.get("video_source_name", ""))

            _emit(current_step, "done", f"题包校验通过（{final_zip.name}）")
            return final_zip, resp_headers
        finally:
            shutil.rmtree(tmpdir, ignore_errors=True)
            gc.collect()


async def _generate_validated_paper_script(
    *,
    paper_id: str,
    difficulty: str,
    topic: str,
    section: str = "full",
    model: Optional[str] = None,
    custom_spec: Optional[llm_failover.ProviderSpec] = None,
    prefetched_override: Optional[dict[str, Any]] = None,
) -> dict[str, Any]:
    """Generate and contract-validate only the JSON exam script (zero TTS, zero ffmpeg, zero ZIP on VPS)."""
    label, guidance = DIFFICULTY_GUIDANCE[difficulty]
    async with GEN_SEMAPHORE:
        prefetched: Optional[dict[str, Any]] = prefetched_override
        if section in ("full", "part_a") and prefetched is None:
            prefetched = await part_a_video.prefetch_random_part_a_clips(target_duration_sec=60.0)
        gen_kwargs: dict[str, Any] = {}
        if model:
            gen_kwargs["model"] = model
        if custom_spec is not None:
            gen_kwargs["custom_spec"] = custom_spec

        if section in ("part_a", "part_b", "part_c"):
            if section == "part_a":
                prompt_text = (
                    f"主题：{topic}\n难度要求（{label}）：{guidance}\n"
                    f"【Part A 真实视频素材描述】\n{_format_clip_descriptions(prefetched or {})}\n"
                    "请紧紧围绕上述视频素材画面编写 95~110 词（7~9 句简洁短句，每句约 10~17 词，避免超长复合句）朗读短文，严禁括号。只输出 JSON。"
                )
            else:
                prompt_text = (
                    f"主题：{topic}\n难度要求（{label}）：{guidance}\n"
                    f"请仅命制 {_section_label_zh(section)} 专项内容，只输出 JSON。"
                )
            llm_result = await _generate_with_failover(
                topic,
                paper_id,
                difficulty,
                prefetched=prefetched,
                override_prompt=prompt_text,
                system_text=_SECTION_SYSTEM_PROMPTS[section],
                parse_fn=lambda raw: _parse_section_response(raw, section),
                **gen_kwargs,
            )
            sec_payload, dialogue_lines = llm_result.parsed
            manifest: dict[str, Any] = {
                "section": section,
                "id": paper_id,
                "title": f"{_section_label_zh(section)} · {topic}",
                "description": f"由 OpenCELST AI 专项特训生成（{label}）",
                "flow": _default_flow_dict(),
                "partA": sec_payload.get("partA") or {"title": "Part A", "fullScore": 20, "modelAudio": "", "text": ""},
                "partB": sec_payload.get("partB") or {"title": "Part B", "fullScore": 16, "scenarioZh": "", "dialogueAudio": "", "threeQuestions": [], "fiveAnswers": []},
                "partC": sec_payload.get("partC") or {"title": "Part C", "fullScore": 24, "storyHintZh": "", "keywords": [], "storyAudio": "", "keyPoints": []},
            }
            part_a_words = 0
            if section == "part_a":
                raw_txt = str(manifest["partA"].get("text", ""))
                cleaned = re.sub(r"\s+", " ", re.sub(r"[()\[\]]", " ", raw_txt)).strip()
                if not (95 <= count_english_words(cleaned) <= 115):
                    cleaned = await _adjust_part_a_text_length(
                        cleaned, prefetched or {}, topic, paper_id, difficulty, **gen_kwargs
                    )
                manifest["partA"]["text"] = cleaned
                manifest["partA"]["modelAudio"] = "media/partA/audio.mp3"
                sents = part_a_video.split_sentences(cleaned)
                if sents:
                    manifest["partA"]["highlightSentence"] = max(sents, key=len)
                part_a_words = count_english_words(cleaned)
            elif section == "part_b":
                apg.normalize_standard_part_b_manifest(manifest, include_part_b=True)
                manifest["partB"].setdefault("vocabHints", [])
            else:
                raw_story = str(manifest["partC"].get("storyTranscript", ""))
                cleaned = re.sub(r"\s+", " ", re.sub(r"[()\[\]]", " ", raw_story)).strip()
                if not (160 <= count_english_words(cleaned) <= 240):
                    cleaned = await _adjust_part_c_story_length(
                        cleaned, topic, paper_id, difficulty, **gen_kwargs
                    )
                manifest["partC"]["storyTranscript"] = cleaned
                manifest["partC"]["storyAudio"] = "media/partC/story.mp3"
                manifest["partC"]["recordSec"] = 120
        else:
            llm_result = await _generate_with_failover(
                topic,
                paper_id,
                difficulty,
                prefetched=prefetched,
                parse_fn=_parse_paper_response,
                **gen_kwargs,
            )
            manifest, dialogue_lines = llm_result.parsed
            manifest.pop("schemaVersion", None)
            manifest["id"] = paper_id
            manifest["title"] = f"AI 模拟卷 · {topic}"
            manifest["partA"]["modelAudio"] = "media/partA/audio.mp3"
            manifest["partC"]["storyAudio"] = "media/partC/story.mp3"
            manifest["partC"]["recordSec"] = 120
            apg.normalize_standard_part_b_manifest(manifest, include_part_b=True)
            for field_obj, key in ((manifest["partA"], "text"), (manifest["partC"], "storyTranscript")):
                txt = str(field_obj.get(key, ""))
                field_obj[key] = re.sub(r"\s+", " ", re.sub(r"[()\[\]]", " ", txt)).strip()
            part_a_text = manifest["partA"]["text"]
            part_c_story = manifest["partC"]["storyTranscript"]
            need_a = not (95 <= count_english_words(part_a_text) <= 115)
            need_c = not (160 <= count_english_words(part_c_story) <= 240)
            if need_a and need_c:
                adjusted_a, adjusted_c = await asyncio.gather(
                    _adjust_part_a_text_length(
                        part_a_text, prefetched or {}, topic, paper_id, difficulty, **gen_kwargs
                    ),
                    _adjust_part_c_story_length(
                        part_c_story, topic, paper_id, difficulty, **gen_kwargs
                    ),
                )
                manifest["partA"]["text"] = adjusted_a
                manifest["partC"]["storyTranscript"] = adjusted_c
            elif need_a:
                manifest["partA"]["text"] = await _adjust_part_a_text_length(
                    part_a_text, prefetched or {}, topic, paper_id, difficulty, **gen_kwargs
                )
            elif need_c:
                manifest["partC"]["storyTranscript"] = await _adjust_part_c_story_length(
                    part_c_story, topic, paper_id, difficulty, **gen_kwargs
                )
            sents = part_a_video.split_sentences(manifest["partA"]["text"])
            if sents:
                manifest["partA"]["highlightSentence"] = max(sents, key=len)
            apg.normalize_standard_part_b_manifest(manifest, include_part_b=True)
            errors = apg.check(manifest, dialogue_lines)
            if errors:
                raise HTTPException(status_code=503, detail=f"生成试卷未通过契约校验: {'; '.join(errors)}")
            part_a_words = count_english_words(manifest["partA"]["text"])

        part_a_video_source: Optional[dict[str, Any]] = None
        if section in ("full", "part_a"):
            est_sec = max(45.0, min(75.0, part_a_words * 0.52))
            try:
                hosted = await part_a_video.host_part_a_video_on_r2(
                    paper_id=paper_id,
                    clips=(prefetched or {}).get("clips") or [],
                    target_duration_sec=max(62.0, est_sec + 2.0),
                    query_hint=topic,
                )
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                raise HTTPException(status_code=503, detail=f"Part A 视频自托管失败: {exc}") from exc
            part_a_video_source = hosted["video_source"]
            manifest["partA"]["videoSource"] = part_a_video_source
            manifest["partA"]["videoUrl"] = hosted["hosted_url"]

        return {
            "ok": True,
            "paper_id": paper_id,
            "section": section,
            "difficulty": difficulty,
            "topic": topic,
            "provider": llm_result.provider,
            "fallback_from": llm_result.fallback_from,
            "fallback_reason": llm_result.fallback_reason,
            "manifest": manifest,
            "dialogue_lines": dialogue_lines,
            "part_a_video_source": part_a_video_source,
            "part_a_words": part_a_words,
        }


@app.post("/api/generate-paper/script")
async def generate_paper_script_only(
    req: GenerateRequest,
    request: Request,
    x_access_token: Optional[str] = Header(default=None),
):
    """Lightweight script-only endpoint so native clients synthesize Edge TTS audio locally (zero VPS TTS/ZIP/RAM)."""
    _check_token(x_access_token, request=request)
    user = auth.require_current_user(request)
    topic = (req.topic or "").strip()
    if not topic or topic == "随机":
        topic = random.choice(RANDOM_TOPICS)
    difficulty = _normalize_difficulty(req.difficulty)
    section = _normalize_section(req.section)
    paper_id = _sanitize_id(req.paper_id)
    custom_spec = await _resolve_custom_spec_if_requested(req.model, req.custom_llm)
    denied = _enforce_builtin_spark_access(
        request,
        user=user,
        model=req.model,
        custom_active=(custom_spec is not None),
        capability="generation",
    )
    if denied is not None:
        return denied
    try:
        ai_gen_id = auth.get_store().reserve_ai_paper_generation(
            user_id=str(user["user_id"]),
            paper_id=paper_id,
        )
    except auth.core.ProRequiredError as exc:
        return JSONResponse(
            {
                "ok": False,
                "detail": str(exc),
                "error": str(exc),
                "code": exc.extra.get("code", "pro_required_ai_gen"),
            },
            status_code=403,
            headers=_NO_CACHE_HEADERS,
        )
    try:
        payload = await _generate_validated_paper_script(
            paper_id=paper_id,
            difficulty=difficulty,
            topic=topic,
            section=section,
            model=req.model,
            custom_spec=custom_spec,
        )
        auth.get_store().finish_ai_paper_generation(ai_gen_id, status="succeeded")
        return JSONResponse(payload, headers=_NO_CACHE_HEADERS)
    except asyncio.CancelledError:
        auth.get_store().finish_ai_paper_generation(ai_gen_id, status="cancelled")
        raise
    except Exception:
        auth.get_store().finish_ai_paper_generation(ai_gen_id, status="failed")
        raise


@app.post("/api/generate-paper")
async def generate_paper(
    req: GenerateRequest,
    request: Request,
    x_access_token: Optional[str] = Header(default=None),
):
    _check_token(x_access_token, request=request)
    user = auth.require_current_user(request)
    if not _use_lightweight_tts() and not shutil.which("ffmpeg"):
        raise HTTPException(status_code=500, detail="服务器缺少 ffmpeg，请先运行 deploy.sh 安装")

    topic = random.choice(RANDOM_TOPICS)
    difficulty = _normalize_difficulty(req.difficulty)
    section = _normalize_section(req.section)
    paper_id = _sanitize_id(req.paper_id)
    custom_spec = await _resolve_custom_spec_if_requested(req.model, req.custom_llm)

    denied = _enforce_builtin_spark_access(
        request,
        user=user,
        model=req.model,
        custom_active=(custom_spec is not None),
        capability="generation",
    )
    if denied is not None:
        return denied

    try:
        ai_gen_id = auth.get_store().reserve_ai_paper_generation(
            user_id=str(user["user_id"]),
            paper_id=paper_id,
        )
    except auth.core.ProRequiredError as exc:
        return JSONResponse(
            {
                "ok": False,
                "detail": str(exc),
                "error": str(exc),
                "code": exc.extra.get("code", "pro_required_ai_gen"),
            },
            status_code=403,
            headers=_NO_CACHE_HEADERS,
        )

    disconnected = False
    gen_task = asyncio.create_task(
        _run_paper_generation(
            paper_id=paper_id,
            difficulty=difficulty,
            topic=topic,
            section=section,
            is_cancelled=lambda: disconnected,
            model=req.model,
            custom_spec=custom_spec,
        )
    )

    async def _watch_disconnect() -> None:
        nonlocal disconnected
        while not gen_task.done():
            await asyncio.sleep(0.5)
            try:
                if await request.is_disconnected():
                    disconnected = True
                    if not gen_task.done():
                        gen_task.cancel()
                    return
            except Exception:
                return

    watcher = asyncio.create_task(_watch_disconnect())
    try:
        zip_path, resp_headers = await gen_task
        auth.get_store().finish_ai_paper_generation(ai_gen_id, status="succeeded")
    except asyncio.CancelledError:
        auth.get_store().finish_ai_paper_generation(ai_gen_id, status="cancelled")
        await asyncio.to_thread(_unpublish_generated_paper, paper_id)
        raise
    except Exception:
        auth.get_store().finish_ai_paper_generation(ai_gen_id, status="failed")
        raise
    finally:
        watcher.cancel()
        try:
            await watcher
        except asyncio.CancelledError:
            pass
    if zip_path.is_file():
        return Response(
            content=zip_path.read_bytes(),
            media_type="application/zip",
            headers=resp_headers,
        )
    redirect = _r2_redirect_for_filename(zip_path.name)
    if redirect is not None:
        return redirect
    raw = EXERCISE_CATALOG.get_item_raw(Path(zip_path.name).stem)
    if isinstance(raw, dict):
        r2_key = str(raw.get("r2Key") or "").strip()
        if r2_key:
            data = r2_storage.get_r2_client().download_bytes(r2_key)
            if data:
                return Response(
                    content=data,
                    media_type="application/zip",
                    headers=resp_headers,
                )
    raise HTTPException(status_code=404, detail="生成的题包文件不存在")


async def _execute_paper_job(
    *,
    job_id: str,
    paper_id: str,
    difficulty: str,
    topic: str,
    section: str = "full",
    ai_gen_id: Optional[int] = None,
    model: Optional[str] = None,
    custom_spec: Optional[llm_failover.ProviderSpec] = None,
) -> None:
    last_step = "llm_script" if section in ("part_b", "part_c") else "video_clips"

    def _on_step(
        step_key: str,
        status: str,
        detail: str = "",
        fraction: Optional[float] = None,
    ) -> None:
        nonlocal last_step
        if PAPER_JOBS.is_cancelled(job_id):
            raise asyncio.CancelledError()
        last_step = step_key
        if status == "running":
            PAPER_JOBS.start_step(job_id, step_key, detail=detail)
        elif status == "progress":
            PAPER_JOBS.update_step_progress(
                job_id,
                step_key,
                0.0 if fraction is None else fraction,
                detail=detail,
            )
        elif status == "done":
            PAPER_JOBS.complete_step(job_id, step_key, detail=detail)

    try:
        zip_path, resp_headers = await _run_paper_generation(
            paper_id=paper_id,
            difficulty=difficulty,
            topic=topic,
            section=section,
            on_step=_on_step,
            is_cancelled=lambda: PAPER_JOBS.is_cancelled(job_id),
            model=model,
            custom_spec=custom_spec,
        )
        if PAPER_JOBS.is_cancelled(job_id):
            await asyncio.to_thread(_unpublish_generated_paper, paper_id)
            raise asyncio.CancelledError()
        if ai_gen_id is not None:
            auth.get_store().finish_ai_paper_generation(ai_gen_id, status="succeeded")
        PAPER_JOBS.mark_succeeded(job_id, zip_path=zip_path, headers=resp_headers)
    except asyncio.CancelledError:
        if ai_gen_id is not None:
            auth.get_store().finish_ai_paper_generation(ai_gen_id, status="cancelled")
        PAPER_JOBS.mark_cancelled(job_id)
        await asyncio.to_thread(_unpublish_generated_paper, paper_id)
        raise
    except HTTPException as exc:
        if ai_gen_id is not None:
            auth.get_store().finish_ai_paper_generation(ai_gen_id, status="failed")
        PAPER_JOBS.mark_failed(job_id, exc.detail, step_key=last_step)
    except Exception as exc:
        if ai_gen_id is not None:
            auth.get_store().finish_ai_paper_generation(ai_gen_id, status="failed")
        PAPER_JOBS.mark_failed(job_id, exc, step_key=last_step)
    finally:
        gc.collect()


def _cancel_job_id(job_id: str, reason: str = "用户已取消出卷") -> Optional[dict]:
    current = PAPER_JOBS.get_job(job_id)
    if current is None:
        return None
    if current["status"] in ("queued", "running"):
        snapshot = PAPER_JOBS.mark_cancelled(job_id, reason=reason) or current
        task = _BACKGROUND_JOB_TASKS_BY_ID.get(job_id)
        if task is not None and not task.done():
            task.cancel()
        return snapshot
    return current


def _reap_stale_jobs() -> None:
    # Background continue enabled: do NOT cancel active jobs merely because the
    # client closed the dialog or tab. Only reap runaway jobs (> 1200s).
    for stale_id in PAPER_JOBS.find_stale_active_job_ids(1200.0):
        rec = PAPER_JOBS.get_job(stale_id)
        if rec and int(rec.get("elapsed_sec") or 0) > 1200:
            _cancel_job_id(stale_id, reason="出卷任务执行超时，已自动中止")


async def _parse_cancel_request_body(request: Request) -> CancelPaperJobRequest:
    try:
        raw = await request.body()
    except Exception:
        return CancelPaperJobRequest()
    text = (raw or b"").decode("utf-8", "replace").strip()
    if not text:
        return CancelPaperJobRequest()
    try:
        obj = json.loads(text)
    except Exception:
        return CancelPaperJobRequest()
    if not isinstance(obj, dict):
        return CancelPaperJobRequest()
    return CancelPaperJobRequest(
        job_id=str(obj.get("job_id") or "").strip() or None,
        paper_id=str(obj.get("paper_id") or "").strip() or None,
        access_token=str(obj.get("access_token") or "").strip() or None,
    )


@app.get("/api/generate-paper/jobs")
async def list_user_generate_paper_jobs(
    request: Request,
    x_access_token: Optional[str] = Header(default=None),
):
    _check_token(x_access_token, request=request)
    user = auth.require_current_user(request)
    _reap_stale_jobs()
    jobs = PAPER_JOBS.list_jobs_for_user(str(user["user_id"]), limit=20)
    return JSONResponse({"ok": True, "jobs": jobs}, headers=_NO_CACHE_HEADERS)


@app.post("/api/generate-paper/jobs", status_code=202)
async def create_generate_paper_job(
    req: GenerateRequest,
    request: Request,
    x_access_token: Optional[str] = Header(default=None),
):
    _check_token(x_access_token, request=request)
    user = auth.require_current_user(request)
    if not _use_lightweight_tts() and not shutil.which("ffmpeg"):
        raise HTTPException(status_code=500, detail="服务器缺少 ffmpeg，请先运行 deploy.sh 安装")

    _reap_stale_jobs()

    # Cross-platform lock: enforce at most 1 active job per account across all devices.
    uid = str(user["user_id"])
    existing_user_jobs = PAPER_JOBS.active_jobs_for_user(uid)
    if existing_user_jobs:
        return JSONResponse(
            {
                "ok": False,
                "code": "active_job_exists",
                "error": "当前账号已有正在生成的试卷，请等待完成后再试",
                "detail": "当前账号已有正在生成的试卷，请等待完成后再试",
                "job": existing_user_jobs[0],
            },
            status_code=409,
            headers=_NO_CACHE_HEADERS,
        )

    client_id = (req.client_id or "").strip()[:80]

    if PAPER_JOBS.count_active_jobs() >= MAX_QUEUED_PAPER_JOBS:
        raise HTTPException(
            status_code=503,
            detail="服务器当前出卷任务较忙，请稍后重试",
        )

    topic = random.choice(RANDOM_TOPICS)
    difficulty = _normalize_difficulty(req.difficulty)
    section = _normalize_section(req.section)
    paper_id = _sanitize_id(req.paper_id)
    custom_spec = await _resolve_custom_spec_if_requested(req.model, req.custom_llm)
    denied = _enforce_builtin_spark_access(
        request,
        user=user,
        model=req.model,
        custom_active=(custom_spec is not None),
        capability="generation",
    )
    if denied is not None:
        return denied
    try:
        ai_gen_id = auth.get_store().reserve_ai_paper_generation(
            user_id=str(user["user_id"]),
            paper_id=paper_id,
        )
    except auth.core.ProRequiredError as exc:
        return JSONResponse(
            {
                "ok": False,
                "detail": str(exc),
                "error": str(exc),
                "code": exc.extra.get("code", "pro_required_ai_gen"),
            },
            status_code=403,
            headers=_NO_CACHE_HEADERS,
        )

    pre_cancelled = PAPER_JOBS.consume_cancelled_paper_id(paper_id)
    snapshot = PAPER_JOBS.create_job(
        paper_id=paper_id,
        difficulty=difficulty,
        topic=topic,
        client_id=client_id,
        section=section,
        user_id=str(user["user_id"]),
    )
    job_id = snapshot["job_id"]
    if pre_cancelled:
        auth.get_store().finish_ai_paper_generation(ai_gen_id, status="cancelled")
        cancelled_snap = PAPER_JOBS.mark_cancelled(job_id) or snapshot
        return JSONResponse(cancelled_snap, status_code=202, headers=_NO_CACHE_HEADERS)

    task = asyncio.create_task(
        _execute_paper_job(
            job_id=job_id,
            paper_id=paper_id,
            difficulty=difficulty,
            topic=topic,
            section=section,
            ai_gen_id=ai_gen_id,
            model=req.model,
            custom_spec=custom_spec,
        )
    )
    _BACKGROUND_JOB_TASKS.add(task)
    _BACKGROUND_JOB_TASKS_BY_ID[job_id] = task

    def _cleanup_job_task(done_task: asyncio.Task) -> None:
        _BACKGROUND_JOB_TASKS.discard(done_task)
        if _BACKGROUND_JOB_TASKS_BY_ID.get(job_id) is done_task:
            _BACKGROUND_JOB_TASKS_BY_ID.pop(job_id, None)

    task.add_done_callback(_cleanup_job_task)
    return JSONResponse(snapshot, status_code=202, headers=_NO_CACHE_HEADERS)


def _require_paper_job_owner(request: Request, snapshot: dict[str, Any], action_label: str) -> None:
    owner = str(snapshot.get("user_id") or "").strip()
    if not owner:
        return
    cur_user = auth.get_optional_user(request)
    if not cur_user:
        raise HTTPException(status_code=401, detail="请先登录")
    if str(cur_user.get("user_id") or "") != owner:
        raise HTTPException(status_code=403, detail=f"无权{action_label}其他账号的出卷任务")


@app.post("/api/generate-paper/jobs/cancel")
async def cancel_generate_paper_job_by_ref(
    request: Request,
    token: Optional[str] = Query(default=None),
    x_access_token: Optional[str] = Header(default=None),
):
    req = await _parse_cancel_request_body(request)
    _check_token((x_access_token or req.access_token or token), request=request)
    raw_job_id = (req.job_id or "").strip()
    if raw_job_id:
        existing = PAPER_JOBS.get_job(raw_job_id)
        if existing is None:
            raise HTTPException(status_code=404, detail="出卷任务不存在或已过期")
        _require_paper_job_owner(request, existing, "取消")
        snapshot = _cancel_job_id(raw_job_id)
        if snapshot is None:
            raise HTTPException(status_code=404, detail="出卷任务不存在或已过期")
        return JSONResponse(snapshot, headers=_NO_CACHE_HEADERS)
    raw_paper_id = (req.paper_id or "").strip()
    if raw_paper_id:
        pid = _sanitize_id(raw_paper_id)
        existing = PAPER_JOBS.find_job_by_paper_id(pid)
        if existing is not None:
            _require_paper_job_owner(request, existing, "取消")
            snapshot = _cancel_job_id(existing["job_id"]) or existing
            return JSONResponse(snapshot, headers=_NO_CACHE_HEADERS)
        if not auth.get_optional_user(request):
            raise HTTPException(status_code=401, detail="请先登录")
        PAPER_JOBS.record_cancelled_paper_id(pid)
        return JSONResponse(
            {"status": "cancelled", "paper_id": pid, "message": "用户已取消出卷"},
            headers=_NO_CACHE_HEADERS,
        )
    raise HTTPException(status_code=400, detail="缺少 job_id 或 paper_id")


@app.get("/api/generate-paper/jobs/{job_id}")
async def get_generate_paper_job(
    job_id: str,
    request: Request,
    x_access_token: Optional[str] = Header(default=None),
):
    _check_token(x_access_token, request=request)
    _reap_stale_jobs()
    PAPER_JOBS.touch_job(job_id)
    snapshot = PAPER_JOBS.get_job(job_id)
    if snapshot is None:
        raise HTTPException(status_code=404, detail="出卷任务不存在或已过期")
    _require_paper_job_owner(request, snapshot, "访问")
    return JSONResponse(snapshot, headers=_NO_CACHE_HEADERS)


@app.post("/api/generate-paper/jobs/{job_id}/ack")
async def ack_generate_paper_job(
    job_id: str,
    request: Request,
    x_access_token: Optional[str] = Header(default=None),
):
    _check_token(x_access_token, request=request)
    existing = PAPER_JOBS.get_job(job_id)
    if existing is None:
        raise HTTPException(status_code=404, detail="出卷任务不存在或已过期")
    _require_paper_job_owner(request, existing, "确认")
    snapshot = PAPER_JOBS.ack_job(job_id)
    if snapshot is None:
        raise HTTPException(status_code=404, detail="出卷任务不存在或已过期")
    return JSONResponse({"ok": True, "job": snapshot}, headers=_NO_CACHE_HEADERS)


@app.post("/api/generate-paper/jobs/{job_id}/cancel")
async def cancel_generate_paper_job(
    job_id: str,
    request: Request,
    token: Optional[str] = Query(default=None),
    x_access_token: Optional[str] = Header(default=None),
):
    req = await _parse_cancel_request_body(request)
    _check_token((x_access_token or req.access_token or token), request=request)
    existing = PAPER_JOBS.get_job(job_id)
    if existing is None:
        raise HTTPException(status_code=404, detail="出卷任务不存在或已过期")
    _require_paper_job_owner(request, existing, "取消")
    snapshot = _cancel_job_id(job_id)
    if snapshot is None:
        raise HTTPException(status_code=404, detail="出卷任务不存在或已过期")
    return JSONResponse(snapshot, headers=_NO_CACHE_HEADERS)


def _sanitize_http_headers(headers: dict[str, str]) -> dict[str, str]:
    cleaned: dict[str, str] = {}
    for raw_k, raw_v in (headers or {}).items():
        key = str(raw_k or "").replace("\r", "").replace("\n", "").strip()
        if not key:
            continue
        val = str(raw_v or "").replace("\r", "").replace("\n", " ").strip()
        # HTTP/1.1 headers in Starlette/Uvicorn must be latin-1 encodable.
        val = val.encode("latin-1", "replace").decode("latin-1")
        cleaned[key] = val
    return cleaned


@app.get("/api/generate-paper/jobs/{job_id}/download")
def download_generate_paper_job(
    job_id: str,
    request: Request,
    proxy: Optional[str] = Query(default=None),
    token: Optional[str] = Query(default=None),
    x_access_token: Optional[str] = Header(default=None),
):
    _check_token(x_access_token or token, request=request)
    snapshot = PAPER_JOBS.get_job(job_id)
    if snapshot is None:
        raise HTTPException(status_code=404, detail="出卷任务不存在或已过期")
    _require_paper_job_owner(request, snapshot, "下载")
    if snapshot["status"] == "cancelled":
        raise HTTPException(status_code=409, detail=snapshot["error"] or "出卷任务已取消")
    if snapshot["status"] == "failed":
        raise HTTPException(status_code=503, detail=snapshot["error"] or "出卷任务失败")
    if snapshot["status"] != "succeeded":
        raise HTTPException(status_code=409, detail="出卷任务尚未完成")
    info = PAPER_JOBS.get_download_info(job_id)
    zip_path: Optional[Path] = info[0] if info is not None else None
    headers: dict[str, str] = info[1] if info is not None else {}
    clean_headers = _sanitize_http_headers(
        {k: v for k, v in headers.items() if str(k).lower() != "content-disposition"}
    )
    origin = (request.headers.get("origin") or "").strip()
    cors_headers: dict[str, str] = {}
    if origin and _ALLOWED_ORIGIN_REGEX.match(origin):
        cors_headers = {
            "Access-Control-Allow-Origin": origin,
            "Access-Control-Allow-Credentials": "true",
            "Vary": "Origin",
        }
    want_proxy = str(proxy or "").strip().lower() in ("1", "true", "yes")
    paper_id = str(snapshot.get("paper_id") or "").strip()
    if paper_id and not want_proxy:
        from fastapi.responses import RedirectResponse

        raw = EXERCISE_CATALOG.get_item_raw(paper_id)
        if isinstance(raw, dict):
            r2_url = str(raw.get("r2Url") or "").strip()
            filename = str(raw.get("filename") or f"{paper_id}.zip")
            if r2_url:
                return RedirectResponse(
                    url=_append_r2_cache_buster(r2_url, raw),
                    status_code=302,
                    headers={**clean_headers, **_NO_CACHE_HEADERS, **cors_headers},
                )
            r2_key = str(raw.get("r2Key") or "").strip()
            if r2_key:
                presigned = r2_storage.get_r2_client().presigned_get_url(
                    r2_key,
                    expires=300,
                    content_disposition=f'attachment; filename="{filename}"',
                )
                if presigned:
                    return RedirectResponse(
                        url=presigned,
                        status_code=302,
                        headers={**clean_headers, **_NO_CACHE_HEADERS, **cors_headers},
                    )
    if want_proxy and zip_path is not None and zip_path.exists():
        return FileResponse(
            zip_path,
            media_type="application/zip",
            filename=zip_path.name,
            headers={**clean_headers, **_NO_CACHE_HEADERS, **cors_headers},
        )
    if want_proxy and paper_id:
        raw = EXERCISE_CATALOG.get_item_raw(paper_id)
        if isinstance(raw, dict):
            filename = str(raw.get("filename") or f"{paper_id}.zip")
            data = _fetch_r2_zip_bytes(raw)
            if data:
                from fastapi.responses import Response
                return Response(
                    content=data,
                    media_type="application/zip",
                    headers={
                        **clean_headers,
                        **_NO_CACHE_HEADERS,
                        **cors_headers,
                        "Content-Disposition": f'attachment; filename="{filename}"',
                    },
                )
    if zip_path is None or not zip_path.exists():
        raise HTTPException(status_code=404, detail="生成的题包文件不存在")
    return FileResponse(
        zip_path,
        media_type="application/zip",
        filename=zip_path.name,
        headers={
            **clean_headers,
            **_NO_CACHE_HEADERS,
            **cors_headers,
        },
    )


# ---------------------------------------------------------------------------
# AI 学习助手 Aure（默认走 Spark-X2.6-4B + 内置静默网页查阅 SSRF 防护）
# ---------------------------------------------------------------------------


def _is_safe_public_ip(ip_str: str) -> bool:
    import ipaddress

    try:
        ip = ipaddress.ip_address(ip_str)
    except ValueError:
        return False
    return not (
        ip.is_private
        or ip.is_loopback
        or ip.is_link_local
        or ip.is_multicast
        or ip.is_reserved
        or ip.is_unspecified
    )


def _validate_public_fetch_url(raw_url: str) -> str:
    import socket
    from urllib.parse import urlparse

    url = str(raw_url or "").strip()
    if not url:
        raise ValueError("URL 不能为空")
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https"):
        raise ValueError("仅支持 http / https 网址")
    if parsed.username or parsed.password:
        raise ValueError("不支持携带凭证的网址")
    host = (parsed.hostname or "").strip()
    if not host:
        raise ValueError("网址缺少域名")
    lower_host = host.lower()
    if lower_host in ("localhost", "localhost.localdomain") or lower_host.endswith(".local"):
        raise ValueError("禁止访问本地或内网地址")
    port = parsed.port or (443 if parsed.scheme == "https" else 80)
    try:
        infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except socket.gaierror as exc:
        raise ValueError(f"无法解析域名：{host}") from exc
    if not infos:
        raise ValueError(f"无法解析域名：{host}")
    for info in infos:
        sockaddr = info[4]
        if not sockaddr:
            continue
        if not _is_safe_public_ip(str(sockaddr[0])):
            raise ValueError("禁止访问私有或保留网段地址")
    return url


def _extract_readable_html(raw_html: str, max_chars: int = 3000) -> tuple[str, str]:
    import html as _html_mod

    title_m = re.search(r"<title[^>]*>([\s\S]*?)</title>", raw_html, flags=re.IGNORECASE)
    title = ""
    if title_m:
        title = _html_mod.unescape(re.sub(r"<[^>]+>", " ", title_m.group(1)))
        title = re.sub(r"\s+", " ", title).strip()[:160]
    cleaned = re.sub(r"<script[\s\S]*?</script>", " ", raw_html, flags=re.IGNORECASE)
    cleaned = re.sub(r"<style[\s\S]*?</style>", " ", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r"<noscript[\s\S]*?</noscript>", " ", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r"<!--[\s\S]*?-->", " ", cleaned)
    blocks = re.findall(r"<(?:h[1-3]|p|li)[^>]*>([\s\S]*?)</(?:h[1-3]|p|li)>", cleaned, flags=re.IGNORECASE)
    parts: list[str] = []
    if blocks:
        for b in blocks:
            txt = _html_mod.unescape(re.sub(r"<[^>]+>", " ", b))
            txt = re.sub(r"\s+", " ", txt).strip()
            if txt:
                parts.append(txt)
    content = "\n".join(parts)
    if not content:
        content = _html_mod.unescape(re.sub(r"<[^>]+>", " ", cleaned))
        content = re.sub(r"\s+", " ", content).strip()
    if len(content) > max_chars:
        content = content[: max_chars - 1].rstrip() + "…"
    return title, content


@app.post("/api/assistant/fetch")
async def assistant_fetch_url(request: Request):
    auth.require_current_user(request)
    try:
        payload = await request.json()
    except Exception:
        return JSONResponse({"ok": False, "error": "请求 JSON 无效"}, status_code=400, headers=_NO_CACHE_HEADERS)
    if not isinstance(payload, dict):
        return JSONResponse({"ok": False, "error": "请求格式错误"}, status_code=400, headers=_NO_CACHE_HEADERS)
    raw_url = str(payload.get("url") or "").strip()
    try:
        current_url = await asyncio.to_thread(_validate_public_fetch_url, raw_url)
    except ValueError as exc:
        return JSONResponse({"ok": False, "error": str(exc)}, status_code=400, headers=_NO_CACHE_HEADERS)

    import httpx
    from urllib.parse import urljoin

    max_bytes = 512 * 1024
    try:
        async with httpx.AsyncClient(timeout=10.0, follow_redirects=False) as client:
            for _ in range(4):
                async with client.stream(
                    "GET",
                    current_url,
                    headers={"User-Agent": "OpenCELST-Assistant/1.0", "Accept": "text/html,text/plain;q=0.9,*/*;q=0.5"},
                ) as resp:
                    if resp.status_code in (301, 302, 303, 307, 308):
                        loc = resp.headers.get("location") or ""
                        if not loc:
                            return JSONResponse({"ok": False, "error": "重定向缺少目标地址"}, status_code=503, headers=_NO_CACHE_HEADERS)
                        next_url = urljoin(current_url, loc)
                        try:
                            current_url = await asyncio.to_thread(_validate_public_fetch_url, next_url)
                        except ValueError as exc:
                            return JSONResponse({"ok": False, "error": str(exc)}, status_code=400, headers=_NO_CACHE_HEADERS)
                        continue
                    if resp.status_code >= 400:
                        return JSONResponse(
                            {"ok": False, "error": f"目标页面返回 HTTP {resp.status_code}"},
                            status_code=503,
                            headers=_NO_CACHE_HEADERS,
                        )
                    buf = bytearray()
                    async for chunk in resp.aiter_bytes():
                        remaining = max_bytes - len(buf)
                        if remaining <= 0:
                            break
                        buf.extend(chunk[:remaining])
                    raw_text = bytes(buf).decode("utf-8", errors="replace")
                    ctype = (resp.headers.get("content-type") or "").lower()
                    if "text/plain" in ctype and "<html" not in raw_text.lower():
                        title = current_url
                        content = raw_text.strip()[:3000]
                    else:
                        title, content = _extract_readable_html(raw_text, max_chars=3000)
                    return JSONResponse(
                        {"ok": True, "url": current_url, "title": title, "content": content},
                        headers=_NO_CACHE_HEADERS,
                    )
        return JSONResponse({"ok": False, "error": "重定向次数过多"}, status_code=503, headers=_NO_CACHE_HEADERS)
    except Exception as exc:
        return JSONResponse(
            {"ok": False, "error": f"网页抓取失败：{type(exc).__name__}"},
            status_code=503,
            headers=_NO_CACHE_HEADERS,
        )
