import 'package:flutter/foundation.dart';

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

/// Cancellation token passed to [downloadUpdatePackage].
class UpdateCancelToken {
  bool _cancelled = false;
  VoidCallback? _onCancel;

  bool get isCancelled => _cancelled;

  void attach(VoidCallback onCancel) {
    _onCancel = onCancel;
    if (_cancelled) {
      try {
        onCancel();
      } catch (_) {}
    }
  }

  void cancel() {
    if (_cancelled) return;
    _cancelled = true;
    final cb = _onCancel;
    _onCancel = null;
    if (cb != null) {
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
