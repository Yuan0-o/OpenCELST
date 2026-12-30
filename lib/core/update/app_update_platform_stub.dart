import 'package:http/http.dart' as http;

import 'app_update_types.dart';

String currentUpdatePlatformKey() => 'web';

bool supportsInAppUpdateInstall() => false;

bool isAndroidUpdatePlatform() => false;

Future<List<String>> getAndroidSupportedAbis() async => const [];

Future<ShizukuStatus> getShizukuStatus() async => ShizukuStatus.unsupported;

Future<ShizukuStatus> requestShizukuPermission() async =>
    ShizukuStatus.unsupported;

Future<bool> canRequestInstallPackages() async => true;

Future<AppInstallPermissionStatus> requestInstallPackagesPermission() async =>
    AppInstallPermissionStatus.notRequired;

Future<String> downloadUpdatePackage({
  required String url,
  required String fileName,
  int? expectedBytes,
  String? expectedSha256,
  required UpdateProgressCallback onProgress,
  UpdateCancelToken? cancelToken,
  http.Client? client,
  String? directoryOverride,
  int maxRetries = 8,
  Duration retryDelay = const Duration(seconds: 1),
  Duration maxRetryDelay = const Duration(seconds: 8),
  Duration connectTimeout = const Duration(seconds: 25),
  Duration stallTimeout = const Duration(seconds: 20),
  void Function(String host)? onTransportFailure,
  void Function()? onVerifying,
  bool bypassCfAfterFailures = true,
}) async {
  throw UnsupportedError('当前平台不支持应用内下载安装包');
}

Future<void> startUpdateBackgroundTask({
  required String title,
  required String body,
  int? progress,
  int max = 100,
  bool indeterminate = false,
  String? payload,
}) async {}

Future<void> updateUpdateBackgroundTask({
  required String title,
  required String body,
  int? progress,
  int max = 100,
  bool indeterminate = false,
  String? payload,
}) async {}

Future<void> stopUpdateBackgroundTask() async {}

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
