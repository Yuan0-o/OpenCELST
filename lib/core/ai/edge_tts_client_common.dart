import 'dart:convert';
import 'dart:typed_data';

import 'package:crypto/crypto.dart';

import '../models/celst_paper.dart';

const String kEdgeTtsTrustedClientToken = '6A5AA1D4EAFF4E9FB37E23D68491D6F4';
const String kEdgeTtsGecVersion = String.fromEnvironment(
  'EDGE_TTS_GEC_VERSION',
  defaultValue: '1-130.0.2849.68',
);
const int kEdgeTtsWinEpochSeconds = 11644473600;

const String kEdgeTtsVoicePartAMale = 'en-US-AndrewNeural';
const String kEdgeTtsVoicePartAFemale = 'en-US-AriaNeural';
const String kEdgeTtsVoiceFemale = 'en-GB-SoniaNeural';
const String kEdgeTtsVoiceMale = 'en-GB-RyanNeural';
const String kEdgeTtsPartARate = '-6%';
const String kEdgeTtsExamRate = '-10%';

class EdgeTtsSynthesisResult {
  final Uint8List audioBytes;
  final List<SubtitleCue> boundaries;

  const EdgeTtsSynthesisResult({
    required this.audioBytes,
    this.boundaries = const [],
  });
}

class EdgeTtsPaperResult {
  final Map<String, Uint8List> audioAssets;
  final List<SubtitleCue> partASubtitles;

  const EdgeTtsPaperResult({
    required this.audioAssets,
    this.partASubtitles = const [],
  });
}

/// Generates the uppercase SHA-256 `Sec-MS-GEC` handshake token for Edge Read Aloud WS.
String generateEdgeSecMsGec({
  DateTime? nowUtc,
  Duration clockOffset = Duration.zero,
}) {
  final effectiveUtc = (nowUtc ?? DateTime.now().toUtc()).add(clockOffset);
  final unixSeconds = effectiveUtc.millisecondsSinceEpoch / 1000.0;
  var ticks = unixSeconds + kEdgeTtsWinEpochSeconds;
  ticks -= ticks % 300;
  ticks *= 1e7;
  final strToHash = '${ticks.toStringAsFixed(0)}$kEdgeTtsTrustedClientToken';
  return sha256.convert(utf8.encode(strToHash)).toString().toUpperCase();
}

/// Builds a valid ~504ms silent MPEG-2 Layer III (24kHz mono 48kbps) frame sequence (3,024 bytes).
Uint8List buildEdgeSilence500msMp3() {
  const frameLen = 144;
  const frameCount = 21;
  final out = Uint8List(frameLen * frameCount);
  for (var i = 0; i < frameCount; i++) {
    final base = i * frameLen;
    out[base] = 0xFF;
    out[base + 1] = 0xF3;
    out[base + 2] = 0x64;
    out[base + 3] = 0xC0;
  }
  return out;
}

/// Estimates MP3 duration in ms assuming Edge TTS's default 48kbps mono stream.
int estimateEdgeMp3DurationMs(Uint8List mp3Bytes, {int bitrateKbps = 48}) {
  if (mp3Bytes.isEmpty) return 0;
  final kbps = bitrateKbps < 8 ? 8 : bitrateKbps;
  final ms = (mp3Bytes.length * 8.0 / kbps).round();
  return ms < 200 ? 200 : ms;
}

/// Splits English text into sentence strings for subtitle alignment.
List<String> splitEdgeTtsSentences(String text) {
  final raw = text.replaceAll(RegExp(r'\s+'), ' ').trim();
  if (raw.isEmpty) return const [];
  final parts = raw
      .split(RegExp(r'(?<=[.!?])\s+'))
      .map((s) => s.trim())
      .where((s) => s.isNotEmpty)
      .toList(growable: false);
  return parts.isEmpty ? [raw] : parts;
}

int _countWords(String text) =>
    RegExp(r"[A-Za-z]+(?:['-][A-Za-z]+)*").allMatches(text).length;

/// Builds sentence-level millisecond-aligned [SubtitleCue]s from captured word boundaries,
/// falling back to proportional word-count estimation when boundaries are absent.
List<SubtitleCue> buildEdgeSentenceSubtitles({
  required String text,
  required List<SubtitleCue> boundaries,
  required int totalDurationMs,
}) {
  final sentences = splitEdgeTtsSentences(text);
  if (sentences.isEmpty) return const [];

  final minTotal = sentences.length * 500;
  final totalMs = totalDurationMs > minTotal ? totalDurationMs : minTotal;

  final usableBounds = boundaries
      .where((b) => b.text.trim().isNotEmpty && b.endMs >= b.startMs)
      .toList(growable: false);

  if (usableBounds.isNotEmpty) {
    final cues = <SubtitleCue>[];
    var bIdx = 0;
    for (var sIdx = 0; sIdx < sentences.length; sIdx++) {
      final sent = sentences[sIdx];
      final swc = _countWords(sent) < 1 ? 1 : _countWords(sent);
      if (bIdx >= usableBounds.length) {
        final prevEnd = cues.isNotEmpty ? cues.last.endMs : 0;
        cues.add(
          SubtitleCue(
            startMs: prevEnd,
            endMs: totalMs > prevEnd + 500 ? totalMs : prevEnd + 500,
            text: sent,
          ),
        );
        continue;
      }
      final startB = usableBounds[bIdx];
      var endI = bIdx + swc - 1;
      if (sIdx == sentences.length - 1 || endI >= usableBounds.length) {
        endI = usableBounds.length - 1;
      }
      final endB = usableBounds[endI];
      final st = startB.startMs < 0 ? 0 : startB.startMs;
      final en = endB.endMs > st + 250 ? endB.endMs : st + 250;
      cues.add(SubtitleCue(startMs: st, endMs: en, text: sent));
      bIdx = endI + 1;
    }
    return cues;
  }

  // Fallback: proportional word-count estimation
  final counts = [
    for (final s in sentences) _countWords(s) < 1 ? 1 : _countWords(s),
  ];
  final totalWords = counts.fold<int>(0, (sum, n) => sum + n);
  var gapMs = (totalMs * 0.015).round();
  if (gapMs < 150) gapMs = 150;
  if (gapMs > 500) gapMs = 500;
  final rawUsable = totalMs - gapMs * (sentences.length > 1 ? sentences.length - 1 : 0);
  final usableMs = rawUsable > sentences.length * 400 ? rawUsable : sentences.length * 400;

  final cues = <SubtitleCue>[];
  var cursor = 0;
  for (var i = 0; i < sentences.length; i++) {
    int endMs;
    if (i == sentences.length - 1) {
      endMs = totalMs > cursor + 400 ? totalMs : cursor + 400;
    } else {
      var dur = (usableMs * counts[i] / totalWords).round();
      if (dur < 400) dur = 400;
      endMs = cursor + dur < totalMs ? cursor + dur : totalMs;
    }
    cues.add(SubtitleCue(startMs: cursor, endMs: endMs, text: sentences[i]));
    cursor = endMs + gapMs < totalMs ? endMs + gapMs : totalMs;
  }
  return cues;
}

/// Escapes text for SSML payloads.
String escapeEdgeSsmlXml(String s) => s
    .replaceAll('&', '&amp;')
    .replaceAll('<', '&lt;')
    .replaceAll('>', '&gt;')
    .replaceAll('"', '&quot;')
    .replaceAll("'", '&apos;');

/// Parses an Edge TTS binary frame (`2-byte BE headerLen + headers + MP3 payload`).
Uint8List? extractEdgeAudioPayload(List<int> rawFrame) {
  if (rawFrame.length < 3) return null;
  final headerLen = ((rawFrame[0] & 0xFF) << 8) | (rawFrame[1] & 0xFF);
  final bodyOffset = 2 + headerLen;
  if (bodyOffset >= rawFrame.length) return null;
  final headerStr = utf8.decode(rawFrame.sublist(2, bodyOffset), allowMalformed: true);
  if (!headerStr.contains('Path:audio')) return null;
  return Uint8List.fromList(rawFrame.sublist(bodyOffset));
}

/// Parses `WordBoundary` / `SentenceBoundary` cues from an Edge TTS `audio.metadata` text frame.
List<SubtitleCue> parseEdgeMetadataFrame(String rawTextFrame) {
  if (!rawTextFrame.contains('Path:audio.metadata')) return const [];
  final sep = rawTextFrame.indexOf('\r\n\r\n');
  if (sep < 0) return const [];
  final body = rawTextFrame.substring(sep + 4).trim();
  if (body.isEmpty) return const [];
  try {
    final decoded = jsonDecode(body);
    if (decoded is! Map) return const [];
    final meta = decoded['Metadata'];
    if (meta is! List) return const [];
    final cues = <SubtitleCue>[];
    for (final item in meta) {
      if (item is! Map) continue;
      final type = item['Type']?.toString() ?? '';
      if (type != 'WordBoundary' && type != 'SentenceBoundary') continue;
      final data = item['Data'];
      if (data is! Map) continue;
      final offsetTicks = (data['Offset'] as num?)?.toInt() ?? 0;
      final durTicks = (data['Duration'] as num?)?.toInt() ?? 0;
      final textObj = data['text'];
      final wordText = textObj is Map ? (textObj['Text']?.toString() ?? '') : '';
      if (wordText.trim().isEmpty) continue;
      final startMs = offsetTicks ~/ 10000;
      final endMs = startMs + (durTicks ~/ 10000);
      cues.add(
        SubtitleCue(
          startMs: startMs < 0 ? 0 : startMs,
          endMs: endMs < startMs ? startMs : endMs,
          text: wordText.trim(),
        ),
      );
    }
    return cues;
  } catch (_) {
    return const [];
  }
}
