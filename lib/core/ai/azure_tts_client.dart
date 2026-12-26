import 'dart:convert';
import 'dart:typed_data';

import 'package:http/http.dart' as http;

import '../models/celst_paper.dart';

/// Embedded Microsoft Azure Speech REST TTS client.
/// Runs cleanly across Web, Android APK, and Windows EXE with zero native SDK deps.
class AzureTtsClient {
  static const String envKey = String.fromEnvironment('AZURE_SPEECH_KEY');
  static const String envRegion = String.fromEnvironment(
    'AZURE_SPEECH_REGION',
    defaultValue: 'eastasia',
  );

  static const String voiceFemale = 'en-GB-SoniaNeural';
  static const String voiceMale = 'en-GB-RyanNeural';
  static const String outputFormat = 'audio-24khz-48kbitrate-mono-mp3';

  final String subscriptionKey;
  final String region;

  AzureTtsClient({
    required this.subscriptionKey,
    this.region = 'eastasia',
  });

  String get effectiveRegion =>
      region.trim().isEmpty ? 'eastasia' : region.trim();

  static String escapeXml(String s) {
    return s
        .replaceAll('&', '&amp;')
        .replaceAll('<', '&lt;')
        .replaceAll('>', '&gt;')
        .replaceAll('"', '&quot;')
        .replaceAll("'", '&apos;');
  }

  static String buildSingleVoiceSsml(
    String text, {
    String voice = voiceFemale,
    String rate = '-8%',
  }) {
    final safeText = escapeXml(text.trim());
    return '<speak version="1.0" xmlns="http://www.w3.org/2001/10/synthesis" xml:lang="en-GB">'
        '<voice name="$voice">'
        '<prosody rate="$rate">$safeText</prosody>'
        '</voice>'
        '</speak>';
  }

  static String buildDialogueSsml(
    List<Map<String, String>> lines, {
    String rate = '-8%',
  }) {
    final valid = lines
        .map((l) => (
              speaker: (l['speaker'] ?? 'F').trim().toUpperCase(),
              text: (l['text'] ?? '').trim(),
            ))
        .where((l) => l.text.isNotEmpty)
        .toList();
    final buf = StringBuffer()
      ..write('<speak version="1.0" xmlns="http://www.w3.org/2001/10/synthesis" xml:lang="en-GB">');
    for (var i = 0; i < valid.length; i++) {
      final line = valid[i];
      final voice = line.speaker == 'M' ? voiceMale : voiceFemale;
      buf
        ..write('<voice name="$voice">')
        ..write('<prosody rate="$rate">${escapeXml(line.text)}</prosody>');
      if (i < valid.length - 1) {
        buf.write('<break time="350ms"/>');
      }
      buf.write('</voice>');
    }
    buf.write('</speak>');
    return buf.toString();
  }

  Future<Uint8List> synthesizeSsml(String ssml) async {
    final uri = Uri.parse(
      'https://$effectiveRegion.tts.speech.microsoft.com/cognitiveservices/v1',
    );
    final resp = await http
        .post(
          uri,
          headers: {
            'Ocp-Apim-Subscription-Key': subscriptionKey.trim(),
            'Content-Type': 'application/ssml+xml',
            'X-Microsoft-OutputFormat': outputFormat,
            'User-Agent': 'OpenCELST',
          },
          body: utf8.encode(ssml),
        )
        .timeout(const Duration(seconds: 45));

    if (resp.statusCode != 200) {
      throw StateError('Azure TTS HTTP ${resp.statusCode}');
    }
    return resp.bodyBytes;
  }

  /// Synthesizes all 11 standard CELST audio tracks in memory for a paper.
  Future<Map<String, Uint8List>> synthesizePaperAudio(
    CelstPaper paper, {
    List<Map<String, String>>? dialogueLines,
    void Function(String)? onStatus,
  }) async {
    final out = <String, Uint8List>{};

    Future<void> addSingle(
      String key,
      String text, {
      String voice = voiceFemale,
      String label = '',
    }) async {
      final cleaned = text.trim();
      if (cleaned.isEmpty) return;
      if (label.isNotEmpty) onStatus?.call(label);
      final bytes = await synthesizeSsml(
        buildSingleVoiceSsml(cleaned, voice: voice),
      );
      out[key] = bytes;
    }

    await addSingle(
      'audio/partA.mp3',
      paper.partA.text,
      voice: voiceFemale,
      label: '正在合成 Part A 配音...',
    );

    if (dialogueLines != null && dialogueLines.isNotEmpty) {
      onStatus?.call('正在合成 Part B 对话配音...');
      out['audio/partB_dialogue.mp3'] = await synthesizeSsml(
        buildDialogueSsml(dialogueLines),
      );
    } else if ((paper.partB.dialogueTranscript ?? '').trim().isNotEmpty) {
      await addSingle(
        'audio/partB_dialogue.mp3',
        paper.partB.dialogueTranscript!,
        voice: voiceMale,
        label: '正在合成 Part B 对话配音...',
      );
    }

    for (var i = 0; i < paper.partB.threeQuestions.length; i++) {
      final q = paper.partB.threeQuestions[i];
      await addSingle(
        'audio/partB_reply${i + 1}.mp3',
        q.computerReplyTranscript,
        voice: voiceMale,
        label: '正在合成三问电脑回答 (${i + 1}/${paper.partB.threeQuestions.length})...',
      );
    }

    for (var i = 0; i < paper.partB.fiveAnswers.length; i++) {
      final q = paper.partB.fiveAnswers[i];
      await addSingle(
        'audio/partB_q${i + 1}.mp3',
        q.questionEn,
        voice: voiceMale,
        label: '正在合成五答提问 (${i + 1}/${paper.partB.fiveAnswers.length})...',
      );
    }

    await addSingle(
      'audio/partC_story.mp3',
      paper.partC.storyTranscript ?? '',
      voice: voiceFemale,
      label: '正在合成 Part C 故事配音...',
    );

    return out;
  }
}
