import 'dart:async';
import 'dart:convert';

import 'package:flutter/foundation.dart';
import 'package:http/http.dart' as http;

import '../models/video_source.dart';
import 'video_cache.dart';

class ResolvedVideoClip {
  final String uri;
  final String? fallbackUri;
  final String? posterUrl;
  final String kind; // 'video' | 'image'
  final String? title;
  final int startMs;
  final int endMs;
  final bool isLocalCache;

  const ResolvedVideoClip({
    required this.uri,
    this.fallbackUri,
    this.posterUrl,
    this.kind = 'video',
    this.title,
    required this.startMs,
    required this.endMs,
    this.isLocalCache = false,
  });

  bool get isImage => kind == 'image';

  bool get isVimeoEmbed =>
      kind == 'vimeo_embed' || VideoClipSegment.isVimeoPlayerUrl(uri);
}

class ResolvedVideoStream {
  final VideoProvider provider;
  final VideoPlaybackMode mode;
  final bool hasAudioTrack;
  final String? uri;
  final List<String> backupUris;
  final String? embedUrl;
  final Map<String, String> httpHeaders;
  final bool isLocalCache;
  final bool noReferrer;
  final int? durationMs;
  final List<ResolvedVideoClip> clips;

  const ResolvedVideoStream({
    required this.provider,
    required this.mode,
    this.hasAudioTrack = true,
    this.uri,
    this.backupUris = const [],
    this.embedUrl,
    this.httpHeaders = const {},
    this.isLocalCache = false,
    this.noReferrer = false,
    this.durationMs,
    this.clips = const [],
  });
}

/// Unified client-side video stream resolver:
/// - **Bilibili**: Native checks local LRU cache -> memory TTL -> direct Bilibili playurl API
///   -> VPS JSON resolver fallback -> source.url fallback, then background-caches locally.
///   Web ensures `<meta name="referrer" content="no-referrer">` -> VPS JSON resolver
///   -> source.url fallback (zero video bytes proxied through VPS).
/// - **Coverr / Pixabay / Wikimedia (`clipPlaylist`)**: resolves clip URLs directly
///   (Native caches video clips in background; Web streams directly).
/// - **YouTube**: returns compliant `youtube-nocookie.com` IFrame API embed URL (never cached).
/// - **DirectUrl**: passes through URL and reuses `ClientVideoCache`.
class VideoSourceResolver {
  static const String _envBackendBaseUrl = String.fromEnvironment(
    'AI_API_BASE_URL',
  );
  static String get defaultBackendBaseUrl {
    final env = _envBackendBaseUrl.trim();
    return env.isNotEmpty ? env : 'https://api.opencelst.cv';
  }
  static const String bilibiliReferer = 'https://www.bilibili.com/';
  static const String defaultUserAgent =
      'Mozilla/5.0 (Windows NT 10.0; Win64; x64) '
      'AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36';

  final String backendBaseUrl;
  final http.Client _client;
  final bool _ownsClient;

  VideoSourceResolver({
    String? backendBaseUrl,
    http.Client? httpClient,
  })  : backendBaseUrl = _trimTrailingSlash(
          (backendBaseUrl ?? defaultBackendBaseUrl).trim(),
        ),
        _client = httpClient ?? http.Client(),
        _ownsClient = httpClient == null;

  static String _trimTrailingSlash(String s) =>
      s.endsWith('/') ? s.substring(0, s.length - 1) : s;

  void dispose() {
    if (_ownsClient) {
      _client.close();
    }
  }

  Future<ResolvedVideoStream> resolve(
    PartAVideoSource source, {
    bool forceRefresh = false,
  }) async {
    return switch (source.mode) {
      VideoPlaybackMode.youtubeEmbed => _resolveYouTube(source),
      VideoPlaybackMode.vimeoEmbed => _resolveVimeo(source),
      VideoPlaybackMode.clipPlaylist => _resolveClipPlaylist(source),
      VideoPlaybackMode.singleStream => switch (source.provider) {
          VideoProvider.bilibili =>
            _resolveBilibili(source, forceRefresh: forceRefresh),
          VideoProvider.youtube => _resolveYouTube(source),
          VideoProvider.vimeo => ((source.url ?? '').trim().isEmpty ||
                  VideoClipSegment.isVimeoPlayerUrl(source.url ?? ''))
              ? _resolveVimeo(source)
              : _resolveDirectUrl(source),
          _ => _resolveDirectUrl(source),
        },
    };
  }

  Future<ResolvedVideoStream> _resolveYouTube(PartAVideoSource source) async {
    final id = (source.youtubeId ?? '').trim();
    if (id.isEmpty && (source.embedUrl?.trim().isEmpty ?? true)) {
      throw const FormatException('YouTube 视频源缺少 youtubeId');
    }
    final params = <String, String>{
      'enablejsapi': '1',
      'controls': '0',
      'modestbranding': '1',
      'rel': '0',
      'playsinline': '1',
      'cc_load_policy': '0',
      'iv_load_policy': '3',
    };
    if (kIsWeb) {
      try {
        final origin = Uri.base.origin;
        if (origin.startsWith('http://') || origin.startsWith('https://')) {
          params['origin'] = origin;
        }
      } catch (_) {}
    }
    final embedUrl = id.isNotEmpty
        ? Uri.https(
            'www.youtube-nocookie.com',
            '/embed/$id',
            params,
          ).toString()
        : source.embedUrl!.trim();

    // Strictly never cache YouTube video streams locally (ToS compliance).
    return ResolvedVideoStream(
      provider: VideoProvider.youtube,
      mode: VideoPlaybackMode.youtubeEmbed,
      hasAudioTrack: source.hasAudioTrack,
      embedUrl: embedUrl,
      durationMs: source.durationMs,
      isLocalCache: false,
    );
  }

  Future<ResolvedVideoStream> _resolveVimeo(PartAVideoSource source) async {
    final rawEmbed = (source.embedUrl ?? source.url ?? '').trim();
    var id = (source.vimeoId ?? '').trim();
    String? hashParam;
    if (rawEmbed.isNotEmpty) {
      final parsed = Uri.tryParse(rawEmbed);
      if (parsed != null && parsed.host.toLowerCase() == 'player.vimeo.com') {
        final match = RegExp(r'^/video/(\d+)/?$').firstMatch(parsed.path);
        if (match != null && id.isEmpty) {
          id = match.group(1)!;
        }
        final h = parsed.queryParameters['h']?.trim();
        if (h != null && h.isNotEmpty) {
          hashParam = h;
        }
      }
    }
    if (id.isEmpty && rawEmbed.isEmpty) {
      throw const FormatException('Vimeo 视频源缺少 vimeoId 或 embedUrl');
    }
    final params = <String, String>{
      if (hashParam != null) 'h': hashParam,
      'dnt': '1',
      'autopause': '0',
      'controls': '0',
      'api': '1',
    };
    final embedUrl = id.isNotEmpty
        ? Uri.https('player.vimeo.com', '/video/$id', params).toString()
        : rawEmbed;

    // Never cache Vimeo HTML player embeds locally.
    return ResolvedVideoStream(
      provider: VideoProvider.vimeo,
      mode: VideoPlaybackMode.vimeoEmbed,
      hasAudioTrack: source.hasAudioTrack,
      embedUrl: embedUrl,
      durationMs: source.durationMs,
      isLocalCache: false,
    );
  }

  Future<ResolvedVideoStream> _resolveDirectUrl(PartAVideoSource source) async {
    final rawUrl = (source.url ?? '').trim();
    if (rawUrl.isEmpty) {
      throw const FormatException('视频源缺少播放地址 url');
    }
    final cacheKey = source.effectiveCacheKey;
    if (!kIsWeb && rawUrl.startsWith('http')) {
      var cachedPath = await ClientVideoCache.getCachedPath(cacheKey);
      cachedPath ??= await ClientVideoCache.waitForInFlight(cacheKey);
      if (cachedPath != null) {
        return ResolvedVideoStream(
          provider: source.provider,
          mode: VideoPlaybackMode.singleStream,
          hasAudioTrack: source.hasAudioTrack,
          uri: cachedPath,
          backupUris: source.backupUrls,
          isLocalCache: true,
          durationMs: source.durationMs,
        );
      }
      unawaited(
        ClientVideoCache.cacheRemoteStream(
          cacheKey: cacheKey,
          url: rawUrl,
        ),
      );
    }
    return ResolvedVideoStream(
      provider: source.provider,
      mode: VideoPlaybackMode.singleStream,
      hasAudioTrack: source.hasAudioTrack,
      uri: rawUrl,
      backupUris: source.backupUrls,
      durationMs: source.durationMs,
    );
  }

  static String clipCacheKey(VideoClipSegment clip) {
    final uri = clip.url.trim();
    return 'clip_${clip.provider}_${clip.assetId ?? uri.hashCode}';
  }

  /// Sequentially warms native cache for Part A `clipPlaylist` clips so startup never splits bandwidth.
  static Future<void> prefetchPartAClips(PartAVideoSource source) async {
    if (kIsWeb || source.mode != VideoPlaybackMode.clipPlaylist) return;
    for (final clip in source.clips) {
      if (clip.isImage || clip.isVimeoEmbed) continue;
      final uri = clip.url.trim();
      if (!uri.startsWith('http')) continue;
      try {
        await ClientVideoCache.cacheRemoteStream(
          cacheKey: clipCacheKey(clip),
          url: uri,
        );
      } catch (_) {}
    }
  }

  /// Warms native cache for Part A videos (`clipPlaylist` clips or `singleStream` direct URLs).
  static Future<void> prefetchPartAVideo(PartAVideoSource source) async {
    if (kIsWeb) return;
    if (source.mode == VideoPlaybackMode.clipPlaylist) {
      await prefetchPartAClips(source);
      return;
    }
    if (source.mode == VideoPlaybackMode.singleStream &&
        (source.provider == VideoProvider.directUrl ||
            source.provider == VideoProvider.r2)) {
      final cacheKey = source.effectiveCacheKey;
      final candidates = <String>[
        if ((source.url ?? '').trim().isNotEmpty) source.url!.trim(),
        ...source.backupUrls.map((u) => u.trim()).where((u) => u.isNotEmpty),
      ];
      for (final uri in candidates) {
        if (!uri.startsWith('http')) continue;
        try {
          final cached = await ClientVideoCache.cacheRemoteStream(
            cacheKey: cacheKey,
            url: uri,
          );
          if (cached != null) return;
        } catch (_) {}
      }
    }
  }

  Future<ResolvedVideoStream> _resolveClipPlaylist(
    PartAVideoSource source,
  ) async {
    final resolvedClips = <ResolvedVideoClip>[];
    for (var i = 0; i < source.clips.length; i++) {
      final clip = source.clips[i];
      var uri = clip.url.trim();
      var isLocal = false;
      if (!kIsWeb && !clip.isImage && !clip.isVimeoEmbed && uri.startsWith('http')) {
        final cached = await ClientVideoCache.getCachedPath(clipCacheKey(clip));
        if (cached != null) {
          uri = cached;
          isLocal = true;
        }
      }
      resolvedClips.add(
        ResolvedVideoClip(
          uri: uri,
          fallbackUri: clip.fallbackUrl,
          posterUrl: clip.posterUrl,
          kind: clip.kind,
          title: clip.title,
          startMs: clip.startMs,
          endMs: clip.endMs,
          isLocalCache: isLocal,
        ),
      );
    }

    return ResolvedVideoStream(
      provider: source.provider,
      mode: VideoPlaybackMode.clipPlaylist,
      hasAudioTrack: false,
      durationMs: source.durationMs,
      clips: resolvedClips,
    );
  }

  /// Resolves direct MP4/WebM fallback clips from backend metadata API when a
  /// `vimeo_embed` fails to load or is unsupported on the current platform.
  Future<List<ResolvedVideoClip>> resolveDirectFallbackClips({
    String query = 'nature',
    int totalDurationMs = 60000,
  }) async {
    if (backendBaseUrl.isEmpty) return const [];
    final tokens = <String>[];
    final seenTokens = <String>{};
    for (final m in RegExp(r'[A-Za-z]{3,}').allMatches(query)) {
      final w = m.group(0)!.toLowerCase();
      if (seenTokens.add(w)) {
        tokens.add(w);
        if (tokens.length >= 3) break;
      }
    }
    final cleanQuery = tokens.isNotEmpty ? tokens.join(' ') : 'nature';
    final safeTotalMs = totalDurationMs > 0 ? totalDurationMs : 60000;

    for (final provider in const ['coverr', 'europeana', 'wikimedia']) {
      try {
        final uri = Uri.parse('$backendBaseUrl/api/video/resolve').replace(
          queryParameters: {
            'provider': provider,
            'query': cleanQuery,
            'count': '4',
            'min_duration': '10',
          },
        );
        final resp = await _client.get(uri).timeout(const Duration(seconds: 8));
        if (resp.statusCode != 200) continue;
        final decoded = jsonDecode(utf8.decode(resp.bodyBytes));
        if (decoded is! Map<String, dynamic>) continue;
        final rawClips = decoded['clips'] as List<dynamic>? ?? const [];
        final candidates = <Map<String, dynamic>>[];
        for (final item in rawClips) {
          if (item is! Map) continue;
          final map = item.map((k, v) => MapEntry(k.toString(), v));
          final rawUrl = (map['url'] as String? ?? '').trim();
          final kind = (map['kind'] as String? ?? 'video').trim().toLowerCase();
          if (!rawUrl.startsWith('http://') && !rawUrl.startsWith('https://')) {
            continue;
          }
          if (kind == 'image' ||
              kind == 'vimeo_embed' ||
              VideoClipSegment.isVimeoPlayerUrl(rawUrl)) {
            continue;
          }
          candidates.add(map);
        }
        if (candidates.isEmpty) continue;

        final weights = candidates
            .map((c) {
              final d = (c['durationSec'] as num?)?.toDouble() ?? 0.0;
              return d > 0 ? d : 15.0;
            })
            .toList();
        final weightSum = weights.fold<double>(0.0, (a, b) => a + b);
        final totalWeight = weightSum > 0 ? weightSum : candidates.length.toDouble();

        final result = <ResolvedVideoClip>[];
        var cursorMs = 0;
        for (var i = 0; i < candidates.length; i++) {
          final c = candidates[i];
          final endMs = (i == candidates.length - 1)
              ? safeTotalMs
              : (cursorMs + (safeTotalMs * (weights[i] / totalWeight)).round())
                  .clamp(cursorMs + 1, safeTotalMs - (candidates.length - 1 - i));
          var clipUri = (c['url'] as String).trim();
          var isLocal = false;
          if (!kIsWeb && clipUri.startsWith('http')) {
            final assetId = (c['assetId'] as String?)?.trim();
            final prov = (c['provider'] as String? ?? provider).trim();
            final key = 'clip_${prov}_${assetId ?? clipUri.hashCode}';
            final cached = await ClientVideoCache.getCachedPath(key);
            if (cached != null) {
              clipUri = cached;
              isLocal = true;
            }
          }
          result.add(
            ResolvedVideoClip(
              uri: clipUri,
              fallbackUri: (c['fallbackUrl'] as String?)?.trim(),
              posterUrl: (c['posterUrl'] as String?)?.trim(),
              kind: 'video',
              title: (c['title'] as String?)?.trim(),
              startMs: cursorMs,
              endMs: endMs,
              isLocalCache: isLocal,
            ),
          );
          cursorMs = endMs;
        }
        if (result.isNotEmpty) return result;
      } catch (_) {
        continue;
      }
    }
    return const [];
  }

  Future<ResolvedVideoStream> _resolveBilibili(
    PartAVideoSource source, {
    bool forceRefresh = false,
  }) async {
    final bvid = (source.bvid ?? '').trim();
    if (bvid.isEmpty) {
      if ((source.url ?? '').trim().isNotEmpty) {
        return _resolveDirectUrl(source);
      }
      throw const FormatException('B站视频源缺少 bvid');
    }

    final cacheKey = source.effectiveCacheKey;
    final biliHeaders = <String, String>{
      'Referer': bilibiliReferer,
      'User-Agent': defaultUserAgent,
    };

    // 1) Native local file cache hit -> instant zero-network playback
    if (!kIsWeb && !forceRefresh) {
      final cachedPath = await ClientVideoCache.getCachedPath(cacheKey);
      if (cachedPath != null) {
        return ResolvedVideoStream(
          provider: VideoProvider.bilibili,
          mode: VideoPlaybackMode.singleStream,
          hasAudioTrack: true,
          uri: cachedPath,
          isLocalCache: true,
          durationMs: source.durationMs,
        );
      }
    }

    // 2) Web requires `<meta name="referrer" content="no-referrer">` so B站 CDN returns 206
    if (kIsWeb) {
      ensureNoReferrerMeta();
    }

    // 3) Memory TTL cache hit
    if (!forceRefresh) {
      final mem = ClientVideoCache.getUrlEntry(cacheKey);
      if (mem != null) {
        if (!kIsWeb) {
          unawaited(
            ClientVideoCache.cacheRemoteStream(
              cacheKey: cacheKey,
              url: mem.url,
              headers: mem.httpHeaders.isNotEmpty ? mem.httpHeaders : biliHeaders,
            ),
          );
        }
        return ResolvedVideoStream(
          provider: VideoProvider.bilibili,
          mode: VideoPlaybackMode.singleStream,
          hasAudioTrack: true,
          uri: mem.url,
          backupUris: mem.backupUrls,
          httpHeaders: kIsWeb ? const {} : (mem.httpHeaders.isNotEmpty ? mem.httpHeaders : biliHeaders),
          noReferrer: kIsWeb || mem.noReferrer,
          durationMs: mem.durationMs ?? source.durationMs,
        );
      }
    }

    CachedUrlEntry? resolved;

    // 4) Native: try direct Bilibili API first (closest domestic CDN node)
    if (!kIsWeb) {
      resolved = await _tryBilibiliDirectApi(
        bvid: bvid,
        cid: source.cid,
        page: source.page,
        headers: biliHeaders,
      );
    }

    // 5) Web primary / Native fallback: stateless VPS JSON resolver (zero video proxying)
    if (resolved == null && backendBaseUrl.isNotEmpty) {
      resolved = await _tryBackendResolver(
        bvid: bvid,
        cid: source.cid,
        page: source.page,
      );
    }

    if (resolved != null) {
      ClientVideoCache.putUrlEntry(cacheKey, resolved);
      if (!kIsWeb) {
        unawaited(
          ClientVideoCache.cacheRemoteStream(
            cacheKey: cacheKey,
            url: resolved.url,
            headers:
                resolved.httpHeaders.isNotEmpty ? resolved.httpHeaders : biliHeaders,
          ),
        );
      }
      return ResolvedVideoStream(
        provider: VideoProvider.bilibili,
        mode: VideoPlaybackMode.singleStream,
        hasAudioTrack: true,
        uri: resolved.url,
        backupUris: resolved.backupUrls,
        httpHeaders: kIsWeb
            ? const {}
            : (resolved.httpHeaders.isNotEmpty
                ? resolved.httpHeaders
                : biliHeaders),
        noReferrer: kIsWeb || resolved.noReferrer,
        durationMs: resolved.durationMs ?? source.durationMs,
      );
    }

    // 6) Final fallback: optional direct url stored on source (e.g. legacy release mirror)
    final fallbackUrl = (source.url ?? '').trim();
    if (fallbackUrl.isNotEmpty) {
      return _resolveDirectUrl(
        PartAVideoSource.directUrl(
          url: fallbackUrl,
          durationMs: source.durationMs,
          cacheKey: '${cacheKey}_fallback',
          window: source.window,
        ),
      );
    }

    throw StateError('无法解析 B站视频直链 ($bvid)');
  }

  Future<CachedUrlEntry?> _tryBilibiliDirectApi({
    required String bvid,
    int? cid,
    required int page,
    required Map<String, String> headers,
  }) async {
    try {
      var targetCid = cid ?? 0;
      if (targetCid <= 0) {
        final plUri = Uri.https(
          'api.bilibili.com',
          '/x/player/pagelist',
          {'bvid': bvid},
        );
        final plResp = await _client
            .get(plUri, headers: headers)
            .timeout(const Duration(seconds: 8));
        if (plResp.statusCode != 200) return null;
        final plJson =
            jsonDecode(utf8.decode(plResp.bodyBytes)) as Map<String, dynamic>;
        final pages = plJson['data'] as List<dynamic>? ?? const [];
        if (pages.isEmpty) return null;
        final idx = (page - 1).clamp(0, pages.length - 1);
        targetCid =
            ((pages[idx] as Map<String, dynamic>)['cid'] as num?)?.toInt() ?? 0;
        if (targetCid <= 0) return null;
      }

      final uri = Uri.https(
        'api.bilibili.com',
        '/x/player/playurl',
        {
          'bvid': bvid,
          'cid': '$targetCid',
          'qn': '64',
          'fnval': '1',
          'platform': 'html5',
          'high_quality': '1',
        },
      );
      final resp = await _client
          .get(uri, headers: headers)
          .timeout(const Duration(seconds: 10));
      if (resp.statusCode != 200) return null;
      final body =
          jsonDecode(utf8.decode(resp.bodyBytes)) as Map<String, dynamic>;
      if ((body['code'] as num?)?.toInt() != 0) return null;
      final data = body['data'] as Map<String, dynamic>?;
      final durlList = data?['durl'] as List<dynamic>? ?? const [];
      if (durlList.isEmpty) return null;
      final first = durlList.first as Map<String, dynamic>;
      final url = (first['url'] as String? ?? '').trim();
      if (url.isEmpty) return null;
      final backups = (first['backup_url'] as List<dynamic>? ?? const [])
          .map((e) => e.toString().trim())
          .where((e) => e.isNotEmpty && e != url)
          .toList();
      final durMs = (data?['timelength'] as num?)?.toInt() ??
          (first['length'] as num?)?.toInt();

      return CachedUrlEntry(
        url: url,
        backupUrls: backups,
        httpHeaders: headers,
        expiresAt: _extractDeadline(url),
        durationMs: durMs,
        noReferrer: true,
      );
    } catch (_) {
      return null;
    }
  }

  Future<CachedUrlEntry?> _tryBackendResolver({
    required String bvid,
    int? cid,
    required int page,
  }) async {
    try {
      final params = <String, String>{
        'provider': 'bilibili',
        'bvid': bvid,
        'page': '$page',
        'qn': '64',
        if (cid != null && cid > 0) 'cid': '$cid',
      };
      final uri =
          Uri.parse('$backendBaseUrl/api/video/resolve').replace(queryParameters: params);
      final resp = await _client.get(uri).timeout(const Duration(seconds: 12));
      if (resp.statusCode != 200) return null;
      final body =
          jsonDecode(utf8.decode(resp.bodyBytes)) as Map<String, dynamic>;
      final url = (body['url'] as String? ?? '').trim();
      if (url.isEmpty) return null;
      final backups = (body['backupUrls'] as List<dynamic>? ?? const [])
          .map((e) => e.toString().trim())
          .where((e) => e.isNotEmpty && e != url)
          .toList();
      final rawHeaders = body['httpHeaders'] as Map<String, dynamic>? ?? const {};
      final headers = rawHeaders.map((k, v) => MapEntry(k, v.toString()));
      final rawExp = body['expiresAt'] as String?;
      final expiresAt = rawExp != null
          ? (DateTime.tryParse(rawExp) ?? _extractDeadline(url))
          : _extractDeadline(url);
      return CachedUrlEntry(
        url: url,
        backupUrls: backups,
        httpHeaders: headers,
        expiresAt: expiresAt,
        durationMs: (body['durationMs'] as num?)?.toInt(),
        noReferrer: body['noReferrer'] as bool? ?? true,
      );
    } catch (_) {
      return null;
    }
  }

  static DateTime _extractDeadline(String url) {
    try {
      final raw = Uri.tryParse(url)?.queryParameters['deadline'];
      if (raw != null) {
        final epochSec = int.tryParse(raw);
        if (epochSec != null && epochSec > 0) {
          return DateTime.fromMillisecondsSinceEpoch(
            epochSec * 1000,
            isUtc: true,
          );
        }
      }
    } catch (_) {}
    return DateTime.now().toUtc().add(const Duration(minutes: 60));
  }
}
