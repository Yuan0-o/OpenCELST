void setLocalNotificationTapHandler(void Function(String payload)? handler) {}

Future<String?> consumeInitialNotificationPayload() async => null;

Future<void> requestLocalNotificationPermission() async {}

Future<void> showLocalSystemNotification({
  required String title,
  required String body,
  String? payload,
  String? tag,
}) async {}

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
