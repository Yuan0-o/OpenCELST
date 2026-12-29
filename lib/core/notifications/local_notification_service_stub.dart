void setLocalNotificationTapHandler(void Function(String payload)? handler) {}

Future<String?> consumeInitialNotificationPayload() async => null;

Future<void> requestLocalNotificationPermission() async {}

Future<void> showLocalSystemNotification({
  required String title,
  required String body,
  String? payload,
}) async {}
