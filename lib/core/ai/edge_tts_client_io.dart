import 'dart:async';
import 'dart:io';
import 'dart:math';
import 'dart:typed_data';

import '../models/celst_paper.dart';
import 'edge_tts_client_common.dart';

export 'edge_tts_client_common.dart';

/// Pure-Dart Microsoft Edge Read Aloud TTS client for native platforms.
/// Synthesizes MP3 audio & millisecond subtitle timings directly on the user's
/// device so the VPS spends zero CPU/RAM on TTS synthesis or ffmpeg.
class EdgeTtsClient {
  static const String trustedClientToken = kEdgeTtsTrustedClientToken;
  static const String voicePartAMale = kEdgeTtsVoicePartAMale;
  static const String voiceFemale = kEdgeTtsVoiceFemale;
  static const String voiceMale = kEdgeTtsVoiceMale;
  static const String partARate = kEdgeTtsPartARate;
  static const String examRate = kEdgeTtsExamRate;

  static const Map<String, List<String>> _voiceFallbacks = {
    kEdgeTtsVoicePartAMale: [
      kEdgeTtsVoicePartAMale,
      kEdgeTtsVoicePartAFemale,
      'en-US-GuyNeural',
    ],
    kEdgeTtsVoicePartAFemale: [
      kEdgeTtsVoicePartAFemale,
      kEdgeTtsVoicePartAMale,
      'en-US-JennyNeural',
    ],
    kEdgeTtsVoiceFemale: [
      kEdgeTtsVoiceFemale,
      'en-GB-LibbyNeural',
      kEdgeTtsVoicePartAFemale,
    ],
    kEdgeTtsVoiceMale: [
      kEdgeTtsVoiceMale,
      'en-GB-ThomasNeural',
      kEdgeTtsVoicePartAMale,
    ],
  };

  final Random _rng = Random.secure();
  Duration _clockOffset = Duration.zero;

  bool get isSupported => true;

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

  String _randomHex(int byteCount) {
    final buf = StringBuffer();
    for (var i = 0; i < byteCount; i++) {
      buf.write(_rng.nextInt(256).toRadixString(16).padLeft(2, '0'));
    }
    return buf.toString();
  }

  String _formatEdgeTimestamp(DateTime dt) {
    const weekdays = ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun'];
    const months = [
      'Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun',
      'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec',
    ];
    final u = dt.toUtc();
    String p2(int v) => v.toString().padLeft(2, '0');
    return '${weekdays[u.weekday - 1]} ${months[u.month - 1]} ${p2(u.day)} ${u.year} '
        '${p2(u.hour)}:${p2(u.minute)}:${p2(u.second)} GMT+0000 (Coordinated Universal Time)';
  }

  Future<EdgeTtsSynthesisResult> _synthesizeOnce({
    required String text,
    required String voice,
    required String rate,
    String pitch = '+0Hz',
    required Duration timeout,
  }) async {
    final connId = _randomHex(16);
    final reqId = _randomHex(16);
    final muid = _randomHex(16).toUpperCase();
    final gec = generateEdgeSecMsGec(clockOffset: _clockOffset);
    final uri = Uri(
      scheme: 'wss',
      host: 'speech.platform.bing.com',
      path: '/consumer/speech/synthesize/readaloud/edge/v1',
      queryParameters: {
        'TrustedClientToken': kEdgeTtsTrustedClientToken,
        'Sec-MS-GEC': gec,
        'Sec-MS-GEC-Version': kEdgeTtsGecVersion,
        'ConnectionId': connId,
      },
    );
    final headers = <String, dynamic>{
      'Pragma': 'no-cache',
      'Cache-Control': 'no-cache',
      'Origin': 'chrome-extension://jdiccldimpdaibmpdkjnbmckianbfold',
      'User-Agent':
          'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 '
              '(KHTML, like Gecko) Chrome/130.0.0.0 Safari/537.36 Edg/130.0.0.0',
      'Cookie': 'muid=$muid;',
    };

    WebSocket? ws;
    StreamSubscription<dynamic>? sub;
    try {
      ws = await WebSocket.connect(uri.toString(), headers: headers)
          .timeout(const Duration(seconds: 12));
      final socket = ws;
      final audioBuilder = BytesBuilder(copy: false);
      final boundaries = <SubtitleCue>[];
      final done = Completer<void>();

      sub = socket.listen(
        (dynamic event) {
          if (event is List<int>) {
            final payload = extractEdgeAudioPayload(event);
            if (payload != null && payload.isNotEmpty) {
              audioBuilder.add(payload);
            }
          } else if (event is String) {
            if (event.contains('Path:audio.metadata')) {
              boundaries.addAll(parseEdgeMetadataFrame(event));
            } else if (event.contains('Path:turn.end')) {
              if (!done.isCompleted) done.complete();
            }
          }
        },
        onError: (Object err) {
          if (!done.isCompleted) done.completeError(err);
        },
        onDone: () {
          if (!done.isCompleted) done.complete();
        },
        cancelOnError: true,
      );

      final ts = _formatEdgeTimestamp(DateTime.now().toUtc().add(_clockOffset));
      final configMsg = 'X-Timestamp:$ts\r\n'
          'Content-Type:application/json; charset=utf-8\r\n'
          'Path:speech.config\r\n\r\n'
          '{"context":{"synthesis":{"audio":{"metadataoptions":'
          '{"sentenceBoundaryEnabled":"false","wordBoundaryEnabled":"true"},'
          '"outputFormat":"audio-24khz-48kbitrate-mono-mp3"}}}}\r\n';
      socket.add(configMsg);

      final safeText = escapeEdgeSsmlXml(text.trim());
      final ssml = "<speak version='1.0' xmlns='http://www.w3.org/2001/10/synthesis' xml:lang='en-US'>"
          "<voice name='$voice'><prosody pitch='$pitch' rate='$rate' volume='+0%'>"
          '$safeText</prosody></voice></speak>';
      final ssmlMsg = 'X-RequestId:$reqId\r\n'
          'Content-Type:application/ssml+xml\r\n'
          'X-Timestamp:$ts\r\n'
          'Path:ssml\r\n\r\n$ssml';
      socket.add(ssmlMsg);

      await done.future.timeout(timeout);
      final bytes = audioBuilder.takeBytes();
      if (bytes.isEmpty) {
        throw StateError('Edge TTS returned empty audio');
      }
      return EdgeTtsSynthesisResult(audioBytes: bytes, boundaries: boundaries);
    } finally {
      await sub?.cancel();
      try {
        await ws?.close(1000);
      } catch (_) {}
    }
  }

  Future<EdgeTtsSynthesisResult> synthesize(
    String text, {
    String voice = voicePartAMale,
    String rate = partARate,
    String pitch = '+0Hz',
    Duration timeout = const Duration(seconds: 30),
  }) async {
    final cleaned = text.trim();
    if (cleaned.isEmpty) {
      return EdgeTtsSynthesisResult(audioBytes: Uint8List(0));
    }
    final candidates = _voiceFallbacks[voice] ?? [voice, voice];
    Object? lastErr;
    for (var i = 0; i < candidates.length; i++) {
      try {
        return await _synthesizeOnce(
          text: cleaned,
          voice: candidates[i],
          rate: rate,
          pitch: pitch,
          timeout: timeout,
        );
      } on WebSocketException catch (e) {
        lastErr = e;
        // On 403, try refreshing clock offset via Bing HEAD Date header once
        if (i == 0 && e.message.contains('403')) {
          await _tryCalibrateClockOffset();
        }
      } catch (e) {
        lastErr = e;
      }
      if (i < candidates.length - 1) {
        await Future<void>.delayed(Duration(milliseconds: 400 * (i + 1)));
      }
    }
    throw lastErr ?? StateError('Edge TTS 合成失败');
  }

  Future<void> _tryCalibrateClockOffset() async {
    HttpClient? client;
    try {
      client = HttpClient()..connectionTimeout = const Duration(seconds: 5);
      final req = await client.headUrl(Uri.parse('https://speech.platform.bing.com/'));
      final resp = await req.close().timeout(const Duration(seconds: 5));
      final dateHdr = resp.headers.value(HttpHeaders.dateHeader);
      if (dateHdr != null && dateHdr.isNotEmpty) {
        final serverTime = HttpDate.parse(dateHdr).toUtc();
        _clockOffset = serverTime.difference(DateTime.now().toUtc());
      }
    } catch (_) {
    } finally {
      try {
        client?.close(force: true);
      } catch (_) {}
    }
  }

  Future<EdgeTtsPaperResult> synthesizePaperAudio(
    CelstPaper paper, {
    List<Map<String, String>>? dialogueLines,
    void Function(double fraction, String message)? onProgress,
    bool Function()? isCancelled,
  }) async {
    void checkCancel() {
      if (isCancelled?.call() == true) {
        throw StateError('已取消本地配音合成');
      }
    }

    final includeA = paper.section == 'full' || paper.section == 'part_a';
    final includeB = paper.section == 'full' || paper.section == 'part_b';
    final includeC = paper.section == 'full' || paper.section == 'part_c';

    final cleanLines = <({String speaker, String text})>[
      for (final l in (dialogueLines ?? const <Map<String, String>>[]))
        if ((l['text'] ?? '').trim().isNotEmpty)
          (
            speaker: (l['speaker'] ?? 'F').trim().toUpperCase(),
            text: (l['text'] ?? '').trim(),
          ),
    ];

    var totalUnits = 0;
    if (includeA && paper.partA.text.trim().isNotEmpty) totalUnits++;
    if (includeB) {
      totalUnits += cleanLines.isNotEmpty
          ? cleanLines.length
          : ((paper.partB.dialogueTranscript ?? '').trim().isNotEmpty ? 1 : 0);
      totalUnits += paper.partB.threeQuestions
          .where((q) => q.computerReplyTranscript.trim().isNotEmpty)
          .length;
      totalUnits += paper.partB.fiveAnswers
          .where((q) => q.questionEn.trim().isNotEmpty)
          .length;
    }
    if (includeC && (paper.partC.storyTranscript ?? '').trim().isNotEmpty) {
      totalUnits++;
    }
    if (totalUnits < 1) totalUnits = 1;

    var done = 0;
    final out = <String, Uint8List>{};
    var partASubtitles = const <SubtitleCue>[];

    void tick(String label) {
      done++;
      onProgress?.call((done / totalUnits).clamp(0.0, 1.0), label);
    }

    if (includeA && paper.partA.text.trim().isNotEmpty) {
      checkCancel();
      final key = paper.partA.modelAudio.trim().isNotEmpty
          ? paper.partA.modelAudio.trim()
          : 'media/partA/audio.mp3';
      final sentences = paper.partA.text
          .trim()
          .replaceAllMapped(
            RegExp(r'([.!?]["\x27”’)\]]*)\s+'),
            (m) => '${m.group(1)}\n',
          )
          .split('\n')
          .map((s) => s.trim())
          .where((s) => s.isNotEmpty)
          .toList();
      final audioBuf = BytesBuilder(copy: false);
      final allBounds = <SubtitleCue>[];
      final silence500 = buildEdgeSilence500msMp3();
      var cursorMs = 0;
      if (sentences.length > 1) {
        audioBuf.add(silence500.sublist(0, (silence500.length ~/ 2) - ((silence500.length ~/ 2) % 144)));
        cursorMs += 240;
      }
      for (var i = 0; i < sentences.length; i++) {
        checkCancel();
        final sent = sentences[i];
        final pitch = sent.endsWith('?') || sent.endsWith('!')
            ? '+2Hz'
            : (sent.split(RegExp(r'\s+')).length >= 18 ? '-1Hz' : '+0Hz');
        final seg = await synthesize(
          sent,
          voice: voicePartAMale,
          rate: '-8%',
          pitch: pitch,
        );
        audioBuf.add(seg.audioBytes);
        for (final b in seg.boundaries) {
          allBounds.add(
            SubtitleCue(
              text: b.text,
              startMs: b.startMs + cursorMs,
              endMs: b.endMs + cursorMs,
            ),
          );
        }
        cursorMs += estimateEdgeMp3DurationMs(seg.audioBytes);
        if (i < sentences.length - 1) {
          audioBuf.add(silence500);
          audioBuf.add(silence500);
          cursorMs += 1008;
        }
      }
      if (sentences.length > 1) {
        audioBuf.add(silence500);
      }
      final combinedBytes = audioBuf.takeBytes();
      out[key] = combinedBytes;
      var maxBoundEnd = 0;
      for (final b in allBounds) {
        if (b.endMs > maxBoundEnd) maxBoundEnd = b.endMs;
      }
      final estMs = estimateEdgeMp3DurationMs(combinedBytes);
      partASubtitles = buildEdgeSentenceSubtitles(
        text: paper.partA.text,
        boundaries: allBounds,
        totalDurationMs: maxBoundEnd > estMs ? maxBoundEnd : estMs,
      );
      tick('已合成 Part A 朗读与字幕时间轴');
    }

    if (includeB) {
      final dialogueKey = paper.partB.dialogueAudio.trim().isNotEmpty
          ? paper.partB.dialogueAudio.trim()
          : 'media/partB/dialogue.mp3';
      if (cleanLines.isNotEmpty) {
        final silence = buildEdgeSilence500msMp3();
        final builder = BytesBuilder(copy: false);
        for (var i = 0; i < cleanLines.length; i++) {
          checkCancel();
          final ln = cleanLines[i];
          final v = ln.speaker == 'M' ? voiceMale : voiceFemale;
          final res = await synthesize(ln.text, voice: v, rate: examRate);
          if (i > 0) builder.add(silence);
          builder.add(res.audioBytes);
          tick('已合成 Part B 对话 (${i + 1}/${cleanLines.length})');
        }
        out[dialogueKey] = builder.takeBytes();
      } else if ((paper.partB.dialogueTranscript ?? '').trim().isNotEmpty) {
        checkCancel();
        final res = await synthesize(
          paper.partB.dialogueTranscript!,
          voice: voiceFemale,
          rate: examRate,
        );
        out[dialogueKey] = res.audioBytes;
        tick('已合成 Part B 对话');
      }

      for (var i = 0; i < paper.partB.threeQuestions.length; i++) {
        final q = paper.partB.threeQuestions[i];
        final txt = q.computerReplyTranscript.trim();
        if (txt.isEmpty) continue;
        checkCancel();
        final key = q.computerReplyAudio.trim().isNotEmpty
            ? q.computerReplyAudio.trim()
            : 'media/partB/reply${i + 1}.mp3';
        final res = await synthesize(txt, voice: voiceMale, rate: examRate);
        if (res.audioBytes.isNotEmpty) {
          final padded = BytesBuilder(copy: false)
            ..add(res.audioBytes)
            ..add(buildSilence500msMp3());
          out[key] = padded.takeBytes();
        } else {
          out[key] = res.audioBytes;
        }
        tick('已合成三问回答 (${i + 1}/${paper.partB.threeQuestions.length})');
      }

      for (var i = 0; i < paper.partB.fiveAnswers.length; i++) {
        final q = paper.partB.fiveAnswers[i];
        final txt = q.questionEn.trim();
        if (txt.isEmpty) continue;
        checkCancel();
        final key = q.questionAudio.trim().isNotEmpty
            ? q.questionAudio.trim()
            : 'media/partB/question${i + 1}.mp3';
        final res = await synthesize(txt, voice: voiceMale, rate: examRate);
        if (res.audioBytes.isNotEmpty) {
          final padded = BytesBuilder(copy: false)
            ..add(res.audioBytes)
            ..add(buildSilence500msMp3());
          out[key] = padded.takeBytes();
        } else {
          out[key] = res.audioBytes;
        }
        tick('已合成五答提问 (${i + 1}/${paper.partB.fiveAnswers.length})');
      }
    }

    if (includeC && (paper.partC.storyTranscript ?? '').trim().isNotEmpty) {
      checkCancel();
      final key = paper.partC.storyAudio.trim().isNotEmpty
          ? paper.partC.storyAudio.trim()
          : 'media/partC/story.mp3';
      final res = await synthesize(
        paper.partC.storyTranscript!,
        voice: voiceFemale,
        rate: examRate,
      );
      out[key] = res.audioBytes;
      tick('已合成 Part C 故事音频');
    }

    return EdgeTtsPaperResult(
      audioAssets: out,
      partASubtitles: partASubtitles,
    );
  }
}
