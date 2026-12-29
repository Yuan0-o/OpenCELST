#!/usr/bin/env python3
"""Static regression guards for cross-platform exam back navigation."""
from __future__ import annotations

import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _strip_dart_comments(src: str) -> str:
    src = re.sub(r"/\*.*?\*/", "", src, flags=re.S)
    src = re.sub(r"//.*", "", src)
    return src


class TestWebBackGuardContract(unittest.TestCase):
    def test_web_back_guard_does_not_collide_with_flutter_history(self) -> None:
        path = ROOT / "lib" / "core" / "navigation" / "web_back_guard_web.dart"
        raw = path.read_text(encoding="utf-8")
        code = _strip_dart_comments(raw)
        self.assertNotIn("pushState", code)
        self.assertNotIn("popstate", code)
        self.assertNotIn("opencelst_back_guard", code)
        self.assertIn("beforeunload", code)
        self.assertIn("BeforeUnloadEvent", code)

    def test_web_back_guard_api_matches_stub(self) -> None:
        stub = (ROOT / "lib" / "core" / "navigation" / "web_back_guard_stub.dart").read_text(
            encoding="utf-8"
        )
        web = (ROOT / "lib" / "core" / "navigation" / "web_back_guard_web.dart").read_text(
            encoding="utf-8"
        )
        for signature in (
            "typedef BackRequestedCallback = void Function();",
            "abstract class WebBackGuardHandle",
            "WebBackGuardHandle installWebBackGuard(",
            "bool confirmBeforeUnload = false",
        ):
            self.assertIn(signature, stub)
            self.assertIn(signature, web)

    def test_exam_and_soundcheck_use_back_guard_and_confirm_dialog(self) -> None:
        for rel in (
            "lib/ui/screens/exam_flow_screen.dart",
            "lib/ui/screens/sound_check_screen.dart",
        ):
            code = _strip_dart_comments((ROOT / rel).read_text(encoding="utf-8"))
            self.assertIn("BackNavigationGuard(", code, msg=rel)
            self.assertIn("showExamExitConfirmDialog(", code, msg=rel)
            self.assertIn("enableWebBeforeUnload: true", code, msg=rel)
            self.assertIn("onConfirmAppExit:", code, msg=rel)

    def test_back_navigation_guard_handles_mouse_back_button(self) -> None:
        code = _strip_dart_comments(
            (ROOT / "lib" / "ui" / "widgets" / "back_navigation_guard.dart").read_text(
                encoding="utf-8"
            )
        )
        self.assertIn("kBackMouseButton", code)
        self.assertIn("PointerDeviceKind.mouse", code)
        self.assertIn("PopScope<Object?>", code)


class TestWebFocusGuardContract(unittest.TestCase):
    def test_web_focus_guard_api_matches_stub(self) -> None:
        stub = (ROOT / "lib" / "core" / "navigation" / "web_focus_guard_stub.dart").read_text(
            encoding="utf-8"
        )
        web = (ROOT / "lib" / "core" / "navigation" / "web_focus_guard_web.dart").read_text(
            encoding="utf-8"
        )
        for signature in (
            "typedef FocusLostCallback = void Function();",
            "typedef FocusRegainedCallback = void Function();",
            "abstract class WebFocusGuardHandle",
            "WebFocusGuardHandle installWebFocusGuard(",
            "bool isWebFocusInsideIframe()",
        ):
            self.assertIn(signature, stub)
            self.assertIn(signature, web)

    def test_web_focus_guard_registers_and_cleans_up_events(self) -> None:
        code = _strip_dart_comments(
            (ROOT / "lib" / "core" / "navigation" / "web_focus_guard_web.dart").read_text(
                encoding="utf-8"
            )
        )
        for event_name in (
            "visibilitychange",
            "blur",
            "focus",
            "pagehide",
            "pageshow",
        ):
            self.assertIn(f"addEventListener('{event_name}'", code)
            self.assertIn(f"removeEventListener('{event_name}'", code)
        self.assertIn("IFRAME", code)

    def test_exam_flow_wires_auto_pause_and_resume_prompt(self) -> None:
        code = _strip_dart_comments(
            (ROOT / "lib" / "ui" / "screens" / "exam_flow_screen.dart").read_text(
                encoding="utf-8"
            )
        )
        for symbol in (
            "AppLifecycleListener(",
            "installWebFocusGuard(",
            "showExamResumeAfterPauseDialog(",
            "unlockAudioOnUserGesture();",
        ):
            self.assertIn(symbol, code)


if __name__ == "__main__":
    unittest.main()
