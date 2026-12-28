import 'dart:js_interop';
import 'dart:ui_web' as ui_web;

import 'package:flutter/material.dart';
import 'package:web/web.dart' as web;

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

bool get isNativeWebViewSupported => true;

int _iframeCounter = 0;

Widget buildInAppWebView({
  required String url,
  required ValueChanged<String>? onTitleChanged,
  required ValueChanged<String>? onUrlChanged,
  required ValueChanged<double>? onProgressChanged,
  required ValueChanged<InAppWebControllerHandle>? onControllerReady,
  required VoidCallback? onError,
}) {
  return _WebIframeHost(
    url: url,
    onProgressChanged: onProgressChanged,
    onControllerReady: onControllerReady,
  );
}

class _WebIframeHost extends StatefulWidget {
  final String url;
  final ValueChanged<double>? onProgressChanged;
  final ValueChanged<InAppWebControllerHandle>? onControllerReady;

  const _WebIframeHost({
    required this.url,
    this.onProgressChanged,
    this.onControllerReady,
  });

  @override
  State<_WebIframeHost> createState() => _WebIframeHostState();
}

class _WebIframeHostState extends State<_WebIframeHost> {
  late final String _viewType;
  late final web.HTMLIFrameElement _iframe;

  @override
  void initState() {
    super.initState();
    _iframeCounter += 1;
    _viewType = 'oc-in-app-browser-$_iframeCounter';
    _iframe = web.HTMLIFrameElement()
      ..src = widget.url
      ..style.border = '0'
      ..style.width = '100%'
      ..style.height = '100%'
      ..setAttribute('referrerpolicy', 'no-referrer-when-downgrade');
    _iframe.addEventListener(
      'load',
      ((web.Event _) {
        widget.onProgressChanged?.call(1.0);
      }).toJS,
    );
    ui_web.platformViewRegistry.registerViewFactory(
      _viewType,
      (int viewId) => _iframe,
    );
    WidgetsBinding.instance.addPostFrameCallback((_) {
      widget.onProgressChanged?.call(0.4);
      widget.onControllerReady?.call(
        InAppWebControllerHandle(
          reload: () async {
            _iframe.src = _iframe.src;
          },
          canGoBack: () async => false,
          canGoForward: () async => false,
          goBack: () async {},
          goForward: () async {},
        ),
      );
    });
  }

  @override
  Widget build(BuildContext context) {
    return HtmlElementView(viewType: _viewType);
  }
}
