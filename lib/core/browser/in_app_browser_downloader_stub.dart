import 'package:flutter/foundation.dart';
import 'package:http/http.dart' as http;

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
  final filename = resolveDownloadFilename(
    url: request.url,
    suggestedFilename: request.suggestedFilename,
    contentType: request.mimeType,
  );
  return BrowserDownloadExecutionResult(
    status: BrowserDownloadStatus.failed,
    filename: filename,
    message: '当前环境不支持文件下载',
  );
}

Future<BrowserDownloadExecutionResult> saveStreamedBrowserDownload({
  required http.StreamedResponse response,
  required String url,
  required void Function(int receivedBytes, int? totalBytes, String filename)
      onProgress,
  BrowserDownloadCancellationToken? cancelToken,
  String? downloadDirectoryOverride,
}) async {
  return const BrowserDownloadExecutionResult(
    status: BrowserDownloadStatus.failed,
    filename: 'download.bin',
    message: '当前环境不支持文件下载',
  );
}

Future<bool> revealDownloadedFile(String savedPath) async => false;
