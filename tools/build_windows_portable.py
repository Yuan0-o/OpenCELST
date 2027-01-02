#!/usr/bin/env python3
"""Build a single-file portable Windows executable (USB-drive ready, no ZIP).

Packages `build/windows/x64/runner/Release/` into a self-extracting NSIS single
`.exe` that extracts to a per-run temp directory while keeping ALL user data
(`OPENCELST_PORTABLE=1`, `OPENCELST_DATA_DIR=$EXEDIR\\OpenCELST_Data`) strictly
inside a folder alongside the `.exe` on the USB drive.
"""
from __future__ import annotations

import argparse
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Optional

NSIS_TEMPLATE = r'''
Unicode true
Name "OpenCELST Portable"
OutFile "{out_exe}"
{icon_line}RequestExecutionLevel user
SilentInstall silent
AutoCloseWindow true
SetCompressor /SOLID lzma

Section "Run"
  StrCpy $0 "$EXEDIR\OpenCELST_Data"
  CreateDirectory "$0"
  CreateDirectory "$0\AppData\Roaming"
  CreateDirectory "$0\AppData\Local"
  CreateDirectory "$0\WebView2"
  System::Call 'Kernel32::SetEnvironmentVariableW(w "OPENCELST_PORTABLE", w "1")'
  System::Call 'Kernel32::SetEnvironmentVariableW(w "OPENCELST_DATA_DIR", w "$0")'
  System::Call 'Kernel32::SetEnvironmentVariableW(w "USERPROFILE", w "$0")'
  System::Call 'Kernel32::SetEnvironmentVariableW(w "APPDATA", w "$0\AppData\Roaming")'
  System::Call 'Kernel32::SetEnvironmentVariableW(w "LOCALAPPDATA", w "$0\AppData\Local")'
  System::Call 'Kernel32::SetEnvironmentVariableW(w "WEBVIEW2_USER_DATA_FOLDER", w "$0\WebView2")'

  StrCpy $1 "$TEMP\OpenCELST_Portable_{tag}"
  SetOutPath "$1"
  File /r "{release_dir}\*.*"
  ExecWait '"$1\opencelst.exe" $CMDLINE'
  RMDir /r "$1"
SectionEnd
'''


def _resolve_makensis(explicit: str = "") -> str:
    candidates: list[str] = []
    if explicit.strip():
        candidates.append(explicit.strip())
    found = shutil.which("makensis")
    if found:
        candidates.append(found)
    candidates.extend([
        r"C:\Program Files (x86)\NSIS\makensis.exe",
        r"C:\Program Files\NSIS\makensis.exe",
    ])
    for cand in candidates:
        if cand and Path(cand).is_file():
            return cand
    return ""


def build_portable_exe(
    release_dir: Path,
    out_exe: Path,
    tag: str = "app",
    *,
    makensis: str = "",
    icon: Optional[Path] = None,
) -> Path:
    makensis_bin = _resolve_makensis(makensis)
    if not makensis_bin:
        raise RuntimeError("makensis (NSIS) not found in PATH or standard Program Files directories")
    if not release_dir.is_dir():
        raise FileNotFoundError(f"Release directory not found: {release_dir}")
    out_exe.parent.mkdir(parents=True, exist_ok=True)
    icon_line = ""
    if icon is not None and icon.is_file():
        icon_line = f'Icon "{icon.resolve()}"\n'
    script = NSIS_TEMPLATE.format(
        out_exe=str(out_exe.resolve()),
        release_dir=str(release_dir.resolve()),
        tag=tag.replace("-", "_").replace(".", "_"),
        icon_line=icon_line,
    )
    with tempfile.NamedTemporaryFile("w", suffix=".nsi", encoding="utf-8", delete=False) as tf:
        tf.write(script)
        nsi_path = Path(tf.name)
    try:
        subprocess.run([makensis_bin, str(nsi_path)], check=True)
    finally:
        nsi_path.unlink(missing_ok=True)
    if not out_exe.is_file():
        raise RuntimeError(f"Portable EXE was not produced: {out_exe}")
    return out_exe


def main() -> int:
    ap = argparse.ArgumentParser(description="Build single-file portable Windows OpenCELST .exe")
    ap.add_argument("--release-dir", default="build/windows/x64/runner/Release")
    ap.add_argument("--out", required=True, help="Output .exe path")
    ap.add_argument("--tag", default="v1")
    ap.add_argument("--makensis", default="", help="Optional explicit path to makensis.exe")
    ap.add_argument("--icon", default="", help="Optional .ico file path for the portable executable")
    args = ap.parse_args()
    icon_path = Path(args.icon) if args.icon.strip() else None
    out = build_portable_exe(
        Path(args.release_dir),
        Path(args.out),
        tag=args.tag,
        makensis=args.makensis,
        icon=icon_path,
    )
    print(f"[portable] Built {out} ({out.stat().st_size:,} bytes)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
