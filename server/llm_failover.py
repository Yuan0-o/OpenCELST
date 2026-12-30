#!/usr/bin/env python3
"""OpenCELST 后端大模型调度器（纯标准库 + 延迟导入 httpx）。

当前默认运行模式：
  - 讯飞星火 Spark-X2.6-4B (spark-x2.6-4b，星辰 MaaS HTTP https://maas-api.cn-huabei-1.xf-yun.com/v2) 为唯一内置主链路。
  - Spark Lite 已正式下线；旧模型别名（lite / spark_lite）将自动映射至 spark。
  - 已彻底移除不稳定的 Gemini 与 CoArena 通道；旧环境变量 GEMINI_* / COARENA_* 会被忽略。

为未来多 AI 接入预留的扩展通道（零改代码通过环境变量/JSON 扩展）：
  - 出卷通道（generation）：单 AI 执行（默认 spark；可通过 LLM_EXTRA_PROVIDERS / LLM_PROVIDERS_JSON /
    LLM_BASE_URL+LLM_API_KEY 新增供应商，并用 LLM_GENERATION_ORDER 指定优先级或主引擎）。
  - 评分通道（grading）：默认单 AI（spark）；未来接入多个 AI 后可开启
    LLM_GRADING_ENSEMBLE=true 并可选配置 LLM_GRADING_WEIGHTS（如 spark:0.5,deepseek:0.5），
    自动并行调用多个评分 AI 并按 0.5 分刻度加权合成。
  - AI 助手通道（assistant）：预留能力标签与 LLM_ASSISTANT_ORDER / chat_assistant() 接口。

安全性：
  - 所有凭证仅从环境变量读取，绝不硬编码
  - 所有异常信息与日志输出均自动脱敏（替换所有已知密钥、Bearer Token、ak_/sk_ 前缀及查询参数密钥）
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

DEFAULT_LLM_MODEL = "deepseek-chat"
DEFAULT_SPARK_BASE_URL = "https://maas-api.cn-huabei-1.xf-yun.com/v2"
DEFAULT_SPARK_MODEL = "spark-x2.6-4b"
DEFAULT_SPARK_MAX_TOKENS = 8192
DEFAULT_SPARK_LITE_BASE_URL = "https://spark-api-open.xf-yun.com/v1"
DEFAULT_SPARK_WS_URL = "wss://spark-api.xf-yun.com/v1.1/chat"
DEFAULT_SPARK_WS_DOMAIN = "lite"
DEFAULT_SPARK_WS_MAX_TOKENS = 4096
LEGACY_SPARK_MAAS_HOST = "maas-api.cn-huabei-1.xf-yun.com"

DEFAULT_MODEL_DISCOVERY_TTL_SEC = 300.0
DEFAULT_EMPTY_DISCOVERY_TTL_SEC = 30.0
DEFAULT_MODEL_COOLDOWN_SEC = 300.0
DEFAULT_QUOTA_COOLDOWN_SEC = 60.0

VALID_CAPABILITIES: tuple[str, ...] = ("generation", "grading", "assistant")
_DEFAULT_PROVIDER_ORDER: tuple[str, ...] = ("spark", "openai")

_EXTRA_SECRET_PATTERNS = (
    re.compile(r"\bak-[0-9A-Za-z\-_]{8,}"),
    re.compile(r"\bsk-[0-9A-Za-z\-_]{8,}"),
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
    "spark",
    "claude-",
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
    kind: str  # "openai_compat" | "spark_ws"
    api_key: str
    model: str
    base_url: str = ""
    max_tokens: Optional[int] = None
    provider_id: str = ""
    candidate_models: tuple[str, ...] = ()
    auto_discover_models: bool = False
    lowercase_retry: bool = False
    disable_thinking: bool = False
    extra_headers: tuple[tuple[str, str], ...] = ()
    capabilities: tuple[str, ...] = VALID_CAPABILITIES
    weight: float = 1.0
    app_id: str = ""
    api_secret: str = ""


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
    strategy: str  # "weighted_ensemble" | "<provider_id>_primary" | "<provider_id>_fallback" | "openai_last_resort"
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


class KeyRotator:
    """多 Key 轮询与配额冷却器（任意多 Key 供应商共用）。"""

    def __init__(self, cooldown_sec: float = DEFAULT_QUOTA_COOLDOWN_SEC) -> None:
        self.cooldown_sec = cooldown_sec
        self._cursor = 0
        self._cooldown_until: dict[str, float] = {}
        rs = _get_rust()
        self._rust = rs.RustKeyRotator(float(cooldown_sec)) if (rs is not None and hasattr(rs, "RustKeyRotator")) else None

    def reset(self) -> None:
        if self._rust is not None:
            self._rust.reset()
        self._cursor = 0
        self._cooldown_until.clear()

    def mark_quota_cooldown(self, api_key: str, *, now: Optional[float] = None) -> None:
        if self._rust is not None:
            self._rust.mark_cooldown(str(api_key or ""), None, now)
            return
        key = (api_key or "").strip()
        if not key:
            return
        current = time.monotonic() if now is None else now
        self._cooldown_until[key] = current + self.cooldown_sec

    def is_cooling_down(self, api_key: str, *, now: Optional[float] = None) -> bool:
        if self._rust is not None:
            return bool(self._rust.is_cooling_down(str(api_key or ""), now))
        key = (api_key or "").strip()
        if not key:
            return False
        until = self._cooldown_until.get(key)
        if until is None:
            return False
        current = time.monotonic() if now is None else now
        return current < until

    def ordered_keys(self, keys: Sequence[str], *, now: Optional[float] = None) -> list[str]:
        if self._rust is not None:
            return list(self._rust.ordered_keys([str(k) for k in keys], now))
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


def _get_rust():
    try:
        from server import rust_accel as _ra
    except Exception:
        try:
            import rust_accel as _ra  # type: ignore
        except Exception:
            return None
    if getattr(_ra, "HAS_RUST_NATIVE", False):
        return _ra.RUST
    return None


_PROVIDER_ROTATORS: dict[str, KeyRotator] = {}
_MODEL_DISCOVERY_CACHE: dict[str, tuple[float, dict[str, Any]]] = {}
_MODEL_COOLDOWN_UNTIL: dict[tuple[str, str], float] = {}


def reset_provider_caches() -> None:
    """重置全部供应商轮询器、模型发现缓存与坏模型冷却状态（供单元测试使用）。"""
    for rot in _PROVIDER_ROTATORS.values():
        rot.reset()
    _PROVIDER_ROTATORS.clear()
    _MODEL_DISCOVERY_CACHE.clear()
    _MODEL_COOLDOWN_UNTIL.clear()


def _get_provider_rotator(provider_id: str) -> KeyRotator:
    pid = (provider_id or "").strip().lower() or "default"
    rot = _PROVIDER_ROTATORS.get(pid)
    if rot is None:
        rot = KeyRotator()
        _PROVIDER_ROTATORS[pid] = rot
    return rot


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


def is_quota_error(status_code: Optional[int], body_text: str) -> bool:
    """判断错误是否属于额度耗尽 / 频率限制（429 / RESOURCE_EXHAUSTED / quota 等）。"""
    rs = _get_rust()
    if rs is not None and hasattr(rs, "is_quota_error"):
        return bool(rs.is_quota_error(status_code, str(body_text or "")))
    if status_code == 429:
        return True
    lower = (body_text or "").lower()
    return any(pat in lower for pat in _QUOTA_PATTERNS)


def is_model_api_off_error(
    status_code: Optional[int],
    body_text: str,
    headers: Optional[Mapping[str, Any]] = None,
) -> bool:
    """判断错误是否属于供应商全局关停（model_api_off / switched-off）。"""
    rs = _get_rust()
    if rs is not None and hasattr(rs, "is_model_api_off_error"):
        hdr_pairs = [(str(k), str(v or "")) for k, v in (headers or {}).items()] if headers else []
        return bool(rs.is_model_api_off_error(status_code, str(body_text or ""), hdr_pairs))
    del status_code
    if headers:
        for k, v in headers.items():
            if str(k).lower().endswith("-model-api") and "switched-off" in str(v or "").lower():
                return True
    lower = (body_text or "").lower()
    return any(pat in lower for pat in _MODEL_API_OFF_PATTERNS)


def is_model_unavailable_error(status_code: Optional[int], body_text: str) -> bool:
    """判断错误是否属于单个模型不可用/需付费/已下线（可继续尝试同供应商其他模型）。"""
    rs = _get_rust()
    if rs is not None and hasattr(rs, "is_model_unavailable_error"):
        return bool(rs.is_model_unavailable_error(status_code, str(body_text or "")))
    if status_code in (402, 404):
        return True
    lower = (body_text or "").lower()
    return any(pat in lower for pat in _MODEL_UNAVAILABLE_PATTERNS)


def sanitize_error_text(text: str, secrets: Sequence[str] = ()) -> str:
    """移除错误文本中的密钥、Bearer Token、已知前缀凭证与 URL 查询参数凭证并截断。"""
    rs = _get_rust()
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


def _compact_provider_error(
    status_code: Optional[int],
    body_text: str,
    secrets: Sequence[str] = (),
) -> str:
    """Condense verbose JSON API errors into a concise string."""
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
    rs = _get_rust()
    if rs is not None and hasattr(rs, "strip_thinking_tags"):
        return str(rs.strip_thinking_tags(str(text or "")))
    cleaned = re.sub(r"<think>[\s\S]*?</think>", "", str(text or ""), flags=re.IGNORECASE)
    cleaned = re.sub(r"<think>[\s\S]*?(?=\{|$)", "", cleaned, flags=re.IGNORECASE)
    return cleaned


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


def _parse_weight(raw_value: Any, default: float = 1.0) -> float:
    if raw_value is None:
        return default
    cleaned = str(raw_value).strip()
    if not cleaned:
        return default
    try:
        val = float(cleaned)
    except (TypeError, ValueError):
        return default
    return val if math.isfinite(val) and val > 0.0 else default


def _parse_capabilities(raw_value: Any) -> tuple[str, ...]:
    if raw_value is None or (isinstance(raw_value, str) and not raw_value.strip()):
        return VALID_CAPABILITIES
    items = _parse_csv_list(raw_value)
    normalized: list[str] = []
    for item in items:
        cap = item.strip().lower()
        if cap == "paper_generation":
            cap = "generation"
        elif cap == "open_grading":
            cap = "grading"
        if cap in VALID_CAPABILITIES and cap not in normalized:
            normalized.append(cap)
    return tuple(normalized) if normalized else VALID_CAPABILITIES


def _parse_grading_weights(raw_value: str) -> dict[str, float]:
    out: dict[str, float] = {}
    for item in _parse_csv_list(raw_value):
        if ":" not in item and "=" not in item:
            continue
        sep = ":" if ":" in item else "="
        raw_pid, raw_w = item.split(sep, 1)
        pid = _normalize_provider_id(raw_pid)
        w = _parse_weight(raw_w, default=-1.0)
        if pid and w > 0.0:
            out[pid] = w
    return out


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
    capabilities = _parse_capabilities(source.get(f"{prefix}_CAPABILITIES", ""))
    weight = _parse_weight(source.get(f"{prefix}_WEIGHT", ""), default=1.0)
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
                capabilities=capabilities,
                weight=weight,
            )
        )
    return out


def _resolve_xf_creds_safe(env: Mapping[str, str]) -> list[Any]:
    try:
        from server import xf_proxy as _xp  # type: ignore
    except ImportError:
        try:
            import xf_proxy as _xp  # type: ignore
        except Exception:
            return []
    try:
        return list(_xp.resolve_xf_credentials(env))
    except Exception:
        return []


def _build_signed_ws_url_safe(ws_url: str, api_key: str, api_secret: str) -> str:
    from urllib.parse import urlparse

    parsed = urlparse(ws_url)
    host = parsed.netloc or "spark-api.xf-yun.com"
    path = parsed.path or "/v1.1/chat"
    try:
        from server import xf_proxy as _xp  # type: ignore
    except ImportError:
        try:
            import xf_proxy as _xp  # type: ignore
        except Exception:
            _xp = None  # type: ignore
    if _xp is not None and hasattr(_xp, "build_xf_signed_url"):
        return str(_xp.build_xf_signed_url(host, path, api_key, api_secret))

    import base64
    import datetime
    import email.utils
    import hashlib
    import hmac
    from urllib.parse import urlencode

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


def _dedupe_str_tokens(items: Sequence[str]) -> list[str]:
    out: list[str] = []
    seen: set[str] = set()
    for item in items:
        tok = normalize_bearer_token(item)
        if tok and tok not in seen:
            seen.add(tok)
            out.append(tok)
    return out


_XF_HEX32_LOWER_RE = re.compile(r"^[0-9a-f]{32}$")
_XF_B64_32_RE = re.compile(r"^[A-Za-z0-9+/=]{32}$")


def _normalize_xf_key_pair_safe(api_key: str, api_secret: str) -> tuple[str, str, bool]:
    try:
        from server import xf_proxy as _xp  # type: ignore
    except ImportError:
        try:
            import xf_proxy as _xp  # type: ignore
        except Exception:
            _xp = None  # type: ignore
    if _xp is not None and hasattr(_xp, "normalize_xf_key_pair"):
        return _xp.normalize_xf_key_pair(api_key, api_secret)
    k = (api_key or "").strip()
    s = (api_secret or "").strip()
    if (
        len(k) == 32
        and len(s) == 32
        and _XF_HEX32_LOWER_RE.fullmatch(s)
        and not _XF_HEX32_LOWER_RE.fullmatch(k)
        and _XF_B64_32_RE.fullmatch(k)
    ):
        return s, k, True
    return k, s, False


def _is_ws_http_401(exc: BaseException) -> bool:
    resp = getattr(exc, "response", None)
    if getattr(resp, "status_code", None) == 401:
        return True
    if getattr(exc, "status_code", None) == 401:
        return True
    msg = str(exc)
    return "HTTP 401" in msg or "status code 401" in msg.lower()


def _extract_ws_error_detail(exc: BaseException, secrets: Sequence[str]) -> str:
    base = str(exc).strip() or type(exc).__name__
    resp = getattr(exc, "response", None)
    body = getattr(resp, "body", None)
    if body:
        if isinstance(body, (bytes, bytearray)):
            body_text = body.decode("utf-8", "replace")
        else:
            body_text = str(body)
        body_text = re.sub(r"\s+", " ", body_text).strip()
        if body_text:
            base = f"{base} ({body_text[:200]})"
    return sanitize_error_text(base, secrets)


def resolve_spark_provider(env: Optional[Mapping[str, str]] = None) -> Optional[ProviderSpec]:
    """解析讯飞星火提供方（Spark-X2.6-4B HTTP；返回首个条目）。"""
    specs = resolve_spark_providers(env)
    return specs[0] if specs else None


def is_spark_lite_spec(spec: ProviderSpec) -> bool:
    """已下线 Spark Lite：仅用于过滤遗留环境变量或历史条目。"""
    if spec.kind == "spark_ws":
        return True
    if (spec.model or "").strip().lower() in ("lite", "general"):
        return True
    return "spark-api-open.xf-yun.com" in (spec.base_url or "").strip().lower()


def normalize_model_id(raw_id: Optional[str]) -> str:
    """规范化前端/API 传入的底层模型 ID（遗留 lite 别名自动迁移至 spark，保留 custom: 大小写）。"""
    raw = str(raw_id or "").strip()
    if not raw:
        return ""
    if raw.lower().startswith("custom:"):
        model_name = raw[7:].strip()
        return f"custom:{model_name}" if model_name else ""
    cleaned = raw.lower()
    if cleaned in ("lite", "spark-lite", "spark_lite", "sparklite"):
        return "spark"
    if cleaned in ("spark", "spark-x2", "spark-x2.6-4b", "spark_x2", "spark_x2_6_4b"):
        return "spark"
    return _normalize_provider_id(cleaned)


async def build_custom_provider_spec(
    custom_llm: Mapping[str, Any],
    *,
    model_override: str = "",
) -> ProviderSpec:
    """Validate and construct a ProviderSpec from a user-supplied custom LLM payload."""
    from server import assistant as _assistant  # local import avoids import cycle

    proto = str(custom_llm.get("protocol") or "openai").strip().lower()
    raw_base = str(custom_llm.get("base_url") or "").strip()
    api_key = str(custom_llm.get("api_key") or "").strip()
    raw_model = str(model_override or custom_llm.get("model") or "").strip()
    if raw_model.lower().startswith("custom:"):
        raw_model = raw_model[7:].strip()
    if not api_key:
        raise ValueError("启用自定义模型前，请填写 API Key")
    if proto == "anthropic":
        clean_base = await _assistant._validate_custom_base(raw_base)
        model = raw_model or "claude-3-5-sonnet-latest"
        return ProviderSpec(
            name=f"custom:{model}",
            display=f"custom ({model})",
            kind="anthropic",
            api_key=api_key,
            model=model,
            base_url=clean_base,
            provider_id=f"custom:{model}",
            max_tokens=4096,
        )
    if proto == "gemini":
        clean_base = await _assistant._validate_custom_base(raw_base)
        model = raw_model or "gemini-2.0-flash"
        return ProviderSpec(
            name=f"custom:{model}",
            display=f"custom ({model})",
            kind="gemini",
            api_key=api_key,
            model=model,
            base_url=clean_base,
            provider_id=f"custom:{model}",
            max_tokens=4096,
        )
    # Default: OpenAI-compatible
    full_url = await _assistant.validate_custom_endpoint(raw_base)
    base_url = full_url[: -len("/chat/completions")] if full_url.endswith("/chat/completions") else full_url
    model = raw_model or "gpt-4o-mini"
    return ProviderSpec(
        name=f"custom:{model}",
        display=f"custom ({model})",
        kind="openai_compat",
        api_key=api_key,
        model=model,
        base_url=base_url,
        provider_id=f"custom:{model}",
    )


async def _call_anthropic_compat(
    spec: ProviderSpec,
    *,
    prompt_text: str,
    system_text: str,
    messages: Optional[Sequence[Mapping[str, Any]]] = None,
    temperature: float = 0.7,
    timeout: float = 90.0,
) -> str:
    import httpx

    base = spec.base_url.rstrip("/")
    url = f"{base}/messages" if base.endswith("/v1") else f"{base}/v1/messages"
    api_messages: list[dict[str, Any]] = []
    if messages:
        for m in messages:
            role = "assistant" if str(m.get("role") or "user").strip().lower() == "assistant" else "user"
            content = str(m.get("content") or "").strip()
            if content:
                api_messages.append({"role": role, "content": content})
    if not api_messages:
        api_messages.append({"role": "user", "content": prompt_text})
    payload: dict[str, Any] = {
        "model": spec.model,
        "max_tokens": spec.max_tokens or 4096,
        "temperature": temperature,
        "messages": api_messages,
    }
    if system_text:
        payload["system"] = system_text
    headers = {
        "x-api-key": spec.api_key,
        "anthropic-version": "2023-06-01",
        "Content-Type": "application/json",
    }
    client_timeout = _build_httpx_timeout(httpx, read=timeout, connect=10.0)
    async with httpx.AsyncClient(timeout=client_timeout) as client:
        r = await client.post(url, json=payload, headers=headers)
        if r.status_code >= 400:
            raise ProviderCallError(
                _compact_provider_error(r.status_code, r.text or "", (spec.api_key,)),
                provider=spec.name,
                status_code=r.status_code,
                is_quota=is_quota_error(r.status_code, r.text or ""),
            )
        data = r.json()
        blocks = data.get("content") or []
        parts = [str(b.get("text") or "") for b in blocks if isinstance(b, Mapping) and b.get("type") == "text"]
        cleaned = strip_thinking_tags("".join(parts)).strip()
        if not cleaned:
            raise ProviderCallError("Anthropic empty message content", provider=spec.name, status_code=502)
        return cleaned


async def _call_gemini_compat(
    spec: ProviderSpec,
    *,
    prompt_text: str,
    system_text: str,
    messages: Optional[Sequence[Mapping[str, Any]]] = None,
    temperature: float = 0.7,
    timeout: float = 90.0,
) -> str:
    import httpx
    from urllib.parse import quote

    base = spec.base_url.rstrip("/")
    if not re.search(r"/v\d+(?:beta|alpha)?$", base):
        base = f"{base}/v1beta"
    url = f"{base}/models/{quote(spec.model, safe='-_.')}:generateContent?key={quote(spec.api_key, safe='')}"
    contents: list[dict[str, Any]] = []
    if messages:
        for m in messages:
            role = "model" if str(m.get("role") or "user").strip().lower() == "assistant" else "user"
            content = str(m.get("content") or "").strip()
            if content:
                contents.append({"role": role, "parts": [{"text": content}]})
    if not contents:
        contents.append({"role": "user", "parts": [{"text": prompt_text}]})
    payload: dict[str, Any] = {
        "contents": contents,
        "generationConfig": {"temperature": temperature},
    }
    if system_text:
        payload["systemInstruction"] = {"parts": [{"text": system_text}]}
    client_timeout = _build_httpx_timeout(httpx, read=timeout, connect=10.0)
    async with httpx.AsyncClient(timeout=client_timeout) as client:
        r = await client.post(url, json=payload, headers={"Content-Type": "application/json"})
        if r.status_code >= 400:
            raise ProviderCallError(
                _compact_provider_error(r.status_code, r.text or "", (spec.api_key,)),
                provider=spec.name,
                status_code=r.status_code,
                is_quota=is_quota_error(r.status_code, r.text or ""),
            )
        data = r.json()
        cands = data.get("candidates") or []
        parts_text: list[str] = []
        if cands and isinstance(cands[0], Mapping):
            content_obj = cands[0].get("content") or {}
            for p in (content_obj.get("parts") or []):
                if isinstance(p, Mapping) and p.get("text"):
                    parts_text.append(str(p["text"]))
        cleaned = strip_thinking_tags("".join(parts_text)).strip()
        if not cleaned:
            raise ProviderCallError("Gemini empty message content", provider=spec.name, status_code=502)
        return cleaned


def _clone_specs_with_provider_id(specs: Sequence[ProviderSpec], provider_id: str) -> list[ProviderSpec]:
    single = len(specs) == 1
    out: list[ProviderSpec] = []
    for idx, spec in enumerate(specs, 1):
        name = f"{provider_id}:{spec.model}" if single else f"{provider_id}#{idx}:{spec.model}"
        out.append(
            ProviderSpec(
                name=name,
                display=f"{provider_id} ({spec.model})",
                kind=spec.kind,
                api_key=spec.api_key,
                model=spec.model,
                base_url=spec.base_url,
                max_tokens=spec.max_tokens,
                provider_id=provider_id,
                candidate_models=spec.candidate_models,
                auto_discover_models=spec.auto_discover_models,
                lowercase_retry=spec.lowercase_retry,
                disable_thinking=spec.disable_thinking,
                extra_headers=spec.extra_headers,
                capabilities=spec.capabilities,
                weight=spec.weight,
                app_id=spec.app_id,
                api_secret=spec.api_secret,
            )
        )
    return out


def resolve_model_specs(
    model_id: str,
    env: Optional[Mapping[str, str]] = None,
    *,
    capability: Optional[str] = None,
) -> list[ProviderSpec]:
    """按显式模型 ID 解析对应的 ProviderSpec 列表（旧 spark_lite 别名统一映射至 spark）。"""
    mid = normalize_model_id(model_id)
    if not mid:
        return []
    source = os.environ if env is None else env
    if mid == "spark":
        specs = [s for s in resolve_spark_providers(source) if not is_spark_lite_spec(s)]
    else:
        groups, _ = _collect_all_provider_groups(source)
        specs = list(groups.get(mid, ()))
    if capability:
        specs = [s for s in specs if capability in s.capabilities]
    return specs


def list_available_models(env: Optional[Mapping[str, str]] = None) -> list[dict[str, Any]]:
    """返回供前端「高级设置 · 底层模型」展示的可用模型目录（不含任何密钥）。"""
    source = os.environ if env is None else env
    spark_specs = resolve_model_specs("spark", source)

    models: list[dict[str, Any]] = [
        {
            "id": "spark",
            "name": "Spark-X2.6-4B",
            "subtitle": "星辰 MaaS · spark-x2.6-4b",
            "badge": "",
            "configured": bool(spark_specs),
            "status": "ready" if spark_specs else "unconfigured",
            "capabilities": list(spark_specs[0].capabilities) if spark_specs else list(VALID_CAPABILITIES),
        },
    ]

    groups, default_order = _collect_all_provider_groups(source)
    for pid in default_order:
        if pid == "spark":
            continue
        specs = groups.get(pid) or []
        if not specs:
            continue
        first = specs[0]
        models.append(
            {
                "id": pid,
                "name": first.display,
                "subtitle": f"扩展 API · {first.model}",
                "badge": "扩展",
                "configured": True,
                "status": "ready",
                "capabilities": list(first.capabilities),
            }
        )
    return models


def resolve_spark_providers(env: Optional[Mapping[str, str]] = None) -> list[ProviderSpec]:
    """解析讯飞星火 Spark-X2.6-4B 提供方条目。"""
    source = os.environ if env is None else env
    protocol = str(source.get("SPARK_PROTOCOL", "") or "").strip().lower()
    capabilities = _parse_capabilities(source.get("SPARK_CAPABILITIES", ""))
    weight = _parse_weight(source.get("SPARK_WEIGHT", ""), default=1.0)
    raw_model = str(source.get("SPARK_MODEL", "") or "").strip()
    raw_base_url = str(source.get("SPARK_BASE_URL", "") or "").strip()
    raw_max_tokens = _parse_max_tokens(source.get("SPARK_MAX_TOKENS", ""), default=DEFAULT_SPARK_MAX_TOKENS)

    xf_creds = _resolve_xf_creds_safe(source)

    # 1) Spark Lite native WebSocket specs (wss://spark-api.xf-yun.com/v1.1/chat) — fallback for Dec 31 cutover
    ws_url = str(source.get("SPARK_WS_URL", "") or "").strip() or DEFAULT_SPARK_WS_URL
    ws_domain_env = str(source.get("SPARK_WS_DOMAIN", "") or "").strip()
    if ws_domain_env:
        ws_domain = ws_domain_env
    elif raw_model and not raw_model.lower().startswith("spark-x2"):
        ws_domain = raw_model
    else:
        ws_domain = DEFAULT_SPARK_WS_DOMAIN
    ws_max_tokens = min(max(1, int(raw_max_tokens or DEFAULT_SPARK_WS_MAX_TOKENS)), DEFAULT_SPARK_WS_MAX_TOKENS)

    spark_api_key = str(source.get("SPARK_API_KEY") or source.get("SPARK_APIKEY") or "").strip()
    spark_api_secret = str(source.get("SPARK_API_SECRET") or source.get("SPARK_APISECRET") or "").strip()
    spark_app_ids: list[str] = []
    for k in ("SPARK_APP_ID", "SPARK_APPID"):
        v = str(source.get(k, "") or "").strip()
        if v and v not in spark_app_ids:
            spark_app_ids.append(v)

    ws_entries: list[tuple[str, str, str]] = []
    if spark_api_key and spark_api_secret:
        norm_spark_key, norm_spark_secret, _ = _normalize_xf_key_pair_safe(
            spark_api_key, spark_api_secret
        )
        effective_app_ids = list(spark_app_ids)
        if not effective_app_ids:
            for k in ("XF_APP_ID", "XF_APPID"):
                v = str(source.get(k, "") or "").strip()
                if v and v not in effective_app_ids:
                    effective_app_ids.append(v)
        if not effective_app_ids and xf_creds:
            first_aid = str(xf_creds[0].app_id).strip()
            if first_aid:
                effective_app_ids.append(first_aid)
        for effective_app_id in effective_app_ids:
            ws_entries.append((effective_app_id, norm_spark_key, norm_spark_secret))

    for cred in xf_creds:
        aid = str(getattr(cred, "app_id", "") or "").strip()
        akey = str(getattr(cred, "api_key", "") or "").strip()
        asec = str(getattr(cred, "api_secret", "") or "").strip()
        if aid and akey and asec:
            ws_entries.append((aid, akey, asec))

    ws_specs: list[ProviderSpec] = []
    seen_ws: set[tuple[str, str, str]] = set()
    for aid, akey, asec in ws_entries:
        ident = (aid, akey, asec)
        if ident in seen_ws:
            continue
        seen_ws.add(ident)
        ws_specs.append(
            ProviderSpec(
                name=f"spark:{ws_domain}",
                display=f"spark ({ws_domain})",
                kind="spark_ws",
                api_key=akey,
                model=ws_domain,
                base_url=ws_url,
                max_tokens=ws_max_tokens,
                provider_id="spark",
                candidate_models=(ws_domain,),
                auto_discover_models=False,
                lowercase_retry=False,
                disable_thinking=False,
                capabilities=capabilities,
                weight=weight,
                app_id=aid,
                api_secret=asec,
            )
        )

    # Spark Lite has been retired; build ONLY Spark-X2.6-4B (Xingchen MaaS) HTTP specs.
    http_key_candidates: list[str] = []
    if not spark_api_secret:
        if spark_api_key:
            http_key_candidates.append(spark_api_key)
        indexed_re = re.compile(r"^SPARK_API_KEY_(\d+)$")
        indexed: list[tuple[int, str]] = []
        for k, v in source.items():
            m = indexed_re.match(str(k))
            if m and str(v or "").strip():
                indexed.append((int(m.group(1)), str(v).strip()))
        indexed.sort(key=lambda item: item[0])
        http_key_candidates.extend(val for _, val in indexed)
        multi_raw = str(source.get("SPARK_API_KEYS", "") or "").strip()
        if multi_raw:
            http_key_candidates.extend(piece.strip() for piece in re.split(r"[\s,;]+", multi_raw) if piece.strip())

    http_keys = _dedupe_str_tokens(http_key_candidates)

    http_specs: list[ProviderSpec] = []
    if http_keys:
        candidate_models = _parse_csv_list(source.get("SPARK_MODELS", ""))
        raw_enable_thinking = str(source.get("SPARK_ENABLE_THINKING", "") or "").strip()
        for key in http_keys:
            # Never route to retired Spark Lite endpoint/model.
            eff_base_url = raw_base_url or DEFAULT_SPARK_BASE_URL
            if "spark-api-open.xf-yun.com" in eff_base_url.lower():
                eff_base_url = DEFAULT_SPARK_BASE_URL
            eff_model = raw_model or (candidate_models[0] if candidate_models else DEFAULT_SPARK_MODEL)
            if eff_model.strip().lower() in ("lite", "spark_lite", "spark-lite"):
                eff_model = DEFAULT_SPARK_MODEL
            eff_max_tokens = raw_max_tokens

            default_disable_thinking = eff_model.lower().startswith("spark-x2")
            if raw_enable_thinking:
                disable_thinking = not _parse_bool(raw_enable_thinking, default=not default_disable_thinking)
            else:
                disable_thinking = _parse_bool(
                    source.get("SPARK_DISABLE_THINKING", ""),
                    default=default_disable_thinking,
                )
            http_specs.append(
                ProviderSpec(
                    name=f"spark:{eff_model}",
                    display=f"spark ({eff_model})",
                    kind="openai_compat",
                    api_key=key,
                    model=eff_model,
                    base_url=eff_base_url,
                    max_tokens=eff_max_tokens,
                    provider_id="spark",
                    candidate_models=tuple(candidate_models),
                    auto_discover_models=_parse_bool(
                        source.get("SPARK_AUTO_DISCOVER", ""),
                        default=eff_model.lower() == "auto",
                    ),
                    lowercase_retry=True,
                    disable_thinking=disable_thinking,
                    capabilities=capabilities,
                    weight=weight,
                )
            )

    combined = http_specs

    single = len(combined) == 1
    out: list[ProviderSpec] = []
    for idx, spec in enumerate(combined, 1):
        name = f"spark:{spec.model}" if single else f"spark#{idx}:{spec.model}"
        out.append(
            ProviderSpec(
                name=name,
                display=f"spark ({spec.model})",
                kind=spec.kind,
                api_key=spec.api_key,
                model=spec.model,
                base_url=spec.base_url,
                max_tokens=spec.max_tokens,
                provider_id="spark",
                candidate_models=spec.candidate_models,
                auto_discover_models=spec.auto_discover_models,
                lowercase_retry=spec.lowercase_retry,
                disable_thinking=spec.disable_thinking,
                extra_headers=spec.extra_headers,
                capabilities=spec.capabilities,
                weight=spec.weight,
                app_id=spec.app_id,
                api_secret=spec.api_secret,
            )
        )
    return out


def resolve_openai_compat_provider(env: Optional[Mapping[str, str]] = None) -> Optional[ProviderSpec]:
    """解析可选的通用 OpenAI 兼容扩展接口（返回首把 Key）。"""
    specs = _build_openai_specs_from_preset(BUILTIN_OPENAI_PRESETS["openai"], env)
    return specs[0] if specs else None


def resolve_openai_compat_providers(env: Optional[Mapping[str, str]] = None) -> list[ProviderSpec]:
    """解析全部通用 OpenAI 兼容扩展接口条目。"""
    return _build_openai_specs_from_preset(BUILTIN_OPENAI_PRESETS["openai"], env)


def _resolve_extra_env_providers(env: Optional[Mapping[str, str]] = None) -> dict[str, list[ProviderSpec]]:
    source = os.environ if env is None else env
    out: dict[str, list[ProviderSpec]] = {}

    extra_ids = _parse_csv_list(source.get("LLM_EXTRA_PROVIDERS", ""))
    for raw_pid in extra_ids:
        pid = _normalize_provider_id(raw_pid)
        if not pid or pid in BUILTIN_OPENAI_PRESETS or pid in out:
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
        base_url = str(entry.get("base_url") or "").strip()
        if not base_url:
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
            candidate_models[0] if candidate_models else "auto"
        )
        max_tokens = _parse_max_tokens(entry.get("max_tokens"), default=None)
        auto_discover = _parse_bool(
            entry.get("auto_discover_models"),
            default=(model.lower() == "auto"),
        )
        headers_raw = entry.get("headers")
        extra_headers: list[tuple[str, str]] = []
        if isinstance(headers_raw, dict):
            for hk, hv in headers_raw.items():
                hk_s = str(hk or "").strip()
                hv_s = str(hv or "").strip()
                if hk_s and hv_s:
                    extra_headers.append((hk_s, hv_s))
        capabilities = _parse_capabilities(entry.get("capabilities"))
        weight = _parse_weight(entry.get("weight"), default=1.0)

        single = len(deduped_keys) == 1
        specs: list[ProviderSpec] = []
        for idx, key in enumerate(deduped_keys, 1):
            base_name = f"{pid}:{model}"
            name = base_name if single else f"{pid}#{idx}:{model}"
            specs.append(
                ProviderSpec(
                    name=name,
                    display=f"{pid} ({model})",
                    kind="openai_compat",
                    api_key=key,
                    model=model,
                    base_url=base_url,
                    max_tokens=max_tokens,
                    provider_id=pid,
                    candidate_models=tuple(candidate_models),
                    auto_discover_models=auto_discover,
                    lowercase_retry=_parse_bool(entry.get("lowercase_retry"), default=False),
                    disable_thinking=_parse_bool(entry.get("disable_thinking"), default=False),
                    extra_headers=tuple(extra_headers),
                    capabilities=capabilities,
                    weight=weight,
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

    default_order = ["spark", *extra_order, "openai"]
    return groups, default_order


def resolve_provider_chain(
    env: Optional[Mapping[str, str]] = None,
    *,
    order_env_key: str = "LLM_GENERATION_ORDER",
    capability: Optional[str] = None,
) -> list[list[ProviderSpec]]:
    """按优先级分组解析全部已配置供应商（每组内为同一供应商的多 Key 列表）。

    默认顺序：spark -> <extra providers> -> openai。
    若设置 env[order_env_key]，则优先按该顺序排列，其余已配置供应商按默认顺序追加在末尾。
    若指定 capability（"generation" | "grading" | "assistant"），仅返回声明支持该能力的供应商。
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

    chain: list[list[ProviderSpec]] = []
    for pid in ordered_ids:
        specs = groups[pid]
        if capability:
            filtered = [s for s in specs if capability in s.capabilities]
            if not filtered:
                continue
            chain.append(filtered)
        else:
            chain.append(specs)
    return chain


def resolve_generation_chain(env: Optional[Mapping[str, str]] = None) -> list[list[ProviderSpec]]:
    """解析出卷通道供应商（单 AI 执行，优先取首个可用）。"""
    return resolve_provider_chain(env, order_env_key="LLM_GENERATION_ORDER", capability="generation")


def resolve_grading_chain(env: Optional[Mapping[str, str]] = None) -> list[list[ProviderSpec]]:
    """解析评分通道供应商（默认单 AI，开启 LLM_GRADING_ENSEMBLE 后支持多 AI 加权评分）。"""
    return resolve_provider_chain(env, order_env_key="LLM_GRADING_ORDER", capability="grading")


def resolve_assistant_chain(env: Optional[Mapping[str, str]] = None) -> list[list[ProviderSpec]]:
    """解析预留 AI 助手通道供应商。"""
    return resolve_provider_chain(env, order_env_key="LLM_ASSISTANT_ORDER", capability="assistant")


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
    """生成供 /health 展示的出卷策略字符串（当前默认：spark(spark-x2.6-4b)）。"""
    chain = resolve_generation_chain(env)
    if not chain:
        return "none"
    return " -> ".join(_compact_group_label(group) for group in chain)


def describe_grading_strategy(env: Optional[Mapping[str, str]] = None) -> str:
    """生成供 /health 展示的评分策略字符串（默认单链路 spark；多 AI 且开启集成时显示 ensemble[...]）。"""
    source = os.environ if env is None else env
    chain = resolve_grading_chain(source)
    if not chain:
        return "none"
    ensemble = _parse_bool(source.get("LLM_GRADING_ENSEMBLE", ""), default=False)
    if ensemble and len(chain) >= 2:
        return "ensemble[" + "+".join(_compact_group_label(group) for group in chain) + "]"
    return " -> ".join(_compact_group_label(group) for group in chain)


def describe_assistant_strategy(env: Optional[Mapping[str, str]] = None) -> str:
    """生成供 /health 展示的预留 AI 助手策略字符串。"""
    chain = resolve_assistant_chain(env)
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
    if pricing is None or not isinstance(pricing, Mapping):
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
    """探测 OpenAI 兼容供应商的 /models 列表，支持缓存与 switched-off 检测。"""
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
        reason = _compact_provider_error(r.status_code, body_text, (spec.api_key,))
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


async def call_spark_ws(
    spec: ProviderSpec,
    *,
    prompt_text: str,
    system_text: str = "",
    messages: Optional[Sequence[Mapping[str, Any]]] = None,
    temperature: float = 0.5,
    timeout: float = 90.0,
    on_progress: Optional[Callable[[float, str], None]] = None,
) -> str:
    """Call iFlytek Spark Lite v1.1 native WebSocket API (wss://spark-api.xf-yun.com/v1.1/chat).

    Protocol constraints enforced:
      - No role="system" (triggers error 10003 on v1.1/chat domain=lite); system_text is
        merged into a single role="user" message.
      - temperature strictly clamped to (0, 1].
      - max_tokens clamped to [1, 4096]; retries once with 2048 on 10003/10005.
    """
    import websockets  # lazy import so pure-stdlib unit tests can mock websockets

    secrets = tuple(s for s in (spec.api_key, spec.api_secret, spec.app_id) if s)
    if not (spec.app_id and spec.api_key and spec.api_secret):
        raise ProviderCallError(
            "Spark Lite WebSocket 缺少 app_id / api_key / api_secret",
            provider=spec.name,
            status_code=401,
        )

    ws_url = (spec.base_url or DEFAULT_SPARK_WS_URL).strip()
    domain = (spec.model or DEFAULT_SPARK_WS_DOMAIN).strip() or DEFAULT_SPARK_WS_DOMAIN
    if domain.lower().startswith("spark-x2"):
        domain = DEFAULT_SPARK_WS_DOMAIN
    sys_s = str(system_text or "").strip()
    usr_s = str(prompt_text or "").strip()
    ws_messages: list[dict[str, str]] = []
    if messages:
        for idx, m in enumerate(messages):
            role = str(m.get("role") or "user").strip().lower()
            raw_content = m.get("content")
            if isinstance(raw_content, list):
                content = "\n".join(
                    str(part.get("text") or "").strip()
                    for part in raw_content
                    if isinstance(part, Mapping) and str(part.get("type") or "") == "text" and str(part.get("text") or "").strip()
                ).strip()
            else:
                content = str(raw_content or "").strip()
            if role not in ("user", "assistant") or not content:
                continue
            if idx == 0 and role == "user" and sys_s:
                content = f"{sys_s}\n\n{content}"
            ws_messages.append({"role": role, "content": content})
        if ws_messages and ws_messages[0]["role"] != "user" and sys_s:
            ws_messages.insert(0, {"role": "user", "content": sys_s})
    if not ws_messages:
        combined_prompt = f"{sys_s}\n\n{usr_s}" if (sys_s and usr_s) else (usr_s or sys_s)
        ws_messages = [{"role": "user", "content": combined_prompt}]
    temp = max(0.05, min(1.0, float(temperature)))
    max_tok = min(max(1, int(spec.max_tokens or DEFAULT_SPARK_WS_MAX_TOKENS)), DEFAULT_SPARK_WS_MAX_TOKENS)

    async def _attempt(
        cur_domain: str,
        cur_max_tokens: int,
        cur_api_key: str,
        cur_api_secret: str,
    ) -> str:
        signed_url = _build_signed_ws_url_safe(ws_url, cur_api_key, cur_api_secret)
        req_payload = {
            "header": {
                "app_id": spec.app_id,
                "uid": "opencelst",
            },
            "parameter": {
                "chat": {
                    "domain": cur_domain,
                    "temperature": temp,
                    "max_tokens": cur_max_tokens,
                },
            },
            "payload": {
                "message": {
                    "text": ws_messages,
                },
            },
        }
        chunks: list[str] = []
        last_len = 0
        last_stage = ""

        async def _exchange() -> str:
            nonlocal last_len, last_stage
            async with websockets.connect(
                signed_url,
                open_timeout=10,
                close_timeout=5,
                max_size=4 * 1024 * 1024,
            ) as ws:
                await ws.send(json.dumps(req_payload, ensure_ascii=False))
                async for message in ws:
                    frame = json.loads(message)
                    header = frame.get("header") or {}
                    code = int(header.get("code") or 0)
                    if code != 0:
                        raw_msg = str(header.get("message") or f"Spark WS error {code}")
                        clean_msg = sanitize_error_text(f"Spark WS ({code}): {raw_msg}", secrets)
                        is_quota = code in (11200, 11201, 11202, 11203)
                        if is_quota:
                            status_code = 429
                        elif code in (10105, 10002, 10004):
                            status_code = 401
                        else:
                            status_code = 502
                        raise ProviderCallError(
                            clean_msg,
                            provider=spec.name,
                            status_code=status_code,
                            is_quota=is_quota,
                            error_code=str(code),
                        )
                    payload = frame.get("payload") or {}
                    choices = payload.get("choices") or {}
                    for item in choices.get("text") or []:
                        piece = str((item or {}).get("content") or "")
                        if piece:
                            chunks.append(piece)
                            if on_progress is not None:
                                last_len, last_stage = _emit_llm_stream_progress(
                                    strip_thinking_tags("".join(chunks)),
                                    on_progress,
                                    last_emit_len=last_len,
                                    last_stage=last_stage,
                                    provider_label=spec.name,
                                )
                    if int(header.get("status") or 0) == 2 or int(choices.get("status") or 0) == 2:
                        break
            return strip_thinking_tags("".join(chunks)).strip()

        try:
            return await asyncio.wait_for(_exchange(), timeout=timeout)
        except ProviderCallError:
            raise
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            is_401 = _is_ws_http_401(exc)
            clean = _extract_ws_error_detail(exc, secrets)
            raise ProviderCallError(
                f"Spark WS 连接失败: {clean}",
                provider=spec.name,
                status_code=401 if is_401 else 502,
            ) from exc

    active_key = spec.api_key
    active_secret = spec.api_secret

    async def _attempt_with_key_fallback(cur_domain: str, cur_max_tokens: int) -> str:
        nonlocal active_key, active_secret
        try:
            return await _attempt(cur_domain, cur_max_tokens, active_key, active_secret)
        except ProviderCallError as exc:
            if exc.status_code == 401 and active_key != active_secret:
                swapped_key, swapped_secret = active_secret, active_key
                try:
                    out = await _attempt(cur_domain, cur_max_tokens, swapped_key, swapped_secret)
                    active_key, active_secret = swapped_key, swapped_secret
                    return out
                except ProviderCallError as exc2:
                    raise ProviderCallError(
                        f"{exc} (swapped key/secret retry: {exc2})",
                        provider=spec.name,
                        status_code=401 if exc2.status_code == 401 else exc2.status_code,
                        is_quota=exc.is_quota or exc2.is_quota,
                        error_code=exc2.error_code or exc.error_code,
                    ) from exc2
            raise

    async def _attempt_with_token_fallback(cur_domain: str) -> str:
        try:
            return await _attempt_with_key_fallback(cur_domain, max_tok)
        except ProviderCallError as exc:
            if exc.error_code in ("10003", "10005") and max_tok > 2048:
                return await _attempt_with_key_fallback(cur_domain, 2048)
            raise

    try:
        cleaned = await _attempt_with_token_fallback(domain)
    except ProviderCallError as exc:
        if (
            exc.error_code == "11200"
            and domain.lower() == "lite"
            and "/v1.1/chat" in ws_url.lower()
        ):
            try:
                cleaned = await _attempt_with_token_fallback("general")
            except ProviderCallError as exc2:
                raise ProviderCallError(
                    f"{exc} (fallback domain=general: {exc2})",
                    provider=spec.name,
                    status_code=exc2.status_code,
                    is_quota=exc.is_quota or exc2.is_quota,
                    error_code=exc2.error_code or exc.error_code,
                ) from exc2
        else:
            raise

    if not cleaned:
        raise ProviderCallError(
            "Spark WS empty message content",
            provider=spec.name,
            status_code=502,
        )
    return cleaned


async def call_openai_compat(
    spec: ProviderSpec,
    *,
    prompt_text: str,
    system_text: str,
    messages: Optional[Sequence[Mapping[str, Any]]] = None,
    temperature: float = 0.7,
    timeout: float = 90.0,
    json_mode: bool = True,
    on_progress: Optional[Callable[[float, str], None]] = None,
) -> str:
    if spec.kind == "spark_ws":
        return await call_spark_ws(
            spec,
            prompt_text=prompt_text,
            system_text=system_text,
            messages=messages,
            temperature=temperature,
            timeout=timeout,
            on_progress=on_progress,
        )
    if spec.kind == "anthropic":
        return await _call_anthropic_compat(
            spec,
            prompt_text=prompt_text,
            system_text=system_text,
            messages=messages,
            temperature=temperature,
            timeout=timeout,
        )
    if spec.kind == "gemini":
        return await _call_gemini_compat(
            spec,
            prompt_text=prompt_text,
            system_text=system_text,
            messages=messages,
            temperature=temperature,
            timeout=timeout,
        )

    import httpx  # lazy import so pure-stdlib unit tests can mock httpx

    url = spec.base_url.rstrip("/")
    if not url.endswith("/chat/completions"):
        url += "/chat/completions"
    api_messages: list[dict[str, Any]] = []
    if system_text:
        api_messages.append({"role": "system", "content": system_text})
    if messages:
        for m in messages:
            role = str(m.get("role") or "user").strip().lower()
            raw_content = m.get("content")
            if role not in ("user", "assistant"):
                continue
            if isinstance(raw_content, list):
                parts = [p for p in raw_content if p]
                if parts:
                    api_messages.append({"role": role, "content": parts})
            else:
                content = str(raw_content or "").strip()
                if content:
                    api_messages.append({"role": role, "content": content})
    if len(api_messages) == (1 if system_text else 0):
        api_messages.append({"role": "user", "content": prompt_text})
    payload: dict[str, Any] = {
        "model": spec.model,
        "messages": api_messages,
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
        extra_headers=spec.extra_headers,
        capabilities=spec.capabilities,
        weight=spec.weight,
        app_id=spec.app_id,
        api_secret=spec.api_secret,
    )


def _spec_key_id(spec: ProviderSpec) -> str:
    return f"{spec.kind}:{spec.app_id}:{spec.api_key}"


async def _try_openai_compat_group(
    *,
    specs: Sequence[ProviderSpec],
    prompt_text: str,
    system_text: str,
    messages: Optional[Sequence[Mapping[str, Any]]] = None,
    parse_fn: Optional[Callable[[str], Any]],
    temperature: float,
    all_secrets: Sequence[str],
    logger: Callable[[str], None],
    timeout: float = 90.0,
    max_models: int = 4,
    json_mode: bool = True,
    on_progress: Optional[Callable[[float, str], None]] = None,
) -> tuple[Optional[FailoverResult], list[str], bool]:
    """执行一个供应商组（支持 Spark Lite WebSocket + OpenAI 兼容多 Key 轮询与模型级降级）。"""
    errors: list[str] = []
    if not specs:
        return None, errors, False

    first = specs[0]
    pid = first.provider_id or first.kind
    rotator = _get_provider_rotator(pid)
    key_to_spec = {_spec_key_id(s): s for s in specs if s.api_key}
    all_keys = list(key_to_spec.keys())
    attempt_keys = rotator.ordered_keys(all_keys)
    if not attempt_keys:
        msg = "all keys in quota cooldown"
        errors.append(f"{pid}: {msg}")
        logger(f"[OpenCELST] Provider '{pid}' skipped (quota_exceeded): {msg}")
        return None, errors, True

    is_ws_only = all(s.kind == "spark_ws" for s in specs)
    candidate_models: list[str] = []
    for m in first.candidate_models:
        if m and m.lower() != "auto" and m not in candidate_models:
            candidate_models.append(m)
    if first.model and first.model.lower() != "auto" and first.model not in candidate_models:
        candidate_models.insert(0, first.model)

    cache_key = f"{pid}:{_models_endpoint_url(first.base_url)}"
    if is_ws_only:
        if not candidate_models:
            candidate_models = [DEFAULT_SPARK_WS_DOMAIN]
    elif not candidate_models or (first.model.lower() == "auto" and first.auto_discover_models):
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
        cached = None if is_ws_only else _MODEL_DISCOVERY_CACHE.get(cache_key)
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
            if base_spec.kind == "spark_ws" and model_id.lower().startswith("spark-x2"):
                call_spec = base_spec
            else:
                call_spec = _spec_with_model(base_spec, model_id)
            parse_retries = 0
            max_parse_retries = 2
            last_parse_error = ""
            try_next_key = False
            while True:
                attempt_temp = (
                    temperature
                    if parse_retries == 0
                    else (min(temperature, 0.3) if parse_retries == 1 else min(temperature, 0.2))
                )
                attempt_prompt = (
                    prompt_text
                    + f"\n注意：上次输出未通过结构校验（原因：{last_parse_error}）。"
                    "请严格修正该错误并按照系统提示词要求的 JSON 结构输出一个完整合法的 JSON 对象"
                    "（特别核对数组题数：threeQuestions 必须正好 3 题、fiveAnswers 必须正好 5 题、keywords 必须正好 5 个），"
                    "不要包含 Markdown 代码块或多余说明。"
                    if (parse_retries > 0 and json_mode)
                    else prompt_text
                )
                try:
                    raw = await call_openai_compat(
                        call_spec,
                        prompt_text=attempt_prompt,
                        system_text=system_text,
                        messages=messages,
                        temperature=attempt_temp,
                        timeout=timeout,
                        json_mode=json_mode,
                        on_progress=on_progress,
                    )
                    try:
                        parsed = parse_fn(raw) if parse_fn is not None else None
                    except ValueError as parse_exc:
                        if parse_retries < max_parse_retries and json_mode:
                            parse_retries += 1
                            last_parse_error = sanitize_error_text(
                                str(parse_exc).strip() or type(parse_exc).__name__,
                                all_secrets,
                            )
                            next_temp = min(temperature, 0.3) if parse_retries == 1 else min(temperature, 0.2)
                            logger(
                                f"[OpenCELST] Provider '{call_spec.name}' parse failed ({last_parse_error}); "
                                f"retrying ({parse_retries}/{max_parse_retries}) with temperature={next_temp}"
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
                    if is_switched_off:
                        return None, errors, first_quota
                    if is_auth_fail and len(attempt_keys) <= 1:
                        return None, errors, first_quota
                    if is_model_unavail:
                        _mark_model_cooldown(pid, model_id)
                        model_unavailable_hit = True
                        break
                    if is_quota or (len(attempt_keys) > 1 and not is_switched_off and not is_model_unavail):
                        try_next_key = True
                        break
                    break
            if model_unavailable_hit:
                break
            if try_next_key:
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
            for secret in (spec.api_key, spec.api_secret, spec.app_id):
                if secret and secret not in seen:
                    seen.add(secret)
                    secrets.append(secret)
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
    rotator: Optional[KeyRotator] = None,
    on_progress: Optional[Callable[[float, str], None]] = None,
    model_id: Optional[str] = None,
    custom_spec: Optional[ProviderSpec] = None,
) -> FailoverResult:
    """出卷通道（单 AI 执行）：默认使用讯飞星火 Spark-X2.6-4B；如传入 model_id 或 custom_spec 则按指定模型执行。"""
    del keyframes_b64, rotator
    source = os.environ if env is None else env
    mid = normalize_model_id(model_id)
    if custom_spec is not None:
        chain: list[list[ProviderSpec]] = [[custom_spec]]
    elif mid:
        specs = resolve_model_specs(mid, source, capability="generation")
        if not specs:
            raise NoProvidersConfiguredError(
                f"所选生卷模型「{mid}」尚未在服务器配置或暂未打通，请在高级设置中切换为其他模型"
            )
        chain = [specs]
    else:
        chain = resolve_generation_chain(source)
        if not chain:
            raise NoProvidersConfiguredError(
                "服务器尚未配置任何大模型 Key，请编辑 server/.env 填入 SPARK_API_KEY（或扩展供应商配置）"
            )

    logger = log_fn or (lambda msg: print(msg, flush=True))
    all_secrets = _collect_all_secrets(chain)

    errors: list[str] = []
    first_failed_provider: Optional[str] = None
    first_failed_is_quota = False

    for group in chain:
        first = group[0]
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


async def chat_assistant(
    *,
    prompt_text: str,
    system_text: str = "你是 OpenCELST 广东高考英语听说学习助手，回答简洁、准确、友好。",
    messages: Optional[Sequence[Mapping[str, Any]]] = None,
    temperature: float = 0.7,
    env: Optional[Mapping[str, str]] = None,
    log_fn: Optional[Callable[[str], None]] = None,
    timeout: float = 45.0,
    model_id: Optional[str] = None,
) -> FailoverResult:
    """AI 助手通道：默认使用支持 assistant 能力的星火单链路；如传入 model_id 则严格按指定模型执行。"""
    source = os.environ if env is None else env
    mid = normalize_model_id(model_id)
    if mid:
        specs = resolve_model_specs(mid, source, capability="assistant")
        if not specs:
            raise NoProvidersConfiguredError(
                f"所选助手模型「{mid}」尚未在服务器配置或暂未打通，请在高级设置中切换为其他模型"
            )
        chain: list[list[ProviderSpec]] = [specs]
    else:
        chain = resolve_assistant_chain(source)
        if not chain:
            raise NoProvidersConfiguredError(
                "服务器尚未配置 AI 助手大模型 Key，请编辑 server/.env 填入 SPARK_API_KEY"
            )

    logger = log_fn or (lambda msg: print(msg, flush=True))
    all_secrets = _collect_all_secrets(chain)
    errors: list[str] = []
    first_failed_provider: Optional[str] = None
    first_failed_is_quota = False

    for group in chain:
        first = group[0]
        res, grp_errors, grp_first_quota = await _try_openai_compat_group(
            specs=group,
            prompt_text=prompt_text,
            system_text=system_text,
            messages=messages,
            parse_fn=None,
            temperature=temperature,
            all_secrets=all_secrets,
            logger=logger,
            timeout=timeout,
            json_mode=False,
        )
        if res is not None:
            if errors:
                return FailoverResult(
                    raw_text=res.raw_text,
                    parsed=res.parsed,
                    provider=res.provider,
                    fallback_from=first_failed_provider,
                    fallback_reason="quota_exceeded" if first_failed_is_quota else "provider_error",
                    errors=errors + res.errors,
                )
            return res
        if grp_errors:
            errors.extend(grp_errors)
            if first_failed_provider is None:
                first_failed_provider = first.name
                first_failed_is_quota = grp_first_quota

    raise AllProvidersFailedError(
        "AI 助手调用失败：" + " | ".join(errors),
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


def combine_weighted_grades(
    entries: Sequence[tuple[str, Mapping[str, Any], float]],
    *,
    full_score: float,
    key_points: Sequence[str],
) -> tuple[dict[str, Any], dict[str, float]]:
    """通用多 AI 评分加权合并器（按 0.5 分刻度四舍五入，权重自动归一化）。"""
    valid = [(pid, parsed, float(w)) for pid, parsed, w in entries if float(w) > 0.0]
    if not valid:
        raise ValueError("combine_weighted_grades requires at least one entry with positive weight")
    total_weight = sum(w for _, _, w in valid)
    norm_weights: dict[str, float] = {}
    weighted_sum = 0.0
    all_hit: list[Any] = []
    all_missed: list[Any] = []
    feedback = ""
    for pid, parsed, w in valid:
        nw = w / total_weight
        norm_weights[pid] = round(nw, 4)
        weighted_sum += float(parsed.get("score", 0.0) or 0.0) * nw
        all_hit.extend(list(parsed.get("hit") or []))
        all_missed.extend(list(parsed.get("missed") or []))
        if not feedback:
            fb = str(parsed.get("feedback") or "").strip()
            if fb:
                feedback = fb

    max_score = max(0.0, float(full_score))
    clamped = min(max(weighted_sum, 0.0), max_score)
    final_score = math.floor(clamped * 2.0 + 0.5) / 2.0

    hit = _dedupe_str_list(all_hit)
    hit_set = set(hit)
    missed = [item for item in _dedupe_str_list(all_missed) if item not in hit_set]
    if not missed and not hit and final_score == 0.0:
        missed = [str(k) for k in key_points]

    return (
        {
            "score": final_score,
            "hit": hit,
            "missed": missed,
            "feedback": feedback or "已按要点完成评估",
        },
        norm_weights,
    )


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
    rotator: Optional[KeyRotator] = None,
    model_weights: Optional[Mapping[str, float]] = None,
    custom_llm: Optional[Mapping[str, Any]] = None,
) -> WeightedGradeResult:
    """开放题评分通道：默认单 AI（星火 Spark-X2.6-4B）；传入 model_weights 或开启 LLM_GRADING_ENSEMBLE 后支持多 AI 加权评分（支持用户自定义 API 模型）。"""
    del rotator
    source = os.environ if env is None else env
    logger = log_fn or (lambda msg: print(msg, flush=True))

    requested_weights: dict[str, float] = {}
    if model_weights:
        for raw_pid, raw_w in model_weights.items():
            pid = normalize_model_id(str(raw_pid))
            w = _parse_weight(raw_w, default=-1.0)
            if pid and w > 0.0:
                requested_weights[pid] = requested_weights.get(pid, 0.0) + w

    if requested_weights:
        selected_groups: list[tuple[str, list[ProviderSpec], float]] = []
        missing_errors: list[str] = []
        for pid, w in requested_weights.items():
            if pid.startswith("custom:"):
                if custom_llm:
                    model_name = pid[7:].strip()
                    try:
                        cspec = await build_custom_provider_spec(
                            custom_llm,
                            model_override=model_name,
                        )
                        selected_groups.append((pid, [cspec], w))
                    except Exception as exc:
                        missing_errors.append(f"{pid}: {exc}")
                else:
                    missing_errors.append(f"{pid}: 缺少自定义大模型接口配置")
                continue
            specs = resolve_model_specs(pid, source, capability="grading")
            if specs:
                selected_groups.append((pid, specs, w))
            else:
                missing_errors.append(f"{pid}: 评分模型尚未在服务器配置或暂未打通")
        if not selected_groups:
            raise NoProvidersConfiguredError(
                "所选评分模型均未在服务器配置：" + " | ".join(missing_errors)
            )

        all_secrets = _collect_all_secrets([g for _, g, _ in selected_groups])
        if len(selected_groups) >= 2:
            tasks = [
                _try_openai_compat_group(
                    specs=specs,
                    prompt_text=prompt_text,
                    system_text=system_text,
                    parse_fn=parse_fn,
                    temperature=temperature,
                    all_secrets=all_secrets,
                    logger=logger,
                    timeout=35.0,
                )
                for _, specs, _ in selected_groups
            ]
            results = await asyncio.gather(*tasks)
            errors: list[str] = list(missing_errors)
            succeeded: list[tuple[str, FailoverResult, float]] = []
            for (pid, _, w), (res, grp_errors, _) in zip(selected_groups, results):
                if grp_errors:
                    errors.extend(grp_errors)
                if res is not None:
                    succeeded.append((pid, res, w))

            if len(succeeded) >= 2:
                combined, norm_weights = combine_weighted_grades(
                    [(pid, res.parsed, w) for pid, res, w in succeeded],
                    full_score=full_score,
                    key_points=key_points,
                )
                components = {
                    pid: {"provider": res.provider, "score": float(res.parsed.get("score", 0.0) or 0.0)}
                    for pid, res, _ in succeeded
                }
                label_parts = [f"{pid}({int(round(norm_weights[pid] * 100))}%)" for pid, _, _ in succeeded]
                return WeightedGradeResult(
                    score=float(combined["score"]),
                    hit=list(combined["hit"]),
                    missed=list(combined["missed"]),
                    feedback=str(combined["feedback"]),
                    provider="ensemble:" + "+".join(label_parts),
                    strategy="weighted_ensemble",
                    weights=norm_weights,
                    components=components,
                    errors=errors,
                )
            if len(succeeded) == 1:
                pid, res, _ = succeeded[0]
                parsed = res.parsed
                return WeightedGradeResult(
                    score=float(parsed["score"]),
                    hit=list(parsed.get("hit") or []),
                    missed=list(parsed.get("missed") or []),
                    feedback=str(parsed.get("feedback") or "已按要点完成评估"),
                    provider=res.provider,
                    strategy=f"{pid}_fallback",
                    weights={pid: 1.0},
                    components={pid: {"provider": res.provider, "score": float(parsed.get("score", 0.0) or 0.0)}},
                    errors=errors,
                )
            raise AllProvidersFailedError(
                "所有选定评分模型调用失败：" + " | ".join(errors),
                errors=errors,
            )

        pid, specs, _ = selected_groups[0]
        res, grp_errors, _ = await _try_openai_compat_group(
            specs=specs,
            prompt_text=prompt_text,
            system_text=system_text,
            parse_fn=parse_fn,
            temperature=temperature,
            all_secrets=all_secrets,
            logger=logger,
            timeout=35.0,
        )
        errors = list(missing_errors) + list(grp_errors)
        if res is not None:
            parsed = res.parsed
            return WeightedGradeResult(
                score=float(parsed["score"]),
                hit=list(parsed.get("hit") or []),
                missed=list(parsed.get("missed") or []),
                feedback=str(parsed.get("feedback") or "已按要点完成评估"),
                provider=res.provider,
                strategy=f"{pid}_fallback" if missing_errors else f"{pid}_primary",
                weights={pid: 1.0},
                components={pid: {"provider": res.provider, "score": float(parsed.get("score", 0.0) or 0.0)}},
                errors=errors,
            )
        raise AllProvidersFailedError(
            "评分模型调用失败：" + " | ".join(errors),
            errors=errors,
        )

    chain = resolve_grading_chain(source)
    if not chain:
        raise NoProvidersConfiguredError(
            "服务器尚未配置任何大模型 Key，请编辑 server/.env 填入 SPARK_API_KEY（或扩展供应商配置）"
        )

    all_secrets = _collect_all_secrets(chain)
    ensemble_enabled = _parse_bool(source.get("LLM_GRADING_ENSEMBLE", ""), default=False)
    weight_overrides = _parse_grading_weights(str(source.get("LLM_GRADING_WEIGHTS", "") or ""))

    if ensemble_enabled and len(chain) >= 2:
        tasks = [
            _try_openai_compat_group(
                specs=group,
                prompt_text=prompt_text,
                system_text=system_text,
                parse_fn=parse_fn,
                temperature=temperature,
                all_secrets=all_secrets,
                logger=logger,
                timeout=35.0,
            )
            for group in chain
        ]
        results = await asyncio.gather(*tasks)
        errors: list[str] = []
        succeeded: list[tuple[str, FailoverResult, float]] = []
        for group, (res, grp_errors, _) in zip(chain, results):
            if grp_errors:
                errors.extend(grp_errors)
            if res is not None:
                first = group[0]
                pid = first.provider_id or first.kind
                w = weight_overrides.get(pid, first.weight)
                succeeded.append((pid, res, w))

        if len(succeeded) >= 2:
            combined, norm_weights = combine_weighted_grades(
                [(pid, res.parsed, w) for pid, res, w in succeeded],
                full_score=full_score,
                key_points=key_points,
            )
            components = {
                pid: {"provider": res.provider, "score": float(res.parsed.get("score", 0.0) or 0.0)}
                for pid, res, _ in succeeded
            }
            label_parts = [f"{pid}({int(round(norm_weights[pid] * 100))}%)" for pid, _, _ in succeeded]
            return WeightedGradeResult(
                score=float(combined["score"]),
                hit=list(combined["hit"]),
                missed=list(combined["missed"]),
                feedback=str(combined["feedback"]),
                provider="ensemble:" + "+".join(label_parts),
                strategy="weighted_ensemble",
                weights=norm_weights,
                components=components,
                errors=errors,
            )
        if len(succeeded) == 1:
            pid, res, _ = succeeded[0]
            parsed = res.parsed
            return WeightedGradeResult(
                score=float(parsed["score"]),
                hit=list(parsed.get("hit") or []),
                missed=list(parsed.get("missed") or []),
                feedback=str(parsed.get("feedback") or "已按要点完成评估"),
                provider=res.provider,
                strategy=f"{pid}_fallback",
                weights={pid: 1.0},
                components={pid: {"provider": res.provider, "score": float(parsed.get("score", 0.0) or 0.0)}},
                errors=errors,
            )
        raise AllProvidersFailedError(
            "所有大模型判分失败：" + " | ".join(errors),
            errors=errors,
        )

    errors = []
    for group in chain:
        first = group[0]
        pid = first.provider_id or first.kind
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
    """探测全部已配置供应商的连通性、可用模型列表、能力与开关状态（绝不泄露任何密钥）。"""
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
            "base_url": first.base_url,
            "capabilities": list(first.capabilities),
            "weight": first.weight,
            "ok": False,
            "switched_off": False,
            "models": [],
            "error": "",
        }
        if first.kind == "spark_ws":
            entry["protocol"] = "ws"
            entry["models"] = [first.model]
            entry["model_count"] = 1
            entry["ok"] = bool(first.app_id and first.api_key and first.api_secret)
            entry["switched_off"] = False
            entry["status_code"] = None
            if live_ping:
                try:
                    t0 = time.monotonic()
                    txt = await call_spark_ws(
                        first,
                        prompt_text='Reply strictly with JSON: {"ok":true}',
                        system_text="Reply only with valid JSON.",
                        temperature=0.1,
                        timeout=timeout,
                    )
                    entry["ping_model"] = first.model
                    entry["ping_ok"] = bool(txt.strip())
                    entry["ping_ms"] = int(round((time.monotonic() - t0) * 1000))
                    entry["ok"] = entry["ping_ok"]
                    entry["error"] = "" if entry["ping_ok"] else "empty response"
                except Exception as exc:
                    entry["ping_model"] = first.model
                    entry["ping_ok"] = False
                    entry["ok"] = False
                    entry["error"] = sanitize_error_text(str(exc).strip() or type(exc).__name__, all_secrets)
            reports.append(entry)
            continue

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
                    "assistant_strategy": describe_assistant_strategy(),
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
