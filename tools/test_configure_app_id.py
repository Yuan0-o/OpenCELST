#!/usr/bin/env python3
"""Unit tests for MacOS/iOS/Android configuration in tools/configure_app_id.py and MacOS icons in tools/apply_brand_icons.py."""
from __future__ import annotations

import json
import plistlib
import sys
import tempfile
import unittest
from pathlib import Path

from PIL import Image

TOOLS_DIR = Path(__file__).resolve().parent
REPO_ROOT = TOOLS_DIR.parent
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

import apply_brand_icons as icons_mod  # noqa: E402
import configure_app_id as mod  # noqa: E402

SAMPLE_APPINFO_XCCONFIG = """// Application-level settings for the Runner target.
PRODUCT_NAME = opencelst
PRODUCT_BUNDLE_IDENTIFIER = cv.opencelst.opencelst
PRODUCT_COPYRIGHT = Copyright © 2027 cv.opencelst. All rights reserved.
"""

SAMPLE_MACOS_PBXPROJ = """// !$*UTF8*$!
{
  objects = {
    AA1 = {
      buildSettings = {
        MACOSX_DEPLOYMENT_TARGET = 10.14;
        PRODUCT_BUNDLE_IDENTIFIER = "$(PRODUCT_BUNDLE_IDENTIFIER)";
      };
    };
    AA2 = {
      buildSettings = {
        MACOSX_DEPLOYMENT_TARGET = 10.15;
        PRODUCT_BUNDLE_IDENTIFIER = cv.opencelst.opencelst;
      };
    };
    AA3 = {
      buildSettings = {
        MACOSX_DEPLOYMENT_TARGET = 12.0;
        PRODUCT_BUNDLE_IDENTIFIER = cv.opencelst.opencelst.RunnerTests;
      };
    };
  };
}
"""

SAMPLE_MACOS_PODFILE = """# platform :osx, '10.14'

ENV['COCOAPODS_DISABLE_STATS'] = 'true'

post_install do |installer|
  installer.pods_project.targets.each do |target|
    flutter_additional_macos_build_settings(target)
  end
end
"""

SAMPLE_MAIN_WINDOW_SWIFT = """import Cocoa
import FlutterMacOS

class MainFlutterWindow: NSWindow {
  override func awakeFromNib() {
    let flutterViewController = FlutterViewController()
    let windowFrame = self.frame
    self.contentViewController = flutterViewController
    self.setFrame(windowFrame, display: true)

    RegisterGeneratedPlugins(registry: flutterViewController)

    super.awakeFromNib()
  }
}
"""

SAMPLE_MAIN_MENU_XIB = """<document>
  <menu title="Main Menu">
    <menuItem title="opencelst">
      <menu title="opencelst">
        <menuItem title="About opencelst"/>
        <menuItem title="Hide opencelst"/>
        <menuItem title="Quit opencelst"/>
      </menu>
    </menuItem>
  </menu>
</document>
"""


def _write_plist(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("wb") as f:
        plistlib.dump(data, f, sort_keys=False)


class ConfigureAppIdAndMacosIconsTest(unittest.TestCase):
    def test_configure_macos_full_tree_and_idempotent(self) -> None:
        with tempfile.TemporaryDirectory(prefix="opencelst-macos-cfg-") as td:
            root = Path(td)
            macos = root / "macos"
            appinfo = macos / "Runner" / "Configs" / "AppInfo.xcconfig"
            appinfo.parent.mkdir(parents=True)
            appinfo.write_text(SAMPLE_APPINFO_XCCONFIG, encoding="utf-8")

            pbxproj = macos / "Runner.xcodeproj" / "project.pbxproj"
            pbxproj.parent.mkdir(parents=True)
            pbxproj.write_text(SAMPLE_MACOS_PBXPROJ, encoding="utf-8")

            info_plist = macos / "Runner" / "Info.plist"
            _write_plist(
                info_plist,
                {
                    "CFBundleIdentifier": "$(PRODUCT_BUNDLE_IDENTIFIER)",
                    "CFBundleName": "$(PRODUCT_NAME)",
                    "CFBundleShortVersionString": "0.0.1",
                },
            )

            debug_ent = macos / "Runner" / "DebugProfile.entitlements"
            _write_plist(
                debug_ent,
                {
                    "com.apple.security.app-sandbox": True,
                    "com.apple.security.cs.allow-jit": True,
                    "com.apple.security.network.server": True,
                },
            )

            release_ent = macos / "Runner" / "Release.entitlements"
            _write_plist(
                release_ent,
                {
                    "com.apple.security.app-sandbox": True,
                },
            )

            podfile = macos / "Podfile"
            podfile.write_text(SAMPLE_MACOS_PODFILE, encoding="utf-8")

            win_swift = macos / "Runner" / "MainFlutterWindow.swift"
            win_swift.write_text(SAMPLE_MAIN_WINDOW_SWIFT, encoding="utf-8")

            main_menu = macos / "Runner" / "Base.lproj" / "MainMenu.xib"
            main_menu.parent.mkdir(parents=True)
            main_menu.write_text(SAMPLE_MAIN_MENU_XIB, encoding="utf-8")

            # Run twice to assert idempotency
            mod._configure_macos(root, "cv.opencelst.app")
            snapshot = {
                p: p.read_bytes()
                for p in (appinfo, pbxproj, info_plist, debug_ent, release_ent, podfile, win_swift, main_menu)
            }
            mod._configure_macos(root, "cv.opencelst.app")
            for p, before in snapshot.items():
                self.assertEqual(p.read_bytes(), before, f"Not idempotent: {p}")

            # AppInfo.xcconfig
            ai_txt = appinfo.read_text(encoding="utf-8")
            self.assertIn("PRODUCT_NAME = OpenCELST", ai_txt)
            self.assertIn("PRODUCT_BUNDLE_IDENTIFIER = cv.opencelst.app", ai_txt)

            # project.pbxproj
            pb_txt = pbxproj.read_text(encoding="utf-8")
            self.assertIn('PRODUCT_BUNDLE_IDENTIFIER = "$(PRODUCT_BUNDLE_IDENTIFIER)";', pb_txt)
            self.assertIn("PRODUCT_BUNDLE_IDENTIFIER = cv.opencelst.app;", pb_txt)
            self.assertIn("PRODUCT_BUNDLE_IDENTIFIER = cv.opencelst.app.RunnerTests;", pb_txt)
            self.assertNotIn("MACOSX_DEPLOYMENT_TARGET = 10.14;", pb_txt)
            self.assertNotIn("MACOSX_DEPLOYMENT_TARGET = 10.15;", pb_txt)
            self.assertEqual(pb_txt.count("MACOSX_DEPLOYMENT_TARGET = 11.0;"), 2)
            self.assertIn("MACOSX_DEPLOYMENT_TARGET = 12.0;", pb_txt)

            # Info.plist
            with info_plist.open("rb") as f:
                info = plistlib.load(f)
            self.assertEqual(info["CFBundleIdentifier"], "$(PRODUCT_BUNDLE_IDENTIFIER)")
            self.assertEqual(info["CFBundleName"], "$(PRODUCT_NAME)")
            self.assertEqual(info["CFBundleDisplayName"], "OpenCELST")
            self.assertEqual(info["NSMicrophoneUsageDescription"], mod.MIC_USAGE_ZH)

            # Entitlements
            for ent_path in (debug_ent, release_ent):
                with ent_path.open("rb") as f:
                    ent = plistlib.load(f)
                self.assertTrue(ent["com.apple.security.app-sandbox"])
                self.assertTrue(ent["com.apple.security.network.client"])
                self.assertTrue(ent["com.apple.security.device.audio-input"])
                self.assertTrue(ent["com.apple.security.files.user-selected.read-only"])
                self.assertTrue(ent["com.apple.security.files.user-selected.read-write"])
                self.assertTrue(ent["com.apple.security.files.downloads.read-write"])
            with debug_ent.open("rb") as f:
                d_ent = plistlib.load(f)
            self.assertTrue(d_ent["com.apple.security.network.server"])
            self.assertTrue(d_ent["com.apple.security.cs.allow-jit"])

            # Podfile
            pod_txt = podfile.read_text(encoding="utf-8")
            self.assertIn("platform :osx, '11.0'", pod_txt)
            self.assertNotIn("# platform :osx", pod_txt)
            self.assertIn("config.build_settings['MACOSX_DEPLOYMENT_TARGET'] = '11.0'", pod_txt)

            # MainFlutterWindow.swift
            sw_txt = win_swift.read_text(encoding="utf-8")
            self.assertIn("self.setContentSize(NSSize(width: 1200, height: 780))", sw_txt)
            self.assertIn("self.minSize = NSSize(width: 900, height: 640)", sw_txt)
            self.assertIn('self.title = "OpenCELST"', sw_txt)
            self.assertIn("self.center()", sw_txt)
            self.assertIn("cv.opencelst.app/notifications", sw_txt)
            self.assertIn("cv.opencelst.app/updater", sw_txt)
            self.assertIn("idleSystemSleepDisabled", sw_txt)

            # MainMenu.xib
            mm_txt = main_menu.read_text(encoding="utf-8")
            self.assertIn("About OpenCELST", mm_txt)
            self.assertIn("Hide OpenCELST", mm_txt)
            self.assertIn("Quit OpenCELST", mm_txt)
            self.assertIn('title="OpenCELST"', mm_txt)
            self.assertNotIn("opencelst", mm_txt)

    def test_configure_podfile_bumps_active_lower_platform_only(self) -> None:
        with tempfile.TemporaryDirectory(prefix="opencelst-macos-pod-") as td:
            root = Path(td)
            podfile = root / "macos" / "Podfile"
            podfile.parent.mkdir(parents=True)
            podfile.write_text("platform :osx, '10.15'\n", encoding="utf-8")
            mod._configure_macos(root, "cv.opencelst.app")
            self.assertEqual(podfile.read_text(encoding="utf-8"), "platform :osx, '11.0'\n")

            podfile.write_text("platform :osx, '13.0'\n", encoding="utf-8")
            mod._configure_macos(root, "cv.opencelst.app")
            self.assertEqual(podfile.read_text(encoding="utf-8"), "platform :osx, '13.0'\n")

    def test_configure_ios_and_android_smoke_and_missing_dirs(self) -> None:
        with tempfile.TemporaryDirectory(prefix="opencelst-ios-and-noop-") as td:
            root = Path(td)
            # Missing folders are safe no-ops
            mod._configure_android(root, "cv.opencelst.app")
            mod._configure_ios(root, "cv.opencelst.app")
            mod._configure_macos(root, "cv.opencelst.app")

            # Android smoke
            gradle = root / "android" / "app" / "build.gradle.kts"
            gradle.parent.mkdir(parents=True)
            gradle.write_text(
                'android {\n    namespace = "cv.opencelst.opencelst"\n'
                '    defaultConfig {\n        applicationId = "cv.opencelst.opencelst"\n    }\n}\n',
                encoding="utf-8",
            )
            mod._configure_android(root, "cv.opencelst.app")
            gtxt = gradle.read_text(encoding="utf-8")
            self.assertIn('namespace = "cv.opencelst.app"', gtxt)
            self.assertIn('applicationId = "cv.opencelst.app"', gtxt)

            # Android edge-to-edge MainActivity.kt, launch backgrounds & styles.xml (idempotent)
            ma = root / "android" / "app" / "src" / "main" / "kotlin" / "cv" / "opencelst" / "opencelst" / "MainActivity.kt"
            ma.parent.mkdir(parents=True)
            ma.write_text(
                "package cv.opencelst.opencelst\n\n"
                "import io.flutter.embedding.android.FlutterActivity\n\n"
                "class MainActivity : FlutterActivity()\n",
                encoding="utf-8",
            )
            res = root / "android" / "app" / "src" / "main" / "res"
            (res / "values").mkdir(parents=True)
            (res / "values-night").mkdir(parents=True)
            sample_styles = (
                '<?xml version="1.0" encoding="utf-8"?>\n'
                "<resources>\n"
                '    <style name="LaunchTheme" parent="@android:style/Theme.Light.NoTitleBar">\n'
                '        <item name="android:windowBackground">@drawable/launch_background</item>\n'
                "    </style>\n"
                '    <style name="NormalTheme" parent="@android:style/Theme.Light.NoTitleBar">\n'
                '        <item name="android:windowBackground">?android:colorBackground</item>\n'
                "    </style>\n"
                "</resources>\n"
            )
            (res / "values" / "styles.xml").write_text(sample_styles, encoding="utf-8")
            (res / "values-night" / "styles.xml").write_text(
                sample_styles.replace("Theme.Light", "Theme.Black"),
                encoding="utf-8",
            )
            manifest = root / "android" / "app" / "src" / "main" / "AndroidManifest.xml"
            manifest.write_text(
                '<manifest xmlns:android="http://schemas.android.com/apk/res/android">\n'
                '    <application android:label="opencelst"/>\n'
                "</manifest>\n",
                encoding="utf-8",
            )
            mod._configure_android(root, "cv.opencelst.app")
            new_ma = root / "android" / "app" / "src" / "main" / "kotlin" / "cv" / "opencelst" / "app" / "MainActivity.kt"
            self.assertTrue(new_ma.exists())
            ma_snap = new_ma.read_bytes()
            day_bg_snap = (res / "drawable" / "launch_background.xml").read_bytes()
            night_bg_snap = (res / "drawable-night" / "launch_background.xml").read_bytes()
            day_st_snap = (res / "values" / "styles.xml").read_bytes()
            night_st_snap = (res / "values-night" / "styles.xml").read_bytes()
            manifest_snap = manifest.read_bytes()

            mod._configure_android(root, "cv.opencelst.app")
            self.assertEqual(new_ma.read_bytes(), ma_snap)
            self.assertEqual((res / "drawable" / "launch_background.xml").read_bytes(), day_bg_snap)
            self.assertEqual((res / "drawable-night" / "launch_background.xml").read_bytes(), night_bg_snap)
            self.assertEqual((res / "values" / "styles.xml").read_bytes(), day_st_snap)
            self.assertEqual((res / "values-night" / "styles.xml").read_bytes(), night_st_snap)
            self.assertEqual(manifest.read_bytes(), manifest_snap)

            ma_txt = new_ma.read_text(encoding="utf-8")
            self.assertIn("WindowCompat.setDecorFitsSystemWindows(window, false)", ma_txt)
            self.assertIn("Color.TRANSPARENT", ma_txt)
            self.assertIn("isNavigationBarContrastEnforced = false", ma_txt)
            self.assertIn("cv.opencelst.app/browser", ma_txt)
            self.assertIn("DownloadManager", ma_txt)
            self.assertIn("MediaStore.Downloads", ma_txt)
            self.assertIn("MediaStore.Downloads.IS_PENDING", ma_txt)
            self.assertIn("MediaScannerConnection", ma_txt)
            self.assertIn("resolveMimeType", ma_txt)
            self.assertIn("application/vnd.android.package-archive", ma_txt)
            self.assertIn("ioExecutor", ma_txt)
            self.assertIn("contentResolver.delete", ma_txt)
            self.assertIn("content://com.android.externalstorage.documents/document/primary:Download", ma_txt)
            self.assertIn("openExternalUrl", ma_txt)
            self.assertIn("downloadUrl", ma_txt)
            self.assertIn("saveBytesToDownloads", ma_txt)
            self.assertIn("saveFileToDownloads", ma_txt)
            self.assertIn("deleteDownloadedFile", ma_txt)
            self.assertIn("openDownloadsFolder", ma_txt)
            manifest_txt = manifest_snap.decode("utf-8")
            self.assertIn(
                '<uses-permission android:name="android.permission.WRITE_EXTERNAL_STORAGE" android:maxSdkVersion="28"/>',
                manifest_txt,
            )
            self.assertIn("#F2F2F7", day_bg_snap.decode("utf-8"))
            self.assertIn("#000000", night_bg_snap.decode("utf-8"))
            day_st = day_st_snap.decode("utf-8")
            night_st = night_st_snap.decode("utf-8")
            self.assertEqual(day_st.count('name="android:navigationBarColor"'), 2)
            self.assertEqual(day_st.count('name="android:statusBarColor"'), 2)
            self.assertIn('<item name="android:windowBackground">#F2F2F7</item>', day_st)
            self.assertEqual(night_st.count('name="android:navigationBarColor"'), 2)
            self.assertEqual(night_st.count('name="android:statusBarColor"'), 2)
            self.assertIn('<item name="android:windowBackground">#000000</item>', night_st)

            # iOS smoke
            pbx = root / "ios" / "Runner.xcodeproj" / "project.pbxproj"
            pbx.parent.mkdir(parents=True)
            pbx.write_text(
                "IPHONEOS_DEPLOYMENT_TARGET = 12.0;\n"
                "PRODUCT_BUNDLE_IDENTIFIER = cv.opencelst.opencelst;\n",
                encoding="utf-8",
            )
            ios_plist = root / "ios" / "Runner" / "Info.plist"
            ios_plist.parent.mkdir(parents=True, exist_ok=True)
            ios_plist.write_text(
                '<?xml version="1.0" encoding="UTF-8"?>\n'
                '<plist version="1.0">\n'
                "<dict>\n"
                "\t<key>CFBundleDisplayName</key>\n"
                "\t<string>opencelst</string>\n"
                "</dict>\n"
                "</plist>\n",
                encoding="utf-8",
            )
            mod._configure_ios(root, "cv.opencelst.app")
            ptxt = pbx.read_text(encoding="utf-8")
            self.assertIn("PRODUCT_BUNDLE_IDENTIFIER = cv.opencelst.app;", ptxt)
            self.assertIn("IPHONEOS_DEPLOYMENT_TARGET = 13.0;", ptxt)
            plist_txt = ios_plist.read_text(encoding="utf-8")
            self.assertIn("<key>CFBundleDisplayName</key>\n\t<string>OpenCELST</string>", plist_txt)
            self.assertIn("<key>UIFileSharingEnabled</key>\n\t<true/>", plist_txt)
            self.assertIn("<key>LSSupportsOpeningDocumentsInPlace</key>\n\t<true/>", plist_txt)
            ios_plist_snap = ios_plist.read_bytes()
            mod._configure_ios(root, "cv.opencelst.app")
            self.assertEqual(ios_plist.read_bytes(), ios_plist_snap)

    def test_configure_linux_application_id_and_idempotent(self) -> None:
        with tempfile.TemporaryDirectory(prefix="opencelst-linux-cfg-") as td:
            root = Path(td)
            # Missing linux/ is a safe no-op
            mod._configure_linux(root, "cv.opencelst.app")

            cmake = root / "linux" / "CMakeLists.txt"
            cmake.parent.mkdir(parents=True)
            cmake.write_text(
                'cmake_minimum_required(VERSION 3.13)\n'
                'set(BINARY_NAME "opencelst")\n'
                'set(APPLICATION_ID "cv.opencelst.opencelst")\n',
                encoding="utf-8",
            )
            runner = root / "linux" / "runner"
            runner.mkdir(parents=True)
            my_app = runner / "my_application.cc"
            my_app.write_text(
                "struct _MyApplication {\n"
                "  GtkApplication parent_instance;\n"
                "};\n\n"
                "static void my_application_activate(GApplication* application) {\n"
                "  MyApplication* self = MY_APPLICATION(application);\n"
                "  fl_register_plugins(FL_PLUGIN_REGISTRY(view));\n"
                "}\n\n"
                "static void my_application_dispose(GObject* object) {\n"
                "  MyApplication* self = MY_APPLICATION(object);\n"
                "  G_OBJECT_CLASS(my_application_parent_class)->dispose(object);\n"
                "}\n",
                encoding="utf-8",
            )
            mod._configure_linux(root, "cv.opencelst.app")
            first = cmake.read_text(encoding="utf-8")
            first_cc = my_app.read_text(encoding="utf-8")
            self.assertIn('set(APPLICATION_ID "cv.opencelst.app")', first)
            self.assertIn("cv.opencelst.app/wakelock", first_cc)
            self.assertIn("setScreenKeepAwake", first_cc)
            self.assertIn("gtk_application_inhibit", first_cc)
            self.assertIn("GTK_APPLICATION_INHIBIT_SUSPEND", first_cc)
            self.assertIn("gtk_application_uninhibit", first_cc)
            mod._configure_linux(root, "cv.opencelst.app")
            self.assertEqual(cmake.read_text(encoding="utf-8"), first)
            self.assertEqual(my_app.read_text(encoding="utf-8"), first_cc)

    def test_configure_windows_notifications_and_idempotent(self) -> None:
        with tempfile.TemporaryDirectory(prefix="opencelst-win-cfg-") as td:
            root = Path(td)
            mod._configure_windows(root, "cv.opencelst.app")

            runner = root / "windows" / "runner"
            runner.mkdir(parents=True)
            main_cpp = runner / "main.cpp"
            main_cpp.write_text('window.Create(L"opencelst", origin, size);\n', encoding="utf-8")
            cmake = runner / "CMakeLists.txt"
            cmake.write_text('target_link_libraries(${BINARY_NAME} PRIVATE "dwmapi.lib")\n', encoding="utf-8")
            win_h = runner / "flutter_window.h"
            win_h.write_text("// template\n", encoding="utf-8")
            win_cpp = runner / "flutter_window.cpp"
            win_cpp.write_text("// template\n", encoding="utf-8")

            mod._configure_windows(root, "cv.opencelst.app")
            snap = {p: p.read_bytes() for p in (main_cpp, cmake, win_h, win_cpp)}
            mod._configure_windows(root, "cv.opencelst.app")
            for p, before in snap.items():
                self.assertEqual(p.read_bytes(), before, f"Not idempotent: {p}")

            self.assertIn('L"OpenCELST"', main_cpp.read_text(encoding="utf-8"))
            self.assertIn('"shell32.lib"', cmake.read_text(encoding="utf-8"))
            h_txt = win_h.read_text(encoding="utf-8")
            self.assertIn("NOTIFYICONDATAW", h_txt)
            self.assertIn("BringToForeground", h_txt)
            self.assertIn("notify_channel_", h_txt)
            self.assertIn("updater_channel_", h_txt)
            cpp_txt = win_cpp.read_text(encoding="utf-8")
            self.assertIn("Shell_NotifyIconW", cpp_txt)
            self.assertIn("BringToForeground", cpp_txt)
            self.assertIn("AttachThreadInput", cpp_txt)
            self.assertIn("SetFocus", cpp_txt)
            self.assertIn("NIN_BALLOONUSERCLICK", cpp_txt)
            self.assertIn("NIN_SELECT", cpp_txt)
            self.assertIn("SetThreadExecutionState", cpp_txt)
            self.assertIn("cv.opencelst.app/notifications", cpp_txt)
            self.assertIn("cv.opencelst.app/updater", cpp_txt)
            self.assertIn("cv.opencelst.app/wakelock", cpp_txt)
            self.assertIn("setScreenKeepAwake", cpp_txt)
            self.assertIn("ES_DISPLAY_REQUIRED", cpp_txt)
            self.assertIn("onNotificationTap", cpp_txt)

    def test_android_upgrades_legacy_main_activity_without_save_file_to_downloads(self) -> None:
        with tempfile.TemporaryDirectory(prefix="opencelst-android-upgrade-") as td:
            root = Path(td)
            gradle = root / "android" / "app" / "build.gradle.kts"
            gradle.parent.mkdir(parents=True)
            gradle.write_text(
                'android {\n    namespace = "cv.opencelst.app"\n'
                '    defaultConfig {\n        applicationId = "cv.opencelst.app"\n    }\n}\n',
                encoding="utf-8",
            )
            ma = root / "android" / "app" / "src" / "main" / "kotlin" / "cv" / "opencelst" / "app" / "MainActivity.kt"
            ma.parent.mkdir(parents=True)
            ma.write_text(
                "package cv.opencelst.app\n\n"
                "import io.flutter.embedding.android.FlutterActivity\n\n"
                "class MainActivity : FlutterActivity() {\n"
                '    // setDecorFitsSystemWindows\n'
                '    // cv.opencelst.app/browser\n'
                '    // cv.opencelst.app/notifications\n'
                "}\n",
                encoding="utf-8",
            )
            manifest = root / "android" / "app" / "src" / "main" / "AndroidManifest.xml"
            manifest.write_text(
                '<manifest xmlns:android="http://schemas.android.com/apk/res/android">\n'
                '    <application android:label="opencelst"></application>\n'
                '</manifest>\n',
                encoding="utf-8",
            )
            mod._configure_android(root, "cv.opencelst.app")
            upgraded = ma.read_text(encoding="utf-8")
            self.assertIn("saveFileToDownloads", upgraded)
            self.assertIn("decorView.keepScreenOn", upgraded)
            self.assertIn("override fun onResume()", upgraded)
            self.assertIn("override fun onWindowFocusChanged(", upgraded)
            self.assertIn("applyScreenKeepAwake()", upgraded)
            self.assertIn("deleteDownloadedFile", upgraded)
            self.assertIn("MediaStore.Downloads.IS_PENDING", upgraded)
            self.assertIn("ioExecutor", upgraded)
            fgs = ma.parent / "UpdateForegroundService.kt"
            self.assertIn("override fun onTimeout", fgs.read_text(encoding="utf-8"))
            self.assertIn(
                "android.permission.ACCESS_WIFI_STATE",
                manifest.read_text(encoding="utf-8"),
            )

    def test_apply_macos_brand_icons_and_verify(self) -> None:
        logo_path = REPO_ROOT / "assets" / "brand" / "logo.png"
        self.assertTrue(logo_path.exists(), f"Missing canonical logo: {logo_path}")
        logo_rgba = Image.open(logo_path).convert("RGBA")

        with tempfile.TemporaryDirectory(prefix="opencelst-macos-icons-") as td:
            root = Path(td)
            (root / "macos" / "Runner").mkdir(parents=True)
            icons_mod.apply_macos(root, logo_rgba)
            icons_mod.verify_platforms(root, ["macos"])

            iconset = root / "macos" / "Runner" / "Assets.xcassets" / "AppIcon.appiconset"
            contents = json.loads((iconset / "Contents.json").read_text(encoding="utf-8"))
            self.assertEqual(len(contents["images"]), 10)
            self.assertTrue(all(item["idiom"] == "mac" for item in contents["images"]))
            for fname, sz in (
                ("app_icon_16.png", 16),
                ("app_icon_32.png", 32),
                ("app_icon_64.png", 64),
                ("app_icon_128.png", 128),
                ("app_icon_256.png", 256),
                ("app_icon_512.png", 512),
                ("app_icon_1024.png", 1024),
            ):
                with Image.open(iconset / fname) as im:
                    self.assertEqual(im.size, (sz, sz))
                    self.assertEqual(im.mode, "RGBA")


if __name__ == "__main__":
    unittest.main()
