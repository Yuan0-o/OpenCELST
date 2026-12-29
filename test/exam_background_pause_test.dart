import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:opencelst/core/auth/xf_key_pool.dart';
import 'package:opencelst/core/xfyun/celst_evaluator.dart';
import 'package:opencelst/ui/screens/exam_flow_screen.dart';
import 'package:opencelst/ui/screens/home_screen.dart';
import 'package:opencelst/ui/theme/celst_theme.dart';

import 'test_fixtures.dart';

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
  await tester.pump();
  await tester.pump(const Duration(milliseconds: 300));
}

/// Walks Flutter's legal `AppLifecycleState` transition graph so debug-mode
/// assertions inside `AppLifecycleListener` are always satisfied.
void _transitionLifecycle(
  WidgetTester tester,
  List<AppLifecycleState> sequence,
) {
  for (final state in sequence) {
    tester.binding.handleAppLifecycleStateChanged(state);
  }
}

void _resetLifecycleToResumed(WidgetTester tester) {
  switch (tester.binding.lifecycleState) {
    case null:
    case AppLifecycleState.resumed:
      return;
    case AppLifecycleState.inactive:
    case AppLifecycleState.detached:
      _transitionLifecycle(tester, [AppLifecycleState.resumed]);
    case AppLifecycleState.hidden:
      _transitionLifecycle(
        tester,
        [AppLifecycleState.inactive, AppLifecycleState.resumed],
      );
    case AppLifecycleState.paused:
      _transitionLifecycle(
        tester,
        [
          AppLifecycleState.hidden,
          AppLifecycleState.inactive,
          AppLifecycleState.resumed,
        ],
      );
  }
}

ExamStartConfig _buildConfig({bool strictExamMode = false}) {
  return ExamStartConfig(
    candidateNo: '20260001',
    candidateName: '考生',
    practiceMode: !strictExamMode,
    strictExamMode: strictExamMode,
    volume: 1.0,
    recordVolume: 0.7,
    paper: buildTestPaper(),
  );
}

void main() {
  Future<void> setViewport(WidgetTester tester, Size size) async {
    _resetLifecycleToResumed(tester);
    tester.view.physicalSize = size;
    tester.view.devicePixelRatio = 1.0;
    addTearDown(() {
      _resetLifecycleToResumed(tester);
      tester.view.resetPhysicalSize();
      tester.view.resetDevicePixelRatio();
    });
  }

  testWidgets(
      'Practice mode auto-pauses on inactive, prompts resume, continues, and exits',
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
          initialStage: ExamInitialStage.partC,
        ),
      ),
    );
    await tester.pump();

    expect(find.byIcon(Icons.pause_rounded), findsOneWidget);
    expect(find.text('已暂停'), findsNothing);
    expect(find.text('00:15'), findsOneWidget);

    // Switch away (e.g. desktop Alt+Tab / inactive)
    _transitionLifecycle(tester, [AppLifecycleState.inactive]);
    await tester.pump();
    expect(find.text('已暂停'), findsWidgets);
    expect(find.byIcon(Icons.play_arrow_rounded), findsOneWidget);
    expect(find.byType(AlertDialog), findsNothing);

    // Countdown stays frozen while paused
    await tester.pump(const Duration(seconds: 3));
    expect(find.text('00:15'), findsOneWidget);
    expect(find.text('已暂停'), findsWidgets);

    // Return to exam -> resume confirmation dialog opens
    _transitionLifecycle(tester, [AppLifecycleState.resumed]);
    await _pumpFrames(tester);
    expect(find.byType(AlertDialog), findsOneWidget);
    expect(find.text('考试已暂停'), findsOneWidget);
    expect(find.text('继续考试'), findsOneWidget);
    expect(find.text('退出考试'), findsOneWidget);

    // Continue exam
    await tester.tap(find.text('继续考试'));
    await _pumpFrames(tester);
    expect(find.byType(AlertDialog), findsNothing);
    expect(find.text('已暂停'), findsNothing);
    expect(find.byIcon(Icons.pause_rounded), findsOneWidget);
    expect(exitCalls, 0);

    // Second switch (mobile inactive -> hidden -> paused -> hidden -> inactive -> resumed) and exit
    _transitionLifecycle(tester, [
      AppLifecycleState.inactive,
      AppLifecycleState.hidden,
      AppLifecycleState.paused,
    ]);
    await tester.pump();
    expect(find.text('已暂停'), findsWidgets);
    _transitionLifecycle(tester, [
      AppLifecycleState.hidden,
      AppLifecycleState.inactive,
      AppLifecycleState.resumed,
    ]);
    await _pumpFrames(tester);
    expect(find.byType(AlertDialog), findsOneWidget);
    expect(find.text('考试已暂停'), findsOneWidget);

    await tester.tap(find.text('退出考试'));
    await _pumpFrames(tester);
    expect(exitCalls, 1);
  });

  testWidgets(
      'Strict exam mode hides manual pause button yet auto-pauses and prompts resume',
      (tester) async {
    await setViewport(tester, const Size(360, 640));
    var exitCalls = 0;
    await tester.pumpWidget(
      MaterialApp(
        theme: CelstColors.theme(),
        home: ExamFlowScreen(
          config: _buildConfig(strictExamMode: true),
          evaluator: CelstEvaluator(XfKeyPool()),
          onFinished: (_) {},
          onExit: () => exitCalls += 1,
          initialStage: ExamInitialStage.partC,
        ),
      ),
    );
    await tester.pump();

    expect(find.byIcon(Icons.pause_rounded), findsNothing);
    expect(find.byIcon(Icons.play_arrow_rounded), findsNothing);
    expect(find.text('已暂停'), findsNothing);

    _transitionLifecycle(tester, [AppLifecycleState.inactive]);
    await tester.pump();
    expect(find.text('已暂停'), findsWidgets);
    expect(find.byIcon(Icons.pause_rounded), findsNothing);
    expect(find.byIcon(Icons.play_arrow_rounded), findsNothing);

    _transitionLifecycle(tester, [AppLifecycleState.resumed]);
    await _pumpFrames(tester);
    expect(find.byType(AlertDialog), findsOneWidget);
    expect(find.text('考试已暂停'), findsOneWidget);

    await tester.tap(find.text('继续考试'));
    await _pumpFrames(tester);
    expect(find.byType(AlertDialog), findsNothing);
    expect(find.text('已暂停'), findsNothing);
    expect(exitCalls, 0);

    _transitionLifecycle(tester, [
      AppLifecycleState.inactive,
      AppLifecycleState.hidden,
    ]);
    await tester.pump();
    expect(find.text('已暂停'), findsWidgets);
    _transitionLifecycle(tester, [
      AppLifecycleState.inactive,
      AppLifecycleState.resumed,
    ]);
    await _pumpFrames(tester);
    expect(find.byType(AlertDialog), findsOneWidget);
    await tester.tap(find.text('退出考试'));
    await _pumpFrames(tester);
    expect(exitCalls, 1);
  });

  testWidgets(
      'Multiple background transitions open only one resume dialog even across re-backgrounding',
      (tester) async {
    await setViewport(tester, const Size(360, 640));
    await tester.pumpWidget(
      MaterialApp(
        theme: CelstColors.theme(),
        home: ExamFlowScreen(
          config: _buildConfig(),
          evaluator: CelstEvaluator(XfKeyPool()),
          onFinished: (_) {},
          onExit: () {},
          initialStage: ExamInitialStage.partC,
        ),
      ),
    );
    await tester.pump();

    _transitionLifecycle(tester, [
      AppLifecycleState.inactive,
      AppLifecycleState.hidden,
      AppLifecycleState.paused,
    ]);
    await tester.pump();

    _transitionLifecycle(tester, [
      AppLifecycleState.hidden,
      AppLifecycleState.inactive,
      AppLifecycleState.resumed,
    ]);
    await _pumpFrames(tester);
    expect(find.byType(AlertDialog), findsOneWidget);
    expect(find.text('考试已暂停'), findsOneWidget);

    // Leave again while dialog is already open and come back
    _transitionLifecycle(tester, [
      AppLifecycleState.inactive,
      AppLifecycleState.hidden,
      AppLifecycleState.paused,
    ]);
    await tester.pump();
    _transitionLifecycle(tester, [
      AppLifecycleState.hidden,
      AppLifecycleState.inactive,
      AppLifecycleState.resumed,
    ]);
    await _pumpFrames(tester);
    expect(find.byType(AlertDialog), findsOneWidget);
    expect(find.text('考试已暂停'), findsOneWidget);
  });

  testWidgets('System back does not dismiss resume-after-pause dialog',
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
          initialStage: ExamInitialStage.partC,
        ),
      ),
    );
    await tester.pump();

    _transitionLifecycle(tester, [
      AppLifecycleState.inactive,
      AppLifecycleState.hidden,
      AppLifecycleState.paused,
    ]);
    await tester.pump();
    _transitionLifecycle(tester, [
      AppLifecycleState.hidden,
      AppLifecycleState.inactive,
      AppLifecycleState.resumed,
    ]);
    await _pumpFrames(tester);
    expect(find.text('考试已暂停'), findsOneWidget);

    await _sendSystemBack(tester);
    expect(find.text('考试已暂停'), findsOneWidget);
    expect(find.byType(AlertDialog), findsOneWidget);
    expect(exitCalls, 0);

    await tester.tap(find.text('继续考试'));
    await _pumpFrames(tester);
    expect(find.text('考试已暂停'), findsNothing);
    expect(exitCalls, 0);
  });

  testWidgets(
      'Backgrounding while exit confirm dialog is open does not stack resume dialog',
      (tester) async {
    await setViewport(tester, const Size(360, 640));
    await tester.pumpWidget(
      MaterialApp(
        theme: CelstColors.theme(),
        home: ExamFlowScreen(
          config: _buildConfig(),
          evaluator: CelstEvaluator(XfKeyPool()),
          onFinished: (_) {},
          onExit: () {},
          initialStage: ExamInitialStage.partC,
        ),
      ),
    );
    await tester.pump();

    await _sendSystemBack(tester);
    expect(find.text('退出考试？'), findsOneWidget);
    expect(find.byType(AlertDialog), findsOneWidget);

    _transitionLifecycle(tester, [
      AppLifecycleState.inactive,
      AppLifecycleState.hidden,
      AppLifecycleState.paused,
    ]);
    await tester.pump();
    _transitionLifecycle(tester, [
      AppLifecycleState.hidden,
      AppLifecycleState.inactive,
      AppLifecycleState.resumed,
    ]);
    await _pumpFrames(tester);

    expect(find.byType(AlertDialog), findsOneWidget);
    expect(find.text('退出考试？'), findsOneWidget);
    expect(find.text('考试已暂停'), findsNothing);

    await tester.tap(find.text('继续考试'));
    await _pumpFrames(tester);
    expect(find.byType(AlertDialog), findsNothing);
    expect(find.text('已暂停'), findsNothing);
  });
}
