import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:shared_preferences/shared_preferences.dart';

import '../../core/theme/theme_sync.dart';
import 'celst_theme.dart';
import 'ios_tokens.dart';

/// Persisted cross-platform theme mode & glass transparency controller.
/// Syncs with `oc-theme` cookie + `localStorage` on Web so opencelst.cv and
/// app.opencelst.cv share the same appearance setting.
class ThemeController extends ChangeNotifier {
  static const String prefsKey = 'opencelst_theme_mode_v1';
  static const String reduceTransparencyPrefsKey =
      'opencelst_reduce_transparency_v1';

  ThemeMode _mode;
  bool _reduceTransparency;
  Brightness? _lastChromeBrightness;

  ThemeController({
    ThemeMode initialMode = ThemeMode.system,
    bool initialReduceTransparency = false,
  })  : _mode = initialMode,
        _reduceTransparency = initialReduceTransparency;

  ThemeMode get mode => _mode;
  bool get reduceTransparency => _reduceTransparency;

  /// Resolves whether frosted glass should render full backdrop blur or reduced tint.
  GlassQuality effectiveGlassQuality(BuildContext context) {
    if (_reduceTransparency) return GlassQuality.reduced;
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

  static ThemeMode decodeMode(String? raw) => switch (raw?.trim().toLowerCase()) {
        'light' => ThemeMode.light,
        'dark' => ThemeMode.dark,
        _ => ThemeMode.system,
      };

  Future<void> load() async {
    var notified = false;
    try {
      final prefs = await SharedPreferences.getInstance();
      final savedReduce = prefs.getBool(reduceTransparencyPrefsKey);
      if (savedReduce != null && savedReduce != _reduceTransparency) {
        _reduceTransparency = savedReduce;
        notified = true;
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

      final saved = prefs.getString(prefsKey);
      if (saved != null && saved.isNotEmpty) {
        final next = decodeMode(saved);
        if (_mode != next) {
          _mode = next;
          notified = true;
        }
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

  Future<void> setReduceTransparency(bool value) async {
    final changed = _reduceTransparency != value;
    _reduceTransparency = value;
    if (changed) {
      notifyListeners();
    }
    try {
      final prefs = await SharedPreferences.getInstance();
      await prefs.setBool(reduceTransparencyPrefsKey, value);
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
