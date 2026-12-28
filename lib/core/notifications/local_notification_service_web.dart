import 'dart:js_interop';

import 'package:web/web.dart' as web;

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
}) async {
  try {
    if (web.Notification.permission == 'granted') {
      web.Notification(
        title,
        web.NotificationOptions(body: body, tag: 'opencelst-ai-gen'),
      );
    }
  } catch (_) {}
}
