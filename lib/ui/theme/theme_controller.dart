import 'dart:async';
import 'dart:convert';

import 'package:flutter/foundation.dart';
import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:http/http.dart' as http;
import 'package:shared_preferences/shared_preferences.dart';

import '../../core/fonts/glyph_guard.dart';
import '../../core/theme/theme_sync.dart';
import 'celst_theme.dart';
import 'desktop_perf.dart';
import 'featured_theme.dart';
import 'ios_tokens.dart';

/// Persisted cross-platform theme mode controller.
/// On Web, `app.opencelst.cv` persists its own origin-local appearance
/// (`oc-app-theme` in `localStorage`) independent of `opencelst.cv` and other
/// static subdomains.
///
/// Glass transparency follows OS accessibility settings (`highContrast` /
/// `prefers-reduced-transparency`) automatically without an in-app switch.
class ThemeController extends ChangeNotifier {
  static const String prefsKey = 'opencelst_theme_mode';
  static const String featuredEnabledPrefsKey =
      'opencelst_featured_theme_enabled';
  static const String featuredCachePrefsKey = 'opencelst_featured_theme_cache';

  ThemeMode _mode;
  bool _featuredThemeEnabled = true;
  FeaturedThemeConfig? _featuredTheme;
  final http.Client? _httpClient;
  Brightness? _lastChromeBrightness;
  DateTime? _lastFeaturedFetchAt;
  bool _disposed = false;
  Timer? _retryTimer;
  Completer<void>? _retryCompleter;

  Future<bool> _delayBeforeRetry(Duration delay) {
    if (_disposed) return Future<bool>.value(false);
    final completer = Completer<void>();
    _retryCompleter = completer;
    _retryTimer?.cancel();
    _retryTimer = Timer(delay, () {
      _retryTimer = null;
      if (!completer.isCompleted) completer.complete();
    });
    return completer.future.then((_) => !_disposed);
  }

  @override
  void dispose() {
    _disposed = true;
    _retryTimer?.cancel();
    _retryTimer = null;
    final c = _retryCompleter;
    _retryCompleter = null;
    if (c != null && !c.isCompleted) {
      c.complete();
    }
    super.dispose();
  }

  ThemeController({
    ThemeMode initialMode = ThemeMode.system,
    bool initialFeaturedThemeEnabled = true,
    FeaturedThemeConfig? initialFeaturedTheme,
    http.Client? httpClient,
  })  : _mode = initialMode,
        _featuredThemeEnabled = initialFeaturedThemeEnabled,
        _featuredTheme = initialFeaturedTheme,
        _httpClient = httpClient;

  ThemeMode get mode => _mode;
  bool get featuredThemeEnabled => _featuredThemeEnabled;
  FeaturedThemeConfig? get featuredTheme => _featuredTheme;
  FeaturedThemeConfig? get activeFeaturedTheme =>
      _featuredThemeEnabled ? _featuredTheme : null;

  /// Resolves whether frosted glass should render full backdrop blur or reduced tint
  /// strictly following OS-level accessibility preferences.
  GlassQuality effectiveGlassQuality(BuildContext context) {
    if (isLowEffectsDesktop) return GlassQuality.reduced;
    try {
      if (MediaQuery.highContrastOf(context)) return GlassQuality.reduced;
    } catch (_) {}
    try {
      if (readPrefersReducedTransparency()) return GlassQuality.reduced;
    } catch (_) {}
    return GlassQuality.full;
  }

  static String encodeMode(ThemeMode mode) => switch (mode) {
        ThemeMode.light => 'light',
        ThemeMode.dark => 'dark',
        ThemeMode.system => 'system',
      };

  static ThemeMode decodeMode(String? raw) =>
      switch (raw?.trim().toLowerCase()) {
        'light' => ThemeMode.light,
        'dark' => ThemeMode.dark,
        _ => ThemeMode.system,
      };

  Future<void> load() async {
    var notified = false;
    try {
      final prefs = await SharedPreferences.getInstance();

      final savedFeat = prefs.getBool(featuredEnabledPrefsKey);
      if (savedFeat != null && savedFeat != _featuredThemeEnabled) {
        _featuredThemeEnabled = savedFeat;
        notified = true;
      }
      final cachedThemeJson = prefs.getString(featuredCachePrefsKey);
      if (cachedThemeJson != null && cachedThemeJson.isNotEmpty) {
        if (cachedThemeJson == 'none') {
          _featuredTheme = null;
          notified = true;
        } else {
          try {
            final decoded = jsonDecode(cachedThemeJson);
            if (decoded is Map<String, dynamic>) {
              final restored = FeaturedThemeConfig.fromJson(decoded);
              _featuredTheme = restored;
              if (restored != null) {
                unawaited(
                  GlyphGuard.ensure(
                    '${restored.displayLabel} ${restored.name} ${restored.badge}',
                  ),
                );
              }
              notified = true;
            }
          } catch (_) {}
        }
      }

      final webPref = readInitialWebThemePreference();
      if (webPref != null) {
        final next = decodeMode(webPref);
        if (_mode != next) {
          _mode = next;
          notified = true;
        }
        try {
          await prefs.setString(prefsKey, encodeMode(next));
        } catch (_) {}
        if (notified) notifyListeners();
        return;
      }

      if (kIsWeb) {
        if (notified) notifyListeners();
        return;
      }

      final saved = prefs.getString(prefsKey);
      if (saved != null && saved.isNotEmpty) {
        final next = decodeMode(saved);
        if (_mode != next) {
          _mode = next;
          notified = true;
        }
        try {
          persistWebThemePreference(encodeMode(next));
        } catch (_) {}
      }
    } catch (_) {}

    if (notified) notifyListeners();
  }

  Future<void> setFeaturedThemeEnabled(bool enabled) async {
    if (_featuredThemeEnabled == enabled) return;
    _featuredThemeEnabled = enabled;
    notifyListeners();
    try {
      final prefs = await SharedPreferences.getInstance();
      await prefs.setBool(featuredEnabledPrefsKey, enabled);
    } catch (_) {}
  }

  Future<void> refreshFeaturedThemeIfStale(
    String apiBaseUrl, {
    Duration maxAge = const Duration(seconds: 45),
  }) async {
    final last = _lastFeaturedFetchAt;
    if (last != null && DateTime.now().difference(last) < maxAge) return;
    await refreshFeaturedTheme(apiBaseUrl);
  }

  Future<void> refreshFeaturedTheme(
    String apiBaseUrl, {
    int maxAttempts = 1,
    Duration retryDelay = const Duration(seconds: 2),
  }) async {
    final base = apiBaseUrl.trim().replaceAll(RegExp(r'/+$'), '');
    if (base.isEmpty) return;
    final attempts = maxAttempts.clamp(1, 5);
    final uri = Uri.parse('$base/api/theme/featured');
    for (var attempt = 1; attempt <= attempts; attempt++) {
      if (_disposed) return;
      try {
        final future =
            _httpClient != null ? _httpClient.get(uri) : http.get(uri);
        final resp = await future.timeout(const Duration(seconds: 8));
        if (_disposed) return;
        if (resp.statusCode != 200) {
          if (attempt < attempts) {
            if (!await _delayBeforeRetry(retryDelay * attempt)) return;
            continue;
          }
          return;
        }
        final obj = jsonDecode(resp.body);
        if (obj is! Map<String, dynamic>) {
          if (attempt < attempts) {
            if (!await _delayBeforeRetry(retryDelay * attempt)) return;
            continue;
          }
          return;
        }
        final rawTheme = obj['theme'];
        FeaturedThemeConfig? next;
        if (rawTheme is Map<String, dynamic>) {
          next = FeaturedThemeConfig.fromJson(rawTheme);
        } else if (rawTheme == null) {
          next = null;
        } else {
          return;
        }
        _lastFeaturedFetchAt = DateTime.now();
        if (next != null) {
          unawaited(
            GlyphGuard.ensure(
              '${next.displayLabel} ${next.name} ${next.badge}',
            ),
          );
        }
        final prevJson =
            _featuredTheme == null ? 'none' : jsonEncode(_featuredTheme!.toJson());
        final nextJson = next == null ? 'none' : jsonEncode(next.toJson());
        _featuredTheme = next;
        if (!_disposed && prevJson != nextJson) {
          notifyListeners();
        }
        final prefs = await SharedPreferences.getInstance();
        await prefs.setString(featuredCachePrefsKey, nextJson);
        return;
      } catch (_) {
        if (attempt < attempts) {
          if (!await _delayBeforeRetry(retryDelay * attempt)) return;
          continue;
        }
        return;
      }
    }
  }

  Future<void> setMode(ThemeMode next) async {
    final changed = _mode != next;
    _mode = next;
    _lastChromeBrightness = null;
    if (changed) {
      notifyListeners();
    }
    final encoded = encodeMode(next);
    try {
      persistWebThemePreference(encoded);
    } catch (_) {}
    try {
      final prefs = await SharedPreferences.getInstance();
      await prefs.setString(prefsKey, encoded);
    } catch (_) {}
  }

  void syncPlatformChrome(Brightness brightness) {
    if (_lastChromeBrightness == brightness) return;
    _lastChromeBrightness = brightness;
    try {
      applyWebThemeDocument(isDark: brightness == Brightness.dark);
    } catch (_) {}
    try {
      SystemChrome.setSystemUIOverlayStyle(celstSystemUiOverlayStyle(brightness));
    } catch (_) {}
  }
}

/// Provides [ThemeController] to descendant screens, top bars, and dialogs
/// without requiring breaking constructor changes.
class ThemeControllerScope extends InheritedNotifier<ThemeController> {
  const ThemeControllerScope({
    super.key,
    required ThemeController controller,
    required super.child,
  }) : super(notifier: controller);

  static ThemeController? maybeOf(BuildContext context) {
    return context
        .dependOnInheritedWidgetOfExactType<ThemeControllerScope>()
        ?.notifier;
  }
}
