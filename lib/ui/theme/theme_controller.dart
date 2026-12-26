import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:shared_preferences/shared_preferences.dart';

import '../../core/theme/theme_sync.dart';
import 'celst_theme.dart';

/// Persisted cross-platform theme mode controller (System / Light / Dark).
/// Syncs with `oc-theme` cookie + `localStorage` on Web so opencelst.cv and
/// app.opencelst.cv share the same appearance setting.
class ThemeController extends ChangeNotifier {
  static const String prefsKey = 'opencelst_theme_mode_v1';

  ThemeMode _mode;
  Brightness? _lastChromeBrightness;

  ThemeController({ThemeMode initialMode = ThemeMode.system})
      : _mode = initialMode;

  ThemeMode get mode => _mode;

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
    try {
      final webPref = readInitialWebThemePreference();
      if (webPref != null) {
        final next = decodeMode(webPref);
        if (_mode != next) {
          _mode = next;
          notifyListeners();
        }
        try {
          final prefs = await SharedPreferences.getInstance();
          await prefs.setString(prefsKey, encodeMode(next));
        } catch (_) {}
        return;
      }
    } catch (_) {}

    try {
      final prefs = await SharedPreferences.getInstance();
      final saved = prefs.getString(prefsKey);
      if (saved != null && saved.isNotEmpty) {
        final next = decodeMode(saved);
        if (_mode != next) {
          _mode = next;
          notifyListeners();
        }
      }
    } catch (_) {}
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
