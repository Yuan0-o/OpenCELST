import 'package:flutter/foundation.dart';

/// Status returned when checking or requesting Android install-unknown-apps permission.
enum AppInstallPermissionStatus {
  notRequired,
  granted,
  requested,
  unavailable,
}

AppInstallPermissionStatus parseAppInstallPermissionStatus(String? raw) {
  switch ((raw ?? '').trim().toLowerCase()) {
    case 'granted':
      return AppInstallPermissionStatus.granted;
    case 'requested':
      return AppInstallPermissionStatus.requested;
    case 'unavailable':
      return AppInstallPermissionStatus.unavailable;
    default:
      return AppInstallPermissionStatus.notRequired;
  }
}

/// Runtime availability and authorization state for Shizuku on Android.
enum ShizukuStatus {
  unsupported,
  notInstalled,
  notRunning,
  permissionRequired,
  ready,
}

ShizukuStatus parseShizukuStatus(String? raw) {
  switch ((raw ?? '').trim().toLowerCase()) {
    case 'ready':
      return ShizukuStatus.ready;
    case 'permission_required':
      return ShizukuStatus.permissionRequired;
    case 'not_running':
      return ShizukuStatus.notRunning;
    case 'not_installed':
      return ShizukuStatus.notInstalled;
    default:
      return ShizukuStatus.unsupported;
  }
}

extension ShizukuStatusX on ShizukuStatus {
  /// Whether Shizuku is installed/present on this Android device.
  bool get isInstalled =>
      this == ShizukuStatus.ready ||
      this == ShizukuStatus.permissionRequired ||
      this == ShizukuStatus.notRunning;
}

/// Result returned when invoking a platform package installer.
class UpdateInstallResult {
  final bool ok;
  final bool usedShizuku;
  final bool needsPermission;
  final bool needsUserAction;
  final String message;

  const UpdateInstallResult({
    required this.ok,
    this.usedShizuku = false,
    this.needsPermission = false,
    this.needsUserAction = false,
    this.message = '',
  });
}

/// Exception thrown when an in-app update download is explicitly cancelled.
class UpdateDownloadCancelledException implements Exception {
  const UpdateDownloadCancelledException();

  @override
  String toString() => '已取消下载更新';
}

const String kAppUpdateNotificationTag = 'app_update';
const String kAppUpdateProgressPayload = 'app_update_progress';
const String kAppUpdateReadyPayload = 'app_update_ready';

/// Cancellation token passed to [downloadUpdatePackage].
class UpdateCancelToken {
  bool _cancelled = false;
  final List<VoidCallback> _listeners = <VoidCallback>[];

  bool get isCancelled => _cancelled;

  void attach(VoidCallback onCancel) {
    if (_cancelled) {
      try {
        onCancel();
      } catch (_) {}
      return;
    }
    if (!_listeners.contains(onCancel)) {
      _listeners.add(onCancel);
    }
  }

  void detach(VoidCallback onCancel) {
    _listeners.remove(onCancel);
  }

  void cancel() {
    if (_cancelled) return;
    _cancelled = true;
    final snapshot = List<VoidCallback>.from(_listeners);
    _listeners.clear();
    for (final cb in snapshot) {
      try {
        cb();
      } catch (_) {}
    }
  }
}

typedef UpdateProgressCallback = void Function(
  int receivedBytes,
  int totalBytes,
  double bytesPerSecond,
);
