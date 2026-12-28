import 'dart:io';

import 'package:flutter/foundation.dart';
import 'package:flutter/services.dart';
import 'package:http/http.dart' as http;

import 'in_app_browser_download.dart';

const MethodChannel _browserChannel = MethodChannel('cv.opencelst.app/browser');

const String _defaultChromeUserAgent =
    'Mozilla/5.0 (Windows NT 10.0; Win64; x64) '
    'AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36';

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

class BrowserDownloadCancellationToken {
  bool _cancelled = false;
  VoidCallback? _onCancel;

  bool get isCancelled => _cancelled;

  void bind(VoidCallback onCancel) {
    _onCancel = onCancel;
    if (_cancelled) {
      onCancel();
    }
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

String? _lookupHeader(Map<String, String> headers, String name) {
  final lower = name.toLowerCase();
  for (final entry in headers.entries) {
    if (entry.key.toLowerCase() == lower) {
      return entry.value;
    }
  }
  return null;
}

String? _readLinuxXdgDownloadsDir(String home) {
  try {
    final cfg = File('$home/.config/user-dirs.dirs');
    if (!cfg.existsSync()) return null;
    final lines = cfg.readAsLinesSync();
    for (final raw in lines) {
      final line = raw.trim();
      if (!line.startsWith('XDG_DOWNLOAD_DIR=')) continue;
      var value = line.substring('XDG_DOWNLOAD_DIR='.length).trim();
      if (value.length >= 2 &&
          ((value.startsWith('"') && value.endsWith('"')) ||
              (value.startsWith("'") && value.endsWith("'")))) {
        value = value.substring(1, value.length - 1);
      }
      value = value.replaceAll(r'$HOME', home).replaceAll(r'${HOME}', home);
      if (value.isNotEmpty) return value;
    }
  } catch (_) {}
  return null;
}

String _basename(String path) {
  final idx = path.lastIndexOf(Platform.pathSeparator);
  if (idx >= 0 && idx < path.length - 1) {
    return path.substring(idx + 1);
  }
  return path;
}

Future<Directory> _resolveDownloadsDirectory(String? overridePath) async {
  final candidates = <String>[];
  if (overridePath != null && overridePath.trim().isNotEmpty) {
    candidates.add(overridePath.trim());
  } else if (Platform.isWindows) {
    final profile = Platform.environment['USERPROFILE']?.trim();
    if (profile != null && profile.isNotEmpty) {
      candidates.add('$profile\\Downloads');
    }
  } else if (Platform.isMacOS) {
    final home = Platform.environment['HOME']?.trim();
    if (home != null && home.isNotEmpty) {
      candidates.add('$home/Downloads');
    }
  } else if (Platform.isLinux) {
    final home = Platform.environment['HOME']?.trim();
    if (home != null && home.isNotEmpty) {
      final xdg = _readLinuxXdgDownloadsDir(home);
      if (xdg != null) candidates.add(xdg);
      candidates.add('$home/Downloads');
    }
  } else if (Platform.isIOS) {
    final home = Platform.environment['HOME']?.trim();
    if (home != null && home.isNotEmpty) {
      candidates.add('$home/Documents/Downloads');
    }
  } else if (Platform.isAndroid) {
    candidates.add('/storage/emulated/0/Download');
  }

  for (final path in candidates) {
    try {
      final dir = Directory(path);
      if (!dir.existsSync()) {
        await dir.create(recursive: true);
      }
      final probe = File(
        '${dir.path}${Platform.pathSeparator}.oc_dl_probe_${DateTime.now().microsecondsSinceEpoch}',
      );
      await probe.writeAsBytes(const [], flush: false);
      await probe.delete();
      return dir;
    } catch (_) {
      // Try next candidate.
    }
  }
  return Directory.systemTemp;
}

String _joinPath(String dirPath, String filename) {
  final sep = Platform.pathSeparator;
  final cleanDir = dirPath.endsWith(sep)
      ? dirPath.substring(0, dirPath.length - 1)
      : dirPath;
  return '$cleanDir$sep$filename';
}

File _allocateUniqueFile(Directory dir, String filename) {
  var candidate = File(_joinPath(dir.path, filename));
  if (!candidate.existsSync()) {
    return candidate;
  }
  final dotIdx = filename.lastIndexOf('.');
  final hasExt = dotIdx > 0 && dotIdx < filename.length - 1;
  final stem = hasExt ? filename.substring(0, dotIdx) : filename;
  final ext = hasExt ? filename.substring(dotIdx) : '';

  for (var i = 1; i <= 999; i++) {
    candidate = File(_joinPath(dir.path, '$stem ($i)$ext'));
    if (!candidate.existsSync()) {
      return candidate;
    }
  }
  return File(
    _joinPath(dir.path, '${stem}_${DateTime.now().millisecondsSinceEpoch}$ext'),
  );
}

Future<BrowserDownloadExecutionResult> executeBrowserDownload({
  required BrowserDownloadRequest request,
  required void Function(int receivedBytes, int? totalBytes, String filename)
      onProgress,
  BrowserDownloadCancellationToken? cancelToken,
  http.Client? httpClient,
  String? downloadDirectoryOverride,
}) async {
  final cleanUrl = request.url.trim();
  final initialFilename = resolveDownloadFilename(
    url: cleanUrl,
    suggestedFilename: request.suggestedFilename,
    contentType: request.mimeType,
  );

  if (cancelToken?.isCancelled == true) {
    return BrowserDownloadExecutionResult(
      status: BrowserDownloadStatus.cancelled,
      filename: initialFilename,
      message: '已取消下载',
    );
  }

  if (cleanUrl.toLowerCase().startsWith('data:')) {
    final decoded = decodeDataUrl(cleanUrl);
    if (decoded == null) {
      return BrowserDownloadExecutionResult(
        status: BrowserDownloadStatus.failed,
        filename: initialFilename,
        message: '数据链接解析失败',
      );
    }
    final filename = resolveDownloadFilename(
      url: cleanUrl,
      suggestedFilename: request.suggestedFilename,
      contentType: request.mimeType ?? decoded.mimeType,
    );
    if (Platform.isAndroid && downloadDirectoryOverride == null) {
      try {
        final saved = await _browserChannel.invokeMethod<String>(
          'saveBytesToDownloads',
          <String, Object?>{
            'filename': filename,
            'bytes': decoded.bytes,
            'mimeType': request.mimeType ?? decoded.mimeType,
          },
        );
        if (saved != null && saved.trim().isNotEmpty) {
          onProgress(decoded.bytes.length, decoded.bytes.length, filename);
          return BrowserDownloadExecutionResult(
            status: BrowserDownloadStatus.completed,
            filename: filename,
            savedPath: saved.trim(),
            receivedBytes: decoded.bytes.length,
            totalBytes: decoded.bytes.length,
            message: '已保存到下载目录',
          );
        }
      } on MissingPluginException {
        // Fallback to direct file write below.
      } catch (_) {
        // Fallback to direct file write below.
      }
    }

    try {
      final dir = await _resolveDownloadsDirectory(downloadDirectoryOverride);
      final target = _allocateUniqueFile(dir, filename);
      await target.writeAsBytes(decoded.bytes, flush: true);
      final actualName = _basename(target.path);
      onProgress(decoded.bytes.length, decoded.bytes.length, actualName);
      return BrowserDownloadExecutionResult(
        status: BrowserDownloadStatus.completed,
        filename: actualName,
        savedPath: target.path,
        receivedBytes: decoded.bytes.length,
        totalBytes: decoded.bytes.length,
        message: '下载完成',
      );
    } catch (_) {
      return BrowserDownloadExecutionResult(
        status: BrowserDownloadStatus.failed,
        filename: filename,
        message: '保存文件失败',
      );
    }
  }

  final uri = Uri.tryParse(cleanUrl);
  if (uri == null ||
      (uri.scheme != 'http' && uri.scheme != 'https') ||
      uri.host.isEmpty) {
    return BrowserDownloadExecutionResult(
      status: BrowserDownloadStatus.failed,
      filename: initialFilename,
      message: '无效的下载链接',
    );
  }

  if (Platform.isAndroid &&
      httpClient == null &&
      downloadDirectoryOverride == null) {
    try {
      final accepted = await _browserChannel.invokeMethod<bool>(
        'downloadUrl',
        <String, Object?>{
          'url': uri.toString(),
          'filename': initialFilename,
          'mimeType': request.mimeType,
          'userAgent': request.userAgent ?? _defaultChromeUserAgent,
          'referer': request.referer,
        },
      );
      if (accepted == true) {
        return BrowserDownloadExecutionResult(
          status: BrowserDownloadStatus.handedOff,
          filename: initialFilename,
          message: '已加入系统下载队列，请在通知栏查看',
        );
      }
    } on MissingPluginException {
      // Fallback to Dart HTTP streaming download.
    } catch (_) {
      // Fallback to Dart HTTP streaming download.
    }
  }

  final ownsClient = httpClient == null;
  final client = httpClient ?? http.Client();
  if (ownsClient) {
    cancelToken?.bind(client.close);
  }

  File? partFile;
  IOSink? sink;
  var filename = initialFilename;
  var receivedBytes = 0;
  int? totalBytes;

  try {
    final req = http.Request('GET', uri);
    req.followRedirects = true;
    req.headers['Accept'] = '*/*';
    req.headers['User-Agent'] = (request.userAgent ?? '').trim().isNotEmpty
        ? request.userAgent!.trim()
        : _defaultChromeUserAgent;
    if ((request.referer ?? '').trim().isNotEmpty) {
      req.headers['Referer'] = request.referer!.trim();
    }

    final response =
        await client.send(req).timeout(const Duration(seconds: 30));
    if (cancelToken?.isCancelled == true) {
      return BrowserDownloadExecutionResult(
        status: BrowserDownloadStatus.cancelled,
        filename: filename,
        message: '已取消下载',
      );
    }
    if (response.statusCode < 200 || response.statusCode >= 300) {
      return BrowserDownloadExecutionResult(
        status: BrowserDownloadStatus.failed,
        filename: filename,
        message: '下载失败（HTTP ${response.statusCode}）',
      );
    }

    final contentDisposition =
        _lookupHeader(response.headers, 'content-disposition');
    final contentType =
        _lookupHeader(response.headers, 'content-type') ?? request.mimeType;
    final effectiveUrl = response.request?.url.toString() ?? uri.toString();
    filename = resolveDownloadFilename(
      url: effectiveUrl,
      suggestedFilename: request.suggestedFilename,
      contentDisposition: contentDisposition,
      contentType: contentType,
    );
    totalBytes = response.contentLength;
    if (totalBytes != null && totalBytes <= 0) {
      totalBytes = null;
    }

    final dir = await _resolveDownloadsDirectory(downloadDirectoryOverride);
    final target = _allocateUniqueFile(dir, filename);
    final targetName = _basename(target.path);
    filename = targetName;
    partFile = File('${target.path}.part');
    final activeSink = partFile.openWrite();
    sink = activeSink;
    onProgress(0, totalBytes, filename);

    var lastReportAt = DateTime.now();
    await for (final chunk in response.stream) {
      if (cancelToken?.isCancelled == true) {
        await activeSink.close();
        sink = null;
        if (partFile.existsSync()) {
          await partFile.delete();
        }
        return BrowserDownloadExecutionResult(
          status: BrowserDownloadStatus.cancelled,
          filename: filename,
          receivedBytes: receivedBytes,
          totalBytes: totalBytes,
          message: '已取消下载',
        );
      }
      activeSink.add(chunk);
      receivedBytes += chunk.length;
      final now = DateTime.now();
      if (now.difference(lastReportAt).inMilliseconds >= 80 ||
          (totalBytes != null && receivedBytes >= totalBytes)) {
        lastReportAt = now;
        onProgress(receivedBytes, totalBytes, filename);
      }
    }

    await activeSink.flush();
    await activeSink.close();
    sink = null;

    if (cancelToken?.isCancelled == true) {
      if (partFile.existsSync()) {
        await partFile.delete();
      }
      return BrowserDownloadExecutionResult(
        status: BrowserDownloadStatus.cancelled,
        filename: filename,
        receivedBytes: receivedBytes,
        totalBytes: totalBytes,
        message: '已取消下载',
      );
    }

    if (target.existsSync()) {
      await target.delete();
    }
    await partFile.rename(target.path);
    partFile = null;
    onProgress(receivedBytes, totalBytes ?? receivedBytes, filename);
    return BrowserDownloadExecutionResult(
      status: BrowserDownloadStatus.completed,
      filename: filename,
      savedPath: target.path,
      receivedBytes: receivedBytes,
      totalBytes: totalBytes ?? receivedBytes,
      message: '下载完成',
    );
  } catch (_) {
    if (sink != null) {
      try {
        await sink.close();
      } catch (_) {}
      sink = null;
    }
    if (partFile != null) {
      try {
        if (partFile.existsSync()) {
          await partFile.delete();
        }
      } catch (_) {}
    }
    if (cancelToken?.isCancelled == true) {
      return BrowserDownloadExecutionResult(
        status: BrowserDownloadStatus.cancelled,
        filename: filename,
        receivedBytes: receivedBytes,
        totalBytes: totalBytes,
        message: '已取消下载',
      );
    }
    return BrowserDownloadExecutionResult(
      status: BrowserDownloadStatus.failed,
      filename: filename,
      receivedBytes: receivedBytes,
      totalBytes: totalBytes,
      message: '下载失败，请检查网络或链接后重试',
    );
  } finally {
    if (sink != null) {
      try {
        await sink.close();
      } catch (_) {}
    }
    if (ownsClient) {
      try {
        client.close();
      } catch (_) {}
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
  final contentDisposition =
      _lookupHeader(response.headers, 'content-disposition');
  final contentType = _lookupHeader(response.headers, 'content-type');
  var filename = resolveDownloadFilename(
    url: url,
    contentDisposition: contentDisposition,
    contentType: contentType,
  );
  var receivedBytes = 0;
  int? totalBytes = response.contentLength;
  if (totalBytes != null && totalBytes <= 0) {
    totalBytes = null;
  }
  File? partFile;
  IOSink? sink;
  try {
    final dir = await _resolveDownloadsDirectory(downloadDirectoryOverride);
    final target = _allocateUniqueFile(dir, filename);
    final targetName = _basename(target.path);
    filename = targetName;
    partFile = File('${target.path}.part');
    final activeSink = partFile.openWrite();
    sink = activeSink;
    onProgress(0, totalBytes, filename);

    var lastReportAt = DateTime.now();
    await for (final chunk in response.stream) {
      if (cancelToken?.isCancelled == true) {
        await activeSink.close();
        sink = null;
        if (partFile.existsSync()) {
          await partFile.delete();
        }
        return BrowserDownloadExecutionResult(
          status: BrowserDownloadStatus.cancelled,
          filename: filename,
          receivedBytes: receivedBytes,
          totalBytes: totalBytes,
          message: '已取消下载',
        );
      }
      activeSink.add(chunk);
      receivedBytes += chunk.length;
      final now = DateTime.now();
      if (now.difference(lastReportAt).inMilliseconds >= 80 ||
          (totalBytes != null && receivedBytes >= totalBytes)) {
        lastReportAt = now;
        onProgress(receivedBytes, totalBytes, filename);
      }
    }

    await activeSink.flush();
    await activeSink.close();
    sink = null;

    if (cancelToken?.isCancelled == true) {
      if (partFile.existsSync()) {
        await partFile.delete();
      }
      return BrowserDownloadExecutionResult(
        status: BrowserDownloadStatus.cancelled,
        filename: filename,
        receivedBytes: receivedBytes,
        totalBytes: totalBytes,
        message: '已取消下载',
      );
    }

    if (target.existsSync()) {
      await target.delete();
    }
    await partFile.rename(target.path);
    partFile = null;
    onProgress(receivedBytes, totalBytes ?? receivedBytes, filename);
    return BrowserDownloadExecutionResult(
      status: BrowserDownloadStatus.completed,
      filename: filename,
      savedPath: target.path,
      receivedBytes: receivedBytes,
      totalBytes: totalBytes ?? receivedBytes,
      message: '下载完成',
    );
  } catch (_) {
    if (sink != null) {
      try {
        await sink.close();
      } catch (_) {}
      sink = null;
    }
    if (partFile != null) {
      try {
        if (partFile.existsSync()) {
          await partFile.delete();
        }
      } catch (_) {}
    }
    if (cancelToken?.isCancelled == true) {
      return BrowserDownloadExecutionResult(
        status: BrowserDownloadStatus.cancelled,
        filename: filename,
        receivedBytes: receivedBytes,
        totalBytes: totalBytes,
        message: '已取消下载',
      );
    }
    return BrowserDownloadExecutionResult(
      status: BrowserDownloadStatus.failed,
      filename: filename,
      receivedBytes: receivedBytes,
      totalBytes: totalBytes,
      message: '下载失败，请检查网络或链接后重试',
    );
  } finally {
    if (sink != null) {
      try {
        await sink.close();
      } catch (_) {}
    }
  }
}

Future<bool> revealDownloadedFile(String savedPath) async {
  final clean = savedPath.trim();
  if (clean.isEmpty) return false;
  try {
    if (Platform.isWindows) {
      await Process.start(
        'explorer.exe',
        ['/select,$clean'],
        mode: ProcessStartMode.detached,
      );
      return true;
    }
    if (Platform.isMacOS) {
      await Process.start(
        'open',
        ['-R', clean],
        mode: ProcessStartMode.detached,
      );
      return true;
    }
    if (Platform.isLinux) {
      final parent = File(clean).parent.path;
      await Process.start(
        'xdg-open',
        [parent],
        mode: ProcessStartMode.detached,
      );
      return true;
    }
    if (Platform.isAndroid) {
      final ok = await _browserChannel.invokeMethod<bool>(
        'openDownloadsFolder',
      );
      return ok == true;
    }
  } catch (_) {
    return false;
  }
  return false;
}
