import 'package:flutter/services.dart';

/// Native screen wake lock controller backed by `cv.opencelst.app/wakelock`.
class ScreenWakelock {
  const ScreenWakelock._();

  static const MethodChannel _channel =
      MethodChannel('cv.opencelst.app/wakelock');
  static int _refCount = 0;

  static int get activeCount => _refCount;

  static Future<void> acquire() async {
    _refCount += 1;
    await setEnabled(true);
  }

  static Future<void> release() async {
    if (_refCount <= 0) {
      _refCount = 0;
      return;
    }
    _refCount -= 1;
    if (_refCount == 0) {
      await setEnabled(false);
    }
  }

  static Future<void> reassert() async {
    if (_refCount > 0) {
      await setEnabled(true);
    }
  }

  static Future<void> setEnabled(bool enabled) async {
    try {
      await _channel.invokeMethod<bool>(
        'setScreenKeepAwake',
        <String, Object>{'enabled': enabled},
      );
    } catch (_) {
      // Gracefully ignore missing handlers in widget tests or unsupported hosts.
    }
  }

  static void resetForTest() {
    _refCount = 0;
  }
}
