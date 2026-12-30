#!/usr/bin/env python3
"""Configure Android release build optimizations (R8, resource shrinking, native lib compression).

Run right after `flutter create --platforms=android` and `configure_android_signing.py`.
Supports both Kotlin DSL (`android/app/build.gradle.kts`) and Groovy DSL (`android/app/build.gradle`).
"""
from __future__ import annotations

import argparse
import re
import struct
import sys
import zipfile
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

# App update foreground service & cleanup receiver
-keep class cv.opencelst.app.UpdateForegroundService { *; }
-keep class cv.opencelst.app.UpdateCleanupReceiver { *; }

# Shizuku API (binder IPC + reflection for newProcess)
-keep class rikka.shizuku.** { *; }
-keep class moe.shizuku.** { *; }
-dontwarn rikka.shizuku.**
-dontwarn moe.shizuku.**

-dontwarn org.slf4j.**
-dontwarn javax.annotation.**
-dontwarn com.google.android.play.core.**
"""


def _mask_comments(text: str) -> str:
    """Replace // and /* */ comment chars (preserving newlines & indices) with spaces."""
    out = list(text)
    n = len(text)
    i = 0
    while i < n:
        ch = text[i]
        if ch in ('"', "'"):
            quote = ch
            i += 1
            while i < n:
                c = text[i]
                if c == "\\" and i + 1 < n:
                    i += 2
                    continue
                i += 1
                if c == quote:
                    break
            continue
        if ch == "/" and i + 1 < n and text[i + 1] == "/":
            out[i] = " "
            out[i + 1] = " "
            i += 2
            while i < n and text[i] != "\n":
                out[i] = " "
                i += 1
            continue
        if ch == "/" and i + 1 < n and text[i + 1] == "*":
            out[i] = " "
            out[i + 1] = " "
            i += 2
            while i < n:
                if text[i] == "*" and i + 1 < n and text[i + 1] == "/":
                    out[i] = " "
                    out[i + 1] = " "
                    i += 2
                    break
                if text[i] != "\n":
                    out[i] = " "
                i += 1
            continue
        i += 1
    return "".join(out)


def _find_matching_brace(text: str, open_idx: int) -> int:
    """Return index of '}' matching '{' at open_idx, ignoring strings & comments."""
    n = len(text)
    if open_idx >= n or text[open_idx] != "{":
        raise RuntimeError(f"Expected '{{' at offset {open_idx}")
    depth = 0
    i = open_idx
    while i < n:
        ch = text[i]
        if ch in ('"', "'"):
            quote = ch
            i += 1
            while i < n:
                c = text[i]
                if c == "\\" and i + 1 < n:
                    i += 2
                    continue
                i += 1
                if c == quote:
                    break
            continue
        if ch == "/" and i + 1 < n and text[i + 1] == "/":
            i += 2
            while i < n and text[i] != "\n":
                i += 1
            continue
        if ch == "/" and i + 1 < n and text[i + 1] == "*":
            i += 2
            while i < n:
                if text[i] == "*" and i + 1 < n and text[i + 1] == "/":
                    i += 2
                    break
                i += 1
            continue
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return i
        i += 1
    raise RuntimeError(f"Unclosed '{{' starting at offset {open_idx}")


def _find_release_block_span(text: str) -> tuple[int, int]:
    """Locate (body_start, body_end) of buildTypes { release / getByName("release") / named("release") { ... } }."""
    masked = _mask_comments(text)
    bt_match = re.search(r"\bbuildTypes\s*\{", masked)
    if not bt_match:
        raise RuntimeError("Could not locate buildTypes { ... } block")
    bt_open = bt_match.end() - 1
    bt_close = _find_matching_brace(text, bt_open)
    bt_body_masked = masked[bt_open + 1 : bt_close]
    rel_re = re.compile(
        r"""(?:\brelease|\bgetByName\s*\(\s*["']release["']\s*\)|\bnamed\s*\(\s*["']release["']\s*\))\s*\{"""
    )
    rel_match = rel_re.search(bt_body_masked)
    if not rel_match:
        raise RuntimeError("Could not locate buildTypes { release { ... } } block")
    rel_open = bt_open + 1 + rel_match.end() - 1
    rel_close = _find_matching_brace(text, rel_open)
    return rel_open + 1, rel_close


def _ensure_release_block_kts(text: str) -> str:
    body_start, body_end = _find_release_block_span(text)
    body = text[body_start:body_end]
    body_masked = _mask_comments(body)

    # Flip explicit false values in place first (scanning masked text for offsets)
    new_body = body
    for pat, repl in (
        (r"\bisMinifyEnabled\s*=\s*false\b", "isMinifyEnabled = true"),
        (r"\bisShrinkResources\s*=\s*false\b", "isShrinkResources = true"),
    ):
        for m in reversed(list(re.finditer(pat, _mask_comments(new_body)))):
            new_body = new_body[: m.start()] + repl + new_body[m.end() :]

    body_masked = _mask_comments(new_body)
    additions: list[str] = []
    if not re.search(r"\bisMinifyEnabled\s*=\s*true\b", body_masked):
        additions.append("            isMinifyEnabled = true")
    if not re.search(r"\bisShrinkResources\s*=\s*true\b", body_masked):
        additions.append("            isShrinkResources = true")
    if "proguard-rules.pro" not in body_masked:
        additions.append(
            '            proguardFiles(\n'
            '                getDefaultProguardFile("proguard-android-optimize.txt"),\n'
            '                "proguard-rules.pro",\n'
            '            )'
        )
    if additions:
        new_body = "\n" + "\n".join(additions) + new_body
    updated = text[:body_start] + new_body + text[body_end:]
    _assert_release_r8_configured(updated, is_kts=True)
    return updated


def _ensure_packaging_kts(text: str) -> str:
    if "useLegacyPackaging" in _mask_comments(text):
        return text
    block = (
        "\n    packaging {\n"
        "        jniLibs {\n"
        "            useLegacyPackaging = true\n"
        "        }\n"
        "    }\n"
    )
    m = re.search(r"^[ \t]*buildTypes\s*\{", _mask_comments(text), flags=re.MULTILINE)
    if not m:
        return text
    return text[: m.start()] + block + text[m.start() :]


def _ensure_release_block_groovy(text: str) -> str:
    body_start, body_end = _find_release_block_span(text)
    new_body = text[body_start:body_end]
    for pat, repl in (
        (r"\bminifyEnabled\s*=?\s*false\b", "minifyEnabled true"),
        (r"\bshrinkResources\s*=?\s*false\b", "shrinkResources true"),
    ):
        for m in reversed(list(re.finditer(pat, _mask_comments(new_body)))):
            new_body = new_body[: m.start()] + repl + new_body[m.end() :]

    body_masked = _mask_comments(new_body)
    additions: list[str] = []
    if not re.search(r"\bminifyEnabled\s*=?\s*true\b", body_masked):
        additions.append("            minifyEnabled true")
    if not re.search(r"\bshrinkResources\s*=?\s*true\b", body_masked):
        additions.append("            shrinkResources true")
    if "proguard-rules.pro" not in body_masked:
        additions.append(
            "            proguardFiles getDefaultProguardFile('proguard-android-optimize.txt'), 'proguard-rules.pro'"
        )
    if additions:
        new_body = "\n" + "\n".join(additions) + new_body
    updated = text[:body_start] + new_body + text[body_end:]
    _assert_release_r8_configured(updated, is_kts=False)
    return updated


def _ensure_packaging_groovy(text: str) -> str:
    if "useLegacyPackaging" in _mask_comments(text):
        return text
    block = (
        "\n    packagingOptions {\n"
        "        jniLibs {\n"
        "            useLegacyPackaging true\n"
        "        }\n"
        "    }\n"
    )
    m = re.search(r"^[ \t]*buildTypes\s*\{", _mask_comments(text), flags=re.MULTILINE)
    if not m:
        return text
    return text[: m.start()] + block + text[m.start() :]


def _assert_release_r8_configured(text: str, *, is_kts: bool) -> None:
    body_start, body_end = _find_release_block_span(text)
    body_masked = _mask_comments(text[body_start:body_end])
    if is_kts:
        if re.search(r"\bisMinifyEnabled\s*=\s*false\b", body_masked):
            raise RuntimeError("Validation failed: isMinifyEnabled = false in release buildType")
        if re.search(r"\bisShrinkResources\s*=\s*false\b", body_masked):
            raise RuntimeError("Validation failed: isShrinkResources = false in release buildType")
        if not re.search(r"\bisMinifyEnabled\s*=\s*true\b", body_masked):
            raise RuntimeError("Validation failed: missing isMinifyEnabled = true in release buildType")
        if not re.search(r"\bisShrinkResources\s*=\s*true\b", body_masked):
            raise RuntimeError("Validation failed: missing isShrinkResources = true in release buildType")
    else:
        if re.search(r"\bminifyEnabled\s*=?\s*false\b", body_masked):
            raise RuntimeError("Validation failed: minifyEnabled false in release buildType")
        if re.search(r"\bshrinkResources\s*=?\s*false\b", body_masked):
            raise RuntimeError("Validation failed: shrinkResources false in release buildType")
        if not re.search(r"\bminifyEnabled\s*=?\s*true\b", body_masked):
            raise RuntimeError("Validation failed: missing minifyEnabled true in release buildType")
        if not re.search(r"\bshrinkResources\s*=?\s*true\b", body_masked):
            raise RuntimeError("Validation failed: missing shrinkResources true in release buildType")
    if "proguard-android-optimize.txt" not in body_masked:
        raise RuntimeError("Validation failed: missing proguard-android-optimize.txt in release buildType")
    if "proguard-rules.pro" not in body_masked:
        raise RuntimeError("Validation failed: missing proguard-rules.pro in release buildType")


def _read_uleb128(buf: bytes, offset: int) -> tuple[int, int]:
    result = 0
    shift = 0
    while True:
        if offset >= len(buf):
            raise ValueError("Truncated ULEB128 in DEX string table")
        b = buf[offset]
        offset += 1
        result |= (b & 0x7F) << shift
        if (b & 0x80) == 0:
            return result, offset
        shift += 7
        if shift > 35:
            raise ValueError("Invalid ULEB128 in DEX string table")


def _count_repackaged_dex_classes(dex_bytes: bytes, prefix: str = "Lo/") -> tuple[int, int]:
    """Return (total_class_descriptors, matching_prefix_count) from a DEX binary."""
    if len(dex_bytes) < 112 or dex_bytes[:4] != b"dex\n":
        raise ValueError("Invalid DEX header magic")
    string_ids_size, string_ids_off = struct.unpack_from("<II", dex_bytes, 56)
    type_ids_size, type_ids_off = struct.unpack_from("<II", dex_bytes, 64)
    if string_ids_off + string_ids_size * 4 > len(dex_bytes):
        raise ValueError("DEX string_ids table out of bounds")
    if type_ids_off + type_ids_size * 4 > len(dex_bytes):
        raise ValueError("DEX type_ids table out of bounds")

    strings: list[str] = []
    for i in range(string_ids_size):
        (str_data_off,) = struct.unpack_from("<I", dex_bytes, string_ids_off + i * 4)
        _, p = _read_uleb128(dex_bytes, str_data_off)
        end = dex_bytes.find(b"\x00", p)
        if end < 0:
            raise ValueError("Unterminated string in DEX data section")
        strings.append(dex_bytes[p:end].decode("utf-8", errors="replace"))

    total_classes = 0
    repackaged = 0
    for i in range(type_ids_size):
        (desc_idx,) = struct.unpack_from("<I", dex_bytes, type_ids_off + i * 4)
        if desc_idx >= len(strings):
            raise ValueError("DEX type_id descriptor index out of bounds")
        desc = strings[desc_idx]
        if desc.startswith("L") and desc.endswith(";"):
            total_classes += 1
            if desc.startswith(prefix):
                repackaged += 1
    return total_classes, repackaged


def _resolve_mapping_file(root: Path, mapping_file: Path | None) -> Path:
    if mapping_file is not None:
        candidate = mapping_file if mapping_file.is_absolute() else (root / mapping_file)
        if not candidate.is_file() or candidate.stat().st_size <= 0:
            raise RuntimeError(f"R8 mapping file missing or empty: {candidate}")
        return candidate
    candidates = [
        root / "build" / "app" / "outputs" / "mapping" / "release" / "mapping.txt",
        root / "android" / "app" / "build" / "outputs" / "mapping" / "release" / "mapping.txt",
    ]
    for candidate in candidates:
        if candidate.is_file() and candidate.stat().st_size > 0:
            return candidate
    raise RuntimeError(
        "R8 mapping.txt missing or empty (checked: "
        + ", ".join(str(c) for c in candidates)
        + ")"
    )


def verify_android_r8(
    root: Path,
    apk_dir: Path | None = None,
    mapping_file: Path | None = None,
) -> list[str]:
    kts = root / "android" / "app" / "build.gradle.kts"
    groovy = root / "android" / "app" / "build.gradle"
    if kts.exists():
        _assert_release_r8_configured(kts.read_text(encoding="utf-8"), is_kts=True)
    elif groovy.exists():
        _assert_release_r8_configured(groovy.read_text(encoding="utf-8"), is_kts=False)
    else:
        raise FileNotFoundError("Neither android/app/build.gradle.kts nor android/app/build.gradle found")

    proguard_path = root / "android" / "app" / "proguard-rules.pro"
    if not proguard_path.is_file() or not proguard_path.read_text(encoding="utf-8").strip():
        raise RuntimeError(f"Missing or empty proguard rules: {proguard_path}")

    manifest_path = root / "android" / "app" / "src" / "main" / "AndroidManifest.xml"
    if manifest_path.is_file():
        manifest_text = manifest_path.read_text(encoding="utf-8")
        if 'android:allowBackup="false"' not in manifest_text:
            raise RuntimeError(f'AndroidManifest.xml missing android:allowBackup="false": {manifest_path}')
        if re.search(r'android:debuggable\s*=\s*"true"', manifest_text):
            raise RuntimeError(f'AndroidManifest.xml contains android:debuggable="true": {manifest_path}')

    resolved_mapping = _resolve_mapping_file(root, mapping_file)
    mapping_bytes = resolved_mapping.stat().st_size

    resolved_apk_dir = (
        (apk_dir if apk_dir.is_absolute() else (root / apk_dir))
        if apk_dir is not None
        else (root / "build" / "app" / "outputs" / "flutter-apk")
    )
    apks = sorted(resolved_apk_dir.glob("*.apk"))
    if not apks:
        raise FileNotFoundError(f"No APK files found in {resolved_apk_dir}")

    messages: list[str] = []
    for apk in apks:
        with zipfile.ZipFile(apk, "r") as zf:
            names = zf.namelist()
            dex_names = sorted(n for n in names if re.fullmatch(r"classes\d*\.dex", n))
            if not dex_names:
                raise RuntimeError(f"{apk.name}: missing classes*.dex")
            total_classes = 0
            repackaged_count = 0
            for dex_name in dex_names:
                tc, rc = _count_repackaged_dex_classes(zf.read(dex_name))
                total_classes += tc
                repackaged_count += rc
            if repackaged_count <= 0:
                raise RuntimeError(
                    f"{apk.name}: R8 repackaged Lo/* classes not found (total_classes={total_classes})"
                )
            if "resources.arsc" not in names:
                raise RuntimeError(f"{apk.name}: missing resources.arsc")
            res_count = sum(1 for n in names if n.startswith("res/"))
            if res_count <= 0:
                raise RuntimeError(f"{apk.name}: missing res/ entries")

        size_mb = apk.stat().st_size / (1024 * 1024)
        msg = (
            f"[r8 verify OK] {apk.name}: size={size_mb:.1f}MB dex={len(dex_names)} "
            f"classes={total_classes} (repackaged Lo/*={repackaged_count}) "
            f"res={res_count} mapping={mapping_bytes}B"
        )
        print(msg)
        messages.append(msg)
    return messages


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
        _assert_release_r8_configured(updated, is_kts=True)
        kts.write_text(updated, encoding="utf-8")
        print(f"[r8] Configured R8 + shrinkResources + jniLibs compression in {kts.relative_to(root)}")
        return kts
    if groovy.exists():
        updated = _ensure_packaging_groovy(_ensure_release_block_groovy(groovy.read_text(encoding="utf-8")))
        _assert_release_r8_configured(updated, is_kts=False)
        groovy.write_text(updated, encoding="utf-8")
        print(f"[r8] Configured R8 + shrinkResources + jniLibs compression in {groovy.relative_to(root)}")
        return groovy
    raise FileNotFoundError("Neither android/app/build.gradle.kts nor android/app/build.gradle found")


def main() -> int:
    ap = argparse.ArgumentParser(description="Configure or verify Android R8 shrinking & APK size optimization")
    ap.add_argument("--root", default=".", help="Flutter project root directory")
    ap.add_argument("--verify", action="store_true", help="Verify R8 gradle config, mapping.txt, and built APKs")
    ap.add_argument(
        "--apk-dir",
        default="build/app/outputs/flutter-apk",
        help="Directory containing release APKs (relative to --root if not absolute)",
    )
    ap.add_argument(
        "--mapping-file",
        default=None,
        help="Optional explicit path to R8 mapping.txt",
    )
    args = ap.parse_args()
    root = Path(args.root).resolve()
    if args.verify:
        apk_dir = Path(args.apk_dir)
        mapping_file = Path(args.mapping_file) if args.mapping_file else None
        verify_android_r8(root, apk_dir=apk_dir, mapping_file=mapping_file)
    else:
        configure_android_release(root)
    return 0


if __name__ == "__main__":
    sys.exit(main())
