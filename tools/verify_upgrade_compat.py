#!/usr/bin/env python3
"""Verify cross-platform package identity, monotonic build numbers, and overwrite-upgrade compatibility.

Subcommands:
  android  Verify APK badging, v2 release signature, cert SHA-256, ABI versionCode, and upgrade vs --prev-apk-dir
  ios      Verify IPA Info.plist metadata, icons, and upgrade vs --prev-ipa
  macos    Verify .app Info.plist metadata, icons, and upgrade vs --prev-app
  linux    Verify extracted AppImage metadata (.desktop, appdata.xml, build-meta.json) and upgrade vs --prev-appdir
  web      Verify build/web/version.json matches expected version and build_number
"""
from __future__ import annotations

import argparse
import json
import plistlib
import re
import subprocess
import sys
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path

DEFAULT_APP_ID = "cv.opencelst.app"
DEFAULT_VERSION = "0.0.1"

_BADGING_RE = re.compile(r"package:\s+name='([^']+)'\s+versionCode='(\d+)'\s+versionName='([^']+)'")
_SIGNER_SHA256_RE = re.compile(
    r"Signer\s*#1\s+certificate SHA-256 digest:\s*([0-9A-Fa-f:]+)",
    re.IGNORECASE,
)
_SIGNER_SHA256_FALLBACK_RE = re.compile(
    r"Signer[^:]*:?\s+certificate SHA-256 digest:\s*([0-9A-Fa-f:]+)",
    re.IGNORECASE,
)
_V2_SCHEME_RE = re.compile(
    r"Verified using v2 scheme \(APK Signature Scheme v2\):\s*true",
    re.IGNORECASE,
)


def expected_android_version_code(filename: str, build_number: int) -> int:
    """Match Flutter `--split-per-abi` versionCode offsets."""
    lower = filename.lower()
    if "armeabi-v7a" in lower:
        return 1000 + build_number
    if "arm64-v8a" in lower:
        return 2000 + build_number
    if "x86_64" in lower:
        return 4000 + build_number
    return build_number


def parse_aapt2_badging(output: str) -> tuple[str, int, str]:
    m = _BADGING_RE.search(output)
    if not m:
        raise ValueError(f"Could not parse package badging from aapt2 output: {output.strip()[:240]}")
    return m.group(1), int(m.group(2)), m.group(3)


def parse_apksigner_output(output: str, *, require_v2: bool = True) -> str:
    if "android debug" in output.lower():
        raise ValueError("APK is signed with Android Debug key!")
    if require_v2 and not _V2_SCHEME_RE.search(output):
        raise ValueError("APK is missing verified APK Signature Scheme v2!")
    m = _SIGNER_SHA256_RE.search(output) or _SIGNER_SHA256_FALLBACK_RE.search(output)
    if not m:
        raise ValueError("Could not extract Signer #1 SHA-256 digest from apksigner output")
    return m.group(1).replace(":", "").lower()


def _inspect_apk(apk_path: Path, aapt2: str, apksigner: str, *, require_v2: bool = True) -> dict[str, object]:
    badging_proc = subprocess.run(
        [aapt2, "dump", "badging", str(apk_path)],
        capture_output=True,
        text=True,
        check=False,
    )
    if badging_proc.returncode != 0:
        raise RuntimeError(f"aapt2 failed on {apk_path}: {badging_proc.stderr or badging_proc.stdout}")
    pkg, version_code, version_name = parse_aapt2_badging(badging_proc.stdout)

    sig_proc = subprocess.run(
        [apksigner, "verify", "--verbose", "--print-certs", str(apk_path)],
        capture_output=True,
        text=True,
        check=False,
    )
    if sig_proc.returncode != 0:
        raise RuntimeError(f"apksigner failed on {apk_path}: {sig_proc.stderr or sig_proc.stdout}")
    cert_sha256 = parse_apksigner_output(sig_proc.stdout, require_v2=require_v2)

    return {
        "package": pkg,
        "version_code": version_code,
        "version_name": version_name,
        "cert_sha256": cert_sha256,
    }


def verify_android(
    apk_dir: Path,
    expected_app_id: str,
    expected_version: str,
    expected_build_number: int,
    expected_cert_sha256: str,
    aapt2: str,
    apksigner: str,
    prev_apk_dir: Path | None = None,
) -> list[str]:
    apks = sorted(apk_dir.glob("*.apk"))
    if not apks:
        raise FileNotFoundError(f"No APK files found in {apk_dir}")
    norm_expected_cert = expected_cert_sha256.replace(":", "").strip().lower()
    messages: list[str] = []

    for apk in apks:
        info = _inspect_apk(apk, aapt2, apksigner, require_v2=True)
        pkg = str(info["package"])
        vc = int(info["version_code"])
        vn = str(info["version_name"])
        cert = str(info["cert_sha256"])

        if pkg != expected_app_id:
            raise ValueError(f"{apk.name}: package mismatch: actual={pkg} expected={expected_app_id}")
        if vn != expected_version:
            raise ValueError(f"{apk.name}: versionName mismatch: actual={vn} expected={expected_version}")
        exp_vc = expected_android_version_code(apk.name, expected_build_number)
        if vc != exp_vc:
            raise ValueError(f"{apk.name}: versionCode mismatch: actual={vc} expected={exp_vc}")
        if cert != norm_expected_cert:
            raise ValueError(f"{apk.name}: cert SHA-256 mismatch: actual={cert} expected={norm_expected_cert}")

        prev_apk = (prev_apk_dir / apk.name) if (prev_apk_dir and prev_apk_dir.is_dir()) else None
        if prev_apk is not None and prev_apk.is_file():
            old = _inspect_apk(prev_apk, aapt2, apksigner, require_v2=False)
            old_pkg = str(old["package"])
            old_vc = int(old["version_code"])
            old_cert = str(old["cert_sha256"])
            if old_pkg != pkg:
                raise ValueError(f"{apk.name}: package changed across upgrade: {old_pkg} -> {pkg}")
            if old_cert != cert:
                raise ValueError(f"{apk.name}: signing cert changed across upgrade: {old_cert} -> {cert}")
            if vc <= old_vc:
                raise ValueError(f"{apk.name}: versionCode did not increase: {old_vc} -> {vc}")
            msg = f"[android upgrade OK] {apk.name}: pkg={pkg} versionName={vn} versionCode {old_vc} -> {vc} cert={cert}"
        else:
            msg = f"[android OK] {apk.name}: pkg={pkg} versionName={vn} versionCode={vc} cert={cert}"
        print(msg)
        messages.append(msg)

    return messages


def _read_ipa_info(ipa_path: Path) -> tuple[dict, bool]:
    with zipfile.ZipFile(ipa_path, "r") as zf:
        names = zf.namelist()
        info_path = "Payload/Runner.app/Info.plist"
        if info_path not in names:
            raise FileNotFoundError(f"Missing {info_path} in {ipa_path}")
        info = plistlib.loads(zf.read(info_path))
        has_icons = any(n == "Payload/Runner.app/Assets.car" or "AppIcon" in n for n in names)
        return info, has_icons


def _apple_allowed_short_versions(expected_version: str) -> set[str]:
    clean = expected_version.strip()
    numeric = clean.split("-", 1)[0].split("+", 1)[0].strip()
    return {v for v in (clean, numeric) if v}


def verify_ios(
    ipa_path: Path,
    expected_app_id: str,
    expected_version: str,
    expected_build_number: int,
    prev_ipa: Path | None = None,
) -> str:
    info, has_icons = _read_ipa_info(ipa_path)
    bundle_id = str(info.get("CFBundleIdentifier", ""))
    short_ver = str(info.get("CFBundleShortVersionString", ""))
    build_ver_raw = str(info.get("CFBundleVersion", "")).strip()
    mic_desc = str(info.get("NSMicrophoneUsageDescription", "")).strip()

    if bundle_id != expected_app_id:
        raise ValueError(f"iOS CFBundleIdentifier mismatch: actual={bundle_id} expected={expected_app_id}")
    if short_ver not in _apple_allowed_short_versions(expected_version):
        raise ValueError(f"iOS CFBundleShortVersionString mismatch: actual={short_ver} expected={expected_version}")
    try:
        build_ver = int(build_ver_raw)
    except ValueError as exc:
        raise ValueError(f"iOS CFBundleVersion is not an integer: {build_ver_raw!r}") from exc
    if build_ver != expected_build_number:
        raise ValueError(f"iOS CFBundleVersion mismatch: actual={build_ver} expected={expected_build_number}")
    if not mic_desc:
        raise ValueError("iOS Info.plist missing NSMicrophoneUsageDescription")
    if not has_icons:
        raise ValueError("iOS IPA missing Assets.car / AppIcon")

    if prev_ipa is not None and prev_ipa.is_file():
        old_info, _ = _read_ipa_info(prev_ipa)
        old_id = str(old_info.get("CFBundleIdentifier", ""))
        old_build = int(str(old_info.get("CFBundleVersion", "0")).strip() or "0")
        if old_id != bundle_id:
            raise ValueError(f"iOS CFBundleIdentifier changed across upgrade: {old_id} -> {bundle_id}")
        if build_ver <= old_build:
            raise ValueError(f"iOS CFBundleVersion did not increase: {old_build} -> {build_ver}")
        msg = f"[ios upgrade OK] id={bundle_id} version={short_ver} CFBundleVersion {old_build} -> {build_ver}"
    else:
        msg = f"[ios OK] id={bundle_id} version={short_ver} CFBundleVersion={build_ver}"
    print(msg)
    return msg


def _read_macos_info(app_path: Path) -> dict:
    info_path = app_path / "Contents" / "Info.plist"
    if not info_path.is_file():
        raise FileNotFoundError(f"Missing Info.plist: {info_path}")
    with info_path.open("rb") as fh:
        return plistlib.load(fh)


def verify_macos(
    app_path: Path,
    expected_app_id: str,
    expected_version: str,
    expected_build_number: int,
    prev_app: Path | None = None,
) -> str:
    if not app_path.is_dir():
        raise FileNotFoundError(f"macOS app bundle not found: {app_path}")
    info = _read_macos_info(app_path)
    bundle_id = str(info.get("CFBundleIdentifier", ""))
    short_ver = str(info.get("CFBundleShortVersionString", ""))
    build_ver_raw = str(info.get("CFBundleVersion", "")).strip()
    mic_desc = str(info.get("NSMicrophoneUsageDescription", "")).strip()

    if bundle_id != expected_app_id:
        raise ValueError(f"macOS CFBundleIdentifier mismatch: actual={bundle_id} expected={expected_app_id}")
    if short_ver not in _apple_allowed_short_versions(expected_version):
        raise ValueError(f"macOS CFBundleShortVersionString mismatch: actual={short_ver} expected={expected_version}")
    try:
        build_ver = int(build_ver_raw)
    except ValueError as exc:
        raise ValueError(f"macOS CFBundleVersion is not an integer: {build_ver_raw!r}") from exc
    if build_ver != expected_build_number:
        raise ValueError(f"macOS CFBundleVersion mismatch: actual={build_ver} expected={expected_build_number}")
    if not mic_desc:
        raise ValueError("macOS Info.plist missing NSMicrophoneUsageDescription")
    res_dir = app_path / "Contents" / "Resources"
    if not ((res_dir / "AppIcon.icns").exists() or (res_dir / "Assets.car").exists()):
        raise ValueError(f"macOS app missing AppIcon.icns / Assets.car in {res_dir}")

    if prev_app is not None and prev_app.is_dir():
        old_info = _read_macos_info(prev_app)
        old_id = str(old_info.get("CFBundleIdentifier", ""))
        old_build = int(str(old_info.get("CFBundleVersion", "0")).strip() or "0")
        if old_id != bundle_id:
            raise ValueError(f"macOS CFBundleIdentifier changed across upgrade: {old_id} -> {bundle_id}")
        if build_ver <= old_build:
            raise ValueError(f"macOS CFBundleVersion did not increase: {old_build} -> {build_ver}")
        msg = f"[macos upgrade OK] id={bundle_id} version={short_ver} CFBundleVersion {old_build} -> {build_ver}"
    else:
        msg = f"[macos OK] id={bundle_id} version={short_ver} CFBundleVersion={build_ver}"
    print(msg)
    return msg


def _parse_desktop_kv(desktop_path: Path) -> dict[str, str]:
    result: dict[str, str] = {}
    for line in desktop_path.read_text(encoding="utf-8").splitlines():
        if "=" in line and not line.lstrip().startswith("#") and not line.lstrip().startswith("["):
            k, v = line.split("=", 1)
            result[k.strip()] = v.strip()
    return result


def _extract_prev_linux_meta(prev_appdir: Path) -> tuple[str, int]:
    meta_path = prev_appdir / "usr" / "share" / "opencelst" / "build-meta.json"
    if meta_path.is_file():
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
        return str(meta["app_id"]), int(meta["version_code"])

    app_id = ""
    version_code = 1  # Legacy AppImages built before build-meta.json correspond to 0.0.1+1
    metainfo_dir = prev_appdir / "usr" / "share" / "metainfo"
    if metainfo_dir.is_dir():
        xml_files = sorted(metainfo_dir.glob("*.appdata.xml"))
        if xml_files:
            root = ET.parse(xml_files[0]).getroot()
            app_id = (root.findtext("id") or "").strip()
            custom_val = root.find("./custom/value[@key='opencelst::versionCode']")
            if custom_val is not None and custom_val.text and custom_val.text.strip().isdigit():
                version_code = int(custom_val.text.strip())

    desktops = sorted(prev_appdir.glob("*.desktop"))
    if desktops:
        kv = _parse_desktop_kv(desktops[0])
        if not app_id and kv.get("Icon"):
            app_id = kv["Icon"]
        if version_code == 1 and kv.get("X-OpenCELST-VersionCode", "").isdigit():
            version_code = int(kv["X-OpenCELST-VersionCode"])

    return app_id, version_code


def verify_linux(
    appdir: Path,
    expected_app_id: str,
    expected_version: str,
    expected_build_number: int,
    prev_appdir: Path | None = None,
) -> str:
    desktop_path = appdir / f"{expected_app_id}.desktop"
    if not desktop_path.is_file():
        raise FileNotFoundError(f"Missing Linux desktop entry: {desktop_path}")
    kv = _parse_desktop_kv(desktop_path)
    if kv.get("Icon") != expected_app_id:
        raise ValueError(f"Linux .desktop Icon mismatch: actual={kv.get('Icon')} expected={expected_app_id}")
    if kv.get("X-AppImage-Version") != expected_version:
        raise ValueError(
            f"Linux .desktop X-AppImage-Version mismatch: actual={kv.get('X-AppImage-Version')} expected={expected_version}"
        )
    if kv.get("X-OpenCELST-VersionCode") != str(expected_build_number):
        raise ValueError(
            f"Linux .desktop X-OpenCELST-VersionCode mismatch: "
            f"actual={kv.get('X-OpenCELST-VersionCode')} expected={expected_build_number}"
        )

    appdata_path = appdir / "usr" / "share" / "metainfo" / f"{expected_app_id}.appdata.xml"
    if not appdata_path.is_file():
        raise FileNotFoundError(f"Missing AppStream metadata: {appdata_path}")
    xml_root = ET.parse(appdata_path).getroot()
    xml_id = (xml_root.findtext("id") or "").strip()
    if xml_id != expected_app_id:
        raise ValueError(f"Linux appdata.xml <id> mismatch: actual={xml_id} expected={expected_app_id}")
    release = xml_root.find("./releases/release")
    if release is None or release.attrib.get("version") != expected_version:
        actual_rel = release.attrib.get("version") if release is not None else None
        raise ValueError(f"Linux appdata.xml release version mismatch: actual={actual_rel} expected={expected_version}")
    vc_el = xml_root.find("./custom/value[@key='opencelst::versionCode']")
    if vc_el is None or (vc_el.text or "").strip() != str(expected_build_number):
        actual_vc = (vc_el.text or "").strip() if vc_el is not None else None
        raise ValueError(
            f"Linux appdata.xml opencelst::versionCode mismatch: actual={actual_vc} expected={expected_build_number}"
        )

    meta_path = appdir / "usr" / "share" / "opencelst" / "build-meta.json"
    if not meta_path.is_file():
        raise FileNotFoundError(f"Missing Linux build-meta.json: {meta_path}")
    meta = json.loads(meta_path.read_text(encoding="utf-8"))
    if meta.get("app_id") != expected_app_id:
        raise ValueError(f"build-meta.json app_id mismatch: actual={meta.get('app_id')} expected={expected_app_id}")
    if meta.get("version") != expected_version:
        raise ValueError(f"build-meta.json version mismatch: actual={meta.get('version')} expected={expected_version}")
    if int(meta.get("version_code", -1)) != expected_build_number:
        raise ValueError(
            f"build-meta.json version_code mismatch: actual={meta.get('version_code')} expected={expected_build_number}"
        )

    if prev_appdir is not None and prev_appdir.is_dir():
        old_id, old_vc = _extract_prev_linux_meta(prev_appdir)
        if old_id != expected_app_id:
            raise ValueError(f"Linux app_id changed across upgrade: {old_id} -> {expected_app_id}")
        if expected_build_number <= old_vc:
            raise ValueError(f"Linux version_code did not increase: {old_vc} -> {expected_build_number}")
        msg = f"[linux upgrade OK] id={expected_app_id} version={expected_version} version_code {old_vc} -> {expected_build_number}"
    else:
        msg = f"[linux OK] id={expected_app_id} version={expected_version} version_code={expected_build_number}"
    print(msg)
    return msg


def verify_web(web_dir: Path, expected_version: str, expected_build_number: int) -> str:
    version_json = web_dir / "version.json"
    if not version_json.is_file():
        raise FileNotFoundError(f"Missing Web version.json: {version_json}")
    data = json.loads(version_json.read_text(encoding="utf-8"))
    actual_ver = str(data.get("version", ""))
    actual_build = str(data.get("build_number", ""))
    if actual_ver != expected_version:
        raise ValueError(f"Web version.json version mismatch: actual={actual_ver} expected={expected_version}")
    if actual_build != str(expected_build_number):
        raise ValueError(
            f"Web version.json build_number mismatch: actual={actual_build} expected={expected_build_number}"
        )
    msg = f"[web OK] version={actual_ver} build_number={actual_build}"
    print(msg)
    return msg


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(description="Verify cross-platform upgrade compatibility")
    sub = ap.add_subparsers(dest="platform", required=True)

    pa = sub.add_parser("android")
    pa.add_argument("--apk-dir", required=True, type=Path)
    pa.add_argument("--expected-app-id", default=DEFAULT_APP_ID)
    pa.add_argument("--expected-version", default=DEFAULT_VERSION)
    pa.add_argument("--expected-build-number", required=True, type=int)
    pa.add_argument("--expected-cert-sha256", required=True)
    pa.add_argument("--aapt2", required=True)
    pa.add_argument("--apksigner", required=True)
    pa.add_argument("--prev-apk-dir", default=None, type=Path)

    pi = sub.add_parser("ios")
    pi.add_argument("--ipa", required=True, type=Path)
    pi.add_argument("--expected-app-id", default=DEFAULT_APP_ID)
    pi.add_argument("--expected-version", default=DEFAULT_VERSION)
    pi.add_argument("--expected-build-number", required=True, type=int)
    pi.add_argument("--prev-ipa", default=None, type=Path)

    pm = sub.add_parser("macos")
    pm.add_argument("--app", required=True, type=Path)
    pm.add_argument("--expected-app-id", default=DEFAULT_APP_ID)
    pm.add_argument("--expected-version", default=DEFAULT_VERSION)
    pm.add_argument("--expected-build-number", required=True, type=int)
    pm.add_argument("--prev-app", default=None, type=Path)

    pl = sub.add_parser("linux")
    pl.add_argument("--appdir", required=True, type=Path)
    pl.add_argument("--expected-app-id", default=DEFAULT_APP_ID)
    pl.add_argument("--expected-version", default=DEFAULT_VERSION)
    pl.add_argument("--expected-build-number", required=True, type=int)
    pl.add_argument("--prev-appdir", default=None, type=Path)

    pw = sub.add_parser("web")
    pw.add_argument("--web-dir", required=True, type=Path)
    pw.add_argument("--expected-version", default=DEFAULT_VERSION)
    pw.add_argument("--expected-build-number", required=True, type=int)

    return ap


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.platform == "android":
        verify_android(
            apk_dir=args.apk_dir,
            expected_app_id=args.expected_app_id,
            expected_version=args.expected_version,
            expected_build_number=args.expected_build_number,
            expected_cert_sha256=args.expected_cert_sha256,
            aapt2=args.aapt2,
            apksigner=args.apksigner,
            prev_apk_dir=args.prev_apk_dir,
        )
    elif args.platform == "ios":
        verify_ios(
            ipa_path=args.ipa,
            expected_app_id=args.expected_app_id,
            expected_version=args.expected_version,
            expected_build_number=args.expected_build_number,
            prev_ipa=args.prev_ipa,
        )
    elif args.platform == "macos":
        verify_macos(
            app_path=args.app,
            expected_app_id=args.expected_app_id,
            expected_version=args.expected_version,
            expected_build_number=args.expected_build_number,
            prev_app=args.prev_app,
        )
    elif args.platform == "linux":
        verify_linux(
            appdir=args.appdir,
            expected_app_id=args.expected_app_id,
            expected_version=args.expected_version,
            expected_build_number=args.expected_build_number,
            prev_appdir=args.prev_appdir,
        )
    elif args.platform == "web":
        verify_web(
            web_dir=args.web_dir,
            expected_version=args.expected_version,
            expected_build_number=args.expected_build_number,
        )
    return 0


if __name__ == "__main__":
    sys.exit(main())
