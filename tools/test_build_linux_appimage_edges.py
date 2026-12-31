#!/usr/bin/env python3
"""Edge-case unit tests for tools/build_linux_appimage.py (pure stdlib)."""
from __future__ import annotations

import json
import os
import stat
import struct
import subprocess
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path
from unittest import mock

ROOT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT_DIR / "tools"))

import build_linux_appimage as bla  # noqa: E402


class BuildLinuxAppImageEdgeTests(unittest.TestCase):
    def test_should_exclude_library_and_is_elf(self) -> None:
        self.assertTrue(bla.should_exclude_library(""))
        self.assertTrue(bla.should_exclude_library("/lib/x86_64-linux-gnu/libc.so.6"))
        self.assertTrue(bla.should_exclude_library("libpthread.so.0"))
        self.assertFalse(bla.should_exclude_library("libmpv.so.2"))

        with tempfile.TemporaryDirectory() as td:
            elf = Path(td) / "bin"
            elf.write_bytes(b"\x7fELF\x02\x01\x01\x00")
            self.assertTrue(bla._is_elf(elf))

            link = Path(td) / "bin_link"
            link.symlink_to(elf)
            self.assertFalse(bla._is_elf(link))

            non_elf = Path(td) / "txt"
            non_elf.write_bytes(b"#!/bin/sh\n")
            self.assertFalse(bla._is_elf(non_elf))
            self.assertFalse(bla._is_elf(Path(td) / "missing"))

    def test_run_ldd_and_generate_fallback_png(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            real_lib = Path(td) / "libfoo.so.1"
            real_lib.write_bytes(b"so")
            fake_ldd = (
                "\tlinux-vdso.so.1 (0x00007fff)\n"
                f"\tlibfoo.so.1 => {real_lib} (0x00007f00)\n"
                "\tlibmissing.so.2 => not found\n"
                f"\t{real_lib} (0x00007f11)\n"
            )
            proc = subprocess.CompletedProcess(args=["ldd"], returncode=0, stdout=fake_ldd, stderr="")
            with (
                mock.patch("shutil.which", return_value="/usr/bin/ldd"),
                mock.patch("subprocess.run", return_value=proc),
            ):
                resolved, missing = bla._run_ldd(Path(td) / "app")
            self.assertEqual(resolved["libfoo.so.1"], str(real_lib))
            self.assertEqual(missing, ["libmissing.so.2"])

        png = bla._generate_fallback_png(64)
        self.assertEqual(png[:8], b"\x89PNG\r\n\x1a\n")
        self.assertEqual(png[12:16], b"IHDR")
        w, h = struct.unpack(">II", png[16:24])
        self.assertEqual((w, h), (64, 64))

    def test_writers_desktop_appdata_meta_and_apprun(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td) / "repo"
            appdir = Path(td) / "AppDir"
            appdir.mkdir(parents=True)

            # Fallback desktop entry when no template exists
            d_path = bla._write_desktop_entry(root, appdir, "cv.opencelst.app", "OpenCELST", "0.0.1", 42)
            txt = d_path.read_text(encoding="utf-8")
            self.assertIn("X-AppImage-Version=0.0.1", txt)
            self.assertIn("X-OpenCELST-VersionCode=42", txt)

            # Existing desktop template updated with missing keys appended
            tmpl = root / "linux" / "packaging" / "cv.opencelst.app.desktop"
            tmpl.parent.mkdir(parents=True, exist_ok=True)
            tmpl.write_text("[Desktop Entry]\nName=Custom\nExec=oldbin\n", encoding="utf-8")
            d2 = bla._write_desktop_entry(root, appdir, "cv.opencelst.app", "OpenCELST", "1.2.3", 99)
            t2 = d2.read_text(encoding="utf-8")
            self.assertIn("Exec=opencelst", t2)
            self.assertIn("Icon=cv.opencelst.app", t2)
            self.assertIn("StartupWMClass=opencelst", t2)
            self.assertIn("X-AppImage-Version=1.2.3", t2)
            self.assertIn("X-OpenCELST-VersionCode=99", t2)

            xml_path = bla._write_appdata_xml(appdir, "cv.opencelst.app", "OpenCELST", "1.2.3", 99)
            tree = ET.parse(xml_path)
            self.assertEqual(tree.getroot().findtext("id"), "cv.opencelst.app")

            meta_path = bla._write_build_meta(appdir, "cv.opencelst.app", "1.2.3", 99)
            self.assertEqual(
                json.loads(meta_path.read_text(encoding="utf-8")),
                {"app_id": "cv.opencelst.app", "version": "1.2.3", "version_code": 99},
            )

            ar_mpv = bla._write_apprun(appdir, "libmpv.so.2")
            self.assertIn("OPENCELST_LIBMPV", ar_mpv.read_text(encoding="utf-8"))
            self.assertTrue(os.stat(ar_mpv).st_mode & stat.S_IXUSR)

            ar_nompv = bla._write_apprun(appdir, None)
            self.assertNotIn("OPENCELST_LIBMPV", ar_nompv.read_text(encoding="utf-8"))

    def test_version_build_number_args_and_resolve_appimagetool(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            self.assertEqual(bla._detect_version(root, "2.0.0"), "2.0.0")
            self.assertEqual(bla._detect_version(root, None), bla.DEFAULT_VERSION)
            self.assertEqual(bla._detect_build_number(root, 15), 15)
            self.assertEqual(bla._detect_build_number(root, None), bla.DEFAULT_BUILD_NUMBER)
            with self.assertRaises(ValueError):
                bla._detect_build_number(root, 0)

            (root / "pubspec.yaml").write_text("name: opencelst\nversion: 0.4.2+77\n", encoding="utf-8")
            self.assertEqual(bla._detect_version(root, None), "0.4.2")
            self.assertEqual(bla._detect_build_number(root, None), 77)

            args = bla.parse_args(["--root", str(root), "--skip-pack", "--verify", "--build-number", "88"])
            self.assertTrue(args.skip_pack)
            self.assertTrue(args.verify)
            self.assertEqual(args.build_number, 88)

            tool = root / "appimagetool"
            tool.write_bytes(b"tool")
            self.assertEqual(bla._resolve_appimagetool(str(tool)), tool.resolve())
            with self.assertRaises(FileNotFoundError):
                bla._resolve_appimagetool(str(root / "missing-tool"))

    def test_verify_appimage_errors_and_valid_mock(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            missing = Path(td) / "nope.AppImage"
            with self.assertRaises(FileNotFoundError):
                bla.verify_appimage(missing)

            bad_elf = Path(td) / "bad.AppImage"
            bad_elf.write_bytes(b"not-an-elf-file!!")
            with self.assertRaises(RuntimeError) as ctx:
                bla.verify_appimage(bad_elf)
            self.assertIn("ELF magic", str(ctx.exception))

            bad_ai = Path(td) / "bad_ai.AppImage"
            bad_ai.write_bytes(b"\x7fELF\x02\x01\x01\x00XYZ\x00\x00\x00\x00\x00")
            with self.assertRaises(RuntimeError) as ctx:
                bla.verify_appimage(bad_ai)
            self.assertIn("type-2 magic", str(ctx.exception))

            valid_ai = Path(td) / "ok.AppImage"
            valid_ai.write_bytes(b"\x7fELF\x02\x01\x01\x00AI\x02\x00\x00\x00\x00\x00")

            def _fake_extract(cmd: list[str], cwd: str, env: dict, **kwargs: object) -> subprocess.CompletedProcess:
                sq = Path(cwd) / "squashfs-root"
                (sq / "AppRun").parent.mkdir(parents=True, exist_ok=True)
                (sq / "AppRun").write_text("#!/bin/sh\n", encoding="utf-8")
                (sq / "usr" / "bin" / "data" / "flutter_assets").mkdir(parents=True, exist_ok=True)
                (sq / "usr" / "bin" / "opencelst").write_bytes(b"\x7fELF")
                return subprocess.CompletedProcess(args=cmd, returncode=0, stdout="", stderr="")

            with (
                mock.patch("subprocess.run", side_effect=_fake_extract),
                mock.patch.object(bla, "_run_ldd", return_value=({}, [])),
            ):
                bla.verify_appimage(valid_ai)


if __name__ == "__main__":
    unittest.main(verbosity=2)
