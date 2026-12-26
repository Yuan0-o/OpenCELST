import 'dart:js_interop';

import 'package:web/web.dart' as web;

const String _kThemeKey = 'oc-theme';

bool _isOpenCelstHost() {
  try {
    return RegExp(r'(^|\.)opencelst\.cv$', caseSensitive: false)
        .hasMatch(web.window.location.hostname);
  } catch (_) {
    return false;
  }
}

String _cookieAttrs({required bool withDomain, required int maxAge}) {
  final dom = (withDomain && _isOpenCelstHost()) ? '; domain=.opencelst.cv' : '';
  var sec = '';
  try {
    if (web.window.location.protocol == 'https:') sec = '; Secure';
  } catch (_) {}
  return '$dom; path=/; max-age=$maxAge; SameSite=Lax$sec';
}

String? _readCookieTheme() {
  try {
    final m = RegExp(r'(?:^|;\s*)oc-theme=(dark|light)(?:;|$)')
        .firstMatch(web.document.cookie);
    return m?.group(1);
  } catch (_) {
    return null;
  }
}

String? _readLocalStorageTheme() {
  try {
    final v = web.window.localStorage.getItem(_kThemeKey);
    if (v == 'dark' || v == 'light') return v;
  } catch (_) {}
  return null;
}

void _writeCookieTheme(String mode) {
  try {
    if (mode == 'dark' || mode == 'light') {
      if (_isOpenCelstHost()) {
        web.document.cookie =
            '$_kThemeKey=${_cookieAttrs(withDomain: false, maxAge: 0)}';
        web.document.cookie =
            '$_kThemeKey=$mode${_cookieAttrs(withDomain: true, maxAge: 31536000)}';
      } else {
        web.document.cookie =
            '$_kThemeKey=$mode${_cookieAttrs(withDomain: false, maxAge: 31536000)}';
      }
    } else if (mode == 'system') {
      web.document.cookie =
          '$_kThemeKey=${_cookieAttrs(withDomain: false, maxAge: 0)}';
      if (_isOpenCelstHost()) {
        web.document.cookie =
            '$_kThemeKey=${_cookieAttrs(withDomain: true, maxAge: 0)}';
      }
    }
  } catch (_) {}
}

String? readInitialWebThemePreference() {
  String? urlPref;
  var changed = false;
  var newQuery = '';
  try {
    final search = web.window.location.search;
    if (search.isNotEmpty) {
      final raw = search.startsWith('?') ? search.substring(1) : search;
      final params = Map<String, String>.from(Uri.splitQueryString(raw));
      final t = params['theme']?.toLowerCase();
      if (t == 'dark' || t == 'light' || t == 'system') {
        urlPref = t;
        params.remove('theme');
        changed = true;
      }
      if (params.containsKey('from')) {
        params.remove('from');
        changed = true;
      }
      if (changed) {
        newQuery = Uri(queryParameters: params.isEmpty ? null : params).query;
      }
    }
  } catch (_) {}

  if (urlPref != null) {
    persistWebThemePreference(urlPref);
    if (changed) {
      try {
        final nextUrl =
            '${web.window.location.pathname}${newQuery.isNotEmpty ? '?$newQuery' : ''}${web.window.location.hash}';
        web.window.history.replaceState(web.window.history.state, '', nextUrl);
      } catch (_) {}
    }
    return urlPref;
  }

  final c = _readCookieTheme();
  final s = _readLocalStorageTheme();
  if (c != null) {
    if (s != c) {
      try {
        web.window.localStorage.setItem(_kThemeKey, c);
      } catch (_) {}
    }
    return c;
  }
  if (s != null) {
    _writeCookieTheme(s);
    return s;
  }
  return null;
}

void persistWebThemePreference(String mode) {
  if (mode == 'dark' || mode == 'light') {
    _writeCookieTheme(mode);
    try {
      web.window.localStorage.setItem(_kThemeKey, mode);
    } catch (_) {}
  } else if (mode == 'system') {
    _writeCookieTheme('system');
    try {
      web.window.localStorage.removeItem(_kThemeKey);
    } catch (_) {}
  }
}

void applyWebThemeDocument({required bool isDark}) {
  try {
    final scheme = isDark ? 'dark' : 'light';
    final canvasBg = isDark ? '#000000' : '#F2F2F7';
    final themeColor = isDark ? '#161618' : '#F9F9F9';

    final root = web.document.documentElement;
    root?.setAttribute('data-theme', scheme);
    if (root != null && root.isA<web.HTMLElement>()) {
      final rootStyle = (root as web.HTMLElement).style;
      rootStyle.setProperty('background-color', canvasBg);
      rootStyle.setProperty('color-scheme', scheme);
    }

    final body = web.document.body;
    if (body != null) {
      body.style.setProperty('background-color', canvasBg);
      body.style.setProperty('color-scheme', scheme);
    }

    var colorSchemeMeta = web.document.querySelector('meta[name="color-scheme"]');
    if (colorSchemeMeta == null) {
      colorSchemeMeta = web.document.createElement('meta');
      colorSchemeMeta.setAttribute('name', 'color-scheme');
      web.document.head?.appendChild(colorSchemeMeta);
    }
    colorSchemeMeta.setAttribute('content', scheme);

    var meta = web.document.querySelector('meta[name="theme-color"]');
    if (meta == null) {
      meta = web.document.createElement('meta');
      meta.setAttribute('name', 'theme-color');
      web.document.head?.appendChild(meta);
    }
    meta.setAttribute('content', themeColor);
  } catch (_) {}
}

bool readPrefersReducedTransparency() {
  try {
    return web.window
        .matchMedia('(prefers-reduced-transparency: reduce)')
        .matches;
  } catch (_) {
    return false;
  }
}
