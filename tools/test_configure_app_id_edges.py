#!/usr/bin/env python3
"""Edge-case unit tests for tools/configure_app_id.py (pure stdlib)."""
from __future__ import annotations

import plistlib
import sys
import tempfile
import unittest
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT_DIR / "tools"))

import configure_app_id as cai  # noqa: E402


class ConfigureAppIdEdgeTests(unittest.TestCase):
    def test_prune_empty_dirs_and_parse_version_tuple(self) -> None:
        self.assertEqual(cai._parse_version_tuple("14.0"), (14, 0))
        self.assertEqual(cai._parse_version_tuple("13.2.1"), (13, 2))
        self.assertEqual(cai._parse_version_tuple("12"), (12, 0))
        self.assertIsNone(cai._parse_version_tuple(""))
        self.assertIsNone(cai._parse_version_tuple("abc.def"))

        with tempfile.TemporaryDirectory() as td:
            stop = Path(td) / "src"
            deep = stop / "com" / "example" / "old"
            deep.mkdir(parents=True)
            cai._prune_empty_dirs(deep, stop)
            self.assertTrue(stop.exists())
            self.assertFalse((stop / "com").exists())

            keep_parent = stop / "a" / "b"
            keep_parent.mkdir(parents=True)
            (stop / "a" / "keep.txt").write_text("x", encoding="utf-8")
            cai._prune_empty_dirs(keep_parent, stop)
            self.assertFalse(keep_parent.exists())
            self.assertTrue((stop / "a").exists())

    def test_configure_android_groovy_and_java_idempotent(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            gradle = root / "android" / "app" / "build.gradle"
            gradle.parent.mkdir(parents=True)
            gradle.write_text(
                "android {\n"
                "    namespace 'com.example.opencelst'\n"
                "    defaultConfig {\n"
                "        applicationId 'com.example.opencelst'\n"
                "    }\n"
                "}\n",
                encoding="utf-8",
            )
            java_ma = root / "android" / "app" / "src" / "main" / "java" / "com" / "example" / "opencelst" / "MainActivity.java"
            java_ma.parent.mkdir(parents=True)
            java_ma.write_text(
                "package com.example.opencelst;\n"
                "public class MainActivity {}\n",
                encoding="utf-8",
            )
            cai._configure_android(root, "cv.opencelst.app")
            cai._configure_android(root, "cv.opencelst.app")

            gtxt = gradle.read_text(encoding="utf-8")
            self.assertIn('namespace "cv.opencelst.app"', gtxt)
            self.assertIn('applicationId "cv.opencelst.app"', gtxt)
            self.assertIn("dev.rikka.shizuku:api:13.1.5", gtxt)
            self.assertIn("dev.rikka.shizuku:provider:13.1.5", gtxt)
            self.assertEqual(gtxt.count("dev.rikka.shizuku:api"), 1)
            new_java = root / "android" / "app" / "src" / "main" / "java" / "cv" / "opencelst" / "app" / "MainActivity.java"
            self.assertTrue(new_java.is_file())
            self.assertIn("package cv.opencelst.app;", new_java.read_text(encoding="utf-8"))
            self.assertFalse((root / "android" / "app" / "src" / "main" / "java" / "com").exists())

    def test_configure_android_kotlin_idempotent(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            gradle = root / "android" / "app" / "build.gradle.kts"
            gradle.parent.mkdir(parents=True)
            gradle.write_text(
                'android {\n    namespace = "com.example.old"\n    defaultConfig {\n        applicationId = "com.example.old"\n    }\n}\n',
                encoding="utf-8",
            )
            kt_ma = root / "android" / "app" / "src" / "main" / "kotlin" / "com" / "example" / "old" / "MainActivity.kt"
            kt_ma.parent.mkdir(parents=True)
            kt_ma.write_text(
                "package com.example.old\n\nimport io.flutter.embedding.android.FlutterActivity\nclass MainActivity : FlutterActivity()\n",
                encoding="utf-8",
            )
            res_dir = root / "android" / "app" / "src" / "main" / "res"
            res_dir.mkdir(parents=True)
            manifest = root / "android" / "app" / "src" / "main" / "AndroidManifest.xml"
            manifest.write_text(
                '<manifest xmlns:android="http://schemas.android.com/apk/res/android">\n'
                '    <application android:label="opencelst">\n'
                '    </application>\n'
                '</manifest>\n',
                encoding="utf-8",
            )
            cai._configure_android(root, "cv.opencelst.app")
            cai._configure_android(root, "cv.opencelst.app")

            gtxt = gradle.read_text(encoding="utf-8")
            self.assertIn('implementation("dev.rikka.shizuku:api:13.1.5")', gtxt)
            self.assertIn('implementation("dev.rikka.shizuku:provider:13.1.5")', gtxt)
            self.assertEqual(gtxt.count("dev.rikka.shizuku:api"), 1)

            new_kt = root / "android" / "app" / "src" / "main" / "kotlin" / "cv" / "opencelst" / "app" / "MainActivity.kt"
            self.assertTrue(new_kt.is_file())
            txt = new_kt.read_text(encoding="utf-8")
            self.assertTrue(txt.startswith("package cv.opencelst.app"))
            self.assertIn("cv.opencelst.app/browser", txt)
            self.assertIn("cv.opencelst.app/notifications", txt)
            self.assertIn("cv.opencelst.app/updater", txt)
            self.assertIn("Shizuku", txt)
            self.assertIn("FileProvider", txt)
            self.assertIn("pm install -r -S", txt)
            self.assertIn("cmd package install -r -S", txt)
            self.assertIn("runShizukuInstallCmd", txt)
            self.assertIn('val shizukuReady = queryShizukuStatus() == "ready"', txt)
            self.assertNotIn("preferShizuku && queryShizukuStatus()", txt)
            self.assertIn("apkFile.delete()", txt)
            self.assertIn("canRequestPackageInstalls", txt)
            self.assertIn("requestInstallPackagesPermission", txt)
            self.assertIn("ACTION_MANAGE_UNKNOWN_APP_SOURCES", txt)
            self.assertIn("ACTION_APPLICATION_DETAILS_SETTINGS", txt)

            # Older MainActivity.kt missing requestInstallPackagesPermission must be upgraded.
            stale_kt = txt.replace("requestInstallPackagesPermission", "legacyNoopMethod")
            new_kt.write_text(stale_kt, encoding="utf-8")
            cai._configure_android(root, "cv.opencelst.app")
            upgraded_txt = new_kt.read_text(encoding="utf-8")
            self.assertIn("requestInstallPackagesPermission", upgraded_txt)
            self.assertIn("canRequestPackageInstalls", upgraded_txt)

            # Older MainActivity.kt missing runShizukuInstallCmd must be upgraded.
            stale_shizuku_kt = upgraded_txt.replace("runShizukuInstallCmd", "legacyShizukuInstall")
            new_kt.write_text(stale_shizuku_kt, encoding="utf-8")
            cai._configure_android(root, "cv.opencelst.app")
            upgraded_shizuku_txt = new_kt.read_text(encoding="utf-8")
            self.assertIn("runShizukuInstallCmd", upgraded_shizuku_txt)
            self.assertIn("cmd package install -r -S", upgraded_shizuku_txt)
            self.assertNotIn("preferShizuku && queryShizukuStatus()", upgraded_shizuku_txt)

            receiver_kt = root / "android" / "app" / "src" / "main" / "kotlin" / "cv" / "opencelst" / "app" / "UpdateCleanupReceiver.kt"
            self.assertTrue(receiver_kt.is_file())
            rtxt = receiver_kt.read_text(encoding="utf-8")
            self.assertIn("ACTION_MY_PACKAGE_REPLACED", rtxt)
            self.assertIn('"updates"', rtxt)

            fgs_kt = root / "android" / "app" / "src" / "main" / "kotlin" / "cv" / "opencelst" / "app" / "UpdateForegroundService.kt"
            self.assertTrue(fgs_kt.is_file())
            ftxt = fgs_kt.read_text(encoding="utf-8")
            self.assertIn("FOREGROUND_SERVICE_TYPE_DATA_SYNC", ftxt)
            self.assertIn("PARTIAL_WAKE_LOCK", ftxt)
            self.assertIn("WIFI_MODE_FULL_LOW_LATENCY", ftxt)

            paths_xml = res_dir / "xml" / "opencelst_update_paths.xml"
            self.assertTrue(paths_xml.is_file())
            self.assertIn("opencelst_updates", paths_xml.read_text(encoding="utf-8"))

            mtxt = manifest.read_text(encoding="utf-8")
            self.assertIn("android.permission.REQUEST_INSTALL_PACKAGES", mtxt)
            self.assertIn("android.permission.MODIFY_AUDIO_SETTINGS", mtxt)
            self.assertIn("android.permission.RECORD_AUDIO", mtxt)
            self.assertIn("android.permission.CAMERA", mtxt)
            self.assertIn("requestMediaPermissions", upgraded_shizuku_txt)
            self.assertIn("onRequestPermissionsResult", upgraded_shizuku_txt)
            self.assertIn("android.permission.FOREGROUND_SERVICE", mtxt)
            self.assertIn("android.permission.FOREGROUND_SERVICE_DATA_SYNC", mtxt)
            self.assertIn("android.permission.WAKE_LOCK", mtxt)
            self.assertIn("update_fileprovider", mtxt)
            self.assertIn("rikka.shizuku.ShizukuProvider", mtxt)
            self.assertIn("moe.shizuku.privileged.api", mtxt)
            self.assertIn("UpdateCleanupReceiver", mtxt)
            self.assertIn("UpdateForegroundService", mtxt)
            self.assertIn("MY_PACKAGE_REPLACED", mtxt)
            self.assertEqual(mtxt.count("rikka.shizuku.ShizukuProvider"), 1)
            self.assertEqual(mtxt.count("update_fileprovider"), 1)
            self.assertEqual(mtxt.count("UpdateCleanupReceiver"), 1)
            self.assertEqual(mtxt.count("UpdateForegroundService"), 1)

    def test_configure_ios_macos_linux_idempotent(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            # iOS
            pbx = root / "ios" / "Runner.xcodeproj" / "project.pbxproj"
            pbx.parent.mkdir(parents=True)
            pbx.write_text(
                "PRODUCT_BUNDLE_IDENTIFIER = com.example.opencelst;\n"
                "IPHONEOS_DEPLOYMENT_TARGET = 11.0;\n",
                encoding="utf-8",
            )
            plist = root / "ios" / "Runner" / "Info.plist"
            plist.parent.mkdir(parents=True)
            plist.write_bytes(plistlib.dumps({"CFBundleDisplayName": "opencelst", "CFBundleName": "opencelst"}))

            cai._configure_ios(root, "cv.opencelst.app")
            cai._configure_ios(root, "cv.opencelst.app")
            pbx_txt = pbx.read_text(encoding="utf-8")
            self.assertIn("PRODUCT_BUNDLE_IDENTIFIER = cv.opencelst.app;", pbx_txt)
            self.assertIn("IPHONEOS_DEPLOYMENT_TARGET = 13.0;", pbx_txt)
            parsed = plistlib.loads(plist.read_bytes())
            self.assertEqual(parsed["CFBundleDisplayName"], "OpenCELST")
            self.assertIn("NSMicrophoneUsageDescription", parsed)

            # MacOS
            appinfo = root / "macos" / "Runner" / "Configs" / "AppInfo.xcconfig"
            appinfo.parent.mkdir(parents=True)
            appinfo.write_text(
                "PRODUCT_NAME = old\nPRODUCT_BUNDLE_IDENTIFIER = com.example.old\n",
                encoding="utf-8",
            )
            mpbx = root / "macos" / "Runner.xcodeproj" / "project.pbxproj"
            mpbx.parent.mkdir(parents=True)
            mpbx.write_text(
                "PRODUCT_BUNDLE_IDENTIFIER = com.example.old;\nMACOSX_DEPLOYMENT_TARGET = 10.14;\n",
                encoding="utf-8",
            )
            podfile = root / "macos" / "Podfile"
            podfile.write_text("# platform :osx, '10.14'\n", encoding="utf-8")
            app_delegate = root / "macos" / "Runner" / "AppDelegate.swift"
            app_delegate.parent.mkdir(parents=True, exist_ok=True)
            app_delegate.write_text(
                "import Cocoa\nimport FlutterMacOS\n\n@main\nclass AppDelegate: FlutterAppDelegate {\n"
                "  override func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool {\n"
                "    return true\n  }\n}\n",
                encoding="utf-8",
            )

            cai._configure_macos(root, "cv.opencelst.app")
            cai._configure_macos(root, "cv.opencelst.app")
            self.assertIn("PRODUCT_NAME = OpenCELST", appinfo.read_text(encoding="utf-8"))
            self.assertIn("PRODUCT_BUNDLE_IDENTIFIER = cv.opencelst.app", appinfo.read_text(encoding="utf-8"))
            self.assertIn("MACOSX_DEPLOYMENT_TARGET = 11.0;", mpbx.read_text(encoding="utf-8"))
            self.assertIn("platform :osx, '11.0'", podfile.read_text(encoding="utf-8"))
            ad_txt = app_delegate.read_text(encoding="utf-8")
            self.assertIn("runningApplications(withBundleIdentifier:", ad_txt)
            self.assertIn("applicationShouldHandleReopen", ad_txt)
            self.assertEqual(ad_txt.count("OpenCELST_SingleInstance"), 1)

            # Windows WM_SETFOCUS IME focus forwarding
            win_h = root / "windows" / "runner" / "flutter_window.h"
            win_cpp = root / "windows" / "runner" / "flutter_window.cpp"
            win_h.parent.mkdir(parents=True)
            win_h.write_text("// stub header\n", encoding="utf-8")
            win_cpp.write_text("// stub cpp\n", encoding="utf-8")
            cai._configure_windows(root, "cv.opencelst.app")
            cai._configure_windows(root, "cv.opencelst.app")
            self.assertIn("case WM_SETFOCUS:", win_cpp.read_text(encoding="utf-8"))

            # Linux
            cmake = root / "linux" / "CMakeLists.txt"
            cmake.parent.mkdir(parents=True)
            cmake.write_text('set(APPLICATION_ID "com.example.opencelst")\n', encoding="utf-8")
            cai._configure_linux(root, "cv.opencelst.app")
            cai._configure_linux(root, "cv.opencelst.app")
            self.assertIn('set(APPLICATION_ID "cv.opencelst.app")', cmake.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main(verbosity=2)
