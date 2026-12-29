import 'package:flutter/material.dart';

import '../../core/browser/in_app_browser_download.dart';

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

/// Web builds do not embed an in-app browser.
bool get isNativeWebViewSupported => false;

Future<void> clearWebViewBrowsingData() async {}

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
  Brightness? brightness,
}) {
  return const SizedBox.shrink();
}
