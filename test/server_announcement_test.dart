import 'dart:convert';

import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:shared_preferences/shared_preferences.dart';
import 'package:opencelst/core/announcement/announcement_service.dart';
import 'package:opencelst/core/auth/auth_controller.dart';
import 'package:opencelst/main.dart' show OpenCelstApp;
import 'package:opencelst/ui/theme/celst_theme.dart';
import 'package:opencelst/ui/widgets/server_announcement_dialog.dart';

Future<AuthController> _authedController() async {
  final client = MockClient((req) async {
    if (req.url.path == '/api/auth/me') {
      return http.Response(
        jsonEncode({
          'ok': true,
          'user': {
            'user_id': '10000001',
            'username': 'AnnUser',
            'avatar_initial': 'A',
            'is_pro': true,
            'pro_permanent': false,
            'pro_status': 'active',
            'created_at': 1760000000,
            'quota': {
              'free_real_papers': ['2026-A', '2026-B'],
              'ai_gen_used': 0,
              'ai_gen_limit': null,
              'ai_gen_remaining': null,
              'daily_exam_used': 0,
              'daily_exam_limit': null,
              'daily_exam_remaining': null,
              'daily_exam_day': '2026-12-30',
              'allowed_ai_paper_ids': <String>[],
            },
          },
        }),
        200,
        headers: const {'content-type': 'application/json; charset=utf-8'},
      );
    }
    return http.Response(
      jsonEncode({'ok': true}),
      200,
      headers: const {'content-type': 'application/json; charset=utf-8'},
    );
  });
  final auth = AuthController(
    apiBaseUrlProvider: () => 'https://api.opencelst.cv',
    client: client,
  );
  await auth.refreshMe();
  return auth;
}

void main() {
  setUp(() {
    SharedPreferences.setMockInitialValues({});
  });

  group('ServerAnnouncement.fromJson & isActiveAt', () {
    test('parses valid payload and falls back ackKey/id cleanly', () {
      final a = ServerAnnouncement.fromJson({
        'id': 'ann-1',
        'ack_key': 'ann-1:abc123',
        'title': '  系统公告  ',
        'content': '  今晚维护  ',
        'enabled': true,
        'starts_at': '2026-12-29T08:00:00+08:00',
        'ends_at': '2026-12-29T20:00:00+08:00',
        'updated_at': '2026-12-29T12:00:00+08:00',
      });
      expect(a, isNotNull);
      expect(a!.id, 'ann-1');
      expect(a.ackKey, 'ann-1:abc123');
      expect(a.title, '系统公告');
      expect(a.content, '今晚维护');
      expect(a.startsAt, isNotNull);
      expect(a.endsAt, isNotNull);
      expect(a.updatedAt, isNotNull);

      expect(
        a.isActiveAt(DateTime.parse('2026-12-29T07:59:59+08:00')),
        isFalse,
      );
      expect(
        a.isActiveAt(DateTime.parse('2026-12-29T08:00:00+08:00')),
        isTrue,
      );
      expect(
        a.isActiveAt(DateTime.parse('2026-12-29T15:00:00+08:00')),
        isTrue,
      );
      expect(
        a.isActiveAt(DateTime.parse('2026-12-29T20:00:00+08:00')),
        isTrue,
      );
      expect(
        a.isActiveAt(DateTime.parse('2026-12-29T20:00:01+08:00')),
        isFalse,
      );

      final b = ServerAnnouncement.fromJson({
        'ack_key': 'digest-only',
        'title': '仅标题',
        'content': '',
        'enabled': true,
      });
      expect(b, isNotNull);
      expect(b!.id, 'digest-only');
      expect(b.ackKey, 'digest-only');
      expect(b.isActiveAt(DateTime(2026, 12, 29, 12, 0)), isTrue);
    });

    test('returns null when disabled, empty, or missing identifier', () {
      expect(
        ServerAnnouncement.fromJson({
          'id': 'ann-1',
          'title': '关闭公告',
          'enabled': false,
        }),
        isNull,
      );
      expect(
        ServerAnnouncement.fromJson({
          'id': 'ann-1',
          'title': '   ',
          'content': '',
          'enabled': true,
        }),
        isNull,
      );
      expect(
        ServerAnnouncement.fromJson({
          'title': '无标识',
          'enabled': true,
        }),
        isNull,
      );
    });
  });

  group('AnnouncementService', () {
    test('returns null on error, empty, disabled, future, or expired payloads',
        () async {
      final now = DateTime.parse('2026-12-29T12:00:00+08:00');
      for (final client in [
        MockClient((_) async => http.Response('err', 500)),
        MockClient((_) async => http.Response('{bad-json', 200)),
        MockClient(
          (_) async => http.Response(
            jsonEncode({'ok': true, 'announcement': null}),
            200,
          ),
        ),
        MockClient(
          (_) async => http.Response(
            jsonEncode({
              'ok': true,
              'announcement': {
                'id': 'ann-off',
                'ack_key': 'ann-off:1',
                'title': '已关闭',
                'enabled': false,
              },
            }),
            200,
            headers: {'content-type': 'application/json; charset=utf-8'},
          ),
        ),
        MockClient(
          (_) async => http.Response(
            jsonEncode({
              'ok': true,
              'announcement': {
                'id': 'ann-future',
                'ack_key': 'ann-future:1',
                'title': '未开始',
                'content': '尚未生效',
                'enabled': true,
                'starts_at': '2026-12-29T12:05:00+08:00',
              },
            }),
            200,
            headers: {'content-type': 'application/json; charset=utf-8'},
          ),
        ),
        MockClient(
          (_) async => http.Response(
            jsonEncode({
              'ok': true,
              'announcement': {
                'id': 'ann-expired',
                'ack_key': 'ann-expired:1',
                'title': '已过期',
                'content': '已失效',
                'enabled': true,
                'ends_at': '2026-12-29T11:59:59+08:00',
              },
            }),
            200,
            headers: {'content-type': 'application/json; charset=utf-8'},
          ),
        ),
        MockClient((_) async => throw Exception('offline')),
      ]) {
        final svc = AnnouncementService(
          httpClient: client,
          nowProvider: () => now,
        );
        expect(
          await svc.fetchPendingAnnouncement('https://api.example.com'),
          isNull,
        );
      }
    });

    test('dismissForSession only suppresses within current instance and day',
        () async {
      DateTime currentNow = DateTime(2026, 12, 29, 10, 0);
      MockClient makeClient() => MockClient(
            (_) async => http.Response(
              jsonEncode({
                'ok': true,
                'announcement': {
                  'id': 'ann-10',
                  'ack_key': 'ann-10:deadbeef',
                  'title': '版本更新',
                  'content': '修复若干问题',
                  'enabled': true,
                },
              }),
              200,
              headers: {'content-type': 'application/json; charset=utf-8'},
            ),
          );

      final svc = AnnouncementService(
        httpClient: makeClient(),
        nowProvider: () => currentNow,
      );
      final ann = await svc.fetchPendingAnnouncement('https://api.example.com/');
      expect(ann, isNotNull);
      expect(ann!.title, '版本更新');

      svc.dismissForSession(ann.ackKey);
      expect(
        await svc.fetchPendingAnnouncement('https://api.example.com'),
        isNull,
      );

      // Fresh instance on the same day still receives the announcement
      final freshSameDay = AnnouncementService(
        httpClient: makeClient(),
        nowProvider: () => currentNow,
      );
      expect(
        await freshSameDay.fetchPendingAnnouncement('https://api.example.com'),
        isNotNull,
      );

      // Next calendar day resets even in the same instance
      currentNow = DateTime(2026, 12, 30, 0, 5);
      expect(
        await svc.fetchPendingAnnouncement('https://api.example.com'),
        isNotNull,
      );
    });

    test(
        'hideForToday persists per calendar day, allows new ack_key, and resets tomorrow',
        () async {
      DateTime currentNow = DateTime(2026, 12, 29, 10, 0);
      Map<String, dynamic> payload = {
        'ok': true,
        'announcement': {
          'id': 'ann-10',
          'ack_key': 'ann-10:deadbeef',
          'title': '版本更新',
          'content': '修复若干问题',
          'enabled': true,
        },
      };
      MockClient makeClient() => MockClient(
            (_) async => http.Response(
              jsonEncode(payload),
              200,
              headers: {'content-type': 'application/json; charset=utf-8'},
            ),
          );

      final svc1 = AnnouncementService(
        httpClient: makeClient(),
        nowProvider: () => currentNow,
      );
      final ann = await svc1.fetchPendingAnnouncement('https://api.example.com');
      expect(ann, isNotNull);

      await svc1.hideForToday(ann!.ackKey);
      expect(await svc1.isHiddenToday(ann.ackKey), isTrue);

      // Persists across fresh instances on the same local day
      currentNow = DateTime(2026, 12, 29, 23, 50);
      final svc2 = AnnouncementService(
        httpClient: makeClient(),
        nowProvider: () => currentNow,
      );
      expect(
        await svc2.fetchPendingAnnouncement('https://api.example.com'),
        isNull,
      );

      // Different ack_key still shows today
      payload = {
        'ok': true,
        'announcement': {
          'id': 'ann-11',
          'ack_key': 'ann-11:cafebabe',
          'title': '新公告',
          'content': '内容已更新',
          'enabled': true,
        },
      };
      final ann2 = await svc2.fetchPendingAnnouncement('https://api.example.com');
      expect(ann2, isNotNull);
      expect(ann2!.ackKey, 'ann-11:cafebabe');

      // Tomorrow: original ack_key shows again
      currentNow = DateTime(2026, 12, 30, 0, 5);
      payload = {
        'ok': true,
        'announcement': {
          'id': 'ann-10',
          'ack_key': 'ann-10:deadbeef',
          'title': '版本更新',
          'content': '修复若干问题',
          'enabled': true,
        },
      };
      final svc3 = AnnouncementService(
        httpClient: makeClient(),
        nowProvider: () => currentNow,
      );
      final annTomorrow =
          await svc3.fetchPendingAnnouncement('https://api.example.com');
      expect(annTomorrow, isNotNull);
      expect(annTomorrow!.ackKey, 'ann-10:deadbeef');
    });

    test('prunes previous-day entries and caps stored hidden keys', () async {
      final today = DateTime(2026, 12, 29, 12, 0);
      SharedPreferences.setMockInitialValues({
        AnnouncementService.hiddenTodayPrefsKey: jsonEncode({
          'stale-key': '2026-12-28',
        }),
      });
      final svc = AnnouncementService(nowProvider: () => today);
      for (var i = 0; i < AnnouncementService.maxStoredHiddenKeys + 10; i++) {
        await svc.hideForToday('ann-$i');
      }
      final prefs = await SharedPreferences.getInstance();
      final raw = prefs.getString(AnnouncementService.hiddenTodayPrefsKey);
      expect(raw, isNotNull);
      final stored = Map<String, dynamic>.from(jsonDecode(raw!) as Map);
      expect(stored.containsKey('stale-key'), isFalse);
      expect(stored.length, AnnouncementService.maxStoredHiddenKeys);
      expect(stored.containsKey('ann-0'), isFalse);
      expect(
        stored.containsKey(
          'ann-${AnnouncementService.maxStoredHiddenKeys + 9}',
        ),
        isTrue,
      );
    });
  });

  testWidgets(
      'ServerAnnouncementDialog renders both actions across light, dark, and highContrast modes',
      (tester) async {
    final ann = ServerAnnouncement(
      id: 'ann-ui',
      ackKey: 'ann-ui:111',
      title: '考试提醒',
      content: '请保持网络稳定，点击今日不再显示后明天再次提示。',
      updatedAt: DateTime(2026, 12, 29, 12, 30),
    );

    for (final spec in [
      (
        theme: CelstColors.theme(),
        highContrast: false,
        tapKey: ServerAnnouncementDialog.confirmButtonKey,
        expected: ServerAnnouncementAction.dismissOnce,
      ),
      (
        theme: CelstColors.darkTheme(),
        highContrast: false,
        tapKey: ServerAnnouncementDialog.hideTodayButtonKey,
        expected: ServerAnnouncementAction.hideToday,
      ),
      (
        theme: CelstColors.theme(),
        highContrast: true,
        tapKey: ServerAnnouncementDialog.hideTodayButtonKey,
        expected: ServerAnnouncementAction.hideToday,
      ),
    ]) {
      ServerAnnouncementAction? result;
      await tester.pumpWidget(
        MaterialApp(
          theme: spec.theme,
          home: MediaQuery(
            data: MediaQueryData(highContrast: spec.highContrast),
            child: Scaffold(
              body: Builder(
                builder: (ctx) => Center(
                  child: TextButton(
                    onPressed: () async {
                      result = await showServerAnnouncementDialog(ctx, ann);
                    },
                    child: const Text('打开'),
                  ),
                ),
              ),
            ),
          ),
        ),
      );
      await tester.tap(find.text('打开'));
      await tester.pumpAndSettle();

      expect(tester.takeException(), isNull);
      expect(find.byType(AlertDialog), findsOneWidget);
      expect(find.byKey(ServerAnnouncementDialog.dialogKey), findsOneWidget);
      expect(find.text('系统公告'), findsOneWidget);
      expect(find.text('考试提醒'), findsOneWidget);
      expect(find.text('请保持网络稳定，点击今日不再显示后明天再次提示。'), findsOneWidget);
      expect(find.text('今日不再显示'), findsOneWidget);
      expect(find.text('我知道了'), findsOneWidget);

      // Barrier tap does not dismiss
      await tester.tapAt(const Offset(10, 10));
      await tester.pumpAndSettle();
      expect(find.byKey(ServerAnnouncementDialog.dialogKey), findsOneWidget);

      await tester.tap(find.byKey(spec.tapKey));
      await tester.pumpAndSettle();
      expect(result, spec.expected);
      expect(find.byKey(ServerAnnouncementDialog.dialogKey), findsNothing);
    }
  });

  testWidgets(
      'OpenCelstApp renders nothing when there is no active announcement or request fails',
      (tester) async {
    final auth = await _authedController();
    addTearDown(auth.dispose);
    final responses = [
      () async => http.Response(
            jsonEncode({'ok': true, 'announcement': null}),
            200,
            headers: {'content-type': 'application/json; charset=utf-8'},
          ),
      () async => http.Response(
            jsonEncode({
              'ok': true,
              'announcement': {
                'id': 'ann-off',
                'ack_key': 'ann-off:000',
                'title': '停用公告',
                'content': '不应显示',
                'enabled': false,
              },
            }),
            200,
            headers: {'content-type': 'application/json; charset=utf-8'},
          ),
      () async => http.Response('server error', 500),
    ];

    for (var idx = 0; idx < responses.length; idx++) {
      await tester.pumpWidget(
        OpenCelstApp(
          key: ValueKey('no-ann-$idx'),
          authController: auth,
          announcementService: AnnouncementService(
            httpClient: MockClient((_) => responses[idx]()),
          ),
        ),
      );
      for (var i = 0; i < 6; i++) {
        await tester.pump(const Duration(milliseconds: 100));
      }
      expect(find.byKey(ServerAnnouncementDialog.dialogKey), findsNothing);
      expect(find.byType(AlertDialog), findsNothing);
      expect(find.text('系统公告'), findsNothing);
      expect(find.text('今日不再显示'), findsNothing);
      expect(find.text('暂无公告'), findsNothing);
      expect(find.byType(SnackBar), findsNothing);
    }
  });

  testWidgets(
      'OpenCelstApp supports dismissOnce, hideToday, updated ack_key, and next-day reset',
      (tester) async {
    final auth = await _authedController();
    addTearDown(auth.dispose);
    DateTime currentNow = DateTime(2026, 12, 29, 10, 0);
    Map<String, dynamic> activePayload = {
      'ok': true,
      'announcement': {
        'id': 'ann-v1',
        'ack_key': 'ann-v1:aaa',
        'title': '第一条公告',
        'content': '这是第一条公告内容',
        'enabled': true,
      },
    };

    AnnouncementService makeService() => AnnouncementService(
          nowProvider: () => currentNow,
          httpClient: MockClient(
            (_) async => http.Response(
              jsonEncode(activePayload),
              200,
              headers: {'content-type': 'application/json; charset=utf-8'},
            ),
          ),
        );

    // Launch 1 (Day 1 10:00): shows v1, tap "我知道了" -> closes
    await tester.pumpWidget(
      OpenCelstApp(
        key: const ValueKey('launch-1'),
        authController: auth,
        announcementService: makeService(),
      ),
    );
    for (var i = 0; i < 6; i++) {
      await tester.pump(const Duration(milliseconds: 100));
    }
    expect(find.byKey(ServerAnnouncementDialog.dialogKey), findsOneWidget);
    expect(find.text('第一条公告'), findsOneWidget);
    expect(find.text('今日不再显示'), findsOneWidget);
    expect(find.text('我知道了'), findsOneWidget);

    await tester.tap(find.byKey(ServerAnnouncementDialog.confirmButtonKey));
    for (var i = 0; i < 6; i++) {
      await tester.pump(const Duration(milliseconds: 100));
    }
    expect(find.byKey(ServerAnnouncementDialog.dialogKey), findsNothing);

    // Launch 2 (Day 1 11:00, fresh launch): shows v1 again, tap "今日不再显示"
    currentNow = DateTime(2026, 12, 29, 11, 0);
    await tester.pumpWidget(
      OpenCelstApp(
        key: const ValueKey('launch-2'),
        authController: auth,
        announcementService: makeService(),
      ),
    );
    for (var i = 0; i < 6; i++) {
      await tester.pump(const Duration(milliseconds: 100));
    }
    expect(find.byKey(ServerAnnouncementDialog.dialogKey), findsOneWidget);
    await tester.tap(find.byKey(ServerAnnouncementDialog.hideTodayButtonKey));
    for (var i = 0; i < 6; i++) {
      await tester.pump(const Duration(milliseconds: 100));
    }
    expect(find.byKey(ServerAnnouncementDialog.dialogKey), findsNothing);

    // Launch 3 (Day 1 22:00, fresh launch): hidden for today
    currentNow = DateTime(2026, 12, 29, 22, 0);
    await tester.pumpWidget(
      OpenCelstApp(
        key: const ValueKey('launch-3'),
        authController: auth,
        announcementService: makeService(),
      ),
    );
    for (var i = 0; i < 6; i++) {
      await tester.pump(const Duration(milliseconds: 100));
    }
    expect(find.byKey(ServerAnnouncementDialog.dialogKey), findsNothing);

    // Launch 4 (Day 1 22:30): updated ack_key pops even on the same day
    currentNow = DateTime(2026, 12, 29, 22, 30);
    activePayload = {
      'ok': true,
      'announcement': {
        'id': 'ann-v2',
        'ack_key': 'ann-v2:bbb',
        'title': '第二条公告',
        'content': '后台已发布新公告',
        'enabled': true,
      },
    };
    await tester.pumpWidget(
      OpenCelstApp(
        key: const ValueKey('launch-4'),
        authController: auth,
        announcementService: makeService(),
      ),
    );
    for (var i = 0; i < 6; i++) {
      await tester.pump(const Duration(milliseconds: 100));
    }
    expect(find.byKey(ServerAnnouncementDialog.dialogKey), findsOneWidget);
    expect(find.text('第二条公告'), findsOneWidget);
    expect(find.text('后台已发布新公告'), findsOneWidget);

    // Launch 5 (Day 2 08:00): original v1 shows again on the next day
    currentNow = DateTime(2026, 12, 30, 8, 0);
    activePayload = {
      'ok': true,
      'announcement': {
        'id': 'ann-v1',
        'ack_key': 'ann-v1:aaa',
        'title': '第一条公告',
        'content': '这是第一条公告内容',
        'enabled': true,
      },
    };
    await tester.pumpWidget(
      OpenCelstApp(
        key: const ValueKey('launch-5'),
        authController: auth,
        announcementService: makeService(),
      ),
    );
    for (var i = 0; i < 6; i++) {
      await tester.pump(const Duration(milliseconds: 100));
    }
    expect(find.byKey(ServerAnnouncementDialog.dialogKey), findsOneWidget);
    expect(find.text('第一条公告'), findsOneWidget);
  });

  testWidgets('OpenCelstApp never shows announcements when signed out',
      (tester) async {
    await tester.pumpWidget(
      OpenCelstApp(
        key: const ValueKey('signed-out'),
        announcementService: AnnouncementService(
          httpClient: MockClient(
            (_) async => http.Response(
              jsonEncode({
                'ok': true,
                'announcement': {
                  'id': 'ann-out',
                  'ack_key': 'ann-out:000',
                  'title': '登录前公告',
                  'content': '未登录不应显示',
                  'enabled': true,
                },
              }),
              200,
              headers: {'content-type': 'application/json; charset=utf-8'},
            ),
          ),
        ),
      ),
    );
    for (var i = 0; i < 8; i++) {
      await tester.pump(const Duration(milliseconds: 100));
    }
    expect(find.byKey(ServerAnnouncementDialog.dialogKey), findsNothing);
    expect(find.text('登录前公告'), findsNothing);
  });
}
