import 'dart:async';

import 'package:flutter/material.dart';
import 'package:webview_windows/webview_windows.dart';

import 'in_app_web_view_io.dart';

/// Native Microsoft Edge WebView2 host for Windows in-app browsing.
/// Invokes [onUnavailable] when WebView2 runtime is missing so the caller can
/// fall back to the lightweight HTTP reader mode gracefully.
class WindowsWebView2Host extends StatefulWidget {
  final String initialUrl;
  final VoidCallback? onUnavailable;
  final ValueChanged<String>? onUrlChanged;
  final ValueChanged<String>? onTitleChanged;
  final ValueChanged<double>? onProgressChanged;
  final ValueChanged<InAppWebControllerHandle>? onControllerReady;
  final void Function(bool canGoBack, bool canGoForward)? onHistoryChanged;

  const WindowsWebView2Host({
    super.key,
    required this.initialUrl,
    this.onUnavailable,
    this.onUrlChanged,
    this.onTitleChanged,
    this.onProgressChanged,
    this.onControllerReady,
    this.onHistoryChanged,
  });

  @override
  State<WindowsWebView2Host> createState() => _WindowsWebView2HostState();
}

class _WindowsWebView2HostState extends State<WindowsWebView2Host> {
  final WebviewController _controller = WebviewController();
  bool _ready = false;
  bool _failed = false;
  bool _canBack = false;
  bool _canForward = false;

  @override
  void initState() {
    super.initState();
    unawaited(_init());
  }

  @override
  void didUpdateWidget(covariant WindowsWebView2Host oldWidget) {
    super.didUpdateWidget(oldWidget);
    if (_ready &&
        widget.initialUrl.isNotEmpty &&
        widget.initialUrl != oldWidget.initialUrl) {
      unawaited(_controller.loadUrl(widget.initialUrl));
    }
  }

  Future<void> _init() async {
    try {
      await _controller.initialize();
      if (!mounted) return;
      _controller.url.listen((u) {
        if (mounted && u.isNotEmpty) widget.onUrlChanged?.call(u);
      });
      _controller.title.listen((t) {
        if (mounted && t.isNotEmpty) widget.onTitleChanged?.call(t);
      });
      _controller.loadingState.listen((state) {
        if (!mounted) return;
        widget.onProgressChanged?.call(
          state == LoadingState.loading ? 0.45 : 1.0,
        );
      });
      _controller.historyChanged.listen((hc) {
        _canBack = hc.canGoBack;
        _canForward = hc.canGoForward;
        if (mounted) widget.onHistoryChanged?.call(_canBack, _canForward);
      });
      await _controller.setBackgroundColor(Colors.transparent);
      await _controller.setPopupWindowPolicy(WebviewPopupWindowPolicy.deny);
      widget.onControllerReady?.call(
        InAppWebControllerHandle(
          reload: () => _controller.reload(),
          canGoBack: () async => _canBack,
          goBack: () => _controller.goBack(),
          canGoForward: () async => _canForward,
          goForward: () => _controller.goForward(),
          loadUrl: (url) => _controller.loadUrl(url),
        ),
      );
      await _controller.loadUrl(widget.initialUrl);
      if (mounted) {
        setState(() => _ready = true);
      }
    } catch (_) {
      if (!mounted) return;
      setState(() => _failed = true);
      widget.onUnavailable?.call();
    }
  }

  @override
  void dispose() {
    unawaited(_controller.dispose());
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    if (_failed) return const SizedBox.shrink();
    if (!_ready) {
      return const Center(child: CircularProgressIndicator());
    }
    return Webview(_controller);
  }
}
