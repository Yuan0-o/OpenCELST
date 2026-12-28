#!/usr/bin/env python3
"""AI 出卷：当前默认讯飞星火 Spark-X2.6-4B (spark-x2.6-4b) 主链路，保留 Spark Lite (lite) 备选兜底，并为未来多供应商扩展保留通道（LLM_EXTRA_PROVIDERS / LLM_PROVIDERS_JSON / LLM_BASE_URL）。

输出到 --out 目录：
  manifest.json       符合 docs/FRIEND_TASK.md 2.1 Schema 的卷子数据
  dialogue_lines.json Part B 双人对话逐句稿（speaker: "M" | "F"），供 tts_packager 拼接配音

凭证只从环境变量读取，绝不硬编码：
  1. Spark-X2.6-4B HTTP（默认主链路）：SPARK_API_KEY（可选 SPARK_BASE_URL / SPARK_MODEL，默认星辰 MaaS https://maas-api.cn-huabei-1.xf-yun.com/v2，spark-x2.6-4b）
  2. Spark Lite HTTP/WebSocket（备选兜底）：SPARK_API_PASSWORD 或 SPARK_APP_ID/SPARK_API_KEY/SPARK_API_SECRET 或 XF_APP_ID/XF_API_KEY/XF_API_SECRET / XF_KEY_POOL_B64
  3. LLM_EXTRA_PROVIDERS / LLM_PROVIDERS_JSON（可选未来扩展供应商）
  4. LLM_BASE_URL + LLM_API_KEY（可选通用 OpenAI 兼容接口，如 deepseek-chat / glm-4-flash）

用法：
  python tools/ai_paper_generator.py --topic "校园环保" --id celst-ai-001 --out work/celst-ai-001
"""
import argparse
import io
import json
import os
import re
import sys
import urllib.error
import urllib.request

DEFAULT_LLM_MODEL = "deepseek-chat"
DEFAULT_SPARK_BASE_URL = "https://maas-api.cn-huabei-1.xf-yun.com/v2"
DEFAULT_SPARK_MODEL = "spark-x2.6-4b"
DEFAULT_SPARK_MAX_TOKENS = 8192
DEFAULT_SPARK_LITE_BASE_URL = "https://spark-api-open.xf-yun.com/v1"
DEFAULT_SPARK_WS_URL = "wss://spark-api.xf-yun.com/v1.1/chat"
DEFAULT_SPARK_WS_DOMAIN = "lite"
DEFAULT_SPARK_WS_MAX_TOKENS = 4096
LEGACY_SPARK_MAAS_HOST = "maas-api.cn-huabei-1.xf-yun.com"

_EXTRA_SECRET_PATTERNS = (
    re.compile(r"\bak-[0-9A-Za-z\-_]{8,}"),
    re.compile(r"\bsk-[0-9A-Za-z\-_]{8,}"),
)

_MODEL_API_OFF_PATTERNS = (
    "model_api_off",
    "switched-off",
    "turned off right now",
)

_MODEL_UNAVAILABLE_PATTERNS = (
    "payment_required",
    "insufficient_balance",
    "model_off",
    "model_not_found",
    "model not found",
    "does not exist",
    "no such model",
    "model_region_restricted",
)

_QUOTA_PATTERNS = (
    "resource_exhausted",
    "quota",
    "rate limit",
    "rate_limit",
    "ratelimit",
    "too many requests",
    "exceeded your current quota",
    "limit exceeded",
    "insufficient_quota",
)

SYSTEM_PROMPT = """你是一名资深广东省高考英语听说考试（CELST）命题专家。请严格参照 2016–2025 年 40 套广东高考真题的实测规律，按给定主题命制一套全真模拟卷，只输出一个合法 JSON 对象，不要输出任何解释文字或 Markdown 代码块标记。

JSON 结构（字段名必须完全一致）：
{
  "manifest": {
    "id": "<试卷ID>",
    "title": "AI 模拟卷 · <主题>",
    "description": "由 OpenCELST AI 出卷流水线生成（对标 2016–2025 广东高考真题规律）",
    "partA": {
      "title": "Part A Reading Aloud（模仿朗读）",
      "fullScore": 20,
      "modelAudio": "media/partA/audio.mp3",
      "text": "95~110 词（中位数 101 词，6~8 句）科普/自然/人文纪录片旁白短文，禁止出现括号或方括号",
      "highlightSentence": "从 text 中原样截取的一句代表性长句",
      "speakerHint": "British English · 约 135 词/分钟",
      "prepareSec": 60,
      "recordSec": 58
    },
    "partB": {
      "title": "Part B Role Play（角色扮演）",
      "fullScore": 16,
      "scenarioZh": "角色：你是Mary。\n任务：(1) 与朋友Tom谈论<具体话题>的话题；\n(2) 根据谈话内容回答另一朋友的提问。",
      "vocabHints": ["word（中文）", "word（中文）"],
      "dialogueAudio": "media/partB/dialogue.mp3",
      "dialoguePlayCount": 1,
      "dialogueTranscript": "双人对话英文全文（85~115 词，6~8 轮），每句一行，句首标 W: 或 M:",
      "threeQuestions": [
        {
          "promptZh": "10~18字中文提问提示",
          "prepareSec": 20,
          "recordSec": 10,
          "keyPoints": ["关键词"],
          "references": ["参考英文问句1", "参考英文问句2"],
          "computerReplyAudio": "media/partB/reply1.mp3",
          "computerReplyTranscript": "45~70 词（4~5 句）自然口语回答，埋设时间/地点/数字/原因等可考细节"
        }
      ],
      "fiveAnswers": [
        {
          "questionAudio": "media/partB/question1.mp3",
          "questionEn": "具体事实细节英文提问（What/How/When/Why/Where/Who）",
          "prepareSec": 10,
          "recordSec": 10,
          "keyPoints": ["答案踩分点"],
          "references": ["简短答", "完整句参考答案"]
        }
      ]
    },
    "partC": {
      "title": "Part C Retelling（故事复述）",
      "fullScore": 24,
      "storyHintZh": "梗概：1 句精炼中文（25~45 字）概括主角、核心冲突与结局。",
      "keywords": [{"en": "word", "zh": "中文"}],
      "storyAudio": "media/partC/story.mp3",
      "storyTranscript": "185~210 词（中位数 198 词，约 90~100 秒）第三人称过去时英文记叙文独白，禁止出现括号或方括号",
      "playCount": 2,
      "prepareSec": 60,
      "recordSec": 120,
      "keyPoints": ["按时间顺序排列的 9 条简洁英文核心踩分点"],
      "sampleAnswer": "130~165 词的第三人称转述范文"
    }
  },
  "dialogueLines": [{"speaker": "F", "text": "英文台词"}, {"speaker": "M", "text": "英文台词"}]
}

基于 40 套真题的硬性命题规范：
1. 【Part A 模仿朗读】：词数严格 95~110 词（理想 98~106 词），6~8 句；体裁为纪录片科普/自然/人文旁白，遵循“画面/现象引入 → 原理/历史/细节展开 → 简洁升华收尾”结构；禁止出现 ( ) [ ]。
2. 【Part B 角色扮演】：
   - 角色固定 Mary（提问方/女声）与 Tom（受访方/男声），话题必须具体鲜活（如“拍摄鱼尾照片”“舞狮”“维修咖啡馆”“老年时装模特”“古扇展览”等，避免空泛口号）。
   - 情景对话严格 85~115 词（中位数 98 词，6~8 轮自然交流，绝不冗长），dialogueLines 逐句拆分且与 dialogueTranscript 内容一致。
   - threeQuestions 正好 3 题，computerReplyAudio 依次为 media/partB/reply1.mp3 ~ reply3.mp3；每题中文提示 10~18 字；疑问句句型以 What/How/Why（约 70%）搭配 Do/Did/Is/Are（约 30%）；**第 2、3 问必须自然承接上一问电脑回答中的具体线索（链式追问）**；每题电脑回答严格 **45~70 词（4~5 句）**，信息密度高。
   - fiveAnswers 正好 5 题，questionAudio 依次为 media/partB/question1.mp3 ~ question5.mp3；全部为具体事实细节题（What/How/When/Why/Where/Who），**严格按信息出现顺序分配：第 1~2 题考初始情景对话，第 3~5 题分别考三问第 1/2/3 题的电脑回答**；每题提供 2 条参考答案（简短答 + 完整句）。
3. 【Part C 故事复述】：
   - 主角使用 Tom / Mary（符合广东高考传统）；第三人称过去时；词数严格 **185~210 词（中位数 198 词，约 90~100 秒）**；具备清晰“背景起因 → 意外转折 → 行动选择 → 温暖/反转结局”四段叙事弧线；禁止出现 ( ) [ ]。
   - storyHintZh 为 1 句精炼中文（25~45 字）；keywords 正好 5 个按事件时间顺序排列的中英对照；keyPoints 为 8~10 条（标准 9 条）按时间顺序排列的英文要点；sampleAnswer 130~165 词。
4. 词汇难度严格贴合广东高考 3500 词考纲，全卷人名、数字、时态前后完全一致。
"""


def is_quota_error(status_code, message):
    if status_code == 429:
        return True
    lower = (message or "").lower()
    return any(pat in lower for pat in _QUOTA_PATTERNS)


def is_model_api_off_error(status_code, message, headers=None):
    del status_code
    if headers:
        for k, v in headers.items():
            if str(k).lower().endswith("-model-api") and "switched-off" in str(v or "").lower():
                return True
    lower = (message or "").lower()
    return any(pat in lower for pat in _MODEL_API_OFF_PATTERNS)


def is_model_unavailable_error(status_code, message):
    if status_code in (402, 404):
        return True
    lower = (message or "").lower()
    return any(pat in lower for pat in _MODEL_UNAVAILABLE_PATTERNS)


def _get_rust_text():
    try:
        _root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        if _root not in sys.path:
            sys.path.insert(0, _root)
        from server import rust_accel as _ra
    except Exception:
        return None
    if getattr(_ra, "HAS_RUST_NATIVE", False):
        return _ra.RUST
    return None


def sanitize_error(text, secrets=()):
    rs = _get_rust_text()
    if rs is not None and hasattr(rs, "sanitize_error_text"):
        return str(rs.sanitize_error_text(str(text or ""), [str(s) for s in secrets if s], 300, True))
    out = str(text or "")
    for secret in secrets:
        if secret:
            out = out.replace(secret, "***")
    for pattern in _EXTRA_SECRET_PATTERNS:
        out = pattern.sub("***", out)
    out = re.sub(r"(?i)bearer\s+[^\s\"',;]+", "Bearer ***", out)
    out = re.sub(
        r"([?&](?:key|api_key|token|access_token)=)[^&\s\"']+",
        r"\1***",
        out,
        flags=re.IGNORECASE,
    )
    out = re.sub(r"\s+", " ", out).strip()
    if len(out) > 300:
        out = out[:297] + "..."
    return out


def strip_thinking_tags(text):
    rs = _get_rust_text()
    if rs is not None and hasattr(rs, "strip_thinking_tags"):
        return str(rs.strip_thinking_tags(str(text or "")))
    cleaned = re.sub(r"<think>[\s\S]*?</think>", "", str(text or ""), flags=re.IGNORECASE)
    cleaned = re.sub(r"<think>[\s\S]*?(?=\{|$)", "", cleaned, flags=re.IGNORECASE)
    return cleaned


def normalize_bearer_token(raw):
    token = str(raw or "").strip()
    if token.lower().startswith("bearer "):
        token = token[7:].strip()
    return token


def _post_json_sync(url, payload, token):
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {token}",
        },
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=300) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _extract_choice_diag(data):
    choices = data.get("choices") or []
    choice0 = choices[0] if choices else {}
    msg = (choice0 or {}).get("message") or {}
    raw_content = str(msg.get("content") or "")
    reasoning = str(msg.get("reasoning_content") or msg.get("reasoning") or "")
    cleaned = strip_thinking_tags(raw_content).strip()
    return choice0, raw_content, reasoning, cleaned


def call_llm(base_url, api_key, model, topic, paper_id, max_tokens=None):
    user_prompt = f"主题：{topic}\n试卷ID：{paper_id}\n请命制这套模拟卷，只输出 JSON。"
    url = base_url.rstrip("/")
    if not url.endswith("/chat/completions"):
        url += "/chat/completions"
    payload = {
        "model": model,
        "messages": [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": user_prompt},
        ],
        "temperature": 0.7,
        "stream": False,
        "response_format": {"type": "json_object"},
    }
    if max_tokens is not None:
        payload["max_tokens"] = max_tokens
    is_spark_thinking = "spark-x2" in model.lower()
    spark_thinking_on = os.environ.get("SPARK_ENABLE_THINKING", "").strip().lower() in ("1", "true", "yes", "on")
    disable_thinking = is_spark_thinking and not spark_thinking_on
    if disable_thinking:
        payload["enable_thinking"] = False
    token = normalize_bearer_token(api_key)
    try:
        data = _post_json_sync(url, payload, token)
    except urllib.error.HTTPError as e:
        raw_body = b""
        try:
            raw_body = e.read()
        except Exception:
            pass
        lower_body = raw_body.decode("utf-8", errors="replace").lower()
        if (
            e.code in (400, 404)
            and model != model.lower()
            and ("10404" in lower_body or "no category route" in lower_body or "model" in lower_body)
        ):
            payload = dict(payload)
            payload["model"] = model.lower()
            data = _post_json_sync(url, payload, token)
        elif (
            e.code in (400, 422)
            and ("enable_thinking" in payload or "response_format" in payload)
            and not is_model_api_off_error(e.code, lower_body)
            and not is_model_unavailable_error(e.code, lower_body)
        ):
            data = None
            last_err = e
            for drop_key in ("enable_thinking", "response_format"):
                if drop_key not in payload:
                    continue
                payload = {k: v for k, v in payload.items() if k != drop_key}
                try:
                    data = _post_json_sync(url, payload, token)
                    break
                except urllib.error.HTTPError as e2:
                    last_err = e2
                    if e2.code not in (400, 422):
                        raise
            if data is None:
                raise last_err
        else:
            raise urllib.error.HTTPError(
                e.url or url,
                e.code,
                e.msg,
                e.hdrs,
                io.BytesIO(raw_body),
            ) from e

    choice0, raw_content, reasoning_text, cleaned = _extract_choice_diag(data)
    if not cleaned and disable_thinking and (reasoning_text or "<think>" in raw_content.lower()):
        base_payload = {k: v for k, v in payload.items() if k != "enable_thinking"}
        alt_payload = {
            **base_payload,
            "thinking": {"type": "disabled"},
            "chat_template_kwargs": {"enable_thinking": False},
        }
        try:
            data = _post_json_sync(url, alt_payload, token)
            choice0, raw_content, reasoning_text, cleaned = _extract_choice_diag(data)
        except urllib.error.HTTPError as e:
            if e.code not in (400, 422):
                raise
            for variant in (
                {"chat_template_kwargs": {"enable_thinking": False}},
                {"thinking": {"type": "disabled"}},
            ):
                try:
                    data = _post_json_sync(url, {**base_payload, **variant}, token)
                    choice0, raw_content, reasoning_text, cleaned = _extract_choice_diag(data)
                    break
                except urllib.error.HTTPError as e2:
                    if e2.code not in (400, 422):
                        raise
    if not cleaned and disable_thinking and choice0.get("finish_reason") == "length" and (max_tokens or 0) < 16384:
        base_payload = {k: v for k, v in payload.items() if k != "enable_thinking"}
        long_payload = {**base_payload, "max_tokens": 16384, "reasoning_effort": "low"}
        try:
            data = _post_json_sync(url, long_payload, token)
            choice0, raw_content, reasoning_text, cleaned = _extract_choice_diag(data)
        except urllib.error.HTTPError as e:
            if e.code in (400, 422):
                try:
                    data = _post_json_sync(url, {**base_payload, "max_tokens": 16384}, token)
                    choice0, raw_content, reasoning_text, cleaned = _extract_choice_diag(data)
                except urllib.error.HTTPError:
                    pass
    if not cleaned:
        finish_reason = choice0.get("finish_reason")
        comp_tokens = (data.get("usage") or {}).get("completion_tokens")
        raise ValueError(
            f"empty message content (finish_reason={finish_reason}, raw_len={len(raw_content)}, "
            f"reasoning_len={len(reasoning_text)}, completion_tokens={comp_tokens})"
        )
    return raw_content


def _parse_csv_list(raw_value):
    if isinstance(raw_value, (list, tuple)):
        items = [str(x or "").strip() for x in raw_value]
    else:
        raw = str(raw_value or "").strip()
        items = [piece.strip() for piece in re.split(r"[\s,;]+", raw)] if raw else []
    deduped = []
    seen = set()
    for item in items:
        if item and item not in seen:
            seen.add(item)
            deduped.append(item)
    return deduped


def _normalize_provider_id(raw_id):
    return re.sub(r"[^a-z0-9_-]", "", str(raw_id or "").strip().lower())


def _parse_max_tokens(raw_value, default=None):
    cleaned = str(raw_value or "").strip()
    if not cleaned:
        return default
    try:
        val = int(cleaned)
    except ValueError:
        return default
    return None if val <= 0 else val


def resolve_indexed_keys(prefix, env=None, aliases=(), strip_bearer=False):
    source = os.environ if env is None else env
    candidates = []

    def _clean(val):
        text = str(val or "").strip()
        return normalize_bearer_token(text) if strip_bearer else text

    primary = _clean(source.get(f"{prefix}_API_KEY", ""))
    if primary:
        candidates.append(primary)
    for alias in aliases:
        val = _clean(source.get(alias, ""))
        if val:
            candidates.append(val)

    indexed_re = re.compile(rf"^{re.escape(prefix)}_API_KEY_(\d+)$")
    indexed = []
    for k, v in source.items():
        m = indexed_re.match(str(k))
        if m:
            val = _clean(v)
            if val:
                indexed.append((int(m.group(1)), val))
    indexed.sort(key=lambda item: item[0])
    candidates.extend(val for _, val in indexed)

    multi_raw = str(source.get(f"{prefix}_API_KEYS", "") or "").strip()
    if multi_raw:
        for piece in re.split(r"[\s,;]+", multi_raw):
            token = _clean(piece)
            if token:
                candidates.append(token)

    deduped = []
    seen = set()
    for key in candidates:
        if key not in seen:
            seen.add(key)
            deduped.append(key)
    return deduped


def _rank_models_sync(items):
    keywords = (
        "spark",
        "claude-",
        "gpt-",
        "deepseek",
        "qwen",
        "kimi",
        "minimax",
        "glm",
    )

    def _is_free(item):
        mid = str(item.get("id") or "").lower()
        if ":free" in mid:
            return True
        pricing = item.get("pricing")
        if not isinstance(pricing, dict):
            return False
        if pricing.get("prompt") is None and pricing.get("completion") is None:
            return False
        try:
            return float(pricing.get("prompt") or 0) == 0.0 and float(pricing.get("completion") or 0) == 0.0
        except (TypeError, ValueError):
            return False

    def _score(item):
        mid = str(item.get("id") or "").strip()
        lower = mid.lower()
        free_tier = 0 if _is_free(item) else 1
        rank_idx = len(keywords)
        for idx, kw in enumerate(keywords):
            if kw in lower:
                rank_idx = idx
                break
        return (free_tier, rank_idx, mid)

    valid = []
    seen = set()
    for item in items:
        if not isinstance(item, dict):
            continue
        mid = str(item.get("id") or "").strip()
        if mid and mid not in seen:
            seen.add(mid)
            valid.append(item)
    valid.sort(key=_score)
    return [str(item.get("id") or "").strip() for item in valid]


def discover_openai_models_sync(base_url, api_key="", timeout=15):
    url = str(base_url or "").strip().rstrip("/")
    if url.endswith("/chat/completions"):
        url = url[: -len("/chat/completions")].rstrip("/")
    if not url.endswith("/models"):
        url += "/models"
    headers = {"Accept": "application/json"}
    token = normalize_bearer_token(api_key)
    if token:
        headers["Authorization"] = f"Bearer {token}"
    req = urllib.request.Request(url, headers=headers, method="GET")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            resp_headers = {k.lower(): v for k, v in (resp.headers.items() if resp.headers else [])}
            raw_text = resp.read().decode("utf-8", errors="replace")
            if is_model_api_off_error(resp.status, raw_text, resp_headers):
                return {"ok": False, "switched_off": True, "models": [], "error": "model_api_off"}
            data = json.loads(raw_text)
    except urllib.error.HTTPError as e:
        raw_text = ""
        try:
            raw_text = e.read().decode("utf-8", errors="replace")
        except Exception:
            pass
        resp_headers = {k.lower(): v for k, v in (e.hdrs.items() if e.hdrs else [])}
        if is_model_api_off_error(e.code, raw_text, resp_headers):
            return {"ok": False, "switched_off": True, "models": [], "error": "model_api_off"}
        return {"ok": False, "switched_off": False, "models": [], "error": f"HTTP {e.code} {raw_text}".strip()}
    except Exception as e:
        return {"ok": False, "switched_off": False, "models": [], "error": str(e)}

    items = data.get("data") if isinstance(data, dict) else (data if isinstance(data, list) else [])
    if not isinstance(items, list):
        items = []
    ranked = _rank_models_sync(items)
    return {"ok": bool(ranked), "switched_off": False, "models": ranked, "error": "" if ranked else "empty /models list"}


def _build_cli_openai_group(pid, prefix, source, default_base_url="", default_model="auto",
                            default_max_tokens=None, key_aliases=(), auto_discover_default=False,
                            require_explicit_base=False):
    base_url = str(source.get(f"{prefix}_BASE_URL", "") or "").strip() or default_base_url
    if (require_explicit_base or not base_url) and not base_url:
        return []
    keys = resolve_indexed_keys(prefix, source, aliases=key_aliases, strip_bearer=True)
    if not keys:
        return []
    candidate_models = _parse_csv_list(source.get(f"{prefix}_MODELS", ""))
    model = str(source.get(f"{prefix}_MODEL", "") or "").strip() or (
        candidate_models[0] if candidate_models else default_model
    )
    max_tokens = _parse_max_tokens(source.get(f"{prefix}_MAX_TOKENS", ""), default=default_max_tokens)
    auto_discover = auto_discover_default or model.lower() == "auto"
    single = len(keys) == 1
    out = []
    for idx, key in enumerate(keys, 1):
        base_name = f"{pid}:{model}"
        out.append({
            "kind": pid if pid == "spark" else "openai_compat",
            "provider_id": pid,
            "name": base_name if single else f"{pid}#{idx}:{model}",
            "model": model,
            "candidate_models": candidate_models,
            "auto_discover_models": auto_discover,
            "api_key": key,
            "base_url": base_url,
            "max_tokens": max_tokens,
        })
    return out


def _build_spark_ws_signed_url(ws_url, api_key, api_secret):
    import base64
    import datetime
    import email.utils
    import hashlib
    import hmac
    from urllib.parse import urlencode, urlparse

    parsed = urlparse(ws_url)
    host = parsed.netloc or "spark-api.xf-yun.com"
    path = parsed.path or "/v1.1/chat"
    date_str = email.utils.format_datetime(datetime.datetime.now(datetime.timezone.utc), usegmt=True)
    signature_origin = f"host: {host}\ndate: {date_str}\nGET {path} HTTP/1.1"
    digest = hmac.new(api_secret.encode("utf-8"), signature_origin.encode("utf-8"), hashlib.sha256).digest()
    signature = base64.b64encode(digest).decode("ascii")
    auth_origin = (
        f'api_key="{api_key}", algorithm="hmac-sha256", '
        f'headers="host date request-line", signature="{signature}"'
    )
    auth_b64 = base64.b64encode(auth_origin.encode("utf-8")).decode("ascii")
    query = urlencode({"authorization": auth_b64, "date": date_str, "host": host})
    return f"wss://{host}{path}?{query}"


_XF_HEX32_LOWER_RE = re.compile(r"^[0-9a-f]{32}$")
_XF_B64_32_RE = re.compile(r"^[A-Za-z0-9+/=]{32}$")


def _normalize_cli_xf_key_pair(api_key, api_secret):
    k = str(api_key or "").strip()
    s = str(api_secret or "").strip()
    if (
        len(k) == 32
        and len(s) == 32
        and _XF_HEX32_LOWER_RE.fullmatch(s)
        and not _XF_HEX32_LOWER_RE.fullmatch(k)
        and _XF_B64_32_RE.fullmatch(k)
    ):
        return s, k
    return k, s


def _is_cli_ws_http_401(exc):
    resp = getattr(exc, "response", None)
    if getattr(resp, "status_code", None) == 401:
        return True
    if getattr(exc, "status_code", None) == 401:
        return True
    msg = str(exc)
    return "HTTP 401" in msg or "status code 401" in msg.lower()


def _format_cli_ws_error_detail(exc, secrets=()):
    base = str(exc).strip() or type(exc).__name__
    resp = getattr(exc, "response", None)
    body = getattr(resp, "body", None)
    if body:
        body_text = body.decode("utf-8", "replace") if isinstance(body, (bytes, bytearray)) else str(body)
        body_text = re.sub(r"\s+", " ", body_text).strip()
        if body_text:
            base = f"{base} ({body_text[:200]})"
    for sec in secrets:
        if sec:
            base = base.replace(sec, "***")
    return base


def call_spark_ws_sync(ws_url, app_id, api_key, api_secret, domain, topic, paper_id, max_tokens=DEFAULT_SPARK_WS_MAX_TOKENS, timeout=180):
    """Call Spark Lite v1.1 native WebSocket API synchronously (merges system+user into user role)."""
    import asyncio
    import websockets

    user_prompt = f"主题：{topic}\n试卷ID：{paper_id}\n请命制这套模拟卷，只输出 JSON。"
    combined_prompt = f"{SYSTEM_PROMPT.strip()}\n\n{user_prompt}"
    eff_domain = (domain or DEFAULT_SPARK_WS_DOMAIN).strip() or DEFAULT_SPARK_WS_DOMAIN
    if eff_domain.lower().startswith("spark-x2"):
        eff_domain = DEFAULT_SPARK_WS_DOMAIN
    eff_ws_url = ws_url or DEFAULT_SPARK_WS_URL
    eff_max_tokens = min(max(1, int(max_tokens or DEFAULT_SPARK_WS_MAX_TOKENS)), DEFAULT_SPARK_WS_MAX_TOKENS)
    secrets = tuple(s for s in (api_key, api_secret, app_id) if s)
    active_key, active_secret = _normalize_cli_xf_key_pair(api_key, api_secret)

    async def _run(cur_domain, cur_max_tokens, cur_key, cur_secret):
        signed_url = _build_spark_ws_signed_url(eff_ws_url, cur_key, cur_secret)
        req_payload = {
            "header": {"app_id": app_id, "uid": "opencelst"},
            "parameter": {
                "chat": {
                    "domain": cur_domain,
                    "temperature": 0.7,
                    "max_tokens": cur_max_tokens,
                },
            },
            "payload": {
                "message": {
                    "text": [{"role": "user", "content": combined_prompt}],
                },
            },
        }
        chunks = []
        async with websockets.connect(signed_url, open_timeout=10, close_timeout=5, max_size=4 * 1024 * 1024) as ws:
            await ws.send(json.dumps(req_payload, ensure_ascii=False))
            async for message in ws:
                frame = json.loads(message)
                header = frame.get("header") or {}
                code = int(header.get("code") or 0)
                if code != 0:
                    raise RuntimeError(f"Spark WS ({code}): {header.get('message') or 'error'}")
                choices = (frame.get("payload") or {}).get("choices") or {}
                for item in choices.get("text") or []:
                    piece = str((item or {}).get("content") or "")
                    if piece:
                        chunks.append(piece)
                if int(header.get("status") or 0) == 2 or int(choices.get("status") or 0) == 2:
                    break
        return strip_thinking_tags("".join(chunks)).strip()

    async def _run_with_key_fallback(cur_domain, cur_max_tokens):
        nonlocal active_key, active_secret
        try:
            return await asyncio.wait_for(_run(cur_domain, cur_max_tokens, active_key, active_secret), timeout=timeout)
        except RuntimeError:
            raise
        except Exception as exc:
            if _is_cli_ws_http_401(exc) and active_key != active_secret:
                swapped_key, swapped_secret = active_secret, active_key
                try:
                    out = await asyncio.wait_for(_run(cur_domain, cur_max_tokens, swapped_key, swapped_secret), timeout=timeout)
                    active_key, active_secret = swapped_key, swapped_secret
                    return out
                except Exception as exc2:
                    d1 = _format_cli_ws_error_detail(exc, secrets)
                    d2 = _format_cli_ws_error_detail(exc2, secrets)
                    raise RuntimeError(f"Spark WS HTTP 401: {d1} (swapped key/secret retry: {d2})") from exc2
            raise

    async def _run_with_token_fallback(cur_domain):
        try:
            return await _run_with_key_fallback(cur_domain, eff_max_tokens)
        except RuntimeError as exc:
            if eff_max_tokens > 2048 and ("(10003)" in str(exc) or "(10005)" in str(exc)):
                return await _run_with_key_fallback(cur_domain, 2048)
            raise

    async def _with_retry():
        try:
            return await _run_with_token_fallback(eff_domain)
        except RuntimeError as exc:
            if (
                "(11200)" in str(exc)
                and eff_domain.lower() == "lite"
                and "/v1.1/chat" in eff_ws_url.lower()
            ):
                try:
                    return await _run_with_token_fallback("general")
                except RuntimeError as exc2:
                    raise RuntimeError(f"{exc} (fallback domain=general: {exc2})") from exc2
            raise

    out = asyncio.run(_with_retry())
    if not out:
        raise ValueError("Spark WS empty message content")
    return out


def _resolve_cli_xf_ws_entries(source):
    import base64

    entries = []
    xf_app_ids = []
    for k in ("XF_APP_ID", "XF_APPID"):
        v = str(source.get(k, "") or "").strip()
        if v and v not in xf_app_ids:
            xf_app_ids.append(v)
    raw_api_key = str(source.get("XF_API_KEY") or source.get("XF_APIKEY") or "").strip()
    raw_api_secret = str(source.get("XF_API_SECRET") or source.get("XF_APISECRET") or "").strip()
    api_key, api_secret = _normalize_cli_xf_key_pair(raw_api_key, raw_api_secret)
    if xf_app_ids and api_key and api_secret:
        for aid in xf_app_ids:
            entries.append((aid, api_key, api_secret))

    raw_b64 = re.sub(r"\s+", "", str(source.get("XF_KEY_POOL_B64", "") or ""))
    if raw_b64:
        try:
            parsed = json.loads(base64.b64decode(raw_b64).decode("utf-8"))
            items = parsed if isinstance(parsed, list) else ([parsed] if isinstance(parsed, dict) else [])
            for item in items:
                if not isinstance(item, dict):
                    continue
                aid = str(item.get("appId") or item.get("appid") or item.get("app_id") or "").strip()
                raw_k = str(item.get("apiKey") or item.get("apikey") or item.get("api_key") or "").strip()
                raw_s = str(item.get("apiSecret") or item.get("apisecret") or item.get("api_secret") or "").strip()
                akey, asec = _normalize_cli_xf_key_pair(raw_k, raw_s)
                if aid and akey and asec:
                    entries.append((aid, akey, asec))
        except Exception:
            pass

    raw_spark_key = str(source.get("SPARK_API_KEY") or source.get("SPARK_APIKEY") or "").strip()
    raw_spark_sec = str(source.get("SPARK_API_SECRET") or source.get("SPARK_APISECRET") or "").strip()
    spark_key, spark_sec = _normalize_cli_xf_key_pair(raw_spark_key, raw_spark_sec)
    spark_app_ids = []
    for k in ("SPARK_APP_ID", "SPARK_APPID"):
        v = str(source.get(k, "") or "").strip()
        if v and v not in spark_app_ids:
            spark_app_ids.append(v)
    if spark_key and spark_sec:
        eff_apps = list(spark_app_ids) or list(xf_app_ids) or ([entries[0][0]] if entries else [])
        for eff_app in reversed(eff_apps):
            if eff_app:
                entries.insert(0, (eff_app, spark_key, spark_sec))

    deduped = []
    seen = set()
    for ident in entries:
        if ident not in seen:
            seen.add(ident)
            deduped.append(ident)
    return deduped


def resolve_cli_providers(env=None):
    source = os.environ if env is None else env
    groups = {}
    extra_order = []

    protocol = str(source.get("SPARK_PROTOCOL", "") or "").strip().lower()
    raw_model = str(source.get("SPARK_MODEL", "") or "").strip()
    raw_base_url = str(source.get("SPARK_BASE_URL", "") or "").strip()
    ws_url = str(source.get("SPARK_WS_URL", "") or "").strip() or DEFAULT_SPARK_WS_URL
    ws_domain_env = str(source.get("SPARK_WS_DOMAIN", "") or "").strip()
    if ws_domain_env:
        ws_domain = ws_domain_env
    elif raw_model and not raw_model.lower().startswith("spark-x2"):
        ws_domain = raw_model
    else:
        ws_domain = DEFAULT_SPARK_WS_DOMAIN
    ws_max_tokens = min(max(1, _parse_max_tokens(source.get("SPARK_MAX_TOKENS", ""), default=DEFAULT_SPARK_WS_MAX_TOKENS) or DEFAULT_SPARK_WS_MAX_TOKENS), DEFAULT_SPARK_WS_MAX_TOKENS)

    ws_entries = _resolve_cli_xf_ws_entries(source)
    ws_group = [
        {
            "kind": "spark_ws",
            "provider_id": "spark",
            "name": f"spark:{ws_domain}",
            "model": ws_domain,
            "candidate_models": [ws_domain],
            "auto_discover_models": False,
            "app_id": aid,
            "api_key": akey,
            "api_secret": asec,
            "base_url": ws_url,
            "max_tokens": ws_max_tokens,
        }
        for aid, akey, asec in ws_entries
    ]

    # HTTP group: Spark-X2.6-4B (Xingchen MaaS) primary + Spark Lite HTTP password fallback
    http_source = dict(source)
    if str(source.get("SPARK_API_SECRET", "") or "").strip():
        http_source["SPARK_API_KEY"] = ""
    spark_pwd = normalize_bearer_token(str(source.get("SPARK_API_PASSWORD", "") or ""))
    http_keys = resolve_indexed_keys("SPARK", http_source, aliases=("SPARK_API_PASSWORD",), strip_bearer=True)
    for xf_k_name in ("XF_API_KEY", "XF_APIKEY", "XF_API_SECRET", "XF_APISECRET"):
        xf_v = normalize_bearer_token(str(source.get(xf_k_name, "") or ""))
        if ":" in xf_v and xf_v not in http_keys:
            http_keys.append(xf_v)
    http_group = []
    if http_keys:
        cand_models = _parse_csv_list(source.get("SPARK_MODELS", ""))
        raw_max = _parse_max_tokens(source.get("SPARK_MAX_TOKENS", ""), default=DEFAULT_SPARK_MAX_TOKENS)
        for k in http_keys:
            is_spark_lite_pwd = (
                (bool(spark_pwd) and k == spark_pwd and not k.lower().startswith("ak-"))
                or (":" in k and not k.lower().startswith("ak-"))
            )
            if is_spark_lite_pwd:
                if raw_base_url and LEGACY_SPARK_MAAS_HOST not in raw_base_url.lower():
                    eff_base = raw_base_url
                else:
                    eff_base = DEFAULT_SPARK_LITE_BASE_URL
                if raw_model and not raw_model.lower().startswith("spark-x2"):
                    eff_model = raw_model
                else:
                    eff_model = DEFAULT_SPARK_WS_DOMAIN
                eff_max = raw_max
                if eff_model.lower() == "lite" and (eff_max is None or eff_max > DEFAULT_SPARK_WS_MAX_TOKENS):
                    eff_max = DEFAULT_SPARK_WS_MAX_TOKENS
            else:
                eff_base = raw_base_url or DEFAULT_SPARK_BASE_URL
                eff_model = raw_model or (cand_models[0] if cand_models else DEFAULT_SPARK_MODEL)
                if eff_model.lower().startswith("spark-x2") and "spark-api-open.xf-yun.com" in eff_base.lower():
                    eff_model = DEFAULT_SPARK_WS_DOMAIN
                eff_max = raw_max
                if eff_model.lower() == "lite" and (eff_max is None or eff_max > DEFAULT_SPARK_WS_MAX_TOKENS):
                    eff_max = DEFAULT_SPARK_WS_MAX_TOKENS
            http_group.append({
                "kind": "spark",
                "provider_id": "spark",
                "name": f"spark:{eff_model}",
                "model": eff_model,
                "candidate_models": cand_models,
                "auto_discover_models": eff_model.lower() == "auto",
                "api_key": k,
                "base_url": eff_base,
                "max_tokens": eff_max,
            })

    if protocol == "ws":
        spark_group = ws_group
    elif protocol == "http":
        spark_group = http_group
    else:
        spark_group = http_group + ws_group

    if len(spark_group) > 1:
        spark_group = [
            {**entry, "name": f"spark#{idx}:{entry['model']}"}
            for idx, entry in enumerate(spark_group, 1)
        ]
    if spark_group:
        groups["spark"] = spark_group

    for raw_pid in _parse_csv_list(source.get("LLM_EXTRA_PROVIDERS", "")):
        pid = _normalize_provider_id(raw_pid)
        if not pid or pid in ("spark", "openai") or pid in groups:
            continue
        prefix = re.sub(r"[^A-Z0-9]", "_", pid.upper()).strip("_")
        grp = _build_cli_openai_group(pid, prefix, source, default_model="auto", require_explicit_base=True)
        if grp:
            groups[pid] = grp
            extra_order.append(pid)

    raw_json = str(source.get("LLM_PROVIDERS_JSON", "") or "").strip()
    if raw_json:
        try:
            items = json.loads(raw_json)
        except Exception:
            items = []
        if isinstance(items, list):
            for entry in items:
                if not isinstance(entry, dict):
                    continue
                pid = _normalize_provider_id(entry.get("id") or "")
                base_url = str(entry.get("base_url") or "").strip()
                if not pid or not base_url:
                    continue
                keys = []
                if entry.get("api_key"):
                    keys.append(normalize_bearer_token(entry["api_key"]))
                if entry.get("api_key_env") and source.get(str(entry["api_key_env"])):
                    keys.append(normalize_bearer_token(source[str(entry["api_key_env"])]))
                if isinstance(entry.get("api_keys"), list):
                    for k in entry["api_keys"]:
                        if k:
                            keys.append(normalize_bearer_token(k))
                keys = _parse_csv_list(keys)
                if not keys:
                    continue
                cand = _parse_csv_list(entry.get("models") or ())
                model = str(entry.get("model") or "").strip() or (cand[0] if cand else "auto")
                max_tokens = _parse_max_tokens(entry.get("max_tokens"))
                single = len(keys) == 1
                groups[pid] = [
                    {
                        "kind": "openai_compat",
                        "provider_id": pid,
                        "name": f"{pid}:{model}" if single else f"{pid}#{idx}:{model}",
                        "model": model,
                        "candidate_models": cand,
                        "auto_discover_models": bool(entry.get("auto_discover_models")) or model.lower() == "auto",
                        "api_key": k,
                        "base_url": base_url,
                        "max_tokens": max_tokens,
                    }
                    for idx, k in enumerate(keys, 1)
                ]
                if pid not in ("spark", "openai") and pid not in extra_order:
                    extra_order.append(pid)

    openai_group = _build_cli_openai_group(
        "openai", "LLM", source,
        default_model=DEFAULT_LLM_MODEL,
        require_explicit_base=True,
    )
    if openai_group and "openai" not in groups:
        groups["openai"] = openai_group

    default_order = ["spark", *extra_order, "openai"]
    ordered_ids = []
    seen = set()
    for raw_pid in _parse_csv_list(source.get("LLM_GENERATION_ORDER", "")):
        pid = _normalize_provider_id(raw_pid)
        if pid in groups and pid not in seen:
            seen.add(pid)
            ordered_ids.append(pid)
    for pid in default_order:
        if pid in groups and pid not in seen:
            seen.add(pid)
            ordered_ids.append(pid)

    providers = []
    for pid in ordered_ids:
        providers.extend(groups[pid])
    return providers


def generate_with_failover(topic, paper_id, env=None):
    providers = resolve_cli_providers(env)
    if not providers:
        raise RuntimeError(
            "缺少大模型环境变量，请至少配置 SPARK_API_KEY 或 (LLM_BASE_URL + LLM_API_KEY) / LLM_EXTRA_PROVIDERS"
        )

    all_secrets = [
        sec
        for p in providers
        for sec in (p.get("api_key"), p.get("api_secret"), p.get("app_id"))
        if sec
    ]
    errors = []
    switched_off_pids = set()
    discovered_cache = {}
    for p in providers:
        pid = p.get("provider_id") or p["kind"]
        if pid in switched_off_pids:
            continue
        name = p["name"]
        try:
            if p["kind"] == "spark_ws":
                raw = call_spark_ws_sync(
                    p["base_url"],
                    p["app_id"],
                    p["api_key"],
                    p["api_secret"],
                    p["model"],
                    topic,
                    paper_id,
                    max_tokens=p.get("max_tokens") or DEFAULT_SPARK_MAX_TOKENS,
                )
                parsed = extract_json(raw)
                if not isinstance(parsed.get("manifest"), dict):
                    raise ValueError("缺少 manifest 对象")
                if not isinstance(parsed.get("dialogueLines"), list) or not parsed["dialogueLines"]:
                    raise ValueError("缺少有效的 dialogueLines 数组")
                return parsed, f"{pid}:{p['model']}"

            candidate_models = list(p.get("candidate_models") or [])
            if p["model"] and p["model"].lower() != "auto" and p["model"] not in candidate_models:
                candidate_models.insert(0, p["model"])
            if not candidate_models or (p["model"].lower() == "auto" and p.get("auto_discover_models")):
                if pid not in discovered_cache:
                    discovered_cache[pid] = discover_openai_models_sync(p["base_url"], p["api_key"])
                disc = discovered_cache[pid]
                if disc.get("switched_off"):
                    switched_off_pids.add(pid)
                    reason = sanitize_error(disc.get("error") or "model_api_off", all_secrets)
                    print(f"[ai_paper_generator] {pid} 已关闭：{reason}，自动跳过……", file=sys.stderr)
                    errors.append(f"{pid}: {reason}")
                    continue
                for m in disc.get("models") or []:
                    if m not in candidate_models:
                        candidate_models.append(m)
            if not candidate_models:
                reason = sanitize_error(discovered_cache.get(pid, {}).get("error") or "no models available", all_secrets)
                errors.append(f"{pid}: {reason}")
                continue

            for model_id in candidate_models[:4]:
                label = f"{pid}:{model_id}"
                try:
                    raw = call_llm(
                        p["base_url"],
                        p["api_key"],
                        model_id,
                        topic,
                        paper_id,
                        max_tokens=p.get("max_tokens"),
                    )
                    parsed = extract_json(raw)
                    if not isinstance(parsed.get("manifest"), dict):
                        raise ValueError("缺少 manifest 对象")
                    if not isinstance(parsed.get("dialogueLines"), list) or not parsed["dialogueLines"]:
                        raise ValueError("缺少有效的 dialogueLines 数组")
                    return parsed, label
                except urllib.error.HTTPError as e:
                    body_text = ""
                    try:
                        body_text = e.read().decode("utf-8", errors="replace")
                    except Exception:
                        pass
                    resp_headers = {k.lower(): v for k, v in (e.hdrs.items() if e.hdrs else [])}
                    detail = f"HTTP {e.code} {body_text}".strip()
                    reason = sanitize_error(detail, all_secrets)
                    if is_model_api_off_error(e.code, body_text, resp_headers):
                        switched_off_pids.add(pid)
                        print(f"[ai_paper_generator] {label} 服务已关闭：{reason}，自动切换下一引擎……", file=sys.stderr)
                        errors.append(f"{label}: {reason}")
                        break
                    quota = is_quota_error(e.code, detail)
                    tag = "额度上限/限流" if quota else "调用失败"
                    print(f"[ai_paper_generator] {label} {tag}：{reason}，尝试自动切换……", file=sys.stderr)
                    errors.append(f"{label}: {reason}")
                    if e.code in (401, 403):
                        switched_off_pids.add(pid)
                        break
                    if is_model_unavailable_error(e.code, body_text):
                        continue
                    break
        except urllib.error.HTTPError as e:
            body_text = ""
            try:
                body_text = e.read().decode("utf-8", errors="replace")
            except Exception:
                pass
            detail = f"HTTP {e.code} {body_text}".strip()
            quota = is_quota_error(e.code, detail)
            reason = sanitize_error(detail, all_secrets)
            tag = "额度上限/限流" if quota else "调用失败"
            print(f"[ai_paper_generator] {name} {tag}：{reason}，尝试自动切换下一引擎……", file=sys.stderr)
            errors.append(f"{name}: {reason}")
        except Exception as e:
            quota = is_quota_error(None, str(e))
            reason = sanitize_error(str(e), all_secrets)
            tag = "额度上限/限流" if quota else "调用失败"
            print(f"[ai_paper_generator] {name} {tag}：{reason}，尝试自动切换下一引擎……", file=sys.stderr)
            errors.append(f"{name}: {reason}")

    raise RuntimeError("所有大模型调用失败：" + " | ".join(errors))


def _next_non_ws(text, start_idx):
    n = len(text)
    i = start_idx
    while i < n and text[i] in " \t\r\n":
        i += 1
    return (text[i], i) if i < n else ("", n)


def _repair_unescaped_quotes(text):
    """Best-effort repair for unescaped inner double quotes inside JSON string values."""
    out = []
    in_string = False
    escaped = False
    n = len(text)
    for i in range(n):
        ch = text[i]
        if not in_string:
            out.append(ch)
            if ch == '"':
                in_string = True
                escaped = False
            continue
        if escaped:
            out.append(ch)
            escaped = False
            continue
        if ch == "\\":
            out.append(ch)
            escaped = True
            continue
        if ch != '"':
            out.append(ch)
            continue
        nxt, nxt_idx = _next_non_ws(text, i + 1)
        if nxt == "" or nxt in "]}:":
            out.append(ch)
            in_string = False
        elif nxt == ",":
            after_comma, after_idx = _next_non_ws(text, nxt_idx + 1)
            is_literal = any(
                text.startswith(lit, after_idx)
                and (after_idx + len(lit) >= n or text[after_idx + len(lit)] in " \t\r\n,}]")
                for lit in ("true", "false", "null")
            )
            if after_comma in ('"', "{", "[", "-", "}", "]") or after_comma.isdigit() or is_literal:
                out.append(ch)
                in_string = False
            else:
                out.append('\\"')
        else:
            out.append('\\"')
    return "".join(out)


def extract_json(text):
    rs = _get_rust_text()
    if rs is not None and hasattr(rs, "extract_json_str"):
        try:
            cleaned_json = str(rs.extract_json_str(str(text or "")))
            return json.loads(cleaned_json, strict=False)
        except Exception:
            pass
    text = strip_thinking_tags(text).strip()
    text = re.sub(r"^```(?:json)?\s*", "", text)
    text = re.sub(r"\s*```$", "", text)
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end <= start:
        raise ValueError("模型输出中找不到 JSON 对象")
    candidate = text[start:end + 1]
    try:
        return json.loads(candidate)
    except json.JSONDecodeError as first_err:
        try:
            return json.loads(candidate, strict=False)
        except json.JSONDecodeError:
            repaired = _repair_unescaped_quotes(candidate)
            if repaired != candidate:
                try:
                    return json.loads(repaired, strict=False)
                except json.JSONDecodeError:
                    pass
        pos = max(0, getattr(first_err, "pos", 0))
        snippet = re.sub(r"\s+", " ", candidate[max(0, pos - 35):pos + 35]).strip()
        raise ValueError(f"{first_err} | near: {snippet}") from first_err


def check(manifest, dialogue_lines):
    errors = []
    part_b = manifest.get("partB", {})
    part_c = manifest.get("partC", {})
    if len(part_b.get("threeQuestions", [])) != 3:
        errors.append("threeQuestions 必须正好 3 题")
    if len(part_b.get("fiveAnswers", [])) != 5:
        errors.append("fiveAnswers 必须正好 5 题")
    if len(part_c.get("keywords", [])) != 5:
        errors.append("partC.keywords 必须正好 5 个")
    for field in ("text",):
        if re.search(r"[()\[\]]", manifest.get("partA", {}).get(field, "")):
            errors.append(f"partA.{field} 含括号")
    if re.search(r"[()\[\]]", part_c.get("storyTranscript", "")):
        errors.append("partC.storyTranscript 含括号")
    if not dialogue_lines:
        errors.append("dialogueLines 为空")
    for q in part_b.get("threeQuestions", []):
        if not q.get("computerReplyTranscript") or not q.get("promptZh"):
            errors.append("threeQuestions 有题目缺少 promptZh/computerReplyTranscript")
    for q in part_b.get("fiveAnswers", []):
        if not q.get("questionEn"):
            errors.append("fiveAnswers 有题目缺少 questionEn")
    part_a_text = manifest.get("partA", {}).get("text", "")
    if not part_a_text or not part_c.get("storyTranscript"):
        errors.append("partA.text 或 partC.storyTranscript 为空")
    else:
        wc = len(re.findall(r"[A-Za-z]+(?:['-][A-Za-z]+)*", part_a_text))
        if not (94 <= wc <= 115):
            errors.append(f"partA.text 词数应为 94~115 词（真题中位数 101 词），实际 {wc} 词")
        c_wc = len(re.findall(r"[A-Za-z]+(?:['-][A-Za-z]+)*", part_c.get("storyTranscript", "")))
        if not (160 <= c_wc <= 240):
            errors.append(f"partC.storyTranscript 词数应为 160~240 词（真题中位数 198 词），实际 {c_wc} 词")
    return errors


def main():
    ap = argparse.ArgumentParser(description="AI 生成一套 CELST 模拟卷")
    ap.add_argument("--topic", required=True, help='主题，例如 "校园环保"')
    ap.add_argument("--id", required=True, dest="paper_id", help="试卷 ID，例如 celst-ai-001")
    ap.add_argument("--out", required=True, help="输出目录，例如 work/celst-ai-001")
    args = ap.parse_args()

    providers = resolve_cli_providers()
    if not providers:
        print(
            "错误：缺少大模型环境变量，请至少配置 SPARK_API_KEY 或 (LLM_BASE_URL + LLM_API_KEY) / LLM_EXTRA_PROVIDERS",
            file=sys.stderr,
        )
        return 2

    print(f"正在命制主题「{args.topic}」的模拟卷（可用引擎：{' -> '.join(p['name'] for p in providers)}）……")
    try:
        result, provider = generate_with_failover(args.topic, args.paper_id)
    except RuntimeError as e:
        print(f"错误：{e}", file=sys.stderr)
        return 1
    print(f"已通过 {provider} 完成出卷 JSON 生成。")
    manifest = result["manifest"]
    dialogue_lines = result["dialogueLines"]
    manifest.pop("schemaVersion", None)
    manifest["id"] = args.paper_id
    manifest.setdefault("flow", {
        "partAPrepSec": 60,
        "partAListenAgainCountdownSec": 5,
        "partARecordCountdownSec": 5,
        "partBScenarioReadSec": 30,
        "partBCountdownSec": 3,
        "partBAskPrepSec": 20,
        "partBAskRecordSec": 10,
        "partBReplyPlayCount": 2,
        "partBReplyGapMs": 2700,
        "partBAnsLeadPauseMs": 2700,
        "partBAnsPlayCount": 1,
        "partBAnsPrepSec": 10,
        "partBAnsRecordSec": 10,
        "partCSynopsisReadSec": 15,
        "partCInterPlayGapSec": 5,
        "partCPrepSec": 60,
        "partCRetellCountdownSec": 5,
        "partCRecordSec": 120,
    })
    # 规范化统一音频路径，避免模型编号出错导致题目与音频错配
    manifest["partA"]["modelAudio"] = "media/partA/audio.mp3"
    manifest["partB"]["dialogueAudio"] = "media/partB/dialogue.mp3"
    manifest["partB"]["dialoguePlayCount"] = 1
    manifest["partC"]["storyAudio"] = "media/partC/story.mp3"
    for i, q in enumerate(manifest["partB"]["threeQuestions"], 1):
        q["computerReplyAudio"] = f"media/partB/reply{i}.mp3"
    for i, q in enumerate(manifest["partB"]["fiveAnswers"], 1):
        q["questionAudio"] = f"media/partB/question{i}.mp3"

    errors = check(manifest, dialogue_lines)
    if errors:
        for e in errors:
            print(f"校验失败：{e}", file=sys.stderr)
        return 1

    os.makedirs(args.out, exist_ok=True)
    with open(os.path.join(args.out, "manifest.json"), "w", encoding="utf-8") as f:
        json.dump(manifest, f, ensure_ascii=False, indent=2)
    with open(os.path.join(args.out, "dialogue_lines.json"), "w", encoding="utf-8") as f:
        json.dump(dialogue_lines, f, ensure_ascii=False, indent=2)
    print(f"已生成 {args.out}/manifest.json 与 dialogue_lines.json")
    return 0


if __name__ == "__main__":
    sys.exit(main())
