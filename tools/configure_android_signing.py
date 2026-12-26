#!/usr/bin/env python3
"""Configure Android release signing using android/key.properties in Gradle.

Supports both Kotlin DSL (`android/app/build.gradle.kts`, Flutter stable default)
and Groovy DSL (`android/app/build.gradle`). Fails fast when `key.properties`
exists but is incomplete or when the `release` build type would still sign with
the debug key.

Usage:
  python3 tools/configure_android_signing.py --root .
"""
from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

KTS_IMPORTS = (
    "import java.io.FileInputStream",
    "import java.util.Properties",
)

KTS_LOAD_BLOCK = """val keystoreProperties = Properties()
val keystorePropertiesFile = rootProject.file("key.properties")
check(keystorePropertiesFile.exists()) {
    "Missing android/key.properties for release signing"
}
FileInputStream(keystorePropertiesFile).use { keystoreProperties.load(it) }
"""

KTS_SIGNING_BLOCK = """    signingConfigs {
        create("release") {
            keyAlias = keystoreProperties.getProperty("keyAlias")
                ?: error("Missing keyAlias in android/key.properties")
            keyPassword = keystoreProperties.getProperty("keyPassword")
                ?: error("Missing keyPassword in android/key.properties")
            val storeFilePath = keystoreProperties.getProperty("storeFile")
                ?: error("Missing storeFile in android/key.properties")
            storeFile = rootProject.file(storeFilePath)
            storePassword = keystoreProperties.getProperty("storePassword")
                ?: error("Missing storePassword in android/key.properties")
        }
    }

"""

GROOVY_LOAD_BLOCK = """def keystoreProperties = new Properties()
def keystorePropertiesFile = rootProject.file('key.properties')
if (!keystorePropertiesFile.exists()) {
    throw new GradleException('Missing android/key.properties for release signing')
}
keystorePropertiesFile.withInputStream { keystoreProperties.load(it) }
"""

GROOVY_SIGNING_BLOCK = """    signingConfigs {
        release {
            keyAlias keystoreProperties.getProperty('keyAlias')
            keyPassword keystoreProperties.getProperty('keyPassword')
            storeFile rootProject.file(keystoreProperties.getProperty('storeFile'))
            storePassword keystoreProperties.getProperty('storePassword')
        }
    }

"""


def _replace_release_signing_ref(text: str, is_kts: bool) -> str:
    """Replace debug signingConfig inside buildTypes.release with release."""
    pattern = re.compile(r"(\bbuildTypes\s*\{[\s\S]*?\brelease\s*\{)([\s\S]*?)(\n[ \t]*\})")
    debug_ref = (
        re.compile(r'signingConfig\s*=\s*signingConfigs\.getByName\(\s*"debug"\s*\)')
        if is_kts
        else re.compile(r"signingConfig\s*=?\s*signingConfigs\.debug\b")
    )
    release_assign = (
        'signingConfig = signingConfigs.getByName("release")'
        if is_kts
        else "signingConfig signingConfigs.release"
    )
    release_marker = (
        'signingConfigs.getByName("release")' if is_kts else "signingConfigs.release"
    )

    m = pattern.search(text)
    if not m:
        raise RuntimeError("Could not locate buildTypes { release { ... } } block")
    body = m.group(2)
    if debug_ref.search(body):
        new_body = debug_ref.sub(release_assign, body, count=1)
    elif release_marker in body:
        new_body = body
    else:
        indent = "            "
        new_body = f"\n{indent}{release_assign}" + body
    return text[: m.start(2)] + new_body + text[m.end(2) :]


def _assert_release_not_debug(text: str, is_kts: bool) -> None:
    pattern = re.compile(r"\bbuildTypes\s*\{[\s\S]*?\brelease\s*\{([\s\S]*?)\n[ \t]*\}")
    m = pattern.search(text)
    if not m:
        raise RuntimeError("Validation failed: buildTypes.release block missing")
    body = m.group(1)
    if is_kts:
        if 'signingConfigs.getByName("release")' not in body:
            raise RuntimeError("Validation failed: release buildType does not use release signingConfig")
        if 'signingConfigs.getByName("debug")' in body:
            raise RuntimeError("Validation failed: release buildType still references debug signingConfig")
    else:
        if "signingConfigs.release" not in body:
            raise RuntimeError("Validation failed: release buildType does not use release signingConfig")
        if "signingConfigs.debug" in body:
            raise RuntimeError("Validation failed: release buildType still references debug signingConfig")


def patch_build_gradle_kts(text: str) -> str:
    if 'create("release")' in text and 'signingConfigs.getByName("release")' in text:
        _assert_release_not_debug(text, is_kts=True)
        return text

    # 1. Prepend missing Java imports
    missing_imports = [imp for imp in KTS_IMPORTS if imp not in text]
    if missing_imports:
        text = "\n".join(missing_imports) + "\n\n" + text

    # 2. Insert keystoreProperties loader right before `android {`
    if "val keystoreProperties = Properties()" not in text:
        android_match = re.search(r"^android\s*\{", text, flags=re.MULTILINE)
        if not android_match:
            raise RuntimeError("Could not locate `android {` block in build.gradle.kts")
        text = (
            text[: android_match.start()]
            + KTS_LOAD_BLOCK
            + "\n"
            + text[android_match.start() :]
        )

    # 3. Insert signingConfigs right before `buildTypes {`
    if 'create("release")' not in text:
        bt_match = re.search(r"^[ \t]*buildTypes\s*\{", text, flags=re.MULTILINE)
        if not bt_match:
            raise RuntimeError("Could not locate `buildTypes {` block in build.gradle.kts")
        text = text[: bt_match.start()] + KTS_SIGNING_BLOCK + text[bt_match.start() :]

    # 4. Point buildTypes.release to signingConfigs.getByName("release")
    text = _replace_release_signing_ref(text, is_kts=True)

    for needle in ('create("release")', "storePassword", "keyPassword", "keyAlias", "storeFile"):
        if needle not in text:
            raise RuntimeError(f"Validation failed: missing `{needle}` in patched build.gradle.kts")
    _assert_release_not_debug(text, is_kts=True)
    return text


def patch_build_gradle_groovy(text: str) -> str:
    if re.search(r"\bsigningConfigs\s*\{[\s\S]*?\brelease\s*\{", text) and "signingConfigs.release" in text:
        _assert_release_not_debug(text, is_kts=False)
        return text

    if "def keystoreProperties = new Properties()" not in text:
        android_match = re.search(r"^android\s*\{", text, flags=re.MULTILINE)
        if not android_match:
            raise RuntimeError("Could not locate `android {` block in build.gradle")
        text = (
            text[: android_match.start()]
            + GROOVY_LOAD_BLOCK
            + "\n"
            + text[android_match.start() :]
        )

    if not re.search(r"\bsigningConfigs\s*\{[\s\S]*?\brelease\s*\{", text):
        bt_match = re.search(r"^[ \t]*buildTypes\s*\{", text, flags=re.MULTILINE)
        if not bt_match:
            raise RuntimeError("Could not locate `buildTypes {` block in build.gradle")
        text = text[: bt_match.start()] + GROOVY_SIGNING_BLOCK + text[bt_match.start() :]

    text = _replace_release_signing_ref(text, is_kts=False)

    for needle in ("release {", "storePassword", "keyPassword", "keyAlias", "storeFile"):
        if needle not in text:
            raise RuntimeError(f"Validation failed: missing `{needle}` in patched build.gradle")
    _assert_release_not_debug(text, is_kts=False)
    return text


def configure_android_signing(root: Path) -> Path:
    kts = root / "android" / "app" / "build.gradle.kts"
    groovy = root / "android" / "app" / "build.gradle"
    if kts.exists():
        original = kts.read_text(encoding="utf-8")
        updated = patch_build_gradle_kts(original)
        kts.write_text(updated, encoding="utf-8")
        print(f"[signing] Configured release signing in {kts.relative_to(root)}")
        return kts
    if groovy.exists():
        original = groovy.read_text(encoding="utf-8")
        updated = patch_build_gradle_groovy(original)
        groovy.write_text(updated, encoding="utf-8")
        print(f"[signing] Configured release signing in {groovy.relative_to(root)}")
        return groovy
    raise FileNotFoundError("Neither android/app/build.gradle.kts nor android/app/build.gradle found")


def main() -> int:
    ap = argparse.ArgumentParser(description="Configure Android release signing in Gradle")
    ap.add_argument("--root", default=".", help="Flutter project root directory")
    args = ap.parse_args()
    configure_android_signing(Path(args.root).resolve())
    return 0


if __name__ == "__main__":
    sys.exit(main())
