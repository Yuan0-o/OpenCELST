/// Pure-Dart JavaScript generator that synchronizes embedded WebView pages
/// with OpenCELST's active light/dark theme.
String buildBrowserThemeSyncJs({required bool isDark}) {
  return '(function(){var isDark=${isDark ? 'true' : 'false'};$_browserThemeSyncBody})();';
}

/// Returns true when [currentUrl] is Bing's client-side `rdr=1` bounce of the
/// exact same search query in [previousUrl] (which pushes a duplicate history
/// entry and traps back navigation).
bool isBingRedirectBounce(String previousUrl, String currentUrl) {
  final prev = Uri.tryParse(previousUrl.trim());
  final cur = Uri.tryParse(currentUrl.trim());
  if (prev == null || cur == null) return false;
  final prevHost = prev.host.toLowerCase();
  final curHost = cur.host.toLowerCase();
  final isPrevBing = prevHost == 'bing.com' || prevHost.endsWith('.bing.com');
  final isCurBing = curHost == 'bing.com' || curHost.endsWith('.bing.com');
  if (!isPrevBing || !isCurBing) return false;
  if (prev.path.toLowerCase() != '/search' ||
      cur.path.toLowerCase() != '/search') {
    return false;
  }
  final prevQ = (prev.queryParameters['q'] ?? '').trim();
  final curQ = (cur.queryParameters['q'] ?? '').trim();
  if (prevQ.isEmpty || prevQ != curQ) return false;
  final prevHasRdr = prev.queryParameters.containsKey('rdr');
  final curHasRdr = cur.queryParameters.containsKey('rdr');
  return !prevHasRdr && curHasRdr;
}

/// Builds a conflict-free recovery URL when Bing returns a zero-result
/// (`li.b_no`) SERP due to a `cn.bing.com` / `mkt=zh-CN` / `_EDGE_S` market
/// mismatch (common under VPN or overseas IPs).
///
/// Returns `null` when recovery is not applicable or has already been attempted
/// (`oc_recover=1`), preventing reload loops.
String? buildBingNoResultsRecoveryUrl(
  String currentUrl, {
  bool hasCnSwitch = false,
}) {
  final uri = Uri.tryParse(currentUrl.trim());
  if (uri == null) return null;
  final scheme = uri.scheme.toLowerCase();
  if (scheme != 'http' && scheme != 'https') return null;
  final host = uri.host.toLowerCase();
  if (host != 'bing.com' && !host.endsWith('.bing.com')) return null;
  final path = uri.path.toLowerCase();
  if (path != '/search' && path != '/search/') return null;

  final q = (uri.queryParameters['q'] ?? '').trim();
  if (q.isEmpty) return null;
  if (uri.queryParameters['oc_recover'] == '1') return null;

  if (host == 'cn.bing.com') {
    if (uri.queryParameters['ensearch'] == '1') return null;
    return Uri.https('cn.bing.com', '/search', {
      'q': q,
      'ensearch': '1',
      'oc_recover': '1',
    }).toString();
  }

  final setMkt = (uri.queryParameters['setmkt'] ?? '').toLowerCase();
  final mkt = (uri.queryParameters['mkt'] ?? '').toLowerCase();
  if (setMkt == 'en-us' && !hasCnSwitch && mkt != 'zh-cn') {
    return null;
  }

  return Uri.https('www.bing.com', '/search', {
    'q': q,
    'setmkt': 'en-US',
    'setlang': 'zh-Hans',
    'oc_recover': '1',
  }).toString();
}

/// Returns true when [currentUrl] is the in-place `oc_recover=1` recovery load
/// for the exact same Bing search query in [previousUrl].
bool isBingSearchRecoveryTransition(String previousUrl, String currentUrl) {
  final prev = Uri.tryParse(previousUrl.trim());
  final cur = Uri.tryParse(currentUrl.trim());
  if (prev == null || cur == null) return false;
  final prevHost = prev.host.toLowerCase();
  final curHost = cur.host.toLowerCase();
  final isPrevBing = prevHost == 'bing.com' || prevHost.endsWith('.bing.com');
  final isCurBing = curHost == 'bing.com' || curHost.endsWith('.bing.com');
  if (!isPrevBing || !isCurBing) return false;
  final prevPath = prev.path.toLowerCase();
  final curPath = cur.path.toLowerCase();
  if ((prevPath != '/search' && prevPath != '/search/') ||
      (curPath != '/search' && curPath != '/search/')) {
    return false;
  }
  final prevQ = (prev.queryParameters['q'] ?? '').trim();
  final curQ = (cur.queryParameters['q'] ?? '').trim();
  if (prevQ.isEmpty || prevQ != curQ) return false;
  return prev.queryParameters['oc_recover'] != '1' &&
      cur.queryParameters['oc_recover'] == '1';
}

const String _browserThemeSyncBody = r'''
  try {
    var theme = isDark ? 'dark' : 'light';
    window.__ocHostTheme = theme;
    window.__ocHostThemeGen = (window.__ocHostThemeGen || 0) + 1;
    var gen = window.__ocHostThemeGen;

    var schemeQueryRe = /prefers-color-scheme\s*:\s*(dark|light)/i;
    var darkClauseRe = /\(\s*prefers-color-scheme\s*:\s*dark\s*\)/gi;
    var lightClauseRe = /\(\s*prefers-color-scheme\s*:\s*light\s*\)/gi;

    if (!window.__ocColorSchemeMqls) {
      window.__ocColorSchemeMqls = [];
    }

    function queryMatchesTheme(query) {
      var m = schemeQueryRe.exec(query);
      if (!m) return false;
      var want = m[1].toLowerCase();
      var hostDark = window.__ocHostTheme === 'dark';
      return want === 'dark' ? hostDark : !hostDark;
    }

    if (!window.__ocMatchMediaPatched && typeof window.matchMedia === 'function') {
      window.__ocMatchMediaPatched = true;
      var origMatchMedia = window.matchMedia.bind(window);
      window.matchMedia = function(query) {
        var q = String(query || '');
        if (!schemeQueryRe.test(q)) {
          return origMatchMedia(q);
        }
        var listeners = [];
        var entry = {
          query: q,
          lastMatches: queryMatchesTheme(q),
          onchange: null,
          listeners: listeners,
          mql: null
        };
        var mql = {
          media: q,
          get matches() {
            return queryMatchesTheme(q);
          },
          get onchange() {
            return entry.onchange;
          },
          set onchange(fn) {
            entry.onchange = typeof fn === 'function' ? fn : null;
          },
          addEventListener: function(type, fn) {
            if (type === 'change' && typeof fn === 'function' && listeners.indexOf(fn) === -1) {
              listeners.push(fn);
            }
          },
          removeEventListener: function(type, fn) {
            if (type !== 'change') return;
            var idx = listeners.indexOf(fn);
            if (idx >= 0) listeners.splice(idx, 1);
          },
          addListener: function(fn) {
            if (typeof fn === 'function' && listeners.indexOf(fn) === -1) {
              listeners.push(fn);
            }
          },
          removeListener: function(fn) {
            var idx = listeners.indexOf(fn);
            if (idx >= 0) listeners.splice(idx, 1);
          },
          dispatchEvent: function(ev) {
            var list = listeners.slice();
            for (var i = 0; i < list.length; i++) {
              try { list[i].call(mql, ev); } catch (e) {}
            }
            if (typeof entry.onchange === 'function') {
              try { entry.onchange.call(mql, ev); } catch (e) {}
            }
            return true;
          }
        };
        entry.mql = mql;
        window.__ocColorSchemeMqls.push(entry);
        return mql;
      };
    }

    function notifyMqls() {
      var list = window.__ocColorSchemeMqls || [];
      for (var i = 0; i < list.length; i++) {
        var entry = list[i];
        var next = entry.mql.matches;
        if (next === entry.lastMatches) continue;
        entry.lastMatches = next;
        var ev;
        try {
          ev = new MediaQueryListEvent('change', { matches: next, media: entry.query });
        } catch (e) {
          ev = { type: 'change', matches: next, media: entry.query };
        }
        if (typeof entry.onchange === 'function') {
          try { entry.onchange.call(entry.mql, ev); } catch (e) {}
        }
        var cbs = entry.listeners.slice();
        for (var j = 0; j < cbs.length; j++) {
          try { cbs[j].call(entry.mql, ev); } catch (e) {}
        }
      }
    }

    function notifyOpenCelstSite() {
      var handled = false;
      try {
        if (typeof window.__ocApplyHostTheme === 'function') {
          window.__ocApplyHostTheme(theme);
          handled = true;
        }
      } catch (e) {}
      try {
        if (typeof CustomEvent === 'function' && typeof window.dispatchEvent === 'function') {
          window.dispatchEvent(new CustomEvent('oc-host-theme', { detail: { theme: theme } }));
        }
      } catch (e) {}
      return handled;
    }

    function syncRootColorScheme() {
      var doc = document;
      if (!doc) return;
      var root = doc.documentElement;
      if (root && root.style && typeof root.style.setProperty === 'function') {
        root.style.setProperty('color-scheme', theme);
      }
      var head = doc.head;
      if (head && typeof doc.querySelector === 'function' && typeof doc.createElement === 'function') {
        var meta = doc.querySelector('meta[name="color-scheme"]');
        if (!meta) {
          meta = doc.createElement('meta');
          meta.setAttribute('name', 'color-scheme');
          head.appendChild(meta);
        }
        meta.setAttribute('content', theme);
      }
    }

    function rewriteMediaText(orig, dark) {
      return orig
        .replace(darkClauseRe, dark ? '(min-width: 0px)' : '(min-width: 999999px)')
        .replace(lightClauseRe, dark ? '(min-width: 999999px)' : '(min-width: 0px)');
    }

    function syncRuleList(rules, dark, depth) {
      if (!rules || depth > 2) return;
      for (var i = 0; i < rules.length; i++) {
        var rule = rules[i];
        if (!rule) continue;
        if (rule.media && typeof rule.media.mediaText === 'string') {
          var mt = rule.media.mediaText;
          if (!rule.__ocOrigMedia && /prefers-color-scheme/i.test(mt)) {
            rule.__ocOrigMedia = mt;
          }
          if (rule.__ocOrigMedia) {
            var next = rewriteMediaText(rule.__ocOrigMedia, dark);
            if (rule.media.mediaText !== next) {
              rule.media.mediaText = next;
            }
          }
        }
        if (rule.cssRules && rule.cssRules.length) {
          syncRuleList(rule.cssRules, dark, depth + 1);
        }
      }
    }

    function syncStyleSheets(dark) {
      var sheets = document.styleSheets;
      if (!sheets) return;
      for (var i = 0; i < sheets.length; i++) {
        var sheet = sheets[i];
        if (!sheet) continue;
        if (sheet.ownerNode && sheet.ownerNode.id === 'oc-browser-theme-style') {
          continue;
        }
        try {
          if (sheet.media && typeof sheet.media.mediaText === 'string') {
            var smt = sheet.media.mediaText;
            if (!sheet.__ocOrigMedia && /prefers-color-scheme/i.test(smt)) {
              sheet.__ocOrigMedia = smt;
            }
            if (sheet.__ocOrigMedia) {
              var sNext = rewriteMediaText(sheet.__ocOrigMedia, dark);
              if (sheet.media.mediaText !== sNext) {
                sheet.media.mediaText = sNext;
              }
            }
          }
        } catch (e) {}
        try {
          if (sheet.cssRules) {
            syncRuleList(sheet.cssRules, dark, 0);
          }
        } catch (e) {}
      }
    }

    function parseRgb(str) {
      if (!str || typeof str !== 'string') return null;
      var s = str.trim().toLowerCase();
      if (s === 'transparent') return { r: 0, g: 0, b: 0, a: 0 };
      var m = /^rgba?\(\s*([\d.]+)\s*,\s*([\d.]+)\s*,\s*([\d.]+)(?:\s*,\s*([\d.]+))?\s*\)$/.exec(s);
      if (!m) {
        m = /^rgba?\(\s*([\d.]+)\s+([\d.]+)\s+([\d.]+)(?:\s*\/\s*([\d.]+))?\s*\)$/.exec(s);
      }
      if (!m) return null;
      return {
        r: parseFloat(m[1]),
        g: parseFloat(m[2]),
        b: parseFloat(m[3]),
        a: m[4] === undefined ? 1 : parseFloat(m[4])
      };
    }

    function luminance(c) {
      return (0.299 * c.r + 0.587 * c.g + 0.114 * c.b) / 255;
    }

    function isPageStillLight() {
      var doc = document;
      var root = doc.documentElement;
      var body = doc.body;
      if (!root || !body || typeof window.getComputedStyle !== 'function') return false;
      var hadAutoDark = root.getAttribute('data-oc-auto-dark');
      if (hadAutoDark !== null) {
        root.removeAttribute('data-oc-auto-dark');
      }
      try {
        var bodyStyle = window.getComputedStyle(body);
        var rootStyle = window.getComputedStyle(root);
        var bBg = parseRgb(bodyStyle.backgroundColor);
        if (bBg && bBg.a > 0.15) {
          return luminance(bBg) > 0.52;
        }
        var rBg = parseRgb(rootStyle.backgroundColor);
        if (rBg && rBg.a > 0.15) {
          return luminance(rBg) > 0.52;
        }
        if (typeof doc.querySelector === 'function') {
          var mainEl = doc.querySelector('main, #b_content, #app, #root, article');
          if (mainEl) {
            var cBg = parseRgb(window.getComputedStyle(mainEl).backgroundColor);
            if (cBg && cBg.a > 0.15) {
              return luminance(cBg) > 0.52;
            }
          }
        }
        var fg = parseRgb(bodyStyle.color) || parseRgb(rootStyle.color);
        if (fg && fg.a > 0.15) {
          return luminance(fg) < 0.45;
        }
        return false;
      } finally {
        if (hadAutoDark !== null) {
          root.setAttribute('data-oc-auto-dark', hadAutoDark);
        }
      }
    }

    function clearAutoDarkTags(doc) {
      if (doc && typeof doc.querySelectorAll === 'function') {
        var tagged = doc.querySelectorAll('[data-oc-dark-surface],[data-oc-dark-text]');
        for (var i = 0; i < tagged.length; i++) {
          tagged[i].removeAttribute('data-oc-dark-surface');
          tagged[i].removeAttribute('data-oc-dark-text');
        }
      }
      window.__ocAutoDarkUrl = '';
    }

    function darkenLightSurfaces() {
      var doc = document;
      var body = doc && doc.body;
      if (!body || typeof body.querySelectorAll !== 'function' || typeof window.getComputedStyle !== 'function') {
        return;
      }
      var skipTags = {
        IMG: 1, SVG: 1, PATH: 1, CIRCLE: 1, RECT: 1, POLYGON: 1,
        VIDEO: 1, CANVAS: 1, IFRAME: 1, EMBED: 1, OBJECT: 1, PICTURE: 1,
        SCRIPT: 1, STYLE: 1, LINK: 1, META: 1, BR: 1, HR: 1
      };
      var nodes = body.querySelectorAll('*');
      var limit = Math.min(nodes.length, 400);
      for (var i = 0; i < limit; i++) {
        var el = nodes[i];
        if (!el || !el.tagName || skipTags[el.tagName.toUpperCase()]) continue;
        if (el.closest && el.closest('#sb_form')) continue;
        var st;
        try {
          st = window.getComputedStyle(el);
        } catch (e) {
          continue;
        }
        if (!st) continue;
        if (st.backgroundImage && st.backgroundImage !== 'none') continue;
        var bg = parseRgb(st.backgroundColor);
        if (bg && bg.a > 0.75 && luminance(bg) > 0.62) {
          if (el.getAttribute('data-oc-dark-surface') !== '1') {
            el.setAttribute('data-oc-dark-surface', '1');
          }
        }
        if (el.tagName.toUpperCase() !== 'A') {
          var fg = parseRgb(st.color);
          if (fg && fg.a > 0.5 && luminance(fg) < 0.35) {
            if (el.getAttribute('data-oc-dark-text') !== '1') {
              el.setAttribute('data-oc-dark-text', '1');
            }
          }
        }
      }
    }
    window.__ocRefreshDarkSurfaces = darkenLightSurfaces;

    function setAutoDark(enable) {
      var doc = document;
      var root = doc.documentElement;
      if (!root) return;
      var existing = doc.getElementById('oc-browser-theme-style');
      if (!enable) {
        root.removeAttribute('data-oc-auto-dark');
        if (existing && existing.parentNode) {
          existing.parentNode.removeChild(existing);
        }
        clearAutoDarkTags(doc);
        return;
      }
      if (!existing && typeof doc.createElement === 'function') {
        var style = doc.createElement('style');
        style.id = 'oc-browser-theme-style';
        style.textContent = [
          'html[data-oc-auto-dark="1"], html[data-oc-auto-dark="1"] body {',
          '  color-scheme: dark !important;',
          '  background-color: #121214 !important;',
          '  color: #e5e5ea !important;',
          '}',
          'html[data-oc-auto-dark="1"] header, html[data-oc-auto-dark="1"] nav,',
          'html[data-oc-auto-dark="1"] main, html[data-oc-auto-dark="1"] footer,',
          'html[data-oc-auto-dark="1"] article, html[data-oc-auto-dark="1"] section,',
          'html[data-oc-auto-dark="1"] aside {',
          '  background-color: #121214 !important;',
          '  color: #e5e5ea !important;',
          '  border-color: rgba(255, 255, 255, 0.12) !important;',
          '}',
          'html[data-oc-auto-dark="1"] #b_header, html[data-oc-auto-dark="1"] #b_content,',
          'html[data-oc-auto-dark="1"] #b_results, html[data-oc-auto-dark="1"] #b_context,',
          'html[data-oc-auto-dark="1"] #b_pole, html[data-oc-auto-dark="1"] #b_tween,',
          'html[data-oc-auto-dark="1"] .b_scopebar, html[data-oc-auto-dark="1"] #b_search_tools,',
          'html[data-oc-auto-dark="1"] #tallhead, html[data-oc-auto-dark="1"] #ScopeRow,',
          'html[data-oc-auto-dark="1"] #b_scope_container {',
          '  background-color: #121214 !important;',
          '  color: #e5e5ea !important;',
          '  border-color: rgba(255, 255, 255, 0.12) !important;',
          '}',
          'html[data-oc-auto-dark="1"] .b_scopebar ul::after,',
          'html[data-oc-auto-dark="1"] #ScopeRow .b_scopebar ul::after,',
          'html[data-oc-auto-dark="1"] #b_scope_container .b_scopebar ul::after,',
          'html[data-oc-auto-dark="1"] .b_scopebar::after {',
          '  background: linear-gradient(to right, rgba(18, 18, 20, 0) 0%, #121214 100%) !important;',
          '}',
          'html[data-oc-auto-dark="1"] .b_scopebar ul::before,',
          'html[data-oc-auto-dark="1"] #ScopeRow .b_scopebar ul::before,',
          'html[data-oc-auto-dark="1"] #b_scope_container .b_scopebar ul::before,',
          'html[data-oc-auto-dark="1"] .b_scopebar::before {',
          '  background: linear-gradient(to left, rgba(18, 18, 20, 0) 0%, #121214 100%) !important;',
          '}',
          'html[data-oc-auto-dark="1"] #progContPlaceHolder,',
          'html[data-oc-auto-dark="1"] #progLoadGif {',
          '  background-color: #121214 !important;',
          '  color: #aeaeb2 !important;',
          '}',
          'html[data-oc-auto-dark="1"] .b_mpref,',
          'html[data-oc-auto-dark="1"] .sb_fullnpl,',
          'html[data-oc-auto-dark="1"] .oc-bing-fallback-pag {',
          '  background-color: #1c1c1e !important;',
          '  color: #64a8ff !important;',
          '  border-color: rgba(255, 255, 255, 0.12) !important;',
          '}',
          'html[data-oc-auto-dark="1"] .b_nextText {',
          '  color: #64a8ff !important;',
          '}',
          'html[data-oc-auto-dark="1"] li.b_algo, html[data-oc-auto-dark="1"] li.b_ans,',
          'html[data-oc-auto-dark="1"] .b_ans, html[data-oc-auto-dark="1"] .b_pag,',
          'html[data-oc-auto-dark="1"] .b_searchboxForm, html[data-oc-auto-dark="1"] .b_vlist2col,',
          'html[data-oc-auto-dark="1"] .b_rs {',
          '  background-color: #1c1c1e !important;',
          '  color: #e5e5ea !important;',
          '  border-color: rgba(255, 255, 255, 0.12) !important;',
          '}',
          'html[data-oc-auto-dark="1"] [data-oc-dark-surface="1"] {',
          '  background-color: #1c1c1e !important;',
          '  border-color: rgba(255, 255, 255, 0.12) !important;',
          '}',
          'html[data-oc-auto-dark="1"] [data-oc-dark-text="1"] {',
          '  color: #e5e5ea !important;',
          '}',
          'html[data-oc-auto-dark="1"] p, html[data-oc-auto-dark="1"] li,',
          'html[data-oc-auto-dark="1"] h1, html[data-oc-auto-dark="1"] h2,',
          'html[data-oc-auto-dark="1"] h3, html[data-oc-auto-dark="1"] h4,',
          'html[data-oc-auto-dark="1"] h5, html[data-oc-auto-dark="1"] h6,',
          'html[data-oc-auto-dark="1"] td, html[data-oc-auto-dark="1"] th,',
          'html[data-oc-auto-dark="1"] dt, html[data-oc-auto-dark="1"] dd,',
          'html[data-oc-auto-dark="1"] label, html[data-oc-auto-dark="1"] blockquote,',
          'html[data-oc-auto-dark="1"] pre, html[data-oc-auto-dark="1"] code {',
          '  color: #e5e5ea !important;',
          '}',
          'html[data-oc-auto-dark="1"] .b_caption p, html[data-oc-auto-dark="1"] .b_attribution,',
          'html[data-oc-auto-dark="1"] cite, html[data-oc-auto-dark="1"] .b_tpcn,',
          'html[data-oc-auto-dark="1"] .b_factrow {',
          '  color: #aeaeb2 !important;',
          '}',
          'html[data-oc-auto-dark="1"] a, html[data-oc-auto-dark="1"] h2 a,',
          'html[data-oc-auto-dark="1"] h3 a {',
          '  color: #64a8ff !important;',
          '}',
          'html[data-oc-auto-dark="1"] a:visited {',
          '  color: #b491ff !important;',
          '}',
          'html[data-oc-auto-dark="1"] input, html[data-oc-auto-dark="1"] textarea,',
          'html[data-oc-auto-dark="1"] select {',
          '  background-color: #1c1c1e !important;',
          '  color: #f2f2f7 !important;',
          '  border-color: rgba(255, 255, 255, 0.18) !important;',
          '}',
          'html[data-oc-auto-dark="1"] button {',
          '  background-color: #2c2c2e !important;',
          '  color: #f2f2f7 !important;',
          '  border-color: rgba(255, 255, 255, 0.16) !important;',
          '}',
          'html[data-oc-auto-dark="1"] #sb_form {',
          '  background-color: transparent !important;',
          '  border: none !important;',
          '  box-shadow: none !important;',
          '}',
          'html[data-oc-auto-dark="1"] .b_searchboxForm {',
          '  background-color: #1c1c1e !important;',
          '  border: 1px solid rgba(255, 255, 255, 0.16) !important;',
          '  box-shadow: none !important;',
          '}',
          'html[data-oc-auto-dark="1"] #sb_form .b_searchbox,',
          'html[data-oc-auto-dark="1"] #sb_form textarea.b_searchbox,',
          'html[data-oc-auto-dark="1"] #sb_form input.b_searchbox,',
          'html[data-oc-auto-dark="1"] .b_searchboxForm .sw_tpcbk {',
          '  background-color: transparent !important;',
          '  border: none !important;',
          '  box-shadow: none !important;',
          '  color: #f2f2f7 !important;',
          '}',
          'html[data-oc-auto-dark="1"] .b_serphb,',
          'html[data-oc-auto-dark="1"] #mHamburger svg,',
          'html[data-oc-auto-dark="1"] #mHamburger svg path {',
          '  fill: #e5e5ea !important;',
          '}',
          'html[data-oc-auto-dark="1"] #b_icon_spyglass {',
          '  background-image: url("data:image/svg+xml,%3Csvg xmlns=\'http://www.w3.org/2000/svg\' width=\'20\' height=\'20\' viewBox=\'0 0 24 24\' fill=\'none\' stroke=\'%23aeaeb2\' stroke-width=\'2.2\' stroke-linecap=\'round\' stroke-linejoin=\'round\'%3E%3Ccircle cx=\'11\' cy=\'11\' r=\'7\'/%3E%3Cline x1=\'21\' y1=\'21\' x2=\'16.65\' y2=\'16.65\'/%3E%3C/svg%3E") !important;',
          '  background-repeat: no-repeat !important;',
          '  background-position: center !important;',
          '  background-size: 18px 18px !important;',
          '}',
          'html[data-oc-auto-dark="1"] li.b_no,',
          'html[data-oc-auto-dark="1"] .b_no {',
          '  background-color: transparent !important;',
          '  color: #e5e5ea !important;',
          '}',
          'html[data-oc-auto-dark="1"] .oc-bing-empty-chip {',
          '  background-color: #2c2c2e !important;',
          '  color: #64a8ff !important;',
          '  border-color: rgba(255, 255, 255, 0.16) !important;',
          '}'
        ].join('\n');
        (doc.head || root).appendChild(style);
      }
      root.setAttribute('data-oc-auto-dark', '1');
      darkenLightSurfaces();
    }

    function applyNow() {
      notifyMqls();
      var handledBySite = notifyOpenCelstSite();
      syncRootColorScheme();
      if (!handledBySite) {
        syncStyleSheets(isDark);
      }
      var curHref = String((window.location && window.location.href) || '');
      if (isDark && !handledBySite) {
        var root = document && document.documentElement;
        if (root && root.getAttribute('data-oc-auto-dark') === '1' && window.__ocAutoDarkUrl === curHref) {
          darkenLightSurfaces();
        } else {
          var stillLight = isPageStillLight();
          setAutoDark(stillLight);
          if (stillLight) {
            window.__ocAutoDarkUrl = curHref;
          }
        }
      } else {
        setAutoDark(false);
      }
    }

    applyNow();

    if (document.readyState === 'loading' && typeof document.addEventListener === 'function') {
      document.addEventListener('DOMContentLoaded', function() {
        if (window.__ocHostThemeGen === gen) {
          applyNow();
        }
      }, { once: true });
    }
    if (typeof setTimeout === 'function') {
      setTimeout(function() {
        if (window.__ocHostThemeGen === gen) {
          applyNow();
        }
      }, 250);
      setTimeout(function() {
        if (window.__ocHostThemeGen === gen) {
          applyNow();
        }
      }, 800);
    }
  } catch (e) {}
''';
