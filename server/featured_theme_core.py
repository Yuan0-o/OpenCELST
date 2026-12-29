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

    is_full_replace = isinstance(body.get("light"), dict) and isinstance(body.get("dark"), dict)
    if is_full_replace:
        merged = copy.deepcopy(DEFAULT_FEATURED_THEME)
    else:
        current = load_featured_theme()
        merged = (
            copy.deepcopy(current)
            if isinstance(current, dict)
            else copy.deepcopy(DEFAULT_FEATURED_THEME)
        )
    merged.update(body)
    merged["active"] = bool(body.get("active", True))

    for key in ("name", "label", "badge", "id"):
        if key in body and body[key] is not None:
            merged[key] = str(body[key]).strip()

    if "label" in body:
        if body["label"] is None or not str(body["label"]).strip():
            merged.pop("label", None)
    elif "name" in body:
        merged.pop("label", None)

    if "version" not in body:
        try:
            merged["version"] = int(merged.get("version") or 1) + 1
        except (TypeError, ValueError):
            merged["version"] = 2

    save_featured_theme_file(merged)
    return load_featured_theme()
