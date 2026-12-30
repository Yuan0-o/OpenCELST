import 'package:http/http.dart' as http;

import 'app_update_types.dart';

String currentUpdatePlatformKey() => 'web';

bool supportsInAppUpdateInstall() => false;

bool isAndroidUpdatePlatform() => false;

Future<List<String>> getAndroidSupportedAbis() async => const [];

Future<ShizukuStatus> getShizukuStatus() async => ShizukuStatus.unsupported;

Future<ShizukuStatus> requestShizukuPermission() async =>
    ShizukuStatus.unsupported;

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
  throw UnsupportedError('当前平台不支持应用内下载安装包');
}

Future<UpdateInstallResult> installDownloadedUpdate({
  required String filePath,
  required bool preferShizuku,
}) async {
  return const UpdateInstallResult(
    ok: false,
    message: '当前平台不支持应用内安装更新',
  );
}

Future<bool> deleteUpdateFile(
  String filePath, {
  int maxAttempts = 1,
  Duration retryDelay = const Duration(milliseconds: 800),
}) async =>
    false;

Future<int> cleanupUpdateCacheDirectory({
  String? directoryOverride,
  bool deleteCompletedPackages = false,
  String? keepFilePath,
}) async =>
    0;
