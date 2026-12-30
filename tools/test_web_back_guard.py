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
            "bool isWebDocumentHidden()",
            "bool isWebDocumentHiddenOrUnfocused()",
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
            "freeze",
            "resume",
            "pointerdown",
            "touchstart",
        ):
            self.assertIn(f"'{event_name}'", code)
            self.assertIn(f"addEventListener(", code)
            self.assertIn(f"removeEventListener(", code)
        self.assertIn("IFRAME", code)

    def test_exam_flow_wires_auto_pause_and_resume_prompt(self) -> None:
        for rel in (
            "lib/ui/screens/exam_flow_screen.dart",
            "lib/ui/screens/sound_check_screen.dart",
        ):
            code = _strip_dart_comments((ROOT / rel).read_text(encoding="utf-8"))
            for symbol in (
                "AppLifecycleListener(",
                "installWebFocusGuard(",
                "showExamResumeAfterPauseDialog(",
                "unlockAudioOnUserGesture();",
                "isWebDocumentHidden",
            ):
                self.assertIn(symbol, code, msg=rel)

    def test_video_players_wire_pause_listenable(self) -> None:
        exam_code = _strip_dart_comments(
            (ROOT / "lib" / "ui" / "screens" / "exam_flow_screen.dart").read_text(
                encoding="utf-8"
            )
        )
        self.assertGreaterEqual(exam_code.count("pauseListenable: _pausedNotifier"), 2)
        for rel in (
            "lib/ui/widgets/part_a_video_player.dart",
            "lib/ui/widgets/youtube_embed_view_web.dart",
            "lib/ui/widgets/youtube_embed_view_stub.dart",
        ):
            code = _strip_dart_comments((ROOT / rel).read_text(encoding="utf-8"))
            self.assertIn("final ValueListenable<bool>? pauseListenable;", code, msg=rel)

    def test_main_blocks_auto_update_during_soundcheck_and_exam(self) -> None:
        code = _strip_dart_comments(
            (ROOT / "lib" / "main.dart").read_text(encoding="utf-8")
        )
        self.assertIn("_isInActiveExam", code)
        self.assertIn("_route == _AppRoute.soundCheck || _route == _AppRoute.exam", code)
        self.assertEqual(
            code.count("canAutoInstallNow: () => mounted && !_isInActiveExam,"),
            2,
        )


class TestWebPopTransitionContract(unittest.TestCase):
    def test_main_wraps_material_app_in_web_pop_route_observer(self) -> None:
        code = _strip_dart_comments(
            (ROOT / "lib" / "main.dart").read_text(encoding="utf-8")
        )
        observer_idx = code.find("return CelstWebPopRouteObserver(")
        material_app_idx = code.find("MaterialApp(", observer_idx)
        self.assertNotEqual(observer_idx, -1)
        self.assertGreater(material_app_idx, observer_idx)

    def test_celst_theme_defines_web_pop_coordinator_and_page_route(self) -> None:
        code = _strip_dart_comments(
            (ROOT / "lib" / "ui" / "theme" / "celst_theme.dart").read_text(
                encoding="utf-8"
            )
        )
        for symbol in (
            "class CelstPageTransitionCoordinator",
            "class CelstWebPopRouteObserver extends StatefulWidget",
            "class CelstPageRoute<T> extends MaterialPageRoute<T>",
            "WidgetsBinding.instance.scheduleFrame();",
            "controller!.reverseDuration = Duration.zero;",
            "controller!.reset();",
            "return SynchronousFuture<bool>(false);",
            "_suppressPrimaryReverse",
            "_suppressSecondaryReverse",
        ):
            self.assertIn(symbol, code)

    def test_pro_membership_page_guards_push_and_exit(self) -> None:
        code = _strip_dart_comments(
            (ROOT / "lib" / "ui" / "screens" / "pro_membership_page.dart").read_text(
                encoding="utf-8"
            )
        )
        for symbol in (
            "CelstPageRoute<void>(",
            "_activeProNavigators",
            "bool _exiting = false;",
            "route != null && !route.isCurrent",
        ):
            self.assertIn(symbol, code)

    def test_account_tab_uses_open_pro_membership_page_and_celst_page_route(self) -> None:
        code = _strip_dart_comments(
            (ROOT / "lib" / "ui" / "screens" / "account_tab_view.dart").read_text(
                encoding="utf-8"
            )
        )
        self.assertIn("openProMembershipPage(", code)
        self.assertNotIn("MaterialPageRoute<void>", code)
        self.assertGreaterEqual(code.count("CelstPageRoute<void>("), 5)


if __name__ == "__main__":
    unittest.main()
