import 'dart:js_interop';

import 'package:web/web.dart' as web;

const String _kAppThemeKey = 'oc-app-theme';

String? _readLocalStorageTheme() {
  try {
    final v = web.window.localStorage.getItem(_kAppThemeKey);
    if (v == 'dark' || v == 'light') return v;
  } catch (_) {}
  return null;
}

String? readInitialWebThemePreference() {
  return _readLocalStorageTheme();
}

void persistWebThemePreference(String mode) {
  if (mode == 'dark' || mode == 'light') {
    try {
      web.window.localStorage.setItem(_kAppThemeKey, mode);
    } catch (_) {}
  } else if (mode == 'system') {
    try {
      web.window.localStorage.removeItem(_kAppThemeKey);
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
