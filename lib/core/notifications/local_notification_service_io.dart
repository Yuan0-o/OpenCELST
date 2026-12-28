import 'dart:io';

import 'package:flutter/services.dart';

const MethodChannel _kNotifyChannel =
    MethodChannel('cv.opencelst.app/notifications');

Future<void> requestLocalNotificationPermission() async {
  try {
    if (Platform.isAndroid || Platform.isIOS) {
      await _kNotifyChannel.invokeMethod<bool>('requestPermission');
    }
  } catch (_) {}
}

String _escapeAppleScript(String s) =>
    s.replaceAll('\\', '\\\\').replaceAll('"', '\\"');
String _escapePowerShell(String s) => s.replaceAll("'", "''");

Future<void> showLocalSystemNotification({
  required String title,
  required String body,
}) async {
  try {
    if (Platform.isAndroid || Platform.isIOS) {
      await _kNotifyChannel.invokeMethod<void>('show', {
        'title': title,
        'body': body,
      });
      return;
    }
    if (Platform.isMacOS) {
      final script =
          'display notification "${_escapeAppleScript(body)}" with title "${_escapeAppleScript(title)}"';
      await Process.run('osascript', ['-e', script]);
      return;
    }
    if (Platform.isLinux) {
      await Process.run('notify-send', [title, body]);
      return;
    }
    if (Platform.isWindows) {
      final t = _escapePowerShell(title);
      final b = _escapePowerShell(body);
      final ps = '[Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType = WindowsRuntime] > \$null\n'
          '\$template = [Windows.UI.Notifications.ToastNotificationManager]::GetTemplateContent([Windows.UI.Notifications.ToastTemplateType]::ToastText02)\n'
          '\$nodes = \$template.GetElementsByTagName("text")\n'
          '\$nodes.Item(0).AppendChild(\$template.CreateTextNode(\'$t\')) > \$null\n'
          '\$nodes.Item(1).AppendChild(\$template.CreateTextNode(\'$b\')) > \$null\n'
          '\$toast = [Windows.UI.Notifications.ToastNotification]::new(\$template)\n'
          '[Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier("OpenCELST").Show(\$toast)\n';
      await Process.run('powershell', ['-NoProfile', '-Command', ps]);
    }
  } catch (_) {
    // Best-effort system notification; in-app banner always displays state.
  }
}
