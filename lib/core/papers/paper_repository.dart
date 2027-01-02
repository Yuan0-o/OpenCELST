import 'dart:convert';

import 'package:archive/archive.dart';
import 'package:flutter/foundation.dart';
import 'package:flutter/services.dart';
import 'package:http/http.dart' as http;

import '../fonts/glyph_guard.dart';
import '../models/celst_paper.dart';

/// Unified paper source adapter: bundled 48 real papers (2016–2026, `assets/papers/`),
/// HTTP `papers/index.json` fallback, and strict `.zip` import.
class PaperRepository {
  static const String _nativePapersBaseUrl = String.fromEnvironment(
    'ONLINE_PAPERS_BASE_URL',
    defaultValue: 'https://app.opencelst.cv/',
  );

  /// Resolves relative paths like `papers/index.json` across Web (same-origin)
  /// and native Android/Windows builds (ONLINE_PAPERS_BASE_URL).
  static Uri resolvePaperUri(String pathOrUrl) {
    final parsed = Uri.tryParse(pathOrUrl);
    if (parsed != null && parsed.hasScheme) {
      return parsed;
    }
    if (kIsWeb) {
      return Uri.base.resolve(pathOrUrl);
    }
    final base = _nativePapersBaseUrl.endsWith('/')
        ? _nativePapersBaseUrl
        : '$_nativePapersBaseUrl/';
    return Uri.parse(base).resolve(pathOrUrl);
  }

  /// Checks ZIP magic header (`PK`).
  static bool isZipBytes(Uint8List bytes) {
    return bytes.length >= 4 && bytes[0] == 0x50 && bytes[1] == 0x4B;
  }

  static int? _parseSrtTimestampMs(String raw) {
    final token = raw.trim().split(RegExp(r'\s+')).first;
    final hms = RegExp(r'^(\d{1,2}):(\d{2}):(\d{2})[,.](\d{1,3})$').firstMatch(token);
    if (hms != null) {
      final h = int.parse(hms.group(1)!);
      final min = int.parse(hms.group(2)!);
      final s = int.parse(hms.group(3)!);
      final ms = int.parse(hms.group(4)!.padRight(3, '0'));
      return ((h * 60 + min) * 60 + s) * 1000 + ms;
    }
    final msMatch = RegExp(r'^(\d{1,2}):(\d{2})[,.](\d{1,3})$').firstMatch(token);
    if (msMatch != null) {
      final min = int.parse(msMatch.group(1)!);
      final s = int.parse(msMatch.group(2)!);
      final ms = int.parse(msMatch.group(3)!.padRight(3, '0'));
      return (min * 60 + s) * 1000 + ms;
    }
    return null;
  }

  /// Parses standard `.srt` / `.vtt` subtitle text into millisecond-aligned [SubtitleCue] items.
  static List<SubtitleCue> parseSrt(String srt) {
    final normalized = srt
        .replaceAll('\uFEFF', '')
        .replaceAll('\r\n', '\n')
        .replaceAll('\r', '\n')
        .trim();
    if (normalized.isEmpty) return const [];

    final cues = <SubtitleCue>[];
    final blocks = normalized.split(RegExp(r'\n{2,}'));
    for (final block in blocks) {
      final lines = block.split('\n').map((l) => l.trim()).where((l) => l.isNotEmpty).toList();
      if (lines.length < 2) continue;
      final timeIdx = lines.indexWhere((l) => l.contains('-->'));
      if (timeIdx == -1 || timeIdx + 1 >= lines.length) continue;
      final parts = lines[timeIdx].split('-->');
      if (parts.length != 2) continue;
      final startMs = _parseSrtTimestampMs(parts[0]);
      final endMs = _parseSrtTimestampMs(parts[1]);
      if (startMs == null || endMs == null || startMs < 0 || endMs < startMs) continue;
      final text = lines
          .sublist(timeIdx + 1)
          .join(' ')
          .replaceAll(RegExp(r'\{\\[^}]*\}'), '')
          .replaceAll(RegExp(r'<[^>]+>'), '')
          .replaceAll(RegExp(r'\s+'), ' ')
          .trim();
      if (text.isEmpty) continue;
      cues.add(SubtitleCue(startMs: startMs, endMs: endMs, text: text));
    }
    return cues;
  }

  static void _requireAsset(
    Map<String, Uint8List> assets,
    String path,
    String label,
  ) {
    final data = assets[path];
    if (data == null || data.isEmpty) {
      throw FormatException('缺少$label文件：$path');
    }
  }

  static String _requireText(
    Map<String, dynamic> obj,
    String key,
    String label,
  ) {
    final val = (obj[key] as String?)?.trim() ?? '';
    if (val.isEmpty) {
      throw FormatException('manifest.json 缺少必填文字字段：$label ($key)');
    }
    return val;
  }

  static bool _hasZipExtension(String fileName) {
    final trimmed = fileName.trim();
    final path = Uri.tryParse(trimmed)?.path;
    final candidate = (path != null && path.isNotEmpty) ? path : trimmed;
    return candidate.toLowerCase().endsWith('.zip');
  }

  static String? _extractZipFileNameFromDisposition(
    Map<String, String> headers,
  ) {
    String? disposition;
    for (final entry in headers.entries) {
      if (entry.key.toLowerCase() == 'content-disposition') {
        disposition = entry.value;
        break;
      }
    }
    if (disposition == null || disposition.trim().isEmpty) return null;

    final utf8Match = RegExp(
      r"filename\*\s*=\s*(?:UTF-8|utf-8)''([^;]+)",
    ).firstMatch(disposition);
    if (utf8Match != null) {
      final raw = utf8Match.group(1)!.trim();
      String decoded = raw;
      try {
        decoded = Uri.decodeComponent(raw);
      } catch (_) {}
      final cleaned = decoded.replaceAll('"', '').trim();
      if (cleaned.isNotEmpty && _hasZipExtension(cleaned)) {
        return cleaned;
      }
    }

    final quotedMatch = RegExp(
      r'filename\s*=\s*"([^"]+)"',
      caseSensitive: false,
    ).firstMatch(disposition);
    if (quotedMatch != null) {
      final cleaned = quotedMatch.group(1)!.trim();
      if (cleaned.isNotEmpty && _hasZipExtension(cleaned)) {
        return cleaned;
      }
    }

    final bareMatch = RegExp(
      r'filename\s*=\s*([^;\s"]+)',
      caseSensitive: false,
    ).firstMatch(disposition);
    if (bareMatch != null) {
      final cleaned = bareMatch.group(1)!.trim();
      if (cleaned.isNotEmpty && _hasZipExtension(cleaned)) {
        return cleaned;
      }
    }
    return null;
  }

  /// Imports a downloaded paper ZIP archive while allowing extensionless REST
  /// endpoints (such as `/api/exercises/{id}/download`) when `Content-Disposition`
  /// advertises a `.zip` filename or the payload starts with ZIP magic bytes.
  static CelstPaper importDownloadedPaperBytes(
    Uint8List bodyBytes, {
    required String url,
    Map<String, String> headers = const {},
  }) {
    final String? effectiveFileName;
    if (_hasZipExtension(url)) {
      effectiveFileName = url;
    } else {
      final fromHeader = _extractZipFileNameFromDisposition(headers);
      if (fromHeader != null) {
        effectiveFileName = fromHeader;
      } else if (isZipBytes(bodyBytes)) {
        effectiveFileName = null;
      } else {
        effectiveFileName = url;
      }
    }
    return importFromZipBytes(bodyBytes, fileName: effectiveFileName);
  }

  /// Encodes a [CelstPaper] and its in-memory [CelstPaper.audioAssets] into a standard `.zip` archive.
  static Uint8List exportToZipBytes(CelstPaper paper) {
    final archive = Archive();
    final manifestBytes = Uint8List.fromList(utf8.encode(jsonEncode(paper.toJson())));
    archive.addFile(ArchiveFile('manifest.json', manifestBytes.length, manifestBytes));

    final addedPaths = <String>{'manifest.json'};
    paper.audioAssets.forEach((rawPath, data) {
      var normalized = rawPath.replaceAll('\\', '/').trim();
      while (normalized.startsWith('./')) {
        normalized = normalized.substring(2);
      }
      if (normalized.isEmpty ||
          normalized.startsWith('/') ||
          normalized.contains('..') ||
          normalized.contains('__MACOSX/') ||
          addedPaths.contains(normalized)) {
        return;
      }
      addedPaths.add(normalized);
      archive.addFile(ArchiveFile(normalized, data.length, data));
    });

    return Uint8List.fromList(ZipEncoder().encode(archive));
  }

  /// Decodes and strictly validates a `.zip` archive in memory.
  static CelstPaper importFromZipBytes(
    Uint8List zipBytes, {
    String? fileName,
  }) {
    if (fileName != null && !_hasZipExtension(fileName)) {
      throw const FormatException('仅支持导入 .zip 格式试卷包');
    }
    if (!isZipBytes(zipBytes)) {
      throw const FormatException('文件不是有效的 ZIP 压缩包');
    }

    Archive archive;
    try {
      archive = ZipDecoder().decodeBytes(zipBytes);
    } catch (_) {
      throw const FormatException('ZIP 压缩包已损坏或无法解压');
    }

    Map<String, dynamic>? manifest;
    final assets = <String, Uint8List>{};
    String? srtContent;

    for (final file in archive) {
      if (!file.isFile) continue;
      final normalizedName = file.name.replaceAll('\\', '/');
      if (normalizedName.contains('__MACOSX/')) continue;
      final raw = file.content as List<int>;
      final data = raw is Uint8List ? raw : Uint8List.fromList(raw);

      if (normalizedName == 'manifest.json' ||
          normalizedName.endsWith('/manifest.json')) {
        try {
          final jsonStr = utf8.decode(data);
          final decoded = jsonDecode(jsonStr);
          if (decoded is! Map<String, dynamic>) {
            throw const FormatException('manifest.json 根节点必须为 JSON 对象');
          }
          manifest = decoded;
        } on FormatException {
          rethrow;
        } catch (_) {
          throw const FormatException('manifest.json 不是合法的 UTF-8 JSON');
        }
      } else {
        assets[normalizedName] = data;
        final mediaIdx = normalizedName.indexOf('media/');
        if (mediaIdx != -1) {
          assets[normalizedName.substring(mediaIdx)] = data;
        }
        if (normalizedName == 'media/partA/subtitles.srt' ||
            normalizedName.endsWith('/media/partA/subtitles.srt') ||
            normalizedName == 'media/partA/subtitles.vtt' ||
            normalizedName.endsWith('/media/partA/subtitles.vtt')) {
          try {
            srtContent = utf8.decode(data);
          } catch (_) {
            throw const FormatException('partA 字幕文件必须为 UTF-8 编码');
          }
        }
      }
    }

    if (manifest == null) {
      throw const FormatException('题库包缺少根目录 manifest.json');
    }

    // Optional flow validation
    final rawFlow = manifest['flow'];
    if (rawFlow != null) {
      if (rawFlow is! Map<String, dynamic>) {
        throw const FormatException('manifest.json 的 flow 必须为对象');
      }
      rawFlow.forEach((k, v) {
        if (v is! num || !v.isFinite || v < 0) {
          throw FormatException('manifest.json 的 flow.$k 必须为非负有限数值');
        }
      });
    }

    // Optional custom system prompts validation
    final rawPrompts = manifest['prompts'];
    if (rawPrompts != null) {
      if (rawPrompts is! Map<String, dynamic>) {
        throw const FormatException('manifest.json 的 prompts 必须为对象');
      }
      rawPrompts.forEach((k, v) {
        if (v is! String || v.trim().isEmpty) {
          throw FormatException('manifest.json 的 prompts.$k 必须为非空文件路径字符串');
        }
        _requireAsset(assets, v.trim(), '自定义引导音频 ($k)');
      });
    }

    _requireText(manifest, 'id', '试卷ID');
    _requireText(manifest, 'title', '试卷标题');

    final rawSection = (manifest['section'] as String?)?.trim().toLowerCase() ?? 'full';
    if (!const {'full', 'part_a', 'part_b', 'part_c'}.contains(rawSection)) {
      throw const FormatException('manifest.json 的 section 不受支持');
    }
    final checkA = rawSection == 'full' || rawSection == 'part_a';
    final checkB = rawSection == 'full' || rawSection == 'part_b';
    final checkC = rawSection == 'full' || rawSection == 'part_c';

    final rawPartA = manifest['partA'];
    final rawPartB = manifest['partB'];
    final rawPartC = manifest['partC'];
    if (checkA && rawPartA is! Map<String, dynamic>) {
      throw const FormatException('manifest.json 缺少 partA 对象');
    }
    if (checkB && rawPartB is! Map<String, dynamic>) {
      throw const FormatException('manifest.json 缺少 partB 对象');
    }
    if (checkC && rawPartC is! Map<String, dynamic>) {
      throw const FormatException('manifest.json 缺少 partC 对象');
    }

    final partA = rawPartA is Map<String, dynamic>
        ? Map<String, dynamic>.from(rawPartA)
        : <String, dynamic>{'title': 'Part A', 'modelAudio': '', 'text': ''};
    final partB = rawPartB is Map<String, dynamic>
        ? Map<String, dynamic>.from(rawPartB)
        : <String, dynamic>{
            'title': 'Part B',
            'scenarioZh': '',
            'dialogueAudio': '',
            'threeQuestions': const <dynamic>[],
            'fiveAnswers': const <dynamic>[],
          };
    final partC = rawPartC is Map<String, dynamic>
        ? Map<String, dynamic>.from(rawPartC)
        : <String, dynamic>{
            'title': 'Part C',
            'storyHintZh': '',
            'keywords': const <dynamic>[],
            'storyAudio': '',
            'keyPoints': const <dynamic>[],
          };

    if (checkA) {
      // Part A validation + optional videoAsset & SRT auto-binding
      final partAText = _requireText(partA, 'text', 'Part A 朗读短文');
      if (RegExp(r'[()\[\]]').hasMatch(partAText)) {
        throw const FormatException('partA.text 不能包含括号 ( ) [ ]');
      }

      final existingVideoAsset = (partA['videoAsset'] as String?)?.trim() ?? '';
      if (existingVideoAsset.isEmpty) {
        if (assets['media/partA/video.mp4']?.isNotEmpty ?? false) {
          partA['videoAsset'] = 'media/partA/video.mp4';
        }
      } else {
        _requireAsset(assets, existingVideoAsset, 'Part A 视频');
      }
      final hasEmbeddedVideo = ((partA['videoAsset'] as String?)?.trim().isNotEmpty ?? false) &&
          (assets[(partA['videoAsset'] as String).trim()]?.isNotEmpty ?? false);

      final rawModelAudio = (partA['modelAudio'] as String?)?.trim() ?? '';
      if (rawModelAudio.isEmpty && hasEmbeddedVideo) {
        partA['modelAudio'] = '';
      } else {
        final partAAudio =
            rawModelAudio.isNotEmpty ? rawModelAudio : 'media/partA/audio.mp3';
        partA['modelAudio'] = partAAudio;
        _requireAsset(assets, partAAudio, 'Part A 示范音频');
      }

      final rawVideoSource = partA['videoSource'];
      if (rawVideoSource != null) {
        if (rawVideoSource is! Map<String, dynamic>) {
          throw const FormatException('partA.videoSource 必须为对象');
        }
        final provider = (rawVideoSource['provider'] as String?)?.trim() ?? '';
        final mode = (rawVideoSource['mode'] as String?)?.trim() ?? '';
        if (provider.isEmpty || mode.isEmpty) {
          throw const FormatException('partA.videoSource 缺少 provider 或 mode');
        }
        final clips = rawVideoSource['clips'];
        if (clips != null) {
          if (clips is! List) {
            throw const FormatException('partA.videoSource.clips 必须为数组');
          }
          for (var i = 0; i < clips.length; i++) {
            final c = clips[i];
            if (c is! Map<String, dynamic>) {
              throw FormatException('partA.videoSource.clips[${i + 1}] 必须为对象');
            }
            final u = (c['url'] as String?)?.trim() ?? '';
            if (u.isEmpty || (!u.startsWith('http://') && !u.startsWith('https://'))) {
              throw FormatException('partA.videoSource.clips[${i + 1}] url 非法');
            }
          }
        }
      }

      final existingSubs = partA['subtitles'];
      if ((existingSubs == null || (existingSubs is List && existingSubs.isEmpty)) &&
          srtContent != null &&
          srtContent.trim().isNotEmpty) {
        final parsedCues = parseSrt(srtContent);
        if (parsedCues.isEmpty) {
          throw const FormatException('partA.srt 格式无效，未解析出有效字幕条目');
        }
        partA['subtitles'] = parsedCues.map((c) => c.toJson()).toList();
      } else if (existingSubs != null) {
        if (existingSubs is! List) {
          throw const FormatException('partA.subtitles 必须为数组');
        }
        for (var i = 0; i < existingSubs.length; i++) {
          final cue = existingSubs[i];
          if (cue is! Map<String, dynamic>) {
            throw FormatException('partA.subtitles[${i + 1}] 必须为对象');
          }
          final startMs = (cue['startMs'] as num?)?.toInt();
          final endMs = (cue['endMs'] as num?)?.toInt();
          final text = (cue['text'] as String?)?.trim() ?? '';
          if (startMs == null || endMs == null || startMs < 0 || endMs < startMs) {
            throw FormatException('partA.subtitles[${i + 1}] 时间轴非法');
          }
          if (text.isEmpty) {
            throw FormatException('partA.subtitles[${i + 1}] 字幕文本为空');
          }
        }
      }
    }

    if (checkB) {
      // Part B validation
      _requireText(partB, 'scenarioZh', 'Part B 情景提示词');
      final dialoguePlayCount = partB['dialoguePlayCount'];
      if (dialoguePlayCount != null &&
          (dialoguePlayCount is! int || dialoguePlayCount < 1 || dialoguePlayCount > 2)) {
        throw const FormatException('partB.dialoguePlayCount 必须为 1 或 2');
      }
      final dialogueAudio = (partB['dialogueAudio'] as String?)?.trim().isNotEmpty == true
          ? (partB['dialogueAudio'] as String).trim()
          : 'media/partB/dialogue.mp3';
      partB['dialogueAudio'] = dialogueAudio;
      _requireAsset(assets, dialogueAudio, 'Part B 对话音频');

      final threeQs = partB['threeQuestions'];
      if (threeQs is! List || threeQs.length != 3) {
        throw FormatException(
          'partB.threeQuestions 必须正好为 3 题（当前 ${threeQs is List ? threeQs.length : 0} 题）',
        );
      }
      for (var i = 0; i < threeQs.length; i++) {
        final rawItem = threeQs[i];
        if (rawItem is! Map<String, dynamic>) {
          throw FormatException('partB.threeQuestions[${i + 1}] 格式错误');
        }
        _requireText(rawItem, 'promptZh', 'Part B 三问第${i + 1}题中文提示');
        _requireText(rawItem, 'computerReplyTranscript', 'Part B 三问第${i + 1}题电脑回答文本');
        final rpc = rawItem['replyPlayCount'];
        if (rpc != null && (rpc is! int || rpc < 1 || rpc > 2)) {
          throw FormatException('partB.threeQuestions[${i + 1}].replyPlayCount 必须为 1 或 2');
        }
        final rgm = rawItem['replyGapMs'];
        if (rgm != null && (rgm is! num || !rgm.isFinite || rgm < 0)) {
          throw FormatException('partB.threeQuestions[${i + 1}].replyGapMs 必须为非负有限数值');
        }
        final replyAudio = (rawItem['computerReplyAudio'] as String?)?.trim() ?? '';
        if (replyAudio.isEmpty) {
          throw FormatException('partB.threeQuestions[${i + 1}] 缺少 computerReplyAudio');
        }
        _requireAsset(assets, replyAudio, 'Part B 三问第${i + 1}题回答音频');
      }

      final fiveAns = partB['fiveAnswers'];
      if (fiveAns is! List || fiveAns.length != 5) {
        throw FormatException(
          'partB.fiveAnswers 必须正好为 5 题（当前 ${fiveAns is List ? fiveAns.length : 0} 题）',
        );
      }
      for (var i = 0; i < fiveAns.length; i++) {
        final rawItem = fiveAns[i];
        if (rawItem is! Map<String, dynamic>) {
          throw FormatException('partB.fiveAnswers[${i + 1}] 格式错误');
        }
        _requireText(rawItem, 'questionEn', 'Part B 五答第${i + 1}题英文提问');
        final qpc = rawItem['questionPlayCount'];
        if (qpc != null && (qpc is! int || qpc < 1 || qpc > 2)) {
          throw FormatException('partB.fiveAnswers[${i + 1}].questionPlayCount 必须为 1 或 2');
        }
        final qgm = rawItem['questionGapMs'];
        if (qgm != null && (qgm is! num || !qgm.isFinite || qgm < 0)) {
          throw FormatException('partB.fiveAnswers[${i + 1}].questionGapMs 必须为非负有限数值');
        }
        final ili = rawItem['includesLeadIn'];
        if (ili != null && ili is! bool) {
          throw FormatException('partB.fiveAnswers[${i + 1}].includesLeadIn 必须为布尔值');
        }
        final qAudio = (rawItem['questionAudio'] as String?)?.trim() ?? '';
        if (qAudio.isEmpty) {
          throw FormatException('partB.fiveAnswers[${i + 1}] 缺少 questionAudio');
        }
        _requireAsset(assets, qAudio, 'Part B 五答第${i + 1}题提问音频');
      }
    }

    if (checkC) {
      // Part C validation
      _requireText(partC, 'storyHintZh', 'Part C 故事梗概提示词');
      final keywords = partC['keywords'];
      if (keywords is! List || keywords.isEmpty) {
        throw const FormatException('partC.keywords 不能为空（建议提供 5 个关键词）');
      }
      final storyTranscript = _requireText(partC, 'storyTranscript', 'Part C 故事原文');
      if (RegExp(r'[()\[\]]').hasMatch(storyTranscript)) {
        throw const FormatException('partC.storyTranscript 不能包含括号 ( ) [ ]');
      }
      final storyAudio = (partC['storyAudio'] as String?)?.trim().isNotEmpty == true
          ? (partC['storyAudio'] as String).trim()
          : 'media/partC/story.mp3';
      partC['storyAudio'] = storyAudio;
      _requireAsset(assets, storyAudio, 'Part C 故事音频');

      final keyPoints = partC['keyPoints'];
      if (keyPoints is! List || keyPoints.isEmpty) {
        throw const FormatException('partC.keyPoints 不能为空');
      }
    }

    final normalizedManifest = Map<String, dynamic>.from(manifest)
      ..['section'] = rawSection
      ..['partA'] = partA
      ..['partB'] = partB
      ..['partC'] = partC;

    return CelstPaper.fromJson(normalizedManifest, audioAssets: assets);
  }

  List<OnlinePaperEntry> _parseCatalogJson(String jsonStr) {
    final decoded = jsonDecode(jsonStr);
    final list = decoded is List<dynamic>
        ? decoded
        : (decoded as Map<String, dynamic>)['papers'] as List<dynamic>? ??
            const [];
    return list
        .map((e) => OnlinePaperEntry.fromJson(e as Map<String, dynamic>))
        .where((e) => e.url.isNotEmpty)
        .toList();
  }

  /// Loads the 48 real Guangdong CELST papers (2016–2026) bundled inside `assets/papers/index.json`.
  Future<List<OnlinePaperEntry>> loadBundledCatalog() async {
    try {
      final data = await rootBundle.load('assets/papers/index.json');
      final raw = utf8.decode(
        data.buffer.asUint8List(data.offsetInBytes, data.lengthInBytes),
      );
      return _parseCatalogJson(raw);
    } catch (_) {
      return const [];
    }
  }

  /// Loads the bundled 48 real papers (2016–2026, `assets/papers/index.json`) first,
  /// falling back to HTTP `papers/index.json` only if the bundled catalog is unavailable.
  Future<List<OnlinePaperEntry>> fetchOnlineCatalog() async {
    final bundled = await loadBundledCatalog();
    if (bundled.isNotEmpty) return bundled;
    try {
      final resp = await http
          .get(resolvePaperUri('papers/index.json'))
          .timeout(const Duration(seconds: 3));
      if (resp.statusCode == 200) {
        final items = _parseCatalogJson(utf8.decode(resp.bodyBytes));
        if (items.isNotEmpty) return items;
      }
    } catch (_) {}
    return const [];
  }

  static final http.Client _sharedClient = http.Client();

  static bool? _parseOptionalBool(Object? raw) {
    if (raw is bool) return raw;
    if (raw is num) {
      if (raw == 1) return true;
      if (raw == 0) return false;
      return null;
    }
    if (raw is String) {
      final normalized = raw.trim().toLowerCase();
      if (normalized == 'true' || normalized == '1') return true;
      if (normalized == 'false' || normalized == '0') return false;
    }
    return null;
  }

  /// Fetches persistent VPS online question bank items (`full`, `part_a`, `part_b`, `part_c`).
  Future<List<OnlinePaperEntry>> fetchOnlineBank(
    String apiBaseUrl, {
    String kind = 'full',
    int limit = 20,
    http.Client? client,
  }) =>
      fetchOnlineBankWithRetry(
        apiBaseUrl,
        kind: kind,
        limit: limit,
        client: client,
      );

  /// Internal retry-capable implementation of [fetchOnlineBank] exposed for unit testing
  /// without changing the public signature overridden by widget test fakes.
  @visibleForTesting
  Future<List<OnlinePaperEntry>> fetchOnlineBankWithRetry(
    String apiBaseUrl, {
    String kind = 'full',
    int limit = 20,
    http.Client? client,
    int? maxAttempts,
    Duration retryDelay = const Duration(milliseconds: 350),
  }) async {
    final base = apiBaseUrl.trim().replaceAll(RegExp(r'/+$'), '');
    if (base.isEmpty) return const [];
    final safeLimit = limit.clamp(1, 50);
    final attempts = (maxAttempts ?? (client == null ? 2 : 1)).clamp(1, 3);
    final uri = Uri.parse(
      '$base/api/papers/online-bank?kind=${Uri.encodeQueryComponent(kind)}&shuffle=1&limit=$safeLimit',
    );
    for (var attempt = 0; attempt < attempts; attempt++) {
      final ownsClient = client == null && attempt > 0;
      final httpClient =
          ownsClient ? http.Client() : (client ?? _sharedClient);
      var shouldRetry = false;
      try {
        final resp =
            await httpClient.get(uri).timeout(const Duration(seconds: 10));
        if (resp.statusCode == 200) {
          final obj = jsonDecode(utf8.decode(resp.bodyBytes));
          if (obj is Map<String, dynamic>) {
            final rawItems = obj['items'];
            if (rawItems is List) {
              final out = <OnlinePaperEntry>[];
              for (final raw in rawItems) {
                if (raw is! Map) continue;
                try {
                  final m = Map<String, dynamic>.from(raw);
                  final rawUrl = (m['url'] ?? '').toString().trim();
                  if (rawUrl.isEmpty) continue;
                  final absUrl = rawUrl.startsWith('http')
                      ? rawUrl
                      : (rawUrl.startsWith('/')
                          ? '$base$rawUrl'
                          : '$base/$rawUrl');
                  final rawLabel = (m['sourceLabel'] ?? '在线题库').toString().trim();
                  final srcLabel = rawLabel.toLowerCase() == 'gradient_fallback'
                      ? 'AI 模拟卷'
                      : (rawLabel.isNotEmpty ? rawLabel : '在线题库');
                  out.add(
                    OnlinePaperEntry(
                      id: (m['id'] ?? '').toString(),
                      title: (m['title'] ?? '').toString(),
                      url: absUrl,
                      topic: m['topic']?.toString(),
                      category: 'online_bank',
                      sourceType: 'online_bank',
                      sourceLabel: srcLabel,
                      posterUrl: m['posterUrl']?.toString(),
                      hasPartAVideo:
                          (m['videoUrl']?.toString().isNotEmpty ?? false) ||
                              (_parseOptionalBool(m['hasPartAVideo']) ??
                                  (kind == 'full' || kind == 'part_a')),
                      isRealExam: false,
                      createdAt: m['createdAt']?.toString(),
                    ),
                  );
                } catch (_) {}
              }
              if (out.isNotEmpty) {
                return out.take(safeLimit).toList();
              }
            }
          }
        } else if (resp.statusCode == 408 ||
            resp.statusCode == 429 ||
            resp.statusCode >= 500) {
          shouldRetry = true;
        }
      } catch (_) {
        shouldRetry = true;
      } finally {
        if (ownsClient) httpClient.close();
      }
      if (!shouldRetry) break;
      if (attempt + 1 < attempts && retryDelay > Duration.zero) {
        await Future<void>.delayed(retryDelay);
      }
    }
    return const [];
  }

  /// Fetches the server-scheduled online scraped papers feed (max 20 cards, hourly rotation).
  Future<List<OnlinePaperEntry>> fetchOnlineScrapedFeed(
    String apiBaseUrl,
  ) =>
      fetchOnlineScrapedFeedWithRetry(apiBaseUrl);

  /// Internal retry-capable implementation of [fetchOnlineScrapedFeed] exposed for unit testing.
  @visibleForTesting
  Future<List<OnlinePaperEntry>> fetchOnlineScrapedFeedWithRetry(
    String apiBaseUrl, {
    http.Client? client,
    int? maxAttempts,
    Duration retryDelay = const Duration(milliseconds: 350),
  }) async {
    final base = apiBaseUrl.trim().replaceAll(RegExp(r'/+$'), '');
    if (base.isEmpty) return const [];
    final attempts = (maxAttempts ?? (client == null ? 2 : 1)).clamp(1, 3);
    final uri = Uri.parse('$base/api/papers/online-feed');
    for (var attempt = 0; attempt < attempts; attempt++) {
      final ownsClient = client == null && attempt > 0;
      final httpClient =
          ownsClient ? http.Client() : (client ?? _sharedClient);
      var shouldRetry = false;
      try {
        final resp =
            await httpClient.get(uri).timeout(const Duration(seconds: 10));
        if (resp.statusCode == 200) {
          final obj = jsonDecode(utf8.decode(resp.bodyBytes));
          if (obj is Map<String, dynamic>) {
            final rawItems = obj['items'];
            if (rawItems is List) {
              final out = <OnlinePaperEntry>[];
              for (final raw in rawItems) {
                if (raw is! Map) continue;
                try {
                  final m = Map<String, dynamic>.from(raw);
                  final rawUrl = (m['url'] ?? '').toString().trim();
                  if (rawUrl.isEmpty) continue;
                  final absUrl = rawUrl.startsWith('http')
                      ? rawUrl
                      : (rawUrl.startsWith('/')
                          ? '$base$rawUrl'
                          : '$base/$rawUrl');
                  out.add(
                    OnlinePaperEntry(
                      id: (m['id'] ?? '').toString(),
                      title: (m['title'] ?? '').toString(),
                      url: absUrl,
                      topic: m['topic']?.toString(),
                      category: 'online_feed',
                      sourceType: 'online_feed',
                      sourceLabel:
                          (m['sourceLabel'] ?? m['sourceProvider'] ?? '在线精选')
                              .toString(),
                      posterUrl: m['posterUrl']?.toString(),
                      hasPartAVideo:
                          _parseOptionalBool(m['hasPartAVideo']) ?? true,
                      isRealExam: false,
                      createdAt: m['createdAt']?.toString(),
                    ),
                  );
                } catch (_) {}
              }
              if (out.isNotEmpty) {
                return out.take(20).toList();
              }
            }
          }
        } else if (resp.statusCode == 408 ||
            resp.statusCode == 429 ||
            resp.statusCode >= 500) {
          shouldRetry = true;
        }
      } catch (_) {
        shouldRetry = true;
      } finally {
        if (ownsClient) httpClient.close();
      }
      if (!shouldRetry) break;
      if (attempt + 1 < attempts && retryDelay > Duration.zero) {
        await Future<void>.delayed(retryDelay);
      }
    }
    return const [];
  }

  /// Appends `?proxy=1` for backend exercise/bank download routes so Web
  /// clients (and retry fallbacks) stream ZIP bytes directly from `api.opencelst.cv`
  /// with full CORS headers even if an R2 redirect lacks CORS headers.
  static Uri withProxyQuery(Uri uri) {
    final p = uri.path;
    final isProxyable = p.contains('/api/exercises/') ||
        p.contains('/api/papers/online-bank/download/');
    if (!isProxyable) return uri;
    final qp = Map<String, String>.from(uri.queryParameters);
    qp['proxy'] = '1';
    return uri.replace(queryParameters: qp);
  }

  Future<CelstPaper> downloadOnlinePaper(OnlinePaperEntry entry) =>
      downloadOnlinePaperWithOptions(entry);

  @visibleForTesting
  Future<CelstPaper> downloadOnlinePaperWithOptions(
    OnlinePaperEntry entry, {
    http.Client? client,
    bool? isWebOverride,
  }) async {
    final CelstPaper paper;
    final effectiveIsWeb = isWebOverride ?? kIsWeb;
    final isJsonPaper = entry.url.toLowerCase().endsWith('.json') ||
        (entry.assetPath?.trim().isNotEmpty ?? false);
    if (isJsonPaper) {
      CelstPaper? loaded;
      final assetKey = entry.assetPath?.trim() ?? '';
      if (assetKey.isNotEmpty) {
        try {
          final data = await rootBundle.load(assetKey);
          final raw = utf8.decode(
            data.buffer.asUint8List(data.offsetInBytes, data.lengthInBytes),
          );
          loaded = CelstPaper.fromJson(jsonDecode(raw) as Map<String, dynamic>);
        } catch (_) {}
      }
      if (loaded != null) {
        paper = loaded;
      } else {
        final httpClient = client ?? _sharedClient;
        final resp = await httpClient
            .get(resolvePaperUri(entry.url))
            .timeout(const Duration(seconds: 20));
        if (resp.statusCode != 200) {
          throw StateError('加载试卷失败 (${resp.statusCode})');
        }
        paper = CelstPaper.fromJson(
          jsonDecode(utf8.decode(resp.bodyBytes)) as Map<String, dynamic>,
        );
      }
    } else {
      final baseUri = resolvePaperUri(entry.url);
      final proxyUri = withProxyQuery(baseUri);
      final hasProxyFallback = proxyUri != baseUri;
      final httpClient = client ?? _sharedClient;
      http.Response? resp;
      Object? lastError;

      // On Web, R2 direct redirects do not carry CORS headers, so use ?proxy=1
      // as primary (zero browser CORS errors) and fall back to baseUri only if needed.
      final primaryUri =
          (effectiveIsWeb && hasProxyFallback) ? proxyUri : baseUri;
      final secondaryUri =
          (effectiveIsWeb && hasProxyFallback) ? baseUri : proxyUri;
      final hasSecondary = hasProxyFallback && secondaryUri != primaryUri;

      try {
        final r = await httpClient
            .get(primaryUri)
            .timeout(const Duration(seconds: 60));
        if (r.statusCode == 200 && isZipBytes(r.bodyBytes)) {
          resp = r;
        } else {
          lastError = StateError('下载试卷失败 (${r.statusCode})');
          if (!effectiveIsWeb &&
              r.statusCode != 403 &&
              r.statusCode != 408 &&
              r.statusCode != 429 &&
              r.statusCode < 500) {
            throw lastError;
          }
        }
      } catch (e) {
        lastError = e;
        if (!effectiveIsWeb && !hasSecondary) {
          final freshClient = client ?? http.Client();
          try {
            final r = await freshClient
                .get(primaryUri)
                .timeout(const Duration(seconds: 60));
            if (r.statusCode == 200 && isZipBytes(r.bodyBytes)) {
              resp = r;
            } else {
              lastError = StateError('下载试卷失败 (${r.statusCode})');
            }
          } finally {
            if (client == null) freshClient.close();
          }
        }
      }

      if (resp == null && hasSecondary) {
        final fallbackClient =
            client ?? (effectiveIsWeb ? httpClient : http.Client());
        try {
          final r = await fallbackClient
              .get(secondaryUri)
              .timeout(const Duration(seconds: 60));
          if (r.statusCode == 200 && isZipBytes(r.bodyBytes)) {
            resp = r;
          } else {
            lastError = StateError('下载试卷失败 (${r.statusCode})');
          }
        } finally {
          if (client == null && !effectiveIsWeb) fallbackClient.close();
        }
      }

      if (resp == null) {
        throw lastError ?? StateError('下载试卷失败');
      }
      paper = importDownloadedPaperBytes(
        resp.bodyBytes,
        url: entry.url,
        headers: resp.headers,
      );
    }
    CelstPaper finalPaper = paper;
    final trimmedSourceLabel = entry.sourceLabel?.trim();
    final isOnlineFeed = entry.category == 'online_feed';
    final isOnlineBank = entry.category == 'online_bank';
    if (isOnlineFeed ||
        isOnlineBank ||
        (trimmedSourceLabel != null && trimmedSourceLabel.isNotEmpty)) {
      finalPaper = finalPaper.copyWith(
        sourceType: isOnlineBank
            ? 'online_bank'
            : (isOnlineFeed ? 'online_feed' : finalPaper.sourceType),
        sourceLabel:
            (trimmedSourceLabel != null && trimmedSourceLabel.isNotEmpty)
                ? trimmedSourceLabel
                : finalPaper.sourceLabel,
      );
    }
    await GlyphGuard.ensurePaper(finalPaper);
    return finalPaper;
  }
}
