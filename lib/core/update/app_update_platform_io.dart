import 'dart:async';
import 'dart:io';
import 'dart:math' as math;

import 'package:crypto/crypto.dart';
import 'package:flutter/services.dart';
import 'package:http/http.dart' as http;
import 'package:http/io_client.dart';

import '../storage/portable_paths.dart';
import 'app_update_types.dart';

const MethodChannel _updaterChannel = MethodChannel('cv.opencelst.app/updater');

String currentUpdatePlatformKey() {
  if (Platform.isAndroid) return 'android';
  if (Platform.isWindows) return 'windows';
  if (Platform.isMacOS) return 'macos';
  if (Platform.isLinux) return 'linux';
  if (Platform.isIOS) return 'ios';
  return 'unknown';
}

bool supportsInAppUpdateInstall() {
  return Platform.isAndroid ||
      Platform.isWindows ||
      Platform.isMacOS ||
      Platform.isLinux;
}

bool isAndroidUpdatePlatform() => Platform.isAndroid;

Future<List<String>> getAndroidSupportedAbis() async {
  if (!Platform.isAndroid) return const [];
  try {
    final raw = await _updaterChannel.invokeListMethod<String>(
      'getSupportedAbis',
    );
    if (raw != null && raw.isNotEmpty) {
      return raw.map((e) => e.trim()).where((e) => e.isNotEmpty).toList();
    }
  } catch (_) {}
  return const [];
}

Future<ShizukuStatus> getShizukuStatus() async {
  if (!Platform.isAndroid) return ShizukuStatus.unsupported;
  try {
    final raw = await _updaterChannel.invokeMethod<String>('getShizukuStatus');
    return parseShizukuStatus(raw);
  } catch (_) {
    return ShizukuStatus.unsupported;
  }
}

Future<ShizukuStatus> requestShizukuPermission() async {
  if (!Platform.isAndroid) return ShizukuStatus.unsupported;
  try {
    final raw = await _updaterChannel.invokeMethod<String>(
      'requestShizukuPermission',
    );
    return parseShizukuStatus(raw);
  } catch (_) {
    return ShizukuStatus.unsupported;
  }
}

Future<bool> canRequestInstallPackages() async {
  if (!Platform.isAndroid) return true;
  try {
    final raw = await _updaterChannel.invokeMethod<bool>(
      'canRequestPackageInstalls',
    );
    return raw == true;
  } catch (_) {
    return false;
  }
}

Future<AppInstallPermissionStatus> requestInstallPackagesPermission() async {
  if (!Platform.isAndroid) return AppInstallPermissionStatus.notRequired;
  try {
    final raw = await _updaterChannel.invokeMethod<String>(
      'requestInstallPackagesPermission',
    );
    return parseAppInstallPermissionStatus(raw);
  } catch (_) {
    return AppInstallPermissionStatus.unavailable;
  }
}

String _sanitizeFileName(String raw) {
  final cleaned = raw
      .trim()
      .replaceAll(RegExp(r'[/\\<>:"|?*\x00-\x1F\x7F]'), '_')
      .replaceFirst(RegExp(r'^\.+'), '')
      .trim();
  if (cleaned.isEmpty) return 'OpenCELST-update.bin';
  return cleaned.length > 160 ? cleaned.substring(0, 160) : cleaned;
}

Future<Directory> _resolveUpdateDirectory(String? overridePath) async {
  if (overridePath != null && overridePath.trim().isNotEmpty) {
    final dir = Directory(overridePath.trim());
    if (!await dir.exists()) {
      await dir.create(recursive: true);
    }
    return dir;
  }
  final portableDir = PortablePaths.resolveSubdir('updates');
  if (portableDir != null) return portableDir;
  if (Platform.isAndroid) {
    try {
      final path =
          await _updaterChannel.invokeMethod<String>('getUpdateCacheDir');
      if (path != null && path.trim().isNotEmpty) {
        final dir = Directory(path.trim());
        if (!await dir.exists()) {
          await dir.create(recursive: true);
        }
        return dir;
      }
    } catch (_) {}
  }
  if (Platform.isMacOS) {
    final home = Platform.environment['HOME'];
    if (home != null && home.trim().isNotEmpty) {
      final downloads = Directory('$home/Downloads');
      if (await downloads.exists()) {
        return downloads;
      }
    }
  }
  final fallback = Directory(
    '${Directory.systemTemp.path}${Platform.pathSeparator}opencelst_updates',
  );
  if (!await fallback.exists()) {
    await fallback.create(recursive: true);
  }
  return fallback;
}

bool _isCompressedContentEncoding(Map<String, String> headers) {
  for (final entry in headers.entries) {
    if (entry.key.toLowerCase() == 'content-encoding') {
      final encoding = entry.value.toLowerCase();
      return encoding.contains('gzip') ||
          encoding.contains('deflate') ||
          encoding.contains('br');
    }
  }
  return false;
}

Future<Directory> _resolveDedicatedUpdateDirectory(
  String? overridePath,
) async {
  if (overridePath != null && overridePath.trim().isNotEmpty) {
    return Directory(overridePath.trim());
  }
  final portableDir = PortablePaths.resolveSubdir('updates');
  if (portableDir != null) return portableDir;
  if (Platform.isAndroid) {
    try {
      final path =
          await _updaterChannel.invokeMethod<String>('getUpdateCacheDir');
      if (path != null && path.trim().isNotEmpty) {
        return Directory(path.trim());
      }
    } catch (_) {}
  }
  return Directory(
    '${Directory.systemTemp.path}${Platform.pathSeparator}opencelst_updates',
  );
}

Future<void> startUpdateBackgroundTask({
  required String title,
  required String body,
  int? progress,
  int max = 100,
  bool indeterminate = false,
  String? payload,
}) async {
  if (!Platform.isAndroid && !Platform.isWindows && !Platform.isMacOS) return;
  try {
    await _updaterChannel.invokeMethod<void>(
      'startBackgroundUpdateService',
      <String, Object?>{
        'title': title,
        'body': body,
        'progress': progress ?? -1,
        'max': max,
        'indeterminate': indeterminate,
        if (payload != null && payload.isNotEmpty) 'payload': payload,
      },
    );
  } catch (_) {}
}

Future<void> updateUpdateBackgroundTask({
  required String title,
  required String body,
  int? progress,
  int max = 100,
  bool indeterminate = false,
  String? payload,
}) async {
  if (!Platform.isAndroid) return;
  try {
    await _updaterChannel.invokeMethod<void>(
      'updateBackgroundUpdateService',
      <String, Object?>{
        'title': title,
        'body': body,
        'progress': progress ?? -1,
        'max': max,
        'indeterminate': indeterminate,
        if (payload != null && payload.isNotEmpty) 'payload': payload,
      },
    );
  } catch (_) {}
}

Future<void> stopUpdateBackgroundTask() async {
  if (!Platform.isAndroid && !Platform.isWindows && !Platform.isMacOS) return;
  try {
    await _updaterChannel.invokeMethod<void>('stopBackgroundUpdateService');
  } catch (_) {}
}

String? _headerValue(Map<String, String> headers, String name) {
  final target = name.toLowerCase();
  for (final entry in headers.entries) {
    if (entry.key.toLowerCase() == target) {
      return entry.value;
    }
  }
  return null;
}

class _ParsedContentRange {
  final int? start;
  final int? end;
  final int? total;
  const _ParsedContentRange({this.start, this.end, this.total});
}

final RegExp _contentRangeBytesRe =
    RegExp(r'^bytes\s+(\d+)-(\d+)/(\d+|\*)$', caseSensitive: false);
final RegExp _contentRangeUnsatisfiableRe =
    RegExp(r'^bytes\s+\*/(\d+)$', caseSensitive: false);

_ParsedContentRange? _parseContentRange(String? raw) {
  final value = (raw ?? '').trim();
  if (value.isEmpty) return null;
  final m = _contentRangeBytesRe.firstMatch(value);
  if (m != null) {
    final totalRaw = m.group(3);
    return _ParsedContentRange(
      start: int.tryParse(m.group(1) ?? ''),
      end: int.tryParse(m.group(2) ?? ''),
      total: (totalRaw != null && totalRaw != '*') ? int.tryParse(totalRaw) : null,
    );
  }
  final u = _contentRangeUnsatisfiableRe.firstMatch(value);
  if (u != null) {
    return _ParsedContentRange(total: int.tryParse(u.group(1) ?? ''));
  }
  return null;
}

class _ResumableTruncatedException implements Exception {
  final int received;
  final int expected;
  const _ResumableTruncatedException(this.received, this.expected);
}

bool _isRetryableHttpStatus(int statusCode) {
  return statusCode == 408 ||
      statusCode == 425 ||
      statusCode == 429 ||
      statusCode >= 500;
}

bool _isRetryableTransportError(Object error) {
  return error is SocketException ||
      error is HttpException ||
      error is HandshakeException ||
      error is TlsException ||
      error is TimeoutException ||
      error is http.ClientException ||
      error is _ResumableTruncatedException;
}

http.Client _createAttemptHttpClient({
  required Duration connectTimeout,
  required bool bypassCf,
}) {
  final raw = HttpClient()
    ..connectionTimeout = connectTimeout
    ..idleTimeout = const Duration(seconds: 30)
    ..autoUncompress = false;
  if (bypassCf) {
    raw.connectionFactory =
        (Uri uri, String? proxyHost, int? proxyPort) async {
      if (proxyHost != null && proxyHost.isNotEmpty) {
        return Socket.startConnect(proxyHost, proxyPort ?? 80);
      }
      final isHttps = uri.scheme.toLowerCase() == 'https';
      final port = uri.hasPort ? uri.port : (isHttps ? 443 : 80);
      if (!isHttps) {
        return Socket.startConnect(uri.host, port);
      }
      return SecureSocket.startConnect(uri.host, port);
    };
  }
  return IOClient(raw);
}

Future<void> _sleepCancellable(
  Duration delay,
  UpdateCancelToken? cancelToken,
) async {
  if (cancelToken?.isCancelled == true) {
    throw const UpdateDownloadCancelledException();
  }
  if (delay <= Duration.zero) return;
  final completer = Completer<void>();
  Timer? timer;
  void onCancel() {
    timer?.cancel();
    if (!completer.isCompleted) {
      completer.completeError(const UpdateDownloadCancelledException());
    }
  }

  timer = Timer(delay, () {
    cancelToken?.detach(onCancel);
    if (!completer.isCompleted) {
      completer.complete();
    }
  });
  cancelToken?.attach(onCancel);
  try {
    await completer.future;
  } finally {
    timer.cancel();
    cancelToken?.detach(onCancel);
  }
}

Future<String> _computeFileSha256Hex(File file) async {
  final digestBytes = <int>[];
  final sink = _DigestSink(digestBytes);
  final input = sha256.startChunkedConversion(sink);
  await for (final chunk in file.openRead()) {
    input.add(chunk);
  }
  input.close();
  return _toLowerHex(digestBytes);
}

Future<String> downloadUpdatePackage({
  required String url,
  required String fileName,
  int? expectedBytes,
  String? expectedSha256,
  required UpdateProgressCallback onProgress,
  UpdateCancelToken? cancelToken,
  http.Client? client,
  String? directoryOverride,
  int maxRetries = 15,
  Duration retryDelay = const Duration(seconds: 1),
  Duration maxRetryDelay = const Duration(seconds: 12),
  Duration connectTimeout = const Duration(seconds: 25),
  Duration stallTimeout = const Duration(seconds: 20),
  void Function(String host)? onTransportFailure,
  void Function()? onVerifying,
  bool bypassCfAfterFailures = true,
}) async {
  final uri = Uri.tryParse(url.trim());
  if (uri == null ||
      (uri.scheme != 'https' && uri.scheme != 'http') ||
      uri.host.isEmpty) {
    throw ArgumentError('无效的下载地址');
  }
  if (cancelToken?.isCancelled == true) {
    throw const UpdateDownloadCancelledException();
  }

  final dir = await _resolveUpdateDirectory(directoryOverride);
  final safeName = _sanitizeFileName(fileName);
  final targetPath = '${dir.path}${Platform.pathSeparator}$safeName';
  final partPath = '$targetPath.part';
  final partFile = File(partPath);
  final targetFile = File(targetPath);

  final wantHash = (expectedSha256 ?? '').trim().toLowerCase();
  final safeMaxRetries = maxRetries < 0 ? 0 : maxRetries;
  final maxTotalAttempts = math.max(safeMaxRetries * 4, 64);

  Future<void> cleanupOnFailure() async {
    try {
      if (await partFile.exists()) {
        await partFile.delete();
      }
    } catch (_) {}
    try {
      if (await targetFile.exists()) {
        await targetFile.delete();
      }
    } catch (_) {}
  }

  Future<void> deletePartOnly() async {
    try {
      if (await partFile.exists()) {
        await partFile.delete();
      }
    } catch (_) {}
  }

  try {
    await deletePartOnly();

    var offset = 0;
    var knownTotal = expectedBytes != null && expectedBytes > 0 ? expectedBytes : 0;
    var compressed = false;
    String? etag;
    var consecutiveFailures = 0;
    var totalAttempts = 0;
    var rangeResetCount = 0;
    var usedRangeResume = false;
    var retriedHashMismatch = false;

    final watch = Stopwatch()..start();
    var lastEmitMs = -1000;
    var lastSampleBytes = 0;
    var lastSampleMs = 0;
    var smoothedSpeed = 0.0;

    void emitProgress({bool force = false}) {
      final nowMs = watch.elapsedMilliseconds;
      if (!force && nowMs - lastEmitMs < 80) return;
      final dtMs = nowMs - lastSampleMs;
      if (dtMs >= 200 || (force && dtMs > 0)) {
        final delta = offset - lastSampleBytes;
        if (delta >= 0) {
          final instant = delta * 1000.0 / dtMs;
          smoothedSpeed = smoothedSpeed <= 0
              ? instant
              : (smoothedSpeed * 0.65 + instant * 0.35);
        }
        lastSampleBytes = offset;
        lastSampleMs = nowMs;
      } else if (smoothedSpeed <= 0 && nowMs > 0 && offset > 0) {
        smoothedSpeed = offset * 1000.0 / nowMs;
      }
      lastEmitMs = nowMs;
      onProgress(offset, knownTotal, smoothedSpeed);
    }

    while (true) {
      if (cancelToken?.isCancelled == true) {
        throw const UpdateDownloadCancelledException();
      }

      if (offset > 0) {
        offset = await partFile.exists() ? await partFile.length() : 0;
      }

      totalAttempts++;
      final attemptStartOffset = offset;
      final ownsAttemptClient = client == null;
      final bypassCf = bypassCfAfterFailures && consecutiveFailures >= 1;
      final attemptClient = client ??
          _createAttemptHttpClient(
            connectTimeout: connectTimeout,
            bypassCf: bypassCf,
          );
      RandomAccessFile? raf;
      StreamSubscription<List<int>>? sub;
      Timer? stallTimer;
      VoidCallback? cancelHook;
      var skipToVerify = false;
      var retryImmediately = false;

      try {
        final request = http.Request('GET', uri)..followRedirects = true;
        request.headers['User-Agent'] = 'OpenCELST-Updater';
        request.headers['Accept-Encoding'] = 'identity';
        if (offset > 0) {
          request.headers['Range'] = 'bytes=$offset-';
          if (etag != null && etag.isNotEmpty) {
            request.headers['If-Range'] = etag;
          }
        }

        final response = await attemptClient.send(request).timeout(connectTimeout);
        if (cancelToken?.isCancelled == true) {
          throw const UpdateDownloadCancelledException();
        }

        final status = response.statusCode;
        final contentRangeHeader = _headerValue(response.headers, 'content-range');
        final parsedRange = _parseContentRange(contentRangeHeader);

        if (status == 416) {
          final rangeTotal = parsedRange?.total;
          if (offset > 0 && rangeTotal != null && rangeTotal == offset) {
            skipToVerify = true;
          } else if (rangeResetCount < 2 && totalAttempts < maxTotalAttempts) {
            rangeResetCount++;
            offset = 0;
            etag = null;
            compressed = false;
            lastSampleBytes = 0;
            lastSampleMs = watch.elapsedMilliseconds;
            smoothedSpeed = 0.0;
            await deletePartOnly();
            retryImmediately = true;
          } else {
            throw HttpException('下载失败（HTTP $status）', uri: uri);
          }
        } else if (status == 206) {
          final rangeStart = parsedRange?.start;
          if (offset <= 0 || rangeStart == null || rangeStart != offset) {
            if (rangeResetCount < 2 && totalAttempts < maxTotalAttempts) {
              rangeResetCount++;
              offset = 0;
              etag = null;
              compressed = false;
              lastSampleBytes = 0;
              lastSampleMs = watch.elapsedMilliseconds;
              smoothedSpeed = 0.0;
              await deletePartOnly();
              retryImmediately = true;
            } else {
              throw HttpException('下载失败（无效的断点续传响应）', uri: uri);
            }
          } else {
            usedRangeResume = true;
            compressed = _isCompressedContentEncoding(response.headers);
            final rangeTotal = parsedRange?.total;
            if (!compressed && rangeTotal != null && rangeTotal > 0) {
              knownTotal = rangeTotal;
            }
            final newEtag = _headerValue(response.headers, 'etag')?.trim();
            if (newEtag != null && newEtag.isNotEmpty) etag = newEtag;
            raf = await partFile.open(mode: FileMode.append);
          }
        } else if (status == 200) {
          offset = 0;
          lastSampleBytes = 0;
          lastSampleMs = watch.elapsedMilliseconds;
          smoothedSpeed = 0.0;
          usedRangeResume = false;
          compressed = _isCompressedContentEncoding(response.headers);
          final newEtag = _headerValue(response.headers, 'etag')?.trim();
          etag = (newEtag != null && newEtag.isNotEmpty) ? newEtag : null;
          final headerLen = response.contentLength ?? 0;
          if (!compressed && headerLen > 0) {
            knownTotal = headerLen;
          } else if (headerLen <= 0 &&
              expectedBytes != null &&
              expectedBytes > 0) {
            knownTotal = expectedBytes;
          }
          await deletePartOnly();
          raf = await partFile.open(mode: FileMode.write);
        } else if (status >= 200 && status < 300) {
          offset = 0;
          lastSampleBytes = 0;
          lastSampleMs = watch.elapsedMilliseconds;
          smoothedSpeed = 0.0;
          compressed = _isCompressedContentEncoding(response.headers);
          final headerLen = response.contentLength ?? 0;
          if (!compressed && headerLen > 0) {
            knownTotal = headerLen;
          }
          await deletePartOnly();
          raf = await partFile.open(mode: FileMode.write);
        } else {
          throw HttpException('下载失败（HTTP $status）', uri: uri);
        }

        if (!skipToVerify && !retryImmediately) {
          final completer = Completer<void>();

          void resetStallTimer() {
            stallTimer?.cancel();
            if (stallTimeout <= Duration.zero) return;
            stallTimer = Timer(stallTimeout, () {
              sub?.cancel();
              if (ownsAttemptClient) {
                attemptClient.close();
              }
              if (!completer.isCompleted) {
                completer.completeError(
                  TimeoutException('下载连接超时，正在重试…', stallTimeout),
                );
              }
            });
          }

          cancelHook = () {
            stallTimer?.cancel();
            sub?.cancel();
            if (ownsAttemptClient) {
              attemptClient.close();
            }
            if (!completer.isCompleted) {
              completer.completeError(const UpdateDownloadCancelledException());
            }
          };
          cancelToken?.attach(cancelHook);
          resetStallTimer();

          sub = response.stream.listen(
            (chunk) {
              if (cancelToken?.isCancelled == true) {
                sub?.cancel();
                if (!completer.isCompleted) {
                  completer.completeError(
                    const UpdateDownloadCancelledException(),
                  );
                }
                return;
              }
              if (chunk.isEmpty) return;
              resetStallTimer();
              try {
                raf?.writeFromSync(chunk);
                offset += chunk.length;
                emitProgress();
              } catch (writeErr, writeSt) {
                stallTimer?.cancel();
                sub?.cancel();
                if (!completer.isCompleted) {
                  completer.completeError(writeErr, writeSt);
                }
              }
            },
            onError: (Object error, StackTrace st) {
              stallTimer?.cancel();
              if (!completer.isCompleted) {
                completer.completeError(error, st);
              }
            },
            onDone: () {
              stallTimer?.cancel();
              if (!completer.isCompleted) {
                completer.complete();
              }
            },
            cancelOnError: true,
          );

          await completer.future;
          stallTimer?.cancel();
          await sub.cancel();
          sub = null;

          if (cancelToken?.isCancelled == true) {
            throw const UpdateDownloadCancelledException();
          }

          final activeRaf = raf;
          raf = null;
          if (activeRaf != null) {
            await activeRaf.flush();
            await activeRaf.close();
          }
          emitProgress(force: true);

          if (offset <= 0) {
            throw const FormatException('安装包下载为空，请重试');
          }
          if (!compressed && knownTotal > 0 && offset < knownTotal) {
            throw _ResumableTruncatedException(offset, knownTotal);
          }
        }
      } catch (e) {
        stallTimer?.cancel();
        await sub?.cancel();
        sub = null;
        final activeRaf = raf;
        raf = null;
        if (activeRaf != null) {
          try {
            await activeRaf.flush();
          } catch (_) {}
          try {
            await activeRaf.close();
          } catch (_) {}
        }

        if (cancelToken?.isCancelled == true ||
            e is UpdateDownloadCancelledException) {
          throw const UpdateDownloadCancelledException();
        }
        if (e is HttpException &&
            e.message.startsWith('下载失败（HTTP ') &&
            !_isRetryableHttpStatus(
              int.tryParse(
                    RegExp(r'HTTP (\d+)').firstMatch(e.message)?.group(1) ?? '',
                  ) ??
                  0,
            )) {
          rethrow;
        }
        if (!_isRetryableTransportError(e)) {
          rethrow;
        }

        final madeProgress = offset > attemptStartOffset;
        if (madeProgress) {
          consecutiveFailures = 0;
        } else {
          consecutiveFailures++;
          onTransportFailure?.call(uri.host);
        }

        if (consecutiveFailures > safeMaxRetries ||
            totalAttempts >= maxTotalAttempts) {
          if (e is _ResumableTruncatedException) {
            throw const FormatException('安装包下载不完整，请重试');
          }
          rethrow;
        }

        final backoffFactor =
            consecutiveFailures <= 1 ? 1 : (1 << (consecutiveFailures - 1).clamp(0, 4));
        var waitMs = retryDelay.inMilliseconds * backoffFactor;
        if (waitMs > maxRetryDelay.inMilliseconds) {
          waitMs = maxRetryDelay.inMilliseconds;
        }
        if (waitMs < 0) waitMs = 0;
        await _sleepCancellable(Duration(milliseconds: waitMs), cancelToken);
        continue;
      } finally {
        stallTimer?.cancel();
        final hook = cancelHook;
        if (hook != null) {
          cancelToken?.detach(hook);
        }
        await sub?.cancel();
        final activeRaf = raf;
        raf = null;
        if (activeRaf != null) {
          try {
            await activeRaf.flush();
          } catch (_) {}
          try {
            await activeRaf.close();
          } catch (_) {}
        }
        if (ownsAttemptClient) {
          attemptClient.close();
        }
      }

      if (retryImmediately) {
        continue;
      }

      if (cancelToken?.isCancelled == true) {
        throw const UpdateDownloadCancelledException();
      }
      if (!await partFile.exists() || await partFile.length() != offset) {
        throw const FormatException('安装包写入校验失败，请重试');
      }

      onVerifying?.call();

      if (wantHash.isNotEmpty) {
        final actualHex = await _computeFileSha256Hex(partFile);
        if (actualHex != wantHash) {
          await deletePartOnly();
          if (usedRangeResume &&
              !retriedHashMismatch &&
              totalAttempts < maxTotalAttempts) {
            retriedHashMismatch = true;
            usedRangeResume = false;
            offset = 0;
            etag = null;
            compressed = false;
            lastSampleBytes = 0;
            lastSampleMs = watch.elapsedMilliseconds;
            smoothedSpeed = 0.0;
            continue;
          }
          throw const FormatException('安装包校验失败（SHA-256 不匹配），请重试');
        }
      }

      watch.stop();
      if (await targetFile.exists()) {
        try {
          await targetFile.delete();
        } catch (_) {}
      }
      await partFile.rename(targetPath);
      if (cancelToken?.isCancelled == true) {
        throw const UpdateDownloadCancelledException();
      }
      return targetPath;
    }
  } catch (_) {
    await cleanupOnFailure();
    rethrow;
  }
}

class _DigestSink implements Sink<Digest> {
  final List<int> out;
  _DigestSink(this.out);

  @override
  void add(Digest data) {
    out
      ..clear()
      ..addAll(data.bytes);
  }

  @override
  void close() {}
}

String _toLowerHex(List<int> bytes) {
  final buf = StringBuffer();
  for (final b in bytes) {
    buf.write(b.toRadixString(16).padLeft(2, '0'));
  }
  return buf.toString();
}

Future<UpdateInstallResult> installDownloadedUpdate({
  required String filePath,
  required bool preferShizuku,
}) async {
  final file = File(filePath);
  if (!await file.exists()) {
    return const UpdateInstallResult(
      ok: false,
      message: '安装包不存在或已被清理，请重新下载',
    );
  }

  if (Platform.isAndroid) {
    try {
      final raw = await _updaterChannel.invokeMapMethod<Object?, Object?>(
        'installApk',
        <String, Object?>{
          'filePath': file.path,
          'preferShizuku': preferShizuku,
        },
      );
      if (raw == null) {
        return const UpdateInstallResult(
          ok: false,
          message: '安装器未返回结果，请重试',
        );
      }
      final res = UpdateInstallResult(
        ok: raw['ok'] == true,
        usedShizuku: raw['usedShizuku'] == true,
        needsPermission: raw['needsPermission'] == true,
        needsUserAction: raw['needsUserAction'] == true,
        message: (raw['message'] ?? '').toString(),
      );
      if (res.ok && !res.needsUserAction) {
        await deleteUpdateFile(file.path);
      }
      return res;
    } catch (_) {
      return const UpdateInstallResult(
        ok: false,
        message: '调用系统安装器失败，请重试',
      );
    }
  }

  if (Platform.isWindows) {
    try {
      final low = file.path.toLowerCase();
      if (low.endsWith('.msi')) {
        await Process.start(
          'msiexec',
          ['/i', file.path],
          mode: ProcessStartMode.detached,
        );
      } else {
        await Process.start(
          file.path,
          ['/SP-', '/CLOSEAPPLICATIONS', '/OCDELETEAFTERINSTALL=1'],
          mode: ProcessStartMode.detached,
        );
      }
      return const UpdateInstallResult(
        ok: true,
        needsUserAction: true,
        message: '已启动 Windows 安装向导，请按提示完成升级',
      );
    } catch (_) {
      return const UpdateInstallResult(
        ok: false,
        message: '启动安装程序失败，请手动运行下载的安装包',
      );
    }
  }

  if (Platform.isMacOS) {
    try {
      await Process.start(
        'open',
        [file.path],
        mode: ProcessStartMode.detached,
      );
      return const UpdateInstallResult(
        ok: true,
        needsUserAction: true,
        message: '已打开安装包 DMG，请将 OpenCELST 拖入「应用程序」替换旧版',
      );
    } catch (_) {
      return const UpdateInstallResult(
        ok: false,
        message: '无法自动打开 DMG，请前往「下载」文件夹手动安装',
      );
    }
  }

  if (Platform.isLinux) {
    try {
      await Process.run('chmod', ['0755', file.path]);
      final currentAppImage = Platform.environment['APPIMAGE']?.trim() ?? '';
      if (currentAppImage.isNotEmpty) {
        final staged = File('$currentAppImage.new');
        try {
          await file.copy(staged.path);
          await Process.run('chmod', ['0755', staged.path]);
          await staged.rename(currentAppImage);
          await deleteUpdateFile(file.path);
          await Process.start(
            currentAppImage,
            const [],
            mode: ProcessStartMode.detached,
          );
          Timer(const Duration(milliseconds: 600), () => exit(0));
          return const UpdateInstallResult(
            ok: true,
            usedShizuku: false,
            needsUserAction: false,
            message: '已完成 AppImage 替换，正在重启应用',
          );
        } catch (_) {
          try {
            if (await staged.exists()) {
              await staged.delete();
            }
          } catch (_) {}
          // Fall back to opening containing directory.
        }
      }
      await Process.start(
        'xdg-open',
        [file.parent.path],
        mode: ProcessStartMode.detached,
      );
      return const UpdateInstallResult(
        ok: true,
        needsUserAction: true,
        message: '已下载并授予执行权限，已打开所在目录',
      );
    } catch (_) {
      return const UpdateInstallResult(
        ok: false,
        message: '无法启动新版本，请手动前往下载目录运行',
      );
    }
  }

  return const UpdateInstallResult(
    ok: false,
    message: '当前平台暂不支持自动安装',
  );
}

Future<bool> deleteUpdateFile(
  String filePath, {
  int maxAttempts = 1,
  Duration retryDelay = const Duration(milliseconds: 800),
}) async {
  final clean = filePath.trim();
  if (clean.isEmpty) return false;
  var deletedPart = false;
  try {
    final part = File('$clean.part');
    if (await part.exists()) {
      await part.delete();
      deletedPart = true;
    }
  } catch (_) {}

  final file = File(clean);
  final attempts = maxAttempts < 1 ? 1 : maxAttempts;
  for (var attempt = 0; attempt < attempts; attempt++) {
    try {
      if (!await file.exists()) {
        return attempt > 0 || deletedPart;
      }
      await file.delete();
      return true;
    } catch (_) {
      if (attempt + 1 < attempts) {
        await Future<void>.delayed(retryDelay);
      }
    }
  }
  return deletedPart;
}

String _normalizePathForCompare(String path) {
  final normalized = File(path.trim()).absolute.path;
  return Platform.isWindows ? normalized.toLowerCase() : normalized;
}

Future<int> cleanupUpdateCacheDirectory({
  String? directoryOverride,
  bool deleteCompletedPackages = false,
  String? keepFilePath,
}) async {
  final dir = await _resolveDedicatedUpdateDirectory(directoryOverride);
  if (!await dir.exists()) return 0;

  final keepNorm = (keepFilePath != null && keepFilePath.trim().isNotEmpty)
      ? _normalizePathForCompare(keepFilePath)
      : null;
  var deletedCount = 0;

  try {
    await for (final entity in dir.list(recursive: false, followLinks: false)) {
      if (entity is! File) continue;
      final path = entity.path;
      final lower = path.toLowerCase();
      final isPart = lower.endsWith('.part');
      if (!isPart && !deleteCompletedPackages) continue;
      if (keepNorm != null && _normalizePathForCompare(path) == keepNorm) {
        continue;
      }
      try {
        await entity.delete();
        deletedCount++;
      } catch (_) {}
    }
  } catch (_) {}
  return deletedCount;
}
