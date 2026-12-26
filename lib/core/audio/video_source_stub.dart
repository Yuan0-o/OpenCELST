import 'dart:typed_data';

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
  final trimmed = (url ?? '').trim();
  if (trimmed.isNotEmpty) {
    return PreparedVideoSource(uri: trimmed, dispose: () async {});
  }
  return null;
}
