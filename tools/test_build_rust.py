#!/usr/bin/env python3
"""Unit tests for tools/build_rust.py (never mutates real server binaries)."""
from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

TOOLS_DIR = Path(__file__).resolve().parent
ROOT_DIR = TOOLS_DIR.parent
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

import build_rust as br  # noqa: E402


class BuildRustTests(unittest.TestCase):
    def test_cargo_bin_resolution(self) -> None:
        with mock.patch.object(br.shutil, "which", return_value="/usr/bin/cargo"):
            self.assertEqual(br._cargo_bin(), "/usr/bin/cargo")

        with tempfile.TemporaryDirectory() as td:
            fake_home = Path(td)
            fallback = fake_home / ".cargo" / "bin" / "cargo"
            fallback.parent.mkdir(parents=True)
            fallback.write_text("#!/bin/sh\n", encoding="utf-8")
            with (
                mock.patch.object(br.shutil, "which", return_value=None),
                mock.patch.object(br.Path, "home", return_value=fake_home),
            ):
                self.assertEqual(br._cargo_bin(), str(fallback))

            empty_home = fake_home / "empty"
            empty_home.mkdir()
            with (
                mock.patch.object(br.shutil, "which", return_value=None),
                mock.patch.object(br.Path, "home", return_value=empty_home),
            ):
                with self.assertRaises(FileNotFoundError):
                    br._cargo_bin()

    def test_install_native_lib_atomic_copy_and_modes(self) -> None:
        cases = (
            ("libopencelst_native.so", "opencelst_native.abi3.so"),
            ("opencelst_native.dll", "opencelst_native.pyd"),
            ("libopencelst_native.dylib", "opencelst_native.abi3.so"),
        )
        for src_name, dst_name in cases:
            with tempfile.TemporaryDirectory() as td:
                target_dir = Path(td) / "target"
                server_dir = Path(td) / "server"
                target_dir.mkdir()
                server_dir.mkdir()
                (target_dir / src_name).write_bytes(b"native-binary")

                with (
                    mock.patch.object(br, "ROOT_DIR", Path(td)),
                    mock.patch.object(br, "SERVER_DIR", server_dir),
                ):
                    installed = br._install_native_lib(target_dir)
                self.assertEqual(installed, server_dir / dst_name)
                self.assertEqual(installed.read_bytes(), b"native-binary")
                self.assertEqual(installed.stat().st_mode & 0o755, 0o755)
                self.assertFalse(installed.with_suffix(installed.suffix + ".tmp").exists())

        with tempfile.TemporaryDirectory() as td:
            with self.assertRaises(FileNotFoundError):
                br._install_native_lib(Path(td))

    @unittest.skipUnless(
        (ROOT_DIR / "server" / "opencelst_native.abi3.so").is_file(),
        "compiled native extension not present",
    )
    def test_smoke_test_import_succeeds(self) -> None:
        br._smoke_test_import()

    def test_main_cli_flag_propagation(self) -> None:
        calls: list[list[str]] = []

        def _fake_run(cmd, check=False):
            calls.append(list(cmd))
            return mock.Mock(returncode=0)

        with (
            mock.patch.object(br, "_cargo_bin", return_value="/fake/cargo"),
            mock.patch.object(br.subprocess, "run", side_effect=_fake_run),
            mock.patch.object(br, "_install_native_lib") as m_install,
            mock.patch.object(br, "_smoke_test_import") as m_smoke,
            mock.patch.object(sys, "argv", ["build_rust.py", "--debug", "--native-only", "--test"]),
        ):
            rc = br.main()
        self.assertEqual(rc, 0)
        self.assertEqual(calls[0][:2], ["/fake/cargo", "test"])
        self.assertEqual(calls[1][:2], ["/fake/cargo", "build"])
        self.assertNotIn("--release", calls[1])
        self.assertIn("opencelst-native", calls[1])
        m_install.assert_called_once_with(br.RUST_DIR / "target" / "debug")
        m_smoke.assert_called_once()


if __name__ == "__main__":
    unittest.main()
