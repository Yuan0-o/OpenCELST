import 'dart:async';

import 'package:flutter/foundation.dart';
import 'package:flutter/material.dart';

/// Fallback Vimeo embed view for unsupported targets.
/// Drives a synchronized local clock and shows the poster image without extra text chrome.
class VimeoEmbedView extends StatefulWidget {
  final String embedUrl;
  final String? posterUrl;
  final bool backgroundMode;
  final int startMs;
  final int? endMs;
  final bool playing;
  final ValueListenable<bool>? pauseListenable;
  final bool muted;
  final double volume;
  final double playbackRate;
  final int playToken;
  final ValueChanged<int>? onPositionMs;
  final ValueChanged<int>? onDurationMs;
  final VoidCallback? onReady;
  final VoidCallback? onCompleted;
  final VoidCallback? onEmbedFailed;

  const VimeoEmbedView({
    super.key,
    required this.embedUrl,
    this.posterUrl,
    this.backgroundMode = false,
    this.startMs = 0,
    this.endMs,
    this.playing = true,
    this.pauseListenable,
    this.muted = false,
    this.volume = 1.0,
    this.playbackRate = 1.0,
    this.playToken = 0,
    this.onPositionMs,
    this.onDurationMs,
    this.onReady,
    this.onCompleted,
    this.onEmbedFailed,
  });

  @override
  State<VimeoEmbedView> createState() => _VimeoEmbedViewState();
}

class _VimeoEmbedViewState extends State<VimeoEmbedView> {
  double _accumulatedMs = 0;
  DateTime? _lastTickAt;
  Timer? _ticker;
  bool _completed = false;
  bool _lastEffectivePlaying = true;
  bool _zoomed = false;

  bool get _effectivePlaying =>
      widget.playing && !(widget.pauseListenable?.value ?? false);

  void _handleExternalPauseChanged() {
    final shouldPlay = _effectivePlaying;
    if (shouldPlay == _lastEffectivePlaying) return;
    _lastEffectivePlaying = shouldPlay;
    _syncPlayback();
  }

  @override
  void initState() {
    super.initState();
    _lastEffectivePlaying = _effectivePlaying;
    widget.pauseListenable?.addListener(_handleExternalPauseChanged);
    _accumulatedMs = widget.startMs.toDouble();
    if (widget.endMs != null && widget.endMs! > widget.startMs) {
      widget.onDurationMs?.call(widget.endMs! - widget.startMs);
    }
    WidgetsBinding.instance.addPostFrameCallback((_) {
      if (!mounted) return;
      widget.onReady?.call();
      setState(() => _zoomed = true);
    });
    _syncPlayback();
  }

  void _syncPlayback() {
    if (_effectivePlaying && !_completed) {
      _lastTickAt = DateTime.now();
      _ticker ??= Timer.periodic(const Duration(milliseconds: 50), (_) {
        if (!mounted || !_effectivePlaying) {
          _lastTickAt = null;
          return;
        }
        final now = DateTime.now();
        final prev = _lastTickAt;
        _lastTickAt = now;
        if (prev == null) return;
        _accumulatedMs +=
            now.difference(prev).inMilliseconds * widget.playbackRate;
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
  void didUpdateWidget(covariant VimeoEmbedView oldWidget) {
    super.didUpdateWidget(oldWidget);
    if (oldWidget.pauseListenable != widget.pauseListenable) {
      oldWidget.pauseListenable?.removeListener(_handleExternalPauseChanged);
      widget.pauseListenable?.addListener(_handleExternalPauseChanged);
    }
    if (oldWidget.playToken != widget.playToken ||
        oldWidget.startMs != widget.startMs) {
      _accumulatedMs = widget.startMs.toDouble();
      _lastEffectivePlaying = _effectivePlaying;
      _lastTickAt = _effectivePlaying ? DateTime.now() : null;
      _completed = false;
      widget.onPositionMs?.call(widget.startMs);
      _syncPlayback();
      return;
    }
    final shouldPlay = _effectivePlaying;
    if (shouldPlay != _lastEffectivePlaying) {
      _lastEffectivePlaying = shouldPlay;
      _syncPlayback();
    }
  }

  @override
  void dispose() {
    widget.pauseListenable?.removeListener(_handleExternalPauseChanged);
    _ticker?.cancel();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    final poster = (widget.posterUrl ?? '').trim();
    if (poster.isNotEmpty) {
      return ColoredBox(
        color: Colors.black,
        child: AnimatedScale(
          scale: _zoomed ? 1.06 : 1.0,
          duration: const Duration(seconds: 12),
          curve: Curves.easeOut,
          child: Image.network(
            poster,
            fit: BoxFit.cover,
            width: double.infinity,
            height: double.infinity,
            errorBuilder: (_, __, ___) => const ColoredBox(color: Colors.black),
          ),
        ),
      );
    }
    return const ColoredBox(
      color: Colors.black,
      child: Center(
        child: Icon(
          Icons.ondemand_video_rounded,
          size: 42,
          color: Colors.white54,
        ),
      ),
    );
  }
}
