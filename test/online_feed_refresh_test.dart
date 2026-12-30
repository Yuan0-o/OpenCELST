import 'dart:async';
import 'dart:convert';

import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:opencelst/core/ai/ai_paper_service.dart';
import 'package:opencelst/core/auth/xf_key_pool.dart';
import 'package:opencelst/core/models/celst_paper.dart';
import 'package:opencelst/core/models/exam_result.dart';
import 'package:opencelst/core/papers/paper_repository.dart';
import 'package:opencelst/ui/ios/ios_ui.dart';
import 'package:opencelst/ui/screens/home_screen.dart';
import 'package:opencelst/ui/screens/section_training_tab_view.dart';
import 'package:opencelst/ui/theme/celst_theme.dart';
import 'package:shared_preferences/shared_preferences.dart';

class _FakeOnlineBankRepository extends PaperRepository {
  int fetchCount = 0;
  String? lastKind;
  Completer<void>? pendingSecondFetch;
  final bool failDownload;
  List<OnlinePaperEntry> batch;

  _FakeOnlineBankRepository(
    this.batch, {
    this.pendingSecondFetch,
    this.failDownload = false,
  });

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

  @override
  Future<CelstPaper> downloadOnlinePaper(OnlinePaperEntry entry) async {
    if (failDownload) {
      throw StateError('mock download failed');
    }
    return super.downloadOnlinePaper(entry);
  }
}

void main() {
  setUp(() {
    SharedPreferences.setMockInitialValues({});
  });

  tearDown(CelstToast.clearAll);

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
    final ringFinder = find.byKey(const Key('online-feed-refresh-ring'));
    expect(spinnerFinder, findsOneWidget);
    expect(refreshFinder, findsOneWidget);
    expect(ringFinder, findsNothing);

    final beforeTurns = tester.widget<AnimatedRotation>(spinnerFinder).turns;
    await tester.ensureVisible(refreshFinder);
    await tester.tap(refreshFinder);
    await tester.pump();
    final afterTurns = tester.widget<AnimatedRotation>(spinnerFinder).turns;
    expect(afterTurns, greaterThan(beforeTurns));
    expect(ringFinder, findsOneWidget);

    // Minimum visible spin duration keeps the ring active even when network returns instantly.
    await tester.pump(const Duration(milliseconds: 200));
    expect(ringFinder, findsOneWidget);

    await tester.pump(const Duration(milliseconds: 500));
    expect(repo.fetchCount, greaterThanOrEqualTo(2));
    expect(ringFinder, findsNothing);
    expect(find.byIcon(Icons.refresh_rounded), findsOneWidget);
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
    final ringFinder =
        find.byKey(const Key('section-online-bank-refresh-ring'));
    expect(spinnerFinder, findsOneWidget);
    expect(refreshFinder, findsOneWidget);
    expect(ringFinder, findsNothing);

    final turns0 = tester.widget<AnimatedRotation>(spinnerFinder).turns;
    await tester.ensureVisible(refreshFinder);
    await tester.tap(refreshFinder);
    await tester.pump();
    final turns1 = tester.widget<AnimatedRotation>(spinnerFinder).turns;
    expect(turns1, greaterThan(turns0));
    expect(ringFinder, findsOneWidget);

    // Keep second fetch pending past the 600ms rotation cycle to verify onEnd continues spinning.
    await tester.pump(const Duration(milliseconds: 650));
    final turns2 = tester.widget<AnimatedRotation>(spinnerFinder).turns;
    expect(turns2, greaterThan(turns1));
    expect(ringFinder, findsOneWidget);

    // Complete second fetch and verify refreshed batch renders and spinner stops cleanly.
    pendingSecondFetch.complete();
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 700));
    expect(repo.fetchCount, greaterThanOrEqualTo(2));
    expect(ringFinder, findsNothing);
    expect(find.text('Mock Part A 20'), findsOneWidget);

    final settledTurns = tester.widget<AnimatedRotation>(spinnerFinder).turns;
    await tester.pump(const Duration(milliseconds: 700));
    expect(
      tester.widget<AnimatedRotation>(spinnerFinder).turns,
      settledTurns,
    );
  });

  testWidgets(
      'HomeScreen 换一批 shows static ring without infinite loop when disableAnimations is true',
      (tester) async {
    tester.view.physicalSize = const Size(390, 2200);
    tester.view.devicePixelRatio = 1.0;
    addTearDown(tester.view.reset);

    final mockPapers = List<OnlinePaperEntry>.generate(
      20,
      (i) => OnlinePaperEntry(
        id: 'mock-bank-da-${i + 1}',
        title: 'Mock Bank Paper ${i + 1}',
        url:
            'https://api.opencelst.cv/api/exercises/mock-bank-da-${i + 1}/download',
        category: 'online_bank',
        sourceType: 'online_bank',
        sourceLabel: 'Coverr',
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
        home: MediaQuery(
          data: const MediaQueryData(
            size: Size(390, 2200),
            disableAnimations: true,
          ),
          child: HomeScreen(
            keyPool: keyPool,
            paperRepository: repo,
            aiPaperService: aiSvc,
            onEnterSoundCheck: (_) {},
          ),
        ),
      ),
    );

    await tester.pump();
    await tester.pump(const Duration(milliseconds: 200));

    final spinnerFinder = find.byKey(const Key('online-feed-refresh-spinner'));
    final refreshFinder = find.byKey(const Key('online-feed-refresh-button'));
    final ringFinder = find.byKey(const Key('online-feed-refresh-ring'));
    expect(spinnerFinder, findsOneWidget);
    expect(refreshFinder, findsOneWidget);
    expect(ringFinder, findsNothing);

    final turns0 = tester.widget<AnimatedRotation>(spinnerFinder).turns;
    await tester.ensureVisible(refreshFinder);
    await tester.tap(refreshFinder);
    await tester.pump();
    final turns1 = tester.widget<AnimatedRotation>(spinnerFinder).turns;
    expect(turns1, turns0 + 1.0);
    expect(ringFinder, findsOneWidget);

    await tester.pump(const Duration(milliseconds: 650));
    expect(tester.widget<AnimatedRotation>(spinnerFinder).turns, turns1);
    expect(ringFinder, findsOneWidget);

    pendingSecondFetch.complete();
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 100));
    expect(ringFinder, findsNothing);
    expect(find.text('Mock Bank Paper 20'), findsOneWidget);
  });

  testWidgets(
      'HomeScreen online paper load failure shows inline prompt and bottom popup for 3s then auto-dismisses',
      (tester) async {
    tester.view.physicalSize = const Size(390, 2200);
    tester.view.devicePixelRatio = 1.0;
    addTearDown(tester.view.reset);

    final mockPapers = List<OnlinePaperEntry>.generate(
      4,
      (i) => OnlinePaperEntry(
        id: 'mock-fail-bank-${i + 1}',
        title: 'Mock Bank Paper ${i + 1}',
        url:
            'https://api.opencelst.cv/api/exercises/mock-fail-bank-${i + 1}/download.zip',
        category: 'online_bank',
        sourceType: 'online_bank',
        sourceLabel: 'AI 模拟卷',
        createdAt: '2026-12-29',
      ),
    );
    final repo = _FakeOnlineBankRepository(mockPapers, failDownload: true);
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

    final cardFinder = find.text('Mock Bank Paper 1');
    await tester.ensureVisible(cardFinder);
    await tester.tap(cardFinder);
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 250));

    final practiceBtn = find.text('自由练习');
    expect(practiceBtn, findsOneWidget);
    await tester.tap(practiceBtn);
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 100));

    expect(find.text('加载在线试卷失败'), findsOneWidget);
    expect(find.text('加载在线试卷失败，请稍后重试'), findsOneWidget);
    expect(find.byIcon(Icons.error_outline_rounded), findsOneWidget);

    await tester.pump(const Duration(milliseconds: 2400));
    expect(find.text('加载在线试卷失败'), findsOneWidget);
    expect(find.text('加载在线试卷失败，请稍后重试'), findsOneWidget);
    expect(find.byIcon(Icons.error_outline_rounded), findsOneWidget);

    await tester.pump(const Duration(milliseconds: 700));
    expect(find.text('加载在线试卷失败'), findsNothing);
    expect(find.text('加载在线试卷失败，请稍后重试'), findsNothing);
    expect(find.byIcon(Icons.error_outline_rounded), findsNothing);
  });

  testWidgets(
      'SectionTrainingDetailPage online bank load failure shows inline prompt and bottom popup for 3s then auto-dismisses',
      (tester) async {
    tester.view.physicalSize = const Size(390, 2200);
    tester.view.devicePixelRatio = 1.0;
    addTearDown(tester.view.reset);

    final mockPapers = List<OnlinePaperEntry>.generate(
      4,
      (i) => OnlinePaperEntry(
        id: 'mock-fail-part-a-${i + 1}',
        title: 'Mock Part A ${i + 1}',
        url:
            'https://api.opencelst.cv/api/exercises/mock-fail-part-a-${i + 1}/download.zip',
        category: 'online_bank',
        sourceType: 'online_bank',
        sourceLabel: 'AI 模拟卷',
        createdAt: '2026-12-29',
      ),
    );
    final repo = _FakeOnlineBankRepository(mockPapers, failDownload: true);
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

    final cardFinder = find.text('Mock Part A 1');
    await tester.ensureVisible(cardFinder);
    await tester.tap(cardFinder);
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 250));

    final startBtn = find.text('开始练习');
    expect(startBtn, findsOneWidget);
    await tester.tap(startBtn);
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 100));

    expect(find.text('加载题目失败，请稍后重试'), findsNWidgets(2));
    expect(find.byIcon(Icons.error_outline_rounded), findsOneWidget);

    await tester.pump(const Duration(milliseconds: 2400));
    expect(find.text('加载题目失败，请稍后重试'), findsNWidgets(2));
    expect(find.byIcon(Icons.error_outline_rounded), findsOneWidget);

    await tester.pump(const Duration(milliseconds: 700));
    expect(find.text('加载题目失败，请稍后重试'), findsNothing);
    expect(find.byIcon(Icons.error_outline_rounded), findsNothing);
  });

  testWidgets(
      'HomeScreen keeps 在线题库 entry visible with retry button when initial fetch is empty',
      (tester) async {
    tester.view.physicalSize = const Size(390, 2200);
    tester.view.devicePixelRatio = 1.0;
    addTearDown(tester.view.reset);

    final repo = _FakeOnlineBankRepository(const []);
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
    expect(find.text('在线题库暂未加载'), findsOneWidget);
    final retryFinder = find.byKey(const Key('online-feed-retry-button'));
    expect(retryFinder, findsOneWidget);

    repo.batch = const [
      OnlinePaperEntry(
        id: 'recovered-bank-1',
        title: 'Recovered Bank Paper 1',
        url: 'https://api.opencelst.cv/api/exercises/recovered-bank-1/download.zip',
        category: 'online_bank',
        sourceType: 'online_bank',
        sourceLabel: 'Coverr',
        createdAt: '2026-12-30',
      ),
    ];

    await tester.ensureVisible(retryFinder);
    await tester.tap(retryFinder);
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 700));

    expect(find.text('Recovered Bank Paper 1'), findsOneWidget);
    expect(find.byKey(const Key('online-feed-retry-button')), findsNothing);
  });

  testWidgets(
      'SectionTrainingDetailPage keeps 更多在线资源 entry visible with retry button when initial fetch is empty',
      (tester) async {
    tester.view.physicalSize = const Size(390, 2200);
    tester.view.devicePixelRatio = 1.0;
    addTearDown(tester.view.reset);

    final repo = _FakeOnlineBankRepository(const []);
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
    expect(find.text('在线资源暂未加载'), findsOneWidget);
    final retryFinder =
        find.byKey(const Key('section-online-bank-retry-button'));
    expect(retryFinder, findsOneWidget);

    repo.batch = const [
      OnlinePaperEntry(
        id: 'recovered-part-a-1',
        title: 'Recovered Part A 1',
        url: 'https://api.opencelst.cv/api/exercises/recovered-part-a-1/download.zip',
        category: 'online_bank',
        sourceType: 'online_bank',
        sourceLabel: 'Coverr',
        createdAt: '2026-12-30',
      ),
    ];

    await tester.ensureVisible(retryFinder);
    await tester.tap(retryFinder);
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 700));

    expect(find.text('Recovered Part A 1'), findsOneWidget);
    expect(
      find.byKey(const Key('section-online-bank-retry-button')),
      findsNothing,
    );
  });

  test(
      'PaperRepository.fetchOnlineBankWithRetry parses non-bool hasPartAVideo and retries transient failures',
      () async {
    var calls = 0;
    final mockClient = MockClient((req) async {
      calls += 1;
      if (calls == 1) {
        return http.Response('upstream error', 503);
      }
      return http.Response(
        jsonEncode({
          'ok': true,
          'items': [
            {
              'id': 'bank-int-bool',
              'title': 'Int Flag Paper',
              'url': '/api/exercises/bank-int-bool/download.zip',
              'sourceLabel': 'Coverr',
              'hasPartAVideo': 1,
              'createdAt': '2026-12-30',
            },
            {
              'id': 'bank-str-bool',
              'title': 'String Flag Paper',
              'url': '/api/exercises/bank-str-bool/download.zip',
              'sourceLabel': 'Gradient_Fallback',
              'hasPartAVideo': 'false',
              'createdAt': '2026-12-30',
            },
            {
              'id': 'bank-empty-url',
              'title': 'Broken Item',
              'url': '',
            },
          ],
        }),
        200,
        headers: {'content-type': 'application/json; charset=utf-8'},
      );
    });

    final repo = PaperRepository();
    final items = await repo.fetchOnlineBankWithRetry(
      'https://api.opencelst.cv',
      kind: 'part_a',
      limit: 10,
      client: mockClient,
      maxAttempts: 2,
      retryDelay: Duration.zero,
    );

    expect(calls, 2);
    expect(items.length, 2);
    expect(items[0].id, 'bank-int-bool');
    expect(items[0].hasPartAVideo, isTrue);
    expect(
      items[0].url,
      'https://api.opencelst.cv/api/exercises/bank-int-bool/download.zip',
    );
    expect(items[1].id, 'bank-str-bool');
    expect(items[1].hasPartAVideo, isFalse);
    expect(items[1].sourceLabel, 'AI 模拟卷');
  });
}
