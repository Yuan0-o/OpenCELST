import 'dart:convert';

import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:shared_preferences/shared_preferences.dart';
import 'package:opencelst/core/ai/assistant_service.dart';
import 'package:opencelst/core/auth/auth_controller.dart';
import 'package:opencelst/core/history/exam_history_store.dart';
import 'package:opencelst/ui/screens/assistant_tab_view.dart';
import 'package:opencelst/ui/theme/celst_theme.dart';

http.StreamedResponse _json(Map<String, dynamic> body, [int code = 200]) =>
    http.StreamedResponse(
      Stream.value(utf8.encode(jsonEncode(body))),
      code,
      headers: const {'content-type': 'application/json; charset=utf-8'},
    );

http.StreamedResponse _sse(List<String> chunks) => http.StreamedResponse(
      Stream.fromIterable([
        for (final c in chunks) utf8.encode('data: ${jsonEncode({"delta": c})}\n\n'),
        utf8.encode('data: ${jsonEncode({"done": true})}\n\n'),
      ]),
      200,
      headers: const {'content-type': 'text/event-stream'},
    );

void main() {
  setUp(() => SharedPreferences.setMockInitialValues({}));

  group('assistant text helpers', () {
    test('stripAssistantActions hides complete and half-typed tags', () {
      expect(stripAssistantActions('好的\n[[open:https://a.b/c]]'), '好的');
      expect(stripAssistantActions('好的 [[goto:hi'), '好的');
      expect(stripAssistantActions('数组[0]不受影响'), '数组[0]不受影响');
    });

    test('parseAssistantActions extracts open / goto', () {
      final a = parseAssistantActions('x [[goto:history]]');
      expect(a.single.kind, 'goto');
      expect(a.single.value, 'history');
    });

    test('buildAssistantGreeting is personalised and handles empty history', () {
      final text = buildAssistantGreeting(
        name: 'Alice',
        now: DateTime(2026, 12, 28, 9),
        stats: null,
      );
      expect(text, contains('Alice'));
      expect(text, contains('早上好'));
      expect(text, contains('还没有看到你的练习记录'));
      final night = buildAssistantGreeting(
        name: '',
        now: DateTime(2026, 12, 28, 23),
      );
      expect(night, contains('同学'));
      expect(night, contains('晚上好'));
    });

    test('AssistantMessage json round trip', () {
      final m = AssistantMessage(
        id: '1',
        role: 'user',
        content: 'hi',
        createdAt: DateTime.fromMillisecondsSinceEpoch(1000),
      );
      final back = AssistantMessage.fromJson(m.toJson())!;
      expect(back.content, 'hi');
      expect(back.isUser, isTrue);
    });
  });

  group('AssistantService', () {
    test('parses SSE deltas, sends context and skips greeting', () async {
      Map<String, dynamic>? sent;
      final client = MockClient.streaming((req, body) async {
        sent = jsonDecode(await body.bytesToString()) as Map<String, dynamic>;
        return _sse(['你', '好', '呀']);
      });
      final auth = AuthController(
        apiBaseUrlProvider: () => 'https://api.opencelst.cv',
        client: client,
      );
      addTearDown(auth.dispose);
      final svc = AssistantService(auth, clientFactory: () => client);
      final out = await svc
          .streamChat(
            history: [
              AssistantMessage(
                id: 'g',
                role: 'assistant',
                content: 'greeting',
                createdAt: DateTime(2026),
                isGreeting: true,
              ),
              AssistantMessage(
                id: 'u',
                role: 'user',
                content: '你好',
                createdAt: DateTime(2026),
              ),
            ],
            context: 'CTX',
          )
          .toList();
      expect(out.join(), '你好呀');
      expect(sent!['context'], 'CTX');
      expect((sent!['messages'] as List).length, 1);
      expect(sent!.containsKey('custom'), isFalse);
    });

    test('surfaces server error events as AssistantException', () async {
      final client = MockClient.streaming((req, body) async {
        return http.StreamedResponse(
          Stream.value(utf8.encode('data: ${jsonEncode({"error": "额度不足"})}\n\n')),
          200,
        );
      });
      final auth = AuthController(
        apiBaseUrlProvider: () => 'https://api.opencelst.cv',
        client: client,
      );
      addTearDown(auth.dispose);
      final svc = AssistantService(auth, clientFactory: () => client);
      await expectLater(
        svc.streamChat(history: const [], context: '').toList(),
        throwsA(isA<AssistantException>()),
      );
    });
  });

  testWidgets(
      'AssistantTabView shows greeting, streams a reply and new chat resets',
      (tester) async {
    tester.view.physicalSize = const Size(390, 844);
    tester.view.devicePixelRatio = 1.0;
    addTearDown(tester.view.reset);

    Map<String, dynamic>? lastBody;
    final client = MockClient.streaming((req, body) async {
      if (req.url.path == '/api/auth/me') {
        return _json({
          'ok': true,
          'user': {
            'user_id': '12345678',
            'username': 'Alice',
            'avatar_initial': 'A',
            'created_at': 1760000000,
          },
        });
      }
      if (req.url.path == '/api/assistant/chat') {
        lastBody = jsonDecode(await body.bytesToString()) as Map<String, dynamic>;
        return _sse(['这是', '一段', '流式回复']);
      }
      return _json({'ok': false}, 404);
    });
    final auth = AuthController(
      apiBaseUrlProvider: () => 'https://api.opencelst.cv',
      client: client,
    );
    addTearDown(auth.dispose);
    await tester.runAsync(() => auth.refreshMe());
    expect(auth.user?.username, 'Alice');

    final history = ExamHistoryStore();
    addTearDown(history.dispose);

    await tester.pumpWidget(
      MaterialApp(
        theme: CelstColors.theme(),
        home: Scaffold(
          body: AssistantTabView(
            authController: auth,
            historyStore: history,
            service: AssistantService(auth, clientFactory: () => client),
          ),
        ),
      ),
    );
    for (var i = 0; i < 5; i++) {
      await tester.pump(const Duration(milliseconds: 50));
    }
    expect(tester.takeException(), isNull);
    expect(find.textContaining('Alice', findRichText: true), findsWidgets);
    expect(find.byKey(AssistantTabView.composerKey), findsOneWidget);

    await tester.enterText(find.byType(TextField), '你好');
    await tester.pump();
    await tester.tap(find.byKey(AssistantTabView.sendButtonKey));
    await tester.pump();
    for (var i = 0; i < 50; i++) {
      await tester.pump(const Duration(milliseconds: 50));
      if (find.byKey(AssistantTabView.stopButtonKey).evaluate().isEmpty) {
        break;
      }
    }
    expect(tester.takeException(), isNull);
    expect(find.textContaining('这是一段流式回复', findRichText: true), findsOneWidget);
    expect(lastBody, isNotNull);
    expect((lastBody!['messages'] as List).last['content'], '你好');
    expect(lastBody!['context'], contains('Alice'));
    // Send button is back (stream finished, not stuck in "stop" state).
    expect(find.byKey(AssistantTabView.stopButtonKey), findsNothing);

    // New conversation clears the transcript back to the greeting only.
    await tester.tap(find.byKey(AssistantTabView.newChatKey));
    await tester.pump(const Duration(milliseconds: 100));
    expect(find.textContaining('这是一段流式回复', findRichText: true), findsNothing);
    expect(find.textContaining('Alice', findRichText: true), findsWidgets);
  });
}
