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


class GenerateRequest(BaseModel):
    topic: str = "高中校园与科技生活"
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


def _build_user_prompt(topic: str, paper_id: str, difficulty: str) -> str:
    label, guidance = DIFFICULTY_GUIDANCE[difficulty]
    return f"主题：{topic}\n难度要求（{label}）：{guidance}\n试卷ID：{paper_id}\n请命制完整模拟卷，只输出 JSON。"


async def _call_gemini(topic: str, paper_id: str, difficulty: str) -> str:
    key = os.environ.get("GEMINI_API_KEY", "").strip()
    model = os.environ.get("GEMINI_MODEL", "gemini-2.5-flash").strip()
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={key}"
    payload = {
        "system_instruction": {"parts": [{"text": apg.SYSTEM_PROMPT}]},
        "contents": [
            {
                "role": "user",
                "parts": [{"text": _build_user_prompt(topic, paper_id, difficulty)}],
            }
        ],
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
) -> str:
    url = base_url.rstrip("/")
    if not url.endswith("/chat/completions"):
        url += "/chat/completions"
    payload = {
        "model": model,
        "messages": [
            {"role": "system", "content": apg.SYSTEM_PROMPT},
            {"role": "user", "content": _build_user_prompt(topic, paper_id, difficulty)},
        ],
        "temperature": 0.7,
    }
    headers = {"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"}
    async with httpx.AsyncClient(timeout=150.0) as client:
        r = await client.post(url, json=payload, headers=headers)
        r.raise_for_status()
        data = r.json()
    return data["choices"][0]["message"]["content"]


async def _generate_raw_with_failover(topic: str, paper_id: str, difficulty: str) -> tuple[str, str]:
    errors = []

    if os.environ.get("GEMINI_API_KEY", "").strip():
        try:
            return await _call_gemini(topic, paper_id, difficulty), "gemini"
        except Exception as e:
            errors.append(f"gemini: {e}")

    llm_base = os.environ.get("LLM_BASE_URL", "").strip()
    llm_key = os.environ.get("LLM_API_KEY", "").strip()
    llm_model = os.environ.get("LLM_MODEL", "deepseek-chat").strip()
    if llm_base and llm_key:
        try:
            return (
                await _call_openai_compat(llm_base, llm_key, llm_model, topic, paper_id, difficulty),
                f"openai:{llm_model}",
            )
        except Exception as e:
            errors.append(f"openai_compat: {e}")

    spark_pw = os.environ.get("SPARK_API_PASSWORD", "").strip()
    if spark_pw:
        try:
            return (
                await _call_openai_compat(
                    "https://spark-api-open.xf-yun.com/v1", spark_pw, "lite", topic, paper_id, difficulty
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

    topic = (req.topic or "").strip() or "高中校园与科技生活"
    difficulty = _normalize_difficulty(req.difficulty)
    paper_id = _sanitize_id(req.paper_id)

    async with GEN_SEMAPHORE:
        raw, provider = await _generate_raw_with_failover(topic, paper_id, difficulty)
        try:
            parsed = apg.extract_json(raw)
            manifest = parsed["manifest"]
            dialogue_lines = parsed["dialogueLines"]
        except Exception as e:
            raise HTTPException(status_code=502, detail=f"大模型返回 JSON 解析失败 ({provider}): {e}")

        # Normalize paths & sanitize forbidden brackets
        manifest["id"] = paper_id
        manifest["partA"]["modelAudio"] = "audio/partA.mp3"
        manifest["partB"]["dialogueAudio"] = "audio/partB_dialogue.mp3"
        manifest["partC"]["storyAudio"] = "audio/partC_story.mp3"
        for field_obj, key in ((manifest["partA"], "text"), (manifest["partC"], "storyTranscript")):
            txt = str(field_obj.get(key, ""))
            field_obj[key] = re.sub(r"\s+", " ", re.sub(r"[()\[\]]", " ", txt)).strip()
        for i, q in enumerate(manifest["partB"].get("threeQuestions", []), 1):
            q["computerReplyAudio"] = f"audio/partB_reply{i}.mp3"
        for i, q in enumerate(manifest["partB"].get("fiveAnswers", []), 1):
            q["questionAudio"] = f"audio/partB_q{i}.mp3"

        errors = apg.check(manifest, dialogue_lines)
        if errors:
            raise HTTPException(status_code=502, detail=f"生成试卷未通过契约校验: {'; '.join(errors)}")

        tmpdir = tempfile.mkdtemp(prefix="celst-srv-")
        try:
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

            # Upgrade Part A with unified Microsoft Neural 58~62s documentary video + synced subtitles
            video_meta = None
            try:
                vid_out_dir = Path(tmpdir) / "partA_vid"
                scene_queries = manifest.get("partA", {}).get("sceneQueries")
                video_meta = await part_a_video.build_part_a_video(
                    part_a_text=manifest["partA"]["text"],
                    out_dir=vid_out_dir,
                    scene_queries=scene_queries if isinstance(scene_queries, list) else None,
                )
                video_name = f"{paper_id}_partA.mp4"
                stream_video_path = GENERATED_DIR / video_name
                shutil.copy2(video_meta["video_path"], stream_video_path)

                # Repackage zip with updated audio/partA.mp3, video/partA.mp4, and subtitles manifest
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
