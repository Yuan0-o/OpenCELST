#!/usr/bin/env python3
"""Unit tests for landing/tools/build_community_pages.py and generated page invariants."""
from __future__ import annotations

import json
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
LANDING_DIR = ROOT_DIR / "landing"
sys.path.insert(0, str(LANDING_DIR / "tools"))

import build_community_pages as bcp  # noqa: E402


class BuildCommunityPagesUnitTests(unittest.TestCase):
    def test_between_extract_and_footer_edge_cases(self) -> None:
        self.assertEqual(bcp.between("xx<mid>yy", "<", ">", include_end=True), "<mid>")
        self.assertEqual(bcp.between("xx<mid>yy", "<", ">", include_end=False), "<mid")
        with self.assertRaises(ValueError):
            bcp.between("hello", "[", "]")
        with self.assertRaises(ValueError):
            bcp.between("hello [world", "[", "]")

        with self.assertRaises(AttributeError):
            bcp.extract("<html><body>missing markers</body></html>")

        for label in ("在线测评", "下载", "更新日志", "试题资源", "许可证", "GitHub"):
            foot = bcp.footer(label)
            self.assertEqual(foot.count('aria-current="page"'), 1)
            self.assertIn(f'class="cur" aria-current="page">{label}</a>', foot)
        self.assertEqual(bcp.footer("").count('aria-current="page"'), 0)

    def test_download_html_and_index_html_preserve_required_markers(self) -> None:
        dl = (LANDING_DIR / "download.html").read_text(encoding="utf-8")
        parts = bcp.extract(dl)
        for key in ("favicon", "head_script", "css_base", "css_foot", "css_toast", "header", "js_common"):
            self.assertIn(key, parts)
            self.assertGreater(len(parts[key].strip()), 10)

        idx = (LANDING_DIR / "index.html").read_text(encoding="utf-8")
        self.assertIn("<!DOCTYPE html>", idx)
        self.assertIn("opencelst.cv", idx)
        self.assertIn("tap-highlight-color", idx)
        self.assertIn("prefers-reduced-motion", idx)

    def test_generated_pages_structural_and_ios_ui_invariants(self) -> None:
        pages = (
            "changelog/index.html",
            "issue/index.html",
            "login/index.html",
            "signup/index.html",
            "license/index.html",
            "exercise/index.html",
        )
        for rel in pages:
            html = (LANDING_DIR / rel).read_text(encoding="utf-8")
            self.assertIn("<!doctype html>", html.lower(), msg=rel)
            self.assertIn("<title>", html, msg=rel)
            self.assertIn('name="description"', html, msg=rel)
            self.assertIn('http-equiv="Content-Security-Policy"', html, msg=rel)
            self.assertIn("tap-highlight-color", html, msg=rel)
            self.assertIn("prefers-reduced-motion", html, msg=rel)
            self.assertIn("data-theme", html, msg=rel)
            self.assertNotIn("{{", html, msg=rel)
            self.assertNotIn("TODO_PLACEHOLDER", html, msg=rel)

    def test_build_license_body_escapes_html_and_changelog_overrides_valid(self) -> None:
        body = bcp.build_license_body("MIT License <script>alert(1)</script> & Co.")
        self.assertIn("&lt;script&gt;alert(1)&lt;/script&gt;", body)
        self.assertNotIn("<script>alert(1)</script>", body)

        overrides_path = ROOT_DIR / "docs" / "changelog-overrides.json"
        self.assertTrue(overrides_path.is_file())
        data = json.loads(overrides_path.read_text(encoding="utf-8"))
        self.assertIsInstance(data, dict)

    def test_exercise_modal_locks_vertical_scroll_while_open(self) -> None:
        html = (LANDING_DIR / "exercise" / "index.html").read_text(encoding="utf-8")
        self.assertIn("html.ex-scroll-lock{overflow:hidden;overscroll-behavior:none}", html)
        self.assertIn(
            "body.ex-scroll-lock{position:fixed;left:0;right:0;width:100%;overflow:hidden;overscroll-behavior:none;touch-action:none}",
            html,
        )
        self.assertIn("overscroll-behavior:contain;touch-action:none", html)
        self.assertIn("max-height:calc(100dvh - 40px)", html)

        open_match = re.search(r"function openExModal\(item\)\{(.*?)\n\}", html, re.S)
        close_match = re.search(r"function closeExModal\(\)\{(.*?)\n\}", html, re.S)
        self.assertIsNotNone(open_match)
        self.assertIsNotNone(close_match)
        self.assertIn("lockExScroll();", open_match.group(1))
        self.assertIn("unlockExScroll();", close_match.group(1))
        self.assertRegex(html, r"exModalBg\.addEventListener\('touchmove',[\s\S]*?\{\s*passive:\s*false\s*\}\)")
        self.assertRegex(html, r"exModalBg\.addEventListener\('wheel',[\s\S]*?\{\s*passive:\s*false\s*\}\)")

        node = shutil.which("node")
        if node:
            scripts = re.findall(r"<script[^>]*>(.*?)</script>", html, re.S)
            self.assertTrue(scripts)
            with tempfile.TemporaryDirectory() as td:
                for i, script in enumerate(scripts):
                    if not script.strip():
                        continue
                    js_path = Path(td) / f"inline_{i}.js"
                    js_path.write_text(script, encoding="utf-8")
                    res = subprocess.run([node, "--check", str(js_path)], capture_output=True, text=True)
                    self.assertEqual(res.returncode, 0, msg=f"JS syntax error in script {i}: {res.stderr}")

    def test_exercise_filter_pills_and_stale_guard(self) -> None:
        html = (LANDING_DIR / "exercise" / "index.html").read_text(encoding="utf-8")
        for sec, selected in (
            ("all", "true"),
            ("full", "false"),
            ("part_a", "false"),
            ("part_b", "false"),
            ("part_c", "false"),
        ):
            self.assertRegex(
                html,
                rf'<button[^>]*class="ex-pill[^"]*"[^>]*role="tab"[^>]*aria-selected="{selected}"[^>]*data-sec="{sec}"',
                msg=f"missing or invalid filter pill for {sec}",
            )
        self.assertIn("var exReqSeq = 0;", html)
        self.assertIn("if (reqId !== exReqSeq) return;", html)
        self.assertIn("function filterGroupsBySection(groups, sec)", html)
        self.assertIn("renderGroups(filterGroupsBySection(res.groups || [], activeSec));", html)

        node = shutil.which("node")
        if node:
            scripts = re.findall(r"<script[^>]*>(.*?)</script>", html, re.S)
            with tempfile.TemporaryDirectory() as td:
                for i, script in enumerate(scripts):
                    if not script.strip():
                        continue
                    js_path = Path(td) / f"filter_{i}.js"
                    js_path.write_text(script, encoding="utf-8")
                    res = subprocess.run([node, "--check", str(js_path)], capture_output=True, text=True)
                    self.assertEqual(res.returncode, 0, msg=f"JS syntax error in script {i}: {res.stderr}")

    def test_exercise_page_uses_defined_dark_and_light_theme_tokens(self) -> None:
        html = (LANDING_DIR / "exercise" / "index.html").read_text(encoding="utf-8")
        for bad in ("var(--glass-thin", "var(--glass-regular", "var(--fg)"):
            self.assertNotIn(bad, html, msg=f"unexpected undefined token {bad} in exercise/index.html")

        for theme in ("dark", "light"):
            m = re.search(rf"html\[data-theme={theme}\]\{{[^}}]*--ex-glass-thin:[^}}]*\}}", html)
            self.assertIsNotNone(m, msg=f"missing scoped --ex-* block for {theme} theme")
            block = m.group(0)
            for tok in ("--ex-glass-thin:", "--ex-glass-regular:", "--ex-card-bg:", "--ex-modal-bg:"):
                self.assertIn(tok, block, msg=f"missing {tok} in {theme} theme")

        for sel, tok in (
            (".ex-group{", "--ex-glass-regular"),
            (".ex-card{", "--ex-card-bg"),
            (".ex-pill{", "--ex-glass-thin"),
            (".ex-search input{", "--ex-input-bg"),
            (".ex-modal{", "--ex-modal-bg"),
        ):
            idx = html.find(sel)
            self.assertNotEqual(idx, -1, msg=f"missing selector {sel}")
            rule_end = html.find("}", idx)
            self.assertIn(tok, html[idx:rule_end], msg=f"{sel} should reference {tok}")

        rt_blocks = re.findall(r"@media \(prefers-reduced-transparency:\s*reduce\)\{([\s\S]*?)\n\}", html)
        self.assertTrue(rt_blocks, msg="missing prefers-reduced-transparency rule")
        rt_combined = "\n".join(rt_blocks)
        self.assertIn(".ex-group", rt_combined)
        self.assertIn(".ex-modal", rt_combined)

    def test_exercise_search_bar_stretched_and_centered(self) -> None:
        html = (LANDING_DIR / "exercise" / "index.html").read_text(encoding="utf-8")
        self.assertIn(
            ".ex-controls{display:flex;flex-direction:column;gap:12px;align-items:center;margin:18px 0 26px}",
            html,
        )
        self.assertIn(
            ".ex-pills{display:flex;flex-wrap:wrap;justify-content:center;gap:8px;width:100%}",
            html,
        )
        self.assertIn(
            ".ex-search{width:100%;max-width:640px;margin:0 auto;position:relative}",
            html,
        )
        match = re.search(r"\.ex-search input\{([^}]*)\}", html)
        self.assertIsNotNone(match, "missing .ex-search input CSS rule")
        body = match.group(1)
        self.assertTrue(
            body.startswith("display:block;width:100%;height:44px;"),
            msg=f"unexpected .ex-search input prefix: {body}",
        )
        self.assertIn("-webkit-tap-highlight-color:transparent", body)
        self.assertIn("outline:none", body)

    def test_download_and_index_theme_parity_and_site_sync(self) -> None:
        idx = (LANDING_DIR / "index.html").read_text(encoding="utf-8")
        dl = (LANDING_DIR / "download.html").read_text(encoding="utf-8")
        for label, html in (("index.html", idx), ("download.html", dl)):
            self.assertIn("oc-site-theme", html, msg=label)
            self.assertIn("site_theme", html, msg=label)
            self.assertIn("readSiteCookie", html, msg=label)
            self.assertIn("writeSiteCookie", html, msg=label)
            btn_pri = re.search(r'<style id="oc-ios-glass">[\s\S]*?\.btn-primary\{([^}]*)\}', html)
            self.assertIsNotNone(btn_pri, msg=f"missing glass .btn-primary in {label}")
            self.assertIn("color:#ffffff", btn_pri.group(1), msg=label)
        self.assertIn("--dlg-bg:#1c1c1e", dl)
        self.assertIn("--dlg-bg:#ffffff", dl)
        self.assertIn(
            ".dl-card.is-rec{border-color:transparent;background:linear-gradient(var(--bg2),var(--bg2)) padding-box,var(--grad) border-box}",
            dl,
        )
        # Ensure app origin remains isolated from oc-site-theme cookie
        self.assertIn("if (IS_APP_ORIGIN) return null;", dl)
        self.assertIn("if(!isAppOrigin){try{var cm=document.cookie.match", dl)
        # Both pages should share identical #oc-ios-glass dark/light palette tokens (aside from dl's --dlg-bg)
        for theme in ("dark", "light"):
            im = re.search(rf'<style id="oc-ios-glass">[\s\S]*?html\[data-theme={theme}\]\{{\s*([\s\S]*?)\}}', idx)
            dm = re.search(rf'<style id="oc-ios-glass">[\s\S]*?html\[data-theme={theme}\]\{{\s*([\s\S]*?)\}}', dl)
            self.assertIsNotNone(im, msg=f"index missing {theme} glass block")
            self.assertIsNotNone(dm, msg=f"download missing {theme} glass block")
            for pair in ("--bg:", "--bg2:", "--panel:", "--text:", "--surface:", "--surface-2:", "--nav-bg:", "--blue:"):
                iv = re.search(rf"{re.escape(pair)}[^;]+", im.group(1))
                dv = re.search(rf"{re.escape(pair)}[^;]+", dm.group(1))
                self.assertIsNotNone(iv)
                self.assertIsNotNone(dv)
                self.assertEqual(iv.group(0), dv.group(0), msg=f"mismatch {theme} {pair}")

    def test_index_live_paper_count_and_js_syntax(self) -> None:
        idx = (LANDING_DIR / "index.html").read_text(encoding="utf-8")
        self.assertNotIn("48 套真题内置", idx)
        self.assertNotIn("套真题内置", idx)
        self.assertNotIn("内置 48 套真题", idx)
        self.assertGreaterEqual(idx.count("data-paper-total"), 3)
        self.assertIn("套试题", idx)
        self.assertIn("/api/exercises/stats", idx)
        self.assertIn("/api/exercises?section=full&page=1&page_size=60", idx)

        node = shutil.which("node")
        if node:
            for rel in (
                "index.html",
                "download.html",
                "changelog/index.html",
                "issue/index.html",
                "login/index.html",
                "signup/index.html",
                "license/index.html",
                "exercise/index.html",
            ):
                html = (LANDING_DIR / rel).read_text(encoding="utf-8")
                scripts = re.findall(r"<script[^>]*>(.*?)</script>", html, re.S)
                self.assertTrue(scripts, msg=rel)
                with tempfile.TemporaryDirectory() as td:
                    for i, script in enumerate(scripts):
                        if not script.strip():
                            continue
                        js_path = Path(td) / f"page_{i}.js"
                        js_path.write_text(script, encoding="utf-8")
                        res = subprocess.run([node, "--check", str(js_path)], capture_output=True, text=True)
                        self.assertEqual(res.returncode, 0, msg=f"JS syntax error in {rel} script {i}: {res.stderr}")


if __name__ == "__main__":
    unittest.main(verbosity=2)
