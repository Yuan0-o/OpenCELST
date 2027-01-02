#!/usr/bin/env python3
"""Assemble and pack a self-contained single-file Linux x86_64 AppImage for OpenCELST.

Bundles:
  - Flutter Linux release bundle (`opencelst`, `data/`, `lib/`) under `usr/bin/`
  - `libmpv` (and symlink `libmpv.so -> <soname>`) under `usr/lib/`
  - Core GStreamer 1.0 audio plugins and `gst-plugin-scanner`
  - Fallback `ffmpeg` binary under `usr/libexec/opencelst-bin/` (host PATH takes priority)
  - Non-excluded transitive `.so` dependencies discovered via `ldd` BFS

Uses `$ORIGIN` RPATH patching via `patchelf` rather than exporting `LD_LIBRARY_PATH`,
so child host tools (`parecord`, `pactl`, `zenity`, `kdialog`, etc.) keep a clean linker env.
"""
from __future__ import annotations

import argparse
import collections
import fnmatch
import json
import os
import re
import shutil
import stat
import struct
import subprocess
import sys
import tempfile
import time
import urllib.request
import xml.etree.ElementTree as ET
import zlib
from pathlib import Path

DEFAULT_APP_ID = "cv.opencelst.app"
DEFAULT_APP_NAME = "OpenCELST"
DEFAULT_VERSION = "0.0.1"
DEFAULT_BUILD_NUMBER = 1
_PUBSPEC_VERSION_RE = re.compile(r"^version:\s*([0-9A-Za-z._-]+)", re.MULTILINE)
_PUBSPEC_BUILD_RE = re.compile(r"^version:\s*[0-9A-Za-z._-]+\+(\d+)", re.MULTILINE)
APPIMAGETOOL_URL = (
    "https://github.com/AppImage/appimagetool/releases/download/continuous/"
    "appimagetool-x86_64.AppImage"
)

# Core GStreamer 1.0 plugins needed for audioplayers_linux MP3/WAV/stream playback.
GST_AUDIO_PLUGINS = (
    "libgstcoreelements.so",
    "libgstapp.so",
    "libgstplayback.so",
    "libgsttypefindfunctions.so",
    "libgstaudioconvert.so",
    "libgstaudioresample.so",
    "libgstvolume.so",
    "libgstwavparse.so",
    "libgstaudioparsers.so",
    "libgstmpg123.so",
    "libgstmad.so",
    "libgstlibav.so",
    "libgstautodetect.so",
    "libgstpulseaudio.so",
    "libgstalsa.so",
    "libgstgio.so",
)

CORE_GST_REQUIRED = (
    "libgstcoreelements.so",
    "libgstapp.so",
    "libgstplayback.so",
    "libgstaudioconvert.so",
    "libgstaudioresample.so",
)

GST_PLUGIN_DIRS = (
    "/usr/lib/x86_64-linux-gnu/gstreamer-1.0",
    "/usr/lib64/gstreamer-1.0",
    "/usr/lib/gstreamer-1.0",
)

GST_SCANNER_CANDIDATES = (
    "/usr/lib/x86_64-linux-gnu/gstreamer1.0/gstreamer-1.0/gst-plugin-scanner",
    "/usr/libexec/gstreamer-1.0/gst-plugin-scanner",
    "/usr/lib/gstreamer-1.0/gst-plugin-scanner",
)

# Standard AppImage excludelist patterns: core OS, libc, GPU/X11/Wayland, GTK3/GLib,
# TLS/crypto, and host audio daemon client bridges.
# Multimedia libraries (libmpv*, libav*, libsw*, libgst*, libmpg123*, libxml2*, libass*,
# libplacebo*, libarchive*, libjack*, etc.) are intentionally NOT excluded.
EXCLUDE_LIB_PATTERNS = (
    # glibc / dynamic loader
    "ld-linux*",
    "libc.so.*",
    "libm.so.*",
    "libdl.so.*",
    "libpthread.so.*",
    "librt.so.*",
    "libresolv.so.*",
    "libnsl.so.*",
    "libutil.so.*",
    "libanl.so.*",
    "libmvec.so.*",
    "libcrypt.so.*",
    "libBrokenLocale.so.*",
    "libnss_*.so.*",
    "libthread_db.so.*",
    # GCC / C++ runtime
    "libgcc_s.so.*",
    "libstdc++.so.*",
    # GPU / Display / X11 / Wayland
    "libGL.so.*",
    "libGLX.so.*",
    "libGLdispatch.so.*",
    "libEGL.so.*",
    "libGLESv*.so.*",
    "libOpenGL.so.*",
    "libdrm*.so.*",
    "libgbm.so.*",
    "libglapi.so.*",
    "libvulkan.so.*",
    "libvdpau.so.*",
    "libX11*.so.*",
    "libXext.so.*",
    "libXrender.so.*",
    "libXrandr.so.*",
    "libXfixes.so.*",
    "libXdamage.so.*",
    "libXcomposite.so.*",
    "libXcursor.so.*",
    "libXi.so.*",
    "libXinerama.so.*",
    "libXau.so.*",
    "libXdmcp.so.*",
    "libXss.so.*",
    "libXtst.so.*",
    "libXv.so.*",
    "libxcb*.so.*",
    "libwayland-*.so.*",
    "libxkbcommon*.so.*",
    "libICE.so.*",
    "libSM.so.*",
    # GTK3 / GLib / Desktop / Fonts / DBus / System
    "libglib-2.0.so.*",
    "libgobject-2.0.so.*",
    "libgio-2.0.so.*",
    "libgmodule-2.0.so.*",
    "libgthread-2.0.so.*",
    "libgtk-3.so.*",
    "libgdk-3.so.*",
    "libgdk_pixbuf-2.0.so.*",
    "libatk*.so.*",
    "libatspi.so.*",
    "libcairo*.so.*",
    "libpango*.so.*",
    "libharfbuzz*.so.*",
    "libfontconfig.so.*",
    "libfreetype.so.*",
    "libepoxy.so.*",
    "libfribidi.so.*",
    "libthai.so.*",
    "libdatrie.so.*",
    "libpixman-1.so.*",
    "libpng16.so.*",
    "libexpat.so.*",
    "libffi.so.*",
    "libpcre*.so.*",
    "libz.so.*",
    "liblzma.so.*",
    "libbz2.so.*",
    "libzstd.so.*",
    "libmount.so.*",
    "libblkid.so.*",
    "libuuid.so.*",
    "libselinux.so.*",
    "libdbus-1.so.*",
    "libsystemd.so.*",
    "libudev.so.*",
    "libcap.so.*",
    "libgcrypt.so.*",
    "libgpg-error.so.*",
    "libcom_err.so.*",
    "libkeyutils.so.*",
    "libkrb5*.so.*",
    "libk5crypto.so.*",
    "libgssapi_krb5.so.*",
    "libssl.so.*",
    "libcrypto.so.*",
    "libgnutls.so.*",
    "libp11-kit.so.*",
    "libtasn1.so.*",
    "libnettle.so.*",
    "libhogweed.so.*",
    "libgmp.so.*",
    # Host audio daemon bridges
    "libasound.so.*",
    "libpulse.so.*",
    "libpulse-simple.so.*",
    "libpipewire-*.so.*",
)

_LDD_LINE_RE = re.compile(r"^\s*([^\s]+)\s*=>\s*([^\s]+)\s*\(0x[0-9a-fA-F]+\)")
_LDD_ABS_RE = re.compile(r"^\s*(/[^\s]+)\s*\(0x[0-9a-fA-F]+\)")


def should_exclude_library(soname: str) -> bool:
    """Return True if a shared library SONAME belongs on the AppImage excludelist."""
    name = os.path.basename(soname.strip())
    if not name:
        return True
    for pat in EXCLUDE_LIB_PATTERNS:
        if fnmatch.fnmatchcase(name, pat):
            return True
    return False


def _is_elf(path: Path) -> bool:
    try:
        if not path.is_file() or path.is_symlink():
            return False
        with path.open("rb") as f:
            return f.read(4) == b"\x7fELF"
    except OSError:
        return False


def _run_ldd(binary: Path, env: dict[str, str] | None = None) -> tuple[dict[str, str], list[str]]:
    """Run ldd on an ELF file and return (resolved {soname: real_path}, missing_sonames)."""
    resolved: dict[str, str] = {}
    missing: list[str] = []
    if not shutil.which("ldd"):
        return resolved, missing
    proc = subprocess.run(
        ["ldd", str(binary)],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        env=env,
        check=False,
    )
    for line in proc.stdout.splitlines():
        if "not found" in line:
            parts = line.strip().split()
            if parts:
                missing.append(parts[0])
            continue
        m = _LDD_LINE_RE.match(line)
        if m:
            soname, target = m.group(1), m.group(2)
            if target and os.path.exists(target):
                resolved[soname] = target
            continue
        m_abs = _LDD_ABS_RE.match(line)
        if m_abs:
            target = m_abs.group(1)
            if os.path.exists(target):
                resolved[os.path.basename(target)] = target
    return resolved, missing


def _find_libmpv() -> tuple[str, Path] | None:
    """Locate libmpv.so.1 or libmpv.so.2 on the build host."""
    candidates: list[tuple[str, Path]] = []
    if shutil.which("ldconfig"):
        proc = subprocess.run(
            ["ldconfig", "-p"],
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
            check=False,
        )
        for line in proc.stdout.splitlines():
            m = re.match(r"^\s*(libmpv\.so\.[12])\s+\([^)]*x86-64[^)]*\)\s*=>\s*(\S+)", line)
            if not m:
                m = re.match(r"^\s*(libmpv\.so\.[12])\s+\([^)]*\)\s*=>\s*(\S+)", line)
            if m:
                p = Path(m.group(2))
                if p.exists():
                    candidates.append((m.group(1), p.resolve()))

    if not candidates:
        for base in (Path("/usr/lib/x86_64-linux-gnu"), Path("/usr/lib64"), Path("/usr/lib")):
            for soname in ("libmpv.so.1", "libmpv.so.2"):
                p = base / soname
                if p.exists():
                    candidates.append((soname, p.resolve()))

    # Prefer libmpv.so.1 when both exist (matches Ubuntu 22.04 media_kit_video_plugin linkage).
    for preferred in ("libmpv.so.1", "libmpv.so.2"):
        for soname, real_path in candidates:
            if soname == preferred:
                return soname, real_path
    return candidates[0] if candidates else None


def _copy_file_deref(src: Path, dst: Path, executable: bool = False) -> None:
    dst.parent.mkdir(parents=True, exist_ok=True)
    if dst.exists() or dst.is_symlink():
        dst.unlink()
    shutil.copy2(src.resolve(), dst)
    mode = dst.stat().st_mode
    if executable:
        dst.chmod(mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH | stat.S_IRUSR | stat.S_IRGRP | stat.S_IROTH)
    else:
        dst.chmod(mode | stat.S_IRUSR | stat.S_IRGRP | stat.S_IROTH)


def _generate_fallback_png(size: int = 256) -> bytes:
    """Generate a valid RGBA PNG icon using only Python stdlib (`struct` + `zlib`)."""
    width = height = size
    # Clean deep-blue rounded square feel using simple pixel math (no PIL needed).
    rows = bytearray()
    bg = (15, 76, 129, 255)
    accent = (240, 248, 255, 255)
    bar_w = max(8, size // 12)
    cy = size // 2
    for y in range(height):
        rows.append(0)  # filter type 0 (None)
        for x in range(width):
            # Subtle inner ring / equaliser glyph representing speech & audio.
            dx = abs(x - size // 2)
            dy = abs(y - cy)
            in_left = abs(x - int(size * 0.32)) <= bar_w // 2 and dy <= int(size * 0.16)
            in_mid = dx <= bar_w // 2 and dy <= int(size * 0.28)
            in_right = abs(x - int(size * 0.68)) <= bar_w // 2 and dy <= int(size * 0.20)
            if in_left or in_mid or in_right:
                rows.extend(accent)
            else:
                rows.extend(bg)

    def _chunk(ctype: bytes, data: bytes) -> bytes:
        crc = zlib.crc32(ctype + data) & 0xFFFFFFFF
        return struct.pack(">I", len(data)) + ctype + data + struct.pack(">I", crc)

    ihdr = struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0)
    idat = zlib.compress(bytes(rows), level=6)
    return b"\x89PNG\r\n\x1a\n" + _chunk(b"IHDR", ihdr) + _chunk(b"IDAT", idat) + _chunk(b"IEND", b"")


def _install_icon(root: Path, appdir: Path, app_id: str) -> None:
    candidates = (
        root / "linux" / "runner" / "resources" / "app_icon.png",
        root / "assets" / "brand" / "logo-square.png",
        root / "assets" / "brand" / "logo.png",
    )
    chosen = next((p for p in candidates if p.is_file()), None)

    root_icon = appdir / f"{app_id}.png"
    hicolor_dir = appdir / "usr" / "share" / "icons" / "hicolor"
    hicolor_256 = hicolor_dir / "256x256" / "apps" / f"{app_id}.png"
    hicolor_256.parent.mkdir(parents=True, exist_ok=True)

    if chosen is not None:
        _copy_file_deref(chosen, root_icon)
        _copy_file_deref(chosen, hicolor_256)
        print(f"[icon] Using {chosen.relative_to(root)}")
    else:
        png_bytes = _generate_fallback_png(256)
        root_icon.write_bytes(png_bytes)
        hicolor_256.write_bytes(png_bytes)
        print("[icon] Generated fallback 256x256 PNG icon")

    src_hicolor = root / "linux" / "packaging" / "icons" / "hicolor"
    if src_hicolor.is_dir():
        for png in src_hicolor.rglob("*.png"):
            rel = png.relative_to(src_hicolor)
            _copy_file_deref(png, hicolor_dir / rel)
        print(f"[icon] Copied hicolor icon set from {src_hicolor.relative_to(root)}")

    dir_icon = appdir / ".DirIcon"
    if dir_icon.exists() or dir_icon.is_symlink():
        dir_icon.unlink()
    dir_icon.symlink_to(f"{app_id}.png")


def _write_desktop_entry(
    root: Path,
    appdir: Path,
    app_id: str,
    app_name: str,
    version: str,
    build_number: int,
) -> Path:
    src_desktop = root / "linux" / "packaging" / f"{app_id}.desktop"
    if src_desktop.is_file():
        lines = src_desktop.read_text(encoding="utf-8").splitlines()
        out_lines: list[str] = []
        seen_exec = seen_icon = seen_wm = seen_ver = seen_vc = False
        for line in lines:
            if line.startswith("Exec="):
                out_lines.append("Exec=opencelst")
                seen_exec = True
            elif line.startswith("Icon="):
                out_lines.append(f"Icon={app_id}")
                seen_icon = True
            elif line.startswith("StartupWMClass="):
                out_lines.append("StartupWMClass=opencelst")
                seen_wm = True
            elif line.startswith("X-AppImage-Version="):
                out_lines.append(f"X-AppImage-Version={version}")
                seen_ver = True
            elif line.startswith("X-OpenCELST-VersionCode="):
                out_lines.append(f"X-OpenCELST-VersionCode={build_number}")
                seen_vc = True
            else:
                out_lines.append(line)
        if not seen_exec:
            out_lines.append("Exec=opencelst")
        if not seen_icon:
            out_lines.append(f"Icon={app_id}")
        if not seen_wm:
            out_lines.append("StartupWMClass=opencelst")
        if not seen_ver:
            out_lines.append(f"X-AppImage-Version={version}")
        if not seen_vc:
            out_lines.append(f"X-OpenCELST-VersionCode={build_number}")
        content = "\n".join(out_lines).rstrip() + "\n"
    else:
        content = (
            "[Desktop Entry]\n"
            "Type=Application\n"
            f"Name={app_name}\n"
            "GenericName=CELST Exam Simulator\n"
            "Comment=Open-source Guangdong CELST English listening and speaking exam simulator\n"
            "Exec=opencelst\n"
            f"Icon={app_id}\n"
            "Terminal=false\n"
            "Categories=Education;Languages;\n"
            "StartupWMClass=opencelst\n"
            f"X-AppImage-Version={version}\n"
            f"X-OpenCELST-VersionCode={build_number}\n"
        )

    root_desktop = appdir / f"{app_id}.desktop"
    apps_desktop = appdir / "usr" / "share" / "applications" / f"{app_id}.desktop"
    apps_desktop.parent.mkdir(parents=True, exist_ok=True)
    root_desktop.write_text(content, encoding="utf-8")
    apps_desktop.write_text(content, encoding="utf-8")

    validator = shutil.which("desktop-file-validate")
    if validator:
        proc = subprocess.run(
            [validator, str(root_desktop)],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            check=False,
        )
        if proc.returncode != 0:
            print(f"[desktop] Warning: desktop-file-validate returned {proc.returncode}: {proc.stdout} {proc.stderr}")
        else:
            print(f"[desktop] Validated {root_desktop.name}")
    return root_desktop


def _write_appdata_xml(
    appdir: Path,
    app_id: str,
    app_name: str,
    version: str,
    build_number: int,
) -> Path:
    metainfo_path = appdir / "usr" / "share" / "metainfo" / f"{app_id}.appdata.xml"
    metainfo_path.parent.mkdir(parents=True, exist_ok=True)

    root_el = ET.Element("component", {"type": "desktop-application"})
    ET.SubElement(root_el, "id").text = app_id
    ET.SubElement(root_el, "name").text = app_name
    ET.SubElement(root_el, "summary").text = "Open-source Guangdong CELST English listening and speaking exam simulator"
    ET.SubElement(root_el, "metadata_license").text = "MIT"
    ET.SubElement(root_el, "project_license").text = "MIT"
    desc = ET.SubElement(root_el, "description")
    ET.SubElement(desc, "p").text = (
        "OpenCELST is an open-source simulator and practice client for the Guangdong "
        "College Entrance Examination English Listening and Speaking Test (CELST). "
        "Distributed as a single self-contained AppImage for mainstream x86_64 Linux systems."
    )
    ET.SubElement(root_el, "launchable", {"type": "desktop-id"}).text = f"{app_id}.desktop"
    url_el = ET.SubElement(root_el, "url", {"type": "homepage"})
    url_el.text = "https://github.com/Yuan0-o/OpenCELST"
    releases = ET.SubElement(root_el, "releases")
    ET.SubElement(releases, "release", {"version": version, "date": "2027-01-01"})
    custom = ET.SubElement(root_el, "custom")
    vc_el = ET.SubElement(custom, "value", {"key": "opencelst::versionCode"})
    vc_el.text = str(build_number)

    ET.indent(root_el, space="  ")
    xml_text = '<?xml version="1.0" encoding="UTF-8"?>\n' + ET.tostring(root_el, encoding="unicode") + "\n"
    metainfo_path.write_text(xml_text, encoding="utf-8")
    return metainfo_path


def _write_build_meta(appdir: Path, app_id: str, version: str, build_number: int) -> Path:
    meta_path = appdir / "usr" / "share" / "opencelst" / "build-meta.json"
    meta_path.parent.mkdir(parents=True, exist_ok=True)
    meta_path.write_text(
        json.dumps(
            {
                "app_id": app_id,
                "version": version,
                "version_code": build_number,
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    return meta_path


def _write_apprun(appdir: Path, libmpv_soname: str | None) -> Path:
    mpv_export = (
        f'if [ -f "${{HERE}}/usr/lib/{libmpv_soname}" ]; then\n'
        f'  export OPENCELST_LIBMPV="${{HERE}}/usr/lib/{libmpv_soname}"\n'
        "fi\n"
        if libmpv_soname
        else ""
    )

    script = (
        "#!/bin/sh\n"
        "set -e\n"
        'HERE="$(dirname "$(readlink -f "$0")")"\n'
        "\n"
        "# Portable USB mode: keep all user data beside the AppImage.\n"
        'PORTABLE_ROOT=""\n'
        'if [ "${OPENCELST_PORTABLE:-}" != "0" ] && [ -n "${APPIMAGE:-}" ]; then\n'
        '  APPIMAGE_DIR="$(dirname "${APPIMAGE}")"\n'
        '  if [ "${OPENCELST_PORTABLE:-}" = "1" ] || [ -d "${APPIMAGE}.home" ] || [ -d "${APPIMAGE_DIR}/OpenCELST_Data" ] || [ -f "${APPIMAGE_DIR}/.portable" ] || [ -w "${APPIMAGE_DIR}" ]; then\n'
        '    PORTABLE_ROOT="${APPIMAGE_DIR}/OpenCELST_Data"\n'
        '  fi\n'
        'elif [ "${OPENCELST_PORTABLE:-0}" = "1" ]; then\n'
        '  PORTABLE_ROOT="${PWD}/OpenCELST_Data"\n'
        'fi\n'
        'if [ -n "${PORTABLE_ROOT}" ]; then\n'
        '  mkdir -p "${PORTABLE_ROOT}/.local/share" "${PORTABLE_ROOT}/.config" "${PORTABLE_ROOT}/.cache" 2>/dev/null || true\n'
        '  export OPENCELST_PORTABLE=1\n'
        '  export OPENCELST_DATA_DIR="${PORTABLE_ROOT}"\n'
        '  export HOME="${PORTABLE_ROOT}"\n'
        '  export XDG_DATA_HOME="${PORTABLE_ROOT}/.local/share"\n'
        '  export XDG_CONFIG_HOME="${PORTABLE_ROOT}/.config"\n'
        '  export XDG_CACHE_HOME="${PORTABLE_ROOT}/.cache"\n'
        'fi\n'
        "\n"
        f"{mpv_export}"
        'if [ -d "${HERE}/usr/lib/gstreamer-1.0" ]; then\n'
        '  export GST_PLUGIN_SYSTEM_PATH_1_0="${HERE}/usr/lib/gstreamer-1.0"\n'
        '  export GST_PLUGIN_PATH_1_0="${HERE}/usr/lib/gstreamer-1.0"\n'
        "fi\n"
        'if [ -x "${HERE}/usr/libexec/gstreamer-1.0/gst-plugin-scanner" ]; then\n'
        '  export GST_PLUGIN_SCANNER_1_0="${HERE}/usr/libexec/gstreamer-1.0/gst-plugin-scanner"\n'
        "fi\n"
        'CACHE_DIR="${XDG_CACHE_HOME:-${HOME:-/tmp}/.cache}/opencelst"\n'
        'mkdir -p "${CACHE_DIR}" 2>/dev/null || true\n'
        'export GST_REGISTRY_1_0="${CACHE_DIR}/gstreamer-1.0-registry.bin"\n'
        "\n"
        "# Append bundled fallback helpers (e.g. ffmpeg) to the END of PATH so host tools win.\n"
        'if [ -d "${HERE}/usr/libexec/opencelst-bin" ]; then\n'
        '  export PATH="${PATH}:${HERE}/usr/libexec/opencelst-bin"\n'
        "fi\n"
        "\n"
        'export XDG_DATA_DIRS="${HERE}/usr/share:${XDG_DATA_DIRS:-/usr/local/share:/usr/share}"\n'
        "\n"
        'exec "${HERE}/usr/bin/opencelst" "$@"\n'
    )
    apprun = appdir / "AppRun"
    apprun.write_text(script, encoding="utf-8")
    apprun.chmod(0o755)
    return apprun


def _bundle_multimedia(appdir: Path) -> tuple[str | None, list[Path]]:
    """Copy libmpv, GStreamer audio plugins, gst-plugin-scanner, and fallback ffmpeg."""
    usr_lib = appdir / "usr" / "lib"
    usr_lib.mkdir(parents=True, exist_ok=True)
    seed_binaries: list[Path] = []

    # 1. libmpv
    libmpv_soname: str | None = None
    mpv_info = _find_libmpv()
    if mpv_info is not None:
        libmpv_soname, mpv_real = mpv_info
        dst_mpv = usr_lib / libmpv_soname
        _copy_file_deref(mpv_real, dst_mpv)
        mpv_link = usr_lib / "libmpv.so"
        if mpv_link.exists() or mpv_link.is_symlink():
            mpv_link.unlink()
        mpv_link.symlink_to(libmpv_soname)
        seed_binaries.append(dst_mpv)
        print(f"[mpv] Bundled {libmpv_soname} from {mpv_real}")
    else:
        print("[mpv] Warning: libmpv not found on build host")

    # 2. GStreamer 1.0 audio plugins
    gst_src_dir = next((Path(d) for d in GST_PLUGIN_DIRS if Path(d).is_dir()), None)
    gst_dst_dir = usr_lib / "gstreamer-1.0"
    copied_plugins: list[str] = []
    if gst_src_dir is not None:
        gst_dst_dir.mkdir(parents=True, exist_ok=True)
        for plugin in GST_AUDIO_PLUGINS:
            src = gst_src_dir / plugin
            if src.is_file():
                dst = gst_dst_dir / plugin
                _copy_file_deref(src, dst)
                seed_binaries.append(dst)
                copied_plugins.append(plugin)
            elif plugin in CORE_GST_REQUIRED:
                print(f"[gst] Warning: core plugin missing on build host: {plugin}")
        print(f"[gst] Bundled {len(copied_plugins)}/{len(GST_AUDIO_PLUGINS)} plugins from {gst_src_dir}")
    else:
        print("[gst] Warning: no GStreamer 1.0 plugin directory found on build host")

    # 3. gst-plugin-scanner
    scanner_src = next((Path(p) for p in GST_SCANNER_CANDIDATES if Path(p).is_file()), None)
    if scanner_src is not None:
        scanner_dst = appdir / "usr" / "libexec" / "gstreamer-1.0" / "gst-plugin-scanner"
        _copy_file_deref(scanner_src, scanner_dst, executable=True)
        seed_binaries.append(scanner_dst)
        print(f"[gst] Bundled gst-plugin-scanner from {scanner_src}")
    else:
        print("[gst] Warning: gst-plugin-scanner not found on build host")

    # 4. Fallback ffmpeg binary (do NOT bundle parecord/pactl to avoid Pulse/PipeWire clashes).
    ffmpeg_path = shutil.which("ffmpeg")
    if ffmpeg_path:
        ffmpeg_dst = appdir / "usr" / "libexec" / "opencelst-bin" / "ffmpeg"
        _copy_file_deref(Path(ffmpeg_path), ffmpeg_dst, executable=True)
        seed_binaries.append(ffmpeg_dst)
        print(f"[ffmpeg] Bundled fallback ffmpeg from {ffmpeg_path}")
    else:
        print("[ffmpeg] Warning: ffmpeg not found on build host")

    return libmpv_soname, seed_binaries


def _collect_transitive_libs(appdir: Path, seeds: list[Path]) -> int:
    """BFS through `ldd` output and copy non-excluded shared libraries into `usr/lib/`."""
    usr_lib = appdir / "usr" / "lib"
    bundle_lib = appdir / "usr" / "bin" / "lib"
    usr_lib.mkdir(parents=True, exist_ok=True)

    already_in_bundle = {
        p.name for p in bundle_lib.iterdir() if p.is_file() or p.is_symlink()
    } if bundle_lib.is_dir() else set()
    already_in_usr_lib = {p.name for p in usr_lib.iterdir() if p.is_file() or p.is_symlink()}

    queue: collections.deque[Path] = collections.deque(seeds)
    visited: set[Path] = set()
    copied = 0

    while queue:
        current = queue.popleft()
        try:
            key = current.resolve()
        except OSError:
            continue
        if key in visited or not _is_elf(current):
            continue
        visited.add(key)

        resolved, _missing = _run_ldd(current)
        for soname, target in resolved.items():
            if should_exclude_library(soname):
                continue
            if soname in already_in_bundle or soname in already_in_usr_lib:
                continue
            src = Path(target)
            if not src.exists():
                continue
            dst = usr_lib / soname
            _copy_file_deref(src, dst)
            already_in_usr_lib.add(soname)
            queue.append(dst)
            copied += 1

    print(f"[deps] Bundled {copied} transitive shared libraries into usr/lib/")
    return copied


def _patch_rpaths(appdir: Path, required: bool) -> None:
    patchelf = shutil.which("patchelf")
    if not patchelf:
        msg = "patchelf not found; cannot set $ORIGIN RPATHs on AppDir binaries"
        if required:
            raise RuntimeError(msg)
        print(f"[rpath] Warning: {msg}")
        return

    targets: list[tuple[Path, str]] = []
    main_bin = appdir / "usr" / "bin" / "opencelst"
    if _is_elf(main_bin):
        targets.append((main_bin, "$ORIGIN/lib:$ORIGIN/../lib"))

    bundle_lib = appdir / "usr" / "bin" / "lib"
    if bundle_lib.is_dir():
        for p in sorted(bundle_lib.iterdir()):
            if _is_elf(p) and ".so" in p.name:
                targets.append((p, "$ORIGIN:$ORIGIN/../../lib"))

    usr_lib = appdir / "usr" / "lib"
    if usr_lib.is_dir():
        for p in sorted(usr_lib.iterdir()):
            if _is_elf(p) and ".so" in p.name:
                targets.append((p, "$ORIGIN"))

    gst_dir = usr_lib / "gstreamer-1.0"
    if gst_dir.is_dir():
        for p in sorted(gst_dir.glob("*.so")):
            if _is_elf(p):
                targets.append((p, "$ORIGIN/.."))

    scanner = appdir / "usr" / "libexec" / "gstreamer-1.0" / "gst-plugin-scanner"
    if _is_elf(scanner):
        targets.append((scanner, "$ORIGIN/../../lib"))

    helper_bin_dir = appdir / "usr" / "libexec" / "opencelst-bin"
    if helper_bin_dir.is_dir():
        for p in sorted(helper_bin_dir.iterdir()):
            if _is_elf(p):
                targets.append((p, "$ORIGIN/../../lib"))

    patched = 0
    for binary, rpath in targets:
        proc = subprocess.run(
            [patchelf, "--set-rpath", rpath, str(binary)],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            check=False,
        )
        if proc.returncode != 0:
            print(f"[rpath] Warning: patchelf failed on {binary.relative_to(appdir)}: {proc.stderr.strip()}")
        else:
            patched += 1
    print(f"[rpath] Patched $ORIGIN RPATH on {patched}/{len(targets)} ELF files")


def assemble_appdir(
    root: Path,
    bundle: Path,
    appdir: Path,
    app_id: str,
    app_name: str,
    version: str,
    build_number: int,
    require_patchelf: bool,
) -> None:
    if not bundle.is_dir():
        raise FileNotFoundError(f"Flutter Linux bundle directory not found: {bundle}")
    exe_src = bundle / "opencelst"
    if not exe_src.is_file():
        raise FileNotFoundError(f"Flutter executable not found in bundle: {exe_src}")

    if appdir.exists():
        shutil.rmtree(appdir)
    appdir.mkdir(parents=True, exist_ok=True)

    # 1. Copy entire Flutter release bundle into usr/bin/
    usr_bin = appdir / "usr" / "bin"
    shutil.copytree(bundle, usr_bin, symlinks=True)
    main_bin = usr_bin / "opencelst"
    main_bin.chmod(main_bin.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    print(f"[bundle] Copied {bundle} -> {usr_bin}")

    # 2. Bundle multimedia runtime (libmpv, GStreamer plugins, scanner, fallback ffmpeg)
    libmpv_soname, mm_seeds = _bundle_multimedia(appdir)

    # 3. Collect transitive non-excluded dependencies via ldd BFS
    seeds: list[Path] = [main_bin]
    bundle_lib = usr_bin / "lib"
    if bundle_lib.is_dir():
        seeds.extend(sorted(p for p in bundle_lib.iterdir() if _is_elf(p)))
    seeds.extend(mm_seeds)
    _collect_transitive_libs(appdir, seeds)

    # 4. Patch RPATHs with $ORIGIN (avoids exporting LD_LIBRARY_PATH)
    _patch_rpaths(appdir, required=require_patchelf)

    # 5. Icon, .desktop, AppStream metadata, and build metadata
    _install_icon(root, appdir, app_id)
    _write_desktop_entry(root, appdir, app_id, app_name, version, build_number)
    _write_appdata_xml(appdir, app_id, app_name, version, build_number)
    _write_build_meta(appdir, app_id, version, build_number)

    # 6. AppRun entrypoint
    _write_apprun(appdir, libmpv_soname)
    print(f"[appdir] Ready: {appdir}")


def _resolve_appimagetool(explicit: str | None) -> Path:
    if explicit:
        p = Path(explicit).resolve()
        if not p.is_file():
            raise FileNotFoundError(f"Specified appimagetool not found: {p}")
        return p
    found = shutil.which("appimagetool")
    if found:
        return Path(found)
    dst = Path(tempfile.gettempdir()) / "appimagetool-x86_64.AppImage"
    if not dst.is_file() or dst.stat().st_size < 100_000:
        print(f"[pack] Downloading appimagetool from {APPIMAGETOOL_URL} ...")
        tmp = dst.with_suffix(".tmp")
        last_err: Exception | None = None
        for attempt in range(1, 4):
            try:
                with urllib.request.urlopen(APPIMAGETOOL_URL, timeout=60) as resp:
                    with tmp.open("wb") as out:
                        shutil.copyfileobj(resp, out)
                tmp.replace(dst)
                last_err = None
                break
            except Exception as exc:  # noqa: BLE001
                last_err = exc
                if tmp.exists():
                    try:
                        tmp.unlink()
                    except OSError:
                        pass
                print(f"[pack] appimagetool download failed (attempt {attempt}/3): {exc}", file=sys.stderr)
                if attempt < 3:
                    time.sleep(2)
        if last_err is not None:
            raise RuntimeError(f"Failed to download appimagetool after 3 attempts: {last_err}") from last_err
    dst.chmod(0o755)
    return dst


def pack_appimage(appdir: Path, output: Path, appimagetool_arg: str | None) -> Path:
    tool = _resolve_appimagetool(appimagetool_arg)
    output.parent.mkdir(parents=True, exist_ok=True)
    if output.exists():
        output.unlink()

    env = os.environ.copy()
    env["ARCH"] = "x86_64"
    env["APPIMAGE_EXTRACT_AND_RUN"] = "1"
    # Remove stray debug/symbol files before packing
    for dbg_file in list(appdir.rglob("*.debug")) + list(appdir.rglob("*.symbols")):
        if dbg_file.is_file():
            try:
                dbg_file.unlink()
            except OSError:
                pass
    # Strip unneeded symbols from runner binary and bundled shared libraries
    # while NEVER touching Flutter AOT binaries (libapp.so / libflutter_linux_gtk.so).
    strip_bin = shutil.which("strip")
    if strip_bin:
        protected_flutter_libs = {"libapp.so", "libflutter_linux_gtk.so"}
        runner_bin = appdir / "usr" / "bin" / "opencelst"
        if runner_bin.is_file() and not runner_bin.is_symlink():
            subprocess.run([strip_bin, "--strip-unneeded", str(runner_bin)], check=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        for so_file in appdir.rglob("*.so*"):
            if (
                so_file.is_file()
                and not so_file.is_symlink()
                and so_file.name not in protected_flutter_libs
            ):
                subprocess.run([strip_bin, "--strip-unneeded", str(so_file)], check=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    cmd = [str(tool), "--no-appstream", str(appdir), str(output)]
    print(f"[pack] Running: {' '.join(cmd)}")
    proc = subprocess.run(cmd, env=env, check=False)
    if proc.returncode != 0:
        raise RuntimeError(f"appimagetool failed with exit code {proc.returncode}")
    if not output.is_file():
        raise FileNotFoundError(f"Expected AppImage output missing: {output}")
    output.chmod(0o755)
    size_mb = output.stat().st_size / (1024 * 1024)
    print(f"[pack] Created {output} ({size_mb:.1f} MB)")
    return output


def verify_appimage(appimage: Path) -> None:
    if not appimage.is_file():
        raise FileNotFoundError(f"AppImage not found: {appimage}")
    with appimage.open("rb") as f:
        header = f.read(16)
    if header[:4] != b"\x7fELF":
        raise RuntimeError(f"{appimage} does not have ELF magic bytes")
    if header[8:11] != b"AI\x02":
        raise RuntimeError(f"{appimage} does not have AppImage type-2 magic bytes (got {header[8:11]!r})")
    print(f"[verify] Header OK (ELF + AppImage type-2): {appimage}")

    with tempfile.TemporaryDirectory(prefix="opencelst-verify-") as tmp:
        env = os.environ.copy()
        env["APPIMAGE_EXTRACT_AND_RUN"] = "1"
        proc = subprocess.run(
            [str(appimage.resolve()), "--appimage-extract"],
            cwd=tmp,
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            check=False,
        )
        if proc.returncode != 0:
            raise RuntimeError(f"--appimage-extract failed ({proc.returncode}): {proc.stderr}")

        extracted = Path(tmp) / "squashfs-root"
        required_paths = (
            extracted / "AppRun",
            extracted / "usr" / "bin" / "opencelst",
            extracted / "usr" / "bin" / "data" / "flutter_assets",
        )
        for req in required_paths:
            if not req.exists():
                raise RuntimeError(f"Missing required path inside AppImage: {req.relative_to(extracted)}")

        # Ensure zero missing shared libraries for main binary, bundled Flutter/plugin libs,
        # and usr/lib/libmpv.so* (including libva-wayland.so.* / libva.so.*).
        check_bins: list[Path] = [extracted / "usr" / "bin" / "opencelst"]
        bundle_lib = extracted / "usr" / "bin" / "lib"
        if bundle_lib.is_dir():
            check_bins.extend(sorted(p for p in bundle_lib.iterdir() if _is_elf(p)))
        usr_lib = extracted / "usr" / "lib"
        if usr_lib.is_dir():
            check_bins.extend(
                sorted(p for p in usr_lib.glob("libmpv*.so*") if _is_elf(p))
            )

        missing_report: dict[str, list[str]] = {}
        for binary in check_bins:
            _, missing = _run_ldd(binary)
            if missing:
                missing_report[str(binary.relative_to(extracted))] = missing

        if missing_report:
            lines = [f"  {k}: {', '.join(v)}" for k, v in missing_report.items()]
            raise RuntimeError("Unresolved shared libraries inside extracted AppImage:\n" + "\n".join(lines))
        print(f"[verify] Extraction & ldd check OK ({len(check_bins)} binaries verified, 0 missing libs)")


def _detect_version(root: Path, explicit: str | None) -> str:
    """Resolve app version: explicit CLI flag > pubspec.yaml (before '+') > DEFAULT_VERSION."""
    if explicit and explicit.strip():
        return explicit.strip()
    pubspec = root / "pubspec.yaml"
    if pubspec.is_file():
        m = _PUBSPEC_VERSION_RE.search(pubspec.read_text(encoding="utf-8"))
        if m:
            return m.group(1).strip()
    return DEFAULT_VERSION


def _detect_build_number(root: Path, explicit: int | None) -> int:
    """Resolve monotonic build number: explicit CLI flag > pubspec.yaml '+<N>' > 1."""
    if explicit is not None:
        if explicit < 1:
            raise ValueError(f"--build-number must be >= 1, got {explicit}")
        return explicit
    pubspec = root / "pubspec.yaml"
    if pubspec.is_file():
        m = _PUBSPEC_BUILD_RE.search(pubspec.read_text(encoding="utf-8"))
        if m:
            return int(m.group(1))
    return DEFAULT_BUILD_NUMBER


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    ap = argparse.ArgumentParser(description="Build self-contained Linux x86_64 AppImage for OpenCELST")
    ap.add_argument("--root", default=".", help="Repository root directory")
    ap.add_argument("--bundle", default="build/linux/x64/release/bundle", help="Flutter Linux release bundle path")
    ap.add_argument("--appdir", default="build/linux/appimage/OpenCELST.AppDir", help="Staging AppDir path")
    ap.add_argument("--output", default="build/linux/appimage/OpenCELST-x86_64.AppImage", help="Output AppImage path")
    ap.add_argument("--app-id", default=DEFAULT_APP_ID, help=f"Desktop/AppStream ID (default {DEFAULT_APP_ID})")
    ap.add_argument("--app-name", default=DEFAULT_APP_NAME, help=f"Display name (default {DEFAULT_APP_NAME})")
    ap.add_argument("--version", default=None, help="Application version (defaults to pubspec.yaml version)")
    ap.add_argument("--build-number", type=int, default=None, help="Monotonic build number / versionCode")
    ap.add_argument("--appimagetool", default=None, help="Optional explicit path to appimagetool binary")
    ap.add_argument("--skip-pack", action="store_true", help="Assemble AppDir only without invoking appimagetool")
    ap.add_argument("--verify", action="store_true", help="Verify generated AppImage header, extraction, and ldd")
    return ap.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    root = Path(args.root).resolve()
    bundle = Path(args.bundle)
    if not bundle.is_absolute():
        bundle = root / bundle
    appdir = Path(args.appdir)
    if not appdir.is_absolute():
        appdir = root / appdir
    output = Path(args.output)
    if not output.is_absolute():
        output = root / output
    version = _detect_version(root, args.version)
    build_number = _detect_build_number(root, args.build_number)

    assemble_appdir(
        root=root,
        bundle=bundle,
        appdir=appdir,
        app_id=args.app_id,
        app_name=args.app_name,
        version=version,
        build_number=build_number,
        require_patchelf=not args.skip_pack,
    )

    if not args.skip_pack:
        pack_appimage(appdir, output, args.appimagetool)
        if args.verify:
            verify_appimage(output)
    elif args.verify:
        print("[verify] Skipped AppImage binary verification because --skip-pack was set")
    return 0


if __name__ == "__main__":
    sys.exit(main())
