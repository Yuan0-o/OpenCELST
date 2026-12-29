import 'dart:convert';

import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:shared_preferences/shared_preferences.dart';
import 'package:opencelst/core/announcement/announcement_service.dart';
import 'package:opencelst/main.dart' show OpenCelstApp;
import 'package:opencelst/ui/theme/celst_theme.dart';
import 'package:opencelst/ui/widgets/server_announcement_dialog.dart';

void main() {
  setUp(() {
    SharedPreferences.setMockInitialValues({});
  });

  group('ServerAnnouncement.fromJson', () {
    test('parses valid payload and falls back ackKey/id cleanly', () {
      final a = ServerAnnouncement.fromJson({
        'id': 'ann-1',
        'ack_key': 'ann-1:abc123',
        'title': '  系统公告  ',
        'content': '  今晚维护  ',
        'enabled': true,
        'updated_at': '2026-12-29T12:00:00+08:00',
      });
      expect(a, isNotNull);
      expect(a!.id, 'ann-1');
      expect(a.ackKey, 'ann-1:abc123');
      expect(a.title, '系统公告');
      expect(a.content, '今晚维护');
      expect(a.updatedAt, isNotNull);

      final b = ServerAnnouncement.fromJson({
        'ack_key': 'digest-only',
        'title': '仅标题',
        'content': '',
        'enabled': true,
      });
      expect(b, isNotNull);
      expect(b!.id, 'digest-only');
      expect(b.ackKey, 'digest-only');
    });

    test('returns null when disabled or empty', () {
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
    test('fetches active announcement and handles error payloads gracefully',
        () async {
      final okService = AnnouncementService(
        httpClient: MockClient(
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
        ),
      );
      final ann = await okService.fetchPendingAnnouncement('https://api.example.com/');
      expect(ann, isNotNull);
      expect(ann!.title, '版本更新');

      await okService.markConfirmed(ann.ackKey);
      expect(
        await okService.fetchPendingAnnouncement('https://api.example.com'),
        isNull,
      );

      // New ack_key pops again
      final nextService = AnnouncementService(
        httpClient: MockClient(
          (_) async => http.Response(
            jsonEncode({
              'ok': true,
              'announcement': {
                'id': 'ann-11',
                'ack_key': 'ann-11:cafebabe',
                'title': '新公告',
                'content': '内容已更新',
                'enabled': true,
              },
            }),
            200,
            headers: {'content-type': 'application/json; charset=utf-8'},
          ),
        ),
      );
      final ann2 =
          await nextService.fetchPendingAnnouncement('https://api.example.com');
      expect(ann2, isNotNull);
      expect(ann2!.ackKey, 'ann-11:cafebabe');

      // Error responses return null without throwing
      for (final client in [
        MockClient((_) async => http.Response('err', 500)),
        MockClient((_) async => http.Response('{bad-json', 200)),
        MockClient(
          (_) async => http.Response(
            jsonEncode({'ok': true, 'announcement': null}),
            200,
          ),
        ),
        MockClient((_) async => throw Exception('offline')),
      ]) {
        final svc = AnnouncementService(httpClient: client);
        expect(
          await svc.fetchPendingAnnouncement('https://api.example.com'),
          isNull,
        );
      }
    });

    test('caps stored confirmed keys at maxStoredConfirmedKeys', () async {
      final svc = AnnouncementService();
      for (var i = 0; i < AnnouncementService.maxStoredConfirmedKeys + 10; i++) {
        await svc.markConfirmed('ann-$i');
      }
      final prefs = await SharedPreferences.getInstance();
      final stored =
          prefs.getStringList(AnnouncementService.confirmedKeysPrefsKey) ?? [];
      expect(stored.length, AnnouncementService.maxStoredConfirmedKeys);
      expect(stored.contains('ann-0'), isFalse);
      expect(
        stored.contains(
          'ann-${AnnouncementService.maxStoredConfirmedKeys + 9}',
        ),
        isTrue,
      );
    });
  });

  testWidgets(
      'ServerAnnouncementDialog renders across light, dark, and highContrast modes',
      (tester) async {
    final ann = ServerAnnouncement(
      id: 'ann-ui',
      ackKey: 'ann-ui:111',
      title: '考试提醒',
      content: '请保持网络稳定，完成确认后本次公告不再弹出。',
      updatedAt: DateTime(2026, 12, 29, 12, 30),
    );

    for (final spec in [
      (theme: CelstColors.theme(), highContrast: false),
      (theme: CelstColors.darkTheme(), highContrast: false),
      (theme: CelstColors.theme(), highContrast: true),
    ]) {
      bool? result;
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
      expect(find.text('请保持网络稳定，完成确认后本次公告不再弹出。'), findsOneWidget);
      expect(find.text('我知道了'), findsOneWidget);

      // Barrier tap does not dismiss
      await tester.tapAt(const Offset(10, 10));
      await tester.pumpAndSettle();
      expect(find.byKey(ServerAnnouncementDialog.dialogKey), findsOneWidget);

      // Explicit confirm closes dialog and returns true
      await tester.tap(find.byKey(ServerAnnouncementDialog.confirmButtonKey));
      await tester.pumpAndSettle();
      expect(result, isTrue);
      expect(find.byKey(ServerAnnouncementDialog.dialogKey), findsNothing);
    }
  });

  testWidgets(
      'OpenCelstApp shows announcement once per ack_key and re-shows when updated',
      (tester) async {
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
          httpClient: MockClient(
            (_) async => http.Response(
              jsonEncode(activePayload),
              200,
              headers: {'content-type': 'application/json; charset=utf-8'},
            ),
          ),
        );

    // 1st launch: shows announcement v1
    await tester.pumpWidget(
      OpenCelstApp(
        key: const ValueKey('launch-1'),
        announcementService: makeService(),
      ),
    );
    for (var i = 0; i < 6; i++) {
      await tester.pump(const Duration(milliseconds: 100));
    }
    expect(find.byKey(ServerAnnouncementDialog.dialogKey), findsOneWidget);
    expect(find.text('第一条公告'), findsOneWidget);
    expect(find.text('这是第一条公告内容'), findsOneWidget);

    await tester.tap(find.byKey(ServerAnnouncementDialog.confirmButtonKey));
    for (var i = 0; i < 6; i++) {
      await tester.pump(const Duration(milliseconds: 100));
    }
    expect(find.byKey(ServerAnnouncementDialog.dialogKey), findsNothing);

    // 2nd launch: same ack_key does NOT pop again
    await tester.pumpWidget(
      OpenCelstApp(
        key: const ValueKey('launch-2'),
        announcementService: makeService(),
      ),
    );
    for (var i = 0; i < 6; i++) {
      await tester.pump(const Duration(milliseconds: 100));
    }
    expect(find.byKey(ServerAnnouncementDialog.dialogKey), findsNothing);

    // 3rd launch: updated ack_key DOES pop again with new text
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
        key: const ValueKey('launch-3'),
        announcementService: makeService(),
      ),
    );
    for (var i = 0; i < 6; i++) {
      await tester.pump(const Duration(milliseconds: 100));
    }
    expect(find.byKey(ServerAnnouncementDialog.dialogKey), findsOneWidget);
    expect(find.text('第二条公告'), findsOneWidget);
    expect(find.text('后台已发布新公告'), findsOneWidget);
  });
}
