import 'dart:async';
import 'dart:convert';

import 'package:flutter/foundation.dart';
import 'package:http/http.dart' as http;
import 'package:shared_preferences/shared_preferences.dart';

import 'cf_ip_config.dart';
import 'cf_ip_transport.dart';

typedef CfEdgeProbeFn = Future<CfProbeResult> Function(
  String ip, {
  String host,
  String path,
  Duration timeout,
});

typedef CfDomainLookupFn = Future<List<String>> Function(
  List<String> domains, {
  Duration timeout,
});

/// Manages Cloudflare preferred Anycast IP selection, benchmarking, failover,
/// and persistence for native OpenCELST platforms.
class CfIpAccelerator extends ChangeNotifier implements CfRouteResolver {
  static const String prefsKey = 'oc_cf_ip_accel_v1';
  static const Duration defaultWarmupInterval = Duration(minutes: 30);
  static const Duration failureCooldown = Duration(minutes: 5);
  static const Duration autoReprobeDebounce = Duration(seconds: 60);
  static const int maxConsecutiveFailures = 2;
  static const int maxCandidatePool = 20;
  static const int maxRankedIps = 8;
  static const int probeConcurrency = 6;

  static final CfIpAccelerator shared = CfIpAccelerator();

  final CfEdgeProbeFn _probeFn;
  final CfDomainLookupFn _domainLookupFn;
  final http.Client Function()? _httpClientFactory;
  final bool? _isSupportedOverride;
  final DateTime Function() _nowFn;

  CfIpSettings _settings = const CfIpSettings();
  bool _initialized = false;
  bool _probing = false;
  Future<CfProbeResult?>? _activeProbe;
  DateTime? _lastAutoReprobeAt;

  final Map<String, int> _failureCounts = <String, int>{};
  final Map<String, DateTime> _cooldownUntil = <String, DateTime>{};

  CfIpAccelerator({
    CfEdgeProbeFn? probeFn,
    CfDomainLookupFn? domainLookupFn,
    http.Client Function()? httpClientFactory,
    bool? isSupportedOverride,
    DateTime Function()? nowFn,
  })  : _probeFn = probeFn ?? probeCfEdgeIp,
        _domainLookupFn = domainLookupFn ?? resolveCfCandidateDomainIps,
        _httpClientFactory = httpClientFactory,
        _isSupportedOverride = isSupportedOverride,
        _nowFn = nowFn ?? DateTime.now;

  bool get isSupported => _isSupportedOverride ?? isCfIpAccelerationSupported;
  bool get initialized => _initialized;
  bool get probing => _probing;
  CfIpSettings get settings => _settings;
  bool get enabled => _settings.enabled;
  String get customIp => _settings.customIp;
  String? get selectedIp => _settings.selectedIp;
  String get selectedColo => _settings.selectedColo;
  int? get selectedLatencyMs => _settings.selectedLatencyMs;
  List<String> get rankedIps => _settings.rankedIps;

  Future<void> initialize({bool installOverrides = true}) async {
    try {
      final prefs = await SharedPreferences.getInstance();
      final raw = prefs.getString(prefsKey);
      if (raw != null && raw.trim().isNotEmpty) {
        final decoded = jsonDecode(raw);
        if (decoded is Map<String, dynamic>) {
          _settings = CfIpSettings.fromJson(decoded);
        }
      }
    } catch (_) {
      // Fall back safely to default enabled settings.
    }
    _initialized = true;
    if (installOverrides && isSupported) {
      installCfHttpOverrides(this);
    }
    notifyListeners();
  }

  Future<void> _persist() async {
    try {
      final prefs = await SharedPreferences.getInstance();
      await prefs.setString(prefsKey, jsonEncode(_settings.toJson()));
    } catch (_) {}
  }

  bool _isInCooldown(String ip, DateTime now) {
    final until = _cooldownUntil[ip];
    if (until == null) return false;
    if (now.isAfter(until) || now.isAtSameMomentAs(until)) {
      _cooldownUntil.remove(ip);
      _failureCounts.remove(ip);
      return false;
    }
    return true;
  }

  @override
  String? resolvePreferredIp(String host) {
    if (!isSupported || !_settings.enabled) return null;
    if (!CfIpValidator.shouldAccelerateHost(
      host,
      hosts: _settings.acceleratedHosts,
    )) {
      return null;
    }
    final now = _nowFn();
    if (_settings.customIp.isNotEmpty &&
        CfIpValidator.isValidIpv4(_settings.customIp) &&
        !_isInCooldown(_settings.customIp, now)) {
      return _settings.customIp;
    }
    final ordered = <String>[
      if (_settings.selectedIp != null) _settings.selectedIp!,
      ..._settings.rankedIps,
      ..._settings.remoteIps,
      ...kDefaultCfPreferredIps,
    ];
    final seen = <String>{};
    for (final ip in ordered) {
      if (!seen.add(ip)) continue;
      if (!CfIpValidator.isValidIpv4(ip)) continue;
      if (!_isInCooldown(ip, now)) {
        return ip;
      }
    }
    return null;
  }

  @override
  void reportSuccess(String ip) {
    _failureCounts.remove(ip);
    _cooldownUntil.remove(ip);
  }

  @override
  void reportFailure(String ip) {
    final now = _nowFn();
    final nextCount = (_failureCounts[ip] ?? 0) + 1;
    _failureCounts[ip] = nextCount;
    if (nextCount < maxConsecutiveFailures) return;

    _cooldownUntil[ip] = now.add(failureCooldown);
    if (_settings.selectedIp == ip) {
      String? replacement;
      for (final cand in <String>[
        ..._settings.rankedIps,
        ..._settings.remoteIps,
        ...kDefaultCfPreferredIps,
      ]) {
        if (cand == ip) continue;
        if (!CfIpValidator.isValidIpv4(cand)) continue;
        if (!_isInCooldown(cand, now)) {
          replacement = cand;
          break;
        }
      }
      _settings = _settings.copyWith(
        selectedIp: replacement,
        clearSelectedIp: replacement == null,
        selectedColo: '',
        clearSelectedLatency: true,
      );
      notifyListeners();
    }

    final lastReprobe = _lastAutoReprobeAt;
    if (_settings.enabled &&
        !_probing &&
        (lastReprobe == null ||
            now.difference(lastReprobe) >= autoReprobeDebounce)) {
      _lastAutoReprobeAt = now;
      unawaited(warmupIfNeeded(force: true));
    }
  }

  Future<void> setEnabled(bool value, {String? apiBaseUrl}) async {
    if (_settings.enabled == value) return;
    _settings = _settings.copyWith(enabled: value);
    await _persist();
    notifyListeners();
    if (value && isSupported) {
      unawaited(warmupIfNeeded(apiBaseUrl: apiBaseUrl, force: true));
    }
  }

  /// Validates and saves a manual preferred IPv4 override.
  /// Passing an empty string clears the override and resumes automatic selection.
  /// Returns `false` if [rawIp] is non-empty and not a valid IPv4 address.
  Future<bool> setCustomIp(String rawIp) async {
    final trimmed = rawIp.trim();
    if (trimmed.isNotEmpty && !CfIpValidator.isValidIpv4(trimmed)) {
      return false;
    }
    _failureCounts.remove(trimmed);
    _cooldownUntil.remove(trimmed);
    _settings = _settings.copyWith(customIp: trimmed);
    await _persist();
    notifyListeners();
    return true;
  }

  Future<CfProbeResult?> rebenchmarkNow({String? apiBaseUrl}) {
    return warmupIfNeeded(apiBaseUrl: apiBaseUrl, force: true);
  }

  Future<CfProbeResult?> warmupIfNeeded({
    String? apiBaseUrl,
    bool force = false,
  }) {
    if (!isSupported || !_settings.enabled) {
      return Future<CfProbeResult?>.value(null);
    }
    final active = _activeProbe;
    if (active != null) return active;

    final nowMs = _nowFn().millisecondsSinceEpoch;
    final lastMs = _settings.lastProbeEpochMs;
    if (!force &&
        _settings.selectedIp != null &&
        lastMs != null &&
        nowMs - lastMs < defaultWarmupInterval.inMilliseconds) {
      return Future<CfProbeResult?>.value(null);
    }

    final future = _runWarmup(apiBaseUrl: apiBaseUrl);
    _activeProbe = future;
    return future.whenComplete(() {
      if (identical(_activeProbe, future)) {
        _activeProbe = null;
      }
    });
  }

  Future<CfProbeResult?> _runWarmup({String? apiBaseUrl}) async {
    _probing = true;
    notifyListeners();
    try {
      String probeHost = 'api.opencelst.cv';
      String probePath = '/health';
      var remoteIps = _settings.remoteIps;
      var remoteDomains = _settings.remoteDomains;
      var hosts = _settings.acceleratedHosts;

      final trimmedBase = (apiBaseUrl ?? '').trim();
      if (trimmedBase.isNotEmpty) {
        final remote = await _fetchRemoteConfig(trimmedBase);
        if (remote != null) {
          if (remote.ips.isNotEmpty) remoteIps = remote.ips;
          if (remote.domains.isNotEmpty) remoteDomains = remote.domains;
          if (remote.hosts.isNotEmpty) hosts = remote.hosts;
          probeHost = remote.probeHost;
          probePath = remote.probePath;
          _settings = _settings.copyWith(
            remoteIps: remoteIps,
            remoteDomains: remoteDomains,
            acceleratedHosts: hosts,
          );
        }
      }

      final domainsToLookup = <String>[
        ...remoteDomains,
        ...kDefaultCfPreferredDomains,
      ];
      final domainSet = <String>{};
      final uniqueDomains = <String>[
        for (final d in domainsToLookup)
          if (d.trim().isNotEmpty && domainSet.add(d.trim().toLowerCase()))
            d.trim().toLowerCase(),
      ];

      List<String> resolvedIps = const <String>[];
      try {
        resolvedIps = await _domainLookupFn(
          uniqueDomains,
          timeout: const Duration(seconds: 3),
        );
      } catch (_) {
        resolvedIps = const <String>[];
      }

      final pool = <String>[];
      final seen = <String>{};
      void addCandidate(String raw) {
        final ip = raw.trim();
        if (pool.length >= maxCandidatePool) return;
        if (!CfIpValidator.isCloudflareIpv4(ip)) return;
        if (seen.add(ip)) pool.add(ip);
      }

      for (final ip in _settings.rankedIps) {
        addCandidate(ip);
      }
      for (final ip in remoteIps) {
        addCandidate(ip);
      }
      for (final ip in resolvedIps) {
        addCandidate(ip);
      }
      for (final ip in kDefaultCfPreferredIps) {
        addCandidate(ip);
      }

      final passed = <CfProbeResult>[];
      for (var i = 0; i < pool.length; i += probeConcurrency) {
        final end =
            (i + probeConcurrency < pool.length) ? i + probeConcurrency : pool.length;
        final batch = pool.sublist(i, end);
        final results = await Future.wait<CfProbeResult>(
          batch.map(
            (ip) => _probeFn(
              ip,
              host: probeHost,
              path: probePath,
              timeout: const Duration(milliseconds: 2800),
            ),
          ),
        );
        for (final r in results) {
          if (r.ok) passed.add(r);
        }
      }

      passed.sort((a, b) => a.latencyMs.compareTo(b.latencyMs));
      final nowMs = _nowFn().millisecondsSinceEpoch;
      if (passed.isEmpty) {
        _settings = _settings.copyWith(lastProbeEpochMs: nowMs);
        await _persist();
        return null;
      }

      final winner = passed.first;
      final ranked = passed
          .take(maxRankedIps)
          .map((r) => r.ip)
          .toList(growable: false);
      _failureCounts.remove(winner.ip);
      _cooldownUntil.remove(winner.ip);
      _settings = _settings.copyWith(
        selectedIp: winner.ip,
        selectedColo: winner.colo,
        selectedLatencyMs: winner.latencyMs,
        lastProbeEpochMs: nowMs,
        rankedIps: ranked,
        remoteIps: remoteIps,
        remoteDomains: remoteDomains,
        acceleratedHosts: hosts,
      );
      await _persist();
      return winner;
    } finally {
      _probing = false;
      notifyListeners();
    }
  }

  Future<_RemoteCfConfig?> _fetchRemoteConfig(String apiBaseUrl) async {
    final base = apiBaseUrl.endsWith('/')
        ? apiBaseUrl.substring(0, apiBaseUrl.length - 1)
        : apiBaseUrl;
    final uri = Uri.tryParse('$base/api/network/cf-ips');
    if (uri == null || !uri.hasScheme) return null;

    final owned = _httpClientFactory == null;
    final client = _httpClientFactory?.call() ?? http.Client();
    try {
      final resp = await client.get(uri).timeout(const Duration(seconds: 5));
      if (resp.statusCode != 200) return null;
      final decoded = jsonDecode(resp.body);
      if (decoded is! Map<String, dynamic> || decoded['ok'] != true) {
        return null;
      }
      List<String> readList(Object? raw, {bool cfIpOnly = false}) {
        if (raw is! List) return const <String>[];
        final seen = <String>{};
        final out = <String>[];
        for (final item in raw) {
          if (item is! String) continue;
          final v = item.trim();
          if (v.isEmpty || !seen.add(v)) continue;
          if (cfIpOnly && !CfIpValidator.isCloudflareIpv4(v)) continue;
          out.add(v);
        }
        return out;
      }

      final probeHost = decoded['probe_host']?.toString().trim();
      final probePath = decoded['probe_path']?.toString().trim();
      return _RemoteCfConfig(
        ips: readList(decoded['ips'], cfIpOnly: true),
        domains: readList(decoded['domains']),
        hosts: readList(decoded['hosts']),
        probeHost: (probeHost != null && probeHost.isNotEmpty)
            ? probeHost
            : 'api.opencelst.cv',
        probePath: (probePath != null && probePath.startsWith('/'))
            ? probePath
            : '/health',
      );
    } catch (_) {
      return null;
    } finally {
      if (owned) client.close();
    }
  }

  String statusSubtitle() {
    if (!_settings.enabled) return '已关闭';
    if (_probing) return '正在测速优选节点…';
    if (_settings.customIp.isNotEmpty) {
      return '自定义节点 ${_settings.customIp}';
    }
    final ip = _settings.selectedIp;
    if (ip != null && ip.isNotEmpty) {
      final ms = _settings.selectedLatencyMs;
      final colo = _settings.selectedColo;
      if (ms != null && colo.isNotEmpty) {
        return '当前 $ip（${ms}ms · $colo）';
      }
      if (ms != null) {
        return '当前 $ip（${ms}ms）';
      }
      return '当前 $ip';
    }
    return '已开启，自动优选节点';
  }
}

class _RemoteCfConfig {
  final List<String> ips;
  final List<String> domains;
  final List<String> hosts;
  final String probeHost;
  final String probePath;

  const _RemoteCfConfig({
    required this.ips,
    required this.domains,
    required this.hosts,
    required this.probeHost,
    required this.probePath,
  });
}
