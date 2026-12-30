import 'package:flutter/services.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'dual_track_recorder.dart';

const String kMicPermissionRequestedKey = 'oc_mic_permission_requested_v1';

/// Requests microphone permission once on first app entry so exams aren't
/// interrupted by OS permission dialogs later. Safe on all platforms and
/// inside widget tests.
Future<bool> requestMicPermissionOnceOnFirstEntry() async {
  try {
    if (ServicesBinding.instance.runtimeType
        .toString()
        .contains('TestWidgetsFlutterBinding')) {
      return false;
    }
  } catch (_) {}

  try {
    final prefs = await SharedPreferences.getInstance();
    if (prefs.getBool(kMicPermissionRequestedKey) == true) {
      return false;
    }
    await prefs.setBool(kMicPermissionRequestedKey, true);
  } catch (_) {
    // Still attempt gracefully only if prefs unavailable? Better to skip in tests
    // without prefs to avoid surprising plugin calls.
    return false;
  }

  final recorder = DualTrackRecorder();
  try {
    return await recorder.hasPermission();
  } catch (_) {
    return false;
  } finally {
    try {
      await recorder.dispose();
    } catch (_) {}
  }
}
