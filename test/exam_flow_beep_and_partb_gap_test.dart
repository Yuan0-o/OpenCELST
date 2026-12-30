import 'dart:async';
import 'dart:convert';
import 'dart:io';
import 'dart:typed_data';

import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:opencelst/core/audio/boosted_audio_player.dart';
import 'package:opencelst/core/audio/dual_track_recorder.dart';
import 'package:opencelst/core/audio/pcm_wav_utils.dart';
import 'package:opencelst/core/models/celst_paper.dart';
import 'package:opencelst/core/auth/xf_key_pool.dart';
import 'package:opencelst/core/xfyun/celst_evaluator.dart';
import 'package:opencelst/ui/screens/exam_flow_screen.dart';
import 'package:opencelst/ui/screens/home_screen.dart';
import 'package:opencelst/ui/theme/celst_theme.dart';
import 'package:opencelst/ui/widgets/part_a_video_player.dart';

import 'test_fixtures.dart';

class _FakeBoostedAudioPlayer extends BoostedAudioPlayer {
  final StreamController<void> _completeController =
      StreamController<void>.broadcast();
  final List<String> events;
  final List<(double startSec, double? endSec)> segmentCalls = [];
  int playBeepCount = 0;
  int playUrlSegmentCount = 0;
  int stopCount = 0;
  int markDirtyCount = 0;
  Duration beepDuration = const Duration(milliseconds: 460);
  double? lastBeepVolume;
  double lastPlaybackRate = 1.0;

  _FakeBoostedAudioPlayer(this.events);

  @override
  Stream<void> get onPlayerComplete => _completeController.stream;

  @override
  void markAudioSessionDirty() {
    markDirtyCount += 1;
    events.add('markAudioSessionDirty');
  }

  void emitComplete() {
    if (!_completeController.isClosed) {
      _completeController.add(null);
    }
  }

  @override
  Future<void> setVolume(double v) async {}

  @override
  Future<void> setPlaybackRate(double rate) async {
    lastPlaybackRate = rate;
  }

  @override
  Future<void> pause() async {}

  @override
  Future<void> resume() async {}

  @override
  Future<void> prefetchUrls(List<String> urls) async {}

  @override
  Future<Duration?> playBeep(Uint8List wavBytes, {double? volume}) async {
    playBeepCount += 1;
    lastBeepVolume = volume;
    events.add('playBeep');
    return beepDuration;
  }

  @override
  Future<Duration?> playBytes(Uint8List bytes, {required String mimeType}) async {
    events.add('playBytes:$mimeType');
    return const Duration(seconds: 3);
  }

  @override
  Future<Duration?> playUrlSegment(
    List<String> urls, {
    double startSec = 0,
    double? endSec,
  }) async {
    playUrlSegmentCount += 1;
    segmentCalls.add((startSec, endSec));
    events.add('playUrlSegment:$playUrlSegmentCount');
    return const Duration(seconds: 3);
  }

  @override
  Future<void> stop() async {
    stopCount += 1;
    events.add('stop');
  }

  @override
  Future<void> dispose() async {
    await _completeController.close();
  }
}

class _FakeDualTrackRecorder extends DualTrackRecorder {
  final StreamController<double> _lvlController =
      StreamController<double>.broadcast();
  final List<String> events;
  bool _recording = false;
  int startCount = 0;

  _FakeDualTrackRecorder(this.events);

  @override
  bool get isRecording => _recording;

  @override
  Stream<double> get levelStream => _lvlController.stream;

  @override
  Future<bool> hasPermission({
    Duration timeout = const Duration(seconds: 30),
  }) async =>
      true;

  @override
  Future<bool> start() async {
    startCount += 1;
    _recording = true;
    events.add('recorder.start');
    return true;
  }

  @override
  Future<void> pause() async {}

  @override
  Future<void> resume() async {}

  @override
  Future<RecordedAudio> stop() async {
    _recording = false;
    events.add('recorder.stop');
    return RecordedAudio(
      pcmBytes: Uint8List(0),
      wavBytes: wrapPcm16kMonoAsWav(Uint8List(0)),
      durationMs: 0,
    );
  }

  @override
  Future<void> dispose() async {
    _recording = false;
    await _lvlController.close();
  }
}

CelstPaper _buildPaperWithPartAVideo() {
  final base = buildTestPaper();
  return CelstPaper(
    section: base.section,
    id: base.id,
    title: base.title,
    description: base.description,
    flow: base.flow,
    prompts: base.prompts,
    partA: PartAData(
      title: base.partA.title,
      fullScore: base.partA.fullScore,
      modelAudio: base.partA.modelAudio,
      videoUrl: 'https://example.invalid/part_a.mp4',
      text: base.partA.text,
      highlightSentence: base.partA.highlightSentence,
      speakerHint: base.partA.speakerHint,
      prepareSec: base.partA.prepareSec,
      recordSec: base.partA.recordSec,
    ),
    partB: base.partB,
    partC: base.partC,
  );
}

Future<void> _pumpUntilBeepFinishes(
  WidgetTester tester, {
  int ticks = 26,
  Duration step = const Duration(milliseconds: 40),
}) async {
  for (var i = 0; i < ticks; i++) {
    await tester.pump(step);
  }
  await tester.pump();
}

Future<void> _pumpRealTime(
  WidgetTester tester,
  Duration total, {
  Duration step = const Duration(milliseconds: 100),
}) async {
  final sw = Stopwatch()..start();
  while (sw.elapsed < total) {
    await tester.runAsync(() => Future<void>.delayed(step));
    await tester.pump(step);
  }
}

Future<void> _unmount(
  WidgetTester tester,
  _FakeBoostedAudioPlayer player,
  _FakeDualTrackRecorder recorder,
) async {
  await tester.pumpWidget(const SizedBox.shrink());
  await tester.pump();
  await player.dispose();
  await recorder.dispose();
}

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  testWidgets(
    'Part A plays beep after 5s countdown, keeps video unmounted until recording starts, stops player before mic, and ignores 1.5x speed',
    (tester) async {
      final events = <String>[];
      final player = _FakeBoostedAudioPlayer(events);
      final recorder = _FakeDualTrackRecorder(events);
      final paper = _buildPaperWithPartAVideo();
      final cfg = ExamStartConfig(
        candidateNo: '20260001',
        candidateName: '考生',
        practiceMode: true,
        volume: 0.9,
        recordVolume: 0.8,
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
            initialStage: ExamInitialStage.partAListenAgain,
            audioPlayer: player,
            recorder: recorder,
          ),
        ),
      );
      await tester.pump();

      // Use an 800ms beep so even worst-case 100ms timer jitter cannot cross minMs early.
      player.beepDuration = const Duration(milliseconds: 800);

      // Switch practice speed to 1.5x so we verify beep wait is not truncated.
      await tester.tap(find.byTooltip('倍速'));
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 350));
      await tester.tap(find.text('1.5x'));
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 350));

      // aListenAgain -> aRecordPrompt -> aRecordCountdown (00:05)
      await tester.tap(find.byIcon(Icons.skip_next_rounded));
      await tester.pump();
      expect(find.text('Part A · 开始录音'), findsOneWidget);
      await tester.tap(find.byIcon(Icons.skip_next_rounded));
      await tester.pump();
      expect(find.text('00:05'), findsOneWidget);
      expect(player.playBeepCount, 0);
      expect(recorder.startCount, 0);

      // Advance past the 5s countdown via skip to avoid flakiness while verifying natural trigger.
      events.clear();
      await tester.tap(find.byIcon(Icons.skip_next_rounded));
      await tester.pump();

      // Immediately after entering aRecord, beep has started but recorder and video have NOT.
      expect(player.playBeepCount, 1);
      expect(player.lastBeepVolume, closeTo(0.9, 0.001));
      expect(recorder.startCount, 0);
      expect(find.byType(PartAVideoPlayer), findsNothing);

      // Even at 1.5x speed, 5 ticks (at most 500ms even with 100ms clamp, < 800ms real beep)
      // must NOT prematurely start recording.
      await _pumpUntilBeepFinishes(tester, ticks: 5);
      expect(recorder.startCount, 0);
      expect(find.byType(PartAVideoPlayer), findsNothing);

      // Emit completion and let the full minMs (800ms) + settle margin finish.
      player.emitComplete();
      await _pumpUntilBeepFinishes(tester, ticks: 32);

      expect(recorder.startCount, 1);
      expect(find.byType(PartAVideoPlayer), findsOneWidget);

      final beepIdx = events.indexOf('playBeep');
      final startIdx = events.indexOf('recorder.start');
      expect(beepIdx, greaterThanOrEqualTo(0));
      expect(startIdx, greaterThan(beepIdx));
      // A stop() call must happen between playBeep and recorder.start so output handle closes cleanly.
      final stopBetween = events.sublist(beepIdx + 1, startIdx).contains('stop');
      expect(stopBetween, isTrue);

      await _unmount(tester, player, recorder);
    },
  );

  testWidgets(
    'Part A natural 5s countdown expiry enters aRecord and triggers beep before recording',
    (tester) async {
      final events = <String>[];
      final player = _FakeBoostedAudioPlayer(events);
      final recorder = _FakeDualTrackRecorder(events);
      final paper = _buildPaperWithPartAVideo();
      final cfg = ExamStartConfig(
        candidateNo: '20260001',
        candidateName: '考生',
        practiceMode: true,
        volume: 1.0,
        recordVolume: 0.8,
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
            initialStage: ExamInitialStage.partAListenAgain,
            audioPlayer: player,
            recorder: recorder,
          ),
        ),
      );
      await tester.pump();

      // aListenAgain -> aRecordPrompt -> aRecordCountdown (00:05)
      await tester.tap(find.byIcon(Icons.skip_next_rounded));
      await tester.pump();
      await tester.tap(find.byIcon(Icons.skip_next_rounded));
      await tester.pump();
      expect(find.text('00:05'), findsOneWidget);
      expect(player.playBeepCount, 0);

      events.clear();
      await _pumpRealTime(tester, const Duration(milliseconds: 5250));

      expect(player.playBeepCount, 1);
      expect(recorder.startCount, 0);
      expect(find.byType(PartAVideoPlayer), findsNothing);

      player.emitComplete();
      await _pumpUntilBeepFinishes(tester, ticks: 26);
      expect(recorder.startCount, 1);
      expect(find.byType(PartAVideoPlayer), findsOneWidget);

      await _unmount(tester, player, recorder);
    },
  );

  testWidgets(
    'Part B three questions plays beep before recording and enforces 5s interval between two machine readings',
    (tester) async {
      final events = <String>[];
      final player = _FakeBoostedAudioPlayer(events);
      final recorder = _FakeDualTrackRecorder(events);
      final paper = buildTestPaper();
      final cfg = ExamStartConfig(
        candidateNo: '20260001',
        candidateName: '考生',
        practiceMode: true,
        volume: 1.0,
        recordVolume: 0.8,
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
            audioPlayer: player,
            recorder: recorder,
          ),
        ),
      );
      await tester.pump();

      // bAskPrep -> bAskRecord
      expect(find.text('00:20'), findsOneWidget);
      events.clear();
      await tester.tap(find.byIcon(Icons.skip_next_rounded));
      await tester.pump();

      expect(player.playBeepCount, 1);
      expect(recorder.startCount, 0);
      player.emitComplete();
      await _pumpUntilBeepFinishes(tester, ticks: 26);
      expect(recorder.startCount, 1);
      final askBeepIdx = events.indexOf('playBeep');
      final askStartIdx = events.indexOf('recorder.start');
      expect(askBeepIdx, greaterThanOrEqualTo(0));
      expect(askStartIdx, greaterThan(askBeepIdx));
      expect(events.sublist(askBeepIdx + 1, askStartIdx), contains('stop'));

      // bAskRecord -> bAskReply1 -> bAskReplyGap (must display 00:05 and wait full 5s)
      final dirtyBeforeAskReply = player.markDirtyCount;
      await tester.tap(find.byIcon(Icons.skip_next_rounded));
      await tester.pump();
      expect(player.markDirtyCount, dirtyBeforeAskReply + 1);
      expect(find.text('计算机回答'), findsOneWidget);

      await tester.tap(find.byIcon(Icons.skip_next_rounded));
      await tester.pump();
      expect(find.text('请准备再听一遍'), findsOneWidget);
      expect(find.text('00:05'), findsOneWidget);

      // After 3.2s real time, must STILL be in bAskReplyGap (not premature 2.7s transition).
      await _pumpRealTime(tester, const Duration(milliseconds: 3200));
      expect(find.text('请准备再听一遍'), findsOneWidget);
      expect(find.text('计算机回答（第 2 遍）'), findsNothing);

      // After the remaining ~2.1s (total ~5.3s), transitions automatically into bAskReply2.
      await _pumpRealTime(tester, const Duration(milliseconds: 2100));
      expect(find.text('计算机回答（第 2 遍）'), findsOneWidget);

      await _unmount(tester, player, recorder);
    },
  );

  testWidgets(
    'Part B five answers repeats question 2x with 5s gap and plays beep before recording',
    (tester) async {
      final events = <String>[];
      final player = _FakeBoostedAudioPlayer(events);
      final recorder = _FakeDualTrackRecorder(events);
      final paper = buildTestPaper();
      final cfg = ExamStartConfig(
        candidateNo: '20260001',
        candidateName: '考生',
        practiceMode: true,
        volume: 1.0,
        recordVolume: 0.8,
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
            audioPlayer: player,
            recorder: recorder,
          ),
        ),
      );
      await tester.pump();

      // bAnsLead -> bAnsLeadGap -> bAnsListen1 -> bAnsListenGap (must display 00:05 and wait full 5s)
      await tester.tap(find.byIcon(Icons.skip_next_rounded));
      await tester.pump();
      await tester.tap(find.byIcon(Icons.skip_next_rounded));
      await tester.pump();
      expect(find.text('听语音（计算机提问）'), findsOneWidget);

      await tester.tap(find.byIcon(Icons.skip_next_rounded));
      await tester.pump();
      expect(find.text('请准备再听一遍'), findsOneWidget);
      expect(find.text('00:05'), findsOneWidget);

      // After 3.2s real time, must STILL be in bAnsListenGap.
      await _pumpRealTime(tester, const Duration(milliseconds: 3200));
      expect(find.text('请准备再听一遍'), findsOneWidget);
      expect(find.text('听语音（计算机提问 · 第 2 遍）'), findsNothing);

      // After the remaining ~2.1s (total ~5.3s), transitions automatically into bAnsListen2.
      await _pumpRealTime(tester, const Duration(milliseconds: 2100));
      expect(find.text('听语音（计算机提问 · 第 2 遍）'), findsOneWidget);

      // bAnsListen2 -> bAnsPrep (00:10) -> bAnsRecord
      await tester.tap(find.byIcon(Icons.skip_next_rounded));
      await tester.pump();
      expect(find.text('00:10'), findsOneWidget);
      events.clear();
      await tester.tap(find.byIcon(Icons.skip_next_rounded));
      await tester.pump();

      expect(player.playBeepCount, 1);
      expect(recorder.startCount, 0);
      player.emitComplete();
      await _pumpUntilBeepFinishes(tester, ticks: 26);
      expect(recorder.startCount, 1);
      final ansBeepIdx = events.indexOf('playBeep');
      final ansStartIdx = events.indexOf('recorder.start');
      expect(ansBeepIdx, greaterThanOrEqualTo(0));
      expect(ansStartIdx, greaterThan(ansBeepIdx));
      expect(events.sublist(ansBeepIdx + 1, ansStartIdx), contains('stop'));

      final dirtyBeforeNextAns = player.markDirtyCount;
      await tester.tap(find.byIcon(Icons.skip_next_rounded));
      await tester.pump();
      expect(player.markDirtyCount, dirtyBeforeNextAns + 1);

      await _unmount(tester, player, recorder);
    },
  );

  testWidgets(
    'Real paper 2023-A plays single-play Part B reply 2x and question 2x with 5s gaps',
    (tester) async {
      final raw = jsonDecode(File('assets/papers/2023-A.json').readAsStringSync())
          as Map<String, dynamic>;
      final paper = CelstPaper.fromJson(raw);
      final firstReply = paper.partB.threeQuestions.first;
      final firstQ = paper.partB.fiveAnswers.first;

      final events = <String>[];
      final player = _FakeBoostedAudioPlayer(events);
      final recorder = _FakeDualTrackRecorder(events);
      final cfg = ExamStartConfig(
        candidateNo: '20260001',
        candidateName: '考生',
        practiceMode: true,
        volume: 1.0,
        recordVolume: 0.8,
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
            audioPlayer: player,
            recorder: recorder,
          ),
        ),
      );
      await tester.pump();

      // bAskPrep (00:20) -> bAskRecord -> bAskReply1 -> bAskReplyGap (00:05) -> bAskReply2
      expect(find.text('00:20'), findsOneWidget);
      await tester.tap(find.byIcon(Icons.skip_next_rounded));
      await tester.pump();
      player.emitComplete();
      await _pumpUntilBeepFinishes(tester, ticks: 26);

      player.segmentCalls.clear();
      await tester.tap(find.byIcon(Icons.skip_next_rounded));
      await tester.pump();
      expect(find.text('计算机回答'), findsOneWidget);
      expect(player.segmentCalls.length, 1);
      expect(player.segmentCalls.last, (firstReply.replyStartSec, firstReply.replyEndSec));

      await tester.tap(find.byIcon(Icons.skip_next_rounded));
      await tester.pump();
      expect(find.text('请准备再听一遍'), findsOneWidget);
      expect(find.text('00:05'), findsOneWidget);

      await tester.tap(find.byIcon(Icons.skip_next_rounded));
      await tester.pump();
      expect(find.text('计算机回答（第 2 遍）'), findsOneWidget);
      expect(player.segmentCalls.length, 2);
      expect(player.segmentCalls.last, (firstReply.replyStartSec, firstReply.replyEndSec));

      await _unmount(tester, player, recorder);

      // Now test Part B five answers on real paper 2023-A
      final events2 = <String>[];
      final player2 = _FakeBoostedAudioPlayer(events2);
      final recorder2 = _FakeDualTrackRecorder(events2);
      await tester.pumpWidget(
        MaterialApp(
          theme: CelstColors.theme(),
          home: ExamFlowScreen(
            config: cfg,
            evaluator: CelstEvaluator(XfKeyPool()),
            onFinished: (_) {},
            onExit: () {},
            initialStage: ExamInitialStage.partBAns,
            audioPlayer: player2,
            recorder: recorder2,
          ),
        ),
      );
      await tester.pump();

      // Split real paper uses built-in lead-in: bAnsLead -> bAnsLeadGap -> bAnsListen1
      expect(find.text('听语音（引导语）'), findsOneWidget);
      expect(player2.segmentCalls, isEmpty);

      await tester.tap(find.byIcon(Icons.skip_next_rounded));
      await tester.pump();
      expect(find.text('五答 1/5 · 即将提问'), findsOneWidget);
      expect(player2.segmentCalls, isEmpty);

      await tester.tap(find.byIcon(Icons.skip_next_rounded));
      await tester.pump();
      expect(find.text('听语音（计算机提问）'), findsOneWidget);
      expect(player2.segmentCalls.length, 1);
      expect(player2.segmentCalls.last, (firstQ.questionStartSec, firstQ.questionEndSec));

      await tester.tap(find.byIcon(Icons.skip_next_rounded));
      await tester.pump();
      expect(find.text('请准备再听一遍'), findsOneWidget);
      expect(find.text('00:05'), findsOneWidget);

      await tester.tap(find.byIcon(Icons.skip_next_rounded));
      await tester.pump();
      expect(find.text('听语音（计算机提问 · 第 2 遍）'), findsOneWidget);
      expect(player2.segmentCalls.length, 2);
      expect(player2.segmentCalls.last, (firstQ.questionStartSec, firstQ.questionEndSec));

      await tester.tap(find.byIcon(Icons.skip_next_rounded));
      await tester.pump();
      expect(find.text('00:10'), findsOneWidget);
      expect(find.text('准备作答'), findsOneWidget);

      await _unmount(tester, player2, recorder2);
    },
  );

  testWidgets(
    'Part C plays beep after 5s retell countdown before recording',
    (tester) async {
      final events = <String>[];
      final player = _FakeBoostedAudioPlayer(events);
      final recorder = _FakeDualTrackRecorder(events);
      final paper = buildTestPaper();
      final cfg = ExamStartConfig(
        candidateNo: '20260001',
        candidateName: '考生',
        practiceMode: true,
        volume: 1.0,
        recordVolume: 0.8,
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
            initialStage: ExamInitialStage.partC,
            audioPlayer: player,
            recorder: recorder,
          ),
        ),
      );
      await tester.pump();

      // cPromptRead -> cListen1 -> cListenGap -> cListen2 -> cPrep -> cRetellPrompt -> cRetellCountdown
      for (var i = 0; i < 6; i++) {
        await tester.tap(find.byIcon(Icons.skip_next_rounded));
        await tester.pump();
      }
      expect(find.text('Part C · 开始复述'), findsOneWidget);
      expect(find.text('00:05'), findsOneWidget);

      events.clear();
      await tester.tap(find.byIcon(Icons.skip_next_rounded));
      await tester.pump();

      expect(player.playBeepCount, 1);
      expect(recorder.startCount, 0);
      player.emitComplete();
      await _pumpUntilBeepFinishes(tester, ticks: 26);
      expect(recorder.startCount, 1);
      final cBeepIdx = events.indexOf('playBeep');
      final cStartIdx = events.indexOf('recorder.start');
      expect(cBeepIdx, greaterThanOrEqualTo(0));
      expect(cStartIdx, greaterThan(cBeepIdx));
      expect(events.sublist(cBeepIdx + 1, cStartIdx), contains('stop'));

      await _unmount(tester, player, recorder);
    },
  );
}
