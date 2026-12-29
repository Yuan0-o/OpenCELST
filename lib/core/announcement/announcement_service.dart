import 'dart:convert';

import 'package:http/http.dart' as http;
import 'package:shared_preferences/shared_preferences.dart';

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
}

/// Fetches server announcements and tracks which announcement `ack_key` values
/// the user has explicitly confirmed on this device.
class AnnouncementService {
  static const String confirmedKeysPrefsKey =
      'opencelst_ack_announcement_keys_v1';
  static const int maxStoredConfirmedKeys = 50;

  final http.Client? _httpClient;
  final Future<SharedPreferences> Function() _prefsProvider;

  AnnouncementService({
    http.Client? httpClient,
    Future<SharedPreferences> Function()? prefsProvider,
  })  : _httpClient = httpClient,
        _prefsProvider = prefsProvider ?? SharedPreferences.getInstance;

  Future<ServerAnnouncement?> fetchActiveAnnouncement(String apiBaseUrl) async {
    final base = apiBaseUrl.trim().replaceAll(RegExp(r'/+$'), '');
    if (base.isEmpty) return null;
    final uri = Uri.tryParse('$base/api/announcement');
    if (uri == null) return null;

    final ownsClient = _httpClient == null;
    final client = _httpClient ?? http.Client();
    try {
      final resp = await client.get(uri).timeout(const Duration(seconds: 8));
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

  Future<bool> isConfirmed(String ackKey) async {
    final cleanKey = ackKey.trim();
    if (cleanKey.isEmpty) return true;
    try {
      final prefs = await _prefsProvider();
      final list = prefs.getStringList(confirmedKeysPrefsKey) ?? const [];
      return list.contains(cleanKey);
    } catch (_) {
      return false;
    }
  }

  Future<void> markConfirmed(String ackKey) async {
    final cleanKey = ackKey.trim();
    if (cleanKey.isEmpty) return;
    try {
      final prefs = await _prefsProvider();
      final existing =
          List<String>.from(prefs.getStringList(confirmedKeysPrefsKey) ?? const []);
      existing.removeWhere((k) => k == cleanKey);
      existing.add(cleanKey);
      if (existing.length > maxStoredConfirmedKeys) {
        existing.removeRange(0, existing.length - maxStoredConfirmedKeys);
      }
      await prefs.setStringList(confirmedKeysPrefsKey, existing);
    } catch (_) {}
  }

  Future<ServerAnnouncement?> fetchPendingAnnouncement(
    String apiBaseUrl,
  ) async {
    final ann = await fetchActiveAnnouncement(apiBaseUrl);
    if (ann == null) return null;
    if (await isConfirmed(ann.ackKey)) return null;
    return ann;
  }
}
