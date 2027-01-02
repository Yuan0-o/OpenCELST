import 'dart:async';
import 'dart:convert';
import 'dart:io' show Platform;

import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:webview_flutter/webview_flutter.dart';
import 'package:webview_flutter_android/webview_flutter_android.dart';

import 'windows_webview2_host.dart';

import '../../core/browser/in_app_browser_download.dart';
import '../../core/browser/in_app_browser_theme.dart';
import '../../core/navigation/online_assessment_router.dart';

class InAppWebControllerHandle {
  final Future<void> Function() reload;
  final Future<bool> Function() canGoBack;
  final Future<void> Function() goBack;
  final Future<bool> Function() canGoForward;
  final Future<void> Function() goForward;
  final Future<void> Function(String url) loadUrl;
  final Future<void> Function(bool desktopMode)? setDesktopMode;

  const InAppWebControllerHandle({
    required this.reload,
    required this.canGoBack,
    required this.canGoForward,
    required this.goBack,
    required this.goForward,
    required this.loadUrl,
    this.setDesktopMode,
  });
}

/// Native single-process in-app WebView is active on Android, iOS, macOS,
/// and Windows (Edge WebView2 with HTTP reader fallback if runtime is absent).
bool get isNativeWebViewSupported =>
    Platform.isAndroid || Platform.isIOS || Platform.isMacOS || Platform.isWindows;

final Set<WebViewController> _liveControllers = {};

Future<void> clearWebViewBrowsingData() async {
  if (!isNativeWebViewSupported) return;
  try {
    await WebViewCookieManager().clearCookies();
  } catch (_) {}
  for (final ctrl in _liveControllers.toList()) {
    try {
      await ctrl.clearCache();
    } catch (_) {}
    try {
      await ctrl.clearLocalStorage();
    } catch (_) {}
  }
}

const String _desktopChromeUserAgent =
    'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) '
    'AppleWebKit/537.36 (KHTML, like Gecko) Chrome/137.0.0.0 Safari/537.36';

const String _androidChromeUserAgent =
    'Mozilla/5.0 (Linux; Android 15; Pixel 9) '
    'AppleWebKit/537.36 (KHTML, like Gecko) Chrome/137.0.0.0 Mobile Safari/537.36';

const String _iosChromeUserAgent =
    'Mozilla/5.0 (iPhone; CPU iPhone OS 18_5 like Mac OS X) '
    'AppleWebKit/605.1.15 (KHTML, like Gecko) CriOS/137.0.7151.79 Mobile/15E148 Safari/604.1';

String _chromeUserAgent({required bool desktopMode}) {
  if (desktopMode) return _desktopChromeUserAgent;
  if (Platform.isAndroid) return _androidChromeUserAgent;
  if (Platform.isIOS) return _iosChromeUserAgent;
  return _desktopChromeUserAgent;
}

const String _chromeBridgeJs = r'''
(function() {
  if (window.__ocChromeBridgeInstalled) return;
  window.__ocChromeBridgeInstalled = true;
  function postMsg(payload) {
    try {
      if (window.OpenCelstInAppBrowser && typeof window.OpenCelstInAppBrowser.postMessage === 'function') {
        window.OpenCelstInAppBrowser.postMessage(JSON.stringify(payload));
        return true;
      }
    } catch (e) {}
    return false;
  }
  function resolveUrl(raw) {
    try { return new URL(raw, location.href).toString(); } catch (e) { return String(raw || ''); }
  }
  function handleBlobDownload(blobUrl, filename) {
    try {
      fetch(blobUrl).then(function(r) { return r.blob(); }).then(function(blob) {
        if (!blob || blob.size > 26214400) {
          postMsg({ type: 'download', url: blobUrl, filename: filename || '' });
          return;
        }
        var reader = new FileReader();
        reader.onloadend = function() {
          if (typeof reader.result === 'string') {
            postMsg({
              type: 'download-data',
              url: reader.result,
              filename: filename || '',
              mimeType: blob.type || ''
            });
          }
        };
        reader.readAsDataURL(blob);
      }).catch(function() {});
    } catch (e) {}
  }
  document.addEventListener('click', function(e) {
    try {
      if (e.defaultPrevented) return;
      var a = e.target && e.target.closest ? e.target.closest('a[href]') : null;
      if (!a) return;
      var rawHref = a.getAttribute('href') || '';
      if (!rawHref || rawHref.charAt(0) === '#' || /^javascript:/i.test(rawHref)) return;
      var abs = resolveUrl(rawHref);
      var dlAttr = a.hasAttribute('download');
      var dlName = dlAttr ? (a.getAttribute('download') || '') : '';
      if (/^blob:/i.test(abs)) {
        e.preventDefault();
        e.stopPropagation();
        handleBlobDownload(abs, dlName);
        return;
      }
      if (/^data:/i.test(abs)) {
        e.preventDefault();
        e.stopPropagation();
        postMsg({ type: 'download-data', url: abs, filename: dlName });
        return;
      }
      if (dlAttr) {
        e.preventDefault();
        e.stopPropagation();
        postMsg({ type: 'download', url: abs, filename: dlName, referer: location.href });
        return;
      }
      var target = (a.getAttribute('target') || '').toLowerCase();
      if (target === '_blank') {
        e.preventDefault();
        e.stopPropagation();
        postMsg({ type: 'open-url', url: abs, referer: location.href });
      }
    } catch (err) {}
  }, true);
  var origOpen = window.open;
  window.open = function(url, target, features) {
    try {
      if (url) {
        var abs = resolveUrl(String(url));
        if (/^blob:/i.test(abs)) {
          handleBlobDownload(abs, '');
          return null;
        }
        if (/^data:/i.test(abs)) {
          postMsg({ type: 'download-data', url: abs, filename: '' });
          return null;
        }
        if (/^https?:/i.test(abs)) {
          postMsg({ type: 'open-url', url: abs, referer: location.href });
          return null;
        }
      }
    } catch (e) {}
    return origOpen ? origOpen.apply(window, arguments) : null;
  };
})();
''';

const String _inAppViewportGuardJs = r'''
(function() {
  try {
    window.__ocInAppBrowser = true;
    var root = document.documentElement;
    if (root && typeof root.setAttribute === 'function') {
      root.setAttribute('data-oc-in-app-browser', '1');
    }
    function rewriteViewportMeta() {
      var doc = document;
      if (!doc || typeof doc.querySelector !== 'function') return;
      var vp = doc.querySelector('meta[name="viewport"]');
      if (!vp || typeof vp.getAttribute !== 'function') return;
      var content = vp.getAttribute('content') || '';
      if (/viewport-fit\s*=\s*cover/i.test(content)) {
        vp.setAttribute('content', content.replace(/viewport-fit\s*=\s*cover/ig, 'viewport-fit=auto'));
      }
    }
    rewriteViewportMeta();
    if (document.readyState === 'loading' && typeof document.addEventListener === 'function') {
      document.addEventListener('DOMContentLoaded', rewriteViewportMeta, { once: true });
    }
  } catch (e) {}
})();
''';

const String _bingSerpCleanJs = r'''
(function() {
  try {
    if (!/(^|\.)bing\.com$/i.test(location.hostname || '')) return;
    if (!document.getElementById('oc-bing-clean-style')) {
      var style = document.createElement('style');
      style.id = 'oc-bing-clean-style';
      style.textContent = [
        'html, body, a, button, input { -webkit-tap-highlight-color: transparent !important; outline: none !important; }',
        '#b_content, #b_results, #b_content main { visibility: visible !important; opacity: 1 !important; }',
        'li.b_ad, .b_ad, .b_adTop, .b_adBottom, .sb_adTA, .b_adSlug, [data-ad],',
        '#bnp_container, .bnp_cookie_banner, #b_notificationContainer_bop, #b_mkt_banner,',
        '.b_appbanner, #m_h_app_banner, .edge_promo, .b_edgePromo, .cn_related_search_upsell_container,',
        '#id_rh, #id_hbfo, .b_rewards, .b_msbPromo, .b_copilotBanner,',
        '#b_footer, .b_footerItems { display: none !important; visibility: hidden !important; height: 0 !important; overflow: hidden !important; }',
        'li.b_algo { border-radius: 14px !important; padding: 12px 14px !important; margin-bottom: 10px !important; }',
        '.oc-bing-fallback-pag { list-style: none !important; margin: 12px 0 20px !important; padding: 0 !important; text-align: center !important; border-radius: 14px !important; }',
        '.oc-bing-fallback-pag a { display: block !important; padding: 14px 18px !important; font-weight: 600 !important; text-decoration: none !important; }',
        '.oc-bing-empty-switchers { display: flex !important; flex-wrap: wrap !important; gap: 10px !important; margin-top: 16px !important; }',
        '.oc-bing-empty-chip { display: inline-flex !important; align-items: center !important; justify-content: center !important; min-height: 40px !important; padding: 0 16px !important; border-radius: 999px !important; font-size: 14px !important; font-weight: 600 !important; border: 1px solid rgba(0, 0, 0, 0.12) !important; background: #f2f2f7 !important; color: #007aff !important; text-decoration: none !important; -webkit-tap-highlight-color: transparent !important; outline: none !important; }'
      ].join('\n');
      (document.head || document.documentElement).appendChild(style);
    }
    var ensureResultsVisible = function() {
      var ids = ['b_content', 'b_results'];
      for (var i = 0; i < ids.length; i++) {
        var el = document.getElementById(ids[i]);
        if (el && el.style && el.style.visibility === 'hidden') {
          el.style.setProperty('visibility', 'visible', 'important');
        }
      }
    };
    var hideAds = function() {
      var ads = document.querySelectorAll('li.b_ad, .b_ad, .b_adTop, .b_adBottom, .sb_adTA, [data-ad], .edge_promo, .b_edgePromo, .b_appbanner, #m_h_app_banner, .cn_related_search_upsell_container');
      for (var i = 0; i < ads.length; i++) {
        if (ads[i].style && ads[i].style.display !== 'none') {
          ads[i].style.setProperty('display', 'none', 'important');
        }
      }
    };
    var darkTimer = null;
    var scheduleDarkRefresh = function() {
      var root = document.documentElement;
      if (!root || root.getAttribute('data-oc-auto-dark') !== '1') return;
      if (typeof window.__ocRefreshDarkSurfaces !== 'function') return;
      if (darkTimer !== null) return;
      darkTimer = setTimeout(function() {
        darkTimer = null;
        try {
          if (typeof window.__ocRefreshDarkSurfaces === 'function') {
            window.__ocRefreshDarkSurfaces();
          }
        } catch (e) {}
      }, 80);
    };
    var injectEmptyEngineSwitchers = function(noEl, q) {
      try {
        if (!noEl || typeof noEl.appendChild !== 'function') return;
        if (typeof noEl.querySelector === 'function' && noEl.querySelector('.oc-bing-empty-switchers')) {
          return;
        }
        var enc = encodeURIComponent(q);
        var wrap = document.createElement('div');
        wrap.className = 'oc-bing-empty-switchers';
        var engines = [
          { label: '百度', href: 'https://m.baidu.com/s?word=' + enc },
          { label: 'Google', href: 'https://www.google.com/search?q=' + enc },
          { label: 'DuckDuckGo', href: 'https://duckduckgo.com/?q=' + enc }
        ];
        for (var i = 0; i < engines.length; i++) {
          var a = document.createElement('a');
          a.className = 'oc-bing-empty-chip';
          a.setAttribute('href', engines[i].href);
          a.textContent = engines[i].label;
          wrap.appendChild(a);
        }
        noEl.appendChild(wrap);
        scheduleDarkRefresh();
      } catch (e) {}
    };
    var maybeRecoverNoResults = function() {
      try {
        if (!/^\/search\/?$/i.test(location.pathname || '')) return;
        if (document.readyState === 'loading') return;
        var curHref = String(location.href || '');
        if (!curHref) return;
        var u = new URL(curHref);
        var q = (u.searchParams.get('q') || '').trim();
        if (!q) return;
        var resultsEl = document.getElementById('b_results');
        if (!resultsEl) return;
        if (resultsEl.querySelectorAll('li.b_algo').length > 0) return;
        var noEl = resultsEl.querySelector('li.b_no');
        if (!noEl) return;
        if (u.searchParams.get('oc_recover') === '1') {
          injectEmptyEngineSwitchers(noEl, q);
          return;
        }
        if (window.__ocBingNoResRecoveredHref === curHref) return;
        var hasCnSwitch = Boolean(document.getElementById('est_switch'));
        var isCnHost = /^cn\.bing\.com$/i.test(location.hostname || '');
        var setMkt = (u.searchParams.get('setmkt') || '').toLowerCase();
        var mkt = (u.searchParams.get('mkt') || '').toLowerCase();
        if (isCnHost) {
          if (u.searchParams.get('ensearch') === '1') {
            injectEmptyEngineSwitchers(noEl, q);
            return;
          }
        } else if (setMkt === 'en-us' && !hasCnSwitch && mkt !== 'zh-cn') {
          injectEmptyEngineSwitchers(noEl, q);
          return;
        }
        var qKey = q.toLowerCase();
        try {
          if (window.sessionStorage && window.sessionStorage.getItem('__oc_bing_nores_q') === qKey) {
            injectEmptyEngineSwitchers(noEl, q);
            return;
          }
          if (window.sessionStorage) {
            window.sessionStorage.setItem('__oc_bing_nores_q', qKey);
          }
        } catch (storageErr) {}
        window.__ocBingNoResRecoveredHref = curHref;
        if (window.OpenCelstInAppBrowser && typeof window.OpenCelstInAppBrowser.postMessage === 'function') {
          window.OpenCelstInAppBrowser.postMessage(JSON.stringify({
            type: 'bing-no-results-recover',
            url: curHref,
            hasCnSwitch: hasCnSwitch
          }));
          return;
        }
        var fallbackUrl = isCnHost
          ? ('https://cn.bing.com/search?q=' + encodeURIComponent(q) + '&ensearch=1&oc_recover=1')
          : ('https://www.bing.com/search?q=' + encodeURIComponent(q) + '&setmkt=en-US&setlang=zh-Hans&oc_recover=1');
        if (window.location && typeof window.location.replace === 'function') {
          window.location.replace(fallbackUrl);
        }
      } catch (e) {}
    };
    var cleanAndReveal = function() {
      hideAds();
      ensureResultsVisible();
      maybeRecoverNoResults();
      scheduleDarkRefresh();
    };
    cleanAndReveal();
    if (typeof requestAnimationFrame === 'function') {
      requestAnimationFrame(cleanAndReveal);
    }
    if (typeof setTimeout === 'function') {
      setTimeout(cleanAndReveal, 150);
      setTimeout(cleanAndReveal, 600);
    }
    if (!window.__ocBingCleanObserver && document.body && typeof MutationObserver !== 'undefined') {
      var observer = new MutationObserver(cleanAndReveal);
      observer.observe(document.body, {
        childList: true,
        subtree: true,
        attributes: true,
        attributeFilter: ['style', 'class']
      });
      window.__ocBingCleanObserver = observer;
    }

    // Bing mobile progressive-render recovery watchdog (avoids infinite spinner stalls).
    if (/^\/search\/?$/i.test(location.pathname || '')) {
      var curHref = String(location.href || '');
      if (window.__ocBingProgWatchdogUrl !== curHref) {
        window.__ocBingProgWatchdogUrl = curHref;
        window.__ocBingProgWatchdogState = {
          timer: null,
          inFlight: false,
          done: false
        };
      }
      var state = window.__ocBingProgWatchdogState;

      var buildNextPageUrl = function(algoCount) {
        try {
          var u = new URL(location.href);
          u.searchParams.delete('progenabled');
          u.searchParams.delete('progrender');
          u.searchParams.delete('progstart');
          u.searchParams.delete('format');
          u.searchParams.delete('jsoncbid');
          u.searchParams.delete('SFX');
          u.searchParams.delete('IID');
          u.searchParams.delete('IG');
          u.searchParams.delete('sid');
          var curFirst = parseInt(u.searchParams.get('first') || '1', 10);
          if (!isFinite(curFirst) || curFirst < 1) curFirst = 1;
          u.searchParams.set('first', String(curFirst + Math.max(algoCount, 5)));
          return u.toString();
        } catch (e) {
          return '';
        }
      };

      var buildSnrJsonUrl = function(algoCount) {
        try {
          var u = new URL(location.href);
          if (window._G && window._G.IG && !u.searchParams.has('IG')) {
            u.searchParams.set('IG', String(window._G.IG));
          }
          u.searchParams.set('IID', 'SERP.1');
          u.searchParams.set('SFX', 'InfiniteScrollPage');
          u.searchParams.set('progenabled', '1');
          u.searchParams.set('progrender', '1');
          u.searchParams.set('progstart', String(algoCount > 0 ? algoCount : 5));
          u.searchParams.set('format', 'snrjson');
          u.searchParams.set('jsoncbid', '0');
          return u.toString();
        } catch (e) {
          return '';
        }
      };

      var parseProgContents = function(text) {
        var chunks = [];
        var marker = 'AjaxCB[';
        var pos = 0;
        while (pos < text.length) {
          var idx = text.indexOf(marker, pos);
          if (idx === -1) break;
          var parenStart = text.indexOf('(', idx + marker.length);
          if (parenStart === -1) break;
          var braceStart = text.indexOf('{', parenStart + 1);
          if (braceStart === -1) break;
          var depth = 0;
          var inStr = false;
          var escaped = false;
          var endIdx = -1;
          for (var i = braceStart; i < text.length; i++) {
            var ch = text.charAt(i);
            if (inStr) {
              if (escaped) {
                escaped = false;
              } else if (ch === '\\') {
                escaped = true;
              } else if (ch === '"') {
                inStr = false;
              }
            } else {
              if (ch === '"') {
                inStr = true;
              } else if (ch === '{') {
                depth++;
              } else if (ch === '}') {
                depth--;
                if (depth === 0) {
                  endIdx = i;
                  break;
                }
              }
            }
          }
          if (endIdx === -1) break;
          var rawJson = text.slice(braceStart, endIdx + 1);
          pos = endIdx + 1;
          try {
            var obj = JSON.parse(rawJson);
            if (obj && typeof obj.progcontent === 'string' && obj.progcontent.trim()) {
              chunks.push(obj.progcontent);
            }
          } catch (e) {}
        }
        return chunks;
      };

      var appendFallbackPag = function(placeholder, resultsEl, algoCount) {
        try {
          if (placeholder && placeholder.parentNode) {
            placeholder.parentNode.removeChild(placeholder);
          }
          if (!resultsEl || resultsEl.querySelector('.oc-bing-fallback-pag')) return;
          var nextUrl = buildNextPageUrl(algoCount);
          if (!nextUrl) return;
          var li = document.createElement('li');
          li.className = 'b_pag oc-bing-fallback-pag';
          var a = document.createElement('a');
          a.className = 'sb_fullnpl';
          a.setAttribute('href', nextUrl);
          var txt = document.createElement('div');
          txt.className = 'b_nextText';
          txt.textContent = '下一页';
          a.appendChild(txt);
          li.appendChild(a);
          resultsEl.appendChild(li);
          cleanAndReveal();
        } catch (e) {}
      };

      var recoverProgressiveRender = function() {
        if (state.done || state.inFlight) return;
        if (window.__ocBingProgWatchdogUrl !== String(location.href || '')) return;
        var placeholder = document.getElementById('progContPlaceHolder');
        if (!placeholder) {
          state.done = true;
          return;
        }
        var resultsEl = document.getElementById('b_results') || placeholder.parentNode;
        var algoCount = resultsEl ? resultsEl.querySelectorAll('li.b_algo').length : 0;
        var fetchUrl = buildSnrJsonUrl(algoCount);
        if (!fetchUrl || typeof fetch !== 'function') {
          state.done = true;
          appendFallbackPag(placeholder, resultsEl, algoCount);
          return;
        }
        state.inFlight = true;
        fetch(fetchUrl, { credentials: 'include' }).then(function(resp) {
          if (!resp || !resp.ok) {
            throw new Error('non-ok');
          }
          try {
            if (resp.url) {
              var resolved = new URL(resp.url, location.href);
              if (resolved.origin !== location.origin) {
                throw new Error('cross-origin');
              }
            }
          } catch (originErr) {
            throw originErr;
          }
          return resp.text();
        }).then(function(bodyText) {
          state.inFlight = false;
          if (state.done) return;
          var livePlaceholder = document.getElementById('progContPlaceHolder');
          if (!livePlaceholder) {
            state.done = true;
            return;
          }
          var liveResults = document.getElementById('b_results') || livePlaceholder.parentNode;
          var liveAlgoCount = liveResults ? liveResults.querySelectorAll('li.b_algo').length : algoCount;
          var parts = parseProgContents(String(bodyText || ''));
          var appended = 0;
          if (parts.length > 0 && liveResults) {
            var existingIds = {};
            var existingNodes = liveResults.querySelectorAll('li[iid], li.b_algo a[href]');
            for (var k = 0; k < existingNodes.length; k++) {
              var el = existingNodes[k];
              if (el.getAttribute) {
                var iid = el.getAttribute('iid');
                if (iid) existingIds['iid:' + iid] = true;
                var href = el.getAttribute('href');
                if (href && el.tagName === 'A') existingIds['href:' + href] = true;
              }
            }
            for (var pIdx = 0; pIdx < parts.length; pIdx++) {
              var tmp = document.createElement('div');
              tmp.innerHTML = parts[pIdx];
              while (tmp.firstChild) {
                var child = tmp.firstChild;
                tmp.removeChild(child);
                var dup = false;
                if (child.nodeType === 1) {
                  var cIid = child.getAttribute && child.getAttribute('iid');
                  if (cIid && existingIds['iid:' + cIid]) {
                    dup = true;
                  } else if (child.classList && child.classList.contains('b_algo')) {
                    var link = child.querySelector && child.querySelector('h2 a[href], a[href]');
                    var lHref = link && link.getAttribute('href');
                    if (lHref && existingIds['href:' + lHref]) {
                      dup = true;
                    }
                  }
                }
                if (!dup) {
                  liveResults.insertBefore(child, livePlaceholder);
                  appended++;
                }
              }
            }
          }
          state.done = true;
          if (appended > 0) {
            if (livePlaceholder.parentNode) {
              livePlaceholder.parentNode.removeChild(livePlaceholder);
            }
            cleanAndReveal();
          } else {
            appendFallbackPag(livePlaceholder, liveResults, liveAlgoCount);
          }
        }).catch(function() {
          state.inFlight = false;
          if (state.done) return;
          state.done = true;
          var livePlaceholder = document.getElementById('progContPlaceHolder');
          var liveResults = document.getElementById('b_results') || (livePlaceholder && livePlaceholder.parentNode);
          var liveAlgoCount = liveResults ? liveResults.querySelectorAll('li.b_algo').length : algoCount;
          if (livePlaceholder) {
            appendFallbackPag(livePlaceholder, liveResults, liveAlgoCount);
          }
        });
      };

      var checkProgStall = function() {
        var st = window.__ocBingProgWatchdogState;
        if (!st || st.done || st.inFlight) return;
        var placeholder = document.getElementById('progContPlaceHolder');
        if (!placeholder) return;
        var gif = document.getElementById('progLoadGif');
        var gifVisible = false;
        if (gif) {
          var disp = gif.style ? gif.style.display : '';
          gifVisible = (disp !== '' && disp !== 'none') || gif.offsetHeight > 0;
        }
        var doc = document;
        var body = doc.body;
        var de = doc.documentElement;
        var scrollH = Math.max(body ? body.scrollHeight : 0, de ? de.scrollHeight : 0);
        var viewH = window.innerHeight || (de ? de.clientHeight : 0);
        var scrollY = window.pageYOffset || (de ? de.scrollTop : 0) || 0;
        var nearBottom = scrollH > 0 && (scrollY + viewH + 260 >= scrollH);
        if (gifVisible || nearBottom) {
          if (st.timer === null) {
            st.timer = setTimeout(function() {
              st.timer = null;
              recoverProgressiveRender();
            }, 2200);
          }
        }
      };

      if (!window.__ocBingProgWatchdogInstalled) {
        window.__ocBingProgWatchdogInstalled = true;
        window.addEventListener('scroll', checkProgStall, { passive: true });
        if (typeof setInterval === 'function') {
          setInterval(checkProgStall, 900);
        }
      }
      checkProgStall();
    }
  } catch (e) {}
})();
''';

Widget buildInAppWebView({
  required String url,
  required ValueChanged<String>? onTitleChanged,
  required ValueChanged<String>? onUrlChanged,
  required ValueChanged<double>? onProgressChanged,
  required ValueChanged<InAppWebControllerHandle>? onControllerReady,
  required VoidCallback? onError,
  ValueChanged<String>? onInterceptOnlineAssessment,
  ValueChanged<BrowserDownloadRequest>? onDownloadRequested,
  void Function(bool canGoBack, bool canGoForward)? onHistoryChanged,
  ValueChanged<String>? onOpenNewTab,
  Color? backgroundColor,
  Brightness? brightness,
}) {
  if (!isNativeWebViewSupported) {
    return const SizedBox.shrink();
  }
  if (Platform.isWindows) {
    return WindowsWebView2Host(
      initialUrl: url,
      onUrlChanged: onUrlChanged,
      onTitleChanged: onTitleChanged,
      onProgressChanged: onProgressChanged,
      onControllerReady: onControllerReady,
      onHistoryChanged: onHistoryChanged,
      onUnavailable: onError,
    );
  }
  return _NativeWebViewHost(
    url: url,
    onTitleChanged: onTitleChanged,
    onUrlChanged: onUrlChanged,
    onProgressChanged: onProgressChanged,
    onControllerReady: onControllerReady,
    onError: onError,
    onInterceptOnlineAssessment: onInterceptOnlineAssessment,
    onDownloadRequested: onDownloadRequested,
    onHistoryChanged: onHistoryChanged,
    onOpenNewTab: onOpenNewTab,
    backgroundColor: backgroundColor,
    brightness: brightness,
  );
}

class _NativeWebViewHost extends StatefulWidget {
  final String url;
  final ValueChanged<String>? onTitleChanged;
  final ValueChanged<String>? onUrlChanged;
  final ValueChanged<double>? onProgressChanged;
  final ValueChanged<InAppWebControllerHandle>? onControllerReady;
  final VoidCallback? onError;
  final ValueChanged<String>? onInterceptOnlineAssessment;
  final ValueChanged<BrowserDownloadRequest>? onDownloadRequested;
  final void Function(bool canGoBack, bool canGoForward)? onHistoryChanged;
  final ValueChanged<String>? onOpenNewTab;
  final Color? backgroundColor;
  final Brightness? brightness;

  const _NativeWebViewHost({
    required this.url,
    this.onTitleChanged,
    this.onUrlChanged,
    this.onProgressChanged,
    this.onControllerReady,
    this.onError,
    this.onInterceptOnlineAssessment,
    this.onDownloadRequested,
    this.onHistoryChanged,
    this.onOpenNewTab,
    this.backgroundColor,
    this.brightness,
  });

  @override
  State<_NativeWebViewHost> createState() => _NativeWebViewHostState();
}

class _NativeWebViewHostState extends State<_NativeWebViewHost> {
  late final WebViewController _controller;
  late bool _isDark;
  bool _intercepted = false;
  bool _desktopMode = false;
  String _currentPageUrl = '';
  final List<String> _navTrail = <String>[];
  final Set<String> _bingRdrBouncedUrls = <String>{};
  final Set<String> _bingNoResultsRecoveredQueries = <String>{};
  DateTime? _suppressBingRdrUntil;

  bool get _isAtRootBingRdr =>
      _navTrail.length <= 1 && _bingRdrBouncedUrls.contains(_currentPageUrl);

  void _recordNavigation(String rawUrl) {
    final clean = rawUrl.trim();
    if (clean.isEmpty) return;
    if (clean == _currentPageUrl) {
      if (_navTrail.isEmpty) _navTrail.add(clean);
      return;
    }
    if (isBingRedirectBounce(_currentPageUrl, clean)) {
      _bingRdrBouncedUrls.add(clean);
      if (_navTrail.isNotEmpty) {
        _navTrail[_navTrail.length - 1] = clean;
      } else {
        _navTrail.add(clean);
      }
    } else if (isBingSearchRecoveryTransition(_currentPageUrl, clean)) {
      if (_navTrail.isNotEmpty) {
        _navTrail[_navTrail.length - 1] = clean;
      } else {
        _navTrail.add(clean);
      }
    } else {
      if (_navTrail.length >= 2 && _navTrail[_navTrail.length - 2] == clean) {
        _navTrail.removeLast();
      } else if (_navTrail.isEmpty || _navTrail.last != clean) {
        _navTrail.add(clean);
        if (_navTrail.length > 64) {
          _navTrail.removeAt(0);
        }
      }
    }
    _currentPageUrl = clean;
  }

  Future<void> _applyViewportGuard() async {
    if (!mounted) return;
    try {
      await _controller.runJavaScript(_inAppViewportGuardJs);
    } catch (_) {}
  }

  Future<void> _applyBingSerpClean() async {
    if (!mounted) return;
    try {
      await _controller.runJavaScript(_bingSerpCleanJs);
    } catch (_) {}
  }

  Future<void> _applyWebViewTheme() async {
    if (!mounted) return;
    try {
      await _controller.runJavaScript(buildBrowserThemeSyncJs(isDark: _isDark));
    } catch (_) {}
  }

  Future<void> _recoverBingNoResults(
    String sourceUrl, {
    required bool hasCnSwitch,
  }) async {
    final recoveryUrl = buildBingNoResultsRecoveryUrl(
      sourceUrl,
      hasCnSwitch: hasCnSwitch,
    );
    if (recoveryUrl == null) return;
    final qKey = (Uri.tryParse(sourceUrl)?.queryParameters['q'] ?? '')
        .trim()
        .toLowerCase();
    if (qKey.isEmpty || _bingNoResultsRecoveredQueries.contains(qKey)) return;
    _bingNoResultsRecoveredQueries.add(qKey);
    if (_bingNoResultsRecoveredQueries.length > 64) {
      _bingNoResultsRecoveredQueries
          .remove(_bingNoResultsRecoveredQueries.first);
    }
    final cookieManager = WebViewCookieManager();
    for (final domain in const ['bing.com', 'www.bing.com']) {
      try {
        await cookieManager.setCookie(
          WebViewCookie(
            name: '_EDGE_S',
            value: '',
            domain: domain,
            path: '/',
          ),
        );
      } catch (_) {}
    }
    if (!mounted) return;
    try {
      await _controller.runJavaScript(
        'window.location.replace(${jsonEncode(recoveryUrl)});',
      );
    } catch (_) {
      final uri = Uri.tryParse(recoveryUrl);
      if (uri != null) {
        await _controller.loadRequest(uri);
      }
    }
  }

  bool _maybeIntercept(String rawUrl) {
    final clean = rawUrl.trim();
    if (!isOnlineAssessmentUrl(clean)) return false;
    if (!_intercepted && mounted) {
      _intercepted = true;
      widget.onInterceptOnlineAssessment?.call(clean);
    }
    return true;
  }

  Future<void> _emitHistoryState() async {
    if (!mounted || widget.onHistoryChanged == null) return;
    try {
      final back = await _controller.canGoBack();
      final fwd = await _controller.canGoForward();
      if (mounted) {
        widget.onHistoryChanged?.call(back && !_isAtRootBingRdr, fwd);
      }
    } catch (_) {}
  }

  void _emitDownload({
    required String url,
    String? suggestedFilename,
    String? mimeType,
    String? referer,
  }) {
    final clean = url.trim();
    if (clean.isEmpty) return;
    widget.onDownloadRequested?.call(
      BrowserDownloadRequest(
        url: clean,
        suggestedFilename:
            (suggestedFilename ?? '').trim().isEmpty ? null : suggestedFilename,
        mimeType: (mimeType ?? '').trim().isEmpty ? null : mimeType,
        referer: (referer ?? '').trim().isNotEmpty
            ? referer
            : (_currentPageUrl.isNotEmpty ? _currentPageUrl : null),
        userAgent: _chromeUserAgent(desktopMode: _desktopMode),
      ),
    );
  }

  Future<void> _loadUrl(String rawUrl) async {
    final clean = rawUrl.trim();
    if (clean.isEmpty) return;
    if (_maybeIntercept(clean)) return;
    if (isLikelyDownloadUrl(clean)) {
      _emitDownload(url: clean);
      return;
    }
    final uri = Uri.tryParse(clean);
    if (uri != null && (uri.scheme == 'http' || uri.scheme == 'https')) {
      _recordNavigation(uri.toString());
      widget.onProgressChanged?.call(0.15);
      await _controller.loadRequest(uri);
    }
  }

  void _handleJsMessage(String raw) {
    final trimmed = raw.trim();
    if (trimmed.isEmpty) return;
    if (trimmed.startsWith('{')) {
      try {
        final decoded = jsonDecode(trimmed);
        if (decoded is Map<String, dynamic>) {
          final type = decoded['type']?.toString() ?? '';
          final url = decoded['url']?.toString().trim() ?? '';
          final filename = decoded['filename']?.toString();
          final mimeType = decoded['mimeType']?.toString();
          final referer = decoded['referer']?.toString();

          if (type == 'return-app') {
            _maybeIntercept(url);
            return;
          }
          if (type == 'bing-no-results-recover') {
            unawaited(
              _recoverBingNoResults(
                url,
                hasCnSwitch: decoded['hasCnSwitch'] == true,
              ),
            );
            return;
          }
          if (type == 'download' || type == 'download-data') {
            if (_maybeIntercept(url)) return;
            _emitDownload(
              url: url,
              suggestedFilename: filename,
              mimeType: mimeType,
              referer: referer,
            );
            return;
          }
          if (type == 'open-url') {
            if (_maybeIntercept(url)) return;
            if (isLikelyDownloadUrl(url)) {
              _emitDownload(
                url: url,
                suggestedFilename: filename,
                mimeType: mimeType,
                referer: referer,
              );
              return;
            }
            if (widget.onOpenNewTab != null) {
              widget.onOpenNewTab!(url);
            } else {
              unawaited(_loadUrl(url));
            }
            return;
          }
        }
      } catch (_) {}
    }
    _maybeIntercept(trimmed);
  }

  Future<({bool audio, bool video})> _requestAndroidWebMediaPermissions({
    required bool audio,
    required bool video,
  }) async {
    try {
      const channel = MethodChannel('cv.opencelst.app/browser');
      final res = await channel.invokeMethod<Map<Object?, Object?>>(
        'requestMediaPermissions',
        <String, Object?>{'audio': audio, 'video': video},
      );
      if (res == null) return (audio: false, video: false);
      return (
        audio: res['audio'] == true,
        video: res['video'] == true,
      );
    } on PlatformException {
      return (audio: false, video: false);
    } on MissingPluginException {
      return (audio: false, video: false);
    }
  }

  @override
  void initState() {
    super.initState();
    _isDark = (widget.brightness ??
            WidgetsBinding.instance.platformDispatcher.platformBrightness) ==
        Brightness.dark;
    _currentPageUrl = widget.url.trim();
    if (_currentPageUrl.isNotEmpty) {
      _navTrail.add(_currentPageUrl);
    }
    _controller = WebViewController()
      ..setJavaScriptMode(JavaScriptMode.unrestricted)
      ..setUserAgent(_chromeUserAgent(desktopMode: _desktopMode));
    final platformCtrl = _controller.platform;
    if (platformCtrl is AndroidWebViewController) {
      platformCtrl.setMediaPlaybackRequiresUserGesture(false);
      platformCtrl.setOnPlatformPermissionRequest(
        (PlatformWebViewPermissionRequest request) async {
          final wantsAudio = request.types.contains(
            WebViewPermissionResourceType.microphone,
          );
          final wantsVideo = request.types.contains(
            WebViewPermissionResourceType.camera,
          );
          if (!wantsAudio && !wantsVideo) {
            await request.grant();
            return;
          }
          final granted = await _requestAndroidWebMediaPermissions(
            audio: wantsAudio,
            video: wantsVideo,
          );
          if ((!wantsAudio || granted.audio) &&
              (!wantsVideo || granted.video)) {
            await request.grant();
          } else {
            await request.deny();
          }
        },
      );
    }
    _controller
      ..addJavaScriptChannel(
        'OpenCelstInAppBrowser',
        onMessageReceived: (JavaScriptMessage message) {
          _handleJsMessage(message.message);
        },
      )
      ..setNavigationDelegate(
        NavigationDelegate(
          onNavigationRequest: (NavigationRequest request) {
            final uri = Uri.tryParse(request.url.trim());
            final scheme = uri?.scheme.toLowerCase() ?? '';
            if (!request.isMainFrame) {
              if (scheme.isNotEmpty &&
                  scheme != 'http' &&
                  scheme != 'https' &&
                  scheme != 'about' &&
                  scheme != 'data' &&
                  scheme != 'blob' &&
                  scheme != 'javascript') {
                return NavigationDecision.prevent;
              }
              return NavigationDecision.navigate;
            }
            if (_maybeIntercept(request.url)) {
              return NavigationDecision.prevent;
            }
            if (_suppressBingRdrUntil != null &&
                DateTime.now().isBefore(_suppressBingRdrUntil!) &&
                isBingRedirectBounce(_currentPageUrl, request.url)) {
              return NavigationDecision.prevent;
            }
            if (isLikelyDownloadUrl(request.url)) {
              _emitDownload(url: request.url);
              return NavigationDecision.prevent;
            }
            if (scheme.isNotEmpty &&
                scheme != 'http' &&
                scheme != 'https' &&
                scheme != 'about' &&
                scheme != 'data' &&
                scheme != 'blob' &&
                scheme != 'javascript') {
              return NavigationDecision.prevent;
            }
            return NavigationDecision.navigate;
          },
          onPageStarted: (String startedUrl) {
            if (_maybeIntercept(startedUrl)) return;
            _recordNavigation(startedUrl);
            widget.onUrlChanged?.call(startedUrl);
            unawaited(_applyViewportGuard());
            unawaited(_applyBingSerpClean());
            unawaited(_applyWebViewTheme());
            unawaited(_emitHistoryState());
          },
          onUrlChange: (UrlChange change) {
            final u = change.url;
            if (u == null) return;
            if (_maybeIntercept(u)) return;
            _recordNavigation(u);
            widget.onUrlChanged?.call(u);
            unawaited(_emitHistoryState());
          },
          onProgress: (progress) {
            if (!_intercepted) {
              widget.onProgressChanged?.call((progress.clamp(0, 100)) / 100.0);
            }
          },
          onPageFinished: (finishedUrl) async {
            if (_maybeIntercept(finishedUrl)) return;
            _recordNavigation(finishedUrl);
            widget.onProgressChanged?.call(1.0);
            widget.onUrlChanged?.call(finishedUrl);
            unawaited(_emitHistoryState());
            await _applyViewportGuard();
            try {
              await _controller.runJavaScript(_chromeBridgeJs);
            } catch (_) {}
            await _applyBingSerpClean();
            await _applyWebViewTheme();
            try {
              final title = await _controller.getTitle();
              if (!_intercepted &&
                  mounted &&
                  title != null &&
                  title.trim().isNotEmpty) {
                widget.onTitleChanged?.call(title.trim());
              }
            } catch (_) {}
          },
          onWebResourceError: (error) {
            if (_intercepted) return;
            // Ignore cancelled navigations (e.g. redirects or aborted loads)
            // and unsupported external app schemes (Android ERROR_UNSUPPORTED_SCHEME = -10).
            if (error.errorCode == -999 || error.errorCode == -10) return;
            final descLower = error.description.toLowerCase();
            final isPolicyInterrupt = error.errorCode == 102 ||
                descLower.contains('frame load interrupted');
            if (isPolicyInterrupt) {
              final errUrl = error.url?.trim() ?? '';
              if (errUrl.startsWith('http://') ||
                  errUrl.startsWith('https://')) {
                _emitDownload(url: errUrl);
              }
              return;
            }
            if (error.isForMainFrame == true) {
              widget.onProgressChanged?.call(1.0);
              widget.onError?.call();
            }
          },
        ),
      );
    final bg = widget.backgroundColor;
    if (bg != null && !Platform.isMacOS) {
      unawaited(_controller.setBackgroundColor(bg).catchError((_) {}));
    }
    if (isOnlineAssessmentUrl(widget.url)) {
      _liveControllers.add(_controller);
    WidgetsBinding.instance.addPostFrameCallback((_) {
        _maybeIntercept(widget.url);
      });
    } else if (isLikelyDownloadUrl(widget.url)) {
      _liveControllers.add(_controller);
    WidgetsBinding.instance.addPostFrameCallback((_) {
        if (!mounted) return;
        _emitDownload(url: widget.url);
      });
    } else {
      final uri = Uri.tryParse(widget.url);
      if (uri != null) {
        _controller.loadRequest(uri);
      }
    }
    _liveControllers.add(_controller);
    WidgetsBinding.instance.addPostFrameCallback((_) {
      if (!mounted) return;
      widget.onControllerReady?.call(
        InAppWebControllerHandle(
          reload: _controller.reload,
          canGoBack: () async =>
              (await _controller.canGoBack()) && !_isAtRootBingRdr,
          canGoForward: _controller.canGoForward,
          goBack: () async {
            if (_bingRdrBouncedUrls.contains(_currentPageUrl)) {
              if (_navTrail.length <= 1) return;
              _suppressBingRdrUntil =
                  DateTime.now().add(const Duration(seconds: 2));
              _navTrail.removeLast();
              try {
                await _controller.runJavaScript('window.history.go(-2)');
                return;
              } catch (_) {}
              await _controller.goBack();
              return;
            }
            await _controller.goBack();
          },
          goForward: _controller.goForward,
          loadUrl: _loadUrl,
          setDesktopMode: (bool desktopMode) async {
            if (_desktopMode == desktopMode) return;
            _desktopMode = desktopMode;
            await _controller.setUserAgent(
              _chromeUserAgent(desktopMode: _desktopMode),
            );
            await _controller.reload();
          },
        ),
      );
    });
  }

  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    final nextDark =
        (widget.brightness ?? Theme.of(context).brightness) == Brightness.dark;
    if (nextDark != _isDark) {
      _isDark = nextDark;
      unawaited(_applyWebViewTheme());
    }
  }

  @override
  void didUpdateWidget(covariant _NativeWebViewHost oldWidget) {
    super.didUpdateWidget(oldWidget);
    if (widget.backgroundColor != null &&
        widget.backgroundColor != oldWidget.backgroundColor &&
        !Platform.isMacOS) {
      unawaited(
        _controller
            .setBackgroundColor(widget.backgroundColor!)
            .catchError((_) {}),
      );
    }
    final nextDark =
        (widget.brightness ?? Theme.of(context).brightness) == Brightness.dark;
    if (nextDark != _isDark) {
      _isDark = nextDark;
      unawaited(_applyWebViewTheme());
    }
  }

  @override
  void dispose() {
    _liveControllers.remove(_controller);
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    return WebViewWidget(controller: _controller);
  }
}
