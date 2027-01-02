enum VideoProvider {
  bilibili('bilibili'),
  youtube('youtube'),
  pexels('pexels'),
  coverr('coverr'),
  vimeo('vimeo'),
  europeana('europeana'),
  pixabay('pixabay'),
  wikimedia('wikimedia'),
  stockPlaylist('stock_playlist'),
  r2('r2'),
  directUrl('direct_url');

  final String wire;
  const VideoProvider(this.wire);

  static VideoProvider fromWire(String? raw) {
    final key = (raw ?? '').trim().toLowerCase();
    for (final v in VideoProvider.values) {
      if (v.wire == key) return v;
    }
    return VideoProvider.directUrl;
  }
}

enum VideoPlaybackMode {
  singleStream('single_stream'),
  clipPlaylist('clip_playlist'),
  youtubeEmbed('youtube_embed'),
  vimeoEmbed('vimeo_embed');

  final String wire;
  const VideoPlaybackMode(this.wire);

  static VideoPlaybackMode fromWire(String? raw) {
    final key = (raw ?? '').trim().toLowerCase();
    for (final v in VideoPlaybackMode.values) {
      if (v.wire == key) return v;
    }
    return VideoPlaybackMode.singleStream;
  }
}

class VideoSegmentWindow {
  final int listenStartMs;
  final int listenEndMs;
  final int recordStartMs;
  final int recordEndMs;

  const VideoSegmentWindow({
    required this.listenStartMs,
    required this.listenEndMs,
    required this.recordStartMs,
    required this.recordEndMs,
  });

  int get listenDurationMs =>
      listenEndMs > listenStartMs ? listenEndMs - listenStartMs : 0;

  int get recordDurationMs =>
      recordEndMs > recordStartMs ? recordEndMs - recordStartMs : 0;

  factory VideoSegmentWindow.fromJson(Map<String, dynamic> j) =>
      VideoSegmentWindow(
        listenStartMs: (j['listenStartMs'] as num?)?.toInt() ?? 0,
        listenEndMs: (j['listenEndMs'] as num?)?.toInt() ?? 0,
        recordStartMs: (j['recordStartMs'] as num?)?.toInt() ?? 0,
        recordEndMs: (j['recordEndMs'] as num?)?.toInt() ?? 0,
      );

  Map<String, dynamic> toJson() => {
        'listenStartMs': listenStartMs,
        'listenEndMs': listenEndMs,
        'recordStartMs': recordStartMs,
        'recordEndMs': recordEndMs,
      };
}

class VideoClipSegment {
  final String url;
  final String? fallbackUrl;
  final String? posterUrl;
  final String kind; // 'video' | 'image'
  final int startMs;
  final int endMs;
  final String provider;
  final String? assetId;
  final String? title;

  const VideoClipSegment({
    required this.url,
    this.fallbackUrl,
    this.posterUrl,
    this.kind = 'video',
    required this.startMs,
    required this.endMs,
    this.provider = 'coverr',
    this.assetId,
    this.title,
  });

  static bool isVimeoPlayerUrl(String raw) {
    final lower = raw.trim().toLowerCase();
    return lower.startsWith('https://player.vimeo.com/video/') ||
        lower.startsWith('http://player.vimeo.com/video/');
  }

  bool get isImage => kind == 'image';

  bool get isVimeoEmbed => kind == 'vimeo_embed' || isVimeoPlayerUrl(url);

  factory VideoClipSegment.fromJson(Map<String, dynamic> j) => VideoClipSegment(
        url: (j['url'] as String? ?? '').trim(),
        fallbackUrl: (j['fallbackUrl'] as String?)?.trim(),
        posterUrl: (j['posterUrl'] as String?)?.trim(),
        kind: (j['kind'] as String? ?? 'video').trim().toLowerCase(),
        startMs: (j['startMs'] as num?)?.toInt() ?? 0,
        endMs: (j['endMs'] as num?)?.toInt() ?? 0,
        provider: (j['provider'] as String? ?? 'coverr').trim(),
        assetId: (j['assetId'] as String?)?.trim(),
        title: (j['title'] as String?)?.trim(),
      );

  Map<String, dynamic> toJson() => {
        'url': url,
        if (fallbackUrl != null && fallbackUrl!.isNotEmpty)
          'fallbackUrl': fallbackUrl,
        if (posterUrl != null && posterUrl!.isNotEmpty) 'posterUrl': posterUrl,
        'kind': kind,
        'startMs': startMs,
        'endMs': endMs,
        'provider': provider,
        if (assetId != null && assetId!.isNotEmpty) 'assetId': assetId,
        if (title != null && title!.isNotEmpty) 'title': title,
      };
}

/// Unified Part A video source descriptor supporting:
/// - Bilibili html5 direct streaming + local cache (`single_stream`)
/// - Pexels / Pixabay / Coverr / Wikimedia HD video playlists (`clip_playlist`)
/// - YouTube nocookie IFrame Player API embed (`youtube_embed`)
/// - Direct MP4 URL (`direct_url`)
class PartAVideoSource {
  final VideoProvider provider;
  final VideoPlaybackMode mode;
  final bool hasAudioTrack;
  final String? bvid;
  final int? cid;
  final int page;
  final String? youtubeId;
  final String? vimeoId;
  final String? url;
  final List<String> backupUrls;
  final String? embedUrl;
  final int? durationMs;
  final String? cacheKey;
  final VideoSegmentWindow? window;
  final List<VideoClipSegment> clips;

  const PartAVideoSource({
    required this.provider,
    required this.mode,
    this.hasAudioTrack = true,
    this.bvid,
    this.cid,
    this.page = 1,
    this.youtubeId,
    this.vimeoId,
    this.url,
    this.backupUrls = const [],
    this.embedUrl,
    this.durationMs,
    this.cacheKey,
    this.window,
    this.clips = const [],
  });

  factory PartAVideoSource.bilibili({
    required String bvid,
    int? cid,
    int page = 1,
    int? durationMs,
    VideoSegmentWindow? window,
  }) =>
      PartAVideoSource(
        provider: VideoProvider.bilibili,
        mode: VideoPlaybackMode.singleStream,
        hasAudioTrack: true,
        bvid: bvid,
        cid: cid,
        page: page,
        durationMs: durationMs,
        cacheKey: 'bili_${bvid}_${cid ?? page}',
        window: window,
      );

  factory PartAVideoSource.youtube({
    required String youtubeId,
    int? durationMs,
    VideoSegmentWindow? window,
  }) =>
      PartAVideoSource(
        provider: VideoProvider.youtube,
        mode: VideoPlaybackMode.youtubeEmbed,
        hasAudioTrack: true,
        youtubeId: youtubeId,
        durationMs: durationMs,
        embedUrl:
            'https://www.youtube-nocookie.com/embed/$youtubeId?enablejsapi=1&controls=0&modestbranding=1&rel=0&playsinline=1&cc_load_policy=0&iv_load_policy=3',
        window: window,
      );

  factory PartAVideoSource.vimeo({
    required String vimeoId,
    String? embedUrl,
    int? durationMs,
    bool hasAudioTrack = false,
    VideoSegmentWindow? window,
  }) =>
      PartAVideoSource(
        provider: VideoProvider.vimeo,
        mode: VideoPlaybackMode.vimeoEmbed,
        hasAudioTrack: hasAudioTrack,
        vimeoId: vimeoId,
        durationMs: durationMs,
        embedUrl: embedUrl ??
            'https://player.vimeo.com/video/$vimeoId?dnt=1&autopause=0&controls=0&api=1',
        window: window,
      );

  factory PartAVideoSource.stockPlaylist({
    required List<VideoClipSegment> clips,
    VideoProvider provider = VideoProvider.stockPlaylist,
    int? durationMs,
  }) =>
      PartAVideoSource(
        provider: provider,
        mode: VideoPlaybackMode.clipPlaylist,
        hasAudioTrack: false,
        durationMs: durationMs,
        clips: clips,
      );

  factory PartAVideoSource.directUrl({
    required String url,
    List<String> backupUrls = const [],
    int? durationMs,
    String? cacheKey,
    VideoSegmentWindow? window,
  }) =>
      PartAVideoSource(
        provider: VideoProvider.directUrl,
        mode: VideoPlaybackMode.singleStream,
        hasAudioTrack: true,
        url: url,
        backupUrls: backupUrls,
        durationMs: durationMs,
        cacheKey: cacheKey,
        window: window,
      );

  String get effectiveCacheKey {
    if (cacheKey != null && cacheKey!.trim().isNotEmpty) {
      return cacheKey!.trim();
    }
    if (provider == VideoProvider.bilibili && bvid != null) {
      return 'bili_${bvid}_${cid ?? page}';
    }
    if (provider == VideoProvider.vimeo && vimeoId != null && vimeoId!.isNotEmpty) {
      return 'vimeo_$vimeoId';
    }
    return '${provider.wire}_${(url ?? youtubeId ?? vimeoId ?? '').hashCode}';
  }

  /// Active clip segment at relative [positionMs] for `clipPlaylist` mode.
  VideoClipSegment? clipAt(int positionMs) {
    if (clips.isEmpty) return null;
    for (final clip in clips) {
      if (positionMs >= clip.startMs && positionMs < clip.endMs) {
        return clip;
      }
    }
    if (positionMs < clips.first.startMs) return clips.first;
    return clips.last;
  }

  factory PartAVideoSource.fromJson(Map<String, dynamic> j) => PartAVideoSource(
        provider: VideoProvider.fromWire(j['provider'] as String?),
        mode: VideoPlaybackMode.fromWire(j['mode'] as String?),
        hasAudioTrack: j['hasAudioTrack'] as bool? ?? true,
        bvid: (j['bvid'] as String?)?.trim(),
        cid: (j['cid'] as num?)?.toInt(),
        page: (j['page'] as num?)?.toInt() ?? 1,
        youtubeId: (j['youtubeId'] as String?)?.trim(),
        vimeoId: (j['vimeoId'] as String?)?.trim(),
        url: (j['url'] as String?)?.trim(),
        backupUrls: (j['backupUrls'] as List<dynamic>? ?? const [])
            .map((e) => e.toString().trim())
            .where((s) => s.isNotEmpty)
            .toList(),
        embedUrl: (j['embedUrl'] as String?)?.trim(),
        durationMs: (j['durationMs'] as num?)?.toInt(),
        cacheKey: (j['cacheKey'] as String?)?.trim(),
        window: j['window'] is Map<String, dynamic>
            ? VideoSegmentWindow.fromJson(j['window'] as Map<String, dynamic>)
            : null,
        clips: (j['clips'] as List<dynamic>? ?? const [])
            .whereType<Map<String, dynamic>>()
            .map(VideoClipSegment.fromJson)
            .where((c) => c.url.isNotEmpty)
            .toList(),
      );

  Map<String, dynamic> toJson() => {
        'provider': provider.wire,
        'mode': mode.wire,
        'hasAudioTrack': hasAudioTrack,
        if (bvid != null && bvid!.isNotEmpty) 'bvid': bvid,
        if (cid != null) 'cid': cid,
        if (page != 1) 'page': page,
        if (youtubeId != null && youtubeId!.isNotEmpty) 'youtubeId': youtubeId,
        if (vimeoId != null && vimeoId!.isNotEmpty) 'vimeoId': vimeoId,
        if (url != null && url!.isNotEmpty) 'url': url,
        if (backupUrls.isNotEmpty) 'backupUrls': backupUrls,
        if (embedUrl != null && embedUrl!.isNotEmpty) 'embedUrl': embedUrl,
        if (durationMs != null) 'durationMs': durationMs,
        if (cacheKey != null && cacheKey!.isNotEmpty) 'cacheKey': cacheKey,
        if (window != null) 'window': window!.toJson(),
        if (clips.isNotEmpty) 'clips': clips.map((c) => c.toJson()).toList(),
      };
}
