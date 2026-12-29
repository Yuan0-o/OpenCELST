import 'dart:convert';
import 'dart:io';
import 'dart:typed_data';

import 'assistant_attachment.dart';

AssistantUploadHandle uploadAssistantAttachment({
  required String uploadUrl,
  required String filename,
  required String mimeType,
  required Uint8List bytes,
  required String? authToken,
  required void Function(double progress) onProgress,
  void Function({String? message, String? code})? onUnauthorized,
}) {
  HttpClient? client;
  HttpClientRequest? req;
  var cancelled = false;

  void cancel() {
    if (cancelled) return;
    cancelled = true;
    try {
      req?.abort();
    } catch (_) {}
    try {
      client?.close(force: true);
    } catch (_) {}
  }

  final future = () async {
    client = HttpClient()..connectionTimeout = const Duration(seconds: 20);
    try {
      final uri = Uri.parse(uploadUrl);
      req = await client!.postUrl(uri);
      final r = req!;
      r.headers.set('Content-Type', 'application/octet-stream');
      r.headers.set('X-File-Name', Uri.encodeComponent(filename));
      r.headers.set('X-Mime-Type', mimeType);
      r.contentLength = bytes.length;
      if (authToken != null && authToken.trim().isNotEmpty) {
        r.headers.set('Authorization', 'Bearer ${authToken.trim()}');
      }

      const chunkSize = 32 * 1024;
      var sent = 0;
      onProgress(0.02);
      while (sent < bytes.length) {
        if (cancelled) throw StateError('上传已取消');
        final end = (sent + chunkSize < bytes.length) ? sent + chunkSize : bytes.length;
        r.add(Uint8List.sublistView(bytes, sent, end));
        sent = end;
        onProgress((sent / bytes.length).clamp(0.02, 0.96));
        await r.flush();
      }
      if (cancelled) throw StateError('上传已取消');
      final resp = await r.close().timeout(const Duration(seconds: 60));
      final bodyStr = await resp.transform(utf8.decoder).join();
      Object? obj;
      try {
        obj = jsonDecode(bodyStr);
      } catch (_) {
        obj = null;
      }
      if (resp.statusCode >= 200 && resp.statusCode < 300 && obj is Map && obj['ok'] == true) {
        final rawAtt = obj['attachment'];
        final att = AssistantAttachment.fromJson(rawAtt);
        if (att != null) {
          onProgress(1.0);
          return att;
        }
      }
      final err = (obj is Map ? (obj['error'] ?? obj['detail']) : null)?.toString();
      if (resp.statusCode == 401) {
        final code = (obj is Map ? obj['code'] : null)?.toString().trim();
        onUnauthorized?.call(
          message: err,
          code: (code != null && code.isNotEmpty) ? code : null,
        );
      }
      if (resp.statusCode == 413) {
        throw StateError(err ?? '单个附件超出服务器上传限制（HTTP 413）');
      }
      throw StateError(err ?? '上传失败（HTTP ${resp.statusCode}）');
    } finally {
      try {
        client?.close();
      } catch (_) {}
    }
  }();

  return AssistantUploadHandle(future: future, cancel: cancel);
}
