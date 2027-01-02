import 'dart:convert';
import 'dart:typed_data';

import 'package:http/http.dart' as http;

import '../models/celst_paper.dart';
import 'edge_tts_client_common.dart';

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
    bool naturalPauses = false,
  }) {
    final cleaned = text.trim();
    final String body;
    if (naturalPauses) {
      final sentences = cleaned
          .replaceAllMapped(
            RegExp(r'([.!?]["\x27”’)\]]*)\s+'),
            (m) => '${m.group(1)}\n',
          )
          .split('\n')
          .map((s) => s.trim())
          .where((s) => s.isNotEmpty)
          .toList();
      if (sentences.length > 1) {
        final buf = StringBuffer('<break time="240ms"/>');
        for (var i = 0; i < sentences.length; i++) {
          final safe = escapeXml(sentences[i])
              .replaceAll('; ', '; <break time="280ms"/>')
              .replaceAll(': ', ': <break time="280ms"/>');
          buf.write(safe);
          if (i < sentences.length - 1) {
            final isQ = RegExp(r'[!?]["\x27”’)\]]*$').hasMatch(sentences[i]);
            buf.write(isQ ? '<break time="1050ms"/>' : '<break time="900ms"/>');
          }
        }
        buf.write('<break time="360ms"/>');
        body = buf.toString();
      } else {
        body = escapeXml(cleaned);
      }
    } else {
      body = escapeXml(cleaned);
    }
    return '<speak version="1.0" xmlns="http://www.w3.org/2001/10/synthesis" xml:lang="en-GB">'
        '<voice name="$voice">'
        '<prosody rate="$rate">$body</prosody>'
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

  /// Synthesizes audio tracks in memory for a paper (scoped to `paper.section`).
  Future<Map<String, Uint8List>> synthesizePaperAudio(
    CelstPaper paper, {
    List<Map<String, String>>? dialogueLines,
    void Function(String)? onStatus,
  }) async {
    final out = <String, Uint8List>{};
    final includeA = paper.section == 'full' || paper.section == 'part_a';
    final includeB = paper.section == 'full' || paper.section == 'part_b';
    final includeC = paper.section == 'full' || paper.section == 'part_c';

    Future<void> addSingle(
      String key,
      String text, {
      String voice = voiceFemale,
      String label = '',
      bool padTail = false,
      bool naturalPauses = false,
    }) async {
      final cleaned = text.trim();
      if (cleaned.isEmpty) return;
      if (label.isNotEmpty) onStatus?.call(label);
      final bytes = await synthesizeSsml(
        buildSingleVoiceSsml(cleaned, voice: voice, naturalPauses: naturalPauses),
      );
      if (padTail && bytes.isNotEmpty) {
        final padded = BytesBuilder(copy: false)
          ..add(bytes)
          ..add(buildEdgeSilence500msMp3());
        out[key] = padded.takeBytes();
      } else {
        out[key] = bytes;
      }
    }

    if (includeA) {
      await addSingle(
        paper.partA.modelAudio.trim().isNotEmpty
            ? paper.partA.modelAudio.trim()
            : 'media/partA/audio.mp3',
        paper.partA.text,
        voice: voiceFemale,
        label: '正在合成 Part A 配音...',
        naturalPauses: true,
      );
    }

    if (includeB) {
      final dialogueKey = paper.partB.dialogueAudio.trim().isNotEmpty
          ? paper.partB.dialogueAudio.trim()
          : 'media/partB/dialogue.mp3';
      if (dialogueLines != null && dialogueLines.isNotEmpty) {
        onStatus?.call('正在合成 Part B 对话配音...');
        out[dialogueKey] = await synthesizeSsml(
          buildDialogueSsml(dialogueLines),
        );
      } else if ((paper.partB.dialogueTranscript ?? '').trim().isNotEmpty) {
        await addSingle(
          dialogueKey,
          paper.partB.dialogueTranscript!,
          voice: voiceMale,
          label: '正在合成 Part B 对话配音...',
        );
      }

      for (var i = 0; i < paper.partB.threeQuestions.length; i++) {
        final q = paper.partB.threeQuestions[i];
        final key = q.computerReplyAudio.trim().isNotEmpty
            ? q.computerReplyAudio.trim()
            : 'media/partB/reply${i + 1}.mp3';
        await addSingle(
          key,
          q.computerReplyTranscript,
          voice: voiceMale,
          label: '正在合成三问电脑回答 (${i + 1}/${paper.partB.threeQuestions.length})...',
          padTail: true,
        );
      }

      for (var i = 0; i < paper.partB.fiveAnswers.length; i++) {
        final q = paper.partB.fiveAnswers[i];
        final key = q.questionAudio.trim().isNotEmpty
            ? q.questionAudio.trim()
            : 'media/partB/question${i + 1}.mp3';
        await addSingle(
          key,
          q.questionEn,
          voice: voiceMale,
          label: '正在合成五答提问 (${i + 1}/${paper.partB.fiveAnswers.length})...',
          padTail: true,
        );
      }
    }

    if (includeC) {
      await addSingle(
        paper.partC.storyAudio.trim().isNotEmpty
            ? paper.partC.storyAudio.trim()
            : 'media/partC/story.mp3',
        paper.partC.storyTranscript ?? '',
        voice: voiceFemale,
        label: '正在合成 Part C 故事配音...',
      );
    }

    return out;
  }
}
