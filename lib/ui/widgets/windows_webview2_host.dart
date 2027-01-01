import 'dart:async';

import 'package:flutter/material.dart';
import 'package:webview_windows/webview_windows.dart';

/// Native Microsoft Edge WebView2 host for Windows in-app browsing.
/// Invokes [onUnavailable] when WebView2 runtime is missing so the caller can
/// fall back to the lightweight HTTP reader mode gracefully.
class WindowsWebView2Host extends StatefulWidget {
  final String initialUrl;
  final VoidCallback? onUnavailable;
  final ValueChanged<String>? onUrlChanged;
  final ValueChanged<String>? onTitleChanged;

  const WindowsWebView2Host({
    super.key,
    required this.initialUrl,
    this.onUnavailable,
    this.onUrlChanged,
    this.onTitleChanged,
  });

  @override
  State<WindowsWebView2Host> createState() => _WindowsWebView2HostState();
}

class _WindowsWebView2HostState extends State<WindowsWebView2Host> {
  final WebviewController _controller = WebviewController();
  bool _ready = false;
  bool _failed = false;

  @override
  void initState() {
    super.initState();
    unawaited(_init());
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
      await _controller.setBackgroundColor(Colors.transparent);
      await _controller.setPopupWindowPolicy(WebviewPopupWindowPolicy.deny);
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
