import 'dart:async';
import 'dart:convert';
import 'dart:js_interop';
import 'dart:ui_web' as ui_web;

import 'package:flutter/foundation.dart';
import 'package:flutter/material.dart';
import 'package:web/web.dart' as web;

import '../../core/audio/volume_curve.dart';

/// Web YouTube nocookie IFrame Player API bridge via `postMessage`.
/// Strictly complies with YouTube ToS (no stream extraction or disk caching).
class YouTubeEmbedView extends StatefulWidget {
  final String embedUrl;
  final int startMs;
  final int? endMs;
  final bool playing;
  final ValueListenable<bool>? pauseListenable;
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
    this.pauseListenable,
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
  static int _viewCounter = 0;

  late final String _viewType;
  web.HTMLIFrameElement? _iframe;
  StreamSubscription<web.MessageEvent>? _msgSub;
  Timer? _interpTimer;
  DateTime? _lastSyncAt;
  int _lastSyncMs = 0;
  bool _isReady = false;
  bool _isPlayingRemote = false;
  bool _completed = false;
  bool _completedWhilePaused = false;
  bool _durationReported = false;
  bool _lastEffectivePlaying = true;

  bool get _effectivePlaying =>
      widget.playing && !(widget.pauseListenable?.value ?? false);

  void _handleExternalPauseChanged() {
    final shouldPlay = _effectivePlaying;
    if (shouldPlay == _lastEffectivePlaying) return;
    _lastEffectivePlaying = shouldPlay;
    if (!shouldPlay) {
      _lastSyncAt = null;
      if (_isReady) {
        _sendCommand('pauseVideo');
      }
    } else {
      if (_completedWhilePaused) {
        _completedWhilePaused = false;
        widget.onCompleted?.call();
        return;
      }
      if (_isPlayingRemote) {
        _lastSyncAt = DateTime.now();
      }
      if (_isReady) {
        _sendCommand('playVideo');
      }
    }
  }

  @override
  void initState() {
    super.initState();
    _lastEffectivePlaying = _effectivePlaying;
    widget.pauseListenable?.addListener(_handleExternalPauseChanged);
    _viewCounter += 1;
    _viewType = 'opencelst-yt-iframe-$_viewCounter';
    _lastSyncMs = widget.startMs;

    ui_web.platformViewRegistry.registerViewFactory(_viewType, (int viewId) {
      final iframe = web.HTMLIFrameElement()
        ..src = widget.embedUrl
        ..style.border = '0'
        ..style.width = '100%'
        ..style.height = '100%'
        ..allow =
            'accelerometer; autoplay; clipboard-write; encrypted-media; gyroscope; picture-in-picture'
        ..allowFullscreen = true;
      iframe.setAttribute('referrerpolicy', 'strict-origin-when-cross-origin');
      _iframe = iframe;
      iframe.addEventListener(
        'load',
        ((web.Event _) {
          _sendListeningHandshake();
        }).toJS,
      );
      return iframe;
    });

    _msgSub = web.window.onMessage.listen(_handleWindowMessage);

    _interpTimer = Timer.periodic(const Duration(milliseconds: 100), (_) {
      if (!mounted) return;
      final baseAt = _lastSyncAt;
      if (baseAt == null || !_effectivePlaying) return;
      if (!_isPlayingRemote && _isReady) return;
      final estMs = _lastSyncMs +
          (DateTime.now().difference(baseAt).inMilliseconds * widget.playbackRate).round();
      widget.onPositionMs?.call(estMs);
      final end = widget.endMs;
      if (end != null && end > widget.startMs && estMs >= end && !_completed) {
        _completed = true;
        _sendCommand('pauseVideo');
        widget.onCompleted?.call();
      }
    });
  }

  void _sendRaw(Map<String, dynamic> payload) {
    final win = _iframe?.contentWindow;
    if (win == null) return;
    try {
      win.postMessage(jsonEncode(payload).toJS, '*'.toJS);
    } catch (_) {}
  }

  void _sendListeningHandshake() {
    _sendRaw({'event': 'listening', 'id': _viewType});
    _sendRaw({'event': 'command', 'func': 'addEventListener', 'args': ['onReady']});
    _sendRaw({'event': 'command', 'func': 'addEventListener', 'args': ['onStateChange']});
  }

  void _sendCommand(String func, [List<dynamic> args = const []]) {
    _sendRaw({'event': 'command', 'func': func, 'args': args});
  }

  void _applyAudioAndPlaybackState({bool seek = false}) {
    if (widget.muted) {
      _sendCommand('mute');
    } else {
      _sendCommand('unMute');
      _sendCommand(
        'setVolume',
        [(perceptualPlaybackGain(widget.volume) * 100.0).round().clamp(0, 100)],
      );
    }
    _sendCommand('setPlaybackRate', [widget.playbackRate]);
    if (seek) {
      _completed = false;
      _completedWhilePaused = false;
      _lastSyncMs = widget.startMs;
      _lastSyncAt = _effectivePlaying ? DateTime.now() : null;
      _sendCommand('seekTo', [widget.startMs / 1000.0, true]);
    }
    if (_effectivePlaying) {
      _sendCommand('playVideo');
    } else {
      _lastSyncAt = null;
      _sendCommand('pauseVideo');
    }
  }

  void _handleWindowMessage(web.MessageEvent event) {
    if (!mounted) return;
    final origin = event.origin;
    if (!origin.contains('youtube-nocookie.com') && !origin.contains('youtube.com')) {
      return;
    }
    final raw = event.data;
    if (raw == null) return;
    try {
      final text = raw.dartify()?.toString() ?? '';
      if (text.isEmpty) return;
      final obj = jsonDecode(text) as Map<String, dynamic>;
      final evt = obj['event'] as String?;
      if (evt == 'onReady') {
        _isReady = true;
        _applyAudioAndPlaybackState(seek: widget.startMs > 0);
        widget.onReady?.call();
        return;
      }
      if (evt == 'infoDelivery') {
        final info = obj['info'] as Map<String, dynamic>?;
        if (info == null) return;
        final currentTime = (info['currentTime'] as num?)?.toDouble();
        if (currentTime != null) {
          final ms = (currentTime * 1000).round();
          _lastSyncMs = ms;
          _lastSyncAt = _effectivePlaying ? DateTime.now() : null;
          widget.onPositionMs?.call(ms);
          final end = widget.endMs;
          if (end != null && end > widget.startMs && ms >= end && !_completed) {
            _completed = true;
            _sendCommand('pauseVideo');
            if (_effectivePlaying) {
              widget.onCompleted?.call();
            } else {
              _completedWhilePaused = true;
            }
          }
        }
        final dur = (info['duration'] as num?)?.toDouble();
        if (dur != null && dur > 5 && !_durationReported) {
          _durationReported = true;
          final end = widget.endMs;
          if (end != null && end > widget.startMs) {
            widget.onDurationMs?.call(end - widget.startMs);
          } else {
            widget.onDurationMs?.call((dur * 1000).round());
          }
        }
        final state = (info['playerState'] as num?)?.toInt();
        if (state != null) {
          _isPlayingRemote = state == 1;
          if (!_effectivePlaying && state == 1) {
            _lastSyncAt = null;
            _sendCommand('pauseVideo');
          }
          if (state == 0 && !_completed) {
            _completed = true;
            if (_effectivePlaying) {
              widget.onCompleted?.call();
            } else {
              _completedWhilePaused = true;
            }
          }
        }
      }
    } catch (_) {}
  }

  @override
  void didUpdateWidget(covariant YouTubeEmbedView oldWidget) {
    super.didUpdateWidget(oldWidget);
    if (oldWidget.pauseListenable != widget.pauseListenable) {
      oldWidget.pauseListenable?.removeListener(_handleExternalPauseChanged);
      widget.pauseListenable?.addListener(_handleExternalPauseChanged);
    }
    if (!_isReady) {
      _lastEffectivePlaying = _effectivePlaying;
      return;
    }
    if (oldWidget.muted != widget.muted || oldWidget.volume != widget.volume) {
      if (widget.muted) {
        _sendCommand('mute');
      } else {
        _sendCommand('unMute');
        _sendCommand(
          'setVolume',
          [(perceptualPlaybackGain(widget.volume) * 100.0).round().clamp(0, 100)],
        );
      }
    }
    if (oldWidget.playbackRate != widget.playbackRate) {
      _sendCommand('setPlaybackRate', [widget.playbackRate]);
    }
    if (oldWidget.playToken != widget.playToken ||
        oldWidget.startMs != widget.startMs) {
      _lastEffectivePlaying = _effectivePlaying;
      _applyAudioAndPlaybackState(seek: true);
      return;
    }
    final shouldPlay = _effectivePlaying;
    if (shouldPlay != _lastEffectivePlaying) {
      _lastEffectivePlaying = shouldPlay;
      if (shouldPlay) {
        if (_completedWhilePaused) {
          _completedWhilePaused = false;
          widget.onCompleted?.call();
          return;
        }
        if (_isPlayingRemote) {
          _lastSyncAt = DateTime.now();
        }
        _sendCommand('playVideo');
      } else {
        _lastSyncAt = null;
        _sendCommand('pauseVideo');
      }
    }
  }

  @override
  void dispose() {
    widget.pauseListenable?.removeListener(_handleExternalPauseChanged);
    _interpTimer?.cancel();
    _msgSub?.cancel();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    return HtmlElementView(viewType: _viewType);
  }
}
