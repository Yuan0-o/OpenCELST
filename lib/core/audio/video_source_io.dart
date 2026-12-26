import 'dart:io';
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
  if (bytes != null && bytes.isNotEmpty) {
    final file = File(
      '${Directory.systemTemp.path}/opencelst_partA_${DateTime.now().microsecondsSinceEpoch}.mp4',
    );
    await file.writeAsBytes(bytes, flush: true);
    return PreparedVideoSource(
      uri: file.path,
      dispose: () async {
        try {
          if (await file.exists()) await file.delete();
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
