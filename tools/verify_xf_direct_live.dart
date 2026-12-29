import 'dart:async';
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
import 'package:opencelst/core/xfyun/xf_signer.dart';
import 'package:web_socket_channel/web_socket_channel.dart';

const String _defaultRefText =
    'Good morning, everyone. Today is a bright and sunny day, and I really enjoy '
    'reading English stories in the quiet library. Practicing aloud every morning '
    'helps us speak clearly, smoothly, and with great confidence.';

final RegExp _hex32Re = RegExp(r'^[0-9a-f]{32}$');

Future<String> _runRawIseProbe({
  required XfCredential cred,
  required Uint8List pcmBytes,
  required Map<String, dynamic> business,
  required int chunkBytes,
  required int delayMs,
}) async {
  final uri = buildXfSignedUri(
    host: 'ise-api.xfyun.cn',
    path: '/v2/open-ise',
    apiKey: cred.apiKey,
    apiSecret: cred.apiSecret,
  );
  final channel = WebSocketChannel.connect(uri);
  final completer = Completer<String>();
  completer.future.ignore();
  final sub = channel.stream.listen(
    (event) {
      try {
        final json = jsonDecode(event.toString()) as Map<String, dynamic>;
        final code = (json['code'] as num?)?.toInt() ?? 0;
        if (code != 0) {
          if (!completer.isCompleted) {
            completer.completeError(StateError('code=$code msg=${json['message']}'));
          }
          return;
        }
        final data = json['data'] as Map<String, dynamic>?;
        final status = (data?['status'] as num?)?.toInt() ?? 0;
        final b64 = data?['data'] as String?;
        if (status == 2 && b64 != null && b64.isNotEmpty) {
          final xml = utf8.decode(base64.decode(b64), allowMalformed: true);
          if (!completer.isCompleted) completer.complete(xml);
        }
      } catch (e) {
        if (!completer.isCompleted) completer.completeError(e);
      }
    },
    onError: (Object e) {
      if (!completer.isCompleted) completer.completeError(e);
    },
    onDone: () {
      if (!completer.isCompleted) {
        completer.completeError(StateError('ws closed early'));
      }
    },
  );
  try {
    await channel.ready;
    channel.sink.add(jsonEncode({
      'common': {'app_id': cred.appId},
      'business': business,
      'data': {'status': 0, 'data': ''},
    }));
    await Future.delayed(Duration(milliseconds: delayMs));
    final framer = PcmChunkFramer(chunkBytes: chunkBytes);
    final frames = <Uint8List>[...framer.push(pcmBytes)];
    final tail = framer.flushRemainder();
    if (tail.isNotEmpty) frames.add(tail);
    for (var i = 0; i < frames.length; i++) {
      if (completer.isCompleted) break;
      channel.sink.add(buildIseAudioFrame(i == 0 ? 1 : 2, 1, frames[i]));
      await Future.delayed(Duration(milliseconds: delayMs));
    }
    if (!completer.isCompleted) {
      channel.sink.add(buildIseAudioFrame(4, 2, const []));
    }
    return await completer.future.timeout(const Duration(seconds: 35));
  } finally {
    try {
      await sub.cancel();
    } catch (_) {}
    try {
      await channel.sink.close(1000);
    } catch (_) {}
  }
}

void _logProbeSummary(String probeName, String xml, {int maxChars = 600}) {
  final parsed = parseIseXmlResult(xml, fullScore: 20);
  final compact = xml.replaceAll(RegExp(r'\s+'), ' ').trim();
  final snippet =
      compact.length > maxChars ? '${compact.substring(0, maxChars)}...' : compact;
  stdout.writeln(
    '[xf-ise-probe $probeName] xmlLen=${xml.length} '
    'isRejected=${parsed.isRejected} exceptInfo=${parsed.exceptInfo} '
    'score20=${parsed.score20} accuracy=${parsed.accuracy} '
    'fluency=${parsed.fluency} integrity=${parsed.integrity} '
    'words=${parsed.words.length}',
  );
  stdout.writeln('[xf-ise-probe-xml $probeName] $snippet');
}

void main() {
  const pcmPath = String.fromEnvironment('XF_LIVE_PCM_PATH');
  const fallbackPcmPath = String.fromEnvironment('XF_LIVE_PCM_FALLBACK_PATH');
  const refTextEnv = String.fromEnvironment('XF_LIVE_REF_TEXT');
  final refText =
      refTextEnv.trim().isEmpty ? _defaultRefText : refTextEnv.trim();

  late XfKeyPool keyPool;
  late Uint8List primaryPcm;
  bool iseRejected = false;

  setUpAll(() async {
    // Allow real outbound wss:// connections inside flutter_test.
    HttpOverrides.global = null;
    keyPool = XfKeyPool(randomizeStart: false);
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
    primaryPcm = await File(pcmPath.trim()).readAsBytes();
    final peak = computePcmPeak(primaryPcm);
    final rms = computeRmsLevel(primaryPcm);
    stdout.writeln(
      '[xf-pcm-diag] bytes=${primaryPcm.length} durationSec=${(primaryPcm.length / 32000).toStringAsFixed(2)} '
      'peak=$peak rmsLevel=${rms.toStringAsFixed(3)}',
    );
  });

  test('1. live client-direct iFlytek IAT check', () async {
    expect(keyPool.hasKeys, isTrue);
    expect(primaryPcm.length, greaterThanOrEqualTo(32000));
    const iat = XfIatClient();
    final transcript = await keyPool.runWithFailover(
      (cred) => iat.transcribeLongEnglish(
        cred: cred,
        pcmBytes: primaryPcm,
      ),
    );
    final wordCount = RegExp(r'[A-Za-z]+').allMatches(transcript).length;
    stdout.writeln(
      '[xf-direct-iat OK] wordCount=$wordCount transcript=$transcript',
    );
    expect(wordCount, greaterThanOrEqualTo(3));
  });

  test('2. live client-direct iFlytek ISE baseline', () async {
    final evaluator = CelstEvaluator(keyPool);
    final partA = PartAData(
      title: 'Live Verification',
      text: refText,
      modelAudio: 'media/partA/audio.mp3',
      fullScore: 20,
    );
    final candidatePaths = <String>[
      pcmPath.trim(),
      if (fallbackPcmPath.trim().isNotEmpty) fallbackPcmPath.trim(),
    ];
    for (final path in candidatePaths) {
      final file = File(path);
      if (!file.existsSync()) continue;
      final pcmBytes = await file.readAsBytes();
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
        'integrity=${res.integrity} words=${res.words.length}',
      );
      if (!res.hasError &&
          !res.isRejected &&
          res.exceptInfo == 0 &&
          res.score20 > 0) {
        stdout.writeln(
          '[xf-direct-ise OK] score20=${res.score20} '
          'accuracy=${res.accuracy} fluency=${res.fluency} '
          'integrity=${res.integrity} words=${res.words.length}',
        );
        return;
      }
    }
    iseRejected = true;
    final cred = keyPool.allKeys.first;
    final baselineXml = await _runRawIseProbe(
      cred: cred,
      pcmBytes: primaryPcm,
      business: {
        'sub': 'ise',
        'ent': 'en_vip',
        'category': 'read_chapter',
        'cmd': 'ssb',
        'text': formatEnglishIseText('read_chapter', refText),
        'tte': 'utf-8',
        'ttp_skip': true,
        'aue': 'raw',
        'auf': 'audio/L16;rate=16000',
        'rstcd': 'utf8',
        'rst': 'entirety',
        'ise_unite': '1',
        'extra_ability': 'multi_dimension;syll_phone_err_msg',
      },
      chunkBytes: 3840,
      delayMs: 20,
    );
    _logProbeSummary('baseline', baselineXml, maxChars: 1500);
  });

  test('3. diagnostic probe_1280_40ms', () async {
    if (!iseRejected) return;
    final cred = keyPool.allKeys.first;
    final xml = await _runRawIseProbe(
      cred: cred,
      pcmBytes: primaryPcm,
      business: {
        'sub': 'ise',
        'ent': 'en_vip',
        'category': 'read_chapter',
        'cmd': 'ssb',
        'text': formatEnglishIseText('read_chapter', refText),
        'tte': 'utf-8',
        'ttp_skip': true,
        'aue': 'raw',
        'auf': 'audio/L16;rate=16000',
        'rstcd': 'utf8',
        'rst': 'entirety',
        'ise_unite': '1',
        'extra_ability': 'multi_dimension;syll_phone_err_msg',
      },
      chunkBytes: 1280,
      delayMs: 40,
    );
    _logProbeSummary('probe_1280_40ms', xml);
  });

  test('4. diagnostic probe_no_content_tag', () async {
    if (!iseRejected) return;
    final cred = keyPool.allKeys.first;
    final xml = await _runRawIseProbe(
      cred: cred,
      pcmBytes: primaryPcm,
      business: {
        'sub': 'ise',
        'ent': 'en_vip',
        'category': 'read_chapter',
        'cmd': 'ssb',
        'text': '\uFEFF$refText',
        'tte': 'utf-8',
        'ttp_skip': true,
        'aue': 'raw',
        'auf': 'audio/L16;rate=16000',
        'rstcd': 'utf8',
        'rst': 'entirety',
        'ise_unite': '1',
        'extra_ability': 'multi_dimension;syll_phone_err_msg',
      },
      chunkBytes: 1280,
      delayMs: 40,
    );
    _logProbeSummary('probe_no_content_tag', xml);
  });

  test('5. diagnostic probe_adult_1280', () async {
    if (!iseRejected) return;
    final cred = keyPool.allKeys.first;
    final xml = await _runRawIseProbe(
      cred: cred,
      pcmBytes: primaryPcm,
      business: {
        'sub': 'ise',
        'ent': 'en_vip',
        'category': 'read_chapter',
        'group': 'adult',
        'cmd': 'ssb',
        'text': formatEnglishIseText('read_chapter', refText),
        'tte': 'utf-8',
        'ttp_skip': true,
        'aue': 'raw',
        'auf': 'audio/L16;rate=16000',
        'rstcd': 'utf8',
        'rst': 'entirety',
        'ise_unite': '1',
        'extra_ability': 'multi_dimension;syll_phone_err_msg',
      },
      chunkBytes: 1280,
      delayMs: 40,
    );
    _logProbeSummary('probe_adult_1280', xml);
  });

  test('6. diagnostic probe_read_sentence', () async {
    if (!iseRejected) return;
    final cred = keyPool.allKeys.first;
    final xml = await _runRawIseProbe(
      cred: cred,
      pcmBytes: primaryPcm,
      business: {
        'sub': 'ise',
        'ent': 'en_vip',
        'category': 'read_sentence',
        'cmd': 'ssb',
        'text': formatEnglishIseText('read_sentence', refText),
        'tte': 'utf-8',
        'ttp_skip': true,
        'aue': 'raw',
        'auf': 'audio/L16;rate=16000',
        'rstcd': 'utf8',
        'rst': 'entirety',
        'ise_unite': '1',
        'extra_ability': 'multi_dimension;syll_phone_err_msg',
      },
      chunkBytes: 1280,
      delayMs: 40,
    );
    _logProbeSummary('probe_read_sentence', xml);
  });
}
