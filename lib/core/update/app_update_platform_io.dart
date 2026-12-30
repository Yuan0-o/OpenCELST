import 'dart:async';
import 'dart:io';

import 'package:crypto/crypto.dart';
import 'package:flutter/services.dart';
import 'package:http/http.dart' as http;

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

Future<String> downloadUpdatePackage({
  required String url,
  required String fileName,
  int? expectedBytes,
  String? expectedSha256,
  required UpdateProgressCallback onProgress,
  UpdateCancelToken? cancelToken,
  http.Client? client,
  String? directoryOverride,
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

  final ownsClient = client == null;
  final httpClient = client ?? http.Client();
  IOSink? sink;
  StreamSubscription<List<int>>? sub;

  Future<void> cleanupOnFailure() async {
    final activeSink = sink;
    sink = null;
    if (activeSink != null) {
      try {
        await activeSink.flush();
      } catch (_) {}
      try {
        await activeSink.close();
      } catch (_) {}
    }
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

  try {
    final request = http.Request('GET', uri)..followRedirects = true;
    request.headers['User-Agent'] = 'OpenCELST-Updater';
    final response = await httpClient.send(request);
    if (cancelToken?.isCancelled == true) {
      throw const UpdateDownloadCancelledException();
    }
    if (response.statusCode < 200 || response.statusCode >= 300) {
      throw HttpException('下载失败（HTTP ${response.statusCode}）', uri: uri);
    }

    final headerTotal = response.contentLength ?? 0;
    final totalBytes = headerTotal > 0 ? headerTotal : (expectedBytes ?? 0);

    if (await partFile.exists()) {
      try {
        await partFile.delete();
      } catch (_) {}
    }
    sink = partFile.openWrite();

    final wantHash = (expectedSha256 ?? '').trim().toLowerCase();
    final hashBytes = <int>[];
    final hasher = wantHash.isNotEmpty ? _DigestSink(hashBytes) : null;
    final hashInput =
        hasher != null ? sha256.startChunkedConversion(hasher) : null;

    var received = 0;
    final watch = Stopwatch()..start();
    var lastEmitMs = 0;
    var lastSampleBytes = 0;
    var lastSampleMs = 0;
    var smoothedSpeed = 0.0;

    final completer = Completer<void>();

    void emitProgress({bool force = false}) {
      final nowMs = watch.elapsedMilliseconds;
      if (!force && nowMs - lastEmitMs < 80) return;
      final dtMs = nowMs - lastSampleMs;
      if (dtMs >= 200 || (force && dtMs > 0)) {
        final instant = (received - lastSampleBytes) * 1000.0 / dtMs;
        smoothedSpeed =
            smoothedSpeed <= 0 ? instant : (smoothedSpeed * 0.65 + instant * 0.35);
        lastSampleBytes = received;
        lastSampleMs = nowMs;
      } else if (smoothedSpeed <= 0 && nowMs > 0) {
        smoothedSpeed = received * 1000.0 / nowMs;
      }
      lastEmitMs = nowMs;
      onProgress(received, totalBytes, smoothedSpeed);
    }

    cancelToken?.attach(() {
      sub?.cancel();
      if (!completer.isCompleted) {
        completer.completeError(const UpdateDownloadCancelledException());
      }
    });

    sub = response.stream.listen(
      (chunk) {
        if (cancelToken?.isCancelled == true) {
          sub?.cancel();
          if (!completer.isCompleted) {
            completer.completeError(const UpdateDownloadCancelledException());
          }
          return;
        }
        sink?.add(chunk);
        hashInput?.add(chunk);
        received += chunk.length;
        emitProgress();
      },
      onError: (Object error, StackTrace st) {
        if (!completer.isCompleted) {
          completer.completeError(error, st);
        }
      },
      onDone: () {
        if (!completer.isCompleted) {
          completer.complete();
        }
      },
      cancelOnError: true,
    );

    await completer.future;
    watch.stop();
    await sub.cancel();
    sub = null;

    if (cancelToken?.isCancelled == true) {
      throw const UpdateDownloadCancelledException();
    }

    await sink?.flush();
    await sink?.close();
    sink = null;

    emitProgress(force: true);

    if (received <= 0) {
      throw const FormatException('安装包下载为空，请重试');
    }

    final compressed = _isCompressedContentEncoding(response.headers);
    if (!compressed && headerTotal > 0 && received < headerTotal) {
      throw const FormatException('安装包下载不完整，请重试');
    }
    if (!compressed &&
        headerTotal <= 0 &&
        expectedBytes != null &&
        expectedBytes > 0 &&
        received < expectedBytes) {
      throw const FormatException('安装包下载不完整，请重试');
    }
    if (!await partFile.exists() || await partFile.length() != received) {
      throw const FormatException('安装包写入校验失败，请重试');
    }

    if (hashInput != null) {
      hashInput.close();
      final actualHex = _toLowerHex(hashBytes);
      if (actualHex != wantHash) {
        throw const FormatException('安装包校验失败（SHA-256 不匹配），请重试');
      }
    }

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
  } catch (_) {
    await sub?.cancel();
    await cleanupOnFailure();
    rethrow;
  } finally {
    if (ownsClient) {
      httpClient.close();
    }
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
