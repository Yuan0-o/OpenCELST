import 'dart:convert';

import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:opencelst/core/ai/ai_paper_service.dart';
import 'package:opencelst/core/auth/auth_controller.dart';
import 'package:opencelst/core/auth/xf_key_pool.dart';
import 'package:opencelst/core/models/celst_paper.dart';
import 'package:opencelst/core/models/exam_result.dart';
import 'package:opencelst/core/papers/paper_repository.dart';
import 'package:opencelst/ui/ios/ios_ui.dart';
import 'package:opencelst/ui/screens/home_screen.dart';
import 'package:opencelst/ui/screens/pro_membership_page.dart';
import 'package:opencelst/ui/screens/section_training_tab_view.dart';
import 'package:opencelst/ui/theme/celst_theme.dart';
import 'package:opencelst/ui/widgets/ai_paper_ready_dialog.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'test_fixtures.dart';

class _StubPaperRepository extends PaperRepository {
  final List<OnlinePaperEntry> onlineBankEntries;

  _StubPaperRepository({this.onlineBankEntries = const []});

  @override
  Future<List<OnlinePaperEntry>> fetchOnlineCatalog() async => const [
        OnlinePaperEntry(
          id: '2026-A',
          title: '2026 广东真题 A',
          url: 'https://example.com/2026-A.zip',
          year: 2026,
          category: 'real',
          isRealExam: true,
        ),
      ];

  @override
  Future<List<OnlinePaperEntry>> fetchOnlineScrapedFeed(
    String apiBaseUrl,
  ) async =>
      const [];

  @override
  Future<List<OnlinePaperEntry>> fetchOnlineBank(
    String apiBaseUrl, {
    String kind = 'full',
    int limit = 20,
    http.Client? client,
  }) async =>
      onlineBankEntries;

  @override
  Future<CelstPaper> downloadOnlinePaper(OnlinePaperEntry entry) async =>
      buildTestPaper();
}

class _InstantFakeAiPaperService extends AiPaperService {
  int generateCalls = 0;

  _InstantFakeAiPaperService(super.keyPool);

  @override
  Future<CelstPaper> generatePaper({
    String topic = '',
    ExamDifficulty difficulty = ExamDifficulty.standard,
    ExamSection section = ExamSection.full,
    void Function(String status)? onStatus,
    void Function(AiGenerationProgress progress)? onProgress,
    AiGenerationCancelToken? cancelToken,
  }) async {
    generateCalls += 1;
    final base = buildTestPaper();
    return CelstPaper(
      id: 'celst-ai-session-$generateCalls',
      title: 'AI 模拟卷 #$generateCalls',
      description: base.description,
      partA: base.partA,
      partB: base.partB,
      partC: base.partC,
    );
  }
}

Future<AuthController> _buildAuth({
  required bool isPro,
  required int aiGenUsed,
  required int? aiGenLimit,
  required int? aiGenRemaining,
  int dailyExamUsed = 0,
  int? dailyExamRemaining,
}) async {
  final client = MockClient((req) async {
    if (req.url.path == '/api/auth/me') {
      return http.Response(
        jsonEncode({
          'ok': true,
          'user': {
            'user_id': isPro ? '10000001' : '10000009',
            'username': isPro ? 'ProUser' : 'FreeUser',
            'avatar_initial': isPro ? 'P' : 'F',
            'is_pro': isPro,
            'pro_permanent': false,
            'pro_status': isPro ? 'active' : 'free',
            'created_at': 1760000000,
            'quota': {
              'free_real_papers': ['2026-A', '2026-B'],
              'ai_gen_used': aiGenUsed,
              'ai_gen_limit': aiGenLimit,
              'ai_gen_remaining': aiGenRemaining,
              'daily_exam_used': dailyExamUsed,
              'daily_exam_limit': isPro ? null : 2,
              'daily_exam_remaining': isPro ? null : (dailyExamRemaining ?? 2),
              'daily_exam_day': '2026-12-29',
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
  addTearDown(auth.dispose);
  await auth.refreshMe();
  return auth;
}

void _expectNoSmallPrintQuotaNotes() {
  for (final forbidden in const ['免费版', '限 1 次', '仅限', '仅支持 1 次', '剩余 1/1']) {
    expect(
      find.textContaining(forbidden),
      findsNothing,
      reason: 'Unexpected small-print quota annotation containing "$forbidden"',
    );
  }
}

void main() {
  setUp(() {
    SharedPreferences.setMockInitialValues({});
  });

  tearDown(() {
    CelstToast.hideCurrent();
  });

  Future<void> pumpUi(WidgetTester tester) async {
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 300));
  }

  testWidgets(
      'HomeScreen free user with remaining quota opens AI dialog without small-print notes and blocks 2nd attempt even with stale quota',
      (tester) async {
    tester.view.physicalSize = const Size(390, 844);
    tester.view.devicePixelRatio = 1.0;
    addTearDown(tester.view.reset);

    final auth = await _buildAuth(
      isPro: false,
      aiGenUsed: 0,
      aiGenLimit: 1,
      aiGenRemaining: 1,
    );
    final keyPool = XfKeyPool();
    final aiSvc = _InstantFakeAiPaperService(keyPool);

    await tester.pumpWidget(
      MaterialApp(
        theme: CelstColors.theme(),
        home: HomeScreen(
          keyPool: keyPool,
          paperRepository: _StubPaperRepository(),
          aiPaperService: aiSvc,
          authController: auth,
          onEnterSoundCheck: (_) {},
        ),
      ),
    );
    await pumpUi(tester);

    // Button area must have no small-print AI quota annotation.
    _expectNoSmallPrintQuotaNotes();

    await tester.ensureVisible(find.text('AI 生成新卷'));
    await tester.tap(find.text('AI 生成新卷'));
    await pumpUi(tester);

    expect(find.text('AI 生成模拟卷'), findsOneWidget);
    _expectNoSmallPrintQuotaNotes();

    // Complete 1st AI generation while /api/auth/me stays stale at remaining=1.
    await tester.tap(find.text('立即生成'));
    await pumpUi(tester);
    expect(aiSvc.generateCalls, 1);
    expect(find.byKey(AiPaperReadyDialog.dialogKey), findsOneWidget);
    _expectNoSmallPrintQuotaNotes();
    await tester.tap(find.byKey(AiPaperReadyDialog.laterButtonKey));
    await pumpUi(tester);

    // 2nd tap must be immediately blocked and navigate directly to ProMembershipPage.
    await tester.ensureVisible(find.text('AI 生成新卷'));
    await tester.tap(find.text('AI 生成新卷'));
    await pumpUi(tester);
    await pumpUi(tester);

    expect(find.byType(ProMembershipPage), findsOneWidget);
    expect(find.text('开通 OpenCELST Premium'), findsNothing);
    expect(find.text('AI 生成模拟卷'), findsNothing);
    expect(aiSvc.generateCalls, 1);

    // Pressing Back returns to HomeScreen (not Account tab).
    await tester.tap(find.byTooltip('返回'));
    await pumpUi(tester);
    await pumpUi(tester);
    expect(find.byType(ProMembershipPage), findsNothing);
    expect(find.text('AI 生成新卷'), findsOneWidget);
    expect(find.text('账号与安全'), findsNothing);
  });

  testWidgets('HomeScreen free user with exhausted quota is blocked immediately',
      (tester) async {
    tester.view.physicalSize = const Size(390, 844);
    tester.view.devicePixelRatio = 1.0;
    addTearDown(tester.view.reset);

    final auth = await _buildAuth(
      isPro: false,
      aiGenUsed: 1,
      aiGenLimit: 1,
      aiGenRemaining: 0,
    );
    final keyPool = XfKeyPool();
    final aiSvc = _InstantFakeAiPaperService(keyPool);

    await tester.pumpWidget(
      MaterialApp(
        theme: CelstColors.theme(),
        home: HomeScreen(
          keyPool: keyPool,
          paperRepository: _StubPaperRepository(),
          aiPaperService: aiSvc,
          authController: auth,
          onEnterSoundCheck: (_) {},
        ),
      ),
    );
    await pumpUi(tester);

    await tester.ensureVisible(find.text('AI 生成新卷'));
    await tester.tap(find.text('AI 生成新卷'));
    await pumpUi(tester);
    await pumpUi(tester);

    expect(find.byType(ProMembershipPage), findsOneWidget);
    expect(find.text('开通 OpenCELST Premium'), findsNothing);
    expect(find.text('AI 生成模拟卷'), findsNothing);
    expect(aiSvc.generateCalls, 0);

    // Pressing Back returns to HomeScreen (not Account tab).
    await tester.tap(find.byTooltip('返回'));
    await pumpUi(tester);
    await pumpUi(tester);
    expect(find.byType(ProMembershipPage), findsNothing);
    expect(find.text('AI 生成新卷'), findsOneWidget);
    expect(find.text('账号与安全'), findsNothing);
  });

  testWidgets(
      'SectionTrainingDetailPage allows fresh free user with no small-print notes and blocks exhausted or session-used free user',
      (tester) async {
    tester.view.physicalSize = const Size(390, 844);
    tester.view.devicePixelRatio = 1.0;
    addTearDown(tester.view.reset);

    final freshAuth = await _buildAuth(
      isPro: false,
      aiGenUsed: 0,
      aiGenLimit: 1,
      aiGenRemaining: 1,
    );
    final keyPool = XfKeyPool();
    final aiSvc = _InstantFakeAiPaperService(keyPool);
    final sessionIds = <String>{};

    await tester.pumpWidget(
      MaterialApp(
        theme: CelstColors.theme(),
        home: SectionTrainingDetailPage(
          key: const ValueKey('section-fresh'),
          section: ExamSection.partA,
          catalogPapers: const [],
          sectionAiEntries: const [],
          paperCache: <String, CelstPaper>{},
          sessionGeneratedAiPaperIds: sessionIds,
          paperRepository: _StubPaperRepository(),
          aiPaperService: aiSvc,
          keyPool: keyPool,
          authController: freshAuth,
          onStartTraining: (_, __) {},
        ),
      ),
    );
    await pumpUi(tester);
    _expectNoSmallPrintQuotaNotes();

    await tester.ensureVisible(find.text('AI 生成 Part A 专项'));
    await tester.tap(find.text('AI 生成 Part A 专项'));
    await pumpUi(tester);
    expect(find.text('立即生成'), findsOneWidget);
    _expectNoSmallPrintQuotaNotes();

    // Generate 1st section paper while /api/auth/me stays stale at remaining=1.
    await tester.tap(find.text('立即生成'));
    await pumpUi(tester);
    expect(aiSvc.generateCalls, 1);
    expect(sessionIds, isNotEmpty);
    expect(find.byKey(AiPaperReadyDialog.dialogKey), findsOneWidget);
    _expectNoSmallPrintQuotaNotes();
    await tester.tap(find.byKey(AiPaperReadyDialog.laterButtonKey));
    await pumpUi(tester);

    // 2nd tap in the same session must be blocked and navigate to ProMembershipPage.
    await tester.ensureVisible(find.text('AI 生成 Part A 专项'));
    await tester.tap(find.text('AI 生成 Part A 专项'));
    await pumpUi(tester);
    await pumpUi(tester);
    expect(find.byType(ProMembershipPage), findsOneWidget);
    expect(find.text('开通 OpenCELST Premium'), findsNothing);
    expect(find.text('立即生成'), findsNothing);
    expect(aiSvc.generateCalls, 1);

    // Pressing Back returns to SectionTrainingDetailPage.
    await tester.tap(find.byTooltip('返回'));
    await pumpUi(tester);
    await pumpUi(tester);
    expect(find.byType(ProMembershipPage), findsNothing);
    expect(find.text('AI 生成 Part A 专项'), findsOneWidget);

    // Exhausted quota (even with empty sessionIds) must also be blocked.
    final exhaustedAuth = await _buildAuth(
      isPro: false,
      aiGenUsed: 1,
      aiGenLimit: 1,
      aiGenRemaining: 0,
    );
    await tester.pumpWidget(
      MaterialApp(
        theme: CelstColors.theme(),
        home: SectionTrainingDetailPage(
          key: const ValueKey('section-exhausted'),
          section: ExamSection.partA,
          catalogPapers: const [],
          sectionAiEntries: const [],
          paperCache: <String, CelstPaper>{},
          sessionGeneratedAiPaperIds: <String>{},
          paperRepository: _StubPaperRepository(),
          aiPaperService: aiSvc,
          keyPool: keyPool,
          authController: exhaustedAuth,
          onStartTraining: (_, __) {},
        ),
      ),
    );
    await pumpUi(tester);
    await tester.ensureVisible(find.text('AI 生成 Part A 专项'));
    await tester.tap(find.text('AI 生成 Part A 专项'));
    await pumpUi(tester);
    await pumpUi(tester);
    expect(find.byType(ProMembershipPage), findsOneWidget);
    expect(find.text('开通 OpenCELST Premium'), findsNothing);
    expect(find.text('立即生成'), findsNothing);

    await tester.tap(find.byTooltip('返回'));
    await pumpUi(tester);
    await pumpUi(tester);
    expect(find.byType(ProMembershipPage), findsNothing);
    expect(find.text('AI 生成 Part A 专项'), findsOneWidget);
  });

  testWidgets('Pro user is never blocked even with non-empty sessionGeneratedAiPaperIds',
      (tester) async {
    tester.view.physicalSize = const Size(390, 844);
    tester.view.devicePixelRatio = 1.0;
    addTearDown(tester.view.reset);

    final proAuth = await _buildAuth(
      isPro: true,
      aiGenUsed: 5,
      aiGenLimit: null,
      aiGenRemaining: null,
    );
    final keyPool = XfKeyPool();
    final aiSvc = _InstantFakeAiPaperService(keyPool);

    await tester.pumpWidget(
      MaterialApp(
        theme: CelstColors.theme(),
        home: SectionTrainingDetailPage(
          section: ExamSection.partA,
          catalogPapers: const [],
          sectionAiEntries: const [],
          paperCache: <String, CelstPaper>{},
          sessionGeneratedAiPaperIds: <String>{'celst-ai-previous'},
          paperRepository: _StubPaperRepository(),
          aiPaperService: aiSvc,
          keyPool: keyPool,
          authController: proAuth,
          onStartTraining: (_, __) {},
        ),
      ),
    );
    await pumpUi(tester);
    await tester.ensureVisible(find.text('AI 生成 Part A 专项'));
    await tester.tap(find.text('AI 生成 Part A 专项'));
    await pumpUi(tester);
    expect(find.text('立即生成'), findsOneWidget);
    expect(find.text('开通 OpenCELST Premium'), findsNothing);
  });

  testWidgets(
      'online bank cards jump directly to ProMembershipPage without dialogs when daily quota is exhausted',
      (tester) async {
    tester.view.physicalSize = const Size(390, 844);
    tester.view.devicePixelRatio = 1.0;
    addTearDown(tester.view.reset);

    final auth = await _buildAuth(
      isPro: false,
      aiGenUsed: 0,
      aiGenLimit: 1,
      aiGenRemaining: 1,
      dailyExamUsed: 2,
      dailyExamRemaining: 0,
    );
    final keyPool = XfKeyPool();
    final aiSvc = _InstantFakeAiPaperService(keyPool);
    const onlineEntry = OnlinePaperEntry(
      id: 'online-bank-1',
      title: '在线模拟卷 Alpha',
      url: 'https://example.com/online-bank-1.zip',
      category: 'online_bank',
      sourceLabel: '在线题库',
      createdAt: '2026-12-29',
    );
    final repo = _StubPaperRepository(onlineBankEntries: const [onlineEntry]);

    await tester.pumpWidget(
      MaterialApp(
        theme: CelstColors.theme(),
        home: HomeScreen(
          keyPool: keyPool,
          paperRepository: repo,
          aiPaperService: aiSvc,
          authController: auth,
          onEnterSoundCheck: (_) {},
        ),
      ),
    );
    await pumpUi(tester);
    await pumpUi(tester);

    final homeCard = find.text('在线模拟卷 Alpha');
    expect(homeCard, findsOneWidget);
    await tester.ensureVisible(homeCard);
    await tester.tap(homeCard);
    await pumpUi(tester);
    await pumpUi(tester);

    expect(find.byType(CelstAlertDialog), findsNothing);
    expect(find.byType(ProMembershipPage), findsOneWidget);

    await tester.tap(find.byTooltip('返回'));
    await pumpUi(tester);
    await pumpUi(tester);
    expect(find.byType(ProMembershipPage), findsNothing);
    expect(find.text('在线模拟卷 Alpha'), findsOneWidget);

    await tester.pumpWidget(
      MaterialApp(
        theme: CelstColors.theme(),
        home: SectionTrainingDetailPage(
          key: const ValueKey('section-online-quota-exhausted'),
          section: ExamSection.partA,
          catalogPapers: const [],
          sectionAiEntries: const [],
          paperCache: <String, CelstPaper>{},
          sessionGeneratedAiPaperIds: <String>{},
          paperRepository: repo,
          aiPaperService: aiSvc,
          keyPool: keyPool,
          authController: auth,
          onStartTraining: (_, __) {},
        ),
      ),
    );
    await pumpUi(tester);
    await pumpUi(tester);

    final sectionCard = find.text('在线模拟卷 Alpha');
    expect(sectionCard, findsOneWidget);
    await tester.ensureVisible(sectionCard);
    await tester.tap(sectionCard);
    await pumpUi(tester);
    await pumpUi(tester);

    expect(find.byType(CelstAlertDialog), findsNothing);
    expect(find.byType(ProMembershipPage), findsOneWidget);

    await tester.tap(find.byTooltip('返回'));
    await pumpUi(tester);
    await pumpUi(tester);
    expect(find.byType(ProMembershipPage), findsNothing);
    expect(find.text('在线模拟卷 Alpha'), findsOneWidget);
  });
}
