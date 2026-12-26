import 'dart:convert';
import 'dart:math';

import 'package:shared_preferences/shared_preferences.dart';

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
          return v.toString().trim();
        }
      }
      return '';
    }

    return XfCredential(
      name: (j['name'] as String? ?? 'Key').trim(),
      appId: pick(const ['appId', 'appid', 'app_id']),
      apiKey: pick(const ['apiKey', 'apikey', 'api_key']),
      apiSecret: pick(const ['apiSecret', 'apisecret', 'api_secret']),
      isLocal: isLocal,
    );
  }

  Map<String, dynamic> toJson() => {
        'name': name,
        'appId': appId,
        'apiKey': apiKey,
        'apiSecret': apiSecret,
      };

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
          if (cred.isValid) _keys.add(cred);
        }
      } catch (_) {
        // Ignore malformed build-time secret so demo mode still boots.
      }
    }
    for (final k in extraKeys) {
      if (k.isValid) _keys.add(k);
    }
    if (randomizeStart && _keys.length > 1) {
      _cursor = Random().nextInt(_keys.length);
    }
  }

  bool get hasKeys => _keys.isNotEmpty;
  int get keyCount => _keys.length;
  List<XfCredential> get allKeys => List.unmodifiable(_keys);

  int get activeKeyCount {
    final now = DateTime.now();
    return _keys.where((k) {
      final until = _cooldownUntil[k.appId];
      return until == null || now.isAfter(until);
    }).length;
  }

  bool isCoolingDown(XfCredential cred) {
    final until = _cooldownUntil[cred.appId];
    return until != null && DateTime.now().isBefore(until);
  }

  Future<void> loadPersistedState() async {
    try {
      final prefs = await SharedPreferences.getInstance();
      final localJson = prefs.getString(_prefsLocalKeys);
      if (localJson != null && localJson.isNotEmpty) {
        final list = jsonDecode(localJson) as List<dynamic>;
        for (final item in list) {
          final cred =
              XfCredential.fromJson(item as Map<String, dynamic>, isLocal: true);
          if (cred.isValid && !_keys.any((k) => k.appId == cred.appId)) {
            _keys.add(cred);
          }
        }
      }
      final cdJson = prefs.getString(_prefsCooldowns);
      if (cdJson != null && cdJson.isNotEmpty) {
        final map = jsonDecode(cdJson) as Map<String, dynamic>;
        map.forEach((appId, iso) {
          final dt = DateTime.tryParse(iso.toString());
          if (dt != null && dt.isAfter(DateTime.now())) {
            _cooldownUntil[appId] = dt;
          }
        });
      }
    } catch (_) {
      // Safe fallback in restricted web storage contexts.
    }
  }

  Future<void> addLocalKey(XfCredential cred) async {
    if (!cred.isValid) return;
    _keys.removeWhere((k) => k.appId == cred.appId && k.isLocal);
    _keys.add(XfCredential(
      name: cred.name,
      appId: cred.appId,
      apiKey: cred.apiKey,
      apiSecret: cred.apiSecret,
      isLocal: true,
    ));
    _cooldownUntil.remove(cred.appId);
    await _saveLocalKeys();
  }

  Future<void> removeLocalKey(String appId) async {
    _keys.removeWhere((k) => k.appId == appId && k.isLocal);
    _cooldownUntil.remove(appId);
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

  XfCredential nextAvailable({DateTime? nowOverride}) {
    if (_keys.isEmpty) {
      throw StateError('未配置任何讯飞密钥，请通过 XF_KEY_POOL_B64 注入或在页面手动添加');
    }
    final now = nowOverride ?? DateTime.now();
    for (var i = 0; i < _keys.length; i++) {
      final idx = (_cursor + i) % _keys.length;
      final cred = _keys[idx];
      final until = _cooldownUntil[cred.appId];
      if (until == null || now.isAfter(until)) {
        _cursor = (idx + 1) % _keys.length;
        return cred;
      }
    }
    // All keys are cooling down; fall back to the one expiring earliest.
    final sorted = _keys.toList()
      ..sort((a, b) => (_cooldownUntil[a.appId] ?? now)
          .compareTo(_cooldownUntil[b.appId] ?? now));
    return sorted.first;
  }

  /// Marks failing credential based on iFlytek error code.
  /// Returns true when caller should immediately fail over to next key.
  bool reportErrorAndShouldFailover(
    XfCredential cred,
    int code, {
    DateTime? nowOverride,
    bool persist = true,
  }) {
    final now = nowOverride ?? DateTime.now();
    bool marked = false;
    if (code == 11200) {
      // Total quota exhausted / unauthorized
      _cooldownUntil[cred.appId] = now.add(const Duration(days: 365));
      marked = true;
    } else if (code == 11201) {
      // Daily limit exhausted -> cool down until tomorrow 00:05
      _cooldownUntil[cred.appId] = DateTime(now.year, now.month, now.day + 1, 0, 5);
      marked = true;
    } else if (code == 10114 || code == 11202 || code == 11203) {
      // Concurrency or QPS exceeded -> cool down 20s
      _cooldownUntil[cred.appId] = now.add(const Duration(seconds: 20));
      marked = true;
    }
    if (marked && persist) {
      _saveCooldowns();
    }
    return marked && _keys.length > 1;
  }

  Future<T> runWithFailover<T>(
    Future<T> Function(XfCredential cred) task,
  ) async {
    final maxAttempts = max(1, _keys.length);
    Object? lastError;
    for (var attempt = 0; attempt < maxAttempts; attempt++) {
      final cred = nextAvailable();
      try {
        return await task(cred);
      } on XfApiException catch (e) {
        lastError = e;
        final canRetry = reportErrorAndShouldFailover(cred, e.code);
        if (!canRetry) rethrow;
      }
    }
    throw lastError ?? StateError('密钥池执行失败');
  }
}
