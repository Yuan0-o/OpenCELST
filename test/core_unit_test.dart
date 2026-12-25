import 'dart:convert';
import 'dart:math';
import 'dart:typed_data';

import 'package:flutter_test/flutter_test.dart';
import 'package:opencelst/core/audio/pcm_wav_utils.dart';
import 'package:opencelst/core/auth/xf_key_pool.dart';
import 'package:opencelst/core/models/exam_result.dart';
import 'package:opencelst/core/xfyun/xf_ise_client.dart';

void main() {
  group('XfKeyPool failover', () {
    test('fails over automatically on 11200 and 11201', () async {
      final b64 = base64.encode(utf8.encode(jsonEncode([
        {'name': 'A', 'appId': 'appA', 'apiKey': 'kA', 'apiSecret': 'sA'},
        {'name': 'B', 'appId': 'appB', 'apiKey': 'kB', 'apiSecret': 'sB'},
      ])));
      final pool = XfKeyPool(overrideEnvB64: b64, randomizeStart: false);
      expect(pool.keyCount, 2);

      final attempts = <String>[];
      final res = await pool.runWithFailover((cred) async {
        attempts.add(cred.appId);
        if (cred.appId == 'appA') {
          throw XfApiException(11200, 'no license', cred.name);
        }
        return 'ok-${cred.appId}';
      });

      expect(res, 'ok-appB');
      expect(attempts, ['appA', 'appB']);
      expect(pool.activeKeyCount, 1);
    });
  });

  group('PCM/WAV utils & audio loudness', () {
    test('PcmChunkFramer slices exact 1280B frames with remainder', () {
      final framer = PcmChunkFramer();
      final out1 = framer.push(Uint8List(1000));
      expect(out1, isEmpty);
      final out2 = framer.push(Uint8List(2000));
      expect(out2.length, 2);
      expect(out2[0].length, 1280);
      expect(out2[1].length, 1280);
      final rem = framer.flushRemainder();
      expect(rem.length, 440);
    });

    test('wrapPcm16kMonoAsWav and sliceWavBy10msFrames work correctly', () {
      final pcm = Uint8List(32000);
      final wav = wrapPcm16kMonoAsWav(pcm);
      expect(wav.length, 32044);
      final sliced = sliceWavBy10msFrames(wav, 10, 40, padFrames: 0);
      expect(sliced.length, 44 + 30 * 320);
    });

    test('computeRmsLevel responds sensitively to normal phone speech', () {
      final silent = Uint8List(3200);
      expect(computeRmsLevel(silent), lessThan(0.05));

      // -20 dBFS sine wave (~0.1 amplitude) should show clearly on meter
      final speech = Uint8List(3200);
      final bd = ByteData.sublistView(speech);
      for (var i = 0; i < 1600; i++) {
        final s = (sin(2 * pi * 440 * i / 16000) * 0.1 * 32767).round();
        bd.setInt16(i * 2, s, Endian.little);
      }
      final level = computeRmsLevel(speech);
      expect(level, greaterThan(0.55));
    });

    test('generateBeepWav has high peak amplitude for mobile speakers', () {
      final wav = generateBeepWav();
      final pcm = stripWavHeader(wav);
      final bd = ByteData.sublistView(pcm);
      int peak = 0;
      for (var i = 0; i < pcm.length ~/ 2; i++) {
        final v = bd.getInt16(i * 2, Endian.little).abs();
        if (v > peak) peak = v;
      }
      expect(peak, greaterThan(28000)); // ~0.85+ full scale
    });
  });

  group('iFlytek ISE formatting & XML parsing', () {
    test('formatEnglishIseText uses [word] for read_word and [content] otherwise', () {
      expect(
        formatEnglishIseText('read_word', 'apple, (fruit)'),
        '\uFEFF[word]\napple',
      );
      expect(
        formatEnglishIseText('read_sentence', 'Hello [Tom]!'),
        '\uFEFF[content]\nHello !',
      );
    });

    test('parseIseXmlResult extracts scores and rejects 乱读', () {
      const normalXml = '''
<?xml version="1.0" encoding="UTF-8"?>
<xml_result>
  <read_chapter accuracy_score="90" fluency_score="88" integrity_score="100"
                total_score="91" is_rejected="false" except_info="0">
    <word content="tea" total_score="92" dp_message="0" beg_pos="0" end_pos="30">
      <phone content="t" dp_message="0"/>
      <phone content="iy" dp_message="0"/>
    </word>
    <word content="history" total_score="54" dp_message="0" beg_pos="30" end_pos="70"/>
  </read_chapter>
</xml_result>
''';
      final r = parseIseXmlResult(normalXml, fullScore: 20);
      expect(r.isRejected, isFalse);
      expect(r.words.length, 2);
      expect(r.words[0].ipaHint, '/tiː/');
      expect(r.score20, greaterThan(15));

      const rejectedXml = '''
<?xml version="1.0" encoding="UTF-8"?>
<xml_result>
  <read_chapter accuracy_score="60" fluency_score="60" integrity_score="60"
                total_score="60" is_rejected="true" except_info="28676"/>
</xml_result>
''';
      final rej = parseIseXmlResult(rejectedXml, fullScore: 20);
      expect(rej.isRejected, isTrue);
      expect(rej.score20, 0);
    });
  });

  group('CELST score conversion', () {
    test('rounds raw 60 score divided by 3 to 20', () {
      expect(ExamRecord.computeGaokaoScore20(54.5), 18);
      expect(ExamRecord.computeGaokaoScore20(56.0), 19);
      expect(ExamRecord.computeGaokaoScore20(60.0), 20);
      expect(ExamRecord.computeGaokaoScore20(0.0), 0);
    });
  });
}
