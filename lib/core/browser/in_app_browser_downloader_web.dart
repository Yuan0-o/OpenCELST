import 'package:flutter/foundation.dart';
import 'package:http/http.dart' as http;
import 'package:web/web.dart' as web;

import 'in_app_browser_download.dart';

class BrowserDownloadExecutionResult {
  final BrowserDownloadStatus status;
  final String filename;
  final String? savedPath;
  final int receivedBytes;
  final int? totalBytes;
  final String? message;

  const BrowserDownloadExecutionResult({
    required this.status,
    required this.filename,
    this.savedPath,
    this.receivedBytes = 0,
    this.totalBytes,
    this.message,
  });
}

Future<bool> deleteDownloadedFile(String? path) async => false;

class BrowserDownloadCancellationToken {
  bool _cancelled = false;
  bool _paused = false;
  VoidCallback? _onCancel;

  bool get isCancelled => _cancelled;
  bool get isPaused => _paused;

  void bind(VoidCallback onCancel) {
    _onCancel = onCancel;
    if (_cancelled || _paused) {
      onCancel();
    }
  }

  void pause() {
    if (_paused || _cancelled) return;
    _paused = true;
    final cb = _onCancel;
    _onCancel = null;
    if (cb != null) cb();
  }

  void cancel() {
    if (_cancelled) return;
    _cancelled = true;
    final cb = _onCancel;
    _onCancel = null;
    if (cb != null) {
      cb();
    }
  }
}

Future<BrowserDownloadExecutionResult> executeBrowserDownload({
  required BrowserDownloadRequest request,
  required void Function(int receivedBytes, int? totalBytes, String filename)
      onProgress,
  BrowserDownloadCancellationToken? cancelToken,
  http.Client? httpClient,
  String? downloadDirectoryOverride,
  String? resumePath,
}) async {
  final cleanUrl = request.url.trim();
  final filename = resolveDownloadFilename(
    url: cleanUrl,
    suggestedFilename: request.suggestedFilename,
    contentType: request.mimeType,
  );
  if (cancelToken?.isCancelled == true) {
    return BrowserDownloadExecutionResult(
      status: BrowserDownloadStatus.cancelled,
      filename: filename,
      message: '已取消下载',
    );
  }

  if (cleanUrl.toLowerCase().startsWith('data:')) {
    try {
      final anchor = web.HTMLAnchorElement()
        ..href = cleanUrl
        ..download = filename;
      web.document.body?.append(anchor);
      anchor.click();
      anchor.remove();
      final decoded = decodeDataUrl(cleanUrl);
      final size = decoded?.bytes.length ?? 0;
      onProgress(size, size > 0 ? size : null, filename);
      return BrowserDownloadExecutionResult(
        status: BrowserDownloadStatus.completed,
        filename: filename,
        receivedBytes: size,
        totalBytes: size > 0 ? size : null,
        message: '已触发浏览器下载',
      );
    } catch (_) {
      return BrowserDownloadExecutionResult(
        status: BrowserDownloadStatus.failed,
        filename: filename,
        message: '下载失败，请稍后重试',
      );
    }
  }

  final uri = Uri.tryParse(cleanUrl);
  if (uri == null ||
      (uri.scheme != 'http' && uri.scheme != 'https') ||
      uri.host.isEmpty) {
    return BrowserDownloadExecutionResult(
      status: BrowserDownloadStatus.failed,
      filename: filename,
      message: '无效的下载链接',
    );
  }

  try {
    final anchor = web.HTMLAnchorElement()
      ..href = uri.toString()
      ..download = filename
      ..target = '_blank'
      ..rel = 'noopener noreferrer';
    web.document.body?.append(anchor);
    anchor.click();
    anchor.remove();
    return BrowserDownloadExecutionResult(
      status: BrowserDownloadStatus.handedOff,
      filename: filename,
      message: '已交由浏览器下载',
    );
  } catch (_) {
    try {
      web.window.open(uri.toString(), '_blank', 'noopener,noreferrer');
      return BrowserDownloadExecutionResult(
        status: BrowserDownloadStatus.handedOff,
        filename: filename,
        message: '已交由浏览器下载',
      );
    } catch (_) {
      return BrowserDownloadExecutionResult(
        status: BrowserDownloadStatus.failed,
        filename: filename,
        message: '无法启动浏览器下载',
      );
    }
  }
}

Future<BrowserDownloadExecutionResult> saveStreamedBrowserDownload({
  required http.StreamedResponse response,
  required String url,
  required void Function(int receivedBytes, int? totalBytes, String filename)
      onProgress,
  BrowserDownloadCancellationToken? cancelToken,
  String? downloadDirectoryOverride,
}) async {
  return executeBrowserDownload(
    request: BrowserDownloadRequest(url: url),
    onProgress: onProgress,
    cancelToken: cancelToken,
    downloadDirectoryOverride: downloadDirectoryOverride,
  );
}

Future<bool> revealDownloadedFile(String savedPath) async => false;
