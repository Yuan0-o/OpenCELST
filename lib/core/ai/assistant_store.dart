import 'dart:async';
import 'dart:convert';

import 'package:flutter/foundation.dart';
import 'package:shared_preferences/shared_preferences.dart';

import '../auth/auth_http_client.dart';
import 'assistant_service.dart';

class AssistantConversation {
  final String id;
  String title;
  DateTime updatedAt;
  List<AssistantMessage> messages;

  AssistantConversation({
    required this.id,
    this.title = '新对话',
    required this.updatedAt,
    List<AssistantMessage>? messages,
  }) : messages = messages ?? <AssistantMessage>[];

  bool get hasUserMessage => messages.any((m) => m.isUser);

  Map<String, dynamic> toJson() => {
        'id': id,
        'title': title,
        'ts': updatedAt.millisecondsSinceEpoch,
        'messages': [for (final m in messages) m.toJson()],
      };

  static AssistantConversation? fromJson(Object? raw) {
    if (raw is! Map) return null;
    final id = raw['id']?.toString() ?? '';
    if (id.isEmpty) return null;
    final msgs = <AssistantMessage>[];
    final list = raw['messages'];
    if (list is List) {
      for (final e in list) {
        final m = AssistantMessage.fromJson(e);
        if (m != null) msgs.add(m);
      }
    }
    return AssistantConversation(
      id: id,
      title: raw['title']?.toString() ?? '新对话',
      updatedAt: DateTime.fromMillisecondsSinceEpoch(
        (raw['ts'] as num?)?.toInt() ?? 0,
      ),
      messages: msgs,
    );
  }
}

/// Per-user conversation list persisted in SharedPreferences.
class AssistantStore extends ChangeNotifier {
  static const String _prefix = 'assistant.conversations.';
  static const int maxConversations = 30;
  static const int maxMessages = 80;

  String _userId = 'local';
  List<AssistantConversation> _items = [];
  bool _loaded = false;
  bool _syncing = false;
  final Set<String> _pushInFlight = <String>{};
  final Map<String, AssistantConversation> _pendingPush = <String, AssistantConversation>{};
  String Function()? _apiBaseUrlProvider;
  String? Function()? _authTokenProvider;
  bool Function()? _isAuthenticatedProvider;

  void attachCloudSync({
    required String Function() apiBaseUrlProvider,
    required String? Function() authTokenProvider,
    bool Function()? isAuthenticatedProvider,
  }) {
    _apiBaseUrlProvider = apiBaseUrlProvider;
    _authTokenProvider = authTokenProvider;
    _isAuthenticatedProvider = isAuthenticatedProvider;
  }

  Map<String, String> _cloudHeaders({bool jsonBody = false}) {
    final tok = _authTokenProvider?.call()?.trim() ?? '';
    return <String, String>{
      if (jsonBody) 'Content-Type': 'application/json',
      if (tok.isNotEmpty) 'Authorization': 'Bearer $tok',
    };
  }

  String _cloudBase() =>
      (_apiBaseUrlProvider?.call() ?? '').trim().replaceAll(RegExp(r'/+$'), '');

  bool get _hasCloud =>
      _cloudBase().isNotEmpty &&
      ((_isAuthenticatedProvider?.call() ?? false) ||
          (_authTokenProvider?.call()?.trim().isNotEmpty ?? false));

  static int _parseServerMs(Map raw, String msKey, String secKey) {
    final msVal = raw[msKey];
    if (msVal is num && msVal.toInt() > 0) {
      final v = msVal.toInt();
      return v >= 1000000000000 ? v : v * 1000;
    }
    final secVal = raw[secKey];
    if (secVal is num && secVal.toInt() > 0) {
      final v = secVal.toInt();
      return v >= 1000000000000 ? v : v * 1000;
    }
    return 0;
  }

  static int _totalMessageChars(List<AssistantMessage> msgs) {
    var total = 0;
    for (final m in msgs) {
      total += m.content.length;
    }
    return total;
  }

  List<AssistantConversation> get conversations => List.unmodifiable(
        _items.where((e) => e.hasUserMessage),
      );
  bool get loaded => _loaded;
  String get userId => _userId;

  String _newId() => DateTime.now().microsecondsSinceEpoch.toString();

  Future<void> bindUser(String userId) async {
    final next = userId.trim().isEmpty ? 'local' : userId.trim();
    if (_loaded && next == _userId) return;
    _userId = next;
    _items = [];
    try {
      final prefs = await SharedPreferences.getInstance();
      final raw = prefs.getString('$_prefix$_userId');
      if (raw != null && raw.isNotEmpty) {
        final data = jsonDecode(raw);
        if (data is List) {
          for (final e in data) {
            final c = AssistantConversation.fromJson(e);
            if (c != null && c.hasUserMessage) _items.add(c);
          }
        }
      }
    } catch (_) {}
    _items.sort((a, b) => b.updatedAt.compareTo(a.updatedAt));
    _loaded = true;
    notifyListeners();
    if (_hasCloud) {
      unawaited(syncFromServer());
    }
  }

  void clearInMemory() {
    _items = [];
    _loaded = false;
    _userId = 'local';
    _syncing = false;
    _pushInFlight.clear();
    _pendingPush.clear();
    notifyListeners();
  }

  Future<void> syncFromServer() async {
    if (_syncing || !_hasCloud) return;
    _syncing = true;
    final client = createAuthHttpClient();
    final toBackfill = <AssistantConversation>[];
    try {
      final resp = await client
          .get(
            Uri.parse('${_cloudBase()}/api/assistant/conversations?limit=100'),
            headers: _cloudHeaders(),
          )
          .timeout(const Duration(seconds: 10));
      if (resp.statusCode != 200) return;
      final obj = jsonDecode(utf8.decode(resp.bodyBytes));
      if (obj is! Map || obj['ok'] != true || obj['conversations'] is! List) {
        return;
      }
      final merged = <String, AssistantConversation>{
        for (final c in _items) c.id: c,
      };
      final remoteSeen = <String>{};
      final tombstoned = <String>{};
      for (final raw in obj['conversations'] as List) {
        if (raw is! Map) continue;
        final id = (raw['id'] ?? '').toString().trim();
        if (id.isEmpty) continue;
        remoteSeen.add(id);
        if (raw['deleted_at'] != null || raw['deleted_at_ms'] != null) {
          tombstoned.add(id);
          merged.remove(id);
          continue;
        }
        final remoteMs = _parseServerMs(raw, 'updated_at_ms', 'updated_at');
        final conv = AssistantConversation.fromJson({
          'id': id,
          'title': raw['title'] ?? '新对话',
          'ts': remoteMs,
          'messages': raw['messages'] ?? const [],
        });
        if (conv == null || !conv.hasUserMessage) continue;
        final existing = merged[id];
        if (existing == null) {
          merged[id] = conv;
        } else if (conv.updatedAt.isAfter(existing.updatedAt)) {
          merged[id] = conv;
        } else if (conv.updatedAt.isAtSameMomentAs(existing.updatedAt)) {
          final remoteChars = _totalMessageChars(conv.messages);
          final localChars = _totalMessageChars(existing.messages);
          if (conv.messages.length > existing.messages.length ||
              (conv.messages.length == existing.messages.length &&
                  remoteChars > localChars)) {
            merged[id] = conv;
          } else if (existing.messages.length > conv.messages.length ||
              localChars > remoteChars) {
            toBackfill.add(existing);
          }
        } else if (existing.updatedAt.isAfter(conv.updatedAt)) {
          toBackfill.add(existing);
        }
      }
      for (final local in _items) {
        if (!local.hasUserMessage) continue;
        if (!remoteSeen.contains(local.id) && !tombstoned.contains(local.id)) {
          toBackfill.add(local);
        }
      }
      _items = merged.values.toList()
        ..sort((a, b) => b.updatedAt.compareTo(a.updatedAt));
      if (_items.length > maxConversations) {
        _items = _items.sublist(0, maxConversations);
      }
      await _persist();
      notifyListeners();
    } catch (_) {
    } finally {
      client.close();
      _syncing = false;
    }
    for (final c in toBackfill) {
      unawaited(_pushConversation(c));
    }
  }

  Future<String?> uploadAttachment({
    required String filename,
    required String mimeType,
    required Uint8List bytes,
  }) async {
    if (!_hasCloud || bytes.isEmpty) return null;
    final client = createAuthHttpClient();
    try {
      final resp = await client
          .post(
            Uri.parse('${_cloudBase()}/api/assistant/sync-attachments'),
            headers: _cloudHeaders(jsonBody: true),
            body: jsonEncode(<String, dynamic>{
              'filename': filename,
              'mime_type': mimeType,
              'data_base64': base64Encode(bytes),
            }),
          )
          .timeout(const Duration(seconds: 30));
      if (resp.statusCode != 200 && resp.statusCode != 201) return null;
      final obj = jsonDecode(utf8.decode(resp.bodyBytes));
      if (obj is! Map || obj['ok'] != true || obj['attachment'] is! Map) {
        return null;
      }
      final url = (obj['attachment']['url'] ?? '').toString().trim();
      if (url.isEmpty) return null;
      return url.startsWith('http') ? url : '${_cloudBase()}$url';
    } catch (_) {
      return null;
    } finally {
      client.close();
    }
  }

  Future<Uint8List?> fetchAttachmentBytes(String urlOrPath) async {
    final raw = urlOrPath.trim();
    if (raw.isEmpty) return null;
    final fullUrl = raw.startsWith('http') ? raw : '${_cloudBase()}$raw';
    final uri = Uri.tryParse(fullUrl);
    if (uri == null) return null;
    final client = createAuthHttpClient();
    try {
      final resp = await client
          .get(uri, headers: _cloudHeaders())
          .timeout(const Duration(seconds: 30));
      if (resp.statusCode == 200 && resp.bodyBytes.isNotEmpty) {
        return resp.bodyBytes;
      }
      return null;
    } catch (_) {
      return null;
    } finally {
      client.close();
    }
  }

  Future<void> _pushConversation(AssistantConversation c) async {
    if (!_hasCloud || !c.hasUserMessage) return;
    final snapshot = AssistantConversation(
      id: c.id,
      title: c.title,
      updatedAt: c.updatedAt,
      messages: List<AssistantMessage>.from(c.messages),
    );
    if (_pushInFlight.contains(snapshot.id)) {
      _pendingPush[snapshot.id] = snapshot;
      return;
    }
    _pushInFlight.add(snapshot.id);
    var current = snapshot;
    try {
      while (true) {
        final client = createAuthHttpClient();
        try {
          await client
              .post(
                Uri.parse('${_cloudBase()}/api/assistant/conversations'),
                headers: _cloudHeaders(jsonBody: true),
                body: jsonEncode(<String, dynamic>{
                  'id': current.id,
                  'title': current.title,
                  'messages': [for (final m in current.messages) m.toJson()],
                  'updated_at': current.updatedAt.millisecondsSinceEpoch ~/ 1000,
                  'updated_at_ms': current.updatedAt.millisecondsSinceEpoch,
                }),
              )
              .timeout(const Duration(seconds: 10));
        } catch (_) {
        } finally {
          client.close();
        }
        final queued = _pendingPush.remove(snapshot.id);
        if (queued == null || !_hasCloud) break;
        current = queued;
      }
    } finally {
      _pushInFlight.remove(snapshot.id);
    }
  }

  Future<void> _deleteConversationRemote(String id) async {
    if (!_hasCloud) return;
    final client = createAuthHttpClient();
    try {
      await client
          .delete(
            Uri.parse('${_cloudBase()}/api/assistant/conversations/${Uri.encodeComponent(id)}'),
            headers: _cloudHeaders(),
          )
          .timeout(const Duration(seconds: 8));
    } catch (_) {
    } finally {
      client.close();
    }
  }

  AssistantConversation create() {
    return AssistantConversation(id: _newId(), updatedAt: DateTime.now());
  }

  Future<void> save(AssistantConversation c) async {
    if (!c.hasUserMessage) return;
    c.updatedAt = DateTime.now();
    if (c.title == '新对话') {
      for (final m in c.messages) {
        if (m.isUser) {
          final t = m.content.trim().replaceAll(RegExp(r'\s+'), ' ');
          c.title = t.length > 18 ? '${t.substring(0, 18)}…' : t;
          break;
        }
      }
    }
    if (c.messages.length > maxMessages) {
      final keep = c.messages.sublist(c.messages.length - maxMessages);
      c.messages = keep.first.isGreeting
          ? keep
          : [
              ...c.messages.where((m) => m.isGreeting).take(1),
              ...keep,
            ];
    }
    if (!_items.any((e) => e.id == c.id)) _items.insert(0, c);
    // Conversations without any user message are never stored in history.
    _items.removeWhere((e) => !e.hasUserMessage);
    _items.sort((a, b) => b.updatedAt.compareTo(a.updatedAt));
    if (_items.length > maxConversations) {
      _items = _items.sublist(0, maxConversations);
    }
    await _persist();
    notifyListeners();
    unawaited(_pushConversation(c));
  }

  Future<void> delete(String id) async {
    _items.removeWhere((e) => e.id == id);
    await _persist();
    notifyListeners();
    unawaited(_deleteConversationRemote(id));
  }

  Future<void> clearAll() async {
    final ids = [for (final c in _items) c.id];
    _items.clear();
    _pendingPush.clear();
    await _persist();
    notifyListeners();
    for (final id in ids) {
      unawaited(_deleteConversationRemote(id));
    }
  }

  Future<void> _persist() async {
    try {
      final prefs = await SharedPreferences.getInstance();
      final keep = _items.where((e) => e.hasUserMessage).toList();
      await prefs.setString(
        '$_prefix$_userId',
        jsonEncode([for (final c in keep) c.toJson()]),
      );
    } catch (_) {}
  }
}
