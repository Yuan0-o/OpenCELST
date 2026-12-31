/// Cross-platform screen wake lock stub used on unsupported targets.
class ScreenWakelock {
  const ScreenWakelock._();

  static int get activeCount => 0;

  static Future<void> acquire() async {}

  static Future<void> release() async {}

  static Future<void> reassert() async {}

  static Future<void> setEnabled(bool enabled) async {}

  static void resetForTest() {}
}
