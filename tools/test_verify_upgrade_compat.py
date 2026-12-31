#!/usr/bin/env python3
"""Unit tests for tools/verify_upgrade_compat.py."""
from __future__ import annotations

import json
import plistlib
import subprocess
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path
from unittest import mock

TOOLS_DIR = Path(__file__).resolve().parent
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

import verify_upgrade_compat as mod  # noqa: E402

CERT_GOOD = "11b0bdeea924bfed79de1d0d9c76f57a9f609fbed2a59d5c2e4a29e9a90ec53f"
CERT_OTHER = "22b0bdeea924bfed79de1d0d9c76f57a9f609fbed2a59d5c2e4a29e9a90ec53f"


def _make_ipa(path: Path, bundle_id: str, short_ver: str, build_ver: str) -> None:
    info = {
        "CFBundleIdentifier": bundle_id,
        "CFBundleShortVersionString": short_ver,
        "CFBundleVersion": build_ver,
        "NSMicrophoneUsageDescription": "Need mic",
    }
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr("Payload/Runner.app/Info.plist", plistlib.dumps(info))
        zf.writestr("Payload/Runner.app/Assets.car", b"icon")


def _make_macos_app(app: Path, bundle_id: str, short_ver: str, build_ver: str) -> None:
    (app / "Contents" / "Resources").mkdir(parents=True, exist_ok=True)
    info = {
        "CFBundleIdentifier": bundle_id,
        "CFBundleShortVersionString": short_ver,
        "CFBundleVersion": build_ver,
        "NSMicrophoneUsageDescription": "Need mic",
    }
    with (app / "Contents" / "Info.plist").open("wb") as fh:
        plistlib.dump(info, fh)
    (app / "Contents" / "Resources" / "AppIcon.icns").write_bytes(b"icns")


def _make_linux_appdir(
    appdir: Path,
    app_id: str,
    version: str,
    version_code: int | None,
    *,
    legacy: bool = False,
) -> None:
    (appdir / "usr" / "share" / "metainfo").mkdir(parents=True, exist_ok=True)
    desktop_lines = [
        "[Desktop Entry]",
        "Type=Application",
        "Name=OpenCELST",
        "Exec=opencelst",
        f"Icon={app_id}",
    ]
    if not legacy and version_code is not None:
        desktop_lines.append(f"X-AppImage-Version={version}")
        desktop_lines.append(f"X-OpenCELST-VersionCode={version_code}")
    (appdir / f"{app_id}.desktop").write_text("\n".join(desktop_lines) + "\n", encoding="utf-8")

    root = ET.Element("component", {"type": "desktop-application"})
    ET.SubElement(root, "id").text = app_id
    releases = ET.SubElement(root, "releases")
    ET.SubElement(releases, "release", {"version": version, "date": "2027-01-01"})
    if not legacy and version_code is not None:
        custom = ET.SubElement(root, "custom")
        val = ET.SubElement(custom, "value", {"key": "opencelst::versionCode"})
        val.text = str(version_code)
    xml_text = '<?xml version="1.0" encoding="UTF-8"?>\n' + ET.tostring(root, encoding="unicode")
    (appdir / "usr" / "share" / "metainfo" / f"{app_id}.appdata.xml").write_text(xml_text, encoding="utf-8")

    if not legacy and version_code is not None:
        meta_path = appdir / "usr" / "share" / "opencelst" / "build-meta.json"
        meta_path.parent.mkdir(parents=True, exist_ok=True)
        meta_path.write_text(
            json.dumps({"app_id": app_id, "version": version, "version_code": version_code}),
            encoding="utf-8",
        )


class VerifyUpgradeCompatTest(unittest.TestCase):
    def test_android_parsers_and_abi_offsets(self) -> None:
        self.assertEqual(mod.expected_android_version_code("app-armeabi-v7a-release.apk", 72), 1072)
        self.assertEqual(mod.expected_android_version_code("app-arm64-v8a-release.apk", 72), 2072)
        self.assertEqual(mod.expected_android_version_code("app-x86_64-release.apk", 72), 4072)
        self.assertEqual(mod.expected_android_version_code("app-release.apk", 72), 72)

        pkg, vc, vn = mod.parse_aapt2_badging(
            "package: name='cv.opencelst.app' versionCode='2072' versionName='1.0.0' compileSdkVersion='36'\n"
        )
        self.assertEqual((pkg, vc, vn), ("cv.opencelst.app", 2072, "1.0.0"))

        sig_out = (
            "Verifies\n"
            "Verified using v1 scheme (JAR signing): false\n"
            "Verified using v2 scheme (APK Signature Scheme v2): true\n"
            "Signer #1 certificate DN: CN=OpenCELST\n"
            f"Signer #1 certificate SHA-256 digest: {CERT_GOOD.upper()}\n"
        )
        self.assertEqual(mod.parse_apksigner_output(sig_out, require_v2=True), CERT_GOOD)

        with self.assertRaises(ValueError):
            mod.parse_apksigner_output(sig_out.replace("true", "false"), require_v2=True)
        with self.assertRaises(ValueError):
            mod.parse_apksigner_output(sig_out.replace("CN=OpenCELST", "CN=Android Debug"), require_v2=True)

    def test_android_upgrade_pass_and_failures(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            new_dir = Path(td) / "new"
            prev_dir = Path(td) / "prev"
            new_dir.mkdir()
            prev_dir.mkdir()
            (new_dir / "app-arm64-v8a-release.apk").write_bytes(b"new")
            (prev_dir / "app-arm64-v8a-release.apk").write_bytes(b"old")

            def _fake_run(cmd, **_kwargs):
                is_prev = "prev" in cmd[-1]
                if cmd[0] == "aapt2":
                    vc = 2001 if is_prev else 2072
                    out = f"package: name='cv.opencelst.app' versionCode='{vc}' versionName='1.0.0'\n"
                else:
                    out = (
                        "Verified using v2 scheme (APK Signature Scheme v2): true\n"
                        f"Signer #1 certificate SHA-256 digest: {CERT_GOOD}\n"
                    )
                return subprocess.CompletedProcess(cmd, 0, stdout=out, stderr="")

            with mock.patch.object(mod.subprocess, "run", side_effect=_fake_run):
                msgs = mod.verify_android(new_dir, "cv.opencelst.app", "1.0.0", 72, CERT_GOOD, "aapt2", "apksigner", prev_dir)
            self.assertIn("2001 -> 2072", msgs[0])

            # Mismatched old cert must fail
            def _bad_cert_run(cmd, **_kwargs):
                is_prev = "prev" in cmd[-1]
                if cmd[0] == "aapt2":
                    vc = 2001 if is_prev else 2072
                    out = f"package: name='cv.opencelst.app' versionCode='{vc}' versionName='1.0.0'\n"
                else:
                    cert = CERT_OTHER if is_prev else CERT_GOOD
                    out = (
                        "Verified using v2 scheme (APK Signature Scheme v2): true\n"
                        f"Signer #1 certificate SHA-256 digest: {cert}\n"
                    )
                return subprocess.CompletedProcess(cmd, 0, stdout=out, stderr="")

            with mock.patch.object(mod.subprocess, "run", side_effect=_bad_cert_run):
                with self.assertRaisesRegex(ValueError, "signing cert changed"):
                    mod.verify_android(new_dir, "cv.opencelst.app", "1.0.0", 72, CERT_GOOD, "aapt2", "apksigner", prev_dir)

            # Downgraded / equal versionCode must fail
            def _same_vc_run(cmd, **_kwargs):
                if cmd[0] == "aapt2":
                    out = "package: name='cv.opencelst.app' versionCode='2072' versionName='1.0.0'\n"
                else:
                    out = (
                        "Verified using v2 scheme (APK Signature Scheme v2): true\n"
                        f"Signer #1 certificate SHA-256 digest: {CERT_GOOD}\n"
                    )
                return subprocess.CompletedProcess(cmd, 0, stdout=out, stderr="")

            with mock.patch.object(mod.subprocess, "run", side_effect=_same_vc_run):
                with self.assertRaisesRegex(ValueError, "did not increase"):
                    mod.verify_android(new_dir, "cv.opencelst.app", "1.0.0", 72, CERT_GOOD, "aapt2", "apksigner", prev_dir)

    def test_ios_upgrade(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            old_ipa = Path(td) / "old.ipa"
            new_ipa = Path(td) / "new.ipa"
            alpha_ipa = Path(td) / "alpha.ipa"
            bad_ipa = Path(td) / "bad.ipa"
            _make_ipa(old_ipa, "cv.opencelst.app", "1.0.0", "1")
            _make_ipa(new_ipa, "cv.opencelst.app", "1.0.0", "72")
            _make_ipa(alpha_ipa, "cv.opencelst.app", "1.0.0-alpha", "72")
            _make_ipa(bad_ipa, "cv.opencelst.app", "0.0.2", "72")
            msg = mod.verify_ios(new_ipa, "cv.opencelst.app", "1.0.0", 72, old_ipa)
            self.assertIn("1 -> 72", msg)
            # Prerelease expected_version accepts Apple numeric CFBundleShortVersionString or exact match.
            mod.verify_ios(new_ipa, "cv.opencelst.app", "1.0.0-alpha", 72, old_ipa)
            mod.verify_ios(alpha_ipa, "cv.opencelst.app", "1.0.0-alpha", 72, old_ipa)
            with self.assertRaisesRegex(ValueError, "CFBundleShortVersionString mismatch"):
                mod.verify_ios(bad_ipa, "cv.opencelst.app", "1.0.0-alpha", 72, old_ipa)
            with self.assertRaisesRegex(ValueError, "CFBundleShortVersionString mismatch"):
                mod.verify_ios(alpha_ipa, "cv.opencelst.app", "1.0.0", 72, old_ipa)

            with self.assertRaisesRegex(ValueError, "did not increase"):
                mod.verify_ios(new_ipa, "cv.opencelst.app", "1.0.0", 72, new_ipa)

    def test_macos_upgrade(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            old_app = Path(td) / "old" / "OpenCELST.app"
            new_app = Path(td) / "new" / "OpenCELST.app"
            alpha_app = Path(td) / "alpha" / "OpenCELST.app"
            bad_app = Path(td) / "bad" / "OpenCELST.app"
            _make_macos_app(old_app, "cv.opencelst.app", "1.0.0", "1")
            _make_macos_app(new_app, "cv.opencelst.app", "1.0.0", "72")
            _make_macos_app(alpha_app, "cv.opencelst.app", "1.0.0-alpha", "72")
            _make_macos_app(bad_app, "cv.opencelst.app", "0.0.2", "72")
            msg = mod.verify_macos(new_app, "cv.opencelst.app", "1.0.0", 72, old_app)
            self.assertIn("1 -> 72", msg)
            mod.verify_macos(new_app, "cv.opencelst.app", "1.0.0-alpha", 72, old_app)
            mod.verify_macos(alpha_app, "cv.opencelst.app", "1.0.0-alpha", 72, old_app)
            with self.assertRaisesRegex(ValueError, "CFBundleShortVersionString mismatch"):
                mod.verify_macos(bad_app, "cv.opencelst.app", "1.0.0-alpha", 72, old_app)
            with self.assertRaisesRegex(ValueError, "CFBundleShortVersionString mismatch"):
                mod.verify_macos(alpha_app, "cv.opencelst.app", "1.0.0", 72, old_app)

            with self.assertRaisesRegex(ValueError, "did not increase"):
                mod.verify_macos(new_app, "cv.opencelst.app", "1.0.0", 72, new_app)

    def test_linux_upgrade_from_legacy_and_meta(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            legacy_dir = Path(td) / "legacy"
            v72_dir = Path(td) / "v72"
            v73_dir = Path(td) / "v73"
            _make_linux_appdir(legacy_dir, "cv.opencelst.app", "1.0.0", None, legacy=True)
            _make_linux_appdir(v72_dir, "cv.opencelst.app", "1.0.0", 72)
            _make_linux_appdir(v73_dir, "cv.opencelst.app", "1.0.0", 73)

            msg1 = mod.verify_linux(v72_dir, "cv.opencelst.app", "1.0.0", 72, legacy_dir)
            self.assertIn("1 -> 72", msg1)
            msg2 = mod.verify_linux(v73_dir, "cv.opencelst.app", "1.0.0", 73, v72_dir)
            self.assertIn("72 -> 73", msg2)

            with self.assertRaisesRegex(ValueError, "did not increase"):
                mod.verify_linux(v72_dir, "cv.opencelst.app", "1.0.0", 72, v73_dir)

    def test_web_version_json(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            web_dir = Path(td)
            (web_dir / "version.json").write_text(
                json.dumps({"app_name": "opencelst", "version": "1.0.0", "build_number": "72"}),
                encoding="utf-8",
            )
            msg = mod.verify_web(web_dir, "1.0.0", 72)
            self.assertIn("build_number=72", msg)
            with self.assertRaisesRegex(ValueError, "build_number mismatch"):
                mod.verify_web(web_dir, "1.0.0", 73)


if __name__ == "__main__":
    unittest.main()
