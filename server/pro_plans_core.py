"""OpenCELST Pro 会员套餐与价格配置核心模块（纯标准库，无 FastAPI 依赖）。

设计要点：
- 支持在不发版、不重启后端进程的情况下，实时修改会员价格、原价、有效期文案、
  天数、计费周期、角标、推荐项、说明文案、信件内容、权益列表与联系方式。
- 配置优先读取环境变量 `PRO_PLANS_JSON`，其次读取 `PRO_PLANS_FILE`
  （默认 `server/data/pro_plans.json`，会被 VPS 部署脚本保留）。
- 使用原子写（tmp + fsync + os.replace），每次请求热读取最新配置，并带严格 no-store 响应头。
"""
from __future__ import annotations

import copy
import datetime as dt
import decimal
import json
import os
import re
import tempfile
import threading
import urllib.parse
from pathlib import Path
from typing import Any, Optional

SHANGHAI_TZ = dt.timezone(dt.timedelta(hours=8))
DEFAULT_PRO_PLANS_PATH = Path(__file__).resolve().parent / "data" / "pro_plans.json"

ALLOWED_SELECTION_MODES = frozenset({"display_only", "selectable"})
ALLOWED_SELECTION_ACTIONS = frozenset({"redeem", "contact", "url"})
ALLOWED_BILLING_CYCLES = frozenset(
    {"monthly", "quarterly", "yearly", "season", "lifetime", "custom"}
)
ALLOWED_BENEFIT_ICONS = frozenset(
    {"library", "sparkles", "infinity", "bolt", "star", "shield", "check"}
)
ALLOWED_CONTACT_ICONS = frozenset(
    {"email", "wechat", "wechat_alt", "qq", "link", "phone"}
)
_PLAN_ID_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9_-]{0,63}$")

_DEFAULT_BENEFITS: list[dict[str, str]] = [
    {
        "icon": "library",
        "title": "全部 48 套历年真题与 .zip 导入",
        "subtitle": "完整覆盖近年广东高考听说真题与自定义题包",
    },
    {
        "icon": "sparkles",
        "title": "无限次 AI 模拟卷与专项特训",
        "subtitle": "随时按需生成贴合考纲的模拟卷与分题型练习",
    },
    {
        "icon": "infinity",
        "title": "每日无限次全真模考与练习",
        "subtitle": "不限次数完整模拟人机对话全流程并保存记录",
    },
]

_DEFAULT_CONTACTS: list[dict[str, str]] = [
    {
        "icon": "email",
        "title": "邮箱联系",
        "subtitle": "support@opencelst.cv",
        "copy_label": "邮箱",
        "copy_value": "support@opencelst.cv",
    },
    {
        "icon": "wechat",
        "title": "开发者微信",
        "subtitle": "13417147621 (Evander Y. Zhao)",
        "copy_label": "微信号",
        "copy_value": "13417147621",
    },
    {
        "icon": "wechat_alt",
        "title": "开发者微信",
        "subtitle": "13417093336 (Kevin Lin)",
        "copy_label": "微信号",
        "copy_value": "13417093336",
    },
]

_NEW_LETTER_TITLE = "致每一位备考的前行者"
_NEW_LETTER_PARAGRAPHS: list[str] = [
    "做 OpenCELST，是出于一个简单的想法：让准备广东高考英语听说的同学，都能有一套顺手、安静、贴近考场的练习工具。",
    "它由我们独立开发和维护，不是公益项目，与任何官方考试机构也没有隶属关系。",
    "项目代码是开源的，但让它稳定在线并不免费。服务器、域名和带宽，每一次语音评测与大模型调用，以及长期的版本维护，都是实实在在的成本。",
    "来源真切，去向坦诚：为了让它持续运行和更新，我们设置了 Premium 方案：12 元，有效期至 2027 年 3 月 31 日（除特别说明外，会员天数可自动叠加）。如果基础免费额度已经够用，安心练习就好，不必开通。",
    "祝备考顺利，开口从容。",
]
_COMMON_LETTER_PARAGRAPHS: list[str] = _NEW_LETTER_PARAGRAPHS[:3]

DEFAULT_PRO_PLANS_CONFIG: dict[str, Any] = {
    "version": 1,
    "updated_at": None,
    "headline": "OpenCELST Premium",
    "expired_subtitle": "原权益已到期，欢迎继续同行",
    "letter_title": _NEW_LETTER_TITLE,
    "letter_paragraphs": copy.deepcopy(_NEW_LETTER_PARAGRAPHS),
    "letter_signature": "Evander Y. Zhao & Kevin Lin",
    "letter_role": "",
    "redeem_notice": "非公益项目，需承担服务器与 API 运行成本：¥12 / 有效期至 2027.3.31（除特殊说明外，会员天数可叠加）",
    "selection_mode": "display_only",
    "selection_action": "redeem",
    "selection_action_url": "",
    "plans_subtitle": "",
    "cta_label": "",
    "plans": [
        {
            "id": "exam_2027_season",
            "name": "2027 备考季",
            "currency": "¥",
            "price": "12",
            "original_price": "",
            "validity_label": "有效期至 2027.3.31",
            "duration_days": None,
            "billing_cycle": "season",
            "badge": "",
            "description": "",
            "action_url": "",
            "recommended": True,
            "enabled": True,
            "sort_order": 0,
        },
    ],
    "benefits": copy.deepcopy(_DEFAULT_BENEFITS),
    "contacts": copy.deepcopy(_DEFAULT_CONTACTS),
}

PRO_PLAN_PRESETS: dict[str, dict[str, Any]] = {
    "season_2027": copy.deepcopy(DEFAULT_PRO_PLANS_CONFIG),
    "monthly_yearly": {
        "version": 2,
        "updated_at": None,
        "headline": "OpenCELST Premium",
        "expired_subtitle": "原权益已到期，欢迎继续同行",
        "letter_title": _NEW_LETTER_TITLE,
        "letter_paragraphs": copy.deepcopy(_NEW_LETTER_PARAGRAPHS),
        "letter_signature": "Evander Y. Zhao & Kevin Lin",
        "letter_role": "",
        "redeem_notice": "",
        "selection_mode": "display_only",
        "selection_action": "redeem",
        "selection_action_url": "",
        "plans_subtitle": "",
        "cta_label": "",
        "plans": [
            {
                "id": "monthly",
                "name": "月度会员",
                "currency": "¥",
                "price": "15",
                "original_price": "",
                "validity_label": "30 天有效期",
                "duration_days": 30,
                "billing_cycle": "monthly",
                "badge": "",
                "description": "按月灵活开通，除特殊说明外可叠加",
                "action_url": "",
                "recommended": False,
                "enabled": True,
                "sort_order": 0,
            },
            {
                "id": "quarterly",
                "name": "季度会员",
                "currency": "¥",
                "price": "38",
                "original_price": "45",
                "validity_label": "90 天有效期",
                "duration_days": 90,
                "billing_cycle": "quarterly",
                "badge": "省 16%",
                "description": "覆盖一学期冲刺节奏，可顺延叠加",
                "action_url": "",
                "recommended": False,
                "enabled": True,
                "sort_order": 1,
            },
            {
                "id": "yearly",
                "name": "年度会员",
                "currency": "¥",
                "price": "98",
                "original_price": "180",
                "validity_label": "365 天有效期",
                "duration_days": 365,
                "billing_cycle": "yearly",
                "badge": "最划算",
                "description": "全年畅练，平均每月约 ¥8.2",
                "action_url": "",
                "recommended": True,
                "enabled": True,
                "sort_order": 2,
            },
        ],
        "benefits": copy.deepcopy(_DEFAULT_BENEFITS),
        "contacts": copy.deepcopy(_DEFAULT_CONTACTS),
    },
}


def _normalize_now(now: Optional[dt.datetime]) -> dt.datetime:
    if now is None:
        return dt.datetime.now(dt.timezone.utc)
    if now.tzinfo is None:
        return now.replace(tzinfo=SHANGHAI_TZ).astimezone(dt.timezone.utc)
    return now.astimezone(dt.timezone.utc)


def format_shanghai_iso(dt_val: Optional[dt.datetime]) -> Optional[str]:
    if dt_val is None:
        return None
    return _normalize_now(dt_val).astimezone(SHANGHAI_TZ).isoformat(timespec="seconds")


def _clean_text(value: Any, *, max_len: int = 500, default: str = "") -> str:
    if value is None:
        return default
    return str(value).strip()[:max_len]


def _normalize_price_str(value: Any, *, allow_empty: bool = False, require_positive: bool = False) -> str:
    if value is None or (isinstance(value, str) and not value.strip()):
        if allow_empty:
            return ""
        raise ValueError("套餐价格不能为空")
    if isinstance(value, bool):
        raise ValueError("套餐价格格式无效")
    raw = str(value).strip().replace(",", "")
    if raw.startswith(("¥", "￥", "$")):
        raw = raw[1:].strip()
    try:
        dec = decimal.Decimal(raw)
    except decimal.InvalidOperation as exc:
        raise ValueError(f"套餐价格格式无效：{value}") from exc
    if not dec.is_finite():
        raise ValueError(f"套餐价格格式无效：{value}")
    if dec < 0:
        raise ValueError("套餐价格不能为负数")
    if require_positive and dec <= 0:
        raise ValueError("原价必须大于 0")
    normalized = format(dec.normalize(), "f")
    if "." in normalized:
        normalized = normalized.rstrip("0").rstrip(".")
    return normalized or "0"


def _normalize_selection_mode(value: Any, *, strict: bool) -> str:
    if value is None or (isinstance(value, str) and not value.strip()):
        return "display_only"
    if isinstance(value, bool):
        return "selectable" if value else "display_only"
    key = str(value).strip().lower()
    if key in {"display_only", "display", "none", "readonly", "off", "false"}:
        return "display_only"
    if key in {"selectable", "select", "on", "true"}:
        return "selectable"
    if strict:
        raise ValueError(f"不支持的套餐选择模式：{value}（可选：display_only / selectable）")
    return "display_only"


def _normalize_selection_action(value: Any, *, strict: bool) -> str:
    if value is None or (isinstance(value, str) and not value.strip()):
        return "redeem"
    key = str(value).strip().lower()
    if key in ALLOWED_SELECTION_ACTIONS:
        return key
    if strict:
        raise ValueError(f"不支持的选择动作：{value}（可选：redeem / contact / url）")
    return "redeem"


def _normalize_action_url(value: Any, *, strict: bool) -> str:
    if value is None:
        return ""
    raw = str(value).strip()
    if not raw:
        return ""
    parsed = urllib.parse.urlparse(raw)
    if len(raw) > 500 or parsed.scheme.lower() != "https" or not parsed.netloc:
        if strict:
            raise ValueError("跳转链接必须是有效的 https:// 地址")
        return ""
    return raw


def _normalize_duration_days(value: Any) -> Optional[int]:
    if value is None or (isinstance(value, str) and not value.strip()):
        return None
    if isinstance(value, bool):
        raise ValueError("有效天数格式无效")
    try:
        days = int(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"有效天数必须为整数：{value}") from exc
    if days < 1 or days > 3650:
        raise ValueError("有效天数必须在 1 到 3650 之间")
    return days


def _normalize_plan(raw: Any, *, idx: int, strict: bool) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raise ValueError("套餐项必须是 JSON 对象")
    plan_id = _clean_text(raw.get("id"), max_len=64)
    if not plan_id:
        if strict:
            raise ValueError("套餐 id 不能为空")
        plan_id = f"plan_{idx + 1}"
    if strict and not _PLAN_ID_RE.match(plan_id):
        raise ValueError(f"套餐 id 格式无效：{plan_id}（仅支持字母、数字、下划线和短横线）")
    name = _clean_text(raw.get("name"), max_len=60)
    if not name:
        if strict:
            raise ValueError(f"套餐 {plan_id} 的名称不能为空")
        name = plan_id
    currency = _clean_text(raw.get("currency"), max_len=8, default="¥") or "¥"
    if strict:
        price = _normalize_price_str(raw.get("price"), allow_empty=False)
        original_price = _normalize_price_str(raw.get("original_price"), allow_empty=True, require_positive=True)
        duration_days = _normalize_duration_days(raw.get("duration_days"))
    else:
        try:
            price = _normalize_price_str(raw.get("price"), allow_empty=False)
        except ValueError:
            price = "0"
        try:
            original_price = _normalize_price_str(raw.get("original_price"), allow_empty=True, require_positive=True)
        except ValueError:
            original_price = ""
        try:
            duration_days = _normalize_duration_days(raw.get("duration_days"))
        except ValueError:
            duration_days = None

    validity_label = _clean_text(raw.get("validity_label"), max_len=80)
    if not validity_label:
        if duration_days is not None:
            validity_label = f"{duration_days} 天有效期"
        elif strict:
            raise ValueError(f"套餐 {plan_id} 的有效期文案（validity_label）不能为空")
        else:
            validity_label = "长期有效"

    cycle = _clean_text(raw.get("billing_cycle"), max_len=24, default="custom").lower()
    if cycle not in ALLOWED_BILLING_CYCLES:
        if strict and raw.get("billing_cycle") not in (None, ""):
            raise ValueError(f"不支持的计费周期：{cycle}")
        cycle = "custom"

    raw_sort = raw.get("sort_order", idx)
    try:
        sort_order = int(raw_sort) if not isinstance(raw_sort, bool) else idx
    except (TypeError, ValueError):
        if strict:
            raise ValueError(f"套餐 {plan_id} 的 sort_order 必须是整数")
        sort_order = idx

    return {
        "id": plan_id,
        "name": name,
        "currency": currency,
        "price": price,
        "original_price": original_price,
        "validity_label": validity_label,
        "duration_days": duration_days,
        "billing_cycle": cycle,
        "badge": _clean_text(raw.get("badge"), max_len=24),
        "description": _clean_text(raw.get("description"), max_len=200),
        "action_url": _normalize_action_url(raw.get("action_url"), strict=strict),
        "recommended": bool(raw.get("recommended", False)),
        "enabled": bool(raw.get("enabled", True)),
        "sort_order": sort_order,
    }


def _normalize_benefits(raw: Any, *, strict: bool) -> list[dict[str, str]]:
    if not isinstance(raw, list):
        if strict:
            raise ValueError("benefits 必须是列表")
        return copy.deepcopy(_DEFAULT_BENEFITS)
    out: list[dict[str, str]] = []
    for item in raw:
        if not isinstance(item, dict):
            if strict:
                raise ValueError("benefits 元素必须是对象")
            continue
        title = _clean_text(item.get("title"), max_len=120)
        if not title:
            continue
        icon = _clean_text(item.get("icon"), max_len=24, default="check").lower()
        if icon not in ALLOWED_BENEFIT_ICONS:
            icon = "check"
        out.append(
            {
                "icon": icon,
                "title": title,
                "subtitle": _clean_text(item.get("subtitle"), max_len=240),
            }
        )
    return out if out else copy.deepcopy(_DEFAULT_BENEFITS)


def _normalize_contacts(raw: Any, *, strict: bool) -> list[dict[str, str]]:
    if not isinstance(raw, list):
        if strict:
            raise ValueError("contacts 必须是列表")
        return copy.deepcopy(_DEFAULT_CONTACTS)
    out: list[dict[str, str]] = []
    for item in raw:
        if not isinstance(item, dict):
            if strict:
                raise ValueError("contacts 元素必须是对象")
            continue
        title = _clean_text(item.get("title"), max_len=60)
        subtitle = _clean_text(item.get("subtitle"), max_len=160)
        copy_value = _clean_text(item.get("copy_value"), max_len=160) or subtitle
        if not title and not subtitle:
            continue
        icon = _clean_text(item.get("icon"), max_len=24, default="email").lower()
        if icon not in ALLOWED_CONTACT_ICONS:
            icon = "link"
        out.append(
            {
                "icon": icon,
                "title": title or "联系方式",
                "subtitle": subtitle or copy_value,
                "copy_label": _clean_text(item.get("copy_label"), max_len=24) or title or "联系方式",
                "copy_value": copy_value,
            }
        )
    return out if out else copy.deepcopy(_DEFAULT_CONTACTS)


def synthesize_redeem_notice(plans: list[dict[str, Any]]) -> str:
    enabled = [p for p in plans if p.get("enabled", True)]
    if not enabled:
        return "非公益项目，需承担服务器与 API 运行成本（除特殊说明外，会员天数可叠加）"
    if len(enabled) == 1:
        p = enabled[0]
        return (
            f"非公益项目，需承担服务器与 API 运行成本："
            f"{p['currency']}{p['price']} / {p['validity_label']}（除特殊说明外，会员天数可叠加）"
        )
    parts = [f"{p['name']} {p['currency']}{p['price']} / {p['validity_label']}" for p in enabled]
    return f"非公益项目，需承担服务器与 API 运行成本：{' · '.join(parts)}（除特殊说明外，会员天数可叠加）"


def _normalize_config(raw: Any, *, strict: bool) -> dict[str, Any]:
    if not isinstance(raw, dict):
        return copy.deepcopy(DEFAULT_PRO_PLANS_CONFIG)
    base = copy.deepcopy(DEFAULT_PRO_PLANS_CONFIG)

    raw_version = raw.get("version", base["version"])
    try:
        version = int(raw_version) if not isinstance(raw_version, bool) else 1
    except (TypeError, ValueError):
        version = 1
    if version < 1:
        version = 1

    raw_plans = raw.get("plans")
    if isinstance(raw_plans, list):
        plans: list[dict[str, Any]] = []
        seen_ids: set[str] = set()
        for idx, item in enumerate(raw_plans):
            normalized = _normalize_plan(item, idx=idx, strict=strict)
            if normalized["id"] in seen_ids:
                if strict:
                    raise ValueError(f"套餐 id 重复：{normalized['id']}")
                continue
            seen_ids.add(normalized["id"])
            plans.append(normalized)
    else:
        if strict and "plans" in raw:
            raise ValueError("plans 必须是列表")
        plans = copy.deepcopy(base["plans"])

    plans.sort(key=lambda p: (int(p.get("sort_order", 0)), str(p.get("id", ""))))
    enabled_plans = [p for p in plans if p.get("enabled", True)]
    if strict and not enabled_plans:
        raise ValueError("至少需要保留 1 个启用中的会员套餐")
    if not enabled_plans:
        plans = copy.deepcopy(base["plans"])
        enabled_plans = plans

    if "letter_paragraphs" in raw:
        raw_paras = raw.get("letter_paragraphs")
        if not isinstance(raw_paras, list):
            if strict:
                raise ValueError("letter_paragraphs 必须是字符串列表")
            letter_paragraphs = copy.deepcopy(base["letter_paragraphs"])
        else:
            letter_paragraphs = [
                _clean_text(x, max_len=1000)
                for x in raw_paras
                if _clean_text(x, max_len=1000)
            ]
    else:
        letter_paragraphs = copy.deepcopy(base["letter_paragraphs"])

    benefits = _normalize_benefits(raw["benefits"], strict=strict) if "benefits" in raw else copy.deepcopy(base["benefits"])
    contacts = _normalize_contacts(raw["contacts"], strict=strict) if "contacts" in raw else copy.deepcopy(base["contacts"])

    redeem_notice = _clean_text(raw.get("redeem_notice"), max_len=400) if "redeem_notice" in raw else base["redeem_notice"]
    if "selection_mode" in raw:
        selection_mode = _normalize_selection_mode(raw.get("selection_mode"), strict=strict)
    elif "selectable" in raw:
        selection_mode = _normalize_selection_mode(raw.get("selectable"), strict=strict)
    else:
        selection_mode = base["selection_mode"]
    selection_action = _normalize_selection_action(raw.get("selection_action"), strict=strict)
    selection_action_url = _normalize_action_url(raw.get("selection_action_url"), strict=strict)
    plans_subtitle = _clean_text(raw.get("plans_subtitle"), max_len=120) if "plans_subtitle" in raw else base["plans_subtitle"]
    cta_label = _clean_text(raw.get("cta_label"), max_len=60) if "cta_label" in raw else base["cta_label"]
    updated_at = _clean_text(raw.get("updated_at"), max_len=64) or None

    return {
        "version": version,
        "updated_at": updated_at,
        "headline": _clean_text(raw.get("headline"), max_len=80, default=base["headline"]) or base["headline"],
        "expired_subtitle": _clean_text(raw.get("expired_subtitle"), max_len=120, default=base["expired_subtitle"]),
        "letter_title": _clean_text(raw.get("letter_title"), max_len=120, default=base["letter_title"])
        if "letter_title" in raw
        else base["letter_title"],
        "letter_paragraphs": letter_paragraphs,
        "letter_signature": _clean_text(raw.get("letter_signature"), max_len=120, default=base["letter_signature"])
        if "letter_signature" in raw
        else base["letter_signature"],
        "letter_role": _clean_text(raw.get("letter_role"), max_len=80, default=base["letter_role"])
        if "letter_role" in raw
        else base["letter_role"],
        "redeem_notice": redeem_notice,
        "selection_mode": selection_mode,
        "selection_action": selection_action,
        "selection_action_url": selection_action_url,
        "plans_subtitle": plans_subtitle,
        "cta_label": cta_label,
        "plans": plans,
        "benefits": benefits,
        "contacts": contacts,
    }


def list_pro_plan_presets() -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    for preset_id, cfg in PRO_PLAN_PRESETS.items():
        items.append(
            {
                "id": preset_id,
                "plan_count": len(cfg["plans"]),
                "selection_mode": cfg.get("selection_mode", "display_only"),
                "selection_action": cfg.get("selection_action", "redeem"),
                "plans": [
                    {
                        "id": p["id"],
                        "name": p["name"],
                        "currency": p["currency"],
                        "price": p["price"],
                        "validity_label": p["validity_label"],
                        "billing_cycle": p["billing_cycle"],
                        "recommended": p["recommended"],
                    }
                    for p in cfg["plans"]
                ],
            }
        )
    return items


def _atomic_write_json(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(data, ensure_ascii=False, indent=2) + "\n"
    fd, tmp_name = tempfile.mkstemp(prefix=".pro_plans.", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_name, path)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def pro_plans_file_path() -> Path:
    env_path = os.environ.get("PRO_PLANS_FILE", "").strip()
    return Path(env_path) if env_path else DEFAULT_PRO_PLANS_PATH


class ProPlansStore:
    def __init__(self, path: Optional[Path] = None) -> None:
        self.path = Path(path) if path is not None else pro_plans_file_path()
        self._lock = threading.Lock()

    def _read_locked(self) -> dict[str, Any]:
        env_raw = os.environ.get("PRO_PLANS_JSON", "").strip()
        if env_raw:
            try:
                parsed = json.loads(env_raw)
                if isinstance(parsed, dict):
                    return _normalize_config(parsed, strict=False)
            except ValueError:
                pass
        if not self.path.is_file():
            return copy.deepcopy(DEFAULT_PRO_PLANS_CONFIG)
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return copy.deepcopy(DEFAULT_PRO_PLANS_CONFIG)
        cfg = _normalize_config(data, strict=False)
        if cfg.get("letter_title") == "致每一位并肩前行的备考者":
            cfg["letter_title"] = _NEW_LETTER_TITLE
            cfg["letter_paragraphs"] = copy.deepcopy(_NEW_LETTER_PARAGRAPHS)
            cfg["letter_signature"] = "Evander Y. Zhao & Kevin Lin"
            cfg["letter_role"] = ""
            cfg["version"] = int(cfg.get("version") or 1) + 1
            try:
                _atomic_write_json(self.path, cfg)
            except OSError:
                pass
        return cfg

    def get_raw(self) -> dict[str, Any]:
        with self._lock:
            return self._read_locked()

    def get_public(self) -> dict[str, Any]:
        raw = self.get_raw()
        enabled_plans = [p for p in raw["plans"] if p.get("enabled", True)]
        if not enabled_plans:
            enabled_plans = copy.deepcopy(DEFAULT_PRO_PLANS_CONFIG["plans"])
        notice = raw.get("redeem_notice") or synthesize_redeem_notice(enabled_plans)
        public = copy.deepcopy(raw)
        public["plans"] = enabled_plans
        public["redeem_notice"] = notice
        return public

    def update(self, patch: dict[str, Any], *, now: Optional[dt.datetime] = None) -> dict[str, Any]:
        if not isinstance(patch, dict):
            raise ValueError("配置必须是 JSON 对象")
        now_iso = format_shanghai_iso(now)
        with self._lock:
            current = self._read_locked()
            prev_version = int(current.get("version") or 1)

            preset_id = str(patch.get("preset") or "").strip()
            if preset_id:
                if preset_id not in PRO_PLAN_PRESETS:
                    raise ValueError(
                        f"未知套餐预设：{preset_id}（可选：{', '.join(PRO_PLAN_PRESETS.keys())}）"
                    )
                merged = copy.deepcopy(PRO_PLAN_PRESETS[preset_id])
                for k, v in patch.items():
                    if k in {"upsert_plan", "delete_plan_id", "preset", "selectable"}:
                        continue
                    merged[k] = v
                if "redeem_notice" not in patch and not merged.get("redeem_notice"):
                    merged["redeem_notice"] = synthesize_redeem_notice(merged["plans"])
            else:
                merged = copy.deepcopy(current)
                for k, v in patch.items():
                    if k in {"upsert_plan", "delete_plan_id", "preset", "selectable"}:
                        continue
                    merged[k] = v
                # If plans changed and caller didn't explicitly set redeem_notice, re-synthesize it
                if "plans" in patch and "redeem_notice" not in patch:
                    merged["redeem_notice"] = ""

            if "selectable" in patch and "selection_mode" not in patch:
                merged["selection_mode"] = _normalize_selection_mode(patch["selectable"], strict=True)
            merged.pop("selectable", None)

            if isinstance(patch.get("upsert_plan"), dict):
                normalized_plan = _normalize_plan(
                    patch["upsert_plan"],
                    idx=len(merged["plans"]),
                    strict=True,
                )
                plans_list = [dict(p) for p in merged.get("plans", [])]
                replaced = False
                for i, existing in enumerate(plans_list):
                    if existing.get("id") == normalized_plan["id"]:
                        plans_list[i] = normalized_plan
                        replaced = True
                        break
                if not replaced:
                    plans_list.append(normalized_plan)
                merged["plans"] = plans_list
                if "redeem_notice" not in patch:
                    merged["redeem_notice"] = ""

            delete_id = _clean_text(patch.get("delete_plan_id"), max_len=64)
            if delete_id:
                before = list(merged.get("plans", []))
                after = [p for p in before if p.get("id") != delete_id]
                if len(after) == len(before):
                    raise ValueError(f"未找到要删除的套餐：{delete_id}")
                merged["plans"] = after
                if "redeem_notice" not in patch:
                    merged["redeem_notice"] = ""

            merged["version"] = prev_version + 1
            merged["updated_at"] = now_iso
            normalized = _normalize_config(merged, strict=True)
            if not normalized["redeem_notice"]:
                normalized["redeem_notice"] = synthesize_redeem_notice(normalized["plans"])
            _atomic_write_json(self.path, normalized)
            return normalized

    def upsert_plan(self, plan_data: dict[str, Any], *, now: Optional[dt.datetime] = None) -> dict[str, Any]:
        if not isinstance(plan_data, dict):
            raise ValueError("套餐数据必须是 JSON 对象")
        plan_id = _clean_text(plan_data.get("id"), max_len=64)
        if not plan_id:
            raise ValueError("套餐 id 不能为空")
        with self._lock:
            current = self._read_locked()
            merged_plan: dict[str, Any] = {}
            for existing in current["plans"]:
                if existing["id"] == plan_id:
                    merged_plan.update(existing)
                    break
            merged_plan.update(plan_data)
            merged_plan["id"] = plan_id
            # If duration_days was updated without specifying validity_label, update label automatically
            if "duration_days" in plan_data and "validity_label" not in plan_data and plan_data["duration_days"] not in (None, ""):
                try:
                    d = _normalize_duration_days(plan_data["duration_days"])
                    if d is not None:
                        merged_plan["validity_label"] = f"{d} 天有效期"
                except ValueError:
                    pass
        return self.update({"upsert_plan": merged_plan}, now=now)

    def delete_plan(self, plan_id: str, *, now: Optional[dt.datetime] = None) -> dict[str, Any]:
        clean_id = _clean_text(plan_id, max_len=64)
        if not clean_id:
            raise ValueError("套餐 id 不能为空")
        return self.update({"delete_plan_id": clean_id}, now=now)

    def reset(self, *, now: Optional[dt.datetime] = None) -> dict[str, Any]:
        with self._lock:
            if self.path.is_file():
                self.path.unlink()
        return self.get_public()
