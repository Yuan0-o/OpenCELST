import 'dart:async';
import 'dart:convert';
import 'dart:typed_data';

import 'package:web_socket_channel/web_socket_channel.dart';

import '../audio/pcm_wav_utils.dart';
import '../auth/xf_key_pool.dart';
import 'xf_signer.dart';

/// iFlytek streaming English dictation (/v2/iat) with automatic silence-based segmentation for >55s audio.
class XfIatClient {
  final WebSocketChannel Function(Uri uri)? channelFactory;

  const XfIatClient({this.channelFactory});

  Future<String> transcribeLongEnglish({
    required XfCredential cred,
    required Uint8List pcmBytes,
    Duration clockOffset = Duration.zero,
    Future<Duration?> Function()? onClockCalibrationNeeded,
  }) async {
    if (pcmBytes.isEmpty) return '';
    final preparedPcm = isPcmEffectivelySilent(pcmBytes)
        ? pcmBytes
        : normalizePcmForSpeechEval(pcmBytes);
    final segments =
        splitPcmBySilence(preparedPcm, minChunkSec: 42, maxChunkSec: 55);
    final results = <String>[];
    var activeOffset = clockOffset;
    for (final seg in segments) {
      final res = await _transcribeSingleSegment(
        cred: cred,
        pcmBytes: seg,
        clockOffset: activeOffset,
        onClockCalibrationNeeded: onClockCalibrationNeeded == null
            ? null
            : () async {
                final cal = await onClockCalibrationNeeded();
                if (cal != null) activeOffset = cal;
                return cal;
              },
      );
      if (res.trim().isNotEmpty) {
        results.add(res.trim());
      }
    }
    return results.join(' ').trim();
  }

  Future<String> _attemptOnce({
    required XfCredential cred,
    required String apiKey,
    required String apiSecret,
    required Duration clockOffset,
    required Uint8List pcmBytes,
    required void Function() onServerMessage,
  }) async {
    final uri = buildXfSignedUri(
      host: 'iat-api.xfyun.cn',
      path: '/v2/iat',
      apiKey: apiKey,
      apiSecret: apiSecret,
      clockOffset: clockOffset,
    );
    final channel = (channelFactory ?? WebSocketChannel.connect)(uri);
    final completer = Completer<String>();
    // Prevent unhandled error if channel.ready throws before completer.future is awaited.
    completer.future.ignore();
    final sb = StringBuffer();

    final sub = channel.stream.listen(
      (event) {
        onServerMessage();
        try {
          final json = jsonDecode(event.toString()) as Map<String, dynamic>;
          final code = (json['code'] as num?)?.toInt() ?? 0;
          if (code != 0) {
            if (!completer.isCompleted) {
              completer.completeError(
                XfApiException(
                  code,
                  sanitizeXfErrorText(
                    json['message']?.toString() ?? 'IAT error',
                    cred: cred,
                  ),
                  cred.name,
                ),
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
              final cw =
                  (ws as Map<String, dynamic>)['cw'] as List<dynamic>? ??
                      const [];
              if (cw.isNotEmpty) {
                sb.write(
                    (cw.first as Map<String, dynamic>)['w']?.toString() ?? '');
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
      await channel.ready;
      final framer = PcmChunkFramer(chunkBytes: 1280);
      final frames = <Uint8List>[...framer.push(pcmBytes)];
      final tail = framer.flushRemainder();
      if (tail.isNotEmpty) frames.add(tail);
      if (frames.isEmpty) frames.add(Uint8List(0));

      for (var i = 0; i < frames.length; i++) {
        if (completer.isCompleted) break;
        final isFirst = i == 0;
        final status = isFirst ? 0 : 1;
        final payload = <String, dynamic>{
          if (isFirst) 'common': {'app_id': cred.appId},
          if (isFirst)
            'business': {
              'language': 'en_us',
              'domain': 'iat',
              'vad_eos': 5000,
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
        if (!completer.isCompleted) {
          await Future.delayed(const Duration(milliseconds: 40));
        }
      }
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
      try {
        return await completer.future.timeout(const Duration(seconds: 35));
      } on TimeoutException {
        final partial = sb.toString().trim();
        if (partial.isNotEmpty) return partial;
        rethrow;
      }
    } finally {
      try {
        await sub.cancel();
      } catch (_) {}
      try {
        await channel.sink.close(1000);
      } catch (_) {}
    }
  }

  Future<String> _transcribeSingleSegment({
    required XfCredential cred,
    required Uint8List pcmBytes,
    Duration clockOffset = Duration.zero,
    Future<Duration?> Function()? onClockCalibrationNeeded,
  }) async {
    Future<String> runAttempt(
      String apiKey,
      String apiSecret,
      Duration activeOffset,
    ) =>
        _attemptOnce(
          cred: cred,
          apiKey: apiKey,
          apiSecret: apiSecret,
          clockOffset: activeOffset,
          pcmBytes: pcmBytes,
          onServerMessage: () {},
        );

    bool receivedServerMessage = false;
    try {
      return await _attemptOnce(
        cred: cred,
        apiKey: cred.apiKey,
        apiSecret: cred.apiSecret,
        clockOffset: clockOffset,
        pcmBytes: pcmBytes,
        onServerMessage: () => receivedServerMessage = true,
      );
    } on XfApiException {
      rethrow;
    } catch (exc) {
      final httpStatus = extractWsHttpStatus(exc);
      final isAuthOrHandshake = httpStatus == 401 ||
          (!receivedServerMessage && exc is WebSocketChannelException);
      String? recovered;
      Object? lastErr = exc;
      if (isAuthOrHandshake) {
        if (cred.apiKey != cred.apiSecret) {
          try {
            recovered =
                await runAttempt(cred.apiSecret, cred.apiKey, clockOffset);
          } on XfApiException {
            rethrow;
          } catch (exc2) {
            lastErr = exc2;
          }
        }
        if (recovered == null && onClockCalibrationNeeded != null) {
          Duration? calibrated;
          try {
            calibrated = await onClockCalibrationNeeded();
          } catch (_) {}
          if (calibrated != null &&
              (calibrated - clockOffset).abs() >= const Duration(seconds: 60)) {
            try {
              recovered =
                  await runAttempt(cred.apiKey, cred.apiSecret, calibrated);
            } on XfApiException {
              rethrow;
            } catch (exc3) {
              lastErr = exc3;
            }
            if (recovered == null && cred.apiKey != cred.apiSecret) {
              try {
                recovered =
                    await runAttempt(cred.apiSecret, cred.apiKey, calibrated);
              } on XfApiException {
                rethrow;
              } catch (exc4) {
                lastErr = exc4;
              }
            }
          }
        }
      }
      if (recovered != null) return recovered;
      final finalStatus = extractWsHttpStatus(lastErr) ?? httpStatus;
      throw XfApiException(
        finalStatus ?? (isAuthOrHandshake ? 401 : 0),
        '讯飞 IAT 连接失败: ${sanitizeXfErrorText(exc, cred: cred)}',
        cred.name,
      );
    }
  }
}
