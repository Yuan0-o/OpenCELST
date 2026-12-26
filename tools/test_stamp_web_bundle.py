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


if __name__ == "__main__":
    unittest.main()
