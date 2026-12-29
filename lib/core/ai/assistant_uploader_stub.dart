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
  return AssistantUploadHandle(
    future: Future<AssistantAttachment>.error(StateError('当前环境不支持附件上传')),
    cancel: () {},
  );
}
