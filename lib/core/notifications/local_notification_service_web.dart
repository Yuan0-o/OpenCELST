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
}) async {
  try {
    if (web.Notification.permission == 'granted') {
      final n = web.Notification(
        title,
        web.NotificationOptions(body: body, tag: 'opencelst-ai-gen'),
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
