import 'dart:async';
import 'dart:convert';
import 'dart:io';

import 'package:crypto/crypto.dart';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:opencelst/core/app_version.dart';
import 'package:opencelst/core/auth/auth_controller.dart';
import 'package:opencelst/core/update/app_update_manager.dart';
import 'package:opencelst/core/update/app_update_platform.dart';
import 'package:opencelst/core/update/update_channel_store.dart';
import 'package:opencelst/ui/screens/about_screen.dart';
import 'package:opencelst/ui/screens/settings_pages.dart';
import 'package:opencelst/ui/theme/celst_theme.dart';
import 'package:opencelst/ui/widgets/app_update_dialog.dart';
import 'package:shared_preferences/shared_preferences.dart';

AuthController _makeAuthController({
  required Map<String, dynamic> releaseJson,
  VoidCallback? onReleaseRequested,
}) {
  return AuthController(
    apiBaseUrlProvider: () => 'https://api.opencelst.cv',
    client: MockClient((req) async {
      if (req.url.path == '/api/community/release') {
        onReleaseRequested?.call();
        return http.Response(
          jsonEncode({'ok': true, ...releaseJson}),
          200,
          headers: const {'content-type': 'application/json; charset=utf-8'},
        );
      }
      return http.Response(jsonEncode({'ok': true}), 200);
    }),
  );
}

Map<String, dynamic> _sampleRelease({
  String channel = 'preview',
  String version = '1.2.0-alpha',
  int buildNumber = 300,
  String buildId = 'P20261229120000',
  String tagName = 'preview',
}) {
  return {
    'channel': channel,
    'version': version,
    'build_number': buildNumber,
    'build_id': buildId,
    'tag_name': tagName,
    'name': 'OpenCELST Preview 预览版（测试通道）',
    'published_at': '2026-12-29T12:00:00Z',
    'release_url': 'https://github.com/Yuan0-o/OpenCELST/releases/tag/$tagName',
    'download_page_url': 'https://opencelst.cv/download',
    'changelog_url': 'https://opencelst.cv/changelog',
    'assets': {
      'android': 'https://example.com/app-arm64-v8a-release.apk',
      'windows': 'https://example.com/OpenCELST-Setup-x64.exe',
      'macos': 'https://example.com/OpenCELST-MacOS-Universal.dmg',
      'linux': 'https://example.com/OpenCELST-x86_64.AppImage',
      'ios': 'https://example.com/OpenCELST-iOS-unsigned.ipa',
    },
    'android_abis': {
      'arm64-v8a': 'https://example.com/app-arm64-v8a-release.apk',
      'armeabi-v7a': 'https://example.com/app-armeabi-v7a-release.apk',
      'x86_64': 'https://example.com/app-x86_64-release.apk',
    },
    'asset_sizes': {
      'android': 29000000,
      'android_arm64-v8a': 29000000,
      'android_armeabi-v7a': 28000000,
      'windows': 36000000,
      'macos': 42000000,
      'linux': 105000000,
    },
    'asset_sha256': {
      'android_arm64-v8a': 'a' * 64,
      'android_armeabi-v7a': 'b' * 64,
      'windows': 'c' * 64,
    },
    'asset_names': {
      'android': 'app-arm64-v8a-release.apk',
      'android_arm64-v8a': 'app-arm64-v8a-release.apk',
      'android_armeabi-v7a': 'app-armeabi-v7a-release.apk',
      'windows': 'OpenCELST-Setup-x64.exe',
      'macos': 'OpenCELST-MacOS-Universal.dmg',
      'linux': 'OpenCELST-x86_64.AppImage',
    },
  };
}

void main() {
  setUp(() {
    SharedPreferences.setMockInitialValues({});
  });

  group('AppReleaseInfo & resolveDirectPackage', () {
    test('parses metadata and selects matching ABI and platform', () {
      final info = AppReleaseInfo.fromJson(_sampleRelease());

      final v7a = info.resolveDirectPackage(
        platform: 'android',
        androidSupportedAbis: const ['armeabi-v7a', 'arm64-v8a'],
      );
      expect(v7a, isNotNull);
      expect(v7a!.url, 'https://example.com/app-armeabi-v7a-release.apk');
      expect(v7a.expectedBytes, 28000000);
      expect(v7a.expectedSha256, 'b' * 64);
      expect(v7a.fileName, 'app-armeabi-v7a-release.apk');

      final arm64 = info.resolveDirectPackage(
        platform: 'android',
        androidSupportedAbis: const ['arm64-v8a'],
      );
      expect(arm64, isNotNull);
      expect(arm64!.url, 'https://example.com/app-arm64-v8a-release.apk');
      expect(arm64.expectedBytes, 29000000);

      final win = info.resolveDirectPackage(platform: 'windows');
      expect(win?.fileName, 'OpenCELST-Setup-x64.exe');
      expect(win?.expectedSha256, 'c' * 64);

      final mac = info.resolveDirectPackage(platform: 'macos');
      expect(mac?.fileName, 'OpenCELST-MacOS-Universal.dmg');

      final linux = info.resolveDirectPackage(platform: 'linux');
      expect(linux?.fileName, 'OpenCELST-x86_64.AppImage');

      expect(info.resolveDirectPackage(platform: 'ios'), isNull);
      expect(info.resolveDirectPackage(platform: 'web'), isNull);
    });
  });

  group('AppUpdateSettingsStore', () {
    test('persists auto-update and Shizuku preferences', () async {
      expect(await AppUpdateSettingsStore.loadAutoUpdateEnabled(), isFalse);
      expect(await AppUpdateSettingsStore.loadShizukuEnabled(), isFalse);

      await AppUpdateSettingsStore.saveAutoUpdateEnabled(true);
      await AppUpdateSettingsStore.saveShizukuEnabled(true);

      expect(await AppUpdateSettingsStore.loadAutoUpdateEnabled(), isTrue);
      expect(await AppUpdateSettingsStore.loadShizukuEnabled(), isTrue);

      await AppUpdateSettingsStore.saveAutoUpdateEnabled(false);
      expect(await AppUpdateSettingsStore.loadAutoUpdateEnabled(), isFalse);
    });
  });

  group('AppUpdateManager', () {
    test('auto-update defaults off and requests install permission only when enabled on Android',
        () async {
      var requests = 0;
      final auth = _makeAuthController(
        releaseJson: _sampleRelease(),
        onReleaseRequested: () => requests++,
      );
      addTearDown(auth.dispose);

      var permCalls = 0;
      var nextStatus = AppInstallPermissionStatus.requested;
      final androidMgr = AppUpdateManager(
        currentVersion: '1.0.0-alpha',
        currentBuildNumber: 200,
        currentBuildId: 'P20261229080000',
        releaseChannel: 'preview',
        isWebOverride: false,
        platformKeyOverride: 'android',
        isAndroidOverride: true,
        installPermissionRequestOverride: () async {
          permCalls++;
          return nextStatus;
        },
      );
      addTearDown(androidMgr.dispose);

      expect(androidMgr.autoUpdateEnabled, isFalse);
      await androidMgr.initialize();
      expect(androidMgr.autoUpdateEnabled, isFalse);
      expect(permCalls, 0);

      final startupRes = await androidMgr.checkForUpdates(
        authController: auth,
        isStartupAutoCheck: true,
      );
      expect(startupRes, isNull);
      expect(requests, 0);
      expect(permCalls, 0);

      final s1 = await androidMgr.setAutoUpdateEnabled(true);
      expect(s1, AppInstallPermissionStatus.requested);
      expect(permCalls, 1);
      expect(androidMgr.autoUpdateEnabled, isTrue);

      // Re-setting same value must not re-request permission.
      final sDup = await androidMgr.setAutoUpdateEnabled(true);
      expect(sDup, AppInstallPermissionStatus.notRequired);
      expect(permCalls, 1);

      // Disabling must not request permission.
      final sOff = await androidMgr.setAutoUpdateEnabled(false);
      expect(sOff, AppInstallPermissionStatus.notRequired);
      expect(permCalls, 1);

      // Subsequent enable returns updated permission statuses.
      nextStatus = AppInstallPermissionStatus.granted;
      expect(
        await androidMgr.setAutoUpdateEnabled(true),
        AppInstallPermissionStatus.granted,
      );
      expect(permCalls, 2);

      await androidMgr.setAutoUpdateEnabled(false);
      nextStatus = AppInstallPermissionStatus.unavailable;
      expect(
        await androidMgr.setAutoUpdateEnabled(true),
        AppInstallPermissionStatus.unavailable,
      );
      expect(permCalls, 3);

      // Non-Android platforms never request Android install permission.
      var winPermCalls = 0;
      final winMgr = AppUpdateManager(
        currentVersion: '1.0.0-alpha',
        currentBuildNumber: 200,
        currentBuildId: 'P20261229080000',
        releaseChannel: 'preview',
        isWebOverride: false,
        platformKeyOverride: 'windows',
        isAndroidOverride: false,
        installPermissionRequestOverride: () async {
          winPermCalls++;
          return AppInstallPermissionStatus.requested;
        },
      );
      addTearDown(winMgr.dispose);
      expect(
        await winMgr.setAutoUpdateEnabled(true),
        AppInstallPermissionStatus.notRequired,
      );
      expect(winPermCalls, 0);
      expect(winMgr.autoUpdateEnabled, isTrue);
    });

    test('startup auto-check respects autoUpdateEnabled toggle', () async {
      var requests = 0;
      final auth = _makeAuthController(
        releaseJson: _sampleRelease(),
        onReleaseRequested: () => requests++,
      );
      addTearDown(auth.dispose);

      final disabledMgr = AppUpdateManager(
        currentVersion: '1.0.0-alpha',
        currentBuildNumber: 200,
        currentBuildId: 'P20261229080000',
        releaseChannel: 'preview',
        isWebOverride: false,
        platformKeyOverride: 'android',
        isAndroidOverride: true,
        initialAutoUpdateEnabled: false,
      );
      addTearDown(disabledMgr.dispose);

      final resDisabled = await disabledMgr.checkForUpdates(
        authController: auth,
        isStartupAutoCheck: true,
      );
      expect(resDisabled, isNull);
      expect(requests, 0);

      await disabledMgr.setAutoUpdateEnabled(true);
      final resEnabled = await disabledMgr.checkForUpdates(
        authController: auth,
        isStartupAutoCheck: true,
      );
      expect(resEnabled, isNotNull);
      expect(requests, 1);
      expect(disabledMgr.activeTarget?.url, contains('arm64-v8a'));
    });

    test('downloadUpdatePackage verifies SHA-256 mismatch and deletes part',
        () async {
      final tmpDir = await Directory.systemTemp.createTemp('opencelst_upd_t');
      addTearDown(() async {
        if (await tmpDir.exists()) await tmpDir.delete(recursive: true);
      });

      final payload = utf8.encode('fake-apk-bytes');
      final goodSha = sha256.convert(payload).toString();
      final client = MockClient.streaming((req, body) async {
        return http.StreamedResponse(
          Stream<List<int>>.value(payload),
          200,
          contentLength: payload.length,
        );
      });

      final okPath = await downloadUpdatePackage(
        url: 'https://example.com/ok.apk',
        fileName: 'ok.apk',
        expectedBytes: payload.length,
        expectedSha256: goodSha,
        onProgress: (_, __, ___) {},
        client: client,
        directoryOverride: tmpDir.path,
      );
      expect(await File(okPath).exists(), isTrue);

      await expectLater(
        () => downloadUpdatePackage(
          url: 'https://example.com/bad.apk',
          fileName: 'bad.apk',
          expectedBytes: payload.length,
          expectedSha256: '0' * 64,
          onProgress: (_, __, ___) {},
          client: client,
          directoryOverride: tmpDir.path,
        ),
        throwsA(isA<FormatException>()),
      );
      expect(await File('${tmpDir.path}/bad.apk.part').exists(), isFalse);
      expect(await File('${tmpDir.path}/bad.apk').exists(), isFalse);
    });

    test('downloadUpdatePackage deletes part and target on all failure modes',
        () async {
      final tmpDir = await Directory.systemTemp.createTemp('opencelst_upd_fail');
      addTearDown(() async {
        if (await tmpDir.exists()) await tmpDir.delete(recursive: true);
      });

      Future<void> seedExisting(String name) async {
        await File('${tmpDir.path}/$name').writeAsBytes(utf8.encode('stale'));
        await File('${tmpDir.path}/$name.part')
            .writeAsBytes(utf8.encode('old-part'));
      }

      // 1. HTTP 500 failure
      await seedExisting('http500.apk');
      final failClient = MockClient.streaming((req, body) async {
        return http.StreamedResponse(
          const Stream<List<int>>.empty(),
          500,
        );
      });
      await expectLater(
        () => downloadUpdatePackage(
          url: 'https://example.com/http500.apk',
          fileName: 'http500.apk',
          onProgress: (_, __, ___) {},
          client: failClient,
          directoryOverride: tmpDir.path,
          maxRetries: 1,
          retryDelay: Duration.zero,
        ),
        throwsA(isA<HttpException>()),
      );
      expect(await File('${tmpDir.path}/http500.apk.part').exists(), isFalse);
      expect(await File('${tmpDir.path}/http500.apk').exists(), isFalse);

      // 2. Stream error mid-download
      await seedExisting('stream_err.apk');
      final errClient = MockClient.streaming((req, body) async {
        final ctrl = StreamController<List<int>>();
        ctrl.add(utf8.encode('partial'));
        ctrl.addError(const SocketException('dropped'));
        unawaited(ctrl.close());
        return http.StreamedResponse(ctrl.stream, 200, contentLength: 100);
      });
      await expectLater(
        () => downloadUpdatePackage(
          url: 'https://example.com/stream_err.apk',
          fileName: 'stream_err.apk',
          onProgress: (_, __, ___) {},
          client: errClient,
          directoryOverride: tmpDir.path,
          maxRetries: 1,
          retryDelay: Duration.zero,
        ),
        throwsA(isA<SocketException>()),
      );
      expect(await File('${tmpDir.path}/stream_err.apk.part').exists(), isFalse);
      expect(await File('${tmpDir.path}/stream_err.apk').exists(), isFalse);

      // 3. Truncated download
      await seedExisting('truncated.apk');
      final truncClient = MockClient.streaming((req, body) async {
        return http.StreamedResponse(
          Stream<List<int>>.value(utf8.encode('short')),
          200,
          contentLength: 100,
        );
      });
      await expectLater(
        () => downloadUpdatePackage(
          url: 'https://example.com/truncated.apk',
          fileName: 'truncated.apk',
          expectedBytes: 100,
          onProgress: (_, __, ___) {},
          client: truncClient,
          directoryOverride: tmpDir.path,
          maxRetries: 1,
          retryDelay: Duration.zero,
        ),
        throwsA(isA<FormatException>()),
      );
      expect(await File('${tmpDir.path}/truncated.apk.part').exists(), isFalse);
      expect(await File('${tmpDir.path}/truncated.apk').exists(), isFalse);

      // 4. Empty download
      await seedExisting('empty.apk');
      final emptyClient = MockClient.streaming((req, body) async {
        return http.StreamedResponse(
          const Stream<List<int>>.empty(),
          200,
          contentLength: 0,
        );
      });
      await expectLater(
        () => downloadUpdatePackage(
          url: 'https://example.com/empty.apk',
          fileName: 'empty.apk',
          onProgress: (_, __, ___) {},
          client: emptyClient,
          directoryOverride: tmpDir.path,
          maxRetries: 1,
          retryDelay: Duration.zero,
        ),
        throwsA(isA<FormatException>()),
      );
      expect(await File('${tmpDir.path}/empty.apk.part').exists(), isFalse);
      expect(await File('${tmpDir.path}/empty.apk').exists(), isFalse);

      // 5. Cancellation mid-download
      await seedExisting('cancelled.apk');
      final cancelToken = UpdateCancelToken();
      final cancelCtrl = StreamController<List<int>>();
      final cancelClient = MockClient.streaming((req, body) async {
        return http.StreamedResponse(
          cancelCtrl.stream,
          200,
          contentLength: 100,
        );
      });
      final future = downloadUpdatePackage(
        url: 'https://example.com/cancelled.apk',
        fileName: 'cancelled.apk',
        onProgress: (_, __, ___) {},
        cancelToken: cancelToken,
        client: cancelClient,
        directoryOverride: tmpDir.path,
      );
      final expectation = expectLater(
        future,
        throwsA(isA<UpdateDownloadCancelledException>()),
      );
      cancelCtrl.add(utf8.encode('chunk1'));
      await Future<void>.delayed(const Duration(milliseconds: 20));
      cancelToken.cancel();
      await cancelCtrl.close();
      await expectation;
      expect(await File('${tmpDir.path}/cancelled.apk.part').exists(), isFalse);
      expect(await File('${tmpDir.path}/cancelled.apk').exists(), isFalse);
    });

    test('cleanupUpdateCacheDirectory removes parts and stale installers safely',
        () async {
      final tmpDir = await Directory.systemTemp.createTemp('opencelst_upd_gc');
      addTearDown(() async {
        if (await tmpDir.exists()) await tmpDir.delete(recursive: true);
      });

      final partFile = File('${tmpDir.path}/a.apk.part');
      final staleFile = File('${tmpDir.path}/old.apk');
      final keepFile = File('${tmpDir.path}/active.apk');
      await partFile.writeAsBytes(utf8.encode('part'));
      await staleFile.writeAsBytes(utf8.encode('old'));
      await keepFile.writeAsBytes(utf8.encode('keep'));

      final deletedPartOnly = await cleanupUpdateCacheDirectory(
        directoryOverride: tmpDir.path,
        deleteCompletedPackages: false,
      );
      expect(deletedPartOnly, 1);
      expect(await partFile.exists(), isFalse);
      expect(await staleFile.exists(), isTrue);
      expect(await keepFile.exists(), isTrue);

      final deletedStale = await cleanupUpdateCacheDirectory(
        directoryOverride: tmpDir.path,
        deleteCompletedPackages: true,
        keepFilePath: keepFile.path,
      );
      expect(deletedStale, 1);
      expect(await staleFile.exists(), isFalse);
      expect(await keepFile.exists(), isTrue);
    });

    test('AppUpdateManager auto-deletes after silent install and upgraded restart',
        () async {
      final tmpDir = await Directory.systemTemp.createTemp('opencelst_mgr_gc');
      addTearDown(() async {
        if (await tmpDir.exists()) await tmpDir.delete(recursive: true);
      });

      final auth = _makeAuthController(releaseJson: _sampleRelease());
      addTearDown(auth.dispose);

      // A. Silent install completion deletes package immediately and clears store.
      final silentPkg = File('${tmpDir.path}/silent.apk');
      await silentPkg.writeAsBytes(utf8.encode('apk'));
      final silentMgr = AppUpdateManager(
        currentVersion: '1.0.0-alpha',
        currentBuildNumber: 200,
        currentBuildId: 'P20261229080000',
        releaseChannel: 'preview',
        isWebOverride: false,
        isAndroidOverride: true,
        platformKeyOverride: 'android',
        initialShizukuEnabled: true,
        shizukuStatusOverride: () async => ShizukuStatus.ready,
        supportedAbisOverride: () async => const ['arm64-v8a'],
        downloadOverride: ({
          required target,
          required onProgress,
          required cancelToken,
        }) async {
          return silentPkg.path;
        },
        installOverride: ({required filePath, required preferShizuku}) async {
          return const UpdateInstallResult(
            ok: true,
            usedShizuku: true,
            needsUserAction: false,
          );
        },
      );
      addTearDown(silentMgr.dispose);
      await silentMgr.checkForUpdates(authController: auth, force: true);
      await silentMgr.startDownload(canAutoInstallNow: () => true);
      expect(silentMgr.phase, AppUpdatePhase.installed);
      expect(silentMgr.downloadedFilePath, isNull);
      expect(await silentPkg.exists(), isFalse);
      expect(await AppUpdateSettingsStore.loadPendingCleanup(), isNull);

      // B. External installer handoff keeps package until upgraded app restarts.
      final extPkg = File('${tmpDir.path}/external.exe');
      await extPkg.writeAsBytes(utf8.encode('exe'));
      final extMgr = AppUpdateManager(
        currentVersion: '1.0.0-alpha',
        currentBuildNumber: 200,
        currentBuildId: 'P20261229080000',
        releaseChannel: 'preview',
        isWebOverride: false,
        isAndroidOverride: false,
        platformKeyOverride: 'windows',
        downloadOverride: ({
          required target,
          required onProgress,
          required cancelToken,
        }) async {
          return extPkg.path;
        },
        installOverride: ({required filePath, required preferShizuku}) async {
          return const UpdateInstallResult(
            ok: true,
            needsUserAction: true,
          );
        },
      );
      addTearDown(extMgr.dispose);
      await extMgr.checkForUpdates(authController: auth, force: true);
      await extMgr.startDownload(canAutoInstallNow: () => true);
      expect(extMgr.phase, AppUpdatePhase.installed);
      expect(await extPkg.exists(), isTrue);
      expect(await AppUpdateSettingsStore.loadPendingCleanup(), isNotNull);

      // Restarting on old version while pending record is fresh preserves file.
      String? preservedKeepPath;
      final oldRestartMgr = AppUpdateManager(
        currentVersion: '1.0.0-alpha',
        currentBuildNumber: 200,
        currentBuildId: 'P20261229080000',
        releaseChannel: 'preview',
        isWebOverride: false,
        isAndroidOverride: false,
        platformKeyOverride: 'windows',
        cleanupCacheOverride: ({
          bool deleteCompletedPackages = false,
          String? keepFilePath,
        }) async {
          preservedKeepPath = keepFilePath;
          return 0;
        },
      );
      addTearDown(oldRestartMgr.dispose);
      await oldRestartMgr.initialize();
      expect(preservedKeepPath, extPkg.path);
      expect(await extPkg.exists(), isTrue);
      expect(await AppUpdateSettingsStore.loadPendingCleanup(), isNotNull);

      // Restarting on upgraded version deletes the installer and clears store.
      final upgradedMgr = AppUpdateManager(
        currentVersion: '1.2.0-alpha',
        currentBuildNumber: 300,
        currentBuildId: 'P20261229120000',
        releaseChannel: 'preview',
        isWebOverride: false,
        isAndroidOverride: false,
        platformKeyOverride: 'windows',
        cleanupCacheOverride: ({
          bool deleteCompletedPackages = false,
          String? keepFilePath,
        }) async {
          return 0;
        },
      );
      addTearDown(upgradedMgr.dispose);
      await upgradedMgr.initialize();
      expect(await extPkg.exists(), isFalse);
      expect(await AppUpdateSettingsStore.loadPendingCleanup(), isNull);

      // C. Late cancellation right as downloadOverride resolves still deletes file.
      final latePkg = File('${tmpDir.path}/late.apk');
      await latePkg.writeAsBytes(utf8.encode('late'));
      final lateDl = Completer<String>();
      final deletedPaths = <String>[];
      final cancelMgr = AppUpdateManager(
        currentVersion: '1.0.0-alpha',
        currentBuildNumber: 200,
        currentBuildId: 'P20261229080000',
        releaseChannel: 'preview',
        isWebOverride: false,
        isAndroidOverride: true,
        platformKeyOverride: 'android',
        supportedAbisOverride: () async => const ['arm64-v8a'],
        downloadOverride: ({
          required target,
          required onProgress,
          required cancelToken,
        }) {
          return lateDl.future;
        },
        deleteFileOverride: (filePath) async {
          deletedPaths.add(filePath);
          final f = File(filePath);
          if (await f.exists()) await f.delete();
          return true;
        },
      );
      addTearDown(cancelMgr.dispose);
      await cancelMgr.checkForUpdates(authController: auth, force: true);
      final dlFuture = cancelMgr.startDownload(canAutoInstallNow: () => false);
      cancelMgr.cancelDownload();
      lateDl.complete(latePkg.path);
      await dlFuture;
      expect(deletedPaths, contains(latePkg.path));
      expect(await latePkg.exists(), isFalse);
      expect(cancelMgr.downloadedFilePath, isNull);
    });

    test('background continuation, cancel, and deferred mid-exam install',
        () async {
      final auth = _makeAuthController(releaseJson: _sampleRelease());
      addTearDown(auth.dispose);

      final dlCompleter = Completer<String>();
      bool? installedWithShizuku;
      final mgr = AppUpdateManager(
        currentVersion: '1.0.0-alpha',
        currentBuildNumber: 200,
        currentBuildId: 'P20261229080000',
        releaseChannel: 'preview',
        isWebOverride: false,
        isAndroidOverride: true,
        platformKeyOverride: 'android',
        initialShizukuEnabled: true,
        shizukuStatusOverride: () async => ShizukuStatus.ready,
        supportedAbisOverride: () async => const ['arm64-v8a'],
        downloadOverride: ({
          required target,
          required onProgress,
          required cancelToken,
        }) async {
          onProgress(500, 1000, 250000);
          return dlCompleter.future;
        },
        installOverride: ({required filePath, required preferShizuku}) async {
          installedWithShizuku = preferShizuku;
          return const UpdateInstallResult(
            ok: true,
            usedShizuku: true,
            message: '已通过 Shizuku 静默安装更新',
          );
        },
      );
      addTearDown(mgr.dispose);

      await mgr.initialize();
      final found = await mgr.checkForUpdates(authController: auth, force: true);
      expect(found, isNotNull);

      final dlFuture = mgr.startDownload(canAutoInstallNow: () => false);
      expect(mgr.phase, AppUpdatePhase.downloading);
      expect(mgr.progress, 0.5);

      mgr.continueInBackground();
      expect(mgr.showBackgroundBanner, isTrue);

      dlCompleter.complete('/tmp/fake-update.apk');
      await dlFuture;
      expect(mgr.phase, AppUpdatePhase.readyToInstall);
      expect(installedWithShizuku, isNull);

      final installRes = await mgr.installDownloadedPackage();
      expect(installRes.ok, isTrue);
      expect(installedWithShizuku, isTrue);
      expect(mgr.phase, AppUpdatePhase.installed);
    });

    test(
        'authorized Shizuku auto-enables, skips unknown-app permission, and always prefers Shizuku',
        () async {
      final auth = _makeAuthController(releaseJson: _sampleRelease());
      addTearDown(auth.dispose);

      var installPermCalls = 0;
      bool? installedWithShizuku;
      final mgr = AppUpdateManager(
        currentVersion: '1.0.0-alpha',
        currentBuildNumber: 200,
        currentBuildId: 'P20261229080000',
        releaseChannel: 'preview',
        isWebOverride: false,
        isAndroidOverride: true,
        platformKeyOverride: 'android',
        initialShizukuEnabled: false,
        shizukuStatusOverride: () async => ShizukuStatus.ready,
        installPermissionRequestOverride: () async {
          installPermCalls++;
          return AppInstallPermissionStatus.requested;
        },
        supportedAbisOverride: () async => const ['arm64-v8a'],
        downloadOverride: ({
          required target,
          required onProgress,
          required cancelToken,
        }) async {
          return '/tmp/auto-shizuku.apk';
        },
        deleteFileOverride: (_) async => true,
        cleanupCacheOverride: ({
          bool deleteCompletedPackages = false,
          String? keepFilePath,
        }) async =>
            0,
        installOverride: ({required filePath, required preferShizuku}) async {
          installedWithShizuku = preferShizuku;
          return const UpdateInstallResult(
            ok: true,
            usedShizuku: true,
            message: '已通过 Shizuku 静默安装更新',
          );
        },
      );
      addTearDown(mgr.dispose);

      await mgr.initialize();
      expect(mgr.isShizukuAuthorized, isTrue);
      expect(mgr.shizukuEnabled, isTrue);
      expect(mgr.shouldUseShizukuForUpdate, isTrue);

      final permStatus = await mgr.setAutoUpdateEnabled(true);
      expect(permStatus, AppInstallPermissionStatus.notRequired);
      expect(installPermCalls, 0);
      expect(mgr.autoUpdateEnabled, isTrue);

      final found = await mgr.checkForUpdates(authController: auth, force: true);
      expect(found, isNotNull);
      await mgr.startDownload(canAutoInstallNow: () => true);
      expect(installedWithShizuku, isTrue);
      expect(mgr.phase, AppUpdatePhase.installed);

      expect(await mgr.setShizukuEnabled(false), ShizukuStatus.ready);
      expect(mgr.shizukuEnabled, isTrue);
    });

    test('late Shizuku authorization is auto-detected on resume and install',
        () async {
      final auth = _makeAuthController(releaseJson: _sampleRelease());
      addTearDown(auth.dispose);

      var currentStatus = ShizukuStatus.permissionRequired;
      bool? installedWithShizuku;
      final mgr = AppUpdateManager(
        currentVersion: '1.0.0-alpha',
        currentBuildNumber: 200,
        currentBuildId: 'P20261229080000',
        releaseChannel: 'preview',
        isWebOverride: false,
        isAndroidOverride: true,
        platformKeyOverride: 'android',
        initialShizukuEnabled: false,
        shizukuStatusOverride: () async => currentStatus,
        supportedAbisOverride: () async => const ['arm64-v8a'],
        downloadOverride: ({
          required target,
          required onProgress,
          required cancelToken,
        }) async {
          return '/tmp/late-shizuku.apk';
        },
        deleteFileOverride: (_) async => true,
        cleanupCacheOverride: ({
          bool deleteCompletedPackages = false,
          String? keepFilePath,
        }) async =>
            0,
        installOverride: ({required filePath, required preferShizuku}) async {
          installedWithShizuku = preferShizuku;
          return const UpdateInstallResult(
            ok: true,
            usedShizuku: true,
          );
        },
      );
      addTearDown(mgr.dispose);

      await mgr.initialize();
      expect(mgr.isShizukuAuthorized, isFalse);
      expect(mgr.shizukuEnabled, isFalse);

      await mgr.checkForUpdates(authController: auth, force: true);
      await mgr.startDownload(canAutoInstallNow: () => false);
      expect(mgr.phase, AppUpdatePhase.readyToInstall);

      // User grants Shizuku externally and returns to the app.
      currentStatus = ShizukuStatus.ready;
      mgr.setAppLifecycleState(AppLifecycleState.resumed);
      final installRes = await mgr.installDownloadedPackage();
      expect(installRes.ok, isTrue);
      expect(mgr.isShizukuAuthorized, isTrue);
      expect(mgr.shizukuEnabled, isTrue);
      expect(installedWithShizuku, isTrue);
      expect(mgr.phase, AppUpdatePhase.installed);
    });
  });

  group('Update UI widgets', () {
    testWidgets(
      'AppUpdateDialog downloads with live progress and moves to background banner',
      (tester) async {
        final dlCompleter = Completer<String>();
        UpdateProgressCallback? emitProgress;
        final auth = _makeAuthController(releaseJson: _sampleRelease());
        addTearDown(auth.dispose);

        final mgr = AppUpdateManager(
          currentVersion: '1.0.0-alpha',
          currentBuildNumber: 200,
          currentBuildId: 'P20261229080000',
          releaseChannel: 'preview',
          isWebOverride: false,
          isAndroidOverride: true,
          platformKeyOverride: 'android',
          supportedAbisOverride: () async => const ['arm64-v8a'],
          downloadOverride: ({
            required target,
            required onProgress,
            required cancelToken,
          }) async {
            emitProgress = onProgress;
            onProgress(300, 1000, 1024 * 1024);
            return dlCompleter.future;
          },
          installOverride: ({required filePath, required preferShizuku}) async {
            return const UpdateInstallResult(ok: true);
          },
        );
        addTearDown(mgr.dispose);
        await mgr.checkForUpdates(authController: auth, force: true);

        for (final theme in [CelstColors.theme(), CelstColors.darkTheme()]) {
          await tester.pumpWidget(
            MaterialApp(
              key: ValueKey(theme.brightness),
              theme: theme,
              home: Scaffold(
                body: Stack(
                  children: [
                    Builder(
                      builder: (ctx) => Center(
                        child: TextButton(
                          onPressed: () => showAppUpdateDialog(
                            ctx,
                            manager: mgr,
                            onOpenExternalUrl: (_) async {},
                            onCopyUrl: (_) async {},
                          ),
                          child: const Text('OPEN'),
                        ),
                      ),
                    ),
                    Positioned(
                      left: 0,
                      right: 0,
                      bottom: 20,
                      child: AppUpdateFloatingBanner(
                        manager: mgr,
                        onTap: () {},
                      ),
                    ),
                  ],
                ),
              ),
            ),
          );
          if (theme.brightness == Brightness.dark) {
            expect(find.byKey(AppUpdateFloatingBanner.bannerKey), findsOneWidget);
          }
          await tester.tap(find.text('OPEN'));
          await tester.pumpAndSettle();

          if (theme.brightness == Brightness.light) {
            expect(find.text('发现新版本'), findsOneWidget);
            expect(find.text('立即更新'), findsOneWidget);
            await tester.tap(find.byKey(AppUpdateDialog.installNowButtonKey));
            await tester.pump();
            expect(find.text('正在下载更新'), findsOneWidget);
            expect(find.text('30%'), findsOneWidget);
            expect(find.text('后台继续'), findsOneWidget);

            emitProgress?.call(650, 1000, 2 * 1024 * 1024);
            await tester.pump();
            expect(find.text('65%'), findsOneWidget);

            await tester.tap(find.byKey(AppUpdateDialog.backgroundButtonKey));
            await tester.pumpAndSettle();
            expect(find.byKey(AppUpdateFloatingBanner.bannerKey), findsOneWidget);
            expect(find.textContaining('65%'), findsOneWidget);
          } else {
            expect(find.byKey(AppUpdateFloatingBanner.bannerKey), findsNothing);
            await tester.tap(find.byKey(AppUpdateDialog.cancelDownloadButtonKey));
            await tester.pumpAndSettle();
          }
          expect(tester.takeException(), isNull);
        }
        if (!dlCompleter.isCompleted) {
          dlCompleter.complete('/tmp/done.apk');
        }
      },
    );

    testWidgets(
      'AboutScreen, SettingsPage, and AdvancedSettingsPage place Shizuku in AdvancedSettingsPage on Android',
      (tester) async {
        final auth = _makeAuthController(releaseJson: _sampleRelease());
        addTearDown(auth.dispose);

        var installPermCalls = 0;
        var simulatedShizukuStatus = ShizukuStatus.notRunning;
        final androidMgr = AppUpdateManager(
          isWebOverride: false,
          isAndroidOverride: true,
          platformKeyOverride: 'android',
          shizukuStatusOverride: () async => simulatedShizukuStatus,
          installPermissionRequestOverride: () async {
            installPermCalls++;
            return AppInstallPermissionStatus.requested;
          },
        );
        addTearDown(androidMgr.dispose);
        await androidMgr.initialize();

        await tester.pumpWidget(
          MaterialApp(
            theme: CelstColors.theme(),
            home: AboutScreen(
              authController: auth,
              updateManager: androidMgr,
              isWebOverride: false,
              isAndroidOverride: true,
            ),
          ),
        );
        await tester.pumpAndSettle();
        expect(find.byKey(AboutScreen.autoUpdateSwitchKey), findsOneWidget);
        expect(find.text('自动检测更新'), findsOneWidget);
        expect(find.text('Shizuku 自动更新'), findsNothing);
        expect(find.text('Shizuku 静默安装'), findsNothing);
        expect(androidMgr.autoUpdateEnabled, isFalse);
        expect(
          tester
              .widget<Switch>(find.byKey(AboutScreen.autoUpdateSwitchKey))
              .value,
          isFalse,
        );
        expect(installPermCalls, 0);

        await tester.tap(find.byKey(AboutScreen.autoUpdateSwitchKey));
        await tester.pumpAndSettle();
        expect(androidMgr.autoUpdateEnabled, isTrue);
        expect(installPermCalls, 1);
        expect(find.text('请在系统设置中允许安装应用权限'), findsOneWidget);

        await tester.tap(find.byKey(AboutScreen.autoUpdateSwitchKey));
        await tester.pumpAndSettle();
        expect(androidMgr.autoUpdateEnabled, isFalse);
        expect(installPermCalls, 1);

        // Non-Android native SettingsPage has neither auto-update nor Shizuku toggles.
        await tester.pumpWidget(
          MaterialApp(
            theme: CelstColors.darkTheme(),
            home: SettingsPage(
              authController: auth,
              updateManager: androidMgr,
              isWeb: false,
              isAndroidOverride: false,
            ),
          ),
        );
        await tester.pumpAndSettle();
        expect(find.text('启动时自动检查更新'), findsNothing);
        expect(find.text('软件更新'), findsNothing);
        expect(find.text('Shizuku 自动更新'), findsNothing);
        expect(find.text('Shizuku 静默安装'), findsNothing);

        // Android SettingsPage keeps Shizuku inside AdvancedSettingsPage and has no duplicate auto-update toggle.
        await tester.pumpWidget(
          MaterialApp(
            theme: CelstColors.theme(),
            home: SettingsPage(
              authController: auth,
              updateManager: androidMgr,
              isWeb: false,
              isAndroidOverride: true,
            ),
          ),
        );
        await tester.pumpAndSettle();
        expect(find.text('启动时自动检查更新'), findsNothing);
        expect(find.text('软件更新'), findsNothing);
        expect(find.text('Shizuku 自动更新'), findsNothing);
        expect(find.text('Shizuku 静默安装'), findsNothing);

        // Navigate from SettingsPage into AdvancedSettingsPage and toggle Shizuku when installed (notRunning).
        await tester.ensureVisible(find.text('高级设置'));
        await tester.pumpAndSettle();
        await tester.tap(find.text('高级设置'));
        await tester.pumpAndSettle();
        expect(
          find.byKey(AdvancedSettingsPage.shizukuSwitchKey),
          findsOneWidget,
        );
        expect(find.text('Shizuku 自动更新'), findsOneWidget);

        expect(androidMgr.shizukuEnabled, isFalse);

        await tester.tap(find.byKey(AdvancedSettingsPage.shizukuSwitchKey));
        await tester.pumpAndSettle();
        expect(androidMgr.shizukuEnabled, isTrue);

        await tester.tap(find.byKey(AdvancedSettingsPage.shizukuSwitchKey));
        await tester.pumpAndSettle();
        expect(androidMgr.shizukuEnabled, isFalse);

        // When Shizuku is already authorized (ready), switch stays ON and informs user.
        simulatedShizukuStatus = ShizukuStatus.ready;
        await androidMgr.refreshShizukuStatus();
        await tester.pumpAndSettle();
        expect(androidMgr.shizukuEnabled, isTrue);
        expect(
          tester
              .widget<Switch>(find.byKey(AdvancedSettingsPage.shizukuSwitchKey))
              .value,
          isTrue,
        );
        await tester.tap(find.byKey(AdvancedSettingsPage.shizukuSwitchKey));
        await tester.pumpAndSettle();
        expect(androidMgr.shizukuEnabled, isTrue);
        expect(
          find.text('Shizuku 已授权，更新将自动通过 Shizuku 安装（如需停用请在 Shizuku 中取消授权）'),
          findsOneWidget,
        );

        // Android with Shizuku installed (notRunning / permissionRequired) still shows the toggle.
        for (final installedStatus in [
          ShizukuStatus.notRunning,
          ShizukuStatus.permissionRequired,
        ]) {
          simulatedShizukuStatus = installedStatus;
          await tester.pumpWidget(
            MaterialApp(
              key: ValueKey('adv-android-${installedStatus.name}'),
              theme: CelstColors.theme(),
              home: AdvancedSettingsPage(
                authController: auth,
                updateManager: androidMgr,
                isWeb: false,
                isAndroidOverride: true,
              ),
            ),
          );
          await tester.pumpAndSettle();
          expect(
            find.byKey(AdvancedSettingsPage.shizukuSwitchKey),
            findsOneWidget,
          );
          expect(find.text('Shizuku 自动更新'), findsOneWidget);
        }

        // Dynamic hide: Android starts with notRunning (visible), then becomes notInstalled.
        simulatedShizukuStatus = ShizukuStatus.notRunning;
        await tester.pumpWidget(
          MaterialApp(
            key: const ValueKey('adv-android-dynamic'),
            theme: CelstColors.theme(),
            home: AdvancedSettingsPage(
              authController: auth,
              updateManager: androidMgr,
              isWeb: false,
              isAndroidOverride: true,
            ),
          ),
        );
        await tester.pumpAndSettle();
        expect(
          find.byKey(AdvancedSettingsPage.shizukuSwitchKey),
          findsOneWidget,
        );
        simulatedShizukuStatus = ShizukuStatus.notInstalled;
        await androidMgr.refreshShizukuStatus();
        await tester.pumpAndSettle();
        expect(
          find.byKey(AdvancedSettingsPage.shizukuSwitchKey),
          findsNothing,
        );
        expect(find.text('软件更新'), findsNothing);
        expect(find.textContaining('Shizuku'), findsNothing);

        // Android without Shizuku (notInstalled / unsupported) hides all Shizuku UI and rejects enabling.
        for (final missingStatus in [
          ShizukuStatus.notInstalled,
          ShizukuStatus.unsupported,
        ]) {
          simulatedShizukuStatus = missingStatus;
          await tester.pumpWidget(
            MaterialApp(
              key: ValueKey('adv-android-${missingStatus.name}'),
              theme: CelstColors.theme(),
              home: AdvancedSettingsPage(
                authController: auth,
                updateManager: androidMgr,
                isWeb: false,
                isAndroidOverride: true,
              ),
            ),
          );
          await tester.pumpAndSettle();
          expect(
            find.byKey(AdvancedSettingsPage.shizukuSwitchKey),
            findsNothing,
          );
          expect(find.text('软件更新'), findsNothing);
          expect(find.textContaining('Shizuku'), findsNothing);
          expect(await androidMgr.setShizukuEnabled(true), missingStatus);
          expect(androidMgr.shizukuEnabled, isFalse);
        }

        // Direct AdvancedSettingsPage hides Shizuku on non-Android and Web even if manager status is ready.
        simulatedShizukuStatus = ShizukuStatus.ready;
        await androidMgr.refreshShizukuStatus();

        await tester.pumpWidget(
          MaterialApp(
            key: const ValueKey('adv-non-android'),
            theme: CelstColors.darkTheme(),
            home: AdvancedSettingsPage(
              authController: auth,
              updateManager: androidMgr,
              isWeb: false,
              isAndroidOverride: false,
            ),
          ),
        );
        await tester.pumpAndSettle();
        expect(
          find.byKey(AdvancedSettingsPage.shizukuSwitchKey),
          findsNothing,
        );
        expect(find.text('软件更新'), findsNothing);
        expect(find.textContaining('Shizuku'), findsNothing);

        await tester.pumpWidget(
          MaterialApp(
            key: const ValueKey('adv-web'),
            theme: CelstColors.theme(),
            home: AdvancedSettingsPage(
              authController: auth,
              updateManager: androidMgr,
              isWeb: true,
              isAndroidOverride: true,
            ),
          ),
        );
        await tester.pumpAndSettle();
        expect(
          find.byKey(AdvancedSettingsPage.shizukuSwitchKey),
          findsNothing,
        );
        expect(find.text('软件更新'), findsNothing);
        expect(find.textContaining('Shizuku'), findsNothing);

        final nonAndroidMgr = AppUpdateManager(
          isWebOverride: false,
          isAndroidOverride: false,
          platformKeyOverride: 'windows',
        );
        addTearDown(nonAndroidMgr.dispose);
        expect(
          await nonAndroidMgr.setShizukuEnabled(true),
          ShizukuStatus.unsupported,
        );
        expect(nonAndroidMgr.shizukuEnabled, isFalse);

        await tester.pumpWidget(
          MaterialApp(
            key: const ValueKey('adv-android'),
            theme: CelstColors.theme(),
            home: AdvancedSettingsPage(
              authController: auth,
              updateManager: androidMgr,
              isWeb: false,
              isAndroidOverride: true,
            ),
          ),
        );
        await tester.pumpAndSettle();
        expect(
          find.byKey(AdvancedSettingsPage.shizukuSwitchKey),
          findsOneWidget,
        );
        expect(tester.takeException(), isNull);
      },
    );

    testWidgets(
      'AppUpdateDialog shows Shizuku ready badge when authorized without manual toggle',
      (tester) async {
        final auth = _makeAuthController(releaseJson: _sampleRelease());
        addTearDown(auth.dispose);

        final mgr = AppUpdateManager(
          currentVersion: '1.0.0-alpha',
          currentBuildNumber: 200,
          currentBuildId: 'P20261229080000',
          releaseChannel: 'preview',
          isWebOverride: false,
          isAndroidOverride: true,
          platformKeyOverride: 'android',
          initialShizukuEnabled: false,
          shizukuStatusOverride: () async => ShizukuStatus.ready,
          supportedAbisOverride: () async => const ['arm64-v8a'],
        );
        addTearDown(mgr.dispose);

        await mgr.initialize();
        await mgr.checkForUpdates(authController: auth, force: true);

        await tester.pumpWidget(
          MaterialApp(
            theme: CelstColors.theme(),
            home: Scaffold(
              body: AppUpdateDialog(
                manager: mgr,
                onOpenExternalUrl: (_) async {},
                onCopyUrl: (_) async {},
              ),
            ),
          ),
        );
        await tester.pumpAndSettle();
        expect(find.text('Shizuku 静默安装已就绪'), findsOneWidget);
        expect(tester.takeException(), isNull);
      },
    );

    test('AppUpdateManager preserves isolated release channel and falls back from mirror to GitHub', () async {
      final requestedChannels = <String>[];
      final auth = AuthController(
        apiBaseUrlProvider: () => 'https://api.opencelst.cv',
        client: MockClient((req) async {
          if (req.url.path == '/api/community/release') {
            final ch = req.url.queryParameters['channel'] ?? '';
            requestedChannels.add(ch);
            final json = ch == 'stable'
                ? _sampleRelease(
                    channel: 'stable',
                    version: '1.2.0',
                    buildId: 'R20261229120000',
                    tagName: 'latest',
                  )
                : _sampleRelease();
            json['fallback_assets'] = {
              'android': 'https://github.com/Yuan0-o/OpenCELST/releases/download/preview/app-arm64-v8a-release.apk',
            };
            json['fallback_android_abis'] = {
              'arm64-v8a': 'https://github.com/Yuan0-o/OpenCELST/releases/download/preview/app-arm64-v8a-release.apk',
            };
            return http.Response(
              jsonEncode({'ok': true, ...json}),
              200,
              headers: const {'content-type': 'application/json; charset=utf-8'},
            );
          }
          return http.Response(jsonEncode({'ok': true}), 200);
        }),
      );
      addTearDown(auth.dispose);

      // Manager respects its configured releaseChannel ('stable').
      SharedPreferences.setMockInitialValues({
        AppUpdateChannelStore.prefsKey: 'stable',
      });
      final attemptedUrls = <String>[];
      final mgr = AppUpdateManager(
        currentVersion: '1.0.0',
        currentBuildNumber: 200,
        currentBuildId: 'R20261229080000',
        releaseChannel: 'stable',
        isWebOverride: false,
        isAndroidOverride: true,
        platformKeyOverride: 'android',
        supportedAbisOverride: () async => const ['arm64-v8a'],
        downloadOverride: ({
          required target,
          required onProgress,
          required cancelToken,
        }) async {
          attemptedUrls.add(target.url);
          if (attemptedUrls.length == 1) {
            throw Exception('mirror unreachable');
          }
          return '/tmp/fallback-ok.apk';
        },
        installOverride: ({required filePath, required preferShizuku}) async {
          return const UpdateInstallResult(ok: true);
        },
      );
      addTearDown(mgr.dispose);

      await mgr.initialize();
      expect(mgr.updateChannel, kReleaseChannelStable);

      await mgr.setUpdateChannel('stable');
      expect(mgr.updateChannel, kReleaseChannelStable);

      final info = await mgr.checkForUpdates(
        authController: auth,
        force: true,
        channelOverride: 'stable',
      );
      expect(info, isNotNull);
      expect(requestedChannels, const ['stable']);
      expect(
        mgr.activeTarget?.fallbackUrl,
        'https://github.com/Yuan0-o/OpenCELST/releases/download/preview/app-arm64-v8a-release.apk',
      );
      expect(
        mgr.preferredDownloadUrl,
        'https://example.com/app-arm64-v8a-release.apk',
      );

      await mgr.startDownload(canAutoInstallNow: () => false);
      expect(attemptedUrls.length, 2);
      expect(attemptedUrls.first, 'https://example.com/app-arm64-v8a-release.apk');
      expect(
        attemptedUrls.last,
        'https://github.com/Yuan0-o/OpenCELST/releases/download/preview/app-arm64-v8a-release.apk',
      );
      expect(mgr.phase, AppUpdatePhase.readyToInstall);

      final iosMgr = AppUpdateManager(
        currentVersion: '1.0.0-alpha',
        currentBuildNumber: 200,
        currentBuildId: 'P20261229080000',
        isWebOverride: false,
        isAndroidOverride: false,
        platformKeyOverride: 'ios',
      );
      addTearDown(iosMgr.dispose);
      final iosInfo = await iosMgr.checkForUpdates(
        authController: auth,
        force: true,
      );
      expect(iosInfo, isNotNull);
      expect(iosMgr.activeTarget, isNull);
      expect(
        iosMgr.preferredDownloadUrl,
        'https://example.com/OpenCELST-iOS-unsigned.ipa',
      );
    });
  });

  group('Resumable download reliability & background notifications', () {
    test('resumes via HTTP Range after SocketException, EOF, stall, 200 fallback, and 416 reset',
        () async {
      final tmpDir = await Directory.systemTemp.createTemp('opencelst_resume_t');
      addTearDown(() async {
        if (await tmpDir.exists()) await tmpDir.delete(recursive: true);
      });

      final fullBytes = List<int>.generate(120, (i) => i % 251);
      final fullSha = sha256.convert(fullBytes).toString();

      // A. Mid-stream SocketException recovery via HTTP 206 Range
      var sockAttempts = 0;
      final sockRanges = <String?>[];
      final sockClient = MockClient.streaming((req, body) async {
        sockAttempts++;
        sockRanges.add(req.headers['range']);
        if (sockAttempts == 1) {
          final ctrl = StreamController<List<int>>();
          ctrl.add(fullBytes.sublist(0, 40));
          ctrl.addError(const SocketException('reset by peer'));
          unawaited(ctrl.close());
          return http.StreamedResponse(
            ctrl.stream,
            200,
            contentLength: fullBytes.length,
            headers: const {'etag': '"v1"'},
          );
        }
        return http.StreamedResponse(
          Stream<List<int>>.value(fullBytes.sublist(40)),
          206,
          contentLength: fullBytes.length - 40,
          headers: {
            'content-range': 'bytes 40-${fullBytes.length - 1}/${fullBytes.length}',
          },
        );
      });
      final sockPath = await downloadUpdatePackage(
        url: 'https://example.com/sock.exe',
        fileName: 'sock.exe',
        expectedBytes: fullBytes.length,
        expectedSha256: fullSha,
        onProgress: (_, __, ___) {},
        client: sockClient,
        directoryOverride: tmpDir.path,
        retryDelay: Duration.zero,
      );
      expect(await File(sockPath).readAsBytes(), fullBytes);
      expect(sockRanges, [null, 'bytes=40-']);

      // B. Premature EOF recovery via HTTP 206 Range
      var eofAttempts = 0;
      final eofClient = MockClient.streaming((req, body) async {
        eofAttempts++;
        if (eofAttempts == 1) {
          return http.StreamedResponse(
            Stream<List<int>>.value(fullBytes.sublist(0, 50)),
            200,
            contentLength: fullBytes.length,
          );
        }
        return http.StreamedResponse(
          Stream<List<int>>.value(fullBytes.sublist(50)),
          206,
          contentLength: fullBytes.length - 50,
          headers: {
            'content-range': 'bytes 50-${fullBytes.length - 1}/${fullBytes.length}',
          },
        );
      });
      final eofPath = await downloadUpdatePackage(
        url: 'https://example.com/eof.exe',
        fileName: 'eof.exe',
        expectedBytes: fullBytes.length,
        expectedSha256: fullSha,
        onProgress: (_, __, ___) {},
        client: eofClient,
        directoryOverride: tmpDir.path,
        retryDelay: Duration.zero,
      );
      expect(await File(eofPath).readAsBytes(), fullBytes);
      expect(eofAttempts, 2);

      // C. Stall timeout recovery via HTTP 206 Range
      var stallAttempts = 0;
      final stallClient = MockClient.streaming((req, body) async {
        stallAttempts++;
        if (stallAttempts == 1) {
          final ctrl = StreamController<List<int>>();
          ctrl.add(fullBytes.sublist(0, 30));
          // Intentionally leave stream open & idle to trigger stallTimeout.
          return http.StreamedResponse(
            ctrl.stream,
            200,
            contentLength: fullBytes.length,
          );
        }
        return http.StreamedResponse(
          Stream<List<int>>.value(fullBytes.sublist(30)),
          206,
          contentLength: fullBytes.length - 30,
          headers: {
            'content-range': 'bytes 30-${fullBytes.length - 1}/${fullBytes.length}',
          },
        );
      });
      final stallPath = await downloadUpdatePackage(
        url: 'https://example.com/stall.exe',
        fileName: 'stall.exe',
        expectedBytes: fullBytes.length,
        expectedSha256: fullSha,
        onProgress: (_, __, ___) {},
        client: stallClient,
        directoryOverride: tmpDir.path,
        retryDelay: Duration.zero,
        stallTimeout: const Duration(milliseconds: 60),
      );
      expect(await File(stallPath).readAsBytes(), fullBytes);
      expect(stallAttempts, 2);

      // D. Server ignoring Range and returning 200 OK replaces .part cleanly
      var ignoreAttempts = 0;
      final ignoreClient = MockClient.streaming((req, body) async {
        ignoreAttempts++;
        if (ignoreAttempts == 1) {
          final ctrl = StreamController<List<int>>();
          ctrl.add(fullBytes.sublist(0, 25));
          ctrl.addError(const SocketException('dropped'));
          unawaited(ctrl.close());
          return http.StreamedResponse(
            ctrl.stream,
            200,
            contentLength: fullBytes.length,
          );
        }
        return http.StreamedResponse(
          Stream<List<int>>.value(fullBytes),
          200,
          contentLength: fullBytes.length,
        );
      });
      final ignorePath = await downloadUpdatePackage(
        url: 'https://example.com/ignore.exe',
        fileName: 'ignore.exe',
        expectedBytes: fullBytes.length,
        expectedSha256: fullSha,
        onProgress: (_, __, ___) {},
        client: ignoreClient,
        directoryOverride: tmpDir.path,
        retryDelay: Duration.zero,
      );
      expect(await File(ignorePath).readAsBytes(), fullBytes);
      expect(ignoreAttempts, 2);

      // E. 416 Range Not Satisfiable resets cleanly and completes
      var r416Attempts = 0;
      final r416Client = MockClient.streaming((req, body) async {
        r416Attempts++;
        if (r416Attempts == 1) {
          final ctrl = StreamController<List<int>>();
          ctrl.add(fullBytes.sublist(0, 20));
          ctrl.addError(const SocketException('dropped'));
          unawaited(ctrl.close());
          return http.StreamedResponse(
            ctrl.stream,
            200,
            contentLength: fullBytes.length,
          );
        }
        if (r416Attempts == 2) {
          return http.StreamedResponse(
            const Stream<List<int>>.empty(),
            416,
            headers: const {'content-range': 'bytes */999'},
          );
        }
        return http.StreamedResponse(
          Stream<List<int>>.value(fullBytes),
          200,
          contentLength: fullBytes.length,
        );
      });
      final r416Path = await downloadUpdatePackage(
        url: 'https://example.com/r416.exe',
        fileName: 'r416.exe',
        expectedBytes: fullBytes.length,
        expectedSha256: fullSha,
        onProgress: (_, __, ___) {},
        client: r416Client,
        directoryOverride: tmpDir.path,
        retryDelay: Duration.zero,
      );
      expect(await File(r416Path).readAsBytes(), fullBytes);
      expect(r416Attempts, 3);
    });

    test('AppUpdateManager posts clickable progress/ready notifications and defers install in OS background',
        () async {
      final auth = _makeAuthController(releaseJson: _sampleRelease());
      addTearDown(auth.dispose);

      final progressEvents = <({String body, bool showPopup, String? payload})>[];
      final systemEvents = <({String title, String? payload, String? tag})>[];
      final cancelledTags = <String>[];
      final dlCompleter = Completer<String>();
      var installCalled = false;

      final mgr = AppUpdateManager(
        currentVersion: '1.0.0-alpha',
        currentBuildNumber: 200,
        currentBuildId: 'P20261229080000',
        releaseChannel: 'preview',
        isWebOverride: false,
        isAndroidOverride: false,
        platformKeyOverride: 'windows',
        downloadOverride: ({
          required target,
          required onProgress,
          required cancelToken,
        }) async {
          onProgress(500, 1000, 512 * 1024);
          return dlCompleter.future;
        },
        installOverride: ({required filePath, required preferShizuku}) async {
          installCalled = true;
          return const UpdateInstallResult(ok: true);
        },
        progressNotificationOverride: ({
          required tag,
          required title,
          required body,
          progress,
          max = 100,
          indeterminate = false,
          ongoing = true,
          payload,
          showPopup = false,
        }) async {
          progressEvents.add((body: body, showPopup: showPopup, payload: payload));
        },
        systemNotificationOverride: ({
          required title,
          required body,
          payload,
          tag,
        }) async {
          systemEvents.add((title: title, payload: payload, tag: tag));
        },
        cancelNotificationOverride: ({required tag}) async {
          cancelledTags.add(tag);
        },
      );
      addTearDown(mgr.dispose);

      await mgr.checkForUpdates(authController: auth, force: true);
      final dlFuture = mgr.startDownload(canAutoInstallNow: () => true);

      mgr.continueInBackground();
      expect(progressEvents.length, greaterThanOrEqualTo(1));
      expect(progressEvents.last.showPopup, isTrue);
      expect(progressEvents.last.payload, 'app_update_progress');

      mgr.setAppLifecycleState(AppLifecycleState.paused);
      expect(mgr.runningInBackground, isTrue);
      expect(progressEvents.length, greaterThanOrEqualTo(2));
      expect(progressEvents.last.showPopup, isTrue);

      dlCompleter.complete('/tmp/win-update.exe');
      await dlFuture;
      expect(installCalled, isFalse);
      expect(mgr.phase, AppUpdatePhase.readyToInstall);
      expect(systemEvents.length, 1);
      expect(systemEvents.first.payload, 'app_update_ready');
      expect(systemEvents.first.tag, 'app_update');

      mgr.cancelDownload();
      expect(cancelledTags, contains('app_update'));
    });

    test('resumable download recovers from repeated drops and disk offset resync',
        () async {
      final tmpDir = await Directory.systemTemp.createTemp('opencelst_multi_drop');
      addTearDown(() async {
        if (await tmpDir.exists()) await tmpDir.delete(recursive: true);
      });

      final fullBytes = List<int>.generate(200, (i) => (i * 7) % 251);
      final fullSha = sha256.convert(fullBytes).toString();
      var attempts = 0;
      final seenRanges = <String?>[];
      final partFile = File('${tmpDir.path}${Platform.pathSeparator}multi.exe.part');

      final client = MockClient.streaming((req, body) async {
        attempts++;
        seenRanges.add(req.headers['range']);
        if (attempts == 1) {
          final ctrl = StreamController<List<int>>();
          ctrl.add(fullBytes.sublist(0, 40));
          ctrl.addError(const SocketException('drop 1'));
          unawaited(ctrl.close());
          return http.StreamedResponse(
            ctrl.stream,
            200,
            contentLength: fullBytes.length,
            headers: const {'etag': '"m1"'},
          );
        }
        if (attempts == 2) {
          // Simulate external/partial disk truncation before retry.
          await partFile.writeAsBytes(fullBytes.sublist(0, 20), flush: true);
          return http.StreamedResponse(
            const Stream<List<int>>.empty(),
            425,
          );
        }
        if (attempts == 3) {
          // After retry, offset must resync to 20 bytes on disk!
          final ctrl = StreamController<List<int>>();
          ctrl.add(fullBytes.sublist(20, 110));
          ctrl.addError(const TlsException('transient tls reset'));
          unawaited(ctrl.close());
          return http.StreamedResponse(
            ctrl.stream,
            206,
            contentLength: 90,
            headers: {
              'content-range': 'bytes 20-109/${fullBytes.length}',
            },
          );
        }
        return http.StreamedResponse(
          Stream<List<int>>.value(fullBytes.sublist(110)),
          206,
          contentLength: fullBytes.length - 110,
          headers: {
            'content-range': 'bytes 110-${fullBytes.length - 1}/${fullBytes.length}',
          },
        );
      });

      final path = await downloadUpdatePackage(
        url: 'https://example.com/multi.exe',
        fileName: 'multi.exe',
        expectedBytes: fullBytes.length,
        expectedSha256: fullSha,
        onProgress: (_, __, ___) {},
        client: client,
        directoryOverride: tmpDir.path,
        retryDelay: Duration.zero,
      );
      expect(await File(path).readAsBytes(), fullBytes);
      expect(seenRanges, [null, 'bytes=40-', 'bytes=20-', 'bytes=110-']);
      expect(attempts, 4);
    });

    testWidgets(
        'showAppUpdateDialog deduplicates open dialogs and auto-continues in background on barrier dismiss',
        (tester) async {
      final auth = _makeAuthController(releaseJson: _sampleRelease());
      addTearDown(auth.dispose);

      final progressEvents = <({bool showPopup, String? payload})>[];
      final dlCompleter = Completer<String>();
      final mgr = AppUpdateManager(
        currentVersion: '1.0.0-alpha',
        currentBuildNumber: 200,
        currentBuildId: 'P20261229080000',
        releaseChannel: 'preview',
        isWebOverride: false,
        isAndroidOverride: false,
        platformKeyOverride: 'windows',
        downloadOverride: ({
          required target,
          required onProgress,
          required cancelToken,
        }) async {
          onProgress(300, 1000, 256 * 1024);
          return dlCompleter.future;
        },
        deleteFileOverride: (_) async => true,
        cleanupCacheOverride: ({
          bool deleteCompletedPackages = false,
          String? keepFilePath,
        }) async =>
            0,
        installOverride: ({required filePath, required preferShizuku}) async =>
            const UpdateInstallResult(ok: true),
        progressNotificationOverride: ({
          required tag,
          required title,
          required body,
          progress,
          max = 100,
          indeterminate = false,
          ongoing = true,
          payload,
          showPopup = false,
        }) async {
          progressEvents.add((showPopup: showPopup, payload: payload));
        },
        systemNotificationOverride: ({
          required title,
          required body,
          payload,
          tag,
        }) async {},
        cancelNotificationOverride: ({required tag}) async {},
      );
      addTearDown(mgr.dispose);

      await mgr.checkForUpdates(authController: auth, force: true);
      late BuildContext hostCtx;
      await tester.pumpWidget(
        MaterialApp(
          theme: CelstColors.theme(),
          home: Scaffold(
            body: Builder(
              builder: (ctx) {
                hostCtx = ctx;
                return const SizedBox.expand();
              },
            ),
          ),
        ),
      );

      unawaited(
        showAppUpdateDialog(
          hostCtx,
          manager: mgr,
          onOpenExternalUrl: (_) async {},
          onCopyUrl: (_) async {},
        ),
      );
      await tester.pumpAndSettle();
      expect(mgr.isDialogOpen, isTrue);
      expect(find.byKey(AppUpdateDialog.dialogKey), findsOneWidget);

      // Calling showAppUpdateDialog again while open must be a no-op (no duplicate stack).
      await showAppUpdateDialog(
        hostCtx,
        manager: mgr,
        onOpenExternalUrl: (_) async {},
        onCopyUrl: (_) async {},
      );
      await tester.pump();
      expect(find.byKey(AppUpdateDialog.dialogKey), findsOneWidget);

      // Start download, then dismiss dialog by tapping the barrier.
      final dlFuture = mgr.startDownload(canAutoInstallNow: () => true);
      await tester.pump();
      await tester.tapAt(const Offset(10, 10));
      await tester.pumpAndSettle();

      expect(mgr.isDialogOpen, isFalse);
      expect(mgr.runningInBackground, isTrue);
      expect(progressEvents, isNotEmpty);
      expect(progressEvents.last.showPopup, isTrue);
      expect(progressEvents.last.payload, kAppUpdateProgressPayload);

      // Re-opening dialog clears runningInBackground and shows current progress.
      unawaited(
        showAppUpdateDialog(
          hostCtx,
          manager: mgr,
          onOpenExternalUrl: (_) async {},
          onCopyUrl: (_) async {},
        ),
      );
      await tester.pumpAndSettle();
      expect(mgr.isDialogOpen, isTrue);
      expect(mgr.runningInBackground, isFalse);
      expect(find.byKey(AppUpdateDialog.dialogKey), findsOneWidget);

      mgr.cancelDownload();
      dlCompleter.complete('/tmp/unused.exe');
      await dlFuture;
    });
  });
}
