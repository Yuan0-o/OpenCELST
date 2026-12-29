import 'dart:collection';
import 'dart:convert';
import 'dart:typed_data';

enum AssistantAttachmentStatus { queued, uploading, uploaded, failed }

const int kMaxAssistantAttachments = 3;
const int kMaxAssistantAttachmentBytes = 20 * 1024 * 1024;

const Set<String> _kLocalTextExts = {
  'txt', 'md', 'markdown', 'csv', 'tsv', 'json', 'xml', 'yaml', 'yml',
  'py', 'dart', 'js', 'mjs', 'ts', 'tsx', 'jsx', 'css', 'html', 'htm',
  'java', 'kt', 'swift', 'c', 'cpp', 'h', 'hpp', 'rs', 'go', 'sh',
  'sql', 'toml', 'ini', 'cfg', 'log', 'env', 'tex', 'srt', 'vtt',
};

/// Mirrors `server/assistant_assets.py:extract_text_for_llm` on the user's device
/// so attachment blobs never need to be uploaded to VPS memory/disk.
String extractLocalAttachmentContext({
  required String name,
  required String mimeType,
  required Uint8List bytes,
  int maxChars = 4000,
}) {
  final cleanName = name.trim().isEmpty ? 'attachment' : name.trim();
  final cleanMime = mimeType.split(';').first.trim().toLowerCase();
  final effectiveMime = cleanMime.isEmpty ? 'application/octet-stream' : cleanMime;
  final size = bytes.length;
  final dotIdx = cleanName.lastIndexOf('.');
  final ext = (dotIdx >= 0 && dotIdx < cleanName.length - 1)
      ? cleanName.substring(dotIdx + 1).toLowerCase()
      : '';
  final isText = effectiveMime.startsWith('text/') ||
      _kLocalTextExts.contains(ext) ||
      effectiveMime == 'application/json' ||
      effectiveMime == 'application/xml';
  if (isText) {
    final sliceEnd = (maxChars * 4) < bytes.length ? (maxChars * 4) : bytes.length;
    var text = utf8.decode(Uint8List.sublistView(bytes, 0, sliceEnd), allowMalformed: true).trim();
    if (text.length > maxChars) {
      text = '${text.substring(0, maxChars)}\n…（内容已截断）';
    }
    return '[附件文件：$cleanName ($effectiveMime, $size B)]\n$text';
  }
  if (effectiveMime.startsWith('image/')) {
    return '[图片附件：$cleanName ($effectiveMime, $size B)]（用户已附上图片）';
  }
  return '[附件：$cleanName ($effectiveMime, $size B)]';
}

class AssistantAttachment {
  final String id; // server asset_id (ast_...) or local_...
  final String name;
  final String mimeType;
  final int size;
  final bool isImage;
  final String url;
  final String downloadUrl;
  final String? localTextContext;

  const AssistantAttachment({
    required this.id,
    required this.name,
    required this.mimeType,
    required this.size,
    required this.isImage,
    required this.url,
    required this.downloadUrl,
    this.localTextContext,
  });

  bool get isLocalOnly => id.startsWith('local_');

  AssistantAttachment copyWith({
    String? id,
    String? name,
    String? mimeType,
    int? size,
    bool? isImage,
    String? url,
    String? downloadUrl,
    String? localTextContext,
  }) =>
      AssistantAttachment(
        id: id ?? this.id,
        name: name ?? this.name,
        mimeType: mimeType ?? this.mimeType,
        size: size ?? this.size,
        isImage: isImage ?? this.isImage,
        url: url ?? this.url,
        downloadUrl: downloadUrl ?? this.downloadUrl,
        localTextContext: localTextContext ?? this.localTextContext,
      );

  factory AssistantAttachment.localOnly({
    required String id,
    required String name,
    required String mimeType,
    required Uint8List bytes,
  }) {
    final cleanMime = mimeType.split(';').first.trim().toLowerCase();
    final effectiveMime = cleanMime.isEmpty ? 'application/octet-stream' : cleanMime;
    final safeId = id.startsWith('local_') ? id : 'local_$id';
    return AssistantAttachment(
      id: safeId,
      name: name,
      mimeType: effectiveMime,
      size: bytes.length,
      isImage: effectiveMime.startsWith('image/'),
      url: '',
      downloadUrl: '',
      localTextContext: extractLocalAttachmentContext(
        name: name,
        mimeType: effectiveMime,
        bytes: bytes,
      ),
    );
  }

  Map<String, dynamic> toJson() => {
        'id': id,
        'name': name,
        'mimeType': mimeType,
        'size': size,
        'isImage': isImage,
        'url': url,
        'downloadUrl': downloadUrl,
        if (localTextContext != null && localTextContext!.isNotEmpty)
          'localTextContext': localTextContext,
      };

  static AssistantAttachment? fromJson(Object? raw) {
    if (raw is! Map) return null;
    final id = (raw['id'] ?? '').toString().trim();
    if (id.isEmpty) return null;
    final ctx = raw['localTextContext']?.toString();
    return AssistantAttachment(
      id: id,
      name: (raw['name'] ?? 'attachment').toString(),
      mimeType: (raw['mimeType'] ?? 'application/octet-stream').toString(),
      size: (raw['size'] as num?)?.toInt() ?? 0,
      isImage: raw['isImage'] == true,
      url: (raw['url'] ?? '').toString(),
      downloadUrl: (raw['downloadUrl'] ?? '').toString(),
      localTextContext: (ctx != null && ctx.isNotEmpty) ? ctx : null,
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

/// Bounded in-memory LRU byte cache for recently uploaded or previewed Aure attachments.
/// Enables instant preview without extra round-trips and direct BYOK multimodal forwarding.
class AssistantAttachmentCache {
  AssistantAttachmentCache({
    this.maxEntries = 16,
    this.maxTotalBytes = 24 * 1024 * 1024,
  });

  static final AssistantAttachmentCache instance = AssistantAttachmentCache();

  final int maxEntries;
  final int maxTotalBytes;
  final LinkedHashMap<String, Uint8List> _entries = LinkedHashMap<String, Uint8List>();
  int _totalBytes = 0;

  int get length => _entries.length;
  int get totalBytes => _totalBytes;

  Uint8List? get(String id) {
    final key = id.trim();
    if (key.isEmpty) return null;
    final val = _entries.remove(key);
    if (val == null) return null;
    _entries[key] = val; // refresh MRU order
    return val;
  }

  void put(String id, Uint8List bytes) {
    final key = id.trim();
    if (key.isEmpty || bytes.isEmpty || bytes.length > maxTotalBytes) return;
    final prev = _entries.remove(key);
    if (prev != null) {
      _totalBytes -= prev.length;
    }
    _entries[key] = bytes;
    _totalBytes += bytes.length;
    while (_entries.length > maxEntries || _totalBytes > maxTotalBytes) {
      final oldestKey = _entries.keys.first;
      final removed = _entries.remove(oldestKey);
      if (removed != null) _totalBytes -= removed.length;
    }
  }

  void remove(String id) {
    final key = id.trim();
    if (key.isEmpty) return;
    final removed = _entries.remove(key);
    if (removed != null) _totalBytes -= removed.length;
  }

  void clear() {
    _entries.clear();
    _totalBytes = 0;
  }
}
