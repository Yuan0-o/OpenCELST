import 'dart:async';
import 'dart:convert';
import 'dart:typed_data';

import 'package:flutter/foundation.dart';
import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:shared_preferences/shared_preferences.dart';
import 'package:opencelst/core/ai/assistant_attachment.dart';
import 'package:opencelst/core/ai/assistant_chat_controller.dart';
import 'package:opencelst/core/ai/assistant_reply_parser.dart';
import 'package:opencelst/core/ai/assistant_service.dart';
import 'package:opencelst/core/ai/assistant_store.dart';
import 'package:opencelst/core/ai/local_web_search.dart';
import 'package:opencelst/core/auth/auth_controller.dart';
import 'package:opencelst/core/history/exam_history_store.dart';
import 'package:opencelst/ui/screens/assistant_tab_view.dart';
import 'package:opencelst/ui/theme/celst_theme.dart';
import 'package:opencelst/ui/widgets/assistant_attachment_preview.dart';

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

  group('AssistantReplyStreamParser', () {
    List<String> collectBubbles(List<String> chunks, {bool fallback = true}) {
      final parser = AssistantReplyStreamParser(enableFallbackSplit: fallback);
      final bubbles = <String>[''];
      void apply(List<AssistantReplyEvent> events) {
        for (final ev in events) {
          if (ev is AssistantReplySplit) {
            bubbles.add('');
          } else if (ev is AssistantReplyText) {
            bubbles[bubbles.length - 1] += ev.text;
          }
        }
      }

      for (final c in chunks) {
        apply(parser.feed(c));
      }
      apply(parser.flush());
      return bubbles.where((b) => b.isNotEmpty).toList();
    }

    test('splits explicit [[split]] across arbitrary chunk boundaries', () {
      expect(
        collectBubbles(['第一句[[sp', 'lit]]第二句[[', 'split]]第三句']),
        ['第一句', '第二句', '第三句'],
      );
    });

    test('drops leading, trailing and duplicate [[split]] markers', () {
      expect(
        collectBubbles(['[[split]]第一句[[split]]\n\n[[split]]第二句[[split]]']),
        ['第一句', '第二句'],
      );
    });

    test('preserves [[goto:...]] tags and brackets', () {
      expect(
        collectBubbles(['好的[0][[split]]带你去看看\n[[goto:history]]']),
        ['好的[0]', '带你去看看\n[[goto:history]]'],
      );
    });

    test('smart fallback splits long paragraphs while respecting code fences and headings', () {
      final longA = '这是一个足够长且自然完整的中文段落，用来说明广东高考英语听说考试模仿朗读的核心评分维度与练习方法。';
      final longB = '接下来我们再聊聊平时可以怎么安排每天十五分钟的跟读训练，帮助你稳定提高流畅度和语调。';
      expect(collectBubbles(['$longA\n\n$longB']), [longA, longB]);

      // Heading followed by list should NOT split.
      final headingList = '$longA\n\n- 第一点\n- 第二点';
      expect(collectBubbles([headingList]).length, 1);

      // Inside code fence should NOT split.
      final fenced = '$longA\n```\nline1\n\nline2\n```\n结尾';
      expect(collectBubbles([fenced]).length, 1);

      // Short single sentence stays in one bubble.
      expect(collectBubbles(['这是一段流式回复']), ['这是一段流式回复']);
    });

    test('preserves leading [[split]] when seeded from recovered bubble', () {
      final parser = AssistantReplyStreamParser(
        initialHasEmittedText: true,
        initialBubbleCount: 1,
      );
      final events = [
        ...parser.feed('[[split]]下一段内容'),
        ...parser.flush(),
      ];
      expect(events.first, isA<AssistantReplySplit>());
      expect(events.last, isA<AssistantReplyText>());
      expect((events.last as AssistantReplyText).text, '下一段内容');
    });
  });

  group('AssistantService multi-bubble & run APIs', () {
    test('merges consecutive assistant bubbles in outgoing history and parses run metadata', () async {
      Map<String, dynamic>? sent;
      final runIds = <String>[];
      final offsets = <int>[];
      var doneFired = false;
      final client = MockClient.streaming((req, body) async {
        sent = jsonDecode(await body.bytesToString()) as Map<String, dynamic>;
        return http.StreamedResponse(
          Stream.fromIterable([
            utf8.encode('data: ${jsonEncode({"run_id": "ar_123", "offset": 0})}\n\n'),
            utf8.encode('data: ${jsonEncode({"delta": "你好", "offset": 2})}\n\n'),
            utf8.encode('data: ${jsonEncode({"done": true, "offset": 2})}\n\n'),
          ]),
          200,
          headers: const {'content-type': 'text/event-stream'},
        );
      });
      final auth = AuthController(
        apiBaseUrlProvider: () => 'https://api.opencelst.cv',
        client: client,
      );
      addTearDown(auth.dispose);
      final svc = AssistantService(auth, clientFactory: () => client);
      final deltas = await svc
          .streamChat(
            history: [
              AssistantMessage(
                id: 'u1',
                role: 'user',
                content: '问题1',
                createdAt: DateTime(2026),
              ),
              AssistantMessage(
                id: 'a1',
                role: 'assistant',
                content: '第一句',
                createdAt: DateTime(2026),
                groupId: 'g1',
              ),
              AssistantMessage(
                id: 'a2',
                role: 'assistant',
                content: '第二句',
                createdAt: DateTime(2026),
                groupId: 'g1',
              ),
              AssistantMessage(
                id: 'u2',
                role: 'user',
                content: '问题2',
                createdAt: DateTime(2026),
              ),
            ],
            context: '',
            requestId: 'req_abc',
            onRunId: runIds.add,
            onOffset: offsets.add,
            onDoneEvent: () => doneFired = true,
          )
          .toList();

      expect(deltas.join(), '你好');
      expect(sent!['request_id'], 'req_abc');
      final wireMsgs = sent!['messages'] as List;
      expect(wireMsgs.length, 3);
      expect(wireMsgs[1]['role'], 'assistant');
      expect(wireMsgs[1]['content'], '第一句\n\n第二句');
      expect(runIds, ['ar_123']);
      expect(offsets, [0, 2, 2]);
      expect(doneFired, isTrue);
    });

    test('resumeRunStream, pollRun and cancelRun call expected endpoints', () async {
      final seen = <String>[];
      final client = MockClient.streaming((req, body) async {
        seen.add('${req.method} ${req.url.path}${req.url.hasQuery ? "?${req.url.query}" : ""}');
        if (req.url.path.endsWith('/stream')) {
          return http.StreamedResponse(
            Stream.fromIterable([
              utf8.encode('data: ${jsonEncode({"delta": "续传", "offset": 4})}\n\n'),
              utf8.encode('data: ${jsonEncode({"done": true, "offset": 4})}\n\n'),
            ]),
            200,
          );
        }
        if (req.url.path.endsWith('/cancel')) {
          return _json({'ok': true, 'cancelled': true});
        }
        return _json({
          'ok': true,
          'run_id': 'ar_1',
          'status': 'completed',
          'delta': '尾句',
          'offset': 6,
          'done': true,
        });
      });
      final auth = AuthController(
        apiBaseUrlProvider: () => 'https://api.opencelst.cv',
        client: client,
      );
      addTearDown(auth.dispose);
      final svc = AssistantService(auth, clientFactory: () => client);

      final resumed = await svc.resumeRunStream(runId: 'ar_1', offset: 2).toList();
      expect(resumed.join(), '续传');

      final snap = await svc.pollRun(runId: 'ar_1', offset: 4);
      expect(snap.done, isTrue);
      expect(snap.delta, '尾句');
      expect(snap.offset, 6);

      await svc.cancelRun('ar_1');
      expect(seen, [
        'GET /api/assistant/runs/ar_1/stream?offset=2',
        'GET /api/assistant/runs/ar_1?offset=4',
        'POST /api/assistant/runs/ar_1/cancel',
      ]);
    });
  });

  testWidgets('AssistantTabView renders multi-bubble replies and survives unmount/remount', (tester) async {
    tester.view.physicalSize = const Size(390, 844);
    tester.view.devicePixelRatio = 1.0;
    addTearDown(tester.view.reset);

    final sseCtl = StreamController<List<int>>();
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
        return http.StreamedResponse(sseCtl.stream, 200);
      }
      return _json({'ok': false}, 404);
    });
    final auth = AuthController(
      apiBaseUrlProvider: () => 'https://api.opencelst.cv',
      client: client,
    );
    addTearDown(auth.dispose);
    await tester.runAsync(() => auth.refreshMe());

    final store = AssistantStore();
    addTearDown(store.dispose);
    final history = ExamHistoryStore();
    addTearDown(history.dispose);
    final svc = AssistantService(auth, clientFactory: () => client);
    final controller = AssistantChatController(
      store: store,
      authController: auth,
      historyStore: history,
      serviceOverride: svc,
    );
    addTearDown(controller.dispose);

    Widget buildApp() => MaterialApp(
          theme: CelstColors.theme(),
          home: Scaffold(
            body: AssistantTabView(
              authController: auth,
              historyStore: history,
              store: store,
              controller: controller,
              service: svc,
            ),
          ),
        );

    await tester.pumpWidget(buildApp());
    for (var i = 0; i < 5; i++) {
      await tester.pump(const Duration(milliseconds: 50));
    }

    await tester.enterText(find.byType(TextField), '讲个要点');
    await tester.pump();
    await tester.tap(find.byKey(AssistantTabView.sendButtonKey));
    await tester.pump();

    sseCtl.add(utf8.encode('data: ${jsonEncode({"run_id": "ar_live", "offset": 0})}\n\n'));
    sseCtl.add(utf8.encode('data: ${jsonEncode({"delta": "第一句[[split]]", "offset": 12})}\n\n'));
    await tester.pump(const Duration(milliseconds: 60));

    // Simulate navigating away to Exam (unmounting AssistantTabView).
    await tester.pumpWidget(const MaterialApp(home: Scaffold(body: Text('考试中'))));
    await tester.pump();

    // Stream finishes while away from the assistant page.
    sseCtl.add(utf8.encode('data: ${jsonEncode({"delta": "第二句[[split]]第三句", "offset": 27})}\n\n'));
    sseCtl.add(utf8.encode('data: ${jsonEncode({"done": true, "offset": 27})}\n\n'));
    await sseCtl.close();
    for (var i = 0; i < 10; i++) {
      await tester.pump(const Duration(milliseconds: 50));
    }

    // Returning to AssistantTabView shows all 3 separate bubbles intact!
    await tester.pumpWidget(buildApp());
    for (var i = 0; i < 20; i++) {
      await tester.pump(const Duration(milliseconds: 50));
    }

    expect(find.textContaining('第一句', findRichText: true), findsOneWidget);
    expect(find.textContaining('第二句', findRichText: true), findsOneWidget);
    expect(find.textContaining('第三句', findRichText: true), findsOneWidget);
    final conv = controller.currentConversation!;
    final assistantReplies = conv.messages.where((m) => !m.isUser && !m.isGreeting).toList();
    expect(assistantReplies.length, 3);
    expect(assistantReplies.map((m) => m.groupId).toSet().length, 1);
  });

  testWidgets('AssistantChatController auto-resumes on transient drop and lets background chats finish', (tester) async {
    var resumedFrom = -1;
    final chatCtl = StreamController<List<int>>();
    final client = MockClient.streaming((req, body) async {
      if (req.url.path == '/api/auth/me') {
        return _json({
          'ok': true,
          'user': {
            'user_id': 'u-resume',
            'username': 'Alice',
            'avatar_initial': 'A',
            'created_at': 1760000000,
          },
        });
      }
      if (req.url.path == '/api/assistant/chat') {
        return http.StreamedResponse(chatCtl.stream, 200);
      }
      if (req.url.path == '/api/assistant/runs/ar_drop/stream') {
        resumedFrom = int.tryParse(req.url.queryParameters['offset'] ?? '') ?? -1;
        return http.StreamedResponse(
          Stream.fromIterable([
            utf8.encode('data: ${jsonEncode({"delta": "完整收尾", "offset": 8})}\n\n'),
            utf8.encode('data: ${jsonEncode({"done": true, "offset": 8})}\n\n'),
          ]),
          200,
        );
      }
      return _json({'ok': false}, 404);
    });
    final auth = AuthController(
      apiBaseUrlProvider: () => 'https://api.opencelst.cv',
      client: client,
    );
    addTearDown(auth.dispose);
    await tester.runAsync(() => auth.refreshMe());

    final store = AssistantStore();
    addTearDown(store.dispose);
    final svc = AssistantService(auth, clientFactory: () => client);
    final controller = AssistantChatController(
      store: store,
      authController: auth,
      serviceOverride: svc,
    );
    addTearDown(controller.dispose);
    await controller.bindUser('u-resume');

    final conv1 = store.create();
    controller.setCurrentConversation(conv1);
    await controller.sendMessage(conversation: conv1, text: '测试断线续传');

    // Emit partial reply with run_id, then drop the socket abruptly without done.
    chatCtl.add(utf8.encode('data: ${jsonEncode({"run_id": "ar_drop", "offset": 0})}\n\n'));
    chatCtl.add(utf8.encode('data: ${jsonEncode({"delta": "前半句，", "offset": 4})}\n\n'));
    await tester.pump(const Duration(milliseconds: 50));

    // Switch to a brand new conversation while conv1 is still active.
    final conv2 = store.create();
    controller.setCurrentConversation(conv2);
    expect(controller.isStreaming(conv1.id), isTrue);

    // Drop conv1's socket; controller must automatically reconnect & finish conv1!
    await chatCtl.close();
    await tester.pump(const Duration(milliseconds: 900));
    for (var i = 0; i < 10; i++) {
      await tester.pump(const Duration(milliseconds: 60));
    }

    expect(resumedFrom, 4);
    expect(controller.isStreaming(conv1.id), isFalse);
    final reply = conv1.messages.last.content;
    expect(reply, '前半句，完整收尾');
    expect(reply, isNot(contains('已中断')));
    expect(store.conversations.any((c) => c.id == conv1.id), isTrue);
  });

  test('Local attachment extraction and direct BYOK streaming bypass VPS', () async {
    final att = AssistantAttachment.localOnly(
      id: 'att_1',
      name: 'notes.md',
      mimeType: 'text/markdown',
      bytes: Uint8List.fromList(utf8.encode('Local study notes')),
    );
    expect(att.isLocalOnly, isTrue);
    expect(att.localTextContext, contains('Local study notes'));

    final imgAtt = AssistantAttachment.localOnly(
      id: 'att_2',
      name: 'photo.png',
      mimeType: 'image/png',
      bytes: Uint8List.fromList([137, 80, 78, 71]),
    );
    expect(imgAtt.localTextContext, contains('图片附件'));

    final seenHosts = <String>[];
    String? sentPayload;
    final client = MockClient.streaming((req, body) async {
      seenHosts.add('${req.method} ${req.url.host}${req.url.path}');
      if (req.url.host == 'byok.example.com' && req.url.path == '/v1/chat/completions') {
        sentPayload = await body.bytesToString();
        return http.StreamedResponse(
          Stream.fromIterable([
            utf8.encode('data: ${jsonEncode({"choices": [{"delta": {"content": "<think>secret</think>直连回复"}}]})}\n\n'),
            utf8.encode('data: [DONE]\n\n'),
          ]),
          200,
          headers: const {'content-type': 'text/event-stream'},
        );
      }
      return _json({'ok': false}, 404);
    });
    final auth = AuthController(
      apiBaseUrlProvider: () => 'https://api.opencelst.cv',
      client: client,
    );
    addTearDown(auth.dispose);
    final svc = AssistantService(auth, clientFactory: () => client);
    final chunks = await svc
        .streamChat(
          history: [
            AssistantMessage(
              id: 'u1',
              role: 'user',
              content: '总结笔记',
              createdAt: DateTime.now(),
              attachments: [att],
            ),
          ],
          context: '用户昵称：Bob',
          custom: const AssistantCustomLlm(
            enabled: true,
            protocol: 'openai',
            baseUrl: 'https://byok.example.com/v1',
            apiKey: 'sk-byok',
            model: 'gpt-4o-mini',
          ),
        )
        .toList();

    expect(chunks.join(), '直连回复');
    expect(seenHosts, ['POST byok.example.com/v1/chat/completions']);
    expect(sentPayload, contains('Local study notes'));
  });

  test('local web search parses Bing RSS, decodes redirects, and formats context', () async {
    expect(shouldSilentSearch('你好呀'), isFalse);
    expect(shouldSilentSearch('帮我搜一下2026高考英语听说时间'), isTrue);
    expect(extractSearchQuery('请帮我搜一下 广东高考英语听说考试时间吧'), '广东高考英语听说考试时间');

    final realUrl = base64Url.encode(utf8.encode('https://eea.gd.gov.cn/notice')).replaceAll('=', '');
    final rssXml = '''
<?xml version="1.0" encoding="utf-8"?>
<rss version="2.0"><channel>
  <item>
    <title>广东考试院公告</title>
    <link>https://www.bing.com/ck/a?!&amp;&amp;u=a1$realUrl</link>
    <description><![CDATA[<b>2026</b> 听说考试安排已发布。]]></description>
  </item>
  <item>
    <title>占位域名</title>
    <link>https://example.com/ignored</link>
    <description>Should be skipped</description>
  </item>
</channel></rss>
''';
    final parsed = parseBingRss(rssXml, maxResults: 5);
    expect(parsed.length, 1);
    expect(parsed.single['url'], 'https://eea.gd.gov.cn/notice');
    expect(parsed.single['title'], '广东考试院公告');
    expect(parsed.single['snippet'], '2026 听说考试安排已发布。');

    final mockClient = MockClient((req) async {
      expect(req.url.host, anyOf('cn.bing.com', 'www.bing.com'));
      return http.Response.bytes(
        utf8.encode(rssXml),
        200,
        headers: const {'content-type': 'application/rss+xml; charset=utf-8'},
      );
    });
    final ctx = await buildLocalSearchContext(
      '帮我搜一下广东高考英语听说考试时间',
      client: mockClient,
    );
    expect(ctx, isNotNull);
    expect(ctx, contains('[网页实时检索结果（关键词：广东高考英语听说考试时间）]'));
    expect(ctx, contains('https://eea.gd.gov.cn/notice'));
    expect(ctx, isNot(contains('example.com')));
  });

  test('Server-uploaded attachments send IDs without duplicate inline text and BYOK forwards real multimodal images', () async {
    AssistantAttachmentCache.instance.clear();
    final pngBytes = Uint8List.fromList([
      0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a,
      0x00, 0x00, 0x00, 0x0d, 0x49, 0x48, 0x44, 0x52,
    ]);
    const srvImg = AssistantAttachment(
      id: 'ast_11111111111111111111111111111111',
      name: 'q.png',
      mimeType: 'image/png',
      size: 16,
      isImage: true,
      url: '/api/assistant/attachments/ast_11111111111111111111111111111111',
      downloadUrl: '/api/assistant/attachments/ast_11111111111111111111111111111111?download=1',
    );
    const srvTxt = AssistantAttachment(
      id: 'ast_22222222222222222222222222222222',
      name: 'note.txt',
      mimeType: 'text/plain',
      size: 5,
      isImage: false,
      url: '/api/assistant/attachments/ast_22222222222222222222222222222222',
      downloadUrl: '/api/assistant/attachments/ast_22222222222222222222222222222222?download=1',
    );

    // 1) VPS built-in path preserves per-message attachment IDs and does not duplicate inline_attachments
    Map<String, dynamic>? vpsBody;
    final vpsClient = MockClient.streaming((req, body) async {
      vpsBody = jsonDecode(await body.bytesToString()) as Map<String, dynamic>;
      return _sse(['收到']);
    });
    final vpsAuth = AuthController(
      apiBaseUrlProvider: () => 'https://api.opencelst.cv',
      client: vpsClient,
    );
    addTearDown(vpsAuth.dispose);
    final vpsSvc = AssistantService(vpsAuth, clientFactory: () => vpsClient);
    await vpsSvc.streamChat(
      history: [
        AssistantMessage(
          id: 'u1',
          role: 'user',
          content: '帮我分析',
          createdAt: DateTime.now(),
          attachments: const [srvImg, srvTxt],
        ),
      ],
      context: '',
      attachmentIds: const [
        'ast_11111111111111111111111111111111',
        'ast_22222222222222222222222222222222',
      ],
    ).toList();
    expect(vpsBody!['attachments'], [srvImg.id, srvTxt.id]);
    expect((vpsBody!['messages'] as List).single['attachments'], [srvImg.id, srvTxt.id]);
    expect(vpsBody!.containsKey('inline_attachments'), isFalse);

    // 2) Direct BYOK OpenAI / Anthropic / Gemini forward real image base64 (cached + fetched)
    AssistantAttachmentCache.instance.put(srvImg.id, pngBytes);
    final capturedByProto = <String, Map<String, dynamic>>{};
    final byokClient = MockClient.streaming((req, body) async {
      final raw = await body.bytesToString();
      if (req.url.path.endsWith('/chat/completions')) {
        capturedByProto['openai'] = jsonDecode(raw) as Map<String, dynamic>;
      } else if (req.url.path.endsWith('/messages')) {
        capturedByProto['anthropic'] = jsonDecode(raw) as Map<String, dynamic>;
      } else if (req.url.path.contains(':streamGenerateContent')) {
        capturedByProto['gemini'] = jsonDecode(raw) as Map<String, dynamic>;
      }
      return http.StreamedResponse(
        Stream.value(utf8.encode('data: [DONE]\n\n')),
        200,
        headers: const {'content-type': 'text/event-stream'},
      );
    });
    final byokAuth = AuthController(
      apiBaseUrlProvider: () => 'https://api.opencelst.cv',
      client: byokClient,
    );
    addTearDown(byokAuth.dispose);
    final byokSvc = AssistantService(byokAuth, clientFactory: () => byokClient);
    final imgHistory = [
      AssistantMessage(
        id: 'u-img',
        role: 'user',
        content: '这是什么图',
        createdAt: DateTime.now(),
        attachments: const [srvImg],
      ),
    ];
    for (final proto in const ['openai', 'anthropic', 'gemini']) {
      await byokSvc.streamChat(
        history: imgHistory,
        context: '',
        custom: AssistantCustomLlm(
          enabled: true,
          protocol: proto,
          baseUrl: 'https://byok.example.com/v1',
          apiKey: 'sk-test',
          model: 'test-vision',
        ),
      ).toList();
    }
    final expectedB64 = base64Encode(pngBytes);
    final oaiContent = ((capturedByProto['openai']!['messages'] as List)[1] as Map)['content'] as List;
    expect((oaiContent[1] as Map)['type'], 'image_url');
    expect(((oaiContent[1] as Map)['image_url'] as Map)['url'], 'data:image/png;base64,$expectedB64');

    final antContent = ((capturedByProto['anthropic']!['messages'] as List)[0] as Map)['content'] as List;
    expect((antContent[0] as Map)['type'], 'image');
    expect(((antContent[0] as Map)['source'] as Map)['data'], expectedB64);

    final gemParts = ((capturedByProto['gemini']!['contents'] as List)[0] as Map)['parts'] as List;
    expect(((gemParts[1] as Map)['inlineData'] as Map)['data'], expectedB64);
    AssistantAttachmentCache.instance.clear();
  });

  testWidgets('Attachment preview handles cached image and legacy empty-URL attachment without 404', (tester) async {
    AssistantAttachmentCache.instance.clear();
    const legacyImg = AssistantAttachment(
      id: 'local_att_old',
      name: 'old.png',
      mimeType: 'image/png',
      size: 120,
      isImage: true,
      url: '',
      downloadUrl: '',
    );

    await tester.pumpWidget(
      MaterialApp(
        theme: CelstColors.theme(),
        home: Scaffold(
          body: Builder(
            builder: (ctx) => ElevatedButton(
              onPressed: () => showAssistantAttachmentPreview(
                ctx,
                attachment: legacyImg,
                apiBaseUrl: 'https://api.opencelst.cv',
                authToken: 'tok',
              ),
              child: const Text('Open'),
            ),
          ),
        ),
      ),
    );
    await tester.tap(find.text('Open'));
    await tester.pumpAndSettle();
    expect(find.text('该历史附件未上传到云端，暂无法在线预览'), findsOneWidget);
    expect(find.textContaining('HTTP 404'), findsNothing);
    await tester.tap(find.text('关闭'));
    await tester.pumpAndSettle();

    // Legacy local text attachment falls back to localTextContext rendered as UTF-8
    const legacyTxt = AssistantAttachment(
      id: 'local_txt_old',
      name: 'notes.txt',
      mimeType: 'text/plain',
      size: 20,
      isImage: false,
      url: '',
      downloadUrl: '',
      localTextContext: '中文预览内容测试',
    );
    await tester.pumpWidget(
      MaterialApp(
        theme: CelstColors.theme(),
        home: Scaffold(
          body: Builder(
            builder: (ctx) => ElevatedButton(
              onPressed: () => showAssistantAttachmentPreview(
                ctx,
                attachment: legacyTxt,
                apiBaseUrl: 'https://api.opencelst.cv',
                authToken: 'tok',
              ),
              child: const Text('OpenTxt'),
            ),
          ),
        ),
      ),
    );
    await tester.tap(find.text('OpenTxt'));
    await tester.pumpAndSettle();
    expect(find.textContaining('中文预览内容测试'), findsOneWidget);
  });

  group('AssistantTabView Enter / Shift+Enter behavior', () {
    test('isMobileEnterPlatform classifies mobile vs desktop targets', () {
      expect(AssistantTabView.isMobileEnterPlatform(TargetPlatform.android), isTrue);
      expect(AssistantTabView.isMobileEnterPlatform(TargetPlatform.iOS), isTrue);
      expect(AssistantTabView.isMobileEnterPlatform(TargetPlatform.windows), isFalse);
      expect(AssistantTabView.isMobileEnterPlatform(TargetPlatform.macOS), isFalse);
      expect(AssistantTabView.isMobileEnterPlatform(TargetPlatform.linux), isFalse);
    });

    testWidgets('desktop sends on Enter and inserts newline on Shift+Enter', (tester) async {
      debugDefaultTargetPlatformOverride = TargetPlatform.windows;
      try {
        tester.view.physicalSize = const Size(1280, 800);
        tester.view.devicePixelRatio = 1.0;
        addTearDown(tester.view.reset);

        final sentTexts = <String>[];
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
            final payload = jsonDecode(await body.bytesToString()) as Map<String, dynamic>;
            final msgs = payload['messages'] as List;
            sentTexts.add((msgs.last as Map)['content'].toString());
            return _sse(['收到']);
          }
          return _json({'ok': false}, 404);
        });
        final auth = AuthController(
          apiBaseUrlProvider: () => 'https://api.opencelst.cv',
          client: client,
        );
        addTearDown(auth.dispose);
        await tester.runAsync(() => auth.refreshMe());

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

        final fieldFinder = find.byType(TextField);
        await tester.tap(fieldFinder);
        await tester.pump();

        // Shift+Enter must NOT send
        await tester.enterText(fieldFinder, '第一行');
        await tester.pump();
        await tester.sendKeyDownEvent(LogicalKeyboardKey.shiftLeft);
        await tester.sendKeyEvent(LogicalKeyboardKey.enter);
        await tester.sendKeyUpEvent(LogicalKeyboardKey.shiftLeft);
        await tester.pump(const Duration(milliseconds: 50));
        expect(sentTexts, isEmpty);

        // Plain Enter MUST send on desktop
        await tester.enterText(fieldFinder, '桌面端回车测试');
        await tester.pump();
        await tester.sendKeyEvent(LogicalKeyboardKey.enter);
        for (var i = 0; i < 20; i++) {
          await tester.pump(const Duration(milliseconds: 50));
        }
        expect(sentTexts, ['桌面端回车测试']);
        expect(tester.widget<TextField>(fieldFinder).controller!.text, isEmpty);
      } finally {
        debugDefaultTargetPlatformOverride = null;
      }
    });

    testWidgets('mobile does not send on Enter', (tester) async {
      debugDefaultTargetPlatformOverride = TargetPlatform.android;
      try {
        tester.view.physicalSize = const Size(390, 844);
        tester.view.devicePixelRatio = 1.0;
        addTearDown(tester.view.reset);

        var chatCalls = 0;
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
            chatCalls++;
            return _sse(['不应触发']);
          }
          return _json({'ok': false}, 404);
        });
        final auth = AuthController(
          apiBaseUrlProvider: () => 'https://api.opencelst.cv',
          client: client,
        );
        addTearDown(auth.dispose);
        await tester.runAsync(() => auth.refreshMe());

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

        final fieldFinder = find.byType(TextField);
        await tester.tap(fieldFinder);
        await tester.pump();
        await tester.enterText(fieldFinder, '手机端换行测试');
        await tester.pump();
        await tester.sendKeyEvent(LogicalKeyboardKey.enter);
        await tester.pump(const Duration(milliseconds: 100));
        expect(chatCalls, 0);
        expect(
          tester.widget<TextField>(fieldFinder).controller!.text,
          '手机端换行测试',
        );
      } finally {
        debugDefaultTargetPlatformOverride = null;
      }
    });

    testWidgets('Windows desktop ignores IME process key and active composing Enter without sending', (tester) async {
      debugDefaultTargetPlatformOverride = TargetPlatform.windows;
      try {
        var chatCalls = 0;
        final client = MockClient.streaming((req, body) async {
          if (req.url.path == '/api/auth/me') {
            return _json({
              'ok': true,
              'user': {
                'user_id': '87654321',
                'username': 'WinTester',
                'avatar_initial': 'W',
                'is_pro': true,
                'pro_permanent': false,
                'created_at': 1760000000,
              },
            });
          }
          if (req.url.path == '/api/assistant/chat') {
            chatCalls++;
            return _sse(['收到']);
          }
          return _json({'ok': true});
        });
        final auth = AuthController(
          apiBaseUrlProvider: () => 'https://api.opencelst.cv',
          client: client,
        );
        addTearDown(auth.dispose);
        await tester.runAsync(() => auth.refreshMe());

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

        final fieldFinder = find.byType(TextField);
        await tester.tap(fieldFinder);
        await tester.pump();
        final ctrl = tester.widget<TextField>(fieldFinder).controller!;
        ctrl.value = const TextEditingValue(
          text: 'nihao',
          selection: TextSelection.collapsed(offset: 5),
          composing: TextRange(start: 0, end: 5),
        );
        await tester.pump();
        await tester.sendKeyEvent(LogicalKeyboardKey.enter);
        await tester.pump(const Duration(milliseconds: 50));
        expect(chatCalls, 0);
        expect(ctrl.text, 'nihao');

        // Commit Hanzi and immediately hit Enter within 300ms guard window -> must NOT send
        ctrl.value = const TextEditingValue(
          text: '你好世界',
          selection: TextSelection.collapsed(offset: 4),
          composing: TextRange.empty,
        );
        await tester.pump();
        await tester.sendKeyEvent(LogicalKeyboardKey.enter);
        await tester.pump(const Duration(milliseconds: 50));
        expect(chatCalls, 0);
        expect(ctrl.text, '你好世界');
      } finally {
        debugDefaultTargetPlatformOverride = null;
      }
    });
  });
}
