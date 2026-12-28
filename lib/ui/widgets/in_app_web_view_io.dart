import 'dart:io' show Platform;

import 'package:flutter/material.dart';
import 'package:webview_flutter/webview_flutter.dart';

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
  );
}

class _NativeWebViewHost extends StatefulWidget {
  final String url;
  final ValueChanged<String>? onTitleChanged;
  final ValueChanged<String>? onUrlChanged;
  final ValueChanged<double>? onProgressChanged;
  final ValueChanged<InAppWebControllerHandle>? onControllerReady;
  final VoidCallback? onError;

  const _NativeWebViewHost({
    required this.url,
    this.onTitleChanged,
    this.onUrlChanged,
    this.onProgressChanged,
    this.onControllerReady,
    this.onError,
  });

  @override
  State<_NativeWebViewHost> createState() => _NativeWebViewHostState();
}

class _NativeWebViewHostState extends State<_NativeWebViewHost> {
  late final WebViewController _controller;

  @override
  void initState() {
    super.initState();
    _controller = WebViewController()
      ..setJavaScriptMode(JavaScriptMode.unrestricted)
      ..setNavigationDelegate(
        NavigationDelegate(
          onProgress: (progress) {
            widget.onProgressChanged?.call((progress.clamp(0, 100)) / 100.0);
          },
          onPageFinished: (finishedUrl) async {
            widget.onProgressChanged?.call(1.0);
            widget.onUrlChanged?.call(finishedUrl);
            try {
              final title = await _controller.getTitle();
              if (title != null && title.trim().isNotEmpty) {
                widget.onTitleChanged?.call(title.trim());
              }
            } catch (_) {}
          },
          onWebResourceError: (error) {
            if (error.isForMainFrame == true) {
              widget.onError?.call();
            }
          },
        ),
      );
    final uri = Uri.tryParse(widget.url);
    if (uri != null) {
      _controller.loadRequest(uri);
    }
    WidgetsBinding.instance.addPostFrameCallback((_) {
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
