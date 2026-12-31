#!/usr/bin/env python3
"""Unit tests for tools/build_linux_appimage.py."""
from __future__ import annotations

import json
import os
import stat
import sys
import tempfile
import unittest
from unittest import mock
import xml.etree.ElementTree as ET
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import build_linux_appimage as builder  # noqa: E402


class TestBuildLinuxAppImage(unittest.TestCase):
    def test_excludelist_excludes_core_os_and_keeps_multimedia(self) -> None:
        should_exclude = [
            "libc.so.6",
            "libstdc++.so.6",
            "libgtk-3.so.0",
            "libGL.so.1",
            "libasound.so.2",
            "libpulse.so.0",
            "libssl.so.3",
        ]
        for lib in should_exclude:
            self.assertTrue(builder.should_exclude_library(lib), f"Expected excluded: {lib}")

        should_keep = [
            "libmpv.so.1",
            "libmpv.so.2",
            "libavcodec.so.58",
            "libgstreamer-1.0.so.0",
            "libmpg123.so.0",
            "libxml2.so.2",
        ]
        for lib in should_keep:
            self.assertFalse(builder.should_exclude_library(lib), f"Expected bundled: {lib}")

    def test_assemble_appdir_with_mock_bundle(self) -> None:
        with tempfile.TemporaryDirectory(prefix="opencelst-appimage-test-") as tmp:
            root = Path(tmp) / "repo"
            bundle = root / "build" / "linux" / "x64" / "release" / "bundle"
            (bundle / "data" / "flutter_assets").mkdir(parents=True)
            (bundle / "lib").mkdir(parents=True)
            (bundle / "data" / "icudtl.dat").write_bytes(b"icu")
            (bundle / "lib" / "libapp.so").write_bytes(b"dummy")
            exe = bundle / "opencelst"
            exe.write_bytes(b"#!/bin/sh\necho ok\n")
            exe.chmod(0o755)

            appdir = root / "build" / "linux" / "appimage" / "OpenCELST.AppDir"
            rc = builder.main([
                "--root", str(root),
                "--bundle", str(bundle),
                "--appdir", str(appdir),
                "--app-id", "cv.opencelst.app",
                "--app-name", "OpenCELST",
                "--version", "0.1.0",
                "--build-number", "72",
                "--skip-pack",
            ])
            self.assertEqual(rc, 0)

            # AppRun checks
            apprun = appdir / "AppRun"
            self.assertTrue(apprun.is_file())
            self.assertTrue(bool(apprun.stat().st_mode & stat.S_IXUSR))
            apprun_text = apprun.read_text(encoding="utf-8")
            self.assertIn("GST_PLUGIN_SYSTEM_PATH_1_0", apprun_text)
            self.assertIn("GST_REGISTRY_1_0", apprun_text)
            self.assertIn('export PATH="${PATH}:${HERE}/usr/libexec/opencelst-bin"', apprun_text)
            self.assertNotIn("export LD_LIBRARY_PATH", apprun_text)
            self.assertIn('exec "${HERE}/usr/bin/opencelst" "$@"', apprun_text)

            # Verify OPENCELST_LIBMPV is present whenever libmpv was found on this host
            if (appdir / "usr" / "lib" / "libmpv.so.1").exists() or (appdir / "usr" / "lib" / "libmpv.so.2").exists():
                self.assertIn("OPENCELST_LIBMPV", apprun_text)
            else:
                # Directly verify _write_apprun emits OPENCELST_LIBMPV when soname is provided
                builder._write_apprun(appdir, "libmpv.so.1")
                self.assertIn("OPENCELST_LIBMPV", apprun.read_text(encoding="utf-8"))

            # Desktop file checks
            for dp in (
                appdir / "cv.opencelst.app.desktop",
                appdir / "usr" / "share" / "applications" / "cv.opencelst.app.desktop",
            ):
                self.assertTrue(dp.is_file(), f"Missing {dp}")
                txt = dp.read_text(encoding="utf-8")
                self.assertIn("Exec=opencelst", txt)
                self.assertIn("Icon=cv.opencelst.app", txt)
                self.assertIn("StartupWMClass=opencelst", txt)
                self.assertIn("X-AppImage-Version=0.1.0", txt)
                self.assertIn("X-OpenCELST-VersionCode=72", txt)

            # Icon & .DirIcon checks
            icon = appdir / "cv.opencelst.app.png"
            self.assertTrue(icon.is_file())
            self.assertEqual(icon.read_bytes()[:8], b"\x89PNG\r\n\x1a\n")
            dir_icon = appdir / ".DirIcon"
            self.assertTrue(dir_icon.is_symlink())
            self.assertEqual(os.readlink(dir_icon), "cv.opencelst.app.png")

            # AppStream XML checks
            appdata = appdir / "usr" / "share" / "metainfo" / "cv.opencelst.app.appdata.xml"
            self.assertTrue(appdata.is_file())
            parsed = ET.parse(appdata).getroot()
            self.assertEqual(parsed.findtext("id"), "cv.opencelst.app")
            release = parsed.find("./releases/release")
            self.assertIsNotNone(release)
            self.assertEqual(release.attrib.get("version"), "0.1.0")
            vc_el = parsed.find("./custom/value[@key='opencelst::versionCode']")
            self.assertIsNotNone(vc_el)
            self.assertEqual(vc_el.text, "72")

            meta_path = appdir / "usr" / "share" / "opencelst" / "build-meta.json"
            self.assertTrue(meta_path.is_file())
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
            self.assertEqual(meta, {"app_id": "cv.opencelst.app", "version": "0.1.0", "version_code": 72})

            # Verify auto-detection from pubspec.yaml (strips '+build' for version, reads '+build' for version_code)
            (root / "pubspec.yaml").write_text("name: opencelst\nversion: 0.0.1+1\n", encoding="utf-8")
            rc2 = builder.main([
                "--root", str(root),
                "--bundle", str(bundle),
                "--appdir", str(appdir),
                "--app-id", "cv.opencelst.app",
                "--app-name", "OpenCELST",
                "--skip-pack",
            ])
            self.assertEqual(rc2, 0)
            parsed2 = ET.parse(appdata).getroot()
            release2 = parsed2.find("./releases/release")
            self.assertIsNotNone(release2)
            self.assertEqual(release2.attrib.get("version"), "0.0.1")
            vc_el2 = parsed2.find("./custom/value[@key='opencelst::versionCode']")
            self.assertIsNotNone(vc_el2)
            self.assertEqual(vc_el2.text, "1")
            meta2 = json.loads(meta_path.read_text(encoding="utf-8"))
            self.assertEqual(meta2, {"app_id": "cv.opencelst.app", "version": "0.0.1", "version_code": 1})

            # Fallback when pubspec.yaml is missing
            (root / "pubspec.yaml").unlink()
            self.assertEqual(builder._detect_version(root, None), "0.0.1")
            self.assertEqual(builder._detect_version(root, " 1.2.3 "), "1.2.3")
            self.assertEqual(builder._detect_build_number(root, None), 1)
            self.assertEqual(builder._detect_build_number(root, 42), 42)

    def test_pack_appimage_uses_default_compressor_without_xz(self) -> None:
        with tempfile.TemporaryDirectory(prefix="opencelst-pack-test-") as tmp:
            appdir = Path(tmp) / "OpenCELST.AppDir"
            appdir.mkdir()
            output = Path(tmp) / "OpenCELST-x86_64.AppImage"
            fake_tool = Path(tmp) / "appimagetool"
            fake_tool.write_bytes(b"#!/bin/sh\n")
            fake_tool.chmod(0o755)

            recorded_cmds: list[list[str]] = []

            def fake_run(cmd, env=None, check=False, stdout=None, stderr=None):
                recorded_cmds.append([str(part) for part in cmd])
                output.write_bytes(b"\x7fELF" + b"\x00" * 16)
                return mock.Mock(returncode=0)

            with (
                mock.patch.object(builder.shutil, "which", return_value=None),
                mock.patch.object(builder.subprocess, "run", side_effect=fake_run),
            ):
                result = builder.pack_appimage(appdir, output, str(fake_tool))

            self.assertEqual(result, output)
            self.assertEqual(len(recorded_cmds), 1)
            self.assertEqual(recorded_cmds[0], [str(fake_tool), "--no-appstream", str(appdir), str(output)])
            self.assertNotIn("--comp", recorded_cmds[0])
            self.assertNotIn("xz", recorded_cmds[0])


if __name__ == "__main__":
    unittest.main()
