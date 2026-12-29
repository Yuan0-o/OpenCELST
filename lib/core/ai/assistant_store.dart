import 'dart:convert';

import 'package:flutter/foundation.dart';
import 'package:shared_preferences/shared_preferences.dart';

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
  }

  Future<void> delete(String id) async {
    _items.removeWhere((e) => e.id == id);
    await _persist();
    notifyListeners();
  }

  Future<void> clearAll() async {
    _items.clear();
    await _persist();
    notifyListeners();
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
