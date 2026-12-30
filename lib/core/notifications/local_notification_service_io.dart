import 'dart:io';

import 'package:flutter/services.dart';

const MethodChannel _kNotifyChannel =
    MethodChannel('cv.opencelst.app/notifications');

void Function(String payload)? _tapHandler;
bool _handlerWired = false;

bool get _usesNativeNotifyChannel =>
    Platform.isAndroid ||
    Platform.isIOS ||
    Platform.isWindows ||
    Platform.isMacOS;

void setLocalNotificationTapHandler(void Function(String payload)? handler) {
  _tapHandler = handler;
  if (!_handlerWired && _usesNativeNotifyChannel) {
    _handlerWired = true;
    _kNotifyChannel.setMethodCallHandler((call) async {
      if (call.method == 'onNotificationTap') {
        final payload = (call.arguments?.toString() ?? '').trim();
        if (payload.isNotEmpty) {
          _tapHandler?.call(payload);
        }
      }
    });
  }
}

Future<String?> consumeInitialNotificationPayload() async {
  try {
    if (_usesNativeNotifyChannel) {
      final p = await _kNotifyChannel.invokeMethod<String>('getInitialPayload');
      final trimmed = p?.trim() ?? '';
      return trimmed.isEmpty ? null : trimmed;
    }
  } catch (_) {}
  return null;
}

Future<void> requestLocalNotificationPermission() async {
  try {
    if (_usesNativeNotifyChannel) {
      await _kNotifyChannel.invokeMethod<bool>('requestPermission');
    }
  } catch (_) {}
}

String _escapeAppleScript(String s) =>
    s.replaceAll('\\', '\\\\').replaceAll('"', '\\"');

Future<void> _notifySendLinux({
  required String title,
  required String body,
  String? tag,
}) async {
  final args = <String>['-a', 'OpenCELST'];
  if (tag == 'app_update') {
    final res = await Process.run(
      'notify-send',
      [...args, '-r', '9041', title, body],
    );
    if (res.exitCode == 0) return;
  }
  await Process.run('notify-send', [...args, title, body]);
}

Future<void> showLocalSystemNotification({
  required String title,
  required String body,
  String? payload,
  String? tag,
}) async {
  try {
    if (_usesNativeNotifyChannel) {
      try {
        await _kNotifyChannel.invokeMethod<void>('show', {
          'title': title,
          'body': body,
          if (payload != null && payload.isNotEmpty) 'payload': payload,
          if (tag != null && tag.isNotEmpty) 'tag': tag,
        });
        return;
      } catch (_) {
        if (!Platform.isMacOS) return;
      }
    }
    if (Platform.isMacOS) {
      final script =
          'display notification "${_escapeAppleScript(body)}" with title "${_escapeAppleScript(title)}"';
      await Process.run('osascript', ['-e', script]);
      return;
    }
    if (Platform.isLinux) {
      await _notifySendLinux(title: title, body: body, tag: tag);
      return;
    }
  } catch (_) {
    // Best-effort system notification; in-app banner always displays state.
  }
}

Future<void> showLocalProgressNotification({
  required String tag,
  required String title,
  required String body,
  int? progress,
  int max = 100,
  bool indeterminate = false,
  bool ongoing = true,
  String? payload,
  bool showPopup = false,
}) async {
  try {
    if (_usesNativeNotifyChannel) {
      await _kNotifyChannel.invokeMethod<void>('showProgress', {
        'tag': tag,
        'title': title,
        'body': body,
        'progress': progress ?? -1,
        'max': max,
        'indeterminate': indeterminate,
        'ongoing': ongoing,
        if (payload != null && payload.isNotEmpty) 'payload': payload,
        'showPopup': showPopup,
      });
      return;
    }
    if (Platform.isLinux && showPopup) {
      await _notifySendLinux(title: title, body: body, tag: tag);
    }
  } catch (_) {
    // Best-effort progress notification; in-app banner always displays state.
  }
}

Future<void> cancelLocalNotification({required String tag}) async {
  try {
    if (_usesNativeNotifyChannel) {
      await _kNotifyChannel.invokeMethod<void>('cancel', {'tag': tag});
    }
  } catch (_) {}
}
