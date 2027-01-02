import 'dart:async';
import 'dart:convert';
import 'dart:typed_data';

import 'package:flutter/material.dart';
import 'package:flutter/rendering.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:shared_preferences/shared_preferences.dart';
import 'package:opencelst/core/ai/ai_paper_service.dart';
import 'package:opencelst/core/app_version.dart';
import 'package:opencelst/core/audio/boosted_audio_player.dart';
import 'package:opencelst/core/audio/dual_track_recorder.dart';
import 'package:opencelst/core/audio/pcm_wav_utils.dart';
import 'package:opencelst/core/auth/auth_controller.dart';
import 'package:opencelst/core/auth/xf_key_pool.dart';
import 'package:opencelst/core/history/exam_history_store.dart';
import 'package:opencelst/core/models/celst_paper.dart';
import 'package:opencelst/core/models/exam_result.dart';
import 'package:opencelst/core/papers/paper_repository.dart';
import 'package:opencelst/core/update/app_update_manager.dart';
import 'package:opencelst/core/xfyun/celst_evaluator.dart';
import 'package:opencelst/core/xfyun/xf_ise_client.dart';
import 'package:opencelst/main.dart' show OpenCelstApp;
import 'package:opencelst/ui/ios/desktop_sidebar_nav.dart';
import 'package:opencelst/ui/ios/glass_button.dart';
import 'package:opencelst/ui/ios/glass_surface.dart';
import 'package:opencelst/ui/screens/about_screen.dart';
import 'package:opencelst/ui/screens/account_tab_view.dart';
import 'package:opencelst/ui/screens/auth_gate_screen.dart';
import 'package:opencelst/ui/screens/exam_flow_screen.dart';
import 'package:opencelst/ui/screens/history_tab_view.dart';
import 'package:opencelst/ui/screens/home_screen.dart';
import 'package:opencelst/ui/screens/placeholder_tab_views.dart';
import 'package:opencelst/ui/screens/score_report_screen.dart';
import 'package:opencelst/ui/screens/section_training_tab_view.dart';
import 'package:opencelst/ui/screens/sound_check_screen.dart';
import 'package:opencelst/ui/theme/celst_theme.dart';
import 'package:opencelst/ui/theme/theme_controller.dart';
import 'package:opencelst/ui/widgets/ai_generation_progress_view.dart';
import 'package:opencelst/ui/widgets/difficulty_spectrum_bar.dart';
import 'package:opencelst/ui/widgets/exam_chrome.dart';
import 'package:opencelst/ui/widgets/floating_glass_nav_bar.dart';
import 'package:opencelst/ui/widgets/part_a_video_player.dart';
import 'package:opencelst/ui/widgets/tab_hero_card.dart';

import 'test_fixtures.dart';

class _FakeSoundCheckPlayer extends BoostedAudioPlayer {
  final StreamController<void> _ctrl = StreamController<void>.broadcast();
  final List<double> playbackRates = <double>[];
  int playBytesCalls = 0;

  @override
  Stream<void> get onPlayerComplete => _ctrl.stream;

  @override
  Future<void> setVolume(double v) async {}

  @override
  Future<void> setPlaybackRate(double rate) async {
    playbackRates.add(rate);
  }

  @override
  Future<Duration?> playBytes(Uint8List bytes, {required String mimeType}) async {
    playBytesCalls += 1;
    return const Duration(seconds: 9);
  }

  @override
  Future<void> stop() async {}

  void emitComplete() {
    if (!_ctrl.isClosed) {
      _ctrl.add(null);
    }
  }

  @override
  Future<void> dispose() async {
    await _ctrl.close();
    await super.dispose();
  }
}

class _FakeCatalogPaperRepository extends PaperRepository {
  final List<OnlinePaperEntry> entries;
  _FakeCatalogPaperRepository(this.entries);

  @override
  Future<List<OnlinePaperEntry>> fetchOnlineCatalog() async => entries;
}

class _PreloadedPaperRepository extends PaperRepository {
  final List<OnlinePaperEntry> entries;
  final Map<String, CelstPaper> preloadedPapers;
  _PreloadedPaperRepository(this.entries, this.preloadedPapers);

  @override
  Future<List<OnlinePaperEntry>> fetchOnlineCatalog() async => entries;

  @override
  Future<CelstPaper> downloadOnlinePaper(OnlinePaperEntry entry) async {
    final cached = preloadedPapers[entry.id];
    if (cached != null) return cached;
    return super.downloadOnlinePaper(entry);
  }
}

void main() {
  setUp(() => SharedPreferences.setMockInitialValues({}));

  Future<void> setViewport(WidgetTester tester, Size size) async {
    tester.view.physicalSize = size;
    tester.view.devicePixelRatio = 1.0;
    addTearDown(() {
      tester.view.resetPhysicalSize();
      tester.view.resetDevicePixelRatio();
    });
  }

  for (final entry in const [
    ('mobile portrait 360x640', Size(360, 640)),
    ('desktop laptop 1280x720', Size(1280, 720)),
    ('desktop wide 1920x1080', Size(1920, 1080)),
  ]) {
    final label = entry.$1;
    final size = entry.$2;

    testWidgets('HomeScreen renders cleanly at $label with zero exposed API UI',
        (tester) async {
      await setViewport(tester, size);
      await tester.pumpWidget(
        MaterialApp(
          theme: CelstColors.theme(),
          home: HomeScreen(
            keyPool: XfKeyPool(),
            paperRepository: PaperRepository(),
            onEnterSoundCheck: (_) {},
          ),
        ),
      );
      await tester.pump();
      expect(tester.takeException(), isNull);
      expect(find.text('进入考试'), findsOneWidget);
      expect(find.text('开始试音'), findsNothing);
      expect(find.text('AI 生成新卷'), findsOneWidget);
      expect(find.byType(CelstTopBar), findsNothing);
      expect(find.text('v$kAppVersion'), findsNothing);

      // Zero exposed API / config UI, zero legacy demo paper, and no top-bar theme toggle on home
      expect(find.byType(PopupMenuButton<ThemeMode>), findsNothing);
      expect(find.textContaining('配 Key'), findsNothing);
      expect(find.textContaining('密钥池'), findsNothing);
      expect(find.textContaining('AI 配置'), findsNothing);
      expect(find.textContaining('演示模式'), findsNothing);
      expect(find.textContaining('内置示范'), findsNothing);
      expect(find.textContaining('celst-demo'), findsNothing);
    });

    testWidgets('SoundCheckScreen shows both playback & record volume at $label',
        (tester) async {
      await setViewport(tester, size);
      await tester.pumpWidget(
        MaterialApp(
          theme: CelstColors.theme(),
          home: SoundCheckScreen(
            onConfirmed: (_, __) {},
            onBack: () {},
          ),
        ),
      );
      await tester.pump();
      expect(tester.takeException(), isNull);
      expect(find.textContaining('生活就像海洋'), findsNothing);
      expect(find.textContaining('for our health'), findsNothing);
      expect(find.text('放音音量'), findsOneWidget);
      expect(find.text('录音音量'), findsOneWidget);
      expect(find.text('再听一次'), findsOneWidget);
      expect(find.text('开始录音'), findsOneWidget);
      expect(find.text('跳过试音'), findsNothing);
      expect(find.text('停止录音'), findsNothing);
      // Top bar must NOT show volume button during sound check (keep skip button only).
      expect(
        find.descendant(
          of: find.byType(CelstTopBar),
          matching: find.byIcon(Icons.volume_up_rounded),
        ),
        findsNothing,
      );
      expect(
        find.descendant(
          of: find.byType(CelstTopBar),
          matching: find.byIcon(Icons.skip_next_rounded),
        ),
        findsOneWidget,
      );
      // Stretched "再听一次" button matches the width of "开始录音".
      final startBtnRect = tester.getRect(
        find.ancestor(
          of: find.text('开始录音'),
          matching: find.bySubtype<ElevatedButton>(),
        ),
      );
      final replayBtnRect = tester.getRect(find.widgetWithText(OutlinedButton, '再听一次'));
      expect((replayBtnRect.width - startBtnRect.width).abs(), lessThanOrEqualTo(1.0));
      expect((replayBtnRect.height - startBtnRect.height).abs(), lessThanOrEqualTo(1.0));
      await tester.pump(const Duration(milliseconds: 1600));
    });

    testWidgets('ExamFlowScreen opening intro renders cleanly at $label',
        (tester) async {
      await setViewport(tester, size);
      final paper = buildTestPaper();
      final cfg = ExamStartConfig(
        candidateNo: '20260001',
        candidateName: '考生',
        practiceMode: false,
        volume: 1.0,
        recordVolume: 0.7,
        paper: paper,
      );
      await tester.pumpWidget(
        MaterialApp(
          theme: CelstColors.theme(),
          home: ExamFlowScreen(
            config: cfg,
            evaluator: CelstEvaluator(XfKeyPool()),
            onFinished: (_) {},
            onExit: () {},
            initialStage: ExamInitialStage.intro,
          ),
        ),
      );
      await tester.pump();
      expect(tester.takeException(), isNull);
      expect(
        find.text('Welcome to Computer-based English Listening and Speaking Test.'),
        findsOneWidget,
      );
      expect(
        find.textContaining('National Matriculation English Test (Guangdong Version)'),
        findsOneWidget,
      );
      // Recording volume is locked & hidden after sound check.
      expect(find.text('录音音量'), findsNothing);
      // Opening welcome screen hides bottom countdown progress bar.
      expect(find.text('开场播报'), findsNothing);
      expect(find.text('考试即将开始'), findsNothing);
      if (size.width > size.height) {
        final rectA =
            tester.getRect(find.byKey(const ValueKey('intro_part_card_0')));
        final rectB =
            tester.getRect(find.byKey(const ValueKey('intro_part_card_1')));
        final rectC =
            tester.getRect(find.byKey(const ValueKey('intro_part_card_2')));
        expect((rectA.height - rectB.height).abs(), lessThanOrEqualTo(0.5));
        expect((rectC.height - rectB.height).abs(), lessThanOrEqualTo(0.5));
        expect((rectA.bottom - rectB.bottom).abs(), lessThanOrEqualTo(0.5));
        expect((rectC.bottom - rectB.bottom).abs(), lessThanOrEqualTo(0.5));
      }
    });

    for (final introSpec in const [
      (
        ExamInitialStage.partAIntro,
        'PART A Reading Aloud',
        'In this part, you are required to watch a video clip and read after the speaker in the video.',
      ),
      (
        ExamInitialStage.partBIntro,
        'PART B Role Play',
        'In this part, you are required to act as a role and complete three communicative tasks: listen to a speaker, ask the speaker three questions and then answer five questions.',
      ),
      (
        ExamInitialStage.partCIntro,
        'PART C Retelling',
        'In this part, you are required to listen to a monologue and then retell it based on what you have heard.',
      ),
    ]) {
      testWidgets('${introSpec.$2} intro renders cleanly at $label',
          (tester) async {
        await setViewport(tester, size);
        final paper = buildTestPaper();
        final cfg = ExamStartConfig(
          candidateNo: '20260001',
          candidateName: '考生',
          practiceMode: false,
          volume: 1.0,
          recordVolume: 0.7,
          paper: paper,
        );
        await tester.pumpWidget(
          MaterialApp(
            theme: CelstColors.theme(),
            home: ExamFlowScreen(
              config: cfg,
              evaluator: CelstEvaluator(XfKeyPool()),
              onFinished: (_) {},
              onExit: () {},
              initialStage: introSpec.$1,
            ),
          ),
        );
        await tester.pump();
        expect(tester.takeException(), isNull);
        expect(find.text(introSpec.$2), findsOneWidget);
        expect(find.text(introSpec.$3), findsOneWidget);
        expect(find.text('录音音量'), findsNothing);
      });
    }

    testWidgets('ScoreReportScreen renders cleanly at $label without demo banner',
        (tester) async {
      await setViewport(tester, size);
      final paper = buildTestPaper();
      final record = ExamRecord(
        id: 'rec-1',
        paperId: paper.id,
        paperTitle: paper.title,
        candidateNo: '20260001',
        finishedAt: DateTime.now(),
        partA: const PartAResult(
          score20: 18,
          accuracy: 89,
          fluency: 92,
          integrity: 94,
          words: [
            WordEvalResult(word: 'Tea', score: 92),
            WordEvalResult(
              word: 'history',
              score: 54,
              ipaHint: 'HIS-tuh-ree',
              phonemeNote: '首音偏弱',
            ),
          ],
        ),
        partBQuestions: const [
          OpenQuestionResult(
            label: '三问 第1题',
            prompt: '你什么时候加入社团的？',
            transcript: 'When did you join?',
            score: 2,
            fullScore: 2,
            keyPointsHit: ['when', 'join'],
            referenceAnswer: 'When did you join the club?',
          ),
        ],
        partC: const OpenQuestionResult(
          label: 'Part C 故事复述',
          prompt: '故事梗概',
          transcript: 'Tom joined the music festival.',
          score: 20,
          fullScore: 24,
          keyPointsHit: ['music festival'],
          keyPointsMissed: ['won first prize'],
          referenceAnswer: 'Sample retelling.',
        ),
      );

      await tester.pumpWidget(
        MaterialApp(
          theme: CelstColors.theme(),
          home: ScoreReportScreen(
            paper: paper,
            record: record,
            volume: 1.0,
            onRetry: () {},
            onHome: () {},
          ),
        ),
      );
      await tester.pump();
      expect(tester.takeException(), isNull);
      expect(find.text('13 / 20'), findsOneWidget);
      expect(find.textContaining('演示评分结果'), findsNothing);
      expect(find.text('录音音量'), findsNothing);
    });
  }

  testWidgets('AI generate dialog shows 4 difficulty levels without topic selection',
      (tester) async {
    await setViewport(tester, const Size(360, 640));
    await tester.pumpWidget(
      MaterialApp(
        theme: CelstColors.theme(),
        home: HomeScreen(
          keyPool: XfKeyPool(),
          paperRepository: PaperRepository(),
          onEnterSoundCheck: (_) {},
        ),
      ),
    );
    await tester.pump();
    expect(find.text('选择试题'), findsOneWidget);
    await tester.tap(find.text('AI 生成新卷'));
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 300));

    expect(tester.takeException(), isNull);
    expect(find.byType(DifficultySpectrumBar), findsOneWidget);
    expect(
      find.descendant(of: find.byType(AlertDialog), matching: find.byType(ChoiceChip)),
      findsNothing,
    );
    expect(find.text('基础入门'), findsOneWidget);
    expect(find.text('标准实战'), findsOneWidget);
    expect(find.text('进阶突破'), findsOneWidget);
    expect(find.text('极限挑战'), findsOneWidget);
    expect(find.text('基础巩固'), findsNothing);
    expect(find.text('高考标准'), findsNothing);
    expect(find.text('拔高冲刺'), findsNothing);
    expect(
      find.descendant(
        of: find.byType(AlertDialog),
        matching: find.textContaining('高考'),
      ),
      findsNothing,
    );
    expect(find.text('主题（可选）'), findsNothing);
    expect(find.text('校园生活'), findsNothing);
    expect(find.textContaining('AI 配置'), findsNothing);

    await tester.tap(find.text('极限挑战'));
    await tester.pump();
    expect(find.textContaining('高信息密度语篇'), findsOneWidget);
    await tester.tap(find.text('基础入门'));
    await tester.pump();
    expect(find.textContaining('常用核心词汇'), findsOneWidget);
    expect(tester.takeException(), isNull);
  });

  testWidgets(
      'AI generate dialog hides difficulty bar during generation and allows cancelling cleanly',
      (tester) async {
    for (final sz in const [Size(360, 640), Size(1280, 720)]) {
      await setViewport(tester, sz);
      final seen = <String>[];
      final client = MockClient((req) async {
        seen.add('${req.method} ${req.url.path}');
        if (req.method == 'POST' && req.url.path == '/api/generate-paper/jobs') {
          return http.Response(
            jsonEncode({
              'job_id': 'job-ui-cancel',
              'status': 'queued',
              'progress': 5,
              'current_step': 'video_clips',
              'message': '排队中',
              'elapsed_sec': 0,
              'steps': [
                {
                  'key': 'video_clips',
                  'label': '抓取 Part A 视频素材',
                  'status': 'running',
                  'detail': '',
                },
              ],
            }),
            202,
            headers: const {'content-type': 'application/json; charset=utf-8'},
          );
        }
        if (req.method == 'GET' &&
            req.url.path == '/api/generate-paper/jobs/job-ui-cancel') {
          return http.Response(
            jsonEncode({
              'job_id': 'job-ui-cancel',
              'status': 'running',
              'progress': 27,
              'current_step': 'llm_script',
              'message': '正在命制模拟卷...',
              'elapsed_sec': 1,
              'steps': [
                {
                  'key': 'video_clips',
                  'label': '抓取 Part A 视频素材',
                  'status': 'done',
                  'detail': '5 个片段',
                },
                {
                  'key': 'llm_script',
                  'label': 'AI 命制全卷剧本',
                  'status': 'running',
                  'detail': '正在按「标准实战」命制全卷剧本...',
                },
              ],
            }),
            200,
            headers: const {'content-type': 'application/json; charset=utf-8'},
          );
        }
        if (req.method == 'POST' &&
            req.url.path == '/api/generate-paper/jobs/job-ui-cancel/cancel') {
          return http.Response(
            jsonEncode({
              'job_id': 'job-ui-cancel',
              'status': 'cancelled',
              'progress': 27,
              'current_step': 'llm_script',
              'message': '用户已取消出卷',
              'elapsed_sec': 1,
              'steps': [],
            }),
            200,
            headers: const {'content-type': 'application/json; charset=utf-8'},
          );
        }
        return http.Response('not found', 404);
      });

      final svc = AiPaperService(
        XfKeyPool(),
        httpClient: client,
        pollInterval: const Duration(seconds: 5),
      );
      await svc.saveConfig(
        const AiPaperConfig(apiBaseUrl: 'https://api.opencelst.cv'),
      );

      await tester.pumpWidget(
        MaterialApp(
          key: ValueKey('app-${sz.width.toInt()}x${sz.height.toInt()}'),
          theme: CelstColors.theme(),
          home: HomeScreen(
            key: ValueKey('home-${sz.width.toInt()}x${sz.height.toInt()}'),
            keyPool: XfKeyPool(),
            paperRepository: PaperRepository(),
            aiPaperService: svc,
            onEnterSoundCheck: (_) {},
          ),
        ),
      );
      await tester.pump();
      await tester.ensureVisible(find.text('AI 生成新卷'));
      await tester.tap(find.text('AI 生成新卷'));
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 300));

      expect(find.byType(DifficultySpectrumBar), findsOneWidget);
      expect(find.text('立即生成'), findsOneWidget);

      await tester.tap(find.text('立即生成'));
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 100));

      expect(find.byType(DifficultySpectrumBar), findsNothing);
      expect(find.text('系统将随机抓取视频与主题自动命制试卷'), findsNothing);
      expect(find.byType(AiGenerationProgressView), findsOneWidget);
      expect(find.text('生成中...'), findsOneWidget);
      expect(find.text('取消'), findsOneWidget);

      await tester.tap(find.text('取消'));
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 300));

      expect(find.byType(AlertDialog), findsNothing);
      expect(find.textContaining('生成失败'), findsNothing);
      expect(
        seen,
        contains('POST /api/generate-paper/jobs/job-ui-cancel/cancel'),
      );

      await tester.ensureVisible(find.text('AI 生成新卷'));
      await tester.tap(find.text('AI 生成新卷'));
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 300));

      expect(find.byType(DifficultySpectrumBar), findsOneWidget);
      expect(find.byType(AiGenerationProgressView), findsNothing);
      expect(tester.takeException(), isNull);
    }
  });

  testWidgets('Part B 三问 displays ONLY ONE question at a time', (tester) async {
    for (final sz in const [Size(360, 640), Size(1280, 720), Size(1920, 1080)]) {
      await setViewport(tester, sz);
      final paper = buildTestPaper();
      final cfg = ExamStartConfig(
        candidateNo: '20260001',
        candidateName: '考生',
        practiceMode: false,
        volume: 1.0,
        recordVolume: 0.7,
        paper: paper,
      );
      await tester.pumpWidget(
        MaterialApp(
          theme: CelstColors.theme(),
          home: ExamFlowScreen(
            config: cfg,
            evaluator: CelstEvaluator(XfKeyPool()),
            onFinished: (_) {},
            onExit: () {},
            initialStage: ExamInitialStage.partBAsk,
          ),
        ),
      );
      await tester.pump();
      expect(tester.takeException(), isNull);
      expect(paper.partB.threeQuestions.length, greaterThanOrEqualTo(3));

      expect(find.text(paper.partB.threeQuestions[0].promptZh), findsOneWidget);
      expect(find.text(paper.partB.threeQuestions[1].promptZh), findsNothing);
      expect(find.text(paper.partB.threeQuestions[2].promptZh), findsNothing);
      expect(find.text('录音音量'), findsNothing);
    }
  });

  testWidgets('Part C fits ALL info simultaneously inside 360x640',
      (tester) async {
    await setViewport(tester, const Size(360, 640));
    final paper = buildTestPaper();
    final cfg = ExamStartConfig(
      candidateNo: '20260001',
      candidateName: '考生',
      practiceMode: false,
      volume: 1.0,
      recordVolume: 0.7,
      paper: paper,
    );
    await tester.pumpWidget(
      MaterialApp(
        theme: CelstColors.theme(),
        home: ExamFlowScreen(
          config: cfg,
          evaluator: CelstEvaluator(XfKeyPool()),
          onFinished: (_) {},
          onExit: () {},
          startAtPartC: true,
        ),
      ),
    );
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 50));

    expect(tester.takeException(), isNull);
    final synopsisRect = tester.getRect(find.text(paper.partC.storyHintZh));
    expect(synopsisRect.top, greaterThanOrEqualTo(0));
    expect(synopsisRect.bottom, lessThanOrEqualTo(640));

    final kwTitleRect = tester.getRect(find.text('关键词'));
    expect(kwTitleRect.bottom, lessThanOrEqualTo(640));

    final footerRect = tester.getRect(find.text('准备时间'));
    expect(footerRect.bottom, lessThanOrEqualTo(640));
    expect(find.text('00:15'), findsOneWidget);
    expect(find.text('录音音量'), findsNothing);
  });

  testWidgets('Part C renders cleanly at desktop landscape 1280x720 and 1920x1080',
      (tester) async {
    for (final sz in const [Size(1280, 720), Size(1920, 1080)]) {
      await setViewport(tester, sz);
      final paper = buildTestPaper();
      final cfg = ExamStartConfig(
        candidateNo: '20260001',
        candidateName: '考生',
        practiceMode: false,
        volume: 1.0,
        recordVolume: 0.7,
        paper: paper,
      );
      await tester.pumpWidget(
        MaterialApp(
          theme: CelstColors.theme(),
          home: ExamFlowScreen(
            config: cfg,
            evaluator: CelstEvaluator(XfKeyPool()),
            onFinished: (_) {},
            onExit: () {},
            startAtPartC: true,
          ),
        ),
      );
      await tester.pump();
      expect(tester.takeException(), isNull);
      expect(find.text('故事梗概'), findsOneWidget);
      expect(find.text('关键词'), findsOneWidget);
      expect(find.text('录音音量'), findsNothing);
    }
  });

  testWidgets('HomeScreen handles 40 real papers with year filters without overflow',
      (tester) async {
    final catalog = <OnlinePaperEntry>[
      for (var i = 0; i < 40; i++)
        OnlinePaperEntry(
          id: '${2025 - (i ~/ 4)}-${String.fromCharCode(65 + (i % 4))}',
          title: '${2025 - (i ~/ 4)}年广东高考英语听说考试 ${String.fromCharCode(65 + (i % 4))}卷',
          url: 'papers/real/${2025 - (i ~/ 4)}-${String.fromCharCode(65 + (i % 4))}.json',
          topic: '真题话题 ${i + 1}',
          category: 'real',
          year: 2025 - (i ~/ 4),
          set: String.fromCharCode(65 + (i % 4)),
          hasPartAVideo: true,
          isRealExam: true,
        ),
    ];

    for (final sz in const [Size(360, 640), Size(1280, 720)]) {
      await setViewport(tester, sz);
      await tester.pumpWidget(
        MaterialApp(
          theme: CelstColors.theme(),
          home: HomeScreen(
            keyPool: XfKeyPool(),
            paperRepository: _FakeCatalogPaperRepository(catalog),
            onEnterSoundCheck: (_) {},
          ),
        ),
      );
      await tester.pumpAndSettle();
      expect(tester.takeException(), isNull);
      expect(find.text('全部 (40)'), findsOneWidget);
      expect(find.text('2025'), findsWidgets);
      if (sz.width < 600) {
        expect(find.text('选择试题'), findsOneWidget);
      }
      await tester.tap(find.widgetWithText(ChoiceChip, '2025'));
      await tester.pumpAndSettle();
      expect(tester.takeException(), isNull);
    }
  });

  testWidgets('ScoreReportScreen updates selected word on retry and renders real feedback',
      (tester) async {
    await setViewport(tester, const Size(1280, 720));
    final paper = buildTestPaper();

    ExamRecord buildRecord({
      required List<WordEvalResult> words,
      required String partBFeedback,
    }) {
      return ExamRecord(
        id: 'rec-sync',
        paperId: paper.id,
        paperTitle: paper.title,
        candidateNo: '20260001',
        finishedAt: DateTime.now(),
        partA: PartAResult(
          score20: 18,
          accuracy: 88,
          fluency: 90,
          integrity: 92,
          words: words,
        ),
        partBQuestions: [
          OpenQuestionResult(
            label: '三问 第1题',
            prompt: '你什么时候加入社团的？',
            transcript: 'When did you join the club?',
            score: 2,
            fullScore: 2,
            keyPointsHit: const ['when', 'join'],
            feedback: partBFeedback,
            referenceAnswer: 'When did you join the club?',
          ),
        ],
        partC: const OpenQuestionResult(
          label: 'Part C 故事复述',
          prompt: '故事梗概',
          transcript: 'Tom joined the music festival.',
          score: 20,
          fullScore: 24,
        ),
      );
    }

    final initial = buildRecord(
      words: const [
        WordEvalResult(word: 'OldWord', score: 45, phonemeNote: '旧词错误提示'),
      ],
      partBFeedback: '',
    );
    final retried = buildRecord(
      words: const [
        WordEvalResult(word: 'NewWord', score: 52, phonemeNote: '新词重评提示'),
      ],
      partBFeedback: '疑问句语序正确，时态准确。',
    );

    await tester.pumpWidget(
      MaterialApp(
        theme: CelstColors.theme(),
        home: ScoreReportScreen(
          paper: paper,
          record: initial,
          volume: 1.0,
          onRetry: () {},
          onHome: () {},
        ),
      ),
    );
    await tester.pump();
    expect(find.text('旧词错误提示'), findsOneWidget);

    await tester.pumpWidget(
      MaterialApp(
        theme: CelstColors.theme(),
        home: ScoreReportScreen(
          paper: paper,
          record: retried,
          volume: 1.0,
          onRetry: () {},
          onHome: () {},
        ),
      ),
    );
    await tester.pump();
    expect(find.text('新词重评提示'), findsOneWidget);
    expect(find.text('旧词错误提示'), findsNothing);

    await tester.tap(find.text('Part B 角色扮演'));
    await tester.pump();
    expect(find.text('点评：疑问句语序正确，时态准确。'), findsOneWidget);
  });

  testWidgets('HomeScreen loads 48 bundled papers and starts with 2026-A without demo paper',
      (tester) async {
    final realRepo = PaperRepository();
    final realCatalog = await tester.runAsync(() => realRepo.fetchOnlineCatalog());
    expect(realCatalog, isNotNull);
    expect(realCatalog!.length, 48);
    final firstPaper = await tester.runAsync(
      () => realRepo.downloadOnlinePaper(realCatalog.first),
    );
    expect(firstPaper, isNotNull);
    expect(firstPaper!.id, '2026-A');

    ExamStartConfig? capturedConfig;
    await setViewport(tester, const Size(1280, 720));
    await tester.pumpWidget(
      MaterialApp(
        theme: CelstColors.theme(),
        home: HomeScreen(
          keyPool: XfKeyPool(),
          paperRepository: _PreloadedPaperRepository(
            realCatalog,
            {firstPaper.id: firstPaper},
          ),
          onEnterSoundCheck: (cfg) => capturedConfig = cfg,
        ),
      ),
    );
    await tester.pumpAndSettle();

    expect(tester.takeException(), isNull);
    expect(find.text('全部 (48)'), findsOneWidget);
    expect(find.textContaining('2026年广东高考英语听说考试 A卷'), findsWidgets);
    expect(find.textContaining('内置示范'), findsNothing);
    expect(find.textContaining('celst-demo'), findsNothing);

    await tester.tap(find.text('进入考试'));
    await tester.pumpAndSettle();
    expect(find.text('是否进入考试模式？'), findsOneWidget);
    await tester.tap(find.text('进入考试模式'));
    await tester.pumpAndSettle();
    expect(capturedConfig, isNotNull);
    expect(capturedConfig!.paper.id, '2026-A');
    expect(capturedConfig!.strictExamMode, isTrue);
  });

  testWidgets('Part A initial listen timer starts at 01:00 for 60s paper',
      (tester) async {
    await setViewport(tester, const Size(1280, 720));
    final paper = buildTestPaper();
    final cfg = ExamStartConfig(
      candidateNo: '20260001',
      candidateName: '考生',
      practiceMode: false,
      volume: 1.0,
      recordVolume: 0.7,
      paper: paper,
    );
    await tester.pumpWidget(
      MaterialApp(
        theme: CelstColors.theme(),
        home: ExamFlowScreen(
          config: cfg,
          evaluator: CelstEvaluator(XfKeyPool()),
          onFinished: (_) {},
          onExit: () {},
          initialStage: ExamInitialStage.partA,
        ),
      ),
    );
    await tester.pump();
    expect(tester.takeException(), isNull);
    expect(find.text('01:00'), findsOneWidget);
  });

  testWidgets('ScoreReportScreen shows retry button and empty-word hint for ISE 28689',
      (tester) async {
    await setViewport(tester, const Size(360, 640));
    final paper = buildTestPaper();
    final emptyAudio = RecordedAudio(
      pcmBytes: Uint8List(0),
      wavBytes: wrapPcm16kMonoAsWav(Uint8List(0)),
      durationMs: 0,
    );
    final bundle = ExamRecordingBundle(
      partAAudio: emptyAudio,
      partBItems: const [],
      partCItem: RecordedOpenItem(
        label: 'Part C 故事复述',
        taskType: '故事复述',
        prompt: 'Hint',
        keyPoints: const ['k1'],
        fullScore: 24,
        referenceAnswer: 'Ref',
        audio: emptyAudio,
      ),
    );
    final record = ExamRecord(
      id: 'rec-28689',
      paperId: paper.id,
      paperTitle: paper.title,
      candidateNo: '20260001',
      finishedAt: DateTime.now(),
      partA: PartAResult(
        score20: 0,
        accuracy: 0,
        fluency: 0,
        integrity: 0,
        exceptInfo: 28689,
        statusNote: describeExceptInfo(28689),
        words: const [],
      ),
      partBQuestions: const [],
      partC: const OpenQuestionResult(
        label: 'Part C 故事复述',
        prompt: 'Hint',
        transcript: '',
        score: 0,
        fullScore: 24,
      ),
      recordingBundle: bundle,
    );

    await tester.pumpWidget(
      MaterialApp(
        theme: CelstColors.theme(),
        home: ScoreReportScreen(
          paper: paper,
          record: record,
          volume: 1.0,
          evaluator: CelstEvaluator(XfKeyPool()),
          onRetry: () {},
          onHome: () {},
        ),
      ),
    );
    await tester.pump();
    expect(tester.takeException(), isNull);
    expect(find.textContaining('28689'), findsOneWidget);
    expect(find.text('重新评分'), findsOneWidget);
    expect(find.textContaining('暂无逐词评测结果'), findsOneWidget);
  });

  testWidgets('ScoreReportScreen shows 0 score and clear no-speech prompts across all tabs',
      (tester) async {
    await setViewport(tester, const Size(360, 640));
    final paper = buildTestPaper();
    final record = ExamRecord(
      id: 'rec-silent',
      paperId: paper.id,
      paperTitle: paper.title,
      candidateNo: '20260001',
      finishedAt: DateTime.now(),
      partA: PartAResult(
        score20: 0,
        accuracy: 0,
        fluency: 0,
        integrity: 0,
        isRejected: true,
        exceptInfo: 28689,
        statusNote: describeExceptInfo(28689),
        hasError: true,
        words: const [],
      ),
      partBQuestions: const [
        OpenQuestionResult(
          label: '五答 第 1 题',
          prompt: 'Who invited Tom?',
          transcript: '',
          score: 0,
          fullScore: 2.0,
          keyPointsMissed: ['friend'],
          feedback: CelstEvaluator.noSpeechOpenFeedback,
          hasError: true,
        ),
      ],
      partC: const OpenQuestionResult(
        label: 'Part C 故事复述',
        prompt: '故事梗概',
        transcript: '',
        score: 0,
        fullScore: 24.0,
        keyPointsMissed: ['k1'],
        feedback: CelstEvaluator.noSpeechOpenFeedback,
        hasError: true,
      ),
    );

    await tester.pumpWidget(
      MaterialApp(
        theme: CelstColors.theme(),
        home: ScoreReportScreen(
          paper: paper,
          record: record,
          volume: 1.0,
          onRetry: () {},
          onHome: () {},
        ),
      ),
    );
    await tester.pump();
    expect(tester.takeException(), isNull);
    expect(find.text('0 / 20'), findsOneWidget);
    expect(find.text('卷面 0.0 / 60'), findsOneWidget);
    expect(find.textContaining('未检测到朗读'), findsWidgets);

    await tester.tap(find.widgetWithText(InkWell, 'Part B'));
    await tester.pump();
    expect(tester.takeException(), isNull);
    expect(find.textContaining('未检测到朗读或有效语音'), findsWidgets);

    await tester.tap(find.widgetWithText(InkWell, 'Part C'));
    await tester.pump();
    expect(tester.takeException(), isNull);
    expect(find.textContaining('未检测到朗读或有效语音'), findsWidgets);
  });

  testWidgets('Part A preparation passage renders without blue highlight background',
      (tester) async {
    await setViewport(tester, const Size(360, 640));
    final paper = buildTestPaper();
    expect(paper.partA.highlightSentence, isNotNull);
    final cfg = ExamStartConfig(
      candidateNo: '20260001',
      candidateName: '考生',
      practiceMode: false,
      volume: 1.0,
      recordVolume: 0.7,
      paper: paper,
    );
    await tester.pumpWidget(
      MaterialApp(
        theme: CelstColors.theme(),
        home: ExamFlowScreen(
          config: cfg,
          evaluator: CelstEvaluator(XfKeyPool()),
          onFinished: (_) {},
          onExit: () {},
          initialStage: ExamInitialStage.partA,
        ),
      ),
    );
    await tester.pump();
    expect(tester.takeException(), isNull);
    expect(find.text(paper.partA.text), findsOneWidget);

    for (final widget in tester.widgetList<RichText>(find.byType(RichText))) {
      final span = widget.text;
      if (span is TextSpan) {
        expect(span.style?.backgroundColor, isNot(const Color(0xFFDBEAFE)));
        expect(span.style?.decoration, isNot(TextDecoration.underline));
        span.visitChildren((child) {
          if (child is TextSpan) {
            expect(child.style?.backgroundColor, isNot(const Color(0xFFDBEAFE)));
            expect(child.style?.decoration, isNot(TextDecoration.underline));
          }
          return true;
        });
      }
    }
  });

  Widget wrapWithSafeArea(Widget home, EdgeInsets padding) {
    return MaterialApp(
      theme: CelstColors.theme(),
      builder: (context, child) => MediaQuery(
        data: MediaQuery.of(context).copyWith(
          padding: padding,
          viewPadding: padding,
        ),
        child: child!,
      ),
      home: home,
    );
  }

  testWidgets('Portrait phone safe area keeps top/bottom chrome clear of system bars',
      (tester) async {
    const padding = EdgeInsets.only(top: 48, bottom: 34);
    await setViewport(tester, const Size(390, 844));

    // HomeScreen
    await tester.pumpWidget(
      wrapWithSafeArea(
        HomeScreen(
          keyPool: XfKeyPool(),
          paperRepository: PaperRepository(),
          onEnterSoundCheck: (_) {},
        ),
        padding,
      ),
    );
    await tester.pump();
    expect(tester.takeException(), isNull);
    expect(find.byType(CelstTopBar), findsNothing);
    expect(find.text('真题模拟'), findsNothing);
    expect(find.text('即将上线'), findsNothing);
    final homeHeroRect = tester.getRect(find.byType(CelstTabHeroCard));
    expect(homeHeroRect.top, closeTo(48 + 28.8, 0.5));
    expect(find.byType(FloatingGlassNavBar), findsOneWidget);
    final homeNavPill = find.descendant(
      of: find.byType(FloatingGlassNavBar),
      matching: find.byType(BackdropFilter),
    );
    expect(homeNavPill, findsOneWidget);
    final homeNavRect = tester.getRect(homeNavPill);
    expect(homeNavRect.bottom, closeTo(844 - (34 + 12) * 1.15, 0.5));
    expect(tester.getRect(find.text('进入考试')).bottom, lessThanOrEqualTo(homeNavRect.top));
    final region = tester.widget<AnnotatedRegion<SystemUiOverlayStyle>>(
      find.byType(AnnotatedRegion<SystemUiOverlayStyle>).first,
    );
    expect(region.value.statusBarColor, Colors.transparent);
    expect(region.value.statusBarIconBrightness, Brightness.dark);
    expect(region.value.statusBarBrightness, Brightness.light);

    // SoundCheckScreen
    await tester.pumpWidget(
      wrapWithSafeArea(
        SoundCheckScreen(
          onConfirmed: (_, __) {},
          onBack: () {},
        ),
        padding,
      ),
    );
    await tester.pump();
    expect(tester.takeException(), isNull);
    expect(
      tester
          .getRect(
            find.descendant(
              of: find.byType(CelstTopBar),
              matching: find.text('试音'),
            ),
          )
          .top,
      greaterThanOrEqualTo(48),
    );
    await tester.pump(const Duration(milliseconds: 1600));

    // ExamFlowScreen (partA, partC, intro)
    final paper = buildTestPaper();
    final cfg = ExamStartConfig(
      candidateNo: '20260001',
      candidateName: '考生',
      practiceMode: false,
      volume: 1.0,
      recordVolume: 0.7,
      paper: paper,
    );
    for (final spec in const [
      (ExamInitialStage.partA, 'Part A 模仿朗读', '观看视频'),
      (ExamInitialStage.partC, 'Part C 故事复述', '准备时间'),
      (ExamInitialStage.intro, '英语听说考试', null),
    ]) {
      await tester.pumpWidget(
        wrapWithSafeArea(
          ExamFlowScreen(
            key: ValueKey('safe-portrait-${spec.$1}'),
            config: cfg,
            evaluator: CelstEvaluator(XfKeyPool()),
            onFinished: (_) {},
            onExit: () {},
            initialStage: spec.$1,
          ),
          padding,
        ),
      );
      await tester.pump();
      expect(tester.takeException(), isNull);
      expect(
        tester
            .getRect(
              find.descendant(
                of: find.byType(CelstTopBar),
                matching: find.text(spec.$2),
              ),
            )
            .top,
        greaterThanOrEqualTo(48),
      );
      final footerLabel = spec.$3;
      if (footerLabel != null) {
        expect(
          tester
              .getRect(
                find.descendant(
                  of: find.byType(CelstExamFooter),
                  matching: find.text(footerLabel),
                ),
              )
              .bottom,
          lessThanOrEqualTo(844 - 34),
        );
      } else {
        expect(find.byType(CelstExamFooter), findsNothing);
      }
    }

    // ScoreReportScreen
    final record = ExamRecord(
      id: 'rec-safe-1',
      paperId: paper.id,
      paperTitle: paper.title,
      candidateNo: '20260001',
      finishedAt: DateTime.now(),
      partA: const PartAResult(
        score20: 18,
        accuracy: 90,
        fluency: 90,
        integrity: 90,
      ),
      partBQuestions: const [],
      partC: const OpenQuestionResult(
        label: 'Part C 故事复述',
        prompt: '故事梗概',
        transcript: 'Tom joined the club.',
        score: 20,
        fullScore: 24,
      ),
    );
    await tester.pumpWidget(
      wrapWithSafeArea(
        ScoreReportScreen(
          paper: paper,
          record: record,
          volume: 1.0,
          onRetry: () {},
          onHome: () {},
        ),
        padding,
      ),
    );
    await tester.pump();
    expect(tester.takeException(), isNull);
    expect(
      tester
          .getRect(
            find.descendant(
              of: find.byType(CelstTopBar),
              matching: find.text('模考诊断成绩单'),
            ),
          )
          .top,
      greaterThanOrEqualTo(48),
    );
    expect(tester.getRect(find.text('重考')).bottom, lessThanOrEqualTo(844 - 34));
    expect(tester.getRect(find.text('首页')).bottom, lessThanOrEqualTo(844 - 34));
  });

  testWidgets('Landscape notched device keeps top/bottom chrome clear of cutouts',
      (tester) async {
    const padding = EdgeInsets.fromLTRB(48, 24, 48, 21);
    await setViewport(tester, const Size(844, 390));

    // HomeScreen
    await tester.pumpWidget(
      wrapWithSafeArea(
        HomeScreen(
          keyPool: XfKeyPool(),
          paperRepository: PaperRepository(),
          onEnterSoundCheck: (_) {},
        ),
        padding,
      ),
    );
    await tester.pump();
    expect(tester.takeException(), isNull);
    expect(find.byType(CelstTopBar), findsNothing);
    final homeHeroRect = tester.getRect(find.byType(CelstTabHeroCard));
    expect(homeHeroRect.top, closeTo(24 + 35.2, 0.5));
    expect(homeHeroRect.left, greaterThanOrEqualTo(48));
    final startBtnRect = tester.getRect(find.text('进入考试'));
    expect(startBtnRect.bottom, lessThanOrEqualTo(390 - 21));
    expect(startBtnRect.right, lessThanOrEqualTo(844 - 48));
    final sidebar = find.byType(DesktopSidebarNav);
    expect(sidebar, findsOneWidget);
    final sidebarRect = tester.getRect(sidebar);
    expect(sidebarRect.left, greaterThanOrEqualTo(0));
    expect(sidebarRect.width, closeTo(DesktopSidebarNav.collapsedWidth, 0.5));
    expect(homeHeroRect.left, greaterThanOrEqualTo(sidebarRect.right));

    // ExamFlowScreen (partA)
    final paper = buildTestPaper();
    final cfg = ExamStartConfig(
      candidateNo: '20260001',
      candidateName: '考生',
      practiceMode: false,
      volume: 1.0,
      recordVolume: 0.7,
      paper: paper,
    );
    await tester.pumpWidget(
      wrapWithSafeArea(
        ExamFlowScreen(
          config: cfg,
          evaluator: CelstEvaluator(XfKeyPool()),
          onFinished: (_) {},
          onExit: () {},
          initialStage: ExamInitialStage.partA,
        ),
        padding,
      ),
    );
    await tester.pump();
    expect(tester.takeException(), isNull);
    final examTitleRect = tester.getRect(
      find.descendant(
        of: find.byType(CelstTopBar),
        matching: find.text('Part A 模仿朗读'),
      ),
    );
    expect(examTitleRect.top, greaterThanOrEqualTo(24));
    expect(examTitleRect.left, greaterThanOrEqualTo(48));
    final footerStatusRect = tester.getRect(
      find.descendant(
        of: find.byType(CelstExamFooter),
        matching: find.text('观看视频'),
      ),
    );
    expect(footerStatusRect.bottom, lessThanOrEqualTo(390 - 21));
    expect(footerStatusRect.left, greaterThanOrEqualTo(48));
  });

  testWidgets('HomeScreen rejects invalid ZIP import and shows error dialog',
      (tester) async {
    await setViewport(tester, const Size(360, 640));
    await tester.pumpWidget(
      MaterialApp(
        theme: CelstColors.theme(),
        home: HomeScreen(
          keyPool: XfKeyPool(),
          paperRepository: PaperRepository(),
          onEnterSoundCheck: (_) {},
          pickZipFileOverride: () async => (
            name: 'broken.zip',
            bytes: Uint8List.fromList([1, 2, 3, 4, 5]),
          ),
        ),
      ),
    );
    await tester.pump();
    await tester.tap(find.text('导入试卷'));
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 200));

    expect(tester.takeException(), isNull);
    expect(find.byType(AlertDialog), findsOneWidget);
    expect(find.text('导入失败'), findsOneWidget);
    expect(
      find.descendant(
        of: find.byType(AlertDialog),
        matching: find.textContaining('不是有效的 ZIP 压缩包'),
      ),
      findsOneWidget,
    );
    await tester.tap(find.text('我知道了'));
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 300));
    expect(find.byType(AlertDialog), findsNothing);
  });

  testWidgets('Exam top bar shows pause, speed selector (0.8/1.0/1.2/1.5x), and volume without overflow',
      (tester) async {
    for (final sz in const [Size(360, 640), Size(1280, 720)]) {
      await setViewport(tester, sz);
      final paper = buildTestPaper();
      final cfg = ExamStartConfig(
        candidateNo: '20260001',
        candidateName: '考生',
        practiceMode: false,
        volume: 1.0,
        recordVolume: 0.7,
        paper: paper,
      );
      await tester.pumpWidget(
        MaterialApp(
          theme: CelstColors.theme(),
          home: ExamFlowScreen(
            key: ValueKey(sz),
            config: cfg,
            evaluator: CelstEvaluator(XfKeyPool()),
            onFinished: (_) {},
            onExit: () {},
            initialStage: ExamInitialStage.partA,
          ),
        ),
      );
      await tester.pump();
      expect(tester.takeException(), isNull);

      expect(find.text('1.0x'), findsOneWidget);
      expect(find.byIcon(Icons.pause_rounded), findsOneWidget);
      expect(
        find.descendant(
          of: find.byType(CelstTopBar),
          matching: find.byIcon(Icons.volume_up_rounded),
        ),
        findsOneWidget,
      );

      // Pause and resume
      await tester.tap(find.byIcon(Icons.pause_rounded));
      await tester.pump();
      expect(find.byIcon(Icons.play_arrow_rounded), findsOneWidget);
      expect(find.text('已暂停'), findsWidgets);
      await tester.tap(find.byIcon(Icons.play_arrow_rounded));
      await tester.pump();
      expect(find.byIcon(Icons.pause_rounded), findsOneWidget);

      // Speed menu
      await tester.tap(find.text('1.0x'));
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 250));
      expect(find.text('0.8x'), findsOneWidget);
      expect(find.text('1.2x'), findsOneWidget);
      expect(find.text('1.5x'), findsOneWidget);
      await tester.tap(find.text('1.5x'));
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 400));
      expect(
        find.descendant(
          of: find.byType(CelstTopBar),
          matching: find.text('1.5x'),
        ),
        findsOneWidget,
      );
      expect(tester.takeException(), isNull);
    }
  });

  testWidgets('Part A follows authentic CELST sequence with bilingual prompts and 5s countdowns',
      (tester) async {
    await setViewport(tester, const Size(360, 640));
    final paper = buildTestPaper();
    final cfg = ExamStartConfig(
      candidateNo: '20260001',
      candidateName: '考生',
      practiceMode: false,
      volume: 1.0,
      recordVolume: 0.7,
      paper: paper,
    );
    await tester.pumpWidget(
      MaterialApp(
        theme: CelstColors.theme(),
        home: ExamFlowScreen(
          config: cfg,
          evaluator: CelstEvaluator(XfKeyPool()),
          onFinished: (_) {},
          onExit: () {},
          initialStage: ExamInitialStage.partA,
        ),
      ),
    );
    await tester.pump();
    expect(find.text('听原音'), findsWidgets);
    expect(find.text('准备'), findsOneWidget);
    expect(find.text('再听一遍'), findsOneWidget);
    expect(find.text('朗读'), findsOneWidget);

    // aListen -> aPrepPrompt (bilingual) -> aPrep (01:00, 请等待)
    await tester.tap(find.byIcon(Icons.skip_next_rounded));
    await tester.pump();
    expect(find.text('Now you have ONE minute to practise reading.'), findsOneWidget);
    expect(find.text('现在你有一分钟的准备时间。'), findsOneWidget);
    await tester.tap(find.byIcon(Icons.skip_next_rounded));
    await tester.pump();
    expect(find.text('01:00'), findsOneWidget);
    expect(find.text('请等待'), findsOneWidget);
    // aPrep -> aListenAgainPrompt (bilingual) -> aListenAgainCountdown (00:05) -> aListenAgain
    await tester.tap(find.byIcon(Icons.skip_next_rounded));
    await tester.pump();
    expect(
      find.text('Now listen to the speaker once again. And try to read after the speaker.'),
      findsOneWidget,
    );
    expect(find.text('现在请对照原文，再听一遍录音。'), findsOneWidget);
    await tester.tap(find.byIcon(Icons.skip_next_rounded));
    await tester.pump();
    expect(find.text('00:05'), findsOneWidget);
    await tester.tap(find.byIcon(Icons.skip_next_rounded));
    await tester.pump();
    expect(find.text('Part A · 再听一遍'), findsOneWidget);
    expect(find.text(paper.partA.text), findsOneWidget);
    // aListenAgain -> aRecordPrompt (bilingual) -> aRecordCountdown (00:05)
    await tester.tap(find.byIcon(Icons.skip_next_rounded));
    await tester.pump();
    expect(find.text('Now read as the speaker in the video.'), findsOneWidget);
    expect(find.text('现在开始录音。'), findsOneWidget);
    await tester.tap(find.byIcon(Icons.skip_next_rounded));
    await tester.pump();
    expect(find.text('00:05'), findsOneWidget);
    expect(tester.takeException(), isNull);
  });

  testWidgets('Part B shows 30s scenario prep, overlaid red 3-2-1, 1x dialogue, bilingual prompts, 2x reply, and 1x 5A',
      (tester) async {
    await setViewport(tester, const Size(360, 640));
    final paper = buildTestPaper();
    final cfg = ExamStartConfig(
      candidateNo: '20260001',
      candidateName: '考生',
      practiceMode: false,
      volume: 1.0,
      recordVolume: 0.7,
      paper: paper,
    );
    await tester.pumpWidget(
      MaterialApp(
        theme: CelstColors.theme(),
        home: ExamFlowScreen(
          config: cfg,
          evaluator: CelstEvaluator(XfKeyPool()),
          onFinished: (_) {},
          onExit: () {},
          initialStage: ExamInitialStage.partBScenario,
        ),
      ),
    );
    await tester.pump();
    expect(find.text('00:30'), findsOneWidget);
    expect(find.text('阅读题目'), findsOneWidget);
    expect(find.text('请阅读情景说明并做好准备'), findsOneWidget);
    expect(find.text('参考词汇'), findsOneWidget);

    // Scenario stays rendered underneath red 3-2-1 countdown
    await tester.tap(find.byIcon(Icons.skip_next_rounded));
    await tester.pump();
    final digitFinder = find.text('3');
    expect(digitFinder, findsOneWidget);
    final digitWidget = tester.widget<Text>(digitFinder);
    expect(digitWidget.style?.color, CelstColors.red);
    expect(digitWidget.style?.fontSize, greaterThanOrEqualTo(120));
    expect(find.text('参考词汇'), findsOneWidget);

    // bCountdown321 -> bDialogue (1x) -> bAskPrompt (bilingual) -> bAskPrep (00:20, NO extra 5s gap)
    await tester.tap(find.byIcon(Icons.skip_next_rounded));
    await tester.pump();
    expect(find.text('Part B · 听对话'), findsOneWidget);
    await tester.tap(find.byIcon(Icons.skip_next_rounded));
    await tester.pump();
    expect(find.textContaining('Now please ask the speaker three questions.'), findsOneWidget);
    expect(find.textContaining('下面请用英语提出三个问题。'), findsOneWidget);
    await tester.tap(find.byIcon(Icons.skip_next_rounded));
    await tester.pump();
    expect(find.text('00:20'), findsOneWidget);
    // bAskPrep -> bAskRecord directly (no extra 5s gap)
    await tester.tap(find.byIcon(Icons.skip_next_rounded));
    await tester.pump();
    expect(find.text('第 1 / 3 问'), findsOneWidget);
    expect(find.text('00:10'), findsOneWidget);
    // bAskRecord -> bAskReply1 -> bAskReplyGap -> bAskReply2
    await tester.tap(find.byIcon(Icons.skip_next_rounded));
    await tester.pump();
    expect(find.text('计算机回答'), findsOneWidget);
    await tester.tap(find.byIcon(Icons.skip_next_rounded));
    await tester.pump();
    expect(find.text('请准备再听一遍'), findsOneWidget);
    expect(find.text('00:02'), findsOneWidget);
    await tester.tap(find.byIcon(Icons.skip_next_rounded));
    await tester.pump();
    expect(find.text('计算机回答（第 2 遍）'), findsOneWidget);
    expect(tester.takeException(), isNull);
  });

  testWidgets('Part B 5-answers skips lead-in audio, pauses 0.9s, plays 2x question with 2s gap, 10s prep, 10s record',
      (tester) async {
    await setViewport(tester, const Size(360, 640));
    final paper = buildTestPaper();
    final cfg = ExamStartConfig(
      candidateNo: '20260001',
      candidateName: '考生',
      practiceMode: false,
      volume: 1.0,
      recordVolume: 0.7,
      paper: paper,
    );
    await tester.pumpWidget(
      MaterialApp(
        theme: CelstColors.theme(),
        home: ExamFlowScreen(
          config: cfg,
          evaluator: CelstEvaluator(XfKeyPool()),
          onFinished: (_) {},
          onExit: () {},
          initialStage: ExamInitialStage.partBAns,
        ),
      ),
    );
    await tester.pump();
    expect(find.text('现在请准备回答第1个问题。'), findsOneWidget);
    expect(find.text('Please get ready to answer the first question.'), findsOneWidget);
    expect(find.text('听语音（引导语）'), findsNothing);
    // Five answers enters 0.9s silent bAnsLeadGap directly -> bAnsListen1 -> bAnsListenGap (00:02) -> bAnsListen2 -> bAnsPrep (00:10) -> bAnsRecord
    expect(find.text('五答 1/5 · 即将提问'), findsOneWidget);
    await tester.tap(find.byIcon(Icons.skip_next_rounded));
    await tester.pump();
    expect(find.text('听语音（计算机提问）'), findsOneWidget);
    expect(find.text(paper.partB.fiveAnswers.first.questionEn), findsNothing);
    await tester.tap(find.byIcon(Icons.skip_next_rounded));
    await tester.pump();
    expect(find.text('请准备再听一遍'), findsOneWidget);
    expect(find.text('00:02'), findsOneWidget);
    await tester.tap(find.byIcon(Icons.skip_next_rounded));
    await tester.pump();
    expect(find.text('听语音（计算机提问 · 第 2 遍）'), findsOneWidget);
    expect(find.text(paper.partB.fiveAnswers.first.questionEn), findsNothing);
    await tester.tap(find.byIcon(Icons.skip_next_rounded));
    await tester.pump();
    expect(find.text('00:10'), findsOneWidget);
    expect(find.text('准备作答'), findsOneWidget);
    expect(tester.takeException(), isNull);
  });

  testWidgets('Part C follows 15s prompt -> listen1 -> 5s -> listen2 -> 60s prep -> retell prompt -> 5s -> record',
      (tester) async {
    await setViewport(tester, const Size(1280, 720));
    final paper = buildTestPaper();
    final cfg = ExamStartConfig(
      candidateNo: '20260001',
      candidateName: '考生',
      practiceMode: false,
      volume: 1.0,
      recordVolume: 0.7,
      paper: paper,
    );
    await tester.pumpWidget(
      MaterialApp(
        theme: CelstColors.theme(),
        home: ExamFlowScreen(
          config: cfg,
          evaluator: CelstEvaluator(XfKeyPool()),
          onFinished: (_) {},
          onExit: () {},
          startAtPartC: true,
        ),
      ),
    );
    await tester.pump();
    expect(find.text('00:15'), findsOneWidget);
    expect(find.text('看题'), findsOneWidget);

    await tester.tap(find.byIcon(Icons.skip_next_rounded));
    await tester.pump();
    expect(find.text('Part C · 第 1 / 2 遍'), findsOneWidget);
    await tester.tap(find.byIcon(Icons.skip_next_rounded));
    await tester.pump();
    expect(find.text('00:05'), findsOneWidget);
    await tester.tap(find.byIcon(Icons.skip_next_rounded));
    await tester.pump();
    expect(find.text('Part C · 第 2 / 2 遍'), findsOneWidget);
    await tester.tap(find.byIcon(Icons.skip_next_rounded));
    await tester.pump();
    expect(find.text('01:00'), findsOneWidget);
    await tester.tap(find.byIcon(Icons.skip_next_rounded));
    await tester.pump();
    expect(find.text('Now please get ready. When you hear a beep, begin to retell it.'), findsOneWidget);
    expect(find.text('现在开始复述。'), findsOneWidget);
    await tester.tap(find.byIcon(Icons.skip_next_rounded));
    await tester.pump();
    expect(find.text('00:05'), findsOneWidget);
    expect(tester.takeException(), isNull);
  });

  testWidgets('CelstExamFooter shows loading spinner instead of countdown when isLoading is true',
      (tester) async {
    await setViewport(tester, const Size(360, 640));
    await tester.pumpWidget(
      MaterialApp(
        theme: CelstColors.theme(),
        home: const Scaffold(
          body: Align(
            alignment: Alignment.bottomCenter,
            child: CelstExamFooter(
              state: ExamFooterState.listen,
              statusTitle: '加载中',
              stageText: 'Part A · 听原音',
              progressRight: '00:00 / 01:00',
              progressPct: 0.0,
              remainingSec: 60,
              isLoading: true,
            ),
          ),
        ),
      ),
    );
    await tester.pump();
    expect(tester.takeException(), isNull);
    expect(find.byType(CircularProgressIndicator), findsOneWidget);
    expect(find.text('01:00'), findsNothing);
  });

  testWidgets('FloatingGlassNavBar switches between Home and 3 placeholder tabs cleanly',
      (tester) async {
    final specs = [
      (const Size(360, 640), EdgeInsets.zero),
      (const Size(390, 844), const EdgeInsets.only(top: 48, bottom: 34)),
      (const Size(1280, 720), EdgeInsets.zero),
    ];

    for (final (size, padding) in specs) {
      await setViewport(tester, size);
      await tester.pumpWidget(
        wrapWithSafeArea(
          HomeScreen(
            key: ValueKey('nav-tabs-${size.width}x${size.height}'),
            keyPool: XfKeyPool(),
            paperRepository: PaperRepository(),
            onEnterSoundCheck: (_) {},
          ),
          padding,
        ),
      );
      await tester.pump();
      expect(tester.takeException(), isNull);

      final isDesktop = size.width >= 720 && size.width > size.height;
      final nav = isDesktop
          ? find.byType(DesktopSidebarNav)
          : find.byType(FloatingGlassNavBar);
      expect(nav, findsOneWidget);
      expect(
        find.descendant(of: nav, matching: find.byType(BackdropFilter)),
        findsOneWidget,
      );
      if (isDesktop) {
        expect(
          tester.getSize(nav).width,
          closeTo(DesktopSidebarNav.collapsedWidth, 0.5),
        );
        expect(find.byKey(DesktopSidebarNav.brandTitleKey), findsNothing);
        await tester.tap(find.byKey(DesktopSidebarNav.toggleButtonKey));
        await tester.pumpAndSettle();
        expect(
          tester.getSize(nav).width,
          closeTo(DesktopSidebarNav.expandedWidth, 0.5),
        );
        final navRect = tester.getRect(nav);
        final toggleRect =
            tester.getRect(find.byKey(DesktopSidebarNav.toggleButtonKey));
        final titleFinder = find.byKey(DesktopSidebarNav.brandTitleKey);
        expect(titleFinder, findsOneWidget);
        final titleRect = tester.getRect(titleFinder);
        expect(titleRect.right, lessThanOrEqualTo(toggleRect.left));
        expect(toggleRect.center.dx, greaterThan(navRect.center.dx));
      }
      for (final label in const ['首页', '历史成绩', 'Aure', '账号']) {
        expect(
          find.descendant(of: nav, matching: find.text(label)),
          findsOneWidget,
        );
      }

      // Section Training cards are embedded directly inside 首页
      expect(find.text('Part A · 模仿朗读特训'), findsOneWidget);
      expect(find.text('Part B · 角色扮演特训'), findsOneWidget);
      expect(find.text('Part C · 故事复述特训'), findsOneWidget);
      expect(find.text('即将上线'), findsNothing);

      // Switch to 历史成绩
      await tester.tap(find.descendant(of: nav, matching: find.text('历史成绩')));
      await tester.pumpAndSettle();
      expect(tester.takeException(), isNull);
      expect(find.text('暂无练习记录'), findsOneWidget);
      for (final removed in const ['模考成绩档案', '分项能力趋势', '录音与诊断回放']) {
        expect(find.text(removed), findsNothing);
      }

      // Switch to Aure
      await tester.tap(find.descendant(of: nav, matching: find.text('Aure')));
      await tester.pumpAndSettle();
      expect(tester.takeException(), isNull);
      expect(find.byType(CelstTopBar), findsNothing);

      // Switch to 账号
      await tester.tap(find.descendant(of: nav, matching: find.text('账号')));
      await tester.pumpAndSettle();
      expect(tester.takeException(), isNull);
      expect(find.byType(AccountPlaceholderView), findsOneWidget);
      expect(
        find.descendant(
          of: find.byType(AccountPlaceholderView),
          matching: find.text('功能开发中，敬请期待'),
        ),
        findsOneWidget,
      );
      expect(
        find.descendant(
          of: find.byType(AccountPlaceholderView),
          matching: find.text('外观主题'),
        ),
        findsNothing,
      );
      expect(find.byKey(AccountTabView.themeToggleKey), findsOneWidget);
      for (final removed in const ['云端数据同步', '个性化学习偏好', '关于 OpenCELST']) {
        expect(find.text(removed), findsNothing);
      }

      // Switch back to 首页
      await tester.tap(find.descendant(of: nav, matching: find.text('首页')));
      await tester.pumpAndSettle();
      expect(tester.takeException(), isNull);
      expect(find.text('进入考试'), findsOneWidget);
    }
  });

  testWidgets('AiGenerationProgressView renders cleanly in both light and dark themes',
      (tester) async {
    final sampleProgress = AiGenerationProgress(
      progress: 0.64,
      stageLabel: '合成 Part B/C 考试配音',
      engineLabel: '云端实时进度',
      elapsedSec: 12,
      steps: AiGenerationProgress.buildBackendSteps(
        activeIndex: 3,
        activeDetail: '正在打包 11 段音频...',
      ),
    );
    for (final theme in [CelstColors.theme(), CelstColors.darkTheme()]) {
      await setViewport(tester, const Size(390, 844));
      await tester.pumpWidget(
        MaterialApp(
          theme: theme,
          home: Scaffold(
            body: Center(
              child: Padding(
                padding: const EdgeInsets.all(16),
                child: AiGenerationProgressView(progress: sampleProgress),
              ),
            ),
          ),
        ),
      );
      await tester.pump();
      expect(tester.takeException(), isNull);
      expect(find.text('64%'), findsOneWidget);
      expect(find.text('00:12'), findsOneWidget);
      expect(find.text('云端实时进度'), findsOneWidget);
      expect(find.text('合成 Part B/C 考试配音'), findsWidgets);
    }
  });

  testWidgets('All core screens render cleanly in dark theme and support theme switching',
      (tester) async {
    final paper = buildTestPaper();
    final cfg = ExamStartConfig(
      candidateNo: '20260001',
      candidateName: '考生',
      practiceMode: false,
      volume: 1.0,
      recordVolume: 0.85,
      paper: paper,
    );
    final record = ExamRecord(
      id: 'dark-rec-1',
      paperId: paper.id,
      paperTitle: paper.title,
      candidateNo: '20260001',
      finishedAt: DateTime(2026, 12, 26),
      partA: const PartAResult(
        score20: 17.5,
        accuracy: 88,
        fluency: 90,
        integrity: 92,
      ),
      partBQuestions: const [],
      partC: const OpenQuestionResult(
        label: 'Part C 故事复述',
        prompt: '梗概',
        transcript: 'Tom joined the club.',
        score: 19,
        fullScore: 24,
      ),
    );

    final themeCtrl = ThemeController(initialMode: ThemeMode.dark);
    addTearDown(themeCtrl.dispose);

    await setViewport(tester, const Size(390, 844));
    await tester.pumpWidget(
      AnimatedBuilder(
        animation: themeCtrl,
        builder: (context, _) => MaterialApp(
          theme: CelstColors.theme(),
          darkTheme: CelstColors.darkTheme(),
          themeMode: themeCtrl.mode,
          builder: (context, child) => ThemeControllerScope(
            controller: themeCtrl,
            child: child ?? const SizedBox.shrink(),
          ),
          home: HomeScreen(
            keyPool: XfKeyPool(),
            paperRepository: PaperRepository(),
            onEnterSoundCheck: (_) {},
          ),
        ),
      ),
    );
    await tester.pump();
    expect(tester.takeException(), isNull);
    expect(find.byType(FloatingGlassNavBar), findsOneWidget);

    // Switch to 账号 tab and toggle theme via top-right circular button
    await tester.tap(find.descendant(of: find.byType(FloatingGlassNavBar), matching: find.text('账号')));
    await tester.pumpAndSettle();
    expect(find.text('外观主题'), findsNothing);
    await tester.tap(find.byKey(AccountTabView.themeToggleKey));
    await tester.pumpAndSettle();
    expect(themeCtrl.mode, ThemeMode.light);
    await tester.tap(find.byKey(AccountTabView.themeToggleKey));
    await tester.pumpAndSettle();
    expect(themeCtrl.mode, ThemeMode.dark);
    expect(tester.takeException(), isNull);

    // SoundCheckScreen in dark theme
    await tester.pumpWidget(
      MaterialApp(
        theme: CelstColors.darkTheme(),
        home: SoundCheckScreen(onConfirmed: (_, __) {}, onBack: () {}),
      ),
    );
    await tester.pump();
    expect(tester.takeException(), isNull);

    // ExamFlowScreen in dark theme
    await tester.pumpWidget(
      MaterialApp(
        theme: CelstColors.darkTheme(),
        home: ExamFlowScreen(
          config: cfg,
          evaluator: CelstEvaluator(XfKeyPool()),
          onFinished: (_) {},
          onExit: () {},
          initialStage: ExamInitialStage.partA,
        ),
      ),
    );
    await tester.pump();
    expect(tester.takeException(), isNull);

    // ScoreReportScreen in dark theme
    await tester.pumpWidget(
      MaterialApp(
        theme: CelstColors.darkTheme(),
        home: ScoreReportScreen(
          paper: paper,
          record: record,
          volume: 1.0,
          onRetry: () {},
          onHome: () {},
        ),
      ),
    );
    await tester.pump();
    expect(tester.takeException(), isNull);
  });

  testWidgets(
      'Top-bar volume control is hidden on Home (all tabs) and SoundCheck, and shown on Exam (mobile & desktop)',
      (tester) async {
    final paper = buildTestPaper();
    final cfg = ExamStartConfig(
      candidateNo: '20260001',
      candidateName: '考生',
      practiceMode: false,
      volume: 1.0,
      recordVolume: 0.7,
      paper: paper,
    );

    for (final spec in const [
      (size: Size(390, 844), desktop: false),
      (size: Size(1280, 800), desktop: true),
    ]) {
      await setViewport(tester, spec.size);

      // 1. Direct CelstTopBar guard: omitting showVolumeControl keeps volume hidden
      await tester.pumpWidget(
        MaterialApp(
          theme: CelstColors.theme(),
          home: Scaffold(
            body: Column(
              children: [
                CelstTopBar(
                  title: 'Test',
                  activePart: 0,
                  onVolumeChanged: (_) {},
                ),
              ],
            ),
          ),
        ),
      );
      await tester.pump();
      expect(tester.takeException(), isNull);
      expect(
        find.descendant(
          of: find.byType(CelstTopBar),
          matching: find.byIcon(Icons.volume_up_rounded),
        ),
        findsNothing,
      );
      expect(
        find.descendant(
          of: find.byType(CelstTopBar),
          matching: find.byType(Slider),
        ),
        findsNothing,
      );

      // 2. HomeScreen across all 4 tabs has no CelstTopBar or volume/theme toggle in top bar
      await tester.pumpWidget(
        MaterialApp(
          theme: CelstColors.theme(),
          home: HomeScreen(
            key: ValueKey('vol-home-${spec.size}'),
            keyPool: XfKeyPool(),
            paperRepository: PaperRepository(),
            onEnterSoundCheck: (_) {},
          ),
        ),
      );
      await tester.pump();
      final isDesktopHome =
          spec.size.width >= 720 && spec.size.width > spec.size.height;
      for (final tabLabel in const ['首页', '历史成绩', 'Aure', '账号']) {
        await tester.tap(
          isDesktopHome
              ? find.byKey(Key('desktop-sidebar-item-$tabLabel'))
              : find.descendant(
                  of: find.byType(FloatingGlassNavBar),
                  matching: find.text(tabLabel),
                ),
        );
        await tester.pump(const Duration(milliseconds: 250));
        expect(tester.takeException(), isNull);
        expect(
          find.byType(CelstTopBar),
          findsNothing,
          reason: 'Home tab $tabLabel at ${spec.size} must not render legacy CelstTopBar',
        );
        expect(
          find.byType(PopupMenuButton<ThemeMode>),
          findsNothing,
          reason: 'Home tab $tabLabel at ${spec.size} must not show top-right theme toggle button',
        );
      }

      // 3. SoundCheckScreen: hidden in top bar, present in body
      await tester.pumpWidget(
        MaterialApp(
          theme: CelstColors.theme(),
          home: SoundCheckScreen(
            key: ValueKey('vol-soundcheck-${spec.size}'),
            onConfirmed: (_, __) {},
            onBack: () {},
          ),
        ),
      );
      await tester.pump();
      expect(tester.takeException(), isNull);
      expect(
        find.descendant(
          of: find.byType(CelstTopBar),
          matching: find.byIcon(Icons.volume_up_rounded),
        ),
        findsNothing,
      );
      expect(
        find.descendant(
          of: find.byType(CelstTopBar),
          matching: find.byType(Slider),
        ),
        findsNothing,
      );
      expect(find.text('放音音量'), findsOneWidget);
      expect(find.text('录音音量'), findsOneWidget);
      await tester.pump(const Duration(milliseconds: 1600));

      // 4. ExamFlowScreen at intro and partA
      for (final stage in const [ExamInitialStage.intro, ExamInitialStage.partA]) {
        await tester.pumpWidget(
          MaterialApp(
            theme: CelstColors.theme(),
            home: ExamFlowScreen(
              key: ValueKey('vol-exam-${spec.size}-$stage'),
              config: cfg,
              evaluator: CelstEvaluator(XfKeyPool()),
              onFinished: (_) {},
              onExit: () {},
              initialStage: stage,
            ),
          ),
        );
        await tester.pump();
        expect(tester.takeException(), isNull);

        final topVolIcon = find.descendant(
          of: find.byType(CelstTopBar),
          matching: find.byIcon(Icons.volume_up_rounded),
        );
        expect(
          topVolIcon,
          findsOneWidget,
          reason: 'Exam $stage at ${spec.size} should show top-bar volume control',
        );

        if (spec.desktop) {
          expect(
            find.descendant(
              of: find.byType(CelstTopBar),
              matching: find.byType(Slider),
            ),
            findsOneWidget,
          );
        } else {
          await tester.tap(topVolIcon);
          await tester.pump(const Duration(milliseconds: 350));
          expect(find.text('放音音量'), findsOneWidget);
          expect(find.byType(Slider), findsOneWidget);
          await tester.tapAt(const Offset(10, 10));
          await tester.pump(const Duration(milliseconds: 350));
        }
      }
    }
  });

  testWidgets(
      'FloatingGlassNavBar renders visibly with pointer hover regions across desktop/web and mobile viewports in light and dark themes',
      (tester) async {
    final cases = [
      (size: const Size(1280, 720), theme: CelstColors.theme(), label: 'desktop-1280-light'),
      (size: const Size(1440, 900), theme: CelstColors.darkTheme(), label: 'desktop-1440-dark'),
      (size: const Size(1920, 1080), theme: CelstColors.theme(), label: 'desktop-1920-light'),
      (size: const Size(720, 800), theme: CelstColors.darkTheme(), label: 'tablet-720-dark'),
      (size: const Size(390, 844), theme: CelstColors.theme(), label: 'mobile-390-light'),
    ];

    for (final c in cases) {
      await setViewport(tester, c.size);
      await tester.pumpWidget(
        MaterialApp(
          theme: c.theme,
          home: HomeScreen(
            key: ValueKey('cross-platform-nav-${c.label}'),
            keyPool: XfKeyPool(),
            paperRepository: PaperRepository(),
            onEnterSoundCheck: (_) {},
          ),
        ),
      );
      await tester.pump();
      expect(tester.takeException(), isNull, reason: c.label);

      final isDesktop = c.size.width >= 720 && c.size.width > c.size.height;
      final nav = isDesktop
          ? find.byType(DesktopSidebarNav)
          : find.byType(FloatingGlassNavBar);
      expect(nav, findsOneWidget, reason: c.label);

      final backdrop = find.descendant(
        of: nav,
        matching: find.byType(BackdropFilter),
      );
      expect(backdrop, findsOneWidget, reason: c.label);

      final pillRect = tester.getRect(backdrop);
      expect(pillRect.width, greaterThan(0), reason: c.label);
      expect(pillRect.height, greaterThan(0), reason: c.label);
      expect(pillRect.left, greaterThanOrEqualTo(0), reason: c.label);
      expect(pillRect.right, lessThanOrEqualTo(c.size.width), reason: c.label);
      expect(pillRect.bottom, lessThanOrEqualTo(c.size.height), reason: c.label);
      if (isDesktop) {
        expect(
          pillRect.width,
          closeTo(DesktopSidebarNav.collapsedWidth, 0.5),
          reason: '${c.label} sidebar starts collapsed',
        );
        await tester.tap(find.byKey(DesktopSidebarNav.toggleButtonKey));
        await tester.pumpAndSettle();
        expect(
          tester.getRect(nav).width,
          closeTo(DesktopSidebarNav.expandedWidth, 0.5),
          reason: '${c.label} sidebar expands cleanly',
        );
      } else {
        expect(
          pillRect.center.dx,
          closeTo(c.size.width / 2, 1.0),
          reason: '${c.label} pill should be horizontally centered',
        );
      }

      final mouseRegions = isDesktop
          ? find.descendant(
              of: nav,
              matching: find.byWidgetPredicate(
                (w) => w is MouseRegion && w.cursor == SystemMouseCursors.click,
              ),
            )
          : find.descendant(
              of: nav,
              matching: find.byType(MouseRegion),
            );
      expect(mouseRegions, isDesktop ? findsAtLeastNWidgets(4) : findsNWidgets(4), reason: c.label);
      for (final mr in tester.widgetList<MouseRegion>(mouseRegions)) {
        expect(mr.cursor, SystemMouseCursors.click, reason: c.label);
      }

      // Switch across all 4 tabs and verify expected view mounts cleanly
      expect(find.text('Part A · 模仿朗读特训'), findsOneWidget, reason: c.label);

      await tester.tap(find.descendant(of: nav, matching: find.text('历史成绩')));
      await tester.pump(const Duration(milliseconds: 300));
      expect(tester.takeException(), isNull, reason: '${c.label} -> 历史成绩');
      expect(find.text('暂无练习记录'), findsOneWidget, reason: c.label);

      await tester.tap(find.descendant(of: nav, matching: find.text('Aure')));
      await tester.pump(const Duration(milliseconds: 300));
      expect(tester.takeException(), isNull, reason: '${c.label} -> Aure');

      await tester.tap(find.descendant(of: nav, matching: find.text('账号')));
      await tester.pump(const Duration(milliseconds: 300));
      expect(tester.takeException(), isNull, reason: '${c.label} -> 账号');
      expect(find.byType(AccountPlaceholderView), findsOneWidget, reason: c.label);

      await tester.tap(find.descendant(of: nav, matching: find.text('首页')));
      await tester.pump(const Duration(milliseconds: 300));
      expect(tester.takeException(), isNull, reason: '${c.label} -> 首页');
      expect(find.text('进入考试'), findsOneWidget, reason: c.label);
    }
  });

  testWidgets(
      'SystemUiOverlayStyle uses transparent non-enforced nav bar and root AnnotatedRegion wraps app',
      (tester) async {
    final darkStyle = celstSystemUiOverlayStyle(Brightness.dark);
    expect(darkStyle.statusBarColor, Colors.transparent);
    expect(darkStyle.systemNavigationBarColor, Colors.transparent);
    expect(darkStyle.systemNavigationBarDividerColor, Colors.transparent);
    expect(darkStyle.systemNavigationBarContrastEnforced, isFalse);
    expect(darkStyle.systemNavigationBarIconBrightness, Brightness.light);

    final lightStyle = celstSystemUiOverlayStyle(Brightness.light);
    expect(lightStyle.statusBarColor, Colors.transparent);
    expect(lightStyle.systemNavigationBarColor, Colors.transparent);
    expect(lightStyle.systemNavigationBarDividerColor, Colors.transparent);
    expect(lightStyle.systemNavigationBarContrastEnforced, isFalse);
    expect(lightStyle.systemNavigationBarIconBrightness, Brightness.dark);

    await setViewport(tester, const Size(390, 844));
    await tester.pumpWidget(const OpenCelstApp());
    await tester.pump();
    expect(tester.takeException(), isNull);

    final regions = tester
        .widgetList<AnnotatedRegion<SystemUiOverlayStyle>>(
          find.byType(AnnotatedRegion<SystemUiOverlayStyle>),
        )
        .toList();
    expect(regions, isNotEmpty);
    final rootRegion = regions.first;
    expect(rootRegion.value.statusBarColor, Colors.transparent);
    expect(rootRegion.value.systemNavigationBarColor, Colors.transparent);
    expect(rootRegion.value.systemNavigationBarDividerColor, Colors.transparent);
    expect(rootRegion.value.systemNavigationBarContrastEnforced, isFalse);
  });

  testWidgets(
      'All four tabs have no legacy CelstTopBar or status badges and share identical CelstTabHeroCard geometry across viewports and themes',
      (tester) async {
    final cases = [
      (size: const Size(360, 640), theme: CelstColors.theme(), label: 'mobile-360-light'),
      (size: const Size(390, 844), theme: CelstColors.darkTheme(), label: 'mobile-390-dark'),
      (size: const Size(720, 800), theme: CelstColors.theme(), label: 'tablet-720-light'),
      (size: const Size(844, 390), theme: CelstColors.darkTheme(), label: 'landscape-844-dark'),
      (size: const Size(1280, 720), theme: CelstColors.theme(), label: 'desktop-1280-light'),
      (size: const Size(1920, 1080), theme: CelstColors.darkTheme(), label: 'desktop-1920-dark'),
    ];

    for (final c in cases) {
      await setViewport(tester, c.size);
      await tester.pumpWidget(
        MaterialApp(
          theme: c.theme,
          home: HomeScreen(
            key: ValueKey('hero-consistency-${c.label}'),
            keyPool: XfKeyPool(),
            paperRepository: PaperRepository(),
            onEnterSoundCheck: (_) {},
          ),
        ),
      );
      await tester.pump();
      expect(tester.takeException(), isNull, reason: c.label);

      final isDesktop = c.size.width >= 720 && c.size.width > c.size.height;
      final nav = isDesktop
          ? find.byType(DesktopSidebarNav)
          : find.byType(FloatingGlassNavBar);
      final isWideDesktop = c.size.width >= 1280 && c.size.height >= 720;

      Rect? homeHeroRect;
      Rect? homeLeadingRect;

      for (final tabLabel in const ['首页', '历史成绩', '账号']) {
        if (tabLabel != '首页') {
          await tester.tap(
            isDesktop
                ? find.byKey(Key('desktop-sidebar-item-$tabLabel'))
                : find.descendant(of: nav, matching: find.text(tabLabel)),
          );
          await tester.pump(const Duration(milliseconds: 250));
        }
        expect(tester.takeException(), isNull, reason: '${c.label} -> $tabLabel');

        expect(find.byType(CelstTopBar), findsNothing, reason: '${c.label} -> $tabLabel must not have legacy CelstTopBar');
        expect(find.text('真题模拟'), findsNothing, reason: '${c.label} -> $tabLabel');
        expect(find.text('即将上线'), findsNothing, reason: '${c.label} -> $tabLabel');

        final heroFinder = find.byType(CelstTabHeroCard);
        expect(heroFinder, findsOneWidget, reason: '${c.label} -> $tabLabel');
        final heroRect = tester.getRect(heroFinder);

        final leadingFinder = find.byKey(CelstTabHeroCard.leadingKey);
        expect(leadingFinder, findsOneWidget, reason: '${c.label} -> $tabLabel leading badge');
        final leadingRect = tester.getRect(leadingFinder);
        expect(leadingRect.width, closeTo(68.0, 0.5), reason: '${c.label} -> $tabLabel leading.width');
        expect(leadingRect.height, closeTo(68.0, 0.5), reason: '${c.label} -> $tabLabel leading.height');

        if (tabLabel == '首页') {
          homeHeroRect = heroRect;
          homeLeadingRect = leadingRect;
          final logoImgFinder = find.descendant(
            of: leadingFinder,
            matching: find.byType(Image),
          );
          expect(logoImgFinder, findsOneWidget, reason: '${c.label} -> 首页 logo Image');
          final logoImgRect = tester.getRect(logoImgFinder);
          expect(logoImgRect.width, closeTo(56.0, 0.5), reason: '${c.label} -> 首页 logo Image width (2x)');
          expect(logoImgRect.height, closeTo(56.0, 0.5), reason: '${c.label} -> 首页 logo Image height (2x)');
        } else {
          expect(heroRect.left, closeTo(homeHeroRect!.left, 0.5), reason: '${c.label} -> $tabLabel hero.left');
          expect(heroRect.top, closeTo(homeHeroRect.top, 0.5), reason: '${c.label} -> $tabLabel hero.top');
          expect(heroRect.right, closeTo(homeHeroRect.right, 0.5), reason: '${c.label} -> $tabLabel hero.right');
          expect(heroRect.width, closeTo(homeHeroRect.width, 0.5), reason: '${c.label} -> $tabLabel hero.width');

          expect(leadingRect.left, closeTo(homeLeadingRect!.left, 0.5), reason: '${c.label} -> $tabLabel leading.left');
          expect(leadingRect.top, closeTo(homeLeadingRect.top, 0.5), reason: '${c.label} -> $tabLabel leading.top');
          expect(leadingRect.right, closeTo(homeLeadingRect.right, 0.5), reason: '${c.label} -> $tabLabel leading.right');
          expect(leadingRect.bottom, closeTo(homeLeadingRect.bottom, 0.5), reason: '${c.label} -> $tabLabel leading.bottom');

          final expectedIcon = switch (tabLabel) {
            '板块特训' => Icons.layers_rounded,
            '历史成绩' => Icons.bar_chart_rounded,
            '账号' => Icons.person_rounded,
            _ => throw StateError('Unexpected tabLabel: $tabLabel'),
          };
          expect(
            find.descendant(
              of: leadingFinder,
              matching: find.byIcon(expectedIcon),
            ),
            findsOneWidget,
            reason: '${c.label} -> $tabLabel leading icon',
          );

          if (isDesktop && isWideDesktop) {
            expect(
              heroRect.height,
              closeTo(homeHeroRect.height, 1.0),
              reason: '${c.label} -> $tabLabel desktop hero.height',
            );
          }
        }
      }
    }
  });

  testWidgets(
      'AI generate dialog keeps identical width, height, line count (2 lines) and four-segment thumb progression across all 4 difficulty tiers',
      (tester) async {
    for (final sz in const [Size(360, 640), Size(390, 844), Size(1280, 720)]) {
      await setViewport(tester, sz);
      await tester.pumpWidget(
        MaterialApp(
          theme: CelstColors.theme(),
          home: HomeScreen(
            key: ValueKey('ai-dlg-invariance-${sz.width.toInt()}x${sz.height.toInt()}'),
            keyPool: XfKeyPool(),
            paperRepository: PaperRepository(),
            onEnterSoundCheck: (_) {},
          ),
        ),
      );
      await tester.pump();
      await tester.ensureVisible(find.text('AI 生成新卷'));
      await tester.tap(find.text('AI 生成新卷'));
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 300));

      Size? baselineDialogSize;
      int? baselineLineCount;
      double? prevThumbCenterX;

      for (var i = 0; i < ExamDifficulty.values.length; i++) {
        final d = ExamDifficulty.values[i];
        await tester.tap(find.text(d.label));
        await tester.pump();
        await tester.pump(const Duration(milliseconds: 300));
        expect(tester.takeException(), isNull, reason: '$sz ${d.code}');

        final dialogRect = tester.getRect(find.byType(AlertDialog));
        if (baselineDialogSize == null) {
          baselineDialogSize = dialogRect.size;
        } else {
          expect(
            dialogRect.width,
            closeTo(baselineDialogSize.width, 0.5),
            reason: '$sz ${d.code} dialog width must stay identical',
          );
          expect(
            dialogRect.height,
            closeTo(baselineDialogSize.height, 0.5),
            reason: '$sz ${d.code} dialog height must stay identical',
          );
        }

        // Verify description rendered line count is identical (exact 2 lines) across all 4 tiers
        final descFinder = find.byKey(HomeScreen.difficultyDescriptionKey);
        expect(descFinder, findsOneWidget);
        final renderPara = tester.renderObject<RenderParagraph>(descFinder);
        final tp = TextPainter(
          text: renderPara.text,
          textDirection: TextDirection.ltr,
          textScaler: renderPara.textScaler,
          maxLines: renderPara.maxLines,
        )..layout(maxWidth: renderPara.size.width + 0.5);
        final lineCount = tp.computeLineMetrics().length;
        expect(lineCount, 2, reason: '$sz ${d.code} description must render cleanly as 2 lines');
        if (baselineLineCount == null) {
          baselineLineCount = lineCount;
        } else {
          expect(lineCount, baselineLineCount, reason: '$sz ${d.code} line count must match');
        }

        // Verify 4-segment bar thumb advances monotonically and stays within bar bounds
        final barRect = tester.getRect(find.byType(DifficultySpectrumBar));
        final thumbRect = tester.getRect(find.byKey(DifficultySpectrumBar.thumbKey));
        final fillRatio = (i + 1) / ExamDifficulty.values.length;
        final expectedCenterX =
            barRect.left + thumbRect.width / 2 + (barRect.width - thumbRect.width) * fillRatio;
        expect(
          (thumbRect.center.dx - expectedCenterX).abs(),
          lessThan(1.0),
          reason:
              '$sz ${d.code} thumb center (${thumbRect.center.dx}) vs expected ($expectedCenterX)',
        );
        expect(thumbRect.left, greaterThanOrEqualTo(barRect.left - 0.5));
        expect(thumbRect.right, lessThanOrEqualTo(barRect.right + 0.5));
        if (prevThumbCenterX != null) {
          expect(thumbRect.center.dx, greaterThan(prevThumbCenterX));
        }
        prevThumbCenterX = thumbRect.center.dx;
      }

      await tester.tap(find.text('取消'));
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 250));
    }
  });

  testWidgets(
      'Mobile paper picker opens iOS sheet, strictly filters by selected year, chip strip stays within card bounds, Account hides reduceTransparency, and no legacy top bar renders even after scroll',
      (tester) async {
    final realRepo = PaperRepository();
    final realCatalog = await tester.runAsync(() => realRepo.fetchOnlineCatalog());
    expect(realCatalog, isNotNull);
    final preloaded = <String, CelstPaper>{};
    for (final entry in realCatalog!.take(3)) {
      final p = await tester.runAsync(() => realRepo.downloadOnlinePaper(entry));
      if (p != null) preloaded[entry.id] = p;
    }

    await setViewport(tester, const Size(390, 844));
    await tester.pumpWidget(
      MaterialApp(
        theme: CelstColors.theme(),
        home: HomeScreen(
          keyPool: XfKeyPool(),
          paperRepository: _PreloadedPaperRepository(realCatalog, preloaded),
          onEnterSoundCheck: (_) {},
        ),
      ),
    );
    await tester.pumpAndSettle();
    expect(tester.takeException(), isNull);

    // 1. No legacy CelstTopBar at rest or after scrolling
    expect(find.byType(CelstTopBar), findsNothing);
    expect(find.byKey(CelstTopBar.inlineTitleKey), findsNothing);
    await tester.drag(find.byType(SingleChildScrollView).first, const Offset(0, -160));
    await tester.pumpAndSettle();
    expect(find.byType(CelstTopBar), findsNothing);
    await tester.drag(find.byType(SingleChildScrollView).first, const Offset(0, 160));
    await tester.pumpAndSettle();

    // 2. First chip is cleanly inside the mobile paper card bounds
    final cardRect = tester.getRect(find.byKey(HomeScreen.mobilePaperCardKey));
    final firstChipRect = tester.getRect(find.widgetWithText(ChoiceChip, '全部 (48)'));
    expect(firstChipRect.left, greaterThanOrEqualTo(cardRect.left));
    expect(firstChipRect.top, greaterThanOrEqualTo(cardRect.top));
    expect(firstChipRect.bottom, lessThanOrEqualTo(cardRect.bottom));

    // 3. Tapping "选择试题" opens the iOS bottom sheet and allows selecting a paper
    expect(find.text('选择试题'), findsOneWidget);
    await tester.tap(find.text('选择试题'));
    await tester.pumpAndSettle();
    expect(tester.takeException(), isNull);
    expect(find.text('搜索年份、卷别或话题'), findsOneWidget);
    final secondPaper = realCatalog[1];
    await tester.tap(find.text(secondPaper.title).last);
    await tester.pumpAndSettle();
    expect(tester.takeException(), isNull);
    expect(find.textContaining(secondPaper.title), findsWidgets);

    // 3b. Selecting year '2024' restricts the online paper picker sheet strictly to 2024 papers
    await tester.ensureVisible(find.widgetWithText(ChoiceChip, '2024'));
    await tester.tap(find.widgetWithText(ChoiceChip, '2024'));
    await tester.pumpAndSettle();
    await tester.tap(find.text('选择试题'));
    await tester.pumpAndSettle();
    expect(find.text('2024 年真题'), findsOneWidget);
    expect(find.text('2026 年真题'), findsNothing);
    expect(find.text('2025 年真题'), findsNothing);
    await tester.tap(find.byTooltip('关闭'));
    await tester.pumpAndSettle();

    // 4. Switching to 历史成绩, AI助手 & 账号: no legacy top bar and 减少透明度 is completely gone
    final nav = find.byType(FloatingGlassNavBar);
    await tester.tap(find.descendant(of: nav, matching: find.text('历史成绩')));
    await tester.pumpAndSettle();
    expect(find.byType(CelstTopBar), findsNothing);

    await tester.tap(find.descendant(of: nav, matching: find.text('Aure')));
    await tester.pumpAndSettle();
    expect(find.byType(CelstTopBar), findsNothing);

    await tester.tap(find.descendant(of: nav, matching: find.text('账号')));
    await tester.pumpAndSettle();
    expect(find.byType(CelstTopBar), findsNothing);
    expect(find.text('减少透明度'), findsNothing);
    expect(find.byType(Switch), findsNothing);

    // 5. Font chain audit: every non-icon RenderParagraph uses NotoSansSC
    await tester.tap(find.descendant(of: nav, matching: find.text('首页')));
    await tester.pumpAndSettle();
    for (final richText in tester.widgetList<RichText>(find.byType(RichText))) {
      void checkSpan(InlineSpan span) {
        if (span is TextSpan) {
          final style = span.style;
          final family = style?.fontFamily;
          if (family == 'MaterialIcons' || family == 'CupertinoIcons') return;
          final hasText = (span.text ?? '').trim().isNotEmpty;
          if (hasText && style != null) {
            final fallbacks = style.fontFamilyFallback ?? const <String>[];
            final ok = family == 'NotoSansSC' ||
                (fallbacks.isNotEmpty && fallbacks.first == 'NotoSansSC');
            expect(
              ok,
              isTrue,
              reason: 'Text "${span.text}" had fontFamily=$family fallback=$fallbacks',
            );
          }
          span.children?.forEach(checkSpan);
        }
      }

      checkSpan(richText.text);
    }
  });

  testWidgets(
      'DifficultySpectrumBar uses distinct colors for all 4 tiers and zero color overlap between 进阶突破 and 极限挑战 in light & dark themes',
      (tester) async {
    for (final entry in <(String, ThemeData)>[
      ('light', CelstColors.theme()),
      ('dark', CelstColors.darkTheme()),
    ]) {
      final modeName = entry.$1;
      final themeData = entry.$2;
      final gradientByTier = <ExamDifficulty, Set<Color>>{};
      final labelColorByTier = <ExamDifficulty, Color?>{};

      for (final tier in ExamDifficulty.values) {
        await tester.pumpWidget(
          MaterialApp(
            theme: themeData,
            home: Scaffold(
              body: Center(
                child: SizedBox(
                  width: 320,
                  child: DifficultySpectrumBar(
                    value: tier,
                    onChanged: (_) {},
                  ),
                ),
              ),
            ),
          ),
        );
        await tester.pump();

        final fillContainer =
            tester.widget<Container>(find.byKey(DifficultySpectrumBar.fillKey));
        final dec = fillContainer.decoration as BoxDecoration;
        final grad = dec.gradient as LinearGradient;
        gradientByTier[tier] = grad.colors.toSet();

        final labelWidget = tester.widget<Text>(find.text(tier.label));
        labelColorByTier[tier] = labelWidget.style?.color;
      }

      // All 4 active label accents must be distinct.
      expect(
        labelColorByTier.values.toSet().length,
        ExamDifficulty.values.length,
        reason: '$modeName active label accents must all differ',
      );

      // All 4 gradient color sets must be pairwise distinct.
      const tiers = ExamDifficulty.values;
      for (var i = 0; i < tiers.length; i++) {
        for (var j = i + 1; j < tiers.length; j++) {
          expect(
            gradientByTier[tiers[i]],
            isNot(equals(gradientByTier[tiers[j]])),
            reason:
                '$modeName ${tiers[i].label} and ${tiers[j].label} gradient palettes must differ',
          );
        }
      }

      // Specifically guarantee 进阶突破 and 极限挑战 share zero gradient stops.
      final advancedColors = gradientByTier[ExamDifficulty.advanced]!;
      final challengeColors = gradientByTier[ExamDifficulty.challenge]!;
      expect(
        advancedColors.intersection(challengeColors),
        isEmpty,
        reason:
            '$modeName 进阶突破 ($advancedColors) and 极限挑战 ($challengeColors) must not share colors',
      );
      expect(
        labelColorByTier[ExamDifficulty.advanced],
        isNot(equals(labelColorByTier[ExamDifficulty.challenge])),
      );
    }
  });

  testWidgets('AI paper generation dialog cannot scroll vertically',
      (tester) async {
    SharedPreferences.setMockInitialValues({});
    await setViewport(tester, const Size(390, 844));
    final client = MockClient((req) async {
      if (req.method == 'POST' && req.url.path == '/api/generate-paper/jobs') {
        return http.Response(
          jsonEncode({
            'job_id': 'job-noscroll',
            'status': 'failed',
            'progress': 25,
            'current_step': 'llm_script',
            'error': '所有出卷引擎均失败：模拟测试错误提示用于验证弹窗在失败状态下依然禁止上下滑动',
            'elapsed_sec': 12,
            'steps': [
              {'key': 'video_clips', 'label': '抓取 Part A 视频素材', 'status': 'done', 'detail': ''},
              {'key': 'llm_script', 'label': 'AI 命制全卷剧本', 'status': 'failed', 'detail': '模拟错误'},
              {'key': 'contract_check', 'label': '校验真题结构与词数', 'status': 'pending', 'detail': ''},
              {'key': 'tts_packaging', 'label': '合成 Part B/C 考试配音', 'status': 'pending', 'detail': ''},
              {'key': 'part_a_audio', 'label': '合成 Part A 朗读与字幕时间轴', 'status': 'pending', 'detail': ''},
              {'key': 'zip_verify', 'label': '封装校验标准 .zip 题包', 'status': 'pending', 'detail': ''},
            ],
          }),
          202,
          headers: const {'content-type': 'application/json; charset=utf-8'},
        );
      }
      if (req.method == 'GET' && req.url.path == '/api/generate-paper/jobs/job-noscroll') {
        return http.Response(
          jsonEncode({
            'job_id': 'job-noscroll',
            'status': 'failed',
            'progress': 25,
            'current_step': 'llm_script',
            'error': '所有出卷引擎均失败：模拟测试错误提示用于验证弹窗在失败状态下依然禁止上下滑动',
            'elapsed_sec': 12,
            'steps': [
              {'key': 'video_clips', 'label': '抓取 Part A 视频素材', 'status': 'done', 'detail': ''},
              {'key': 'llm_script', 'label': 'AI 命制全卷剧本', 'status': 'failed', 'detail': '模拟错误'},
              {'key': 'contract_check', 'label': '校验真题结构与词数', 'status': 'pending', 'detail': ''},
              {'key': 'tts_packaging', 'label': '合成 Part B/C 考试配音', 'status': 'pending', 'detail': ''},
              {'key': 'part_a_audio', 'label': '合成 Part A 朗读与字幕时间轴', 'status': 'pending', 'detail': ''},
              {'key': 'zip_verify', 'label': '封装校验标准 .zip 题包', 'status': 'pending', 'detail': ''},
            ],
          }),
          200,
          headers: const {'content-type': 'application/json; charset=utf-8'},
        );
      }
      return http.Response('not found', 404);
    });

    final svc = AiPaperService(
      XfKeyPool(),
      httpClient: client,
      pollInterval: Duration.zero,
    );
    await svc.saveConfig(
      const AiPaperConfig(apiBaseUrl: 'https://api.opencelst.cv'),
    );

    await tester.pumpWidget(
      MaterialApp(
        scrollBehavior: const CelstScrollBehavior(),
        theme: CelstColors.theme(),
        home: HomeScreen(
          keyPool: XfKeyPool(),
          paperRepository: PaperRepository(),
          aiPaperService: svc,
          onEnterSoundCheck: (_) {},
        ),
      ),
    );
    await tester.pump();
    await tester.ensureVisible(find.text('AI 生成新卷'));
    await tester.tap(find.text('AI 生成新卷'));
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 300));

    Future<void> expectDialogLocked() async {
      final dlg = find.byType(AlertDialog);
      expect(dlg, findsOneWidget);
      final scrollerFinder = find.descendant(
        of: dlg,
        matching: find.byType(SingleChildScrollView),
      );
      expect(scrollerFinder, findsOneWidget);
      final scroller = tester.widget<SingleChildScrollView>(scrollerFinder);
      expect(scroller.physics, isA<NeverScrollableScrollPhysics>());
      expect(
        find.descendant(of: dlg, matching: find.byType(RawScrollbar)),
        findsNothing,
      );
      final scrollableState = tester.state<ScrollableState>(
        find.descendant(of: scrollerFinder, matching: find.byType(Scrollable)),
      );
      expect(scrollableState.position.pixels, 0.0);
      await tester.drag(dlg, const Offset(0, -180));
      await tester.pump();
      expect(scrollableState.position.pixels, 0.0);
      expect(tester.takeException(), isNull);
    }

    await expectDialogLocked();

    await tester.tap(find.text('立即生成'));
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 300));
    expect(find.byType(AiGenerationProgressView), findsOneWidget);
    await expectDialogLocked();
  });

  testWidgets('HomeScreen tabs and SoundCheckScreen do not scroll vertically',
      (tester) async {
    for (final size in const [Size(390, 844), Size(1280, 720)]) {
      await setViewport(tester, size);
      await tester.pumpWidget(
        MaterialApp(
          scrollBehavior: const CelstScrollBehavior(),
          theme: CelstColors.theme(),
          home: HomeScreen(
            key: ValueKey('noscroll-home-${size.width}x${size.height}'),
            keyPool: XfKeyPool(),
            paperRepository: PaperRepository(),
            onEnterSoundCheck: (_) {},
          ),
        ),
      );
      await tester.pump();

      final isDesktop = size.width >= 720 && size.width > size.height;
      final nav = isDesktop
          ? find.byType(DesktopSidebarNav)
          : find.byType(FloatingGlassNavBar);
      final verticalScrollers = find.byWidgetPredicate(
        (w) => w is SingleChildScrollView && w.scrollDirection == Axis.vertical,
      );
      for (final tabLabel in const ['首页', '账号']) {
        if (tabLabel != '首页') {
          await tester.tap(
            isDesktop
                ? find.byKey(Key('desktop-sidebar-item-$tabLabel'))
                : find.descendant(of: nav, matching: find.text(tabLabel)),
          );
          await tester.pump(const Duration(milliseconds: 250));
        }

        expect(
          verticalScrollers,
          findsOneWidget,
          reason: '$size -> $tabLabel should have a single outer vertical scroller',
        );
        final scroller = tester.widget<SingleChildScrollView>(verticalScrollers);
        if (tabLabel == '首页') {
          expect(
            scroller.physics,
            isA<BouncingScrollPhysics>(),
            reason: '$size -> $tabLabel uses bouncing scroll for online feed',
          );
        } else {
          expect(
            scroller.physics,
            isA<NeverScrollableScrollPhysics>(),
            reason: '$size -> $tabLabel must lock outer vertical scroll',
          );
          final scrollableState = tester.state<ScrollableState>(
            find.descendant(of: verticalScrollers, matching: find.byType(Scrollable)).first,
          );
          expect(scrollableState.position.pixels, 0.0);
          await tester.dragFrom(
            Offset(size.width * 0.5, size.height * 0.4),
            const Offset(0, -200),
          );
          await tester.pump();
          expect(scrollableState.position.pixels, 0.0);
          await tester.dragFrom(
            Offset(size.width * 0.5, size.height * 0.4),
            const Offset(0, 200),
          );
          await tester.pump();
          expect(scrollableState.position.pixels, 0.0);
        }
        expect(tester.takeException(), isNull);
      }
    }

    await setViewport(tester, const Size(390, 844));
    await tester.pumpWidget(
      MaterialApp(
        scrollBehavior: const CelstScrollBehavior(),
        theme: CelstColors.theme(),
        home: SoundCheckScreen(
          onConfirmed: (_, __) {},
          onBack: () {},
        ),
      ),
    );
    await tester.pump();
    final scScroller = find.byType(SingleChildScrollView).first;
    final scState = tester.state<ScrollableState>(
      find.descendant(of: scScroller, matching: find.byType(Scrollable)),
    );
    expect(scState.position.pixels, 0.0);
    await tester.dragFrom(const Offset(195, 420), const Offset(0, -200));
    await tester.pump();
    expect(scState.position.pixels, 0.0);
    await tester.dragFrom(const Offset(195, 420), const Offset(0, 200));
    await tester.pump();
    expect(scState.position.pixels, 0.0);
    expect(tester.takeException(), isNull);
  });

  testWidgets(
      'SoundCheckScreen disables 开始录音 until first sample playback completes, then keeps it enabled',
      (tester) async {
    final fakePlayer = _FakeSoundCheckPlayer();
    addTearDown(fakePlayer.dispose);

    await setViewport(tester, const Size(390, 844));
    await tester.pumpWidget(
      MaterialApp(
        theme: CelstColors.theme(),
        home: SoundCheckScreen(
          audioPlayer: fakePlayer,
          initialSampleBytes: Uint8List.fromList([1, 2, 3, 4]),
          onConfirmed: (_, __) {},
          onBack: () {},
        ),
      ),
    );
    await tester.pump();

    Finder startButtonFinder() => find.ancestor(
          of: find.text('开始录音'),
          matching: find.bySubtype<ElevatedButton>(),
        );
    Finder startPressableFinder() => find.ancestor(
          of: startButtonFinder(),
          matching: find.byType(PressableScale),
        );

    // 1. Initial preparing state: disabled
    expect(tester.widget<ElevatedButton>(startButtonFinder()).onPressed, isNull);
    expect(tester.widget<PressableScale>(startPressableFinder()).enabled, isFalse);
    await tester.tap(startButtonFinder(), warnIfMissed: false);
    await tester.pump();
    expect(find.text('正在录音'), findsNothing);

    // 2. First playback started after 1.5s: still disabled
    await tester.pump(const Duration(milliseconds: 1500));
    await tester.pump();
    expect(fakePlayer.playBytesCalls, 1);
    expect(fakePlayer.playbackRates, [0.93]);
    expect(find.text('正在播放试音音频'), findsOneWidget);
    expect(tester.widget<ElevatedButton>(startButtonFinder()).onPressed, isNull);
    expect(tester.widget<PressableScale>(startPressableFinder()).enabled, isFalse);

    // 3. Replaying BEFORE first playback finishes keeps 开始录音 disabled
    await tester.tap(find.widgetWithText(OutlinedButton, '再听一次'));
    await tester.pump();
    await tester.pump();
    expect(fakePlayer.playBytesCalls, 2);
    expect(fakePlayer.playbackRates, [0.93, 0.93]);
    expect(find.text('正在播放试音音频'), findsOneWidget);
    expect(tester.widget<ElevatedButton>(startButtonFinder()).onPressed, isNull);
    expect(tester.widget<PressableScale>(startPressableFinder()).enabled, isFalse);

    // 4. First playback completes: 开始录音 is enabled
    fakePlayer.emitComplete();
    await tester.pump();
    expect(find.text('播放完毕'), findsOneWidget);
    expect(tester.widget<ElevatedButton>(startButtonFinder()).onPressed, isNotNull);
    expect(tester.widget<PressableScale>(startPressableFinder()).enabled, isTrue);

    // 5. Replaying AFTER first playback completed keeps 开始录音 enabled
    await tester.tap(find.widgetWithText(OutlinedButton, '再听一次'));
    await tester.pump();
    await tester.pump();
    expect(fakePlayer.playBytesCalls, 3);
    expect(find.text('正在播放试音音频'), findsOneWidget);
    expect(tester.widget<ElevatedButton>(startButtonFinder()).onPressed, isNotNull);
    expect(tester.widget<PressableScale>(startPressableFinder()).enabled, isTrue);
  });

  testWidgets(
      'SoundCheckScreen enables 开始录音 via fallback timer if completion event never fires',
      (tester) async {
    final fakePlayer = _FakeSoundCheckPlayer();
    addTearDown(fakePlayer.dispose);

    await setViewport(tester, const Size(390, 844));
    await tester.pumpWidget(
      MaterialApp(
        theme: CelstColors.theme(),
        home: SoundCheckScreen(
          audioPlayer: fakePlayer,
          initialSampleBytes: Uint8List.fromList([1, 2, 3, 4]),
          onConfirmed: (_, __) {},
          onBack: () {},
        ),
      ),
    );
    await tester.pump();

    Finder startButtonFinder() => find.ancestor(
          of: find.text('开始录音'),
          matching: find.bySubtype<ElevatedButton>(),
        );

    await tester.pump(const Duration(milliseconds: 1500));
    await tester.pump();
    expect(fakePlayer.playBytesCalls, 1);
    expect(tester.widget<ElevatedButton>(startButtonFinder()).onPressed, isNull);

    await tester.pump(const Duration(seconds: 14));
    expect(tester.widget<ElevatedButton>(startButtonFinder()).onPressed, isNull);

    await tester.pump(const Duration(seconds: 2));
    expect(find.text('播放完毕'), findsOneWidget);
    expect(tester.widget<ElevatedButton>(startButtonFinder()).onPressed, isNotNull);
  });

  testWidgets(
      'AccountTabView puts Pro first, hides 永久 Pro, navigates to subpages, swaps avatar buttons, and shows thank-you dialog on redeem',
      (tester) async {
    final mockClient = MockClient((req) async {
      if (req.url.path == '/api/auth/me') {
        return http.Response(
          jsonEncode({
            'ok': true,
            'user': {
              'user_id': '12345678',
              'username': 'Alice',
              'email': 'alice@example.com',
              'avatar_initial': 'A',
              'is_pro': false,
              'pro_permanent': false,
              'created_at': 1760000000,
            },
          }),
          200,
          headers: const {'content-type': 'application/json; charset=utf-8'},
        );
      }
      if (req.method == 'POST' && req.url.path == '/api/account/pro/redeem') {
        return http.Response(
          jsonEncode({
            'ok': true,
            'duration_days': 90,
            'pro_expires_at': 1893456000,
            'user': {
              'user_id': '12345678',
              'username': 'Alice',
              'email': 'alice@example.com',
              'avatar_initial': 'A',
              'is_pro': true,
              'pro_permanent': false,
              'pro_expires_at': 1893456000,
              'created_at': 1760000000,
            },
          }),
          200,
          headers: const {'content-type': 'application/json; charset=utf-8'},
        );
      }
      return http.Response(jsonEncode({'ok': true}), 200);
    });
    final auth = AuthController(
      apiBaseUrlProvider: () => 'https://api.opencelst.cv',
      client: mockClient,
    );
    addTearDown(auth.dispose);
    await auth.refreshMe();

    await setViewport(tester, const Size(390, 844));
    await tester.pumpWidget(
      MaterialApp(
        theme: CelstColors.theme(),
        home: Scaffold(body: AccountTabView(authController: auth)),
      ),
    );
    await tester.pumpAndSettle();
    expect(tester.takeException(), isNull);

    // Top-right theme toggle exists and old 外观主题 section is gone
    expect(find.byKey(AccountTabView.themeToggleKey), findsOneWidget);
    expect(find.text('外观主题'), findsNothing);
    expect(find.textContaining('永久 Premium'), findsNothing);
    expect(find.textContaining('永久 Pro'), findsNothing);

    // Premium sits above 账号与安全, and 注销账号 moved out of AccountTabView to Settings -> 其它 -> 危险操作
    final proTop = tester.getRect(find.text('OpenCELST Premium')).top;
    final securityTop = tester.getRect(find.text('账号与安全')).top;
    expect(proTop, lessThan(securityTop));
    expect(find.text('退出登录'), findsOneWidget);
    expect(find.text('注销账号'), findsNothing);

    // Avatar editing moved into 账号与安全 -> 修改头像 with 取消 on left and 上传头像 on right
    await tester.tap(find.text('账号与安全'));
    await tester.pumpAndSettle();
    await tester.tap(find.text('修改头像'));
    await tester.pumpAndSettle();
    expect(find.text('修改头像'), findsWidgets);
    final cancelLeft = tester.getRect(find.text('取消')).left;
    final uploadLeft = tester.getRect(find.text('上传头像')).left;
    expect(cancelLeft, lessThan(uploadLeft));
    await tester.tap(find.text('取消'));
    await tester.pumpAndSettle();
    await tester.tap(find.byTooltip('返回'));
    await tester.pumpAndSettle();

    // Tapping OpenCELST Premium opens ProMembershipPage with pricing & contacts
    await tester.tap(find.text('OpenCELST Premium'));
    await tester.pumpAndSettle();
    expect(find.text('12'), findsOneWidget);
    expect(find.textContaining('2027'), findsWidgets);
    expect(find.text('support@opencelst.cv'), findsOneWidget);
    expect(find.textContaining('13417147621'), findsOneWidget);
    expect(find.textContaining('13417093336'), findsOneWidget);

    // Redeeming a code opens the Liquid Glass thank-you dialog with founder signature
    await tester.scrollUntilVisible(
      find.text('输入兑换码开通 Premium'),
      200,
      scrollable: find.byType(Scrollable).last,
    );
    await tester.ensureVisible(find.text('输入兑换码开通 Premium'));
    await tester.pumpAndSettle();
    await tester.tap(find.text('输入兑换码开通 Premium'));
    await tester.pumpAndSettle();
    await tester.enterText(find.byType(TextField).first, 'Premium-TEST-CODE-1234');
    await tester.tap(find.text('立即兑换'));
    await tester.pumpAndSettle();
    expect(find.text('感谢你的支持'), findsOneWidget);
    expect(find.text('Evander Y. Zhao & Kevin Lin'), findsOneWidget);
    await tester.tap(find.text('开始练习'));
    await tester.pumpAndSettle();
    expect(find.textContaining('剩余'), findsOneWidget);
    expect(tester.takeException(), isNull);
  });

  testWidgets(
      'AccountTabView delete account flow shows Pro warning, sends OTP on tap, and verifies password + code',
      (tester) async {
    Map<String, dynamic>? deletePayload;
    bool sentDeleteOtp = false;
    final mockClient = MockClient((req) async {
      if (req.url.path == '/api/auth/me') {
        return http.Response(
          jsonEncode({
            'ok': true,
            'user': {
              'user_id': '10002026',
              'username': 'ProEmailUser',
              'email': 'pro@example.com',
              'avatar_initial': 'P',
              'is_pro': true,
              'pro_permanent': false,
              'pro_expires_at': 1893456000,
              'created_at': 1760000000,
            },
          }),
          200,
          headers: const {'content-type': 'application/json; charset=utf-8'},
        );
      }
      if (req.method == 'POST' && req.url.path == '/api/auth/email/send-code') {
        final body = jsonDecode(req.body) as Map<String, dynamic>;
        if (body['purpose'] == 'delete_account') sentDeleteOtp = true;
        return http.Response(
          jsonEncode({'ok': true, 'resend_cooldown': 60}),
          200,
          headers: const {'content-type': 'application/json; charset=utf-8'},
        );
      }
      if (req.method == 'POST' && req.url.path == '/api/account/delete') {
        deletePayload = jsonDecode(req.body) as Map<String, dynamic>;
        return http.Response(
          jsonEncode({'ok': true, 'deleted': true}),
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
      client: mockClient,
    );
    addTearDown(auth.dispose);
    await auth.refreshMe();

    await setViewport(tester, const Size(390, 844));
    await tester.pumpWidget(
      MaterialApp(
        theme: CelstColors.theme(),
        home: Scaffold(body: AccountTabView(authController: auth)),
      ),
    );
    await tester.pumpAndSettle();

    await tester.tap(find.text('设置'));
    await tester.pumpAndSettle();
    await tester.scrollUntilVisible(find.text('危险操作'), 200);
    await tester.tap(find.text('危险操作'));
    await tester.pumpAndSettle();
    await tester.tap(find.text('注销账号'));
    await tester.pumpAndSettle();

    expect(find.text('此操作永久生效且不可撤销'), findsOneWidget);
    expect(find.textContaining('Premium'), findsWidgets);

    // 继续验证 disabled until acknowledged
    await tester.tap(find.text('继续验证'));
    await tester.pumpAndSettle();
    expect(find.text('验证身份以注销账号'), findsNothing);

    await tester.tap(find.text('我已阅读并知晓上述风险，确认永久注销此账号'));
    await tester.pumpAndSettle();
    await tester.tap(find.text('继续验证'));
    await tester.pumpAndSettle();

    expect(find.text('验证身份以注销账号'), findsOneWidget);
    expect(sentDeleteOtp, isFalse);
    expect(find.textContaining('pro@example.com'), findsWidgets);
    expect(find.byType(TextField), findsNWidgets(2));

    await tester.tap(find.text('发送验证码'));
    await tester.pumpAndSettle();
    expect(sentDeleteOtp, isTrue);

    await tester.enterText(find.byType(TextField).at(0), 'pass1234');
    await tester.enterText(find.byType(TextField).at(1), '654321');
    await tester.pumpAndSettle();
    await tester.tap(find.text('确认永久注销'));
    await tester.pumpAndSettle();

    expect(deletePayload, isNotNull);
    expect(deletePayload!['password'], 'pass1234');
    expect(deletePayload!['email_code'], '654321');
    expect(auth.isAuthenticated, isFalse);
    expect(tester.takeException(), isNull);
  });

  testWidgets(
      'AccountTabView delete account hides email verification controls when no email is bound',
      (tester) async {
    Map<String, dynamic>? deletePayload;
    final mockClient = MockClient((req) async {
      if (req.url.path == '/api/auth/me') {
        return http.Response(
          jsonEncode({
            'ok': true,
            'user': {
              'user_id': '10002027',
              'username': 'NoEmailUser',
              'avatar_initial': 'N',
              'is_pro': false,
              'pro_permanent': false,
              'created_at': 1760000000,
            },
          }),
          200,
          headers: const {'content-type': 'application/json; charset=utf-8'},
        );
      }
      if (req.method == 'POST' && req.url.path == '/api/account/delete') {
        deletePayload = jsonDecode(req.body) as Map<String, dynamic>;
        return http.Response(
          jsonEncode({'ok': true, 'deleted': true}),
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
      client: mockClient,
    );
    addTearDown(auth.dispose);
    await auth.refreshMe();

    await setViewport(tester, const Size(390, 844));
    await tester.pumpWidget(
      MaterialApp(
        theme: CelstColors.theme(),
        home: Scaffold(body: AccountTabView(authController: auth)),
      ),
    );
    await tester.pumpAndSettle();

    await tester.tap(find.text('设置'));
    await tester.pumpAndSettle();
    await tester.scrollUntilVisible(find.text('危险操作'), 200);
    await tester.tap(find.text('危险操作'));
    await tester.pumpAndSettle();
    await tester.tap(find.text('注销账号'));
    await tester.pumpAndSettle();
    await tester.tap(find.text('我已阅读并知晓上述风险，确认永久注销此账号'));
    await tester.pumpAndSettle();
    await tester.tap(find.text('继续验证'));
    await tester.pumpAndSettle();

    expect(find.text('验证身份以注销账号'), findsOneWidget);
    expect(find.text('发送验证码'), findsNothing);
    expect(find.text('6 位邮箱验证码'), findsNothing);

    await tester.enterText(find.byType(TextField).first, 'pass1234');
    await tester.pumpAndSettle();
    await tester.tap(find.text('确认永久注销'));
    await tester.pumpAndSettle();

    expect(deletePayload, isNotNull);
    expect(deletePayload!['password'], 'pass1234');
    expect(deletePayload!.containsKey('email_code'), isFalse);
    expect(auth.isAuthenticated, isFalse);
    expect(tester.takeException(), isNull);
  });

  testWidgets(
      'AccountSecurityPage unbind email requires unbind_email OTP and updates UI on success',
      (tester) async {
    String? sentPurpose;
    Map<String, dynamic>? unbindPayload;
    final mockClient = MockClient((req) async {
      if (req.url.path == '/api/auth/me') {
        return http.Response(
          jsonEncode({
            'ok': true,
            'user': {
              'user_id': '10002028',
              'username': 'BoundEmailUser',
              'email': 'bound@example.com',
              'email_bound_at': 1760000000,
              'email_rebind_available_at': 1761296000,
              'avatar_initial': 'B',
              'is_pro': false,
              'pro_permanent': false,
              'created_at': 1760000000,
            },
          }),
          200,
          headers: const {'content-type': 'application/json; charset=utf-8'},
        );
      }
      if (req.method == 'POST' && req.url.path == '/api/auth/email/send-code') {
        final body = jsonDecode(req.body) as Map<String, dynamic>;
        sentPurpose = body['purpose']?.toString();
        return http.Response(
          jsonEncode({'ok': true, 'resend_cooldown': 60}),
          200,
          headers: const {'content-type': 'application/json; charset=utf-8'},
        );
      }
      if (req.method == 'POST' && req.url.path == '/api/account/email/unbind') {
        unbindPayload = jsonDecode(req.body) as Map<String, dynamic>;
        return http.Response(
          jsonEncode({
            'ok': true,
            'user': {
              'user_id': '10002028',
              'username': 'BoundEmailUser',
              'email': null,
              'email_bound_at': 1760000000,
              'email_rebind_available_at': 1761296000,
              'avatar_initial': 'B',
              'is_pro': false,
              'pro_permanent': false,
              'created_at': 1760000000,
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
      client: mockClient,
    );
    addTearDown(auth.dispose);
    await auth.refreshMe();

    await setViewport(tester, const Size(390, 844));
    await tester.pumpWidget(
      MaterialApp(
        theme: CelstColors.theme(),
        home: AccountSecurityPage(authController: auth),
      ),
    );
    await tester.pumpAndSettle();

    expect(find.text('解绑邮箱'), findsOneWidget);
    expect(find.text('换绑邮箱'), findsOneWidget);

    await tester.tap(find.text('解绑邮箱'));
    await tester.pumpAndSettle();

    expect(find.text('6 位解绑验证码'), findsOneWidget);
    expect(find.textContaining('bound@example.com'), findsWidgets);

    // Not auto-sent on dialog open
    expect(sentPurpose, isNull);

    // Confirm button disabled before 6 digits
    await tester.tap(find.text('确认解绑'));
    await tester.pumpAndSettle();
    expect(unbindPayload, isNull);

    await tester.tap(find.text('发送验证码'));
    await tester.pumpAndSettle();
    expect(sentPurpose, 'unbind_email');
    expect(find.textContaining('解绑验证码已发送至当前绑定邮箱'), findsOneWidget);

    await tester.enterText(find.byType(TextField).first, '654321');
    await tester.pumpAndSettle();
    await tester.tap(find.text('确认解绑'));
    await tester.pumpAndSettle();

    expect(unbindPayload, isNotNull);
    expect(unbindPayload!['code'], '654321');
    expect(auth.user?.hasEmail, isFalse);
    expect(find.text('解绑邮箱'), findsNothing);
    expect(find.text('绑定邮箱'), findsOneWidget);
    expect(tester.takeException(), isNull);
  });

  testWidgets(
      'AccountSecurityPage shows cooldown warning popup before unbind and blocks rebind during cooldown',
      (tester) async {
    final nowSec = DateTime.now().millisecondsSinceEpoch ~/ 1000;
    final futureAvail = nowSec + 15 * 86400;
    var bound = true;
    final mockClient = MockClient((req) async {
      Map<String, dynamic> buildUser() => {
            'user_id': '10002029',
            'username': 'CooldownUser',
            'email': bound ? 'cooldown@example.com' : null,
            'email_bound_at': nowSec - 60,
            'email_bound_at_signup': false,
            'email_rebind_available_at': futureAvail,
            'email_change_count': 0,
            'email_free_changes_remaining': 0,
            'avatar_initial': 'C',
            'is_pro': false,
            'pro_permanent': false,
            'created_at': nowSec - 86400,
          };
      if (req.url.path == '/api/auth/me') {
        return http.Response(
          jsonEncode({'ok': true, 'user': buildUser()}),
          200,
          headers: const {'content-type': 'application/json; charset=utf-8'},
        );
      }
      if (req.method == 'POST' && req.url.path == '/api/auth/email/send-code') {
        return http.Response(
          jsonEncode({'ok': true, 'resend_cooldown': 60}),
          200,
          headers: const {'content-type': 'application/json; charset=utf-8'},
        );
      }
      if (req.method == 'POST' && req.url.path == '/api/account/email/unbind') {
        bound = false;
        return http.Response(
          jsonEncode({'ok': true, 'user': buildUser()}),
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
      client: mockClient,
    );
    addTearDown(auth.dispose);
    await auth.refreshMe();

    await setViewport(tester, const Size(390, 844));
    await tester.pumpWidget(
      MaterialApp(
        theme: CelstColors.theme(),
        home: AccountSecurityPage(authController: auth),
      ),
    );
    await tester.pumpAndSettle();

    expect(find.text('换绑邮箱'), findsOneWidget);
    expect(find.text('冷却中'), findsOneWidget);
    expect(find.text('解绑邮箱'), findsOneWidget);

    // Tapping change email during cooldown shows blocked notice
    await tester.tap(find.text('换绑邮箱'));
    await tester.pumpAndSettle();
    expect(find.text('暂不可换绑邮箱'), findsOneWidget);
    await tester.tap(find.text('我知道了'));
    await tester.pumpAndSettle();

    // Tapping unbind shows cooldown warning confirmation BEFORE OTP dialog
    await tester.tap(find.text('解绑邮箱'));
    await tester.pumpAndSettle();
    expect(find.text('冷却期内解绑提醒'), findsOneWidget);
    expect(find.text('6 位解绑验证码'), findsNothing);
    await tester.tap(find.text('取消'));
    await tester.pumpAndSettle();

    // Proceeding past the warning opens the OTP dialog with cooldown notice
    await tester.tap(find.text('解绑邮箱'));
    await tester.pumpAndSettle();
    await tester.tap(find.text('仍要解绑'));
    await tester.pumpAndSettle();
    expect(find.text('6 位解绑验证码'), findsOneWidget);
    expect(find.textContaining('无法重新绑定任何邮箱'), findsOneWidget);

    await tester.enterText(find.byType(TextField).first, '123456');
    await tester.pumpAndSettle();
    await tester.tap(find.text('确认解绑'));
    await tester.pumpAndSettle();

    expect(auth.user?.hasEmail, isFalse);
    expect(find.text('绑定邮箱'), findsOneWidget);
    expect(find.text('冷却中'), findsOneWidget);

    // Tapping bind after unbind during cooldown shows blocked notice
    await tester.tap(find.text('绑定邮箱'));
    await tester.pumpAndSettle();
    expect(find.text('暂不可重新绑定邮箱'), findsOneWidget);
    await tester.tap(find.text('我知道了'));
    await tester.pumpAndSettle();
    expect(tester.takeException(), isNull);
  });

  testWidgets(
      'SectionTrainingTabView and HistoryTabView render cleanly with data in light & dark modes',
      (tester) async {
    final store = ExamHistoryStore();
    addTearDown(store.dispose);
    await store.bindUser('u-ui-1', syncRemote: false);
    final now = DateTime.now();
    await store.recordExam(ExamRecord(
      id: 'ui-rec-1',
      section: ExamSection.full,
      paperId: '2026-A',
      paperTitle: '2026年广东高考英语听说考试 A卷',
      candidateNo: 'u-ui-1',
      finishedAt: now.subtract(const Duration(days: 2)),
      elapsedMs: 900000,
      partA: const PartAResult(score20: 17, accuracy: 86, fluency: 84, integrity: 90),
      partBQuestions: const [
        OpenQuestionResult(label: '三问1', prompt: 'q', transcript: 't', score: 12, fullScore: 16),
      ],
      partC: const OpenQuestionResult(label: 'Part C', prompt: 'p', transcript: 't', score: 16, fullScore: 24),
    ));
    await store.recordExam(ExamRecord(
      id: 'ui-rec-2',
      section: ExamSection.partA,
      paperId: '2026-B',
      paperTitle: '2026年广东高考英语听说考试 B卷',
      candidateNo: 'u-ui-1',
      finishedAt: now,
      elapsedMs: 240000,
      partA: const PartAResult(score20: 19, accuracy: 95, fluency: 92, integrity: 96),
      partBQuestions: const [],
      partC: const OpenQuestionResult(label: 'Part C', prompt: '', transcript: '', score: 0, fullScore: 24),
    ));

    for (final spec in [
      (size: const Size(360, 640), theme: CelstColors.theme(), label: '360-light'),
      (size: const Size(1280, 720), theme: CelstColors.darkTheme(), label: '1280-dark'),
    ]) {
      await setViewport(tester, spec.size);
      await tester.pumpWidget(
        MaterialApp(
          key: ValueKey('history-${spec.label}'),
          theme: spec.theme,
          home: Scaffold(body: HistoryTabView(historyStore: store)),
        ),
      );
      await tester.pump();
      expect(tester.takeException(), isNull, reason: 'history-${spec.label}');
      expect(find.text('成绩趋势曲线'), findsOneWidget);
      expect(find.text('分布饼图'), findsOneWidget);
      expect(find.text('板块能力诊断'), findsOneWidget);

      await tester.pumpWidget(
        MaterialApp(
          key: ValueKey('training-${spec.label}'),
          theme: spec.theme,
          home: Scaffold(
            body: SectionTrainingTabView(
              catalogPapers: [
                for (var i = 0; i < 8; i++)
                  OnlinePaperEntry(
                    id: '2026-$i',
                    title: '2026年广东高考英语听说考试 模拟$i卷',
                    url: 'papers/real/2026-A.json',
                    topic: '话题$i',
                    year: 2026,
                    isRealExam: true,
                  ),
              ],
              paperCache: const {},
              sessionGeneratedAiPaperIds: <String>{},
              paperRepository: PaperRepository(),
              keyPool: XfKeyPool(),
              onStartTraining: (_, __) {},
            ),
          ),
        ),
      );
      await tester.pumpAndSettle();
      expect(tester.takeException(), isNull, reason: 'training-${spec.label}');
      expect(find.text('Part A · 模仿朗读特训'), findsOneWidget);
      await tester.tap(find.text('Part A · 模仿朗读特训'));
      await tester.pumpAndSettle();
      expect(tester.takeException(), isNull, reason: 'training-detail-${spec.label}');
      expect(find.text('随机抽题'), findsNothing);
      expect(find.textContaining('查看全部'), findsNothing);
      expect(find.textContaining('内置 48 套真题 Part A 视频朗读片段'), findsNothing);
      expect(find.text('上下滑动选择'), findsNothing);
      final startBtnRect = tester.getRect(
        find.ancestor(
          of: find.text('开始Part A特训'),
          matching: find.bySubtype<ElevatedButton>(),
        ),
      );
      final aiBtnRect = tester.getRect(
        find.widgetWithText(OutlinedButton, 'AI 生成 Part A 专项'),
      );
      final isDesktopTraining =
          spec.size.width >= 720 && spec.size.width > spec.size.height;
      if (isDesktopTraining) {
        expect((startBtnRect.height - aiBtnRect.height).abs(), lessThan(2.0));
      } else {
        expect((startBtnRect.width - aiBtnRect.width).abs(), lessThan(1.0));
      }
      final listRect =
          tester.getRect(find.byKey(SectionTrainingDetailPage.sliceListKey));
      expect(
        listRect.height,
        lessThanOrEqualTo(
          SectionTrainingDetailPage.maxVisibleRows *
                  (SectionTrainingDetailPage.sliceRowHeight +
                      SectionTrainingDetailPage.sliceDividerHeight) +
              1.0,
        ),
      );

      await tester.tap(find.byTooltip('返回'));
      await tester.pumpAndSettle();
      await tester.ensureVisible(find.text('Part B · 角色扮演特训'));
      await tester.pumpAndSettle();
      await tester.tap(find.text('Part B · 角色扮演特训'));
      await tester.pumpAndSettle();
      expect(tester.takeException(), isNull, reason: 'training-detail-b-${spec.label}');
      expect(
        find.ancestor(
          of: find.text('开始Part B特训'),
          matching: find.bySubtype<ElevatedButton>(),
        ),
        findsOneWidget,
      );
      expect(find.textContaining('拆分真题情景对话'), findsNothing);
      expect(find.text('上下滑动选择'), findsNothing);

      await tester.tap(find.byTooltip('返回'));
      await tester.pumpAndSettle();
      await tester.ensureVisible(find.text('Part C · 故事复述特训'));
      await tester.pumpAndSettle();
      await tester.tap(find.text('Part C · 故事复述特训'));
      await tester.pumpAndSettle();
      expect(tester.takeException(), isNull, reason: 'training-detail-c-${spec.label}');
      expect(
        find.ancestor(
          of: find.text('开始Part C特训'),
          matching: find.bySubtype<ElevatedButton>(),
        ),
        findsOneWidget,
      );
      expect(find.textContaining('聚焦 120 秒独白转述'), findsNothing);
      expect(find.text('上下滑动选择'), findsNothing);
    }
  });

  testWidgets('AuthGateScreen top-right theme toggle switches light and dark mode',
      (tester) async {
    SharedPreferences.setMockInitialValues({});
    final themeCtrl = ThemeController(initialMode: ThemeMode.dark);
    addTearDown(themeCtrl.dispose);
    final auth = AuthController(
      apiBaseUrlProvider: () => 'https://api.opencelst.cv',
      client: MockClient(
        (_) async => http.Response(
          jsonEncode({'ok': false}),
          401,
          headers: const {'content-type': 'application/json; charset=utf-8'},
        ),
      ),
    );
    addTearDown(auth.dispose);

    await setViewport(tester, const Size(390, 844));
    await tester.pumpWidget(
      AnimatedBuilder(
        animation: themeCtrl,
        builder: (context, _) => MaterialApp(
          theme: CelstColors.theme(),
          darkTheme: CelstColors.darkTheme(),
          themeMode: themeCtrl.mode,
          builder: (context, child) => ThemeControllerScope(
            controller: themeCtrl,
            child: child ?? const SizedBox.shrink(),
          ),
          home: AuthGateScreen(authController: auth),
        ),
      ),
    );
    await tester.pump();
    expect(tester.takeException(), isNull);

    final toggleFinder = find.byKey(AuthGateScreen.themeToggleKey);
    expect(toggleFinder, findsOneWidget);
    expect(find.byIcon(Icons.light_mode_rounded), findsOneWidget);

    final cardRect = tester.getRect(find.byType(GlassSurface).first);
    final toggleRect = tester.getRect(toggleFinder);
    expect(toggleRect.width, greaterThanOrEqualTo(44));
    expect(toggleRect.height, greaterThanOrEqualTo(44));
    expect(toggleRect.top, greaterThanOrEqualTo(cardRect.top));
    expect(toggleRect.right, lessThanOrEqualTo(cardRect.right));
    expect(toggleRect.center.dx, greaterThan(cardRect.center.dx));

    await tester.tap(toggleFinder);
    await tester.pumpAndSettle();
    expect(themeCtrl.mode, ThemeMode.light);
    expect(find.byIcon(Icons.dark_mode_rounded), findsOneWidget);

    await tester.tap(toggleFinder);
    await tester.pumpAndSettle();
    expect(themeCtrl.mode, ThemeMode.dark);
    expect(find.byIcon(Icons.light_mode_rounded), findsOneWidget);
    expect(tester.takeException(), isNull);
  });

  testWidgets(
      'AuthGateScreen pops human verify modal on risk login and shows graphic captcha on signup',
      (tester) async {
    SharedPreferences.setMockInitialValues({});
    const tinyPngB64 =
        'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg==';
    final auth = AuthController(
      apiBaseUrlProvider: () => 'https://api.opencelst.cv',
      client: MockClient((req) async {
        if (req.url.path == '/api/auth/risk-status') {
          return http.Response(
            jsonEncode({
              'ok': true,
              'scene': 'login',
              'require_human_verify': true,
              'risk_score': 50,
              'risk_level': 'medium',
              'risk_reasons': ['frequent_logout'],
              'risk_summary': '检测到短时间内多次退出登录，请先完成人机验证',
              'human_challenge': {
                'hv_token': 'hvch.1.login.700.r.s',
                'target_ratio': 0.70,
                'purpose': 'login',
              },
            }),
            200,
            headers: const {'content-type': 'application/json; charset=utf-8'},
          );
        }
        if (req.url.path == '/api/auth/captcha') {
          return http.Response(
            jsonEncode({
              'ok': true,
              'captcha_token': 'cap.1.2.3.4',
              'image_b64': tinyPngB64,
              'expires_in': 300,
              'length': 4,
            }),
            200,
            headers: const {'content-type': 'application/json; charset=utf-8'},
          );
        }
        if (req.url.path == '/api/auth/human-verify/challenge') {
          return http.Response(
            jsonEncode({
              'ok': true,
              'hv_token': 'hvch.1.register.720.r.s',
              'target_ratio': 0.72,
              'purpose': 'register',
            }),
            200,
            headers: const {'content-type': 'application/json; charset=utf-8'},
          );
        }
        return http.Response(
          jsonEncode({'ok': false}),
          401,
          headers: const {'content-type': 'application/json; charset=utf-8'},
        );
      }),
    );
    addTearDown(auth.dispose);

    await setViewport(tester, const Size(390, 844));
    await tester.pumpWidget(
      MaterialApp(
        theme: CelstColors.theme(),
        darkTheme: CelstColors.darkTheme(),
        themeMode: ThemeMode.light,
        home: AuthGateScreen(authController: auth),
      ),
    );
    await tester.pumpAndSettle();
    expect(find.text('检测到短时间内多次退出登录，请先完成人机验证'), findsOneWidget);
    expect(find.byKey(const ValueKey('human-verify-slider')), findsOneWidget);
    expect(find.byKey(const ValueKey('graphic-captcha-field')), findsNothing);

    await tester.tap(find.text('注册'));
    await tester.pumpAndSettle();
    expect(find.text('请先完成人机验证后再进入注册页面'), findsOneWidget);
    expect(find.byKey(const ValueKey('human-verify-slider')), findsOneWidget);
    expect(tester.takeException(), isNull);
  });

  testWidgets(
      'GraphicCaptchaField renders intact without overlay and refreshes only on captcha error',
      (tester) async {
    SharedPreferences.setMockInitialValues({});
    const tinyPngB64 =
        'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg==';
    var captchaFetches = 0;
    var loginAttempt = 0;
    final auth = AuthController(
      apiBaseUrlProvider: () => 'https://api.opencelst.cv',
      client: MockClient((req) async {
        if (req.url.path == '/api/auth/risk-status') {
          return http.Response(
            jsonEncode({'ok': true, 'scene': 'login', 'require_human_verify': false}),
            200,
            headers: const {'content-type': 'application/json; charset=utf-8'},
          );
        }
        if (req.url.path == '/api/auth/captcha') {
          captchaFetches++;
          return http.Response(
            jsonEncode({
              'ok': true,
              'captcha_token': 'cap.$captchaFetches.2.3.4',
              'image_b64': tinyPngB64,
              'expires_in': 300,
              'length': 4,
            }),
            200,
            headers: const {'content-type': 'application/json; charset=utf-8'},
          );
        }
        if (req.url.path == '/api/auth/login') {
          loginAttempt++;
          if (loginAttempt == 1) {
            return http.Response(
              jsonEncode({'ok': false, 'error': '用户名或密码错误'}),
              401,
              headers: const {'content-type': 'application/json; charset=utf-8'},
            );
          }
          return http.Response(
            jsonEncode({
              'ok': false,
              'error': '图形验证码不正确，请重新输入',
              'code': 'captcha_invalid',
              'field': 'captcha',
            }),
            400,
            headers: const {'content-type': 'application/json; charset=utf-8'},
          );
        }
        return http.Response(
          jsonEncode({'ok': false}),
          401,
          headers: const {'content-type': 'application/json; charset=utf-8'},
        );
      }),
    );
    addTearDown(auth.dispose);

    final themeCtrl = ThemeController();
    addTearDown(themeCtrl.dispose);

    await setViewport(tester, const Size(390, 844));
    await tester.pumpWidget(
      ThemeControllerScope(
        controller: themeCtrl,
        child: AnimatedBuilder(
          animation: themeCtrl,
          builder: (_, __) => MaterialApp(
            theme: CelstColors.theme(),
            darkTheme: CelstColors.darkTheme(),
            themeMode: themeCtrl.mode,
            home: AuthGateScreen(authController: auth),
          ),
        ),
      ),
    );
    await tester.pumpAndSettle();

    expect(captchaFetches, 1);
    expect(find.text('换一张'), findsNothing);
    expect(find.textContaining('点击图片刷新'), findsNothing);
    expect(find.textContaining('4 位数字或字母'), findsNothing);

    // Tapping the loaded captcha image must NOT refresh it.
    await tester.tap(find.byKey(const ValueKey('graphic-captcha-refresh')));
    await tester.pumpAndSettle();
    expect(captchaFetches, 1);

    // Switching theme must NOT refresh it.
    themeCtrl.setMode(ThemeMode.dark);
    await tester.pumpAndSettle();
    expect(captchaFetches, 1);

    // Fill form and submit with wrong password (401, non-captcha error): must NOT refresh.
    final fields = find.byType(TextField);
    await tester.enterText(fields.at(0), 'alice');
    await tester.enterText(fields.at(1), 'wrongpass');
    await tester.enterText(
      find.byKey(const ValueKey('graphic-captcha-input')),
      'AB23',
    );
    await tester.tap(find.text('登录').last);
    await tester.pumpAndSettle();
    expect(captchaFetches, 1);
    expect(find.text('用户名或密码错误'), findsOneWidget);

    // Submit again returning captcha_invalid (400): MUST refresh and clear input.
    await tester.tap(find.text('登录').last);
    await tester.pumpAndSettle();
    expect(captchaFetches, 2);
    final capField = tester.widget<TextField>(
      find.byKey(const ValueKey('graphic-captcha-input')),
    );
    expect(capField.controller?.text, '');
    expect(tester.takeException(), isNull);
  });

  testWidgets(
      'AccountTabView hides About and version info on Web builds',
      (tester) async {
    final auth = AuthController(
      apiBaseUrlProvider: () => 'https://api.opencelst.cv',
      client: MockClient((req) async {
        if (req.url.path == '/api/auth/me') {
          return http.Response(
            jsonEncode({
              'ok': true,
              'user': {
                'user_id': '12345678',
                'username': 'WebUser',
                'avatar_initial': 'W',
                'is_pro': false,
                'pro_permanent': false,
                'created_at': 1760000000,
              },
            }),
            200,
            headers: const {'content-type': 'application/json; charset=utf-8'},
          );
        }
        return http.Response(jsonEncode({'ok': true}), 200);
      }),
    );
    addTearDown(auth.dispose);
    await auth.refreshMe();

    await setViewport(tester, const Size(390, 844));
    await tester.pumpWidget(
      MaterialApp(
        theme: CelstColors.theme(),
        home: Scaffold(
          body: AccountTabView(
            authController: auth,
            isWebOverride: true,
          ),
        ),
      ),
    );
    await tester.pumpAndSettle();
    expect(tester.takeException(), isNull);
    expect(find.text('关于 OpenCELST'), findsNothing);
    expect(find.text('v$kAppVersion'), findsNothing);
    expect(find.text('版本号'), findsNothing);
    expect(find.text('检查新版本'), findsNothing);
  });

  testWidgets(
      'AccountTabView shows About entry on native clients and AboutScreen checks updates in light and dark themes',
      (tester) async {
    SharedPreferences.setMockInitialValues({});
    var hasUpdate = false;
    final auth = AuthController(
      apiBaseUrlProvider: () => 'https://api.opencelst.cv',
      client: MockClient((req) async {
        if (req.url.path == '/api/auth/me') {
          return http.Response(
            jsonEncode({
              'ok': true,
              'user': {
                'user_id': '12345678',
                'username': 'NativeUser',
                'avatar_initial': 'N',
                'is_pro': false,
                'pro_permanent': false,
                'created_at': 1760000000,
              },
            }),
            200,
            headers: const {'content-type': 'application/json; charset=utf-8'},
          );
        }
        if (req.url.path == '/api/community/release') {
          return http.Response(
            jsonEncode({
              'ok': true,
              'channel': 'preview',
              'version': hasUpdate ? '9.9.9' : kAppVersion,
              'build_number': hasUpdate ? 12 : 1,
              'tag_name': 'preview',
              'name': hasUpdate ? 'OpenCELST v9.9.9' : 'OpenCELST v$kAppVersion',
              'published_at': '2026-12-27T08:00:00Z',
              'release_url': 'https://github.com/Yuan0-o/OpenCELST/releases/tag/preview',
              'download_page_url': 'https://opencelst.cv/download',
              'changelog_url': 'https://opencelst.cv/changelog',
              'assets': const {},
            }),
            200,
            headers: const {'content-type': 'application/json; charset=utf-8'},
          );
        }
        return http.Response(jsonEncode({'ok': true}), 200);
      }),
    );
    addTearDown(auth.dispose);
    await auth.refreshMe();

    for (final theme in [CelstColors.theme(), CelstColors.darkTheme()]) {
      hasUpdate = false;
      await setViewport(tester, const Size(390, 844));
      await tester.pumpWidget(
        MaterialApp(
          key: ValueKey(theme.brightness),
          theme: theme,
          home: Scaffold(
            body: AccountTabView(
              authController: auth,
              isWebOverride: false,
            ),
          ),
        ),
      );
      await tester.pumpAndSettle();
      expect(tester.takeException(), isNull);
      expect(find.text('关于 OpenCELST'), findsOneWidget);
      expect(find.text('v$kAppVersion'), findsOneWidget);

      await tester.ensureVisible(find.text('关于 OpenCELST'));
      await tester.tap(find.text('关于 OpenCELST'));
      await tester.pumpAndSettle();
      expect(find.byType(AboutScreen), findsOneWidget);
      expect(find.byKey(AboutScreen.versionBadgeKey), findsOneWidget);
      expect(find.text('v$kAppVersion'), findsWidgets);
      expect(find.text('检查新版本'), findsOneWidget);

      // First check: already up to date
      await tester.tap(find.byKey(AboutScreen.checkUpdateRowKey));
      await tester.pumpAndSettle();
      expect(find.text('已是最新'), findsOneWidget);
      expect(find.text('当前已是最新版本'), findsOneWidget);

      // Second check: newer version available
      hasUpdate = true;
      await tester.tap(find.byKey(AboutScreen.checkUpdateRowKey));
      await tester.pumpAndSettle();
      expect(find.text('发现新版本'), findsWidgets);
      expect(find.text('有新版本'), findsOneWidget);
      expect(find.text('前往下载'), findsWidgets);

      // Dismiss alert dialog
      await tester.tap(find.text('稍后'));
      await tester.pumpAndSettle();
      expect(tester.takeException(), isNull);
    }
  });

  testWidgets(
      'AboutScreen switches update channels by Build-ID timestamp and hides internal IDs',
      (tester) async {
    SharedPreferences.setMockInitialValues({});
    final requestedChannels = <String>[];
    var previewBuildId = 'P20261229080000';
    const stableBuildId = 'R20261229100000';

    final auth = AuthController(
      apiBaseUrlProvider: () => 'https://api.opencelst.cv',
      client: MockClient((req) async {
        if (req.url.path == '/api/auth/me') {
          return http.Response(
            jsonEncode({
              'ok': true,
              'user': {
                'user_id': '12345678',
                'username': 'NativeUser',
                'avatar_initial': 'N',
                'is_pro': false,
                'pro_permanent': false,
                'created_at': 1760000000,
              },
            }),
            200,
            headers: const {'content-type': 'application/json; charset=utf-8'},
          );
        }
        if (req.url.path == '/api/community/release') {
          final ch = req.url.queryParameters['channel'] ?? 'stable';
          requestedChannels.add(ch);
          final isPreview = ch == 'preview';
          return http.Response(
            jsonEncode({
              'ok': true,
              'channel': isPreview ? 'preview' : 'stable',
              'version': isPreview ? '1.0.0-alpha' : '1.0.0',
              'build_number': isPreview ? 210 : 200,
              'build_id': isPreview ? previewBuildId : stableBuildId,
              'tag_name': isPreview ? 'preview' : 'latest',
              'name': isPreview ? 'OpenCELST v1.0.0-alpha' : 'OpenCELST v1.0.0',
              'published_at': '2026-12-29T08:00:00Z',
              'release_url': isPreview
                  ? 'https://github.com/Yuan0-o/OpenCELST/releases/tag/preview'
                  : 'https://github.com/Yuan0-o/OpenCELST/releases/tag/latest',
              'download_page_url': 'https://opencelst.cv/download',
              'changelog_url': 'https://opencelst.cv/changelog',
              'assets': const {},
            }),
            200,
            headers: const {'content-type': 'application/json; charset=utf-8'},
          );
        }
        return http.Response(jsonEncode({'ok': true}), 200);
      }),
    );
    addTearDown(auth.dispose);
    await auth.refreshMe();

    final stableMgr = AppUpdateManager(
      currentVersion: '1.0.0',
      currentBuildNumber: 200,
      currentBuildId: stableBuildId,
      releaseChannel: 'stable',
      isWebOverride: false,
      initialUpdateChannel: 'stable',
    );
    addTearDown(stableMgr.dispose);

    await setViewport(tester, const Size(390, 844));
    await tester.pumpWidget(
      MaterialApp(
        theme: CelstColors.theme(),
        home: AboutScreen(
          authController: auth,
          updateManager: stableMgr,
          isWebOverride: false,
          currentVersion: '1.0.0',
          currentBuildNumber: 200,
          currentBuildId: stableBuildId,
          releaseChannel: 'stable',
        ),
      ),
    );
    await tester.pumpAndSettle();

    // Internal build IDs, build numbers, and Alpha badge must never be visible.
    expect(find.textContaining('R20261229100000'), findsNothing);
    expect(find.textContaining('Build 200'), findsNothing);
    expect(find.text('Alpha 版'), findsNothing);
    expect(find.byKey(AboutScreen.updateChannelRowKey), findsOneWidget);
    expect(find.byKey(AboutScreen.versionBadgeKey), findsOneWidget);
    expect(
      (tester.getCenter(find.byKey(AboutScreen.versionBadgeKey)).dx -
              tester.getCenter(find.text('OpenCELST')).dx)
          .abs(),
      lessThan(1.0),
    );

    // Exact row order: 自动检测更新 -> 当前版本 -> 更新通道 -> 检查新版本.
    final autoY = tester.getCenter(find.text('自动检测更新')).dy;
    final curY = tester.getCenter(find.text('当前版本')).dy;
    final chY = tester.getCenter(find.text('更新通道')).dy;
    final chkY = tester.getCenter(find.text('检查新版本')).dy;
    expect(autoY, lessThan(curY));
    expect(curY, lessThan(chY));
    expect(chY, lessThan(chkY));

    // Defaults to stable channel and never pulls preview updates while on stable.
    await tester.tap(find.byKey(AboutScreen.checkUpdateRowKey));
    await tester.pumpAndSettle();
    expect(requestedChannels.last, 'stable');
    expect(find.text('发现新版本'), findsNothing);

    // Tapping 预览版 shows confirmation dialog; cancelling stays on stable.
    await tester.tap(find.descendant(
      of: find.byKey(AboutScreen.updateChannelControlKey),
      matching: find.text('预览版'),
    ));
    await tester.pumpAndSettle();
    expect(find.text('切换至预览版通道'), findsOneWidget);
    await tester.tap(find.text('取消'));
    await tester.pumpAndSettle();
    expect(stableMgr.updateChannel, kReleaseChannelStable);

    // Confirm switching to 预览版 -> persists preview and queries preview channel.
    await tester.tap(find.descendant(
      of: find.byKey(AboutScreen.updateChannelControlKey),
      matching: find.text('预览版'),
    ));
    await tester.pumpAndSettle();
    await tester.tap(find.text('切换至预览版'));
    await tester.pumpAndSettle();
    expect(stableMgr.updateChannel, kReleaseChannelPreview);

    // Older remote preview offers no update dialog.
    await tester.tap(find.byKey(AboutScreen.checkUpdateRowKey));
    await tester.pumpAndSettle();
    expect(requestedChannels.last, 'preview');
    expect(find.text('发现新版本'), findsNothing);
    expect(find.textContaining('P20261229080000'), findsNothing);

    // Newer preview becomes available -> check update surfaces v1.0.0-alpha without Build-ID.
    previewBuildId = 'P20261229150000';
    await tester.tap(find.byKey(AboutScreen.checkUpdateRowKey));
    await tester.pumpAndSettle();
    expect(requestedChannels.last, 'preview');
    expect(find.text('发现新版本'), findsWidgets);
    expect(find.textContaining('v1.0.0-alpha'), findsWidgets);
    expect(find.textContaining('P20261229150000'), findsNothing);
    expect(find.textContaining('Build'), findsNothing);
    await tester.tap(find.text('稍后'));
    await tester.pumpAndSettle();

    // Switching back to 正式版 applies immediately without confirmation dialog.
    await tester.tap(find.descendant(
      of: find.byKey(AboutScreen.updateChannelControlKey),
      matching: find.text('正式版'),
    ));
    await tester.pumpAndSettle();
    expect(find.text('切换至预览版通道'), findsNothing);
    expect(stableMgr.updateChannel, kReleaseChannelStable);

    // Dark mode alpha build still has centered version badge, channel selector, and no Alpha badge.
    final alphaMgr = AppUpdateManager(
      currentVersion: '1.0.0-alpha',
      currentBuildNumber: 210,
      currentBuildId: 'P20261229150000',
      releaseChannel: 'preview',
      isWebOverride: false,
      initialUpdateChannel: 'preview',
    );
    addTearDown(alphaMgr.dispose);

    await tester.pumpWidget(
      MaterialApp(
        theme: CelstColors.darkTheme(),
        home: AboutScreen(
          key: const ValueKey('running-alpha'),
          authController: auth,
          updateManager: alphaMgr,
          isWebOverride: false,
          currentVersion: '1.0.0-alpha',
          currentBuildNumber: 210,
          currentBuildId: 'P20261229150000',
          releaseChannel: 'preview',
          initialUpdateChannel: 'preview',
        ),
      ),
    );
    await tester.pumpAndSettle();
    expect(find.byKey(AboutScreen.versionBadgeKey), findsOneWidget);
    expect(
      find.descendant(
        of: find.byKey(AboutScreen.versionBadgeKey),
        matching: find.text('v1.0.0-alpha'),
      ),
      findsOneWidget,
    );
    expect(
      (tester.getCenter(find.byKey(AboutScreen.versionBadgeKey)).dx -
              tester.getCenter(find.text('OpenCELST')).dx)
          .abs(),
      lessThan(1.0),
    );
    expect(find.text('Alpha 版'), findsNothing);
    expect(find.byKey(AboutScreen.updateChannelRowKey), findsOneWidget);
    expect(tester.takeException(), isNull);
  });

  testWidgets(
      'Part A video and subtitle stages expand on desktop landscape while keeping mobile unchanged',
      (tester) async {
    // 1. Viewport breakpoint helper
    for (final s in const [
      Size(1024, 600),
      Size(1280, 610),
      Size(1280, 720),
      Size(1440, 900),
      Size(1920, 1080),
      Size(2560, 1440),
    ]) {
      expect(
        ExamFlowScreen.isDesktopPartAVideoViewport(s),
        isTrue,
        reason: 'expected desktop Part A viewport for $s',
      );
    }
    for (final s in const [
      Size(360, 640),
      Size(390, 844),
      Size(844, 390),
    ]) {
      expect(
        ExamFlowScreen.isDesktopPartAVideoViewport(s),
        isFalse,
        reason: 'expected non-desktop Part A viewport for $s',
      );
    }

    // 2. YouTube stub video fixture (no native libmpv/media_kit required in widget tests)
    final ytJson = buildTestPaper().toJson();
    (ytJson['partA'] as Map<String, dynamic>)['videoSource'] =
        PartAVideoSource.youtube(youtubeId: 'dQw4w9WgXcQ').toJson();
    final ytPaper = CelstPaper.fromJson(ytJson);

    final ytCfg = ExamStartConfig(
      candidateNo: '20260001',
      candidateName: '考生',
      practiceMode: false,
      volume: 1.0,
      recordVolume: 0.7,
      paper: ytPaper,
    );

    for (final spec in const [
      (Size(1280, 720), 900.0, 500.0),
      (Size(1920, 1080), 1500.0, 840.0),
      (Size(2560, 1440), 2100.0, 1180.0),
    ]) {
      final sz = spec.$1;
      final minW = spec.$2;
      final minH = spec.$3;
      await setViewport(tester, sz);
      await tester.pumpWidget(
        MaterialApp(
          key: ValueKey('parta-yt-${sz.width.toInt()}x${sz.height.toInt()}'),
          theme: CelstColors.theme(),
          home: ExamFlowScreen(
            config: ytCfg,
            evaluator: CelstEvaluator(XfKeyPool()),
            onFinished: (_) {},
            onExit: () {},
            initialStage: ExamInitialStage.partA,
          ),
        ),
      );
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 50));
      expect(tester.takeException(), isNull);

      final topBarRect = tester.getRect(find.byType(CelstTopBar));
      final footerRect = tester.getRect(find.byType(CelstExamFooter));
      final playerRect = tester.getRect(find.byType(PartAVideoPlayer));
      expect(playerRect.width, greaterThanOrEqualTo(minW));
      expect(playerRect.height, greaterThanOrEqualTo(minH));
      if (sz.width >= 1920) {
        expect(playerRect.width, greaterThan(kDesktopMaxWidth));
      }
      expect(playerRect.width / playerRect.height, closeTo(16 / 9, 0.05));
      expect(playerRect.top, greaterThanOrEqualTo(topBarRect.bottom - 0.5));
      expect(playerRect.bottom, lessThanOrEqualTo(footerRect.top + 0.5));
    }

    // Mobile portrait keeps exact unchanged compact bounds
    await setViewport(tester, const Size(360, 640));
    await tester.pumpWidget(
      MaterialApp(
        key: const ValueKey('parta-yt-mobile'),
        theme: CelstColors.theme(),
        home: ExamFlowScreen(
          config: ytCfg,
          evaluator: CelstEvaluator(XfKeyPool()),
          onFinished: (_) {},
          onExit: () {},
          initialStage: ExamInitialStage.partA,
        ),
      ),
    );
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 50));
    expect(tester.takeException(), isNull);
    final mobileStageRect =
        tester.getRect(find.byKey(ExamFlowScreen.partAVideoStageKey));
    final mobilePlayerRect = tester.getRect(find.byType(PartAVideoPlayer));
    expect(mobileStageRect.width, lessThanOrEqualTo(336.0));
    expect(mobilePlayerRect.width, closeTo(322.0, 2.0));
    expect(mobilePlayerRect.width / mobilePlayerRect.height, closeTo(16 / 9, 0.05));

    // 3. Subtitle-only fallback fixture
    final subJson = buildTestPaper().toJson();
    final subPartA = subJson['partA'] as Map<String, dynamic>;
    subPartA.remove('videoUrl');
    subPartA.remove('videoSource');
    subPartA['subtitles'] = [
      {'startMs': 0, 'endMs': 4000, 'text': 'Reading every morning helps students.'},
    ];
    final subPaper = CelstPaper.fromJson(subJson);
    final subCfg = ExamStartConfig(
      candidateNo: '20260001',
      candidateName: '考生',
      practiceMode: false,
      volume: 1.0,
      recordVolume: 0.7,
      paper: subPaper,
    );

    await setViewport(tester, const Size(1920, 1080));
    await tester.pumpWidget(
      MaterialApp(
        key: const ValueKey('parta-sub-desktop'),
        theme: CelstColors.theme(),
        home: ExamFlowScreen(
          config: subCfg,
          evaluator: CelstEvaluator(XfKeyPool()),
          onFinished: (_) {},
          onExit: () {},
          initialStage: ExamInitialStage.partA,
        ),
      ),
    );
    await tester.pump();
    expect(tester.takeException(), isNull);
    expect(
      tester.getRect(find.byKey(ExamFlowScreen.partAVideoStageKey)).width,
      greaterThanOrEqualTo(1500.0),
    );

    // 4. Advancing to aPrep on 1920x1080 keeps reading passage card <= kDesktopMaxWidth
    await tester.tap(find.byIcon(Icons.skip_next_rounded));
    await tester.pump();
    await tester.tap(find.byIcon(Icons.skip_next_rounded));
    await tester.pump();
    expect(tester.takeException(), isNull);
    final passageRect = tester.getRect(find.text(subPaper.partA.text));
    expect(passageRect.width, lessThanOrEqualTo(kDesktopMaxWidth));

    // Subtitle-only mobile portrait stays <= 336
    await setViewport(tester, const Size(360, 640));
    await tester.pumpWidget(
      MaterialApp(
        key: const ValueKey('parta-sub-mobile'),
        theme: CelstColors.theme(),
        home: ExamFlowScreen(
          config: subCfg,
          evaluator: CelstEvaluator(XfKeyPool()),
          onFinished: (_) {},
          onExit: () {},
          initialStage: ExamInitialStage.partA,
        ),
      ),
    );
    await tester.pump();
    expect(tester.takeException(), isNull);
    expect(
      tester.getRect(find.byKey(ExamFlowScreen.partAVideoStageKey)).width,
      lessThanOrEqualTo(336.0),
    );
  });

  testWidgets(
      'Desktop HomeScreen aligns left and right column heights without overflow across viewports and themes',
      (tester) async {
    final realRepo = PaperRepository();
    final realCatalog =
        await tester.runAsync(() => realRepo.fetchOnlineCatalog());
    expect(realCatalog, isNotNull);
    expect(realCatalog!.length, 48);
    final firstPaper = await tester.runAsync(
      () => realRepo.downloadOnlinePaper(realCatalog.first),
    );
    expect(firstPaper, isNotNull);

    final cases = [
      (
        size: const Size(844, 390),
        theme: CelstColors.theme(),
        label: 'landscape-844-light',
      ),
      (
        size: const Size(1280, 720),
        theme: CelstColors.theme(),
        label: 'desktop-1280-light',
      ),
      (
        size: const Size(1440, 900),
        theme: CelstColors.darkTheme(),
        label: 'desktop-1440-dark',
      ),
      (
        size: const Size(1920, 1080),
        theme: CelstColors.theme(),
        label: 'desktop-1920-light',
      ),
    ];

    for (final c in cases) {
      await setViewport(tester, c.size);
      await tester.pumpWidget(
        MaterialApp(
          key: ValueKey('desktop-align-${c.label}'),
          theme: c.theme,
          home: HomeScreen(
            keyPool: XfKeyPool(),
            paperRepository: _PreloadedPaperRepository(
              realCatalog,
              {firstPaper!.id: firstPaper},
            ),
            onEnterSoundCheck: (_) {},
          ),
        ),
      );
      await tester.pumpAndSettle();
      expect(tester.takeException(), isNull, reason: c.label);

      final leftRect =
          tester.getRect(find.byKey(HomeScreen.desktopLeftColumnKey));
      final rightRect =
          tester.getRect(find.byKey(HomeScreen.desktopRightCardKey));
      final overviewRect = tester
          .getRect(find.byKey(HomeScreen.desktopSelectedOverviewCardKey));

      expect(leftRect.top, closeTo(rightRect.top, 0.5), reason: c.label);
      expect(leftRect.bottom, closeTo(rightRect.bottom, 0.5), reason: c.label);
      expect(leftRect.height, closeTo(rightRect.height, 0.5), reason: c.label);
      expect(
        overviewRect.bottom,
        closeTo(rightRect.bottom, 0.5),
        reason: c.label,
      );
      expect(
        overviewRect.height,
        greaterThanOrEqualTo(150.0),
        reason: c.label,
      );
    }

    // Loading / empty-papers state keeps columns aligned without collapsing
    await setViewport(tester, const Size(1280, 720));
    await tester.pumpWidget(
      MaterialApp(
        key: const ValueKey('desktop-align-loading'),
        theme: CelstColors.theme(),
        home: HomeScreen(
          keyPool: XfKeyPool(),
          paperRepository: PaperRepository(),
          onEnterSoundCheck: (_) {},
        ),
      ),
    );
    await tester.pump();
    expect(tester.takeException(), isNull, reason: 'desktop-loading');

    final loadLeftRect =
        tester.getRect(find.byKey(HomeScreen.desktopLeftColumnKey));
    final loadRightRect =
        tester.getRect(find.byKey(HomeScreen.desktopRightCardKey));
    final loadOverviewRect =
        tester.getRect(find.byKey(HomeScreen.desktopSelectedOverviewCardKey));

    expect(
      loadLeftRect.top,
      closeTo(loadRightRect.top, 0.5),
      reason: 'desktop-loading',
    );
    expect(
      loadLeftRect.bottom,
      closeTo(loadRightRect.bottom, 0.5),
      reason: 'desktop-loading',
    );
    expect(
      loadLeftRect.height,
      closeTo(loadRightRect.height, 0.5),
      reason: 'desktop-loading',
    );
    expect(
      loadOverviewRect.bottom,
      closeTo(loadRightRect.bottom, 0.5),
      reason: 'desktop-loading',
    );
    expect(
      loadOverviewRect.height,
      greaterThanOrEqualTo(150.0),
      reason: 'desktop-loading',
    );
  });
}
