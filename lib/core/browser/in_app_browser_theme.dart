/// Pure-Dart JavaScript generator that synchronizes embedded WebView pages
/// with OpenCELST's active light/dark theme.
String buildBrowserThemeSyncJs({required bool isDark}) {
  return '(function(){var isDark=${isDark ? 'true' : 'false'};$_browserThemeSyncBody})();';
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
        return;
      }
      if (!existing && typeof doc.createElement === 'function') {
        var style = doc.createElement('style');
        style.id = 'oc-browser-theme-style';
        style.textContent = [
          'html[data-oc-auto-dark="1"] {',
          '  color-scheme: dark !important;',
          '  background-color: #ffffff !important;',
          '  min-height: 100% !important;',
          '  filter: invert(0.94) hue-rotate(180deg) !important;',
          '}',
          'html[data-oc-auto-dark="1"] img,',
          'html[data-oc-auto-dark="1"] video,',
          'html[data-oc-auto-dark="1"] canvas,',
          'html[data-oc-auto-dark="1"] iframe,',
          'html[data-oc-auto-dark="1"] embed,',
          'html[data-oc-auto-dark="1"] object,',
          'html[data-oc-auto-dark="1"] svg image,',
          'html[data-oc-auto-dark="1"] .img_cont,',
          'html[data-oc-auto-dark="1"] #bgDiv {',
          '  filter: invert(1) hue-rotate(180deg) !important;',
          '}',
          'html[data-oc-auto-dark="1"] .img_cont img,',
          'html[data-oc-auto-dark="1"] #bgDiv img {',
          '  filter: none !important;',
          '}'
        ].join('\n');
        (doc.head || root).appendChild(style);
      }
      root.setAttribute('data-oc-auto-dark', '1');
    }

    function applyNow() {
      notifyMqls();
      var handledBySite = notifyOpenCelstSite();
      syncRootColorScheme();
      if (!handledBySite) {
        syncStyleSheets(isDark);
      }
      if (isDark && !handledBySite) {
        setAutoDark(isPageStillLight());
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
