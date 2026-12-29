import 'dart:typed_data';

enum AssistantAttachmentStatus { queued, uploading, uploaded, failed }

const int kMaxAssistantAttachments = 3;
const int kMaxAssistantAttachmentBytes = 20 * 1024 * 1024;

class AssistantAttachment {
  final String id; // server asset_id (ast_...)
  final String name;
  final String mimeType;
  final int size;
  final bool isImage;
  final String url;
  final String downloadUrl;

  const AssistantAttachment({
    required this.id,
    required this.name,
    required this.mimeType,
    required this.size,
    required this.isImage,
    required this.url,
    required this.downloadUrl,
  });

  Map<String, dynamic> toJson() => {
        'id': id,
        'name': name,
        'mimeType': mimeType,
        'size': size,
        'isImage': isImage,
        'url': url,
        'downloadUrl': downloadUrl,
      };

  static AssistantAttachment? fromJson(Object? raw) {
    if (raw is! Map) return null;
    final id = (raw['id'] ?? '').toString().trim();
    if (id.isEmpty) return null;
    return AssistantAttachment(
      id: id,
      name: (raw['name'] ?? 'attachment').toString(),
      mimeType: (raw['mimeType'] ?? 'application/octet-stream').toString(),
      size: (raw['size'] as num?)?.toInt() ?? 0,
      isImage: raw['isImage'] == true,
      url: (raw['url'] ?? '').toString(),
      downloadUrl: (raw['downloadUrl'] ?? '').toString(),
    );
  }
}

class AssistantAttachmentDraft {
  final String localId;
  final String name;
  final String mimeType;
  final Uint8List bytes;
  AssistantAttachmentStatus status;
  double progress; // 0.0..1.0
  AssistantAttachment? uploaded;
  String? error;
  void Function()? cancelFn;

  AssistantAttachmentDraft({
    required this.localId,
    required this.name,
    required this.mimeType,
    required this.bytes,
    this.status = AssistantAttachmentStatus.queued,
    this.progress = 0.0,
    this.uploaded,
    this.error,
    this.cancelFn,
  });

  int get size => bytes.length;
  bool get isImage => mimeType.toLowerCase().startsWith('image/');
  bool get isReady => status == AssistantAttachmentStatus.uploaded && uploaded != null;
}

class AssistantUploadHandle {
  final Future<AssistantAttachment> future;
  final void Function() cancel;
  const AssistantUploadHandle({required this.future, required this.cancel});
}
