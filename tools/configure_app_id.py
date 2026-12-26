#!/usr/bin/env python3
"""Configure unified Android package name and iOS Bundle ID for generated Flutter scaffolding.

Usage:
  python3 tools/configure_app_id.py --id cv.opencelst.app [--root .]
"""
import argparse
import re
import sys
from pathlib import Path

APP_LABEL = "OpenCELST"
IOS_MIC_USAGE = "OpenCELST 需要使用麦克风进行英语听说考试录音与评分"


def _prune_empty_dirs(start: Path, stop: Path) -> None:
    cur = start
    while cur != stop and cur.exists():
        try:
            cur.rmdir()
        except OSError:
            break
        cur = cur.parent


def configure_android(root: Path, app_id: str) -> None:
    android_dir = root / "android"
    if not android_dir.exists():
        return

    id_path = Path(*app_id.split("."))
    app_dir = android_dir / "app"
    gradle_files = [
        p for p in (app_dir / "build.gradle.kts", app_dir / "build.gradle") if p.exists()
    ]
    if not gradle_files:
        raise FileNotFoundError(f"No build.gradle(.kts) found under {app_dir}")

    for gf in gradle_files:
        txt = gf.read_text(encoding="utf-8")
        txt, ns_count = re.subn(
            r'(\bnamespace\s*(?:=\s*)?["\'])([^"\']+)(["\'])',
            rf"\g<1>{app_id}\g<3>",
            txt,
        )
        txt, aid_count = re.subn(
            r'(\bapplicationId\s*(?:=\s*)?["\'])([^"\']+)(["\'])',
            rf"\g<1>{app_id}\g<3>",
            txt,
        )
        if ns_count == 0 and aid_count == 0:
            raise ValueError(f"Could not find namespace or applicationId in {gf}")
        gf.write_text(txt, encoding="utf-8")
        assert app_id in txt, f"{app_id} missing after patching {gf}"
        print(f"[Android] Patched {gf.relative_to(root)}:")
        for line in txt.splitlines():
            if re.search(r"\b(namespace|applicationId)\b", line):
                print(f"  {line.strip()}")

    # Move & update MainActivity.kt / MainActivity.java
    src_main = app_dir / "src" / "main"
    for lang in ("kotlin", "java"):
        lang_dir = src_main / lang
        if not lang_dir.exists():
            continue
        for ext in ("kt", "java"):
            for ma in list(lang_dir.rglob(f"MainActivity.{ext}")):
                old_txt = ma.read_text(encoding="utf-8")
                semi = ";" if ext == "java" else ""
                new_txt, pkg_count = re.subn(
                    r"^package\s+[^\s;]+;?",
                    f"package {app_id}{semi}",
                    old_txt,
                    count=1,
                    flags=re.MULTILINE,
                )
                if pkg_count == 0:
                    new_txt = f"package {app_id}{semi}\n\n{old_txt}"
                target = lang_dir / id_path / f"MainActivity.{ext}"
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text(new_txt, encoding="utf-8")
                if ma.resolve() != target.resolve():
                    old_parent = ma.parent
                    ma.unlink()
                    _prune_empty_dirs(old_parent, lang_dir)
                print(f"[Android] MainActivity -> {target.relative_to(root)} (package {app_id})")

    # Patch AndroidManifest.xml
    manifest = src_main / "AndroidManifest.xml"
    if manifest.exists():
        mtxt = manifest.read_text(encoding="utf-8")
        mtxt = mtxt.replace("cv.opencelst.opencelst", app_id)
        mtxt = mtxt.replace("org.opencelst.opencelst", app_id)
        mtxt = re.sub(
            r'(<application\b[^>]*\bandroid:label=")[^"]*(")',
            rf"\g<1>{APP_LABEL}\g<2>",
            mtxt,
            count=1,
        )
        perms = []
        if "android.permission.INTERNET" not in mtxt:
            perms.append('    <uses-permission android:name="android.permission.INTERNET"/>')
        if "android.permission.RECORD_AUDIO" not in mtxt:
            perms.append('    <uses-permission android:name="android.permission.RECORD_AUDIO"/>')
        if perms:
            mtxt = mtxt.replace("<application", "\n".join(perms) + "\n    <application", 1)
        manifest.write_text(mtxt, encoding="utf-8")
        print(f"[Android] Patched {manifest.relative_to(root)} (label={APP_LABEL}, permissions ensured)")


def configure_ios(root: Path, app_id: str) -> None:
    ios_dir = root / "ios"
    if not ios_dir.exists():
        return

    pbxproj = ios_dir / "Runner.xcodeproj" / "project.pbxproj"
    if pbxproj.exists():
        txt = pbxproj.read_text(encoding="utf-8")

        def _replace_bundle_id(m: re.Match[str]) -> str:
            prefix, val, suffix = m.group(1), m.group(2), m.group(3)
            if val.endswith(".RunnerTests"):
                return f"{prefix}{app_id}.RunnerTests{suffix}"
            return f"{prefix}{app_id}{suffix}"

        txt, count = re.subn(
            r"(PRODUCT_BUNDLE_IDENTIFIER\s*=\s*)([^;\s]+)(\s*;)",
            _replace_bundle_id,
            txt,
        )
        if count == 0:
            raise ValueError(f"No PRODUCT_BUNDLE_IDENTIFIER found in {pbxproj}")
        pbxproj.write_text(txt, encoding="utf-8")
        assert f"PRODUCT_BUNDLE_IDENTIFIER = {app_id};" in txt, (
            f"PRODUCT_BUNDLE_IDENTIFIER = {app_id}; missing after patching {pbxproj}"
        )
        assert "cv.opencelst.opencelst" not in txt and "org.opencelst" not in txt, (
            f"Stale org/bundle ID remains in {pbxproj}"
        )
        print(f"[iOS] Patched {pbxproj.relative_to(root)}:")
        for line in txt.splitlines():
            if "PRODUCT_BUNDLE_IDENTIFIER" in line:
                print(f"  {line.strip()}")

    info_plist = ios_dir / "Runner" / "Info.plist"
    if info_plist.exists():
        ptxt = info_plist.read_text(encoding="utf-8")
        ptxt = re.sub(
            r"(<key>CFBundleDisplayName</key>\s*<string>)[^<]*(</string>)",
            rf"\g<1>{APP_LABEL}\g<2>",
            ptxt,
            count=1,
        )
        if "NSMicrophoneUsageDescription" not in ptxt:
            mic_block = (
                f"\t<key>NSMicrophoneUsageDescription</key>\n"
                f"\t<string>{IOS_MIC_USAGE}</string>\n"
            )
            idx = ptxt.rfind("</dict>")
            if idx != -1:
                ptxt = ptxt[:idx] + mic_block + ptxt[idx:]
        info_plist.write_text(ptxt, encoding="utf-8")
        print(f"[iOS] Patched {info_plist.relative_to(root)} (displayName={APP_LABEL}, mic usage ensured)")


def main() -> int:
    parser = argparse.ArgumentParser(description="Set unified Android package name & iOS Bundle ID.")
    parser.add_argument("--id", dest="app_id", default="cv.opencelst.app", help="Exact app/bundle ID")
    parser.add_argument("--root", default=".", help="Flutter project root directory")
    args = parser.parse_args()

    app_id = args.app_id.strip()
    if not re.fullmatch(r"[a-zA-Z][a-zA-Z0-9_]*(\.[a-zA-Z][a-zA-Z0-9_]*)+", app_id):
        print(f"Invalid app ID: {app_id}", file=sys.stderr)
        return 2

    root = Path(args.root).resolve()
    configure_android(root, app_id)
    configure_ios(root, app_id)
    return 0


if __name__ == "__main__":
    sys.exit(main())
