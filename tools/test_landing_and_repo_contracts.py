#!/usr/bin/env python3
"""Contract tests for landing pages, _headers, CI workflow, app version, GlyphGuard, and Dart conditional exports."""
from __future__ import annotations

import html as _html
import re
import sys
import tempfile
import unittest
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
LANDING_DIR = ROOT_DIR / "landing"
LANDING_TOOLS_DIR = LANDING_DIR / "tools"
if str(LANDING_TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(LANDING_TOOLS_DIR))

import build_community_pages as bcp  # noqa: E402


def _strip_dart_comments(text: str) -> str:
    text = re.sub(r"/\*.*?\*/", "", text, flags=re.S)
    text = re.sub(r"//.*", "", text)
    return text


def _extract_public_dart_symbols(text: str) -> set[str]:
    clean = _strip_dart_comments(text)
    syms: set[str] = set()
    for m in re.finditer(
        r"^(?:abstract\s+)?(?:final\s+|base\s+|sealed\s+)?(?:class|typedef|enum|mixin)\s+([A-Za-z][A-Za-z0-9_]*)",
        clean,
        re.M,
    ):
        syms.add(m.group(1))
    for m in re.finditer(
        r"^(?:Future<[^>]+>|Stream<[^>]+>|Widget|void|bool|int|double|String(?:\?)?|[A-Z][A-Za-z0-9_<>?]*)\s+(?:get\s+)?([a-z][A-Za-z0-9_]*)\s*(?:\(|=>|;|\{)",
        clean,
        re.M,
    ):
        syms.add(m.group(1))
    return syms


class LandingAndBuildCommunityPagesTests(unittest.TestCase):
    def test_extract_between_and_footer_helpers(self) -> None:
        self.assertEqual(bcp.between("a[bc]d", "[", "]", include_end=True), "[bc]")
        self.assertEqual(bcp.between("a[bc]d", "[", "]", include_end=False), "[bc")

        parts = bcp.extract((LANDING_DIR / "download.html").read_text(encoding="utf-8"))
        for key in ("favicon", "head_script", "css_base", "css_foot", "css_toast", "header", "js_common"):
            self.assertIn(key, parts)
            self.assertTrue(parts[key].strip(), msg=f"empty extracted part: {key}")

        foot = bcp.footer("下载")
        self.assertEqual(foot.count('aria-current="page"'), 1)
        self.assertIn('class="cur" aria-current="page">下载</a>', foot)
        self.assertEqual(bcp.footer("").count('aria-current="page"'), 0)

    def test_generated_community_pages_match_checked_in_files(self) -> None:
        orig_landing = bcp.LANDING
        with tempfile.TemporaryDirectory() as td:
            out_dir = Path(td)
            try:
                bcp.LANDING = out_dir
                rc = bcp.main()
                self.assertEqual(rc, 0)
            finally:
                bcp.LANDING = orig_landing

            expected_pages = (
                "changelog/index.html",
                "issue/index.html",
                "login/index.html",
                "signup/index.html",
                "license/index.html",
                "exercise/index.html",
            )
            for rel in expected_pages:
                gen = out_dir / rel
                repo = LANDING_DIR / rel
                self.assertTrue(gen.is_file(), msg=f"generator did not write {rel}")
                self.assertTrue(repo.is_file(), msg=f"missing checked-in {rel}")
                self.assertEqual(
                    repo.read_text(encoding="utf-8"),
                    gen.read_text(encoding="utf-8"),
                    msg=f"landing/{rel} has drifted from build_community_pages.py",
                )

    def test_license_page_contains_escaped_repo_license(self) -> None:
        license_text = (ROOT_DIR / "LICENSE").read_text(encoding="utf-8").strip()
        page_html = (LANDING_DIR / "license" / "index.html").read_text(encoding="utf-8")
        onboarding_dart = (
            ROOT_DIR / "lib" / "ui" / "screens" / "welcome_onboarding_screen.dart"
        ).read_text(encoding="utf-8")
        copyright_line = next(
            line for line in license_text.splitlines() if line.startswith("Copyright (c)")
        )
        agents_md = (ROOT_DIR / "AGENTS.md").read_text(encoding="utf-8")
        legacy_name = "jes" + "sica"
        self.assertIn("Evander Y. Zhao", copyright_line)
        self.assertIn(_html.escape(license_text), page_html)
        self.assertIn(copyright_line, onboarding_dart)
        for text in (license_text, page_html, onboarding_dart, agents_md):
            self.assertNotIn(legacy_name, text.lower())

    def test_all_landing_pages_enforce_ios_ui_accessibility_and_no_tap_box(self) -> None:
        pages = [
            "index.html",
            "download.html",
            "changelog/index.html",
            "issue/index.html",
            "login/index.html",
            "signup/index.html",
            "license/index.html",
            "exercise/index.html",
        ]
        for rel in pages:
            html = (LANDING_DIR / rel).read_text(encoding="utf-8")
            self.assertIn("tap-highlight-color", html, msg=f"missing tap-highlight-color in {rel}")
            self.assertIn("prefers-reduced-motion", html, msg=f"missing prefers-reduced-motion in {rel}")
            self.assertIn("data-theme", html, msg=f"missing light/dark theme support in {rel}")

    def test_headers_and_mail_assets_contracts(self) -> None:
        headers = (LANDING_DIR / "_headers").read_text(encoding="utf-8")
        for route in ("/", "/download", "/changelog", "/license", "/login", "/signup", "/issue", "/exercise"):
            self.assertIn(f"\n{route}\n", "\n" + headers, msg=f"missing header rule for {route}")
        self.assertIn("no-store", headers)
        self.assertIn("no-cache", headers)
        self.assertIn("/mail/copy.html", headers)
        self.assertIn("Referrer-Policy: no-referrer", headers)

        for asset in (
            "logo@2x.png",
            "noise.png",
            "founder1.jpg",
            "founder2.jpg",
            "copy.html",
            "bimi-logo.svg",
            "support-avatar.png",
        ):
            p = LANDING_DIR / "mail" / asset
            self.assertTrue(p.is_file(), msg=f"missing mail asset {asset}")
            self.assertGreater(p.stat().st_size, 0, msg=f"empty mail asset {asset}")


class RepoAndDartContractTests(unittest.TestCase):
    def test_default_app_version_is_001(self) -> None:
        src = (ROOT_DIR / "lib" / "core" / "app_version.dart").read_text(encoding="utf-8")
        pub = (ROOT_DIR / "pubspec.yaml").read_text(encoding="utf-8")
        m_pub = re.search(r"^version:\s*(\d+\.\d+\.\d+)\+\d+", pub, re.M)
        self.assertIsNotNone(m_pub)
        assert m_pub is not None
        self.assertRegex(src, rf"defaultValue:\s*'{re.escape(m_pub.group(1))}'")

    def test_ci_workflow_has_7_release_builds_and_deploy_deps(self) -> None:
        wf_dir = ROOT_DIR / ".github" / "workflows"
        self.assertFalse((wf_dir / "build_release.yml").exists(), "redundant build_release.yml must be removed")
        self.assertTrue((wf_dir / "build_alpha.yml").is_file())
        self.assertTrue((wf_dir / "build_stable.yml").is_file())
        self.assertTrue((wf_dir / "sync_release_to_r2.yml").is_file())
        all_yml = "\n".join(p.read_text(encoding="utf-8") for p in sorted(wf_dir.glob("*.yml")))
        build_lines = [
            line.strip()
            for line in all_yml.splitlines()
            if "flutter build " in line and "--config-only" not in line
        ]
        self.assertEqual(len(build_lines), 7, msg=f"unexpected release build lines: {build_lines}")

        for orchestrator in ("build_alpha.yml", "build_stable.yml"):
            yml = (wf_dir / orchestrator).read_text(encoding="utf-8")
            m_needs = re.search(r"^\s{2}deploy-vps:[\s\S]*?^\s{4}needs:\s*\[([^\]]+)\]", yml, re.M)
            self.assertIsNotNone(m_needs, f"deploy-vps needs block not found in {orchestrator}")
            assert m_needs is not None
            deps = {d.strip() for d in m_needs.group(1).split(",") if d.strip()}
            self.assertEqual(len(deps), 8, msg=f"deploy-vps needs mismatch in {orchestrator}: {deps}")
            self.assertEqual(
                deps,
                {
                    "lint-and-test",
                    "build-web-and-deploy",
                    "build-android-apk",
                    "build-windows-exe",
                    "build-linux-appimage",
                    "build-ios",
                    "build-macos",
                    "publish-release",
                },
            )

    def test_all_14_dart_conditional_export_groups_expose_stub_api(self) -> None:
        stubs = sorted((ROOT_DIR / "lib").rglob("*_stub.dart"))
        self.assertGreaterEqual(len(stubs), 14)
        checked_pairs = 0
        for stub in stubs:
            stub_syms = _extract_public_dart_symbols(stub.read_text(encoding="utf-8"))
            self.assertTrue(len(stub_syms) > 0, msg=f"no public symbols parsed in {stub}")
            base = str(stub)[: -len("_stub.dart")]
            for suffix in ("_web.dart", "_io.dart"):
                sib = Path(base + suffix)
                if not sib.is_file():
                    continue
                sib_syms = _extract_public_dart_symbols(sib.read_text(encoding="utf-8"))
                missing = sorted(stub_syms - sib_syms)
                self.assertEqual(
                    missing,
                    [],
                    msg=f"{stub.name} -> {sib.name} missing public symbols: {missing}",
                )
                checked_pairs += 1
        self.assertGreaterEqual(checked_pairs, 14)

    def test_glyph_guard_is_wired_into_ui_and_core(self) -> None:
        gg_file = ROOT_DIR / "lib" / "core" / "fonts" / "glyph_guard.dart"
        self.assertTrue(gg_file.is_file())
        refs = [
            p
            for p in (ROOT_DIR / "lib").rglob("*.dart")
            if p != gg_file and "GlyphGuard.ensure" in p.read_text(encoding="utf-8")
        ]
        self.assertGreaterEqual(len(refs), 1, "GlyphGuard.ensure should be wired into lib/")

    def test_repo_has_no_restricted_status_wording(self) -> None:
        banned = (
            "非" + "营利",
            "非" + "盈利",
            "不以" + "盈利",
            "不以" + "营利",
            "non-" + "profit",
            "non" + "profit",
            "not-for-" + "profit",
        )
        skip_dirs = {
            ".git",
            ".dart_tool",
            "build",
            "node_modules",
            "__pycache__",
            "target",
            "assets",
            "papers",
        }
        skip_exts = {
            ".png", ".jpg", ".jpeg", ".gif", ".webp", ".ico", ".svg",
            ".mp3", ".mp4", ".wav", ".ttf", ".otf", ".woff", ".woff2",
            ".so", ".zip", ".pdf", ".apk", ".ipa", ".exe", ".dmg", ".bin",
            ".pyc", ".o", ".rlib", ".a", ".dll", ".dylib",
        }
        hits: list[str] = []
        for p in sorted(ROOT_DIR.rglob("*")):
            if any(part in skip_dirs for part in p.parts):
                continue
            if not p.is_file() or p.suffix.lower() in skip_exts:
                continue
            try:
                content = p.read_text(encoding="utf-8", errors="ignore")
            except OSError:
                continue
            lower = content.lower()
            for term in banned:
                if term.lower() in lower:
                    rel = p.relative_to(ROOT_DIR)
                    hits.append(f"{rel}: contains {term!r}")
        self.assertEqual(hits, [], msg="Unexpected forbidden wording found:\n" + "\n".join(hits))

    def test_readme_has_no_v_version_references(self) -> None:
        text = (ROOT_DIR / "README.md").read_text(encoding="utf-8")
        v_tokens = re.findall(
            r"(?<![A-Za-z0-9_/])v(?:[0-9]+(?:\.[0-9]+)*|[xX]\.[yY]\.[zZ])(?![A-Za-z0-9_])",
            text,
            flags=re.I,
        )
        schema_tokens = re.findall(r"Schema\s*v\d+", text, flags=re.I)
        explicit_versions = re.findall(r"(?<![0-9.])(?:1.0.0|1\.0\.0)(?![0-9.])", text)
        self.assertEqual(v_tokens, [], msg=f"README.md must not contain v-version tokens: {v_tokens}")
        self.assertEqual(schema_tokens, [], msg=f"README.md must not contain Schema version tokens: {schema_tokens}")
        self.assertEqual(
            explicit_versions,
            [],
            msg=f"README.md must not contain explicit app version numbers: {explicit_versions}",
        )

    def test_readme_partb_five_answers_playback_matches_spec(self) -> None:
        text = (ROOT_DIR / "README.md").read_text(encoding="utf-8")
        self.assertNotIn("提问 1 遍", text)
        self.assertNotIn("播 1 遍", text)
        self.assertNotIn('"partBAnsPlayCount": 1', text)
        self.assertNotIn('"questionPlayCount": 1', text)
        self.assertIn("提问 2 遍（间隔 2 秒）", text)
        self.assertIn('"partBAnsPlayCount": 2', text)
        self.assertIn('"partBAnsGapMs": 2000', text)
        self.assertIn('"questionPlayCount": 2', text)
        self.assertIn('"questionGapMs": 2000', text)


if __name__ == "__main__":
    unittest.main()
