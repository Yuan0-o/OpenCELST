#!/usr/bin/env python3
"""Optional Rust native accelerator loader for OpenCELST.

Loads the compiled PyO3 `abi3-py310` extension (`opencelst_native`) when present
and not disabled via `OPENCELST_DISABLE_RUST=1`. Always degrades cleanly to pure
Python if the shared library is missing or incompatible.
"""
from __future__ import annotations

import importlib.util
import os
import sys
from pathlib import Path
from typing import Any, Optional

_SERVER_DIR = Path(__file__).resolve().parent
_ROOT_DIR = _SERVER_DIR.parent

RUST: Optional[Any] = None
HAS_RUST_NATIVE: bool = False
RUST_LOAD_SOURCE: str = "disabled"


def _is_disabled() -> bool:
    return os.environ.get("OPENCELST_DISABLE_RUST", "").strip().lower() in ("1", "true", "yes")


def _load_from_path(so_path: Path) -> Optional[Any]:
    if not so_path.is_file():
        return None
    try:
        spec = importlib.util.spec_from_file_location("opencelst_native", str(so_path))
        if spec is None or spec.loader is None:
            return None
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        # Smoke-check exported metadata
        _ = mod.version()
        return mod
    except Exception:
        return None


def _candidate_paths() -> list[Path]:
    return [
        _SERVER_DIR / "opencelst_native.abi3.so",
        _SERVER_DIR / "opencelst_native.so",
        _SERVER_DIR / "opencelst_native.pyd",
        _SERVER_DIR / "opencelst_native.dylib",
        _ROOT_DIR / "rust" / "target" / "release" / "libopencelst_native.so",
        _ROOT_DIR / "rust" / "target" / "release" / "opencelst_native.dll",
        _ROOT_DIR / "rust" / "target" / "release" / "libopencelst_native.dylib",
    ]


def reload_rust_native() -> Optional[Any]:
    """(Re-)load the native Rust extension and update module globals."""
    global RUST, HAS_RUST_NATIVE, RUST_LOAD_SOURCE

    if _is_disabled():
        RUST = None
        HAS_RUST_NATIVE = False
        RUST_LOAD_SOURCE = "disabled"
        return None

    for candidate in _candidate_paths():
        mod = _load_from_path(candidate)
        if mod is not None:
            RUST = mod
            HAS_RUST_NATIVE = True
            RUST_LOAD_SOURCE = str(candidate)
            return mod

    try:
        if "opencelst_native" in sys.modules:
            mod = sys.modules["opencelst_native"]
        else:
            import opencelst_native as mod  # type: ignore
        _ = mod.version()
        RUST = mod
        HAS_RUST_NATIVE = True
        RUST_LOAD_SOURCE = "site-packages"
        return mod
    except Exception:
        RUST = None
        HAS_RUST_NATIVE = False
        RUST_LOAD_SOURCE = "unavailable"
        return None


def rust_health_info() -> dict[str, Any]:
    if not HAS_RUST_NATIVE or RUST is None:
        return {
            "enabled": False,
            "version": None,
            "modules": [],
        }
    try:
        info: dict[str, Any] = {
            "enabled": True,
            "version": str(RUST.version()),
            "modules": list(RUST.enabled_modules()),
        }
        build_fn = getattr(RUST, "build_info", None)
        if callable(build_fn):
            info["build"] = dict(build_fn())
        stats_fn = getattr(RUST, "telemetry_snapshot", None)
        if callable(stats_fn):
            info["stats"] = dict(stats_fn())
        return info
    except Exception:
        return {
            "enabled": False,
            "version": None,
            "modules": [],
        }


reload_rust_native()
