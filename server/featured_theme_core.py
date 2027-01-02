"""Pure-stdlib storage, env overrides, and upsert logic for OpenCELST featured theme."""
from __future__ import annotations

import copy
import json
import math
import os
from pathlib import Path
from typing import Any, Optional

BUILTIN_PARTICLE_SHAPES: tuple[str, ...] = (
    "zongzi",
    "heart",
    "leaf",
    "raindrop",
    "snowflake",
    "petal",
    "star",
    "lantern",
    "sparkle",
    "confetti",
    "mooncake",
    "clover",
    "pumpkin",
    "bat",
    "egg",
    "maple",
    "bamboo",
    "bubble",
    "custom",
)

CUSTOM_DRAW_SCHEMA: dict[str, Any] = {
    "builtinShapes": list(BUILTIN_PARTICLE_SHAPES),
    "colorTokens": ["$particle", "#RRGGBB", "#AARRGGBB", "none"],
    "commandTypes": {
        "path": {"d": "SVG path string (M/m/L/l/H/h/V/v/C/c/S/s/Q/q/T/t/A/a/Z/z, max 4096 chars)"},
        "polygon": {"points": "[[x,y], ...] (max 256 points)"},
        "polyline": {"points": "[[x,y], ...] (max 256 points)"},
        "circle": {"cx": 0, "cy": 0, "r": 0.5},
        "oval": {"cx": 0, "cy": 0, "rx": 0.6, "ry": 0.4},
        "rect": {"x": -0.5, "y": -0.5, "w": 1.0, "h": 1.0},
        "rrect": {"x": -0.5, "y": -0.5, "w": 1.0, "h": 1.0, "rx": 0.2, "ry": 0.2},
        "line": {"x1": -0.5, "y1": 0, "x2": 0.5, "y2": 0},
        "arc": {"cx": 0, "cy": 0, "rx": 0.5, "ry": 0.5, "startDeg": 0, "sweepDeg": 180, "useCenter": False},
        "text": {"text": "福 (max 16 chars)", "x": 0, "y": 0, "fontSize": 1.0, "fontWeight": "bold"},
    },
    "commonCommandFields": [
        "fill",
        "stroke",
        "strokeWidth",
        "strokeCap",
        "strokeJoin",
        "opacity",
        "rotateDeg",
        "gradient",
    ],
    "particleSpec": {
        "shape": "builtin shape name or 'custom'",
        "customDraw": {"viewBox": [0, 0, 24, 24], "commands": []},
        "colors": ["#10B981", "#34D399"],
        "minSize": 6.0,
        "maxSize": 18.0,
        "speed": 1.0,
        "swayAmp": 18.0,
        "swayFreq": 1.2,
        "rotationSpeed": 0.8,
        "density": 1.0,
        "direction": "down|up|left|right|float",
        "wind": 0.0,
        "scalePulse": 0.0,
        "opacityLight": 0.72,
        "opacityDark": 0.82,
    },
    "particleLayers": {"maxLayers": 6, "itemSchema": "particleSpec"},
    "customCanvas": {
        "maxItems": 48,
        "itemFields": [
            "x",
            "y",
            "size",
            "sizeMode",
            "anchor",
            "brightness",
            "opacityLight",
            "opacityDark",
            "swayAmp",
            "swayFreq",
            "bobAmp",
            "bobFreq",
            "rotateSpeed",
            "pulseAmp",
            "pulseFreq",
            "baseColor",
            "draw",
        ],
    },
}

_NEUTRAL_CUSTOM_THEME_BASE: dict[str, Any] = {
    "id": "custom_theme",
    "name": "限定",
    "badge": "限定",
    "version": 1,
    "active": True,
    "motif": "none",
    "effects": [],
    "light": {
        "accent": "#007AFF",
        "accentDark": "#0062CC",
        "accentSoft": "#1F007AFF",
        "accentBorder": "#42007AFF",
        "canvasBg": "#F2F2F7",
        "blob1": "#007AFF",
        "blob2": "#5856D6",
        "blob3": "#30B0C7",
        "blob4": "#64D2FF",
    },
    "dark": {
        "accent": "#0A84FF",
        "accentDark": "#409CFF",
        "accentSoft": "#2E0A84FF",
        "accentBorder": "#590A84FF",
        "canvasBg": "#000000",
        "blob1": "#0A84FF",
        "blob2": "#5E5CE6",
        "blob3": "#40CBE0",
        "blob4": "#64D2FF",
    },
}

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


def _festival_preset(
    pid: str,
    name: str,
    badge: str,
    accent_l: str,
    accent_d: str,
    blob1: str,
    blob2: str,
    shape: str,
    colors: list[str],
    *,
    speed: float = 1.0,
    min_size: float = 6.0,
    max_size: float = 14.0,
    sway_amp: float = 18.0,
    sway_freq: float = 1.2,
    rotation_speed: float = 0.8,
    density: float = 1.0,
    effects: Optional[list[str]] = None,
    fireworks: Optional[dict[str, Any]] = None,
) -> dict[str, Any]:
    fx = list(effects) if effects is not None else ["particles"]
    entry: dict[str, Any] = {
        "id": pid,
        "name": name,
        "badge": badge,
        "version": 1,
        "active": True,
        "motif": pid,
        "effects": fx,
        "particles": {
            "shape": shape,
            "colors": colors,
            "opacityLight": 0.66,
            "opacityDark": 0.80,
            "speed": speed,
            "minSize": min_size,
            "maxSize": max_size,
            "swayAmp": sway_amp,
            "swayFreq": sway_freq,
            "rotationSpeed": rotation_speed,
            "density": density,
        },
        "particleSpec": {
            "shape": shape,
            "colors": colors,
            "minSize": min_size,
            "maxSize": max_size,
            "speed": speed,
            "swayAmp": sway_amp,
            "swayFreq": sway_freq,
            "rotationSpeed": rotation_speed,
            "density": density,
        },
        "light": {
            "accent": accent_l,
            "accentDark": accent_l,
            "accentSoft": f"#1F{accent_l.lstrip('#')}",
            "accentBorder": f"#42{accent_l.lstrip('#')}",
            "canvasBg": "#FBF8F6",
            "blob1": blob1,
            "blob2": blob2,
            "blob3": colors[0],
            "blob4": colors[-1],
        },
        "dark": {
            "accent": accent_d,
            "accentDark": accent_d,
            "accentSoft": f"#2E{accent_d.lstrip('#')}",
            "accentBorder": f"#59{accent_d.lstrip('#')}",
            "canvasBg": "#09080B",
            "blob1": blob1,
            "blob2": blob2,
            "blob3": colors[0],
            "blob4": colors[-1],
        },
    }
    if fireworks is not None:
        entry["fireworks"] = fireworks
    return entry


FEATURED_THEME_PRESETS.update(
    {
        "lantern_festival": _festival_preset(
            "lantern_festival", "元宵灯会", "元宵", "#D92D20", "#FF6B57",
            "#EF4444", "#F59E0B", "lantern",
            ["#EF4444", "#F97316", "#FBBF24", "#FDE047"],
            speed=0.75, min_size=10, max_size=18, sway_amp=14, density=0.85,
            effects=["lanterns", "fireworks", "particles"],
        ),
        "valentines_day": _festival_preset(
            "valentines_day", "情人节限定", "情人节", "#E11D48", "#FB7185",
            "#F43F5E", "#EC4899", "heart",
            ["#F43F5E", "#FB7185", "#EC4899", "#FDA4AF"],
            speed=0.85, min_size=8, max_size=16, sway_amp=22, rotation_speed=0.5,
        ),
        "qingming_rain": _festival_preset(
            "qingming_rain", "清明细雨", "清明", "#0F766E", "#2DD4BF",
            "#14B8A6", "#64748B", "raindrop",
            ["#38BDF8", "#93C5FD", "#94A3B8", "#BAE6FD"],
            speed=2.1, min_size=5, max_size=11, sway_amp=4, rotation_speed=0.0, density=1.3,
        ),
        "easter_spring": _festival_preset(
            "easter_spring", "复活节彩蛋", "复活节", "#7C3AED", "#A78BFA",
            "#A78BFA", "#34D399", "egg",
            ["#F472B6", "#60A5FA", "#FBBF24", "#34D399"],
            speed=0.8, min_size=8, max_size=15, sway_amp=16,
        ),
        "april_fools": _festival_preset(
            "april_fools", "愚人节派对", "愚人节", "#9333EA", "#C084FC",
            "#A855F7", "#F59E0B", "confetti",
            ["#F43F5E", "#FBBF24", "#34D399", "#38BDF8", "#A78BFA"],
            speed=1.15, min_size=6, max_size=12, sway_amp=26, rotation_speed=1.8, density=1.2,
        ),
        "labor_day": _festival_preset(
            "labor_day", "五一芳华", "劳动节", "#0284C7", "#38BDF8",
            "#0EA5E9", "#10B981", "sparkle",
            ["#38BDF8", "#34D399", "#FDE047", "#A7F3D0"],
            speed=0.85, min_size=7, max_size=14, sway_amp=14,
        ),
        "mothers_day": _festival_preset(
            "mothers_day", "母亲节康乃馨", "母亲节", "#DB2777", "#F472B6",
            "#EC4899", "#FDBA74", "petal",
            ["#F472B6", "#FDA4AF", "#FBCFE8", "#FB7185"],
            speed=0.8, min_size=8, max_size=16, sway_amp=24,
        ),
        "childrens_day": _festival_preset(
            "childrens_day", "儿童节童趣", "六一", "#F59E0B", "#FBBF24",
            "#38BDF8", "#FB7185", "star",
            ["#FBBF24", "#38BDF8", "#FB7185", "#4ADE80", "#C084FC"],
            speed=0.95, min_size=8, max_size=15, sway_amp=20, rotation_speed=1.1,
        ),
        "dragon_boat": _festival_preset(
            "dragon_boat", "端午安康", "端午", "#047857", "#34D399",
            "#059669", "#14B8A6", "zongzi",
            ["#15803D", "#16A34A", "#059669", "#10B981"],
            speed=0.85, min_size=14.0, max_size=24.0, sway_amp=22.0,
            rotation_speed=0.6, density=0.95,
        ),
        "fathers_day": _festival_preset(
            "fathers_day", "父亲节晴空", "父亲节", "#1D4ED8", "#60A5FA",
            "#2563EB", "#475569", "clover",
            ["#60A5FA", "#38BDF8", "#94A3B8", "#34D399"],
            speed=0.85, min_size=8, max_size=14, sway_amp=16,
        ),
        "qixi_festival": _festival_preset(
            "qixi_festival", "七夕鹊桥", "七夕", "#BE185D", "#F472B6",
            "#8B5CF6", "#EC4899", "heart",
            ["#F472B6", "#C084FC", "#FDE047", "#FDA4AF"],
            speed=0.75, min_size=8, max_size=15, sway_amp=24,
            effects=["stars", "particles"],
        ),
        "double_ninth": _festival_preset(
            "double_ninth", "重阳秋意", "重阳", "#B45309", "#F59E0B",
            "#D97706", "#DC2626", "maple",
            ["#EA580C", "#F59E0B", "#DC2626", "#FBBF24"],
            speed=0.95, min_size=9, max_size=17, sway_amp=28, rotation_speed=1.2,
        ),
        "national_day": _festival_preset(
            "national_day", "国庆盛典", "国庆", "#B91C1C", "#FF453A",
            "#DC2626", "#F59E0B", "star",
            ["#FFD60A", "#FF453A", "#FBBF24", "#FF9F0A"],
            speed=0.9, min_size=8, max_size=16, sway_amp=14,
            effects=["fireworks", "lanterns", "particles"],
            fireworks={
                "enabled": True, "opacityLight": 0.54, "opacityDark": 0.72,
                "burstPeriodSec": 4.2, "maxConcurrent": 6,
                "colors": ["#FF3B30", "#FFD60A", "#FF9F0A", "#FF6961"],
            },
        ),
        "halloween_night": _festival_preset(
            "halloween_night", "万圣夜幕", "万圣节", "#C2410C", "#FB923C",
            "#7C3AED", "#EA580C", "pumpkin",
            ["#F97316", "#A855F7", "#FACC15", "#6B21A8"],
            speed=0.85, min_size=10, max_size=18, sway_amp=18, rotation_speed=0.7,
        ),
        "halloween_bats": _festival_preset(
            "halloween_bats", "暗夜蝙蝠", "万圣夜", "#6D28D9", "#A78BFA",
            "#4C1D95", "#EA580C", "bat",
            ["#1E1B4B", "#7C3AED", "#F97316", "#C084FC"],
            speed=1.0, min_size=10, max_size=18, sway_amp=26, rotation_speed=0.4,
        ),
        "thanksgiving_maple": _festival_preset(
            "thanksgiving_maple", "感恩秋枫", "感恩节", "#9A3412", "#F59E0B",
            "#C2410C", "#D97706", "maple",
            ["#DC2626", "#EA580C", "#D97706", "#FBBF24"],
            speed=0.9, min_size=9, max_size=18, sway_amp=30, rotation_speed=1.1,
        ),
        "christmas_eve": _festival_preset(
            "christmas_eve", "圣诞飘雪", "圣诞节", "#15803D", "#4ADE80",
            "#DC2626", "#16A34A", "snowflake",
            ["#FFFFFF", "#E0F2FE", "#FECACA", "#FDE047"],
            speed=0.9, min_size=7, max_size=15, sway_amp=20, rotation_speed=0.9, density=1.25,
        ),
        "autumn_leaves": _festival_preset(
            "autumn_leaves", "秋日落叶", "秋日", "#B45309", "#F59E0B",
            "#EA580C", "#CA8A04", "leaf",
            ["#D97706", "#EA580C", "#F59E0B", "#B45309"],
            speed=0.95, min_size=8, max_size=16, sway_amp=26, rotation_speed=1.0,
        ),
        "classic_rain": _festival_preset(
            "classic_rain", "雨夜静谧", "雨夜", "#0369A1", "#38BDF8",
            "#0284C7", "#334155", "raindrop",
            ["#7DD3FC", "#BAE6FD", "#38BDF8", "#94A3B8"],
            speed=2.4, min_size=4, max_size=10, sway_amp=3, rotation_speed=0.0, density=1.5,
        ),
        "classic_stars": _festival_preset(
            "classic_stars", "星河漫游", "星河", "#4338CA", "#818CF8",
            "#4F46E5", "#0EA5E9", "sparkle",
            ["#FFFFFF", "#FDE68A", "#93C5FD", "#C4B5FD"],
            speed=0.55, min_size=5, max_size=12, sway_amp=10, rotation_speed=0.6,
        ),
    }
)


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


_ALLOWED_DRAW_COMMANDS: frozenset[str] = frozenset(
    {"path", "polygon", "polyline", "circle", "oval", "rect", "rrect", "line", "arc", "text"}
)
_ALLOWED_DIRECTIONS: frozenset[str] = frozenset({"down", "up", "left", "right", "float"})
_ALLOWED_BRIGHTNESS: frozenset[str] = frozenset({"all", "light", "dark"})
_MAX_DRAW_COMMANDS = 48
_MAX_PATH_LEN = 4096
_MAX_POINTS = 256
_MAX_TEXT_LEN = 16
_MAX_PARTICLE_LAYERS = 6
_MAX_CUSTOM_CANVAS_ITEMS = 48


def _is_finite_num(val: Any) -> bool:
    return isinstance(val, (int, float)) and not isinstance(val, bool) and math.isfinite(float(val))


def _clamp_float(val: Any, default: float, lo: float, hi: float) -> float:
    if not _is_finite_num(val):
        return default
    return max(lo, min(hi, float(val)))


def _sanitize_points(raw: Any) -> list[list[float]]:
    if not isinstance(raw, list):
        return []
    out: list[list[float]] = []
    for pt in raw[:_MAX_POINTS]:
        if isinstance(pt, (list, tuple)) and len(pt) >= 2 and _is_finite_num(pt[0]) and _is_finite_num(pt[1]):
            out.append([float(pt[0]), float(pt[1])])
        elif isinstance(pt, dict) and _is_finite_num(pt.get("x")) and _is_finite_num(pt.get("y")):
            out.append([float(pt["x"]), float(pt["y"])])
    return out


def _sanitize_draw_commands(raw_cmds: Any, *, max_cmds: int = _MAX_DRAW_COMMANDS) -> list[dict[str, Any]]:
    if not isinstance(raw_cmds, list):
        return []
    out: list[dict[str, Any]] = []
    for raw in raw_cmds:
        if len(out) >= max_cmds:
            break
        if not isinstance(raw, dict):
            continue
        cmd_type = str(raw.get("type") or "").strip().lower()
        if cmd_type not in _ALLOWED_DRAW_COMMANDS:
            continue
        cmd: dict[str, Any] = {"type": cmd_type}
        if cmd_type == "path":
            d = str(raw.get("d") or "").strip()
            if not d:
                continue
            if len(d) > _MAX_PATH_LEN:
                d = d[:_MAX_PATH_LEN]
            cmd["d"] = d
        elif cmd_type in ("polygon", "polyline"):
            pts = _sanitize_points(raw.get("points"))
            if len(pts) < 2:
                continue
            cmd["points"] = pts
        elif cmd_type == "circle":
            cmd["cx"] = _clamp_float(raw.get("cx"), 0.0, -10000.0, 10000.0)
            cmd["cy"] = _clamp_float(raw.get("cy"), 0.0, -10000.0, 10000.0)
            cmd["r"] = _clamp_float(raw.get("r"), 0.5, 0.0001, 10000.0)
        elif cmd_type == "oval":
            cmd["cx"] = _clamp_float(raw.get("cx"), 0.0, -10000.0, 10000.0)
            cmd["cy"] = _clamp_float(raw.get("cy"), 0.0, -10000.0, 10000.0)
            cmd["rx"] = _clamp_float(raw.get("rx"), 0.5, 0.0001, 10000.0)
            cmd["ry"] = _clamp_float(raw.get("ry"), 0.5, 0.0001, 10000.0)
        elif cmd_type in ("rect", "rrect"):
            cmd["x"] = _clamp_float(raw.get("x"), -0.5, -10000.0, 10000.0)
            cmd["y"] = _clamp_float(raw.get("y"), -0.5, -10000.0, 10000.0)
            cmd["w"] = _clamp_float(raw.get("w"), 1.0, 0.0001, 10000.0)
            cmd["h"] = _clamp_float(raw.get("h"), 1.0, 0.0001, 10000.0)
            if cmd_type == "rrect":
                cmd["rx"] = _clamp_float(raw.get("rx"), 0.1, 0.0, 10000.0)
                cmd["ry"] = _clamp_float(raw.get("ry"), cmd["rx"], 0.0, 10000.0)
        elif cmd_type == "line":
            cmd["x1"] = _clamp_float(raw.get("x1"), -0.5, -10000.0, 10000.0)
            cmd["y1"] = _clamp_float(raw.get("y1"), 0.0, -10000.0, 10000.0)
            cmd["x2"] = _clamp_float(raw.get("x2"), 0.5, -10000.0, 10000.0)
            cmd["y2"] = _clamp_float(raw.get("y2"), 0.0, -10000.0, 10000.0)
        elif cmd_type == "arc":
            cmd["cx"] = _clamp_float(raw.get("cx"), 0.0, -10000.0, 10000.0)
            cmd["cy"] = _clamp_float(raw.get("cy"), 0.0, -10000.0, 10000.0)
            cmd["rx"] = _clamp_float(raw.get("rx"), 0.5, 0.0001, 10000.0)
            cmd["ry"] = _clamp_float(raw.get("ry"), 0.5, 0.0001, 10000.0)
            cmd["startDeg"] = _clamp_float(raw.get("startDeg"), 0.0, -3600.0, 3600.0)
            cmd["sweepDeg"] = _clamp_float(raw.get("sweepDeg"), 180.0, -360.0, 360.0)
            cmd["useCenter"] = bool(raw.get("useCenter", False))
        elif cmd_type == "text":
            txt = str(raw.get("text") or "")[:_MAX_TEXT_LEN]
            if not txt:
                continue
            cmd["text"] = txt
            cmd["x"] = _clamp_float(raw.get("x"), 0.0, -10000.0, 10000.0)
            cmd["y"] = _clamp_float(raw.get("y"), 0.0, -10000.0, 10000.0)
            cmd["fontSize"] = _clamp_float(raw.get("fontSize"), 1.0, 0.05, 5000.0)
            fw = str(raw.get("fontWeight") or "").strip().lower()
            if fw:
                cmd["fontWeight"] = fw

        for style_key in ("fill", "stroke", "strokeCap", "strokeJoin"):
            if style_key in raw and raw[style_key] is not None:
                cmd[style_key] = str(raw[style_key]).strip()[:32]
        if "strokeWidth" in raw and _is_finite_num(raw["strokeWidth"]):
            cmd["strokeWidth"] = _clamp_float(raw["strokeWidth"], 0.1, 0.0, 500.0)
        if "opacity" in raw and _is_finite_num(raw["opacity"]):
            cmd["opacity"] = _clamp_float(raw["opacity"], 1.0, 0.0, 1.0)
        if "rotateDeg" in raw and _is_finite_num(raw["rotateDeg"]):
            cmd["rotateDeg"] = _clamp_float(raw["rotateDeg"], 0.0, -3600.0, 3600.0)
        if isinstance(raw.get("gradient"), dict):
            g = raw["gradient"]
            g_colors = [str(c).strip()[:32] for c in (g.get("colors") or []) if isinstance(c, str) and str(c).strip()][:8]
            if len(g_colors) >= 2:
                g_out: dict[str, Any] = {
                    "type": "radial" if str(g.get("type") or "").strip().lower() == "radial" else "linear",
                    "colors": g_colors,
                }
                if isinstance(g.get("stops"), list) and len(g["stops"]) == len(g_colors):
                    stops = [_clamp_float(s, 0.0, 0.0, 1.0) for s in g["stops"]]
                    g_out["stops"] = stops
                for pk in ("from", "to", "center"):
                    pts = _sanitize_points([g[pk]]) if pk in g else []
                    if pts:
                        g_out[pk] = pts[0]
                if "radius" in g and _is_finite_num(g["radius"]):
                    g_out["radius"] = _clamp_float(g["radius"], 0.5, 0.01, 100.0)
                cmd["gradient"] = g_out
        out.append(cmd)
    return out


def _sanitize_view_box(raw: Any) -> Optional[list[float]]:
    if isinstance(raw, (list, tuple)) and len(raw) == 4 and all(_is_finite_num(x) for x in raw):
        x, y, w, h = (float(raw[0]), float(raw[1]), float(raw[2]), float(raw[3]))
        if w > 0 and h > 0:
            return [x, y, w, h]
    elif isinstance(raw, str):
        parts = [p for p in raw.replace(",", " ").split() if p]
        if len(parts) == 4:
            try:
                x, y, w, h = (float(p) for p in parts)
                if all(math.isfinite(v) for v in (x, y, w, h)) and w > 0 and h > 0:
                    return [x, y, w, h]
            except ValueError:
                pass
    return None


def _sanitize_custom_draw(raw: Any) -> Optional[dict[str, Any]]:
    if not isinstance(raw, dict):
        return None
    raw_cmds = raw.get("commands")
    if raw_cmds is None and isinstance(raw.get("svgPath"), str):
        raw_cmds = [{"type": "path", "d": raw["svgPath"], "fill": "$particle"}]
    elif raw_cmds is None and isinstance(raw.get("d"), str):
        raw_cmds = [{"type": "path", "d": raw["d"], "fill": "$particle"}]
    cmds = _sanitize_draw_commands(raw_cmds)
    if not cmds:
        return None
    out: dict[str, Any] = {"commands": cmds}
    vb = _sanitize_view_box(raw.get("viewBox"))
    if vb is not None:
        out["viewBox"] = vb
    return out


def _sanitize_particle_spec(raw: Any) -> Optional[dict[str, Any]]:
    if not isinstance(raw, dict):
        return None
    out = copy.deepcopy(raw)
    if "customDraw" in out:
        cleaned_draw = _sanitize_custom_draw(out.get("customDraw"))
        if cleaned_draw is not None:
            out["customDraw"] = cleaned_draw
        else:
            out.pop("customDraw", None)
    if "direction" in out:
        d = str(out.get("direction") or "down").strip().lower()
        out["direction"] = d if d in _ALLOWED_DIRECTIONS else "down"
    if "wind" in out:
        out["wind"] = _clamp_float(out.get("wind"), 0.0, -80.0, 80.0)
    if "scalePulse" in out:
        out["scalePulse"] = _clamp_float(out.get("scalePulse"), 0.0, 0.0, 0.45)
    shape = str(out.get("shape") or "").strip().lower()
    if not shape and "customDraw" in out:
        out["shape"] = "custom"
    elif shape:
        out["shape"] = shape
    elif "customDraw" not in out:
        return None
    return out


def _sanitize_particle_layers(raw: Any) -> list[dict[str, Any]]:
    if not isinstance(raw, list):
        return []
    out: list[dict[str, Any]] = []
    for item in raw:
        if len(out) >= _MAX_PARTICLE_LAYERS:
            break
        cleaned = _sanitize_particle_spec(item)
        if cleaned is not None:
            out.append(cleaned)
    return out


def _sanitize_custom_canvas(raw: Any) -> list[dict[str, Any]]:
    if not isinstance(raw, list):
        return []
    out: list[dict[str, Any]] = []
    for item in raw:
        if len(out) >= _MAX_CUSTOM_CANVAS_ITEMS:
            break
        if not isinstance(item, dict):
            continue
        draw_src = item.get("draw") if isinstance(item.get("draw"), dict) else item
        cleaned_draw = _sanitize_custom_draw(draw_src)
        if cleaned_draw is None:
            continue
        entry: dict[str, Any] = {
            "x": _clamp_float(item.get("x"), 0.5, -0.5, 1.5),
            "y": _clamp_float(item.get("y"), 0.5, -0.5, 1.5),
            "size": _clamp_float(item.get("size"), 0.16, 0.01, 2000.0),
            "sizeMode": "px" if str(item.get("sizeMode") or "").strip().lower() == "px" else "ratio",
            "draw": cleaned_draw,
        }
        brightness = str(item.get("brightness") or "all").strip().lower()
        entry["brightness"] = brightness if brightness in _ALLOWED_BRIGHTNESS else "all"
        if item.get("anchor"):
            entry["anchor"] = str(item["anchor"]).strip().lower()[:24]
        if item.get("baseColor"):
            entry["baseColor"] = str(item["baseColor"]).strip()[:32]
        entry["opacityLight"] = _clamp_float(item.get("opacityLight"), 0.72, 0.0, 1.0)
        entry["opacityDark"] = _clamp_float(item.get("opacityDark"), 0.80, 0.0, 1.0)
        for mk, default, lo, hi in (
            ("swayAmp", 0.0, 0.0, 120.0),
            ("swayFreq", 0.6, 0.0, 6.0),
            ("bobAmp", 0.0, 0.0, 120.0),
            ("bobFreq", 0.5, 0.0, 6.0),
            ("rotateSpeed", 0.0, -5.0, 5.0),
            ("rotateDeg", 0.0, -3600.0, 3600.0),
            ("pulseAmp", 0.0, 0.0, 0.45),
            ("pulseFreq", 0.8, 0.0, 6.0),
        ):
            if mk in item and _is_finite_num(item[mk]):
                entry[mk] = _clamp_float(item[mk], default, lo, hi)
        out.append(entry)
    return out


def _read_raw_theme_file() -> Optional[dict[str, Any]]:
    theme_file = featured_theme_file_path()
    if not theme_file.is_file():
        return None
    try:
        obj = json.loads(theme_file.read_text(encoding="utf-8"))
        return obj if isinstance(obj, dict) else None
    except (OSError, ValueError):
        return None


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
    return None


def upsert_featured_theme(body: dict[str, Any]) -> Optional[dict[str, Any]]:
    raw_disk = _read_raw_theme_file()
    current = load_featured_theme()
    prev_version = 0
    for src in (current, raw_disk):
        if isinstance(src, dict):
            try:
                prev_version = max(prev_version, int(src.get("version") or 0))
            except (TypeError, ValueError):
                pass

    if body.get("active") is False:
        disabled_payload = {
            "id": str(body.get("id") or "disabled").strip() or "disabled",
            "active": False,
            "version": prev_version + 1,
        }
        save_featured_theme_file(disabled_payload)
        return load_featured_theme()

    preset_id = str(body.get("preset") or "").strip()
    is_full_replace = isinstance(body.get("light"), dict) and isinstance(body.get("dark"), dict)
    if preset_id:
        preset = get_featured_theme_preset(preset_id)
        if preset is None:
            raise ValueError(f"未知主题预设：{preset_id}")
        merged = preset
        merged["version"] = prev_version
        merged.pop("label", None)
    elif is_full_replace or current is None:
        merged = copy.deepcopy(_NEUTRAL_CUSTOM_THEME_BASE)
        merged["version"] = prev_version
    else:
        merged = copy.deepcopy(current)

    nested_keys = ("light", "dark", "fireworks", "particles", "particleSpec", "background")
    list_keys = ("particleLayers", "customCanvas")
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
        if k in list_keys:
            if v is None or (isinstance(v, list) and len(v) == 0):
                merged.pop(k, None)
            elif isinstance(v, list):
                cleaned = (
                    _sanitize_particle_layers(v)
                    if k == "particleLayers"
                    else _sanitize_custom_canvas(v)
                )
                if cleaned:
                    merged[k] = cleaned
                else:
                    merged.pop(k, None)
            continue
        merged[k] = v

    if "particleSpec" in merged:
        cleaned_spec = _sanitize_particle_spec(merged.get("particleSpec"))
        if cleaned_spec is not None:
            merged["particleSpec"] = cleaned_spec
        else:
            merged.pop("particleSpec", None)

    if "particleLayers" in merged:
        cleaned_layers = _sanitize_particle_layers(merged.get("particleLayers"))
        if cleaned_layers:
            merged["particleLayers"] = cleaned_layers
        else:
            merged.pop("particleLayers", None)

    if "customCanvas" in merged:
        cleaned_canvas = _sanitize_custom_canvas(merged.get("customCanvas"))
        if cleaned_canvas:
            merged["customCanvas"] = cleaned_canvas
        else:
            merged.pop("customCanvas", None)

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
