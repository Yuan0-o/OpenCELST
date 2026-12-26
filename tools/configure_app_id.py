#!/usr/bin/env python3
"""Configure unified Android package name, iOS Bundle ID, and macOS bundle/sandbox settings for OpenCELST.

Because `flutter create --org <org> --project-name opencelst .` always joins
`<org>.<project-name>`, run this script after `flutter create` to pin Android
(`namespace`, `applicationId`, `MainActivity` package/path), iOS
(`PRODUCT_BUNDLE_IDENTIFIER`, deployment target, mic permission), and macOS
(`AppInfo.xcconfig`, `PRODUCT_BUNDLE_IDENTIFIER`, deployment target 11.0,
sandbox entitlements, mic permission, Podfile, window size, menu title) to the
exact identifier (default: cv.opencelst.app).

Usage:
  python3 tools/configure_app_id.py --id cv.opencelst.app [--root .]
"""
from __future__ import annotations

import argparse
import os
import plistlib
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
                if (
                    ext == "kt"
                    and "FlutterActivity" in new_content
                    and "setDecorFitsSystemWindows" not in new_content
                ):
                    new_content = (
                        f"package {app_id}\n\n"
                        "import android.graphics.Color\n"
                        "import android.os.Build\n"
                        "import android.os.Bundle\n"
                        "import androidx.core.view.WindowCompat\n"
                        "import io.flutter.embedding.android.FlutterActivity\n\n"
                        "class MainActivity : FlutterActivity() {\n"
                        "    override fun onCreate(savedInstanceState: Bundle?) {\n"
                        "        WindowCompat.setDecorFitsSystemWindows(window, false)\n"
                        '        @Suppress("DEPRECATION")\n'
                        "        window.statusBarColor = Color.TRANSPARENT\n"
                        '        @Suppress("DEPRECATION")\n'
                        "        window.navigationBarColor = Color.TRANSPARENT\n"
                        "        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q) {\n"
                        "            window.isStatusBarContrastEnforced = false\n"
                        "            window.isNavigationBarContrastEnforced = false\n"
                        "        }\n"
                        "        super.onCreate(savedInstanceState)\n"
                        "    }\n"
                        "}\n"
                    )
                target = src_root / pkg_rel / f"MainActivity.{ext}"
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text(new_content, encoding="utf-8")
                if ma.resolve() != target.resolve():
                    old_parent = ma.parent
                    ma.unlink()
                    _prune_empty_dirs(old_parent, src_root)
                print(f"[Android] MainActivity -> {target.relative_to(root)} (package {app_id})")

    # 3. Configure edge-to-edge transparent system bars and themed launch backgrounds
    res_dir = android_dir / "app" / "src" / "main" / "res"
    if res_dir.exists():
        def _launch_bg_xml(hex_color: str) -> str:
            return (
                '<?xml version="1.0" encoding="utf-8"?>\n'
                '<layer-list xmlns:android="http://schemas.android.com/apk/res/android">\n'
                "    <item>\n"
                '        <shape android:shape="rectangle">\n'
                f'            <solid android:color="{hex_color}"/>\n'
                "        </shape>\n"
                "    </item>\n"
                "</layer-list>\n"
            )

        for folder, color in (("drawable", "#F4F7FB"), ("drawable-night", "#0B111C")):
            bg_dir = res_dir / folder
            bg_dir.mkdir(parents=True, exist_ok=True)
            (bg_dir / "launch_background.xml").write_text(_launch_bg_xml(color), encoding="utf-8")

        def _patch_style_block(xml_text: str, style_name: str, bg_color: str | None = None) -> str:
            pat = re.compile(
                rf'(<style\b[^>]*\bname="{re.escape(style_name)}"[^>]*>)(.*?)(</style>)',
                re.DOTALL,
            )

            def _repl(m: re.Match[str]) -> str:
                open_tag, body, close_tag = m.group(1), m.group(2), m.group(3)
                if bg_color is not None:
                    body = re.sub(
                        r'(<item\s+name="android:windowBackground">)\?android:colorBackground(</item>)',
                        rf"\g<1>{bg_color}\g<2>",
                        body,
                    )
                for item_name in ("android:statusBarColor", "android:navigationBarColor"):
                    item_tag = f'<item name="{item_name}">@android:color/transparent</item>'
                    if f'name="{item_name}"' not in body:
                        body = body.rstrip() + f"\n        {item_tag}\n    "
                return f"{open_tag}{body}{close_tag}"

            return pat.sub(_repl, xml_text)

        for folder, bg_hex in (("values", "#F4F7FB"), ("values-night", "#0B111C")):
            styles_path = res_dir / folder / "styles.xml"
            if styles_path.exists():
                stxt = styles_path.read_text(encoding="utf-8")
                stxt = _patch_style_block(stxt, "LaunchTheme")
                stxt = _patch_style_block(stxt, "NormalTheme", bg_color=bg_hex)
                styles_path.write_text(stxt, encoding="utf-8")
        print("[Android] Launch backgrounds & transparent system bar styles updated")

    # 4. Patch AndroidManifest.xml (permissions, label, stale package attribute)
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

    # Bump IPHONEOS_DEPLOYMENT_TARGET < 13.0 -> 13.0 (required by media_kit/record/audioplayers)
    def _bump_ios_target(m: re.Match[str]) -> str:
        prefix, ver, suffix = m.group(1), m.group(2), m.group(3)
        try:
            major = int(ver.split(".")[0])
        except ValueError:
            return m.group(0)
        return f"{prefix}13.0{suffix}" if major < 13 else m.group(0)

    new_txt, bumped = re.subn(
        r"(IPHONEOS_DEPLOYMENT_TARGET\s*=\s*)(\d+(?:\.\d+)?)(;)",
        _bump_ios_target,
        new_txt,
    )
    pbxproj.write_text(new_txt, encoding="utf-8")

    confirmed = sorted(
        {l.strip() for l in new_txt.splitlines() if "PRODUCT_BUNDLE_IDENTIFIER" in l}
    )
    print(f"[iOS] {pbxproj.relative_to(root)} ({count} bundle IDs, {bumped} deployment targets checked):")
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

    # 3. Bump ios/Flutter/AppFrameworkInfo.plist MinimumOSVersion if < 13.0
    fw_plist = ios_dir / "Flutter" / "AppFrameworkInfo.plist"
    if fw_plist.exists():
        ftxt = fw_plist.read_text(encoding="utf-8")
        ftxt_new = re.sub(
            r"(<key>MinimumOSVersion</key>\s*<string>)(?:[0-9]|1[0-2])(?:\.[0-9]+)*(</string>)",
            r"\g<1>13.0\g<2>",
            ftxt,
        )
        if ftxt_new != ftxt:
            fw_plist.write_text(ftxt_new, encoding="utf-8")
            print(f"[iOS] {fw_plist.relative_to(root)} bumped MinimumOSVersion -> 13.0")

    # 4. Patch ios/Podfile if present to enforce iOS 13.0 across all pods
    podfile = ios_dir / "Podfile"
    if podfile.exists():
        podtxt = podfile.read_text(encoding="utf-8")
        if re.search(r"^\s*#\s*platform\s+:ios\s*,", podtxt, flags=re.MULTILINE):
            podtxt = re.sub(
                r"^\s*#\s*platform\s+:ios\s*,\s*['\"][^'\"]+['\"]",
                "platform :ios, '13.0'",
                podtxt,
                count=1,
                flags=re.MULTILINE,
            )
        elif re.search(r"^\s*platform\s+:ios\s*,", podtxt, flags=re.MULTILINE):
            podtxt = re.sub(
                r"^(\s*platform\s+:ios\s*,\s*)['\"](?:[0-9]|1[0-2])(?:\.[0-9]+)*['\"]",
                r"\1'13.0'",
                podtxt,
                count=1,
                flags=re.MULTILINE,
            )
        else:
            podtxt = "platform :ios, '13.0'\n" + podtxt

        if "IPHONEOS_DEPLOYMENT_TARGET" not in podtxt and "flutter_additional_ios_build_settings(target)" in podtxt:
            podtxt = podtxt.replace(
                "flutter_additional_ios_build_settings(target)",
                "flutter_additional_ios_build_settings(target)\n"
                "    target.build_configurations.each do |config|\n"
                "      config.build_settings['IPHONEOS_DEPLOYMENT_TARGET'] = '13.0'\n"
                "    end",
                1,
            )
        podfile.write_text(podtxt, encoding="utf-8")
        print(f"[iOS] {podfile.relative_to(root)} updated (platform :ios, '13.0')")


def _parse_version_tuple(ver: str) -> tuple[int, int] | None:
    parts = ver.strip().split(".")
    try:
        major = int(parts[0])
        minor = int(parts[1]) if len(parts) > 1 else 0
        return (major, minor)
    except (ValueError, IndexError):
        return None


def _configure_macos(root: Path, app_id: str) -> None:
    macos_dir = root / "macos"
    if not macos_dir.exists():
        return

    # 1. Patch macos/Runner/Configs/AppInfo.xcconfig
    appinfo = macos_dir / "Runner" / "Configs" / "AppInfo.xcconfig"
    if appinfo.exists():
        txt = appinfo.read_text(encoding="utf-8")
        new_txt, name_count = re.subn(
            r'^([ \t]*PRODUCT_NAME\s*=\s*).*$',
            r'\1OpenCELST',
            txt,
            flags=re.MULTILINE,
        )
        new_txt, id_count = re.subn(
            r'^([ \t]*PRODUCT_BUNDLE_IDENTIFIER\s*=\s*).*$',
            rf'\1{app_id}',
            new_txt,
            flags=re.MULTILINE,
        )
        if name_count == 0:
            new_txt = new_txt.rstrip() + "\nPRODUCT_NAME = OpenCELST\n"
        if id_count == 0:
            new_txt = new_txt.rstrip() + f"\nPRODUCT_BUNDLE_IDENTIFIER = {app_id}\n"
        appinfo.write_text(new_txt, encoding="utf-8")

        if "PRODUCT_NAME = OpenCELST" not in new_txt or f"PRODUCT_BUNDLE_IDENTIFIER = {app_id}" not in new_txt:
            raise RuntimeError(f"{appinfo} 写入校验失败: PRODUCT_NAME / PRODUCT_BUNDLE_IDENTIFIER")
        print(f"[macOS] {appinfo.relative_to(root)} updated (OpenCELST, {app_id})")

    # 2. Patch macos/Runner.xcodeproj/project.pbxproj
    pbxproj = macos_dir / "Runner.xcodeproj" / "project.pbxproj"
    if pbxproj.exists():
        txt = pbxproj.read_text(encoding="utf-8")

        def _repl_mac_bundle_id(m: re.Match[str]) -> str:
            prefix, raw_val, suffix = m.group(1), m.group(2), m.group(3)
            val = raw_val.strip().strip('"')
            if "$(" in val:
                return m.group(0)
            if val.endswith(".RunnerTests"):
                return f"{prefix}{app_id}.RunnerTests{suffix}"
            return f"{prefix}{app_id}{suffix}"

        new_txt, bid_count = re.subn(
            r'(PRODUCT_BUNDLE_IDENTIFIER\s*=\s*)([^;]+)(;)',
            _repl_mac_bundle_id,
            txt,
        )

        def _bump_mac_target(m: re.Match[str]) -> str:
            prefix, ver, suffix = m.group(1), m.group(2), m.group(3)
            vt = _parse_version_tuple(ver)
            if vt is None:
                return m.group(0)
            return f"{prefix}11.0{suffix}" if vt < (11, 0) else m.group(0)

        new_txt, tgt_count = re.subn(
            r'(MACOSX_DEPLOYMENT_TARGET\s*=\s*)(\d+(?:\.\d+)?)(;)',
            _bump_mac_target,
            new_txt,
        )
        pbxproj.write_text(new_txt, encoding="utf-8")
        print(f"[macOS] {pbxproj.relative_to(root)} ({bid_count} bundle IDs, {tgt_count} deployment targets checked)")

    # 3. Patch macos/Runner/Info.plist (preserve $(PRODUCT_BUNDLE_IDENTIFIER) & $(PRODUCT_NAME))
    plist_path = macos_dir / "Runner" / "Info.plist"
    if plist_path.exists():
        with plist_path.open("rb") as f:
            info = plistlib.load(f)
        if not str(info.get("NSMicrophoneUsageDescription", "")).strip():
            info["NSMicrophoneUsageDescription"] = MIC_USAGE_ZH
        info["CFBundleDisplayName"] = "OpenCELST"
        with plist_path.open("wb") as f:
            plistlib.dump(info, f, sort_keys=False)
        print(f"[macOS] {plist_path.relative_to(root)} updated (display name + mic permission)")

    # 4. Patch macOS entitlements (sandbox + network client + audio input + user-selected read-only)
    required_entitlements = {
        "com.apple.security.app-sandbox": True,
        "com.apple.security.network.client": True,
        "com.apple.security.device.audio-input": True,
        "com.apple.security.files.user-selected.read-only": True,
    }
    for ent_name in ("DebugProfile.entitlements", "Release.entitlements"):
        ent_path = macos_dir / "Runner" / ent_name
        if not ent_path.exists():
            continue
        with ent_path.open("rb") as f:
            ent = plistlib.load(f)
        if not isinstance(ent, dict):
            ent = {}
        ent.update(required_entitlements)
        with ent_path.open("wb") as f:
            plistlib.dump(ent, f, sort_keys=False)
        print(f"[macOS] {ent_path.relative_to(root)} updated (sandbox/network/audio-input/file-picker)")

    # 5. Patch macos/Podfile to enforce macOS 11.0 across all pods
    podfile = macos_dir / "Podfile"
    if podfile.exists():
        podtxt = podfile.read_text(encoding="utf-8")
        commented_re = r"^\s*#\s*platform\s+:(osx|macos)\s*,\s*['\"][^'\"]+['\"]"
        active_re = r"^(\s*platform\s+:(osx|macos)\s*,\s*)['\"]([^'\"]+)['\"]"
        if re.search(commented_re, podtxt, flags=re.MULTILINE):
            podtxt = re.sub(
                commented_re,
                "platform :osx, '11.0'",
                podtxt,
                count=1,
                flags=re.MULTILINE,
            )
        elif re.search(active_re, podtxt, flags=re.MULTILINE):
            def _bump_pod_platform(m: re.Match[str]) -> str:
                vt = _parse_version_tuple(m.group(3))
                if vt is not None and vt < (11, 0):
                    return "platform :osx, '11.0'"
                return m.group(0)

            podtxt = re.sub(
                active_re,
                _bump_pod_platform,
                podtxt,
                count=1,
                flags=re.MULTILINE,
            )
        else:
            podtxt = "platform :osx, '11.0'\n" + podtxt

        if (
            "MACOSX_DEPLOYMENT_TARGET" not in podtxt
            and "flutter_additional_macos_build_settings(target)" in podtxt
        ):
            podtxt = podtxt.replace(
                "flutter_additional_macos_build_settings(target)",
                "flutter_additional_macos_build_settings(target)\n"
                "    target.build_configurations.each do |config|\n"
                "      config.build_settings['MACOSX_DEPLOYMENT_TARGET'] = '11.0'\n"
                "    end",
                1,
            )
        podfile.write_text(podtxt, encoding="utf-8")
        print(f"[macOS] {podfile.relative_to(root)} updated (platform :osx, '11.0')")

    # 6. Patch macos/Runner/MainFlutterWindow.swift (desktop default & minimum size + title)
    win_swift = macos_dir / "Runner" / "MainFlutterWindow.swift"
    if win_swift.exists():
        stxt = win_swift.read_text(encoding="utf-8")
        if "self.minSize" not in stxt:
            marker = "self.setFrame(windowFrame, display: true)"
            if marker in stxt:
                snippet = (
                    f"{marker}\n"
                    "    self.setContentSize(NSSize(width: 1200, height: 780))\n"
                    "    self.minSize = NSSize(width: 900, height: 640)\n"
                    '    self.title = "OpenCELST"\n'
                    "    self.center()"
                )
                stxt = stxt.replace(marker, snippet, 1)
                win_swift.write_text(stxt, encoding="utf-8")
                print(f"[macOS] {win_swift.relative_to(root)} updated (1200x780, min 900x640, centered)")

    # 7. Patch macos/Runner/Base.lproj/MainMenu.xib menu titles
    main_menu = macos_dir / "Runner" / "Base.lproj" / "MainMenu.xib"
    if main_menu.exists():
        xtxt = main_menu.read_text(encoding="utf-8")
        new_xtxt = xtxt
        for old, new in (
            ("About opencelst", "About OpenCELST"),
            ("Hide opencelst", "Hide OpenCELST"),
            ("Quit opencelst", "Quit OpenCELST"),
            ('title="opencelst"', 'title="OpenCELST"'),
        ):
            new_xtxt = new_xtxt.replace(old, new)
        if new_xtxt != xtxt:
            main_menu.write_text(new_xtxt, encoding="utf-8")
            print(f"[macOS] {main_menu.relative_to(root)} updated (menu titles -> OpenCELST)")


def _configure_linux(root: Path, app_id: str) -> None:
    linux_dir = root / "linux"
    if not linux_dir.exists():
        return

    cmake_path = linux_dir / "CMakeLists.txt"
    if not cmake_path.exists():
        return

    txt = cmake_path.read_text(encoding="utf-8")
    new_txt, count = re.subn(
        r'(set\(\s*APPLICATION_ID\s+")[^"]+("\s*\))',
        rf"\g<1>{app_id}\g<2>",
        txt,
    )
    if count == 0:
        raise RuntimeError(f"{cmake_path} 未匹配到 set(APPLICATION_ID \"...\")")
    if f'set(APPLICATION_ID "{app_id}")' not in new_txt:
        raise RuntimeError(f"{cmake_path} 写入校验失败: {app_id}")
    cmake_path.write_text(new_txt, encoding="utf-8")
    print(f"[Linux] {cmake_path.relative_to(root)} updated (APPLICATION_ID = {app_id})")


def main() -> int:
    ap = argparse.ArgumentParser(description="统一配置 Android 包名、iOS Bundle ID 与 macOS/Linux 应用配置")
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
    _configure_macos(root, app_id)
    _configure_linux(root, app_id)
    return 0


if __name__ == "__main__":
    sys.exit(main())
