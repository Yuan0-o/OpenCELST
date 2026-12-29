"""Pure-stdlib storage, env overrides, and upsert logic for OpenCELST featured theme."""
from __future__ import annotations

import copy
import json
import os
from pathlib import Path
from typing import Any, Optional

DEFAULT_FEATURED_THEME: dict[str, Any] = {
    "id": "new_year_2027",
    "name": "元旦限定",
    "badge": "2027 元旦",
    "version": 4,
    "active": True,
    "motif": "new_year_fireworks",
    "effects": ["lanterns", "fireworks", "embers"],
    "fireworks": {
        "enabled": True,
        "opacityLight": 0.56,
        "opacityDark": 0.72,
        "burstPeriodSec": 4.4,
        "maxConcurrent": 6,
        "colors": ["#FF453A", "#FFD60A", "#FF9F0A", "#FF375F", "#64D2FF", "#BF5AF2"],
    },
    "light": {
        "accent": "#D92D20",
        "accentDark": "#B42318",
        "accentSoft": "#1FD92D20",
        "accentBorder": "#42D92D20",
        "canvasBg": "#FBF6F3",
        "blob1": "#D92D20",
        "blob2": "#D98A16",
        "blob3": "#E85D75",
        "blob4": "#F0A23A",
    },
    "dark": {
        "accent": "#FF453A",
        "accentDark": "#FF6961",
        "accentSoft": "#2EFF453A",
        "accentBorder": "#59FF453A",
        "canvasBg": "#0A0607",
        "blob1": "#FF453A",
        "blob2": "#E5A00D",
        "blob3": "#B52B49",
        "blob4": "#D97706",
    },
}

FEATURED_THEME_PRESETS: dict[str, dict[str, Any]] = {
    "new_year_2027": DEFAULT_FEATURED_THEME,
    "spring_festival": {
        "id": "spring_festival",
        "name": "春节限定",
        "badge": "新春",
        "version": 1,
        "active": True,
        "motif": "new_year_fireworks",
        "effects": ["lanterns", "fireworks", "embers"],
        "fireworks": {
            "enabled": True,
            "opacityLight": 0.56,
            "opacityDark": 0.74,
            "burstPeriodSec": 4.2,
            "maxConcurrent": 6,
            "colors": ["#FF3B30", "#FFD60A", "#FF9F0A", "#FF6961", "#FFB340"],
        },
        "light": {
            "accent": "#C81E1E",
            "accentDark": "#9B1C1C",
            "accentSoft": "#1FC81E1E",
            "accentBorder": "#42C81E1E",
            "canvasBg": "#FCF5F2",
            "blob1": "#D92D20",
            "blob2": "#E0A106",
            "blob3": "#E11D48",
            "blob4": "#F59E0B",
        },
        "dark": {
            "accent": "#FF453A",
            "accentDark": "#FF6961",
            "accentSoft": "#2EFF453A",
            "accentBorder": "#59FF453A",
            "canvasBg": "#0C0506",
            "blob1": "#FF453A",
            "blob2": "#F59E0B",
            "blob3": "#BE123C",
            "blob4": "#D97706",
        },
    },
    "sakura_spring": {
        "id": "sakura_spring",
        "name": "樱花限定",
        "badge": "春日",
        "version": 1,
        "active": True,
        "motif": "sakura_spring",
        "effects": ["petals"],
        "particles": {
            "colors": ["#FF8FB1", "#FFB3C6", "#F472B6", "#FDE2E4"],
            "opacityLight": 0.68,
            "opacityDark": 0.76,
            "speed": 0.95,
        },
        "light": {
            "accent": "#DB2777",
            "accentDark": "#BE185D",
            "accentSoft": "#1FDB2777",
            "accentBorder": "#42DB2777",
            "canvasBg": "#FDF5F8",
            "blob1": "#F472B6",
            "blob2": "#FDA4AF",
            "blob3": "#FBCFE8",
            "blob4": "#FDBA74",
        },
        "dark": {
            "accent": "#FF6B9D",
            "accentDark": "#FF8FB1",
            "accentSoft": "#2EFF6B9D",
            "accentBorder": "#59FF6B9D",
            "canvasBg": "#0D070A",
            "blob1": "#EC4899",
            "blob2": "#FB7185",
            "blob3": "#A855F7",
            "blob4": "#F59E0B",
        },
    },
    "summer_ocean": {
        "id": "summer_ocean",
        "name": "盛夏海风",
        "badge": "盛夏",
        "version": 1,
        "active": True,
        "motif": "summer_ocean",
        "effects": ["bubbles"],
        "particles": {
            "colors": ["#38BDF8", "#2DD4BF", "#60A5FA", "#A5F3FC"],
            "opacityLight": 0.62,
            "opacityDark": 0.75,
            "speed": 0.9,
        },
        "light": {
            "accent": "#0284C7",
            "accentDark": "#0369A1",
            "accentSoft": "#1F0284C7",
            "accentBorder": "#420284C7",
            "canvasBg": "#F1F9FD",
            "blob1": "#0EA5E9",
            "blob2": "#14B8A6",
            "blob3": "#38BDF8",
            "blob4": "#22D3EE",
        },
        "dark": {
            "accent": "#38BDF8",
            "accentDark": "#7DD3FC",
            "accentSoft": "#2E38BDF8",
            "accentBorder": "#5938BDF8",
            "canvasBg": "#040A10",
            "blob1": "#0284C7",
            "blob2": "#0D9488",
            "blob3": "#2563EB",
            "blob4": "#06B6D4",
        },
    },
    "mid_autumn": {
        "id": "mid_autumn",
        "name": "中秋限定",
        "badge": "中秋",
        "version": 1,
        "active": True,
        "motif": "mid_autumn",
        "effects": ["stars", "lanterns"],
        "particles": {
            "colors": ["#FFD60A", "#FDE68A", "#93C5FD", "#E0E7FF"],
            "opacityLight": 0.62,
            "opacityDark": 0.82,
            "speed": 0.85,
        },
        "light": {
            "accent": "#B45309",
            "accentDark": "#92400E",
            "accentSoft": "#1FB45309",
            "accentBorder": "#42B45309",
            "canvasBg": "#F8F6F1",
            "blob1": "#D97706",
            "blob2": "#4F46E5",
            "blob3": "#F59E0B",
            "blob4": "#6366F1",
        },
        "dark": {
            "accent": "#FBBF24",
            "accentDark": "#FCD34D",
            "accentSoft": "#2EFBBF24",
            "accentBorder": "#59FBBF24",
            "canvasBg": "#060812",
            "blob1": "#D97706",
            "blob2": "#4338CA",
            "blob3": "#B45309",
            "blob4": "#312E81",
        },
    },
    "winter_snow": {
        "id": "winter_snow",
        "name": "冬日初雪",
        "badge": "初雪",
        "version": 1,
        "active": True,
        "motif": "winter_snow",
        "effects": ["snow"],
        "particles": {
            "colors": ["#FFFFFF", "#DBEAFE", "#BAE6FD"],
            "opacityLight": 0.68,
            "opacityDark": 0.80,
            "speed": 0.9,
        },
        "light": {
            "accent": "#2563EB",
            "accentDark": "#1D4ED8",
            "accentSoft": "#1F2563EB",
            "accentBorder": "#422563EB",
            "canvasBg": "#F4F7FC",
            "blob1": "#60A5FA",
            "blob2": "#818CF8",
            "blob3": "#93C5FD",
            "blob4": "#CBD5E1",
        },
        "dark": {
            "accent": "#64D2FF",
            "accentDark": "#9CE2FF",
            "accentSoft": "#2E64D2FF",
            "accentBorder": "#5964D2FF",
            "canvasBg": "#060911",
            "blob1": "#3B82F6",
            "blob2": "#6366F1",
            "blob3": "#0EA5E9",
            "blob4": "#64748B",
        },
    },
    "aurora_night": {
        "id": "aurora_night",
        "name": "极光之夜",
        "badge": "极光",
        "version": 1,
        "active": True,
        "motif": "aurora_night",
        "effects": ["aurora", "stars"],
        "particles": {
            "colors": ["#34D399", "#22D3EE", "#818CF8", "#A78BFA"],
            "opacityLight": 0.60,
            "opacityDark": 0.85,
            "speed": 0.9,
        },
        "light": {
            "accent": "#059669",
            "accentDark": "#047857",
            "accentSoft": "#1F059669",
            "accentBorder": "#42059669",
            "canvasBg": "#F2FBF8",
            "blob1": "#10B981",
            "blob2": "#06B6D4",
            "blob3": "#6366F1",
            "blob4": "#8B5CF6",
        },
        "dark": {
            "accent": "#34D399",
            "accentDark": "#6EE7B7",
            "accentSoft": "#2E34D399",
            "accentBorder": "#5934D399",
            "canvasBg": "#040A0B",
            "blob1": "#10B981",
            "blob2": "#06B6D4",
            "blob3": "#6366F1",
            "blob4": "#7C3AED",
        },
    },
    "gaokao_gold": {
        "id": "gaokao_gold",
        "name": "金榜题名",
        "badge": "高考加油",
        "version": 1,
        "active": True,
        "motif": "gaokao_gold",
        "effects": ["confetti", "embers"],
        "particles": {
            "colors": ["#F59E0B", "#EF4444", "#FBBF24", "#FB7185", "#38BDF8"],
            "opacityLight": 0.66,
            "opacityDark": 0.82,
            "speed": 1.0,
        },
        "light": {
            "accent": "#D97706",
            "accentDark": "#B45309",
            "accentSoft": "#1FD97706",
            "accentBorder": "#42D97706",
            "canvasBg": "#FDF9F1",
            "blob1": "#F59E0B",
            "blob2": "#EF4444",
            "blob3": "#FBBF24",
            "blob4": "#FB923C",
        },
        "dark": {
            "accent": "#FFD60A",
            "accentDark": "#FFE566",
            "accentSoft": "#2EFFD60A",
            "accentBorder": "#59FFD60A",
            "canvasBg": "#0B0804",
            "blob1": "#F59E0B",
            "blob2": "#EF4444",
            "blob3": "#D97706",
            "blob4": "#F97316",
        },
    },
}


def list_featured_theme_presets() -> list[dict[str, Any]]:
    return [
        {
            "id": preset["id"],
            "name": preset["name"],
            "badge": preset["badge"],
            "motif": preset.get("motif", "none"),
            "effects": list(preset.get("effects", [])),
        }
        for preset in FEATURED_THEME_PRESETS.values()
    ]


def get_featured_theme_preset(preset_id: str) -> Optional[dict[str, Any]]:
    key = str(preset_id or "").strip()
    preset = FEATURED_THEME_PRESETS.get(key)
    return copy.deepcopy(preset) if preset is not None else None


def _sanitize_https_url(raw: Any) -> Optional[str]:
    if not isinstance(raw, str):
        return None
    s = raw.strip()
    if not s or not s.lower().startswith("https://"):
        return None
    rest = s[8:]
    if not rest or rest.startswith("/"):
        return None
    return s


def _sanitize_background(bg: Any) -> Optional[dict[str, Any]]:
    if not isinstance(bg, dict):
        return None
    out: dict[str, Any] = {}
    light_url = _sanitize_https_url(bg.get("imageLightUrl", bg.get("image_light_url")))
    dark_url = _sanitize_https_url(bg.get("imageDarkUrl", bg.get("image_dark_url")))
    if light_url:
        out["imageLightUrl"] = light_url
    if dark_url:
        out["imageDarkUrl"] = dark_url
    if not light_url and not dark_url:
        return None
    for key, default in (("opacityLight", 0.42), ("opacityDark", 0.38)):
        try:
            val = float(bg.get(key, default))
        except (TypeError, ValueError):
            val = default
        out[key] = max(0.05, min(1.0, val))
    return out


def featured_theme_file_path() -> Path:
    return Path(
        os.environ.get(
            "FEATURED_THEME_FILE",
            str(Path(__file__).resolve().parent / "data" / "featured_theme.json"),
        )
    )


def save_featured_theme_file(payload: dict[str, Any]) -> Path:
    target = featured_theme_file_path()
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, target)
    return target


def clear_featured_theme_file() -> tuple[bool, Path]:
    path = featured_theme_file_path()
    if path.is_file():
        path.unlink()
        return True, path
    return False, path


def apply_env_overrides(theme: dict[str, Any]) -> dict[str, Any]:
    env_name = os.environ.get("FEATURED_THEME_NAME", "").strip()
    if env_name:
        theme["name"] = env_name
    env_label = os.environ.get("FEATURED_THEME_LABEL", "").strip()
    if env_label:
        theme["label"] = env_label
    return theme


def load_featured_theme() -> Optional[dict[str, Any]]:
    raw_env = os.environ.get("FEATURED_THEME_JSON", "").strip()
    if raw_env:
        try:
            obj = json.loads(raw_env)
            if isinstance(obj, dict):
                if not obj.get("active", True):
                    return None
                return apply_env_overrides(copy.deepcopy(obj))
            return None
        except ValueError:
            pass
    theme_file = featured_theme_file_path()
    if theme_file.is_file():
        try:
            obj = json.loads(theme_file.read_text(encoding="utf-8"))
            if isinstance(obj, dict):
                if not obj.get("active", True):
                    return None
                return apply_env_overrides(copy.deepcopy(obj))
            return None
        except (OSError, ValueError):
            pass
    return apply_env_overrides(copy.deepcopy(DEFAULT_FEATURED_THEME))


def upsert_featured_theme(body: dict[str, Any]) -> Optional[dict[str, Any]]:
    if body.get("active") is False:
        disabled_payload = {
            "id": str(body.get("id") or "disabled").strip() or "disabled",
            "active": False,
        }
        save_featured_theme_file(disabled_payload)
        return load_featured_theme()

    current = load_featured_theme()
    prev_version = 1
    if isinstance(current, dict):
        try:
            prev_version = int(current.get("version") or 1)
        except (TypeError, ValueError):
            prev_version = 1
    else:
        try:
            prev_version = int(DEFAULT_FEATURED_THEME.get("version") or 1)
        except (TypeError, ValueError):
            prev_version = 1

    preset_id = str(body.get("preset") or "").strip()
    is_full_replace = isinstance(body.get("light"), dict) and isinstance(body.get("dark"), dict)
    if preset_id:
        preset = get_featured_theme_preset(preset_id)
        if preset is None:
            raise ValueError(f"未知主题预设：{preset_id}")
        merged = preset
        merged["version"] = prev_version
        merged.pop("label", None)
    elif is_full_replace:
        merged = copy.deepcopy(DEFAULT_FEATURED_THEME)
        merged["version"] = prev_version
    else:
        merged = (
            copy.deepcopy(current)
            if isinstance(current, dict)
            else copy.deepcopy(DEFAULT_FEATURED_THEME)
        )

    nested_keys = ("light", "dark", "fireworks", "particles", "background")
    for k, v in body.items():
        if k == "preset":
            continue
        if k in nested_keys:
            if v is None:
                merged.pop(k, None)
            elif isinstance(v, dict):
                existing = merged.get(k)
                if isinstance(existing, dict):
                    sub = copy.deepcopy(existing)
                    sub.update(v)
                    merged[k] = sub
                else:
                    merged[k] = copy.deepcopy(v)
            continue
        merged[k] = v

    if "background" in merged:
        sanitized_bg = _sanitize_background(merged.get("background"))
        if sanitized_bg is not None:
            merged["background"] = sanitized_bg
        else:
            merged.pop("background", None)

    merged["active"] = bool(body.get("active", True))

    for key in ("name", "label", "badge", "id", "motif"):
        if key in body and body[key] is not None:
            merged[key] = str(body[key]).strip()

    if "label" in body:
        if body["label"] is None or not str(body["label"]).strip():
            merged.pop("label", None)
    elif "name" in body or preset_id:
        merged.pop("label", None)

    if "version" not in body:
        merged["version"] = prev_version + 1

    save_featured_theme_file(merged)
    return load_featured_theme()
