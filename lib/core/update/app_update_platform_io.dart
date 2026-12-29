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
  var cleanedUp = false;

  Future<void> cleanupPart() async {
    if (cleanedUp) return;
    cleanedUp = true;
    try {
      await sink?.flush();
    } catch (_) {}
    try {
      await sink?.close();
    } catch (_) {}
    sink = null;
    try {
      if (await partFile.exists()) {
        await partFile.delete();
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
    cleanedUp = true;

    emitProgress(force: true);

    if (hashInput != null) {
      hashInput.close();
      final actualHex = _toLowerHex(hashBytes);
      if (actualHex != wantHash) {
        try {
          if (await partFile.exists()) await partFile.delete();
        } catch (_) {}
        throw const FormatException('安装包校验失败（SHA-256 不匹配），请重试');
      }
    }

    if (await targetFile.exists()) {
      try {
        await targetFile.delete();
      } catch (_) {}
    }
    await partFile.rename(targetPath);
    return targetPath;
  } catch (_) {
    await sub?.cancel();
    await cleanupPart();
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
      return UpdateInstallResult(
        ok: raw['ok'] == true,
        usedShizuku: raw['usedShizuku'] == true,
        needsPermission: raw['needsPermission'] == true,
        needsUserAction: raw['needsUserAction'] == true,
        message: (raw['message'] ?? '').toString(),
      );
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
          ['/SP-', '/CLOSEAPPLICATIONS'],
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
        try {
          final staged = File('$currentAppImage.new');
          await file.copy(staged.path);
          await Process.run('chmod', ['0755', staged.path]);
          await staged.rename(currentAppImage);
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

Future<bool> deleteUpdateFile(String filePath) async {
  try {
    final file = File(filePath);
    if (await file.exists()) {
      await file.delete();
      return true;
    }
  } catch (_) {}
  return false;
}
