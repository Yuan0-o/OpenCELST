/// Pure-Dart configuration, validation, and state models for Cloudflare
/// preferred Anycast IP acceleration on native platforms.
library;

/// Official Cloudflare IPv4 Anycast CIDR blocks represented as (network, mask).
/// Source: https://www.cloudflare.com/ips-v4
const List<(int, int)> kCloudflareIpv4Ranges = <(int, int)>[
  (0xADF53000, 0xFFFFF000), // 173.245.48.0/20
  (0x6715F400, 0xFFFFFC00), // 103.21.244.0/22
  (0x6716C800, 0xFFFFFC00), // 103.22.200.0/22
  (0x671F0400, 0xFFFFFC00), // 103.31.4.0/22
  (0x8D654000, 0xFFFFC000), // 141.101.64.0/18
  (0x6CA2C000, 0xFFFFC000), // 108.162.192.0/18
  (0xBE5DF000, 0xFFFFF000), // 190.93.240.0/20
  (0xBC726000, 0xFFFFF000), // 188.114.96.0/20
  (0xC5EAF000, 0xFFFFFC00), // 197.234.240.0/22
  (0xC6298000, 0xFFFF8000), // 198.41.128.0/17
  (0xA29E0000, 0xFFFE0000), // 162.158.0.0/15
  (0x68100000, 0xFFF80000), // 104.16.0.0/13
  (0x68180000, 0xFFFC0000), // 104.24.0.0/14
  (0xAC400000, 0xFFF80000), // 172.64.0.0/13
  (0x83004800, 0xFFFFFC00), // 131.0.72.0/22
];

/// Curated diverse Cloudflare Anycast IPv4 nodes verified against api.opencelst.cv.
const List<String> kDefaultCfPreferredIps = <String>[
  '104.16.132.229',
  '104.16.133.229',
  '104.17.148.22',
  '104.17.149.22',
  '104.18.2.161',
  '104.18.3.161',
  '104.19.193.29',
  '162.159.135.42',
  '162.159.136.42',
  '162.159.137.42',
  '162.159.138.42',
  '172.64.32.10',
  '172.64.36.1',
  '198.41.214.162',
];

/// Public domains fronted by Cloudflare used as optional dynamic IP discovery sources.
const List<String> kDefaultCfPreferredDomains = <String>[
  'cf.090227.xyz',
  'icook.hk',
  'visa.cn',
  'shopify.com',
  'time.is',
];

/// First-party OpenCELST hostnames accelerated through Cloudflare preferred IPs.
const List<String> kDefaultCfAcceleratedHosts = <String>[
  'opencelst.cv',
  'app.opencelst.cv',
  'api.opencelst.cv',
  'exercise.opencelst.cv',
  'dl.opencelst.cv',
];

class CfIpValidator {
  const CfIpValidator._();

  static int? parseIpv4ToUint32(String raw) {
    if (raw.isEmpty || raw != raw.trim()) return null;
    final parts = raw.split('.');
    if (parts.length != 4) return null;
    var value = 0;
    for (final part in parts) {
      if (part.isEmpty || part.length > 3) return null;
      if (part.length > 1 && part.startsWith('0')) return null;
      for (var i = 0; i < part.length; i++) {
        final code = part.codeUnitAt(i);
        if (code < 48 || code > 57) return null;
      }
      final octet = int.tryParse(part);
      if (octet == null || octet < 0 || octet > 255) return null;
      value = (value << 8) | octet;
    }
    return value & 0xFFFFFFFF;
  }

  static bool isValidIpv4(String raw) => parseIpv4ToUint32(raw) != null;

  static bool isCloudflareIpv4(String raw) {
    final ip = parseIpv4ToUint32(raw);
    if (ip == null) return false;
    for (final range in kCloudflareIpv4Ranges) {
      if ((ip & range.$2) == range.$1) {
        return true;
      }
    }
    return false;
  }

  static String normalizeHost(String host) {
    var h = host.trim().toLowerCase();
    while (h.endsWith('.')) {
      h = h.substring(0, h.length - 1);
    }
    return h;
  }

  static bool shouldAccelerateHost(
    String host, {
    Iterable<String> hosts = kDefaultCfAcceleratedHosts,
  }) {
    final h = normalizeHost(host);
    if (h.isEmpty || h == 'localhost') return false;
    if (h.contains(':') || isValidIpv4(h)) return false;
    if (h == 'opencelst.cv' || h.endsWith('.opencelst.cv')) {
      return true;
    }
    for (final item in hosts) {
      if (normalizeHost(item) == h) return true;
    }
    return false;
  }
}

class CfProbeResult {
  final String ip;
  final int latencyMs;
  final String colo;
  final bool ok;
  final String? error;

  const CfProbeResult({
    required this.ip,
    required this.latencyMs,
    this.colo = '',
    required this.ok,
    this.error,
  });

  factory CfProbeResult.failed(String ip, {String? error}) {
    return CfProbeResult(
      ip: ip,
      latencyMs: 999999,
      ok: false,
      error: error,
    );
  }
}

abstract class CfRouteResolver {
  String? resolvePreferredIp(String host);
  void reportSuccess(String ip);
  void reportFailure(String ip);
}

class CfIpSettings {
  final bool enabled;
  final String customIp;
  final String? selectedIp;
  final String selectedColo;
  final int? selectedLatencyMs;
  final int? lastProbeEpochMs;
  final List<String> rankedIps;
  final List<String> remoteIps;
  final List<String> remoteDomains;
  final List<String> acceleratedHosts;

  const CfIpSettings({
    this.enabled = false,
    this.customIp = '',
    this.selectedIp,
    this.selectedColo = '',
    this.selectedLatencyMs,
    this.lastProbeEpochMs,
    this.rankedIps = const <String>[],
    this.remoteIps = const <String>[],
    this.remoteDomains = const <String>[],
    this.acceleratedHosts = kDefaultCfAcceleratedHosts,
  });

  CfIpSettings copyWith({
    bool? enabled,
    String? customIp,
    String? selectedIp,
    bool clearSelectedIp = false,
    String? selectedColo,
    int? selectedLatencyMs,
    bool clearSelectedLatency = false,
    int? lastProbeEpochMs,
    List<String>? rankedIps,
    List<String>? remoteIps,
    List<String>? remoteDomains,
    List<String>? acceleratedHosts,
  }) {
    return CfIpSettings(
      enabled: enabled ?? this.enabled,
      customIp: customIp ?? this.customIp,
      selectedIp: clearSelectedIp ? null : (selectedIp ?? this.selectedIp),
      selectedColo: selectedColo ?? this.selectedColo,
      selectedLatencyMs: clearSelectedLatency
          ? null
          : (selectedLatencyMs ?? this.selectedLatencyMs),
      lastProbeEpochMs: lastProbeEpochMs ?? this.lastProbeEpochMs,
      rankedIps: rankedIps ?? this.rankedIps,
      remoteIps: remoteIps ?? this.remoteIps,
      remoteDomains: remoteDomains ?? this.remoteDomains,
      acceleratedHosts: acceleratedHosts ?? this.acceleratedHosts,
    );
  }

  Map<String, Object?> toJson() {
    return <String, Object?>{
      'enabled': enabled,
      'customIp': customIp,
      'selectedIp': selectedIp,
      'selectedColo': selectedColo,
      'selectedLatencyMs': selectedLatencyMs,
      'lastProbeEpochMs': lastProbeEpochMs,
      'rankedIps': rankedIps,
      'remoteIps': remoteIps,
      'remoteDomains': remoteDomains,
      'acceleratedHosts': acceleratedHosts,
    };
  }

  factory CfIpSettings.fromJson(Map<String, dynamic> json) {
    List<String> readStringList(Object? raw, {bool cfIpOnly = false}) {
      if (raw is! List) return const <String>[];
      final out = <String>[];
      final seen = <String>{};
      for (final item in raw) {
        if (item is! String) continue;
        final val = item.trim();
        if (val.isEmpty || seen.contains(val)) continue;
        if (cfIpOnly && !CfIpValidator.isCloudflareIpv4(val)) continue;
        seen.add(val);
        out.add(val);
      }
      return out;
    }

    final rawSelected = json['selectedIp']?.toString().trim();
    final validSelected = (rawSelected != null &&
            CfIpValidator.isValidIpv4(rawSelected))
        ? rawSelected
        : null;
    final rawCustom = json['customIp']?.toString().trim() ?? '';
    final validCustom = CfIpValidator.isValidIpv4(rawCustom) ? rawCustom : '';
    final hosts = readStringList(json['acceleratedHosts']);

    return CfIpSettings(
      enabled: json['enabled'] is bool ? json['enabled'] as bool : false,
      customIp: validCustom,
      selectedIp: validSelected,
      selectedColo: json['selectedColo']?.toString().trim() ?? '',
      selectedLatencyMs: json['selectedLatencyMs'] is num
          ? (json['selectedLatencyMs'] as num).round()
          : null,
      lastProbeEpochMs: json['lastProbeEpochMs'] is num
          ? (json['lastProbeEpochMs'] as num).round()
          : null,
      rankedIps: readStringList(json['rankedIps'], cfIpOnly: true),
      remoteIps: readStringList(json['remoteIps'], cfIpOnly: true),
      remoteDomains: readStringList(json['remoteDomains']),
      acceleratedHosts: hosts.isNotEmpty ? hosts : kDefaultCfAcceleratedHosts,
    );
  }
}
