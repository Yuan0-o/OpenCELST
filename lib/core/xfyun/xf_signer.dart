import 'dart:convert';

import 'package:crypto/crypto.dart';
import 'package:http_parser/http_parser.dart';

import '../auth/xf_key_pool.dart';

final RegExp _wsHttpStatusRe = RegExp(
  r'\b(?:HTTP|status(?:\s+code)?)\s*[:=]?\s*([45]\d{2})\b',
  caseSensitive: false,
);

/// Builds signed WebSocket URLs for iFlytek speech & Spark services:
/// - ISE (Speech Evaluation): host='ise-api.xfyun.cn', path='/v2/open-ise'
/// - IAT (Speech Dictation):  host='iat-api.xfyun.cn', path='/v2/iat'
/// - Spark-X2.6-4B (LLM):     OpenAI-compatible Xingchen MaaS HTTP endpoint
Uri buildXfSignedUri({
  required String host,
  required String path,
  required String apiKey,
  required String apiSecret,
  Duration clockOffset = Duration.zero,
  DateTime? nowUtcOverride,
}) {
  final cleanHost = host.trim();
  final cleanPath = path.trim();
  final cleanKey = apiKey.trim();
  final cleanSecret = apiSecret.trim();
  final calibratedNow =
      (nowUtcOverride ?? DateTime.now().toUtc()).add(clockOffset);
  final date = formatHttpDate(calibratedNow);
  final signatureOrigin = 'host: $cleanHost\ndate: $date\nGET $cleanPath HTTP/1.1';
  final hmac = Hmac(sha256, utf8.encode(cleanSecret));
  final signature =
      base64.encode(hmac.convert(utf8.encode(signatureOrigin)).bytes);
  final authOrigin = 'api_key="$cleanKey", algorithm="hmac-sha256", '
      'headers="host date request-line", signature="$signature"';

  return Uri(
    scheme: 'wss',
    host: cleanHost,
    path: cleanPath,
    queryParameters: {
      'authorization': base64.encode(utf8.encode(authOrigin)),
      'date': date,
      'host': cleanHost,
    },
  );
}

/// Extracts an HTTP 4xx/5xx status code from WebSocket handshake error text.
int? extractWsHttpStatus(Object error) {
  final m = _wsHttpStatusRe.firstMatch(error.toString());
  if (m == null) return null;
  return int.tryParse(m.group(1) ?? '');
}

/// Redacts credential secrets/keys/appIds and signed query parameters from error text.
String sanitizeXfErrorText(
  Object error, {
  XfCredential? cred,
  Iterable<XfCredential> creds = const [],
}) {
  var out = error.toString();
  final targets = <XfCredential>[
    if (cred != null) cred,
    ...creds,
  ];
  for (final c in targets) {
    for (final secret in [c.apiSecret, c.apiKey, c.appId]) {
      if (secret.isEmpty) continue;
      out = out.replaceAll(secret, '***');
      out = out.replaceAll(Uri.encodeQueryComponent(secret), '***');
    }
  }
  out = out.replaceAllMapped(
    RegExp(
      r'''([?&;\s]|^)(authorization|signature|api_key|key|token)=[^&\s"';]+''',
      caseSensitive: false,
    ),
    (m) => '${m.group(1)}${m.group(2)}=***',
  );
  out = out.replaceAll(RegExp(r'\s+'), ' ').trim();
  if (out.length > 300) {
    out = '${out.substring(0, 297)}...';
  }
  return out;
}
