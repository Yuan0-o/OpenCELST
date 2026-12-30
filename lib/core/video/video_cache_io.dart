import 'dart:async';
import 'dart:io';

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

/// Native (Android / iOS / Windows / MacOS / Linux) video cache with:
/// - In-memory TTL cache for resolved direct URLs
/// - 250 MB LRU file cache under system temp (`opencelst_video_cache`)
/// - Atomic `.part` -> `.mp4` writes & in-flight deduplication
class ClientVideoCache {
  static const int defaultMaxBytes = 250 * 1024 * 1024;
  static final Map<String, CachedUrlEntry> _urlCache = {};
  static final Map<String, Future<String?>> _inFlight = {};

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

  static String _safeKey(String raw) =>
      raw.replaceAll(RegExp(r'[^A-Za-z0-9_.-]'), '_');

  static Future<Directory> _cacheDir() async {
    final dir = Directory('${Directory.systemTemp.path}/opencelst_video_cache');
    if (!await dir.exists()) {
      await dir.create(recursive: true);
    }
    return dir;
  }

  static Future<String?> getCachedPath(String cacheKey) async {
    try {
      final dir = await _cacheDir();
      final file = File('${dir.path}/${_safeKey(cacheKey)}.mp4');
      if (!await file.exists()) return null;
      final stat = await file.stat();
      if (stat.size <= 10 * 1024) return null;
      // Touch mtime for LRU tracking
      try {
        await file.setLastModified(DateTime.now());
      } catch (_) {}
      return file.path;
    } catch (_) {
      return null;
    }
  }

  static Future<String?> waitForInFlight(
    String cacheKey, {
    Duration timeout = const Duration(milliseconds: 1500),
  }) async {
    final pending = _inFlight[cacheKey];
    if (pending == null) return null;
    try {
      return await pending.timeout(timeout, onTimeout: () => null);
    } catch (_) {
      return null;
    }
  }

  static Future<String?> cacheRemoteStream({
    required String cacheKey,
    required String url,
    Map<String, String> headers = const {},
    int maxBytes = defaultMaxBytes,
  }) async {
    final existing = await getCachedPath(cacheKey);
    if (existing != null) return existing;

    final pending = _inFlight[cacheKey];
    if (pending != null) return pending;

    final task = _downloadToCache(
      cacheKey: cacheKey,
      url: url,
      headers: headers,
      maxBytes: maxBytes,
    );
    _inFlight[cacheKey] = task;
    try {
      return await task;
    } finally {
      _inFlight.remove(cacheKey);
    }
  }

  static Future<String?> _downloadToCache({
    required String cacheKey,
    required String url,
    required Map<String, String> headers,
    required int maxBytes,
  }) async {
    HttpClient? client;
    File? partFile;
    try {
      final uri = Uri.tryParse(url);
      if (uri == null || !uri.hasScheme) return null;

      final dir = await _cacheDir();
      final safe = _safeKey(cacheKey);
      final target = File('${dir.path}/$safe.mp4');
      partFile = File('${dir.path}/$safe.part');

      client = HttpClient()..connectionTimeout = const Duration(seconds: 12);
      final req = await client.getUrl(uri);
      var hasUa = false;
      headers.forEach((k, v) {
        if (k.toLowerCase() == 'user-agent') hasUa = true;
        req.headers.set(k, v);
      });
      if (!hasUa) {
        req.headers.set(
          HttpHeaders.userAgentHeader,
          'Mozilla/5.0 (Windows NT 10.0; Win64; x64) '
          'AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36',
        );
      }
      final resp = await req.close().timeout(const Duration(seconds: 45));
      if (resp.statusCode != 200 && resp.statusCode != 206) {
        return null;
      }

      final sink = partFile.openWrite();
      var total = 0;
      await for (final chunk in resp) {
        total += chunk.length;
        if (total > 80 * 1024 * 1024) {
          await sink.close();
          if (await partFile.exists()) await partFile.delete();
          return null;
        }
        sink.add(chunk);
      }
      await sink.flush();
      await sink.close();

      if (total <= 10 * 1024) {
        if (await partFile.exists()) await partFile.delete();
        return null;
      }

      if (await target.exists()) {
        await target.delete();
      }
      await partFile.rename(target.path);
      await evictIfNeeded(maxBytes: maxBytes);
      return target.path;
    } catch (_) {
      try {
        if (partFile != null && await partFile.exists()) {
          await partFile.delete();
        }
      } catch (_) {}
      return null;
    } finally {
      client?.close(force: false);
    }
  }

  static Future<void> evictIfNeeded({int maxBytes = defaultMaxBytes}) async {
    try {
      final dir = await _cacheDir();
      final files = <({File file, int size, DateTime modified})>[];
      var total = 0;
      await for (final entity in dir.list()) {
        if (entity is! File) continue;
        if (entity.path.endsWith('.part')) {
          final st = await entity.stat();
          if (DateTime.now().difference(st.modified).inMinutes > 10) {
            try {
              await entity.delete();
            } catch (_) {}
          }
          continue;
        }
        final st = await entity.stat();
        total += st.size;
        files.add((file: entity, size: st.size, modified: st.modified));
      }
      if (total <= maxBytes) return;
      files.sort((a, b) => a.modified.compareTo(b.modified));
      for (final f in files) {
        if (total <= maxBytes) break;
        try {
          await f.file.delete();
          total -= f.size;
        } catch (_) {}
      }
    } catch (_) {}
  }
}

/// No-op on native platforms.
void ensureNoReferrerMeta() {}
