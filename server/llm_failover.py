#!/usr/bin/env python3
"""OpenCELST 后端多供应商大模型容灾调度、动态模型探测与加权评分器（纯标准库 + 延迟导入 httpx）。

默认优先级规则（出题与评分统一顺序，可通过 LLM_GENERATION_ORDER / LLM_GRADING_ORDER 调整）：
  1. 讯飞星火 spark-x2.6-4b（主引擎，lowercase_retry 兼容大写覆写）
  2. CoArena（OpenAI 兼容，https://coarena.ai/api/v1，默认 auto 动态探测可用模型，备用）
  3. Google Gemini（单模型多 Key 自动轮换 + 429 冷却，第三兜底）
  4. 通过 LLM_EXTRA_PROVIDERS / LLM_PROVIDERS_JSON 动态接入的扩展供应商
  5. 可选通用 OpenAI 兼容兜底（LLM_BASE_URL + LLM_API_KEY）

安全性：
  - 所有凭证仅从环境变量读取，绝不硬编码
  - Gemini Key 通过 `x-goog-api-key` 请求头传递，不拼接在 URL 查询参数中
  - 所有异常信息与日志输出均自动脱敏（替换所有已知密钥、Bearer Token、coa_/ak_/sk_/AIza 前缀及查询参数密钥）
"""
from __future__ import annotations

import argparse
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
DEFAULT_SPARK_MODEL = "spark-x2.6-4b"
DEFAULT_SPARK_MAX_TOKENS = 8192
DEFAULT_COARENA_BASE_URL = "https://coarena.ai/api/v1"
DEFAULT_COARENA_MODEL = "auto"
DEFAULT_COARENA_MAX_TOKENS = 8192

DEFAULT_MODEL_DISCOVERY_TTL_SEC = 300.0
DEFAULT_EMPTY_DISCOVERY_TTL_SEC = 30.0
DEFAULT_MODEL_COOLDOWN_SEC = 300.0

GEMINI_GRADE_WEIGHT = 0.55
SPARK_GRADE_WEIGHT = 0.45
DEFAULT_GEMINI_QUOTA_COOLDOWN_SEC = 60.0

_DEFAULT_PROVIDER_ORDER = ("spark", "coarena", "gemini", "openai")

_EXTRA_SECRET_PATTERNS = (
    re.compile(r"\bcoa_[0-9A-Za-z\-_]{8,}"),
    re.compile(r"\bak-[0-9A-Za-z\-_]{8,}"),
    re.compile(r"\bsk-[0-9A-Za-z\-_]{8,}"),
    re.compile(r"\bAIza[0-9A-Za-z\-_]{10,}"),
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

_MODEL_RANK_KEYWORDS = (
    "claude-fable",
    "claude-sonnet",
    "gemini-2.5-flash",
    "gemini-3",
    "gemini-4",
    "gemini-",
    "gpt-",
    "deepseek",
    "qwen",
    "kimi",
    "minimax",
    "glm",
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
    provider_id: str = ""
    candidate_models: tuple[str, ...] = ()
    auto_discover_models: bool = False
    lowercase_retry: bool = False
    disable_thinking: bool = False
    thinking_level: str = ""
    extra_headers: tuple[tuple[str, str], ...] = ()


@dataclass(frozen=True)
class OpenAICompatPreset:
    provider_id: str
    env_prefix: str
    default_base_url: str
    default_model: str
    default_max_tokens: Optional[int] = None
    key_aliases: tuple[str, ...] = ()
    display_prefix: str = ""
    auto_discover_models: bool = False
    lowercase_retry: bool = False
    disable_thinking: bool = False
    require_explicit_base_url: bool = False


BUILTIN_OPENAI_PRESETS: dict[str, OpenAICompatPreset] = {
    "spark": OpenAICompatPreset(
        provider_id="spark",
        env_prefix="SPARK",
        default_base_url=DEFAULT_SPARK_BASE_URL,
        default_model=DEFAULT_SPARK_MODEL,
        default_max_tokens=DEFAULT_SPARK_MAX_TOKENS,
        key_aliases=("SPARK_API_PASSWORD",),
        display_prefix="spark",
        auto_discover_models=False,
        lowercase_retry=True,
        disable_thinking=True,
    ),
    "coarena": OpenAICompatPreset(
        provider_id="coarena",
        env_prefix="COARENA",
        default_base_url=DEFAULT_COARENA_BASE_URL,
        default_model=DEFAULT_COARENA_MODEL,
        default_max_tokens=DEFAULT_COARENA_MAX_TOKENS,
        display_prefix="coarena",
        auto_discover_models=True,
        lowercase_retry=False,
    ),
    "openai": OpenAICompatPreset(
        provider_id="openai",
        env_prefix="LLM",
        default_base_url="",
        default_model=DEFAULT_LLM_MODEL,
        default_max_tokens=None,
        display_prefix="openai_compat",
        auto_discover_models=False,
        lowercase_retry=False,
        require_explicit_base_url=True,
    ),
}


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
    strategy: str  # "weighted_ensemble" | "spark_only_fallback" | "gemini_only_degraded" | "openai_last_resort" | "<provider_id>_fallback"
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
    """单个大模型调用失败（附带 HTTP 状态码、错误码及分类标记）。"""

    def __init__(
        self,
        message: str,
        *,
        provider: str,
        status_code: Optional[int] = None,
        is_quota: bool = False,
        error_code: str = "",
        switched_off: bool = False,
        model_unavailable: bool = False,
    ) -> None:
        super().__init__(message)
        self.provider = provider
        self.status_code = status_code
        self.is_quota = is_quota
        self.error_code = error_code
        self.switched_off = switched_off
        self.model_unavailable = model_unavailable


class GeminiKeyRotator:
    """多 Key 轮询与配额冷却器（Gemini 及其他多 Key 供应商共用）。"""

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


KeyRotator = GeminiKeyRotator

_DEFAULT_GEMINI_ROTATOR = GeminiKeyRotator()
_PROVIDER_ROTATORS: dict[str, GeminiKeyRotator] = {}
_MODEL_DISCOVERY_CACHE: dict[str, tuple[float, dict[str, Any]]] = {}
_MODEL_COOLDOWN_UNTIL: dict[tuple[str, str], float] = {}


def reset_gemini_rotator() -> None:
    """重置全局 Gemini 轮询与冷却状态（主要供单元测试使用）。"""
    _DEFAULT_GEMINI_ROTATOR.reset()


def reset_provider_caches() -> None:
    """重置全部供应商轮询器、模型发现缓存与坏模型冷却状态（供单元测试使用）。"""
    _DEFAULT_GEMINI_ROTATOR.reset()
    for rot in _PROVIDER_ROTATORS.values():
        rot.reset()
    _PROVIDER_ROTATORS.clear()
    _MODEL_DISCOVERY_CACHE.clear()
    _MODEL_COOLDOWN_UNTIL.clear()


def _get_provider_rotator(provider_id: str) -> GeminiKeyRotator:
    pid = (provider_id or "").strip().lower() or "default"
    if pid == "gemini":
        return _DEFAULT_GEMINI_ROTATOR
    rot = _PROVIDER_ROTATORS.get(pid)
    if rot is None:
        rot = GeminiKeyRotator()
        _PROVIDER_ROTATORS[pid] = rot
    return rot


def _mark_model_cooldown(provider_id: str, model: str, *, cooldown_sec: float = DEFAULT_MODEL_COOLDOWN_SEC) -> None:
    pid = (provider_id or "").strip().lower()
    mod = (model or "").strip()
    if pid and mod:
        _MODEL_COOLDOWN_UNTIL[(pid, mod)] = time.monotonic() + cooldown_sec


def _is_model_cooling_down(provider_id: str, model: str) -> bool:
    until = _MODEL_COOLDOWN_UNTIL.get(((provider_id or "").strip().lower(), (model or "").strip()))
    if until is None:
        return False
    return time.monotonic() < until


def _extract_error_code(body_text: str) -> str:
    raw = (body_text or "").strip()
    if not raw.startswith("{"):
        return ""
    try:
        obj = json.loads(raw)
    except Exception:
        return ""
    if not isinstance(obj, dict):
        return ""
    err = obj.get("error")
    if isinstance(err, dict):
        code = err.get("code") or err.get("type") or err.get("status")
        return str(code or "").strip()
    return str(obj.get("code") or "").strip()


def is_quota_error(status_code: Optional[int], body_text: str) -> bool:
    """判断错误是否属于额度耗尽 / 频率限制（429 / RESOURCE_EXHAUSTED / quota 等）。"""
    if status_code == 429:
        return True
    lower = (body_text or "").lower()
    return any(pat in lower for pat in _QUOTA_PATTERNS)


def is_model_api_off_error(
    status_code: Optional[int],
    body_text: str,
    headers: Optional[Mapping[str, Any]] = None,
) -> bool:
    """判断错误是否属于供应商全局关停（如 CoArena model_api_off / x-coarena-model-api: switched-off）。"""
    del status_code
    if headers:
        for k, v in headers.items():
            if str(k).lower() == "x-coarena-model-api" and "switched-off" in str(v or "").lower():
                return True
    lower = (body_text or "").lower()
    return any(pat in lower for pat in _MODEL_API_OFF_PATTERNS)


def is_model_unavailable_error(status_code: Optional[int], body_text: str) -> bool:
    """判断错误是否属于单个模型不可用/需付费/已下线（可继续尝试同供应商其他模型）。"""
    if status_code in (402, 404):
        return True
    lower = (body_text or "").lower()
    return any(pat in lower for pat in _MODEL_UNAVAILABLE_PATTERNS)


def sanitize_error_text(text: str, secrets: Sequence[str] = ()) -> str:
    """移除错误文本中的密钥、Bearer Token、已知前缀凭证与 URL 查询参数凭证并截断。"""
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


def _compact_provider_error(
    status_code: Optional[int],
    body_text: str,
    secrets: Sequence[str] = (),
) -> str:
    """Condense verbose JSON API errors (e.g. Google/OpenAI/CoArena) into a concise string."""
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
    """去除 Spark-X2.6 等推理模型可能输出的 <think>...</think> 思考块（含未闭合尾部）。"""
    cleaned = re.sub(r"<think>[\s\S]*?</think>", "", str(text or ""), flags=re.IGNORECASE)
    cleaned = re.sub(r"<think>[\s\S]*?(?=\{|$)", "", cleaned, flags=re.IGNORECASE)
    return cleaned


def default_gemini_thinking_level(model: str, env: Optional[Mapping[str, str]] = None) -> str:
    """解析 Gemini 思考强度（Gemini 3/4 默认 LOW，避免默认 HIGH 引发超时；可通过 GEMINI_THINKING_LEVEL 覆盖）。"""
    source = os.environ if env is None else env
    raw = str(source.get("GEMINI_THINKING_LEVEL", "") or "").strip()
    if raw:
        if raw.lower() in ("none", "off", "default"):
            return ""
        return raw.upper()
    if str(model or "").strip().lower().startswith(("gemini-4", "gemini-3")):
        return "LOW"
    return ""


def _parse_max_tokens(raw_value: Any, default: Optional[int] = None) -> Optional[int]:
    cleaned = str(raw_value or "").strip()
    if not cleaned:
        return default
    try:
        val = int(cleaned)
    except ValueError:
        return default
    return None if val <= 0 else val


def _parse_bool(raw_value: Any, default: bool = False) -> bool:
    if isinstance(raw_value, bool):
        return raw_value
    cleaned = str(raw_value or "").strip().lower()
    if not cleaned:
        return default
    if cleaned in ("1", "true", "yes", "on"):
        return True
    if cleaned in ("0", "false", "no", "off"):
        return False
    return default


def _parse_csv_list(raw_value: Any) -> list[str]:
    if isinstance(raw_value, (list, tuple)):
        items = [str(x or "").strip() for x in raw_value]
    else:
        raw = str(raw_value or "").strip()
        items = [piece.strip() for piece in re.split(r"[\s,;]+", raw)] if raw else []
    deduped: list[str] = []
    seen: set[str] = set()
    for item in items:
        if item and item not in seen:
            seen.add(item)
            deduped.append(item)
    return deduped


def _normalize_provider_id(raw_id: str) -> str:
    return re.sub(r"[^a-z0-9_-]", "", str(raw_id or "").strip().lower())


def _env_prefix_for_provider_id(provider_id: str) -> str:
    return re.sub(r"[^A-Z0-9]", "_", provider_id.upper()).strip("_")


def resolve_indexed_keys(
    prefix: str,
    env: Optional[Mapping[str, str]] = None,
    *,
    aliases: Sequence[str] = (),
    strip_bearer: bool = False,
) -> list[str]:
    """按顺序收集并去重任意供应商前缀的多把 API Key。

    收集顺序：
      1. <PREFIX>_API_KEY
      2. aliases（如 SPARK_API_PASSWORD）
      3. <PREFIX>_API_KEY_2, <PREFIX>_API_KEY_3, ...（按数字下标升序）
      4. <PREFIX>_API_KEYS（支持逗号、分号、空白分隔）
    """
    source = os.environ if env is None else env
    candidates: list[str] = []

    def _clean(val: str) -> str:
        text = str(val or "").strip()
        return normalize_bearer_token(text) if strip_bearer else text

    primary = _clean(str(source.get(f"{prefix}_API_KEY", "") or ""))
    if primary:
        candidates.append(primary)

    for alias in aliases:
        alias_val = _clean(str(source.get(alias, "") or ""))
        if alias_val:
            candidates.append(alias_val)

    indexed_re = re.compile(rf"^{re.escape(prefix)}_API_KEY_(\d+)$")
    indexed: list[tuple[int, str]] = []
    for k, v in source.items():
        m = indexed_re.match(str(k))
        if m:
            val = _clean(str(v or ""))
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

    deduped: list[str] = []
    seen: set[str] = set()
    for key in candidates:
        if key not in seen:
            seen.add(key)
            deduped.append(key)
    return deduped


def resolve_gemini_keys(env: Optional[Mapping[str, str]] = None) -> list[str]:
    """按顺序收集并去重所有 Gemini API Key。"""
    return resolve_indexed_keys("GEMINI", env)


def resolve_gemini_providers(env: Optional[Mapping[str, str]] = None) -> list[ProviderSpec]:
    """解析全部已配置的 Gemini 提供方条目（单模型多 Key）。"""
    source = os.environ if env is None else env
    keys = resolve_gemini_keys(source)
    if not keys:
        return []
    gemini_model = str(source.get("GEMINI_MODEL", "") or "").strip() or DEFAULT_GEMINI_MODEL
    thinking_level = default_gemini_thinking_level(gemini_model, source)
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
                provider_id="gemini",
                thinking_level=thinking_level,
            )
        )
    return out


def _build_openai_specs_from_preset(
    preset: OpenAICompatPreset,
    env: Optional[Mapping[str, str]] = None,
) -> list[ProviderSpec]:
    source = os.environ if env is None else env
    prefix = preset.env_prefix
    base_url = str(source.get(f"{prefix}_BASE_URL", "") or "").strip() or preset.default_base_url
    if preset.require_explicit_base_url and not base_url:
        return []
    if not base_url:
        return []
    keys = resolve_indexed_keys(
        prefix,
        source,
        aliases=preset.key_aliases,
        strip_bearer=True,
    )
    if not keys:
        return []

    raw_model = str(source.get(f"{prefix}_MODEL", "") or "").strip()
    candidate_models = _parse_csv_list(source.get(f"{prefix}_MODELS", ""))
    model = raw_model or (candidate_models[0] if candidate_models else preset.default_model)
    max_tokens = _parse_max_tokens(source.get(f"{prefix}_MAX_TOKENS", ""), default=preset.default_max_tokens)
    auto_discover = _parse_bool(
        source.get(f"{prefix}_AUTO_DISCOVER", ""),
        default=preset.auto_discover_models or model.lower() == "auto",
    )
    raw_enable_thinking = str(source.get(f"{prefix}_ENABLE_THINKING", "") or "").strip()
    if raw_enable_thinking:
        disable_thinking = not _parse_bool(raw_enable_thinking, default=not preset.disable_thinking)
    else:
        disable_thinking = _parse_bool(
            source.get(f"{prefix}_DISABLE_THINKING", ""),
            default=preset.disable_thinking,
        )
    display_prefix = preset.display_prefix or preset.provider_id
    single = len(keys) == 1
    out: list[ProviderSpec] = []
    for idx, key in enumerate(keys, 1):
        base_name = f"{preset.provider_id}:{model}"
        name = base_name if single else f"{preset.provider_id}#{idx}:{model}"
        out.append(
            ProviderSpec(
                name=name,
                display=f"{display_prefix} ({model})",
                kind="openai_compat",
                api_key=key,
                model=model,
                base_url=base_url,
                max_tokens=max_tokens,
                provider_id=preset.provider_id,
                candidate_models=tuple(candidate_models),
                auto_discover_models=auto_discover,
                lowercase_retry=preset.lowercase_retry,
                disable_thinking=disable_thinking,
            )
        )
    return out


def resolve_spark_provider(env: Optional[Mapping[str, str]] = None) -> Optional[ProviderSpec]:
    """解析讯飞星火 Spark-X2.6-4B 提供方（返回首把 Key）。"""
    specs = _build_openai_specs_from_preset(BUILTIN_OPENAI_PRESETS["spark"], env)
    return specs[0] if specs else None


def resolve_spark_providers(env: Optional[Mapping[str, str]] = None) -> list[ProviderSpec]:
    """解析全部讯飞星火提供方条目（支持多 Key）。"""
    return _build_openai_specs_from_preset(BUILTIN_OPENAI_PRESETS["spark"], env)


def resolve_coarena_providers(env: Optional[Mapping[str, str]] = None) -> list[ProviderSpec]:
    """解析全部 CoArena 提供方条目（支持多 Key 与 auto 模型探测）。"""
    return _build_openai_specs_from_preset(BUILTIN_OPENAI_PRESETS["coarena"], env)


def resolve_coarena_provider(env: Optional[Mapping[str, str]] = None) -> Optional[ProviderSpec]:
    """解析 CoArena 提供方（返回首把 Key）。"""
    specs = resolve_coarena_providers(env)
    return specs[0] if specs else None


def resolve_openai_compat_provider(env: Optional[Mapping[str, str]] = None) -> Optional[ProviderSpec]:
    """解析可选的通用 OpenAI 兼容兜底接口（返回首把 Key）。"""
    specs = _build_openai_specs_from_preset(BUILTIN_OPENAI_PRESETS["openai"], env)
    return specs[0] if specs else None


def resolve_openai_compat_providers(env: Optional[Mapping[str, str]] = None) -> list[ProviderSpec]:
    """解析全部通用 OpenAI 兼容兜底接口条目。"""
    return _build_openai_specs_from_preset(BUILTIN_OPENAI_PRESETS["openai"], env)


def _resolve_extra_env_providers(env: Optional[Mapping[str, str]] = None) -> dict[str, list[ProviderSpec]]:
    source = os.environ if env is None else env
    out: dict[str, list[ProviderSpec]] = {}

    extra_ids = _parse_csv_list(source.get("LLM_EXTRA_PROVIDERS", ""))
    for raw_pid in extra_ids:
        pid = _normalize_provider_id(raw_pid)
        if not pid or pid in BUILTIN_OPENAI_PRESETS or pid == "gemini" or pid in out:
            continue
        prefix = _env_prefix_for_provider_id(pid)
        if not prefix:
            continue
        preset = OpenAICompatPreset(
            provider_id=pid,
            env_prefix=prefix,
            default_base_url="",
            default_model="auto",
            default_max_tokens=None,
            display_prefix=pid,
            auto_discover_models=False,
            lowercase_retry=False,
            require_explicit_base_url=True,
        )
        specs = _build_openai_specs_from_preset(preset, source)
        if specs:
            out[pid] = specs

    return out


def _resolve_json_providers(env: Optional[Mapping[str, str]] = None) -> dict[str, list[ProviderSpec]]:
    source = os.environ if env is None else env
    raw_json = str(source.get("LLM_PROVIDERS_JSON", "") or "").strip()
    if not raw_json:
        return {}
    try:
        items = json.loads(raw_json)
    except Exception:
        return {}
    if not isinstance(items, list):
        return {}

    out: dict[str, list[ProviderSpec]] = {}
    for entry in items:
        if not isinstance(entry, dict):
            continue
        pid = _normalize_provider_id(str(entry.get("id") or ""))
        if not pid:
            continue
        kind = str(entry.get("kind") or "openai_compat").strip().lower()
        if kind not in ("openai_compat", "gemini"):
            kind = "openai_compat"
        base_url = str(entry.get("base_url") or "").strip()
        if kind == "openai_compat" and not base_url:
            continue

        keys: list[str] = []
        raw_api_key = entry.get("api_key")
        if raw_api_key:
            keys.append(normalize_bearer_token(str(raw_api_key)))
        raw_api_key_env = str(entry.get("api_key_env") or "").strip()
        if raw_api_key_env:
            env_val = str(source.get(raw_api_key_env, "") or "").strip()
            if env_val:
                keys.append(normalize_bearer_token(env_val))
        raw_api_keys = entry.get("api_keys")
        if isinstance(raw_api_keys, list):
            for k in raw_api_keys:
                tk = normalize_bearer_token(str(k or ""))
                if tk:
                    keys.append(tk)
        deduped_keys: list[str] = []
        seen_keys: set[str] = set()
        for k in keys:
            if k and k not in seen_keys:
                seen_keys.add(k)
                deduped_keys.append(k)
        if not deduped_keys:
            continue

        candidate_models = _parse_csv_list(entry.get("models") or ())
        model = str(entry.get("model") or "").strip() or (
            candidate_models[0] if candidate_models else (DEFAULT_GEMINI_MODEL if kind == "gemini" else "auto")
        )
        max_tokens = _parse_max_tokens(entry.get("max_tokens"), default=None)
        auto_discover = _parse_bool(
            entry.get("auto_discover_models"),
            default=(kind == "openai_compat" and model.lower() == "auto"),
        )
        headers_raw = entry.get("headers")
        extra_headers: list[tuple[str, str]] = []
        if isinstance(headers_raw, dict):
            for hk, hv in headers_raw.items():
                hk_s = str(hk or "").strip()
                hv_s = str(hv or "").strip()
                if hk_s and hv_s:
                    extra_headers.append((hk_s, hv_s))

        raw_thinking_level = entry.get("thinking_level")
        if kind == "gemini":
            if raw_thinking_level is not None and str(raw_thinking_level).strip():
                tl_val = str(raw_thinking_level).strip()
                entry_thinking_level = "" if tl_val.lower() in ("none", "off", "default") else tl_val.upper()
            else:
                entry_thinking_level = default_gemini_thinking_level(model, source)
        else:
            entry_thinking_level = ""

        single = len(deduped_keys) == 1
        specs: list[ProviderSpec] = []
        for idx, key in enumerate(deduped_keys, 1):
            base_name = f"{pid}:{model}" if kind == "openai_compat" else pid
            name = base_name if single else (f"{pid}#{idx}:{model}" if kind == "openai_compat" else f"{pid}#{idx}")
            specs.append(
                ProviderSpec(
                    name=name,
                    display=f"{pid} ({model})",
                    kind=kind,
                    api_key=key,
                    model=model,
                    base_url=base_url,
                    max_tokens=max_tokens,
                    provider_id=pid,
                    candidate_models=tuple(candidate_models),
                    auto_discover_models=auto_discover,
                    lowercase_retry=_parse_bool(entry.get("lowercase_retry"), default=False),
                    disable_thinking=_parse_bool(entry.get("disable_thinking"), default=False),
                    thinking_level=entry_thinking_level,
                    extra_headers=tuple(extra_headers),
                )
            )
        out[pid] = specs

    return out


def _collect_all_provider_groups(env: Optional[Mapping[str, str]] = None) -> tuple[dict[str, list[ProviderSpec]], list[str]]:
    source = os.environ if env is None else env
    groups: dict[str, list[ProviderSpec]] = {}

    spark_specs = resolve_spark_providers(source)
    if spark_specs:
        groups["spark"] = spark_specs

    coarena_specs = resolve_coarena_providers(source)
    if coarena_specs:
        groups["coarena"] = coarena_specs

    gemini_specs = resolve_gemini_providers(source)
    if gemini_specs:
        groups["gemini"] = gemini_specs

    extra_env_groups = _resolve_extra_env_providers(source)
    extra_order: list[str] = []
    for pid, specs in extra_env_groups.items():
        groups[pid] = specs
        if pid not in extra_order:
            extra_order.append(pid)

    json_groups = _resolve_json_providers(source)
    for pid, specs in json_groups.items():
        groups[pid] = specs
        if pid not in _DEFAULT_PROVIDER_ORDER and pid not in extra_order:
            extra_order.append(pid)

    openai_specs = resolve_openai_compat_providers(source)
    if openai_specs and "openai" not in json_groups:
        groups["openai"] = openai_specs

    default_order = ["spark", "coarena", "gemini", *extra_order, "openai"]
    return groups, default_order


def resolve_provider_chain(
    env: Optional[Mapping[str, str]] = None,
    *,
    order_env_key: str = "LLM_GENERATION_ORDER",
) -> list[list[ProviderSpec]]:
    """按优先级分组解析全部已配置供应商（每组内为同一供应商的多 Key 列表）。

    默认顺序：spark -> coarena -> gemini -> <extra providers> -> openai。
    若设置 env[order_env_key]（如 "coarena,spark,gemini"），则优先按该顺序排列，
    其余已配置供应商仍按默认顺序追加在末尾。
    """
    source = os.environ if env is None else env
    groups, default_order = _collect_all_provider_groups(source)
    if not groups:
        return []

    raw_order = _parse_csv_list(source.get(order_env_key, ""))
    ordered_ids: list[str] = []
    seen: set[str] = set()
    for raw_pid in raw_order:
        pid = _normalize_provider_id(raw_pid)
        if pid and pid in groups and pid not in seen:
            seen.add(pid)
            ordered_ids.append(pid)
    for pid in default_order:
        if pid in groups and pid not in seen:
            seen.add(pid)
            ordered_ids.append(pid)

    return [groups[pid] for pid in ordered_ids]


def resolve_providers(env: Optional[Mapping[str, str]] = None) -> list[ProviderSpec]:
    """按优先级解析当前环境变量中已配置的大模型提供方列表（扁平）。"""
    out: list[ProviderSpec] = []
    for group in resolve_provider_chain(env):
        out.extend(group)
    return out


def active_provider_labels(env: Optional[Mapping[str, str]] = None) -> list[str]:
    """返回供 /health 展示的已启用大模型标签列表（不含任何密钥）。"""
    labels: list[str] = []
    for group in resolve_provider_chain(env):
        first = group[0]
        if len(group) == 1:
            labels.append(first.display)
        else:
            labels.append(f"{first.display} x{len(group)}")
    return labels


def _compact_group_label(group: Sequence[ProviderSpec]) -> str:
    first = group[0]
    pid = first.provider_id or first.kind
    return f"{pid}({first.model})"


def describe_generation_strategy(env: Optional[Mapping[str, str]] = None) -> str:
    """生成供 /health 展示的出题策略字符串。"""
    chain = resolve_provider_chain(env, order_env_key="LLM_GENERATION_ORDER")
    if not chain:
        return "none"
    return " -> ".join(_compact_group_label(group) for group in chain)


def describe_grading_strategy(env: Optional[Mapping[str, str]] = None) -> str:
    """生成供 /health 展示的评分策略字符串（默认顺序：spark -> coarena -> gemini -> 扩展 -> openai）。"""
    chain = resolve_provider_chain(env, order_env_key="LLM_GRADING_ORDER")
    if not chain:
        return "none"
    return " -> ".join(_compact_group_label(group) for group in chain)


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


def _lower_headers(headers: Any) -> dict[str, str]:
    if not headers or not hasattr(headers, "items"):
        return {}
    return {str(k).lower(): str(v) for k, v in headers.items()}


def _is_model_free(item: Mapping[str, Any]) -> bool:
    mid = str(item.get("id") or "").lower()
    if mid.endswith(":free") or ":free" in mid:
        return True
    pricing = item.get("pricing")
    if pricing is None:
        return False
    if not isinstance(pricing, Mapping):
        return False
    prompt_p = pricing.get("prompt")
    comp_p = pricing.get("completion")
    if prompt_p is None and comp_p is None:
        return False
    try:
        return float(prompt_p or 0) == 0.0 and float(comp_p or 0) == 0.0
    except (TypeError, ValueError):
        return False


def _model_rank_score(item: Mapping[str, Any]) -> tuple[int, int, str]:
    mid = str(item.get("id") or "").strip()
    lower = mid.lower()
    # Prefer free models first when pricing metadata marks them free
    free_tier = 0 if _is_model_free(item) else 1
    rank_idx = len(_MODEL_RANK_KEYWORDS)
    for idx, kw in enumerate(_MODEL_RANK_KEYWORDS):
        if kw in lower:
            rank_idx = idx
            break
    return (free_tier, rank_idx, mid)


def rank_discovered_models(models_data: Sequence[Mapping[str, Any]]) -> list[str]:
    """从 /models 响应的 data 数组中提取并排序适合 JSON 出题/评分的模型 ID。"""
    valid: list[Mapping[str, Any]] = []
    seen: set[str] = set()
    for item in models_data:
        if not isinstance(item, Mapping):
            continue
        mid = str(item.get("id") or "").strip()
        if not mid or mid in seen:
            continue
        seen.add(mid)
        valid.append(item)
    valid.sort(key=_model_rank_score)
    return [str(item.get("id") or "").strip() for item in valid]


def _models_endpoint_url(base_url: str) -> str:
    url = str(base_url or "").strip().rstrip("/")
    if url.endswith("/chat/completions"):
        url = url[: -len("/chat/completions")].rstrip("/")
    if not url.endswith("/models"):
        url += "/models"
    return url


async def discover_openai_models(
    spec: ProviderSpec,
    *,
    timeout: float = 15.0,
    force_refresh: bool = False,
) -> dict[str, Any]:
    """探测 OpenAI 兼容供应商的 /models 列表，支持缓存与 CoArena switched-off 检测。"""
    import httpx  # lazy import so pure-stdlib unit tests can mock httpx

    cache_key = f"{spec.provider_id or spec.name}:{_models_endpoint_url(spec.base_url)}"
    now = time.monotonic()
    if not force_refresh:
        cached = _MODEL_DISCOVERY_CACHE.get(cache_key)
        if cached is not None and now < cached[0]:
            return dict(cached[1])

    url = _models_endpoint_url(spec.base_url)
    headers: dict[str, str] = {"Accept": "application/json"}
    token = normalize_bearer_token(spec.api_key)
    if token:
        headers["Authorization"] = f"Bearer {token}"
    for hk, hv in spec.extra_headers:
        headers[hk] = hv

    client_timeout = _build_httpx_timeout(httpx, read=timeout, connect=10.0)
    try:
        async with httpx.AsyncClient(timeout=client_timeout) as client:
            r = await client.get(url, headers=headers)
    except Exception as exc:
        err = sanitize_error_text(str(exc).strip() or type(exc).__name__, (spec.api_key,))
        result = {
            "ok": False,
            "switched_off": False,
            "status_code": None,
            "models": [],
            "error": err,
        }
        _MODEL_DISCOVERY_CACHE[cache_key] = (now + DEFAULT_EMPTY_DISCOVERY_TTL_SEC, result)
        return dict(result)

    resp_headers = _lower_headers(getattr(r, "headers", None))
    body_text = r.text or ""
    if is_model_api_off_error(r.status_code, body_text, resp_headers):
        api_hdr = resp_headers.get("x-coarena-model-api", "")
        reason = (
            f"Model API is switched-off (x-coarena-model-api: {api_hdr})"
            if api_hdr
            else _compact_provider_error(r.status_code, body_text, (spec.api_key,))
        )
        result = {
            "ok": False,
            "switched_off": True,
            "status_code": r.status_code,
            "models": [],
            "error": sanitize_error_text(reason, (spec.api_key,)),
        }
        _MODEL_DISCOVERY_CACHE[cache_key] = (now + DEFAULT_EMPTY_DISCOVERY_TTL_SEC, result)
        return dict(result)

    if r.status_code >= 400:
        result = {
            "ok": False,
            "switched_off": False,
            "status_code": r.status_code,
            "models": [],
            "error": _compact_provider_error(r.status_code, body_text, (spec.api_key,)),
        }
        _MODEL_DISCOVERY_CACHE[cache_key] = (now + DEFAULT_EMPTY_DISCOVERY_TTL_SEC, result)
        return dict(result)

    try:
        data = r.json()
    except Exception as exc:
        result = {
            "ok": False,
            "switched_off": False,
            "status_code": r.status_code,
            "models": [],
            "error": sanitize_error_text(f"invalid /models JSON: {exc}", (spec.api_key,)),
        }
        _MODEL_DISCOVERY_CACHE[cache_key] = (now + DEFAULT_EMPTY_DISCOVERY_TTL_SEC, result)
        return dict(result)

    items = data.get("data") if isinstance(data, Mapping) else (data if isinstance(data, list) else [])
    if not isinstance(items, list):
        items = []
    ranked = rank_discovered_models(items)
    ttl = DEFAULT_MODEL_DISCOVERY_TTL_SEC if ranked else DEFAULT_EMPTY_DISCOVERY_TTL_SEC
    result = {
        "ok": bool(ranked),
        "switched_off": False,
        "status_code": r.status_code,
        "models": ranked,
        "error": "" if ranked else "empty /models list",
    }
    _MODEL_DISCOVERY_CACHE[cache_key] = (now + ttl, result)
    return dict(result)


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


def _emit_llm_stream_progress(
    buf_text: str,
    on_progress: Optional[Callable[[float, str], None]],
    *,
    last_emit_len: int,
    last_stage: str,
    provider_label: str = "",
) -> tuple[int, str]:
    if on_progress is None:
        return last_emit_len, last_stage
    cur_len = len(buf_text)
    stage = last_stage
    lower = buf_text.lower()
    if '"dialoguelines"' in lower or '"dialogue_lines"' in lower:
        stage = "正在生成对话台词..."
    elif '"partc"' in lower or '"part_c"' in lower:
        stage = "正在命制 Part C 故事复述..."
    elif '"fiveanswers"' in lower or '"five_answers"' in lower:
        stage = "正在命制 Part B 五答..."
    elif '"threequestions"' in lower or '"three_questions"' in lower:
        stage = "正在命制 Part B 三问..."
    elif '"partb"' in lower or '"part_b"' in lower:
        stage = "正在命制 Part B 角色扮演..."
    elif '"parta"' in lower or '"part_a"' in lower:
        stage = "正在命制 Part A 模仿朗读..."
    elif not stage:
        stage = f"正在等待 {provider_label} 输出剧本..." if provider_label else "正在生成剧本..."
    if stage != last_stage or (cur_len - last_emit_len) >= 180:
        frac = max(0.06, min(0.92, cur_len / 5200.0))
        try:
            on_progress(frac, stage)
        except asyncio.CancelledError:
            raise
        except Exception:
            pass
        return cur_len, stage
    return last_emit_len, last_stage


async def call_gemini(
    spec: ProviderSpec,
    *,
    prompt_text: str,
    system_text: str,
    keyframes_b64: Optional[Sequence[str]] = None,
    temperature: float = 0.7,
    timeout: float = 40.0,
    max_output_tokens: Optional[int] = None,
    on_progress: Optional[Callable[[float, str], None]] = None,
) -> str:
    import httpx  # lazy import so pure-stdlib unit tests can mock httpx

    url = f"https://generativelanguage.googleapis.com/v1beta/models/{spec.model}:generateContent"
    stream_url = f"https://generativelanguage.googleapis.com/v1beta/models/{spec.model}:streamGenerateContent?alt=sse"
    parts: list[dict[str, Any]] = [{"text": prompt_text}]
    if keyframes_b64:
        for kf in list(keyframes_b64)[:4]:
            parts.append({"inline_data": {"mime_type": "image/jpeg", "data": kf}})
    generation_config: dict[str, Any] = {
        "temperature": temperature,
        "responseMimeType": "application/json",
    }
    if max_output_tokens is not None:
        generation_config["maxOutputTokens"] = max_output_tokens
    if spec.thinking_level:
        generation_config["thinkingConfig"] = {"thinkingLevel": spec.thinking_level.upper()}
    elif str(spec.model or "").strip().lower().startswith("gemini-2.5"):
        raw_budget = os.environ.get("GEMINI_THINKING_BUDGET", "0").strip()
        try:
            budget = max(0, int(raw_budget))
        except ValueError:
            budget = 0
        generation_config["thinkingConfig"] = {"thinkingBudget": budget}
    payload = {
        "system_instruction": {"parts": [{"text": system_text}]},
        "contents": [{"role": "user", "parts": parts}],
        "generationConfig": generation_config,
    }
    headers = {
        "Content-Type": "application/json",
        "x-goog-api-key": spec.api_key,
    }
    client_timeout = _build_httpx_timeout(httpx, read=timeout, connect=10.0)
    async with httpx.AsyncClient(timeout=client_timeout) as client:
        if on_progress is not None and callable(getattr(client, "stream", None)):
            try:
                async with client.stream("POST", stream_url, json=payload, headers=headers) as sr:
                    ct = str(getattr(sr, "headers", {}).get("content-type", "")).lower()
                    if sr.status_code < 400 and "event-stream" in ct:
                        chunks: list[str] = []
                        last_len = 0
                        last_stage = ""
                        async for line in sr.aiter_lines():
                            sline = str(line or "").strip()
                            if not sline.startswith("data:"):
                                continue
                            raw_ev = sline[5:].strip()
                            if not raw_ev or raw_ev == "[DONE]":
                                continue
                            try:
                                ev = json.loads(raw_ev)
                            except Exception:
                                continue
                            cands = ev.get("candidates") or []
                            if not cands:
                                continue
                            ev_parts = ((cands[0] or {}).get("content") or {}).get("parts") or []
                            for p in ev_parts:
                                if isinstance(p, Mapping) and not p.get("thought"):
                                    txt = str(p.get("text") or "")
                                    if txt:
                                        chunks.append(txt)
                            last_len, last_stage = _emit_llm_stream_progress(
                                "".join(chunks),
                                on_progress,
                                last_emit_len=last_len,
                                last_stage=last_stage,
                                provider_label=spec.name,
                            )
                        joined = "".join(chunks)
                        if joined.strip():
                            return joined
            except asyncio.CancelledError:
                raise
            except Exception:
                # Fall back to standard non-streaming generateContent below.
                pass

        r = await client.post(url, json=payload, headers=headers)
        if r.status_code == 400 and "thinkingConfig" in generation_config:
            lower_body = (r.text or "").lower()
            if any(tok in lower_body for tok in ("thinking", "invalid_argument", "unknown name")):
                retry_gen_cfg = {k: v for k, v in generation_config.items() if k != "thinkingConfig"}
                retry_payload = {**payload, "generationConfig": retry_gen_cfg}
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
            error_code=_extract_error_code(body_text),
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
    non_thought_texts = [
        str(p.get("text") or "")
        for p in content_parts
        if isinstance(p, Mapping) and not p.get("thought") and str(p.get("text") or "").strip()
    ]
    if non_thought_texts:
        text = "\n".join(non_thought_texts)
    else:
        all_texts = [
            str(p.get("text") or "")
            for p in content_parts
            if isinstance(p, Mapping) and str(p.get("text") or "").strip()
        ]
        text = "\n".join(all_texts)
    if not text or not str(text).strip():
        finish = first.get("finishReason")
        raise ProviderCallError(
            sanitize_error_text(
                f"empty response text (finishReason={finish}, parts_count={len(content_parts)})",
                (spec.api_key,),
            ),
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
    json_mode: bool = True,
    on_progress: Optional[Callable[[float, str], None]] = None,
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
    if json_mode:
        payload["response_format"] = {"type": "json_object"}
    if spec.max_tokens is not None:
        payload["max_tokens"] = spec.max_tokens
    if spec.disable_thinking:
        payload["enable_thinking"] = False
    token = normalize_bearer_token(spec.api_key)
    headers: dict[str, str] = {
        "Authorization": f"Bearer {token}",
        "Content-Type": "application/json",
    }
    for hk, hv in spec.extra_headers:
        headers[hk] = hv

    def _raise_http_error(resp: Any) -> None:
        resp_headers = _lower_headers(getattr(resp, "headers", None))
        body_text = resp.text or ""
        quota = is_quota_error(resp.status_code, body_text)
        switched_off = is_model_api_off_error(resp.status_code, body_text, resp_headers)
        model_unavailable = (not switched_off) and is_model_unavailable_error(resp.status_code, body_text)
        msg = _compact_provider_error(resp.status_code, body_text, (spec.api_key,))
        raise ProviderCallError(
            msg,
            provider=spec.name,
            status_code=resp.status_code,
            is_quota=quota,
            error_code=_extract_error_code(body_text),
            switched_off=switched_off,
            model_unavailable=model_unavailable,
        )

    def _extract_choice_fields(resp_data: Mapping[str, Any]) -> tuple[dict[str, Any], str, str, str]:
        choices_list = resp_data.get("choices") or []
        if not choices_list:
            raise ProviderCallError("empty choices", provider=spec.name)
        choice0_obj = choices_list[0] or {}
        msg_obj = choice0_obj.get("message") or {}
        raw_text = str(msg_obj.get("content") or "")
        reasoning = str(msg_obj.get("reasoning_content") or msg_obj.get("reasoning") or "")
        return choice0_obj, raw_text, reasoning, strip_thinking_tags(raw_text).strip()

    overall_deadline = time.monotonic() + max(timeout * 1.5, 130.0)
    client_timeout = _build_httpx_timeout(httpx, read=timeout, connect=10.0)
    async with httpx.AsyncClient(timeout=client_timeout) as client:
        if on_progress is not None and callable(getattr(client, "stream", None)):
            stream_payload = {**payload, "stream": True}
            try:
                async with client.stream("POST", url, json=stream_payload, headers=headers) as sr:
                    ct = str(getattr(sr, "headers", {}).get("content-type", "")).lower()
                    if sr.status_code < 400 and "event-stream" in ct:
                        chunks: list[str] = []
                        last_len = 0
                        last_stage = ""
                        async for line in sr.aiter_lines():
                            sline = str(line or "").strip()
                            if not sline.startswith("data:"):
                                continue
                            raw_ev = sline[5:].strip()
                            if not raw_ev or raw_ev == "[DONE]":
                                continue
                            try:
                                ev = json.loads(raw_ev)
                            except Exception:
                                continue
                            choices = ev.get("choices") or []
                            if not choices:
                                continue
                            delta = (choices[0] or {}).get("delta") or {}
                            txt = str(delta.get("content") or "")
                            if txt:
                                chunks.append(txt)
                                last_len, last_stage = _emit_llm_stream_progress(
                                    strip_thinking_tags("".join(chunks)),
                                    on_progress,
                                    last_emit_len=last_len,
                                    last_stage=last_stage,
                                    provider_label=spec.name,
                                )
                        cleaned_stream = strip_thinking_tags("".join(chunks)).strip()
                        if cleaned_stream:
                            return cleaned_stream
            except asyncio.CancelledError:
                raise
            except Exception:
                # Fall back to non-streaming POST below.
                pass

        r = await client.post(url, json=payload, headers=headers)
        if r.status_code in (400, 404) and spec.model != spec.model.lower():
            lower_body = (r.text or "").lower()
            if spec.lowercase_retry or "10404" in lower_body or "no category route" in lower_body:
                payload = {**payload, "model": spec.model.lower()}
                r = await client.post(url, json=payload, headers=headers)
        if r.status_code in (400, 422) and ("enable_thinking" in payload or "response_format" in payload):
            err_body = r.text or ""
            err_hdrs = _lower_headers(getattr(r, "headers", None))
            if not is_model_api_off_error(r.status_code, err_body, err_hdrs) and not is_model_unavailable_error(r.status_code, err_body):
                if "enable_thinking" in payload:
                    payload = {k: v for k, v in payload.items() if k != "enable_thinking"}
                    r = await client.post(url, json=payload, headers=headers)
                if r.status_code in (400, 422) and "response_format" in payload:
                    err_body2 = r.text or ""
                    err_hdrs2 = _lower_headers(getattr(r, "headers", None))
                    if not is_model_api_off_error(r.status_code, err_body2, err_hdrs2) and not is_model_unavailable_error(r.status_code, err_body2):
                        payload = {k: v for k, v in payload.items() if k != "response_format"}
                        r = await client.post(url, json=payload, headers=headers)
        if r.status_code >= 400:
            _raise_http_error(r)
        data = r.json()
        choice0, raw_content, reasoning_text, cleaned = _extract_choice_fields(data)
        base_payload = {k: v for k, v in payload.items() if k != "enable_thinking"}
        working_disable_kwargs: dict[str, Any] = {}
        if not cleaned and spec.disable_thinking and (reasoning_text or "<think>" in raw_content.lower()):
            alt_variants: list[dict[str, Any]] = [
                {
                    "thinking": {"type": "disabled"},
                    "chat_template_kwargs": {"enable_thinking": False},
                },
                {
                    "chat_template_kwargs": {"enable_thinking": False},
                },
                {
                    "thinking": {"type": "disabled"},
                },
            ]
            alt_resp = None
            for variant in alt_variants:
                if (overall_deadline - time.monotonic()) < 15.0:
                    break
                alt_payload = {**base_payload, **variant}
                alt_resp = await client.post(url, json=alt_payload, headers=headers)
                if alt_resp.status_code in (400, 422):
                    continue
                if alt_resp.status_code >= 400:
                    _raise_http_error(alt_resp)
                working_disable_kwargs = dict(variant)
                data = alt_resp.json()
                choice0, raw_content, reasoning_text, cleaned = _extract_choice_fields(data)
                break
            else:
                if alt_resp is not None and alt_resp.status_code >= 400:
                    _raise_http_error(alt_resp)
        if (
            not cleaned
            and spec.disable_thinking
            and choice0.get("finish_reason") == "length"
            and (spec.max_tokens or 0) < 16384
            and (overall_deadline - time.monotonic()) >= 15.0
        ):
            retry_base = {**base_payload, **working_disable_kwargs, "max_tokens": 16384}
            long_payload = {**retry_base, "reasoning_effort": "low"}
            long_resp = await client.post(url, json=long_payload, headers=headers)
            if long_resp.status_code in (400, 422):
                long_resp = await client.post(url, json=retry_base, headers=headers)
            if long_resp.status_code < 400:
                data = long_resp.json()
                choice0, raw_content, reasoning_text, cleaned = _extract_choice_fields(data)
    if not cleaned:
        finish_reason = choice0.get("finish_reason")
        comp_tokens = (data.get("usage") or {}).get("completion_tokens")
        raise ProviderCallError(
            f"empty message content (finish_reason={finish_reason}, raw_len={len(raw_content)}, reasoning_len={len(reasoning_text)}, completion_tokens={comp_tokens})",
            provider=spec.name,
        )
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
    thinking_level: str = "",
    on_progress: Optional[Callable[[float, str], None]] = None,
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
            provider_id="gemini",
            thinking_level=thinking_level,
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
                    on_progress=on_progress,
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


def _spec_with_model(spec: ProviderSpec, model: str) -> ProviderSpec:
    pid = spec.provider_id or spec.kind
    return ProviderSpec(
        name=f"{pid}:{model}",
        display=f"{pid} ({model})",
        kind=spec.kind,
        api_key=spec.api_key,
        model=model,
        base_url=spec.base_url,
        max_tokens=spec.max_tokens,
        provider_id=pid,
        candidate_models=spec.candidate_models,
        auto_discover_models=spec.auto_discover_models,
        lowercase_retry=spec.lowercase_retry,
        disable_thinking=spec.disable_thinking,
        thinking_level=spec.thinking_level,
        extra_headers=spec.extra_headers,
    )


async def _try_openai_compat_group(
    *,
    specs: Sequence[ProviderSpec],
    prompt_text: str,
    system_text: str,
    parse_fn: Optional[Callable[[str], Any]],
    temperature: float,
    all_secrets: Sequence[str],
    logger: Callable[[str], None],
    timeout: float = 90.0,
    max_models: int = 4,
    on_progress: Optional[Callable[[float, str], None]] = None,
) -> tuple[Optional[FailoverResult], list[str], bool]:
    """执行一个 OpenAI 兼容供应商组（支持多 Key 轮询 + 动态模型发现 + 模型级降级）。"""
    errors: list[str] = []
    if not specs:
        return None, errors, False

    first = specs[0]
    pid = first.provider_id or first.kind
    rotator = _get_provider_rotator(pid)
    all_keys = [s.api_key for s in specs if s.api_key]
    key_to_spec = {s.api_key: s for s in specs if s.api_key}
    attempt_keys = rotator.ordered_keys(all_keys)
    if not attempt_keys:
        msg = "all keys in quota cooldown"
        errors.append(f"{pid}: {msg}")
        logger(f"[OpenCELST] Provider '{pid}' skipped (quota_exceeded): {msg}")
        return None, errors, True

    candidate_models: list[str] = []
    for m in first.candidate_models:
        if m and m.lower() != "auto" and m not in candidate_models:
            candidate_models.append(m)
    if first.model and first.model.lower() != "auto" and first.model not in candidate_models:
        candidate_models.insert(0, first.model)

    cache_key = f"{pid}:{_models_endpoint_url(first.base_url)}"
    if not candidate_models or (first.model.lower() == "auto" and first.auto_discover_models):
        disc = await discover_openai_models(first, timeout=min(15.0, timeout))
        if disc.get("switched_off"):
            reason = sanitize_error_text(disc.get("error") or "model_api_off", all_secrets)
            errors.append(f"{pid}: {reason}")
            logger(f"[OpenCELST] Provider '{pid}' skipped (switched_off): {reason}")
            return None, errors, False
        discovered = [str(m).strip() for m in (disc.get("models") or []) if str(m).strip()]
        if discovered:
            for m in discovered:
                if m not in candidate_models:
                    candidate_models.append(m)
        elif not candidate_models:
            reason = sanitize_error_text(disc.get("error") or "no models available", all_secrets)
            errors.append(f"{pid}: {reason}")
            logger(f"[OpenCELST] Provider '{pid}' failed discovery: {reason}")
            return None, errors, False
    else:
        cached = _MODEL_DISCOVERY_CACHE.get(cache_key)
        if cached is not None and time.monotonic() < cached[0] and cached[1].get("switched_off"):
            reason = sanitize_error_text(cached[1].get("error") or "model_api_off", all_secrets)
            errors.append(f"{pid}: {reason}")
            logger(f"[OpenCELST] Provider '{pid}' skipped (cached switched_off): {reason}")
            return None, errors, False

    if not candidate_models:
        errors.append(f"{pid}: no models configured or discovered")
        return None, errors, False

    active_models = [m for m in candidate_models if not _is_model_cooling_down(pid, m)]
    if not active_models:
        active_models = list(candidate_models)
    active_models = active_models[:max_models]

    first_quota = False
    for model_id in active_models:
        model_unavailable_hit = False
        for key in list(attempt_keys):
            base_spec = key_to_spec[key]
            call_spec = _spec_with_model(base_spec, model_id)
            parse_retried = False
            while True:
                attempt_temp = min(temperature, 0.3) if parse_retried else temperature
                attempt_prompt = (
                    prompt_text
                    + "\n注意：必须输出包含 manifest.partA、manifest.partB、manifest.partC 和 dialogueLines 的完整合法 JSON 对象。"
                    if parse_retried
                    else prompt_text
                )
                try:
                    raw = await call_openai_compat(
                        call_spec,
                        prompt_text=attempt_prompt,
                        system_text=system_text,
                        temperature=attempt_temp,
                        timeout=timeout,
                        on_progress=on_progress,
                    )
                    try:
                        parsed = parse_fn(raw) if parse_fn is not None else None
                    except ValueError as parse_exc:
                        if not parse_retried:
                            parse_retried = True
                            sanitized_parse = sanitize_error_text(
                                str(parse_exc).strip() or type(parse_exc).__name__,
                                all_secrets,
                            )
                            logger(
                                f"[OpenCELST] Provider '{call_spec.name}' parse failed ({sanitized_parse}); "
                                f"retrying once with temperature={min(temperature, 0.3)}"
                            )
                            continue
                        raise
                    return (
                        FailoverResult(
                            raw_text=raw,
                            parsed=parsed,
                            provider=call_spec.name,
                            errors=errors,
                        ),
                        errors,
                        first_quota,
                    )
                except Exception as exc:
                    is_quota = exc.is_quota if isinstance(exc, ProviderCallError) else is_quota_error(None, str(exc))
                    is_switched_off = isinstance(exc, ProviderCallError) and exc.switched_off
                    is_auth_fail = isinstance(exc, ProviderCallError) and exc.status_code in (401, 403)
                    is_model_unavail = isinstance(exc, ProviderCallError) and exc.model_unavailable

                    if is_quota:
                        rotator.mark_quota_cooldown(key)
                    if not errors:
                        first_quota = is_quota
                    sanitized = sanitize_error_text(str(exc).strip() or type(exc).__name__, all_secrets)
                    errors.append(f"{call_spec.name}: {sanitized}")
                    reason_tag = (
                        "switched_off"
                        if is_switched_off
                        else ("quota_exceeded" if is_quota else "error")
                    )
                    logger(f"[OpenCELST] Provider '{call_spec.name}' failed ({reason_tag}): {sanitized}")

                    if is_switched_off:
                        _MODEL_DISCOVERY_CACHE[cache_key] = (
                            time.monotonic() + DEFAULT_EMPTY_DISCOVERY_TTL_SEC,
                            {
                                "ok": False,
                                "switched_off": True,
                                "status_code": exc.status_code,
                                "models": [],
                                "error": sanitized,
                            },
                        )
                    if is_switched_off or is_auth_fail:
                        # Provider-wide switch-off or bad credentials: fast-abort this provider.
                        return None, errors, first_quota
                    if is_model_unavail:
                        _mark_model_cooldown(pid, model_id)
                        model_unavailable_hit = True
                        break
                    if is_quota:
                        # Rotate to next key for the same model.
                        break
                    # For parse/5xx/timeout errors on this model, move to next candidate model.
                    break
            if model_unavailable_hit:
                break
            if is_quota:
                continue
            break
        if not model_unavailable_hit and len(active_models) == 1:
            break

    return None, errors, first_quota


def _collect_all_secrets(chain: Sequence[Sequence[ProviderSpec]]) -> list[str]:
    secrets: list[str] = []
    seen: set[str] = set()
    for group in chain:
        for spec in group:
            if spec.api_key and spec.api_key not in seen:
                seen.add(spec.api_key)
                secrets.append(spec.api_key)
    return secrets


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
    on_progress: Optional[Callable[[float, str], None]] = None,
) -> FailoverResult:
    """出题与通用调用容灾：按优先级链遍历全部已配置供应商（默认 Spark -> CoArena -> Gemini -> 扩展 -> OpenAI）。"""
    source = os.environ if env is None else env
    chain = resolve_provider_chain(source, order_env_key="LLM_GENERATION_ORDER")
    if not chain:
        raise NoProvidersConfiguredError(
            "服务器尚未配置任何大模型 Key，请编辑 server/.env 填入 SPARK_API_KEY / COARENA_API_KEY / GEMINI_API_KEY / LLM_API_KEY"
        )

    active_gemini_rotator = _DEFAULT_GEMINI_ROTATOR if rotator is None else rotator
    logger = log_fn or (lambda msg: print(msg, flush=True))
    all_secrets = _collect_all_secrets(chain)

    errors: list[str] = []
    first_failed_provider: Optional[str] = None
    first_failed_is_quota = False

    for group in chain:
        first = group[0]
        if first.kind == "gemini":
            gem_keys = [s.api_key for s in group]
            res, grp_errors, grp_first_quota = await _try_gemini_rotated(
                gemini_keys=gem_keys,
                gemini_model=first.model,
                prompt_text=prompt_text,
                system_text=system_text,
                keyframes_b64=keyframes_b64,
                parse_fn=parse_fn,
                temperature=temperature,
                all_secrets=all_secrets,
                rotator=active_gemini_rotator,
                logger=logger,
                per_key_timeout=75.0,
                max_total_sec=85.0,
                thinking_level=first.thinking_level,
                on_progress=on_progress,
            )
            failed_label = first.provider_id or "gemini"
        else:
            res, grp_errors, grp_first_quota = await _try_openai_compat_group(
                specs=group,
                prompt_text=prompt_text,
                system_text=system_text,
                parse_fn=parse_fn,
                temperature=temperature,
                all_secrets=all_secrets,
                logger=logger,
                timeout=110.0,
                on_progress=on_progress,
            )
            failed_label = first.name

        if res is not None:
            if errors:
                fallback_from = first_failed_provider
                fallback_reason = "quota_exceeded" if first_failed_is_quota else "provider_error"
                logger(
                    f"[OpenCELST] Fallback succeeded via '{res.provider}' "
                    f"(from '{fallback_from}', reason={fallback_reason})"
                )
                return FailoverResult(
                    raw_text=res.raw_text,
                    parsed=res.parsed,
                    provider=res.provider,
                    fallback_from=fallback_from,
                    fallback_reason=fallback_reason,
                    errors=errors + res.errors,
                )
            return res

        if grp_errors:
            errors.extend(grp_errors)
            if first_failed_provider is None:
                first_failed_provider = failed_label
                first_failed_is_quota = grp_first_quota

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
    """开放题评分统一顺序容灾（默认：spark-x2.6-4b 主 -> CoArena 备 -> Gemini 后 -> 扩展 -> OpenAI）。"""
    del full_score, key_points
    source = os.environ if env is None else env
    chain = resolve_provider_chain(source, order_env_key="LLM_GRADING_ORDER")
    if not chain:
        raise NoProvidersConfiguredError(
            "服务器尚未配置任何大模型 Key，请编辑 server/.env 填入 SPARK_API_KEY / COARENA_API_KEY / GEMINI_API_KEY / LLM_API_KEY"
        )

    active_rotator = _DEFAULT_GEMINI_ROTATOR if rotator is None else rotator
    logger = log_fn or (lambda msg: print(msg, flush=True))
    all_secrets = _collect_all_secrets(chain)

    errors: list[str] = []
    for group in chain:
        first = group[0]
        pid = first.provider_id or first.kind
        if first.kind == "gemini":
            res, grp_errors, _ = await _try_gemini_rotated(
                gemini_keys=[s.api_key for s in group],
                gemini_model=first.model,
                prompt_text=prompt_text,
                system_text=system_text,
                keyframes_b64=None,
                parse_fn=parse_fn,
                temperature=temperature,
                all_secrets=all_secrets,
                rotator=active_rotator,
                logger=logger,
                per_key_timeout=25.0,
                max_total_sec=30.0,
                thinking_level=first.thinking_level,
            )
        else:
            res, grp_errors, _ = await _try_openai_compat_group(
                specs=group,
                prompt_text=prompt_text,
                system_text=system_text,
                parse_fn=parse_fn,
                temperature=temperature,
                all_secrets=all_secrets,
                logger=logger,
                timeout=35.0,
            )

        if grp_errors:
            errors.extend(grp_errors)

        if res is not None:
            parsed = res.parsed
            if not errors:
                strategy = f"{pid}_primary"
            elif pid == "openai":
                strategy = "openai_last_resort"
            else:
                strategy = f"{pid}_fallback"
            score = float(parsed["score"])
            return WeightedGradeResult(
                score=score,
                hit=list(parsed.get("hit") or []),
                missed=list(parsed.get("missed") or []),
                feedback=str(parsed.get("feedback") or "已按要点完成评估"),
                provider=res.provider,
                strategy=strategy,
                weights={pid: 1.0},
                components={
                    pid: {"provider": res.provider, "score": float(parsed.get("score", 0.0) or 0.0)},
                },
                errors=errors,
            )

    raise AllProvidersFailedError(
        "所有大模型判分失败：" + " | ".join(errors),
        errors=errors,
    )


async def probe_all_providers(
    env: Optional[Mapping[str, str]] = None,
    *,
    live_ping: bool = False,
    timeout: float = 15.0,
) -> list[dict[str, Any]]:
    """探测全部已配置供应商的连通性、可用模型列表与开关状态（绝不泄露任何密钥）。"""
    source = os.environ if env is None else env
    chain = resolve_provider_chain(source, order_env_key="LLM_GENERATION_ORDER")
    all_secrets = _collect_all_secrets(chain)
    reports: list[dict[str, Any]] = []

    for group in chain:
        first = group[0]
        pid = first.provider_id or first.kind
        entry: dict[str, Any] = {
            "id": pid,
            "display": first.display,
            "kind": first.kind,
            "configured_model": first.model,
            "key_count": len(group),
            "base_url": first.base_url if first.kind == "openai_compat" else "https://generativelanguage.googleapis.com/v1beta",
            "ok": False,
            "switched_off": False,
            "models": [],
            "error": "",
        }
        if first.kind == "gemini":
            entry["ok"] = True
            entry["models"] = [first.model]
            if live_ping:
                try:
                    t0 = time.monotonic()
                    txt = await call_gemini(
                        first,
                        prompt_text='Reply strictly with JSON: {"ok":true}',
                        system_text="Reply only with valid JSON.",
                        temperature=0.0,
                        timeout=max(timeout, 35.0),
                        max_output_tokens=128,
                    )
                    entry["ping_ok"] = bool(txt.strip())
                    entry["ping_ms"] = int(round((time.monotonic() - t0) * 1000))
                except Exception as exc:
                    entry["ping_ok"] = False
                    entry["ok"] = False
                    entry["error"] = sanitize_error_text(str(exc).strip() or type(exc).__name__, all_secrets)
        else:
            disc = await discover_openai_models(first, timeout=timeout, force_refresh=True)
            entry["ok"] = bool(disc.get("ok"))
            entry["switched_off"] = bool(disc.get("switched_off"))
            entry["status_code"] = disc.get("status_code")
            models = list(disc.get("models") or [])
            entry["models"] = models[:25]
            entry["model_count"] = len(models)
            entry["error"] = sanitize_error_text(disc.get("error") or "", all_secrets)
            if live_ping and not entry["switched_off"]:
                ping_model = (
                    first.model
                    if first.model and first.model.lower() != "auto"
                    else (models[0] if models else "")
                )
                if ping_model:
                    ping_spec = _spec_with_model(first, ping_model)
                    try:
                        t0 = time.monotonic()
                        txt = await call_openai_compat(
                            ping_spec,
                            prompt_text='Reply strictly with JSON: {"ok":true}',
                            system_text="Reply only with valid JSON.",
                            temperature=0.0,
                            timeout=timeout,
                        )
                        entry["ping_model"] = ping_model
                        entry["ping_ok"] = bool(txt.strip())
                        entry["ping_ms"] = int(round((time.monotonic() - t0) * 1000))
                        if entry["ping_ok"]:
                            entry["ok"] = True
                            entry["error"] = ""
                            if not entry["models"]:
                                entry["models"] = [ping_model]
                                entry["model_count"] = 1
                    except Exception as exc:
                        entry["ping_model"] = ping_model
                        entry["ping_ok"] = False
                        if isinstance(exc, ProviderCallError) and exc.switched_off:
                            entry["switched_off"] = True
                        entry["error"] = sanitize_error_text(str(exc).strip() or type(exc).__name__, all_secrets)
                else:
                    entry["ping_ok"] = False
                    if not entry["error"]:
                        entry["error"] = "no candidate model to ping"

        reports.append(entry)

    return reports


def _cli_main() -> int:
    ap = argparse.ArgumentParser(description="OpenCELST LLM provider probe")
    ap.add_argument("--probe", action="store_true", help="Probe all configured LLM providers")
    ap.add_argument("--live-ping", action="store_true", help="Also send a tiny JSON ping to each provider")
    args = ap.parse_args()
    if args.probe:
        res = asyncio.run(probe_all_providers(live_ping=args.live_ping))
        print(
            json.dumps(
                {
                    "generation_strategy": describe_generation_strategy(),
                    "grading_strategy": describe_grading_strategy(),
                    "providers": res,
                },
                ensure_ascii=False,
                indent=2,
            )
        )
        return 0
    ap.print_help()
    return 1


if __name__ == "__main__":
    raise SystemExit(_cli_main())
