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
