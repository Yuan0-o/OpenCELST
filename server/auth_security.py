#!/usr/bin/env python3
"""OpenCELST 认证安全核心层（纯 Python 标准库，零外部依赖，适配 1C1G VPS）。

包含三大模块：
  1. 四位图形数字字母验证码（纯 Python RGB PNG 编码 + HMAC 无状态防重放令牌）
  2. 交互式目标对齐滑块人机验证（全平台 Web + 原生通用 + 轨迹/耗时校验 + 单次签发令牌）
  3. 多层风险 IP 与异常行为检测引擎（CF 威胁情报/Tor/数据中心 ASN/代理头/脚本 UA/CIDR 规则
     + 短时多次退出登录/连续失败/多账号切换/高频认证 + 可选外部 IP 情报接口缓存）
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import ipaddress
import json
import math
import os
import re
import secrets
import struct
import threading
import time
import urllib.parse
import urllib.request
import zlib
from collections import deque
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping, Optional, Protocol

try:
    from server import rust_accel as _rust_accel
except Exception:
    try:
        import rust_accel as _rust_accel  # type: ignore
    except Exception:
        _rust_accel = None  # type: ignore


def _get_rust():
    if _rust_accel is not None and getattr(_rust_accel, "HAS_RUST_NATIVE", False):
        return _rust_accel.RUST
    return None

# ---------------------------------------------------------------------------
# 通用协议与常量
# ---------------------------------------------------------------------------


class ReplayGuardLike(Protocol):
    def mark_if_unused(self, token: str, exp_ts: int, current_ts: int) -> bool: ...
    def is_used(self, token: str, current_ts: int) -> bool: ...


# 去掉易混淆字符（0/O, 1/I/l）
GRAPHIC_CAPTCHA_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
_CAPTCHA_LETTERS = "".join(c for c in GRAPHIC_CAPTCHA_ALPHABET if "A" <= c <= "Z")
_CAPTCHA_DIGITS = "".join(c for c in GRAPHIC_CAPTCHA_ALPHABET if "0" <= c <= "9")
GRAPHIC_CAPTCHA_LENGTH = 4
GRAPHIC_CAPTCHA_TTL_SEC = 300

HUMAN_CHALLENGE_TTL_SEC = 300
HUMAN_TOKEN_TTL_SEC = 300
HUMAN_SLIDER_TOLERANCE = 0.065
HUMAN_SLIDER_MIN_MS = 180
HUMAN_SLIDER_MAX_MS = 120000
VALID_HUMAN_PURPOSES: frozenset[str] = frozenset(
    {"register", "login", "send_code", "reset_password", "change_password"}
)

# 常见数据中心 / 云厂商 / VPN / 代理 ASN（可通过 AUTH_RISK_ASN_LIST 覆盖，设 none 关闭）
DEFAULT_RISK_ASNS: frozenset[str] = frozenset(
    {
        "14061",   # DigitalOcean
        "20473",   # Vultr / Choopa
        "63949",   # Akamai / Linode
        "16276",   # OVH
        "24940",   # Hetzner
        "16509",   # AWS
        "14618",   # AWS
        "15169",   # Google Cloud
        "396982",  # Google Cloud
        "8075",    # Microsoft Azure
        "31898",   # Oracle Cloud
        "9009",    # M247 (VPN/Proxy)
        "13335",   # Cloudflare Warp / Proxy
        "202425",  # IP Volume
        "45102",   # Alibaba Cloud
        "37963",   # Alibaba Cloud CN
        "132203",  # Tencent Cloud
    }
)

_BOT_UA_RE = re.compile(
    r"(?:curl/|python-requests|python-urllib|go-http-client|scrapy|"
    r"headlesschrome|phantomjs|selenium|playwright|wget/|httpie|"
    r"aiohttp/|libwww-perl)",
    re.IGNORECASE,
)

REASON_LABELS: dict[str, str] = {
    "ip_blocklist": "当前网络 IP 位于风险名单",
    "tor_exit_node": "当前连接来自 Tor 匿名出口节点",
    "cf_threat_score": "边缘安全检测到当前网络 IP 风险评分较高",
    "datacenter_asn": "当前网络属于数据中心或代理节点 IP",
    "proxy_headers": "检测到多层代理转发特征",
    "suspicious_ua": "检测到异常客户端请求特征",
    "risk_cidr_list": "当前网络 IP 命中风险网段规则",
    "external_ip_intel": "IP 风险情报检测到高风险网络",
    "frequent_logout": "短时间内多次退出登录",
    "login_failures": "近期登录失败次数异常",
    "multi_account_switch": "当前网络短时间内切换了多个账号",
    "high_auth_velocity": "当前网络认证操作过于频繁",
    "password_reset_abuse": "近期密码重置尝试异常",
}

# 归一化矢量笔画定义（0..1 坐标空间，覆盖全部 32 个字符）
_STROKE_GLYPHS: dict[str, tuple[tuple[tuple[float, float], ...], ...]] = {
    "A": (((0.08, 0.96), (0.50, 0.04), (0.92, 0.96)), ((0.24, 0.64), (0.76, 0.64))),
    "B": (
        ((0.14, 0.96), (0.14, 0.04), (0.68, 0.04), (0.86, 0.16), (0.86, 0.34), (0.68, 0.48), (0.14, 0.48)),
        ((0.68, 0.48), (0.90, 0.60), (0.90, 0.82), (0.70, 0.96), (0.14, 0.96)),
    ),
    "C": (((0.90, 0.22), (0.72, 0.06), (0.34, 0.06), (0.12, 0.28), (0.12, 0.72), (0.34, 0.94), (0.72, 0.94), (0.90, 0.78)),),
    "D": (((0.14, 0.96), (0.14, 0.04), (0.58, 0.04), (0.86, 0.26), (0.86, 0.74), (0.58, 0.96), (0.14, 0.96)),),
    "E": (((0.86, 0.06), (0.16, 0.06), (0.16, 0.94), (0.86, 0.94)), ((0.16, 0.50), (0.74, 0.50))),
    "F": (((0.86, 0.06), (0.16, 0.06), (0.16, 0.96)), ((0.16, 0.50), (0.74, 0.50))),
    "G": (
        ((0.90, 0.22), (0.72, 0.06), (0.32, 0.06), (0.12, 0.28), (0.12, 0.72), (0.32, 0.94), (0.74, 0.94), (0.90, 0.74), (0.90, 0.52), (0.54, 0.52)),
    ),
    "H": (((0.14, 0.04), (0.14, 0.96)), ((0.86, 0.04), (0.86, 0.96)), ((0.14, 0.50), (0.86, 0.50))),
    "J": (((0.26, 0.06), (0.82, 0.06)), ((0.64, 0.06), (0.64, 0.76), (0.48, 0.94), (0.24, 0.94), (0.12, 0.78))),
    "K": (((0.14, 0.04), (0.14, 0.96)), ((0.86, 0.06), (0.18, 0.54), (0.88, 0.96))),
    "L": (((0.18, 0.04), (0.18, 0.94), (0.86, 0.94)),),
    "M": (((0.08, 0.96), (0.08, 0.04), (0.50, 0.62), (0.92, 0.04), (0.92, 0.96)),),
    "N": (((0.14, 0.96), (0.14, 0.04), (0.86, 0.96), (0.86, 0.04)),),
    "P": (((0.14, 0.96), (0.14, 0.04), (0.68, 0.04), (0.88, 0.18), (0.88, 0.38), (0.68, 0.54), (0.14, 0.54)),),
    "Q": (
        ((0.32, 0.06), (0.68, 0.06), (0.90, 0.28), (0.90, 0.68), (0.68, 0.90), (0.32, 0.90), (0.10, 0.68), (0.10, 0.28), (0.32, 0.06)),
        ((0.56, 0.66), (0.92, 0.98)),
    ),
    "R": (
        ((0.14, 0.96), (0.14, 0.04), (0.68, 0.04), (0.88, 0.18), (0.88, 0.36), (0.68, 0.52), (0.14, 0.52)),
        ((0.54, 0.52), (0.90, 0.96)),
    ),
    "S": (
        ((0.86, 0.20), (0.70, 0.06), (0.30, 0.06), (0.14, 0.20), (0.14, 0.36), (0.32, 0.48), (0.70, 0.54), (0.88, 0.68), (0.88, 0.82), (0.70, 0.94), (0.30, 0.94), (0.12, 0.80)),
    ),
    "T": (((0.06, 0.06), (0.94, 0.06)), ((0.50, 0.06), (0.50, 0.96))),
    "U": (((0.14, 0.04), (0.14, 0.72), (0.32, 0.94), (0.68, 0.94), (0.86, 0.72), (0.86, 0.04)),),
    "V": (((0.08, 0.04), (0.50, 0.96), (0.92, 0.04)),),
    "W": (((0.04, 0.04), (0.26, 0.96), (0.50, 0.36), (0.74, 0.96), (0.96, 0.04)),),
    "X": (((0.10, 0.06), (0.90, 0.94)), ((0.90, 0.06), (0.10, 0.94))),
    "Y": (((0.10, 0.04), (0.50, 0.52), (0.90, 0.04)), ((0.50, 0.52), (0.50, 0.96))),
    "Z": (((0.10, 0.06), (0.90, 0.06), (0.10, 0.94), (0.90, 0.94)),),
    "2": (((0.14, 0.24), (0.32, 0.06), (0.70, 0.06), (0.88, 0.22), (0.88, 0.40), (0.12, 0.94), (0.90, 0.94)),),
    "3": (
        ((0.14, 0.18), (0.32, 0.06), (0.70, 0.06), (0.86, 0.20), (0.86, 0.36), (0.66, 0.48), (0.38, 0.48)),
        ((0.66, 0.48), (0.90, 0.62), (0.90, 0.80), (0.70, 0.94), (0.30, 0.94), (0.12, 0.80)),
    ),
    "4": (((0.70, 0.96), (0.70, 0.04), (0.10, 0.68), (0.92, 0.68)),),
    "5": (
        ((0.84, 0.06), (0.20, 0.06), (0.16, 0.46), (0.66, 0.46), (0.88, 0.60), (0.88, 0.80), (0.68, 0.94), (0.30, 0.94), (0.12, 0.80)),
    ),
    "6": (
        ((0.82, 0.14), (0.64, 0.06), (0.34, 0.06), (0.14, 0.30), (0.14, 0.76), (0.34, 0.94), (0.68, 0.94), (0.88, 0.76), (0.88, 0.58), (0.68, 0.46), (0.32, 0.46), (0.14, 0.58)),
    ),
    "7": (((0.10, 0.06), (0.90, 0.06), (0.38, 0.96)), ((0.30, 0.52), (0.74, 0.52))),
    "8": (
        ((0.32, 0.48), (0.16, 0.36), (0.16, 0.18), (0.34, 0.06), (0.66, 0.06), (0.84, 0.18), (0.84, 0.36), (0.68, 0.48), (0.32, 0.48)),
        ((0.32, 0.48), (0.12, 0.64), (0.12, 0.82), (0.32, 0.94), (0.68, 0.94), (0.88, 0.82), (0.88, 0.64), (0.68, 0.48)),
    ),
    "9": (
        ((0.18, 0.86), (0.36, 0.94), (0.66, 0.94), (0.86, 0.70), (0.86, 0.24), (0.66, 0.06), (0.32, 0.06), (0.12, 0.24), (0.12, 0.42), (0.32, 0.54), (0.68, 0.54), (0.86, 0.42)),
    ),
}


def _now_ts() -> int:
    return int(time.time())


def _hmac_hex(secret: str, message: str, length: int = 24) -> str:
    return hmac.new(
        (secret or "oc-auth-sec").encode("utf-8"),
        message.encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()[:length]


def _get_header_ci(headers: Optional[Mapping[str, str]], name: str) -> str:
    if not headers:
        return ""
    target = name.lower()
    for k, v in headers.items():
        if str(k).lower() == target:
            return str(v or "").strip()
    return ""


# ---------------------------------------------------------------------------
# 1. 纯 Python RGB PNG 编码与 4 位图形数字字母验证码
# ---------------------------------------------------------------------------


def _png_chunk(tag: bytes, data: bytes) -> bytes:
    crc = zlib.crc32(tag + data) & 0xFFFFFFFF
    return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", crc)


def _encode_rgb_png(buf: bytearray, width: int, height: int) -> bytes:
    stride = width * 3
    raw = bytearray((stride + 1) * height)
    for y in range(height):
        dst = y * (stride + 1)
        raw[dst] = 0  # filter type: None
        src = y * stride
        raw[dst + 1 : dst + 1 + stride] = buf[src : src + stride]
    compressed = zlib.compress(bytes(raw), level=6)
    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + _png_chunk(b"IHDR", ihdr)
        + _png_chunk(b"IDAT", compressed)
        + _png_chunk(b"IEND", b"")
    )


def _blend_pixel(
    buf: bytearray,
    width: int,
    height: int,
    x: int,
    y: int,
    r: int,
    g: int,
    b: int,
    alpha: float,
) -> None:
    if x < 0 or y < 0 or x >= width or y >= height or alpha <= 0.0:
        return
    if alpha >= 1.0:
        idx = (y * width + x) * 3
        buf[idx] = r
        buf[idx + 1] = g
        buf[idx + 2] = b
        return
    idx = (y * width + x) * 3
    inv = 1.0 - alpha
    buf[idx] = int(buf[idx] * inv + r * alpha + 0.5)
    buf[idx + 1] = int(buf[idx + 1] * inv + g * alpha + 0.5)
    buf[idx + 2] = int(buf[idx + 2] * inv + b * alpha + 0.5)


def _stamp_disc(
    buf: bytearray,
    width: int,
    height: int,
    cx: float,
    cy: float,
    radius: float,
    color: tuple[int, int, int],
    opacity: float = 1.0,
) -> None:
    r, g, b = color
    x0 = max(0, int(math.floor(cx - radius - 1.0)))
    x1 = min(width - 1, int(math.ceil(cx + radius + 1.0)))
    y0 = max(0, int(math.floor(cy - radius - 1.0)))
    y1 = min(height - 1, int(math.ceil(cy + radius + 1.0)))
    for py in range(y0, y1 + 1):
        dy = py - cy
        for px in range(x0, x1 + 1):
            dx = px - cx
            dist = math.hypot(dx, dy)
            cov = max(0.0, min(1.0, radius + 0.5 - dist))
            if cov > 0.0:
                _blend_pixel(buf, width, height, px, py, r, g, b, cov * opacity)


def _draw_segment(
    buf: bytearray,
    width: int,
    height: int,
    x0: float,
    y0: float,
    x1: float,
    y1: float,
    radius: float,
    color: tuple[int, int, int],
    opacity: float = 1.0,
) -> None:
    length = math.hypot(x1 - x0, y1 - y0)
    steps = max(1, int(math.ceil(length / max(0.65, radius * 0.42))))
    for i in range(steps + 1):
        t = i / steps
        _stamp_disc(
            buf,
            width,
            height,
            x0 + (x1 - x0) * t,
            y0 + (y1 - y0) * t,
            radius,
            color,
            opacity,
        )


def generate_captcha_code(length: int = GRAPHIC_CAPTCHA_LENGTH) -> str:
    """生成 4 位无歧义大写字母+数字验证码（保证至少 1 个字母和 1 个数字）。"""
    rs = _get_rust()
    if rs is not None and hasattr(rs, "generate_captcha_code"):
        return str(rs.generate_captcha_code(length))
    rng = secrets.SystemRandom()
    if length < 2:
        return "".join(secrets.choice(GRAPHIC_CAPTCHA_ALPHABET) for _ in range(max(1, length)))
    chars = [secrets.choice(_CAPTCHA_LETTERS), secrets.choice(_CAPTCHA_DIGITS)]
    for _ in range(length - 2):
        chars.append(secrets.choice(GRAPHIC_CAPTCHA_ALPHABET))
    rng.shuffle(chars)
    return "".join(chars)


def render_graphic_captcha_png(
    code: str,
    *,
    dark: bool = False,
    width: int = 156,
    height: int = 52,
) -> bytes:
    """渲染抗 OCR 又清晰可读的 4 位图形数字字母验证码 PNG（优先 Rust SDF，纯 stdlib 回退）。"""
    rs = _get_rust()
    if rs is not None and hasattr(rs, "render_graphic_captcha_png"):
        return bytes(rs.render_graphic_captcha_png(str(code or ""), bool(dark), int(width), int(height)))
    text = (code or "").strip().upper()
    rng = secrets.SystemRandom()
    buf = bytearray(width * height * 3)

    # 浅/深色柔和渐变底
    if dark:
        c0 = (28, 30, 36)   # #1C1E24
        c1 = (37, 42, 54)   # #252A36
        ink_palette = (
            (94, 168, 255),   # iOS blue tint
            (102, 217, 152),  # green tint
            (255, 184, 77),   # orange tint
            (168, 158, 255),  # indigo tint
            (100, 216, 232),  # teal tint
            (255, 128, 156),  # pink tint
        )
    else:
        c0 = (242, 244, 248)  # #F2F4F8
        c1 = (232, 238, 247)  # #E8EEF7
        ink_palette = (
            (10, 74, 178),   # deep iOS blue
            (16, 118, 62),   # deep green
            (176, 86, 8),    # deep orange
            (66, 56, 168),   # deep indigo
            (12, 112, 134),  # deep teal
            (174, 30, 70),   # deep pink
        )

    denom_x = max(1, width - 1)
    denom_y = max(1, height - 1)
    for y in range(height):
        ty = y / denom_y
        for x in range(width):
            t = 0.65 * (x / denom_x) + 0.35 * ty
            idx = (y * width + x) * 3
            buf[idx] = int(c0[0] + (c1[0] - c0[0]) * t)
            buf[idx + 1] = int(c0[1] + (c1[1] - c0[1]) * t)
            buf[idx + 2] = int(c0[2] + (c1[2] - c0[2]) * t)

    # 3 条柔和干扰曲线
    for _ in range(3):
        lcolor = rng.choice(ink_palette)
        y_base = rng.uniform(height * 0.2, height * 0.8)
        amp = rng.uniform(4.0, 9.5)
        freq = rng.uniform(0.035, 0.068)
        phase = rng.uniform(0.0, math.tau)
        prev_x = 0.0
        prev_y = y_base + math.sin(phase) * amp
        for x in range(4, width, 4):
            ny = y_base + math.sin(x * freq + phase) * amp
            _draw_segment(buf, width, height, prev_x, prev_y, float(x), ny, 0.9, lcolor, opacity=0.28)
            prev_x, prev_y = float(x), ny

    # 字符主体（随机旋转、轻微缩放与偏移）
    n = max(1, len(text))
    pad_x = 14.0
    slot_w = (width - pad_x * 2) / n
    glyph_h_base = height * 0.56
    glyph_w_base = min(slot_w * 0.72, 24.0)

    for i, ch in enumerate(text):
        strokes = _STROKE_GLYPHS.get(ch)
        if not strokes:
            continue
        color = rng.choice(ink_palette)
        scale = rng.uniform(0.90, 1.08)
        angle = math.radians(rng.uniform(-16.0, 16.0))
        cos_a = math.cos(angle)
        sin_a = math.sin(angle)
        cx = pad_x + slot_w * (i + 0.5) + rng.uniform(-2.6, 2.6)
        cy = height * 0.50 + rng.uniform(-3.0, 3.0)
        gw = glyph_w_base * scale
        gh = glyph_h_base * scale
        brush = rng.uniform(1.95, 2.35)

        for poly in strokes:
            pts: list[tuple[float, float]] = []
            for nx, ny in poly:
                lx = (nx - 0.5) * gw
                ly = (ny - 0.5) * gh
                rx = cx + lx * cos_a - ly * sin_a
                ry = cy + lx * sin_a + ly * cos_a
                pts.append((rx, ry))
            for p0, p1 in zip(pts, pts[1:]):
                _draw_segment(buf, width, height, p0[0], p0[1], p1[0], p1[1], brush, color, opacity=0.95)

    # 约 50 个轻噪点
    for _ in range(52):
        nx = rng.uniform(2, width - 2)
        ny = rng.uniform(2, height - 2)
        _stamp_disc(buf, width, height, nx, ny, rng.uniform(0.65, 1.15), rng.choice(ink_palette), opacity=0.32)

    # 轻度正弦波纹扭曲（保持人眼清晰）
    warped = bytearray(width * height * 3)
    phase_x = rng.uniform(0.0, math.tau)
    phase_y = rng.uniform(0.0, math.tau)
    amp_x = rng.uniform(1.1, 1.8)
    amp_y = rng.uniform(0.9, 1.5)
    for y in range(height):
        shift_x = math.sin(y * 0.14 + phase_x) * amp_x
        for x in range(width):
            shift_y = math.sin(x * 0.08 + phase_y) * amp_y
            sx = int(round(x + shift_x))
            sy = int(round(y + shift_y))
            if sx < 0:
                sx = 0
            elif sx >= width:
                sx = width - 1
            if sy < 0:
                sy = 0
            elif sy >= height:
                sy = height - 1
            di = (y * width + x) * 3
            si = (sy * width + sx) * 3
            warped[di] = buf[si]
            warped[di + 1] = buf[si + 1]
            warped[di + 2] = buf[si + 2]

    # 1 条前景淡斜线提高 OCR 门槛
    fg_color = rng.choice(ink_palette)
    _draw_segment(
        buf=warped,
        width=width,
        height=height,
        x0=rng.uniform(4, 24),
        y0=rng.uniform(8, height - 8),
        x1=rng.uniform(width - 24, width - 4),
        y1=rng.uniform(8, height - 8),
        radius=0.85,
        color=fg_color,
        opacity=0.22,
    )

    return _encode_rgb_png(warped, width, height)


def issue_captcha_proof(
    secret: str,
    ip_hash: str,
    purpose: str = "register",
    *,
    ttl_sec: int = 600,
    current_ts: Optional[int] = None,
) -> str:
    """Issue a signed short-lived proof that graphic CAPTCHA was already passed."""
    ts = _now_ts() if current_ts is None else int(current_ts)
    exp = ts + max(60, int(ttl_sec))
    norm_p = _normalize_purpose(purpose)
    nonce = secrets.token_hex(8)
    sig = _hmac_hex(secret, f"cap-proof:{ip_hash}:{norm_p}:{exp}:{nonce}", 24)
    return f"cproof.{norm_p}.{exp}.{nonce}.{sig}"


def verify_captcha_proof(
    secret: str,
    ip_hash: str,
    proof_token: str,
    *,
    expected_purpose: str = "register",
    current_ts: Optional[int] = None,
) -> bool:
    """Verify a signed graphic CAPTCHA proof token."""
    raw = str(proof_token or "").strip()
    parts = raw.split(".")
    if len(parts) != 5 or parts[0] != "cproof":
        return False
    norm_p, exp_s, nonce, sig = parts[1], parts[2], parts[3], parts[4]
    if norm_p != _normalize_purpose(expected_purpose):
        return False
    try:
        exp = int(exp_s)
    except ValueError:
        return False
    ts = _now_ts() if current_ts is None else int(current_ts)
    if ts > exp:
        return False
    expected = _hmac_hex(secret, f"cap-proof:{ip_hash}:{norm_p}:{exp}:{nonce}", 24)
    return hmac.compare_digest(expected, sig)


def issue_graphic_captcha(
    secret: str,
    *,
    dark: bool = False,
    current_ts: Optional[int] = None,
) -> dict[str, Any]:
    rs = _get_rust()
    if rs is not None and hasattr(rs, "issue_graphic_captcha"):
        ts_arg = None if current_ts is None else int(current_ts)
        token, b64, exp, length = rs.issue_graphic_captcha(secret or "", bool(dark), ts_arg)
        return {
            "captcha_token": str(token),
            "image_b64": str(b64),
            "image_data_url": f"data:image/png;base64,{b64}",
            "expires_in": int(exp),
            "length": int(length),
        }
    ts = _now_ts() if current_ts is None else int(current_ts)
    code = generate_captcha_code(GRAPHIC_CAPTCHA_LENGTH)
    rand = secrets.token_hex(8)
    ans_hash = _hmac_hex(secret, f"cap-ans:{ts}:{rand}:{code}", 24)
    sig = _hmac_hex(secret, f"cap-tok:{ts}.{rand}.{ans_hash}", 24)
    token = f"cap.{ts}.{rand}.{ans_hash}.{sig}"
    png_bytes = render_graphic_captcha_png(code, dark=dark)
    b64 = base64.b64encode(png_bytes).decode("ascii")
    return {
        "captcha_token": token,
        "image_b64": b64,
        "image_data_url": f"data:image/png;base64,{b64}",
        "expires_in": GRAPHIC_CAPTCHA_TTL_SEC,
        "length": GRAPHIC_CAPTCHA_LENGTH,
    }


def captcha_replay_info(secret: str, token: str) -> Optional[tuple[str, int]]:
    """Validate captcha token structure/signature and return (replay_key, exp_ts)."""
    tok = str(token or "").strip()
    parts = tok.split(".")
    if len(parts) != 5 or parts[0] != "cap":
        return None
    _, ts_s, rand, ans_hash, sig = parts
    try:
        ts = int(ts_s)
    except ValueError:
        return None
    if not rand or len(ans_hash) != 24 or len(sig) != 24:
        return None
    expected_sig = _hmac_hex(secret, f"cap-tok:{ts}.{rand}.{ans_hash}", 24)
    if not hmac.compare_digest(expected_sig, sig):
        return None
    return f"cap:{ts}.{rand}", ts + GRAPHIC_CAPTCHA_TTL_SEC


def consume_graphic_captcha(
    secret: str,
    token: str,
    replay_guard: Optional[ReplayGuardLike],
    *,
    current_ts: Optional[int] = None,
) -> bool:
    """Mark a valid graphic captcha token as used after the protected action succeeds."""
    if replay_guard is None:
        return False
    rs = _get_rust()
    rs_guard = getattr(replay_guard, "_rust", None)
    if rs is not None and hasattr(rs, "consume_graphic_captcha") and rs_guard is not None:
        return bool(
            rs.consume_graphic_captcha(
                secret or "",
                str(token or ""),
                rs_guard,
                None if current_ts is None else int(current_ts),
            )
        )
    info = captcha_replay_info(secret, token)
    if info is None:
        return False
    now = _now_ts() if current_ts is None else int(current_ts)
    return bool(replay_guard.mark_if_unused(info[0], info[1], now))


def verify_graphic_captcha(
    secret: str,
    token: str,
    user_input: str,
    *,
    replay_guard: Optional[ReplayGuardLike] = None,
    current_ts: Optional[int] = None,
    consume_on_success: bool = True,
) -> tuple[bool, str]:
    rs = _get_rust()
    if rs is not None and hasattr(rs, "verify_graphic_captcha"):
        rs_guard = getattr(replay_guard, "_rust", None) if replay_guard is not None else None
        if replay_guard is None or rs_guard is not None:
            try:
                ok, err = rs.verify_graphic_captcha(
                    secret or "",
                    str(token or ""),
                    str(user_input or ""),
                    None if current_ts is None else int(current_ts),
                    rs_guard,
                    bool(consume_on_success),
                )
                return bool(ok), str(err)
            except TypeError:
                if consume_on_success:
                    ok, err = rs.verify_graphic_captcha(
                        secret or "",
                        str(token or ""),
                        str(user_input or ""),
                        None if current_ts is None else int(current_ts),
                        rs_guard,
                    )
                    return bool(ok), str(err)
    tok = str(token or "").strip()
    parts = tok.split(".")
    if len(parts) != 5 or parts[0] != "cap":
        return False, "图形验证码无效或已使用，请重新输入"
    _, ts_s, rand, ans_hash, sig = parts
    try:
        ts = int(ts_s)
    except ValueError:
        return False, "图形验证码无效或已使用，请重新输入"
    if not rand or len(ans_hash) != 24 or len(sig) != 24:
        return False, "图形验证码无效或已使用，请重新输入"
    now = _now_ts() if current_ts is None else int(current_ts)
    if ts > now + 30 or now - ts > GRAPHIC_CAPTCHA_TTL_SEC:
        return False, "图形验证码已过期，已自动刷新，请重新输入"
    expected_sig = _hmac_hex(secret, f"cap-tok:{ts}.{rand}.{ans_hash}", 24)
    if not hmac.compare_digest(expected_sig, sig):
        return False, "图形验证码无效或已使用，请重新输入"
    replay_key = f"cap:{ts}.{rand}"
    exp_ts = ts + GRAPHIC_CAPTCHA_TTL_SEC
    if replay_guard is not None:
        if consume_on_success:
            if not replay_guard.mark_if_unused(replay_key, exp_ts, now):
                return False, "图形验证码无效或已使用，请重新输入"
        else:
            is_used_fn = getattr(replay_guard, "is_used", None)
            if callable(is_used_fn) and is_used_fn(replay_key, now):
                return False, "图形验证码无效或已使用，请重新输入"

    cleaned = str(user_input or "").strip().upper()
    if len(cleaned) != GRAPHIC_CAPTCHA_LENGTH or not cleaned.isalnum():
        return False, "请输入 4 位图形验证码"
    expected_ans = _hmac_hex(secret, f"cap-ans:{ts}:{rand}:{cleaned}", 24)
    if not hmac.compare_digest(expected_ans, ans_hash):
        if not consume_on_success and replay_guard is not None:
            replay_guard.mark_if_unused(replay_key, exp_ts, now)
        return False, "图形验证码不正确，请重新输入"
    return True, ""


# ---------------------------------------------------------------------------
# 2. 交互式目标对齐滑块人机验证（全平台通用）
# ---------------------------------------------------------------------------


def _normalize_purpose(purpose: str) -> str:
    p = str(purpose or "login").strip().lower()
    return p if p in VALID_HUMAN_PURPOSES else "login"


def issue_human_challenge(
    secret: str,
    ip_hash: str,
    *,
    purpose: str = "login",
    current_ts: Optional[int] = None,
) -> dict[str, Any]:
    norm_p = _normalize_purpose(purpose)
    # Precompiled Rust native module may not include newly added purposes like change_password.
    rs = None if norm_p == "change_password" else _get_rust()
    if rs is not None and hasattr(rs, "issue_human_challenge"):
        ts_arg = None if current_ts is None else int(current_ts)
        token, target_ratio, tolerance, min_ms, expires_in, norm_purpose = rs.issue_human_challenge(
            secret or "", str(ip_hash or ""), str(purpose or "login"), ts_arg
        )
        return {
            "hv_token": str(token),
            "target_ratio": float(target_ratio),
            "tolerance": float(tolerance),
            "min_ms": int(min_ms),
            "expires_in": int(expires_in),
            "purpose": str(norm_purpose),
        }
    ts = _now_ts() if current_ts is None else int(current_ts)
    norm_purpose = _normalize_purpose(purpose)
    target_milli = secrets.randbelow(281) + 580  # [0.580, 0.860]
    target_ratio = round(target_milli / 1000.0, 3)
    rand = secrets.token_hex(8)
    payload = f"{ts}.{norm_purpose}.{target_milli}.{rand}"
    sig = _hmac_hex(secret, f"hvch:{ip_hash}:{payload}", 24)
    token = f"hvch.{payload}.{sig}"
    return {
        "hv_token": token,
        "target_ratio": target_ratio,
        "tolerance": HUMAN_SLIDER_TOLERANCE,
        "min_ms": HUMAN_SLIDER_MIN_MS,
        "expires_in": HUMAN_CHALLENGE_TTL_SEC,
        "purpose": norm_purpose,
    }


def _issue_human_token(
    secret: str,
    ip_hash: str,
    *,
    purpose: str,
    current_ts: int,
) -> str:
    rand = secrets.token_hex(8)
    payload = f"{current_ts}.{purpose}.{rand}"
    sig = _hmac_hex(secret, f"hvpass:{ip_hash}:{payload}", 24)
    return f"hvpass.{payload}.{sig}"


def verify_human_slider(
    secret: str,
    ip_hash: str,
    hv_token: str,
    *,
    position: float,
    duration_ms: int,
    trail: Any,
    challenge_replay_guard: Optional[ReplayGuardLike] = None,
    current_ts: Optional[int] = None,
) -> tuple[bool, str, Optional[str]]:
    # Precompiled Rust native module may not include newly added purposes like change_password.
    rs = None if ".change_password." in str(hv_token or "") else _get_rust()
    if rs is not None and hasattr(rs, "verify_human_slider"):
        rs_guard = getattr(challenge_replay_guard, "_rust", None) if challenge_replay_guard is not None else None
        if challenge_replay_guard is None or rs_guard is not None:
            can_use_rs = isinstance(trail, list)
            parsed_trail: list[tuple[float, float]] = []
            if can_use_rs:
                try:
                    pos_f = float(position)
                    dur_i = int(duration_ms)
                    for item in trail[:512]:
                        if not isinstance(item, (list, tuple)) or len(item) != 2:
                            can_use_rs = False
                            break
                        parsed_trail.append((float(item[0]), float(item[1])))
                except (TypeError, ValueError):
                    can_use_rs = False
            if can_use_rs:
                ok, err, human_tok = rs.verify_human_slider(
                    secret or "",
                    str(ip_hash or ""),
                    str(hv_token or ""),
                    pos_f,
                    dur_i,
                    parsed_trail,
                    None if current_ts is None else int(current_ts),
                    rs_guard,
                )
                return bool(ok), str(err), (None if human_tok is None else str(human_tok))
    tok = str(hv_token or "").strip()
    parts = tok.split(".")
    if len(parts) != 6 or parts[0] != "hvch":
        return False, "人机验证挑战无效，请重试", None
    _, ts_s, purpose, target_s, rand, sig = parts
    if purpose not in VALID_HUMAN_PURPOSES:
        return False, "人机验证挑战无效，请重试", None
    try:
        ts = int(ts_s)
        target_milli = int(target_s)
    except ValueError:
        return False, "人机验证挑战无效，请重试", None
    now = _now_ts() if current_ts is None else int(current_ts)
    if ts > now + 30 or now - ts > HUMAN_CHALLENGE_TTL_SEC:
        return False, "人机验证已过期，请重新拖动滑块", None
    payload = f"{ts}.{purpose}.{target_milli}.{rand}"
    expected_sig = _hmac_hex(secret, f"hvch:{ip_hash}:{payload}", 24)
    if not hmac.compare_digest(expected_sig, sig):
        return False, "人机验证挑战无效，请重试", None
    if challenge_replay_guard is not None:
        if not challenge_replay_guard.mark_if_unused(
            f"hvch:{ts}.{rand}", ts + HUMAN_CHALLENGE_TTL_SEC, now
        ):
            return False, "本次验证已失效，请重新拖动滑块", None

    try:
        pos = float(position)
        dur = int(duration_ms)
    except (TypeError, ValueError):
        return False, "拖动数据异常，请重试", None

    if dur < HUMAN_SLIDER_MIN_MS:
        return False, "拖动过快，请按住滑块自然拖动至目标位置", None
    if dur > HUMAN_SLIDER_MAX_MS:
        return False, "验证超时，请重新拖动滑块", None
    if not math.isfinite(pos) or pos < 0.0 or pos > 1.0:
        return False, "滑块位置异常，请重试", None

    if not isinstance(trail, list) or len(trail) < 4:
        return False, "未检测到有效拖动轨迹，请重试", None
    parsed_pts: list[tuple[float, float]] = []
    prev_t = -1.0
    for item in trail[:512]:
        if not isinstance(item, (list, tuple)) or len(item) != 2:
            return False, "拖动轨迹格式无效，请重试", None
        try:
            pt_t = float(item[0])
            pt_x = float(item[1])
        except (TypeError, ValueError):
            return False, "拖动轨迹格式无效，请重试", None
        if not (math.isfinite(pt_t) and math.isfinite(pt_x)):
            return False, "拖动轨迹格式无效，请重试", None
        if pt_t < prev_t or pt_x < -0.02 or pt_x > 1.02:
            return False, "拖动轨迹异常，请重试", None
        prev_t = pt_t
        parsed_pts.append((pt_t, max(0.0, min(1.0, pt_x))))

    xs = [p[1] for p in parsed_pts]
    if max(xs) - min(xs) < 0.15:
        return False, "拖动距离不足，请将滑块拖至高亮缺口", None
    if abs(xs[-1] - pos) > 0.08:
        return False, "拖动终点不一致，请重试", None

    target_ratio = target_milli / 1000.0
    if abs(pos - target_ratio) > HUMAN_SLIDER_TOLERANCE:
        return False, "未对齐高亮缺口，请重新拖动", None

    human_token = _issue_human_token(secret, ip_hash, purpose=purpose, current_ts=now)
    return True, "", human_token


def verify_human_token(
    secret: str,
    ip_hash: str,
    human_token: str,
    *,
    expected_purpose: str,
    replay_guard: Optional[ReplayGuardLike] = None,
    current_ts: Optional[int] = None,
) -> bool:
    # Precompiled Rust native module may not include newly added purposes like change_password.
    rs = (
        None
        if _normalize_purpose(expected_purpose) == "change_password"
        or ".change_password." in str(human_token or "")
        else _get_rust()
    )
    if rs is not None and hasattr(rs, "verify_human_token"):
        rs_guard = getattr(replay_guard, "_rust", None) if replay_guard is not None else None
        if replay_guard is None or rs_guard is not None:
            return bool(
                rs.verify_human_token(
                    secret or "",
                    str(ip_hash or ""),
                    str(human_token or ""),
                    str(expected_purpose or "login"),
                    None if current_ts is None else int(current_ts),
                    rs_guard,
                )
            )
    tok = str(human_token or "").strip()
    parts = tok.split(".")
    if len(parts) != 5 or parts[0] != "hvpass":
        return False
    _, ts_s, purpose, rand, sig = parts
    if purpose != _normalize_purpose(expected_purpose):
        return False
    try:
        ts = int(ts_s)
    except ValueError:
        return False
    now = _now_ts() if current_ts is None else int(current_ts)
    if ts > now + 30 or now - ts > HUMAN_TOKEN_TTL_SEC:
        return False
    payload = f"{ts}.{purpose}.{rand}"
    expected_sig = _hmac_hex(secret, f"hvpass:{ip_hash}:{payload}", 24)
    if not hmac.compare_digest(expected_sig, sig):
        return False
    if replay_guard is not None:
        if not replay_guard.mark_if_unused(
            f"hvpass:{ts}.{rand}", ts + HUMAN_TOKEN_TTL_SEC, now
        ):
            return False
    return True


# ---------------------------------------------------------------------------
# 3. 多层风险 IP + 异常行为风控引擎
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class RiskAssessment:
    score: int
    level: str
    require_human_verify: bool
    reasons: tuple[str, ...]
    is_risk_ip: bool
    is_behavioral_anomaly: bool
    summary: str


def _parse_ip(raw_ip: str) -> Optional[ipaddress.IPv4Address | ipaddress.IPv6Address]:
    s = str(raw_ip or "").strip()
    if not s or s.lower() == "unknown":
        return None
    try:
        return ipaddress.ip_address(s)
    except ValueError:
        return None


def _parse_networks(raw: str) -> list[ipaddress.IPv4Network | ipaddress.IPv6Network]:
    nets: list[ipaddress.IPv4Network | ipaddress.IPv6Network] = []
    for part in re.split(r"[,;\s]+", str(raw or "").strip()):
        if not part:
            continue
        try:
            nets.append(ipaddress.ip_network(part, strict=False))
        except ValueError:
            continue
    return nets


def _ip_in_networks(
    ip_obj: Optional[ipaddress.IPv4Address | ipaddress.IPv6Address],
    nets: list[ipaddress.IPv4Network | ipaddress.IPv6Network],
) -> bool:
    if ip_obj is None or not nets:
        return False
    for net in nets:
        if ip_obj.version == net.version and ip_obj in net:
            return True
    return False


def _configured_risk_asns(env: Mapping[str, str]) -> frozenset[str]:
    raw = str(env.get("AUTH_RISK_ASN_LIST", "") or "").strip()
    if not raw:
        return DEFAULT_RISK_ASNS
    if raw.lower() in ("none", "off", "0", "false"):
        return frozenset()
    return frozenset(p.strip().lstrip("ASas") for p in re.split(r"[,;\s]+", raw) if p.strip())


def _configured_allow_asns(env: Mapping[str, str]) -> frozenset[str]:
    raw = str(env.get("AUTH_RISK_ALLOW_ASN_LIST", "") or "").strip()
    if not raw or raw.lower() in ("none", "off", "0", "false"):
        return frozenset()
    return frozenset(p.strip().lstrip("ASas") for p in re.split(r"[,;\s]+", raw) if p.strip())


def _normalize_asn_items(items: Optional[Iterable[str]]) -> set[str]:
    if not items:
        return set()
    out: set[str] = set()
    for raw in items:
        s = str(raw or "").strip().lstrip("ASas").strip()
        if s and s.isdigit():
            out.add(s)
    return out


def _merge_csv(base_raw: str, extra: Optional[Iterable[str]]) -> str:
    parts = [p.strip() for p in re.split(r"[,;\s]+", str(base_raw or "").strip()) if p.strip()]
    seen = set(parts)
    for item in extra or ():
        s = str(item or "").strip()
        if s and s not in seen:
            parts.append(s)
            seen.add(s)
    return ",".join(parts)


def _safe_int(raw: Any, default: int) -> int:
    try:
        return int(str(raw).strip())
    except (TypeError, ValueError):
        return default


# 外部 IP 情报内存缓存（默认不启用，仅配置 IP_RISK_API_URL 后生效）
_EXT_IP_CACHE: dict[str, tuple[float, bool]] = {}
_EXT_IP_CACHE_LOCK = threading.Lock()
_EXT_IP_CACHE_TTL = 600.0


def check_external_ip_intel(
    ip: str,
    *,
    api_url: str,
    timeout_sec: float = 1.5,
) -> Optional[bool]:
    """查询可选的外部 IP 风险情报接口（如 ip-api/自定义反代理 API）。

    约定：api_url 可包含 `{ip}` 占位符，返回 JSON 中 `risk`/`is_proxy`/`proxy`/`hosting`/`vpn`
    任一为 True 即判定风险；网络失败时 fail-open 返回 None，避免影响正常登录。
    """
    ip_obj = _parse_ip(ip)
    if ip_obj is None or not ip_obj.is_global or not api_url:
        return None
    ip_s = str(ip_obj)
    now = time.monotonic()
    with _EXT_IP_CACHE_LOCK:
        cached = _EXT_IP_CACHE.get(ip_s)
        if cached and now - cached[0] < _EXT_IP_CACHE_TTL:
            return cached[1]

    if "{ip}" in api_url:
        url = api_url.replace("{ip}", urllib.parse.quote(ip_s, safe=""))
    else:
        sep = "&" if "?" in api_url else "?"
        url = f"{api_url}{sep}ip={urllib.parse.quote(ip_s, safe='')}"

    try:
        req = urllib.request.Request(url, headers={"Accept": "application/json", "User-Agent": "OpenCELST-Risk/1.0"})
        with urllib.request.urlopen(req, timeout=max(0.3, min(5.0, float(timeout_sec)))) as resp:
            raw = resp.read(16384).decode("utf-8", errors="ignore")
        data = json.loads(raw)
        risky = False
        if isinstance(data, dict):
            for key in ("risk", "is_risk", "is_proxy", "proxy", "hosting", "vpn", "tor"):
                val = data.get(key)
                if val is True:
                    risky = True
                    break
            if not risky and isinstance(data.get("fraud_score"), (int, float)):
                if float(data["fraud_score"]) >= 75.0:
                    risky = True
    except Exception:
        return None

    with _EXT_IP_CACHE_LOCK:
        if len(_EXT_IP_CACHE) > 4096:
            cutoff = now - _EXT_IP_CACHE_TTL
            for k in [k for k, (ts, _) in _EXT_IP_CACHE.items() if ts < cutoff]:
                _EXT_IP_CACHE.pop(k, None)
        _EXT_IP_CACHE[ip_s] = (now, risky)
    return risky


class AuthRiskEngine:
    """线程安全的低内存认证风控引擎（风险 IP + 短时异常行为）。"""

    def __init__(self, *, max_keys: int = 12000) -> None:
        self._lock = threading.Lock()
        self._max_keys = max_keys
        self._logout_ip: dict[str, deque[float]] = {}
        self._logout_user: dict[str, deque[float]] = {}
        self._login_fail_ip: dict[str, deque[float]] = {}
        self._login_fail_acct: dict[str, deque[float]] = {}
        self._ip_users: dict[str, deque[tuple[float, str]]] = {}
        self._auth_velocity_ip: dict[str, deque[float]] = {}
        self._reset_fail_ip: dict[str, deque[float]] = {}
        self._cidr_cache: dict[str, tuple[float, list[ipaddress.IPv4Network | ipaddress.IPv6Network]]] = {}
        rs = _get_rust()
        self._rust = rs.RustAuthRiskEngine(int(max_keys)) if (rs is not None and hasattr(rs, "RustAuthRiskEngine")) else None

    def clear(self) -> None:
        if self._rust is not None:
            self._rust.clear()
        with self._lock:
            self._logout_ip.clear()
            self._logout_user.clear()
            self._login_fail_ip.clear()
            self._login_fail_acct.clear()
            self._ip_users.clear()
            self._auth_velocity_ip.clear()
            self._reset_fail_ip.clear()

    def _prune_dq(self, store: dict[str, deque[float]], key: str, window: float, t: float) -> deque[float]:
        dq = store.get(key)
        if dq is None:
            return deque()
        while dq and t - dq[0] >= window:
            dq.popleft()
        if not dq:
            store.pop(key, None)
        return dq

    def _push_event(self, store: dict[str, deque[float]], key: str, window: float, t: float) -> None:
        if not key:
            return
        dq = store.setdefault(key, deque())
        while dq and t - dq[0] >= window:
            dq.popleft()
        dq.append(t)
        if len(store) > self._max_keys:
            for k in list(store)[: self._max_keys // 4]:
                q = store.get(k)
                if not q or t - q[-1] >= window:
                    store.pop(k, None)

    def _count_events(self, store: dict[str, deque[float]], key: str, window: float, t: float) -> int:
        if not key:
            return 0
        return len(self._prune_dq(store, key, window, t))

    def record_logout(self, ip_hash: str, user_id: str = "", now: Optional[float] = None) -> None:
        if self._rust is not None:
            self._rust.record_logout(ip_hash, user_id, now)
            return
        t = time.monotonic() if now is None else now
        with self._lock:
            self._push_event(self._logout_ip, ip_hash, 600.0, t)
            if user_id:
                self._push_event(self._logout_user, user_id, 600.0, t)

    def record_login_failure(self, ip_hash: str, account_key: str = "", now: Optional[float] = None) -> None:
        if self._rust is not None:
            self._rust.record_login_failure(ip_hash, account_key, now)
            return
        t = time.monotonic() if now is None else now
        with self._lock:
            self._push_event(self._login_fail_ip, ip_hash, 900.0, t)
            if account_key:
                self._push_event(self._login_fail_acct, account_key.lower(), 900.0, t)

    def record_login_success(
        self,
        ip_hash: str,
        user_id: str,
        *,
        verified_human: bool = False,
        account_key: str = "",
        now: Optional[float] = None,
    ) -> None:
        if self._rust is not None:
            self._rust.record_login_success(ip_hash, user_id, bool(verified_human), account_key, now)
            return
        t = time.monotonic() if now is None else now
        with self._lock:
            if ip_hash and user_id:
                dq = self._ip_users.setdefault(ip_hash, deque())
                while dq and t - dq[0][0] >= 900.0:
                    dq.popleft()
                dq.append((t, user_id))
                if len(self._ip_users) > self._max_keys:
                    for k in list(self._ip_users)[: self._max_keys // 4]:
                        q = self._ip_users.get(k)
                        if not q or t - q[-1][0] >= 900.0:
                            self._ip_users.pop(k, None)
            if verified_human:
                self._logout_ip.pop(ip_hash, None)
                self._login_fail_ip.pop(ip_hash, None)
                self._auth_velocity_ip.pop(ip_hash, None)
                if user_id:
                    self._logout_user.pop(user_id, None)
                if account_key:
                    self._login_fail_acct.pop(account_key.lower(), None)

    def record_auth_velocity(self, ip_hash: str, now: Optional[float] = None) -> None:
        if self._rust is not None:
            self._rust.record_auth_velocity(ip_hash, now)
            return
        t = time.monotonic() if now is None else now
        with self._lock:
            self._push_event(self._auth_velocity_ip, ip_hash, 300.0, t)

    def record_reset_failure(self, ip_hash: str, now: Optional[float] = None) -> None:
        if self._rust is not None:
            self._rust.record_reset_failure(ip_hash, now)
            return
        t = time.monotonic() if now is None else now
        with self._lock:
            self._push_event(self._reset_fail_ip, ip_hash, 900.0, t)

    def _load_cidr_file(self, path_str: str) -> list[ipaddress.IPv4Network | ipaddress.IPv6Network]:
        p = Path(path_str)
        try:
            st = p.stat()
        except OSError:
            return []
        with self._lock:
            cached = self._cidr_cache.get(path_str)
            if cached and cached[0] == st.st_mtime:
                return cached[1]
        nets: list[ipaddress.IPv4Network | ipaddress.IPv6Network] = []
        try:
            for line in p.read_text(encoding="utf-8", errors="ignore").splitlines():
                item = line.split("#", 1)[0].strip()
                if not item:
                    continue
                try:
                    nets.append(ipaddress.ip_network(item, strict=False))
                except ValueError:
                    continue
        except OSError:
            return []
        with self._lock:
            self._cidr_cache[path_str] = (st.st_mtime, nets)
        return nets

    def evaluate(
        self,
        ip: str,
        ip_hash: str,
        headers: Mapping[str, str],
        *,
        scene: str = "login",
        user_id: str = "",
        account_key: str = "",
        now: Optional[float] = None,
        env: Optional[Mapping[str, str]] = None,
        external_risk: Optional[bool] = None,
        ip_whitelisted: bool = False,
        user_whitelisted: bool = False,
        extra_allow_ips: Optional[Iterable[str]] = None,
        extra_block_ips: Optional[Iterable[str]] = None,
        extra_allow_asns: Optional[Iterable[str]] = None,
        extra_block_asns: Optional[Iterable[str]] = None,
    ) -> RiskAssessment:
        base_cfg = os.environ if env is None else env
        norm_scene = _normalize_purpose(scene)
        ip_obj = _parse_ip(ip)

        if ip_whitelisted or user_whitelisted:
            req_hv = norm_scene == "register"
            return RiskAssessment(
                score=0,
                level="low",
                require_human_verify=req_hv,
                reasons=(),
                is_risk_ip=False,
                is_behavioral_anomaly=False,
                summary="注册前请完成人机验证和 4 位图形验证码" if req_hv else "",
            )

        eff_cfg: dict[str, str] = dict(base_cfg)
        allow_cidr_file = str(eff_cfg.get("AUTH_RISK_ALLOW_CIDR_FILE", "") or "").strip()
        allow_cidr_hit = bool(
            allow_cidr_file
            and ip_obj is not None
            and _ip_in_networks(ip_obj, self._load_cidr_file(allow_cidr_file))
        )
        allow_extras: list[str] = [str(x).strip() for x in (extra_allow_ips or ()) if str(x).strip()]
        if allow_cidr_hit and ip_obj is not None:
            allow_extras.append(str(ip_obj))
        if allow_extras:
            eff_cfg["AUTH_RISK_IP_ALLOWLIST"] = _merge_csv(
                eff_cfg.get("AUTH_RISK_IP_ALLOWLIST", ""),
                allow_extras,
            )
        if extra_block_ips:
            eff_cfg["AUTH_RISK_IP_BLOCKLIST"] = _merge_csv(
                eff_cfg.get("AUTH_RISK_IP_BLOCKLIST", ""),
                extra_block_ips,
            )

        eff_risk_asns = (
            set(_configured_risk_asns(eff_cfg)) | _normalize_asn_items(extra_block_asns)
        ) - (
            set(_configured_allow_asns(eff_cfg)) | _normalize_asn_items(extra_allow_asns)
        )
        eff_cfg["AUTH_RISK_ASN_LIST"] = ",".join(sorted(eff_risk_asns)) if eff_risk_asns else "none"
        cfg = eff_cfg

        if self._rust is not None:
            hdr_pairs = [(str(k), str(v or "")) for k, v in (headers or {}).items()]
            env_pairs = [
                (k, str(cfg.get(k, "") or ""))
                for k in (
                    "AUTH_RISK_IP_ALLOWLIST",
                    "AUTH_RISK_IP_BLOCKLIST",
                    "AUTH_RISK_ASN_LIST",
                    "AUTH_RISK_CIDR_FILE",
                    "AUTH_ANOMALY_LOGOUT_IP_LIMIT",
                    "AUTH_ANOMALY_LOGOUT_USER_LIMIT",
                    "AUTH_RISK_SCORE_THRESHOLD",
                )
            ]
            score, level, req_hv, reasons, is_risk_ip, is_beh, summary = self._rust.evaluate(
                str(ip or ""),
                str(ip_hash or ""),
                hdr_pairs,
                str(scene or "login"),
                str(user_id or ""),
                str(account_key or ""),
                now,
                env_pairs,
                external_risk,
            )
            summary_str = str(summary)
            if summary_str.startswith("检测到检测到"):
                summary_str = summary_str[len("检测到"):]
            return RiskAssessment(
                score=int(score),
                level=str(level),
                require_human_verify=bool(req_hv),
                reasons=tuple(str(r) for r in reasons),
                is_risk_ip=bool(is_risk_ip),
                is_behavioral_anomaly=bool(is_beh),
                summary=summary_str,
            )
        t = time.monotonic() if now is None else now
        reasons: list[str] = []
        score = 0
        is_risk_ip = False
        is_behavioral_anomaly = False

        ip_obj = _parse_ip(ip)
        allow_nets = _parse_networks(cfg.get("AUTH_RISK_IP_ALLOWLIST", ""))
        block_nets = _parse_networks(cfg.get("AUTH_RISK_IP_BLOCKLIST", ""))
        in_allowlist = _ip_in_networks(ip_obj, allow_nets)

        if not in_allowlist:
            # 1) 显式黑名单
            if _ip_in_networks(ip_obj, block_nets):
                score += 100
                reasons.append("ip_blocklist")
                is_risk_ip = True

            # 2) Cloudflare 边缘风险信号（Tor / Threat Score / ASN）
            cf_country = _get_header_ci(headers, "cf-ipcountry").upper()
            if cf_country == "T1":
                score += 70
                reasons.append("tor_exit_node")
                is_risk_ip = True

            cf_threat_raw = _get_header_ci(headers, "cf-threat-score")
            if cf_threat_raw:
                threat_score = _safe_int(cf_threat_raw, 0)
                if threat_score >= 15:
                    score += 45
                    reasons.append("cf_threat_score")
                    is_risk_ip = True
                elif threat_score >= 5:
                    score += 20
                    reasons.append("cf_threat_score")

            asn_raw = (
                _get_header_ci(headers, "cf-ipasn")
                or _get_header_ci(headers, "x-client-asn")
            ).lstrip("ASas").strip()
            if asn_raw and asn_raw in _configured_risk_asns(cfg):
                score += 45
                reasons.append("datacenter_asn")
                is_risk_ip = True

            # 3) 多层代理头特征
            has_proxy_hdr = any(
                bool(_get_header_ci(headers, h))
                for h in ("via", "forwarded", "proxy-connection", "x-proxy-id")
            )
            if not has_proxy_hdr:
                xff_raw = _get_header_ci(headers, "x-forwarded-for")
                if xff_raw:
                    public_hops: list[str] = []
                    for hop in xff_raw.split(","):
                        hop_obj = _parse_ip(hop.strip())
                        if hop_obj is not None and hop_obj.is_global:
                            hop_s = str(hop_obj)
                            if hop_s not in public_hops:
                                public_hops.append(hop_s)
                    if len(public_hops) >= 3:
                        has_proxy_hdr = True
            if has_proxy_hdr:
                score += 35
                reasons.append("proxy_headers")
                is_risk_ip = True

            # 4) 异常脚本 / 自动化浏览器 UA（豁免 OpenCELST / Dart 原生客户端）
            ua = _get_header_ci(headers, "user-agent")
            is_native_client = ("OpenCELST/" in ua) or ("Dart/" in ua)
            if not is_native_client:
                if ua and _BOT_UA_RE.search(ua):
                    score += 45
                    reasons.append("suspicious_ua")
                    is_risk_ip = True
                elif not ua and ip_obj is not None and ip_obj.is_global:
                    # 裸缺失 UA 作为叠加信号（单独出现不误拦精简客户端，叠加代理/评分/异常即触发）
                    score += 25
                    reasons.append("suspicious_ua")

            # 5) 自定义风险网段文件
            cidr_file = str(cfg.get("AUTH_RISK_CIDR_FILE", "") or "").strip()
            if cidr_file and ip_obj is not None:
                if _ip_in_networks(ip_obj, self._load_cidr_file(cidr_file)):
                    score += 60
                    reasons.append("risk_cidr_list")
                    is_risk_ip = True

            # 6) 可选外部 IP 风险情报结果
            if external_risk is True:
                score += 55
                reasons.append("external_ip_intel")
                is_risk_ip = True

        # 7) 异常行为检测（即使 IP 在白名单中仍检测行为异常）
        logout_ip_limit = max(1, _safe_int(cfg.get("AUTH_ANOMALY_LOGOUT_IP_LIMIT", 3), 3))
        logout_user_limit = max(1, _safe_int(cfg.get("AUTH_ANOMALY_LOGOUT_USER_LIMIT", 2), 2))
        with self._lock:
            logout_ip_cnt = self._count_events(self._logout_ip, ip_hash, 600.0, t)
            logout_user_cnt = self._count_events(self._logout_user, user_id, 600.0, t) if user_id else 0
            fail_ip_cnt = self._count_events(self._login_fail_ip, ip_hash, 900.0, t)
            fail_acct_cnt = (
                self._count_events(self._login_fail_acct, account_key.lower(), 900.0, t)
                if account_key
                else 0
            )
            vel_cnt = self._count_events(self._auth_velocity_ip, ip_hash, 300.0, t)
            reset_cnt = self._count_events(self._reset_fail_ip, ip_hash, 900.0, t)
            distinct_users = 0
            dq_u = self._ip_users.get(ip_hash)
            if dq_u:
                while dq_u and t - dq_u[0][0] >= 900.0:
                    dq_u.popleft()
                if not dq_u:
                    self._ip_users.pop(ip_hash, None)
                else:
                    distinct_users = len({u for _, u in dq_u})

        if logout_ip_cnt >= logout_ip_limit or logout_user_cnt >= logout_user_limit:
            score += 50
            reasons.append("frequent_logout")
            is_behavioral_anomaly = True
        if fail_ip_cnt >= 3 or fail_acct_cnt >= 2:
            score += 45
            reasons.append("login_failures")
            is_behavioral_anomaly = True
        if distinct_users >= 3:
            score += 45
            reasons.append("multi_account_switch")
            is_behavioral_anomaly = True
        if vel_cnt >= 6:
            score += 40
            reasons.append("high_auth_velocity")
            is_behavioral_anomaly = True
        if reset_cnt >= 2:
            score += 45
            reasons.append("password_reset_abuse")
            is_behavioral_anomaly = True

        threshold = max(1, _safe_int(cfg.get("AUTH_RISK_SCORE_THRESHOLD", 40), 40))
        norm_scene = _normalize_purpose(scene)
        require_hv = (norm_scene == "register") or (score >= threshold)

        if score >= 70:
            level = "high"
        elif score >= threshold:
            level = "medium"
        else:
            level = "low"

        if not require_hv:
            summary = ""
        elif norm_scene == "register" and not reasons:
            summary = "注册前请完成人机验证和 4 位图形验证码"
        elif reasons:
            primary_label = REASON_LABELS.get(reasons[0], "异常网络或操作")
            summary = (
                f"{primary_label}，请先完成人机验证"
                if primary_label.startswith("检测到")
                else f"检测到{primary_label}，请先完成人机验证"
            )
        else:
            summary = "检测到当前网络或操作存在风险，请先完成人机验证"

        return RiskAssessment(
            score=score,
            level=level,
            require_human_verify=require_hv,
            reasons=tuple(reasons),
            is_risk_ip=is_risk_ip,
            is_behavioral_anomaly=is_behavioral_anomaly,
            summary=summary,
        )
