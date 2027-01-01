import 'dart:convert';

import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:opencelst/core/ai/ai_paper_service.dart';
import 'package:opencelst/core/ai/background_paper_job_manager.dart';
import 'package:opencelst/core/announcement/announcement_service.dart';
import 'package:opencelst/core/auth/auth_controller.dart';
import 'package:opencelst/core/auth/xf_key_pool.dart';
import 'package:opencelst/core/models/celst_paper.dart';
import 'package:opencelst/core/models/exam_result.dart';
import 'package:opencelst/core/papers/paper_repository.dart';
import 'package:opencelst/core/update/app_update_manager.dart';
import 'package:opencelst/main.dart' show OpenCelstApp;
import 'package:opencelst/ui/ios/ios_ui.dart';
import 'package:opencelst/ui/screens/exam_flow_screen.dart';
import 'package:opencelst/ui/screens/home_screen.dart';
import 'package:opencelst/ui/screens/section_training_tab_view.dart';
import 'package:opencelst/ui/screens/sound_check_screen.dart';
import 'package:opencelst/ui/theme/celst_theme.dart';
import 'package:opencelst/ui/widgets/ai_paper_ready_dialog.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'test_fixtures.dart';

class _StubPaperRepository extends PaperRepository {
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
      const [];

  @override
  Future<CelstPaper> downloadOnlinePaper(OnlinePaperEntry entry) async =>
      buildTestPaper();
}

class _FakeAiPaperService extends AiPaperService {
  List<Map<String, dynamic>> jobsResponse = const [];
  final Map<String, CelstPaper> papersByJobId = {};
  int generateCalls = 0;

  _FakeAiPaperService(super.keyPool);

  @override
  Future<List<Map<String, dynamic>>> listUserJobs() async => jobsResponse;

  @override
  Future<void> ackJobById(String jobId) async {}

  @override
  Future<CelstPaper?> downloadFinishedJobPaper(
    String jobId, {
    String? downloadUrl,
    String? paperId,
  }) async {
    return papersByJobId[jobId];
  }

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
      id: 'ai-fg-$generateCalls',
      title: section.isSectionTraining
          ? 'AI ${section.shortLabel} 测试专项 #$generateCalls'
          : 'AI 模拟卷 #$generateCalls',
      description: base.description,
      partA: base.partA,
      partB: base.partB,
      partC: base.partC,
    );
  }
}

CelstPaper _makePaper(String id, String title) {
  final base = buildTestPaper();
  return CelstPaper(
    id: id,
    title: title,
    description: base.description,
    partA: base.partA,
    partB: base.partB,
    partC: base.partC,
  );
}

AnnouncementService _emptyAnnouncementService() => AnnouncementService(
      httpClient: MockClient(
        (_) async => http.Response(
          jsonEncode({'ok': true, 'announcement': null}),
          200,
          headers: const {'content-type': 'application/json; charset=utf-8'},
        ),
      ),
    );

Future<AuthController> _buildAuthenticatedController({
  bool isPro = true,
  int dailyExamRemaining = 2,
}) async {
  final client = MockClient((req) async {
    if (req.url.path == '/api/auth/me' ||
        req.url.path == '/api/account/exam/start') {
      return http.Response(
        jsonEncode({
          'ok': true,
          'user': {
            'user_id': '10000001',
            'username': isPro ? 'ProUser' : 'FreeUser',
            'avatar_initial': isPro ? 'P' : 'F',
            'is_pro': isPro,
            'pro_permanent': false,
            'pro_status': isPro ? 'active' : 'free',
            'created_at': 1760000000,
            'quota': {
              'free_real_papers': ['2026-A', '2026-B'],
              'ai_gen_used': 0,
              'ai_gen_limit': isPro ? null : 1,
              'ai_gen_remaining': isPro ? null : 1,
              'daily_exam_used': 0,
              'daily_exam_limit': isPro ? null : 2,
              'daily_exam_remaining': isPro ? null : dailyExamRemaining,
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

Future<void> _pumpTicks(
  WidgetTester tester, {
  int count = 6,
  Duration step = const Duration(milliseconds: 60),
}) async {
  for (var i = 0; i < count; i++) {
    await tester.pump(step);
  }
}

void _expectNoSmallPrintNotes() {
  for (final forbidden in const ['免费版', '限 1 次', '仅限', '仅支持 1 次', '剩余 1/1']) {
    expect(find.textContaining(forbidden), findsNothing);
  }
}

void _transitionLifecycle(WidgetTester tester, AppLifecycleState target) {
  const order = <AppLifecycleState>[
    AppLifecycleState.resumed,
    AppLifecycleState.inactive,
    AppLifecycleState.hidden,
    AppLifecycleState.paused,
  ];
  final current = tester.binding.lifecycleState ?? AppLifecycleState.resumed;
  final fromIdx = order.indexOf(current);
  final toIdx = order.indexOf(target);
  if (fromIdx < 0 || toIdx < 0 || fromIdx == toIdx) {
    if (current != target) {
      tester.binding.handleAppLifecycleStateChanged(target);
    }
    return;
  }
  final step = toIdx > fromIdx ? 1 : -1;
  for (var i = fromIdx + step; i != toIdx + step; i += step) {
    tester.binding.handleAppLifecycleStateChanged(order[i]);
  }
}

void main() {
  setUp(() {
    SharedPreferences.setMockInitialValues({
      'oc_mic_permission_requested_v1': true,
    });
  });

  tearDown(() {
    CelstToast.hideCurrent();
  });

  group('BackgroundPaperJobManager', () {
    test('emits single notification and queues prompt on background completion',
        () async {
      final keyPool = XfKeyPool();
      final svc = _FakeAiPaperService(keyPool);
      await svc.saveConfig(
        const AiPaperConfig(apiBaseUrl: 'https://api.opencelst.cv'),
      );
      final notifications = <Map<String, String?>>[];
      final mgr = BackgroundPaperJobManager(
        service: svc,
        systemNotificationOverride: ({
          required title,
          required body,
          payload,
          tag,
        }) async {
          notifications.add({
            'title': title,
            'body': body,
            'payload': payload,
            'tag': tag,
          });
        },
      );
      addTearDown(mgr.dispose);

      final paper = _makePaper('paper-bg-1', '云端科技主题卷');
      svc.jobsResponse = [
        {
          'job_id': 'job-bg-1',
          'paper_id': paper.id,
          'section': 'full',
          'status': 'running',
          'progress': 40,
          'message': '生成中',
        },
      ];
      await mgr.syncNow();
      expect(notifications, isEmpty);
      expect(mgr.pendingReadyPrompt, isNull);

      svc.papersByJobId['job-bg-1'] = paper;
      svc.jobsResponse = [
        {
          'job_id': 'job-bg-1',
          'paper_id': paper.id,
          'section': 'full',
          'status': 'succeeded',
          'progress': 100,
          'message': '已完成',
        },
      ];
      await mgr.syncNow();
      await mgr.syncNow();

      expect(notifications.length, 1);
      expect(notifications.first['title'], contains('AI 模拟全卷已生成'));
      expect(notifications.first['body'], contains('云端科技主题卷'));
      expect(mgr.pendingReadyPrompt?.paper.id, 'paper-bg-1');
      expect(mgr.pendingReadyPrompt?.jobId, 'job-bg-1');

      final taken = mgr.takeNextPendingReadyPrompt();
      expect(taken?.paper.id, 'paper-bg-1');
      expect(mgr.pendingReadyPrompt, isNull);
    });

    test('deduplicates foreground completion against subsequent syncNow',
        () async {
      final keyPool = XfKeyPool();
      final svc = _FakeAiPaperService(keyPool);
      await svc.saveConfig(
        const AiPaperConfig(apiBaseUrl: 'https://api.opencelst.cv'),
      );
      final notifications = <String>[];
      final mgr = BackgroundPaperJobManager(
        service: svc,
        systemNotificationOverride: ({
          required title,
          required body,
          payload,
          tag,
        }) async {
          notifications.add(title);
        },
      );
      addTearDown(mgr.dispose);

      final paper = _makePaper('paper-dedup-1', '去重测试卷');
      mgr.recordCompletedPaper(
        paper: paper,
        section: 'part_b',
        sendSystemNotification: true,
      );
      expect(notifications.length, 1);
      expect(mgr.pendingReadyPrompt?.paper.id, 'paper-dedup-1');

      svc.papersByJobId['job-dedup-1'] = paper;
      svc.jobsResponse = [
        {
          'job_id': 'job-dedup-1',
          'paper_id': paper.id,
          'section': 'part_b',
          'status': 'succeeded',
          'progress': 100,
          'message': '已完成',
        },
      ];
      await mgr.syncNow();
      expect(notifications.length, 1);
      expect(mgr.pendingReadyPrompt?.paper.id, 'paper-dedup-1');
      mgr.takeNextPendingReadyPrompt();
      expect(mgr.pendingReadyPrompt, isNull);
    });

    test(
        'first sync ignores historical jobs but notifies job cached as active',
        () async {
      final keyPool = XfKeyPool();
      final svc = _FakeAiPaperService(keyPool);
      await svc.saveConfig(
        const AiPaperConfig(apiBaseUrl: 'https://api.opencelst.cv'),
      );

      // Fresh device with historical succeeded job: must stay silent.
      final freshNotifications = <String>[];
      final freshMgr = BackgroundPaperJobManager(
        service: svc,
        systemNotificationOverride: ({
          required title,
          required body,
          payload,
          tag,
        }) async {
          freshNotifications.add(title);
        },
      );
      addTearDown(freshMgr.dispose);

      final oldPaper = _makePaper('paper-old', '历史试卷');
      svc.papersByJobId['job-old'] = oldPaper;
      svc.jobsResponse = [
        {
          'job_id': 'job-old',
          'paper_id': oldPaper.id,
          'section': 'full',
          'status': 'succeeded',
          'progress': 100,
          'message': '已完成',
        },
      ];
      await freshMgr.loadCachedSnapshot();
      await freshMgr.syncNow();
      expect(freshNotifications, isEmpty);
      expect(freshMgr.pendingReadyPrompt, isNull);

      // Device that had an active job cached before restart: must notify & prompt.
      SharedPreferences.setMockInitialValues({
        'opencelst_active_paper_job_v1': jsonEncode({
          'job_id': 'job-restart-1',
          'paper_id': 'paper-restart-1',
          'section': 'part_a',
          'difficulty': 'standard',
          'status': 'running',
          'progress': 55,
          'message': '生成中',
        }),
      });
      final restartNotifications = <String>[];
      final restartMgr = BackgroundPaperJobManager(
        service: svc,
        systemNotificationOverride: ({
          required title,
          required body,
          payload,
          tag,
        }) async {
          restartNotifications.add(title);
        },
      );
      addTearDown(restartMgr.dispose);

      final restartPaper = _makePaper('paper-restart-1', '重启完成专项');
      svc.papersByJobId['job-restart-1'] = restartPaper;
      svc.jobsResponse = [
        {
          'job_id': 'job-restart-1',
          'paper_id': restartPaper.id,
          'section': 'part_a',
          'status': 'succeeded',
          'progress': 100,
          'message': '已完成',
        },
      ];
      await restartMgr.loadCachedSnapshot();
      await restartMgr.syncNow();
      expect(restartNotifications.length, 1);
      expect(restartMgr.pendingReadyPrompt?.paper.id, 'paper-restart-1');
    });

    test('recovers persisted pending prompt without duplicate notification',
        () async {
      final keyPool = XfKeyPool();
      final svc = _FakeAiPaperService(keyPool);
      await svc.saveConfig(
        const AiPaperConfig(apiBaseUrl: 'https://api.opencelst.cv'),
      );
      final paper = _makePaper('paper-persist-1', '持久化待提示卷');
      svc.papersByJobId['job-persist-1'] = paper;
      svc.jobsResponse = [
        {
          'job_id': 'job-persist-1',
          'paper_id': paper.id,
          'section': 'full',
          'status': 'succeeded',
          'progress': 100,
          'message': '已完成',
        },
      ];

      final n1 = <String>[];
      final mgr1 = BackgroundPaperJobManager(
        service: svc,
        systemNotificationOverride: ({
          required title,
          required body,
          payload,
          tag,
        }) async {
          n1.add(title);
        },
      );
      addTearDown(mgr1.dispose);
      mgr1.recordCompletedPaper(
        paper: paper,
        section: 'full',
        jobId: 'job-persist-1',
        sendSystemNotification: true,
      );
      await Future<void>.delayed(Duration.zero);
      expect(n1.length, 1);

      // Simulate cold restart before user handled the prompt.
      final n2 = <String>[];
      final mgr2 = BackgroundPaperJobManager(
        service: svc,
        systemNotificationOverride: ({
          required title,
          required body,
          payload,
          tag,
        }) async {
          n2.add(title);
        },
      );
      addTearDown(mgr2.dispose);
      await mgr2.loadCachedSnapshot();
      await mgr2.syncNow();
      expect(n2, isEmpty);
      expect(mgr2.pendingReadyPrompt?.paper.id, 'paper-persist-1');

      mgr2.markPromptHandled(jobId: 'job-persist-1');
      await Future<void>.delayed(Duration.zero);
      expect(mgr2.pendingReadyPrompt, isNull);
    });

    test(
        'trackStartedJob persists active job across cold restart and untrackCancelledJob clears it',
        () async {
      final keyPool = XfKeyPool();
      final svc = _FakeAiPaperService(keyPool);
      await svc.saveConfig(
        const AiPaperConfig(apiBaseUrl: 'https://api.opencelst.cv'),
      );

      final mgr1 = BackgroundPaperJobManager(
        service: svc,
        systemNotificationOverride: ({
          required title,
          required body,
          payload,
          tag,
        }) async {},
      );
      addTearDown(mgr1.dispose);
      mgr1.trackStartedJob(
        jobId: 'job-track-1',
        section: 'part_a',
        difficulty: 'challenge',
      );
      await Future<void>.delayed(Duration.zero);
      expect(mgr1.activeJobs.length, 1);
      expect(mgr1.activeJobs.first.jobId, 'job-track-1');

      // Cold restart sees persisted active job without prior syncNow().
      final paper = _makePaper('paper-track-1', '跟踪重启测试卷');
      svc.papersByJobId['job-track-1'] = paper;
      svc.jobsResponse = [
        {
          'job_id': 'job-track-1',
          'paper_id': paper.id,
          'section': 'part_a',
          'status': 'succeeded',
          'progress': 100,
          'message': '已完成',
        },
      ];
      final notifications = <String>[];
      final mgr2 = BackgroundPaperJobManager(
        service: svc,
        systemNotificationOverride: ({
          required title,
          required body,
          payload,
          tag,
        }) async {
          notifications.add(title);
        },
      );
      addTearDown(mgr2.dispose);
      await mgr2.loadCachedSnapshot();
      await mgr2.syncNow();
      expect(notifications.length, 1);
      expect(mgr2.pendingReadyPrompt?.paper.id, 'paper-track-1');
      expect(mgr2.pendingReadyPrompt?.jobId, 'job-track-1');

      // Tracking a second job then untracking clears activeJobs and cache.
      mgr2.trackStartedJob(jobId: 'job-cancel-1', section: 'full');
      await Future<void>.delayed(Duration.zero);
      expect(mgr2.activeJobs.any((j) => j.jobId == 'job-cancel-1'), isTrue);

      mgr2.untrackCancelledJob('job-cancel-1');
      await Future<void>.delayed(Duration.zero);
      expect(mgr2.activeJobs.any((j) => j.jobId == 'job-cancel-1'), isFalse);
      final prefs = await SharedPreferences.getInstance();
      expect(prefs.getString('opencelst_active_paper_job_v1'), isNull);
    });

    test(
        'recordCompletedPaper with jobId clears active job, includes jobId in payload, and persists prompt',
        () async {
      final keyPool = XfKeyPool();
      final svc = _FakeAiPaperService(keyPool);
      await svc.saveConfig(
        const AiPaperConfig(apiBaseUrl: 'https://api.opencelst.cv'),
      );
      final notifications = <Map<String, String?>>[];
      final mgr = BackgroundPaperJobManager(
        service: svc,
        systemNotificationOverride: ({
          required title,
          required body,
          payload,
          tag,
        }) async {
          notifications.add({
            'title': title,
            'body': body,
            'payload': payload,
            'tag': tag,
          });
        },
      );
      addTearDown(mgr.dispose);

      mgr.trackStartedJob(jobId: 'job-fg-done', section: 'full');
      expect(mgr.activeJobs.length, 1);

      final paper = _makePaper('paper-fg-done', '前台完成卷');
      mgr.recordCompletedPaper(
        paper: paper,
        section: 'full',
        jobId: 'job-fg-done',
        sendSystemNotification: true,
      );
      await Future<void>.delayed(Duration.zero);

      expect(mgr.activeJobs, isEmpty);
      expect(notifications.length, 1);
      final payload =
          jsonDecode(notifications.first['payload']!) as Map<String, dynamic>;
      expect(payload['type'], 'paper_ready');
      expect(payload['jobId'], 'job-fg-done');
      expect(payload['paperId'], 'paper-fg-done');
      expect(payload['section'], 'full');

      final prefs = await SharedPreferences.getInstance();
      final rawPending = prefs.getString('opencelst_pending_paper_prompt_v1');
      expect(rawPending, isNotNull);
      final decodedPending = jsonDecode(rawPending!) as Map<String, dynamic>;
      expect(decodedPending['job_id'], 'job-fg-done');
      expect(decodedPending['paper_id'], 'paper-fg-done');
    });

    test('AiGenerationCancelToken exposes backendJobId and invokes listener',
        () {
      final token = AiGenerationCancelToken();
      final seen = <String>[];
      token.onBackendJobId(seen.add);
      expect(token.backendJobId, isNull);

      token.setBackendJobId('  job-tok-1  ');
      expect(token.backendJobId, 'job-tok-1');
      expect(seen, ['job-tok-1']);

      // Setting the same jobId does not re-fire.
      token.setBackendJobId('job-tok-1');
      expect(seen, ['job-tok-1']);

      // Registering a listener after jobId is already set invokes immediately.
      final lateSeen = <String>[];
      token.onBackendJobId(lateSeen.add);
      expect(lateSeen, ['job-tok-1']);
    });
  });

  group('AiPaperReadyDialog', () {
    testWidgets('renders full and section copy cleanly in light and dark modes',
        (tester) async {
      final paper = _makePaper('dlg-p1', '人工智能与生活');
      for (final brightness in const [Brightness.light, Brightness.dark]) {
        final theme = brightness == Brightness.dark
            ? CelstColors.darkTheme()
            : CelstColors.theme();
        for (final sec in ExamSection.values) {
          await tester.pumpWidget(
            MaterialApp(
              theme: theme,
              home: Scaffold(
                body: AiPaperReadyDialog(paper: paper, section: sec),
              ),
            ),
          );
          await _pumpTicks(tester, count: 2);
          expect(find.byKey(AiPaperReadyDialog.dialogKey), findsOneWidget);
          expect(find.text('AI 已就绪'), findsOneWidget);
          expect(find.byKey(AiPaperReadyDialog.laterButtonKey), findsOneWidget);
          expect(find.byKey(AiPaperReadyDialog.enterButtonKey), findsOneWidget);
          _expectNoSmallPrintNotes();
          if (sec.isSectionTraining) {
            expect(find.textContaining('是否立即进入练习'), findsOneWidget);
          } else {
            expect(find.textContaining('是否立即进入考试'), findsOneWidget);
          }
        }
      }
    });
  });

  group('OpenCelstApp integration', () {
    testWidgets(
        'background completion pops AiPaperReadyDialog after non-notification resume and enters SoundCheck',
        (tester) async {
      tester.view.physicalSize = const Size(390, 844);
      tester.view.devicePixelRatio = 1.0;
      addTearDown(tester.view.reset);
      addTearDown(() {
        _transitionLifecycle(tester, AppLifecycleState.resumed);
      });

      final keyPool = XfKeyPool();
      final aiSvc = _FakeAiPaperService(keyPool);
      await aiSvc.saveConfig(
        const AiPaperConfig(apiBaseUrl: 'https://api.opencelst.cv'),
      );
      final notifications = <String>[];
      final mgr = BackgroundPaperJobManager(
        service: aiSvc,
        systemNotificationOverride: ({
          required title,
          required body,
          payload,
          tag,
        }) async {
          notifications.add(title);
        },
      );
      final auth = await _buildAuthenticatedController();
      addTearDown(mgr.dispose);
      addTearDown(auth.dispose);

      await tester.pumpWidget(
        OpenCelstApp(
          announcementService: _emptyAnnouncementService(),
          updateManager: AppUpdateManager(initialAutoUpdateEnabled: false),
          aiPaperService: aiSvc,
          backgroundJobManager: mgr,
          authController: auth,
          initialNotificationPayloadLoader: () async => null,
          notificationTapRegistrar: (_) {},
          readyPromptResumeGraceDuration: const Duration(milliseconds: 250),
        ),
      );
      await _pumpTicks(tester, count: 8);

      // Pause app, complete a paper while paused -> no dialog while paused.
      _transitionLifecycle(tester, AppLifecycleState.paused);
      final paper = _makePaper('bg-resume-1', '后台完成测试卷');
      mgr.recordCompletedPaper(paper: paper, section: 'full', jobId: 'job-r1');
      await _pumpTicks(tester, count: 6);
      expect(notifications.length, 1);
      expect(find.byKey(AiPaperReadyDialog.dialogKey), findsNothing);

      // Resume WITHOUT notification tap -> dialog pops after grace window.
      _transitionLifecycle(tester, AppLifecycleState.resumed);
      await _pumpTicks(tester, count: 2, step: const Duration(milliseconds: 60));
      expect(find.byKey(AiPaperReadyDialog.dialogKey), findsNothing);
      await tester.pump(const Duration(milliseconds: 260));
      await _pumpTicks(tester, count: 6);
      expect(find.byKey(AiPaperReadyDialog.dialogKey), findsOneWidget);

      // Tap 立即进入 -> exam mode dialog -> 自由练习 -> SoundCheckScreen.
      await tester.tap(find.byKey(AiPaperReadyDialog.enterButtonKey));
      await _pumpTicks(tester, count: 6);
      expect(find.text('是否进入考试模式？'), findsOneWidget);
      await tester.tap(find.text('自由练习'));
      await _pumpTicks(tester, count: 6);
      expect(find.byType(SoundCheckScreen), findsOneWidget);
    });

    testWidgets(
        'returning via notification tap suppresses AiPaperReadyDialog',
        (tester) async {
      tester.view.physicalSize = const Size(390, 844);
      tester.view.devicePixelRatio = 1.0;
      addTearDown(tester.view.reset);
      addTearDown(() {
        _transitionLifecycle(tester, AppLifecycleState.resumed);
      });

      final keyPool = XfKeyPool();
      final aiSvc = _FakeAiPaperService(keyPool);
      await aiSvc.saveConfig(
        const AiPaperConfig(apiBaseUrl: 'https://api.opencelst.cv'),
      );
      void Function(String)? tapHandler;
      final mgr = BackgroundPaperJobManager(
        service: aiSvc,
        systemNotificationOverride: ({
          required title,
          required body,
          payload,
          tag,
        }) async {},
      );
      final auth = await _buildAuthenticatedController();
      addTearDown(mgr.dispose);
      addTearDown(auth.dispose);

      await tester.pumpWidget(
        OpenCelstApp(
          announcementService: _emptyAnnouncementService(),
          updateManager: AppUpdateManager(initialAutoUpdateEnabled: false),
          aiPaperService: aiSvc,
          backgroundJobManager: mgr,
          authController: auth,
          initialNotificationPayloadLoader: () async => null,
          notificationTapRegistrar: (h) => tapHandler = h,
          readyPromptResumeGraceDuration: const Duration(milliseconds: 250),
        ),
      );
      await _pumpTicks(tester, count: 8);

      _transitionLifecycle(tester, AppLifecycleState.paused);
      final paper = _makePaper('bg-notif-1', '通知点击测试卷');
      mgr.recordCompletedPaper(paper: paper, section: 'full', jobId: 'job-n1');
      await _pumpTicks(tester, count: 4);

      // Resume then receive notification tap inside the grace window.
      _transitionLifecycle(tester, AppLifecycleState.resumed);
      await tester.pump(const Duration(milliseconds: 100));
      tapHandler?.call(
        jsonEncode({
          'type': 'paper_ready',
          'jobId': 'job-n1',
          'paperId': paper.id,
          'section': 'full',
        }),
      );
      await tester.pump(const Duration(milliseconds: 300));
      await _pumpTicks(tester, count: 6);

      expect(find.byKey(AiPaperReadyDialog.dialogKey), findsNothing);
      expect(find.text('是否进入考试模式？'), findsOneWidget);
      await tester.tap(find.text('自由练习'));
      await _pumpTicks(tester, count: 4);
      expect(find.byType(SoundCheckScreen), findsOneWidget);
    });

    testWidgets(
        'Part A completion in foreground pops dialog and enters ExamFlowScreen directly',
        (tester) async {
      tester.view.physicalSize = const Size(390, 844);
      tester.view.devicePixelRatio = 1.0;
      addTearDown(tester.view.reset);

      final keyPool = XfKeyPool();
      final aiSvc = _FakeAiPaperService(keyPool);
      await aiSvc.saveConfig(
        const AiPaperConfig(apiBaseUrl: 'https://api.opencelst.cv'),
      );
      final mgr = BackgroundPaperJobManager(
        service: aiSvc,
        systemNotificationOverride: ({
          required title,
          required body,
          payload,
          tag,
        }) async {},
      );
      final auth = await _buildAuthenticatedController();
      addTearDown(mgr.dispose);
      addTearDown(auth.dispose);

      await tester.pumpWidget(
        OpenCelstApp(
          announcementService: _emptyAnnouncementService(),
          updateManager: AppUpdateManager(initialAutoUpdateEnabled: false),
          aiPaperService: aiSvc,
          backgroundJobManager: mgr,
          authController: auth,
          initialNotificationPayloadLoader: () async => null,
          notificationTapRegistrar: (_) {},
          readyPromptResumeGraceDuration: const Duration(milliseconds: 250),
        ),
      );
      await _pumpTicks(tester, count: 8);

      final paper = _makePaper('fg-parta-1', 'Part A 朗读专项');
      mgr.recordCompletedPaper(
        paper: paper,
        section: 'part_a',
        jobId: 'job-pa1',
      );
      await _pumpTicks(tester, count: 6);

      expect(find.byKey(AiPaperReadyDialog.dialogKey), findsOneWidget);
      expect(find.text('Part A 专项已生成'), findsOneWidget);

      await tester.tap(find.byKey(AiPaperReadyDialog.enterButtonKey));
      await _pumpTicks(tester, count: 6);
      expect(find.text('是否进入考试模式？'), findsNothing);
      expect(find.byType(ExamFlowScreen), findsOneWidget);
    });

    testWidgets(
        'completion during SoundCheck defers dialog until returning to Home',
        (tester) async {
      tester.view.physicalSize = const Size(390, 844);
      tester.view.devicePixelRatio = 1.0;
      addTearDown(tester.view.reset);

      final keyPool = XfKeyPool();
      final aiSvc = _FakeAiPaperService(keyPool);
      await aiSvc.saveConfig(
        const AiPaperConfig(apiBaseUrl: 'https://api.opencelst.cv'),
      );
      void Function(String)? tapHandler;
      final mgr = BackgroundPaperJobManager(
        service: aiSvc,
        systemNotificationOverride: ({
          required title,
          required body,
          payload,
          tag,
        }) async {},
      );
      final auth = await _buildAuthenticatedController();
      addTearDown(mgr.dispose);
      addTearDown(auth.dispose);

      await tester.pumpWidget(
        OpenCelstApp(
          announcementService: _emptyAnnouncementService(),
          updateManager: AppUpdateManager(initialAutoUpdateEnabled: false),
          aiPaperService: aiSvc,
          backgroundJobManager: mgr,
          authController: auth,
          initialNotificationPayloadLoader: () async => null,
          notificationTapRegistrar: (h) => tapHandler = h,
          readyPromptResumeGraceDuration: const Duration(milliseconds: 250),
        ),
      );
      await _pumpTicks(tester, count: 8);

      // Enter SoundCheck first via notification tap on paper 1.
      final p1 = _makePaper('active-exam-p1', '进行中试卷');
      mgr.recordCompletedPaper(paper: p1, section: 'full', jobId: 'job-e1');
      tapHandler?.call(
        jsonEncode({
          'type': 'paper_ready',
          'jobId': 'job-e1',
          'paperId': p1.id,
          'section': 'full',
        }),
      );
      await _pumpTicks(tester, count: 6);
      await tester.tap(find.text('自由练习'));
      await _pumpTicks(tester, count: 6);
      expect(find.byType(SoundCheckScreen), findsOneWidget);

      // Paper 2 completes while in SoundCheck -> must NOT pop yet.
      final p2 = _makePaper('deferred-p2', '待提示新卷');
      mgr.recordCompletedPaper(paper: p2, section: 'full', jobId: 'job-e2');
      await _pumpTicks(tester, count: 6);
      expect(find.byKey(AiPaperReadyDialog.dialogKey), findsNothing);

      // Exit SoundCheck back to Home -> dialog pops right away.
      await tester.tap(find.byTooltip('返回'));
      await _pumpTicks(tester, count: 4);
      await tester.tap(find.text('退出考试'));
      await _pumpTicks(tester, count: 6);
      expect(find.byType(SoundCheckScreen), findsNothing);
      expect(find.byKey(AiPaperReadyDialog.dialogKey), findsOneWidget);
      expect(
        find.descendant(
          of: find.byKey(AiPaperReadyDialog.dialogKey),
          matching: find.textContaining('待提示新卷'),
        ),
        findsOneWidget,
      );
    });
  });

  group('Standalone foreground screens', () {
    testWidgets('HomeScreen pops AiPaperReadyDialog after generation completes',
        (tester) async {
      tester.view.physicalSize = const Size(390, 844);
      tester.view.devicePixelRatio = 1.0;
      addTearDown(tester.view.reset);

      final keyPool = XfKeyPool();
      final aiSvc = _FakeAiPaperService(keyPool);
      ExamStartConfig? enteredCfg;

      await tester.pumpWidget(
        MaterialApp(
          theme: CelstColors.theme(),
          home: HomeScreen(
            keyPool: keyPool,
            paperRepository: _StubPaperRepository(),
            aiPaperService: aiSvc,
            onEnterSoundCheck: (cfg) => enteredCfg = cfg,
          ),
        ),
      );
      await _pumpTicks(tester, count: 6);

      await tester.ensureVisible(find.text('AI 生成新卷'));
      await tester.tap(find.text('AI 生成新卷'));
      await _pumpTicks(tester, count: 6);
      await tester.tap(find.text('立即生成'));
      await _pumpTicks(tester, count: 6);

      expect(find.byKey(AiPaperReadyDialog.dialogKey), findsOneWidget);
      await tester.tap(find.byKey(AiPaperReadyDialog.enterButtonKey));
      await _pumpTicks(tester, count: 6);
      expect(find.text('是否进入考试模式？'), findsOneWidget);
      await tester.tap(find.text('自由练习'));
      await _pumpTicks(tester, count: 4);
      expect(enteredCfg?.paper.id, 'ai-fg-1');
    });

    testWidgets(
        'SectionTrainingDetailPage pops AiPaperReadyDialog after generation completes',
        (tester) async {
      tester.view.physicalSize = const Size(390, 844);
      tester.view.devicePixelRatio = 1.0;
      addTearDown(tester.view.reset);

      final keyPool = XfKeyPool();
      final aiSvc = _FakeAiPaperService(keyPool);
      CelstPaper? startedPaper;
      ExamSection? startedSection;

      await tester.pumpWidget(
        MaterialApp(
          theme: CelstColors.theme(),
          home: SectionTrainingDetailPage(
            section: ExamSection.partC,
            catalogPapers: const [],
            sectionAiEntries: const [],
            paperCache: <String, CelstPaper>{},
            sessionGeneratedAiPaperIds: <String>{},
            paperRepository: _StubPaperRepository(),
            aiPaperService: aiSvc,
            keyPool: keyPool,
            onStartTraining: (paper, sec) {
              startedPaper = paper;
              startedSection = sec;
            },
          ),
        ),
      );
      await _pumpTicks(tester, count: 6);

      await tester.ensureVisible(find.text('AI 生成 Part C 专项'));
      await tester.tap(find.text('AI 生成 Part C 专项'));
      await _pumpTicks(tester, count: 6);
      await tester.tap(find.text('立即生成'));
      await _pumpTicks(tester, count: 6);

      expect(find.byKey(AiPaperReadyDialog.dialogKey), findsOneWidget);
      expect(find.text('Part C 专项已生成'), findsOneWidget);
      await tester.tap(find.byKey(AiPaperReadyDialog.enterButtonKey));
      await _pumpTicks(tester, count: 4);
      expect(startedPaper?.id, 'ai-fg-1');
      expect(startedSection, ExamSection.partC);
    });
  });
}
