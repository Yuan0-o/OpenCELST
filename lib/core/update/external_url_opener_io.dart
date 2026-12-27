import 'dart:io';

Future<bool> openExternalUrl(String rawUrl) async {
  final uri = Uri.tryParse(rawUrl.trim());
  if (uri == null ||
      (uri.scheme != 'https' && uri.scheme != 'http') ||
      uri.host.isEmpty) {
    return false;
  }
  final target = uri.toString();
  try {
    if (Platform.isWindows) {
      await Process.start(
        'rundll32',
        ['url.dll,FileProtocolHandler', target],
        mode: ProcessStartMode.detached,
      );
      return true;
    }
    if (Platform.isMacOS) {
      await Process.start(
        'open',
        [target],
        mode: ProcessStartMode.detached,
      );
      return true;
    }
    if (Platform.isLinux) {
      await Process.start(
        'xdg-open',
        [target],
        mode: ProcessStartMode.detached,
      );
      return true;
    }
  } catch (_) {
    return false;
  }
  return false;
}
