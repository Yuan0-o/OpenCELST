#!/usr/bin/env python3
"""Contract tests for the Chrome-style in-app browser & cross-platform downloader."""
from __future__ import annotations

import re
import shutil
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _extract_class_fields(text: str, class_name: str) -> list[str]:
    m = re.search(rf"class\s+{re.escape(class_name)}\s*\{{([\s\S]*?)\n\s*const\s+{re.escape(class_name)}", text)
    if not m:
        raise AssertionError(f"Could not find class {class_name}")
    body = m.group(1)
    fields = []
    for line in body.splitlines():
        fm = re.search(r"\bfinal\s+.+?\s+([A-Za-z_][A-Za-z0-9_]*)\s*;", line)
        if fm:
            fields.append(fm.group(1))
    return fields


def _extract_named_params(text: str, fn_name: str) -> list[str]:
    m = re.search(rf"\b{re.escape(fn_name)}\s*\(\{{([\s\S]*?)\}}\)", text)
    if not m:
        raise AssertionError(f"Could not find named-parameter function {fn_name}")
    block = m.group(1)
    params = []
    # Match top-level parameter declarations (ignoring nested Function(...) arg lists).
    depth = 0
    cur = []
    for ch in block:
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
        elif ch == "," and depth == 0:
            item = "".join(cur).strip()
            if item:
                pm = re.search(r"([A-Za-z_][A-Za-z0-9_]*)\s*$", item)
                if pm:
                    params.append(pm.group(1))
            cur = []
            continue
        cur.append(ch)
    tail = "".join(cur).strip()
    if tail:
        pm = re.search(r"([A-Za-z_][A-Za-z0-9_]*)\s*$", tail)
        if pm:
            params.append(pm.group(1))
    return params


class InAppBrowserContractTest(unittest.TestCase):
    def test_webview_conditional_exports_have_identical_api(self) -> None:
        files = {
            name: (ROOT / f"lib/ui/widgets/in_app_web_view_{name}.dart").read_text(encoding="utf-8")
            for name in ("stub", "web", "io")
        }
        ref_fields = _extract_class_fields(files["stub"], "InAppWebControllerHandle")
        ref_params = _extract_named_params(files["stub"], "buildInAppWebView")
        self.assertIn("loadUrl", ref_fields)
        self.assertIn("setDesktopMode", ref_fields)
        self.assertIn("onDownloadRequested", ref_params)
        self.assertIn("onHistoryChanged", ref_params)
        self.assertIn("backgroundColor", ref_params)
        self.assertIn("brightness", ref_params)
        for name, txt in files.items():
            self.assertIn("bool get isNativeWebViewSupported", txt, msg=name)
            self.assertEqual(
                _extract_class_fields(txt, "InAppWebControllerHandle"),
                ref_fields,
                msg=f"InAppWebControllerHandle mismatch in {name}",
            )
            self.assertEqual(
                _extract_named_params(txt, "buildInAppWebView"),
                ref_params,
                msg=f"buildInAppWebView params mismatch in {name}",
            )

    def test_downloader_conditional_exports_have_identical_api(self) -> None:
        files = {
            name: (ROOT / f"lib/core/browser/in_app_browser_downloader_{name}.dart").read_text(encoding="utf-8")
            for name in ("stub", "web", "io")
        }
        ref_result_fields = _extract_class_fields(files["stub"], "BrowserDownloadExecutionResult")
        ref_exec_params = _extract_named_params(files["stub"], "executeBrowserDownload")
        ref_stream_params = _extract_named_params(files["stub"], "saveStreamedBrowserDownload")
        for name, txt in files.items():
            self.assertIn("class BrowserDownloadCancellationToken", txt, msg=name)
            self.assertIn("Future<bool> revealDownloadedFile(String savedPath)", txt, msg=name)
            self.assertEqual(
                _extract_class_fields(txt, "BrowserDownloadExecutionResult"),
                ref_result_fields,
                msg=f"BrowserDownloadExecutionResult mismatch in {name}",
            )
            self.assertEqual(
                _extract_named_params(txt, "executeBrowserDownload"),
                ref_exec_params,
                msg=f"executeBrowserDownload params mismatch in {name}",
            )
            self.assertEqual(
                _extract_named_params(txt, "saveStreamedBrowserDownload"),
                ref_stream_params,
                msg=f"saveStreamedBrowserDownload params mismatch in {name}",
            )

    def test_browser_screen_is_web_safe_and_uses_design_tokens(self) -> None:
        screen = (ROOT / "lib/ui/screens/in_app_browser_screen.dart").read_text(encoding="utf-8")
        self.assertIsNone(
            re.search(r"^\s*import\s+['\"]dart:io['\"]", screen, flags=re.MULTILINE),
            "in_app_browser_screen.dart must not import dart:io (breaks Flutter Web)",
        )
        self.assertNotIn("Color(0x", screen, "Use CelstColors/IosColors tokens instead of hardcoded hex")

    def test_no_print_calls_in_browser_dart_files(self) -> None:
        targets = [
            "lib/core/browser/in_app_browser_download.dart",
            "lib/core/browser/in_app_browser_downloader.dart",
            "lib/core/browser/in_app_browser_downloader_stub.dart",
            "lib/core/browser/in_app_browser_downloader_web.dart",
            "lib/core/browser/in_app_browser_downloader_io.dart",
            "lib/core/browser/in_app_browser_theme.dart",
            "lib/ui/widgets/in_app_web_view_stub.dart",
            "lib/ui/widgets/in_app_web_view_web.dart",
            "lib/ui/widgets/in_app_web_view_io.dart",
            "lib/ui/screens/in_app_browser_screen.dart",
            "lib/core/update/external_url_opener_io.dart",
        ]
        for rel in targets:
            txt = (ROOT / rel).read_text(encoding="utf-8")
            self.assertIsNone(re.search(r"(?<![A-Za-z0-9_])print\s*\(", txt), msg=f"Found print() in {rel}")

    def test_browser_screen_never_calls_maybe_pop(self) -> None:
        screen = (ROOT / "lib/ui/screens/in_app_browser_screen.dart").read_text(encoding="utf-8")
        self.assertNotIn(
            ".maybePop(",
            screen,
            "in_app_browser_screen.dart is wrapped in BackNavigationGuard (PopScope canPop: false); "
            "calling maybePop() causes an infinite loop and freezes toolbars. Use _exitBrowser() instead.",
        )

    def test_webview_io_cleans_bing_serp_ads(self) -> None:
        dl_dart = (ROOT / "lib/core/browser/in_app_browser_download.dart").read_text(encoding="utf-8")
        self.assertIn("https://www.bing.com/search?q=", dl_dart)
        self.assertNotIn("https://cn.bing.com/search?q=", dl_dart)

        wv_io = (ROOT / "lib/ui/widgets/in_app_web_view_io.dart").read_text(encoding="utf-8")
        self.assertIn("_bingSerpCleanJs", wv_io)
        self.assertIn("oc-bing-clean-style", wv_io)
        self.assertIn("li.b_ad", wv_io)
        self.assertIn("MutationObserver", wv_io)
        self.assertIn("#b_content", wv_io)
        self.assertIn("visibility: visible !important", wv_io)
        self.assertIn("isBingRedirectBounce", wv_io)
        self.assertIn("buildBingNoResultsRecoveryUrl", wv_io)
        self.assertIn("isBingSearchRecoveryTransition", wv_io)
        self.assertIn("_bingNoResultsRecoveredQueries", wv_io)
        self.assertIn("_EDGE_S", wv_io)
        self.assertGreaterEqual(
            wv_io.count("_applyBingSerpClean()"),
            3,
            msg="Expected _applyBingSerpClean() definition plus calls in onPageStarted and onPageFinished",
        )
        m_started = re.search(r"onPageStarted:[\s\S]*?onUrlChange:", wv_io)
        self.assertIsNotNone(m_started)
        self.assertIn("_applyBingSerpClean()", m_started.group(0))
        m_finished = re.search(r"onPageFinished:[\s\S]*?onWebResourceError:", wv_io)
        self.assertIsNotNone(m_finished)
        self.assertIn("_applyBingSerpClean()", m_finished.group(0))

        m_js = re.search(r"const\s+String\s+_bingSerpCleanJs\s*=\s*r'''([\s\S]*?)''';", wv_io)
        self.assertIsNotNone(m_js, "Could not extract _bingSerpCleanJs from in_app_web_view_io.dart")
        bing_js = m_js.group(1)
        self.assertIn("progContPlaceHolder", bing_js)
        self.assertIn("snrjson", bing_js)
        self.assertIn("oc-bing-fallback-pag", bing_js)
        self.assertIn("li.b_no", bing_js)
        self.assertIn("bing-no-results-recover", bing_js)
        self.assertIn("oc_recover", bing_js)
        self.assertIn("oc-bing-empty-switchers", bing_js)
        self.assertNotIn("eval(", bing_js)
        self.assertNotIn("new Function", bing_js)

        dl_dart_all = (ROOT / "lib/core/browser/in_app_browser_download.dart").read_text(encoding="utf-8")
        self.assertIn("BrowserSearchEngine", dl_dart_all)
        store_dart = (ROOT / "lib/core/browser/in_app_browser_store.dart").read_text(encoding="utf-8")
        self.assertIn("setSearchEngine", store_dart)
        theme_dart_all = (ROOT / "lib/core/browser/in_app_browser_theme.dart").read_text(encoding="utf-8")
        self.assertIn(".b_serphb", theme_dart_all)
        self.assertIn("#b_icon_spyglass", theme_dart_all)
        self.assertNotIn("filter: invert", theme_dart_all)

        m_vp = re.search(r"const\s+String\s+_inAppViewportGuardJs\s*=\s*r'''([\s\S]*?)''';", wv_io)
        self.assertIsNotNone(m_vp, "Could not extract _inAppViewportGuardJs from in_app_web_view_io.dart")
        vp_js = m_vp.group(1)
        self.assertIn("viewport-fit", vp_js)
        self.assertIn("data-oc-in-app-browser", vp_js)
        self.assertIn("_applyViewportGuard()", m_started.group(0))
        self.assertIn("_applyViewportGuard()", m_finished.group(0))

        node = shutil.which("node")
        if node:
            for label, js in (("_bingSerpCleanJs", bing_js), ("_inAppViewportGuardJs", vp_js)):
                proc = subprocess.run(
                    [node, "--check"],
                    input=js,
                    text=True,
                    capture_output=True,
                    check=False,
                )
                self.assertEqual(proc.returncode, 0, msg=f"{label} syntax check failed: {proc.stderr}")

            # Behavioral verification of Bing no-results auto-recovery guard.
            harness = r"""
const assert = require('assert');
const vm = require('vm');
const scriptSrc = process.argv[1];

function runScenario({ href, readyState, algoCount, hasNoRes, hasEstSwitch, withBridge = true, domNoEl = false }) {
  const posted = [];
  const replaced = [];
  const store = new Map();
  const parsed = new URL(href);
  const appendedToNo = [];
  const makeEl = (tag) => {
    const children = [];
    const attrs = {};
    return {
      tagName: String(tag || 'div').toUpperCase(),
      className: '',
      id: '',
      textContent: '',
      style: {},
      children,
      setAttribute(k, v) { attrs[k] = String(v); },
      getAttribute(k) { return attrs[k] || null; },
      appendChild(child) { children.push(child); },
      querySelector(sel) {
        if (sel === '.oc-bing-empty-switchers') {
          return children.find((c) => c.className === 'oc-bing-empty-switchers') || null;
        }
        return null;
      },
    };
  };
  const noEl = domNoEl
    ? {
        appendChild(child) { appendedToNo.push(child); },
        querySelector(sel) {
          if (sel === '.oc-bing-empty-switchers') {
            return appendedToNo.find((c) => c.className === 'oc-bing-empty-switchers') || null;
          }
          return null;
        },
      }
    : {};
  const resultsEl = {
    style: {},
    querySelectorAll(sel) {
      if (sel === 'li.b_algo') return new Array(algoCount).fill({});
      return [];
    },
    querySelector(sel) {
      if (sel === 'li.b_no') return hasNoRes ? noEl : null;
      return null;
    },
  };
  const elements = {
    b_results: resultsEl,
    est_switch: hasEstSwitch ? { textContent: '切换到国际版' } : null,
    'oc-bing-clean-style': {},
  };
  const doc = {
    readyState,
    head: { appendChild() {} },
    documentElement: {
      getAttribute() { return null; },
      appendChild() {},
    },
    body: null,
    getElementById(id) { return elements[id] || null; },
    querySelectorAll() { return []; },
    createElement: makeEl,
  };
  const location = {
    href,
    hostname: parsed.hostname,
    pathname: parsed.pathname,
    replace(u) { replaced.push(u); },
  };
  const ctx = {
    URL,
    location,
    document: doc,
    window: null,
    sessionStorage: {
      getItem(k) { return store.has(k) ? store.get(k) : null; },
      setItem(k, v) { store.set(k, String(v)); },
    },
    encodeURIComponent,
    setTimeout() { return 1; },
    setInterval() { return 1; },
    requestAnimationFrame() {},
    addEventListener() {},
  };
  ctx.window = ctx;
  if (withBridge) {
    ctx.OpenCelstInAppBrowser = {
      postMessage(msg) { posted.push(JSON.parse(msg)); },
    };
  }
  vm.runInNewContext(scriptSrc, ctx);
  // Re-run once more to confirm duplicate-fire guard.
  vm.runInNewContext(scriptSrc, ctx);
  return { posted, replaced, appendedToNo };
}

// 1. Triggers exactly once on www.bing.com no-results page with #est_switch.
const s1 = runScenario({
  href: 'https://www.bing.com/search?q=%E8%B0%B7%E6%AD%8C&mkt=zh-CN',
  readyState: 'complete',
  algoCount: 0,
  hasNoRes: true,
  hasEstSwitch: true,
});
assert.strictEqual(s1.posted.length, 1);
assert.strictEqual(s1.posted[0].type, 'bing-no-results-recover');
assert.strictEqual(s1.posted[0].hasCnSwitch, true);

// 2. Does NOT trigger when li.b_algo results exist.
const s2 = runScenario({
  href: 'https://www.bing.com/search?q=%E8%B0%B7%E6%AD%8C',
  readyState: 'complete',
  algoCount: 5,
  hasNoRes: true,
  hasEstSwitch: true,
});
assert.strictEqual(s2.posted.length, 0);

// 3. Does NOT trigger when oc_recover=1 is already present (loop guard).
const s3 = runScenario({
  href: 'https://www.bing.com/search?q=%E8%B0%B7%E6%AD%8C&setmkt=en-US&setlang=zh-Hans&oc_recover=1',
  readyState: 'complete',
  algoCount: 0,
  hasNoRes: true,
  hasEstSwitch: true,
});
assert.strictEqual(s3.posted.length, 0);

// 4. Does NOT trigger while DOM is still loading.
const s4 = runScenario({
  href: 'https://www.bing.com/search?q=%E8%B0%B7%E6%AD%8C',
  readyState: 'loading',
  algoCount: 0,
  hasNoRes: true,
  hasEstSwitch: true,
});
assert.strictEqual(s4.posted.length, 0);

// 5. Fallback location.replace works when bridge is unavailable.
const s5 = runScenario({
  href: 'https://www.bing.com/search?q=%E8%B0%B7%E6%AD%8C&mkt=zh-CN',
  readyState: 'complete',
  algoCount: 0,
  hasNoRes: true,
  hasEstSwitch: true,
  withBridge: false,
});
assert.strictEqual(s5.replaced.length, 1);
assert.strictEqual(
  s5.replaced[0],
  'https://www.bing.com/search?q=%E8%B0%B7%E6%AD%8C&setmkt=en-US&setlang=zh-Hans&oc_recover=1',
);

// 6. Injects 3 fallback engine switcher links once when oc_recover=1 still renders li.b_no.
const s6 = runScenario({
  href: 'https://www.bing.com/search?q=%E8%B0%B7%E6%AD%8C&setmkt=en-US&setlang=zh-Hans&oc_recover=1',
  readyState: 'complete',
  algoCount: 0,
  hasNoRes: true,
  hasEstSwitch: false,
  domNoEl: true,
});
assert.strictEqual(s6.posted.length, 0);
assert.strictEqual(s6.appendedToNo.length, 1);
assert.strictEqual(s6.appendedToNo[0].className, 'oc-bing-empty-switchers');
assert.strictEqual(s6.appendedToNo[0].children.length, 3);
"""
            proc = subprocess.run(
                [node, "-e", harness, bing_js],
                text=True,
                capture_output=True,
                check=False,
            )
            self.assertEqual(
                proc.returncode,
                0,
                msg=f"_bingSerpCleanJs no-results recovery behavior test failed: {proc.stderr or proc.stdout}",
            )

    def test_landing_download_page_bridges_downloads_to_host(self) -> None:
        html = (ROOT / "landing/download.html").read_text(encoding="utf-8")
        self.assertIn("OpenCelstInAppBrowser", html)
        self.assertIn("oc-in-app-browser-download", html)
        self.assertIn("data-retry-dl", html)

    def test_web_disables_in_app_browser(self) -> None:
        web_view = (ROOT / "lib/ui/widgets/in_app_web_view_web.dart").read_text(encoding="utf-8")
        self.assertIn("bool get isNativeWebViewSupported => false;", web_view)
        self.assertNotIn("HTMLIFrameElement", web_view)
        self.assertNotIn("platformViewRegistry", web_view)

        settings = (ROOT / "lib/ui/screens/settings_pages.dart").read_text(encoding="utf-8")
        self.assertRegex(
            settings,
            r"if\s*\(!isWeb\)\s*\.\.\.\[[\s\S]*?title:\s*'内置浏览器'",
            msg="settings_pages.dart must gate the 内置浏览器 section behind if (!isWeb)",
        )

        screen = (ROOT / "lib/ui/screens/in_app_browser_screen.dart").read_text(encoding="utf-8")
        opener_match = re.search(
            r"Future<void>\s+openInAppBrowser\s*\([\s\S]*?\)\s*async\s*\{[\s\S]*?\n\}",
            screen,
        )
        self.assertIsNotNone(opener_match, "Could not locate openInAppBrowser()")
        opener_body = opener_match.group(0)
        self.assertIn("isWeb", opener_body)
        self.assertIn("openExternalUrl", opener_body)

    def test_browser_theme_follows_app_theme(self) -> None:
        screen = (ROOT / "lib/ui/screens/in_app_browser_screen.dart").read_text(encoding="utf-8")
        self.assertIn("brightness:", screen)

        wv_io = (ROOT / "lib/ui/widgets/in_app_web_view_io.dart").read_text(encoding="utf-8")
        self.assertIn("in_app_browser_theme.dart", wv_io)
        self.assertIn("buildBrowserThemeSyncJs", wv_io)
        for hook in ("onPageStarted", "onPageFinished", "didChangeDependencies", "didUpdateWidget"):
            self.assertIn(hook, wv_io, msg=f"Missing theme sync hook {hook} in in_app_web_view_io.dart")
        self.assertGreaterEqual(
            wv_io.count("_applyWebViewTheme()"),
            5,
            msg="Expected _applyWebViewTheme() definition plus calls in all 4 hooks",
        )

        landing_pages = [
            "landing/index.html",
            "landing/download.html",
            "landing/changelog/index.html",
            "landing/issue/index.html",
            "landing/login/index.html",
            "landing/signup/index.html",
            "landing/license/index.html",
            "landing/exercise/index.html",
        ]
        for rel in landing_pages:
            html = (ROOT / rel).read_text(encoding="utf-8")
            self.assertIn("__ocApplyHostTheme", html, msg=f"Missing __ocApplyHostTheme in {rel}")
            self.assertIn("__ocHostTheme", html, msg=f"Missing __ocHostTheme in {rel}")
            self.assertIn("oc-in-app-browser-theme", html, msg=f"Missing oc-in-app-browser-theme in {rel}")
            self.assertIn("ocInAppBrowser", html, msg=f"Missing ocInAppBrowser in {rel}")
            self.assertIn('html[data-oc-in-app-browser="1"] .nav', html, msg=f"Missing in-app nav reset in {rel}")

        theme_dart = (ROOT / "lib/core/browser/in_app_browser_theme.dart").read_text(encoding="utf-8")
        self.assertNotIn(
            "filter: invert",
            theme_dart,
            "Root CSS filter: invert triggers Android WebView blanking on tall SERP pages",
        )
        self.assertIn(".b_scopebar ul::after", theme_dart)
        self.assertIn("#progLoadGif", theme_dart)
        self.assertIn("__ocRefreshDarkSurfaces", theme_dart)
        m = re.search(r"const\s+String\s+_browserThemeSyncBody\s*=\s*r'''([\s\S]*?)''';", theme_dart)
        self.assertIsNotNone(m, "Could not extract _browserThemeSyncBody from in_app_browser_theme.dart")
        body = m.group(1)
        node = shutil.which("node")
        if node:
            for val in ("true", "false"):
                js = f"(function(){{var isDark={val};{body}}})();"
                proc = subprocess.run(
                    [node, "--check"],
                    input=js,
                    text=True,
                    capture_output=True,
                    check=False,
                )
                self.assertEqual(proc.returncode, 0, msg=f"JS syntax check failed for isDark={val}: {proc.stderr}")

    def test_downloader_io_exports_via_android_mediastore_and_verifies_size(self) -> None:
        dl_io = (ROOT / "lib/core/browser/in_app_browser_downloader_io.dart").read_text(encoding="utf-8")
        self.assertIn("'saveFileToDownloads'", dl_io)
        self.assertIn("'deleteDownloadedFile'", dl_io)
        self.assertIn("receivedBytes < totalBytes", dl_io)

        fn_match = re.search(
            r"Future<Directory\?>\s+_resolveDownloadsDirectory\s*\([\s\S]*?\n\}",
            dl_io,
        )
        self.assertIsNotNone(fn_match, "Could not locate _resolveDownloadsDirectory")
        self.assertNotIn(
            "Directory.systemTemp",
            fn_match.group(0),
            "_resolveDownloadsDirectory must never silently fall back to Directory.systemTemp",
        )


if __name__ == "__main__":
    unittest.main()
