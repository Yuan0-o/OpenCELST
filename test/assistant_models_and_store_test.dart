import 'dart:typed_data';

import 'package:flutter_test/flutter_test.dart';
import 'package:opencelst/core/ai/assistant_attachment.dart';
import 'package:opencelst/core/ai/assistant_service.dart';
import 'package:opencelst/core/ai/assistant_store.dart';
import 'package:shared_preferences/shared_preferences.dart';

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  setUp(() {
    SharedPreferences.setMockInitialValues({});
  });

  group('AssistantAttachment models', () {
    test('toJson/fromJson round-trip and invalid input rejection', () {
      const att = AssistantAttachment(
        id: 'ast_001',
        name: 'notes.png',
        mimeType: 'image/png',
        size: 1024,
        isImage: true,
        url: 'https://api.opencelst.cv/assets/ast_001',
        downloadUrl: 'https://api.opencelst.cv/assets/ast_001?dl=1',
      );
      final parsed = AssistantAttachment.fromJson(att.toJson());
      expect(parsed, isNotNull);
      expect(parsed!.id, 'ast_001');
      expect(parsed.name, 'notes.png');
      expect(parsed.mimeType, 'image/png');
      expect(parsed.size, 1024);
      expect(parsed.isImage, isTrue);
      expect(parsed.url, att.url);
      expect(parsed.downloadUrl, att.downloadUrl);

      expect(AssistantAttachment.fromJson(null), isNull);
      expect(AssistantAttachment.fromJson('not-a-map'), isNull);
      expect(AssistantAttachment.fromJson({'id': '   '}), isNull);

      final defaults = AssistantAttachment.fromJson({'id': 'ast_002'});
      expect(defaults, isNotNull);
      expect(defaults!.name, 'attachment');
      expect(defaults.mimeType, 'application/octet-stream');
      expect(defaults.size, 0);
      expect(defaults.isImage, isFalse);
    });

    test('AssistantAttachmentDraft and AssistantUploadHandle', () async {
      final draft = AssistantAttachmentDraft(
        localId: 'loc-1',
        name: 'photo.JPG',
        mimeType: 'IMAGE/JPEG',
        bytes: Uint8List.fromList([1, 2, 3, 4]),
      );
      expect(draft.size, 4);
      expect(draft.isImage, isTrue);
      expect(draft.isReady, isFalse);

      draft.status = AssistantAttachmentStatus.uploaded;
      expect(draft.isReady, isFalse); // uploaded object still null

      const uploaded = AssistantAttachment(
        id: 'ast_99',
        name: 'photo.JPG',
        mimeType: 'IMAGE/JPEG',
        size: 4,
        isImage: true,
        url: 'https://example.test/u',
        downloadUrl: 'https://example.test/d',
      );
      draft.uploaded = uploaded;
      expect(draft.isReady, isTrue);

      var cancelled = false;
      final handle = AssistantUploadHandle(
        future: Future.value(uploaded),
        cancel: () => cancelled = true,
      );
      expect((await handle.future).id, 'ast_99');
      handle.cancel();
      expect(cancelled, isTrue);
    });
  });

  group('AssistantMessage, Exception and CustomLlm', () {
    test('AssistantMessage copyWith, toJson/fromJson and validation', () {
      const att = AssistantAttachment(
        id: 'ast_a',
        name: 'doc.pdf',
        mimeType: 'application/pdf',
        size: 2048,
        isImage: false,
        url: 'u',
        downloadUrl: 'd',
      );
      final msg = AssistantMessage(
        id: 'm1',
        role: 'user',
        content: 'hello',
        createdAt: DateTime.fromMillisecondsSinceEpoch(1700000000000),
        attachments: const [att],
      );
      expect(msg.isUser, isTrue);

      final updated = msg.copyWith(content: 'updated', isError: true);
      expect(updated.content, 'updated');
      expect(updated.isError, isTrue);
      expect(updated.attachments.length, 1);

      final roundTrip = AssistantMessage.fromJson(updated.toJson());
      expect(roundTrip, isNotNull);
      expect(roundTrip!.id, 'm1');
      expect(roundTrip.role, 'user');
      expect(roundTrip.content, 'updated');
      expect(roundTrip.isError, isTrue);
      expect(roundTrip.attachments.single.id, 'ast_a');

      expect(AssistantMessage.fromJson(null), isNull);
      expect(AssistantMessage.fromJson({'role': 'system', 'content': 'x'}), isNull);
      expect(AssistantMessage.fromJson({'role': 'assistant', 'content': 'ok'})?.isUser, isFalse);
    });

    test('AssistantException and AssistantCustomLlm', () {
      const ex = AssistantException('network timeout');
      expect(ex.toString(), 'network timeout');

      const disabled = AssistantCustomLlm(enabled: false, baseUrl: 'https://api.example/v1');
      expect(disabled.isActive, isFalse);

      const blankUrl = AssistantCustomLlm(enabled: true, baseUrl: '   ');
      expect(blankUrl.isActive, isFalse);

      const active = AssistantCustomLlm(
        enabled: true,
        protocol: ' ',
        baseUrl: ' https://api.example/v1 ',
        apiKey: ' sk-123 ',
        model: ' gpt-test ',
      );
      expect(active.isActive, isTrue);
      final json = active.toJson();
      expect(json['protocol'], 'openai');
      expect(json['base_url'], 'https://api.example/v1');
      expect(json['api_key'], 'sk-123');
      expect(json['model'], 'gpt-test');
    });
  });

  group('AssistantConversation and AssistantStore', () {
    test('conversation persistence, auto-title, trimming and caps', () async {
      final store = AssistantStore();
      var notifications = 0;
      store.addListener(() => notifications++);

      await store.bindUser('   ');
      expect(store.loaded, isTrue);
      expect(store.userId, 'local');
      expect(store.conversations, isEmpty);
      expect(notifications, 1);

      // Conversations without user messages are never saved
      final greetingOnly = AssistantConversation(
        id: 'greet-only',
        updatedAt: DateTime.now(),
        messages: [
          AssistantMessage(
            id: 'g0',
            role: 'assistant',
            content: 'Welcome!',
            createdAt: DateTime.now(),
            isGreeting: true,
          ),
        ],
      );
      expect(greetingOnly.hasUserMessage, isFalse);
      await store.save(greetingOnly);
      expect(store.conversations, isEmpty);

      // Auto-title truncates at 18 chars + ellipsis and trims >80 messages preserving greeting
      final manyMessages = <AssistantMessage>[
        AssistantMessage(
          id: 'g1',
          role: 'assistant',
          content: 'Greeting message',
          createdAt: DateTime.fromMillisecondsSinceEpoch(1000),
          isGreeting: true,
        ),
        for (var i = 0; i < 85; i++)
          AssistantMessage(
            id: 'u-$i',
            role: i.isEven ? 'user' : 'assistant',
            content: 'This is a long user prompt number $i for testing',
            createdAt: DateTime.fromMillisecondsSinceEpoch(2000 + i),
          ),
      ];
      final longConv = AssistantConversation(
        id: 'conv-long',
        updatedAt: DateTime.now(),
        messages: manyMessages,
      );
      await store.save(longConv);
      expect(store.conversations.length, 1);
      final saved = store.conversations.first;
      expect(saved.title.length, 19);
      expect(saved.title.endsWith('…'), isTrue);
      expect(saved.messages.first.isGreeting, isTrue);
      expect(saved.messages.length, AssistantStore.maxMessages + 1);

      // Reload from SharedPreferences into a fresh store
      final reloaded = AssistantStore();
      await reloaded.bindUser('local');
      expect(reloaded.conversations.length, 1);
      expect(reloaded.conversations.first.id, 'conv-long');

      // Per-user isolation
      await reloaded.bindUser('user-42');
      expect(reloaded.userId, 'user-42');
      expect(reloaded.conversations, isEmpty);

      // Cap at 30 conversations using explicit distinct IDs
      for (var i = 0; i < 35; i++) {
        final c = AssistantConversation(
          id: 'cap-$i',
          updatedAt: DateTime.fromMillisecondsSinceEpoch(10000 + i),
          messages: [
            AssistantMessage(
              id: 'm-$i',
              role: 'user',
              content: 'Question $i',
              createdAt: DateTime.fromMillisecondsSinceEpoch(10000 + i),
            ),
          ],
        );
        await reloaded.save(c);
      }
      expect(reloaded.conversations.length, AssistantStore.maxConversations);

      final toDelete = reloaded.conversations.first.id;
      await reloaded.delete(toDelete);
      expect(reloaded.conversations.length, AssistantStore.maxConversations - 1);

      await reloaded.clearAll();
      expect(reloaded.conversations, isEmpty);
    });
  });

  group('AssistantAttachmentCache', () {
    test('stores, refreshes LRU order, removes and evicts by count/bytes', () {
      final cache = AssistantAttachmentCache(maxEntries: 2, maxTotalBytes: 10);
      cache.put('a', Uint8List.fromList([1, 2, 3, 4]));
      cache.put('b', Uint8List.fromList([5, 6, 7, 8]));
      expect(cache.length, 2);
      expect(cache.totalBytes, 8);

      // Access 'a' so 'b' becomes LRU
      expect(cache.get('a'), isNotNull);
      cache.put('c', Uint8List.fromList([9, 10, 11]));
      expect(cache.get('b'), isNull);
      expect(cache.get('a'), isNotNull);
      expect(cache.get('c'), isNotNull);

      cache.remove('a');
      expect(cache.length, 1);
      cache.clear();
      expect(cache.length, 0);
      expect(cache.totalBytes, 0);
    });
  });
}
