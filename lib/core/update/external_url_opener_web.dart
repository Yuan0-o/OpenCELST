import 'package:web/web.dart' as web;

Future<bool> openExternalUrl(String rawUrl) async {
  final uri = Uri.tryParse(rawUrl.trim());
  if (uri == null || (uri.scheme != 'http' && uri.scheme != 'https')) {
    return false;
  }
  try {
    web.window.open(uri.toString(), '_blank', 'noopener,noreferrer');
    return true;
  } catch (_) {
    return false;
  }
}
