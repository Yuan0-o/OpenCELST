import 'dart:async';
import 'dart:convert';
import 'dart:js_interop';
import 'dart:typed_data';

import 'package:web/web.dart' as web;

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
  final completer = Completer<AssistantAttachment>();
  final xhr = web.XMLHttpRequest();
  var cancelled = false;

  void cancel() {
    if (cancelled) return;
    cancelled = true;
    try {
      xhr.abort();
    } catch (_) {}
    if (!completer.isCompleted) {
      completer.completeError(StateError('上传已取消'));
    }
  }

  xhr.open('POST', uploadUrl, true);
  xhr.withCredentials = true;
  xhr.setRequestHeader('Content-Type', 'application/octet-stream');
  xhr.setRequestHeader('X-File-Name', Uri.encodeComponent(filename));
  xhr.setRequestHeader('X-Mime-Type', mimeType);
  if (authToken != null && authToken.trim().isNotEmpty) {
    xhr.setRequestHeader('Authorization', 'Bearer ${authToken.trim()}');
  }

  xhr.upload.addEventListener(
    'progress',
    ((web.ProgressEvent e) {
      if (cancelled) return;
      if (e.lengthComputable && e.total > 0) {
        onProgress((e.loaded / e.total).clamp(0.02, 0.98));
      }
    }).toJS,
  );

  xhr.addEventListener(
    'load',
    ((web.Event _) {
      if (cancelled || completer.isCompleted) return;
      try {
        final obj = jsonDecode(xhr.responseText);
        if (xhr.status >= 200 && xhr.status < 300 && obj is Map && obj['ok'] == true) {
          final att = AssistantAttachment.fromJson(obj['attachment']);
          if (att != null) {
            onProgress(1.0);
            completer.complete(att);
            return;
          }
        }
        final err = (obj is Map ? (obj['error'] ?? obj['detail']) : null)?.toString();
        if (xhr.status == 401) {
          final code = (obj is Map ? obj['code'] : null)?.toString().trim();
          onUnauthorized?.call(
            message: err,
            code: (code != null && code.isNotEmpty) ? code : null,
          );
        }
        if (xhr.status == 413) {
          completer.completeError(
            StateError(err ?? '单个附件超出服务器上传限制（HTTP 413）'),
          );
          return;
        }
        completer.completeError(StateError(err ?? '上传失败（HTTP ${xhr.status}）'));
      } catch (_) {
        if (xhr.status == 401) {
          onUnauthorized?.call();
        }
        completer.completeError(StateError('上传响应解析失败（HTTP ${xhr.status}）'));
      }
    }).toJS,
  );

  xhr.addEventListener(
    'error',
    ((web.Event _) {
      if (!completer.isCompleted) {
        completer.completeError(StateError('网络异常，上传失败'));
      }
    }).toJS,
  );

  onProgress(0.02);
  xhr.send(bytes.toJS);
  return AssistantUploadHandle(future: completer.future, cancel: cancel);
}
