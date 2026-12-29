import 'dart:async';
import 'dart:js_interop';
import 'dart:ui_web' as ui_web;

import 'package:flutter/material.dart';
import 'package:web/web.dart' as web;

import '../../core/browser/in_app_browser_download.dart';
import '../../core/navigation/online_assessment_router.dart';

class InAppWebControllerHandle {
  final Future<void> Function() reload;
  final Future<bool> Function() canGoBack;
  final Future<void> Function() goBack;
  final Future<bool> Function() canGoForward;
  final Future<void> Function() goForward;
  final Future<void> Function(String url) loadUrl;
  final Future<void> Function(bool desktopMode)? setDesktopMode;

  const InAppWebControllerHandle({
    required this.reload,
    required this.canGoBack,
    required this.canGoForward,
    required this.goBack,
    required this.goForward,
    required this.loadUrl,
    this.setDesktopMode,
  });
}

bool get isNativeWebViewSupported => true;

Future<void> clearWebViewBrowsingData() async {
  // Cross-origin iframe cookies/cache cannot be cleared from JS due to SOP.
}

int _iframeCounter = 0;

Widget buildInAppWebView({
  required String url,
  required ValueChanged<String>? onTitleChanged,
  required ValueChanged<String>? onUrlChanged,
  required ValueChanged<double>? onProgressChanged,
  required ValueChanged<InAppWebControllerHandle>? onControllerReady,
  required VoidCallback? onError,
  ValueChanged<String>? onInterceptOnlineAssessment,
  ValueChanged<BrowserDownloadRequest>? onDownloadRequested,
  void Function(bool canGoBack, bool canGoForward)? onHistoryChanged,
  ValueChanged<String>? onOpenNewTab,
  Color? backgroundColor,
}) {
  return _WebIframeHost(
    url: url,
    onUrlChanged: onUrlChanged,
    onProgressChanged: onProgressChanged,
    onControllerReady: onControllerReady,
    onInterceptOnlineAssessment: onInterceptOnlineAssessment,
    onDownloadRequested: onDownloadRequested,
    onHistoryChanged: onHistoryChanged,
  );
}

class _WebIframeHost extends StatefulWidget {
  final String url;
  final ValueChanged<String>? onUrlChanged;
  final ValueChanged<double>? onProgressChanged;
  final ValueChanged<InAppWebControllerHandle>? onControllerReady;
  final ValueChanged<String>? onInterceptOnlineAssessment;
  final ValueChanged<BrowserDownloadRequest>? onDownloadRequested;
  final void Function(bool canGoBack, bool canGoForward)? onHistoryChanged;

  const _WebIframeHost({
    required this.url,
    this.onUrlChanged,
    this.onProgressChanged,
    this.onControllerReady,
    this.onInterceptOnlineAssessment,
    this.onDownloadRequested,
    this.onHistoryChanged,
  });

  @override
  State<_WebIframeHost> createState() => _WebIframeHostState();
}

class _WebIframeHostState extends State<_WebIframeHost> {
  late final String _viewType;
  late final web.HTMLIFrameElement _iframe;
  final List<String> _history = [];
  int _historyIndex = -1;
  bool _intercepted = false;
  String _loadedUrl = '';
  JSFunction? _loadListener;
  JSFunction? _messageListener;

  void _triggerIntercept(String targetUrl) {
    if (_intercepted || !mounted) return;
    _intercepted = true;
    try {
      _iframe.src = 'about:blank';
    } catch (_) {}
    widget.onInterceptOnlineAssessment?.call(targetUrl);
  }

  void _emitHistory() {
    widget.onHistoryChanged?.call(
      _historyIndex > 0,
      _historyIndex >= 0 && _historyIndex < _history.length - 1,
    );
  }

  Future<void> _navigateTo(String rawUrl, {bool pushHistory = true}) async {
    final clean = rawUrl.trim();
    if (clean.isEmpty) return;
    if (isOnlineAssessmentUrl(clean)) {
      _triggerIntercept(clean);
      return;
    }
    if (isLikelyDownloadUrl(clean)) {
      widget.onDownloadRequested?.call(BrowserDownloadRequest(url: clean));
      return;
    }
    final uri = Uri.tryParse(clean);
    if (uri == null || (uri.scheme != 'http' && uri.scheme != 'https')) return;
    final target = uri.toString();
    _loadedUrl = target;
    widget.onProgressChanged?.call(0.35);
    _iframe.src = target;
    if (pushHistory) {
      if (_historyIndex < _history.length - 1) {
        _history.removeRange(_historyIndex + 1, _history.length);
      }
      _history.add(target);
      _historyIndex = _history.length - 1;
    }
    widget.onUrlChanged?.call(target);
    _emitHistory();
  }

  @override
  void initState() {
    super.initState();
    _iframeCounter += 1;
    _viewType = 'oc-in-app-browser-$_iframeCounter';
    final cleanInitial = widget.url.trim();
    final initialIsAssessment = isOnlineAssessmentUrl(cleanInitial);
    final initialIsDownload = isLikelyDownloadUrl(cleanInitial);
    _iframe = web.HTMLIFrameElement()
      ..src = (initialIsAssessment || initialIsDownload)
          ? 'about:blank'
          : cleanInitial
      ..style.border = '0'
      ..style.width = '100%'
      ..style.height = '100%'
      ..setAttribute('referrerpolicy', 'no-referrer-when-downgrade');

    if (!initialIsAssessment && !initialIsDownload && cleanInitial.isNotEmpty) {
      _loadedUrl = cleanInitial;
      _history.add(cleanInitial);
      _historyIndex = 0;
    }

    _messageListener = ((web.Event event) {
      if (_intercepted || !mounted) return;
      try {
        if (!event.isA<web.MessageEvent>()) return;
        final me = event as web.MessageEvent;
        final JSAny? src = me.source;
        final JSAny? win = _iframe.contentWindow;
        if (win != null && src != null && src != win) return;
        final data = me.data.dartify();
        if (data is Map) {
          final type = data['type']?.toString() ?? '';
          if (type == 'oc-in-app-browser-return-app') {
            final u = data['url']?.toString() ?? '';
            if (isOnlineAssessmentUrl(u)) {
              _triggerIntercept(u);
            }
          } else if (type == 'oc-in-app-browser-download') {
            final u = data['url']?.toString().trim() ?? '';
            final uri = Uri.tryParse(u);
            if (uri != null && (uri.scheme == 'http' || uri.scheme == 'https')) {
              final filename = data['filename']?.toString().trim();
              widget.onDownloadRequested?.call(
                BrowserDownloadRequest(
                  url: uri.toString(),
                  suggestedFilename:
                      (filename != null && filename.isNotEmpty) ? filename : null,
                ),
              );
            }
          }
        }
      } catch (_) {}
    }).toJS;
    web.window.addEventListener('message', _messageListener);

    _loadListener = ((web.Event _) {
      if (_intercepted || !mounted) return;
      try {
        final href = _iframe.contentWindow?.location.href;
        if (href != null && isOnlineAssessmentUrl(href)) {
          _triggerIntercept(href);
          return;
        }
        if (href != null && href.startsWith('http')) {
          _loadedUrl = href;
          widget.onUrlChanged?.call(href);
        }
      } catch (_) {
        // Cross-origin access throws SecurityError; ignore and send handshake.
      }
      try {
        _iframe.contentWindow?.postMessage(
          <String, Object?>{'type': 'oc-in-app-browser-host'}.jsify(),
          '*'.toJS,
        );
      } catch (_) {}
      if (!_intercepted) {
        widget.onProgressChanged?.call(1.0);
      }
    }).toJS;
    _iframe.addEventListener('load', _loadListener);

    ui_web.platformViewRegistry.registerViewFactory(
      _viewType,
      (int viewId) => _iframe,
    );
    WidgetsBinding.instance.addPostFrameCallback((_) {
      if (!mounted) return;
      if (initialIsAssessment) {
        _triggerIntercept(cleanInitial);
        return;
      }
      if (initialIsDownload) {
        widget.onDownloadRequested?.call(
          BrowserDownloadRequest(url: cleanInitial),
        );
      } else {
        widget.onProgressChanged?.call(0.4);
      }
      _emitHistory();
      widget.onControllerReady?.call(
        InAppWebControllerHandle(
          reload: () async {
            final current = (_historyIndex >= 0 && _historyIndex < _history.length)
                ? _history[_historyIndex]
                : _iframe.src;
            if (current.isEmpty || current == 'about:blank') return;
            widget.onProgressChanged?.call(0.35);
            _iframe.src = 'about:blank';
            await Future<void>.delayed(const Duration(milliseconds: 30));
            if (mounted) _iframe.src = current;
          },
          canGoBack: () async => _historyIndex > 0,
          canGoForward: () async =>
              _historyIndex >= 0 && _historyIndex < _history.length - 1,
          goBack: () async {
            if (_historyIndex > 0) {
              _historyIndex -= 1;
              await _navigateTo(_history[_historyIndex], pushHistory: false);
            }
          },
          goForward: () async {
            if (_historyIndex >= 0 && _historyIndex < _history.length - 1) {
              _historyIndex += 1;
              await _navigateTo(_history[_historyIndex], pushHistory: false);
            }
          },
          loadUrl: (String nextUrl) => _navigateTo(nextUrl, pushHistory: true),
        ),
      );
    });
  }

  @override
  void didUpdateWidget(covariant _WebIframeHost oldWidget) {
    super.didUpdateWidget(oldWidget);
    final next = widget.url.trim();
    if (next != oldWidget.url.trim() && next != _loadedUrl && next.isNotEmpty) {
      _intercepted = false;
      unawaited(_navigateTo(next, pushHistory: true));
    }
  }

  @override
  void dispose() {
    final ml = _messageListener;
    _messageListener = null;
    if (ml != null) {
      try {
        web.window.removeEventListener('message', ml);
      } catch (_) {}
    }
    final ll = _loadListener;
    _loadListener = null;
    if (ll != null) {
      try {
        _iframe.removeEventListener('load', ll);
      } catch (_) {}
    }
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    return HtmlElementView(viewType: _viewType);
  }
}
