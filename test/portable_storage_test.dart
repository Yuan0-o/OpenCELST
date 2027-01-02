import 'dart:convert';
import 'dart:io';

import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:opencelst/core/storage/portable_paths.dart';
import 'package:opencelst/core/storage/portable_storage_io.dart';
import 'package:opencelst/core/update/update_channel_store.dart';
import 'package:opencelst/ui/theme/theme_controller.dart';
import 'package:shared_preferences/shared_preferences.dart';
import 'package:shared_preferences_platform_interface/shared_preferences_async_platform_interface.dart';
import 'package:shared_preferences_platform_interface/shared_preferences_platform_interface.dart';
import 'package:shared_preferences_platform_interface/types.dart';

void main() {
  late SharedPreferencesStorePlatform originalStore;
  late SharedPreferencesAsyncPlatform? originalAsyncStore;
  late Directory tempRoot;

  setUp(() {
    originalStore = SharedPreferencesStorePlatform.instance;
    originalAsyncStore = SharedPreferencesAsyncPlatform.instance;
    tempRoot = Directory.systemTemp.createTempSync('opencelst_portable_test_');
    SharedPreferences.resetStatic();
    PortablePaths.resetForTest();
  });

  tearDown(() {
    SharedPreferencesStorePlatform.instance = originalStore;
    SharedPreferencesAsyncPlatform.instance = originalAsyncStore;
    SharedPreferences.resetStatic();
    PortablePaths.resetForTest();
    try {
      if (tempRoot.existsSync()) tempRoot.deleteSync(recursive: true);
    } catch (_) {}
  });

  test('non-portable mode leaves SharedPreferences store untouched and uses system temp', () {
    PortablePaths.overrideForTest(isPortable: false);
    final activated = initializePortableStorage();
    expect(activated, isFalse);
    expect(identical(SharedPreferencesStorePlatform.instance, originalStore), isTrue);
    expect(PortablePaths.resolveDownloadsDir(), isNull);
    expect(PortablePaths.resolveSubdir('updates'), isNull);

    final tmpDir = PortablePaths.resolveTempDir('opencelst_portable_probe_nonp');
    expect(tmpDir.path.startsWith(Directory.systemTemp.path), isTrue);
    try {
      if (tmpDir.existsSync()) tmpDir.deleteSync(recursive: true);
    } catch (_) {}
  });

  test('portable mode persists all SharedPreferences types and redirects paths into OpenCELST_Data', () async {
    final usbDataDir = Directory('${tempRoot.path}${Platform.pathSeparator}OpenCELST_Data');
    PortablePaths.overrideForTest(isPortable: true, dataDir: usbDataDir);

    expect(initializePortableStorage(), isTrue);
    expect(SharedPreferencesStorePlatform.instance, isA<PortableSharedPreferencesStore>());
    expect(SharedPreferencesAsyncPlatform.instance, isA<PortableSharedPreferencesAsyncStore>());

    final prefs = await SharedPreferences.getInstance();
    await prefs.setString('k_str', 'hello-usb');
    await prefs.setBool('k_bool', true);
    await prefs.setInt('k_int', 42);
    await prefs.setDouble('k_dbl', 3.5);
    await prefs.setStringList('k_list', ['a', 'b', 'c']);

    final jsonFile = File('${usbDataDir.path}${Platform.pathSeparator}shared_preferences.json');
    expect(jsonFile.existsSync(), isTrue);
    final raw = jsonDecode(jsonFile.readAsStringSync()) as Map<String, dynamic>;
    expect(raw['flutter.k_str'], 'hello-usb');
    expect(raw['flutter.k_bool'], isTrue);
    expect(raw['flutter.k_int'], 42);
    expect(raw['flutter.k_dbl'], 3.5);
    expect(raw['flutter.k_list'], ['a', 'b', 'c']);

    await prefs.remove('k_bool');
    await prefs.reload();
    expect(prefs.getBool('k_bool'), isNull);
    expect(prefs.getString('k_str'), 'hello-usb');

    // Async platform shares the same portable JSON backing.
    final asyncStore = SharedPreferencesAsyncPlatform.instance!;
    await asyncStore.setString('async_k', 'async_v', const SharedPreferencesOptions());
    expect(
      await asyncStore.getString('async_k', const SharedPreferencesOptions()),
      'async_v',
    );

    // Path redirections all live inside OpenCELST_Data.
    final videoCache = PortablePaths.resolveTempDir('opencelst_video_cache');
    final downloads = PortablePaths.resolveDownloadsDir();
    final updates = PortablePaths.resolveSubdir('updates');
    expect(videoCache.path.startsWith(usbDataDir.path), isTrue);
    expect(downloads?.path.startsWith(usbDataDir.path), isTrue);
    expect(updates?.path.startsWith(usbDataDir.path), isTrue);

    await prefs.clear();
    expect(prefs.getString('k_str'), isNull);
  });

  test('simulated USB migration between PC A and PC B preserves auth, history, assistant, keys, theme, and channel', () async {
    final usbDataDir = Directory('${tempRoot.path}${Platform.pathSeparator}USB${Platform.pathSeparator}OpenCELST_Data');
    PortablePaths.overrideForTest(isPortable: true, dataDir: usbDataDir);

    // --- PC A session ---
    expect(initializePortableStorage(), isTrue);
    final prefsA = await SharedPreferences.getInstance();
    await prefsA.setString('oc_native_session_token_v1', 'tok-usb-session-123');
    await prefsA.setString(
      'oc_cached_user_account_v1',
      jsonEncode({'user_id': '12345678', 'username': 'UsbStudent'}),
    );
    await prefsA.setString(
      'oc_exam_history_v1_12345678',
      jsonEncode([
        {'id': 'rec-1', 'paperTitle': '2026 真题 A', 'totalScore': 52.5},
      ]),
    );
    await prefsA.setString(
      'assistant.conversations.12345678',
      jsonEncode([
        {'id': 'conv-1', 'title': 'Part B 提问技巧'},
      ]),
    );
    await prefsA.setString(
      'opencelst_local_xf_keys_v1',
      jsonEncode([
        {'appId': 'demo-app', 'apiKey': 'demo-key'},
      ]),
    );

    final tcA = ThemeController();
    await tcA.setMode(ThemeMode.dark);
    tcA.dispose();
    await AppUpdateChannelStore.save('stable');

    // --- Unplug USB, plug into PC B (fresh process state) ---
    SharedPreferences.resetStatic();
    expect(initializePortableStorage(overrideDataDir: usbDataDir), isTrue);
    final prefsB = await SharedPreferences.getInstance();

    expect(prefsB.getString('oc_native_session_token_v1'), 'tok-usb-session-123');
    expect(prefsB.getString('oc_cached_user_account_v1'), contains('UsbStudent'));
    expect(prefsB.getString('oc_exam_history_v1_12345678'), contains('2026 真题 A'));
    expect(prefsB.getString('assistant.conversations.12345678'), contains('Part B 提问技巧'));
    expect(prefsB.getString('opencelst_local_xf_keys_v1'), contains('demo-app'));

    final tcB = ThemeController();
    await tcB.load();
    expect(tcB.mode, ThemeMode.dark);
    tcB.dispose();
    expect(await AppUpdateChannelStore.load(), 'stable');
  });

  test('concurrent writes succeed and corrupted primary file recovers from .bak', () async {
    final usbDataDir = Directory('${tempRoot.path}${Platform.pathSeparator}RecoverData');
    PortablePaths.overrideForTest(isPortable: true, dataDir: usbDataDir);
    expect(initializePortableStorage(), isTrue);

    final prefs = await SharedPreferences.getInstance();
    await Future.wait([
      for (var i = 0; i < 20; i++) prefs.setInt('item_$i', i),
    ]);
    // Perform one extra write so `.bak` contains valid previous snapshot.
    await prefs.setString('sentinel', 'from-backup');

    final jsonFile = File('${usbDataDir.path}${Platform.pathSeparator}shared_preferences.json');
    final bakFile = File('${jsonFile.path}.bak');
    expect(jsonFile.existsSync(), isTrue);
    expect(bakFile.existsSync(), isTrue);

    // Corrupt primary JSON file to simulate abrupt USB unplug mid-write.
    jsonFile.writeAsStringSync('{corrupted-json');
    SharedPreferences.resetStatic();
    expect(initializePortableStorage(overrideDataDir: usbDataDir), isTrue);

    final recovered = await SharedPreferences.getInstance();
    expect(recovered.getInt('item_0'), 0);
    expect(recovered.getInt('item_19'), 19);

    // Corrupt both files -> degrades cleanly to empty map without crashing.
    jsonFile.writeAsStringSync('not-json');
    bakFile.writeAsStringSync('also-not-json');
    SharedPreferences.resetStatic();
    expect(initializePortableStorage(overrideDataDir: usbDataDir), isTrue);
    final emptyPrefs = await SharedPreferences.getInstance();
    expect(emptyPrefs.getKeys(), isEmpty);
  });
}
