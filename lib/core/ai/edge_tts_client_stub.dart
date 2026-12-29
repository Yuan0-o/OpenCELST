import 'dart:typed_data';

import '../models/celst_paper.dart';
import 'edge_tts_client_common.dart';

export 'edge_tts_client_common.dart';

/// Web stub: browsers cannot open raw Edge Read Aloud WebSockets with custom
/// `Origin` / `Cookie` headers, so Web falls back to lightweight VPS TTS.
class EdgeTtsClient {
  static const String trustedClientToken = kEdgeTtsTrustedClientToken;
  static const String voicePartAMale = kEdgeTtsVoicePartAMale;
  static const String voiceFemale = kEdgeTtsVoiceFemale;
  static const String voiceMale = kEdgeTtsVoiceMale;
  static const String partARate = kEdgeTtsPartARate;
  static const String examRate = kEdgeTtsExamRate;

  bool get isSupported => false;

  static String generateSecMsGec({
    DateTime? nowUtc,
    Duration clockOffset = Duration.zero,
  }) =>
      generateEdgeSecMsGec(nowUtc: nowUtc, clockOffset: clockOffset);

  static Uint8List buildSilence500msMp3() => buildEdgeSilence500msMp3();

  static List<SubtitleCue> buildSentenceSubtitles(
    String text,
    List<SubtitleCue> boundaries,
    int totalDurationMs,
  ) =>
      buildEdgeSentenceSubtitles(
        text: text,
        boundaries: boundaries,
        totalDurationMs: totalDurationMs,
      );

  Future<EdgeTtsSynthesisResult> synthesize(
    String text, {
    String voice = voicePartAMale,
    String rate = partARate,
    Duration timeout = const Duration(seconds: 30),
  }) async {
    throw UnsupportedError('Web 平台不支持直连 Edge TTS');
  }

  Future<EdgeTtsPaperResult> synthesizePaperAudio(
    CelstPaper paper, {
    List<Map<String, String>>? dialogueLines,
    void Function(double fraction, String message)? onProgress,
    bool Function()? isCancelled,
  }) async {
    throw UnsupportedError('Web 平台不支持本地 Edge TTS 合成');
  }
}
