#!/usr/bin/env python3
"""OpenCELST 出卷后端大模型自动容灾调度器（纯标准库 + 延迟导入 httpx）。

容灾顺序：
  1. Google Gemini（GEMINI_API_KEY，可选 GEMINI_MODEL，默认 gemini-2.5-flash）
  2. OpenAI 兼容接口（LLM_BASE_URL + LLM_API_KEY，可选 LLM_MODEL，默认 deepseek-chat）
  3. 讯飞星火 Spark-X2.6-4B（SPARK_API_KEY，兼容 SPARK_API_PASSWORD；可选 SPARK_BASE_URL / SPARK_MODEL / SPARK_MAX_TOKENS）

安全性：
  - 所有凭证仅从环境变量读取，绝不硬编码
  - Gemini Key 通过 `x-goog-api-key` 请求头传递，不拼接在 URL 查询参数中
  - 所有异常信息与日志输出均自动脱敏（替换已知密钥、Bearer Token 及查询参数密钥）
"""
from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from typing import Any, Callable, Mapping, Optional, Sequence

DEFAULT_GEMINI_MODEL = "gemini-2.5-flash"
DEFAULT_LLM_MODEL = "deepseek-chat"
DEFAULT_SPARK_BASE_URL = "https://maas-api.cn-huabei-1.xf-yun.com/v2"
DEFAULT_SPARK_MODEL = "Spark-X2.6-4B"
DEFAULT_SPARK_MAX_TOKENS = 8192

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


@dataclass(frozen=True)
class ProviderSpec:
    name: str
    display: str
    kind: str  # "gemini" | "openai_compat"
    api_key: str
    model: str
    base_url: str = ""
    max_tokens: Optional[int] = None


@dataclass
class FailoverResult:
    raw_text: str
    parsed: Any
    provider: str
    fallback_from: Optional[str] = None
    fallback_reason: Optional[str] = None
    errors: list[str] = field(default_factory=list)


class NoProvidersConfiguredError(RuntimeError):
    """未配置任何大模型凭证。"""


class AllProvidersFailedError(RuntimeError):
    """所有已配置的大模型均调用失败。"""

    def __init__(self, message: str, errors: Optional[list[str]] = None) -> None:
        super().__init__(message)
        self.errors = list(errors or [])


class ProviderCallError(RuntimeError):
    """单个大模型调用失败（附带 HTTP 状态码与是否为额度上限错误）。"""

    def __init__(
        self,
        message: str,
        *,
        provider: str,
        status_code: Optional[int] = None,
        is_quota: bool = False,
    ) -> None:
        super().__init__(message)
        self.provider = provider
        self.status_code = status_code
        self.is_quota = is_quota


def is_quota_error(status_code: Optional[int], body_text: str) -> bool:
    """判断错误是否属于额度耗尽 / 频率限制（429 / RESOURCE_EXHAUSTED / quota 等）。"""
    if status_code == 429:
        return True
    lower = (body_text or "").lower()
    return any(pat in lower for pat in _QUOTA_PATTERNS)


def sanitize_error_text(text: str, secrets: Sequence[str] = ()) -> str:
    """移除错误文本中的密钥、Bearer Token 与 URL 查询参数凭证并截断。"""
    out = str(text or "")
    for secret in secrets:
        if secret:
            out = out.replace(secret, "***")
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


def normalize_bearer_token(raw: str) -> str:
    """去除首尾空白及多余的 'Bearer ' 前缀。"""
    token = str(raw or "").strip()
    if token.lower().startswith("bearer "):
        token = token[7:].strip()
    return token


def strip_thinking_tags(text: str) -> str:
    """去除 Spark-X2.6 等推理模型可能输出的 <think>...</think> 思考块。"""
    return re.sub(r"<think>[\s\S]*?</think>", "", str(text or ""), flags=re.IGNORECASE)


def _parse_spark_max_tokens(raw_value: str) -> Optional[int]:
    cleaned = raw_value.strip()
    if not cleaned:
        return DEFAULT_SPARK_MAX_TOKENS
    try:
        val = int(cleaned)
    except ValueError:
        return DEFAULT_SPARK_MAX_TOKENS
    return None if val <= 0 else val


def resolve_providers(env: Optional[Mapping[str, str]] = None) -> list[ProviderSpec]:
    """按容灾优先级解析当前环境变量中已配置的大模型提供方列表。"""
    source = os.environ if env is None else env
    out: list[ProviderSpec] = []

    gemini_key = source.get("GEMINI_API_KEY", "").strip()
    if gemini_key:
        gemini_model = source.get("GEMINI_MODEL", "").strip() or DEFAULT_GEMINI_MODEL
        out.append(
            ProviderSpec(
                name="gemini",
                display=f"gemini ({gemini_model})",
                kind="gemini",
                api_key=gemini_key,
                model=gemini_model,
            )
        )

    llm_base = source.get("LLM_BASE_URL", "").strip()
    llm_key = source.get("LLM_API_KEY", "").strip()
    if llm_base and llm_key:
        llm_model = source.get("LLM_MODEL", "").strip() or DEFAULT_LLM_MODEL
        out.append(
            ProviderSpec(
                name=f"openai:{llm_model}",
                display=f"openai_compat ({llm_model})",
                kind="openai_compat",
                api_key=llm_key,
                model=llm_model,
                base_url=llm_base,
            )
        )

    spark_key = normalize_bearer_token(
        source.get("SPARK_API_KEY", "").strip()
        or source.get("SPARK_API_PASSWORD", "").strip()
    )
    if spark_key:
        spark_base = source.get("SPARK_BASE_URL", "").strip() or DEFAULT_SPARK_BASE_URL
        spark_model = source.get("SPARK_MODEL", "").strip() or DEFAULT_SPARK_MODEL
        spark_max_tokens = _parse_spark_max_tokens(source.get("SPARK_MAX_TOKENS", ""))
        out.append(
            ProviderSpec(
                name=f"spark:{spark_model}",
                display=f"spark ({spark_model})",
                kind="openai_compat",
                api_key=spark_key,
                model=spark_model,
                base_url=spark_base,
                max_tokens=spark_max_tokens,
            )
        )

    return out


def active_provider_labels(env: Optional[Mapping[str, str]] = None) -> list[str]:
    """返回供 /health 展示的已启用大模型标签列表（不含任何密钥）。"""
    return [p.display for p in resolve_providers(env)]


async def call_gemini(
    spec: ProviderSpec,
    *,
    prompt_text: str,
    system_text: str,
    keyframes_b64: Optional[Sequence[str]] = None,
    timeout: float = 120.0,
) -> str:
    import httpx  # lazy import so pure-stdlib unit tests can mock httpx

    url = f"https://generativelanguage.googleapis.com/v1beta/models/{spec.model}:generateContent"
    parts: list[dict[str, Any]] = [{"text": prompt_text}]
    if keyframes_b64:
        for kf in list(keyframes_b64)[:4]:
            parts.append({"inline_data": {"mime_type": "image/jpeg", "data": kf}})
    payload = {
        "system_instruction": {"parts": [{"text": system_text}]},
        "contents": [{"role": "user", "parts": parts}],
        "generationConfig": {"temperature": 0.7, "responseMimeType": "application/json"},
    }
    headers = {
        "Content-Type": "application/json",
        "x-goog-api-key": spec.api_key,
    }
    async with httpx.AsyncClient(timeout=timeout) as client:
        r = await client.post(url, json=payload, headers=headers)
    if r.status_code >= 400:
        body_text = r.text or ""
        quota = is_quota_error(r.status_code, body_text)
        msg = sanitize_error_text(f"HTTP {r.status_code} {body_text}", (spec.api_key,))
        raise ProviderCallError(
            msg,
            provider=spec.name,
            status_code=r.status_code,
            is_quota=quota,
        )
    data = r.json()
    candidates = data.get("candidates") or []
    if not candidates:
        feedback = data.get("promptFeedback")
        raise ProviderCallError(
            sanitize_error_text(f"empty candidates ({feedback})", (spec.api_key,)),
            provider=spec.name,
        )
    first = candidates[0] or {}
    content_parts = (first.get("content") or {}).get("parts") or []
    text = (content_parts[0] or {}).get("text") if content_parts else ""
    if not text or not str(text).strip():
        finish = first.get("finishReason")
        raise ProviderCallError(
            sanitize_error_text(f"empty response text (finishReason={finish})", (spec.api_key,)),
            provider=spec.name,
        )
    return str(text)


async def call_openai_compat(
    spec: ProviderSpec,
    *,
    prompt_text: str,
    system_text: str,
    timeout: float = 150.0,
) -> str:
    import httpx  # lazy import so pure-stdlib unit tests can mock httpx

    url = spec.base_url.rstrip("/")
    if not url.endswith("/chat/completions"):
        url += "/chat/completions"
    payload: dict[str, Any] = {
        "model": spec.model,
        "messages": [
            {"role": "system", "content": system_text},
            {"role": "user", "content": prompt_text},
        ],
        "temperature": 0.7,
        "stream": False,
    }
    if spec.max_tokens is not None:
        payload["max_tokens"] = spec.max_tokens
    token = normalize_bearer_token(spec.api_key)
    headers = {
        "Authorization": f"Bearer {token}",
        "Content-Type": "application/json",
    }
    async with httpx.AsyncClient(timeout=timeout) as client:
        r = await client.post(url, json=payload, headers=headers)
    if r.status_code >= 400:
        body_text = r.text or ""
        quota = is_quota_error(r.status_code, body_text)
        msg = sanitize_error_text(f"HTTP {r.status_code} {body_text}", (spec.api_key,))
        raise ProviderCallError(
            msg,
            provider=spec.name,
            status_code=r.status_code,
            is_quota=quota,
        )
    data = r.json()
    choices = data.get("choices") or []
    if not choices:
        raise ProviderCallError("empty choices", provider=spec.name)
    raw_content = ((choices[0] or {}).get("message") or {}).get("content") or ""
    cleaned = strip_thinking_tags(raw_content).strip()
    if not cleaned:
        raise ProviderCallError("empty message content", provider=spec.name)
    return cleaned


async def generate_with_failover(
    *,
    prompt_text: str,
    system_text: str,
    keyframes_b64: Optional[Sequence[str]] = None,
    parse_fn: Optional[Callable[[str], Any]] = None,
    env: Optional[Mapping[str, str]] = None,
    log_fn: Optional[Callable[[str], None]] = None,
) -> FailoverResult:
    """按优先级调用大模型；任一引擎失败、额度耗尽或解析失败时自动切换下一个。"""
    providers = resolve_providers(env)
    if not providers:
        raise NoProvidersConfiguredError(
            "服务器尚未配置任何大模型 Key，请编辑 server/.env 填入 GEMINI_API_KEY / SPARK_API_KEY / LLM_API_KEY"
        )

    logger = log_fn or (lambda msg: print(msg, flush=True))
    all_secrets = [p.api_key for p in providers if p.api_key]
    errors: list[str] = []
    first_failed_provider: Optional[str] = None
    first_failed_is_quota = False

    for spec in providers:
        try:
            if spec.kind == "gemini":
                raw = await call_gemini(
                    spec,
                    prompt_text=prompt_text,
                    system_text=system_text,
                    keyframes_b64=keyframes_b64,
                )
            else:
                raw = await call_openai_compat(
                    spec,
                    prompt_text=prompt_text,
                    system_text=system_text,
                )
            parsed = parse_fn(raw) if parse_fn is not None else None
            fallback_from: Optional[str] = None
            fallback_reason: Optional[str] = None
            if errors:
                fallback_from = first_failed_provider
                fallback_reason = "quota_exceeded" if first_failed_is_quota else "provider_error"
                logger(
                    f"[OpenCELST] Fallback succeeded via '{spec.name}' "
                    f"(from '{fallback_from}', reason={fallback_reason})"
                )
            return FailoverResult(
                raw_text=raw,
                parsed=parsed,
                provider=spec.name,
                fallback_from=fallback_from,
                fallback_reason=fallback_reason,
                errors=errors,
            )
        except Exception as exc:
            if isinstance(exc, ProviderCallError):
                is_quota = exc.is_quota
            else:
                is_quota = is_quota_error(None, str(exc))
            if first_failed_provider is None:
                first_failed_provider = spec.name
                first_failed_is_quota = is_quota
            sanitized = sanitize_error_text(str(exc), all_secrets)
            errors.append(f"{spec.name}: {sanitized}")
            reason_tag = "quota_exceeded" if is_quota else "error"
            logger(f"[OpenCELST] Provider '{spec.name}' failed ({reason_tag}): {sanitized}")

    raise AllProvidersFailedError(
        "所有大模型调用失败：" + " | ".join(errors),
        errors=errors,
    )
