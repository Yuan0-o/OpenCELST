import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:opencelst/core/ai/ai_paper_service.dart';
import 'package:opencelst/core/auth/xf_key_pool.dart';
import 'package:opencelst/core/models/celst_paper.dart';
import 'package:opencelst/core/models/exam_result.dart';
import 'package:opencelst/core/papers/paper_repository.dart';
import 'package:opencelst/ui/screens/home_screen.dart';
import 'package:opencelst/ui/screens/section_training_tab_view.dart';
import 'package:opencelst/ui/theme/celst_theme.dart';
import 'package:shared_preferences/shared_preferences.dart';

class _FakeOnlineBankRepository extends PaperRepository {
  int fetchCount = 0;
  String? lastKind;
  Completer<void>? pendingSecondFetch;
  List<OnlinePaperEntry> batch;

  _FakeOnlineBankRepository(this.batch, {this.pendingSecondFetch});

  @override
  Future<List<OnlinePaperEntry>> fetchOnlineCatalog() async => const [];

  @override
  Future<List<OnlinePaperEntry>> fetchOnlineBank(
    String apiBaseUrl, {
    String kind = 'full',
    int limit = 20,
    http.Client? client,
  }) async {
    fetchCount += 1;
    lastKind = kind;
    if (fetchCount == 2 && pendingSecondFetch != null) {
      await pendingSecondFetch!.future;
    }
    if (fetchCount >= 2) {
      // Simulate refreshed shuffled batch.
      return batch.reversed.take(limit).toList();
    }
    return batch.take(limit).toList();
  }

  @override
  Future<List<OnlinePaperEntry>> fetchOnlineScrapedFeed(
    String apiBaseUrl,
  ) async =>
      const [];
}

void main() {
  setUp(() {
    SharedPreferences.setMockInitialValues({});
  });

  testWidgets(
      'HomeScreen shows 16 online bank cards by default and spins refresh icon on 换一批',
      (tester) async {
    tester.view.physicalSize = const Size(390, 2200);
    tester.view.devicePixelRatio = 1.0;
    addTearDown(tester.view.reset);

    final mockPapers = List<OnlinePaperEntry>.generate(
      20,
      (i) => OnlinePaperEntry(
        id: 'mock-bank-${i + 1}',
        title: 'Mock Bank Paper ${i + 1}',
        url: 'https://api.opencelst.cv/api/exercises/mock-bank-${i + 1}/download',
        category: 'online_bank',
        sourceType: 'online_bank',
        sourceLabel: i == 0 ? 'Gradient_Fallback' : 'Coverr',
        createdAt: '2026-12-29',
      ),
    );
    final repo = _FakeOnlineBankRepository(mockPapers);
    final keyPool = XfKeyPool();
    final aiSvc = AiPaperService(keyPool);

    await tester.pumpWidget(
      MaterialApp(
        theme: CelstColors.theme(),
        home: HomeScreen(
          keyPool: keyPool,
          paperRepository: repo,
          aiPaperService: aiSvc,
          onEnterSoundCheck: (_) {},
        ),
      ),
    );

    await tester.pump();
    await tester.pump(const Duration(milliseconds: 200));

    expect(find.text('在线题库'), findsOneWidget);
    // Gradient_Fallback must be normalized to AI 模拟卷.
    expect(find.text('Gradient_Fallback'), findsNothing);
    expect(find.text('AI 模拟卷'), findsOneWidget);

    // Exactly 16 cards rendered by default (1..16 present, 17..20 hidden).
    var visibleCount = 0;
    for (var i = 1; i <= 20; i++) {
      if (find.text('Mock Bank Paper $i').evaluate().isNotEmpty) {
        visibleCount += 1;
      }
    }
    expect(visibleCount, 16);

    final spinnerFinder = find.byKey(const Key('online-feed-refresh-spinner'));
    final refreshFinder = find.byKey(const Key('online-feed-refresh-button'));
    expect(spinnerFinder, findsOneWidget);
    expect(refreshFinder, findsOneWidget);

    final beforeTurns = tester.widget<AnimatedRotation>(spinnerFinder).turns;
    await tester.ensureVisible(refreshFinder);
    await tester.tap(refreshFinder);
    await tester.pump();
    final afterTurns = tester.widget<AnimatedRotation>(spinnerFinder).turns;
    expect(afterTurns, greaterThan(beforeTurns));

    await tester.pump(const Duration(milliseconds: 700));
    expect(repo.fetchCount, greaterThanOrEqualTo(2));
    // Reversed batch brings paper 20 into view.
    expect(find.text('Mock Bank Paper 20'), findsOneWidget);
  });

  testWidgets(
      'SectionTrainingDetailPage spins refresh icon on 换一批 and keeps spinning while loading',
      (tester) async {
    tester.view.physicalSize = const Size(390, 2200);
    tester.view.devicePixelRatio = 1.0;
    addTearDown(tester.view.reset);

    final mockPapers = List<OnlinePaperEntry>.generate(
      20,
      (i) => OnlinePaperEntry(
        id: 'mock-part-a-${i + 1}',
        title: 'Mock Part A ${i + 1}',
        url: 'https://api.opencelst.cv/api/exercises/mock-part-a-${i + 1}/download',
        category: 'online_bank',
        sourceType: 'online_bank',
        sourceLabel: i == 0 ? 'Gradient_Fallback' : 'Coverr',
        createdAt: '2026-12-29',
      ),
    );
    final pendingSecondFetch = Completer<void>();
    final repo = _FakeOnlineBankRepository(
      mockPapers,
      pendingSecondFetch: pendingSecondFetch,
    );
    final keyPool = XfKeyPool();
    final aiSvc = AiPaperService(keyPool);

    await tester.pumpWidget(
      MaterialApp(
        theme: CelstColors.theme(),
        home: SectionTrainingDetailPage(
          section: ExamSection.partA,
          catalogPapers: const [],
          sectionAiEntries: const [],
          paperCache: <String, CelstPaper>{},
          sessionGeneratedAiPaperIds: <String>{},
          paperRepository: repo,
          aiPaperService: aiSvc,
          keyPool: keyPool,
          onStartTraining: (_, __) {},
        ),
      ),
    );

    await tester.pump();
    await tester.pump(const Duration(milliseconds: 200));

    expect(find.text('更多在线资源'), findsOneWidget);
    expect(find.text('换一批'), findsOneWidget);
    expect(find.text('Gradient_Fallback'), findsNothing);
    expect(find.text('AI 模拟卷'), findsOneWidget);
    expect(repo.lastKind, 'part_a');

    final spinnerFinder =
        find.byKey(const Key('section-online-bank-refresh-spinner'));
    final refreshFinder =
        find.byKey(const Key('section-online-bank-refresh-button'));
    expect(spinnerFinder, findsOneWidget);
    expect(refreshFinder, findsOneWidget);

    final turns0 = tester.widget<AnimatedRotation>(spinnerFinder).turns;
    await tester.ensureVisible(refreshFinder);
    await tester.tap(refreshFinder);
    await tester.pump();
    final turns1 = tester.widget<AnimatedRotation>(spinnerFinder).turns;
    expect(turns1, greaterThan(turns0));

    // Keep second fetch pending past the 600ms rotation cycle to verify onEnd continues spinning.
    await tester.pump(const Duration(milliseconds: 650));
    final turns2 = tester.widget<AnimatedRotation>(spinnerFinder).turns;
    expect(turns2, greaterThan(turns1));

    // Complete second fetch and verify refreshed batch renders and spinner stops cleanly.
    pendingSecondFetch.complete();
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 700));
    expect(repo.fetchCount, greaterThanOrEqualTo(2));
    expect(find.text('Mock Part A 20'), findsOneWidget);

    final settledTurns = tester.widget<AnimatedRotation>(spinnerFinder).turns;
    await tester.pump(const Duration(milliseconds: 700));
    expect(
      tester.widget<AnimatedRotation>(spinnerFinder).turns,
      settledTurns,
    );
  });
}
