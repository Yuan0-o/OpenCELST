import 'dart:async';
import 'dart:typed_data';

import 'package:flutter/foundation.dart';
import 'package:flutter/material.dart';
import 'package:media_kit/media_kit.dart';
import 'package:media_kit_video/media_kit_video.dart';

import '../../core/audio/video_source_helper.dart';
import '../../core/models/celst_paper.dart';
import '../theme/celst_theme.dart';

/// Cross-platform native Part A documentary video player (Web HTML5, Android libmpv, Windows libmpv)
/// with reference-style semi-transparent black bottom subtitle overlay synced to milliseconds.
class PartAVideoPlayer extends StatefulWidget {
  final Uint8List? videoBytes;
  final String? videoUrl;
  final List<SubtitleCue> subtitles;
  final double volume; // 0.0..1.0
  final bool muted;
  final bool playing;
  final bool showSubtitleOverlay;
  final int playToken; // Increment to restart playback from 00:00
  final bool compact;
  final ValueChanged<int>? onDurationSeconds;
  final VoidCallback? onCompleted;

  const PartAVideoPlayer({
    super.key,
    this.videoBytes,
    this.videoUrl,
    this.subtitles = const [],
    this.volume = 1.0,
    this.muted = false,
    this.playing = true,
    this.showSubtitleOverlay = true,
    this.playToken = 0,
    this.compact = false,
    this.onDurationSeconds,
    this.onCompleted,
  });

  @override
  State<PartAVideoPlayer> createState() => _PartAVideoPlayerState();
}

class _PartAVideoPlayerState extends State<PartAVideoPlayer> {
  Player? _player;
  VideoController? _controller;
  PreparedVideoSource? _source;
  StreamSubscription<Duration>? _posSub;
  StreamSubscription<Duration>? _durSub;
  StreamSubscription<bool>? _doneSub;

  int _positionMs = 0;
  bool _durationReported = false;
  bool _completedReported = false;
  bool _initFailed = false;

  @override
  void initState() {
    super.initState();
    _initPlayer();
  }

  double _targetVolume() => widget.muted
      ? 0.0
      : (kIsWeb
          ? (widget.volume * 100.0).clamp(0.0, 100.0)
          : (widget.volume * 160.0).clamp(0.0, 160.0));

  Future<void> _initPlayer() async {
    try {
      final prepared = await prepareVideoSource(
        bytes: widget.videoBytes,
        url: widget.videoUrl,
      );
      if (!mounted) {
        await prepared?.dispose();
        return;
      }
      if (prepared == null) {
        setState(() => _initFailed = true);
        return;
      }
      _source = prepared;
      final player = Player();
      final controller = VideoController(player);
      _player = player;
      _controller = controller;

      _posSub = player.stream.position.listen((d) {
        if (!mounted) return;
        final ms = d.inMilliseconds;
        if ((ms - _positionMs).abs() >= 80) {
          setState(() => _positionMs = ms);
        }
      });
      _durSub = player.stream.duration.listen((d) {
        if (!mounted || _durationReported || d.inSeconds < 5) return;
        _durationReported = true;
        widget.onDurationSeconds?.call((d.inMilliseconds / 1000.0).ceil());
      });
      _doneSub = player.stream.completed.listen((done) {
        if (!mounted || !done || _completedReported) return;
        _completedReported = true;
        widget.onCompleted?.call();
      });

      final targetVol = _targetVolume();
      await player.setVolume(targetVol);
      await player.open(Media(prepared.uri), play: widget.playing);
      await player.setVolume(targetVol);
      if (mounted) setState(() {});
    } catch (_) {
      if (mounted) setState(() => _initFailed = true);
    }
  }

  @override
  void didUpdateWidget(covariant PartAVideoPlayer oldWidget) {
    super.didUpdateWidget(oldWidget);
    final player = _player;
    if (player == null) return;

    if (oldWidget.muted != widget.muted || oldWidget.volume != widget.volume) {
      player.setVolume(_targetVolume());
    }

    if (oldWidget.playToken != widget.playToken) {
      _completedReported = false;
      setState(() => _positionMs = 0);
      player.seek(Duration.zero).then((_) {
        if (widget.playing && mounted) player.play();
      });
      return;
    }

    if (oldWidget.playing != widget.playing) {
      if (widget.playing) {
        player.play();
      } else {
        player.pause();
      }
    }
  }

  @override
  void dispose() {
    _posSub?.cancel();
    _durSub?.cancel();
    _doneSub?.cancel();
    _player?.dispose();
    _source?.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    final activeCue = widget.showSubtitleOverlay
        ? SubtitleCue.activeTextAt(widget.subtitles, _positionMs)
        : null;

    return ClipRRect(
      borderRadius: BorderRadius.circular(10),
      child: AspectRatio(
        aspectRatio: 16 / 9,
        child: Container(
          color: Colors.black,
          child: Stack(
            fit: StackFit.expand,
            children: [
              if (_controller != null && !_initFailed)
                Video(
                  controller: _controller!,
                  controls: NoVideoControls,
                  fill: Colors.black,
                )
              else
                const Center(
                  child: Icon(
                    Icons.ondemand_video_rounded,
                    size: 48,
                    color: Colors.white54,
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
                        color: const Color(0xCC000000),
                        borderRadius: BorderRadius.circular(6),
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
