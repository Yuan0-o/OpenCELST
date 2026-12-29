import 'dart:io';

import 'package:flutter_test/flutter_test.dart';
import 'package:opencelst/core/audio/dual_track_recorder.dart';
import 'package:opencelst/core/audio/pcm_wav_utils.dart';
import 'package:opencelst/core/auth/xf_key_pool.dart';
import 'package:opencelst/core/models/celst_paper.dart';
import 'package:opencelst/core/xfyun/celst_evaluator.dart';
import 'package:opencelst/core/xfyun/xf_iat_client.dart';

const String _defaultRefText =
    'Good morning, everyone. Today is a bright and sunny day, and I really enjoy '
    'reading English stories in the quiet library. Practicing aloud every morning '
    'helps us speak clearly, smoothly, and with great confidence.';

final RegExp _hex32Re = RegExp(r'^[0-9a-f]{32}$');

void main() {
  setUpAll(() {
    // Allow real outbound wss:// connections inside flutter_test.
    HttpOverrides.global = null;
  });

  test('live client-direct iFlytek ISE and IAT scoring verification', () async {
    const pcmPath = String.fromEnvironment('XF_LIVE_PCM_PATH');
    const fallbackPcmPath = String.fromEnvironment('XF_LIVE_PCM_FALLBACK_PATH');
    const refTextEnv = String.fromEnvironment('XF_LIVE_REF_TEXT');
    final refText =
        refTextEnv.trim().isEmpty ? _defaultRefText : refTextEnv.trim();

    final keyPool = XfKeyPool(randomizeStart: false);
    stdout.writeln('[xf-direct-diag] keyCount=${keyPool.keyCount}');
    for (final cred in keyPool.allKeys) {
      stdout.writeln(
        '[xf-direct-diag] name=${cred.name} '
        'appIdLen=${cred.appId.length} '
        'keyLen=${cred.apiKey.length} '
        'keyIsHex32=${_hex32Re.hasMatch(cred.apiKey)} '
        'secretLen=${cred.apiSecret.length} '
        'secretIsHex32=${_hex32Re.hasMatch(cred.apiSecret)} '
        'standardShape=${!looksLikeMalformed32XfPair(cred)} '
        'keyEqualsSecret=${cred.apiKey == cred.apiSecret}',
      );
    }
    expect(
      keyPool.hasKeys,
      isTrue,
      reason: 'XF_KEY_POOL_B64 must provide at least one valid iFlytek credential',
    );
    expect(
      pcmPath.trim().isNotEmpty,
      isTrue,
      reason: 'XF_LIVE_PCM_PATH dart-define is required',
    );

    final candidatePaths = <String>[
      pcmPath.trim(),
      if (fallbackPcmPath.trim().isNotEmpty) fallbackPcmPath.trim(),
    ];

    // Pure client-direct evaluator (no backendBaseUrlProvider).
    final evaluator = CelstEvaluator(keyPool);
    final partA = PartAData(
      title: 'Live Verification',
      text: refText,
      modelAudio: 'media/partA/audio.mp3',
      fullScore: 20,
    );

    RecordedAudio? winningAudio;
    String? lastFailure;
    for (final path in candidatePaths) {
      final file = File(path);
      if (!file.existsSync()) {
        lastFailure = 'PCM file missing: $path';
        continue;
      }
      final pcmBytes = await file.readAsBytes();
      expect(
        pcmBytes.length,
        greaterThanOrEqualTo(32000),
        reason: 'Sample PCM too short: $path (${pcmBytes.length} bytes)',
      );
      final audio = RecordedAudio(
        pcmBytes: pcmBytes,
        wavBytes: wrapPcm16kMonoAsWav(pcmBytes),
        durationMs: (pcmBytes.length / 32).round(),
      );
      final res = await evaluator.evaluatePartA(partA: partA, audio: audio);
      stdout.writeln(
        '[xf-direct-ise attempt] file=${file.uri.pathSegments.last} '
        'hasError=${res.hasError} isRejected=${res.isRejected} '
        'exceptInfo=${res.exceptInfo} score20=${res.score20} '
        'accuracy=${res.accuracy} fluency=${res.fluency} '
        'integrity=${res.integrity} words=${res.words.length} '
        'note=${res.statusNote}',
      );
      if (!res.hasError &&
          !res.isRejected &&
          res.exceptInfo == 0 &&
          res.score20 > 0 &&
          res.accuracy > 0 &&
          res.fluency > 0 &&
          res.integrity > 0 &&
          res.words.isNotEmpty) {
        winningAudio = audio;
        stdout.writeln(
          '[xf-direct-ise OK] score20=${res.score20} '
          'accuracy=${res.accuracy} fluency=${res.fluency} '
          'integrity=${res.integrity} words=${res.words.length}',
        );
        break;
      }
      lastFailure =
          'file=${file.uri.pathSegments.last} hasError=${res.hasError} '
          'isRejected=${res.isRejected} exceptInfo=${res.exceptInfo} '
          'score20=${res.score20} note=${res.statusNote}';
    }

    expect(
      winningAudio,
      isNotNull,
      reason: 'Client-direct ISE failed on all sample voices: $lastFailure',
    );

    const iat = XfIatClient();
    final transcript = await keyPool.runWithFailover(
      (cred) => iat.transcribeLongEnglish(
        cred: cred,
        pcmBytes: winningAudio!.pcmBytes,
      ),
    );
    final wordCount = RegExp(r'[A-Za-z]+').allMatches(transcript).length;
    stdout.writeln(
      '[xf-direct-iat OK] wordCount=$wordCount transcript=$transcript',
    );
    expect(
      wordCount,
      greaterThanOrEqualTo(3),
      reason: 'Client-direct IAT returned too few words: "$transcript"',
    );
  });
}
