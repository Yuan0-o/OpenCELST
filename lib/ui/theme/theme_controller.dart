import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:shared_preferences/shared_preferences.dart';

import '../../core/theme/theme_sync.dart';
import 'celst_theme.dart';
import 'ios_tokens.dart';

/// Persisted cross-platform theme mode controller.
/// On Web, `app.opencelst.cv` persists its own origin-local appearance
/// (`oc-app-theme` in `localStorage`) independent of `opencelst.cv` and other
/// static subdomains.
///
/// Glass transparency follows OS accessibility settings (`highContrast` /
/// `prefers-reduced-transparency`) automatically without an in-app switch.
class ThemeController extends ChangeNotifier {
  static const String prefsKey = 'opencelst_theme_mode_v1';
  static const String legacyReduceTransparencyPrefsKey =
      'opencelst_reduce_transparency_v1';

  ThemeMode _mode;
  Brightness? _lastChromeBrightness;

  ThemeController({
    ThemeMode initialMode = ThemeMode.system,
  }) : _mode = initialMode;

  ThemeMode get mode => _mode;

  /// Resolves whether frosted glass should render full backdrop blur or reduced tint
  /// strictly following OS-level accessibility preferences.
  GlassQuality effectiveGlassQuality(BuildContext context) {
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
      // Actively clear legacy in-app reduce-transparency flag so existing users
      // are never locked in low-transparency mode after the toggle was removed.
      try {
        await prefs.remove(legacyReduceTransparencyPrefsKey);
      } catch (_) {}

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
