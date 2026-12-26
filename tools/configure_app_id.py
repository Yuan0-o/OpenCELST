#!/usr/bin/env python3
"""Configure unified Android package name and iOS Bundle ID for OpenCELST.

Because `flutter create --org <org> --project-name opencelst .` always joins
`<org>.<project-name>`, run this script after `flutter create` to pin both
Android (`namespace`, `applicationId`, `MainActivity` package/path) and iOS
(`PRODUCT_BUNDLE_IDENTIFIER`) to the exact identifier (default: cv.opencelst.app).

Usage:
  python3 tools/configure_app_id.py --id cv.opencelst.app [--root .]
"""
from __future__ import annotations

import argparse
import os
import re
import shutil
import sys
from pathlib import Path

DEFAULT_APP_ID = "cv.opencelst.app"
MIC_USAGE_ZH = "OpenCELST 需要使用麦克风进行英语听说模拟考试录音。"


def _prune_empty_dirs(start: Path, stop: Path) -> None:
    cur = start
    while cur != stop and cur.exists():
        try:
            next(cur.iterdir())
            break
        except StopIteration:
            cur.rmdir()
            cur = cur.parent


def _configure_android(root: Path, app_id: str) -> None:
    android_dir = root / "android"
    if not android_dir.exists():
        return

    # 1. Patch build.gradle.kts / build.gradle
    gradle_files = [
        p
        for p in (
            android_dir / "app" / "build.gradle.kts",
            android_dir / "app" / "build.gradle",
        )
        if p.exists()
    ]
    if not gradle_files:
        raise FileNotFoundError("未找到 android/app/build.gradle(.kts)")

    for gf in gradle_files:
        txt = gf.read_text(encoding="utf-8")
        new_txt, ns_count = re.subn(
            r'([ \t]*namespace\s*(?:=\s*)?)(["\'])[^"\']+\2',
            rf'\1"{app_id}"',
            txt,
        )
        new_txt, id_count = re.subn(
            r'([ \t]*applicationId\s*(?:=\s*)?)(["\'])[^"\']+\2',
            rf'\1"{app_id}"',
            new_txt,
        )
        if ns_count == 0 or id_count == 0:
            raise RuntimeError(
                f"{gf} 未匹配到 namespace({ns_count}) 或 applicationId({id_count})"
            )
        gf.write_text(new_txt, encoding="utf-8")

        # Assert and print confirmed lines
        matched_ns = [l.strip() for l in new_txt.splitlines() if re.search(r'\bnamespace\b', l) and app_id in l]
        matched_id = [l.strip() for l in new_txt.splitlines() if re.search(r'\bapplicationId\b', l) and app_id in l]
        if not matched_ns or not matched_id:
            raise RuntimeError(f"{gf} 写入校验失败: {app_id}")
        print(f"[Android] {gf.relative_to(root)}:")
        for line in matched_ns + matched_id:
            print(f"  {line}")

    # 2. Rewrite MainActivity.{kt,java} package and move to new path
    pkg_rel = Path(*app_id.split("."))
    for lang in ("kotlin", "java"):
        src_root = android_dir / "app" / "src" / "main" / lang
        if not src_root.exists():
            continue
        for ext in ("kt", "java"):
            for ma in list(src_root.rglob(f"MainActivity.{ext}")):
                content = ma.read_text(encoding="utf-8")
                semi = ";" if ext == "java" else ""
                new_content, pkg_count = re.subn(
                    r'^package\s+[\w.]+;?',
                    f"package {app_id}{semi}",
                    content,
                    count=1,
                    flags=re.MULTILINE,
                )
                if pkg_count == 0:
                    raise RuntimeError(f"{ma} 未找到 package 声明")
                target = src_root / pkg_rel / f"MainActivity.{ext}"
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text(new_content, encoding="utf-8")
                if ma.resolve() != target.resolve():
                    old_parent = ma.parent
                    ma.unlink()
                    _prune_empty_dirs(old_parent, src_root)
                print(f"[Android] MainActivity -> {target.relative_to(root)} (package {app_id})")

    # 3. Patch AndroidManifest.xml (permissions, label, stale package attribute)
    manifest = android_dir / "app" / "src" / "main" / "AndroidManifest.xml"
    if manifest.exists():
        mtxt = manifest.read_text(encoding="utf-8")
        mtxt = re.sub(
            r'package="(?:org|cv)\.opencelst\.opencelst"',
            f'package="{app_id}"',
            mtxt,
        )
        mtxt = re.sub(
            r'android:label="opencelst"',
            'android:label="OpenCELST"',
            mtxt,
        )
        perms_to_add = []
        for perm in ("android.permission.INTERNET", "android.permission.RECORD_AUDIO"):
            if perm not in mtxt:
                perms_to_add.append(f'    <uses-permission android:name="{perm}"/>\n')
        if perms_to_add:
            mtxt = mtxt.replace("<application", "".join(perms_to_add) + "    <application", 1)
        manifest.write_text(mtxt, encoding="utf-8")
        print(f"[Android] AndroidManifest.xml updated (permissions + label)")


def _configure_ios(root: Path, app_id: str) -> None:
    ios_dir = root / "ios"
    if not ios_dir.exists():
        return

    # 1. Patch ios/Runner.xcodeproj/project.pbxproj
    pbxproj = ios_dir / "Runner.xcodeproj" / "project.pbxproj"
    if not pbxproj.exists():
        raise FileNotFoundError("未找到 ios/Runner.xcodeproj/project.pbxproj")

    txt = pbxproj.read_text(encoding="utf-8")

    def _repl_bundle_id(m: re.Match[str]) -> str:
        prefix = m.group(1)
        val = m.group(2).strip().strip('"')
        suffix = m.group(3)
        if val.endswith(".RunnerTests"):
            return f"{prefix}{app_id}.RunnerTests{suffix}"
        return f"{prefix}{app_id}{suffix}"

    new_txt, count = re.subn(
        r'(PRODUCT_BUNDLE_IDENTIFIER\s*=\s*)([^;]+)(;)',
        _repl_bundle_id,
        txt,
    )
    if count == 0:
        raise RuntimeError(f"{pbxproj} 未找到 PRODUCT_BUNDLE_IDENTIFIER")
    if f"PRODUCT_BUNDLE_IDENTIFIER = {app_id};" not in new_txt:
        raise RuntimeError(f"{pbxproj} 写入校验失败: 未找到 {app_id}")
    pbxproj.write_text(new_txt, encoding="utf-8")

    confirmed = sorted(
        {l.strip() for l in new_txt.splitlines() if "PRODUCT_BUNDLE_IDENTIFIER" in l}
    )
    print(f"[iOS] {pbxproj.relative_to(root)} ({count} entries):")
    for line in confirmed:
        print(f"  {line}")

    # 2. Patch ios/Runner/Info.plist
    plist = ios_dir / "Runner" / "Info.plist"
    if plist.exists():
        ptxt = plist.read_text(encoding="utf-8")
        ptxt = re.sub(
            r'(<key>CFBundleDisplayName</key>\s*<string>)(?:[Oo]pencelst)(</string>)',
            r'\1OpenCELST\2',
            ptxt,
        )
        if "<key>NSMicrophoneUsageDescription</key>" not in ptxt:
            mic_entry = (
                "\t<key>NSMicrophoneUsageDescription</key>\n"
                f"\t<string>{MIC_USAGE_ZH}</string>\n"
            )
            last_dict = ptxt.rfind("</dict>")
            if last_dict != -1:
                ptxt = ptxt[:last_dict] + mic_entry + ptxt[last_dict:]
        plist.write_text(ptxt, encoding="utf-8")
        print(f"[iOS] {plist.relative_to(root)} updated (display name + mic permission)")


def main() -> int:
    ap = argparse.ArgumentParser(description="统一配置 Android 包名与 iOS Bundle ID")
    ap.add_argument("--id", dest="app_id", default=DEFAULT_APP_ID, help=f"目标应用 ID（默认 {DEFAULT_APP_ID}）")
    ap.add_argument("--root", default=".", help="Flutter 项目根目录（默认当前目录）")
    args = ap.parse_args()

    app_id = args.app_id.strip()
    if not re.fullmatch(r"[a-zA-Z][a-zA-Z0-9_]*(\.[a-zA-Z][a-zA-Z0-9_]*)+", app_id):
        print(f"错误：非法包名/Bundle ID: {app_id}", file=sys.stderr)
        return 2

    root = Path(args.root).resolve()
    _configure_android(root, app_id)
    _configure_ios(root, app_id)
    return 0


if __name__ == "__main__":
    sys.exit(main())
