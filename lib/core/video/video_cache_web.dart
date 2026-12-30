import 'dart:async';

import 'package:web/web.dart' as web;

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

/// Web video cache: keeps only lightweight resolved URL TTL metadata in memory.
/// Actual video segments rely on browser HTTP Range caching (no IndexedDB bloat).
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

bool _noReferrerInjected = false;

/// Idempotently injects `<meta name="referrer" content="no-referrer">` into
/// `<head>` so Bilibili CDN returns HTTP 206 instead of 403 on cross-origin playback.
void ensureNoReferrerMeta() {
  if (_noReferrerInjected) return;
  try {
    final head = web.document.head;
    if (head == null) return;
    final existing = head.querySelector('meta[name="referrer"]');
    if (existing != null) {
      existing.setAttribute('content', 'no-referrer');
    } else {
      final meta = web.document.createElement('meta');
      meta.setAttribute('name', 'referrer');
      meta.setAttribute('content', 'no-referrer');
      head.appendChild(meta);
    }
    _noReferrerInjected = true;
  } catch (_) {}
}
