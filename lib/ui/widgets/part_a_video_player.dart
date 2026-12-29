import 'dart:async';

import 'package:flutter/foundation.dart';
import 'package:flutter/material.dart';
import 'package:media_kit/media_kit.dart';
import 'package:media_kit_video/media_kit_video.dart';

import '../../core/audio/boosted_audio_player.dart';
import '../../core/audio/video_source_helper.dart';
import '../../core/audio/volume_curve.dart';
import '../../core/models/celst_paper.dart';
import '../../core/video/video_source_resolver.dart';
import '../theme/celst_theme.dart';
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
  final double playbackRate;
  final bool showSubtitleOverlay;
  final double? startSec;
  final double? endSec;
  final String? sourceBvid;
  final int? sourcePage;
  final int playToken; // Increment to restart playback from startSec (or 00:00)
  final bool compact;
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
    this.playbackRate = 1.0,
    this.showSubtitleOverlay = true,
    this.startSec,
    this.endSec,
    this.sourceBvid,
    this.sourcePage,
    this.playToken = 0,
    this.compact = false,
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
          lower.contains('preview') ||
          lower.contains('small');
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

  @override
  State<PartAVideoPlayer> createState() => _PartAVideoPlayerState();
}

class _PartAVideoPlayerState extends State<PartAVideoPlayer> {
  Player? _player;
  VideoController? _controller;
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

  int _positionMs = 0;
  int _knownTotalVideoMs = 0;
  int _activeBackupIdx = -1;
  int _activeClipIdx = -1;
  int _clipUriAttemptIdx = 0;
  int _playlistRunToken = 0;
  String? _openedClipUri;
  final Set<int> _failedClipIndices = {};
  bool _extAudioStarted = false;
  bool _durationReported = false;
  bool _readyReported = false;
  bool _completedReported = false;
  bool _hasProgressed = false;
  bool _failedReported = false;
  bool _initFailed = false;
  bool _loading = true;
  bool _kenBurnsZoomed = false;
  bool _seekingToStart = false;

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

  @override
  void initState() {
    super.initState();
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
      if (!mounted || !widget.playing || _hasProgressed || _completedReported) {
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
          if ((resolved.embedUrl ?? '').isEmpty) {
            _reportFailure();
            return;
          }
          setState(() {
            _loading = false;
            _hasProgressed = true;
          });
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

  Future<void> _openSingleStream(
    String uri,
    Map<String, String> headers, {
    required bool isRemote,
  }) async {
    _ensureMediaKit();
    final player = _player!;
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
      if (!mounted) return;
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
        widget.onCompleted?.call();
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
      widget.onCompleted?.call();
    });

    final targetVol = _targetVolume();
    _seekingToStart = _startMs > 0;
    await player.setVolume(targetVol);
    await player.open(
      Media(uri, httpHeaders: headers),
      play: _startMs == 0 ? widget.playing : false,
    );
    await player.setVolume(targetVol);
    try {
      await player.setRate(widget.playbackRate);
    } catch (_) {}
    if (!mounted || _player != player) return;
    if (_startMs > 0) {
      await player.seek(Duration(milliseconds: _startMs));
      _seekingToStart = false;
      if (!mounted || _player != player) return;
      setState(() => _positionMs = _startMs);
      if (widget.playing) {
        await player.play();
      } else {
        await player.pause();
      }
    } else if (!widget.playing) {
      await player.pause();
    }
    if (mounted && !widget.playing) {
      setState(() => _loading = false);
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

  Future<void> _initClipPlaylist(ResolvedVideoStream resolved) async {
    _ensureMediaKit();
    final player = _player!;
    await player.setVolume(0.0);
    await player.setPlaylistMode(PlaylistMode.single);
    await _errSub?.cancel();
    _errSub = player.stream.error.listen((msg) {
      if (!mounted || !_isClipPlaylist || msg.trim().isEmpty) return;
      _handleClipPlaybackError();
    });

    final durMs = resolved.durationMs ??
        (resolved.clips.isNotEmpty ? resolved.clips.last.endMs : 0);
    if (durMs >= 1000 && !_durationReported) {
      _durationReported = true;
      widget.onDurationMs?.call(durMs);
      widget.onDurationSeconds?.call((durMs / 1000.0).ceil());
    }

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
    await _restartClipPlaylistClock();
  }

  void _handleClipPlaybackError() {
    final clips = _resolved?.clips ?? const [];
    if (_activeClipIdx < 0 || _activeClipIdx >= clips.length) return;
    final clip = clips[_activeClipIdx];
    if (clip.isImage) return;
    final uris = PartAVideoPlayer.preferredClipUris(
      clip,
      preferLightweight: false,
    );
    final nextIdx = _clipUriAttemptIdx + 1;
    if (nextIdx < uris.length) {
      _clipUriAttemptIdx = nextIdx;
      _openClipVideoUri(uris[nextIdx], _activeClipIdx);
      return;
    }
    if (_failedClipIndices.add(_activeClipIdx) && mounted) {
      _openedClipUri = null;
      _player?.pause();
      setState(() {});
    }
  }

  void _openClipVideoUri(String uri, int clipIdx) {
    final player = _player;
    if (player == null || uri.trim().isEmpty) return;
    if (_openedClipUri == uri && _activeClipIdx == clipIdx) return;
    _openedClipUri = uri;
    player.setVolume(0.0);
    player
        .open(Media(uri), play: widget.playing)
        .then((_) async {
          if (!mounted || _openedClipUri != uri || !_isClipPlaylist) return;
          await player.setVolume(0.0);
          await player.setRate(widget.playbackRate);
          if (!widget.playing) {
            await player.pause();
          }
        })
        .catchError((Object _) {
          if (!mounted || _openedClipUri != uri || !_isClipPlaylist) return;
          _handleClipPlaybackError();
        });
  }

  Future<void> _startExternalAudioForClipPlaylist(int token) async {
    final audioBytes = widget.externalAudioBytes;
    if (widget.muted || audioBytes == null || audioBytes.isEmpty) return;
    final audio = _extAudio ??= BoostedAudioPlayer();
    await _extAudioDoneSub?.cancel();
    _extAudioDoneSub = audio.onPlayerComplete.listen((_) {
      if (!mounted ||
          token != _playlistRunToken ||
          _completedReported ||
          !_isClipPlaylist ||
          !widget.playing) {
        return;
      }
      _completedReported = true;
      _lastPlaylistTickAt = null;
      widget.onCompleted?.call();
    });
    if (!mounted || token != _playlistRunToken || !_isClipPlaylist) return;
    await audio.setVolume(widget.volume);
    await audio.setPlaybackRate(widget.playbackRate);
    if (!mounted || token != _playlistRunToken || !_isClipPlaylist || !widget.playing) {
      return;
    }
    _extAudioStarted = true;
    try {
      final dur = await audio.playBytes(audioBytes, mimeType: 'audio/mpeg');
      if (!mounted || token != _playlistRunToken || !_isClipPlaylist) return;
      if (!widget.playing) {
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

  Future<void> _restartClipPlaylistClock() async {
    _playlistClockTimer?.cancel();
    final token = ++_playlistRunToken;
    _completedReported = false;
    _activeClipIdx = -1;
    _clipUriAttemptIdx = 0;
    _openedClipUri = null;
    _failedClipIndices.clear();
    _extAudioStarted = false;
    _positionMs = 0;
    _playlistElapsedMs = 0;
    _lastPlaylistTickAt = widget.playing ? DateTime.now() : null;

    final audioBytes = widget.externalAudioBytes;
    unawaited(_extAudio?.stop());
    final hasExternalAudio =
        !widget.muted && audioBytes != null && audioBytes.isNotEmpty;

    if (!mounted || !_isClipPlaylist) return;
    if (!_readyReported) {
      _readyReported = true;
      widget.onPlaybackReady?.call();
    }
    _lastPlaylistTickAt = widget.playing ? DateTime.now() : null;

    // Start video clip switching immediately so audio decoding/resume can never block video.
    _switchClipForTime(0);
    if (hasExternalAudio && widget.playing) {
      unawaited(_startExternalAudioForClipPlaylist(token));
    }

    _playlistClockTimer = Timer.periodic(const Duration(milliseconds: 50), (_) {
      if (!mounted || !_isClipPlaylist || token != _playlistRunToken) return;
      if (!widget.playing) {
        _lastPlaylistTickAt = null;
        return;
      }
      final now = DateTime.now();
      final prev = _lastPlaylistTickAt ?? now;
      _lastPlaylistTickAt = now;
      _playlistElapsedMs += now.difference(prev).inMilliseconds * widget.playbackRate;
      final elapsed = _playlistElapsedMs.round();
      _switchClipForTime(elapsed);

      final endMs = _endMs ?? _resolved?.durationMs;
      if (endMs != null && endMs > 0 && !_completedReported) {
        final cutoffMs = hasExternalAudio ? endMs + 1500 : endMs;
        if (elapsed >= cutoffMs) {
          _completedReported = true;
          _lastPlaylistTickAt = null;
          _player?.pause();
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

    _activeClipIdx = idx;
    _clipUriAttemptIdx = 0;
    final clip = clips[idx];
    if (clip.isImage || _failedClipIndices.contains(idx)) {
      _openedClipUri = null;
      _player?.pause();
      if (mounted) {
        setState(() => _kenBurnsZoomed = false);
        Future.microtask(() {
          if (mounted) setState(() => _kenBurnsZoomed = true);
        });
      }
      return;
    }

    final uris = PartAVideoPlayer.preferredClipUris(
      clip,
      preferLightweight: false,
    );
    if (uris.isEmpty) {
      _failedClipIndices.add(idx);
      if (mounted) setState(() {});
      return;
    }
    _openClipVideoUri(uris.first, idx);
    if (mounted) setState(() {});
  }

  @override
  void didUpdateWidget(covariant PartAVideoPlayer oldWidget) {
    super.didUpdateWidget(oldWidget);

    if (_isYouTubeEmbed) {
      return;
    }

    if (_isClipPlaylist) {
      if (oldWidget.playToken != widget.playToken ||
          oldWidget.muted != widget.muted) {
        _readyReported = false;
        _restartClipPlaylistClock();
        return;
      }
      if (oldWidget.volume != widget.volume && !widget.muted) {
        _extAudio?.setVolume(widget.volume);
      }
      if (oldWidget.playbackRate != widget.playbackRate) {
        _player?.setRate(widget.playbackRate);
        _extAudio?.setPlaybackRate(widget.playbackRate);
      }
      if (oldWidget.playing != widget.playing) {
        if (widget.playing) {
          _lastPlaylistTickAt = DateTime.now();
          _player?.play();
          if (!widget.muted) {
            if (_extAudioStarted) {
              _extAudio?.resume();
            } else {
              unawaited(_startExternalAudioForClipPlaylist(_playlistRunToken));
            }
          }
        } else {
          _lastPlaylistTickAt = null;
          _player?.pause();
          _extAudio?.pause();
        }
      }
      return;
    }

    final player = _player;
    if (player == null) return;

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
      _readyReported = false;
      _durationReported = false;
      _seekingToStart = _startMs > 0;
      if (_knownTotalVideoMs >= 1000) {
        _reportWindowDuration();
      }
      final seekTarget = Duration(milliseconds: _startMs);
      final shouldPlay = widget.playing;
      final targetVol = _targetVolume();
      final targetRate = widget.playbackRate;
      setState(() => _positionMs = _startMs);
      final prep = shouldPlay ? Future<void>.value() : player.pause();
      prep.then((_) => player.seek(seekTarget)).then((_) async {
        _seekingToStart = false;
        if (!mounted || _player != player) return;
        await player.setVolume(targetVol);
        await player.setRate(targetRate);
        if (widget.playing && mounted && _player == player) {
          await player.play();
        }
      });
      return;
    }

    if (oldWidget.playing != widget.playing) {
      if (widget.playing) {
        if (_loading && !_hasProgressed && !_completedReported) {
          _armWatchdog(isRemote: !(_resolved?.isLocalCache ?? true));
        }
        player.setVolume(_targetVolume()).then((_) async {
          if (mounted && _player == player && widget.playing) {
            await player.setRate(widget.playbackRate);
            await player.play();
          }
        });
      } else {
        player.pause();
      }
    }
  }

  @override
  void dispose() {
    _watchdogTimer?.cancel();
    _playlistClockTimer?.cancel();
    _lastPlaylistTickAt = null;
    _errSub?.cancel();
    _posSub?.cancel();
    _durSub?.cancel();
    _doneSub?.cancel();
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

  Widget _buildVideoSurface() {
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

    if (_isClipPlaylist) {
      final clips = _resolved?.clips ?? const [];
      if (clips.isNotEmpty && _activeClipIdx >= 0 && _activeClipIdx < clips.length) {
        final clip = clips[_activeClipIdx];
        final posterUrl = (clip.posterUrl ?? '').trim();
        if (clip.isImage || (_failedClipIndices.contains(_activeClipIdx) && posterUrl.isNotEmpty)) {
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
              errorBuilder: (_, __, ___) => const Center(
                child: Icon(Icons.landscape_rounded, size: 48, color: Colors.white38),
              ),
            ),
          );
        }
        if (_controller != null && posterUrl.isNotEmpty) {
          return Stack(
            fit: StackFit.expand,
            children: [
              Image.network(
                posterUrl,
                fit: BoxFit.cover,
                errorBuilder: (_, __, ___) => const ColoredBox(color: Colors.black),
              ),
              Video(
                controller: _controller!,
                controls: NoVideoControls,
                fill: Colors.transparent,
              ),
            ],
          );
        }
      } else if (clips.isEmpty) {
        return Container(
          decoration: BoxDecoration(
            gradient: LinearGradient(
              colors: [
                CelstColors.of(context).indigo,
                CelstColors.of(context).accent,
              ],
              begin: Alignment.topLeft,
              end: Alignment.bottomRight,
            ),
          ),
        );
      }
    }

    if (_controller != null) {
      return Video(
        controller: _controller!,
        controls: NoVideoControls,
        fill: Colors.black,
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
    final relativeMs = _isClipPlaylist
        ? _positionMs
        : (_positionMs - _startMs).clamp(0, _positionMs);
    final activeCue = widget.showSubtitleOverlay
        ? SubtitleCue.activeTextAt(widget.subtitles, relativeMs)
        : null;
    final bvid = widget.sourceBvid ?? widget.videoSource?.bvid;
    final page = widget.sourcePage ?? widget.videoSource?.page;

    return ClipRRect(
      borderRadius: BorderRadius.circular(22),
      child: AspectRatio(
        aspectRatio: 16 / 9,
        child: Container(
          color: Colors.black,
          child: Stack(
            fit: StackFit.expand,
            children: [
              _buildVideoSurface(),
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
                  left: widget.compact ? 10 : 20,
                  right: widget.compact ? 10 : 20,
                  bottom: widget.compact ? 10 : 18,
                  child: Center(
                    child: Container(
                      padding: EdgeInsets.symmetric(
                        horizontal: widget.compact ? 10 : 16,
                        vertical: widget.compact ? 5 : 8,
                      ),
                      decoration: BoxDecoration(
                        color: Colors.black.withValues(alpha: 0.8),
                        borderRadius: BorderRadius.circular(8),
                      ),
                      child: Text(
                        activeCue,
                        textAlign: TextAlign.center,
                        style: TextStyle(
                          color: Colors.white,
                          fontSize: widget.compact ? 13 : 17.5,
                          fontWeight: FontWeight.w700,
                          height: 1.3,
                          fontFamily: 'NotoSansSC',
                          fontFamilyFallback: CelstColors.fontFallback,
                        ),
                      ),
                    ),
                  ),
                ),
            ],
          ),
        ),
      ),
    );
  }
}
