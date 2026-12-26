#!/usr/bin/env python3
"""Unit tests for tools/configure_android_signing.py."""
from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

TOOLS_DIR = Path(__file__).resolve().parent
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

import configure_android_signing as mod  # noqa: E402

SAMPLE_KTS = """plugins {
    id("com.android.application")
    id("kotlin-android")
    id("dev.flutter.flutter-gradle-plugin")
}

android {
    namespace = "cv.opencelst.app"
    compileSdk = flutter.compileSdkVersion

    defaultConfig {
        applicationId = "cv.opencelst.app"
        minSdk = flutter.minSdkVersion
        targetSdk = flutter.targetSdkVersion
        versionCode = flutter.versionCode
        versionName = flutter.versionName
    }

    buildTypes {
        release {
            // TODO: Add your own signing config for the release build.
            // Signing with the debug keys for now, so `flutter run --release` works.
            signingConfig = signingConfigs.getByName("debug")
        }
    }
}

flutter {
    source = "../.."
}
"""

SAMPLE_GROOVY = """plugins {
    id "com.android.application"
    id "kotlin-android"
    id "dev.flutter.flutter-gradle-plugin"
}

android {
    namespace "cv.opencelst.app"
    compileSdk flutter.compileSdkVersion

    defaultConfig {
        applicationId "cv.opencelst.app"
        minSdk flutter.minSdkVersion
        targetSdk flutter.targetSdkVersion
    }

    buildTypes {
        release {
            signingConfig signingConfigs.debug
        }
    }
}

flutter {
    source '../..'
}
"""


class ConfigureAndroidSigningTest(unittest.TestCase):
    def test_patch_kotlin_dsl_and_idempotent(self) -> None:
        patched = mod.patch_build_gradle_kts(SAMPLE_KTS)
        self.assertIn("import java.io.FileInputStream", patched)
        self.assertIn("import java.util.Properties", patched)
        self.assertIn('rootProject.file("key.properties")', patched)
        self.assertIn('create("release")', patched)
        self.assertIn("storePassword", patched)
        self.assertIn("keyPassword", patched)
        self.assertIn("keyAlias", patched)
        self.assertIn("storeFile", patched)
        self.assertIn('signingConfig = signingConfigs.getByName("release")', patched)
        self.assertNotIn('signingConfig = signingConfigs.getByName("debug")', patched)
        # Idempotent
        self.assertEqual(mod.patch_build_gradle_kts(patched), patched)

    def test_patch_groovy_dsl_and_idempotent(self) -> None:
        patched = mod.patch_build_gradle_groovy(SAMPLE_GROOVY)
        self.assertIn("def keystoreProperties = new Properties()", patched)
        self.assertIn("release {", patched)
        self.assertIn("storePassword", patched)
        self.assertIn("keyPassword", patched)
        self.assertIn("keyAlias", patched)
        self.assertIn("storeFile", patched)
        self.assertIn("signingConfig signingConfigs.release", patched)
        self.assertNotIn("signingConfig signingConfigs.debug", patched)
        self.assertEqual(mod.patch_build_gradle_groovy(patched), patched)

    def test_configure_android_signing_prefers_kts(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            gradle = root / "android" / "app" / "build.gradle.kts"
            gradle.parent.mkdir(parents=True)
            gradle.write_text(SAMPLE_KTS, encoding="utf-8")
            out = mod.configure_android_signing(root)
            self.assertEqual(out, gradle)
            self.assertIn('create("release")', gradle.read_text(encoding="utf-8"))

    def test_missing_gradle_file_raises(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            with self.assertRaises(FileNotFoundError):
                mod.configure_android_signing(Path(td))

    def test_missing_build_types_raises(self) -> None:
        with self.assertRaises(RuntimeError):
            mod.patch_build_gradle_kts("android { namespace = \"cv.opencelst.app\" }")


if __name__ == "__main__":
    unittest.main()
