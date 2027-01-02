import 'dart:async';
import 'dart:convert';
import 'dart:io';
import 'dart:typed_data';

import 'package:crypto/crypto.dart';

import '../storage/portable_paths.dart';
import '../video/video_cache.dart';

class PreparedVideoSource {
  final String uri;
  final Future<void> Function() dispose;

  const PreparedVideoSource({
    required this.uri,
    required this.dispose,
  });
}

String _cacheKeyForUrl(String url) {
  final hash = sha256.convert(utf8.encode(url)).toString().substring(0, 16);
  return 'url_$hash';
}

Future<PreparedVideoSource?> prepareVideoSource({
  Uint8List? bytes,
  String? url,
}) async {
  if (bytes != null && bytes.isNotEmpty) {
    final tmpDir = PortablePaths.resolveTempDir('opencelst_audio_tmp');
    final file = File(
      '${tmpDir.path}${Platform.pathSeparator}opencelst_partA_${DateTime.now().microsecondsSinceEpoch}.mp4',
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
    if (trimmed.startsWith('http://') || trimmed.startsWith('https://')) {
      final cacheKey = _cacheKeyForUrl(trimmed);
      final cachedPath = await ClientVideoCache.getCachedPath(cacheKey);
      if (cachedPath != null) {
        return PreparedVideoSource(uri: cachedPath, dispose: () async {});
      }
      unawaited(
        ClientVideoCache.cacheRemoteStream(
          cacheKey: cacheKey,
          url: trimmed,
        ),
      );
    }
    return PreparedVideoSource(uri: trimmed, dispose: () async {});
  }
  return null;
}
