import 'dart:js_interop';
import 'dart:typed_data';

import 'package:web/web.dart' as web;

class PreparedVideoSource {
  final String uri;
  final Future<void> Function() dispose;

  const PreparedVideoSource({
    required this.uri,
    required this.dispose,
  });
}

Future<PreparedVideoSource?> prepareVideoSource({
  Uint8List? bytes,
  String? url,
}) async {
  if (bytes != null && bytes.isNotEmpty) {
    final blob = web.Blob(
      <JSAny>[bytes.toJS].toJS,
      web.BlobPropertyBag(type: 'video/mp4'),
    );
    final objUrl = web.URL.createObjectURL(blob);
    return PreparedVideoSource(
      uri: objUrl,
      dispose: () async {
        try {
          web.URL.revokeObjectURL(objUrl);
        } catch (_) {}
      },
    );
  }
  final trimmed = (url ?? '').trim();
  if (trimmed.isNotEmpty) {
    return PreparedVideoSource(uri: trimmed, dispose: () async {});
  }
  return null;
}
