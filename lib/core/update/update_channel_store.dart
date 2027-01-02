import 'dart:convert';

import 'package:shared_preferences/shared_preferences.dart';

import '../app_version.dart';

/// Persisted metadata for an installer handed off to an external installer
/// so the next launch can delete it once the upgrade completes (or expires).
class PendingUpdatePackage {
  final String filePath;
  final String targetVersion;
  final int targetBuildNumber;
  final String targetBuildId;
  final int savedAtMs;

  const PendingUpdatePackage({
    required this.filePath,
    this.targetVersion = '',
    this.targetBuildNumber = 0,
    this.targetBuildId = '',
    required this.savedAtMs,
  });

  Map<String, Object?> toJson() => <String, Object?>{
        'file_path': filePath,
        'target_version': targetVersion,
        'target_build_number': targetBuildNumber,
        'target_build_id': targetBuildId,
        'saved_at_ms': savedAtMs,
      };

  static PendingUpdatePackage? fromJson(Map<String, dynamic> json) {
    final filePath = (json['file_path'] ?? '').toString().trim();
    if (filePath.isEmpty) return null;
    final rawBuild = json['target_build_number'];
    final buildNumber = rawBuild is num
        ? rawBuild.toInt()
        : (int.tryParse(rawBuild?.toString() ?? '') ?? 0);
    final rawSavedAt = json['saved_at_ms'];
    final savedAtMs = rawSavedAt is num
        ? rawSavedAt.toInt()
        : (int.tryParse(rawSavedAt?.toString() ?? '') ?? 0);
    return PendingUpdatePackage(
      filePath: filePath,
      targetVersion: (json['target_version'] ?? '').toString().trim(),
      targetBuildNumber: buildNumber,
      targetBuildId: (json['target_build_id'] ?? '').toString().trim(),
      savedAtMs: savedAtMs,
    );
  }

  /// Returns true when the currently running app is already at or newer than
  /// the recorded target package.
  bool isInstalledBy({
    required String currentVersion,
    required int currentBuildNumber,
    required String currentBuildId,
  }) {
    if (parseBuildId(currentBuildId) != null &&
        parseBuildId(targetBuildId) != null) {
      return compareBuildIds(currentBuildId, targetBuildId) >= 0;
    }
    if (parseBuildId(targetBuildId) != null &&
        parseBuildId(currentBuildId) == null &&
        targetBuildNumber <= 0 &&
        currentVersion.trim() == targetVersion.trim()) {
      return false;
    }
    if (targetVersion.isNotEmpty || targetBuildNumber > 0) {
      return compareAppVersions(
            currentVersion: currentVersion,
            currentBuild: currentBuildNumber,
            latestVersion: targetVersion,
            latestBuild: targetBuildNumber,
          ) >=
          0;
    }
    return false;
  }
}

/// Persists the user-selected update channel (`stable` or `preview`),
/// defaulting to the installed build's own channel until changed.
class AppUpdateChannelStore {
  static const String prefsKey = 'app_update_channel_v1';

  const AppUpdateChannelStore._();

  static Future<String> load({
    String defaultChannel = kAppReleaseChannel,
  }) async {
    try {
      final prefs = await SharedPreferences.getInstance();
      final saved = prefs.getString(prefsKey);
      if (saved != null && saved.trim().isNotEmpty) {
        return normalizeReleaseChannel(saved);
      }
    } catch (_) {}
    return normalizeReleaseChannel(defaultChannel);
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
  static const String pendingCleanupKey = 'app_update_pending_cleanup_v1';

  const AppUpdateSettingsStore._();

  static Future<bool> loadAutoUpdateEnabled({
    bool defaultValue = false,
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

  static Future<PendingUpdatePackage?> loadPendingCleanup() async {
    try {
      final prefs = await SharedPreferences.getInstance();
      final raw = prefs.getString(pendingCleanupKey);
      if (raw == null || raw.trim().isEmpty) return null;
      final decoded = jsonDecode(raw);
      if (decoded is Map<String, dynamic>) {
        return PendingUpdatePackage.fromJson(decoded);
      }
      if (decoded is Map) {
        return PendingUpdatePackage.fromJson(
          decoded.map((k, v) => MapEntry(k.toString(), v)),
        );
      }
    } catch (_) {}
    return null;
  }

  static Future<void> savePendingCleanup(PendingUpdatePackage record) async {
    try {
      final prefs = await SharedPreferences.getInstance();
      await prefs.setString(pendingCleanupKey, jsonEncode(record.toJson()));
    } catch (_) {}
  }

  static Future<void> clearPendingCleanup() async {
    try {
      final prefs = await SharedPreferences.getInstance();
      await prefs.remove(pendingCleanupKey);
    } catch (_) {}
  }
}
