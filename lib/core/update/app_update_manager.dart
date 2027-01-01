import 'dart:async';
import 'dart:ui' show AppLifecycleState;

import 'package:flutter/foundation.dart';
import 'package:http/http.dart' as http;

import '../app_version.dart';
import '../auth/auth_controller.dart';
import '../fonts/glyph_guard.dart';
import '../network/cf_ip_accelerator.dart';
import '../network/cf_ip_config.dart';
import '../notifications/local_notification_service.dart';
import 'app_update_platform.dart';
import 'update_channel_store.dart';

/// Lifecycle phase of the in-app update controller.
enum AppUpdatePhase {
  idle,
  checking,
  available,
  downloading,
  verifying,
  readyToInstall,
  installing,
  installed,
  upToDate,
  error,
}

/// Formats byte sizes concisely for tabular display (e.g. `28.4 MB`).
String formatByteSize(int bytes) {
  if (bytes <= 0) return '0 B';
  if (bytes < 1024) return '$bytes B';
  if (bytes < 1024 * 1024) {
    return '${(bytes / 1024).toStringAsFixed(1)} KB';
  }
  if (bytes < 1024 * 1024 * 1024) {
    return '${(bytes / (1024 * 1024)).toStringAsFixed(1)} MB';
  }
  return '${(bytes / (1024 * 1024 * 1024)).toStringAsFixed(2)} GB';
}

/// Formats transfer speed concisely for tabular display (e.g. `3.2 MB/s`).
String formatTransferSpeed(double bytesPerSecond) {
  if (!bytesPerSecond.isFinite || bytesPerSecond <= 0) return '';
  return '${formatByteSize(bytesPerSecond.round())}/s';
}

/// Coordinates auto-update preferences, startup/manual update checks,
/// streaming in-app package downloads with background continuation, and
/// Android Shizuku silent install / native installer handoff.
class AppUpdateManager extends ChangeNotifier {
  static final AppUpdateManager shared = AppUpdateManager();

  final String currentVersion;
  final int currentBuildNumber;
  final String currentBuildId;
  final String releaseChannel;
  final bool? isWebOverride;
  final bool? isAndroidOverride;
  final String? platformKeyOverride;
  final http.Client Function()? httpClientFactory;
  final Future<String> Function({
    required ReleaseAssetTarget target,
    required UpdateProgressCallback onProgress,
    required UpdateCancelToken cancelToken,
  })? downloadOverride;
  final Future<UpdateInstallResult> Function({
    required String filePath,
    required bool preferShizuku,
  })? installOverride;
  final Future<ShizukuStatus> Function()? shizukuStatusOverride;
  final Future<ShizukuStatus> Function()? shizukuRequestOverride;
  final Future<AppInstallPermissionStatus> Function()?
      installPermissionRequestOverride;
  final Future<List<String>> Function()? supportedAbisOverride;
  final Future<bool> Function(String filePath)? deleteFileOverride;
  final Future<int> Function({
    bool deleteCompletedPackages,
    String? keepFilePath,
  })? cleanupCacheOverride;
  final Future<void> Function({
    required String tag,
    required String title,
    required String body,
    int? progress,
    int max,
    bool indeterminate,
    bool ongoing,
    String? payload,
    bool showPopup,
  })? progressNotificationOverride;
  final Future<void> Function({
    required String title,
    required String body,
    String? payload,
    String? tag,
  })? systemNotificationOverride;
  final Future<void> Function({required String tag})? cancelNotificationOverride;

  bool _initialized = false;
  bool _disposed = false;
  bool _autoUpdateEnabled = false;
  bool _shizukuEnabled = false;
  ShizukuStatus _shizukuStatus = ShizukuStatus.unsupported;
  String _updateChannel;

  AppUpdatePhase _phase = AppUpdatePhase.idle;
  AppReleaseInfo? _availableRelease;
  ReleaseAssetTarget? _activeTarget;
  int _receivedBytes = 0;
  int _totalBytes = 0;
  double _bytesPerSecond = 0;
  String? _downloadedFilePath;
  String _statusMessage = '';
  String? _errorMessage;
  bool _runningInBackground = false;
  bool _dialogOpen = false;
  bool _isAppInOsBackground = false;
  bool _backgroundTaskStarted = false;
  int _lastProgressNotifMs = -10000;
  int _lastProgressNotifPct = -1;
  UpdateCancelToken? _cancelToken;
  final Set<String> _handledStartupPrompts = <String>{};
  bool Function()? _activeCanAutoInstallNow;
  bool _lastAutoInstallWhenDone = true;

  AppUpdateManager({
    this.currentVersion = kAppVersion,
    this.currentBuildNumber = kAppBuildNumber,
    this.currentBuildId = kAppBuildId,
    this.releaseChannel = kAppReleaseChannel,
    this.isWebOverride,
    this.isAndroidOverride,
    this.platformKeyOverride,
    this.httpClientFactory,
    this.downloadOverride,
    this.installOverride,
    this.shizukuStatusOverride,
    this.shizukuRequestOverride,
    this.installPermissionRequestOverride,
    this.supportedAbisOverride,
    this.deleteFileOverride,
    this.cleanupCacheOverride,
    this.progressNotificationOverride,
    this.systemNotificationOverride,
    this.cancelNotificationOverride,
    bool initialAutoUpdateEnabled = false,
    bool initialShizukuEnabled = false,
    String? initialUpdateChannel,
  })  : _autoUpdateEnabled = initialAutoUpdateEnabled,
        _shizukuEnabled = initialShizukuEnabled,
        _updateChannel = normalizeReleaseChannel(
          initialUpdateChannel ?? releaseChannel,
        );

  bool get isWeb => isWebOverride ?? kIsWeb;

  bool get isAndroid =>
      !isWeb && (isAndroidOverride ?? isAndroidUpdatePlatform());

  String get platformKey =>
      platformKeyOverride ?? currentUpdatePlatformKey();

  bool get initialized => _initialized;
  bool get autoUpdateEnabled => _autoUpdateEnabled;
  bool get shizukuEnabled => _shizukuEnabled;
  ShizukuStatus get shizukuStatus => _shizukuStatus;

  /// Whether Shizuku is actually detected on an Android device and should be
  /// exposed in Android-only settings.
  bool get shizukuAvailable => isAndroid && _shizukuStatus.isInstalled;

  /// Whether Shizuku is currently running and authorized on Android.
  bool get isShizukuAuthorized =>
      isAndroid && _shizukuStatus == ShizukuStatus.ready;

  /// Whether updates should request Shizuku installation.
  bool get shouldUseShizukuForUpdate =>
      isAndroid && (isShizukuAuthorized || _shizukuEnabled);
  String get updateChannel => _updateChannel;

  AppUpdatePhase get phase => _phase;
  AppReleaseInfo? get availableRelease => _availableRelease;
  ReleaseAssetTarget? get activeTarget => _activeTarget;
  int get receivedBytes => _receivedBytes;
  int get totalBytes => _totalBytes;
  double get bytesPerSecond => _bytesPerSecond;
  String? get downloadedFilePath => _downloadedFilePath;
  String get statusMessage => _statusMessage;
  String? get errorMessage => _errorMessage;
  bool get runningInBackground => _runningInBackground;
  bool get isDialogOpen => _dialogOpen;

  double? get progress {
    if (_totalBytes <= 0) return null;
    final ratio = _receivedBytes / _totalBytes;
    if (ratio < 0) return 0;
    if (ratio > 1) return 1;
    return ratio;
  }

  bool get isBusyDownloading =>
      _phase == AppUpdatePhase.downloading ||
      _phase == AppUpdatePhase.verifying;

  bool get canDirectDownloadActiveRelease =>
      !isWeb && _activeTarget != null;

  String get preferredDownloadUrl {
    final targetUrl = _activeTarget?.url.trim() ?? '';
    if (targetUrl.isNotEmpty) return targetUrl;
    final info = _availableRelease;
    if (info != null) {
      final platUrl = info.directAssetUrlForPlatform(platformKey)?.trim() ?? '';
      if (platUrl.isNotEmpty) return platUrl;
      return info.recommendedDownloadUrl;
    }
    return AppReleaseInfo.defaultDownloadPageUrl;
  }

  bool get showBackgroundBanner =>
      !isWeb &&
      _runningInBackground &&
      (_phase == AppUpdatePhase.downloading ||
          _phase == AppUpdatePhase.verifying ||
          _phase == AppUpdatePhase.readyToInstall ||
          _phase == AppUpdatePhase.error);

  void _safeNotify() {
    if (!_disposed) {
      notifyListeners();
    }
  }

  @override
  void dispose() {
    _disposed = true;
    _cancelToken?.cancel();
    _cancelToken = null;
    if (_backgroundTaskStarted) {
      _backgroundTaskStarted = false;
      unawaited(stopUpdateBackgroundTask());
      unawaited(_cancelUpdateNotification());
    }
    super.dispose();
  }

  Future<void> _showProgressNotif({
    required String title,
    required String body,
    int? progress,
    int max = 100,
    bool indeterminate = false,
    bool ongoing = true,
    String payload = kAppUpdateProgressPayload,
    bool showPopup = false,
  }) async {
    try {
      if (progressNotificationOverride != null) {
        await progressNotificationOverride!(
          tag: kAppUpdateNotificationTag,
          title: title,
          body: body,
          progress: progress,
          max: max,
          indeterminate: indeterminate,
          ongoing: ongoing,
          payload: payload,
          showPopup: showPopup,
        );
        return;
      }
      await showLocalProgressNotification(
        tag: kAppUpdateNotificationTag,
        title: title,
        body: body,
        progress: progress,
        max: max,
        indeterminate: indeterminate,
        ongoing: ongoing,
        payload: payload,
        showPopup: showPopup,
      );
    } catch (_) {}
  }

  Future<void> _showSystemNotif({
    required String title,
    required String body,
    String payload = kAppUpdateReadyPayload,
    String tag = kAppUpdateNotificationTag,
  }) async {
    try {
      if (systemNotificationOverride != null) {
        await systemNotificationOverride!(
          title: title,
          body: body,
          payload: payload,
          tag: tag,
        );
        return;
      }
      await showLocalSystemNotification(
        title: title,
        body: body,
        payload: payload,
        tag: tag,
      );
    } catch (_) {}
  }

  Future<void> _cancelUpdateNotification() async {
    try {
      if (cancelNotificationOverride != null) {
        await cancelNotificationOverride!(tag: kAppUpdateNotificationTag);
        return;
      }
      await cancelLocalNotification(tag: kAppUpdateNotificationTag);
    } catch (_) {}
  }

  void _emitProgressNotification({
    bool showPopup = false,
    bool force = false,
  }) {
    if (isWeb || _disposed) return;
    final nowMs = DateTime.now().millisecondsSinceEpoch;
    final ratio = progress;
    final pct = ratio != null ? (ratio * 100).clamp(0, 100).round() : null;
    if (!force && !showPopup) {
      final elapsed = nowMs - _lastProgressNotifMs;
      final pctJump = pct == null ? 0 : (pct - _lastProgressNotifPct).abs();
      if (elapsed < 900 && pctJump < 2) return;
    }
    _lastProgressNotifMs = nowMs;
    _lastProgressNotifPct = pct ?? -1;

    final title = _phase == AppUpdatePhase.verifying
        ? 'OpenCELST 正在校验更新'
        : 'OpenCELST 正在后台更新';
    final sizeText = _totalBytes > 0
        ? '${formatByteSize(_receivedBytes)} / ${formatByteSize(_totalBytes)}'
        : formatByteSize(_receivedBytes);
    final speedText = formatTransferSpeed(_bytesPerSecond);
    final String body;
    if (_phase == AppUpdatePhase.verifying) {
      body = '正在校验安装包完整性，点击返回查看进度。';
    } else if (_receivedBytes <= 0 && _totalBytes <= 0) {
      body = _statusMessage.isNotEmpty
          ? '$_statusMessage 点击返回查看进度。'
          : '正在连接下载服务器，点击返回查看进度。';
    } else {
      final parts = <String>[
        if (pct != null) '$pct%',
        sizeText,
        if (speedText.isNotEmpty) speedText,
        '点击返回查看进度',
      ];
      body = parts.join(' · ');
    }

    if (isAndroid && progressNotificationOverride == null) {
      unawaited(
        updateUpdateBackgroundTask(
          title: title,
          body: body,
          progress: pct,
          max: 100,
          indeterminate: pct == null || _phase == AppUpdatePhase.verifying,
          payload: kAppUpdateProgressPayload,
        ),
      );
      return;
    }

    final shouldNotify =
        _runningInBackground || _isAppInOsBackground || isAndroid;
    if (shouldNotify) {
      unawaited(
        _showProgressNotif(
          title: title,
          body: body,
          progress: pct,
          max: 100,
          indeterminate: pct == null || _phase == AppUpdatePhase.verifying,
          ongoing: true,
          payload: kAppUpdateProgressPayload,
          showPopup: showPopup,
        ),
      );
    }
  }

  /// Tracks OS foreground/background transitions so active downloads stay alive,
  /// post clickable system notifications, and defer auto-install until return.
  void setAppLifecycleState(AppLifecycleState state) {
    if (isWeb || _disposed) return;
    if (state == AppLifecycleState.paused ||
        state == AppLifecycleState.hidden) {
      _isAppInOsBackground = true;
      if (isBusyDownloading) {
        _runningInBackground = true;
        _safeNotify();
        _emitProgressNotification(showPopup: true, force: true);
      }
    } else if (state == AppLifecycleState.resumed) {
      _isAppInOsBackground = false;
      if (isAndroid) {
        unawaited(refreshShizukuStatus());
      }
    }
  }

  Future<bool> _deletePackageFile(
    String? filePath, {
    int maxAttempts = 1,
    Duration retryDelay = const Duration(milliseconds: 800),
  }) async {
    final clean = (filePath ?? '').trim();
    if (clean.isEmpty) return false;
    try {
      if (deleteFileOverride != null) {
        return await deleteFileOverride!(clean);
      }
      return await deleteUpdateFile(
        clean,
        maxAttempts: maxAttempts,
        retryDelay: retryDelay,
      );
    } catch (_) {
      return false;
    }
  }

  Future<void> _cleanupOnStartup() async {
    final pending = await AppUpdateSettingsStore.loadPendingCleanup();
    String? keepPath;
    if (pending != null) {
      final installed = pending.isInstalledBy(
        currentVersion: currentVersion,
        currentBuildNumber: currentBuildNumber,
        currentBuildId: currentBuildId,
      );
      final ageMs = DateTime.now().millisecondsSinceEpoch - pending.savedAtMs;
      final stale = pending.savedAtMs > 0 &&
          (ageMs > const Duration(minutes: 10).inMilliseconds ||
              ageMs < -const Duration(minutes: 5).inMilliseconds);
      if (installed || stale) {
        await AppUpdateSettingsStore.clearPendingCleanup();
        if (deleteFileOverride != null) {
          await _deletePackageFile(pending.filePath);
        } else {
          final deleted = await _deletePackageFile(
            pending.filePath,
            maxAttempts: 1,
          );
          if (!deleted && platformKey == 'windows') {
            unawaited(
              _deletePackageFile(
                pending.filePath,
                maxAttempts: 6,
                retryDelay: const Duration(seconds: 1),
              ),
            );
          }
        }
      } else {
        keepPath = pending.filePath;
      }
    }

    if (cleanupCacheOverride != null) {
      try {
        await cleanupCacheOverride!(
          deleteCompletedPackages: true,
          keepFilePath: keepPath,
        );
      } catch (_) {}
    } else {
      unawaited(
        cleanupUpdateCacheDirectory(
          deleteCompletedPackages: true,
          keepFilePath: keepPath,
        ),
      );
    }
  }

  Future<void> initialize() async {
    if (isWeb) {
      _initialized = true;
      return;
    }
    final results = await Future.wait<Object>([
      AppUpdateSettingsStore.loadAutoUpdateEnabled(defaultValue: _autoUpdateEnabled),
      AppUpdateSettingsStore.loadShizukuEnabled(defaultValue: _shizukuEnabled),
      AppUpdateChannelStore.load(defaultChannel: releaseChannel),
    ]);
    _autoUpdateEnabled = results[0] as bool;
    _shizukuEnabled = isAndroid ? results[1] as bool : false;
    _updateChannel = normalizeReleaseChannel(results[2] as String);
    await _cleanupOnStartup();
    if (isAndroid) {
      await refreshShizukuStatus(notify: false);
      if (!_shizukuStatus.isInstalled && _shizukuEnabled) {
        _shizukuEnabled = false;
        await AppUpdateSettingsStore.saveShizukuEnabled(false);
      }
    } else {
      _shizukuStatus = ShizukuStatus.unsupported;
    }
    _initialized = true;
    _safeNotify();
  }

  Future<void> refreshShizukuStatus({
    bool notify = true,
    bool autoEnableIfReady = true,
  }) async {
    if (!isAndroid) {
      _shizukuEnabled = false;
      _shizukuStatus = ShizukuStatus.unsupported;
      if (notify) _safeNotify();
      return;
    }
    try {
      final status = shizukuStatusOverride != null
          ? await shizukuStatusOverride!()
          : await getShizukuStatus();
      _shizukuStatus = status;
    } catch (_) {
      _shizukuStatus = ShizukuStatus.unsupported;
    }
    if (!_shizukuStatus.isInstalled && _shizukuEnabled) {
      _shizukuEnabled = false;
      unawaited(AppUpdateSettingsStore.saveShizukuEnabled(false));
    } else if (autoEnableIfReady &&
        _shizukuStatus == ShizukuStatus.ready &&
        !_shizukuEnabled) {
      _shizukuEnabled = true;
      unawaited(AppUpdateSettingsStore.saveShizukuEnabled(true));
    }
    if (notify) _safeNotify();
  }

  Future<AppInstallPermissionStatus> setAutoUpdateEnabled(bool enabled) async {
    if (_autoUpdateEnabled == enabled) {
      return AppInstallPermissionStatus.notRequired;
    }
    _autoUpdateEnabled = enabled;
    _safeNotify();
    await AppUpdateSettingsStore.saveAutoUpdateEnabled(enabled);
    if (!enabled || !isAndroid) {
      return AppInstallPermissionStatus.notRequired;
    }
    await refreshShizukuStatus();
    if (_shizukuStatus == ShizukuStatus.ready) {
      return AppInstallPermissionStatus.notRequired;
    }
    try {
      return installPermissionRequestOverride != null
          ? await installPermissionRequestOverride!()
          : await requestInstallPackagesPermission();
    } catch (_) {
      return AppInstallPermissionStatus.unavailable;
    }
  }

  Future<ShizukuStatus> setShizukuEnabled(bool enabled) async {
    if (!isAndroid) {
      _shizukuEnabled = false;
      _shizukuStatus = ShizukuStatus.unsupported;
      _safeNotify();
      return ShizukuStatus.unsupported;
    }
    await refreshShizukuStatus(notify: false, autoEnableIfReady: false);
    if (!_shizukuStatus.isInstalled) {
      _shizukuEnabled = false;
      _safeNotify();
      await AppUpdateSettingsStore.saveShizukuEnabled(false);
      return _shizukuStatus;
    }
    if (!enabled && _shizukuStatus == ShizukuStatus.ready) {
      _shizukuEnabled = true;
      _safeNotify();
      await AppUpdateSettingsStore.saveShizukuEnabled(true);
      return ShizukuStatus.ready;
    }
    _shizukuEnabled = enabled;
    _safeNotify();
    await AppUpdateSettingsStore.saveShizukuEnabled(enabled);
    if (enabled && _shizukuStatus == ShizukuStatus.permissionRequired) {
      try {
        _shizukuStatus = shizukuRequestOverride != null
            ? await shizukuRequestOverride!()
            : await requestShizukuPermission();
      } catch (_) {}
    }
    _safeNotify();
    return _shizukuStatus;
  }

  Future<void> setUpdateChannel(String channel) async {
    final normalized = normalizeReleaseChannel(channel);
    _updateChannel = normalized;
    _safeNotify();
    await AppUpdateChannelStore.save(normalized);
  }

  String shizukuStatusSubtitle() {
    if (!shizukuAvailable) {
      return '';
    }
    if (isShizukuAuthorized) {
      return '已授权，更新将自动通过 Shizuku 静默安装';
    }
    if (!_shizukuEnabled) {
      return '授权 Shizuku 后将自动静默安装更新，未授权时使用系统安装器';
    }
    return switch (_shizukuStatus) {
      ShizukuStatus.ready => '已授权，更新将自动通过 Shizuku 静默安装',
      ShizukuStatus.permissionRequired => '点击开关重新请求 Shizuku 授权，未授权时回退系统安装器',
      ShizukuStatus.notRunning => 'Shizuku 未运行，更新将自动回退系统安装器',
      ShizukuStatus.notInstalled || ShizukuStatus.unsupported => '',
    };
  }

  bool hasHandledStartupPrompt(String identity) =>
      _handledStartupPrompts.contains(identity);

  void markStartupPromptHandled(String identity) {
    _handledStartupPrompts.add(identity);
  }

  /// Prepares an already-fetched release for confirmation / download UI.
  Future<void> setCandidateRelease(AppReleaseInfo info) async {
    if (isAndroid) {
      await refreshShizukuStatus(notify: false);
    }
    final abis = isAndroid ? await _loadSupportedAbis() : const <String>[];
    final target = info.resolveDirectPackage(
      platform: platformKey,
      androidSupportedAbis: abis,
    );
    _availableRelease = info;
    _activeTarget = target;
    if (!isBusyDownloading) {
      _phase = AppUpdatePhase.available;
      _errorMessage = null;
      _statusMessage = '';
      _runningInBackground = false;
    }
    _safeNotify();
  }

  Future<List<String>> _loadSupportedAbis() async {
    try {
      if (supportedAbisOverride != null) {
        return await supportedAbisOverride!();
      }
      return await getAndroidSupportedAbis();
    } catch (_) {
      return const [];
    }
  }

  /// Checks for updates against `/api/community/release`.
  ///
  /// When [isStartupAutoCheck] is true, returns `null` immediately if
  /// [autoUpdateEnabled] is false or a download is already in progress.
  Future<AppReleaseInfo?> checkForUpdates({
    required AuthController authController,
    bool force = false,
    bool isStartupAutoCheck = false,
    String? channelOverride,
  }) async {
    if (isWeb) return null;
    if (isStartupAutoCheck && !_autoUpdateEnabled) {
      return null;
    }
    if (isBusyDownloading || _phase == AppUpdatePhase.installing) {
      return _availableRelease;
    }

    final targetChannel = normalizeReleaseChannel(
      channelOverride ?? _updateChannel,
    );
    if (!isStartupAutoCheck) {
      _phase = AppUpdatePhase.checking;
      _errorMessage = null;
      _safeNotify();
    }

    try {
      final info = await authController.checkLatestRelease(
        channel: targetChannel,
        force: force,
      );
      if (info.name.isNotEmpty) {
        await GlyphGuard.ensure(info.name);
      }
      final newer = info.matchesChannel(targetChannel) &&
          hasNewerVersion(
            currentVersion: currentVersion,
            currentBuild: currentBuildNumber,
            latestVersion: info.version,
            latestBuild: info.buildNumber,
            currentBuildId: currentBuildId,
            latestBuildId: info.buildId,
          );
      if (newer) {
        if (isAndroid) {
          await refreshShizukuStatus(notify: false);
        }
        final abis = isAndroid ? await _loadSupportedAbis() : const <String>[];
        _availableRelease = info;
        _activeTarget = info.resolveDirectPackage(
          platform: platformKey,
          androidSupportedAbis: abis,
        );
        _phase = AppUpdatePhase.available;
        _errorMessage = null;
        _statusMessage = '';
        _safeNotify();
        return info;
      }

      _availableRelease = null;
      _activeTarget = null;
      _phase = AppUpdatePhase.upToDate;
      _errorMessage = null;
      _statusMessage = '当前已是最新版本';
      _safeNotify();
      return null;
    } on AuthApiException catch (e) {
      if (!isStartupAutoCheck) {
        _phase = AppUpdatePhase.error;
        _errorMessage = e.message;
        _safeNotify();
      }
      return null;
    } catch (_) {
      if (!isStartupAutoCheck) {
        _phase = AppUpdatePhase.error;
        _errorMessage = '检查更新失败，请稍后重试';
        _safeNotify();
      }
      return null;
    }
  }

  /// Starts direct in-app streaming download for [activeTarget].
  Future<void> startDownload({
    bool autoInstallWhenDone = true,
    bool Function()? canAutoInstallNow,
  }) async {
    final target = _activeTarget;
    if (isWeb || target == null) return;
    if (isBusyDownloading) return;

    _lastAutoInstallWhenDone = autoInstallWhenDone;
    _activeCanAutoInstallNow = canAutoInstallNow;

    final prevPath = _downloadedFilePath;
    if (prevPath != null && prevPath.isNotEmpty) {
      _downloadedFilePath = null;
      unawaited(_deletePackageFile(prevPath));
    }

    final token = UpdateCancelToken();
    _cancelToken = token;
    _phase = AppUpdatePhase.downloading;
    _receivedBytes = 0;
    _totalBytes = target.expectedBytes ?? 0;
    _bytesPerSecond = 0;
    _errorMessage = null;
    _downloadedFilePath = null;
    _statusMessage = '正在连接下载服务器…';
    _lastProgressNotifMs = -10000;
    _lastProgressNotifPct = -1;
    _backgroundTaskStarted = true;
    _safeNotify();

    if (progressNotificationOverride == null &&
        systemNotificationOverride == null) {
      unawaited(requestLocalNotificationPermission());
      unawaited(
        startUpdateBackgroundTask(
          title: 'OpenCELST 正在后台更新',
          body: '正在连接下载服务器，点击返回查看进度。',
          indeterminate: true,
          payload: kAppUpdateProgressPayload,
        ),
      );
    }
    if (_runningInBackground || _isAppInOsBackground) {
      _emitProgressNotification(showPopup: true, force: true);
    }

    http.Client? ownedClient;
    try {
      String path;
      if (downloadOverride != null) {
        try {
          path = await downloadOverride!(
            target: target,
            cancelToken: token,
            onProgress: (received, total, speed) {
              if (token.isCancelled || _disposed) return;
              _receivedBytes = received;
              if (total > 0) _totalBytes = total;
              _bytesPerSecond = speed;
              _statusMessage = '正在下载更新…';
              _safeNotify();
              _emitProgressNotification();
            },
          );
        } on UpdateDownloadCancelledException {
          rethrow;
        } catch (_) {
          final fbUrl = target.fallbackUrl;
          if (token.isCancelled ||
              fbUrl == null ||
              fbUrl.isEmpty ||
              fbUrl == target.url) {
            rethrow;
          }
          final fbTarget = ReleaseAssetTarget(
            platform: target.platform,
            key: target.key,
            url: fbUrl,
            fileName: target.fileName,
            expectedBytes: target.expectedBytes,
            expectedSha256: target.expectedSha256,
          );
          _receivedBytes = 0;
          _bytesPerSecond = 0;
          _statusMessage = '主线路不可用，正在切换备用线路下载…';
          _safeNotify();
          _emitProgressNotification(force: true);
          path = await downloadOverride!(
            target: fbTarget,
            cancelToken: token,
            onProgress: (received, total, speed) {
              if (token.isCancelled || _disposed) return;
              _receivedBytes = received;
              if (total > 0) _totalBytes = total;
              _bytesPerSecond = speed;
              _statusMessage = '正在下载更新…';
              _safeNotify();
              _emitProgressNotification();
            },
          );
        }
      } else {
        ownedClient = httpClientFactory?.call();
        Future<String> attempt(String url) => downloadUpdatePackage(
              url: url,
              fileName: target.fileName,
              expectedBytes: target.expectedBytes,
              expectedSha256: target.expectedSha256,
              cancelToken: token,
              client: ownedClient,
              onTransportFailure: (host) {
                if (CfIpValidator.shouldAccelerateHost(host)) {
                  final ip = CfIpAccelerator.shared.selectedIp;
                  if (ip != null && ip.isNotEmpty) {
                    CfIpAccelerator.shared.reportFailure(ip);
                  }
                }
              },
              onVerifying: () {
                if (token.isCancelled || _disposed) return;
                _phase = AppUpdatePhase.verifying;
                _bytesPerSecond = 0;
                _statusMessage = '正在校验安装包…';
                _safeNotify();
                _emitProgressNotification(force: true);
              },
              onProgress: (received, total, speed) {
                if (token.isCancelled || _disposed) return;
                _receivedBytes = received;
                if (total > 0) _totalBytes = total;
                _bytesPerSecond = speed;
                _statusMessage = '正在下载更新…';
                _safeNotify();
                _emitProgressNotification();
              },
            );
        final fbUrl = target.fallbackUrl?.trim();
        final candidateUrls = <String>[
          target.url,
          if (fbUrl != null && fbUrl.isNotEmpty && fbUrl != target.url) ...[
            fbUrl,
            target.url,
          ],
        ];
        Object? lastError;
        String? completedPath;
        for (var i = 0; i < candidateUrls.length; i++) {
          final currentUrl = candidateUrls[i];
          if (i > 0) {
            if (token.isCancelled) {
              throw const UpdateDownloadCancelledException();
            }
            _receivedBytes = 0;
            _bytesPerSecond = 0;
            _statusMessage = i == 1
                ? '主线路不可用，正在切换备用线路下载…'
                : '备用线路中断，正在重新连接主线路…';
            _safeNotify();
            _emitProgressNotification(force: true);
          }
          try {
            completedPath = await attempt(currentUrl);
            break;
          } on UpdateDownloadCancelledException {
            rethrow;
          } catch (e) {
            lastError = e;
            if (token.isCancelled || i + 1 >= candidateUrls.length) {
              rethrow;
            }
          }
        }
        if (completedPath == null) {
          throw lastError ?? const FormatException('下载安装包失败，请检查网络后重试');
        }
        path = completedPath;
      }

      if (token.isCancelled || _disposed) {
        await _deletePackageFile(path);
        return;
      }
      _backgroundTaskStarted = false;
      unawaited(stopUpdateBackgroundTask());
      _downloadedFilePath = path;
      _cancelToken = null;
      _bytesPerSecond = 0;
      if (_totalBytes > 0 && _receivedBytes < _totalBytes) {
        _receivedBytes = _totalBytes;
      }

      final canInstall =
          !_isAppInOsBackground && (_activeCanAutoInstallNow?.call() ?? true);
      if (_lastAutoInstallWhenDone && canInstall) {
        _runningInBackground = false;
        unawaited(_cancelUpdateNotification());
        await installDownloadedPackage();
      } else {
        _phase = AppUpdatePhase.readyToInstall;
        _statusMessage = '安装包已下载完成，点击「立即安装」完成升级';
        _safeNotify();
        unawaited(
          _showSystemNotif(
            title: 'OpenCELST 更新已就绪',
            body: '新版本安装包已下载完成，点击返回应用即可安装升级。',
            payload: kAppUpdateReadyPayload,
            tag: kAppUpdateNotificationTag,
          ),
        );
      }
    } on UpdateDownloadCancelledException {
      _backgroundTaskStarted = false;
      unawaited(stopUpdateBackgroundTask());
      unawaited(_cancelUpdateNotification());
      final oldPath = _downloadedFilePath;
      _downloadedFilePath = null;
      if (oldPath != null && oldPath.isNotEmpty) {
        await _deletePackageFile(oldPath);
      }
      _cancelToken = null;
      _bytesPerSecond = 0;
      _runningInBackground = false;
      _phase =
          _availableRelease != null ? AppUpdatePhase.available : AppUpdatePhase.idle;
      _statusMessage = '';
      _errorMessage = null;
      _safeNotify();
    } catch (e) {
      if (token.isCancelled) return;
      _backgroundTaskStarted = false;
      unawaited(stopUpdateBackgroundTask());
      final oldPath = _downloadedFilePath;
      _downloadedFilePath = null;
      if (oldPath != null && oldPath.isNotEmpty) {
        await _deletePackageFile(oldPath);
      }
      _cancelToken = null;
      _bytesPerSecond = 0;
      _phase = AppUpdatePhase.error;
      _errorMessage = e is FormatException
          ? e.message
          : '下载安装包失败，请检查网络后重试';
      _statusMessage = '';
      _safeNotify();
      if (_runningInBackground || _isAppInOsBackground) {
        unawaited(
          _showSystemNotif(
            title: 'OpenCELST 更新下载失败',
            body: '下载未能完成，点击返回应用查看详情并重试。',
            payload: kAppUpdateProgressPayload,
            tag: kAppUpdateNotificationTag,
          ),
        );
      } else {
        unawaited(_cancelUpdateNotification());
      }
    } finally {
      ownedClient?.close();
    }
  }

  void continueInBackground() {
    if (!isBusyDownloading && _phase != AppUpdatePhase.readyToInstall) return;
    _runningInBackground = true;
    _safeNotify();
    if (_phase == AppUpdatePhase.readyToInstall) {
      unawaited(
        _showSystemNotif(
          title: 'OpenCELST 更新已就绪',
          body: '新版本安装包已下载完成，点击返回应用即可安装升级。',
          payload: kAppUpdateReadyPayload,
          tag: kAppUpdateNotificationTag,
        ),
      );
    } else {
      _emitProgressNotification(showPopup: true, force: true);
    }
  }

  void markDialogOpened() {
    _dialogOpen = true;
    if (_runningInBackground) {
      _runningInBackground = false;
      _safeNotify();
    }
  }

  void markDialogClosed() {
    _dialogOpen = false;
    if (isBusyDownloading && !_runningInBackground && !_disposed) {
      continueInBackground();
    }
  }

  void cancelDownload() {
    final token = _cancelToken;
    _cancelToken = null;
    token?.cancel();
    if (_backgroundTaskStarted) {
      _backgroundTaskStarted = false;
      unawaited(stopUpdateBackgroundTask());
    }
    unawaited(_cancelUpdateNotification());
    _runningInBackground = false;
    _bytesPerSecond = 0;
    _phase =
        _availableRelease != null ? AppUpdatePhase.available : AppUpdatePhase.idle;
    _statusMessage = '';
    _errorMessage = null;
    _safeNotify();
  }

  void dismissError() {
    _runningInBackground = false;
    _errorMessage = null;
    _phase =
        _availableRelease != null ? AppUpdatePhase.available : AppUpdatePhase.idle;
    _safeNotify();
  }

  Future<UpdateInstallResult> installDownloadedPackage() async {
    final path = _downloadedFilePath;
    if (path == null || path.isEmpty) {
      const res = UpdateInstallResult(
        ok: false,
        message: '安装包不存在，请重新下载',
      );
      _phase = AppUpdatePhase.error;
      _errorMessage = res.message;
      _safeNotify();
      return res;
    }

    if (isAndroid) {
      await refreshShizukuStatus(notify: false);
    }
    final preferShizuku = shouldUseShizukuForUpdate;

    _phase = AppUpdatePhase.installing;
    _statusMessage = isShizukuAuthorized
        ? '正在通过 Shizuku 静默安装…'
        : '正在启动安装程序…';
    _errorMessage = null;
    _safeNotify();

    final release = _availableRelease;
    await AppUpdateSettingsStore.savePendingCleanup(
      PendingUpdatePackage(
        filePath: path,
        targetVersion: release?.version ?? '',
        targetBuildNumber: release?.buildNumber ?? 0,
        targetBuildId: release?.buildId ?? '',
        savedAtMs: DateTime.now().millisecondsSinceEpoch,
      ),
    );

    UpdateInstallResult result;
    try {
      if (installOverride != null) {
        result = await installOverride!(
          filePath: path,
          preferShizuku: preferShizuku,
        );
      } else {
        result = await installDownloadedUpdate(
          filePath: path,
          preferShizuku: preferShizuku,
        );
      }
    } catch (_) {
      result = const UpdateInstallResult(
        ok: false,
        message: '启动安装程序失败，请重试',
      );
    }

    if (result.needsPermission) {
      await AppUpdateSettingsStore.clearPendingCleanup();
      _phase = AppUpdatePhase.readyToInstall;
      _statusMessage = result.message.isNotEmpty
          ? result.message
          : '请允许安装未知应用后点击「立即安装」';
      _errorMessage = null;
    } else if (result.ok) {
      if (!result.needsUserAction) {
        await _deletePackageFile(path);
        _downloadedFilePath = null;
        await AppUpdateSettingsStore.clearPendingCleanup();
      }
      _phase = AppUpdatePhase.installed;
      _runningInBackground = false;
      _statusMessage = result.message.isNotEmpty
          ? result.message
          : (isAndroid && result.usedShizuku
              ? '已通过 Shizuku 静默安装更新'
              : '已调起安装程序');
      _errorMessage = null;
    } else {
      await AppUpdateSettingsStore.clearPendingCleanup();
      _phase = AppUpdatePhase.error;
      _errorMessage =
          result.message.isNotEmpty ? result.message : '安装失败，请重试';
      _statusMessage = '';
    }
    _safeNotify();
    return result;
  }
}
