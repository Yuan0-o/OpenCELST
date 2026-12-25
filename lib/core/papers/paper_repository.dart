import 'dart:convert';
import 'dart:typed_data';

import 'package:archive/archive.dart';
import 'package:http/http.dart' as http;

import '../models/celst_paper.dart';

/// Unified paper source adapter: built-in demo, online papers/index.json, and .celst.zip import.
class PaperRepository {
  /// Decodes a standard `.celst.zip` archive completely in memory (Web/Windows/Android safe).
  static CelstPaper importFromZipBytes(Uint8List zipBytes) {
    final archive = ZipDecoder().decodeBytes(zipBytes);
    Map<String, dynamic>? manifest;
    final audioAssets = <String, Uint8List>{};

    for (final file in archive) {
      if (!file.isFile) continue;
      final normalizedName = file.name.replaceAll('\\', '/');
      if (normalizedName.contains('__MACOSX/')) continue;
      final raw = file.content as List<int>;
      final data = raw is Uint8List ? raw : Uint8List.fromList(raw);

      if (normalizedName == 'manifest.json' ||
          normalizedName.endsWith('/manifest.json')) {
        final jsonStr = utf8.decode(data);
        manifest = jsonDecode(jsonStr) as Map<String, dynamic>;
      } else {
        // Store both original path and audio/... relative suffix for resilient lookup.
        audioAssets[normalizedName] = data;
        final audioIdx = normalizedName.indexOf('audio/');
        if (audioIdx != -1) {
          audioAssets[normalizedName.substring(audioIdx)] = data;
        }
      }
    }

    if (manifest == null) {
      throw const FormatException('题库包缺少 manifest.json');
    }
    return CelstPaper.fromJson(manifest, audioAssets: audioAssets);
  }

  /// Fetches optional online catalog at `papers/index.json` (silently returns empty if absent).
  Future<List<OnlinePaperEntry>> fetchOnlineCatalog() async {
    try {
      final resp = await http
          .get(Uri.parse('papers/index.json'))
          .timeout(const Duration(seconds: 5));
      if (resp.statusCode != 200) return const [];
      final decoded = jsonDecode(utf8.decode(resp.bodyBytes));
      final list = decoded is List<dynamic>
          ? decoded
          : (decoded as Map<String, dynamic>)['papers'] as List<dynamic>? ??
              const [];
      return list
          .map((e) => OnlinePaperEntry.fromJson(e as Map<String, dynamic>))
          .where((e) => e.url.isNotEmpty)
          .toList();
    } catch (_) {
      return const [];
    }
  }

  Future<CelstPaper> downloadOnlinePaper(OnlinePaperEntry entry) async {
    final resp = await http
        .get(Uri.parse(entry.url))
        .timeout(const Duration(seconds: 30));
    if (resp.statusCode != 200) {
      throw StateError('下载试卷失败 (${resp.statusCode})');
    }
    return importFromZipBytes(resp.bodyBytes);
  }
}
