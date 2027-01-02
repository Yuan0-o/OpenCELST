#!/usr/bin/env python3
"""纯标准库测试：验证 4 档无「高考」字样难度体系与全局 1.0.0 版本号一致性。"""
from __future__ import annotations

import ast
import re
import unittest
from pathlib import Path
from typing import Optional

ROOT_DIR = Path(__file__).resolve().parent.parent


def _load_backend_difficulty_symbols() -> tuple[dict, dict, object, str]:
    app_path = ROOT_DIR / "server" / "app.py"
    source = app_path.read_text(encoding="utf-8")
    tree = ast.parse(source, filename=str(app_path))

    fastapi_version = ""
    wanted_names = {"DIFFICULTY_GUIDANCE", "DIFFICULTY_ALIASES"}
    snippets: list[ast.stmt] = []

    for node in tree.body:
        if isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name) and target.id in wanted_names:
                    snippets.append(node)
                if (
                    isinstance(target, ast.Name)
                    and target.id == "app"
                    and isinstance(node.value, ast.Call)
                ):
                    for kw in node.value.keywords:
                        if kw.arg == "version" and isinstance(kw.value, ast.Constant):
                            fastapi_version = str(kw.value.value)
        elif isinstance(node, ast.FunctionDef) and node.name == "_normalize_difficulty":
            snippets.append(node)

    ns: dict = {"Optional": Optional}
    mod = ast.Module(body=snippets, type_ignores=[])
    exec(compile(mod, filename=str(app_path), mode="exec"), ns)
    return (
        ns["DIFFICULTY_GUIDANCE"],
        ns["DIFFICULTY_ALIASES"],
        ns["_normalize_difficulty"],
        fastapi_version,
    )


class DifficultyAndVersionTests(unittest.TestCase):
    def test_backend_four_difficulties_and_aliases(self) -> None:
        guidance, aliases, normalize, version = _load_backend_difficulty_symbols()
        self.assertRegex(version, r"^\d+\.\d+\.\d+$")

        expected_keys = ["basic", "standard", "advanced", "challenge"]
        expected_labels = ["基础入门", "标准实战", "进阶突破", "极限挑战"]
        self.assertEqual(list(guidance.keys()), expected_keys)
        self.assertEqual([guidance[k][0] for k in expected_keys], expected_labels)

        for key, (label, text) in guidance.items():
            self.assertNotIn("高考", label, f"{key} label should not mention 高考")
            self.assertNotIn("高考", text, f"{key} guidance should not mention 高考")

        self.assertEqual(aliases, {"easy": "basic", "hard": "advanced"})
        for key in expected_keys:
            self.assertEqual(normalize(key), key)
            self.assertEqual(normalize(f"  {key.upper()} "), key)
        self.assertEqual(normalize("easy"), "basic")
        self.assertEqual(normalize("hard"), "advanced")
        self.assertEqual(normalize(None), "standard")
        self.assertEqual(normalize("unknown"), "standard")

    def test_version_0_0_1_consistent_across_repo(self) -> None:
        _, _, _, fastapi_ver = _load_backend_difficulty_symbols()
        pubspec = (ROOT_DIR / "pubspec.yaml").read_text(encoding="utf-8")
        m_pub = re.search(r"^version:\s*(\d+\.\d+\.\d+)\+\d+", pubspec, re.M)
        self.assertIsNotNone(m_pub, "pubspec.yaml missing version: X.Y.Z+N")
        assert m_pub is not None
        ver = m_pub.group(1)
        self.assertEqual(fastapi_ver, ver)

        iss = (ROOT_DIR / "tools" / "OpenCELST.iss").read_text(encoding="utf-8")
        self.assertIn(f'#define AppVersion "{ver}"', iss.replace("  #define", "#define"))

        part_a_video = (ROOT_DIR / "server" / "part_a_video.py").read_text(encoding="utf-8")
        self.assertIn(f"OpenCELST/{ver}", part_a_video)

        app_version = (ROOT_DIR / "lib" / "core" / "app_version.dart").read_text(encoding="utf-8")
        self.assertIn(f"'{ver}'", app_version)

    def test_flutter_exam_difficulty_enum_four_levels_no_gaokao(self) -> None:
        dart_src = (ROOT_DIR / "lib" / "core" / "ai" / "ai_paper_service.dart").read_text(
            encoding="utf-8"
        )
        m = re.search(r"enum ExamDifficulty\s*\{.*?\n\}", dart_src, flags=re.S)
        self.assertIsNotNone(m, "enum ExamDifficulty block not found")
        block = m.group(0)
        for label in ("基础入门", "标准实战", "进阶突破", "极限挑战"):
            self.assertIn(label, block)
        for code in ("basic", "standard", "advanced", "challenge"):
            self.assertIn(f"'{code}'", block)
        self.assertNotIn("高考", block)


if __name__ == "__main__":
    unittest.main()
