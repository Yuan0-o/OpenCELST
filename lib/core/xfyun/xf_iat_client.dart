import 'dart:async';
import 'dart:convert';
import 'dart:typed_data';

import 'package:web_socket_channel/web_socket_channel.dart';

import '../audio/pcm_wav_utils.dart';
import '../auth/xf_key_pool.dart';
import 'xf_signer.dart';

/// iFlytek streaming English dictation (/v2/iat) with automatic silence-based segmentation for >55s audio.
class XfIatClient {
  Future<String> transcribeLongEnglish({
    required XfCredential cred,
    required Uint8List pcmBytes,
  }) async {
    if (pcmBytes.isEmpty) return '';
    final segments = splitPcmBySilence(pcmBytes, minChunkSec: 42, maxChunkSec: 55);
    final results = <String>[];
    for (final seg in segments) {
      final text = await _transcribeSingleSegment(cred: cred, pcmBytes: seg);
      if (text.trim().isNotEmpty) {
        results.add(text.trim());
      }
    }
    return results.join(' ').trim();
  }

  Future<String> _transcribeSingleSegment({
    required XfCredential cred,
    required Uint8List pcmBytes,
  }) async {
    final uri = buildXfSignedUri(
      host: 'iat-api.xfyun.cn',
      path: '/v2/iat',
      apiKey: cred.apiKey,
      apiSecret: cred.apiSecret,
    );
    final channel = WebSocketChannel.connect(uri);
    await channel.ready;

    final completer = Completer<String>();
    final sb = StringBuffer();

    final sub = channel.stream.listen(
      (event) {
        try {
          final json = jsonDecode(event.toString()) as Map<String, dynamic>;
          final code = (json['code'] as num?)?.toInt() ?? 0;
          if (code != 0) {
            if (!completer.isCompleted) {
              completer.completeError(
                XfApiException(code, json['message']?.toString() ?? 'IAT error', cred.name),
              );
            }
            return;
          }
          final data = json['data'] as Map<String, dynamic>?;
          if (data == null) return;
          final result = data['result'] as Map<String, dynamic>?;
          if (result != null) {
            final wsList = result['ws'] as List<dynamic>? ?? const [];
            for (final ws in wsList) {
              final cw = (ws as Map<String, dynamic>)['cw'] as List<dynamic>? ?? const [];
              if (cw.isNotEmpty) {
                sb.write((cw.first as Map<String, dynamic>)['w']?.toString() ?? '');
              }
            }
          }
          final status = (data['status'] as num?)?.toInt() ?? 0;
          if (status == 2 && !completer.isCompleted) {
            completer.complete(sb.toString().trim());
          }
        } catch (e) {
          if (!completer.isCompleted) completer.completeError(e);
        }
      },
      onError: (Object e) {
        if (!completer.isCompleted) completer.completeError(e);
      },
      onDone: () {
        if (!completer.isCompleted) completer.complete(sb.toString().trim());
      },
    );

    try {
      final framer = PcmChunkFramer();
      final frames = <Uint8List>[...framer.push(pcmBytes)];
      final tail = framer.flushRemainder();
      if (tail.isNotEmpty) frames.add(tail);
      if (frames.isEmpty) frames.add(Uint8List(0));

      for (var i = 0; i < frames.length; i++) {
        if (completer.isCompleted) break;
        final isFirst = i == 0;
        final isLast = i == frames.length - 1;
        final status = isFirst ? 0 : (isLast ? 2 : 1);
        final payload = <String, dynamic>{
          if (isFirst) 'common': {'app_id': cred.appId},
          if (isFirst)
            'business': {
              'language': 'en_us',
              'domain': 'iat',
              'vad_eos': 10000,
              'ptt': 1,
            },
          // Note: IAT uses data.audio (whereas ISE uses data.data)
          'data': {
            'status': status,
            'format': 'audio/L16;rate=16000',
            'encoding': 'raw',
            'audio': base64.encode(frames[i]),
          },
        };
        channel.sink.add(jsonEncode(payload));
        if (!isLast) {
          await Future.delayed(const Duration(milliseconds: 15));
        }
      }
      if (frames.length == 1 && !completer.isCompleted) {
        await Future.delayed(const Duration(milliseconds: 15));
        if (!completer.isCompleted) {
          channel.sink.add(jsonEncode({
            'data': {
              'status': 2,
              'format': 'audio/L16;rate=16000',
              'encoding': 'raw',
              'audio': '',
            },
          }));
        }
      }
      return await completer.future.timeout(const Duration(seconds: 35));
    } finally {
      await sub.cancel();
      await channel.sink.close(1000);
    }
  }
}
