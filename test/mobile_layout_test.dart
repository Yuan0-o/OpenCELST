import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:opencelst/core/auth/xf_key_pool.dart';
import 'package:opencelst/core/models/celst_paper.dart';
import 'package:opencelst/core/models/exam_result.dart';
import 'package:opencelst/core/papers/paper_repository.dart';
import 'package:opencelst/core/xfyun/celst_evaluator.dart';
import 'package:opencelst/ui/screens/exam_flow_screen.dart';
import 'package:opencelst/ui/screens/login_test_screen.dart';
import 'package:opencelst/ui/screens/score_report_screen.dart';
import 'package:opencelst/ui/theme/celst_theme.dart';

void main() {
  Future<void> setPhoneViewport(WidgetTester tester) async {
    tester.view.physicalSize = const Size(360, 640);
    tester.view.devicePixelRatio = 1.0;
    addTearDown(() {
      tester.view.resetPhysicalSize();
      tester.view.resetDevicePixelRatio();
    });
  }

  testWidgets('LoginTestScreen renders cleanly at 360x640 with zero overflow',
      (tester) async {
    await setPhoneViewport(tester);
    await tester.pumpWidget(
      MaterialApp(
        theme: CelstColors.theme(),
        home: LoginTestScreen(
          keyPool: XfKeyPool(),
          paperRepository: PaperRepository(),
          onStartExam: (_) {},
        ),
      ),
    );
    await tester.pump();
    expect(tester.takeException(), isNull);
    expect(find.text('开始模拟考试'), findsOneWidget);
    expect(find.text('AI 一键生成新卷'), findsOneWidget);
    expect(find.text('电平表'), findsOneWidget);
  });

  testWidgets('AI generate dialog shows 3 Gaokao difficulty choices at 360x640',
      (tester) async {
    await setPhoneViewport(tester);
    await tester.pumpWidget(
      MaterialApp(
        theme: CelstColors.theme(),
        home: LoginTestScreen(
          keyPool: XfKeyPool(),
          paperRepository: PaperRepository(),
          onStartExam: (_) {},
        ),
      ),
    );
    await tester.pump();
    await tester.tap(find.text('AI 一键生成新卷'));
    await tester.pumpAndSettle();

    expect(tester.takeException(), isNull);
    expect(find.text('基础巩固'), findsOneWidget);
    expect(find.text('高考标准'), findsOneWidget);
    expect(find.text('拔高冲刺'), findsOneWidget);

    await tester.tap(find.text('拔高冲刺'));
    await tester.pump();
    expect(tester.takeException(), isNull);
  });

  testWidgets('Part C fits ALL info simultaneously inside 360x640 without scrolling',
      (tester) async {
    await setPhoneViewport(tester);
    final paper = CelstPaper.demoPaper();
    final cfg = ExamStartConfig(
      candidateNo: '20260001',
      candidateName: 'Test',
      practiceMode: true,
      volume: 1.0,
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

    expect(find.text('故事梗概'), findsOneWidget);
    expect(tester.takeException(), isNull);

    final synopsisRect = tester.getRect(find.text(paper.partC.storyHintZh));
    expect(synopsisRect.top, greaterThanOrEqualTo(0));
    expect(synopsisRect.bottom, lessThanOrEqualTo(640));

    final kwTitleRect = tester.getRect(find.textContaining('关键词提示'));
    expect(kwTitleRect.bottom, lessThanOrEqualTo(640));

    // Confirm bottom timer is simultaneously visible on screen
    final footerRect = tester.getRect(find.text('听故事'));
    expect(footerRect.bottom, lessThanOrEqualTo(640));
  });

  testWidgets('ScoreReportScreen renders cleanly at 360x640 with zero overflow',
      (tester) async {
    await setPhoneViewport(tester);
    final paper = CelstPaper.demoPaper();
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
        isDemoScore: true,
        words: [
          WordEvalResult(word: 'Tea', score: 92),
          WordEvalResult(word: 'history', score: 54, ipaHint: 'HIS-tuh-ree', phonemeNote: '首音偏弱'),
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
  });
}
