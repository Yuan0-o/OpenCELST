import 'dart:convert';

import 'package:crypto/crypto.dart';
import 'package:http_parser/http_parser.dart';

/// Builds signed WebSocket URLs for iFlytek speech & Spark services:
/// - ISE (Speech Evaluation): host='ise-api.xfyun.cn', path='/v2/open-ise'
/// - IAT (Speech Dictation):  host='iat-api.xfyun.cn', path='/v2/iat'
/// - Spark Lite (LLM):        host='spark-api.xf-yun.com', path='/v1.1/chat'
Uri buildXfSignedUri({
  required String host,
  required String path,
  required String apiKey,
  required String apiSecret,
  Duration clockOffset = Duration.zero,
  DateTime? nowUtcOverride,
}) {
  final calibratedNow = (nowUtcOverride ?? DateTime.now().toUtc()).add(clockOffset);
  final date = formatHttpDate(calibratedNow);
  final signatureOrigin = 'host: $host\ndate: $date\nGET $path HTTP/1.1';
  final hmac = Hmac(sha256, utf8.encode(apiSecret));
  final signature = base64.encode(hmac.convert(utf8.encode(signatureOrigin)).bytes);
  final authOrigin = 'api_key="$apiKey", algorithm="hmac-sha256", '
      'headers="host date request-line", signature="$signature"';

  return Uri(
    scheme: 'wss',
    host: host,
    path: path,
    queryParameters: {
      'authorization': base64.encode(utf8.encode(authOrigin)),
      'date': date,
      'host': host,
    },
  );
}
