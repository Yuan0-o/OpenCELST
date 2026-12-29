#!/usr/bin/env python3
"""Configure Android release build optimizations (R8, resource shrinking, native lib compression).

Run right after `flutter create --platforms=android` and `configure_android_signing.py`.
Supports both Kotlin DSL (`android/app/build.gradle.kts`) and Groovy DSL (`android/app/build.gradle`).
"""
from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

PROGUARD_RULES = """# OpenCELST R8 / ProGuard keep rules
-keepattributes *Annotation*,Signature,InnerClasses,EnclosingMethod
-renamesourcefileattribute SourceFile
-repackageclasses 'o'
-allowaccessmodification

# Strip verbose/debug/info logs in release builds
-assumenosideeffects class android.util.Log {
    public static boolean isLoggable(java.lang.String, int);
    public static int v(...);
    public static int d(...);
    public static int i(...);
}

# Flutter embedding & plugins
-keep class io.flutter.app.** { *; }
-keep class io.flutter.plugin.** { *; }
-keep class io.flutter.util.** { *; }
-keep class io.flutter.view.** { *; }
-keep class io.flutter.** { *; }
-keep class io.flutter.plugins.** { *; }
-keep class io.flutter.plugins.webviewflutter.** { *; }
-keep class io.flutter.plugins.sharedpreferences.** { *; }

# media_kit / libmpv JNI
-keep class com.alexmercerind.media_kit_video.** { *; }
-keep class com.alexmercerind.mediakitandroidhelper.** { *; }
-keep class in.alexmercerind.** { *; }
-keepclasseswithmembernames class * { native <methods>; }

# record / audioplayers / file_picker
-keep class com.llfbandit.record.** { *; }
-keep class xyz.luan.audioplayers.** { *; }
-keep class com.mr.flutter.plugin.filepicker.** { *; }

# Shizuku API (binder IPC + reflection for newProcess)
-keep class rikka.shizuku.** { *; }
-keep class moe.shizuku.** { *; }
-dontwarn rikka.shizuku.**
-dontwarn moe.shizuku.**

-dontwarn org.slf4j.**
-dontwarn javax.annotation.**
-dontwarn com.google.android.play.core.**
"""


def _ensure_release_block_kts(text: str) -> str:
    if "isMinifyEnabled = true" in text and "isShrinkResources = true" in text:
        return text
    pattern = re.compile(r"(\bbuildTypes\s*\{[\s\S]*?\brelease\s*\{)([\s\S]*?)(\n[ \t]*\})")
    m = pattern.search(text)
    if not m:
        raise RuntimeError("Could not locate buildTypes { release { ... } } in build.gradle.kts")
    body = m.group(2)
    additions: list[str] = []
    if "isMinifyEnabled" not in body:
        additions.append("            isMinifyEnabled = true")
    if "isShrinkResources" not in body:
        additions.append("            isShrinkResources = true")
    if "proguard-rules.pro" not in body:
        additions.append(
            '            proguardFiles(\n'
            '                getDefaultProguardFile("proguard-android-optimize.txt"),\n'
            '                "proguard-rules.pro",\n'
            '            )'
        )
    if additions:
        body = "\n" + "\n".join(additions) + body
    return text[: m.start(2)] + body + text[m.end(2) :]


def _ensure_packaging_kts(text: str) -> str:
    if "useLegacyPackaging" in text:
        return text
    block = (
        "\n    packaging {\n"
        "        jniLibs {\n"
        "            useLegacyPackaging = true\n"
        "        }\n"
        "    }\n"
    )
    m = re.search(r"^[ \t]*buildTypes\s*\{", text, flags=re.MULTILINE)
    if not m:
        return text
    return text[: m.start()] + block + text[m.start() :]


def _ensure_release_block_groovy(text: str) -> str:
    if "minifyEnabled true" in text and "shrinkResources true" in text:
        return text
    pattern = re.compile(r"(\bbuildTypes\s*\{[\s\S]*?\brelease\s*\{)([\s\S]*?)(\n[ \t]*\})")
    m = pattern.search(text)
    if not m:
        raise RuntimeError("Could not locate buildTypes { release { ... } } in build.gradle")
    body = m.group(2)
    additions: list[str] = []
    if "minifyEnabled" not in body:
        additions.append("            minifyEnabled true")
    if "shrinkResources" not in body:
        additions.append("            shrinkResources true")
    if "proguard-rules.pro" not in body:
        additions.append(
            "            proguardFiles getDefaultProguardFile('proguard-android-optimize.txt'), 'proguard-rules.pro'"
        )
    if additions:
        body = "\n" + "\n".join(additions) + body
    return text[: m.start(2)] + body + text[m.end(2) :]


def _ensure_packaging_groovy(text: str) -> str:
    if "useLegacyPackaging" in text:
        return text
    block = (
        "\n    packagingOptions {\n"
        "        jniLibs {\n"
        "            useLegacyPackaging true\n"
        "        }\n"
        "    }\n"
    )
    m = re.search(r"^[ \t]*buildTypes\s*\{", text, flags=re.MULTILINE)
    if not m:
        return text
    return text[: m.start()] + block + text[m.start() :]


def _harden_manifest(root: Path) -> bool:
    manifest_path = root / "android" / "app" / "src" / "main" / "AndroidManifest.xml"
    if not manifest_path.is_file():
        return False
    text = manifest_path.read_text(encoding="utf-8")
    updated = text
    # Remove any explicit android:debuggable="true"
    updated = re.sub(r'\s+android:debuggable\s*=\s*"true"', "", updated)
    # Enforce android:allowBackup="false" on <application ...>
    if re.search(r'<application\b[^>]*android:allowBackup\s*=', updated, flags=re.DOTALL):
        updated = re.sub(
            r'(<application\b[^>]*?android:allowBackup\s*=\s*")[^"]*(")',
            r'\g<1>false\g<2>',
            updated,
            count=1,
            flags=re.DOTALL,
        )
    else:
        updated = re.sub(
            r"(<application\b)",
            r'\g<1>\n        android:allowBackup="false"',
            updated,
            count=1,
        )
    if updated != text:
        manifest_path.write_text(updated, encoding="utf-8")
        print(f"[r8] Hardened AndroidManifest.xml (allowBackup=false) at {manifest_path.relative_to(root)}")
        return True
    return False


def configure_android_release(root: Path) -> Path:
    proguard_path = root / "android" / "app" / "proguard-rules.pro"
    proguard_path.parent.mkdir(parents=True, exist_ok=True)
    proguard_path.write_text(PROGUARD_RULES, encoding="utf-8")
    _harden_manifest(root)

    kts = root / "android" / "app" / "build.gradle.kts"
    groovy = root / "android" / "app" / "build.gradle"
    if kts.exists():
        updated = _ensure_packaging_kts(_ensure_release_block_kts(kts.read_text(encoding="utf-8")))
        kts.write_text(updated, encoding="utf-8")
        print(f"[r8] Configured R8 + shrinkResources + jniLibs compression in {kts.relative_to(root)}")
        return kts
    if groovy.exists():
        updated = _ensure_packaging_groovy(_ensure_release_block_groovy(groovy.read_text(encoding="utf-8")))
        groovy.write_text(updated, encoding="utf-8")
        print(f"[r8] Configured R8 + shrinkResources + jniLibs compression in {groovy.relative_to(root)}")
        return groovy
    raise FileNotFoundError("Neither android/app/build.gradle.kts nor android/app/build.gradle found")


def main() -> int:
    ap = argparse.ArgumentParser(description="Configure Android R8 shrinking & APK size optimization")
    ap.add_argument("--root", default=".", help="Flutter project root directory")
    args = ap.parse_args()
    configure_android_release(Path(args.root).resolve())
    return 0


if __name__ == "__main__":
    sys.exit(main())
