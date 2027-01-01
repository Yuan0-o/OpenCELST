import 'dart:async';

import 'package:flutter/foundation.dart';
import 'package:flutter/material.dart';
import 'package:media_kit/media_kit.dart';
import 'package:media_kit_video/media_kit_video.dart';

import '../../core/audio/boosted_audio_player.dart';
import '../../core/audio/video_source_helper.dart';
import '../../core/audio/volume_curve.dart';
import '../../core/models/celst_paper.dart';
import '../../core/video/mpv_env.dart';
import '../../core/video/video_cache.dart';
import '../../core/video/video_source_resolver.dart';
import '../theme/celst_theme.dart';
import '../theme/ios_tokens.dart';
import 'vimeo_embed_view.dart';
import 'youtube_embed_view.dart';

/// Unified cross-platform Part A video player supporting:
/// 1) `singleStream`: Bilibili html5 direct MP4 (with HTTP headers + backup mirrors + local cache),
///    legacy direct URL, or bundled `videoBytes`.
/// 2) `clipPlaylist`: Pexels / Pixabay / Coverr / Wikimedia muted HD video loop
///    synchronized to `externalAudioBytes` (listen) or a high-precision `Stopwatch` (muted shadowing).
/// 3) `youtubeEmbed`: YouTube nocookie IFrame Player API bridge (`postMessage` control).
///
/// Preserves millisecond-synced subtitle overlay, segment clamping (`startSec`..`endSec`),
/// muted shadowing badge, B站 corner badge, and 6-second remote watchdog.
class PartAVideoPlayer extends StatefulWidget {
  final Uint8List? videoBytes;
  final String? videoUrl;
  final PartAVideoSource? videoSource;
  final Uint8List? externalAudioBytes;
  final String? apiBaseUrl;
  final VideoSourceResolver? resolver;
  final List<SubtitleCue> subtitles;
  final double volume; // 0.0..1.0
  final bool muted;
  final bool playing;
  final ValueListenable<bool>? pauseListenable;
  final double playbackRate;
  final bool showSubtitleOverlay;
  final double? startSec;
  final double? endSec;
  final String? sourceBvid;
  final int? sourcePage;
  final int playToken; // Increment to restart playback from startSec (or 00:00)
  final bool compact;
  final double borderRadius;
  final ValueChanged<int>? onDurationSeconds;
  final ValueChanged<int>? onDurationMs;
  final ValueChanged<int>? onPositionMs;
  final VoidCallback? onPlaybackReady;
  final VoidCallback? onCompleted;
  final VoidCallback? onVideoFailed;

  const PartAVideoPlayer({
    super.key,
    this.videoBytes,
    this.videoUrl,
    this.videoSource,
    this.externalAudioBytes,
    this.apiBaseUrl,
    this.resolver,
    this.subtitles = const [],
    this.volume = 1.0,
    this.muted = false,
    this.playing = true,
    this.pauseListenable,
    this.playbackRate = 1.0,
    this.showSubtitleOverlay = true,
    this.startSec,
    this.endSec,
    this.sourceBvid,
    this.sourcePage,
    this.playToken = 0,
    this.compact = false,
    this.borderRadius = IosRadius.lg,
    this.onDurationSeconds,
    this.onDurationMs,
    this.onPositionMs,
    this.onPlaybackReady,
    this.onCompleted,
    this.onVideoFailed,
  });

  /// Orders clip playback URIs. Callers default to HD-first playback across all
  /// platforms and fall back to lower-resolution URIs only when the HD stream fails.
  static List<String> preferredClipUris(
    ResolvedVideoClip clip, {
    required bool preferLightweight,
  }) {
    final primary = clip.uri.trim();
    final fallback = (clip.fallbackUri ?? '').trim();
    bool isLightweight(String u) {
      final lower = u.toLowerCase();
      return lower.contains('360p') ||
          lower.contains('480p') ||
          lower.contains('540p') ||
          lower.contains('720p') ||
          lower.contains('preview') ||
          lower.contains('small') ||
          lower.contains('sd') ||
          lower.contains('low');
    }

    final ordered = <String>[];
    if (preferLightweight && fallback.isNotEmpty && isLightweight(fallback)) {
      ordered.add(fallback);
      if (primary.isNotEmpty) ordered.add(primary);
    } else {
      if (primary.isNotEmpty) ordered.add(primary);
      if (fallback.isNotEmpty) ordered.add(fallback);
    }

    final deduped = <String>[];
    final seen = <String>{};
    for (final u in ordered) {
      if (seen.add(u)) deduped.add(u);
    }
    return deduped;
  }

  /// Returns true when the lower-resolution fallback stream should be preferred
  /// to avoid stalling (e.g. degraded network or very large Wikimedia 1080p WebM on Web).
  static bool shouldPreferLightweightStream(
    ResolvedVideoClip clip, {
    required bool isWeb,
    required bool networkDegraded,
  }) {
    final fallback = (clip.fallbackUri ?? '').trim();
    if (fallback.isEmpty || fallback == clip.uri.trim()) return false;
    if (networkDegraded) return true;
    final lower = clip.uri.trim().toLowerCase();
    return isWeb &&
        lower.contains('upload.wikimedia.org') &&
        lower.contains('1080p') &&
        lower.endsWith('.webm');
  }

  /// True once duration metadata and decoded video dimensions are available and not buffering.
  static bool isSingleStreamReady({
    required int durationMs,
    required int? width,
    required bool buffering,
  }) =>
      durationMs >= 1000 && (width ?? 0) > 0 && !buffering;

  /// Avoids issuing a redundant seek(0) when the player is already parked at the opening frame.
  static bool needsInitialSeek({
    required int startMs,
    required int currentPositionMs,
  }) =>
      startMs > 0 || currentPositionMs > 50;

  /// Steps down font size so English subtitle text always fits within at most 2 lines.
  static double fitSubtitleFontSize({
    required String text,
    required double maxWidth,
    required double baseFontSize,
    double minFontSize = 9.5,
    double height = 1.28,
    FontWeight fontWeight = FontWeight.w700,
    String fontFamily = 'NotoSansSC',
  }) {
    final clean = text.trim();
    if (clean.isEmpty || maxWidth <= 0) return baseFontSize;
    final safeMin = minFontSize < baseFontSize ? minFontSize : baseFontSize;
    var size = baseFontSize;
    while (size >= safeMin) {
      final tp = TextPainter(
        text: TextSpan(
          text: clean,
          style: TextStyle(
            fontSize: size,
            fontWeight: fontWeight,
            height: height,
            fontFamily: fontFamily,
          ),
        ),
        maxLines: 2,
        textDirection: TextDirection.ltr,
      )..layout(maxWidth: maxWidth);
      if (!tp.didExceedMaxLines) {
        return size;
      }
      size -= 0.5;
    }
    return safeMin;
  }

  @override
  State<PartAVideoPlayer> createState() => _PartAVideoPlayerState();
}

class _PartAVideoPlayerState extends State<PartAVideoPlayer> {
  Player? _player;
  VideoController? _controller;
  final List<Player?> _clipPlayers = [null, null];
  final List<VideoController?> _clipControllers = [null, null];
  final List<StreamSubscription<Duration>?> _clipPosSubs = [null, null];
  final List<StreamSubscription<bool>?> _clipBufSubs = [null, null];
  final List<StreamSubscription<int?>?> _clipWidthSubs = [null, null];
  final List<StreamSubscription<String>?> _clipErrSubs = [null, null];
  final List<int> _slotClipIdx = [-1, -1];
  final List<int> _slotUriAttempt = [0, 0];
  final List<String?> _slotUri = [null, null];
  final List<bool> _slotHasFrame = [false, false];
  final List<bool> _slotBuffering = [false, false];
  final List<bool> _slotPlaying = [false, false];
  int _activeSlot = 0;
  bool _preferLightweightClips = false;
  int _pendingTargetClipIdx = -1;
  DateTime? _activeBufferingSince;
  Timer? _startupGateTimer;
  Timer? _startupFallbackTimer;
  bool _playlistClockStarted = false;

  PreparedVideoSource? _source;
  VideoSourceResolver? _ownedResolver;
  ResolvedVideoStream? _resolved;
  BoostedAudioPlayer? _extAudio;

  StreamSubscription<Duration>? _posSub;
  StreamSubscription<Duration>? _durSub;
  StreamSubscription<bool>? _doneSub;
  StreamSubscription<String>? _errSub;
  StreamSubscription<void>? _extAudioDoneSub;
  Timer? _watchdogTimer;
  Timer? _playlistClockTimer;
  double _playlistElapsedMs = 0;
  DateTime? _lastPlaylistTickAt;

  List<SubtitleCue>? _rawSubtitlesRef;
  List<SubtitleCue> _normalizedSubtitles = const [];

  int _positionMs = 0;
  int _knownTotalVideoMs = 0;
  int _activeBackupIdx = -1;
  int _activeClipIdx = -1;
  int _playlistRunToken = 0;
  final Set<int> _failedClipIndices = {};
  bool _extAudioStarted = false;

  /// Single-flight guard for external-audio starts: `_extAudioStarted`
  /// only flips after several awaits, so a resume landing during an
  /// in-flight start used to issue a second playBytes from the head on
  /// top of the first. Concurrent callers now just mark a pending
  /// re-check instead.
  bool _extAudioStarting = false;
  bool _extAudioStartPending = false;
  bool _durationReported = false;
  bool _readyReported = false;
  bool _completedReported = false;
  bool _completedWhilePaused = false;
  bool _lastEffectivePlaying = true;
  int _playbackSyncGen = 0;
  bool _hasProgressed = false;
  bool _failedReported = false;
  bool _initFailed = false;
  bool _loading = true;
  bool _kenBurnsZoomed = false;
  bool _seekingToStart = false;
  int _singleStreamGen = 0;
  bool _preparingStream = false;
  bool _singleStreamOpened = false;
  bool _vimeoFallbackRequested = false;

  int get _startMs => ((widget.startSec ?? 0) * 1000).round().clamp(0, 3600000);
  int? get _endMs =>
      widget.endSec != null ? (widget.endSec! * 1000).round() : null;

  VideoSourceResolver get _effectiveResolver {
    if (widget.resolver != null) return widget.resolver!;
    return _ownedResolver ??= VideoSourceResolver(backendBaseUrl: widget.apiBaseUrl);
  }

  PartAVideoSource? get _effectiveSource {
    if (widget.videoSource != null) return widget.videoSource;
    final bvid = widget.sourceBvid?.trim() ?? '';
    if (bvid.isNotEmpty) {
      final fallback = widget.videoUrl?.trim();
      return PartAVideoSource(
        provider: VideoProvider.bilibili,
        mode: VideoPlaybackMode.singleStream,
        hasAudioTrack: true,
        bvid: bvid,
        page: widget.sourcePage ?? 1,
        url: (fallback != null && fallback.isNotEmpty) ? fallback : null,
      );
    }
    final url = widget.videoUrl?.trim() ?? '';
    if (url.isNotEmpty) {
      return PartAVideoSource.directUrl(url: url);
    }
    return null;
  }

  bool get _isClipPlaylist =>
      _resolved?.mode == VideoPlaybackMode.clipPlaylist;

  bool get _isYouTubeEmbed =>
      _resolved?.mode == VideoPlaybackMode.youtubeEmbed;

  bool get _isVimeoEmbed =>
      _resolved?.mode == VideoPlaybackMode.vimeoEmbed;

  bool get _isEmbeddedPlayer => _isYouTubeEmbed || _isVimeoEmbed;

  bool get _canUseExternalAudio =>
      _isClipPlaylist || (_isVimeoEmbed && !(_resolved?.hasAudioTrack ?? true));

  bool get _effectivePlaying =>
      widget.playing && !(widget.pauseListenable?.value ?? false);

  void _handleExternalPauseChanged() {
    final shouldPlay = _effectivePlaying;
    if (shouldPlay == _lastEffectivePlaying) return;
    _syncPlaybackRunning(shouldPlay);
  }

  void _syncPlaybackRunning(bool shouldPlay) {
    _lastEffectivePlaying = shouldPlay;
    final syncGen = ++_playbackSyncGen;
    if (!shouldPlay) {
      _watchdogTimer?.cancel();
      _startupGateTimer?.cancel();
      _startupFallbackTimer?.cancel();
      _startupGateTimer = null;
      _startupFallbackTimer = null;
      _lastPlaylistTickAt = null;
      _activeBufferingSince = null;
      if (_isClipPlaylist) {
        for (var s = 0; s < 2; s++) {
          _slotPlaying[s] = false;
          _clipPlayers[s]?.pause();
        }
        unawaited(_extAudio?.pause());
      } else if (!_isEmbeddedPlayer) {
        unawaited(_player?.pause());
      }
      return;
    }

    if (_completedWhilePaused) {
      _completedWhilePaused = false;
      widget.onCompleted?.call();
      return;
    }

    if (_isClipPlaylist) {
      if (_playlistClockStarted) {
        _lastPlaylistTickAt = DateTime.now();
        _slotPlaying[_activeSlot] = true;
        _clipPlayers[_activeSlot]?.play();
        if (!widget.muted) {
          if (_extAudioStarted) {
            unawaited(_extAudio?.resume());
          } else {
            unawaited(_startExternalAudioForClipPlaylist(_playlistRunToken));
          }
        }
      } else if (_resolved != null) {
        final clips = _resolved!.clips;
        if (clips.isEmpty ||
            clips[0].isImage ||
            clips[0].isVimeoEmbed ||
            _slotHasFrame[_activeSlot]) {
          _activateClipPlaylistClock(_playlistRunToken);
        } else {
          final token = _playlistRunToken;
          _slotPlaying[_activeSlot] = true;
          _clipPlayers[_activeSlot]?.play();
          _startupFallbackTimer?.cancel();
          _startupFallbackTimer = Timer(const Duration(milliseconds: 2000), () {
            if (!mounted ||
                token != _playlistRunToken ||
                _playlistClockStarted ||
                !_effectivePlaying) {
              return;
            }
            if (_slotHasFrame[_activeSlot]) {
              _activateClipPlaylistClock(token);
              return;
            }
            if (!_preferLightweightClips &&
                (clips[0].fallbackUri ?? '').trim().isNotEmpty) {
              _preferLightweightClips = true;
              _openClipInSlot(_activeSlot, 0, play: _effectivePlaying, attemptIdx: 0);
            }
          });
          _startupGateTimer?.cancel();
          _startupGateTimer = Timer(const Duration(milliseconds: 3500), () {
            if (!mounted ||
                token != _playlistRunToken ||
                _playlistClockStarted ||
                !_effectivePlaying) {
              return;
            }
            _activateClipPlaylistClock(token);
          });
        }
      }
      return;
    }

    if (!_isEmbeddedPlayer) {
      final player = _player;
      if (player == null) return;
      if (_loading && !_hasProgressed && !_completedReported) {
        _armWatchdog(isRemote: !(_resolved?.isLocalCache ?? true));
      }
      if (_preparingStream) return;
      player.setVolume(_targetVolume()).then((_) async {
        if (mounted &&
            syncGen == _playbackSyncGen &&
            _player == player &&
            _effectivePlaying &&
            !_preparingStream) {
          await player.setRate(widget.playbackRate);
          if (mounted &&
              syncGen == _playbackSyncGen &&
              _player == player &&
              _effectivePlaying &&
              !_preparingStream) {
            await player.play();
          }
        }
      });
    }
  }

  @override
  void initState() {
    super.initState();
    _lastEffectivePlaying = _effectivePlaying;
    widget.pauseListenable?.addListener(_handleExternalPauseChanged);
    _initPipeline();
  }

  double _targetVolume() => widget.muted
      ? 0.0
      : (kIsWeb
          ? (perceptualPlaybackGain(widget.volume) * 100.0).clamp(0.0, 100.0)
          : perceptualMpvVolume(widget.volume));

  void _reportFailure() {
    if (_failedReported) return;
    _failedReported = true;
    _watchdogTimer?.cancel();
    if (mounted) {
      setState(() {
        _loading = false;
        _initFailed = true;
      });
    }
    widget.onVideoFailed?.call();
  }

  void _armWatchdog({required bool isRemote}) {
    _watchdogTimer?.cancel();
    if (!isRemote) return;
    _watchdogTimer = Timer(const Duration(seconds: 15), () {
      if (!mounted || !_effectivePlaying || _hasProgressed || _completedReported) {
        return;
      }
      if (_activeBackupIdx + 1 < (_resolved?.backupUris.length ?? 0)) {
        _tryNextBackupUri();
        return;
      }
      _reportFailure();
    });
  }

  Future<void> _initPipeline() async {
    _vimeoFallbackRequested = false;
    try {
      // 1) Bundled local MP4 bytes always take priority for backward compatibility.
      if (widget.videoBytes != null && widget.videoBytes!.isNotEmpty) {
        final prepared = await prepareVideoSource(bytes: widget.videoBytes);
        if (!mounted) {
          await prepared?.dispose();
          return;
        }
        if (prepared == null) {
          _reportFailure();
          return;
        }
        _source = prepared;
        _resolved = ResolvedVideoStream(
          provider: VideoProvider.directUrl,
          mode: VideoPlaybackMode.singleStream,
          uri: prepared.uri,
          isLocalCache: true,
        );
        await _openSingleStream(prepared.uri, const {}, isRemote: false);
        return;
      }

      // 2) Unified resolution path (Bilibili / Coverr playlist / YouTube / Direct URL).
      final src = _effectiveSource;
      if (src == null) {
        _reportFailure();
        return;
      }
      final resolved = await _effectiveResolver.resolve(src);
      if (!mounted) return;
      _resolved = resolved;

      switch (resolved.mode) {
        case VideoPlaybackMode.youtubeEmbed:
        case VideoPlaybackMode.vimeoEmbed:
          if ((resolved.embedUrl ?? '').isEmpty) {
            _reportFailure();
            return;
          }
          setState(() {
            _loading = false;
            _hasProgressed = true;
          });
          if (resolved.mode == VideoPlaybackMode.vimeoEmbed &&
              !resolved.hasAudioTrack &&
              !widget.muted &&
              widget.externalAudioBytes != null &&
              widget.externalAudioBytes!.isNotEmpty) {
            unawaited(_startExternalAudioForClipPlaylist(_playlistRunToken));
          }
        case VideoPlaybackMode.clipPlaylist:
          await _initClipPlaylist(resolved);
        case VideoPlaybackMode.singleStream:
          final uri = (resolved.uri ?? '').trim();
          if (uri.isEmpty) {
            _reportFailure();
            return;
          }
          await _openSingleStream(
            uri,
            resolved.httpHeaders,
            isRemote: !resolved.isLocalCache && uri.startsWith('http'),
          );
      }
    } catch (_) {
      _reportFailure();
    }
  }

  void _ensureMediaKit() {
    if (_player != null) return;
    final player = Player();
    _player = player;
    _controller = VideoController(player);
  }

  Future<void> _waitForSingleStreamReady(
    Player player,
    int gen, {
    required bool isRemote,
  }) async {
    if (!mounted || _player != player || gen != _singleStreamGen) return;
    bool readyNow() => PartAVideoPlayer.isSingleStreamReady(
          durationMs: player.state.duration.inMilliseconds,
          width: player.state.width,
          buffering: player.state.buffering,
        );

    if (readyNow()) return;

    final completer = Completer<void>();
    void finish() {
      if (!completer.isCompleted) completer.complete();
    }

    final timer = Timer(
      Duration(milliseconds: isRemote ? 4000 : 800),
      finish,
    );
    StreamSubscription<Duration>? durSub;
    StreamSubscription<int?>? widthSub;
    StreamSubscription<bool>? bufSub;
    StreamSubscription<String>? errSub;
    try {
      durSub = player.stream.duration.listen((_) {
        if (readyNow()) finish();
      });
      widthSub = player.stream.width.listen((_) {
        if (readyNow()) finish();
      });
      bufSub = player.stream.buffering.listen((_) {
        if (readyNow()) finish();
      });
      errSub = player.stream.error.listen((msg) {
        if (msg.trim().isNotEmpty) finish();
      });
      await completer.future;
    } finally {
      timer.cancel();
      await durSub?.cancel();
      await widthSub?.cancel();
      await bufSub?.cancel();
      await errSub?.cancel();
    }
  }

  Future<void> _waitForSingleStreamPostSeekSettled(
    Player player,
    int gen, {
    required bool isRemote,
  }) async {
    if (!mounted || _player != player || gen != _singleStreamGen) return;
    // libmpv can emit buffering=true asynchronously right after seek().
    if (!player.state.buffering) {
      await Future<void>.delayed(const Duration(milliseconds: 80));
      if (!mounted || _player != player || gen != _singleStreamGen) return;
      if (!player.state.buffering) return;
    }

    final completer = Completer<void>();
    void finish() {
      if (!completer.isCompleted) completer.complete();
    }

    final timer = Timer(
      Duration(milliseconds: isRemote ? 1800 : 600),
      finish,
    );
    StreamSubscription<bool>? bufSub;
    StreamSubscription<String>? errSub;
    try {
      bufSub = player.stream.buffering.listen((isBuf) {
        if (!isBuf) finish();
      });
      errSub = player.stream.error.listen((msg) {
        if (msg.trim().isNotEmpty) finish();
      });
      if (!player.state.buffering) finish();
      await completer.future;
    } finally {
      timer.cancel();
      await bufSub?.cancel();
      await errSub?.cancel();
    }
  }

  Future<void> _openSingleStream(
    String uri,
    Map<String, String> headers, {
    required bool isRemote,
  }) async {
    _ensureMediaKit();
    final player = _player!;
    final gen = ++_singleStreamGen;
    _preparingStream = true;
    _singleStreamOpened = false;
    _seekingToStart = true;
    _armWatchdog(isRemote: isRemote);

    await _errSub?.cancel();
    await _posSub?.cancel();
    await _durSub?.cancel();
    await _doneSub?.cancel();

    _errSub = player.stream.error.listen((msg) {
      if (!mounted || msg.trim().isEmpty) return;
      if (_activeBackupIdx + 1 < (_resolved?.backupUris.length ?? 0)) {
        _tryNextBackupUri();
        return;
      }
      _reportFailure();
    });

    _posSub = player.stream.position.listen((d) {
      if (!mounted || _preparingStream) return;
      final ms = d.inMilliseconds;
      final endMs = _endMs;
      if (_seekingToStart) {
        if (ms < _startMs - 500 || (endMs != null && endMs > _startMs && ms >= endMs)) {
          return;
        }
        _seekingToStart = false;
      }
      if (ms > 0 && !_hasProgressed) {
        _hasProgressed = true;
        _watchdogTimer?.cancel();
        if (_loading) setState(() => _loading = false);
      }
      if (!_readyReported && (ms > 0 || (ms >= _startMs && _durationReported))) {
        _readyReported = true;
        widget.onPlaybackReady?.call();
      }
      if (endMs != null && endMs > _startMs && ms >= endMs && !_completedReported) {
        _completedReported = true;
        player.pause();
        if (_effectivePlaying) {
          widget.onCompleted?.call();
        } else {
          _completedWhilePaused = true;
        }
        return;
      }
      if ((ms - _positionMs).abs() >= 80) {
        setState(() => _positionMs = ms);
        widget.onPositionMs?.call((ms - _startMs).clamp(0, 3600000));
      }
    });

    _durSub = player.stream.duration.listen((d) {
      if (!mounted || d.inMilliseconds < 1000) return;
      _knownTotalVideoMs = d.inMilliseconds;
      if (_durationReported) return;
      _reportWindowDuration();
    });

    _doneSub = player.stream.completed.listen((done) {
      if (!mounted || !done || _completedReported) return;
      _completedReported = true;
      if (_effectivePlaying) {
        widget.onCompleted?.call();
      } else {
        _completedWhilePaused = true;
      }
    });

    await configureMpvAudioStartGuard(player);
    if (!mounted || _player != player || gen != _singleStreamGen) return;
    await player.setVolume(_targetVolume());
    await player.open(
      Media(uri, httpHeaders: headers),
      play: false,
    );
    if (!mounted || _player != player || gen != _singleStreamGen) return;
    _singleStreamOpened = true;
    await _waitForSingleStreamReady(player, gen, isRemote: isRemote);
    if (!mounted || _player != player || gen != _singleStreamGen) return;
    if (PartAVideoPlayer.needsInitialSeek(
      startMs: _startMs,
      currentPositionMs: player.state.position.inMilliseconds,
    )) {
      try {
        await player.seek(Duration(milliseconds: _startMs));
      } catch (_) {}
      await _waitForSingleStreamPostSeekSettled(player, gen, isRemote: isRemote);
    }
    if (!mounted || _player != player || gen != _singleStreamGen) return;
    await player.setVolume(_targetVolume());
    try {
      await player.setRate(widget.playbackRate);
    } catch (_) {}
    if (!mounted || _player != player || gen != _singleStreamGen) return;
    _preparingStream = false;
    _seekingToStart = false;
    setState(() => _positionMs = _startMs);
    if (_effectivePlaying) {
      await player.play();
    } else {
      await player.pause();
      if (mounted) {
        setState(() => _loading = false);
      }
    }
  }

  void _reportWindowDuration() {
    if (_knownTotalVideoMs < 1000) return;
    final end = _endMs;
    final exactMs = (end != null && end > _startMs)
        ? ((_knownTotalVideoMs > _startMs && end > _knownTotalVideoMs
                ? _knownTotalVideoMs
                : end) -
            _startMs)
        : _knownTotalVideoMs;
    if (exactMs > 0) {
      _durationReported = true;
      widget.onDurationMs?.call(exactMs);
      widget.onDurationSeconds?.call((exactMs / 1000.0).ceil());
    }
  }

  Future<void> _tryNextBackupUri() async {
    final backups = _resolved?.backupUris ?? const [];
    final nextIdx = _activeBackupIdx + 1;
    if (nextIdx >= backups.length) {
      _reportFailure();
      return;
    }
    _activeBackupIdx = nextIdx;
    _hasProgressed = false;
    final uri = backups[nextIdx];
    await _openSingleStream(
      uri,
      _resolved?.httpHeaders ?? const {},
      isRemote: uri.startsWith('http'),
    );
  }

  void _ensureClipSlot(int slot) {
    if (_clipPlayers[slot] != null) return;
    final player = Player();
    _clipPlayers[slot] = player;
    _clipControllers[slot] = VideoController(player);
    _attachClipSlotListeners(slot, player);
  }

  void _attachClipSlotListeners(int slot, Player player) {
    _clipPosSubs[slot]?.cancel();
    _clipBufSubs[slot]?.cancel();
    _clipWidthSubs[slot]?.cancel();
    _clipErrSubs[slot]?.cancel();

    _clipPosSubs[slot] = player.stream.position.listen((d) {
      if (!mounted || !_isClipPlaylist) return;
      if (d.inMilliseconds > 0 && !_slotHasFrame[slot]) {
        _markClipSlotReady(slot);
      }
    });

    _clipWidthSubs[slot] = player.stream.width.listen((w) {
      if (!mounted || !_isClipPlaylist) return;
      if ((w ?? 0) > 0 && !_slotBuffering[slot] && !_slotHasFrame[slot]) {
        _markClipSlotReady(slot);
      }
    });

    _clipBufSubs[slot] = player.stream.buffering.listen((isBuf) {
      if (!mounted || !_isClipPlaylist) return;
      _slotBuffering[slot] = isBuf;
      if (slot == _activeSlot) {
        if (isBuf && _effectivePlaying) {
          _activeBufferingSince ??= DateTime.now();
        } else {
          _activeBufferingSince = null;
        }
      }
      if (!isBuf && (player.state.width ?? 0) > 0 && !_slotHasFrame[slot]) {
        _markClipSlotReady(slot);
      }
    });

    _clipErrSubs[slot] = player.stream.error.listen((msg) {
      if (!mounted || !_isClipPlaylist || msg.trim().isEmpty) return;
      _handleClipSlotError(slot);
    });
  }

  void _markClipSlotReady(int slot) {
    if (_slotClipIdx[slot] < 0) return;
    _slotHasFrame[slot] = true;
    final clipIdx = _slotClipIdx[slot];

    // Startup gate: Clip 0 just decoded its first frame -> start audio + clock in lockstep.
    if (!_playlistClockStarted && slot == _activeSlot && clipIdx == 0) {
      _activateClipPlaylistClock(_playlistRunToken);
      return;
    }

    // Atomic seamless swap when standby slot finishes preloading the pending target clip.
    if (slot != _activeSlot && clipIdx == _pendingTargetClipIdx) {
      _swapToStandbySlot(slot, clipIdx);
      return;
    }

    // If an error/recovery loaded a fallback stream for the currently active clip into standby.
    if (slot != _activeSlot && clipIdx == _activeClipIdx && _pendingTargetClipIdx == _activeClipIdx) {
      _swapToStandbySlot(slot, clipIdx);
      return;
    }

    if (mounted) setState(() {});
  }

  void _swapToStandbySlot(int standby, int targetClipIdx) {
    final prevSlot = _activeSlot;
    final standbyPlayer = _clipPlayers[standby];
    final prevPlayer = _clipPlayers[prevSlot];
    if (standbyPlayer == null) return;

    _activeSlot = standby;
    _activeClipIdx = targetClipIdx;
    _pendingTargetClipIdx = -1;
    _activeBufferingSince = null;

    standbyPlayer.setVolume(0.0);
    standbyPlayer.setRate(widget.playbackRate);
    if (_effectivePlaying) {
      _slotPlaying[standby] = true;
      standbyPlayer.play();
    } else {
      _slotPlaying[standby] = false;
      standbyPlayer.pause();
    }

    if (prevPlayer != null && prevSlot != standby) {
      _slotPlaying[prevSlot] = false;
      prevPlayer.pause();
    }

    if (mounted) setState(() {});
    _preloadNextClipIntoStandby(targetClipIdx);
  }

  Future<void> _initClipPlaylist(ResolvedVideoStream resolved) async {
    final durMs = resolved.durationMs ??
        (resolved.clips.isNotEmpty ? resolved.clips.last.endMs : 0);
    if (durMs >= 1000 && !_durationReported) {
      _durationReported = true;
      widget.onDurationMs?.call(durMs);
      widget.onDurationSeconds?.call((durMs / 1000.0).ceil());
    }

    if (resolved.clips.isEmpty) {
      if (mounted) {
        setState(() {
          _loading = false;
          _hasProgressed = true;
        });
      }
      await _restartClipPlaylistClock();
      return;
    }

    final directClips =
        resolved.clips.where((c) => !c.isImage && !c.isVimeoEmbed).length;
    if (directClips > 0) {
      _ensureClipSlot(0);
      if (directClips > 1) {
        _ensureClipSlot(1);
      }
    }
    await _restartClipPlaylistClock();
  }

  List<String> _orderedUrisForClip(ResolvedVideoClip clip) {
    final preferLight = PartAVideoPlayer.shouldPreferLightweightStream(
      clip,
      isWeb: kIsWeb,
      networkDegraded: _preferLightweightClips,
    );
    return PartAVideoPlayer.preferredClipUris(
      clip,
      preferLightweight: preferLight,
    );
  }

  void _openClipInSlot(
    int slot,
    int clipIdx, {
    required bool play,
    int attemptIdx = 0,
  }) {
    final clips = _resolved?.clips ?? const [];
    if (clipIdx < 0 || clipIdx >= clips.length) return;
    final clip = clips[clipIdx];
    if (clip.isImage || clip.isVimeoEmbed || _failedClipIndices.contains(clipIdx)) {
      _slotClipIdx[slot] = clipIdx;
      _slotUri[slot] = null;
      _slotHasFrame[slot] = false;
      _slotPlaying[slot] = false;
      _clipPlayers[slot]?.pause();
      if (slot == _activeSlot && mounted) {
        setState(() => _kenBurnsZoomed = false);
        Future.microtask(() {
          if (mounted) setState(() => _kenBurnsZoomed = true);
        });
      }
      return;
    }

    final uris = _orderedUrisForClip(clip);
    if (attemptIdx >= uris.length) {
      _failedClipIndices.add(clipIdx);
      if (slot == _activeSlot && !_playlistClockStarted) {
        _activateClipPlaylistClock(_playlistRunToken);
      } else if (mounted) {
        setState(() {});
      }
      return;
    }

    final uri = uris[attemptIdx];
    if (_slotClipIdx[slot] == clipIdx && _slotUri[slot] == uri) {
      if (play && !_slotPlaying[slot]) {
        _slotPlaying[slot] = true;
        _clipPlayers[slot]?.play();
      }
      return;
    }

    _ensureClipSlot(slot);
    final player = _clipPlayers[slot]!;
    _slotClipIdx[slot] = clipIdx;
    _slotUriAttempt[slot] = attemptIdx;
    _slotUri[slot] = uri;
    _slotHasFrame[slot] = false;
    _slotBuffering[slot] = true;
    _slotPlaying[slot] = play;

    player.setVolume(0.0);
    player.setPlaylistMode(PlaylistMode.single);
    player
        .open(
          Media(
            uri,
            httpHeaders: (!kIsWeb && uri.startsWith('http'))
                ? const {'User-Agent': VideoSourceResolver.defaultUserAgent}
                : null,
          ),
          play: play,
        )
        .then((_) async {
          if (!mounted || !_isClipPlaylist) return;
          if (_slotClipIdx[slot] != clipIdx || _slotUri[slot] != uri) return;
          await player.setVolume(0.0);
          await player.setRate(widget.playbackRate);
          if (slot == _activeSlot && !_effectivePlaying) {
            _slotPlaying[slot] = false;
            await player.pause();
          } else if (slot != _activeSlot && _pendingTargetClipIdx != clipIdx) {
            _slotPlaying[slot] = false;
            await player.pause();
          }
        })
        .catchError((Object _) {
          if (!mounted || !_isClipPlaylist) return;
          if (_slotClipIdx[slot] != clipIdx || _slotUri[slot] != uri) return;
          _handleClipSlotError(slot);
        });
  }

  void _handleClipSlotError(int slot) {
    final clips = _resolved?.clips ?? const [];
    final clipIdx = _slotClipIdx[slot];
    if (clipIdx < 0 || clipIdx >= clips.length) return;
    final clip = clips[clipIdx];
    if (clip.isImage) return;
    final uris = _orderedUrisForClip(clip);
    final nextIdx = _slotUriAttempt[slot] + 1;
    if (nextIdx < uris.length) {
      _openClipInSlot(
        slot,
        clipIdx,
        play: slot == _activeSlot ? _effectivePlaying : false,
        attemptIdx: nextIdx,
      );
      return;
    }
    if (_failedClipIndices.add(clipIdx)) {
      _slotUri[slot] = null;
      _slotHasFrame[slot] = false;
      _slotPlaying[slot] = false;
      _clipPlayers[slot]?.pause();
      if (slot == _activeSlot && !_playlistClockStarted) {
        _activateClipPlaylistClock(_playlistRunToken);
      } else if (mounted) {
        setState(() {});
      }
    }
  }

  void _preloadNextClipIntoStandby(int currentClipIdx) {
    final clips = _resolved?.clips ?? const [];
    if (clips.length <= 1) return;
    final nextIdx = currentClipIdx + 1;
    if (nextIdx >= clips.length) return;
    final standby = 1 - _activeSlot;
    if (_slotClipIdx[standby] == nextIdx && _slotUri[standby] != null) return;
    final nextClip = clips[nextIdx];
    if (nextClip.isImage || nextClip.isVimeoEmbed) return;

    if (!kIsWeb && !nextClip.isLocalCache && nextClip.uri.startsWith('http')) {
      final sourceClips = _effectiveSource?.clips ?? const [];
      if (nextIdx < sourceClips.length) {
        final key = VideoSourceResolver.clipCacheKey(sourceClips[nextIdx]);
        unawaited(
          ClientVideoCache.cacheRemoteStream(
            cacheKey: key,
            url: nextClip.uri,
          ),
        );
      }
    }
    _openClipInSlot(standby, nextIdx, play: false);
  }

  Future<void> _startExternalAudioForClipPlaylist(int token) async {
    if (_extAudioStarting) {
      _extAudioStartPending = true;
      return;
    }
    _extAudioStarting = true;
    try {
      await _startExternalAudioOnce(token);
    } finally {
      _extAudioStarting = false;
      if (_extAudioStartPending) {
        _extAudioStartPending = false;
        if (mounted &&
            token == _playlistRunToken &&
            _canUseExternalAudio &&
            _effectivePlaying &&
            !widget.muted &&
            !_extAudioStarted) {
          unawaited(_startExternalAudioForClipPlaylist(token));
        }
      }
    }
  }

  Future<void> _startExternalAudioOnce(int token) async {
    final audioBytes = widget.externalAudioBytes;
    if (widget.muted || audioBytes == null || audioBytes.isEmpty) return;
    final audio = _extAudio ??= BoostedAudioPlayer();
    await _extAudioDoneSub?.cancel();
    _extAudioDoneSub = audio.onPlayerComplete.listen((_) {
      if (!mounted ||
          token != _playlistRunToken ||
          _completedReported ||
          !_canUseExternalAudio) {
        return;
      }
      _completedReported = true;
      _lastPlaylistTickAt = null;
      if (_effectivePlaying) {
        widget.onCompleted?.call();
      } else {
        _completedWhilePaused = true;
      }
    });
    if (!mounted || token != _playlistRunToken || !_canUseExternalAudio) return;
    await audio.setVolume(widget.volume);
    await audio.setPlaybackRate(widget.playbackRate);
    if (!mounted ||
        token != _playlistRunToken ||
        !_canUseExternalAudio ||
        !_effectivePlaying) {
      return;
    }
    _extAudioStarted = true;
    try {
      final dur = await audio.playBytes(audioBytes, mimeType: 'audio/mpeg');
      if (!mounted || token != _playlistRunToken || !_canUseExternalAudio) return;
      if (!_effectivePlaying) {
        await audio.pause();
      }
      if (dur != null && dur.inMilliseconds >= 1000) {
        _durationReported = true;
        widget.onDurationMs?.call(dur.inMilliseconds);
        widget.onDurationSeconds?.call((dur.inMilliseconds / 1000.0).ceil());
      }
    } catch (_) {
      if (token == _playlistRunToken) {
        _extAudioStarted = false;
      }
    }
  }

  Future<void> _recoverFailedVimeoEmbed({
    String? queryHint,
    int? totalDurationMs,
  }) async {
    if (!mounted || _vimeoFallbackRequested) return;
    _vimeoFallbackRequested = true;
    final targetDurMs = (totalDurationMs != null && totalDurationMs > 0)
        ? totalDurationMs
        : (_resolved?.durationMs ?? _endMs ?? 60000);
    final replacement = await _effectiveResolver.resolveDirectFallbackClips(
      query: (queryHint ?? '').trim().isNotEmpty ? queryHint!.trim() : 'nature',
      totalDurationMs: targetDurMs,
    );
    if (!mounted || replacement.isEmpty) return;

    if (_isClipPlaylist) {
      final elapsedMs = _playlistElapsedMs.round();
      var targetIdx = replacement.length - 1;
      for (var i = 0; i < replacement.length; i++) {
        if (elapsedMs >= replacement[i].startMs &&
            elapsedMs < replacement[i].endMs) {
          targetIdx = i;
          break;
        }
      }
      if (elapsedMs < replacement.first.startMs) targetIdx = 0;

      _resolved = ResolvedVideoStream(
        provider: VideoProvider.stockPlaylist,
        mode: VideoPlaybackMode.clipPlaylist,
        hasAudioTrack: false,
        durationMs: targetDurMs,
        clips: replacement,
      );
      _ensureClipSlot(0);
      if (replacement.length > 1) {
        _ensureClipSlot(1);
      }
      _failedClipIndices.clear();
      _pendingTargetClipIdx = -1;
      _activeClipIdx = targetIdx;
      _openClipInSlot(_activeSlot, targetIdx, play: _effectivePlaying);
      _preloadNextClipIntoStandby(targetIdx);
      setState(() {});
      return;
    }

    if (_isVimeoEmbed && !(_resolved?.hasAudioTrack ?? true)) {
      _resolved = ResolvedVideoStream(
        provider: VideoProvider.stockPlaylist,
        mode: VideoPlaybackMode.clipPlaylist,
        hasAudioTrack: false,
        durationMs: targetDurMs,
        clips: replacement,
      );
      _ensureClipSlot(0);
      if (replacement.length > 1) {
        _ensureClipSlot(1);
      }
      _failedClipIndices.clear();
      _pendingTargetClipIdx = -1;
      _activeClipIdx = 0;
      _playlistElapsedMs = _positionMs.toDouble();
      _openClipInSlot(_activeSlot, 0, play: _effectivePlaying);
      if (!_playlistClockStarted) {
        _activateClipPlaylistClock(_playlistRunToken);
      }
      setState(() {});
    }
  }

  void _activateClipPlaylistClock(int token) {
    if (!mounted || !_isClipPlaylist || token != _playlistRunToken) return;
    if (_playlistClockStarted) return;
    _playlistClockStarted = true;
    _startupGateTimer?.cancel();
    _startupFallbackTimer?.cancel();
    _startupGateTimer = null;
    _startupFallbackTimer = null;

    if (mounted) {
      setState(() {
        _loading = false;
        _hasProgressed = true;
      });
    }
    if (!_readyReported) {
      _readyReported = true;
      widget.onPlaybackReady?.call();
    }

    final audioBytes = widget.externalAudioBytes;
    final hasExternalAudio =
        !widget.muted && audioBytes != null && audioBytes.isNotEmpty;
    _lastPlaylistTickAt = _effectivePlaying ? DateTime.now() : null;
    if (hasExternalAudio && _effectivePlaying && !_extAudioStarted) {
      unawaited(_startExternalAudioForClipPlaylist(token));
    }
    if (_activeClipIdx >= 0) {
      _preloadNextClipIntoStandby(_activeClipIdx);
    }

    _playlistClockTimer?.cancel();
    _playlistClockTimer = Timer.periodic(const Duration(milliseconds: 50), (_) {
      if (!mounted || !_isClipPlaylist || token != _playlistRunToken) return;
      if (!_effectivePlaying) {
        _lastPlaylistTickAt = null;
        return;
      }
      final now = DateTime.now();
      final prev = _lastPlaylistTickAt;
      _lastPlaylistTickAt = now;
      if (prev == null) return;
      _playlistElapsedMs += now.difference(prev).inMilliseconds * widget.playbackRate;
      final elapsed = _playlistElapsedMs.round();
      _switchClipForTime(elapsed);
      _checkMidPlaybackStall(now);

      final endMs = _endMs ?? _resolved?.durationMs;
      if (endMs != null && endMs > 0 && !_completedReported) {
        final cutoffMs = hasExternalAudio ? endMs + 1500 : endMs;
        if (elapsed >= cutoffMs) {
          _completedReported = true;
          _lastPlaylistTickAt = null;
          _clipPlayers[_activeSlot]?.pause();
          _extAudio?.stop();
          widget.onCompleted?.call();
          return;
        }
      }
      if ((elapsed - _positionMs).abs() >= 80) {
        setState(() => _positionMs = elapsed);
        widget.onPositionMs?.call(elapsed);
      }
    });
  }

  void _checkMidPlaybackStall(DateTime now) {
    final bufSince = _activeBufferingSince;
    if (bufSince == null || _preferLightweightClips) return;
    if (now.difference(bufSince).inMilliseconds < 2500) return;
    final clips = _resolved?.clips ?? const [];
    if (_activeClipIdx < 0 || _activeClipIdx >= clips.length) return;
    final clip = clips[_activeClipIdx];
    if (clip.isImage || (clip.fallbackUri ?? '').trim().isEmpty) return;

    _preferLightweightClips = true;
    _activeBufferingSince = null;
    if (clips.length > 1) {
      final standby = 1 - _activeSlot;
      _pendingTargetClipIdx = _activeClipIdx;
      _openClipInSlot(standby, _activeClipIdx, play: false);
    } else {
      final uris = _orderedUrisForClip(clip);
      if (uris.isNotEmpty) {
        _openClipInSlot(_activeSlot, _activeClipIdx, play: _effectivePlaying, attemptIdx: 0);
      }
    }
  }

  Future<void> _restartClipPlaylistClock() async {
    _playlistClockTimer?.cancel();
    _startupGateTimer?.cancel();
    _startupFallbackTimer?.cancel();
    final token = ++_playlistRunToken;
    _playlistClockStarted = false;
    _completedReported = false;
    _completedWhilePaused = false;
    _pendingTargetClipIdx = -1;
    _activeBufferingSince = null;
    _failedClipIndices.clear();
    _extAudioStarted = false;
    _positionMs = 0;
    _playlistElapsedMs = 0;
    _lastPlaylistTickAt = null;
    unawaited(_extAudio?.stop());

    final clips = _resolved?.clips ?? const [];
    if (!mounted || !_isClipPlaylist) return;
    if (clips.isEmpty) {
      _activeClipIdx = -1;
      _activateClipPlaylistClock(token);
      return;
    }

    // Instant replay path when Clip 0 is already decoded in the active slot (e.g. aListen -> aRecord).
    if (clips.length == 1 &&
        _slotClipIdx[_activeSlot] == 0 &&
        _slotHasFrame[_activeSlot] &&
        _clipPlayers[_activeSlot] != null) {
      final p = _clipPlayers[_activeSlot]!;
      _activeClipIdx = 0;
      await p.setVolume(0.0);
      await p.setRate(widget.playbackRate);
      await p.seek(Duration.zero);
      if (_effectivePlaying) {
        _slotPlaying[_activeSlot] = true;
        await p.play();
      } else {
        _slotPlaying[_activeSlot] = false;
        await p.pause();
      }
      _activateClipPlaylistClock(token);
      return;
    }

    // Cold start: keep loading overlay over poster/gradient until Clip 0 decodes frame 0 (max 3.5s).
    _activeClipIdx = 0;
    if (mounted) {
      setState(() => _loading = true);
    }
    _openClipInSlot(_activeSlot, 0, play: _effectivePlaying);

    if (clips[0].isImage || clips[0].isVimeoEmbed || _slotHasFrame[_activeSlot]) {
      _activateClipPlaylistClock(token);
      return;
    }

    _startupFallbackTimer = Timer(const Duration(milliseconds: 2000), () {
      if (!mounted ||
          token != _playlistRunToken ||
          _playlistClockStarted ||
          !_effectivePlaying) {
        return;
      }
      if (_slotHasFrame[_activeSlot]) {
        _activateClipPlaylistClock(token);
        return;
      }
      if (!_preferLightweightClips && (clips[0].fallbackUri ?? '').trim().isNotEmpty) {
        _preferLightweightClips = true;
        _openClipInSlot(_activeSlot, 0, play: _effectivePlaying, attemptIdx: 0);
      }
    });

    _startupGateTimer = Timer(const Duration(milliseconds: 3500), () {
      if (!mounted ||
          token != _playlistRunToken ||
          _playlistClockStarted ||
          !_effectivePlaying) {
        return;
      }
      _activateClipPlaylistClock(token);
    });
  }

  void _switchClipForTime(int positionMs) {
    final clips = _resolved?.clips ?? const [];
    if (clips.isEmpty) return;

    var idx = clips.length - 1;
    for (var i = 0; i < clips.length; i++) {
      if (positionMs >= clips[i].startMs && positionMs < clips[i].endMs) {
        idx = i;
        break;
      }
    }
    if (positionMs < clips.first.startMs) idx = 0;
    if (idx == _activeClipIdx) return;

    final clip = clips[idx];
    if (clip.isImage || clip.isVimeoEmbed || _failedClipIndices.contains(idx)) {
      _activeClipIdx = idx;
      _pendingTargetClipIdx = -1;
      _clipPlayers[_activeSlot]?.pause();
      if (mounted) {
        setState(() => _kenBurnsZoomed = false);
        Future.microtask(() {
          if (mounted) setState(() => _kenBurnsZoomed = true);
        });
      }
      return;
    }

    if (clips.length == 1) {
      _activeClipIdx = idx;
      _openClipInSlot(_activeSlot, idx, play: _effectivePlaying);
      return;
    }

    _pendingTargetClipIdx = idx;
    final standby = 1 - _activeSlot;
    if (_slotClipIdx[standby] == idx && _slotHasFrame[standby]) {
      _swapToStandbySlot(standby, idx);
      return;
    }

    // Keep the active slot playing smoothly while standby prepares the target clip.
    if (_slotClipIdx[standby] != idx || _slotUri[standby] == null) {
      _openClipInSlot(standby, idx, play: _effectivePlaying);
    } else if (_effectivePlaying && !_slotPlaying[standby]) {
      _slotPlaying[standby] = true;
      _clipPlayers[standby]?.play();
    }
  }

  @override
  void didUpdateWidget(covariant PartAVideoPlayer oldWidget) {
    super.didUpdateWidget(oldWidget);
    if (oldWidget.pauseListenable != widget.pauseListenable) {
      oldWidget.pauseListenable?.removeListener(_handleExternalPauseChanged);
      widget.pauseListenable?.addListener(_handleExternalPauseChanged);
    }

    if (_isEmbeddedPlayer) {
      if (_isVimeoEmbed && !(_resolved?.hasAudioTrack ?? true)) {
        if (oldWidget.volume != widget.volume && !widget.muted) {
          _extAudio?.setVolume(widget.volume);
        }
        if (oldWidget.playbackRate != widget.playbackRate) {
          _extAudio?.setPlaybackRate(widget.playbackRate);
        }
        if (oldWidget.playToken != widget.playToken ||
            oldWidget.muted != widget.muted) {
          _extAudioStarted = false;
          if (!widget.muted && _effectivePlaying) {
            unawaited(_startExternalAudioForClipPlaylist(_playlistRunToken));
          } else {
            unawaited(_extAudio?.pause());
          }
        } else if (_effectivePlaying != _lastEffectivePlaying) {
          if (_effectivePlaying && !widget.muted) {
            if (_extAudioStarted) {
              unawaited(_extAudio?.resume());
            } else {
              unawaited(_startExternalAudioForClipPlaylist(_playlistRunToken));
            }
          } else {
            unawaited(_extAudio?.pause());
          }
        }
      }
      _lastEffectivePlaying = _effectivePlaying;
      return;
    }

    if (_isClipPlaylist) {
      if (oldWidget.playToken != widget.playToken ||
          oldWidget.muted != widget.muted) {
        _readyReported = false;
        _lastEffectivePlaying = _effectivePlaying;
        _restartClipPlaylistClock();
        return;
      }
      if (oldWidget.volume != widget.volume && !widget.muted) {
        _extAudio?.setVolume(widget.volume);
      }
      if (oldWidget.playbackRate != widget.playbackRate) {
        _clipPlayers[_activeSlot]?.setRate(widget.playbackRate);
        _extAudio?.setPlaybackRate(widget.playbackRate);
      }
      final shouldPlay = _effectivePlaying;
      if (shouldPlay != _lastEffectivePlaying) {
        _syncPlaybackRunning(shouldPlay);
      }
      return;
    }

    final player = _player;
    if (player == null) {
      _lastEffectivePlaying = _effectivePlaying;
      return;
    }

    if (oldWidget.muted != widget.muted || oldWidget.volume != widget.volume) {
      player.setVolume(_targetVolume());
    }
    if (oldWidget.playbackRate != widget.playbackRate) {
      player.setRate(widget.playbackRate);
    }

    if (oldWidget.playToken != widget.playToken ||
        oldWidget.startSec != widget.startSec ||
        oldWidget.endSec != widget.endSec) {
      _completedReported = false;
      _completedWhilePaused = false;
      _readyReported = false;
      _durationReported = false;
      if (_knownTotalVideoMs >= 1000) {
        _reportWindowDuration();
      }
      if (!_singleStreamOpened) {
        _lastEffectivePlaying = _effectivePlaying;
        setState(() => _positionMs = _startMs);
        return;
      }
      final gen = ++_singleStreamGen;
      _preparingStream = true;
      _seekingToStart = true;
      final seekTarget = Duration(milliseconds: _startMs);
      final isRemote = !(_resolved?.isLocalCache ?? true);
      final shouldPlay = _effectivePlaying;
      _lastEffectivePlaying = shouldPlay;
      setState(() => _positionMs = _startMs);
      player
          .pause()
          .then((_) => player.seek(seekTarget))
          .then((_) => _waitForSingleStreamPostSeekSettled(
                player,
                gen,
                isRemote: isRemote,
              ))
          .then((_) async {
            if (!mounted || _player != player || gen != _singleStreamGen) return;
            await player.setVolume(_targetVolume());
            try {
              await player.setRate(widget.playbackRate);
            } catch (_) {}
            if (!mounted || _player != player || gen != _singleStreamGen) return;
            _preparingStream = false;
            _seekingToStart = false;
            if (_effectivePlaying) {
              await player.play();
            }
          })
          .catchError((Object _) {
            if (gen == _singleStreamGen) {
              _preparingStream = false;
              _seekingToStart = false;
            }
          });
      return;
    }

    final shouldPlay = _effectivePlaying;
    if (shouldPlay != _lastEffectivePlaying) {
      _syncPlaybackRunning(shouldPlay);
    }
  }

  @override
  void dispose() {
    _singleStreamGen += 1;
    _singleStreamOpened = false;
    widget.pauseListenable?.removeListener(_handleExternalPauseChanged);
    _watchdogTimer?.cancel();
    _playlistClockTimer?.cancel();
    _startupGateTimer?.cancel();
    _startupFallbackTimer?.cancel();
    _lastPlaylistTickAt = null;
    _errSub?.cancel();
    _posSub?.cancel();
    _durSub?.cancel();
    _doneSub?.cancel();
    for (var s = 0; s < 2; s++) {
      _clipPosSubs[s]?.cancel();
      _clipBufSubs[s]?.cancel();
      _clipWidthSubs[s]?.cancel();
      _clipErrSubs[s]?.cancel();
      _clipPosSubs[s] = null;
      _clipBufSubs[s] = null;
      _clipWidthSubs[s] = null;
      _clipErrSubs[s] = null;
      final cp = _clipPlayers[s];
      _clipPlayers[s] = null;
      _clipControllers[s] = null;
      if (cp != null) {
        cp.dispose();
      }
    }
    _extAudioDoneSub?.cancel();
    _extAudio?.dispose();
    final player = _player;
    final source = _source;
    _player = null;
    _source = null;
    if (player != null) {
      player.dispose().whenComplete(() => source?.dispose());
    } else {
      source?.dispose();
    }
    _ownedResolver?.dispose();
    super.dispose();
  }

  Widget _buildVideoSurface({double? frameWidth, double? frameHeight}) {
    final double? explicitW =
        (frameWidth != null && frameWidth.isFinite && frameWidth > 0)
            ? frameWidth
            : null;
    final double? explicitH =
        (frameHeight != null && frameHeight.isFinite && frameHeight > 0)
            ? frameHeight
            : null;

    if (_initFailed) {
      return const Center(
        child: Icon(
          Icons.ondemand_video_rounded,
          size: 48,
          color: Colors.white54,
        ),
      );
    }

    if (_isYouTubeEmbed && _resolved?.embedUrl != null) {
      return YouTubeEmbedView(
        embedUrl: _resolved!.embedUrl!,
        startMs: _startMs,
        endMs: _endMs,
        playing: widget.playing,
        pauseListenable: widget.pauseListenable,
        muted: widget.muted,
        volume: widget.volume,
        playbackRate: widget.playbackRate,
        playToken: widget.playToken,
        onReady: () {
          if (!mounted || _readyReported) return;
          _readyReported = true;
          widget.onPlaybackReady?.call();
        },
        onPositionMs: (ms) {
          if (!mounted) return;
          if ((ms - _positionMs).abs() >= 80) {
            setState(() => _positionMs = ms);
            widget.onPositionMs?.call((ms - _startMs).clamp(0, 3600000));
          }
        },
        onDurationMs: (ms) {
          if (!mounted || _durationReported || ms < 1000) return;
          _durationReported = true;
          widget.onDurationMs?.call(ms);
          widget.onDurationSeconds?.call((ms / 1000.0).ceil());
        },
        onCompleted: () {
          if (!mounted || _completedReported) return;
          _completedReported = true;
          widget.onCompleted?.call();
        },
      );
    }

    if (_isVimeoEmbed && _resolved?.embedUrl != null) {
      final useExtAudio = !(_resolved?.hasAudioTrack ?? true) &&
          widget.externalAudioBytes != null &&
          widget.externalAudioBytes!.isNotEmpty;
      return VimeoEmbedView(
        embedUrl: _resolved!.embedUrl!,
        backgroundMode: useExtAudio,
        startMs: _startMs,
        endMs: _endMs,
        playing: _effectivePlaying,
        pauseListenable: widget.pauseListenable,
        muted: useExtAudio ? true : widget.muted,
        volume: widget.volume,
        playbackRate: widget.playbackRate,
        playToken: widget.playToken,
        onReady: () {
          if (!mounted || _readyReported) return;
          _readyReported = true;
          widget.onPlaybackReady?.call();
        },
        onPositionMs: (ms) {
          if (!mounted) return;
          if ((ms - _positionMs).abs() >= 80) {
            setState(() => _positionMs = ms);
            widget.onPositionMs?.call((ms - _startMs).clamp(0, 3600000));
          }
        },
        onDurationMs: (ms) {
          if (!mounted || _durationReported || ms < 1000) return;
          _durationReported = true;
          widget.onDurationMs?.call(ms);
          widget.onDurationSeconds?.call((ms / 1000.0).ceil());
        },
        onCompleted: () {
          if (!mounted || _completedReported || useExtAudio) return;
          _completedReported = true;
          widget.onCompleted?.call();
        },
        onEmbedFailed: () {
          if (!mounted) return;
          if (useExtAudio) {
            unawaited(
              _recoverFailedVimeoEmbed(
                totalDurationMs: _resolved?.durationMs ?? _endMs ?? 60000,
              ),
            );
          } else {
            _reportFailure();
          }
        },
      );
    }

    if (_isClipPlaylist) {
      final clips = _resolved?.clips ?? const [];
      final palette = CelstColors.of(context);
      final gradientBackdrop = DecoratedBox(
        decoration: BoxDecoration(
          gradient: LinearGradient(
            colors: [palette.indigo, palette.accent],
            begin: Alignment.topLeft,
            end: Alignment.bottomRight,
          ),
        ),
      );
      if (clips.isEmpty) {
        return gradientBackdrop;
      }
      final safeIdx = _activeClipIdx.clamp(0, clips.length - 1);
      final clip = clips[safeIdx];
      final posterUrl = (clip.posterUrl ?? '').trim();
      if (clip.isVimeoEmbed) {
        final fallbackDurMs = _resolved?.durationMs ??
            _endMs ??
            (clips.isNotEmpty ? clips.last.endMs : 60000);
        return VimeoEmbedView(
          key: ValueKey('vimeo_clip_$safeIdx'),
          embedUrl: clip.uri,
          posterUrl: posterUrl,
          backgroundMode: true,
          playing: _effectivePlaying,
          pauseListenable: widget.pauseListenable,
          muted: true,
          playbackRate: widget.playbackRate,
          playToken: widget.playToken,
          onEmbedFailed: () => unawaited(
            _recoverFailedVimeoEmbed(
              queryHint: clip.title,
              totalDurationMs: fallbackDurMs,
            ),
          ),
        );
      }
      if (clip.isImage || (_failedClipIndices.contains(safeIdx) && posterUrl.isNotEmpty)) {
        final imgUrl = clip.isImage ? clip.uri : posterUrl;
        return AnimatedScale(
          scale: _kenBurnsZoomed ? 1.08 : 1.0,
          duration: Duration(
            milliseconds: (clip.endMs - clip.startMs).clamp(3000, 15000),
          ),
          curve: Curves.easeOut,
          child: Image.network(
            imgUrl,
            fit: BoxFit.cover,
            errorBuilder: (_, __, ___) => gradientBackdrop,
          ),
        );
      }

      return Stack(
        fit: StackFit.expand,
        children: [
          if (posterUrl.isNotEmpty)
            Image.network(
              posterUrl,
              fit: BoxFit.cover,
              errorBuilder: (_, __, ___) => gradientBackdrop,
            )
          else
            gradientBackdrop,
          for (var slot = 0; slot < 2; slot++)
            if (_clipControllers[slot] case final ctrl?)
              IgnorePointer(
                ignoring: slot != _activeSlot,
                child: AnimatedOpacity(
                  opacity: slot == _activeSlot
                      ? (_slotHasFrame[slot] ? 1.0 : 0.0)
                      : 0.001,
                  duration: const Duration(milliseconds: 160),
                  child: Video(
                    key: ValueKey('clip_slot_$slot'),
                    controller: ctrl,
                    width: explicitW,
                    height: explicitH,
                    fit: BoxFit.cover,
                    controls: NoVideoControls,
                    fill: Colors.transparent,
                    wakelock: false,
                  ),
                ),
              ),
        ],
      );
    }

    if (_controller != null) {
      return Video(
        controller: _controller!,
        width: explicitW,
        height: explicitH,
        fit: BoxFit.contain,
        controls: NoVideoControls,
        fill: Colors.black,
        wakelock: false,
      );
    }

    return const Center(
      child: CircularProgressIndicator(
        strokeWidth: 2.2,
        color: Colors.white70,
      ),
    );
  }

  @override
  Widget build(BuildContext context) {
    if (!identical(_rawSubtitlesRef, widget.subtitles)) {
      _rawSubtitlesRef = widget.subtitles;
      _normalizedSubtitles = SubtitleCue.normalizeForDisplay(widget.subtitles);
    }
    final relativeMs = _isClipPlaylist
        ? _positionMs
        : (_positionMs - _startMs).clamp(0, _positionMs);
    final activeCue = widget.showSubtitleOverlay
        ? SubtitleCue.activeTextAt(_normalizedSubtitles, relativeMs)
        : null;
    final bvid = widget.sourceBvid ?? widget.videoSource?.bvid;
    final page = widget.sourcePage ?? widget.videoSource?.page;

    return ClipRRect(
      borderRadius: BorderRadius.circular(widget.borderRadius),
      child: AspectRatio(
        aspectRatio: 16 / 9,
        child: Container(
          color: Colors.black,
          child: LayoutBuilder(
            builder: (context, constraints) {
              final frameWidth = constraints.maxWidth;
              final frameHeight = constraints.maxHeight;
              final hInset = widget.compact ? 10.0 : 20.0;
              final boxPadH = widget.compact ? 10.0 : 14.0;
              final availWidth = (frameWidth - hInset * 2 - boxPadH * 2)
                  .clamp(120.0, widget.compact ? 1200.0 : 1680.0);
              final baseFontSize = widget.compact
                  ? (frameWidth * 0.0285).clamp(11.5, 17.5)
                  : (frameWidth * 0.021).clamp(14.0, 24.0);
              final fittedFontSize = activeCue != null
                  ? PartAVideoPlayer.fitSubtitleFontSize(
                      text: activeCue,
                      maxWidth: availWidth,
                      baseFontSize: baseFontSize,
                    )
                  : baseFontSize;
              return Stack(
                fit: StackFit.expand,
                children: [
                  _buildVideoSurface(
                    frameWidth: frameWidth,
                    frameHeight: frameHeight,
                  ),
                  if (_loading && !_initFailed)
                    const Center(
                      child: CircularProgressIndicator(
                        strokeWidth: 2.2,
                        color: Colors.white70,
                      ),
                    ),
                  if (bvid != null && bvid.isNotEmpty)
                    Positioned(
                      top: 10,
                      left: 10,
                      child: Container(
                        padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 4),
                        decoration: BoxDecoration(
                          color: Colors.black.withValues(alpha: 0.55),
                          borderRadius: BorderRadius.circular(999),
                        ),
                        child: Text(
                          'B站参考 $bvid${page != null ? ' P$page' : ''}',
                          style: const TextStyle(
                            fontSize: 10.5,
                            fontWeight: FontWeight.w600,
                            color: Colors.white70,
                          ),
                        ),
                      ),
                    ),
                  if (widget.muted)
                    Positioned(
                      top: 10,
                      right: 10,
                      child: Container(
                        padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 4),
                        decoration: BoxDecoration(
                          color: Colors.black.withValues(alpha: 0.65),
                          borderRadius: BorderRadius.circular(999),
                        ),
                        child: const Row(
                          mainAxisSize: MainAxisSize.min,
                          children: [
                            Icon(Icons.volume_off_rounded, size: 13, color: Colors.white),
                            SizedBox(width: 4),
                            Text(
                              '消音跟读',
                              style: TextStyle(
                                fontSize: 11,
                                fontWeight: FontWeight.w700,
                                color: Colors.white,
                              ),
                            ),
                          ],
                        ),
                      ),
                    ),
                  if (activeCue != null)
                    Positioned(
                      left: hInset,
                      right: hInset,
                      bottom: widget.compact ? 10 : 18,
                      child: Center(
                        child: Container(
                          padding: EdgeInsets.symmetric(
                            horizontal: boxPadH,
                            vertical: widget.compact ? 5 : 7,
                          ),
                          decoration: BoxDecoration(
                            color: Colors.black.withValues(alpha: 0.8),
                            borderRadius: BorderRadius.circular(8),
                          ),
                          child: Text(
                            activeCue,
                            textAlign: TextAlign.center,
                            maxLines: 2,
                            softWrap: true,
                            overflow: TextOverflow.ellipsis,
                            style: TextStyle(
                              color: Colors.white,
                              fontSize: fittedFontSize,
                              fontWeight: FontWeight.w700,
                              height: 1.28,
                              fontFamily: 'NotoSansSC',
                              fontFamilyFallback: CelstColors.fontFallback,
                            ),
                          ),
                        ),
                      ),
                    ),
                ],
              );
            },
          ),
        ),
      ),
    );
  }
}
