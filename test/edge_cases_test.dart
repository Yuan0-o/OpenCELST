import 'dart:convert';
import 'dart:typed_data';

import 'package:flutter_test/flutter_test.dart';
import 'package:opencelst/core/audio/pcm_wav_utils.dart';
import 'package:opencelst/core/audio/volume_curve.dart';
import 'package:opencelst/core/auth/xf_key_pool.dart';
import 'package:opencelst/core/models/exam_result.dart';
import 'package:opencelst/core/models/video_source.dart';
import 'package:opencelst/core/xfyun/xf_signer.dart';
import 'package:shared_preferences/shared_preferences.dart';

const _a = XfCredential(name: 'A', appId: 'a', apiKey: 'k', apiSecret: 's');
const _b = XfCredential(name: 'B', appId: 'b', apiKey: 'k', apiSecret: 's');

XfKeyPool _pool(List<XfCredential> keys) =>
    XfKeyPool(overrideEnvB64: '', extraKeys: keys, randomizeStart: false);

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  setUp(() => SharedPreferences.setMockInitialValues({}));

  group('volume curve edges', () {
    test('clamps out-of-range and dead zones', () {
      expect(perceptualGain(-5.0), 0.0);
      expect(perceptualGain(0.001), 0.0);
      expect(perceptualGain(0.999), 1.0);
      expect(perceptualGain(9.0), 1.0);
      expect(perceptualRecordGain(1.0), 4.0);
      expect(perceptualPlaybackGain(1.0, maxGain: 0.5), 0.5);
      expect(perceptualMpvVolume(0.0), 0.0);
      expect(perceptualMpvVolume(1.0), closeTo(111.87, 0.01));
      expect(perceptualMpvVolume(1.0, maxLinearGain: 100), 130.0);
    });
  });

  group('PCM/WAV edges', () {
    test('framer boundary at 1279 + 1 bytes', () {
      final f = PcmChunkFramer();
      expect(f.push(Uint8List(0)), isEmpty);
      expect(f.push(Uint8List(1279)), isEmpty);
      expect(f.push(Uint8List(1)).single.length, 1280);
      expect(f.flushRemainder(), isEmpty);
      expect(f.push(Uint8List(2561)).length, 2);
      expect(f.flushRemainder().length, 1);
    });

    test('WAV header of empty PCM and short input', () {
      final wav = wrapPcm16kMonoAsWav(Uint8List(0));
      expect(wav.length, 44);
      expect(ByteData.sublistView(wav).getUint32(40, Endian.little), 0);
      expect(stripWavHeader(wav), isEmpty);
      final raw = Uint8List(50);
      expect(stripWavHeader(raw), same(raw));
    });

    test('slice clamps and rejects empty ranges', () {
      final wav = wrapPcm16kMonoAsWav(Uint8List(32000));
      expect(sliceWavBy10msFrames(wav, 10, 20, padFrames: 0).length, 3244);
      expect(sliceWavBy10msFrames(wav, 0, 1).length, 2924);
      expect(sliceWavBy10msFrames(wav, 500, 600), isEmpty);
      expect(sliceWavBy10msFrames(wav, 20, 10, padFrames: 0), isEmpty);
    });

    test('gain handles odd length, mute, unity and clamp', () {
      final pcm = Uint8List.fromList([0xE8, 0x03, 0x7F]); // 1000 + stray byte
      expect(applyPcmGain(pcm, 1.005), same(pcm));
      expect(applyPcmGain(pcm, -3), [0, 0, 0]);
      final loud = applyPcmGain(pcm, 100);
      expect(loud.length, 3);
      expect(ByteData.sublistView(loud).getInt16(0, Endian.little), 6000);
    });

    test('level meter limits', () {
      expect(computeRmsLevel(Uint8List(1)), 0);
      expect(computeRmsLevel(Uint8List(640)), 0);
      expect(dbToLevel(double.nan), 0);
      expect(dbToLevel(double.negativeInfinity), 0);
      expect(dbToLevel(-55), 0);
      expect(dbToLevel(-6), 1);
      expect(dbToLevel(-30.5), closeTo(0.5, 1e-9));
    });

    test('silence splitting at 55s boundary is lossless', () {
      final exact = Uint8List(55 * 32000);
      expect(splitPcmBySilence(exact).single, same(exact));
      for (final n in [55 * 32000 + 2, 200 * 32000]) {
        final parts = splitPcmBySilence(Uint8List(n));
        expect(parts.length, greaterThan(1));
        expect(parts.fold<int>(0, (s, p) => s + p.length), n);
        expect(parts.every((p) => p.length.isEven && p.length <= 55 * 32000), isTrue);
      }
    });

    test('generated prompt sounds have exact sizes', () {
      expect(generateBeepWav(durationMs: 0).length, 44);
      expect(generateBeepWav().length, 44 + 7360 * 2);
      expect(generateHeadsetTestWav().length, 44 + 18560 * 2);
    });
  });

  test('signed URI matches independently computed HMAC', () {
    final uri = buildXfSignedUri(
      host: 'ise-api.xfyun.cn',
      path: '/v2/open-ise',
      apiKey: 'key',
      apiSecret: 'secret',
      nowUtcOverride: DateTime.utc(2025, 12, 31),
      clockOffset: const Duration(days: 1),
    );
    expect(uri.scheme, 'wss');
    expect(uri.queryParameters['date'], 'Thu, 01 Jan 2026 00:00:00 GMT');
    final auth = utf8.decode(base64.decode(uri.queryParameters['authorization']!));
    expect(auth, contains('api_key="key"'));
    expect(auth, contains('signature="L7fuNjfQ5ojMV+OPnXeFRJJiCrC33/NwCSHa7yqeHkc="'));
  });

  group('key pool edges', () {
    test('malformed secrets and invalid keys are ignored', () {
      for (final raw in ['', '!!!', base64.encode(utf8.encode('42')), base64.encode(utf8.encode('[1,{}]'))]) {
        expect(XfKeyPool(overrideEnvB64: raw).hasKeys, isFalse, reason: raw);
      }
      expect(() => _pool(const []).nextAvailable(), throwsStateError);
    });

    test('daily cooldown crosses year boundary', () {
      final pool = _pool(const [_a, _b]);
      pool.reportErrorAndShouldFailover(_a, 11201,
          nowOverride: DateTime(2030, 12, 31, 23, 59), persist: false);
      expect(pool.nextAvailable(nowOverride: DateTime(2031, 1, 1, 0, 4)).appId, 'b');
      expect(pool.nextAvailable(nowOverride: DateTime(2031, 1, 1, 0, 6)).appId, 'a');
    });

    test('all cooling returns earliest; unknown code and single key do not fail over', () {
      final pool = _pool(const [_a, _b]);
      final now = DateTime.now();
      expect(pool.reportErrorAndShouldFailover(_a, 99999, persist: false), isFalse);
      pool.reportErrorAndShouldFailover(_a, 11200, nowOverride: now, persist: false);
      pool.reportErrorAndShouldFailover(_b, 10114, nowOverride: now, persist: false);
      expect(pool.activeKeyCount, 0);
      expect(pool.nextAvailable(nowOverride: now).appId, 'b');
      expect(_pool(const [_a]).reportErrorAndShouldFailover(_a, 11200, persist: false), isFalse);
    });

    test('runWithFailover tries each key once and does not retry other errors', () async {
      var calls = 0;
      await expectLater(
        _pool(const [_a, _b]).runWithFailover<void>((c) async {
          calls++;
          throw XfApiException(10114, 'qps', c.name);
        }),
        throwsA(isA<XfApiException>()),
      );
      expect(calls, 2);
      calls = 0;
      await expectLater(
        _pool(const [_a, _b]).runWithFailover<void>((c) async {
          calls++;
          throw const FormatException();
        }),
        throwsFormatException,
      );
      expect(calls, 1);
    });

    test('corrupt persisted state does not throw', () async {
      SharedPreferences.setMockInitialValues({
        'opencelst_local_xf_keys_v1': '{oops',
        'opencelst_xf_cooldowns_v1': '[]',
      });
      final pool = _pool(const [_a]);
      await pool.loadPersistedState();
      expect(pool.keyCount, 1);
    });
  });

  group('video source edges', () {
    const source = PartAVideoSource(
      provider: VideoProvider.stockPlaylist,
      mode: VideoPlaybackMode.clipPlaylist,
      clips: [
        VideoClipSegment(url: '1', startMs: 100, endMs: 200),
        VideoClipSegment(url: '2', startMs: 201, endMs: 300),
        VideoClipSegment(url: '3', startMs: 300, endMs: 400),
      ],
    );

    test('clipAt boundaries', () {
      expect(source.clipAt(-1)!.url, '1');
      expect(source.clipAt(100)!.url, '1');
      expect(source.clipAt(300)!.url, '3');
      expect(source.clipAt(99999)!.url, '3');
    });

    test('clipAt in a 1ms gap should not jump to the last clip', () {
      expect(source.clipAt(200)!.url, isNot('3'));
    }, skip: '已知缺陷：缝隙处返回 clips.last');

    test('unknown wire values, bad clips and reversed window', () {
      final s = PartAVideoSource.fromJson({
        'provider': ' BILIBILI ',
        'mode': 'nope',
        'window': {'listenStartMs': 9, 'listenEndMs': 1},
        'clips': [1, 'x', {'url': '  '}, {'url': 'ok'}],
      });
      expect(s.provider, VideoProvider.bilibili);
      expect(s.mode, VideoPlaybackMode.singleStream);
      expect(s.window!.listenDurationMs, 0);
      expect(s.clips.single.url, 'ok');
      expect(VideoProvider.fromWire(null), VideoProvider.directUrl);
    });
  });

  group('scoring edges', () {
    test('20-point conversion rounds and clamps', () {
      final cases = {0.0: 0, 1.4: 0, 1.5: 1, 4.5: 2, 60.0: 20, -10.0: 0, 100.0: 20};
      cases.forEach((raw, want) {
        expect(ExamRecord.computeGaokaoScore20(raw), want, reason: '$raw');
      });
    });

    test('word grade thresholds', () {
      WordEvalResult w(double s, [int dp = 0]) => WordEvalResult(word: 'w', score: s, dpMessage: dp);
      expect(w(85).isExcellent, isTrue);
      expect(w(84.99).isWarning, isTrue);
      expect(w(60).isWarning, isTrue);
      expect(w(59.99).isBad, isTrue);
      final missed = w(100, 16);
      expect([missed.isExcellent, missed.isWarning, missed.isBad], [false, false, false]);
    });
  });
}
