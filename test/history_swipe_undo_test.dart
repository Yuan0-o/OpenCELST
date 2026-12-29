import 'dart:convert';

import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:opencelst/core/auth/auth_controller.dart';
import 'package:opencelst/core/history/exam_history_store.dart';
import 'package:opencelst/core/models/exam_result.dart';
import 'package:opencelst/ui/ios/ios_ui.dart';
import 'package:opencelst/ui/screens/history_tab_view.dart';
import 'package:opencelst/ui/theme/celst_theme.dart';
import 'package:shared_preferences/shared_preferences.dart';

ExamHistoryEntry _sampleEntry({
  String id = 'rec-1',
  String title = '2026-A 真题模拟',
}) {
  return ExamHistoryEntry(
    id: id,
    section: ExamSection.full,
    paperId: '2026-A',
    paperTitle: title,
    score20: 16.0,
    score60: 48.0,
    partA: 16.0,
    partB: 12.0,
    partC: 20.0,
    createdAt: DateTime.utc(2026, 12, 29, 8, 0),
  );
}

Future<AuthController> _buildAuthedController(List<String> calls) async {
  final client = MockClient((req) async {
    calls.add('${req.method} ${req.url.path}');
    if (req.url.path == '/api/auth/me') {
      return http.Response(
        jsonEncode({
          'ok': true,
          'user': {
            'user_id': '10002026',
            'username': 'Tester',
            'avatar_initial': 'T',
            'is_pro': false,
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
  addTearDown(auth.dispose);
  await auth.refreshMe();
  return auth;
}

void main() {
  setUp(() {
    SharedPreferences.setMockInitialValues({});
  });

  tearDown(() {
    CelstToast.hideCurrent();
  });

  testWidgets('left swipe archives entry and supports 3s bottom undo',
      (tester) async {
    tester.view.physicalSize = const Size(430, 1200);
    tester.view.devicePixelRatio = 1.0;
    addTearDown(tester.view.reset);

    final store = ExamHistoryStore();
    addTearDown(store.dispose);
    await store.bindUser('local', syncRemote: false);
    final entry = _sampleEntry();
    await store.restoreEntry(entry);

    await tester.pumpWidget(
      MaterialApp(
        theme: CelstColors.theme(),
        home: Scaffold(
          body: HistoryTabView(
            historyStore: store,
            isActive: false,
          ),
        ),
      ),
    );
    await tester.pumpAndSettle();

    final itemFinder = find.byKey(ValueKey('history-entry-${entry.id}'));
    expect(itemFinder, findsOneWidget);

    await tester.ensureVisible(itemFinder);
    await tester.pumpAndSettle();
    await tester.drag(itemFinder, const Offset(-450, 0));
    await tester.pumpAndSettle();

    expect(store.activeEntries, isEmpty);
    expect(store.archivedEntries.length, 1);
    expect(find.textContaining('已归档'), findsOneWidget);
    expect(find.text('撤销'), findsOneWidget);

    await tester.tap(find.text('撤销'));
    await tester.pumpAndSettle();

    expect(store.activeEntries.length, 1);
    expect(store.archivedEntries, isEmpty);
    expect(find.text('撤销'), findsNothing);

    // Swipe again and verify auto-dismiss after 3 seconds.
    final archiveAgainFinder = find.byKey(ValueKey('history-entry-${entry.id}'));
    await tester.ensureVisible(archiveAgainFinder);
    await tester.pumpAndSettle();
    await tester.drag(
      archiveAgainFinder,
      const Offset(-450, 0),
    );
    await tester.pumpAndSettle();
    expect(find.text('撤销'), findsOneWidget);

    await tester.pump(const Duration(milliseconds: 2500));
    expect(find.text('撤销'), findsOneWidget);

    await tester.pump(const Duration(milliseconds: 700));
    await tester.pumpAndSettle();
    expect(find.text('撤销'), findsNothing);
    expect(store.archivedEntries.length, 1);
  });

  testWidgets(
      'right swipe deletes entry with deferred remote delete and 3s bottom undo',
      (tester) async {
    tester.view.physicalSize = const Size(430, 1200);
    tester.view.devicePixelRatio = 1.0;
    addTearDown(tester.view.reset);

    final calls = <String>[];
    final auth = await _buildAuthedController(calls);
    final store = ExamHistoryStore(authController: auth);
    addTearDown(store.dispose);
    await store.bindUser('10002026', syncRemote: false);
    final entry = _sampleEntry(id: 'rec-del-1', title: '2025-A 真题模拟');
    await store.restoreEntry(entry);

    await tester.pumpWidget(
      MaterialApp(
        theme: CelstColors.darkTheme(),
        home: Scaffold(
          body: HistoryTabView(
            historyStore: store,
            isActive: false,
          ),
        ),
      ),
    );
    await tester.pumpAndSettle();

    // Swipe right and undo before 3s: remote DELETE must not fire.
    final deleteFinder = find.byKey(ValueKey('history-entry-${entry.id}'));
    await tester.ensureVisible(deleteFinder);
    await tester.pumpAndSettle();
    await tester.drag(
      deleteFinder,
      const Offset(450, 0),
    );
    await tester.pumpAndSettle();

    expect(store.entries, isEmpty);
    expect(find.textContaining('已删除'), findsOneWidget);
    expect(find.text('撤销'), findsOneWidget);
    expect(
      calls.where((c) => c.startsWith('DELETE /api/account/history/')),
      isEmpty,
    );

    await tester.tap(find.text('撤销'));
    await tester.pumpAndSettle();

    expect(store.entries.length, 1);
    expect(find.text('撤销'), findsNothing);
    await tester.pump(const Duration(milliseconds: 3500));
    expect(
      calls.where((c) => c.startsWith('DELETE /api/account/history/')),
      isEmpty,
    );

    // Swipe right and wait >3s: toast disappears and remote DELETE commits.
    final deleteAgainFinder = find.byKey(ValueKey('history-entry-${entry.id}'));
    await tester.ensureVisible(deleteAgainFinder);
    await tester.pumpAndSettle();
    await tester.drag(
      deleteAgainFinder,
      const Offset(450, 0),
    );
    await tester.pumpAndSettle();
    expect(find.text('撤销'), findsOneWidget);

    await tester.pump(const Duration(milliseconds: 3200));
    await tester.pumpAndSettle();

    expect(find.text('撤销'), findsNothing);
    expect(store.entries, isEmpty);
    expect(
      calls.where((c) => c == 'DELETE /api/account/history/rec-del-1').length,
      1,
    );
  });
}
