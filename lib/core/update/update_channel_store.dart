import 'package:shared_preferences/shared_preferences.dart';

import '../app_version.dart';

/// Persists the user's selected client update channel (`stable` or `preview`).
class AppUpdateChannelStore {
  static const String prefsKey = 'app_update_channel_v1';

  const AppUpdateChannelStore._();

  static Future<String> load({
    String defaultChannel = kAppReleaseChannel,
  }) async {
    final fallback = normalizeReleaseChannel(defaultChannel);
    try {
      final prefs = await SharedPreferences.getInstance();
      final saved = prefs.getString(prefsKey);
      if (saved == null || saved.trim().isEmpty) {
        return fallback;
      }
      return normalizeReleaseChannel(saved);
    } catch (_) {
      return fallback;
    }
  }

  static Future<void> save(String channel) async {
    try {
      final prefs = await SharedPreferences.getInstance();
      await prefs.setString(prefsKey, normalizeReleaseChannel(channel));
    } catch (_) {}
  }
}

/// Persists user preferences for in-app automatic update checks and Android
/// Shizuku silent installation.
class AppUpdateSettingsStore {
  static const String autoUpdateEnabledKey = 'app_auto_update_enabled_v1';
  static const String shizukuEnabledKey = 'app_update_shizuku_enabled_v1';

  const AppUpdateSettingsStore._();

  static Future<bool> loadAutoUpdateEnabled({
    bool defaultValue = true,
  }) async {
    try {
      final prefs = await SharedPreferences.getInstance();
      return prefs.getBool(autoUpdateEnabledKey) ?? defaultValue;
    } catch (_) {
      return defaultValue;
    }
  }

  static Future<void> saveAutoUpdateEnabled(bool enabled) async {
    try {
      final prefs = await SharedPreferences.getInstance();
      await prefs.setBool(autoUpdateEnabledKey, enabled);
    } catch (_) {}
  }

  static Future<bool> loadShizukuEnabled({
    bool defaultValue = false,
  }) async {
    try {
      final prefs = await SharedPreferences.getInstance();
      return prefs.getBool(shizukuEnabledKey) ?? defaultValue;
    } catch (_) {
      return defaultValue;
    }
  }

  static Future<void> saveShizukuEnabled(bool enabled) async {
    try {
      final prefs = await SharedPreferences.getInstance();
      await prefs.setBool(shizukuEnabledKey, enabled);
    } catch (_) {}
  }
}
