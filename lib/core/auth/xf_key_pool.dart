import 'dart:convert';
import 'dart:math';

import 'package:crypto/crypto.dart';
import 'package:shared_preferences/shared_preferences.dart';

final RegExp _xfHex32LowerRe = RegExp(r'^[0-9a-f]{32}$');
final RegExp _xfB6432Re = RegExp(r'^[A-Za-z0-9+/=]{32}$');

/// Trims whitespace and strips a single matching pair of surrounding quotes.
String cleanXfSecretField(String raw) {
  var s = raw.trim();
  if (s.length >= 2) {
    final first = s[0];
    final last = s[s.length - 1];
    if ((first == '"' && last == '"') || (first == "'" && last == "'")) {
      s = s.substring(1, s.length - 1).trim();
    }
  }
  return s;
}

/// Detects real iFlytek APIKey (32-char lowercase hex) / APISecret (32-char Base64) pasted swapped.
bool looksLikeSwappedXfKeyPair(String apiKey, String apiSecret) {
  final k = cleanXfSecretField(apiKey);
  final s = cleanXfSecretField(apiSecret);
  if (k.length != 32 || s.length != 32) return false;
  return _xfHex32LowerRe.hasMatch(s) &&
      !_xfHex32LowerRe.hasMatch(k) &&
      _xfB6432Re.hasMatch(k);
}

/// Cleans and auto-swaps swapped (apiKey, apiSecret) pairs.
({String apiKey, String apiSecret, bool wasSwapped}) normalizeXfKeyPair(
  String apiKey,
  String apiSecret,
) {
  final k = cleanXfSecretField(apiKey);
  final s = cleanXfSecretField(apiSecret);
  if (looksLikeSwappedXfKeyPair(k, s)) {
    return (apiKey: s, apiSecret: k, wasSwapped: true);
  }
  return (apiKey: k, apiSecret: s, wasSwapped: false);
}

/// Detects 32-char iFlytek key/secret pairs that cannot be a valid (hex32 APIKey, b64 APISecret) pair.
/// Short mock strings (length != 32) return false so unit-test ordering is preserved.
bool looksLikeMalformed32XfPair(XfCredential cred) {
  final k = cred.apiKey.trim();
  final s = cred.apiSecret.trim();
  if (k.length != 32 || s.length != 32) return false;
  if (k == s) return true;
  return !_xfHex32LowerRe.hasMatch(k);
}

class XfCredential {
  final String name;
  final String appId;
  final String apiKey;
  final String apiSecret;
  final bool isLocal;

  const XfCredential({
    required this.name,
    required this.appId,
    required this.apiKey,
    required this.apiSecret,
    this.isLocal = false,
  });

  factory XfCredential.fromJson(Map<String, dynamic> j,
      {bool isLocal = false}) {
    String pick(List<String> keys) {
      for (final k in keys) {
        final v = j[k];
        if (v != null && v.toString().trim().isNotEmpty) {
          return cleanXfSecretField(v.toString());
        }
      }
      return '';
    }

    final norm = normalizeXfKeyPair(
      pick(const ['apiKey', 'apikey', 'api_key']),
      pick(const ['apiSecret', 'apisecret', 'api_secret']),
    );
    return XfCredential(
      name: (j['name'] as String? ?? 'Key').trim(),
      appId: pick(const ['appId', 'appid', 'app_id']),
      apiKey: norm.apiKey,
      apiSecret: norm.apiSecret,
      isLocal: isLocal,
    );
  }

  Map<String, dynamic> toJson() => {
        'name': name,
        'appId': appId,
        'apiKey': apiKey,
        'apiSecret': apiSecret,
      };

  String get slotKey {
    final digest =
        sha256.convert(utf8.encode('$apiKey\x00$apiSecret')).toString();
    return '$appId:${digest.substring(0, 16)}';
  }

  bool get isValid =>
      appId.isNotEmpty && apiKey.isNotEmpty && apiSecret.isNotEmpty;
}

class XfApiException implements Exception {
  final int code;
  final String message;
  final String keyName;

  const XfApiException(this.code, this.message, this.keyName);

  @override
  String toString() => '[$keyName] 讯飞接口错误($code): $message';
}

class XfKeyPool {
  static const String _envB64 = String.fromEnvironment('XF_KEY_POOL_B64');
  static const String _prefsLocalKeys = 'opencelst_local_xf_keys_v1';
  static const String _prefsCooldowns = 'opencelst_xf_cooldowns_v1';

  final List<XfCredential> _keys = [];
  final Map<String, DateTime> _cooldownUntil = {};
  int _cursor = 0;

  XfKeyPool({
    String? overrideEnvB64,
    List<XfCredential> extraKeys = const [],
    bool randomizeStart = true,
  }) {
    final rawB64 = (overrideEnvB64 ?? _envB64).replaceAll(RegExp(r'\s+'), '');
    if (rawB64.isNotEmpty) {
      try {
        final decoded = utf8.decode(base64.decode(rawB64));
        final dynamic parsed = jsonDecode(decoded);
        final List<dynamic> list = parsed is List<dynamic>
            ? parsed
            : (parsed is Map<String, dynamic> ? [parsed] : const []);
        for (final item in list) {
          if (item is! Map<String, dynamic>) continue;
          final cred = XfCredential.fromJson(item, isLocal: false);
          _normalizeAndAdd(cred);
        }
      } catch (_) {
        // Ignore malformed build-time secret so demo mode still boots.
      }
    }
    for (final k in extraKeys) {
      _normalizeAndAdd(k);
    }
    final healthyCount = _partitionHealthyFirst();
    if (randomizeStart) {
      if (healthyCount > 1) {
        _cursor = Random().nextInt(healthyCount);
      } else if (_keys.length > 1) {
        _cursor = Random().nextInt(_keys.length);
      }
    }
  }

  void _normalizeAndAdd(XfCredential cred) {
    final cleanAppId = cleanXfSecretField(cred.appId);
    final norm = normalizeXfKeyPair(cred.apiKey, cred.apiSecret);
    final normalized = XfCredential(
      name: cred.name.trim().isEmpty ? 'Key' : cred.name.trim(),
      appId: cleanAppId,
      apiKey: norm.apiKey,
      apiSecret: norm.apiSecret,
      isLocal: cred.isLocal,
    );
    if (!normalized.isValid) return;
    final duplicate = _keys.any(
      (k) =>
          k.appId == normalized.appId &&
          k.apiKey == normalized.apiKey &&
          k.apiSecret == normalized.apiSecret,
    );
    if (!duplicate) {
      _keys.add(normalized);
    }
  }

  int _partitionHealthyFirst() {
    final healthy = <XfCredential>[];
    final malformed = <XfCredential>[];
    for (final c in _keys) {
      if (looksLikeMalformed32XfPair(c)) {
        malformed.add(c);
      } else {
        healthy.add(c);
      }
    }
    _keys
      ..clear()
      ..addAll(healthy)
      ..addAll(malformed);
    return healthy.length;
  }

  bool get hasKeys => _keys.isNotEmpty;
  int get keyCount => _keys.length;
  List<XfCredential> get allKeys => List.unmodifiable(_keys);

  int get activeKeyCount {
    final now = DateTime.now();
    return _keys.where((k) {
      final until = _cooldownUntil[k.slotKey];
      return until == null || now.isAfter(until);
    }).length;
  }

  bool isCoolingDown(XfCredential cred) {
    final until = _cooldownUntil[cred.slotKey];
    return until != null && DateTime.now().isBefore(until);
  }

  Future<void> loadPersistedState() async {
    try {
      final prefs = await SharedPreferences.getInstance();
      final localJson = prefs.getString(_prefsLocalKeys);
      if (localJson != null && localJson.isNotEmpty) {
        final list = jsonDecode(localJson) as List<dynamic>;
        for (final item in list) {
          if (item is! Map<String, dynamic>) continue;
          final cred = XfCredential.fromJson(item, isLocal: true);
          _normalizeAndAdd(cred);
        }
        _partitionHealthyFirst();
      }
      final cdJson = prefs.getString(_prefsCooldowns);
      if (cdJson != null && cdJson.isNotEmpty) {
        final map = jsonDecode(cdJson) as Map<String, dynamic>;
        final now = DateTime.now();
        map.forEach((rawKey, iso) {
          final dt = DateTime.tryParse(iso.toString());
          if (dt == null || !dt.isAfter(now)) return;
          if (rawKey.contains(':')) {
            _cooldownUntil[rawKey] = dt;
          } else {
            // Map legacy appId cooldown entries onto slotKey.
            for (final k in _keys) {
              if (k.appId == rawKey) {
                _cooldownUntil[k.slotKey] = dt;
              }
            }
          }
        });
      }
    } catch (_) {
      // Safe fallback in restricted web storage contexts.
    }
  }

  Future<void> addLocalKey(XfCredential cred) async {
    final cleanAppId = cleanXfSecretField(cred.appId);
    final norm = normalizeXfKeyPair(cred.apiKey, cred.apiSecret);
    final normalized = XfCredential(
      name: cred.name.trim().isEmpty ? 'Key' : cred.name.trim(),
      appId: cleanAppId,
      apiKey: norm.apiKey,
      apiSecret: norm.apiSecret,
      isLocal: true,
    );
    if (!normalized.isValid) return;
    _keys.removeWhere((k) => k.slotKey == normalized.slotKey && k.isLocal);
    _keys.add(normalized);
    _partitionHealthyFirst();
    _cooldownUntil.remove(normalized.slotKey);
    await _saveLocalKeys();
  }

  Future<void> removeLocalKey(String appId) async {
    final removedSlots = _keys
        .where((k) => (k.appId == appId || k.slotKey == appId) && k.isLocal)
        .map((k) => k.slotKey)
        .toSet();
    _keys.removeWhere((k) => removedSlots.contains(k.slotKey) && k.isLocal);
    for (final slot in removedSlots) {
      _cooldownUntil.remove(slot);
    }
    await _saveLocalKeys();
  }

  Future<void> resetCooldowns() async {
    _cooldownUntil.clear();
    try {
      final prefs = await SharedPreferences.getInstance();
      await prefs.remove(_prefsCooldowns);
    } catch (_) {}
  }

  Future<void> _saveLocalKeys() async {
    try {
      final prefs = await SharedPreferences.getInstance();
      final locals = _keys.where((k) => k.isLocal).map((k) => k.toJson()).toList();
      await prefs.setString(_prefsLocalKeys, jsonEncode(locals));
    } catch (_) {}
  }

  Future<void> _saveCooldowns() async {
    try {
      final prefs = await SharedPreferences.getInstance();
      final map = _cooldownUntil.map((k, v) => MapEntry(k, v.toIso8601String()));
      await prefs.setString(_prefsCooldowns, jsonEncode(map));
    } catch (_) {}
  }

  XfCredential _pickFromCandidates(
    List<XfCredential> candidates, {
    DateTime? nowOverride,
  }) {
    final now = nowOverride ?? DateTime.now();
    final available = candidates.where((cred) {
      final until = _cooldownUntil[cred.slotKey];
      return until == null || now.isAfter(until);
    }).toList();
    if (available.isEmpty) {
      // All keys are cooling down; fall back to the one expiring earliest.
      final sorted = candidates.toList()
        ..sort((a, b) => (_cooldownUntil[a.slotKey] ?? now)
            .compareTo(_cooldownUntil[b.slotKey] ?? now));
      return sorted.first;
    }
    final healthyAvailable =
        available.where((c) => !looksLikeMalformed32XfPair(c)).toList();
    final pool = healthyAvailable.isNotEmpty ? healthyAvailable : available;
    final poolSlots = pool.map((c) => c.slotKey).toSet();
    final n = _keys.length;
    for (var offset = 0; offset < n; offset++) {
      final idx = (_cursor + offset) % n;
      final cred = _keys[idx];
      if (poolSlots.contains(cred.slotKey)) {
        _cursor = (idx + 1) % n;
        return cred;
      }
    }
    return pool.first;
  }

  XfCredential nextAvailable({DateTime? nowOverride}) {
    if (_keys.isEmpty) {
      throw StateError('未配置任何讯飞密钥，请通过 XF_KEY_POOL_B64 注入或在页面手动添加');
    }
    return _pickFromCandidates(_keys, nowOverride: nowOverride);
  }

  /// Marks failing credential based on iFlytek / HTTP error code.
  /// Returns true when caller should immediately fail over to next key.
  bool reportErrorAndShouldFailover(
    XfCredential cred,
    int code, {
    DateTime? nowOverride,
    bool persist = true,
  }) {
    final now = nowOverride ?? DateTime.now();
    final slot = cred.slotKey;
    bool marked = false;
    bool retryable = false;
    if (code == 11200) {
      // Total quota exhausted / unauthorized
      _cooldownUntil[slot] = now.add(const Duration(days: 365));
      marked = true;
      retryable = true;
    } else if (code == 11201) {
      // Daily limit exhausted -> cool down until tomorrow 00:05
      _cooldownUntil[slot] = DateTime(now.year, now.month, now.day + 1, 0, 5);
      marked = true;
      retryable = true;
    } else if (code == 401 || code == 403 || code == 10105 || code == 10313) {
      // Auth / signature / whitelist failure -> cool down 1h
      _cooldownUntil[slot] = now.add(const Duration(hours: 1));
      marked = true;
      retryable = true;
    } else if (code == 429 || code == 10114 || code == 11202 || code == 11203) {
      // Concurrency or QPS exceeded -> cool down 20s
      _cooldownUntil[slot] = now.add(const Duration(seconds: 20));
      marked = true;
      retryable = true;
    } else if (code == 500 || code == 502 || code == 503 || code == 504) {
      // Transient upstream error -> fail over without long cooldown
      retryable = true;
    }
    if (marked && persist) {
      _saveCooldowns();
    }
    return retryable && _keys.length > 1;
  }

  Future<T> runWithFailover<T>(
    Future<T> Function(XfCredential cred) task,
  ) async {
    if (_keys.isEmpty) {
      throw StateError('未配置任何讯飞密钥，请通过 XF_KEY_POOL_B64 注入或在页面手动添加');
    }
    final triedSlots = <String>{};
    Object? lastError;
    while (triedSlots.length < _keys.length) {
      final remaining =
          _keys.where((c) => !triedSlots.contains(c.slotKey)).toList();
      if (remaining.isEmpty) break;
      final cred = _pickFromCandidates(remaining);
      triedSlots.add(cred.slotKey);
      try {
        return await task(cred);
      } on XfApiException catch (e) {
        lastError = e;
        final canRetry = reportErrorAndShouldFailover(cred, e.code);
        if (!canRetry || triedSlots.length >= _keys.length) rethrow;
      }
    }
    throw lastError ?? StateError('密钥池执行失败');
  }
}
