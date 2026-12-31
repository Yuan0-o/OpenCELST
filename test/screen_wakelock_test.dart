import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:opencelst/core/system/screen_wakelock.dart';

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  const channel = MethodChannel('cv.opencelst.app/wakelock');
  late List<bool> calls;

  setUp(() {
    calls = <bool>[];
    ScreenWakelock.resetForTest();
    TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger
        .setMockMethodCallHandler(channel, (call) async {
      if (call.method == 'setScreenKeepAwake') {
        final args = call.arguments as Map<dynamic, dynamic>?;
        calls.add(args?['enabled'] == true);
        return true;
      }
      return null;
    });
  });

  tearDown(() {
    ScreenWakelock.resetForTest();
    TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger
        .setMockMethodCallHandler(channel, null);
  });

  test('acquire always re-asserts, reassert checks refCount, release only disables at zero', () async {
    // Inactive reassert is a no-op
    await ScreenWakelock.reassert();
    expect(calls, isEmpty);

    // First acquire enables
    await ScreenWakelock.acquire();
    expect(ScreenWakelock.activeCount, 1);
    expect(calls, <bool>[true]);

    // Overlapping acquire still re-asserts true
    await ScreenWakelock.acquire();
    expect(ScreenWakelock.activeCount, 2);
    expect(calls, <bool>[true, true]);

    // Active reassert sends true again
    await ScreenWakelock.reassert();
    expect(calls, <bool>[true, true, true]);

    // Releasing one keeps lock active
    await ScreenWakelock.release();
    expect(ScreenWakelock.activeCount, 1);
    expect(calls, <bool>[true, true, true]);

    // Releasing last disables lock
    await ScreenWakelock.release();
    expect(ScreenWakelock.activeCount, 0);
    expect(calls, <bool>[true, true, true, false]);

    // Extra release is safely ignored
    await ScreenWakelock.release();
    expect(ScreenWakelock.activeCount, 0);
    expect(calls, <bool>[true, true, true, false]);
  });
}
