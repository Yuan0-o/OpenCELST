import 'dart:async';
import 'dart:convert';
import 'dart:io';

import 'cf_ip_config.dart';

bool get isCfIpAccelerationSupported => true;

HttpOverrides? _previousOverride;
bool _installed = false;

void installCfHttpOverrides(CfRouteResolver resolver, {bool force = false}) {
  final current = HttpOverrides.current;
  if (!force && current != null && current is! _CfHttpOverrides) {
    return;
  }
  if (!_installed && current is! _CfHttpOverrides) {
    _previousOverride = current;
  }
  HttpOverrides.global = _CfHttpOverrides(resolver, _previousOverride);
  _installed = true;
}

void uninstallCfHttpOverrides() {
  if (!_installed) return;
  if (HttpOverrides.current is _CfHttpOverrides) {
    HttpOverrides.global = _previousOverride;
  }
  _previousOverride = null;
  _installed = false;
}

class _CfHttpOverrides extends HttpOverrides {
  final CfRouteResolver resolver;
  final HttpOverrides? parent;

  _CfHttpOverrides(this.resolver, this.parent);

  @override
  HttpClient createHttpClient(SecurityContext? context) {
    final client = parent != null
        ? parent!.createHttpClient(context)
        : super.createHttpClient(context);
    client.connectionFactory =
        (Uri uri, String? proxyHost, int? proxyPort) async {
      // Preserve explicit HTTP/HTTPS/system proxies untouched.
      if (proxyHost != null && proxyHost.isNotEmpty) {
        return Socket.startConnect(proxyHost, proxyPort ?? 80);
      }
      final isHttps = uri.scheme.toLowerCase() == 'https';
      final port = uri.hasPort ? uri.port : (isHttps ? 443 : 80);
      if (!isHttps) {
        return Socket.startConnect(uri.host, port);
      }
      final preferredIp = resolver.resolvePreferredIp(uri.host);
      if (preferredIp == null || !CfIpValidator.isValidIpv4(preferredIp)) {
        return SecureSocket.startConnect(uri.host, port, context: context);
      }
      return _connectViaPreferredIp(
        preferredIp: preferredIp,
        sniHost: uri.host,
        port: port,
        context: context,
        resolver: resolver,
      );
    };
    return client;
  }
}

ConnectionTask<Socket> _connectViaPreferredIp({
  required String preferredIp,
  required String sniHost,
  required int port,
  required SecurityContext? context,
  required CfRouteResolver resolver,
}) {
  final completer = Completer<Socket>();
  final watch = Stopwatch()..start();
  var usingPreferred = true;
  var cancelled = false;
  Socket? activeRaw;
  SecureSocket? activeSecure;

  void onCancel() {
    cancelled = true;
    watch.stop();
    if (usingPreferred && watch.elapsedMilliseconds >= 1500) {
      resolver.reportFailure(preferredIp);
    }
    try {
      activeSecure?.destroy();
    } catch (_) {}
    try {
      activeRaw?.destroy();
    } catch (_) {}
    if (!completer.isCompleted) {
      completer.completeError(const SocketException('Connection cancelled'));
    }
  }

  unawaited(() async {
    try {
      // A preferred IP that cannot connect quickly is not preferred:
      // fail over to system DNS fast instead of making the click that
      // triggered this request wait out long connect/TLS timeouts.
      final raw = await Socket.connect(
        InternetAddress(preferredIp),
        port,
        timeout: const Duration(milliseconds: 1200),
      );
      if (cancelled) {
        raw.destroy();
        return;
      }
      activeRaw = raw;
      final secure = await SecureSocket.secure(
        raw,
        host: sniHost,
        context: context,
      ).timeout(const Duration(milliseconds: 1600));
      activeRaw = null;
      if (cancelled) {
        secure.destroy();
        return;
      }
      activeSecure = secure;
      resolver.reportSuccess(preferredIp);
      if (!completer.isCompleted) {
        completer.complete(secure);
      } else {
        secure.destroy();
      }
    } catch (_) {
      try {
        activeRaw?.destroy();
      } catch (_) {}
      activeRaw = null;
      if (cancelled) return;
      usingPreferred = false;
      resolver.reportFailure(preferredIp);
      // Transparently fall back to system DNS for this in-flight request.
      try {
        final fallback = await SecureSocket.connect(
          sniHost,
          port,
          context: context,
          timeout: const Duration(seconds: 8),
        );
        if (cancelled) {
          fallback.destroy();
          return;
        }
        activeSecure = fallback;
        if (!completer.isCompleted) {
          completer.complete(fallback);
        } else {
          fallback.destroy();
        }
      } catch (fallbackErr, st) {
        if (!completer.isCompleted) {
          completer.completeError(fallbackErr, st);
        }
      }
    } finally {
      watch.stop();
    }
  }());

  return ConnectionTask.fromSocket<Socket>(completer.future, onCancel);
}

Future<List<String>> resolveCfCandidateDomainIps(
  List<String> domains, {
  Duration timeout = const Duration(seconds: 3),
}) async {
  if (domains.isEmpty) return const <String>[];
  final lookups = domains.map((domain) async {
    final host = CfIpValidator.normalizeHost(domain);
    if (host.isEmpty) return const <String>[];
    try {
      final addrs = await InternetAddress.lookup(
        host,
        type: InternetAddressType.IPv4,
      ).timeout(timeout);
      return addrs
          .map((a) => a.address)
          .where(CfIpValidator.isCloudflareIpv4)
          .toList(growable: false);
    } catch (_) {
      return const <String>[];
    }
  }).toList(growable: false);

  final results = await Future.wait<List<String>>(lookups);
  final seen = <String>{};
  final merged = <String>[];
  for (final group in results) {
    for (final ip in group) {
      if (seen.add(ip)) {
        merged.add(ip);
      }
    }
  }
  return merged;
}

final RegExp _statusLineRe = RegExp(r'^HTTP/\d\.\d\s+(\d{3})');
final RegExp _cfRayColoRe =
    RegExp(r'^cf-ray:\s*[A-Za-z0-9]+-([A-Z]{3})\b', caseSensitive: false, multiLine: true);

Future<CfProbeResult> probeCfEdgeIp(
  String ip, {
  String host = 'api.opencelst.cv',
  String path = '/health',
  Duration timeout = const Duration(milliseconds: 2800),
}) async {
  if (!CfIpValidator.isValidIpv4(ip)) {
    return CfProbeResult.failed(ip, error: 'invalid_ip');
  }
  final watch = Stopwatch()..start();
  Socket? raw;
  SecureSocket? secure;
  try {
    raw = await Socket.connect(
      InternetAddress(ip),
      443,
      timeout: timeout,
    );
    final afterTcp = watch.elapsed;
    final tlsLeft = timeout - afterTcp;
    if (tlsLeft <= const Duration(milliseconds: 120)) {
      return CfProbeResult.failed(ip, error: 'tcp_timeout');
    }
    secure = await SecureSocket.secure(raw, host: host).timeout(tlsLeft);
    raw = null;

    secure.write(
      'GET $path HTTP/1.1\r\n'
      'Host: $host\r\n'
      'User-Agent: OpenCELST-CFProbe/1.0\r\n'
      'Connection: close\r\n\r\n',
    );
    await secure.flush().timeout(const Duration(seconds: 2));

    final readLeft = timeout - watch.elapsed;
    if (readLeft <= const Duration(milliseconds: 120)) {
      return CfProbeResult.failed(ip, error: 'tls_timeout');
    }

    final headerText = await _readResponseHeaders(secure, timeout: readLeft);
    final totalMs = watch.elapsedMilliseconds;
    final statusMatch = _statusLineRe.firstMatch(headerText);
    if (statusMatch == null) {
      return CfProbeResult.failed(ip, error: 'bad_response');
    }
    final statusCode = int.tryParse(statusMatch.group(1) ?? '') ?? 0;
    if (statusCode < 200 || statusCode >= 400) {
      return CfProbeResult.failed(ip, error: 'http_$statusCode');
    }
    final rayMatch = _cfRayColoRe.firstMatch(headerText);
    final colo = rayMatch?.group(1)?.toUpperCase() ?? '';
    return CfProbeResult(
      ip: ip,
      latencyMs: totalMs < 1 ? 1 : totalMs,
      colo: colo,
      ok: true,
    );
  } catch (e) {
    return CfProbeResult.failed(ip, error: e.runtimeType.toString());
  } finally {
    watch.stop();
    try {
      secure?.destroy();
    } catch (_) {}
    try {
      raw?.destroy();
    } catch (_) {}
  }
}

Future<String> _readResponseHeaders(
  SecureSocket socket, {
  required Duration timeout,
}) async {
  final buffer = StringBuffer();
  final completer = Completer<String>();
  StreamSubscription<List<int>>? sub;

  sub = socket.listen(
    (chunk) {
      if (completer.isCompleted) return;
      buffer.write(latin1.decode(chunk, allowInvalid: true));
      final text = buffer.toString();
      final endIdx = text.indexOf('\r\n\r\n');
      if (endIdx >= 0 || text.length >= 8192) {
        completer.complete(endIdx >= 0 ? text.substring(0, endIdx) : text);
        sub?.cancel();
      }
    },
    onError: (Object err, StackTrace st) {
      if (!completer.isCompleted) {
        completer.completeError(err, st);
      }
    },
    onDone: () {
      if (!completer.isCompleted) {
        completer.complete(buffer.toString());
      }
    },
    cancelOnError: true,
  );

  try {
    return await completer.future.timeout(timeout);
  } finally {
    await sub.cancel();
  }
}
