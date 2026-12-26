import 'dart:async';

import 'package:flutter/material.dart';

/// Native/test fallback for YouTube IFrame embed (keeps Android/Windows CI free of WebView plugins).
/// Runs a synchronized local clock so subtitles and muted shadowing timing remain accurate.
class YouTubeEmbedView extends StatefulWidget {
  final String embedUrl;
  final int startMs;
  final int? endMs;
  final bool playing;
  final bool muted;
  final double volume; // 0.0..1.0
  final double playbackRate;
  final int playToken;
  final ValueChanged<int>? onPositionMs;
  final ValueChanged<int>? onDurationMs;
  final VoidCallback? onReady;
  final VoidCallback? onCompleted;

  const YouTubeEmbedView({
    super.key,
    required this.embedUrl,
    this.startMs = 0,
    this.endMs,
    this.playing = true,
    this.muted = false,
    this.volume = 1.0,
    this.playbackRate = 1.0,
    this.playToken = 0,
    this.onPositionMs,
    this.onDurationMs,
    this.onReady,
    this.onCompleted,
  });

  @override
  State<YouTubeEmbedView> createState() => _YouTubeEmbedViewState();
}

class _YouTubeEmbedViewState extends State<YouTubeEmbedView> {
  double _accumulatedMs = 0;
  DateTime? _lastTickAt;
  Timer? _ticker;
  bool _completed = false;

  @override
  void initState() {
    super.initState();
    _accumulatedMs = widget.startMs.toDouble();
    if (widget.endMs != null && widget.endMs! > widget.startMs) {
      widget.onDurationMs?.call(widget.endMs! - widget.startMs);
    }
    WidgetsBinding.instance.addPostFrameCallback((_) {
      if (mounted) widget.onReady?.call();
    });
    _syncPlayback();
  }

  void _syncPlayback() {
    if (widget.playing) {
      _lastTickAt = DateTime.now();
      _ticker ??= Timer.periodic(const Duration(milliseconds: 50), (_) {
        if (!mounted || !widget.playing) return;
        final now = DateTime.now();
        final prev = _lastTickAt ?? now;
        _lastTickAt = now;
        _accumulatedMs += now.difference(prev).inMilliseconds * widget.playbackRate;
        final pos = _accumulatedMs.round();
        widget.onPositionMs?.call(pos);
        final end = widget.endMs;
        if (end != null && end > widget.startMs && pos >= end && !_completed) {
          _completed = true;
          _ticker?.cancel();
          _ticker = null;
          widget.onCompleted?.call();
        }
      });
    } else {
      _lastTickAt = null;
      _ticker?.cancel();
      _ticker = null;
    }
  }

  @override
  void didUpdateWidget(covariant YouTubeEmbedView oldWidget) {
    super.didUpdateWidget(oldWidget);
    if (oldWidget.playToken != widget.playToken ||
        oldWidget.startMs != widget.startMs) {
      _accumulatedMs = widget.startMs.toDouble();
      _lastTickAt = widget.playing ? DateTime.now() : null;
      _completed = false;
      widget.onPositionMs?.call(widget.startMs);
      _syncPlayback();
      return;
    }
    if (oldWidget.playing != widget.playing) {
      _syncPlayback();
    }
  }

  @override
  void dispose() {
    _ticker?.cancel();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    return Container(
      color: const Color(0xFF0F172A),
      alignment: Alignment.center,
      padding: const EdgeInsets.all(20),
      child: Column(
        mainAxisSize: MainAxisSize.min,
        children: [
          Icon(
            widget.muted
                ? Icons.volume_off_rounded
                : Icons.ondemand_video_rounded,
            size: 42,
            color: Colors.white54,
          ),
          const SizedBox(height: 10),
          const Text(
            'YouTube 嵌入视频（当前端使用同步字幕时钟播放）',
            textAlign: TextAlign.center,
            style: TextStyle(
              color: Colors.white70,
              fontSize: 13,
              fontWeight: FontWeight.w600,
            ),
          ),
        ],
      ),
    );
  }
}
