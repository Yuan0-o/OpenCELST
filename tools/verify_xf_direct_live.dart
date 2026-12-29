import 'dart:convert';
import 'dart:io';
import 'dart:typed_data';

import 'package:flutter_test/flutter_test.dart';
import 'package:opencelst/core/audio/dual_track_recorder.dart';
import 'package:opencelst/core/audio/pcm_wav_utils.dart';
import 'package:opencelst/core/auth/xf_key_pool.dart';
import 'package:opencelst/core/models/celst_paper.dart';
import 'package:opencelst/core/xfyun/celst_evaluator.dart';
import 'package:opencelst/core/xfyun/xf_iat_client.dart';
import 'package:opencelst/core/xfyun/xf_ise_client.dart';

const String _defaultRefText =
    'Good morning, everyone. Today is a bright and sunny day, and I really enjoy '
    'reading English stories in the quiet library. Practicing aloud every morning '
    'helps us speak clearly, smoothly, and with great confidence.';

final RegExp _hex32Re = RegExp(r'^[0-9a-f]{32}$');

class _LiveCandidate {
  final String label;
  final String pcmPath;
  final String category;
  final String refText;

  const _LiveCandidate({
    required this.label,
    required this.pcmPath,
    required this.category,
    required this.refText,
  });
}

void main() {
  setUpAll(() {
    // Allow real outbound wss:// connections inside flutter_test.
    HttpOverrides.global = null;
  });

  test('live client-direct iFlytek ISE and IAT scoring verification', () async {
    const partAPcmPath = String.fromEnvironment('XF_LIVE_REAL_PARTA_PCM_PATH');
    const partCPcmPath = String.fromEnvironment('XF_LIVE_REAL_PARTC_PCM_PATH');
    const ttsPcmPath = String.fromEnvironment('XF_LIVE_PCM_PATH');
    const refTextEnv = String.fromEnvironment('XF_LIVE_REF_TEXT');
    final ttsRefText =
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

    String partAText = '';
    String partCText = '';
    final paperFile = File('assets/papers/2026-A.json');
    if (paperFile.existsSync()) {
      final decoded =
          jsonDecode(paperFile.readAsStringSync()) as Map<String, dynamic>;
      final partA = decoded['partA'] as Map<String, dynamic>?;
      final partC = decoded['partC'] as Map<String, dynamic>?;
      partAText = (partA?['text']?.toString() ?? '').trim();
      partCText = (partC?['storyTranscript']?.toString() ?? '').trim();
    }

    final candidates = <_LiveCandidate>[
      if (partAPcmPath.trim().isNotEmpty && partAText.isNotEmpty)
        _LiveCandidate(
          label: '2026-A Part A (read_chapter)',
          pcmPath: partAPcmPath.trim(),
          category: 'read_chapter',
          refText: partAText,
        ),
      if (partCPcmPath.trim().isNotEmpty && partCText.isNotEmpty)
        _LiveCandidate(
          label: '2026-A Part C (read_chapter)',
          pcmPath: partCPcmPath.trim(),
          category: 'read_chapter',
          refText: partCText,
        ),
      if (ttsPcmPath.trim().isNotEmpty)
        _LiveCandidate(
          label: 'TTS JennyNeural (read_sentence)',
          pcmPath: ttsPcmPath.trim(),
          category: 'read_sentence',
          refText: ttsRefText,
        ),
    ];

    expect(
      candidates.isNotEmpty,
      isTrue,
      reason: 'At least one live PCM candidate path is required',
    );

    final evaluator = CelstEvaluator(keyPool);
    const ise = XfIseClient();
    RecordedAudio? winningAudio;
    String? lastFailure;

    for (final cand in candidates) {
      final file = File(cand.pcmPath);
      if (!file.existsSync()) {
        lastFailure = '${cand.label}: PCM file missing (${cand.pcmPath})';
        stdout.writeln('[xf-direct-ise skip] $lastFailure');
        continue;
      }
      final pcmBytes = await file.readAsBytes();
      if (pcmBytes.length < 32000) {
        lastFailure =
            '${cand.label}: PCM too short (${pcmBytes.length} bytes)';
        stdout.writeln('[xf-direct-ise skip] $lastFailure');
        continue;
      }
      final audio = RecordedAudio(
        pcmBytes: pcmBytes,
        wavBytes: wrapPcm16kMonoAsWav(pcmBytes),
        durationMs: (pcmBytes.length / 32).round(),
      );
      final res = cand.category == 'read_chapter'
          ? await evaluator.evaluatePartA(
              partA: PartAData(
                title: cand.label,
                text: cand.refText,
                modelAudio: 'media/partA/audio.mp3',
                fullScore: 20,
              ),
              audio: audio,
            )
          : await keyPool.runWithFailover(
              (cred) => ise.evaluateReadAloud(
                cred: cred,
                category: cand.category,
                text: cand.refText,
                pcmBytes: pcmBytes,
                recordingWav: audio.wavBytes,
              ),
            );
      stdout.writeln(
        '[xf-direct-ise attempt] label=${cand.label} '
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
          '[xf-direct-ise OK] label=${cand.label} score20=${res.score20} '
          'accuracy=${res.accuracy} fluency=${res.fluency} '
          'integrity=${res.integrity} words=${res.words.length}',
        );
        break;
      }
      lastFailure =
          'label=${cand.label} hasError=${res.hasError} '
          'isRejected=${res.isRejected} exceptInfo=${res.exceptInfo} '
          'score20=${res.score20} note=${res.statusNote}';
    }

    expect(
      winningAudio,
      isNotNull,
      reason: 'Client-direct ISE failed on all candidates: $lastFailure',
    );

    const iat = XfIatClient();
    const maxIatBytes = 45 * 32000;
    final iatPcm = winningAudio!.pcmBytes.length > maxIatBytes
        ? Uint8List.sublistView(winningAudio.pcmBytes, 0, maxIatBytes)
        : winningAudio.pcmBytes;
    final transcript = await keyPool.runWithFailover(
      (cred) => iat.transcribeLongEnglish(
        cred: cred,
        pcmBytes: iatPcm,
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
