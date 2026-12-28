import 'package:flutter/gestures.dart';
import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:opencelst/core/auth/xf_key_pool.dart';
import 'package:opencelst/core/models/celst_paper.dart';
import 'package:opencelst/core/models/exam_result.dart';
import 'package:opencelst/core/papers/paper_repository.dart';
import 'package:opencelst/core/xfyun/celst_evaluator.dart';
import 'package:opencelst/ui/screens/exam_flow_screen.dart';
import 'package:opencelst/ui/screens/home_screen.dart';
import 'package:opencelst/ui/screens/score_report_screen.dart';
import 'package:opencelst/ui/screens/sound_check_screen.dart';
import 'package:opencelst/ui/theme/celst_theme.dart';

import 'test_fixtures.dart';

class _EmptyPaperRepository extends PaperRepository {
  @override
  Future<List<OnlinePaperEntry>> fetchOnlineCatalog() async => const [];
}

enum _HarnessRoute { home, soundCheck, exam, report }

Future<void> _sendSystemBack(WidgetTester tester) async {
  final ByteData message = const JSONMethodCodec().encodeMethodCall(
    const MethodCall('popRoute'),
  );
  await tester.binding.defaultBinaryMessenger.handlePlatformMessage(
    'flutter/navigation',
    message,
    (_) {},
  );
  await tester.pump();
  await tester.pump(const Duration(milliseconds: 300));
}

Future<void> _pumpFrames(WidgetTester tester) async {
  await tester.pump();
  await tester.pump(const Duration(milliseconds: 300));
}

ExamStartConfig _buildConfig() {
  return ExamStartConfig(
    candidateNo: '20260001',
    candidateName: '考生',
    practiceMode: false,
    volume: 1.0,
    recordVolume: 0.7,
    paper: buildTestPaper(),
  );
}

ExamRecord _buildRecord(String paperId, String paperTitle) {
  return ExamRecord(
    id: 'rec-exit-test',
    paperId: paperId,
    paperTitle: paperTitle,
    candidateNo: '20260001',
    finishedAt: DateTime(2026, 12, 26),
    partA: const PartAResult(
      score20: 18,
      accuracy: 90,
      fluency: 92,
      integrity: 94,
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
}

void main() {
  late int systemPopCount;

  setUp(() {
    systemPopCount = 0;
    TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger
        .setMockMethodCallHandler(SystemChannels.platform, (call) async {
      if (call.method == 'SystemNavigator.pop') {
        systemPopCount += 1;
      }
      return null;
    });
  });

  tearDown(() {
    TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger
        .setMockMethodCallHandler(SystemChannels.platform, null);
  });

  Future<void> setViewport(WidgetTester tester, Size size) async {
    tester.view.physicalSize = size;
    tester.view.devicePixelRatio = 1.0;
    addTearDown(() {
      tester.view.resetPhysicalSize();
      tester.view.resetDevicePixelRatio();
    });
  }

  testWidgets('ExamFlowScreen intercepts Android system back with confirmation dialog',
      (tester) async {
    await setViewport(tester, const Size(360, 640));
    var exitCalls = 0;
    await tester.pumpWidget(
      MaterialApp(
        theme: CelstColors.theme(),
        home: ExamFlowScreen(
          config: _buildConfig(),
          evaluator: CelstEvaluator(XfKeyPool()),
          onFinished: (_) {},
          onExit: () => exitCalls += 1,
          initialStage: ExamInitialStage.partA,
        ),
      ),
    );
    await tester.pump();

    await _sendSystemBack(tester);
    expect(systemPopCount, 0);
    expect(exitCalls, 0);
    expect(find.text('退出考试？'), findsOneWidget);
    expect(find.text('继续考试'), findsOneWidget);
    expect(find.text('退出考试'), findsOneWidget);

    await tester.tap(find.text('继续考试'));
    await _pumpFrames(tester);
    expect(find.text('退出考试？'), findsNothing);
    expect(exitCalls, 0);
    expect(systemPopCount, 0);

    await _sendSystemBack(tester);
    expect(find.text('退出考试？'), findsOneWidget);
    await tester.tap(find.text('退出考试'));
    await _pumpFrames(tester);
    expect(exitCalls, 1);
    expect(systemPopCount, 0);
  });

  testWidgets('System back dismisses open exit dialog without exiting exam',
      (tester) async {
    await setViewport(tester, const Size(360, 640));
    var exitCalls = 0;
    await tester.pumpWidget(
      MaterialApp(
        theme: CelstColors.theme(),
        home: ExamFlowScreen(
          config: _buildConfig(),
          evaluator: CelstEvaluator(XfKeyPool()),
          onFinished: (_) {},
          onExit: () => exitCalls += 1,
          initialStage: ExamInitialStage.partA,
        ),
      ),
    );
    await tester.pump();

    await _sendSystemBack(tester);
    expect(find.text('退出考试？'), findsOneWidget);

    await _sendSystemBack(tester);
    expect(find.text('退出考试？'), findsNothing);
    expect(exitCalls, 0);
    expect(systemPopCount, 0);

    await _sendSystemBack(tester);
    expect(find.text('退出考试？'), findsOneWidget);
    expect(exitCalls, 0);
    expect(systemPopCount, 0);
  });

  testWidgets('Top-left back button on ExamFlowScreen asks confirmation before exit',
      (tester) async {
    await setViewport(tester, const Size(360, 640));
    var exitCalls = 0;
    await tester.pumpWidget(
      MaterialApp(
        theme: CelstColors.theme(),
        home: ExamFlowScreen(
          config: _buildConfig(),
          evaluator: CelstEvaluator(XfKeyPool()),
          onFinished: (_) {},
          onExit: () => exitCalls += 1,
          initialStage: ExamInitialStage.partA,
        ),
      ),
    );
    await tester.pump();

    await tester.tap(find.byIcon(Icons.arrow_back_ios_new));
    await _pumpFrames(tester);
    expect(find.text('退出考试？'), findsOneWidget);
    expect(exitCalls, 0);

    await tester.tap(find.text('退出考试'));
    await _pumpFrames(tester);
    expect(exitCalls, 1);
    expect(systemPopCount, 0);
  });

  testWidgets('Left-edge swipe-back gesture on ExamFlowScreen opens exit dialog',
      (tester) async {
    await setViewport(tester, const Size(360, 640));
    var exitCalls = 0;
    await tester.pumpWidget(
      MaterialApp(
        theme: CelstColors.theme(),
        home: ExamFlowScreen(
          config: _buildConfig(),
          evaluator: CelstEvaluator(XfKeyPool()),
          onFinished: (_) {},
          onExit: () => exitCalls += 1,
          initialStage: ExamInitialStage.partA,
        ),
      ),
    );
    await tester.pump();

    await tester.dragFrom(const Offset(4, 320), const Offset(120, 0));
    await _pumpFrames(tester);
    expect(find.text('退出考试？'), findsOneWidget);
    expect(exitCalls, 0);

    await tester.tap(find.text('退出考试'));
    await _pumpFrames(tester);
    expect(exitCalls, 1);
    expect(systemPopCount, 0);
  });

  testWidgets('Desktop back keyboard shortcuts trigger confirmation and Esc dismisses dialog',
      (tester) async {
    await setViewport(tester, const Size(1280, 720));
    var exitCalls = 0;
    await tester.pumpWidget(
      MaterialApp(
        theme: CelstColors.theme(),
        home: ExamFlowScreen(
          config: _buildConfig(),
          evaluator: CelstEvaluator(XfKeyPool()),
          onFinished: (_) {},
          onExit: () => exitCalls += 1,
          initialStage: ExamInitialStage.partA,
        ),
      ),
    );
    await tester.pump();

    // Escape opens dialog
    await tester.sendKeyDownEvent(LogicalKeyboardKey.escape);
    await tester.sendKeyUpEvent(LogicalKeyboardKey.escape);
    await _pumpFrames(tester);
    expect(find.text('退出考试？'), findsOneWidget);
    expect(exitCalls, 0);

    // Escape while dialog is open dismisses ONLY the dialog
    await tester.sendKeyDownEvent(LogicalKeyboardKey.escape);
    await tester.sendKeyUpEvent(LogicalKeyboardKey.escape);
    await _pumpFrames(tester);
    expect(find.text('退出考试？'), findsNothing);
    expect(exitCalls, 0);

    // Alt + ArrowLeft opens dialog
    await tester.sendKeyDownEvent(LogicalKeyboardKey.altLeft);
    await tester.sendKeyDownEvent(LogicalKeyboardKey.arrowLeft);
    await tester.sendKeyUpEvent(LogicalKeyboardKey.arrowLeft);
    await tester.sendKeyUpEvent(LogicalKeyboardKey.altLeft);
    await _pumpFrames(tester);
    expect(find.text('退出考试？'), findsOneWidget);
    await tester.tap(find.text('继续考试'));
    await _pumpFrames(tester);
    expect(find.text('退出考试？'), findsNothing);
    expect(exitCalls, 0);

    // Meta + BracketLeft opens dialog
    await tester.sendKeyDownEvent(LogicalKeyboardKey.metaLeft);
    await tester.sendKeyDownEvent(LogicalKeyboardKey.bracketLeft);
    await tester.sendKeyUpEvent(LogicalKeyboardKey.bracketLeft);
    await tester.sendKeyUpEvent(LogicalKeyboardKey.metaLeft);
    await _pumpFrames(tester);
    expect(find.text('退出考试？'), findsOneWidget);
    expect(exitCalls, 0);

    await tester.tap(find.text('继续考试'));
    await _pumpFrames(tester);
    expect(systemPopCount, 0);
  });

  testWidgets('SoundCheckScreen intercepts Android system back with confirmation dialog',
      (tester) async {
    await setViewport(tester, const Size(360, 640));
    var backCalls = 0;
    await tester.pumpWidget(
      MaterialApp(
        theme: CelstColors.theme(),
        home: SoundCheckScreen(
          onConfirmed: (_, __) {},
          onBack: () => backCalls += 1,
        ),
      ),
    );
    await tester.pump();

    await _sendSystemBack(tester);
    expect(find.text('退出考试？'), findsOneWidget);
    expect(backCalls, 0);
    expect(systemPopCount, 0);

    await tester.tap(find.text('继续考试'));
    await _pumpFrames(tester);
    expect(find.text('退出考试？'), findsNothing);
    expect(backCalls, 0);
    expect(systemPopCount, 0);

    await _sendSystemBack(tester);
    expect(find.text('退出考试？'), findsOneWidget);
    await tester.tap(find.text('退出考试'));
    await _pumpFrames(tester);
    expect(backCalls, 1);
    expect(systemPopCount, 0);
  });

  testWidgets('ExamFlowScreen auto-pauses while exit dialog is open and resumes on cancel',
      (tester) async {
    await setViewport(tester, const Size(360, 640));
    var exitCalls = 0;
    await tester.pumpWidget(
      MaterialApp(
        theme: CelstColors.theme(),
        home: ExamFlowScreen(
          config: _buildConfig(),
          evaluator: CelstEvaluator(XfKeyPool()),
          onFinished: (_) {},
          onExit: () => exitCalls += 1,
          initialStage: ExamInitialStage.partA,
        ),
      ),
    );
    await tester.pump();

    expect(find.byIcon(Icons.pause_rounded), findsOneWidget);

    await _sendSystemBack(tester);
    expect(find.text('退出考试？'), findsOneWidget);
    expect(find.text('已暂停'), findsWidgets);
    expect(find.byIcon(Icons.play_arrow_rounded), findsOneWidget);
    expect(exitCalls, 0);

    await tester.tap(find.text('继续考试'));
    await _pumpFrames(tester);
    expect(find.text('退出考试？'), findsNothing);
    expect(find.byIcon(Icons.pause_rounded), findsOneWidget);
    expect(exitCalls, 0);
    expect(systemPopCount, 0);
  });

  testWidgets('Mouse back button opens exit confirmation dialog on ExamFlowScreen',
      (tester) async {
    await setViewport(tester, const Size(1280, 720));
    var exitCalls = 0;
    await tester.pumpWidget(
      MaterialApp(
        theme: CelstColors.theme(),
        home: ExamFlowScreen(
          config: _buildConfig(),
          evaluator: CelstEvaluator(XfKeyPool()),
          onFinished: (_) {},
          onExit: () => exitCalls += 1,
          initialStage: ExamInitialStage.partA,
        ),
      ),
    );
    await tester.pump();

    final pointer = TestPointer(1, PointerDeviceKind.mouse);
    await tester.sendEventToBinding(
      pointer.down(const Offset(400, 300), buttons: kBackMouseButton),
    );
    await tester.sendEventToBinding(pointer.up());
    await _pumpFrames(tester);

    expect(find.text('退出考试？'), findsOneWidget);
    expect(exitCalls, 0);

    await tester.tap(find.text('退出考试'));
    await _pumpFrames(tester);
    expect(exitCalls, 1);
    expect(systemPopCount, 0);
  });

  testWidgets('ScoreReportScreen intercepts Android system back without exiting app',
      (tester) async {
    await setViewport(tester, const Size(360, 640));
    final paper = buildTestPaper();
    var homeCalls = 0;
    await tester.pumpWidget(
      MaterialApp(
        theme: CelstColors.theme(),
        home: ScoreReportScreen(
          paper: paper,
          record: _buildRecord(paper.id, paper.title),
          volume: 1.0,
          onRetry: () {},
          onHome: () => homeCalls += 1,
        ),
      ),
    );
    await tester.pump();

    await _sendSystemBack(tester);
    expect(homeCalls, 1);
    expect(systemPopCount, 0);
  });

  testWidgets('Full route harness returns to Home on confirmed exit and only pops app from Home',
      (tester) async {
    await setViewport(tester, const Size(360, 640));
    final keyPool = XfKeyPool();
    final evaluator = CelstEvaluator(keyPool);
    final paperRepo = _EmptyPaperRepository();
    final config = _buildConfig();
    final record = _buildRecord(config.paper.id, config.paper.title);

    var route = _HarnessRoute.home;
    late void Function(VoidCallback fn) hostSetState;

    await tester.pumpWidget(
      MaterialApp(
        theme: CelstColors.theme(),
        home: StatefulBuilder(
          builder: (context, setState) {
            hostSetState = setState;
            return switch (route) {
              _HarnessRoute.home => HomeScreen(
                  keyPool: keyPool,
                  paperRepository: paperRepo,
                  onEnterSoundCheck: (_) => setState(() => route = _HarnessRoute.soundCheck),
                ),
              _HarnessRoute.soundCheck => SoundCheckScreen(
                  onConfirmed: (_, __) => setState(() => route = _HarnessRoute.exam),
                  onBack: () => setState(() => route = _HarnessRoute.home),
                ),
              _HarnessRoute.exam => ExamFlowScreen(
                  config: config,
                  evaluator: evaluator,
                  onFinished: (_) => setState(() => route = _HarnessRoute.report),
                  onExit: () => setState(() => route = _HarnessRoute.home),
                  initialStage: ExamInitialStage.partA,
                ),
              _HarnessRoute.report => ScoreReportScreen(
                  paper: config.paper,
                  record: record,
                  volume: 1.0,
                  onRetry: () => setState(() => route = _HarnessRoute.exam),
                  onHome: () => setState(() => route = _HarnessRoute.home),
                ),
            };
          },
        ),
      ),
    );
    await tester.pump();

    // Home -> SoundCheck -> Back -> Cancel stays -> Back -> Confirm -> Home
    hostSetState(() => route = _HarnessRoute.soundCheck);
    await tester.pump();
    expect(find.text('试音'), findsOneWidget);

    await _sendSystemBack(tester);
    expect(find.text('退出考试？'), findsOneWidget);
    expect(route, _HarnessRoute.soundCheck);
    await tester.tap(find.text('继续考试'));
    await _pumpFrames(tester);
    expect(route, _HarnessRoute.soundCheck);
    expect(systemPopCount, 0);

    await _sendSystemBack(tester);
    expect(find.text('退出考试？'), findsOneWidget);
    await tester.tap(find.text('退出考试'));
    await _pumpFrames(tester);
    expect(route, _HarnessRoute.home);
    expect(find.text('进入考试'), findsOneWidget);
    expect(find.text('首页'), findsOneWidget);
    expect(systemPopCount, 0);

    // Home -> SoundCheck -> Exam
    hostSetState(() => route = _HarnessRoute.soundCheck);
    await tester.pump();
    hostSetState(() => route = _HarnessRoute.exam);
    await tester.pump();
    expect(find.text('Part A 模仿朗读'), findsOneWidget);

    // Exam -> Back -> Cancel -> stays in Exam
    await _sendSystemBack(tester);
    expect(find.text('退出考试？'), findsOneWidget);
    await tester.tap(find.text('继续考试'));
    await _pumpFrames(tester);
    expect(route, _HarnessRoute.exam);
    expect(systemPopCount, 0);

    // Exam -> Back -> Confirm -> returns to Home
    await _sendSystemBack(tester);
    expect(find.text('退出考试？'), findsOneWidget);
    await tester.tap(find.text('退出考试'));
    await _pumpFrames(tester);
    expect(route, _HarnessRoute.home);
    expect(find.text('进入考试'), findsOneWidget);
    expect(find.text('首页'), findsOneWidget);
    expect(systemPopCount, 0);

    // Non-Home tab -> Back returns to Home without exiting
    await tester.tap(find.text('历史成绩'));
    await _pumpFrames(tester);
    await _sendSystemBack(tester);
    expect(find.text('进入考试'), findsOneWidget);
    expect(systemPopCount, 0);

    // From Home, first Back prompts double-back exit, second Back exits
    await _sendSystemBack(tester);
    expect(find.text('再按一次退出应用'), findsOneWidget);
    expect(systemPopCount, 0);

    await _sendSystemBack(tester);
    expect(systemPopCount, 1);
  });
}
