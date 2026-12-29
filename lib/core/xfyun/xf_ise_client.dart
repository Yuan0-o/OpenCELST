import 'dart:async';
import 'dart:convert';
import 'dart:math' as math;
import 'dart:typed_data';

import 'package:web_socket_channel/web_socket_channel.dart';
import 'package:xml/xml.dart';

import '../audio/pcm_wav_utils.dart';
import '../auth/xf_key_pool.dart';
import '../models/exam_result.dart';
import 'xf_signer.dart';

/// Maps iFlytek phonetic symbols to readable IPA notation.
const Map<String, String> xfPhoneToIpa = {
  'aa': 'ɑː',
  'ae': 'æ',
  'ah': 'ʌ',
  'ao': 'ɔː',
  'ar': 'eə',
  'aw': 'aʊ',
  'ax': 'ə',
  'ay': 'aɪ',
  'eh': 'e',
  'er': 'ɜː',
  'ey': 'eɪ',
  'ih': 'ɪ',
  'ir': 'ɪə',
  'iy': 'iː',
  'oo': 'ɒ',
  'ow': 'əʊ',
  'oy': 'ɒɪ',
  'uh': 'ʊ',
  'uw': 'uː',
  'ur': 'ʊə',
  'ch': 'tʃ',
  'dh': 'ð',
  'hh': 'h',
  'jh': 'dʒ',
  'ng': 'ŋ',
  'sh': 'ʃ',
  'th': 'θ',
  'zh': 'ʒ',
};

/// Formats English reference text per iFlytek ISE specification:
/// - `read_word` MUST start with `\uFEFF[word]\n`
/// - `read_sentence` / `read_chapter` MUST start with `\uFEFF[content]\n`
String formatEnglishIseText(String category, String rawText) {
  var cleaned = rawText
      .replaceAll(RegExp(r'\([^)]*\)|\[[^\]]*\]'), ' ')
      .replaceAll(RegExp(r'[\(\)\[\]]'), ' ')
      .replaceAll('‘', "'")
      .replaceAll('’', "'")
      .replaceAll('“', '"')
      .replaceAll('”', '"')
      .replaceAll('—', ' - ')
      .replaceAll('–', ' - ')
      .replaceAll(RegExp(r'\s+'), ' ')
      .trim();

  if (category == 'read_word') {
    cleaned = cleaned.replaceAll(RegExp(r"[^a-zA-Z0-9.\-'\s]"), '');
    return '\uFEFF[word]\n$cleaned';
  }
  return '\uFEFF[content]\n$cleaned';
}

String buildIseStartFrame({
  required String appId,
  required String category,
  required String text,
}) {
  return jsonEncode({
    'common': {'app_id': appId},
    'business': {
      'sub': 'ise',
      'ent': 'en_vip',
      'category': category,
      'cmd': 'ssb',
      'text': formatEnglishIseText(category, text),
      'tte': 'utf-8',
      'ttp_skip': true,
      'aue': 'raw',
      'auf': 'audio/L16;rate=16000',
      'rstcd': 'utf8',
      'rst': 'entirety',
      'ise_unite': '1',
      'extra_ability': 'multi_dimension;syll_phone_err_msg',
    },
    'data': {'status': 0, 'data': ''},
  });
}

String buildIseAudioFrame(int aus, int status, List<int> pcmChunk) {
  return jsonEncode({
    'business': {'cmd': 'auw', 'aus': aus, 'aue': 'raw'},
    'data': {
      'status': status,
      'data': base64.encode(pcmChunk),
      'data_type': 1,
      'encoding': 'raw',
    },
  });
}

String describeExceptInfo(int code) {
  switch (code) {
    case 28673:
      return '未检测到朗读语音或音量过小（28673），本题计 0 分，请靠近麦克风重录';
    case 28676:
      return '检测到乱读或非目标语音（已拒识），本题计 0 分';
    case 28680:
      return '环境噪声过大，信噪比过低，建议佩戴耳麦';
    case 28689:
      return '未检测到朗读或有效音频输入（28689），本题计 0 分，请检查麦克风权限、蓝牙设备或录音音量后重试';
    case 28690:
      return '麦克风输入爆音（截幅），请将麦稍微远离嘴角';
    case 28709:
      return '环境噪声极大，信噪比过低（28709），建议在安静环境佩戴耳麦重录';
    default:
      return code == 0 ? '评测正常' : '异常代码 $code';
  }
}

/// Calibrates raw iFlytek ISE scores (0..100) to avoid slight inflation in the 75–95 band
/// while preserving 0 -> 0 and 100 -> 100 endpoints.
double calibratePartAScore100({
  required double accuracy,
  required double fluency,
  required double integrity,
  required double rawTotal,
}) {
  final base = (accuracy > 0 || fluency > 0 || integrity > 0)
      ? (accuracy * 0.55 + fluency * 0.30 + integrity * 0.15)
      : rawTotal;
  final clamped = base.clamp(0.0, 100.0);
  if (clamped <= 0) return 0.0;
  return (100.0 * math.pow(clamped / 100.0, 1.45)).clamp(0.0, 100.0);
}

/// Parses iFlytek ISE XML into a structured PartAResult (checking is_rejected & except_info first).
/// Pass [frameOffset] (in 10ms frames) when the audio sent to ISE had leading silence trimmed
/// so word timestamps stay aligned 1:1 with the untrimmed [recordingWav].
PartAResult parseIseXmlResult(
  String xmlString, {
  double fullScore = 20,
  Uint8List? recordingWav,
  int frameOffset = 0,
}) {
  final doc = XmlDocument.parse(xmlString);
  bool hasScoreAttrs(XmlElement el) =>
      el.getAttribute('accuracy_score') != null ||
      el.getAttribute('total_score') != null ||
      el.getAttribute('is_rejected') != null;

  XmlElement? pickScoredNode(Iterable<XmlElement> roots) {
    const tags = ['read_chapter', 'read_sentence', 'read_word'];
    for (final root in roots) {
      for (final tag in tags) {
        for (final el in root.findAllElements(tag)) {
          if (hasScoreAttrs(el)) return el;
        }
      }
    }
    return null;
  }

  final evalTarget = pickScoredNode(doc.findAllElements('rec_paper')) ??
      pickScoredNode([doc.rootElement]) ??
      doc.findAllElements('read_chapter').firstOrNull ??
      doc.findAllElements('read_sentence').firstOrNull ??
      doc.findAllElements('read_word').firstOrNull;
  final isRejected =
      (evalTarget?.getAttribute('is_rejected') ?? '').toLowerCase() == 'true';
  final exceptInfo =
      int.tryParse(evalTarget?.getAttribute('except_info') ?? '0') ?? 0;

  double parseAttr(XmlElement? el, String name) =>
      double.tryParse(el?.getAttribute(name) ?? '') ?? 0;

  final accuracy = parseAttr(evalTarget, 'accuracy_score').clamp(0.0, 100.0);
  final fluency = parseAttr(evalTarget, 'fluency_score').clamp(0.0, 100.0);
  final integrity = parseAttr(evalTarget, 'integrity_score').clamp(0.0, 100.0);
  var rawTotal = parseAttr(evalTarget, 'total_score').clamp(0.0, 100.0);

  if (rawTotal == 0 && (accuracy > 0 || fluency > 0)) {
    rawTotal = accuracy * 0.5 + fluency * 0.3 + integrity * 0.2;
  }

  final words = <WordEvalResult>[];
  final wordScope = evalTarget ?? doc.rootElement;
  for (final wEl in wordScope.findAllElements('word')) {
    final content = (wEl.getAttribute('content') ?? '').trim();
    if (content.isEmpty || content == 'sil' || content == 'silv' || content == 'fil') {
      continue;
    }
    final dp = int.tryParse(wEl.getAttribute('dp_message') ?? '0') ?? 0;
    if (dp == 32) {
      // Skip spurious inserted/added tokens so word indices match the reference passage.
      continue;
    }
    final wScore = parseAttr(wEl, 'total_score').clamp(0.0, 100.0);
    var beg = int.tryParse(wEl.getAttribute('beg_pos') ?? '0') ?? 0;
    var end = int.tryParse(wEl.getAttribute('end_pos') ?? '0') ?? 0;
    if (end <= beg && dp != 16) {
      int? minChildBeg;
      var maxChildEnd = 0;
      for (final tag in const ['syll', 'phone']) {
        for (final cEl in wEl.findAllElements(tag)) {
          final cb = int.tryParse(cEl.getAttribute('beg_pos') ?? '0') ?? 0;
          final ce = int.tryParse(cEl.getAttribute('end_pos') ?? '0') ?? 0;
          if (cb > 0 && (minChildBeg == null || cb < minChildBeg)) {
            minChildBeg = cb;
          }
          if (ce > maxChildEnd) maxChildEnd = ce;
        }
      }
      if (minChildBeg != null && maxChildEnd > minChildBeg) {
        beg = minChildBeg;
        end = maxChildEnd;
      }
    }

    final int finalBeg;
    final int finalEnd;
    if (dp != 16 && (end > beg || beg > 0)) {
      finalBeg = math.max(0, beg + frameOffset);
      finalEnd = math.max(finalBeg, end + frameOffset);
    } else {
      finalBeg = beg;
      finalEnd = end;
    }

    final phoneSymbols = <String>[];
    final weakPhones = <String>[];
    for (final pEl in wEl.findAllElements('phone')) {
      final pc = (pEl.getAttribute('content') ?? '').trim();
      if (pc.isEmpty || pc == 'sil' || pc == 'fil') continue;
      final mapped = xfPhoneToIpa[pc] ?? pc;
      phoneSymbols.add(mapped);
      final pdp = int.tryParse(pEl.getAttribute('dp_message') ?? '0') ?? 0;
      if (pdp != 0) weakPhones.add('/$mapped/');
    }

    final note = dp == 16
        ? '漏读：请完整朗读该词'
        : weakPhones.isNotEmpty
            ? '需关注音素：${weakPhones.take(3).join(' ')}'
            : wScore < 60
                ? '发音偏差明显，建议慢速跟读并回放对比'
                : wScore < 85
                    ? '基本准确，可进一步打磨重音与尾音'
                    : '发音饱满清晰';

    words.add(WordEvalResult(
      word: content,
      score: dp == 16 ? 0 : wScore,
      dpMessage: dp,
      begPosFrames: finalBeg,
      endPosFrames: finalEnd,
      ipaHint: phoneSymbols.isNotEmpty ? '/${phoneSymbols.join()}/' : '',
      phonemeNote: note,
    ));
  }

  final rejectedZero = isRejected ||
      exceptInfo == 28673 ||
      exceptInfo == 28676 ||
      exceptInfo == 28689;
  final effective100 = rejectedZero
      ? 0.0
      : calibratePartAScore100(
          accuracy: accuracy,
          fluency: fluency,
          integrity: integrity,
          rawTotal: rawTotal,
        );
  final score20 = ((effective100 / 100.0) * fullScore * 2).round() / 2.0;

  return PartAResult(
    score20: score20.clamp(0.0, fullScore),
    accuracy: rejectedZero ? 0 : accuracy,
    fluency: rejectedZero ? 0 : fluency,
    integrity: rejectedZero ? 0 : integrity,
    isRejected: rejectedZero,
    exceptInfo: exceptInfo,
    statusNote: rejectedZero
        ? describeExceptInfo(exceptInfo == 0 ? 28676 : exceptInfo)
        : describeExceptInfo(exceptInfo),
    words: rejectedZero ? const [] : words,
    recordingWav: recordingWav,
  );
}

class XfIseClient {
  final WebSocketChannel Function(Uri uri)? channelFactory;

  const XfIseClient({this.channelFactory});

  Future<String> _attemptOnce({
    required Uri uri,
    required String appId,
    required String keyName,
    required String category,
    required String text,
    required Uint8List preparedBytes,
    required void Function() onServerMessage,
    XfCredential? cred,
  }) async {
    final channel = (channelFactory ?? WebSocketChannel.connect)(uri);
    final completer = Completer<String>();
    // Prevent unhandled error if channel.ready throws before completer.future is awaited.
    completer.future.ignore();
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
                    json['message']?.toString() ?? 'ISE error',
                    cred: cred,
                  ),
                  keyName,
                ),
              );
            }
            return;
          }
          final data = json['data'] as Map<String, dynamic>?;
          if (data == null) return;
          final status = (data['status'] as num?)?.toInt() ?? 0;
          final b64 = data['data'] as String?;
          if (status == 2 && b64 != null && b64.isNotEmpty) {
            final xmlStr = utf8.decode(base64.decode(b64), allowMalformed: true);
            if (!completer.isCompleted) completer.complete(xmlStr);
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
          completer.completeError(StateError('讯飞 ISE 连接提前关闭，未收到最终结果'));
        }
      },
    );

    try {
      await channel.ready;
      channel.sink.add(buildIseStartFrame(
        appId: appId,
        category: category,
        text: text,
      ));
      await Future.delayed(const Duration(milliseconds: 20));

      final framer = PcmChunkFramer(chunkBytes: 3840);
      final frames = <Uint8List>[...framer.push(preparedBytes)];
      final tail = framer.flushRemainder();
      if (tail.isNotEmpty) frames.add(tail);

      for (var i = 0; i < frames.length; i++) {
        if (completer.isCompleted) break;
        final aus = i == 0 ? 1 : 2;
        channel.sink.add(buildIseAudioFrame(aus, 1, frames[i]));
        await Future.delayed(const Duration(milliseconds: 20));
      }

      if (!completer.isCompleted) {
        if (frames.isEmpty) {
          channel.sink.add(buildIseAudioFrame(1, 1, const []));
          await Future.delayed(const Duration(milliseconds: 20));
        }
        if (!completer.isCompleted) {
          channel.sink.add(buildIseAudioFrame(4, 2, const []));
        }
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

  /// Evaluates read-aloud audio directly via a short-lived server-signed WebSocket URL
  /// (zero apiKey/apiSecret ever exposed to the client).
  Future<PartAResult> evaluateReadAloudSigned({
    required Uri uri,
    required String appId,
    required String keyName,
    required String category,
    required String text,
    required Uint8List pcmBytes,
    double fullScore = 20,
    Uint8List? recordingWav,
    bool trimSilence = false,
    int frameOffset = 0,
  }) async {
    final prepared = isPcmEffectivelySilent(pcmBytes)
        ? TrimmedPcmResult(bytes: pcmBytes, leadingTrimFrames: 0)
        : normalizePcmWithOffset(pcmBytes, trimSilence: trimSilence);

    bool receivedServerMessage = false;
    String xml;
    try {
      xml = await _attemptOnce(
        uri: uri,
        appId: appId,
        keyName: keyName,
        category: category,
        text: text,
        preparedBytes: prepared.bytes,
        onServerMessage: () => receivedServerMessage = true,
      );
    } on XfApiException {
      rethrow;
    } catch (exc) {
      final httpStatus = extractWsHttpStatus(exc);
      final isAuthOrHandshake = httpStatus == 401 ||
          (!receivedServerMessage && exc is WebSocketChannelException);
      throw XfApiException(
        httpStatus ?? (isAuthOrHandshake ? 401 : 0),
        '讯飞 ISE 连接失败: ${sanitizeXfErrorText(exc)}',
        keyName,
      );
    }

    return parseIseXmlResult(
      xml,
      fullScore: fullScore,
      recordingWav: recordingWav ?? wrapPcm16kMonoAsWav(pcmBytes),
      frameOffset: frameOffset + prepared.leadingTrimFrames,
    );
  }

  Future<PartAResult> evaluateReadAloud({
    required XfCredential cred,
    required String category,
    required String text,
    required Uint8List pcmBytes,
    double fullScore = 20,
    Uint8List? recordingWav,
    bool trimSilence = false,
    int frameOffset = 0,
    Duration clockOffset = Duration.zero,
    Future<Duration?> Function()? onClockCalibrationNeeded,
  }) async {
    final prepared = isPcmEffectivelySilent(pcmBytes)
        ? TrimmedPcmResult(bytes: pcmBytes, leadingTrimFrames: 0)
        : normalizePcmWithOffset(pcmBytes, trimSilence: trimSilence);

    Future<String> runAttempt(
      String apiKey,
      String apiSecret,
      Duration activeOffset, {
      void Function()? onServerMessage,
    }) {
      final uri = buildXfSignedUri(
        host: 'ise-api.xfyun.cn',
        path: '/v2/open-ise',
        apiKey: apiKey,
        apiSecret: apiSecret,
        clockOffset: activeOffset,
      );
      return _attemptOnce(
        uri: uri,
        appId: cred.appId,
        keyName: cred.name,
        category: category,
        text: text,
        preparedBytes: prepared.bytes,
        onServerMessage: onServerMessage ?? () {},
        cred: cred,
      );
    }

    String xml;
    bool receivedServerMessage = false;
    try {
      xml = await runAttempt(
        cred.apiKey,
        cred.apiSecret,
        clockOffset,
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
            recovered = await runAttempt(cred.apiSecret, cred.apiKey, clockOffset);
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
      if (recovered == null) {
        final finalStatus = extractWsHttpStatus(lastErr) ?? httpStatus;
        throw XfApiException(
          finalStatus ?? (isAuthOrHandshake ? 401 : 0),
          '讯飞 ISE 连接失败: ${sanitizeXfErrorText(exc, cred: cred)}',
          cred.name,
        );
      }
      xml = recovered;
    }

    return parseIseXmlResult(
      xml,
      fullScore: fullScore,
      recordingWav: recordingWav ?? wrapPcm16kMonoAsWav(pcmBytes),
      frameOffset: frameOffset + prepared.leadingTrimFrames,
    );
  }
}
