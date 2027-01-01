import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:opencelst/core/audio/boosted_audio_player.dart';
import 'package:opencelst/core/audio/dual_track_recorder.dart';
import 'package:opencelst/core/audio/pcm_wav_utils.dart';
import 'package:opencelst/core/auth/xf_key_pool.dart';
import 'package:opencelst/core/xfyun/celst_evaluator.dart';
import 'package:opencelst/ui/screens/exam_flow_screen.dart';
import 'package:opencelst/ui/screens/home_screen.dart';
import 'package:opencelst/ui/screens/sound_check_screen.dart';
import 'package:opencelst/ui/theme/celst_theme.dart';
import 'package:opencelst/ui/widgets/youtube_embed_view.dart';

import 'test_fixtures.dart';

class _FakeSoundCheckPlayer extends BoostedAudioPlayer {
  final StreamController<void> _ctrl = StreamController<void>.broadcast();
  int playBytesCalls = 0;
  int pauseCalls = 0;
  int resumeCalls = 0;
  int stopCalls = 0;

  @override
  Stream<void> get onPlayerComplete => _ctrl.stream;

  @override
  Future<void> setVolume(double v) async {}

  @override
  Future<void> setPlaybackRate(double rate) async {}

  @override
  Future<Duration?> playBytes(Uint8List bytes, {required String mimeType}) async {
    playBytesCalls += 1;
    return const Duration(seconds: 9);
  }

  @override
  Future<void> pause() async {
    pauseCalls += 1;
  }

  @override
  Future<void> resume() async {
    resumeCalls += 1;
  }

  @override
  Future<void> stop() async {
    stopCalls += 1;
  }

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

class _FakeSoundCheckRecorder extends DualTrackRecorder {
  int startCalls = 0;
  int pauseCalls = 0;
  int resumeCalls = 0;
  int stopCalls = 0;
  bool _recording = false;
  bool _paused = false;

  @override
  bool get isRecording => _recording;

  @override
  bool get isPaused => _paused;

  @override
  Future<bool> start() async {
    startCalls += 1;
    _recording = true;
    _paused = false;
    return true;
  }

  @override
  Future<void> pause() async {
    if (!_recording || _paused) return;
    _paused = true;
    pauseCalls += 1;
  }

  @override
  Future<void> resume() async {
    if (!_recording || !_paused) return;
    _paused = false;
    resumeCalls += 1;
  }

  @override
  Future<RecordedAudio> stop() async {
    if (!_recording) {
      _paused = false;
      return RecordedAudio(
        pcmBytes: Uint8List(0),
        wavBytes: wrapPcm16kMonoAsWav(Uint8List(0)),
        durationMs: 0,
      );
    }
    _recording = false;
    _paused = false;
    stopCalls += 1;
    final pcm = Uint8List(100);
    return RecordedAudio(
      pcmBytes: pcm,
      wavBytes: wrapPcm16kMonoAsWav(pcm),
      durationMs: 1200,
    );
  }
}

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

/// Brief focus loss, well inside the product's 2.5s transient grace.
const kBriefInactive = Duration(seconds: 1);

/// Sustained focus loss, past the product's 2.5s transient grace.
const kPastGrace = Duration(milliseconds: 2600);

/// Current countdown `mm:ss` texts on screen. The product countdown runs
/// on the real clock (`DateTime.now()`), which `tester.pump` fake time
/// does not advance, so tests must not assert precise seconds after fake
/// pumps; compare sets / use real delays instead.
Set<String> countdownTexts(WidgetTester tester) => tester
    .widgetList<Text>(find.byType(Text))
    .map((t) => t.data)
    .whereType<String>()
    .where((s) => RegExp(r'^\d\d:\d\d$').hasMatch(s))
    .toSet();

int _countdownSeconds(Set<String> texts) => texts
    .map((s) => int.parse(s.substring(0, 2)) * 60 + int.parse(s.substring(3)))
    .reduce((a, b) => a < b ? a : b);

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
      'Practice mode ignores brief inactive, auto-pauses on sustained inactive, prompts resume, continues, and exits',
      (tester) async {
    await setViewport(tester, const Size(360, 640));
    var exitCalls = 0;
    final fakePlayer = _FakeSoundCheckPlayer();
    final fakeRecorder = _FakeSoundCheckRecorder();
    addTearDown(fakePlayer.dispose);
    addTearDown(fakeRecorder.dispose);
    await tester.pumpWidget(
      MaterialApp(
        theme: CelstColors.theme(),
        home: ExamFlowScreen(
          config: _buildConfig(),
          evaluator: CelstEvaluator(XfKeyPool()),
          onFinished: (_) {},
          onExit: () => exitCalls += 1,
          initialStage: ExamInitialStage.partC,
          audioPlayer: fakePlayer,
          recorder: fakeRecorder,
        ),
      ),
    );
    await tester.pump();

    expect(find.byIcon(Icons.pause_rounded), findsOneWidget);
    expect(find.text('已暂停'), findsNothing);
    expect(find.text('00:15'), findsOneWidget);

    // Brief focus loss (closing a desktop ad popup, pulling down the
    // notification shade): inactive for 1s must NOT pause the exam.
    _transitionLifecycle(tester, [AppLifecycleState.inactive]);
    await tester.pump(kBriefInactive);
    expect(find.text('已暂停'), findsNothing);
    expect(find.byIcon(Icons.pause_rounded), findsOneWidget);

    // Focus returns within the grace period: no dialog, no pause.
    _transitionLifecycle(tester, [AppLifecycleState.resumed]);
    await _pumpFrames(tester);
    expect(find.byType(AlertDialog), findsNothing);
    expect(find.text('已暂停'), findsNothing);

    // Sustained inactive (genuine switch-away): auto-pause once the
    // grace period expires, freezing the countdown where it was.
    _transitionLifecycle(tester, [AppLifecycleState.inactive]);
    await tester.pump(kPastGrace);
    expect(find.text('已暂停'), findsWidgets);
    expect(find.byIcon(Icons.play_arrow_rounded), findsOneWidget);
    expect(find.byType(AlertDialog), findsNothing);
    final frozenTexts = countdownTexts(tester);
    expect(frozenTexts, isNotEmpty);

    // Countdown stays frozen while paused (never restarted from head)
    await tester.pump(const Duration(seconds: 3));
    expect(countdownTexts(tester), frozenTexts);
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
    // Frames are disabled while hidden/paused, so the tree is stale
    // there; paused UI is asserted after returning to resumed below.
    _transitionLifecycle(tester, [
      AppLifecycleState.hidden,
      AppLifecycleState.inactive,
      AppLifecycleState.resumed,
    ]);
    await _pumpFrames(tester);
    expect(find.byType(AlertDialog), findsOneWidget);
    expect(find.text('考试已暂停'), findsOneWidget);
    expect(find.text('已暂停'), findsWidgets);

    await tester.tap(find.text('退出考试'));
    await _pumpFrames(tester);
    expect(exitCalls, 1);
  });

  testWidgets(
      'Strict exam mode hides manual pause button yet auto-pauses and prompts resume',
      (tester) async {
    await setViewport(tester, const Size(360, 640));
    var exitCalls = 0;
    final fakePlayer = _FakeSoundCheckPlayer();
    final fakeRecorder = _FakeSoundCheckRecorder();
    addTearDown(fakePlayer.dispose);
    addTearDown(fakeRecorder.dispose);
    await tester.pumpWidget(
      MaterialApp(
        theme: CelstColors.theme(),
        home: ExamFlowScreen(
          config: _buildConfig(strictExamMode: true),
          evaluator: CelstEvaluator(XfKeyPool()),
          onFinished: (_) {},
          onExit: () => exitCalls += 1,
          initialStage: ExamInitialStage.partC,
          audioPlayer: fakePlayer,
          recorder: fakeRecorder,
        ),
      ),
    );
    await tester.pump();

    expect(find.byIcon(Icons.pause_rounded), findsNothing);
    expect(find.byIcon(Icons.play_arrow_rounded), findsNothing);
    expect(find.text('已暂停'), findsNothing);

    // Brief inactive does not pause even in strict mode.
    _transitionLifecycle(tester, [AppLifecycleState.inactive]);
    await tester.pump(kBriefInactive);
    expect(find.text('已暂停'), findsNothing);
    _transitionLifecycle(tester, [AppLifecycleState.resumed]);
    await _pumpFrames(tester);
    expect(find.byType(AlertDialog), findsNothing);
    expect(find.text('已暂停'), findsNothing);

    // Real backgrounding (hidden) pauses immediately.
    _transitionLifecycle(tester, [
      AppLifecycleState.inactive,
      AppLifecycleState.hidden,
    ]);
    await tester.pump();
    // Frames are disabled while hidden/paused, so the tree is stale
    // there; paused UI is asserted after returning to resumed below.
    _transitionLifecycle(tester, [
      AppLifecycleState.inactive,
      AppLifecycleState.resumed,
    ]);
    await _pumpFrames(tester);
    expect(find.byType(AlertDialog), findsOneWidget);
    expect(find.text('考试已暂停'), findsOneWidget);
    expect(find.text('已暂停'), findsWidgets);
    expect(find.byIcon(Icons.pause_rounded), findsNothing);
    expect(find.byIcon(Icons.play_arrow_rounded), findsNothing);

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
    // Frames are disabled while hidden/paused, so the tree is stale
    // there; paused UI is asserted after returning to resumed below.
    _transitionLifecycle(tester, [
      AppLifecycleState.inactive,
      AppLifecycleState.resumed,
    ]);
    await _pumpFrames(tester);
    expect(find.byType(AlertDialog), findsOneWidget);
    expect(find.text('已暂停'), findsWidgets);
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

  testWidgets(
      'ExamFlowScreen starting while already hidden/paused starts paused and prompts resume',
      (tester) async {
    await setViewport(tester, const Size(360, 640));
    _transitionLifecycle(tester, [
      AppLifecycleState.inactive,
      AppLifecycleState.hidden,
      AppLifecycleState.paused,
    ]);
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

    expect(find.text('已暂停'), findsWidgets);
    expect(find.text('00:15'), findsOneWidget);

    await tester.pump(const Duration(seconds: 3));
    expect(find.text('00:15'), findsOneWidget);

    _transitionLifecycle(tester, [
      AppLifecycleState.hidden,
      AppLifecycleState.inactive,
      AppLifecycleState.resumed,
    ]);
    await _pumpFrames(tester);
    expect(find.byType(AlertDialog), findsOneWidget);
    expect(find.text('考试已暂停'), findsOneWidget);

    await tester.tap(find.text('继续考试'));
    await _pumpFrames(tester);
    expect(find.byType(AlertDialog), findsNothing);
    expect(find.text('已暂停'), findsNothing);
  });

  testWidgets(
      'Resume after background pause is single-flight and continues the original progress',
      (tester) async {
    await setViewport(tester, const Size(360, 640));
    final fakePlayer = _FakeSoundCheckPlayer();
    final fakeRecorder = _FakeSoundCheckRecorder();
    addTearDown(fakePlayer.dispose);
    addTearDown(fakeRecorder.dispose);
    await tester.pumpWidget(
      MaterialApp(
        theme: CelstColors.theme(),
        home: ExamFlowScreen(
          config: _buildConfig(),
          evaluator: CelstEvaluator(XfKeyPool()),
          onFinished: (_) {},
          onExit: () {},
          initialStage: ExamInitialStage.partC,
          audioPlayer: fakePlayer,
          recorder: fakeRecorder,
        ),
      ),
    );
    await tester.pump();
    expect(find.text('00:15'), findsOneWidget);

    // Let the original progress advance, then really background the exam.
    // The countdown runs on the real clock, so fake pumps cannot move it;
    // wait real time, then pump so the timer tick observes the delta.
    await tester
        .runAsync(() => Future.delayed(const Duration(milliseconds: 1200)));
    await tester.pump(const Duration(milliseconds: 100));
    final before = countdownTexts(tester);
    expect(before, isNotEmpty);
    expect(before, isNot(contains('00:15')));
    _transitionLifecycle(tester, [
      AppLifecycleState.inactive,
      AppLifecycleState.hidden,
      AppLifecycleState.paused,
    ]);
    await tester.pump();
    // Frames are disabled while hidden/paused, so the tree is stale
    // there; paused UI is asserted after returning to resumed below.
    expect(fakePlayer.pauseCalls, 1);
    expect(fakePlayer.resumeCalls, 0);

    // Return and continue: exactly one resume, progress continues from
    // where it paused instead of restarting from the head, no new audio.
    _transitionLifecycle(tester, [
      AppLifecycleState.hidden,
      AppLifecycleState.inactive,
      AppLifecycleState.resumed,
    ]);
    await _pumpFrames(tester);
    expect(find.text('考试已暂停'), findsOneWidget);
    expect(find.text('已暂停'), findsWidgets);
    await tester.tap(find.text('继续考试'));
    await _pumpFrames(tester);
    expect(find.byType(AlertDialog), findsNothing);
    expect(find.text('已暂停'), findsNothing);
    expect(fakePlayer.resumeCalls, 1);
    expect(fakePlayer.playBytesCalls, 0);
    expect(find.text('00:15'), findsNothing);

    final afterResume = countdownTexts(tester);
    expect(afterResume, isNotEmpty);
    await tester
        .runAsync(() => Future.delayed(const Duration(milliseconds: 1100)));
    await tester.pump(const Duration(milliseconds: 100));
    final later = countdownTexts(tester);
    expect(later, isNot(contains('00:15')));
    expect(
      _countdownSeconds(later),
      lessThan(_countdownSeconds(afterResume)),
    );
    expect(fakePlayer.resumeCalls, 1);
    expect(fakePlayer.pauseCalls, 1);
  });

  testWidgets(
      'YouTubeEmbedView pauses and resumes synchronously via pauseListenable without parent rebuild',
      (tester) async {
    final pauseNotifier = ValueNotifier<bool>(false);
    addTearDown(pauseNotifier.dispose);
    final positions = <int>[];
    var completed = 0;

    await tester.pumpWidget(
      MaterialApp(
        home: Scaffold(
          body: YouTubeEmbedView(
            embedUrl: 'https://www.youtube-nocookie.com/embed/dQw4w9WgXcQ',
            startMs: 0,
            endMs: 5000,
            playing: true,
            pauseListenable: pauseNotifier,
            onPositionMs: positions.add,
            onCompleted: () => completed += 1,
          ),
        ),
      ),
    );
    await tester.pump(const Duration(milliseconds: 250));
    expect(positions, isNotEmpty);

    // Pause synchronously via ValueNotifier without rebuilding parent.
    pauseNotifier.value = true;
    final frozenCount = positions.length;
    await tester.pump(const Duration(milliseconds: 500));
    expect(positions.length, frozenCount);
    expect(completed, 0);

    // Resume synchronously via ValueNotifier.
    pauseNotifier.value = false;
    await tester.pump(const Duration(milliseconds: 300));
    expect(positions.length, greaterThan(frozenCount));
  });

  testWidgets(
      'SoundCheckScreen auto-pauses during preparing, listening, recording, and playback',
      (tester) async {
    await setViewport(tester, const Size(390, 844));
    final fakePlayer = _FakeSoundCheckPlayer();
    final fakeRecorder = _FakeSoundCheckRecorder();
    addTearDown(fakePlayer.dispose);
    addTearDown(fakeRecorder.dispose);
    var backCalls = 0;

    await tester.pumpWidget(
      MaterialApp(
        theme: CelstColors.theme(),
        home: SoundCheckScreen(
          audioPlayer: fakePlayer,
          recorder: fakeRecorder,
          initialSampleBytes: Uint8List.fromList([1, 2, 3, 4]),
          onConfirmed: (_, __) {},
          onBack: () => backCalls += 1,
        ),
      ),
    );
    await tester.pump();

    // 1. Preparing phase: auto-pause freezes 1.5s auto-play delay
    _transitionLifecycle(tester, [AppLifecycleState.inactive]);
    await tester.pump();
    expect(find.text('已暂停'), findsOneWidget);
    await tester.pump(const Duration(seconds: 3));
    expect(fakePlayer.playBytesCalls, 0);

    _transitionLifecycle(tester, [AppLifecycleState.resumed]);
    await _pumpFrames(tester);
    expect(find.text('考试已暂停'), findsOneWidget);
    await tester.tap(find.text('继续考试'));
    await _pumpFrames(tester);
    expect(find.text('已暂停'), findsNothing);

    await tester.pump(const Duration(milliseconds: 1600));
    await tester.pump();
    expect(fakePlayer.playBytesCalls, 1);
    expect(find.text('正在播放试音音频'), findsOneWidget);

    // 2. Listening phase: auto-pause pauses player and freezes fallback timer
    _transitionLifecycle(tester, [
      AppLifecycleState.inactive,
      AppLifecycleState.hidden,
      AppLifecycleState.paused,
    ]);
    await tester.pump();
    expect(fakePlayer.pauseCalls, 1);
    expect(find.text('已暂停'), findsOneWidget);

    await tester.pump(const Duration(seconds: 16));
    expect(find.text('已暂停'), findsOneWidget);

    _transitionLifecycle(tester, [
      AppLifecycleState.hidden,
      AppLifecycleState.inactive,
      AppLifecycleState.resumed,
    ]);
    await _pumpFrames(tester);
    expect(find.text('考试已暂停'), findsOneWidget);
    await tester.tap(find.text('继续考试'));
    await _pumpFrames(tester);
    expect(fakePlayer.resumeCalls, 1);
    expect(find.text('正在播放试音音频'), findsOneWidget);

    fakePlayer.emitComplete();
    await tester.pump();
    expect(find.text('播放完毕'), findsOneWidget);

    // 3. Recording phase: auto-pause pauses recorder and freezes countdown
    await tester.tap(
      find.ancestor(
        of: find.text('开始录音'),
        matching: find.bySubtype<ElevatedButton>(),
      ),
    );
    await tester.pump();
    expect(fakeRecorder.startCalls, 1);
    expect(find.text('正在录音'), findsOneWidget);

    _transitionLifecycle(tester, [AppLifecycleState.inactive]);
    await tester.pump();
    expect(fakeRecorder.pauseCalls, 1);
    expect(find.text('已暂停'), findsOneWidget);

    await tester.pump(const Duration(seconds: 12));
    expect(find.text('已暂停'), findsOneWidget);

    _transitionLifecycle(tester, [AppLifecycleState.resumed]);
    await _pumpFrames(tester);
    expect(find.text('考试已暂停'), findsOneWidget);
    await tester.tap(find.text('继续考试'));
    await _pumpFrames(tester);
    expect(fakeRecorder.resumeCalls, 1);
    expect(find.text('正在录音'), findsOneWidget);

    // Finish recording and verify playback auto-pause + exit
    await tester.pump(const Duration(seconds: 11));
    await tester.pump();
    expect(find.text('录音已完成'), findsOneWidget);

    await tester.tap(find.widgetWithText(OutlinedButton, '听回放'));
    await tester.pump();
    expect(fakePlayer.playBytesCalls, 2);
    expect(find.text('正在回放录音'), findsOneWidget);

    final pauseBeforePlayback = fakePlayer.pauseCalls;
    _transitionLifecycle(tester, [
      AppLifecycleState.inactive,
      AppLifecycleState.hidden,
    ]);
    await tester.pump();
    expect(fakePlayer.pauseCalls, pauseBeforePlayback + 1);
    expect(find.text('已暂停'), findsOneWidget);

    _transitionLifecycle(tester, [
      AppLifecycleState.inactive,
      AppLifecycleState.resumed,
    ]);
    await _pumpFrames(tester);
    expect(find.text('考试已暂停'), findsOneWidget);
    await tester.tap(find.text('退出考试'));
    await _pumpFrames(tester);
    expect(backCalls, 1);
  });

  testWidgets(
      'SoundCheckScreen system back cannot dismiss resume dialog and exit dialog does not stack',
      (tester) async {
    await setViewport(tester, const Size(390, 844));
    final fakePlayer = _FakeSoundCheckPlayer();
    addTearDown(fakePlayer.dispose);
    var backCalls = 0;

    await tester.pumpWidget(
      MaterialApp(
        theme: CelstColors.theme(),
        home: SoundCheckScreen(
          audioPlayer: fakePlayer,
          initialSampleBytes: Uint8List.fromList([1, 2, 3, 4]),
          onConfirmed: (_, __) {},
          onBack: () => backCalls += 1,
        ),
      ),
    );
    await tester.pump();

    _transitionLifecycle(tester, [AppLifecycleState.inactive]);
    await tester.pump();
    _transitionLifecycle(tester, [AppLifecycleState.resumed]);
    await _pumpFrames(tester);
    expect(find.text('考试已暂停'), findsOneWidget);

    await _sendSystemBack(tester);
    expect(find.text('考试已暂停'), findsOneWidget);
    expect(find.byType(AlertDialog), findsOneWidget);
    expect(backCalls, 0);

    await tester.tap(find.text('继续考试'));
    await _pumpFrames(tester);
    expect(find.byType(AlertDialog), findsNothing);
    expect(find.text('已暂停'), findsNothing);

    await _sendSystemBack(tester);
    expect(find.text('退出考试？'), findsOneWidget);
    _transitionLifecycle(tester, [
      AppLifecycleState.inactive,
      AppLifecycleState.hidden,
    ]);
    await tester.pump();
    _transitionLifecycle(tester, [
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
