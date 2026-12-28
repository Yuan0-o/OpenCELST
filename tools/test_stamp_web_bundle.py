#!/usr/bin/env python3
"""Unit tests for tools/stamp_web_bundle.py."""
from __future__ import annotations

import hashlib
import sys
import tempfile
import unittest
from pathlib import Path

TOOLS_DIR = Path(__file__).resolve().parent
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

import stamp_web_bundle as mod  # noqa: E402

SAMPLE_INDEX = """<!DOCTYPE html>
<html>
<head>
  <base href="/">
  <meta charset="UTF-8">
</head>
<body>
  <script src="flutter_bootstrap.js" async></script>
</body>
</html>
"""

SAMPLE_BOOTSTRAP = (
    '(()=>{})();\n'
    '_flutter.buildConfig = {"builds":[{"compileTarget":"dart2js",'
    '"renderer":"canvaskit","mainJsPath":"main.dart.js"},{}]};\n'
)


class StampWebBundleTests(unittest.TestCase):
    def _create_web_dir(self, td: str, main_js: bytes = b"console.log('v1');") -> Path:
        web_dir = Path(td)
        (web_dir / "main.dart.js").write_bytes(main_js)
        (web_dir / "index.html").write_text(SAMPLE_INDEX, encoding="utf-8")
        (web_dir / "flutter_bootstrap.js").write_text(SAMPLE_BOOTSTRAP, encoding="utf-8")
        return web_dir

    def test_stamp_and_verify_fresh_bundle(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            payload = b"console.log('hello opencelst');"
            web_dir = self._create_web_dir(td, payload)
            expected_digest = hashlib.sha256(payload).hexdigest()[:8]
            expected_token = f"b75-{expected_digest}"

            token = mod.stamp_web_bundle(web_dir, 75)
            self.assertEqual(token, expected_token)
            self.assertEqual(mod.verify_stamped_web_bundle(web_dir, 75), expected_token)

            index_html = (web_dir / "index.html").read_text(encoding="utf-8")
            bootstrap_js = (web_dir / "flutter_bootstrap.js").read_text(encoding="utf-8")
            self.assertIn(f'src="flutter_bootstrap.js?v={expected_token}"', index_html)
            self.assertIn('<meta http-equiv="Cache-Control" content="no-cache, no-store, must-revalidate">', index_html)
            self.assertIn(f'"mainJsPath":"main.dart.js?v={expected_token}"', bootstrap_js)

    def test_restamp_replaces_token_without_duplication(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            web_dir = self._create_web_dir(td, b"v1")
            first_token = mod.stamp_web_bundle(web_dir, 75)

            v2_payload = b"v2-updated-bundle"
            (web_dir / "main.dart.js").write_bytes(v2_payload)
            expected_v2 = f"b76-{hashlib.sha256(v2_payload).hexdigest()[:8]}"

            second_token = mod.stamp_web_bundle(web_dir, 76)
            self.assertEqual(second_token, expected_v2)
            self.assertNotEqual(first_token, second_token)
            self.assertEqual(mod.verify_stamped_web_bundle(web_dir, 76), expected_v2)

            index_html = (web_dir / "index.html").read_text(encoding="utf-8")
            bootstrap_js = (web_dir / "flutter_bootstrap.js").read_text(encoding="utf-8")
            self.assertEqual(index_html.count("http-equiv=\"Cache-Control\""), 1)
            self.assertEqual(index_html.count("?v="), 1)
            self.assertNotIn(first_token, index_html)
            self.assertEqual(bootstrap_js.count("?v="), 1)
            self.assertNotIn(first_token, bootstrap_js)

    def test_verify_fails_on_missing_or_mismatched_token(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            web_dir = self._create_web_dir(td, b"payload")
            with self.assertRaisesRegex(ValueError, "does not reference"):
                mod.verify_stamped_web_bundle(web_dir, 75)

            mod.stamp_web_bundle(web_dir, 75)
            with self.assertRaisesRegex(ValueError, "does not reference"):
                mod.verify_stamped_web_bundle(web_dir, 76)

            (web_dir / "flutter_bootstrap.js").write_text(SAMPLE_BOOTSTRAP, encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "does not set"):
                mod.verify_stamped_web_bundle(web_dir, 75)

    def test_stamp_fails_if_patterns_missing(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            web_dir = self._create_web_dir(td, b"payload")
            (web_dir / "flutter_bootstrap.js").write_text("console.log('nope');", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "mainJsPath"):
                mod.stamp_web_bundle(web_dir, 75)

            (web_dir / "flutter_bootstrap.js").write_text(SAMPLE_BOOTSTRAP, encoding="utf-8")
            (web_dir / "index.html").write_text("<html><head></head><body></body></html>", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "flutter_bootstrap.js"):
                mod.stamp_web_bundle(web_dir, 75)

    def test_commented_out_viewport_gets_active_tag_and_verify_rejects_commented(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            commented_index = """<!DOCTYPE html>
<html>
<head>
  <base href="/">
  <!-- <meta name="viewport" content="width=device-width, initial-scale=1.0, viewport-fit=cover"> -->
</head>
<body>
  <script src="flutter_bootstrap.js" async></script>
</body>
</html>
"""
            web_dir = self._create_web_dir(td, b"viewport-test")
            (web_dir / "index.html").write_text(commented_index, encoding="utf-8")

            token = mod.stamp_web_bundle(web_dir, 80)
            self.assertEqual(mod.verify_stamped_web_bundle(web_dir, 80), token)
            stamped_html = (web_dir / "index.html").read_text(encoding="utf-8")
            self.assertTrue(mod.has_active_viewport_cover(stamped_html))
            uncommented = mod._strip_html_comments(stamped_html)
            self.assertEqual(len(mod._VIEWPORT_META_RE.findall(uncommented)), 1)

            # Re-stamp must stay idempotent
            mod.stamp_web_bundle(web_dir, 81)
            restamped_html = (web_dir / "index.html").read_text(encoding="utf-8")
            self.assertEqual(restamped_html.count('http-equiv="Cache-Control"'), 1)
            self.assertEqual(len(mod._VIEWPORT_META_RE.findall(mod._strip_html_comments(restamped_html))), 1)

            # Verify must fail if only commented-out viewport tag remains
            broken_html = restamped_html.replace(
                mod._VIEWPORT_META_TAG,
                "",
                1,
            )
            (web_dir / "index.html").write_text(broken_html, encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "viewport-fit=cover"):
                mod.verify_stamped_web_bundle(web_dir, 81)

    def test_existing_active_viewport_appends_viewport_fit_without_duplication(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            active_index = """<!DOCTYPE html>
<html>
<head>
  <base href="/">
  <meta name="viewport" content="width=device-width, initial-scale=1.0">
</head>
<body>
  <script src="flutter_bootstrap.js" async></script>
</body>
</html>
"""
            web_dir = self._create_web_dir(td, b"viewport-append")
            (web_dir / "index.html").write_text(active_index, encoding="utf-8")

            mod.stamp_web_bundle(web_dir, 82)
            stamped_html = (web_dir / "index.html").read_text(encoding="utf-8")
            self.assertIn(
                '<meta name="viewport" content="width=device-width, initial-scale=1.0, viewport-fit=cover">',
                stamped_html,
            )
            self.assertEqual(len(mod._VIEWPORT_META_RE.findall(mod._strip_html_comments(stamped_html))), 1)
            mod.verify_stamped_web_bundle(web_dir, 82)

    def test_shell_chrome_injection_upgrade_idempotency_and_verify_guards(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            legacy_index = """<!DOCTYPE html>
<html>
<head>
  <base href="/">
  <meta name="viewport" content="width=device-width, initial-scale=1.0">
  <meta name="apple-mobile-web-app-status-bar-style" content="black">
</head>
<body>
  <script src="flutter_bootstrap.js" async></script>
</body>
</html>
"""
            web_dir = self._create_web_dir(td, b"shell-chrome")
            (web_dir / "index.html").write_text(legacy_index, encoding="utf-8")

            mod.stamp_web_bundle(web_dir, 90)
            stamped = (web_dir / "index.html").read_text(encoding="utf-8")
            self.assertTrue(mod.has_web_shell_chrome(stamped))
            self.assertIn('content="black-translucent"', stamped)
            self.assertNotIn('content="black"', stamped)
            self.assertIn('<meta name="color-scheme" content="dark light">', stamped)
            self.assertIn('<style id="oc-shell-theme">', stamped)
            self.assertIn('<script id="oc-theme-init">', stamped)
            self.assertIn("#000000", stamped)
            self.assertIn("#F2F2F7", stamped)
            self.assertIn("min-height: 100dvh", stamped)
            self.assertIn("overflow: hidden;", stamped)
            # Pre-boot script must stay origin-local (oc-app-theme) and never read/write cookies
            script_match = mod._SHELL_SCRIPT_RE.search(stamped)
            self.assertIsNotNone(script_match)
            assert script_match is not None
            self.assertIn("oc-app-theme", script_match.group(0))
            self.assertNotIn("document.cookie", script_match.group(0))
            self.assertNotIn('"oc-theme"', script_match.group(0))
            self.assertNotIn("replaceState", script_match.group(0))
            gate_match = mod._AUTH_GATE_SCRIPT_RE.search(stamped)
            self.assertIsNotNone(gate_match)
            assert gate_match is not None
            self.assertIn("https://app.opencelst.cv/login", gate_match.group(0))
            self.assertNotIn("login.opencelst.cv", gate_match.group(0))
            self.assertIn('p==="/login"||p==="/signup"', gate_match.group(0))
            self.assertIn("oc-in-app-browser-return-app", gate_match.group(0))
            self.assertIn("window.self!==window.top", gate_match.group(0))
            mod.verify_stamped_web_bundle(web_dir, 90)

            # Re-stamp must be 100% idempotent (counts remain exactly 1)
            mod.stamp_web_bundle(web_dir, 91)
            restamped = (web_dir / "index.html").read_text(encoding="utf-8")
            uncommented = mod._strip_html_comments(restamped)
            self.assertEqual(restamped.count('id="oc-shell-theme"'), 1)
            self.assertEqual(restamped.count('id="oc-theme-init"'), 1)
            self.assertEqual(len(mod._COLOR_SCHEME_META_RE.findall(uncommented)), 1)
            self.assertEqual(uncommented.count('name="apple-mobile-web-app-status-bar-style"'), 1)
            self.assertEqual(len(mod._VIEWPORT_META_RE.findall(uncommented)), 1)
            mod.verify_stamped_web_bundle(web_dir, 91)

            # Verify fails when oc-shell-theme is missing
            no_style = mod._SHELL_STYLE_RE.sub("", restamped)
            (web_dir / "index.html").write_text(no_style, encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "shell chrome"):
                mod.verify_stamped_web_bundle(web_dir, 91)

            # Verify fails when black-translucent is downgraded to black
            bad_apple = restamped.replace("black-translucent", "black")
            (web_dir / "index.html").write_text(bad_apple, encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "shell chrome"):
                mod.verify_stamped_web_bundle(web_dir, 91)

            # Verify fails when color-scheme meta is missing
            no_cs = restamped.replace('<meta name="color-scheme" content="dark light">', "")
            (web_dir / "index.html").write_text(no_cs, encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "shell chrome"):
                mod.verify_stamped_web_bundle(web_dir, 91)

    def test_font_fallback_base_url_and_preload_injection(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            web_dir = self._create_web_dir(td, b"font-preload-test")
            (web_dir / "flutter_bootstrap.js").write_text(
                SAMPLE_BOOTSTRAP
                + '_flutter.loader.load({\n  serviceWorkerSettings: { serviceWorkerVersion: "1" }\n});\n',
                encoding="utf-8",
            )
            font_dir = web_dir / "assets" / "assets" / "fonts"
            font_dir.mkdir(parents=True, exist_ok=True)
            (font_dir / "NotoSansSC-Core-Regular.otf").write_bytes(b"OTTO")
            (font_dir / "NotoSansSC-Core-Bold.otf").write_bytes(b"OTTO")
            (font_dir / "NotoSansSymbols-Core.ttf").write_bytes(b"\x00\x01\x00\x00")

            mod.stamp_web_bundle(web_dir, 99)
            mod.verify_stamped_web_bundle(web_dir, 99)

            bootstrap = (web_dir / "flutter_bootstrap.js").read_text(encoding="utf-8")
            index_html = (web_dir / "index.html").read_text(encoding="utf-8")
            self.assertIn('fontFallbackBaseUrl: "/fonts/fallback/"', bootstrap)
            self.assertIn('href="assets/assets/fonts/NotoSansSC-Core-Regular.otf"', index_html)
            self.assertIn('href="assets/assets/fonts/NotoSansSC-Core-Bold.otf"', index_html)
            self.assertIn('href="assets/assets/fonts/NotoSansSymbols-Core.ttf"', index_html)

            # Re-stamping stays idempotent
            mod.stamp_web_bundle(web_dir, 100)
            bootstrap2 = (web_dir / "flutter_bootstrap.js").read_text(encoding="utf-8")
            index_html2 = (web_dir / "index.html").read_text(encoding="utf-8")
            self.assertEqual(bootstrap2.count("fontFallbackBaseUrl"), 1)
            self.assertEqual(index_html2.count("data-oc-font-preload"), 3)
            mod.verify_stamped_web_bundle(web_dir, 100)

    def test_strips_source_maps_and_verifies_none_remain(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            js_with_map = (
                b"console.log('clean');\n"
                b"//# sourceMappingURL=main.dart.js.map\n"
            )
            web_dir = self._create_web_dir(td, js_with_map)
            (web_dir / "main.dart.js.map").write_text('{"version":3}', encoding="utf-8")
            (web_dir / "styles.css.map").write_text('{"version":3}', encoding="utf-8")
            (web_dir / "app.symbols").write_text("sym", encoding="utf-8")
            (web_dir / "flutter.js").write_text(
                "var x=1;\n/*# sourceMappingURL=flutter.js.map */\n",
                encoding="utf-8",
            )

            expected_clean = hashlib.sha256(b"console.log('clean');\n").hexdigest()[:8]
            token = mod.stamp_web_bundle(web_dir, 120)
            self.assertEqual(token, f"b120-{expected_clean}")
            self.assertFalse((web_dir / "main.dart.js.map").exists())
            self.assertFalse((web_dir / "styles.css.map").exists())
            self.assertFalse((web_dir / "app.symbols").exists())
            self.assertNotIn("sourceMappingURL=", (web_dir / "main.dart.js").read_text(encoding="utf-8"))
            self.assertNotIn("sourceMappingURL=", (web_dir / "flutter.js").read_text(encoding="utf-8"))
            mod.verify_stamped_web_bundle(web_dir, 120)

            # Reintroducing a .map file must fail verify
            (web_dir / "main.dart.js.map").write_text("{}", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "debug/map artifacts"):
                mod.verify_stamped_web_bundle(web_dir, 120)


if __name__ == "__main__":
    unittest.main()
