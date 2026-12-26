#!/usr/bin/env python3
"""OpenCELST 洛杉矶服务器 AI 出卷与真人配音 API 服务（FastAPI）。

功能：
  1. 多大模型自动容灾出卷：Gemini -> OpenAI 兼容接口（DeepSeek/GLM 等）-> 讯飞星火 Lite
  2. 直接复用仓库现成的 tools/tts_packager.py（edge-tts 英音男女双声道 + ffmpeg 64k 单声道）
     和 tools/validate_pack.py 校验，输出标准 .celst.zip 二进制包
  3. 缓存已生成的模拟卷并暴露 /papers/index.json 与 /papers/{filename}
  4. 内置并发保护（Semaphore(2)）保护 1C1G 小内存 VPS

启动：
  uvicorn server.app:app --host 127.0.0.1 --port 8000
"""
import asyncio
import datetime
import json
import os
import random
import re
import shutil
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path
from typing import Optional

import httpx
from dotenv import load_dotenv
from fastapi import FastAPI, Header, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, Response
from pydantic import BaseModel

ROOT_DIR = Path(__file__).resolve().parent.parent
TOOLS_DIR = ROOT_DIR / "tools"
GENERATED_DIR = Path(__file__).resolve().parent / "generated_papers"
GENERATED_DIR.mkdir(parents=True, exist_ok=True)

load_dotenv(Path(__file__).resolve().parent / ".env")
load_dotenv(ROOT_DIR / ".env")

sys.path.insert(0, str(TOOLS_DIR))
import ai_paper_generator as apg  # noqa: E402
import validate_pack  # noqa: E402
from server import part_a_video  # noqa: E402

app = FastAPI(title="OpenCELST AI Paper Generator API", version="1.0.0")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=False,
    allow_methods=["GET", "POST", "OPTIONS"],
    allow_headers=["*"],
    expose_headers=["X-Paper-Id", "X-Paper-Title", "X-LLM-Provider"],
)

GEN_SEMAPHORE = asyncio.Semaphore(2)


DIFFICULTY_GUIDANCE = {
    "easy": (
        "基础巩固",
        "保持广东省高考英语听说题型结构不变，优先选用高考核心基础高频词，句子结构简明，Part B 对话与五答线索直接明了，Part C 故事脉络清晰、便于抓点复述。",
    ),
    "standard": (
        "高考标准",
        "严格对标广东省普通高考英语听说真题难度、语篇长度、词频与设问逻辑，兼顾基础题与区分度题。",
    ),
    "hard": (
        "拔高冲刺",
        "在广东省高考考纲范围内适度提高挑战性，自然融入复合长难句、同义替换、数字/时间干扰信息与轻微推理设问，适合冲刺高分。",
    ),
}


RANDOM_TOPICS = [
    "校园生活", "环境保护", "科技学习", "传统文化", "志愿服务", "健康饮食",
    "体育锻炼", "城市交通", "野生动物保护", "阅读与图书馆", "太空探索", "海洋保护",
    "绿色出行", "社区活动", "手工艺传承", "音乐与艺术", "智慧农业", "节约能源",
    "心理健康", "校园园艺", "人工智能助学", "垃圾分类", "乡村旅游", "历史博物馆",
]


def count_english_words(text: str) -> int:
    return len(re.findall(r"[A-Za-z]+(?:['-][A-Za-z]+)*", text or ""))


class GenerateRequest(BaseModel):
    topic: Optional[str] = None
    paper_id: Optional[str] = None
    difficulty: str = "standard"


def _check_token(x_access_token: Optional[str]) -> None:
    expected = os.environ.get("ACCESS_TOKEN", "").strip()
    if expected and (x_access_token or "").strip() != expected:
        raise HTTPException(status_code=401, detail="访问口令无效或缺失（X-Access-Token）")


def _active_providers() -> list[str]:
    out: list[str] = []
    if os.environ.get("GEMINI_API_KEY", "").strip():
        out.append(f"gemini ({os.environ.get('GEMINI_MODEL', 'gemini-2.5-flash').strip()})")
    if os.environ.get("LLM_BASE_URL", "").strip() and os.environ.get("LLM_API_KEY", "").strip():
        out.append(f"openai_compat ({os.environ.get('LLM_MODEL', 'deepseek-chat').strip()})")
    if os.environ.get("SPARK_API_PASSWORD", "").strip():
        out.append("spark_lite")
    return out


def _normalize_difficulty(raw: Optional[str]) -> str:
    key = (raw or "standard").strip().lower()
    return key if key in DIFFICULTY_GUIDANCE else "standard"


def _format_clip_descriptions(prefetched: dict) -> str:
    lines = [f"随机纪录片视觉主题：{prefetched.get('theme', 'nature & daily life')}"]
    for i, clip in enumerate(prefetched.get("clips") or [], 1):
        desc = clip.get("description") or clip.get("title") or clip.get("query") or "scenic view"
        tags = ", ".join(clip.get("tags") or [])
        extra = f" (tags: {tags})" if tags else ""
        lines.append(f"  片段 {i}: {desc}{extra}")
    return "\n".join(lines)


def _build_user_prompt(topic: str, paper_id: str, difficulty: str, prefetched: Optional[dict] = None) -> str:
    label, guidance = DIFFICULTY_GUIDANCE[difficulty]
    clip_block = ""
    if prefetched:
        clip_block = (
            "\n\n【Part A 随机抓取的真实视频素材描述】\n"
            f"{_format_clip_descriptions(prefetched)}\n"
            "硬性要求：partA.text 必须紧紧围绕以上视频素材画面编写旁白字幕，"
            "总词数严格控制在 95~115 词（建议 102~108 词，共 5~7 句），严禁超出范围！"
        )
    return (
        f"Part B/C 随机主题：{topic}\n"
        f"难度要求（{label}）：{guidance}\n"
        f"试卷ID：{paper_id}\n"
        f"标题格式要求：title 请直接写 \"AI 模拟卷 · {topic}\"，不要加 \"广东高考英语听说模拟卷\" 前缀。\n"
        f"Part C 要求：storyTranscript 约 145~165 词（约 1 分钟），recordSec 设为 120。"
        f"{clip_block}\n"
        "请命制完整模拟卷，只输出 JSON。"
    )


async def _call_gemini(
    topic: str,
    paper_id: str,
    difficulty: str,
    prefetched: Optional[dict] = None,
    override_prompt: Optional[str] = None,
    system_text: Optional[str] = None,
) -> str:
    key = os.environ.get("GEMINI_API_KEY", "").strip()
    model = os.environ.get("GEMINI_MODEL", "gemini-2.5-flash").strip()
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={key}"
    prompt_text = override_prompt or _build_user_prompt(topic, paper_id, difficulty, prefetched)
    parts: list[dict] = [{"text": prompt_text}]
    if prefetched and not override_prompt:
        for kf in (prefetched.get("keyframes_b64") or [])[:4]:
            parts.append({"inline_data": {"mime_type": "image/jpeg", "data": kf}})
    payload = {
        "system_instruction": {"parts": [{"text": system_text or apg.SYSTEM_PROMPT}]},
        "contents": [{"role": "user", "parts": parts}],
        "generationConfig": {"temperature": 0.7, "responseMimeType": "application/json"},
    }
    async with httpx.AsyncClient(timeout=120.0) as client:
        r = await client.post(url, json=payload)
        r.raise_for_status()
        data = r.json()
    return data["candidates"][0]["content"]["parts"][0]["text"]


async def _call_openai_compat(
    base_url: str,
    api_key: str,
    model: str,
    topic: str,
    paper_id: str,
    difficulty: str,
    prefetched: Optional[dict] = None,
    override_prompt: Optional[str] = None,
    system_text: Optional[str] = None,
) -> str:
    url = base_url.rstrip("/")
    if not url.endswith("/chat/completions"):
        url += "/chat/completions"
    prompt_text = override_prompt or _build_user_prompt(topic, paper_id, difficulty, prefetched)
    payload = {
        "model": model,
        "messages": [
            {"role": "system", "content": system_text or apg.SYSTEM_PROMPT},
            {"role": "user", "content": prompt_text},
        ],
        "temperature": 0.7,
    }
    headers = {"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"}
    async with httpx.AsyncClient(timeout=150.0) as client:
        r = await client.post(url, json=payload, headers=headers)
        r.raise_for_status()
        data = r.json()
    return data["choices"][0]["message"]["content"]


async def _generate_raw_with_failover(
    topic: str,
    paper_id: str,
    difficulty: str,
    prefetched: Optional[dict] = None,
    override_prompt: Optional[str] = None,
    system_text: Optional[str] = None,
) -> tuple[str, str]:
    errors = []

    if os.environ.get("GEMINI_API_KEY", "").strip():
        try:
            return await _call_gemini(topic, paper_id, difficulty, prefetched, override_prompt, system_text), "gemini"
        except Exception as e:
            errors.append(f"gemini: {e}")

    llm_base = os.environ.get("LLM_BASE_URL", "").strip()
    llm_key = os.environ.get("LLM_API_KEY", "").strip()
    llm_model = os.environ.get("LLM_MODEL", "deepseek-chat").strip()
    if llm_base and llm_key:
        try:
            return (
                await _call_openai_compat(llm_base, llm_key, llm_model, topic, paper_id, difficulty, prefetched, override_prompt, system_text),
                f"openai:{llm_model}",
            )
        except Exception as e:
            errors.append(f"openai_compat: {e}")

    spark_pw = os.environ.get("SPARK_API_PASSWORD", "").strip()
    if spark_pw:
        try:
            return (
                await _call_openai_compat(
                    "https://spark-api-open.xf-yun.com/v1", spark_pw, "lite", topic, paper_id, difficulty, prefetched, override_prompt, system_text
                ),
                "spark_lite",
            )
        except Exception as e:
            errors.append(f"spark_lite: {e}")

    if not errors:
        raise HTTPException(
            status_code=503,
            detail="服务器尚未配置任何大模型 Key，请编辑 server/.env 填入 GEMINI_API_KEY / LLM_API_KEY / SPARK_API_PASSWORD",
        )
    raise HTTPException(status_code=502, detail="所有大模型调用失败：" + " | ".join(errors))


async def _adjust_part_a_text_length(
    text: str,
    prefetched: dict,
    topic: str,
    paper_id: str,
    difficulty: str,
) -> str:
    """Rewrites Part A narration if outside 95~115 words while staying faithful to the video clips."""
    wc = count_english_words(text)
    if 95 <= wc <= 115:
        return text
    prompt = (
        f"请将下面基于视频素材的英语朗读短文改写为严格 100~110 个英文单词（绝对不能少于 95 词或多于 115 词），"
        f"保留视频画面信息，严禁出现任何括号或方括号。只输出 JSON：{{\"text\": \"...\"}}。\n\n"
        f"当前词数：{wc}\n视频素材：\n{_format_clip_descriptions(prefetched)}\n\n原稿：{text}"
    )
    try:
        raw, _ = await _generate_raw_with_failover(
            topic,
            paper_id,
            difficulty,
            override_prompt=prompt,
            system_text="You are an expert English editor. Output only valid JSON with key \"text\".",
        )
        obj = apg.extract_json(raw)
        candidate = re.sub(r"\s+", " ", re.sub(r"[()\[\]]", " ", str(obj.get("text", "")))).strip()
        if candidate and 95 <= count_english_words(candidate) <= 115:
            return candidate
    except Exception:
        pass
    return text


def _sanitize_id(raw_id: Optional[str]) -> str:
    if raw_id:
        cleaned = re.sub(r"[^a-zA-Z0-9_-]", "-", raw_id.strip())[:48].strip("-")
        if cleaned:
            return cleaned
    return "celst-srv-" + datetime.datetime.utcnow().strftime("%Y%m%d%H%M%S")


@app.get("/health")
def health():
    idx_file = GENERATED_DIR / "index.json"
    count = len(json.loads(idx_file.read_text(encoding="utf-8"))) if idx_file.exists() else 0
    return {
        "status": "ok",
        "providers": _active_providers(),
        "ffmpeg": bool(shutil.which("ffmpeg")),
        "part_a_voice": part_a_video.active_voice_engine(),
        "part_a_voice_presets": part_a_video.PARTA_VOICES,
        "stock_video_source": part_a_video.active_video_source(),
        "generated_papers": count,
        "auth_required": bool(os.environ.get("ACCESS_TOKEN", "").strip()),
    }


@app.get("/videos/{filename}")
def get_video_file(filename: str):
    if "/" in filename or ".." in filename or not filename.endswith(".mp4"):
        raise HTTPException(status_code=400, detail="非法视频文件名")
    target = GENERATED_DIR / filename
    if not target.exists():
        raise HTTPException(status_code=404, detail="视频不存在")
    return FileResponse(target, media_type="video/mp4", filename=filename)


@app.get("/papers/index.json")
def list_papers():
    idx_file = GENERATED_DIR / "index.json"
    if not idx_file.exists():
        return JSONResponse([])
    return JSONResponse(json.loads(idx_file.read_text(encoding="utf-8")))


@app.get("/papers/{filename}")
def get_paper_file(filename: str):
    if "/" in filename or ".." in filename or not filename.endswith(".celst.zip"):
        raise HTTPException(status_code=400, detail="非法文件名")
    target = GENERATED_DIR / filename
    if not target.exists():
        raise HTTPException(status_code=404, detail="试卷不存在")
    return FileResponse(target, media_type="application/zip", filename=filename)


@app.post("/api/generate-paper")
async def generate_paper(
    req: GenerateRequest,
    x_access_token: Optional[str] = Header(default=None),
):
    _check_token(x_access_token)
    if not shutil.which("ffmpeg"):
        raise HTTPException(status_code=500, detail="服务器缺少 ffmpeg，请先运行 deploy.sh 安装")

    # Always randomize topic & prefetch Part A clips first so captions match actual visuals
    topic = random.choice(RANDOM_TOPICS)
    difficulty = _normalize_difficulty(req.difficulty)
    paper_id = _sanitize_id(req.paper_id)

    async with GEN_SEMAPHORE:
        tmpdir = tempfile.mkdtemp(prefix="celst-srv-")
        try:
            prefetch_dir = Path(tmpdir) / "prefetch"
            prefetched = await part_a_video.prefetch_random_part_a_clips(prefetch_dir, clip_count=5)

            raw, provider = await _generate_raw_with_failover(topic, paper_id, difficulty, prefetched=prefetched)
            try:
                parsed = apg.extract_json(raw)
                manifest = parsed["manifest"]
                dialogue_lines = parsed["dialogueLines"]
            except Exception as e:
                raise HTTPException(status_code=502, detail=f"大模型返回 JSON 解析失败 ({provider}): {e}")

            # Normalize paths, title, Part C 2min record time & sanitize forbidden brackets
            manifest["id"] = paper_id
            manifest["title"] = f"AI 模拟卷 · {topic}"
            manifest["partA"]["modelAudio"] = "audio/partA.mp3"
            manifest["partB"]["dialogueAudio"] = "audio/partB_dialogue.mp3"
            manifest["partC"]["storyAudio"] = "audio/partC_story.mp3"
            manifest["partC"]["recordSec"] = 120
            for field_obj, key in ((manifest["partA"], "text"), (manifest["partC"], "storyTranscript")):
                txt = str(field_obj.get(key, ""))
                field_obj[key] = re.sub(r"\s+", " ", re.sub(r"[()\[\]]", " ", txt)).strip()

            # Enforce Part A 95~115 words
            part_a_text = manifest["partA"]["text"]
            wc = count_english_words(part_a_text)
            if not (95 <= wc <= 115):
                adjusted = await _adjust_part_a_text_length(part_a_text, prefetched, topic, paper_id, difficulty)
                manifest["partA"]["text"] = adjusted
                sents = part_a_video.split_sentences(adjusted)
                if sents:
                    manifest["partA"]["highlightSentence"] = max(sents, key=len)

            for i, q in enumerate(manifest["partB"].get("threeQuestions", []), 1):
                q["computerReplyAudio"] = f"audio/partB_reply{i}.mp3"
            for i, q in enumerate(manifest["partB"].get("fiveAnswers", []), 1):
                q["questionAudio"] = f"audio/partB_q{i}.mp3"

            errors = apg.check(manifest, dialogue_lines)
            if errors:
                raise HTTPException(status_code=502, detail=f"生成试卷未通过契约校验: {'; '.join(errors)}")

            work_dir = Path(tmpdir) / "work"
            work_dir.mkdir(parents=True, exist_ok=True)
            (work_dir / "manifest.json").write_text(
                json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8"
            )
            (work_dir / "dialogue_lines.json").write_text(
                json.dumps(dialogue_lines, ensure_ascii=False, indent=2), encoding="utf-8"
            )

            proc = await asyncio.to_thread(
                subprocess.run,
                [
                    sys.executable,
                    str(TOOLS_DIR / "tts_packager.py"),
                    "--in",
                    str(work_dir),
                    "--topic",
                    topic,
                    "--papers-dir",
                    str(GENERATED_DIR),
                ],
                capture_output=True,
                text=True,
                timeout=150,
            )
            if proc.returncode != 0:
                raise HTTPException(status_code=500, detail=f"配音打包失败: {proc.stderr or proc.stdout}")

            zip_path = GENERATED_DIR / f"{paper_id}.celst.zip"
            v_errors = validate_pack.validate(str(zip_path))
            if v_errors:
                raise HTTPException(status_code=500, detail=f"题包校验失败: {'; '.join(v_errors)}")

            # Assemble Part A video directly from the prefetched random clips
            video_meta = None
            try:
                vid_out_dir = Path(tmpdir) / "partA_vid"
                video_meta = await part_a_video.build_part_a_video_from_clips(
                    part_a_text=manifest["partA"]["text"],
                    out_dir=vid_out_dir,
                    prefetched=prefetched,
                )
                video_name = f"{paper_id}_partA.mp4"
                stream_video_path = GENERATED_DIR / video_name
                shutil.copy2(video_meta["video_path"], stream_video_path)

                repack_path = Path(tmpdir) / f"{paper_id}.repack.zip"
                with zipfile.ZipFile(zip_path, "r") as zin, zipfile.ZipFile(
                    repack_path, "w", compression=zipfile.ZIP_DEFLATED
                ) as zout:
                    for item in zin.infolist():
                        if item.filename in ("manifest.json", "audio/partA.mp3", "video/partA.mp4"):
                            continue
                        zout.writestr(item, zin.read(item.filename))
                    updated_manifest = json.loads(zin.read("manifest.json").decode("utf-8"))
                    updated_manifest["partA"]["videoAsset"] = "video/partA.mp4"
                    updated_manifest["partA"]["videoUrl"] = f"/videos/{video_name}"
                    updated_manifest["partA"]["subtitles"] = video_meta["subtitles"]
                    updated_manifest["partA"]["recordSec"] = int(round(video_meta["duration_sec"]))
                    updated_manifest["partC"]["recordSec"] = 120
                    zout.writestr(
                        "manifest.json",
                        json.dumps(updated_manifest, ensure_ascii=False, indent=2).encode("utf-8"),
                    )
                    zout.write(video_meta["audio_path"], arcname="audio/partA.mp3")
                    zout.write(video_meta["video_path"], arcname="video/partA.mp4")

                repack_errors = validate_pack.validate(str(repack_path))
                if not repack_errors:
                    shutil.move(str(repack_path), str(zip_path))
            except Exception as exc:
                print(f"[OpenCELST] Part A video generation skipped: {exc}", flush=True)

            data = zip_path.read_bytes()
            resp_headers = {
                "Content-Disposition": f'attachment; filename="{paper_id}.celst.zip"',
                "X-Paper-Id": paper_id,
                "X-LLM-Provider": provider,
                "X-Paper-Difficulty": difficulty,
                "X-PartA-Words": str(count_english_words(manifest["partA"]["text"])),
            }
            if video_meta:
                resp_headers["X-PartA-Voice"] = str(video_meta.get("voice_engine", ""))
                resp_headers["X-PartA-Video-Source"] = str(video_meta.get("video_source", ""))
            return Response(
                content=data,
                media_type="application/zip",
                headers=resp_headers,
            )
        finally:
            shutil.rmtree(tmpdir, ignore_errors=True)
