import 'dart:js_interop';

import 'package:web/web.dart' as web;

void Function(String payload)? _webTapHandler;

void setLocalNotificationTapHandler(void Function(String payload)? handler) {
  _webTapHandler = handler;
}

Future<String?> consumeInitialNotificationPayload() async => null;

Future<void> requestLocalNotificationPermission() async {
  try {
    final perm = web.Notification.permission;
    if (perm == 'default') {
      await web.Notification.requestPermission().toDart;
    }
  } catch (_) {}
}

Future<void> showLocalSystemNotification({
  required String title,
  required String body,
  String? payload,
  String? tag,
}) async {
  try {
    if (web.Notification.permission == 'granted') {
      final resolvedTag =
          (tag != null && tag.trim().isNotEmpty) ? tag.trim() : 'opencelst-ai-gen';
      final n = web.Notification(
        title,
        web.NotificationOptions(body: body, tag: resolvedTag),
      );
      if (payload != null && payload.isNotEmpty) {
        n.onclick = ((web.Event _) {
          try {
            web.window.focus();
          } catch (_) {}
          _webTapHandler?.call(payload);
        }).toJS;
      }
    }
  } catch (_) {}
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
}) async {}

Future<void> cancelLocalNotification({required String tag}) async {}
