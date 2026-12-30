import 'dart:async';

/// Pure in-memory URL TTL cache entry (used across Web / Native / Tests).
class CachedUrlEntry {
  final String url;
  final List<String> backupUrls;
  final Map<String, String> httpHeaders;
  final DateTime expiresAt;
  final int? durationMs;
  final bool noReferrer;

  const CachedUrlEntry({
    required this.url,
    this.backupUrls = const [],
    this.httpHeaders = const {},
    required this.expiresAt,
    this.durationMs,
    this.noReferrer = false,
  });

  bool get isExpired =>
      DateTime.now().isAfter(expiresAt.subtract(const Duration(minutes: 5)));
}

/// Platform-neutral fallback cache (memory TTL only; no disk writes).
class ClientVideoCache {
  static final Map<String, CachedUrlEntry> _urlCache = {};

  static CachedUrlEntry? getUrlEntry(String key) {
    final entry = _urlCache[key];
    if (entry == null) return null;
    if (entry.isExpired) {
      _urlCache.remove(key);
      return null;
    }
    return entry;
  }

  static void putUrlEntry(String key, CachedUrlEntry entry) {
    if (_urlCache.length >= 200) {
      _urlCache.remove(_urlCache.keys.first);
    }
    _urlCache[key] = entry;
  }

  static void clearMemoryCache() => _urlCache.clear();

  static Future<String?> getCachedPath(String cacheKey) async => null;

  static Future<String?> waitForInFlight(
    String cacheKey, {
    Duration timeout = const Duration(milliseconds: 1500),
  }) async =>
      null;

  static Future<String?> cacheRemoteStream({
    required String cacheKey,
    required String url,
    Map<String, String> headers = const {},
    int maxBytes = 250 * 1024 * 1024,
  }) async =>
      null;

  static Future<void> evictIfNeeded({int maxBytes = 250 * 1024 * 1024}) async {}
}

/// No-op on non-web platforms.
void ensureNoReferrerMeta() {}
