import 'dart:io' show Platform;

import 'package:flutter/material.dart';
import 'package:webview_flutter/webview_flutter.dart';

import '../../core/navigation/online_assessment_router.dart';

class InAppWebControllerHandle {
  final Future<void> Function() reload;
  final Future<bool> Function() canGoBack;
  final Future<void> Function() goBack;
  final Future<bool> Function() canGoForward;
  final Future<void> Function() goForward;

  const InAppWebControllerHandle({
    required this.reload,
    required this.canGoBack,
    required this.canGoForward,
    required this.goBack,
    required this.goForward,
  });
}

/// Native single-process in-app WebView is active on Android, iOS, and macOS.
/// Windows and Linux use the lightweight in-app HTTP reader fallback to avoid
/// bundling Chromium/CEF or spawning an external background browser process.
bool get isNativeWebViewSupported =>
    Platform.isAndroid || Platform.isIOS || Platform.isMacOS;

Widget buildInAppWebView({
  required String url,
  required ValueChanged<String>? onTitleChanged,
  required ValueChanged<String>? onUrlChanged,
  required ValueChanged<double>? onProgressChanged,
  required ValueChanged<InAppWebControllerHandle>? onControllerReady,
  required VoidCallback? onError,
  ValueChanged<String>? onInterceptOnlineAssessment,
}) {
  if (!isNativeWebViewSupported) {
    return const SizedBox.shrink();
  }
  return _NativeWebViewHost(
    url: url,
    onTitleChanged: onTitleChanged,
    onUrlChanged: onUrlChanged,
    onProgressChanged: onProgressChanged,
    onControllerReady: onControllerReady,
    onError: onError,
    onInterceptOnlineAssessment: onInterceptOnlineAssessment,
  );
}

class _NativeWebViewHost extends StatefulWidget {
  final String url;
  final ValueChanged<String>? onTitleChanged;
  final ValueChanged<String>? onUrlChanged;
  final ValueChanged<double>? onProgressChanged;
  final ValueChanged<InAppWebControllerHandle>? onControllerReady;
  final VoidCallback? onError;
  final ValueChanged<String>? onInterceptOnlineAssessment;

  const _NativeWebViewHost({
    required this.url,
    this.onTitleChanged,
    this.onUrlChanged,
    this.onProgressChanged,
    this.onControllerReady,
    this.onError,
    this.onInterceptOnlineAssessment,
  });

  @override
  State<_NativeWebViewHost> createState() => _NativeWebViewHostState();
}

class _NativeWebViewHostState extends State<_NativeWebViewHost> {
  late final WebViewController _controller;
  bool _intercepted = false;

  bool _maybeIntercept(String rawUrl) {
    final clean = rawUrl.trim();
    if (!isOnlineAssessmentUrl(clean)) return false;
    if (!_intercepted && mounted) {
      _intercepted = true;
      widget.onInterceptOnlineAssessment?.call(clean);
    }
    return true;
  }

  @override
  void initState() {
    super.initState();
    _controller = WebViewController()
      ..setJavaScriptMode(JavaScriptMode.unrestricted)
      ..addJavaScriptChannel(
        'OpenCelstInAppBrowser',
        onMessageReceived: (JavaScriptMessage message) {
          _maybeIntercept(message.message.trim());
        },
      )
      ..setNavigationDelegate(
        NavigationDelegate(
          onNavigationRequest: (NavigationRequest request) {
            if (_maybeIntercept(request.url)) {
              return NavigationDecision.prevent;
            }
            return NavigationDecision.navigate;
          },
          onPageStarted: (String startedUrl) {
            _maybeIntercept(startedUrl);
          },
          onUrlChange: (UrlChange change) {
            final u = change.url;
            if (u != null) {
              _maybeIntercept(u);
            }
          },
          onProgress: (progress) {
            if (!_intercepted) {
              widget.onProgressChanged?.call((progress.clamp(0, 100)) / 100.0);
            }
          },
          onPageFinished: (finishedUrl) async {
            if (_maybeIntercept(finishedUrl)) return;
            widget.onProgressChanged?.call(1.0);
            widget.onUrlChanged?.call(finishedUrl);
            try {
              final title = await _controller.getTitle();
              if (!_intercepted &&
                  mounted &&
                  title != null &&
                  title.trim().isNotEmpty) {
                widget.onTitleChanged?.call(title.trim());
              }
            } catch (_) {}
          },
          onWebResourceError: (error) {
            if (!_intercepted && error.isForMainFrame == true) {
              widget.onError?.call();
            }
          },
        ),
      );
    if (isOnlineAssessmentUrl(widget.url)) {
      WidgetsBinding.instance.addPostFrameCallback((_) {
        _maybeIntercept(widget.url);
      });
    } else {
      final uri = Uri.tryParse(widget.url);
      if (uri != null) {
        _controller.loadRequest(uri);
      }
    }
    WidgetsBinding.instance.addPostFrameCallback((_) {
      if (!mounted) return;
      widget.onControllerReady?.call(
        InAppWebControllerHandle(
          reload: _controller.reload,
          canGoBack: _controller.canGoBack,
          canGoForward: _controller.canGoForward,
          goBack: _controller.goBack,
          goForward: _controller.goForward,
        ),
      );
    });
  }

  @override
  Widget build(BuildContext context) {
    return WebViewWidget(controller: _controller);
  }
}
