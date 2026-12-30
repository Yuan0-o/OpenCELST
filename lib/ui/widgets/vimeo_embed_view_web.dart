import 'dart:async';
import 'dart:convert';
import 'dart:js_interop';
import 'dart:ui_web' as ui_web;

import 'package:flutter/foundation.dart';
import 'package:flutter/material.dart';
import 'package:web/web.dart' as web;

import '../../core/audio/volume_curve.dart';

/// Web Vimeo IFrame Player bridge via raw `window.postMessage` JSON protocol.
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
  static int _viewCounter = 0;

  late final String _viewType;
  late final String _playerUrl;
  web.HTMLIFrameElement? _iframe;
  StreamSubscription<web.MessageEvent>? _msgSub;
  Timer? _interpTimer;
  DateTime? _lastSyncAt;
  int _lastSyncMs = 0;
  bool _isReady = false;
  bool _isPlayingRemote = false;
  bool _webFailed = false;
  bool _readyReported = false;
  bool _embedFailedReported = false;
  Timer? _loadTimeoutTimer;
  bool _completed = false;
  bool _completedWhilePaused = false;
  bool _durationReported = false;
  bool _lastEffectivePlaying = true;

  bool get _effectivePlaying =>
      widget.playing && !(widget.pauseListenable?.value ?? false);

  String _buildPlayerUrl(String rawUrl, String playerId) {
    final parsed = Uri.tryParse(rawUrl.trim());
    if (parsed == null || parsed.host.toLowerCase() != 'player.vimeo.com') {
      return rawUrl.trim();
    }
    final params = <String, String>{};
    final h = parsed.queryParameters['h']?.trim();
    if (h != null && h.isNotEmpty) params['h'] = h;
    params['api'] = '1';
    params['player_id'] = playerId;
    params['dnt'] = '1';
    params['autopause'] = '0';
    params['badge'] = '0';
    params['controls'] = '0';
    params['title'] = '0';
    params['byline'] = '0';
    params['portrait'] = '0';
    params['playsinline'] = '1';
    if (widget.backgroundMode) {
      params['muted'] = '1';
      params['autoplay'] = '1';
      params['loop'] = '1';
    } else if (widget.muted) {
      params['muted'] = '1';
    }
    return Uri.https('player.vimeo.com', parsed.path, params).toString();
  }

  void _reportReadyOnce() {
    if (_readyReported) return;
    _readyReported = true;
    widget.onReady?.call();
  }

  void _markWebFailed() {
    _loadTimeoutTimer?.cancel();
    _loadTimeoutTimer = null;
    if (!_webFailed && mounted) {
      setState(() => _webFailed = true);
    } else {
      _webFailed = true;
    }
    _reportReadyOnce();
    if (!_embedFailedReported) {
      _embedFailedReported = true;
      widget.onEmbedFailed?.call();
    }
  }

  void _handleExternalPauseChanged() {
    final shouldPlay = _effectivePlaying;
    if (shouldPlay == _lastEffectivePlaying) return;
    _lastEffectivePlaying = shouldPlay;
    if (!shouldPlay) {
      _lastSyncAt = null;
      if (_isReady) _sendCommand('pause');
    } else {
      if (_completedWhilePaused) {
        _completedWhilePaused = false;
        widget.onCompleted?.call();
        return;
      }
      if (_isPlayingRemote) _lastSyncAt = DateTime.now();
      if (_isReady) _sendCommand('play');
    }
  }

  @override
  void initState() {
    super.initState();
    _lastEffectivePlaying = _effectivePlaying;
    widget.pauseListenable?.addListener(_handleExternalPauseChanged);
    _viewCounter += 1;
    _viewType = 'opencelst-vimeo-iframe-$_viewCounter';
    _playerUrl = _buildPlayerUrl(widget.embedUrl, _viewType);
    _lastSyncMs = widget.startMs;

    ui_web.platformViewRegistry.registerViewFactory(_viewType, (int viewId) {
      final iframe = web.HTMLIFrameElement()
        ..src = _playerUrl
        ..style.border = '0'
        ..style.width = '100%'
        ..style.height = '100%'
        ..allow = 'autoplay; fullscreen; picture-in-picture'
        ..allowFullscreen = true;
      iframe.style.setProperty('outline', 'none');
      iframe.style.setProperty('opacity', '0');
      iframe.style.setProperty('transition', 'opacity 220ms ease');
      iframe.style.setProperty(
        'pointer-events',
        widget.backgroundMode ? 'none' : 'auto',
      );
      iframe.setAttribute('referrerpolicy', 'strict-origin-when-cross-origin');
      iframe.setAttribute('tabindex', '-1');
      _iframe = iframe;
      iframe.addEventListener(
        'load',
        ((web.Event _) {
          _subscribeEvents();
        }).toJS,
      );
      return iframe;
    });

    _msgSub = web.window.onMessage.listen(_handleWindowMessage);

    _loadTimeoutTimer = Timer(const Duration(seconds: 5), () {
      if (mounted && !_isReady && !_webFailed) {
        _markWebFailed();
      }
    });

    _interpTimer = Timer.periodic(const Duration(milliseconds: 100), (_) {
      if (!mounted) return;
      final baseAt = _lastSyncAt;
      if (baseAt == null || !_effectivePlaying) return;
      if (!_isPlayingRemote && _isReady) return;
      final estMs = _lastSyncMs +
          (DateTime.now().difference(baseAt).inMilliseconds *
                  widget.playbackRate)
              .round();
      widget.onPositionMs?.call(estMs);
      final end = widget.endMs;
      if (!widget.backgroundMode &&
          end != null &&
          end > widget.startMs &&
          estMs >= end &&
          !_completed) {
        _completed = true;
        _sendCommand('pause');
        widget.onCompleted?.call();
      }
    });
  }

  void _sendCommand(String method, [Object? value]) {
    final win = _iframe?.contentWindow;
    if (win == null) return;
    final payload = <String, dynamic>{'method': method};
    if (value != null) payload['value'] = value;
    try {
      win.postMessage(jsonEncode(payload).toJS, 'https://player.vimeo.com'.toJS);
    } catch (_) {}
  }

  void _subscribeEvents() {
    _sendCommand('addEventListener', 'ready');
    _sendCommand('addEventListener', 'timeupdate');
    _sendCommand('addEventListener', 'play');
    _sendCommand('addEventListener', 'pause');
    _sendCommand('addEventListener', 'ended');
    _sendCommand('addEventListener', 'error');
  }

  void _applyAudioAndPlaybackState({bool seek = false}) {
    if (widget.muted || widget.backgroundMode) {
      _sendCommand('setMuted', true);
      _sendCommand('setVolume', 0);
    } else {
      _sendCommand('setMuted', false);
      _sendCommand(
        'setVolume',
        perceptualPlaybackGain(widget.volume).clamp(0.0, 1.0),
      );
    }
    _sendCommand('setPlaybackRate', widget.playbackRate);
    if (seek) {
      _completed = false;
      _completedWhilePaused = false;
      _lastSyncMs = widget.startMs;
      _lastSyncAt = _effectivePlaying ? DateTime.now() : null;
      _sendCommand('setCurrentTime', widget.startMs / 1000.0);
    }
    if (_effectivePlaying) {
      _sendCommand('play');
    } else {
      _lastSyncAt = null;
      _sendCommand('pause');
    }
  }

  void _handleWindowMessage(web.MessageEvent event) {
    if (!mounted) return;
    final origin = event.origin.toLowerCase();
    if (!origin.contains('vimeo.com')) return;
    final raw = event.data;
    if (raw == null) return;
    try {
      final dartVal = raw.dartify();
      Map<String, dynamic>? obj;
      if (dartVal is String && dartVal.isNotEmpty) {
        final decoded = jsonDecode(dartVal);
        if (decoded is Map<String, dynamic>) obj = decoded;
      } else if (dartVal is Map) {
        obj = dartVal.map((k, v) => MapEntry(k.toString(), v));
      }
      if (obj == null) return;
      final pid = obj['player_id']?.toString();
      if (pid != null && pid.isNotEmpty && pid != _viewType) return;
      final evt = obj['event']?.toString();
      if (evt == 'error') {
        _markWebFailed();
        return;
      }
      if (evt == 'ready') {
        _loadTimeoutTimer?.cancel();
        _loadTimeoutTimer = null;
        _isReady = true;
        _iframe?.style.setProperty('opacity', '1');
        _subscribeEvents();
        _applyAudioAndPlaybackState(seek: widget.startMs > 0);
        _reportReadyOnce();
        return;
      }
      if (evt == 'play') {
        _loadTimeoutTimer?.cancel();
        _loadTimeoutTimer = null;
        if (!_isReady) {
          _isReady = true;
          _iframe?.style.setProperty('opacity', '1');
          _reportReadyOnce();
        }
        _isPlayingRemote = true;
        if (!_effectivePlaying) {
          _lastSyncAt = null;
          _sendCommand('pause');
        } else {
          _lastSyncAt = DateTime.now();
        }
        return;
      }
      if (evt == 'pause') {
        _isPlayingRemote = false;
        _lastSyncAt = null;
        return;
      }
      if (evt == 'timeupdate') {
        if (!_isReady) {
          _loadTimeoutTimer?.cancel();
          _loadTimeoutTimer = null;
          _isReady = true;
          _iframe?.style.setProperty('opacity', '1');
          _reportReadyOnce();
        }
        final data = obj['data'];
        if (data is Map) {
          final secs = (data['seconds'] as num?)?.toDouble();
          if (secs != null) {
            final ms = (secs * 1000).round();
            _lastSyncMs = ms;
            _lastSyncAt = _effectivePlaying ? DateTime.now() : null;
            widget.onPositionMs?.call(ms);
            final end = widget.endMs;
            if (!widget.backgroundMode &&
                end != null &&
                end > widget.startMs &&
                ms >= end &&
                !_completed) {
              _completed = true;
              _sendCommand('pause');
              if (_effectivePlaying) {
                widget.onCompleted?.call();
              } else {
                _completedWhilePaused = true;
              }
            }
          }
          final dur = (data['duration'] as num?)?.toDouble();
          if (dur != null && dur > 5 && !_durationReported) {
            _durationReported = true;
            final end = widget.endMs;
            if (end != null && end > widget.startMs) {
              widget.onDurationMs?.call(end - widget.startMs);
            } else {
              widget.onDurationMs?.call((dur * 1000).round());
            }
          }
        }
        return;
      }
      if (evt == 'ended' && !widget.backgroundMode && !_completed) {
        _completed = true;
        if (_effectivePlaying) {
          widget.onCompleted?.call();
        } else {
          _completedWhilePaused = true;
        }
      }
    } catch (_) {}
  }

  @override
  void didUpdateWidget(covariant VimeoEmbedView oldWidget) {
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
      if (widget.muted || widget.backgroundMode) {
        _sendCommand('setMuted', true);
        _sendCommand('setVolume', 0);
      } else {
        _sendCommand('setMuted', false);
        _sendCommand(
          'setVolume',
          perceptualPlaybackGain(widget.volume).clamp(0.0, 1.0),
        );
      }
    }
    if (oldWidget.playbackRate != widget.playbackRate) {
      _sendCommand('setPlaybackRate', widget.playbackRate);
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
        if (_isPlayingRemote) _lastSyncAt = DateTime.now();
        _sendCommand('play');
      } else {
        _lastSyncAt = null;
        _sendCommand('pause');
      }
    }
  }

  @override
  void dispose() {
    widget.pauseListenable?.removeListener(_handleExternalPauseChanged);
    _loadTimeoutTimer?.cancel();
    _interpTimer?.cancel();
    _msgSub?.cancel();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    final poster = (widget.posterUrl ?? '').trim();
    return Stack(
      fit: StackFit.expand,
      children: [
        if (poster.isNotEmpty)
          Image.network(
            poster,
            fit: BoxFit.cover,
            errorBuilder: (_, __, ___) => const ColoredBox(color: Colors.black),
          )
        else
          const ColoredBox(color: Colors.black),
        if (!_webFailed) HtmlElementView(viewType: _viewType),
      ],
    );
  }
}
