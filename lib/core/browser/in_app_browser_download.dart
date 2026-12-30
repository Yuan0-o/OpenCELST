import 'dart:convert';
import 'dart:typed_data';

import '../navigation/online_assessment_router.dart';

enum BrowserSearchEngine {
  bing(id: 'bing', label: '必应'),
  bingGlobal(id: 'bing_global', label: '必应国际'),
  baidu(id: 'baidu', label: '百度'),
  google(id: 'google', label: 'Google'),
  duckduckgo(id: 'duckduckgo', label: 'DuckDuckGo');

  final String id;
  final String label;

  const BrowserSearchEngine({required this.id, required this.label});
}

BrowserSearchEngine browserSearchEngineFromId(String? id) {
  final clean = (id ?? '').trim().toLowerCase();
  for (final engine in BrowserSearchEngine.values) {
    if (engine.id == clean) return engine;
  }
  return BrowserSearchEngine.bing;
}

String buildBrowserSearchUrl(
  String query, {
  BrowserSearchEngine engine = BrowserSearchEngine.bing,
}) {
  final encoded = Uri.encodeQueryComponent(query.trim());
  switch (engine) {
    case BrowserSearchEngine.bing:
      return 'https://www.bing.com/search?q=$encoded';
    case BrowserSearchEngine.bingGlobal:
      return 'https://www.bing.com/search?q=$encoded&ensearch=1&setmkt=zh-SG&setlang=zh-Hans';
    case BrowserSearchEngine.baidu:
      return 'https://m.baidu.com/s?word=$encoded';
    case BrowserSearchEngine.google:
      return 'https://www.google.com/search?q=$encoded';
    case BrowserSearchEngine.duckduckgo:
      return 'https://duckduckgo.com/?q=$encoded';
  }
}

String? extractSearchQueryFromUrl(String rawUrl) {
  final uri = Uri.tryParse(rawUrl.trim());
  if (uri == null || uri.host.isEmpty) return null;
  final host = uri.host.toLowerCase();
  final path = uri.path.toLowerCase();
  String? rawQuery;
  if ((host == 'bing.com' || host.endsWith('.bing.com')) &&
      (path == '/search' || path == '/search/')) {
    rawQuery = uri.queryParameters['q'];
  } else if ((host == 'google.com' ||
          host.endsWith('.google.com') ||
          host.contains('.google.')) &&
      (path == '/search' || path == '/search/')) {
    rawQuery = uri.queryParameters['q'];
  } else if ((host == 'duckduckgo.com' || host.endsWith('.duckduckgo.com')) &&
      (path.isEmpty || path == '/')) {
    rawQuery = uri.queryParameters['q'];
  } else if ((host == 'baidu.com' || host.endsWith('.baidu.com')) &&
      (path == '/s' || path == '/s/')) {
    rawQuery = uri.queryParameters['word'] ?? uri.queryParameters['wd'];
  }
  final clean = rawQuery?.trim() ?? '';
  return clean.isEmpty ? null : clean;
}

enum BrowserDownloadStatus {
  pending,
  downloading,
  paused,
  handedOff,
  completed,
  failed,
  cancelled,
}

class BrowserDownloadRequest {
  final String url;
  final String? suggestedFilename;
  final String? mimeType;
  final String? referer;
  final String? userAgent;
  final Map<String, String>? headers;

  const BrowserDownloadRequest({
    required this.url,
    this.suggestedFilename,
    this.mimeType,
    this.referer,
    this.userAgent,
    this.headers,
  });
}

class BrowserDownloadItem {
  final String id;
  final String url;
  final String filename;
  final BrowserDownloadStatus status;
  final int receivedBytes;
  final int? totalBytes;
  final String? savedPath;
  final String? message;
  final DateTime startedAt;

  const BrowserDownloadItem({
    required this.id,
    required this.url,
    required this.filename,
    required this.status,
    required this.startedAt,
    this.receivedBytes = 0,
    this.totalBytes,
    this.savedPath,
    this.message,
  });

  double? get progress {
    final total = totalBytes;
    if (total == null || total <= 0) return null;
    return (receivedBytes / total).clamp(0.0, 1.0);
  }

  bool get isActive =>
      status == BrowserDownloadStatus.pending ||
      status == BrowserDownloadStatus.downloading;

  bool get isPaused => status == BrowserDownloadStatus.paused;

  Map<String, dynamic> toJson() => {
        'id': id,
        'url': url,
        'filename': filename,
        'status': status.name,
        'receivedBytes': receivedBytes,
        'totalBytes': totalBytes,
        'savedPath': savedPath,
        'message': message,
        'startedAt': startedAt.toIso8601String(),
      };

  factory BrowserDownloadItem.fromJson(Map<String, dynamic> json) {
    final stName = (json['status'] ?? '').toString();
    final status = BrowserDownloadStatus.values.firstWhere(
      (s) => s.name == stName,
      orElse: () => BrowserDownloadStatus.completed,
    );
    return BrowserDownloadItem(
      id: (json['id'] ?? '').toString(),
      url: (json['url'] ?? '').toString(),
      filename: (json['filename'] ?? 'download').toString(),
      status: status == BrowserDownloadStatus.downloading
          ? BrowserDownloadStatus.paused
          : status,
      receivedBytes: (json['receivedBytes'] as num?)?.toInt() ?? 0,
      totalBytes: (json['totalBytes'] as num?)?.toInt(),
      savedPath: json['savedPath']?.toString(),
      message: json['message']?.toString(),
      startedAt: DateTime.tryParse((json['startedAt'] ?? '').toString()) ??
          DateTime.now(),
    );
  }

  BrowserDownloadItem copyWith({
    String? id,
    String? url,
    String? filename,
    BrowserDownloadStatus? status,
    int? receivedBytes,
    int? totalBytes,
    bool clearTotalBytes = false,
    String? savedPath,
    bool clearSavedPath = false,
    String? message,
    bool clearMessage = false,
    DateTime? startedAt,
  }) {
    return BrowserDownloadItem(
      id: id ?? this.id,
      url: url ?? this.url,
      filename: filename ?? this.filename,
      status: status ?? this.status,
      receivedBytes: receivedBytes ?? this.receivedBytes,
      totalBytes: clearTotalBytes ? null : (totalBytes ?? this.totalBytes),
      savedPath: clearSavedPath ? null : (savedPath ?? this.savedPath),
      message: clearMessage ? null : (message ?? this.message),
      startedAt: startedAt ?? this.startedAt,
    );
  }
}

const Set<String> _downloadExtensions = {
  '.apk',
  '.aab',
  '.ipa',
  '.exe',
  '.msi',
  '.dmg',
  '.pkg',
  '.appimage',
  '.deb',
  '.rpm',
  '.zip',
  '.tar',
  '.gz',
  '.tgz',
  '.bz2',
  '.xz',
  '.7z',
  '.rar',
  '.pdf',
  '.doc',
  '.docx',
  '.xls',
  '.xlsx',
  '.ppt',
  '.pptx',
  '.csv',
  '.epub',
  '.mp3',
  '.wav',
  '.m4a',
  '.flac',
  '.ogg',
  '.mp4',
  '.mov',
  '.webm',
  '.mkv',
  '.iso',
  '.bin',
  '.srt',
  '.vtt',
  '.ttf',
  '.otf',
  '.woff2',
};

const Set<String> _pageExtensions = {
  '.html',
  '.htm',
  '.xhtml',
  '.php',
  '.asp',
  '.aspx',
  '.jsp',
};

const Set<String> _downloadHosts = {
  'objects.githubusercontent.com',
  'release-assets.githubusercontent.com',
  'codeload.github.com',
};

const Set<String> _inlineMimeTypes = {
  'text/html',
  'application/xhtml+xml',
  'text/plain',
  'text/xml',
  'application/xml',
  'application/json',
  'text/markdown',
  'text/css',
  'application/javascript',
  'text/javascript',
};

const Set<String> _binaryMimeTypes = {
  'application/octet-stream',
  'application/vnd.android.package-archive',
  'application/zip',
  'application/x-zip-compressed',
  'application/gzip',
  'application/x-gzip',
  'application/x-msdownload',
  'application/x-apple-diskimage',
  'application/pdf',
  'application/x-tar',
  'application/x-7z-compressed',
  'application/x-rar-compressed',
  'application/x-debian-package',
  'application/x-executable',
};

const Map<String, String> _mimeToExtension = {
  'application/vnd.android.package-archive': '.apk',
  'application/zip': '.zip',
  'application/x-zip-compressed': '.zip',
  'application/gzip': '.gz',
  'application/x-gzip': '.gz',
  'application/x-msdownload': '.exe',
  'application/x-apple-diskimage': '.dmg',
  'application/pdf': '.pdf',
  'application/x-tar': '.tar',
  'application/x-7z-compressed': '.7z',
  'application/x-rar-compressed': '.rar',
  'application/x-debian-package': '.deb',
  'audio/mpeg': '.mp3',
  'audio/wav': '.wav',
  'audio/x-wav': '.wav',
  'audio/mp4': '.m4a',
  'audio/ogg': '.ogg',
  'audio/flac': '.flac',
  'video/mp4': '.mp4',
  'video/webm': '.webm',
  'video/quicktime': '.mov',
  'image/png': '.png',
  'image/jpeg': '.jpg',
  'image/webp': '.webp',
  'text/csv': '.csv',
  'application/json': '.json',
  'text/plain': '.txt',
};

String? _lookupHeader(Map<String, String> headers, String targetKey) {
  final lower = targetKey.toLowerCase();
  for (final entry in headers.entries) {
    if (entry.key.toLowerCase() == lower) {
      return entry.value;
    }
  }
  return null;
}

String _normalizeMimeType(String? raw) {
  if (raw == null) return '';
  return raw.split(';').first.trim().toLowerCase();
}

String _extractExtension(String pathOrName) {
  final clean = pathOrName.trim().toLowerCase();
  final slash = clean.lastIndexOf('/');
  final segment = slash >= 0 ? clean.substring(slash + 1) : clean;
  final dot = segment.lastIndexOf('.');
  if (dot <= 0 || dot == segment.length - 1) return '';
  return segment.substring(dot);
}

bool isLikelyDownloadUrl(String rawUrl) {
  final clean = rawUrl.trim();
  if (clean.isEmpty) return false;
  if (clean.toLowerCase().startsWith('data:')) return true;
  if (isOnlineAssessmentUrl(clean)) return false;

  final uri = Uri.tryParse(clean);
  if (uri == null) return false;
  final scheme = uri.scheme.toLowerCase();
  if (scheme != 'http' && scheme != 'https') return false;

  final host = uri.host.toLowerCase();
  final pathLower = uri.path.toLowerCase();
  final ext = _extractExtension(pathLower);

  if (_pageExtensions.contains(ext)) {
    return false;
  }

  if (_downloadHosts.contains(host)) {
    return true;
  }

  if ((host == 'github.com' || host == 'www.github.com') &&
      (pathLower.contains('/releases/download/') ||
          pathLower.contains('/releases/latest/download/'))) {
    return true;
  }

  for (final entry in uri.queryParameters.entries) {
    final key = entry.key.toLowerCase();
    final val = entry.value.trim().toLowerCase();
    if (key == 'response-content-disposition' && val.contains('attachment')) {
      return true;
    }
    if (key == 'download' && (val == '1' || val == 'true' || val == 'yes')) {
      return true;
    }
  }

  if (ext.isNotEmpty && _downloadExtensions.contains(ext)) {
    return true;
  }

  return false;
}

bool isDownloadHttpResponse(Map<String, String> headers, String url) {
  final disposition =
      (_lookupHeader(headers, 'content-disposition') ?? '').toLowerCase();
  if (disposition.contains('attachment')) {
    return true;
  }

  final mime = _normalizeMimeType(_lookupHeader(headers, 'content-type'));
  if (mime.isNotEmpty) {
    if (_inlineMimeTypes.contains(mime) || mime.startsWith('image/')) {
      return false;
    }
    if (_binaryMimeTypes.contains(mime) ||
        mime.startsWith('audio/') ||
        mime.startsWith('video/')) {
      return true;
    }
  }

  return isLikelyDownloadUrl(url);
}

String _sanitizeFilename(String raw) {
  var name = raw.trim();
  // Remove path separators and illegal characters for Windows/MacOS/Linux.
  name = name.replaceAll(RegExp(r'[/\\<>:"|?*\x00-\x1F\x7F]'), '_');
  // Strip leading dots to avoid hidden files or relative segments.
  name = name.replaceFirst(RegExp(r'^\.+'), '');
  name = name.trim();
  if (name.length > 160) {
    final ext = _extractExtension(name);
    if (ext.isNotEmpty && ext.length < 20) {
      final keep = 160 - ext.length;
      name = '${name.substring(0, keep)}$ext';
    } else {
      name = name.substring(0, 160);
    }
  }
  if (name.isEmpty) return 'download.bin';
  return name;
}

String? _extractContentDispositionFilename(String? contentDisposition) {
  if (contentDisposition == null || contentDisposition.trim().isEmpty) {
    return null;
  }
  final cd = contentDisposition;
  // RFC 5987: filename*=UTF-8''encoded%20name.zip
  final starMatch = RegExp(
    r'''filename\*\s*=\s*(?:[A-Za-z0-9!#$&+\-^_`{}~]+'[A-Za-z0-9\-]*')?([^;\s]+)''',
    caseSensitive: false,
  ).firstMatch(cd);
  if (starMatch != null) {
    var val = starMatch.group(1)!.trim();
    if (val.length >= 2 && val.startsWith('"') && val.endsWith('"')) {
      val = val.substring(1, val.length - 1);
    }
    try {
      final decoded = Uri.decodeComponent(val).trim();
      if (decoded.isNotEmpty) return decoded;
    } catch (_) {
      if (val.isNotEmpty) return val;
    }
  }

  final quotedMatch = RegExp(
    r'''filename\s*=\s*"([^"]+)"''',
    caseSensitive: false,
  ).firstMatch(cd);
  if (quotedMatch != null) {
    final val = quotedMatch.group(1)!.trim();
    if (val.isNotEmpty) return val;
  }

  final bareMatch = RegExp(
    r'''filename\s*=\s*([^;\s]+)''',
    caseSensitive: false,
  ).firstMatch(cd);
  if (bareMatch != null) {
    final val = bareMatch.group(1)!.trim();
    if (val.isNotEmpty) return val;
  }
  return null;
}

String resolveDownloadFilename({
  required String url,
  String? suggestedFilename,
  String? contentDisposition,
  String? contentType,
}) {
  final cdName = _extractContentDispositionFilename(contentDisposition);
  if (cdName != null && cdName.isNotEmpty) {
    return _sanitizeFilename(cdName);
  }

  if (suggestedFilename != null && suggestedFilename.trim().isNotEmpty) {
    return _sanitizeFilename(suggestedFilename);
  }

  final uri = Uri.tryParse(url.trim());
  if (uri != null &&
      uri.scheme != 'data' &&
      uri.pathSegments.isNotEmpty) {
    final lastRaw = uri.pathSegments.last.trim();
    if (lastRaw.isNotEmpty) {
      String decoded = lastRaw;
      try {
        decoded = Uri.decodeComponent(lastRaw);
      } catch (_) {}
      final cleaned = _sanitizeFilename(decoded);
      if (cleaned != 'download.bin') {
        final ext = _extractExtension(cleaned);
        if (ext.isNotEmpty) return cleaned;
        final inferredExt = _mimeToExtension[_normalizeMimeType(contentType)];
        if (inferredExt != null) return _sanitizeFilename('$cleaned$inferredExt');
        return cleaned;
      }
    }
  }

  final mime = _normalizeMimeType(contentType);
  final inferredExt = _mimeToExtension[mime] ?? '.bin';
  return _sanitizeFilename('download$inferredExt');
}

String formatByteSize(int bytes) {
  if (bytes < 0) return '0 B';
  if (bytes < 1024) return '$bytes B';
  final kb = bytes / 1024.0;
  if (kb < 1024) return '${kb.toStringAsFixed(1)} KB';
  final mb = kb / 1024.0;
  if (mb < 1024) return '${mb.toStringAsFixed(1)} MB';
  final gb = mb / 1024.0;
  return '${gb.toStringAsFixed(2)} GB';
}

String normalizeBrowserInputUrl(
  String input, {
  BrowserSearchEngine engine = BrowserSearchEngine.bing,
}) {
  final trimmed = input.trim();
  if (trimmed.isEmpty) return '';

  final lower = trimmed.toLowerCase();
  if (lower.startsWith('http://') || lower.startsWith('https://')) {
    final parsed = Uri.tryParse(trimmed);
    if (parsed != null && parsed.host.isNotEmpty) {
      return parsed.toString();
    }
  }

  final hasWhitespace = RegExp(r'\s').hasMatch(trimmed);
  final looksLikeHost = !hasWhitespace &&
      (trimmed.contains('.') ||
          lower == 'localhost' ||
          lower.startsWith('localhost:'));
  if (looksLikeHost) {
    final candidate =
        lower.startsWith('localhost') ? 'http://$trimmed' : 'https://$trimmed';
    final parsed = Uri.tryParse(candidate);
    if (parsed != null && parsed.host.isNotEmpty) {
      return parsed.toString();
    }
  }

  return buildBrowserSearchUrl(trimmed, engine: engine);
}

({String mimeType, Uint8List bytes})? decodeDataUrl(String dataUrl) {
  final clean = dataUrl.trim();
  if (!clean.toLowerCase().startsWith('data:')) return null;
  final commaIdx = clean.indexOf(',');
  if (commaIdx <= 4) return null;

  final meta = clean.substring(5, commaIdx);
  final payload = clean.substring(commaIdx + 1);
  final isBase64 = meta.toLowerCase().endsWith(';base64') ||
      meta.toLowerCase() == 'base64';
  final mimePart = isBase64
      ? meta.substring(0, meta.length - (meta.toLowerCase() == 'base64' ? 6 : 7))
      : meta;
  final mimeType = _normalizeMimeType(mimePart).isNotEmpty
      ? _normalizeMimeType(mimePart)
      : 'application/octet-stream';

  try {
    if (isBase64) {
      final normalized = payload.replaceAll(RegExp(r'\s+'), '');
      return (mimeType: mimeType, bytes: Uint8List.fromList(base64Decode(normalized)));
    }
    final decoded = Uri.decodeComponent(payload);
    return (mimeType: mimeType, bytes: Uint8List.fromList(utf8.encode(decoded)));
  } catch (_) {
    return null;
  }
}
