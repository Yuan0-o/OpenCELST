import 'dart:convert';

import 'package:http/http.dart' as http;
import 'package:shared_preferences/shared_preferences.dart';

import '../auth/auth_http_client.dart';

/// Represents an active announcement returned by `GET /api/announcement`.
class ServerAnnouncement {
  final String id;
  final String ackKey;
  final String title;
  final String content;
  final DateTime? startsAt;
  final DateTime? endsAt;
  final DateTime? updatedAt;

  const ServerAnnouncement({
    required this.id,
    required this.ackKey,
    required this.title,
    required this.content,
    this.startsAt,
    this.endsAt,
    this.updatedAt,
  });

  static DateTime? _parseDate(Object? raw) {
    if (raw is! String) return null;
    final trimmed = raw.trim();
    if (trimmed.isEmpty) return null;
    return DateTime.tryParse(trimmed);
  }

  static ServerAnnouncement? fromJson(Map<String, dynamic> json) {
    if (json['enabled'] == false) return null;
    final title = (json['title']?.toString() ?? '').trim();
    final content = (json['content']?.toString() ?? '').trim();
    if (title.isEmpty && content.isEmpty) return null;

    final rawId = (json['id']?.toString() ?? '').trim();
    final rawAckKey = (json['ack_key']?.toString() ?? '').trim();
    final effectiveId = rawId.isNotEmpty ? rawId : rawAckKey;
    final effectiveAckKey = rawAckKey.isNotEmpty ? rawAckKey : effectiveId;
    if (effectiveAckKey.isEmpty) return null;

    return ServerAnnouncement(
      id: effectiveId,
      ackKey: effectiveAckKey,
      title: title,
      content: content,
      startsAt: _parseDate(json['starts_at']),
      endsAt: _parseDate(json['ends_at']),
      updatedAt: _parseDate(json['updated_at']),
    );
  }

  /// Returns whether this announcement is within its optional `[startsAt, endsAt]` window.
  bool isActiveAt(DateTime now) {
    if (startsAt != null && now.isBefore(startsAt!)) return false;
    if (endsAt != null && now.isAfter(endsAt!)) return false;
    return true;
  }
}

/// Fetches server announcements and tracks per-session dismissals and
/// per-day "今日不再显示" suppressions on this device.
class AnnouncementService {
  static const String hiddenTodayPrefsKey =
      'opencelst_announcement_hidden_today_v1';
  static const int maxStoredHiddenKeys = 50;

  final http.Client? _httpClient;
  final Future<SharedPreferences> Function() _prefsProvider;
  final DateTime Function() _nowProvider;
  final Map<String, String> _sessionDismissedDayByKey = <String, String>{};
  String? Function()? _authTokenProvider;
  bool Function()? _isAuthenticatedProvider;
  String? Function()? _userIdProvider;
  String _lastApiBaseUrl = '';

  void setAuthTokenProvider(String? Function() provider) {
    _authTokenProvider = provider;
  }

  void setAuthStateProviders({
    bool Function()? isAuthenticatedProvider,
    String? Function()? userIdProvider,
  }) {
    _isAuthenticatedProvider = isAuthenticatedProvider;
    _userIdProvider = userIdProvider;
  }

  String get _effectivePrefsKey {
    final uid = _userIdProvider?.call()?.trim() ?? '';
    return uid.isEmpty ? hiddenTodayPrefsKey : '${hiddenTodayPrefsKey}_$uid';
  }

  bool get _hasCloudAuth =>
      (_isAuthenticatedProvider?.call() ?? false) ||
      (_authTokenProvider?.call()?.trim().isNotEmpty ?? false);

  Map<String, String> _authHeaders({bool jsonBody = false}) {
    final tok = _authTokenProvider?.call()?.trim() ?? '';
    return <String, String>{
      if (jsonBody) 'Content-Type': 'application/json',
      if (tok.isNotEmpty) 'Authorization': 'Bearer $tok',
    };
  }

  AnnouncementService({
    http.Client? httpClient,
    Future<SharedPreferences> Function()? prefsProvider,
    DateTime Function()? nowProvider,
  })  : _httpClient = httpClient,
        _prefsProvider = prefsProvider ?? SharedPreferences.getInstance,
        _nowProvider = nowProvider ?? DateTime.now;

  DateTime now() => _nowProvider();

  static String localDayKey(DateTime dt) {
    final local = dt.toLocal();
    final m = local.month.toString().padLeft(2, '0');
    final d = local.day.toString().padLeft(2, '0');
    return '${local.year}-$m-$d';
  }

  String _todayKey() => localDayKey(_nowProvider());

  Map<String, String> _readHiddenDayMap(SharedPreferences prefs) {
    final raw = prefs.getString(_effectivePrefsKey);
    if (raw == null || raw.trim().isEmpty) return <String, String>{};
    try {
      final decoded = jsonDecode(raw);
      if (decoded is! Map) return <String, String>{};
      final result = <String, String>{};
      decoded.forEach((key, value) {
        if (key is String && value is String) {
          final cleanKey = key.trim();
          final cleanVal = value.trim();
          if (cleanKey.isNotEmpty && cleanVal.isNotEmpty) {
            result[cleanKey] = cleanVal;
          }
        }
      });
      return result;
    } catch (_) {
      return <String, String>{};
    }
  }

  Future<ServerAnnouncement?> fetchActiveAnnouncement(String apiBaseUrl) async {
    final base = apiBaseUrl.trim().replaceAll(RegExp(r'/+$'), '');
    if (base.isEmpty) return null;
    _lastApiBaseUrl = base;
    final uri = Uri.tryParse('$base/api/announcement');
    if (uri == null) return null;

    final ownsClient = _httpClient == null;
    final client = _httpClient ?? createAuthHttpClient();
    try {
      final resp = await client
          .get(uri, headers: _authHeaders())
          .timeout(const Duration(seconds: 8));
      if (resp.statusCode != 200) return null;
      final decoded = jsonDecode(resp.body);
      if (decoded is! Map<String, dynamic>) return null;
      if (decoded['ok'] != true) return null;
      final rawAnn = decoded['announcement'];
      if (rawAnn is! Map<String, dynamic>) return null;
      return ServerAnnouncement.fromJson(rawAnn);
    } catch (_) {
      return null;
    } finally {
      if (ownsClient) {
        client.close();
      }
    }
  }

  bool isDismissedInSession(String ackKey) {
    final cleanKey = ackKey.trim();
    if (cleanKey.isEmpty) return true;
    return _sessionDismissedDayByKey[cleanKey] == _todayKey();
  }

  void dismissForSession(String ackKey) {
    final cleanKey = ackKey.trim();
    if (cleanKey.isEmpty) return;
    _sessionDismissedDayByKey[cleanKey] = _todayKey();
  }

  Future<bool> isHiddenToday(String ackKey) async {
    final cleanKey = ackKey.trim();
    if (cleanKey.isEmpty) return true;
    try {
      final prefs = await _prefsProvider();
      final map = _readHiddenDayMap(prefs);
      return map[cleanKey] == _todayKey();
    } catch (_) {
      return false;
    }
  }

  Future<void> hideForToday(String ackKey) async {
    final cleanKey = ackKey.trim();
    if (cleanKey.isEmpty) return;
    final today = _todayKey();
    _sessionDismissedDayByKey[cleanKey] = today;
    try {
      final prefs = await _prefsProvider();
      final existing = _readHiddenDayMap(prefs);
      existing.removeWhere((_, day) => day != today);
      existing.remove(cleanKey);
      existing[cleanKey] = today;
      while (existing.length > maxStoredHiddenKeys) {
        existing.remove(existing.keys.first);
      }
      await prefs.setString(_effectivePrefsKey, jsonEncode(existing));
    } catch (_) {}
    final base = _lastApiBaseUrl;
    if (base.isNotEmpty && _hasCloudAuth) {
      final uri = Uri.tryParse('$base/api/announcement/ack');
      if (uri != null) {
        final ownsClient = _httpClient == null;
        final client = _httpClient ?? createAuthHttpClient();
        try {
          await client
              .post(
                uri,
                headers: _authHeaders(jsonBody: true),
                body: jsonEncode(<String, String>{'id': cleanKey}),
              )
              .timeout(const Duration(seconds: 8));
        } catch (_) {
        } finally {
          if (ownsClient) client.close();
        }
      }
    }
  }

  Future<bool> shouldSuppress(String ackKey) async {
    if (isDismissedInSession(ackKey)) return true;
    return isHiddenToday(ackKey);
  }

  Future<ServerAnnouncement?> fetchPendingAnnouncement(
    String apiBaseUrl,
  ) async {
    final ann = await fetchActiveAnnouncement(apiBaseUrl);
    if (ann == null) return null;
    if (!ann.isActiveAt(_nowProvider())) return null;
    if (await shouldSuppress(ann.ackKey)) return null;
    return ann;
  }
}
