#!/usr/bin/env python3
"""OpenCELST 后端大模型容灾调度与加权评分器（纯标准库 + 延迟导入 httpx）。

阶段性最终规则（严禁随意改动优先级）：
  - 开放题评分：Gemini 55% + 讯飞星火 Spark-X2.6-4B 45% 加权；
    Gemini 多 Key 自动轮换（GEMINI_API_KEY / GEMINI_API_KEY_2 / GEMINI_API_KEY_3 / ... / GEMINI_API_KEYS）；
    Gemini 全挂或未配置时自动退回 100% 纯星火。
  - 出题：讯飞星火 Spark-X2.6-4B 主引擎，失败立即切换 Gemini 单模型（多 Key 轮换）；
    可选 OpenAI 兼容接口仅作为最后兜底。

安全性：
  - 所有凭证仅从环境变量读取，绝不硬编码
  - Gemini Key 通过 `x-goog-api-key` 请求头传递，不拼接在 URL 查询参数中
  - 所有异常信息与日志输出均自动脱敏（替换所有已知密钥、Bearer Token 及查询参数密钥）
"""
from __future__ import annotations

import asyncio
import json
import math
import os
import re
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Mapping, Optional, Sequence

DEFAULT_GEMINI_MODEL = "gemini-2.5-flash"
DEFAULT_LLM_MODEL = "deepseek-chat"
DEFAULT_SPARK_BASE_URL = "https://maas-api.cn-huabei-1.xf-yun.com/v2"
DEFAULT_SPARK_MODEL = "Spark-X2.6-4B"
DEFAULT_SPARK_MAX_TOKENS = 8192

GEMINI_GRADE_WEIGHT = 0.55
SPARK_GRADE_WEIGHT = 0.45
DEFAULT_GEMINI_QUOTA_COOLDOWN_SEC = 60.0

_GEMINI_KEY_INDEXED_RE = re.compile(r"^GEMINI_API_KEY_(\d+)$")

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


@dataclass
class WeightedGradeResult:
    score: float
    hit: list[str]
    missed: list[str]
    feedback: str
    provider: str
    strategy: str  # "weighted_ensemble" | "spark_only_fallback" | "gemini_only_degraded" | "openai_last_resort"
    weights: dict[str, float]
    components: dict[str, Any] = field(default_factory=dict)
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


class GeminiKeyRotator:
    """Gemini 多 Key 轮询与配额冷却器。"""

    def __init__(self, cooldown_sec: float = DEFAULT_GEMINI_QUOTA_COOLDOWN_SEC) -> None:
        self.cooldown_sec = cooldown_sec
        self._cursor = 0
        self._cooldown_until: dict[str, float] = {}

    def reset(self) -> None:
        self._cursor = 0
        self._cooldown_until.clear()

    def mark_quota_cooldown(self, api_key: str, *, now: Optional[float] = None) -> None:
        key = (api_key or "").strip()
        if not key:
            return
        current = time.monotonic() if now is None else now
        self._cooldown_until[key] = current + self.cooldown_sec

    def is_cooling_down(self, api_key: str, *, now: Optional[float] = None) -> bool:
        key = (api_key or "").strip()
        if not key:
            return False
        until = self._cooldown_until.get(key)
        if until is None:
            return False
        current = time.monotonic() if now is None else now
        return current < until

    def ordered_keys(self, keys: Sequence[str], *, now: Optional[float] = None) -> list[str]:
        if not keys:
            return []
        current = time.monotonic() if now is None else now
        active = [k for k in keys if self._cooldown_until.get(k, -1.0) <= current]
        if not active:
            return []
        start = self._cursor % len(active)
        rotated = active[start:] + active[:start]
        self._cursor = (self._cursor + 1) % max(len(keys), 1)
        return rotated


_DEFAULT_GEMINI_ROTATOR = GeminiKeyRotator()


def reset_gemini_rotator() -> None:
    """重置全局 Gemini 轮询与冷却状态（主要供单元测试使用）。"""
    _DEFAULT_GEMINI_ROTATOR.reset()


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


def _compact_provider_error(
    status_code: Optional[int],
    body_text: str,
    secrets: Sequence[str] = (),
) -> str:
    """Condense verbose JSON API errors (e.g. Google/OpenAI) into a concise string."""
    prefix = f"HTTP {status_code}" if status_code is not None else "Error"
    raw = (body_text or "").strip()
    detail = raw
    if raw.startswith("{"):
        try:
            obj = json.loads(raw)
        except Exception:
            obj = None
        if isinstance(obj, dict):
            err = obj.get("error")
            if isinstance(err, dict):
                err_status = str(err.get("status") or err.get("code") or "").strip()
                err_msg = str(err.get("message") or "").strip()
                if err_status and err_msg:
                    detail = f"{err_status}: {err_msg}"
                elif err_msg:
                    detail = err_msg
                elif err_status:
                    detail = err_status
            elif isinstance(err, str) and err.strip():
                detail = err.strip()
            elif isinstance(obj.get("message"), str) and obj["message"].strip():
                detail = obj["message"].strip()
    msg = f"{prefix} {detail}".strip() if detail else prefix
    return sanitize_error_text(msg, secrets)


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


def resolve_gemini_keys(env: Optional[Mapping[str, str]] = None) -> list[str]:
    """按顺序收集并去重所有 Gemini API Key。

    收集顺序：
      1. GEMINI_API_KEY
      2. GEMINI_API_KEY_2, GEMINI_API_KEY_3, ...（按数字下标升序）
      3. GEMINI_API_KEYS（支持逗号、分号、空白分隔）
    """
    source = os.environ if env is None else env
    candidates: list[str] = []

    primary = str(source.get("GEMINI_API_KEY", "") or "").strip()
    if primary:
        candidates.append(primary)

    indexed: list[tuple[int, str]] = []
    for k, v in source.items():
        m = _GEMINI_KEY_INDEXED_RE.match(str(k))
        if m:
            val = str(v or "").strip()
            if val:
                indexed.append((int(m.group(1)), val))
    indexed.sort(key=lambda item: item[0])
    candidates.extend(val for _, val in indexed)

    multi_raw = str(source.get("GEMINI_API_KEYS", "") or "").strip()
    if multi_raw:
        for piece in re.split(r"[\s,;]+", multi_raw):
            token = piece.strip()
            if token:
                candidates.append(token)

    deduped: list[str] = []
    seen: set[str] = set()
    for key in candidates:
        if key not in seen:
            seen.add(key)
            deduped.append(key)
    return deduped


def resolve_gemini_providers(env: Optional[Mapping[str, str]] = None) -> list[ProviderSpec]:
    """解析全部已配置的 Gemini 提供方条目（单模型多 Key）。"""
    source = os.environ if env is None else env
    keys = resolve_gemini_keys(source)
    if not keys:
        return []
    gemini_model = str(source.get("GEMINI_MODEL", "") or "").strip() or DEFAULT_GEMINI_MODEL
    single = len(keys) == 1
    out: list[ProviderSpec] = []
    for idx, key in enumerate(keys, 1):
        out.append(
            ProviderSpec(
                name="gemini" if single else f"gemini#{idx}",
                display=f"gemini ({gemini_model})",
                kind="gemini",
                api_key=key,
                model=gemini_model,
            )
        )
    return out


def resolve_spark_provider(env: Optional[Mapping[str, str]] = None) -> Optional[ProviderSpec]:
    """解析讯飞星火 Spark-X2.6-4B 提供方。"""
    source = os.environ if env is None else env
    spark_key = normalize_bearer_token(
        str(source.get("SPARK_API_KEY", "") or "").strip()
        or str(source.get("SPARK_API_PASSWORD", "") or "").strip()
    )
    if not spark_key:
        return None
    spark_base = str(source.get("SPARK_BASE_URL", "") or "").strip() or DEFAULT_SPARK_BASE_URL
    spark_model = str(source.get("SPARK_MODEL", "") or "").strip() or DEFAULT_SPARK_MODEL
    spark_max_tokens = _parse_spark_max_tokens(str(source.get("SPARK_MAX_TOKENS", "") or ""))
    return ProviderSpec(
        name=f"spark:{spark_model}",
        display=f"spark ({spark_model})",
        kind="openai_compat",
        api_key=spark_key,
        model=spark_model,
        base_url=spark_base,
        max_tokens=spark_max_tokens,
    )


def resolve_openai_compat_provider(env: Optional[Mapping[str, str]] = None) -> Optional[ProviderSpec]:
    """解析可选的 OpenAI 兼容兜底接口（严格排在星火之后）。"""
    source = os.environ if env is None else env
    llm_base = str(source.get("LLM_BASE_URL", "") or "").strip()
    llm_key = str(source.get("LLM_API_KEY", "") or "").strip()
    if not (llm_base and llm_key):
        return None
    llm_model = str(source.get("LLM_MODEL", "") or "").strip() or DEFAULT_LLM_MODEL
    return ProviderSpec(
        name=f"openai:{llm_model}",
        display=f"openai_compat ({llm_model})",
        kind="openai_compat",
        api_key=llm_key,
        model=llm_model,
        base_url=llm_base,
    )


def resolve_providers(env: Optional[Mapping[str, str]] = None) -> list[ProviderSpec]:
    """按锁定优先级解析当前环境变量中已配置的大模型提供方列表：
    Spark-X2.6-4B -> Gemini (多 Key) -> 可选 OpenAI 兼容接口。
    """
    out: list[ProviderSpec] = []
    spark_spec = resolve_spark_provider(env)
    if spark_spec is not None:
        out.append(spark_spec)
    out.extend(resolve_gemini_providers(env))
    openai_spec = resolve_openai_compat_provider(env)
    if openai_spec is not None:
        out.append(openai_spec)
    return out


def active_provider_labels(env: Optional[Mapping[str, str]] = None) -> list[str]:
    """返回供 /health 展示的已启用大模型标签列表（不含任何密钥）。"""
    source = os.environ if env is None else env
    labels: list[str] = []
    spark_spec = resolve_spark_provider(source)
    if spark_spec is not None:
        labels.append(spark_spec.display)
    gemini_keys = resolve_gemini_keys(source)
    if gemini_keys:
        gemini_model = str(source.get("GEMINI_MODEL", "") or "").strip() or DEFAULT_GEMINI_MODEL
        if len(gemini_keys) == 1:
            labels.append(f"gemini ({gemini_model})")
        else:
            labels.append(f"gemini ({gemini_model}) x{len(gemini_keys)}")
    openai_spec = resolve_openai_compat_provider(source)
    if openai_spec is not None:
        labels.append(openai_spec.display)
    return labels


def _build_httpx_timeout(httpx_mod: Any, *, read: float, connect: float = 10.0) -> Any:
    timeout_cls = getattr(httpx_mod, "Timeout", None)
    if timeout_cls is not None:
        try:
            return timeout_cls(
                timeout=read,
                connect=connect,
                read=read,
                write=15.0,
                pool=10.0,
            )
        except TypeError:
            return read
    return read


_FAST_ABORT_EXC_NAMES = {
    "ConnectTimeout",
    "ReadTimeout",
    "WriteTimeout",
    "PoolTimeout",
    "ConnectError",
    "NetworkError",
    "RemoteProtocolError",
}


def _is_gemini_fast_abort_error(exc: Exception) -> bool:
    """超时、网络不可达或 404（模型不存在）时换 Key 无意义，应立即切到备用引擎。"""
    if isinstance(exc, ProviderCallError) and exc.status_code == 404:
        return True
    if isinstance(exc, (TimeoutError, asyncio.TimeoutError)):
        return True
    if type(exc).__name__ in _FAST_ABORT_EXC_NAMES:
        return True
    lower = str(exc or "").lower()
    return any(
        token in lower
        for token in (
            "timed out",
            "timeout",
            "connection refused",
            "name or service not known",
        )
    )


async def call_gemini(
    spec: ProviderSpec,
    *,
    prompt_text: str,
    system_text: str,
    keyframes_b64: Optional[Sequence[str]] = None,
    temperature: float = 0.7,
    timeout: float = 40.0,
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
        "generationConfig": {"temperature": temperature, "responseMimeType": "application/json"},
    }
    headers = {
        "Content-Type": "application/json",
        "x-goog-api-key": spec.api_key,
    }
    client_timeout = _build_httpx_timeout(httpx, read=timeout, connect=10.0)
    async with httpx.AsyncClient(timeout=client_timeout) as client:
        r = await client.post(url, json=payload, headers=headers)
    if r.status_code >= 400:
        body_text = r.text or ""
        quota = is_quota_error(r.status_code, body_text)
        msg = _compact_provider_error(r.status_code, body_text, (spec.api_key,))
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
    temperature: float = 0.7,
    timeout: float = 90.0,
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
        "temperature": temperature,
        "stream": False,
    }
    if spec.max_tokens is not None:
        payload["max_tokens"] = spec.max_tokens
    token = normalize_bearer_token(spec.api_key)
    headers = {
        "Authorization": f"Bearer {token}",
        "Content-Type": "application/json",
    }
    client_timeout = _build_httpx_timeout(httpx, read=timeout, connect=10.0)
    async with httpx.AsyncClient(timeout=client_timeout) as client:
        r = await client.post(url, json=payload, headers=headers)
        if r.status_code in (400, 404) and spec.model != spec.model.lower():
            lower_body = (r.text or "").lower()
            if "10404" in lower_body or "no category route" in lower_body or "model" in lower_body:
                retry_payload = {**payload, "model": spec.model.lower()}
                r = await client.post(url, json=retry_payload, headers=headers)
    if r.status_code >= 400:
        body_text = r.text or ""
        quota = is_quota_error(r.status_code, body_text)
        msg = _compact_provider_error(r.status_code, body_text, (spec.api_key,))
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


async def _try_gemini_rotated(
    *,
    gemini_keys: Sequence[str],
    gemini_model: str,
    prompt_text: str,
    system_text: str,
    keyframes_b64: Optional[Sequence[str]],
    parse_fn: Optional[Callable[[str], Any]],
    temperature: float,
    all_secrets: Sequence[str],
    rotator: GeminiKeyRotator,
    logger: Callable[[str], None],
    per_key_timeout: float = 40.0,
    max_total_sec: float = 50.0,
) -> tuple[Optional[FailoverResult], list[str], bool]:
    """按轮询顺序尝试全部未冷却的 Gemini Key；超时/网络不可达/404 立即快速中断切备用引擎。"""
    errors: list[str] = []
    if not gemini_keys:
        return None, errors, False

    attempt_keys = rotator.ordered_keys(gemini_keys)
    if not attempt_keys:
        msg = "all keys in quota cooldown"
        errors.append(f"gemini: {msg}")
        logger(f"[OpenCELST] Provider 'gemini' skipped (quota_exceeded): {msg}")
        return None, errors, True

    single = len(gemini_keys) == 1
    key_index_map = {k: i for i, k in enumerate(gemini_keys, 1)}
    first_quota = False
    consecutive_503 = 0
    started = time.monotonic()
    for key in attempt_keys:
        idx = key_index_map[key]
        label = "gemini" if single else f"gemini#{idx}"
        spec = ProviderSpec(
            name=label,
            display=f"gemini ({gemini_model})",
            kind="gemini",
            api_key=key,
            model=gemini_model,
        )
        try:
            raw = await asyncio.wait_for(
                call_gemini(
                    spec,
                    prompt_text=prompt_text,
                    system_text=system_text,
                    keyframes_b64=keyframes_b64,
                    temperature=temperature,
                    timeout=per_key_timeout,
                ),
                timeout=per_key_timeout + 2.0,
            )
            parsed = parse_fn(raw) if parse_fn is not None else None
            return (
                FailoverResult(
                    raw_text=raw,
                    parsed=parsed,
                    provider=label,
                    errors=errors,
                ),
                errors,
                first_quota,
            )
        except Exception as exc:
            is_quota = exc.is_quota if isinstance(exc, ProviderCallError) else is_quota_error(None, str(exc))
            if is_quota:
                rotator.mark_quota_cooldown(key)
            if isinstance(exc, ProviderCallError) and exc.status_code == 503:
                consecutive_503 += 1
            else:
                consecutive_503 = 0
            if not errors:
                first_quota = is_quota
            sanitized = sanitize_error_text(str(exc).strip() or type(exc).__name__, all_secrets)
            errors.append(f"{label}: {sanitized}")
            reason_tag = "quota_exceeded" if is_quota else "error"
            logger(f"[OpenCELST] Provider '{label}' failed ({reason_tag}): {sanitized}")
            if _is_gemini_fast_abort_error(exc):
                logger(
                    f"[OpenCELST] Fast-aborting remaining Gemini keys after '{label}' "
                    f"({type(exc).__name__})"
                )
                break
            if consecutive_503 >= 2:
                logger(
                    f"[OpenCELST] Fast-aborting remaining Gemini keys after {consecutive_503} "
                    f"consecutive HTTP 503s"
                )
                break
            if (time.monotonic() - started) >= max_total_sec:
                logger(
                    f"[OpenCELST] Gemini total budget ({max_total_sec:.0f}s) exhausted "
                    f"after '{label}'; falling back"
                )
                break

    return None, errors, first_quota


async def generate_with_failover(
    *,
    prompt_text: str,
    system_text: str,
    keyframes_b64: Optional[Sequence[str]] = None,
    parse_fn: Optional[Callable[[str], Any]] = None,
    temperature: float = 0.7,
    env: Optional[Mapping[str, str]] = None,
    log_fn: Optional[Callable[[str], None]] = None,
    rotator: Optional[GeminiKeyRotator] = None,
) -> FailoverResult:
    """出题与通用调用容灾：Spark-X2.6-4B -> Gemini（单模型多 Key 轮换）-> 可选 OpenAI 兼容。"""
    source = os.environ if env is None else env
    gemini_keys = resolve_gemini_keys(source)
    gemini_model = str(source.get("GEMINI_MODEL", "") or "").strip() or DEFAULT_GEMINI_MODEL
    spark_spec = resolve_spark_provider(source)
    openai_spec = resolve_openai_compat_provider(source)

    if not gemini_keys and spark_spec is None and openai_spec is None:
        raise NoProvidersConfiguredError(
            "服务器尚未配置任何大模型 Key，请编辑 server/.env 填入 SPARK_API_KEY / GEMINI_API_KEY / LLM_API_KEY"
        )

    active_rotator = _DEFAULT_GEMINI_ROTATOR if rotator is None else rotator
    logger = log_fn or (lambda msg: print(msg, flush=True))
    all_secrets: list[str] = list(gemini_keys)
    if spark_spec is not None and spark_spec.api_key:
        all_secrets.append(spark_spec.api_key)
    if openai_spec is not None and openai_spec.api_key:
        all_secrets.append(openai_spec.api_key)

    errors: list[str] = []
    first_failed_provider: Optional[str] = None
    first_failed_is_quota = False

    # Phase 1: Spark-X2.6-4B primary
    if spark_spec is not None:
        try:
            raw = await call_openai_compat(
                spark_spec,
                prompt_text=prompt_text,
                system_text=system_text,
                temperature=temperature,
            )
            parsed = parse_fn(raw) if parse_fn is not None else None
            return FailoverResult(
                raw_text=raw,
                parsed=parsed,
                provider=spark_spec.name,
                fallback_from=None,
                fallback_reason=None,
                errors=[],
            )
        except Exception as exc:
            is_quota = exc.is_quota if isinstance(exc, ProviderCallError) else is_quota_error(None, str(exc))
            first_failed_provider = spark_spec.name
            first_failed_is_quota = is_quota
            sanitized = sanitize_error_text(str(exc).strip() or type(exc).__name__, all_secrets)
            errors.append(f"{spark_spec.name}: {sanitized}")
            reason_tag = "quota_exceeded" if is_quota else "error"
            logger(f"[OpenCELST] Provider '{spark_spec.name}' failed ({reason_tag}): {sanitized}")

    # Phase 2: Gemini single model with multi-key rotation (bounded budget)
    gem_result, gem_errors, gem_first_quota = await _try_gemini_rotated(
        gemini_keys=gemini_keys,
        gemini_model=gemini_model,
        prompt_text=prompt_text,
        system_text=system_text,
        keyframes_b64=keyframes_b64,
        parse_fn=parse_fn,
        temperature=temperature,
        all_secrets=all_secrets,
        rotator=active_rotator,
        logger=logger,
        per_key_timeout=75.0,
        max_total_sec=90.0,
    )
    if gem_result is not None:
        if errors:
            fallback_from = first_failed_provider
            fallback_reason = "quota_exceeded" if first_failed_is_quota else "provider_error"
            logger(
                f"[OpenCELST] Fallback succeeded via '{gem_result.provider}' "
                f"(from '{fallback_from}', reason={fallback_reason})"
            )
            return FailoverResult(
                raw_text=gem_result.raw_text,
                parsed=gem_result.parsed,
                provider=gem_result.provider,
                fallback_from=fallback_from,
                fallback_reason=fallback_reason,
                errors=errors + gem_result.errors,
            )
        return gem_result
    if gem_errors:
        errors.extend(gem_errors)
        if first_failed_provider is None:
            first_failed_provider = "gemini"
            first_failed_is_quota = gem_first_quota

    # Phase 3: Optional OpenAI-compat last resort
    if openai_spec is not None:
        try:
            raw = await call_openai_compat(
                openai_spec,
                prompt_text=prompt_text,
                system_text=system_text,
                temperature=temperature,
            )
            parsed = parse_fn(raw) if parse_fn is not None else None
            fallback_from: Optional[str] = None
            fallback_reason: Optional[str] = None
            if errors:
                fallback_from = first_failed_provider
                fallback_reason = "quota_exceeded" if first_failed_is_quota else "provider_error"
                logger(
                    f"[OpenCELST] Fallback succeeded via '{openai_spec.name}' "
                    f"(from '{fallback_from}', reason={fallback_reason})"
                )
            return FailoverResult(
                raw_text=raw,
                parsed=parsed,
                provider=openai_spec.name,
                fallback_from=fallback_from,
                fallback_reason=fallback_reason,
                errors=errors,
            )
        except Exception as exc:
            is_quota = exc.is_quota if isinstance(exc, ProviderCallError) else is_quota_error(None, str(exc))
            if first_failed_provider is None:
                first_failed_provider = openai_spec.name
                first_failed_is_quota = is_quota
            sanitized = sanitize_error_text(str(exc).strip() or type(exc).__name__, all_secrets)
            errors.append(f"{openai_spec.name}: {sanitized}")
            reason_tag = "quota_exceeded" if is_quota else "error"
            logger(f"[OpenCELST] Provider '{openai_spec.name}' failed ({reason_tag}): {sanitized}")

    raise AllProvidersFailedError(
        "所有大模型调用失败：" + " | ".join(errors),
        errors=errors,
    )


def _dedupe_str_list(items: Sequence[Any]) -> list[str]:
    out: list[str] = []
    seen: set[str] = set()
    for item in items:
        s = str(item or "").strip()
        if s and s not in seen:
            seen.add(s)
            out.append(s)
    return out


def combine_weighted_grade(
    gemini_parsed: Mapping[str, Any],
    spark_parsed: Mapping[str, Any],
    *,
    full_score: float,
    key_points: Sequence[str],
    gemini_weight: float = GEMINI_GRADE_WEIGHT,
    spark_weight: float = SPARK_GRADE_WEIGHT,
) -> dict[str, Any]:
    """合并 Gemini 与星火评分（默认 55% + 45%，按 0.5 刻度四舍五入）。"""
    g_score = float(gemini_parsed.get("score", 0.0) or 0.0)
    s_score = float(spark_parsed.get("score", 0.0) or 0.0)
    raw = g_score * gemini_weight + s_score * spark_weight
    max_score = max(0.0, float(full_score))
    clamped = min(max(raw, 0.0), max_score)
    final_score = math.floor(clamped * 2.0 + 0.5) / 2.0

    hit = _dedupe_str_list(
        list(gemini_parsed.get("hit") or []) + list(spark_parsed.get("hit") or [])
    )
    hit_set = set(hit)
    missed = [
        item
        for item in _dedupe_str_list(
            list(gemini_parsed.get("missed") or []) + list(spark_parsed.get("missed") or [])
        )
        if item not in hit_set
    ]
    if not missed and not hit and final_score == 0.0:
        missed = [str(k) for k in key_points]

    g_fb = str(gemini_parsed.get("feedback") or "").strip()
    s_fb = str(spark_parsed.get("feedback") or "").strip()
    feedback = g_fb or s_fb or "已按要点完成评估"
    return {
        "score": final_score,
        "hit": hit,
        "missed": missed,
        "feedback": feedback,
    }


async def grade_open_weighted(
    *,
    prompt_text: str,
    system_text: str,
    parse_fn: Callable[[str], dict[str, Any]],
    full_score: float,
    key_points: Sequence[str],
    temperature: float = 0.1,
    env: Optional[Mapping[str, str]] = None,
    log_fn: Optional[Callable[[str], None]] = None,
    rotator: Optional[GeminiKeyRotator] = None,
) -> WeightedGradeResult:
    """开放题加权评分：
    1. Gemini（多 Key 轮换）55% + 星火 Spark-X2.6-4B 45% 并行加权
    2. Gemini 全挂或未配置 -> 纯星火 100%
    3. 星火失败或未配置 -> 降级 Gemini 100%
    4. 两者均失败 -> 尝试可选 OpenAI 兼容最后兜底，否则抛 AllProvidersFailedError
    """
    source = os.environ if env is None else env
    gemini_keys = resolve_gemini_keys(source)
    gemini_model = str(source.get("GEMINI_MODEL", "") or "").strip() or DEFAULT_GEMINI_MODEL
    spark_spec = resolve_spark_provider(source)
    openai_spec = resolve_openai_compat_provider(source)

    if not gemini_keys and spark_spec is None and openai_spec is None:
        raise NoProvidersConfiguredError(
            "服务器尚未配置任何大模型 Key，请编辑 server/.env 填入 GEMINI_API_KEY / SPARK_API_KEY / LLM_API_KEY"
        )

    active_rotator = _DEFAULT_GEMINI_ROTATOR if rotator is None else rotator
    logger = log_fn or (lambda msg: print(msg, flush=True))
    all_secrets: list[str] = list(gemini_keys)
    if spark_spec is not None and spark_spec.api_key:
        all_secrets.append(spark_spec.api_key)
    if openai_spec is not None and openai_spec.api_key:
        all_secrets.append(openai_spec.api_key)

    async def _run_gemini() -> tuple[Optional[FailoverResult], list[str]]:
        if not gemini_keys:
            return None, []
        res, errs, _ = await _try_gemini_rotated(
            gemini_keys=gemini_keys,
            gemini_model=gemini_model,
            prompt_text=prompt_text,
            system_text=system_text,
            keyframes_b64=None,
            parse_fn=parse_fn,
            temperature=temperature,
            all_secrets=all_secrets,
            rotator=active_rotator,
            logger=logger,
            per_key_timeout=18.0,
            max_total_sec=22.0,
        )
        return res, errs

    async def _run_spark() -> tuple[Optional[dict[str, Any]], list[str]]:
        if spark_spec is None:
            return None, []
        try:
            raw = await call_openai_compat(
                spark_spec,
                prompt_text=prompt_text,
                system_text=system_text,
                temperature=temperature,
                timeout=35.0,
            )
            return parse_fn(raw), []
        except Exception as exc:
            is_quota = exc.is_quota if isinstance(exc, ProviderCallError) else is_quota_error(None, str(exc))
            sanitized = sanitize_error_text(str(exc).strip() or type(exc).__name__, all_secrets)
            reason_tag = "quota_exceeded" if is_quota else "error"
            logger(f"[OpenCELST] Provider '{spark_spec.name}' failed ({reason_tag}): {sanitized}")
            return None, [f"{spark_spec.name}: {sanitized}"]

    (gem_res, gem_errors), (spark_parsed, spark_errors) = await asyncio.gather(
        _run_gemini(),
        _run_spark(),
    )
    errors = list(gem_errors) + list(spark_errors)

    if gem_res is not None and spark_parsed is not None:
        gem_parsed = gem_res.parsed
        combined = combine_weighted_grade(
            gem_parsed,
            spark_parsed,
            full_score=full_score,
            key_points=key_points,
        )
        return WeightedGradeResult(
            score=combined["score"],
            hit=combined["hit"],
            missed=combined["missed"],
            feedback=combined["feedback"],
            provider="ensemble:gemini(55%)+spark(45%)",
            strategy="weighted_ensemble",
            weights={"gemini": GEMINI_GRADE_WEIGHT, "spark": SPARK_GRADE_WEIGHT},
            components={
                "gemini": {"provider": gem_res.provider, "score": float(gem_parsed.get("score", 0.0) or 0.0)},
                "spark": {"provider": spark_spec.name, "score": float(spark_parsed.get("score", 0.0) or 0.0)},
            },
            errors=errors,
        )

    if spark_parsed is not None and spark_spec is not None:
        return WeightedGradeResult(
            score=float(spark_parsed["score"]),
            hit=list(spark_parsed.get("hit") or []),
            missed=list(spark_parsed.get("missed") or []),
            feedback=str(spark_parsed.get("feedback") or "已按要点完成评估"),
            provider=spark_spec.name,
            strategy="spark_only_fallback",
            weights={"gemini": 0.0, "spark": 1.0},
            components={
                "spark": {"provider": spark_spec.name, "score": float(spark_parsed.get("score", 0.0) or 0.0)},
            },
            errors=errors,
        )

    if gem_res is not None:
        gem_parsed = gem_res.parsed
        return WeightedGradeResult(
            score=float(gem_parsed["score"]),
            hit=list(gem_parsed.get("hit") or []),
            missed=list(gem_parsed.get("missed") or []),
            feedback=str(gem_parsed.get("feedback") or "已按要点完成评估"),
            provider="gemini",
            strategy="gemini_only_degraded",
            weights={"gemini": 1.0, "spark": 0.0},
            components={
                "gemini": {"provider": gem_res.provider, "score": float(gem_parsed.get("score", 0.0) or 0.0)},
            },
            errors=errors,
        )

    if openai_spec is not None:
        try:
            raw = await call_openai_compat(
                openai_spec,
                prompt_text=prompt_text,
                system_text=system_text,
                temperature=temperature,
            )
            parsed = parse_fn(raw)
            return WeightedGradeResult(
                score=float(parsed["score"]),
                hit=list(parsed.get("hit") or []),
                missed=list(parsed.get("missed") or []),
                feedback=str(parsed.get("feedback") or "已按要点完成评估"),
                provider=openai_spec.name,
                strategy="openai_last_resort",
                weights={"gemini": 0.0, "spark": 0.0},
                components={
                    "openai": {"provider": openai_spec.name, "score": float(parsed.get("score", 0.0) or 0.0)},
                },
                errors=errors,
            )
        except Exception as exc:
            sanitized = sanitize_error_text(str(exc).strip() or type(exc).__name__, all_secrets)
            errors.append(f"{openai_spec.name}: {sanitized}")

    raise AllProvidersFailedError(
        "所有大模型判分失败：" + " | ".join(errors),
        errors=errors,
    )
