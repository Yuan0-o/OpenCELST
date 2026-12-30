import 'dart:async';
import 'dart:convert';
import 'dart:io' show Platform;

import 'package:flutter/foundation.dart';
import 'package:flutter/material.dart';
import 'package:webview_flutter/webview_flutter.dart';

import '../../core/audio/volume_curve.dart';

/// Native IO Vimeo embed view: uses `webview_flutter` on Android/iOS/MacOS when
/// initialized, and falls back to the HD poster + synchronized clock on Windows/Linux/tests.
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
  WebViewController? _controller;
  bool _useWebView = false;
  bool _webReady = false;
  bool _playerReady = false;
  bool _webFailed = false;
  bool _readyReported = false;
  bool _embedFailedReported = false;
  Timer? _loadTimeoutTimer;
  double _accumulatedMs = 0;
  DateTime? _lastTickAt;
  Timer? _ticker;
  bool _completed = false;
  bool _lastEffectivePlaying = true;
  bool _zoomed = false;

  bool get _effectivePlaying =>
      widget.playing && !(widget.pauseListenable?.value ?? false);

  bool get _isTestBinding => WidgetsBinding.instance.runtimeType
      .toString()
      .contains('TestWidgetsFlutterBinding');

  bool get _canUseNativeWebView =>
      (Platform.isAndroid || Platform.isIOS || Platform.isMacOS) &&
      !_isTestBinding;

  String _buildPlayerUrl(String rawUrl) {
    final parsed = Uri.tryParse(rawUrl.trim());
    if (parsed == null || parsed.host.toLowerCase() != 'player.vimeo.com') {
      return rawUrl.trim();
    }
    final params = <String, String>{};
    final h = parsed.queryParameters['h']?.trim();
    if (h != null && h.isNotEmpty) params['h'] = h;
    params['api'] = '1';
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

  String _buildHtml(String playerUrl) {
    final escapedUrl = const HtmlEscape(HtmlEscapeMode.attribute).convert(playerUrl);
    final pointerEvents = widget.backgroundMode ? 'none' : 'auto';
    return '<!DOCTYPE html><html><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width,initial-scale=1,maximum-scale=1">'
        '<style>*{box-sizing:border-box;-webkit-tap-highlight-color:transparent;outline:none;}'
        'html,body{margin:0;padding:0;width:100%;height:100%;background:transparent;overflow:hidden;}'
        'iframe{border:0;width:100%;height:100%;display:block;pointer-events:$pointerEvents;}</style>'
        '</head><body>'
        '<iframe id="vm" src="$escapedUrl" allow="autoplay; fullscreen; picture-in-picture" '
        'referrerpolicy="strict-origin-when-cross-origin" allowfullscreen '
        'onload="window.__ocVimeoSub&&window.__ocVimeoSub()"></iframe>'
        '<script>'
        'window.__ocVimeoCmd=function(method,value){'
        'var f=document.getElementById("vm");if(!f||!f.contentWindow)return;'
        'var p={method:method};if(value!==undefined&&value!==null)p.value=value;'
        'try{f.contentWindow.postMessage(JSON.stringify(p),"https://player.vimeo.com");}catch(e){}'
        '};'
        'window.__ocVimeoSub=function(){'
        'var evs=["ready","play","pause","timeupdate","ended","error"];'
        'for(var i=0;i<evs.length;i++){window.__ocVimeoCmd("addEventListener",evs[i]);}'
        '};'
        'window.addEventListener("message",function(e){'
        'if(!e||!e.origin||e.origin.toLowerCase().indexOf("vimeo.com")===-1)return;'
        'var obj=e.data;'
        'if(typeof obj==="string"){try{obj=JSON.parse(obj);}catch(err){return;}}'
        'if(obj&&obj.event&&window.OcVimeoBridge){'
        'try{window.OcVimeoBridge.postMessage(JSON.stringify({event:String(obj.event)}));}catch(err){}'
        '}'
        '});'
        '</script></body></html>';
  }

  void _reportReadyOnce() {
    if (_readyReported) return;
    _readyReported = true;
    widget.onReady?.call();
  }

  void _reportEmbedFailedOnce() {
    if (_embedFailedReported) return;
    _embedFailedReported = true;
    widget.onEmbedFailed?.call();
  }

  void _sendWebCommand(String method, [Object? value]) {
    final ctrl = _controller;
    if (ctrl == null || !_webReady || _webFailed) return;
    final arg = value == null ? 'null' : jsonEncode(value);
    unawaited(
      ctrl
          .runJavaScript(
            'window.__ocVimeoCmd && window.__ocVimeoCmd(${jsonEncode(method)}, $arg);',
          )
          .catchError((_) {}),
    );
  }

  void _applyWebPlaybackSettings({bool seek = false}) {
    if (widget.muted || widget.backgroundMode) {
      _sendWebCommand('setMuted', true);
      _sendWebCommand('setVolume', 0);
    } else {
      _sendWebCommand('setMuted', false);
      _sendWebCommand(
        'setVolume',
        perceptualPlaybackGain(widget.volume).clamp(0.0, 1.0),
      );
    }
    _sendWebCommand('setPlaybackRate', widget.playbackRate);
    if (seek || widget.startMs > 0) {
      _sendWebCommand('setCurrentTime', widget.startMs / 1000.0);
    }
    _sendWebCommand(_effectivePlaying ? 'play' : 'pause');
  }

  void _markPlayerReady() {
    _loadTimeoutTimer?.cancel();
    _loadTimeoutTimer = null;
    if (_webFailed || !mounted) return;
    if (!_playerReady) {
      setState(() {
        _webReady = true;
        _playerReady = true;
      });
    } else {
      _webReady = true;
    }
    _applyWebPlaybackSettings();
    _reportReadyOnce();
  }

  void _markWebViewFailed() {
    _loadTimeoutTimer?.cancel();
    _loadTimeoutTimer = null;
    if (!_webFailed && mounted) {
      setState(() {
        _webFailed = true;
        _useWebView = false;
        _playerReady = false;
      });
    } else {
      _webFailed = true;
      _useWebView = false;
      _playerReady = false;
    }
    _reportReadyOnce();
    _reportEmbedFailedOnce();
  }

  void _handleJsBridgeMessage(String raw) {
    if (!mounted || _webFailed || raw.isEmpty) return;
    try {
      final decoded = jsonDecode(raw);
      if (decoded is! Map) return;
      final evt = decoded['event']?.toString() ?? '';
      if (evt == 'ready' || evt == 'play' || evt == 'timeupdate') {
        if (!_playerReady) {
          _markPlayerReady();
        } else if (evt == 'ready') {
          _applyWebPlaybackSettings();
        }
      } else if (evt == 'error') {
        _markWebViewFailed();
      }
    } catch (_) {}
  }

  void _handleExternalPauseChanged() {
    final shouldPlay = _effectivePlaying;
    if (shouldPlay == _lastEffectivePlaying) return;
    _lastEffectivePlaying = shouldPlay;
    if (_useWebView) {
      _sendWebCommand(shouldPlay ? 'play' : 'pause');
    }
    _syncClock();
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

    if (_canUseNativeWebView) {
      try {
        final ctrl = WebViewController()
          ..setJavaScriptMode(JavaScriptMode.unrestricted)
          ..addJavaScriptChannel(
            'OcVimeoBridge',
            onMessageReceived: (JavaScriptMessage message) {
              _handleJsBridgeMessage(message.message);
            },
          )
          ..setNavigationDelegate(
            NavigationDelegate(
              onPageFinished: (_) {
                if (!mounted || _webFailed) return;
                _webReady = true;
                unawaited(
                  _controller
                      ?.runJavaScript(
                        'window.__ocVimeoSub && window.__ocVimeoSub();',
                      )
                      .catchError((_) {}),
                );
              },
              onWebResourceError: (WebResourceError error) {
                if (error.errorCode == -999) return;
                final failedUrl = (error.url ?? '').toLowerCase();
                if (error.isForMainFrame == true ||
                    failedUrl.contains('vimeo.com') ||
                    failedUrl.contains('vimeocdn.com')) {
                  _markWebViewFailed();
                }
              },
              onHttpError: (HttpResponseError error) {
                final status = error.response?.statusCode ?? 0;
                if (status < 400) return;
                final reqUrl = error.request?.uri.toString().toLowerCase() ?? '';
                if (reqUrl.isEmpty || reqUrl.contains('vimeo.com')) {
                  _markWebViewFailed();
                }
              },
            ),
          )
          ..loadHtmlString(
            _buildHtml(_buildPlayerUrl(widget.embedUrl)),
            baseUrl: 'https://opencelst.cv',
          );
        unawaited(ctrl.setBackgroundColor(Colors.transparent).catchError((_) {}));
        _controller = ctrl;
        _useWebView = true;
        _loadTimeoutTimer = Timer(const Duration(seconds: 5), () {
          if (mounted && !_playerReady && !_webFailed) {
            _markWebViewFailed();
          }
        });
      } catch (_) {
        _controller = null;
        _useWebView = false;
      }
    }

    WidgetsBinding.instance.addPostFrameCallback((_) {
      if (!mounted) return;
      if (!_useWebView) {
        _reportReadyOnce();
        if (!_isTestBinding) {
          _reportEmbedFailedOnce();
        }
      }
      setState(() => _zoomed = true);
    });
    _syncClock();
  }

  void _syncClock() {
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
        if (!widget.backgroundMode &&
            end != null &&
            end > widget.startMs &&
            pos >= end &&
            !_completed) {
          _completed = true;
          _ticker?.cancel();
          _ticker = null;
          if (_useWebView) _sendWebCommand('pause');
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
    if (_useWebView) {
      if (oldWidget.muted != widget.muted || oldWidget.volume != widget.volume) {
        if (widget.muted || widget.backgroundMode) {
          _sendWebCommand('setMuted', true);
          _sendWebCommand('setVolume', 0);
        } else {
          _sendWebCommand('setMuted', false);
          _sendWebCommand(
            'setVolume',
            perceptualPlaybackGain(widget.volume).clamp(0.0, 1.0),
          );
        }
      }
      if (oldWidget.playbackRate != widget.playbackRate) {
        _sendWebCommand('setPlaybackRate', widget.playbackRate);
      }
    }
    if (oldWidget.playToken != widget.playToken ||
        oldWidget.startMs != widget.startMs) {
      _accumulatedMs = widget.startMs.toDouble();
      _lastEffectivePlaying = _effectivePlaying;
      _lastTickAt = _effectivePlaying ? DateTime.now() : null;
      _completed = false;
      if (_useWebView) {
        _sendWebCommand('setCurrentTime', widget.startMs / 1000.0);
        _sendWebCommand(_effectivePlaying ? 'play' : 'pause');
      }
      widget.onPositionMs?.call(widget.startMs);
      _syncClock();
      return;
    }
    final shouldPlay = _effectivePlaying;
    if (shouldPlay != _lastEffectivePlaying) {
      _lastEffectivePlaying = shouldPlay;
      if (_useWebView) _sendWebCommand(shouldPlay ? 'play' : 'pause');
      _syncClock();
    }
  }

  @override
  void dispose() {
    widget.pauseListenable?.removeListener(_handleExternalPauseChanged);
    _loadTimeoutTimer?.cancel();
    _ticker?.cancel();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    final poster = (widget.posterUrl ?? '').trim();
    final backdrop = poster.isNotEmpty
        ? AnimatedScale(
            scale: _zoomed ? 1.06 : 1.0,
            duration: const Duration(seconds: 12),
            curve: Curves.easeOut,
            child: Image.network(
              poster,
              fit: BoxFit.cover,
              width: double.infinity,
              height: double.infinity,
              errorBuilder: (_, __, ___) =>
                  const ColoredBox(color: Colors.black),
            ),
          )
        : const ColoredBox(color: Colors.black);

    if (_useWebView && _controller != null && !_webFailed) {
      return Stack(
        fit: StackFit.expand,
        children: [
          backdrop,
          IgnorePointer(
            ignoring: !_playerReady || widget.backgroundMode,
            child: AnimatedOpacity(
              opacity: _playerReady ? 1.0 : 0.0,
              duration: const Duration(milliseconds: 220),
              child: WebViewWidget(controller: _controller!),
            ),
          ),
        ],
      );
    }
    return backdrop;
  }
}
