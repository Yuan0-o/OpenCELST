import 'dart:async';
import 'dart:math' as math;

import 'package:flutter/material.dart';
import 'package:flutter/services.dart';

import '../../core/audio/boosted_audio_player.dart';
import '../../core/audio/dual_track_recorder.dart';
import '../../core/audio/pcm_wav_utils.dart';
import '../../core/models/celst_paper.dart';
import '../../core/models/exam_result.dart';
import '../../core/navigation/web_focus_guard.dart';
import '../../core/system/screen_wakelock.dart';
import '../../core/video/video_source_resolver.dart';
import '../../core/xfyun/background_grading_manager.dart';
import '../../core/xfyun/celst_evaluator.dart';
import '../ios/ios_ui.dart';
import '../theme/celst_theme.dart';
import '../theme/ios_tokens.dart';
import '../theme/squircle.dart';
import '../widgets/back_navigation_guard.dart';
import '../widgets/exam_chrome.dart';
import '../widgets/part_a_video_player.dart';
import 'home_screen.dart';

enum ExamInitialStage {
  intro,
  partAIntro,
  partA,
  partAListenAgain,
  partBIntro,
  partBScenario,
  partBCountdown,
  partBAskPrompt,
  partBAsk,
  partBAnsPrompt,
  partBAns,
  partCIntro,
  partC,
}

enum _Stage {
  // 0. Opening intro
  examIntro,
  // 1-5. Part A: Reading Aloud
  aIntro,
  aListen,
  aPrepPrompt,
  aPrep,
  aListenAgainPrompt,
  aListenAgainCountdown,
  aListenAgain,
  aRecordPrompt,
  aRecordCountdown,
  aRecord,
  // 6-12. Part B: Role Play
  bIntro,
  bScenarioPrep,
  bCountdown321,
  bDialogue,
  bAskPrompt,
  bAskPrep,
  bAskRecord,
  bAskReply1,
  bAskReplyGap,
  bAskReply2,
  bAnsPrompt,
  bAnsLead,
  bAnsLeadGap,
  bAnsListen1,
  bAnsListenGap,
  bAnsListen2,
  bAnsPrep,
  bAnsRecord,
  // 13-19. Part C: Retelling
  cIntro,
  cPromptRead,
  cListen1,
  cListenGap,
  cListen2,
  cPrep,
  cRetellPrompt,
  cRetellCountdown,
  cRecord,
  // 20. Done
  grading,
}

const String _kPartAIntroText =
    'In this part, you are required to watch a video clip and read after the speaker in the video.';
const String _kPartAPrepEn = 'Now you have ONE minute to practise reading.';
const String _kPartAPrepZh = '现在你有一分钟的准备时间。';
const String _kPartAListenAgainEn =
    'Now listen to the speaker once again. And try to read after the speaker.';
const String _kPartAListenAgainZh = '现在请对照原文，再听一遍录音。';
const String _kPartARecordEn = 'Now read as the speaker in the video.';
const String _kPartARecordZh = '现在开始录音。';

const String _kPartBIntroText =
    'In this part, you are required to act as a role and complete three communicative tasks: listen to a speaker, ask the speaker three questions and then answer five questions.';
const String _kPartBAskPromptText =
    'Now please ask the speaker three questions. You have twenty seconds to prepare the question. When you hear a beep, begin to ask the question.';
const String _kPartBAskPromptZh =
    '下面请用英语提出三个问题。每个问题有20秒的准备时间。当你听见“滴”声时，开始提问。';
const String _kPartBAnsPromptText =
    'Now please get ready to answer five questions. You are allowed ten seconds to prepare the answer. When you hear a beep, begin to answer the question.';
const String _kPartBAnsPromptZh =
    '下面请用英语回答五个问题。每小题有10秒钟的准备时间。当你听见“滴”声时，开始回答。';

const String _kPartCIntroText =
    'In this part, you are required to listen to a monologue and then retell it based on what you have heard.';
const String _kPartCRetellEn =
    'Now please get ready. When you hear a beep, begin to retell it.';
const String _kPartCRetellZh = '现在开始复述。';

const List<String> _kOrdinalsEn = ['first', 'second', 'third', 'fourth', 'fifth'];
const List<String> _kOrdinalsZh = ['1', '2', '3', '4', '5'];

/// Authentic Guangdong Gaokao CELST exam flow matching CELST流程规格.md:
/// - Opening Welcome -> Part A Intro -> Watch Video -> Prep Prompt -> Prep (60s)
///   -> Listen Again Prompt -> 5s -> Listen Again -> Record Prompt -> 5s -> Beep & Record
/// - Part B Intro -> Scenario Read (30s) -> Red 3-2-1 Overlay -> Dialogue (1x)
///   -> Ask Prompt -> 3x [20s prep -> 10s beep & record -> Reply 1 -> 5s gap -> Reply 2]
///   -> Ans Prompt -> 5x [[Lead-in -> 2.7s] -> Question 1 -> 5s gap -> Question 2 -> 10s prep -> 10s beep & record]
/// - Part C Intro -> Synopsis Read (15s) -> Story 1 -> 5s -> Story 2 -> Prep (60s)
///   -> Retell Prompt -> 5s -> Beep & Record (120s, synopsis + keywords hidden during recording)
/// - Batch upload & AI grading -> Score report
///
/// Built-in real papers have split single-play segments (`replyPlayCount: 2`,
/// `questionPlayCount: 2`, `includesLeadIn: false`, 5s gap), while legacy
/// unsplit composite `partB.m4a` segments fall back via
/// [CelstPaper.effectiveReplyPlayCount] / [CelstPaper.effectiveQuestionPlayCount]
/// / [CelstPaper.effectiveQuestionIncludesLeadIn].
///
/// Includes practice controls in the top bar: Pause/Resume, 0.8x-1.5x Speed,
/// Skip Next, and playback Volume.
class ExamFlowScreen extends StatefulWidget {
  static const Key partAVideoStageKey = Key('part-a-video-stage');

  /// True for desktop and web-desktop landscape viewports where Part A video
  /// should expand beyond `kDesktopMaxWidth`. Keeps phone portrait and phone
  /// landscape (`height < 480`) on the existing mobile layout.
  static bool isDesktopPartAVideoViewport(Size size) =>
      size.width >= 720 && size.width > size.height && size.height >= 480;

  final ExamStartConfig config;
  final CelstEvaluator evaluator;
  final ValueChanged<ExamRecord> onFinished;
  final VoidCallback onExit;
  final bool startAtPartC;
  final ExamInitialStage initialStage;
  final BoostedAudioPlayer? audioPlayer;
  final DualTrackRecorder? recorder;

  const ExamFlowScreen({
    super.key,
    required this.config,
    required this.evaluator,
    required this.onFinished,
    required this.onExit,
    this.startAtPartC = false,
    this.initialStage = ExamInitialStage.intro,
    this.audioPlayer,
    this.recorder,
  });

  @override
  State<ExamFlowScreen> createState() => _ExamFlowScreenState();
}

class _ExamFlowScreenState extends State<ExamFlowScreen> {
  late final BoostedAudioPlayer _player;
  late final DualTrackRecorder _recorder;
  late final bool _ownsPlayer;
  late final bool _ownsRecorder;
  StreamSubscription<double>? _levelSub;
  StreamSubscription<void>? _completeSub;
  Timer? _clockTimer;
  DateTime? _lastClockTick;
  DateTime? _lastWakelockReassertAt;

  void _reassertWakelock({bool force = false}) {
    final now = DateTime.now();
    if (!force &&
        _lastWakelockReassertAt != null &&
        now.difference(_lastWakelockReassertAt!) <
            const Duration(seconds: 15)) {
      return;
    }
    _lastWakelockReassertAt = now;
    unawaited(ScreenWakelock.reassert());
  }

  final List<double> _waveLevels = List.filled(36, 0.12, growable: true);
  late final Uint8List _beepWav;
  late final DateTime _startedAt;
  final Map<String, Uint8List> _bundledAudioCache = {};
  int _partAVideoToken = 0;
  int? _measuredPartAVideoMs;
  int _stageEpoch = 0;
  bool _partARecordingStarted = false;
  bool _micReady = false;
  bool _partAVideoFallback = false;
  Timer? _subtitleTicker;
  double _subtitleElapsedMs = 0;
  DateTime? _lastSubtitleTick;

  // Pause, speed & unified virtual clock state
  static const double kWelcomeIntroSpeedFactor = 0.96;
  static const double kPartIntroSpeedFactor = 0.96;
  static const double kOfficialPromptSpeedFactor = 0.96;
  bool _isPaused = false;
  double _playbackSpeed = 1.0;

  double _promptSpeedFactorForStage(_Stage stage) => switch (stage) {
        _Stage.examIntro => kWelcomeIntroSpeedFactor,
        _Stage.aIntro || _Stage.bIntro || _Stage.cIntro => kPartIntroSpeedFactor,
        _Stage.aPrepPrompt ||
        _Stage.aListenAgainPrompt ||
        _Stage.aRecordPrompt ||
        _Stage.bAskPrompt ||
        _Stage.bAnsPrompt ||
        _Stage.bAnsLead ||
        _Stage.cRetellPrompt =>
          kOfficialPromptSpeedFactor,
        _ => 1.0,
      };

  double get _effectivePlayerRate =>
      (_playbackSpeed * _promptSpeedFactorForStage(_stage)).clamp(0.5, 2.5);
  bool _waitingForMedia = false;
  bool _videoClockActive = false;
  int _totalMs = 10000;
  int _remainMs = 10000;
  bool _waitingBeep = false;
  Timer? _beepWaitTimer;
  Completer<bool>? _beepWaitCompleter;

  _Stage _stage = _Stage.examIntro;
  int _bIndex = 0;
  bool _advancing = false;
  int _gradeDone = 0;
  int _gradeTotal = 10;
  String _gradingHint = '正在上传评分...';
  bool _gradingInBackground = false;
  BackgroundGradingJob? _activeGradingJob;
  bool _exitDialogOpen = false;
  bool _exiting = false;
  BuildContext? _exitDialogContext;
  AppLifecycleListener? _lifecycleListener;
  WebFocusGuardHandle? _webFocusGuard;
  final ValueNotifier<bool> _pausedNotifier = ValueNotifier<bool>(false);
  Completer<void>? _resumeCompleter;
  bool _requestingMicPermission = false;
  bool _leftExamForeground = false;
  bool _resumeDialogOpen = false;
  bool _resumeDialogScheduled = false;
  BuildContext? _resumeDialogContext;

  /// Brief focus loss (closing a desktop ad/notification popup, pulling
  /// down the phone notification shade, a transient `inactive`) must not
  /// pause the exam. Only if focus is still gone after this grace period
  /// — or the app/document is really backgrounded (hidden/paused) — does
  /// the exam auto-pause.
  static const Duration _transientFocusLossGrace =
      Duration(milliseconds: 2500);
  Timer? _transientFocusLossTimer;

  /// Incremented on every pause/resume transition. Async continuations
  /// (in-flight audio starts, queued player/recorder ops) capture it so a
  /// superseded pause/resume can never restart or re-pause the single
  /// exam timeline after a newer transition has taken over.
  int _pauseGeneration = 0;

  /// Serializes player/recorder pause and resume operations so a resume
  /// can never interleave with a still-landing pause (which previously
  /// let two audio timelines overlap after closing an ad popup).
  Future<void> _mediaOpChain = Future<void>.value();

  /// Wall-clock time spent paused, for correcting a countdown whose audio
  /// start was still in flight across a pause/resume cycle.
  DateTime? _pausedSince;
  int _accumulatedPausedMs = 0;

  // Local audio buffers: uploaded in one batch after the entire exam ends.
  RecordedAudio? _partAAudio;
  final List<RecordedOpenItem> _partBItems = [];
  RecordedOpenItem? _partCItem;

  CelstPaper get paper => widget.config.paper;
  ExamSection get _section => widget.config.section;
  double _volume = 1.0;

  int get _totalSec => _totalMs <= 0 ? 0 : (_totalMs / 1000.0).ceil();
  int get _remainSec => _remainMs <= 0 ? 0 : (_remainMs / 1000.0).ceil();
  double get _progressPct =>
      _totalMs > 0 ? ((_totalMs - _remainMs) / _totalMs).clamp(0.0, 1.0) : 0.0;

  bool get _isRecordingStage =>
      _stage == _Stage.aRecord ||
      _stage == _Stage.bAskRecord ||
      _stage == _Stage.bAnsRecord ||
      _stage == _Stage.cRecord;

  bool get _isAudioDrivenStage =>
      _stage == _Stage.examIntro ||
      _stage == _Stage.aIntro ||
      (_stage == _Stage.aListen && (!paper.hasPartAVideo || _partAVideoFallback)) ||
      _stage == _Stage.aPrepPrompt ||
      _stage == _Stage.aListenAgainPrompt ||
      (_stage == _Stage.aListenAgain &&
          ((paper.audioAssets[paper.partA.modelAudio]?.isNotEmpty ?? false) ||
              !paper.hasPartAVideo ||
              _partAVideoFallback)) ||
      _stage == _Stage.aRecordPrompt ||
      _stage == _Stage.bIntro ||
      _stage == _Stage.bDialogue ||
      _stage == _Stage.bAskPrompt ||
      _stage == _Stage.bAskReply1 ||
      _stage == _Stage.bAskReply2 ||
      _stage == _Stage.bAnsPrompt ||
      _stage == _Stage.bAnsLead ||
      _stage == _Stage.bAnsListen1 ||
      _stage == _Stage.bAnsListen2 ||
      _stage == _Stage.cIntro ||
      _stage == _Stage.cListen1 ||
      _stage == _Stage.cListen2 ||
      _stage == _Stage.cRetellPrompt;

  _Stage _ansStartStageForIndex(int index) {
    final answers = paper.partB.fiveAnswers;
    if (answers.isEmpty) return _Stage.cIntro;
    return _Stage.bAnsLeadGap;
  }

  int get _partAPrepMs =>
      (paper.partA.prepareSec > 0 ? paper.partA.prepareSec : paper.flow.partAPrepSec) * 1000;
  int get _partAListenAgainCountdownMs => paper.flow.partAListenAgainCountdownSec * 1000;
  int get _partARecordCountdownMs => paper.flow.partARecordCountdownSec * 1000;
  int get _partBScenarioPrepMs => paper.flow.partBScenarioReadSec * 1000;
  int get _partBCountdownMs => paper.flow.partBCountdownSec * 1000;
  int get _partCSynopsisReadMs =>
      (paper.partC.synopsisReadSec ?? paper.flow.partCSynopsisReadSec) * 1000;
  int get _partCInterPlayGapMs =>
      (paper.partC.interPlayGapSec ?? paper.flow.partCInterPlayGapSec) * 1000;
  int get _partCPrepMs =>
      (paper.partC.prepareSec > 0 ? paper.partC.prepareSec : paper.flow.partCPrepSec) * 1000;
  int get _partCRetellCountdownMs =>
      (paper.partC.retellCountdownSec ?? paper.flow.partCRetellCountdownSec) * 1000;
  int get _partCRecordMs =>
      (paper.partC.recordSec > 0 ? paper.partC.recordSec : paper.flow.partCRecordSec) * 1000;

  @override
  void initState() {
    super.initState();
    unawaited(ScreenWakelock.acquire());
    _ownsPlayer = widget.audioPlayer == null;
    _ownsRecorder = widget.recorder == null;
    _player = widget.audioPlayer ?? BoostedAudioPlayer();
    _recorder = widget.recorder ?? DualTrackRecorder();
    _volume = widget.config.volume;
    _recorder.recordVolume = widget.config.recordVolume;
    _startedAt = DateTime.now();
    _beepWav = generateBeepWav();
    final partASrc = paper.effectivePartAVideoSource;
    if (partASrc != null &&
        (_section == ExamSection.full || _section == ExamSection.partA)) {
      unawaited(VideoSourceResolver.prefetchPartAVideo(partASrc));
    }
    _lifecycleListener = AppLifecycleListener(
      onStateChange: _handleAppLifecycleStateChanged,
    );
    _webFocusGuard = installWebFocusGuard(
      onFocusLost: () => _handleExamFocusLost(fromInactiveOnly: false),
      onTransientFocusLost: _handleTransientFocusLost,
      onFocusRegained: _handleExamFocusRegained,
    );
    final initLifecycle = WidgetsBinding.instance.lifecycleState;
    final reallyBackgrounded =
        initLifecycle == AppLifecycleState.hidden ||
            initLifecycle == AppLifecycleState.paused ||
            initLifecycle == AppLifecycleState.detached ||
            isWebDocumentHidden();
    if (reallyBackgrounded) {
      _isPaused = true;
      _pausedNotifier.value = true;
      _leftExamForeground = true;
      _pausedSince = DateTime.now();
    } else if ((initLifecycle != null &&
            initLifecycle != AppLifecycleState.resumed) ||
        isWebDocumentHiddenOrUnfocused()) {
      // Merely inactive/unfocused at start (e.g. an ad popup still holds
      // focus): run the exam and only auto-pause if focus does not come
      // back within the grace period.
      _scheduleTransientFocusLossPause();
    }
    _levelSub = _recorder.levelStream.listen((lvl) {
      if (!mounted || _isPaused) return;
      setState(() {
        _waveLevels.add(lvl);
        if (_waveLevels.length > 48) _waveLevels.removeAt(0);
      });
    });
    _completeSub = _player.onPlayerComplete.listen((_) {
      if (!mounted ||
          _isPaused ||
          _waitingBeep ||
          _waitingForMedia ||
          _isRecordingStage) {
        return;
      }
      if (_isAudioDrivenStage) {
        _advanceStage();
      }
    });

    // Prefetch only the relevant section's remote audio (crucial for direct Part B/C training)
    if ((_section == ExamSection.full || _section == ExamSection.partB) &&
        paper.partB.audioUrls.isNotEmpty) {
      unawaited(
        _player.prefetchUrls(_withVpsPaperAudioProxy(paper.partB.audioUrls, 'partB')),
      );
    }
    if ((_section == ExamSection.full || _section == ExamSection.partC) &&
        paper.partC.audioUrls.isNotEmpty) {
      unawaited(
        _player.prefetchUrls(_withVpsPaperAudioProxy(paper.partC.audioUrls, 'partC')),
      );
    }

    final start = widget.startAtPartC
        ? ExamInitialStage.partC
        : (widget.initialStage == ExamInitialStage.intro && _section.isSectionTraining
            ? switch (_section) {
                ExamSection.partA => ExamInitialStage.partAIntro,
                ExamSection.partB => ExamInitialStage.partBIntro,
                ExamSection.partC => ExamInitialStage.partCIntro,
                ExamSection.full => ExamInitialStage.intro,
              }
            : widget.initialStage);
    _stage = switch (start) {
      ExamInitialStage.intro => _Stage.examIntro,
      ExamInitialStage.partAIntro => _Stage.aIntro,
      ExamInitialStage.partA => _Stage.aListen,
      ExamInitialStage.partAListenAgain => _Stage.aListenAgain,
      ExamInitialStage.partBIntro => _Stage.bIntro,
      ExamInitialStage.partBScenario => _Stage.bScenarioPrep,
      ExamInitialStage.partBCountdown => _Stage.bCountdown321,
      ExamInitialStage.partBAskPrompt => _Stage.bAskPrompt,
      ExamInitialStage.partBAsk => _Stage.bAskPrep,
      ExamInitialStage.partBAnsPrompt => _Stage.bAnsPrompt,
      ExamInitialStage.partBAns => _ansStartStageForIndex(0),
      ExamInitialStage.partCIntro => _Stage.cIntro,
      ExamInitialStage.partC => _Stage.cPromptRead,
    };
    if (_stage == _Stage.aListen) {
      _totalMs = paper.resolvedPartAListenSec * 1000;
      _remainMs = _totalMs;
      _waitingForMedia = paper.hasPartAVideo;
    } else if (_stage == _Stage.cPromptRead) {
      _totalMs = _partCSynopsisReadMs;
      _remainMs = _totalMs;
    } else if (_stage == _Stage.bScenarioPrep) {
      _totalMs = _partBScenarioPrepMs;
      _remainMs = _totalMs;
    } else if (_stage == _Stage.bCountdown321) {
      _totalMs = _partBCountdownMs;
      _remainMs = _totalMs;
    } else if (_stage == _Stage.bAskPrep && paper.partB.threeQuestions.isNotEmpty) {
      final q = paper.partB.threeQuestions.first;
      _totalMs = (q.prepareSec > 0 ? q.prepareSec : paper.flow.partBAskPrepSec) * 1000;
      _remainMs = _totalMs;
    }
    _enterStage(_stage);
  }

  @override
  void dispose() {
    unawaited(ScreenWakelock.release());
    _stageEpoch += 1;
    _pauseGeneration += 1;
    _transientFocusLossTimer?.cancel();
    _transientFocusLossTimer = null;
    final resumeWaiter = _resumeCompleter;
    _resumeCompleter = null;
    if (resumeWaiter != null && !resumeWaiter.isCompleted) {
      resumeWaiter.complete();
    }
    _pausedNotifier.dispose();
    _lifecycleListener?.dispose();
    _lifecycleListener = null;
    _webFocusGuard?.dispose();
    _webFocusGuard = null;
    _clockTimer?.cancel();
    _cancelBeepWait();
    _subtitleTicker?.cancel();
    _completeSub?.cancel();
    _levelSub?.cancel();
    if (_ownsRecorder) {
      _recorder.dispose();
    } else {
      unawaited(_recorder.stop());
    }
    if (_ownsPlayer) {
      _player.dispose();
    } else {
      unawaited(_player.stop());
    }
    super.dispose();
  }

  Future<bool> _waitUntilResumed(int epoch) async {
    while (mounted && epoch == _stageEpoch && _isPaused) {
      final waiter = _resumeCompleter ??= Completer<void>();
      await waiter.future;
    }
    return mounted && epoch == _stageEpoch && !_isPaused;
  }

  /// Runs [op] after every previously queued pause/resume operation.
  /// [generation] must still be the latest pause generation when the op
  /// actually runs; a superseded op is dropped instead of landing late
  /// on top of the newer transition (the overlapping-audio bug).
  void _enqueueMediaOp(int generation, Future<void> Function() op) {
    final run = _mediaOpChain.then((_) async {
      if (!mounted || _exiting || generation != _pauseGeneration) return;
      await op();
    });
    _mediaOpChain = run.catchError((_) {});
  }

  /// Pauses the player from an in-flight audio-start continuation, but
  /// only if the exam is still paused when the operation runs. A pause
  /// that lands after the user already resumed would otherwise freeze
  /// the player underneath a running exam timeline.
  void _pausePlayerIfStillPaused() {
    if (!_isPaused) return;
    final generation = _pauseGeneration;
    _enqueueMediaOp(generation, () async {
      if (_isPaused) await _player.pause();
    });
  }

  void _pauseRecorderIfStillPaused() {
    if (!_isPaused) return;
    final generation = _pauseGeneration;
    _enqueueMediaOp(generation, () async {
      if (_isPaused) await _recorder.pause();
    });
  }

  /// Marks an audio start that is about to be issued to the player.
  (int, DateTime, int) _markAudioStart() =>
      (_pauseGeneration, DateTime.now(), _accumulatedPausedMs);

  /// Remaining countdown for audio whose start call has just returned.
  ///
  /// Normally the full duration. But if a pause/resume cycle happened
  /// while the start was in flight, the audio may already be part-way
  /// through (it started, was paused, then resumed) — resetting the
  /// countdown to full would create a second, from-the-head progress
  /// line running against the original audio. Subtract the non-paused
  /// time since the start was issued, capped at [graceMs] so the
  /// countdown plus its grace can never expire before the audio ends.
  int _remainAfterAudioStart(
    (int, DateTime, int) mark,
    int exactMs, {
    required int graceMs,
  }) {
    if (mark.$1 == _pauseGeneration || exactMs <= 0) return exactMs;
    final now = DateTime.now();
    var pausedOverlapMs = _accumulatedPausedMs - mark.$3;
    final since = _pausedSince;
    if (since != null) {
      pausedOverlapMs += now.difference(since).inMilliseconds;
    }
    final audibleMs =
        now.difference(mark.$2).inMilliseconds - pausedOverlapMs;
    final cappedMs = audibleMs.clamp(0, math.max(0, graceMs)).toInt();
    return (exactMs - cappedMs)
        .clamp(math.min(1000, exactMs), exactMs)
        .toInt();
  }

  void _setPaused(bool nextPaused, {bool force = false}) {
    if ((!force && widget.config.strictExamMode) ||
        _stage == _Stage.grading ||
        _isPaused == nextPaused) {
      return;
    }
    // Re-entrant / duplicate resume (or pause) is a no-op above; each
    // real transition gets a fresh generation so stale async work from
    // the previous transition cannot restart anything.
    final generation = ++_pauseGeneration;
    _isPaused = nextPaused;
    _pausedNotifier.value = nextPaused;
    if (nextPaused) {
      _pausedSince = DateTime.now();
    } else {
      final since = _pausedSince;
      if (since != null) {
        _accumulatedPausedMs +=
            DateTime.now().difference(since).inMilliseconds;
        _pausedSince = null;
      }
      _reassertWakelock(force: true);
      // The existing countdown/subtitle timers are the single timeline:
      // they froze while paused and simply continue from the remaining
      // time. No new timer is started and the stage is not restarted.
      _lastClockTick = DateTime.now();
      _lastSubtitleTick = DateTime.now();
      final waiter = _resumeCompleter;
      _resumeCompleter = null;
      if (waiter != null && !waiter.isCompleted) {
        waiter.complete();
      }
    }
    if (mounted) {
      setState(() {});
    }
    final recording = _isRecordingStage && _recorder.isRecording;
    _enqueueMediaOp(generation, () async {
      if (nextPaused) {
        await _player.pause();
        if (recording) await _recorder.pause();
      } else {
        await _player.resume();
        if (recording) await _recorder.resume();
      }
    });
  }

  void _handleAppLifecycleStateChanged(AppLifecycleState state) {
    switch (state) {
      case AppLifecycleState.inactive:
        // Notification shade, incoming-call banner, desktop focus steal:
        // transient until proven sustained.
        _handleTransientFocusLost();
      case AppLifecycleState.hidden:
      case AppLifecycleState.paused:
      case AppLifecycleState.detached:
        _handleExamFocusLost(fromInactiveOnly: false);
      case AppLifecycleState.resumed:
        _handleExamFocusRegained();
    }
  }

  /// Brief focus loss: do not pause yet. If focus returns within the
  /// grace period nothing ever happened; if it is still gone afterwards
  /// this was a genuine switch-away and the exam auto-pauses then.
  void _handleTransientFocusLost() {
    if (!mounted || _exiting || _stage == _Stage.grading) return;
    if (_requestingMicPermission && !isWebDocumentHidden()) return;
    if (isWebFocusInsideIframe()) return;
    if (_leftExamForeground || _resumeDialogOpen || _exitDialogOpen) return;
    _scheduleTransientFocusLossPause();
  }

  void _scheduleTransientFocusLossPause() {
    if (_transientFocusLossTimer != null) return;
    _transientFocusLossTimer = Timer(_transientFocusLossGrace, () {
      _transientFocusLossTimer = null;
      if (!mounted || _exiting || _stage == _Stage.grading) return;
      if (_leftExamForeground || _resumeDialogOpen || _exitDialogOpen) {
        return;
      }
      if (_requestingMicPermission && !isWebDocumentHidden()) return;
      // Focus may have come back through a path that fired no regain
      // callback; never pause a foreground, focused exam.
      final lifecycle = WidgetsBinding.instance.lifecycleState;
      if (lifecycle == AppLifecycleState.resumed &&
          !isWebDocumentHiddenOrUnfocused()) {
        return;
      }
      if (!_isPaused) {
        _setPaused(true, force: true);
      }
      _leftExamForeground = true;
    });
  }

  void _cancelTransientFocusLossPause() {
    _transientFocusLossTimer?.cancel();
    _transientFocusLossTimer = null;
  }

  /// Real backgrounding (hidden/paused/detached, document hidden,
  /// pagehide/freeze): pause immediately, no grace period.
  void _handleExamFocusLost({required bool fromInactiveOnly}) {
    if (!mounted || _exiting || _stage == _Stage.grading) return;
    if (_requestingMicPermission && !isWebDocumentHidden()) {
      return;
    }
    if (fromInactiveOnly && isWebFocusInsideIframe()) {
      return;
    }
    _cancelTransientFocusLossPause();
    if (!_isPaused) {
      _setPaused(true, force: true);
    }
    if (_exitDialogOpen || _resumeDialogOpen) return;
    _leftExamForeground = true;
  }

  void _handleExamFocusRegained() {
    if (!mounted || _exiting || _stage == _Stage.grading) return;
    // Focus came back: any pending transient-loss pause is cancelled, so
    // closing an ad popup or the notification shade never pauses.
    _cancelTransientFocusLossPause();
    _reassertWakelock(force: true);
    if (!_leftExamForeground) return;
    if (_resumeDialogOpen || _resumeDialogScheduled || _exitDialogOpen) return;
    _leftExamForeground = false;
    _resumeDialogScheduled = true;
    WidgetsBinding.instance.addPostFrameCallback((_) {
      _resumeDialogScheduled = false;
      if (!mounted ||
          _exiting ||
          _stage == _Stage.grading ||
          _resumeDialogOpen ||
          _exitDialogOpen ||
          _leftExamForeground) {
        return;
      }
      unawaited(_promptResumeAfterBackgroundPause());
    });
    WidgetsBinding.instance.ensureVisualUpdate();
  }

  Future<void> _promptResumeAfterBackgroundPause() async {
    if (!mounted ||
        _exiting ||
        _resumeDialogOpen ||
        _exitDialogOpen ||
        _stage == _Stage.grading) {
      return;
    }
    _resumeDialogOpen = true;
    var shouldContinue = true;
    try {
      shouldContinue = await showExamResumeAfterPauseDialog(
        context,
        onDialogContextChanged: (ctx) => _resumeDialogContext = ctx,
      );
    } finally {
      _resumeDialogOpen = false;
      _resumeDialogContext = null;
    }
    if (!mounted || _exiting) return;
    if (shouldContinue) {
      unlockAudioOnUserGesture();
      if (_stage != _Stage.grading && _isPaused) {
        _setPaused(false, force: true);
      }
    } else {
      _exiting = true;
      await _stopAllExamMedia();
      if (!mounted) return;
      widget.onExit();
    }
  }

  void _togglePause() {
    unlockAudioOnUserGesture();
    if (_stage == _Stage.grading) return;
    _setPaused(!_isPaused);
  }

  void _setPlaybackSpeed(double speed) {
    if (widget.config.strictExamMode) return;
    unlockAudioOnUserGesture();
    final clamped = speed.clamp(0.5, 2.0);
    setState(() {
      _playbackSpeed = clamped;
      _lastClockTick = DateTime.now();
      _lastSubtitleTick = DateTime.now();
    });
    unawaited(_player.setPlaybackRate(_effectivePlayerRate));
  }

  void _cancelBeepWait() {
    _beepWaitTimer?.cancel();
    _beepWaitTimer = null;
    final completer = _beepWaitCompleter;
    _beepWaitCompleter = null;
    if (completer != null && !completer.isCompleted) {
      completer.complete(false);
    }
  }

  void _stopClock() {
    _clockTimer?.cancel();
    _clockTimer = null;
    _cancelBeepWait();
    _lastClockTick = null;
  }

  /// Starts a unified virtual-time countdown honoring [_isPaused], [_waitingForMedia],
  /// and [_playbackSpeed].
  void _startVirtualCountdown(
    int durationMs, {
    bool advanceOnZero = true,
    int graceMs = 0,
    int? initialRemainMs,
  }) {
    if (!mounted) return;
    // Exactly one countdown timer ever drives the exam: starting a new
    // one always cancels the previous instead of running in parallel.
    _stopClock();
    _videoClockActive = false;
    final safeTotal = math.max(100, durationMs);
    var graceLeftMs = math.max(0, graceMs);
    final epoch = _stageEpoch;
    _lastClockTick = DateTime.now();
    setState(() {
      _waitingForMedia = false;
      _totalMs = safeTotal;
      _remainMs = (initialRemainMs ?? safeTotal).clamp(0, safeTotal);
    });
    _clockTimer = Timer.periodic(const Duration(milliseconds: 50), (t) {
      if (!mounted || epoch != _stageEpoch) {
        t.cancel();
        return;
      }
      if (!_isPaused && isWebDocumentHidden()) {
        _handleExamFocusLost(fromInactiveOnly: false);
        return;
      }
      final now = DateTime.now();
      final prev = _lastClockTick ?? now;
      _lastClockTick = now;
      if (_isPaused || _waitingForMedia) return;
      _reassertWakelock();

      final rawDelta = now.difference(prev).inMilliseconds;
      if (rawDelta <= 0) return;

      final virtualDelta = (rawDelta * _playbackSpeed).round();
      if (_remainMs > 0) {
        if (virtualDelta <= 0) return;
        final nextRemain = (_remainMs - virtualDelta).clamp(0, _totalMs);
        final prevSec = _remainSec;
        _remainMs = nextRemain;
        final nextSec = _remainSec;
        if (nextSec != prevSec || nextRemain == 0 || (nextRemain % 250 < 60)) {
          setState(() {});
        }
        if (nextRemain > 0) return;
      }

      if (graceLeftMs > 0) {
        graceLeftMs = math.max(0, graceLeftMs - rawDelta);
        return;
      }
      t.cancel();
      if (advanceOnZero) {
        _advanceStage();
      }
    });
  }

  /// Keeps a video-driven stage displaying exact spinner until `onPlaybackReady`,
  /// then tracks the exact video position and duration without premature wall-clock cutoff.
  void _prepareVideoDrivenCountdown({required int fallbackMs}) {
    _stopClock();
    _videoClockActive = true;
    final safeFallback = math.max(1000, fallbackMs);
    setState(() {
      _waitingForMedia = true;
      _totalMs = safeFallback;
      _remainMs = safeFallback;
    });
  }

  void _onVideoReady() {
    if (!mounted || !_videoClockActive) return;
    if (_waitingForMedia) {
      setState(() => _waitingForMedia = false);
    }
  }

  void _onVideoDurationMs(int exactMs) {
    if (!mounted || exactMs < 500) return;
    if (_stage != _Stage.aListen &&
        _stage != _Stage.aListenAgain &&
        _stage != _Stage.aRecord) {
      return;
    }
    _measuredPartAVideoMs = exactMs;
    setState(() {
      final wasWaiting = _waitingForMedia;
      _totalMs = exactMs;
      if (wasWaiting || _remainMs > exactMs) {
        _remainMs = exactMs;
      }
    });
  }

  void _syncVideoPositionMs(int relativePosMs) {
    if (!mounted || !_videoClockActive) return;
    if (_stage != _Stage.aListen &&
        _stage != _Stage.aListenAgain &&
        _stage != _Stage.aRecord) {
      return;
    }
    final nextRemain = (_totalMs - relativePosMs).clamp(0, _totalMs);
    if (_waitingForMedia || (nextRemain - _remainMs).abs() >= 100 || nextRemain == 0) {
      setState(() {
        _waitingForMedia = false;
        _remainMs = nextRemain;
      });
    }
  }

  /// Waits for beep audio playback in real pause-aware time (never scaled by playbackSpeed)
  /// so high practice speeds never truncate the cue and frame stalls cannot skip past it.
  Future<bool> _waitBeepPlayback(
    int epoch, {
    required Future<void> beepCompleted,
    required int minMs,
    required int maxMs,
  }) {
    _cancelBeepWait();
    if (!mounted || epoch != _stageEpoch) {
      return Future.value(false);
    }
    final safeMin = math.max(0, minMs);
    final safeMax = math.max(safeMin, maxMs);
    if (safeMax <= 0) {
      return Future.value(true);
    }
    final completer = Completer<bool>();
    _beepWaitCompleter = completer;
    var elapsedMs = 0;
    var completedAtMs = -1;
    unawaited(
      beepCompleted.then((_) {
        if (completedAtMs < 0) {
          completedAtMs = elapsedMs;
        }
      }),
    );
    _beepWaitTimer = Timer.periodic(const Duration(milliseconds: 40), (t) {
      if (!mounted || epoch != _stageEpoch) {
        t.cancel();
        if (identical(_beepWaitTimer, t)) _beepWaitTimer = null;
        if (identical(_beepWaitCompleter, completer)) _beepWaitCompleter = null;
        if (!completer.isCompleted) completer.complete(false);
        return;
      }
      if (!_isPaused && isWebDocumentHidden()) {
        _handleExamFocusLost(fromInactiveOnly: false);
        return;
      }
      if (_isPaused) {
        return;
      }
      elapsedMs += 40;
      final doneByEvent =
          completedAtMs >= 0 && elapsedMs >= safeMin && elapsedMs >= completedAtMs + 60;
      if (doneByEvent || elapsedMs >= safeMax) {
        t.cancel();
        if (identical(_beepWaitTimer, t)) _beepWaitTimer = null;
        if (identical(_beepWaitCompleter, completer)) _beepWaitCompleter = null;
        if (!completer.isCompleted) completer.complete(true);
      }
    });
    return completer.future;
  }

  void _startSubtitleTicker() {
    _subtitleTicker?.cancel();
    _subtitleElapsedMs = 0;
    _lastSubtitleTick = DateTime.now();
    _subtitleTicker = Timer.periodic(const Duration(milliseconds: 80), (t) {
      if (!mounted) {
        t.cancel();
        return;
      }
      if (!_isPaused && isWebDocumentHidden()) {
        _handleExamFocusLost(fromInactiveOnly: false);
        return;
      }
      final now = DateTime.now();
      final prev = _lastSubtitleTick ?? now;
      _lastSubtitleTick = now;
      if (_isPaused || _waitingForMedia) return;
      _subtitleElapsedMs += now.difference(prev).inMilliseconds * _playbackSpeed;
      setState(() {});
    });
  }

  void _stopSubtitleTicker() {
    _subtitleTicker?.cancel();
    _subtitleTicker = null;
    _lastSubtitleTick = null;
    _subtitleElapsedMs = 0;
  }

  void _playPartAFallbackAudio(int epoch, {required int fallbackMs}) {
    final startSec = paper.effectivePartAListenStartSec ?? 0;
    final endSec = paper.effectivePartAListenEndSec ??
        (startSec + paper.resolvedPartAListenSec);
    final hasLocalPartA =
        paper.audioAssets[paper.partA.modelAudio]?.isNotEmpty ?? false;
    if (hasLocalPartA) {
      unawaited(
        _playPaperAudio(
          paper.partA.modelAudio,
          epoch,
          fallbackMs: fallbackMs,
        ),
      );
      return;
    }
    final pid = paper.id.trim();
    if (RegExp(r'^20\d{2}-[A-F]$').hasMatch(pid)) {
      unawaited(
        _playRemoteAudioSegment(
          epoch: epoch,
          assetKey: paper.partA.modelAudio,
          audioUrls: [
            'https://api.opencelst.cv/api/media/paper-audio/${Uri.encodeComponent(pid)}/partA',
          ],
          startSec: startSec,
          endSec: endSec,
          fallbackMs: fallbackMs,
        ),
      );
      return;
    }
    if (paper.partA.videoUrl != null && paper.partA.videoUrl!.trim().isNotEmpty) {
      unawaited(
        _playRemoteAudioSegment(
          epoch: epoch,
          assetKey: paper.partA.modelAudio,
          audioUrls: [paper.partA.videoUrl!.trim()],
          startSec: startSec,
          endSec: endSec,
          fallbackMs: fallbackMs,
        ),
      );
      return;
    }
    _startVirtualCountdown(fallbackMs);
  }

  void _activatePartAFallback() {
    if (!mounted || _partAVideoFallback) return;
    final epoch = _stageEpoch;
    setState(() {
      _partAVideoFallback = true;
      _videoClockActive = false;
      _waitingForMedia = false;
    });
    if (_stage == _Stage.aListen || _stage == _Stage.aListenAgain) {
      if (paper.hasPartASubtitleTimeline) {
        _startSubtitleTicker();
      }
      _playPartAFallbackAudio(
        epoch,
        fallbackMs: _measuredPartAVideoMs ?? (paper.resolvedPartAListenSec * 1000),
      );
    } else if (_stage == _Stage.aRecord) {
      if (!_partARecordingStarted) return;
      if (paper.hasPartASubtitleTimeline) {
        _startSubtitleTicker();
      }
      _startVirtualCountdown(
        _remainMs > 1000 ? _remainMs : paper.resolvedPartARecordSec * 1000,
      );
    }
  }

  Future<void> _playSystemPrompt(
    String promptKey,
    String bundledAssetPath,
    int epoch, {
    required int fallbackMs,
  }) async {
    final overridePath = paper.prompts[promptKey];
    if (overridePath != null && (paper.audioAssets[overridePath]?.isNotEmpty ?? false)) {
      await _playPaperAudio(overridePath, epoch, fallbackMs: fallbackMs);
      return;
    }
    await _playBundledAudio(bundledAssetPath, epoch, fallbackMs: fallbackMs);
  }

  Future<void> _playBundledAudio(
    String assetPath,
    int epoch, {
    required int fallbackMs,
  }) async {
    final speedFactor = _promptSpeedFactorForStage(_stage);
    final scaledFallbackMs = (fallbackMs / speedFactor).round();
    setState(() {
      _waitingForMedia = true;
      _totalMs = scaledFallbackMs;
      _remainMs = scaledFallbackMs;
    });
    try {
      var bytes = _bundledAudioCache[assetPath];
      if (bytes == null) {
        bytes = (await rootBundle.load(assetPath)).buffer.asUint8List();
        _bundledAudioCache[assetPath] = bytes;
      }
      if (!mounted || epoch != _stageEpoch) return;
      if (_isPaused && !(await _waitUntilResumed(epoch))) return;
      await _player.setVolume(_volume);
      await _player.setPlaybackRate(
        (_playbackSpeed * speedFactor).clamp(0.5, 2.5),
      );
      if (!mounted || epoch != _stageEpoch) return;
      if (_isPaused && !(await _waitUntilResumed(epoch))) return;
      final mark = _markAudioStart();
      final dur = await _player.playBytes(bytes, mimeType: 'audio/mpeg');
      if (!mounted || epoch != _stageEpoch) return;
      _pausePlayerIfStillPaused();
      final rawMs = (dur != null && dur.inMilliseconds >= 500)
          ? dur.inMilliseconds
          : fallbackMs;
      final exactMs = (rawMs / speedFactor).round();
      _startVirtualCountdown(
        exactMs,
        graceMs: 1500,
        initialRemainMs:
            _remainAfterAudioStart(mark, exactMs, graceMs: 1500),
      );
    } catch (_) {
      if (!mounted || epoch != _stageEpoch) return;
      _startVirtualCountdown(scaledFallbackMs);
    }
  }

  List<String> _withVpsPaperAudioProxy(List<String> rawUrls, String partName) {
    final out = <String>[];
    final pid = paper.id.trim();
    final isBuiltInReal = RegExp(r'^20\d{2}-[A-F]$').hasMatch(pid);
    // Prefer VPS cached media URLs first (reliable in mainland China vs jsDelivr/raw.githubusercontent)
    for (final u in rawUrls) {
      if (u.contains('opencelst.cv') && !out.contains(u)) {
        out.add(u);
      }
    }
    if (isBuiltInReal) {
      final proxyUrl =
          'https://api.opencelst.cv/api/media/paper-audio/${Uri.encodeComponent(pid)}/$partName';
      if (!out.contains(proxyUrl)) out.add(proxyUrl);
    }
    for (final u in rawUrls) {
      final t = u.trim();
      if (t.isNotEmpty && !out.contains(t)) out.add(t);
    }
    return out;
  }

  Future<void> _playRemoteAudioSegment({
    required int epoch,
    required String assetKey,
    required List<String> audioUrls,
    double? startSec,
    double? endSec,
    required int fallbackMs,
  }) async {
    final bytes = paper.audioAssets[assetKey];
    if (bytes != null && bytes.isNotEmpty) {
      await _playPaperAudio(assetKey, epoch, fallbackMs: fallbackMs);
      return;
    }
    final lowerKey = assetKey.toLowerCase();
    final partTag = lowerKey.contains('parta')
        ? 'partA'
        : (lowerKey.contains('partc') ? 'partC' : 'partB');
    final effectiveUrls = _withVpsPaperAudioProxy(audioUrls, partTag);
    if (effectiveUrls.isEmpty) {
      if (!mounted || epoch != _stageEpoch) return;
      _startVirtualCountdown(fallbackMs);
      return;
    }
    final expectedMs = (endSec != null && startSec != null && endSec > startSec)
        ? ((endSec - startSec) * 1000).round()
        : fallbackMs;
    setState(() {
      _waitingForMedia = true;
      _totalMs = expectedMs;
      _remainMs = expectedMs;
    });
    try {
      if (_isPaused && !(await _waitUntilResumed(epoch))) return;
      await _player.setVolume(_volume);
      await _player.setPlaybackRate(_playbackSpeed);
      if (!mounted || epoch != _stageEpoch) return;
      if (_isPaused && !(await _waitUntilResumed(epoch))) return;
      final mark = _markAudioStart();
      final dur = await _player.playUrlSegment(
        effectiveUrls,
        startSec: startSec ?? 0,
        endSec: endSec,
      );
      if (!mounted || epoch != _stageEpoch) return;
      if (dur == null) {
        // Retry once after a short delay with the alternate mirror order
        await Future<void>.delayed(const Duration(milliseconds: 250));
        if (!mounted || epoch != _stageEpoch) return;
        if (_isPaused && !(await _waitUntilResumed(epoch))) return;
        final retryUrls = effectiveUrls.length > 1
            ? [...effectiveUrls.sublist(1), effectiveUrls.first]
            : effectiveUrls;
        final retryMark = _markAudioStart();
        final retryDur = await _player.playUrlSegment(
          retryUrls,
          startSec: startSec ?? 0,
          endSec: endSec,
        );
        if (!mounted || epoch != _stageEpoch) return;
        _pausePlayerIfStillPaused();
        final exactMs = (endSec != null && startSec != null && endSec > startSec)
            ? expectedMs
            : ((retryDur != null && retryDur.inMilliseconds >= 500)
                ? retryDur.inMilliseconds
                : expectedMs);
        _startVirtualCountdown(
          exactMs,
          graceMs: 6500,
          initialRemainMs:
              _remainAfterAudioStart(retryMark, exactMs, graceMs: 6500),
        );
        return;
      }
      _pausePlayerIfStillPaused();
      final exactMs = (endSec != null && startSec != null && endSec > startSec)
          ? expectedMs
          : ((dur.inMilliseconds >= 500) ? dur.inMilliseconds : expectedMs);
      _startVirtualCountdown(
        exactMs,
        graceMs: 6500,
        initialRemainMs:
            _remainAfterAudioStart(mark, exactMs, graceMs: 6500),
      );
    } catch (_) {
      if (!mounted || epoch != _stageEpoch) return;
      _startVirtualCountdown(expectedMs);
    }
  }

  Future<void> _playPaperAudio(
    String key,
    int epoch, {
    int fallbackMs = 8000,
  }) async {
    final bytes = paper.audioAssets[key];
    if (bytes == null || bytes.isEmpty) {
      if (!mounted || epoch != _stageEpoch) return;
      _startVirtualCountdown(fallbackMs);
      return;
    }
    setState(() {
      _waitingForMedia = true;
      _totalMs = fallbackMs;
      _remainMs = fallbackMs;
    });
    try {
      if (_isPaused && !(await _waitUntilResumed(epoch))) return;
      await _player.setVolume(_volume);
      await _player.setPlaybackRate(_playbackSpeed);
      if (!mounted || epoch != _stageEpoch) return;
      if (_isPaused && !(await _waitUntilResumed(epoch))) return;
      final mime = key.toLowerCase().endsWith('.wav') ? 'audio/wav' : 'audio/mpeg';
      final mark = _markAudioStart();
      final dur = await _player.playBytes(bytes, mimeType: mime);
      if (!mounted || epoch != _stageEpoch) return;
      _pausePlayerIfStillPaused();
      final exactMs = (dur != null && dur.inMilliseconds >= 500)
          ? dur.inMilliseconds
          : fallbackMs;
      _startVirtualCountdown(
        exactMs,
        graceMs: 3000,
        initialRemainMs:
            _remainAfterAudioStart(mark, exactMs, graceMs: 3000),
      );
    } catch (_) {
      if (!mounted || epoch != _stageEpoch) return;
      _startVirtualCountdown(fallbackMs);
    }
  }

  /// Plays loud dual-harmonic beep at full volume BEFORE opening mic so mobile OS routing
  /// never ducks the cue into the quiet earpiece.
  Future<void> _playBeepAndRecord(
    int recordMs,
    int epoch, {
    VoidCallback? onRecordingStarted,
    bool useVideoClock = false,
  }) async {
    _waitingBeep = true;
    final beepDone = Completer<void>();
    StreamSubscription<void>? beepSub;
    try {
      if (_isPaused && !(await _waitUntilResumed(epoch))) return;
      final beepVol = _volume == 0 ? 0.0 : _volume.clamp(0.7, 1.0);
      beepSub = _player.onPlayerComplete.listen((_) {
        if (!beepDone.isCompleted) {
          beepDone.complete();
        }
      });
      final dur = await _player.playBeep(_beepWav, volume: beepVol);
      if (!mounted || epoch != _stageEpoch) return;
      _pausePlayerIfStillPaused();
      final beepDurMs =
          (dur != null && dur.inMilliseconds >= 100) ? dur.inMilliseconds : 460;
      final maxMs = dur != null ? math.max(beepDurMs + 540, 1000) : 480;
      final okWait = await _waitBeepPlayback(
        epoch,
        beepCompleted: beepDone.future,
        minMs: beepDurMs,
        maxMs: maxMs,
      );
      if (!okWait) return;
    } catch (_) {
      // Ignore beep failure so recording can still proceed.
    } finally {
      final sub = beepSub;
      beepSub = null;
      if (sub != null) {
        unawaited(sub.cancel().catchError((_) {}));
      }
      if (epoch == _stageEpoch) {
        _waitingBeep = false;
      }
    }
    if (!mounted || epoch != _stageEpoch) return;
    if (_isPaused && !(await _waitUntilResumed(epoch))) return;
    try {
      await _player.stop();
    } catch (_) {}
    if (!mounted || epoch != _stageEpoch) return;
    if (_isPaused && !(await _waitUntilResumed(epoch))) return;
    _requestingMicPermission = true;
    var started = false;
    try {
      started = await _recorder.start();
      if (!started && mounted && epoch == _stageEpoch) {
        await Future.delayed(const Duration(milliseconds: 200));
        if (!mounted || epoch != _stageEpoch) return;
        if (_isPaused && !(await _waitUntilResumed(epoch))) return;
        started = await _recorder.start();
      }
    } finally {
      _requestingMicPermission = false;
    }
    if (!mounted || epoch != _stageEpoch) {
      if (started) await _recorder.stop();
      return;
    }
    if (_isPaused && started) {
      _pauseRecorderIfStillPaused();
    }
    if (useVideoClock) {
      _prepareVideoDrivenCountdown(fallbackMs: recordMs);
      setState(() => _micReady = started);
      onRecordingStarted?.call();
    } else {
      setState(() => _micReady = started);
      onRecordingStarted?.call();
      _startVirtualCountdown(recordMs);
    }
  }

  Future<void> _enterStage(_Stage next) async {
    final epoch = ++_stageEpoch;
    _reassertWakelock(force: true);
    _stopClock();
    _stopSubtitleTicker();
    _waitingBeep = false;
    _videoClockActive = false;
    await _player.stop();
    if (!mounted || epoch != _stageEpoch) return;
    setState(() {
      _stage = next;
      _waitingForMedia = false;
      if (next == _Stage.aRecord) {
        _partARecordingStarted = false;
      }
      if (next == _Stage.aRecord ||
          next == _Stage.bAskRecord ||
          next == _Stage.bAnsRecord ||
          next == _Stage.cRecord) {
        _micReady = false;
      }
    });

    switch (next) {
      case _Stage.examIntro:
        unawaited(_playSystemPrompt('exam_intro', 'assets/audio/exam_intro.mp3', epoch, fallbackMs: 59650));

      // Part A
      case _Stage.aIntro:
        _partAVideoFallback = false;
        final partASrc = paper.effectivePartAVideoSource;
        if (partASrc != null) {
          unawaited(VideoSourceResolver.prefetchPartAVideo(partASrc));
        }
        unawaited(_playSystemPrompt('partA_intro', 'assets/audio/partA_intro.mp3', epoch, fallbackMs: 12253));
      case _Stage.aListen:
        final segMs = paper.resolvedPartAListenSec * 1000;
        if (paper.hasPartAVideo && !_partAVideoFallback) {
          setState(() => _partAVideoToken += 1);
          _prepareVideoDrivenCountdown(fallbackMs: segMs);
        } else {
          if (paper.hasPartASubtitleTimeline) {
            _startSubtitleTicker();
          }
          _playPartAFallbackAudio(epoch, fallbackMs: segMs);
        }
      case _Stage.aPrepPrompt:
        if (paper.partB.audioUrls.isNotEmpty) {
          unawaited(_player.prefetchUrls(_withVpsPaperAudioProxy(paper.partB.audioUrls, 'partB')));
        }
        unawaited(_playSystemPrompt('partA_prep', 'assets/audio/partA_prep.mp3', epoch, fallbackMs: 3523));
      case _Stage.aPrep:
        if (paper.partB.audioUrls.isNotEmpty) {
          unawaited(_player.prefetchUrls(_withVpsPaperAudioProxy(paper.partB.audioUrls, 'partB')));
        }
        _startVirtualCountdown(_partAPrepMs);
      case _Stage.aListenAgainPrompt:
        unawaited(
          _playSystemPrompt(
            'partA_listen_again',
            'assets/audio/partA_listen_again.mp3',
            epoch,
            fallbackMs: 6033,
          ),
        );
      case _Stage.aListenAgainCountdown:
        if (_partAListenAgainCountdownMs <= 0) {
          unawaited(_enterStage(_Stage.aListenAgain));
        } else {
          _startVirtualCountdown(_partAListenAgainCountdownMs);
        }
      case _Stage.aListenAgain:
        final segMs = _measuredPartAVideoMs ?? (paper.resolvedPartAListenSec * 1000);
        final hasLocalModelAudio =
            paper.audioAssets[paper.partA.modelAudio]?.isNotEmpty ?? false;
        if (hasLocalModelAudio) {
          unawaited(_playPaperAudio(paper.partA.modelAudio, epoch, fallbackMs: segMs));
        } else if (paper.hasPartAVideo && !_partAVideoFallback) {
          // Hidden audio-only reuse of the cached Part A video stream while showing pure text
          setState(() => _partAVideoToken += 1);
          _prepareVideoDrivenCountdown(fallbackMs: segMs);
        } else {
          if (paper.hasPartASubtitleTimeline) {
            _startSubtitleTicker();
          }
          _playPartAFallbackAudio(epoch, fallbackMs: segMs);
        }
      case _Stage.aRecordPrompt:
        unawaited(_playSystemPrompt('partA_record', 'assets/audio/partA_record.mp3', epoch, fallbackMs: 2973));
      case _Stage.aRecordCountdown:
        if (_partARecordCountdownMs <= 0) {
          unawaited(_enterStage(_Stage.aRecord));
        } else {
          _startVirtualCountdown(_partARecordCountdownMs);
        }
      case _Stage.aRecord:
        final hasRecWindow = paper.effectivePartARecordStartSec != null &&
            paper.effectivePartARecordEndSec != null &&
            paper.effectivePartARecordEndSec! > paper.effectivePartARecordStartSec!;
        final recMs = hasRecWindow
            ? ((paper.effectivePartARecordEndSec! - paper.effectivePartARecordStartSec!) * 1000)
                .round()
            : (_measuredPartAVideoMs ?? (paper.resolvedPartARecordSec * 1000));
        final useVideo = paper.hasPartAVideo && !_partAVideoFallback;
        setState(() {
          _totalMs = recMs;
          _remainMs = recMs;
          if (useVideo) {
            _partAVideoToken += 1;
          }
        });
        unawaited(
          _playBeepAndRecord(
            recMs,
            epoch,
            useVideoClock: useVideo,
            onRecordingStarted: () {
              if (!mounted || epoch != _stageEpoch) return;
              setState(() => _partARecordingStarted = true);
              if ((!paper.hasPartAVideo || _partAVideoFallback) &&
                  paper.hasPartASubtitleTimeline) {
                _startSubtitleTicker();
              }
            },
          ),
        );

      // Part B
      case _Stage.bIntro:
        if (paper.partB.audioUrls.isNotEmpty) {
          unawaited(_player.prefetchUrls(_withVpsPaperAudioProxy(paper.partB.audioUrls, 'partB')));
        }
        unawaited(_playSystemPrompt('partB_intro', 'assets/audio/partB_intro.mp3', epoch, fallbackMs: 20272));
      case _Stage.bScenarioPrep:
        if (paper.partB.audioUrls.isNotEmpty) {
          unawaited(_player.prefetchUrls(_withVpsPaperAudioProxy(paper.partB.audioUrls, 'partB')));
        }
        _startVirtualCountdown(_partBScenarioPrepMs);
      case _Stage.bCountdown321:
        if (_partBCountdownMs <= 0) {
          unawaited(_enterStage(_Stage.bDialogue));
        } else {
          _startVirtualCountdown(_partBCountdownMs);
        }
      case _Stage.bDialogue:
        unawaited(
          _playRemoteAudioSegment(
            epoch: epoch,
            assetKey: paper.partB.dialogueAudio,
            audioUrls: paper.partB.audioUrls,
            startSec: paper.partB.dialogueStartSec,
            endSec: paper.partB.dialogueEndSec,
            fallbackMs: 55000,
          ),
        );
      case _Stage.bAskPrompt:
        unawaited(_playSystemPrompt('partB_ask_prompt', 'assets/audio/partB_ask_prompt.mp3', epoch, fallbackMs: 10843));
      case _Stage.bAskPrep:
        final q = paper.partB.threeQuestions[_bIndex];
        _startVirtualCountdown((q.prepareSec > 0 ? q.prepareSec : paper.flow.partBAskPrepSec) * 1000);
      case _Stage.bAskRecord:
        final q = paper.partB.threeQuestions[_bIndex];
        final recMs = (q.recordSec > 0 ? q.recordSec : paper.flow.partBAskRecordSec) * 1000;
        setState(() {
          _totalMs = recMs;
          _remainMs = recMs;
        });
        unawaited(_playBeepAndRecord(recMs, epoch));
      case _Stage.bAskReply1:
      case _Stage.bAskReply2:
        final askItem = paper.partB.threeQuestions[_bIndex];
        unawaited(
          _playRemoteAudioSegment(
            epoch: epoch,
            assetKey: askItem.computerReplyAudio,
            audioUrls: paper.partB.audioUrls,
            startSec: askItem.replyStartSec,
            endSec: askItem.replyEndSec,
            fallbackMs: 8000,
          ),
        );
      case _Stage.bAskReplyGap:
        final askItem = paper.partB.threeQuestions[_bIndex];
        _startVirtualCountdown(paper.effectiveReplyGapMs(askItem));
      case _Stage.bAnsPrompt:
        unawaited(_playSystemPrompt('partB_ans_prompt', 'assets/audio/partB_ans_prompt.mp3', epoch, fallbackMs: 11463));
      case _Stage.bAnsLead:
        unawaited(_enterStage(_Stage.bAnsLeadGap));
      case _Stage.bAnsLeadGap:
        _startVirtualCountdown(paper.effectiveAnsLeadPauseMs());
      case _Stage.bAnsListen1:
      case _Stage.bAnsListen2:
        final ansItem = paper.partB.fiveAnswers[_bIndex];
        unawaited(
          _playRemoteAudioSegment(
            epoch: epoch,
            assetKey: ansItem.questionAudio,
            audioUrls: paper.partB.audioUrls,
            startSec: ansItem.questionStartSec,
            endSec: ansItem.questionEndSec,
            fallbackMs: 6000,
          ),
        );
      case _Stage.bAnsListenGap:
        final ansItem = paper.partB.fiveAnswers[_bIndex];
        _startVirtualCountdown(paper.effectiveQuestionGapMs(ansItem));
      case _Stage.bAnsPrep:
        final ansItem = paper.partB.fiveAnswers[_bIndex];
        _startVirtualCountdown((ansItem.prepareSec > 0 ? ansItem.prepareSec : paper.flow.partBAnsPrepSec) * 1000);
      case _Stage.bAnsRecord:
        final ansItem = paper.partB.fiveAnswers[_bIndex];
        final recMs =
            (ansItem.recordSec > 0 ? ansItem.recordSec : paper.flow.partBAnsRecordSec) * 1000;
        setState(() {
          _totalMs = recMs;
          _remainMs = recMs;
        });
        unawaited(_playBeepAndRecord(recMs, epoch));

      // Part C
      case _Stage.cIntro:
        if (paper.partC.audioUrls.isNotEmpty) {
          unawaited(_player.prefetchUrls(_withVpsPaperAudioProxy(paper.partC.audioUrls, 'partC')));
        }
        unawaited(_playSystemPrompt('partC_intro', 'assets/audio/partC_intro.mp3', epoch, fallbackMs: 11743));
      case _Stage.cPromptRead:
        if (paper.partC.audioUrls.isNotEmpty) {
          unawaited(_player.prefetchUrls(_withVpsPaperAudioProxy(paper.partC.audioUrls, 'partC')));
        }
        _startVirtualCountdown(_partCSynopsisReadMs);
      case _Stage.cListen1:
        unawaited(
          _playRemoteAudioSegment(
            epoch: epoch,
            assetKey: paper.partC.storyAudio,
            audioUrls: paper.partC.audioUrls,
            startSec: paper.partC.firstPlayStartSec,
            endSec: paper.partC.firstPlayEndSec,
            fallbackMs: 60000,
          ),
        );
      case _Stage.cListenGap:
        if (_partCInterPlayGapMs <= 0) {
          unawaited(_enterStage(_Stage.cListen2));
        } else {
          _startVirtualCountdown(_partCInterPlayGapMs);
        }
      case _Stage.cListen2:
        unawaited(
          _playRemoteAudioSegment(
            epoch: epoch,
            assetKey: paper.partC.storyAudio,
            audioUrls: paper.partC.audioUrls,
            startSec: paper.partC.secondPlayStartSec,
            endSec: paper.partC.secondPlayEndSec,
            fallbackMs: 60000,
          ),
        );
      case _Stage.cPrep:
        _startVirtualCountdown(_partCPrepMs);
      case _Stage.cRetellPrompt:
        unawaited(_playSystemPrompt('partC_retell', 'assets/audio/partC_retell.mp3', epoch, fallbackMs: 5203));
      case _Stage.cRetellCountdown:
        if (_partCRetellCountdownMs <= 0) {
          unawaited(_enterStage(_Stage.cRecord));
        } else {
          _startVirtualCountdown(_partCRetellCountdownMs);
        }
      case _Stage.cRecord:
        final recMs = _partCRecordMs;
        setState(() {
          _totalMs = recMs;
          _remainMs = recMs;
        });
        unawaited(_playBeepAndRecord(recMs, epoch));

      case _Stage.grading:
        await _finishAndGradeAll();
    }
  }

  Future<void> _advanceStage() async {
    if (_advancing) return;
    _advancing = true;
    _stopClock();
    try {
      switch (_stage) {
        case _Stage.examIntro:
          await _enterStage(_Stage.aIntro);

        // Part A: Intro -> Listen -> PrepPrompt -> Prep(60s) -> ListenAgainPrompt -> 5s -> ListenAgain
        //         -> RecordPrompt -> 5s -> Beep & Record -> Part B Intro
        case _Stage.aIntro:
          await _enterStage(_Stage.aListen);
        case _Stage.aListen:
          await _enterStage(_Stage.aPrepPrompt);
        case _Stage.aPrepPrompt:
          await _enterStage(_Stage.aPrep);
        case _Stage.aPrep:
          await _enterStage(_Stage.aListenAgainPrompt);
        case _Stage.aListenAgainPrompt:
          await _enterStage(_Stage.aListenAgainCountdown);
        case _Stage.aListenAgainCountdown:
          await _enterStage(_Stage.aListenAgain);
        case _Stage.aListenAgain:
          await _enterStage(_Stage.aRecordPrompt);
        case _Stage.aRecordPrompt:
          await _enterStage(_Stage.aRecordCountdown);
        case _Stage.aRecordCountdown:
          await _enterStage(_Stage.aRecord);
        case _Stage.aRecord:
          _partAAudio = await _recorder.stop();
          _player.markAudioSessionDirty();
          if (_section == ExamSection.partA) {
            await _enterStage(_Stage.grading);
          } else {
            await _enterStage(_Stage.bIntro);
          }

        // Part B: Intro -> ScenarioPrep(30s) -> Red 3-2-1 -> Dialogue(1x)
        //         -> AskPrompt -> 3x(20s->10s->reply1->[5s->reply2])
        //         -> AnsPrompt -> 5x([lead->2.7s]->listen1->[5s->listen2]->10s->10s)
        case _Stage.bIntro:
          await _enterStage(_Stage.bScenarioPrep);
        case _Stage.bScenarioPrep:
          await _enterStage(_Stage.bCountdown321);
        case _Stage.bCountdown321:
          await _enterStage(_Stage.bDialogue);
        case _Stage.bDialogue:
          if (paper.partB.threeQuestions.isNotEmpty) {
            await _enterStage(_Stage.bAskPrompt);
          } else if (paper.partB.fiveAnswers.isNotEmpty) {
            await _enterStage(_Stage.bAnsPrompt);
          } else {
            await _enterStage(_section == ExamSection.partB ? _Stage.grading : _Stage.cIntro);
          }
        case _Stage.bAskPrompt:
          _bIndex = 0;
          await _enterStage(_Stage.bAskPrep);
        case _Stage.bAskPrep:
          await _enterStage(_Stage.bAskRecord);
        case _Stage.bAskRecord:
          final item = paper.partB.threeQuestions[_bIndex];
          final rec = await _recorder.stop();
          _player.markAudioSessionDirty();
          _partBItems.add(RecordedOpenItem(
            label: '三问 第 ${_bIndex + 1} 题',
            taskType: '角色扮演-提问',
            prompt: item.promptZh,
            keyPoints: item.keyPoints,
            fullScore: 2.0,
            referenceAnswer: item.references.join(' / '),
            audio: rec,
          ));
          await _enterStage(_Stage.bAskReply1);
        case _Stage.bAskReply1:
          final askItem = paper.partB.threeQuestions[_bIndex];
          if (paper.effectiveReplyPlayCount(askItem) >= 2) {
            await _enterStage(_Stage.bAskReplyGap);
          } else if (_bIndex + 1 < paper.partB.threeQuestions.length) {
            _bIndex += 1;
            await _enterStage(_Stage.bAskPrep);
          } else if (paper.partB.fiveAnswers.isNotEmpty) {
            _bIndex = 0;
            await _enterStage(_Stage.bAnsPrompt);
          } else {
            await _enterStage(_section == ExamSection.partB ? _Stage.grading : _Stage.cIntro);
          }
        case _Stage.bAskReplyGap:
          await _enterStage(_Stage.bAskReply2);
        case _Stage.bAskReply2:
          if (_bIndex + 1 < paper.partB.threeQuestions.length) {
            _bIndex += 1;
            await _enterStage(_Stage.bAskPrep);
          } else if (paper.partB.fiveAnswers.isNotEmpty) {
            _bIndex = 0;
            await _enterStage(_Stage.bAnsPrompt);
          } else {
            await _enterStage(_section == ExamSection.partB ? _Stage.grading : _Stage.cIntro);
          }
        case _Stage.bAnsPrompt:
          _bIndex = 0;
          await _enterStage(_ansStartStageForIndex(0));
        case _Stage.bAnsLead:
          await _enterStage(_Stage.bAnsLeadGap);
        case _Stage.bAnsLeadGap:
          await _enterStage(_Stage.bAnsListen1);
        case _Stage.bAnsListen1:
          final ansItem = paper.partB.fiveAnswers[_bIndex];
          if (paper.effectiveQuestionPlayCount(ansItem) >= 2) {
            await _enterStage(_Stage.bAnsListenGap);
          } else {
            await _enterStage(_Stage.bAnsPrep);
          }
        case _Stage.bAnsListenGap:
          await _enterStage(_Stage.bAnsListen2);
        case _Stage.bAnsListen2:
          await _enterStage(_Stage.bAnsPrep);
        case _Stage.bAnsPrep:
          await _enterStage(_Stage.bAnsRecord);
        case _Stage.bAnsRecord:
          final item = paper.partB.fiveAnswers[_bIndex];
          final rec = await _recorder.stop();
          _player.markAudioSessionDirty();
          _partBItems.add(RecordedOpenItem(
            label: '五答 第 ${_bIndex + 1} 题',
            taskType: '角色扮演-盲听回答',
            prompt: item.questionEn,
            keyPoints: item.keyPoints,
            fullScore: 2.0,
            referenceAnswer: item.references.join(' / '),
            audio: rec,
          ));
          if (_bIndex + 1 < paper.partB.fiveAnswers.length) {
            _bIndex += 1;
            await _enterStage(_ansStartStageForIndex(_bIndex));
          } else {
            await _enterStage(_section == ExamSection.partB ? _Stage.grading : _Stage.cIntro);
          }

        // Part C: Intro -> PromptRead(15s) -> Listen1 -> 5s -> Listen2 -> Prep(60s)
        //         -> RetellPrompt -> 5s -> Record(120s)
        case _Stage.cIntro:
          await _enterStage(_Stage.cPromptRead);
        case _Stage.cPromptRead:
          await _enterStage(_Stage.cListen1);
        case _Stage.cListen1:
          await _enterStage(_Stage.cListenGap);
        case _Stage.cListenGap:
          await _enterStage(_Stage.cListen2);
        case _Stage.cListen2:
          await _enterStage(_Stage.cPrep);
        case _Stage.cPrep:
          await _enterStage(_Stage.cRetellPrompt);
        case _Stage.cRetellPrompt:
          await _enterStage(_Stage.cRetellCountdown);
        case _Stage.cRetellCountdown:
          await _enterStage(_Stage.cRecord);
        case _Stage.cRecord:
          final rec = await _recorder.stop();
          _player.markAudioSessionDirty();
          _partCItem = RecordedOpenItem(
            label: 'Part C 故事复述',
            taskType: '故事复述',
            prompt: paper.partC.storyHintZh,
            keyPoints: paper.partC.keyPoints,
            fullScore: paper.partC.fullScore,
            referenceAnswer: paper.partC.sampleAnswer ?? '',
            audio: rec,
          );
          await _enterStage(_Stage.grading);
        case _Stage.grading:
          break;
      }
    } finally {
      _advancing = false;
    }
  }

  Future<void> _finishAndGradeAll() async {
    final emptyAudio = RecordedAudio(
      pcmBytes: Uint8List(0),
      wavBytes: wrapPcm16kMonoAsWav(Uint8List(0)),
      durationMs: 0,
    );
    final bundle = ExamRecordingBundle(
      partAAudio: _partAAudio ?? emptyAudio,
      partBItems: List<RecordedOpenItem>.from(_partBItems),
      partCItem: _partCItem ??
          RecordedOpenItem(
            label: 'Part C 故事复述',
            taskType: '故事复述',
            prompt: paper.partC.storyHintZh,
            keyPoints: paper.partC.keyPoints,
            fullScore: paper.partC.fullScore,
            referenceAnswer: paper.partC.sampleAnswer ?? '',
            audio: emptyAudio,
          ),
    );
    setState(() {
      _gradeDone = 0;
      _gradeTotal = bundle.totalItems;
      _gradingHint = '正在统一评分...';
    });

    final elapsedMs = DateTime.now().difference(_startedAt).inMilliseconds;
    Future<ExamRecord> runGrade() => widget.evaluator.evaluateFullExamBatch(
          paper: paper,
          bundle: bundle,
          candidateNo: widget.config.candidateNo,
          elapsedMs: elapsedMs,
          section: _section,
          onProgress: (done, total, msg) {
            if (!mounted || _gradingInBackground) return;
            setState(() {
              _gradeDone = done;
              _gradeTotal = total;
              _gradingHint = msg;
            });
          },
        );

    ExamRecord? record;
    if (BackgroundGradingManager.shared.isConfigured) {
      final completer = Completer<ExamRecord>();
      final job = await BackgroundGradingManager.shared.enqueueAndRun(
        paper: paper,
        runUploadAndGrade: () async {
          try {
            final r = await runGrade();
            if (!completer.isCompleted) completer.complete(r);
            return r;
          } catch (e, st) {
            if (!completer.isCompleted) completer.completeError(e, st);
            rethrow;
          }
        },
      );
      if (job != null) {
        if (mounted) {
          setState(() {
            _activeGradingJob = job;
            _gradingHint = job.displayLabel;
          });
        }
        void syncQueueLabel() {
          if (!mounted || _gradingInBackground) return;
          final list = BackgroundGradingManager.shared.visibleJobs;
          final cur = list.where((e) => e.ticketId == job.ticketId).firstOrNull;
          if (cur != null && cur.status == GradingQueueStatus.queued) {
            setState(() => _gradingHint = cur.displayLabel);
          }
        }
        BackgroundGradingManager.shared.addListener(syncQueueLabel);
        try {
          record = await completer.future;
        } finally {
          BackgroundGradingManager.shared.removeListener(syncQueueLabel);
        }
        if (_gradingInBackground) {
          return;
        }
        await BackgroundGradingManager.shared.acknowledge(job.ticketId);
      }
    }
    record ??= await runGrade();
    if (!mounted || _exiting || _gradingInBackground) return;
    if (_exitDialogOpen) {
      final dlgCtx = _exitDialogContext;
      if (dlgCtx != null && dlgCtx.mounted) {
        Navigator.of(dlgCtx).pop(false);
      }
    }
    if (_resumeDialogOpen) {
      final dlgCtx = _resumeDialogContext;
      if (dlgCtx != null && dlgCtx.mounted) {
        Navigator.of(dlgCtx).pop(true);
      }
    }
    widget.onFinished(record);
  }

  Future<void> _stopAllExamMedia() async {
    _stageEpoch += 1;
    // Invalidate any queued pause/resume so it cannot land after the
    // stop and resurrect audio on the way out.
    _pauseGeneration += 1;
    _cancelTransientFocusLossPause();
    _stopClock();
    _stopSubtitleTicker();
    try {
      await _recorder.stop();
    } catch (_) {}
    try {
      await _player.stop();
    } catch (_) {}
  }

  Future<bool> _confirmExitExam() async {
    if (!mounted || _exiting || _exitDialogOpen) return false;
    _exitDialogOpen = true;
    final autoPaused = _stage != _Stage.grading && !_isPaused;
    if (autoPaused) {
      _setPaused(true, force: true);
    }
    var confirmed = false;
    try {
      confirmed = await showExamExitConfirmDialog(
        context,
        isGrading: _stage == _Stage.grading,
        onDialogContextChanged: (ctx) => _exitDialogContext = ctx,
      );
      return confirmed;
    } finally {
      _exitDialogOpen = false;
      _exitDialogContext = null;
      if (!confirmed && mounted && !_exiting && _stage != _Stage.grading) {
        if (_leftExamForeground && !_resumeDialogOpen) {
          _handleExamFocusRegained();
        } else if (autoPaused && _isPaused && !_resumeDialogOpen) {
          _setPaused(false, force: true);
        }
      }
    }
  }

  Future<void> _requestExitExam() async {
    final confirmed = await _confirmExitExam();
    if (!confirmed || !mounted || _exiting) return;
    _exiting = true;
    await _stopAllExamMedia();
    if (!mounted) return;
    widget.onExit();
  }

  Future<bool> _confirmWindowExit() async {
    final confirmed = await _confirmExitExam();
    if (!confirmed || !mounted) return false;
    _exiting = true;
    await _stopAllExamMedia();
    return true;
  }

  int get _partNumber {
    return switch (_stage) {
      _Stage.examIntro => 0,
      _Stage.aIntro ||
      _Stage.aListen ||
      _Stage.aPrepPrompt ||
      _Stage.aPrep ||
      _Stage.aListenAgainPrompt ||
      _Stage.aListenAgainCountdown ||
      _Stage.aListenAgain ||
      _Stage.aRecordPrompt ||
      _Stage.aRecordCountdown ||
      _Stage.aRecord =>
        1,
      _Stage.bIntro ||
      _Stage.bScenarioPrep ||
      _Stage.bCountdown321 ||
      _Stage.bDialogue ||
      _Stage.bAskPrompt ||
      _Stage.bAskPrep ||
      _Stage.bAskRecord ||
      _Stage.bAskReply1 ||
      _Stage.bAskReplyGap ||
      _Stage.bAskReply2 ||
      _Stage.bAnsPrompt ||
      _Stage.bAnsLead ||
      _Stage.bAnsLeadGap ||
      _Stage.bAnsListen1 ||
      _Stage.bAnsListenGap ||
      _Stage.bAnsListen2 ||
      _Stage.bAnsPrep ||
      _Stage.bAnsRecord =>
        2,
      _Stage.cIntro ||
      _Stage.cPromptRead ||
      _Stage.cListen1 ||
      _Stage.cListenGap ||
      _Stage.cListen2 ||
      _Stage.cPrep ||
      _Stage.cRetellPrompt ||
      _Stage.cRetellCountdown ||
      _Stage.cRecord =>
        3,
      _Stage.grading => 4,
    };
  }

  String get _headerTitle {
    if (_section.isSectionTraining && _partNumber != 4) {
      return '${_section.shortLabel} 特训';
    }
    return switch (_partNumber) {
      0 => '英语听说考试',
      1 => 'Part A 模仿朗读',
      2 => 'Part B 角色扮演',
      3 => 'Part C 故事复述',
      _ => '正在评卷',
    };
  }

  @override
  Widget build(BuildContext context) {
    final desktop = isDesktopLandscape(context);
    final (fState, fTitle, fStageText) = _footerMeta();
    final elapsedSec = (_totalSec - _remainSec).clamp(0, _totalSec);

    final strict = widget.config.strictExamMode;
    return BackNavigationGuard(
      onBackRequested: _requestExitExam,
      enableWebBeforeUnload: true,
      onConfirmAppExit: _confirmWindowExit,
      child: Scaffold(
        body: Column(
          children: [
            CelstTopBar(
              title: _headerTitle,
              activePart: _partNumber,
              volume: _volume,
              showExit: true,
              onExit: _requestExitExam,
              playbackSpeed:
                  (_stage == _Stage.grading || strict) ? null : _playbackSpeed,
              onPlaybackSpeedChanged: (_stage == _Stage.grading || strict)
                  ? null
                  : _setPlaybackSpeed,
              isPaused: (_stage == _Stage.grading || strict) ? null : _isPaused,
              onTogglePause:
                  (_stage == _Stage.grading || strict) ? null : _togglePause,
              onSkipStep:
                  (_stage == _Stage.grading || strict) ? null : _advanceStage,
              showVolumeControl: _stage != _Stage.grading,
              onVolumeChanged: _stage == _Stage.grading
                  ? null
                  : (v) async {
                      setState(() => _volume = v);
                      await _player.setVolume(v);
                    },
            ),
            Expanded(
              child: _buildStageBody(desktop),
            ),
            if (_stage != _Stage.grading &&
                _stage != _Stage.examIntro &&
                _stage != _Stage.bCountdown321)
              CelstExamFooter(
                state: fState,
                statusTitle: _isPaused ? '已暂停' : fTitle,
                stageText: fStageText,
                progressRight: _stage == _Stage.bAnsLeadGap
                    ? ''
                    : '${formatMmSs(elapsedSec)} / ${formatMmSs(_totalSec)}',
                progressPct: _stage == _Stage.bAnsLeadGap ? 0.0 : _progressPct,
                remainingSec: _stage == _Stage.bAnsLeadGap ? 0 : _remainSec,
                isLoading: _waitingForMedia,
                isPaused: _isPaused,
                waveLevels: _waveLevels,
              ),
          ],
        ),
      ),
    );
  }

  Widget _buildStageBody(bool desktop) {
    final p = CelstColors.of(context);
    switch (_stage) {
      case _Stage.grading:
        return _buildGradingView();
      case _Stage.examIntro:
        return _buildIntroView(desktop);
      case _Stage.aIntro:
        return _buildPartIntroView(
          desktop,
          'PART A Reading Aloud',
          _kPartAIntroText,
        );
      case _Stage.aPrepPrompt:
        return _buildBilingualInstructionView(
          desktop,
          heading: 'Part A · 准备朗读',
          enText: _kPartAPrepEn,
          zhText: _kPartAPrepZh,
        );
      case _Stage.aListenAgainPrompt:
      case _Stage.aListenAgainCountdown:
        return _buildBilingualInstructionView(
          desktop,
          heading: 'Part A · 再听一遍',
          enText: _kPartAListenAgainEn,
          zhText: _kPartAListenAgainZh,
          countdownSec: _stage == _Stage.aListenAgainCountdown ? _remainSec : null,
        );
      case _Stage.aRecordPrompt:
      case _Stage.aRecordCountdown:
        return _buildBilingualInstructionView(
          desktop,
          heading: 'Part A · 开始录音',
          enText: _kPartARecordEn,
          zhText: _kPartARecordZh,
          countdownSec: _stage == _Stage.aRecordCountdown ? _remainSec : null,
        );
      case _Stage.aRecord:
        if (!_partARecordingStarted) {
          return _buildBilingualInstructionView(
            desktop,
            heading: 'Part A · 开始录音',
            enText: _kPartARecordEn,
            zhText: _kPartARecordZh,
          );
        }
        return _buildPartAView(desktop);
      case _Stage.bIntro:
        return _buildPartIntroView(
          desktop,
          'PART B Role Play',
          _kPartBIntroText,
        );
      case _Stage.bCountdown321:
        // Authentic real-exam layout: full-screen red 3-2-1 overlaid on scenario page.
        return Stack(
          fit: StackFit.expand,
          children: [
            SingleChildScrollView(
              padding: EdgeInsets.all(desktop ? 28 : 14),
              child: Center(
                child: ConstrainedBox(
                  constraints: BoxConstraints(maxWidth: desktop ? kDesktopMaxWidth : 600),
                  child: _buildPartBView(desktop),
                ),
              ),
            ),
            Positioned.fill(
              child: IgnorePointer(
                child: ColoredBox(
                  color: p.isDark
                      ? Colors.black.withValues(alpha: 0.35)
                      : Colors.white.withValues(alpha: 0.25),
                  child: _buildBigCountdownView(),
                ),
              ),
            ),
          ],
        );
      case _Stage.bAskPrompt:
        return _buildBilingualInstructionView(
          desktop,
          heading: 'Part B · Ask Three Questions',
          enText: _kPartBAskPromptText,
          zhText: _kPartBAskPromptZh,
        );
      case _Stage.bAnsPrompt:
        return _buildBilingualInstructionView(
          desktop,
          heading: 'Part B · Answer Five Questions',
          enText: _kPartBAnsPromptText,
          zhText: _kPartBAnsPromptZh,
        );
      case _Stage.cIntro:
        return _buildPartIntroView(
          desktop,
          'PART C Retelling',
          _kPartCIntroText,
        );
      case _Stage.cRetellPrompt:
      case _Stage.cRetellCountdown:
        return _buildBilingualInstructionView(
          desktop,
          heading: 'Part C · 开始复述',
          enText: _kPartCRetellEn,
          zhText: _kPartCRetellZh,
          countdownSec: _stage == _Stage.cRetellCountdown ? _remainSec : null,
        );
      default:
        if (_partNumber == 1) {
          return _buildPartAView(desktop);
        }
        if (_partNumber == 3) {
          return Padding(
            padding: EdgeInsets.all(desktop ? 24 : 10),
            child: Center(
              child: ConstrainedBox(
                constraints: BoxConstraints(maxWidth: desktop ? kDesktopMaxWidth : 600),
                child: _buildPartCView(desktop),
              ),
            ),
          );
        }
        return SingleChildScrollView(
          padding: EdgeInsets.all(desktop ? 28 : 14),
          child: Center(
            child: ConstrainedBox(
              constraints: BoxConstraints(maxWidth: desktop ? kDesktopMaxWidth : 600),
              child: _buildPartBView(desktop),
            ),
          ),
        );
    }
  }

  Widget _buildBigCountdownView() {
    final digit = (_remainSec <= 0 ? 1 : _remainSec).clamp(1, 3);
    return LayoutBuilder(
      builder: (context, constraints) {
        final shortest = math.min(constraints.maxWidth, constraints.maxHeight);
        final fontSize = (shortest * 0.52).clamp(120.0, 320.0);
        return Center(
          child: Text(
            '$digit',
            key: ValueKey('big-countdown-$digit'),
            style: TextStyle(
              fontSize: fontSize,
              fontWeight: FontWeight.w900,
              color: CelstColors.red,
              height: 1.0,
              fontFeatures: const [FontFeature.tabularFigures()],
            ),
          ),
        );
      },
    );
  }

  (ExamFooterState, String, String) _footerMeta() {
    final askTotal = paper.partB.threeQuestions.length;
    final ansTotal = paper.partB.fiveAnswers.length;
    final elapsedSec = (_totalSec - _remainSec).clamp(0, _totalSec);
    return switch (_stage) {
      _Stage.examIntro => (ExamFooterState.listen, '请等待', '开场说明'),
      _Stage.aIntro => (ExamFooterState.listen, '听指令', 'Part A · 题型说明'),
      _Stage.aListen => (
          ExamFooterState.listen,
          _waitingForMedia ? '加载中' : '观看视频',
          'Part A · 观看视频',
        ),
      _Stage.aPrepPrompt => (ExamFooterState.listen, '听指令', 'Part A · 准备指令'),
      _Stage.aPrep => (ExamFooterState.prep, '请等待', 'Part A · 练习朗读'),
      _Stage.aListenAgainPrompt => (ExamFooterState.listen, '听指令', 'Part A · 再听指令'),
      _Stage.aListenAgainCountdown => (ExamFooterState.prep, '准备时间', 'Part A · 即将再听一遍'),
      _Stage.aListenAgain => (
          ExamFooterState.listen,
          _waitingForMedia ? '加载中' : '听语音',
          'Part A · 再听一遍',
        ),
      _Stage.aRecordPrompt => (ExamFooterState.listen, '听指令', 'Part A · 录音指令'),
      _Stage.aRecordCountdown => (ExamFooterState.prep, '准备时间', 'Part A · 即将开始录音'),
      _Stage.aRecord => (
          _waitingForMedia
              ? ExamFooterState.prep
              : (_micReady ? ExamFooterState.record : ExamFooterState.prep),
          _waitingForMedia ? '加载中' : (_micReady ? '录音中' : '准备录音'),
          'Part A · 模仿朗读 $elapsedSec/$_totalSec',
        ),
      _Stage.bIntro => (ExamFooterState.listen, '听指令', 'Part B · 题型说明'),
      _Stage.bScenarioPrep => (ExamFooterState.prep, '阅读题目', 'Part B · 情景阅读'),
      _Stage.bCountdown321 => (ExamFooterState.prep, '准备时间', 'Part B · 即将播放对话'),
      _Stage.bDialogue => (
          ExamFooterState.listen,
          _waitingForMedia ? '加载中' : '听语音',
          'Part B · 听对话',
        ),
      _Stage.bAskPrompt => (ExamFooterState.listen, '听指令', 'Part B · 三问说明'),
      _Stage.bAskPrep => (ExamFooterState.prep, '准备时间', '三问 ${_bIndex + 1}/$askTotal · 准备提问'),
      _Stage.bAskRecord => (
          _micReady ? ExamFooterState.record : ExamFooterState.prep,
          _micReady ? '录音中' : '准备录音',
          '三问 ${_bIndex + 1}/$askTotal · $elapsedSec/$_totalSec',
        ),
      _Stage.bAskReply1 => (
          ExamFooterState.listen,
          _waitingForMedia ? '加载中' : '听语音',
          '三问 ${_bIndex + 1}/$askTotal · 计算机回答',
        ),
      _Stage.bAskReplyGap => (
          ExamFooterState.prep,
          '准备时间',
          '三问 ${_bIndex + 1}/$askTotal · 即将再听一遍回答',
        ),
      _Stage.bAskReply2 => (
          ExamFooterState.listen,
          _waitingForMedia ? '加载中' : '听语音',
          '三问 ${_bIndex + 1}/$askTotal · 计算机回答（第 2 遍）',
        ),
      _Stage.bAnsPrompt => (ExamFooterState.listen, '听指令', 'Part B · 五答说明'),
      _Stage.bAnsLead => (ExamFooterState.listen, '听语音', '五答 ${_bIndex + 1}/$ansTotal · 引导语'),
      _Stage.bAnsLeadGap => (ExamFooterState.listen, '听语音', '五答 ${_bIndex + 1}/$ansTotal · 即将提问'),
      _Stage.bAnsListen1 => (
          ExamFooterState.listen,
          _waitingForMedia ? '加载中' : '听语音',
          '五答 ${_bIndex + 1}/$ansTotal · 计算机提问',
        ),
      _Stage.bAnsListenGap => (
          ExamFooterState.prep,
          '准备时间',
          '五答 ${_bIndex + 1}/$ansTotal · 即将再听一遍提问',
        ),
      _Stage.bAnsListen2 => (
          ExamFooterState.listen,
          _waitingForMedia ? '加载中' : '听语音',
          '五答 ${_bIndex + 1}/$ansTotal · 计算机提问（第 2 遍）',
        ),
      _Stage.bAnsPrep => (ExamFooterState.prep, '准备时间', '五答 ${_bIndex + 1}/$ansTotal · 准备回答'),
      _Stage.bAnsRecord => (
          _micReady ? ExamFooterState.record : ExamFooterState.prep,
          _micReady ? '录音中' : '准备录音',
          '五答 ${_bIndex + 1}/$ansTotal · $elapsedSec/$_totalSec',
        ),
      _Stage.cIntro => (ExamFooterState.listen, '听指令', 'Part C · 题型说明'),
      _Stage.cPromptRead => (ExamFooterState.prep, '准备时间', 'Part C · 阅读梗概与关键词'),
      _Stage.cListen1 => (
          ExamFooterState.listen,
          _waitingForMedia ? '加载中' : '听语音',
          'Part C · 第 1 / 2 遍',
        ),
      _Stage.cListenGap => (ExamFooterState.prep, '准备时间', 'Part C · 即将听第 2 遍'),
      _Stage.cListen2 => (
          ExamFooterState.listen,
          _waitingForMedia ? '加载中' : '听语音',
          'Part C · 第 2 / 2 遍',
        ),
      _Stage.cPrep => (ExamFooterState.prep, '准备时间', 'Part C · 准备复述'),
      _Stage.cRetellPrompt => (ExamFooterState.listen, '听指令', 'Part C · 复述指令'),
      _Stage.cRetellCountdown => (ExamFooterState.prep, '准备时间', 'Part C · 即将开始复述'),
      _Stage.cRecord => (
          _micReady ? ExamFooterState.record : ExamFooterState.prep,
          _micReady ? '录音中' : '准备录音',
          'Part C · 故事复述 $elapsedSec/$_totalSec',
        ),
      _Stage.grading => (ExamFooterState.listen, '评卷中', '正在评分'),
    };
  }

  Widget _buildBilingualInstructionView(
    bool desktop, {
    required String heading,
    required String enText,
    required String zhText,
    int? countdownSec,
  }) {
    final p = CelstColors.of(context);
    return Center(
      child: SingleChildScrollView(
        padding: EdgeInsets.all(desktop ? 32 : 20),
        child: ConstrainedBox(
          constraints: BoxConstraints(maxWidth: desktop ? 820 : 520),
          child: Container(
            padding: EdgeInsets.symmetric(
              horizontal: desktop ? 44 : 24,
              vertical: desktop ? 44 : 30,
            ),
            decoration: CelstShape.squircleDecoration(
              radius: IosRadius.lg,
              color: p.secondaryGroupedBg,
              side: BorderSide(color: p.separator, width: 0.5),
            ),
            child: Column(
              mainAxisSize: MainAxisSize.min,
              children: [
                Container(
                  width: 56,
                  height: 56,
                  decoration: BoxDecoration(
                    color: countdownSec != null ? p.orangeBg : p.infoBg,
                    shape: BoxShape.circle,
                  ),
                  child: countdownSec != null
                      ? Center(
                          child: Text(
                            '$countdownSec',
                            style: TextStyle(
                              fontSize: 26,
                              fontWeight: FontWeight.w800,
                              color: p.orangeText,
                              fontFeatures: IosText.tabular,
                            ),
                          ),
                        )
                      : Icon(
                          Icons.volume_up_rounded,
                          size: 30,
                          color: p.accent,
                        ),
                ),
                const SizedBox(height: 18),
                Text(
                  heading,
                  textAlign: TextAlign.center,
                  style: TextStyle(
                    fontSize: desktop ? 22 : 18.5,
                    fontWeight: FontWeight.w700,
                    color: p.accentDark,
                  ),
                ),
                const SizedBox(height: 16),
                Text(
                  enText,
                  textAlign: TextAlign.center,
                  style: TextStyle(
                    fontSize: desktop ? 18 : 15.5,
                    height: 1.6,
                    fontWeight: FontWeight.w500,
                    color: p.label,
                  ),
                ),
                const SizedBox(height: 12),
                Text(
                  zhText,
                  textAlign: TextAlign.center,
                  style: TextStyle(
                    fontSize: desktop ? 16 : 14.5,
                    height: 1.55,
                    fontWeight: FontWeight.w600,
                    color: p.secondaryLabel,
                  ),
                ),
              ],
            ),
          ),
        ),
      ),
    );
  }

  Widget _buildPartIntroView(bool desktop, String heading, String body) {
    final p = CelstColors.of(context);
    return Center(
      child: SingleChildScrollView(
        padding: EdgeInsets.all(desktop ? 32 : 20),
        child: ConstrainedBox(
          constraints: BoxConstraints(maxWidth: desktop ? 820 : 500),
          child: Container(
            padding: EdgeInsets.symmetric(
              horizontal: desktop ? 44 : 24,
              vertical: desktop ? 48 : 34,
            ),
            decoration: BoxDecoration(
              color: p.surface,
              borderRadius: BorderRadius.circular(12),
              border: Border.all(color: p.border),
            ),
            child: Column(
              mainAxisSize: MainAxisSize.min,
              children: [
                Container(
                  width: 56,
                  height: 56,
                  decoration: BoxDecoration(
                    color: p.infoBg,
                    shape: BoxShape.circle,
                  ),
                  child: Icon(
                    Icons.volume_up_rounded,
                    size: 30,
                    color: p.accent,
                  ),
                ),
                const SizedBox(height: 22),
                Text(
                  heading,
                  textAlign: TextAlign.center,
                  style: TextStyle(
                    fontSize: desktop ? 26 : 21,
                    fontWeight: FontWeight.w800,
                    color: p.accentDark,
                  ),
                ),
                const SizedBox(height: 18),
                Text(
                  body,
                  textAlign: TextAlign.center,
                  style: TextStyle(
                    fontSize: desktop ? 18 : 15.5,
                    height: 1.65,
                    fontWeight: FontWeight.w500,
                    color: p.textPrimary,
                  ),
                ),
              ],
            ),
          ),
        ),
      ),
    );
  }

  Widget _buildIntroView(bool desktop) {
    final p = CelstColors.of(context);
    const parts = [
      (
        'Part A · Reading Aloud',
        'In this part, you are required to watch a video clip and read after the speaker in the video.',
      ),
      (
        'Part B · Role Play',
        'In this part, you are required to act as a role and complete three communicative tasks: listen to a speaker, ask the speaker three questions and then answer five questions from the computer acting as another role.',
      ),
      (
        'Part C · Retelling',
        'In this part, you are required to listen to a monologue, and then retell what you have heard in your own words.',
      ),
    ];

    return Center(
      child: SingleChildScrollView(
        padding: EdgeInsets.all(desktop ? 28 : 16),
        child: ConstrainedBox(
          constraints: BoxConstraints(maxWidth: desktop ? 980 : 520),
          child: Container(
            padding: EdgeInsets.symmetric(
              horizontal: desktop ? 40 : 20,
              vertical: desktop ? 36 : 24,
            ),
            decoration: BoxDecoration(
              color: p.surface,
              borderRadius: BorderRadius.circular(12),
              border: Border.all(color: p.border),
            ),
            child: Column(
              mainAxisSize: MainAxisSize.min,
              children: [
                Container(
                  width: desktop ? 56 : 48,
                  height: desktop ? 56 : 48,
                  decoration: BoxDecoration(
                    color: p.infoBg,
                    shape: BoxShape.circle,
                  ),
                  child: Icon(
                    Icons.volume_up_rounded,
                    size: desktop ? 30 : 26,
                    color: p.accent,
                  ),
                ),
                SizedBox(height: desktop ? 18 : 14),
                Text(
                  'Welcome to Computer-based English Listening and Speaking Test.',
                  textAlign: TextAlign.center,
                  style: TextStyle(
                    fontSize: desktop ? 23 : 18,
                    height: 1.35,
                    fontWeight: FontWeight.w800,
                    color: p.accentDark,
                  ),
                ),
                const SizedBox(height: 10),
                Text(
                  'CELST is a module of National Matriculation English Test (Guangdong Version), consisting of three parts.',
                  textAlign: TextAlign.center,
                  style: TextStyle(
                    fontSize: desktop ? 15 : 13.5,
                    height: 1.5,
                    fontWeight: FontWeight.w500,
                    color: p.textBody,
                  ),
                ),
                SizedBox(height: desktop ? 24 : 16),
                if (desktop)
                  IntrinsicHeight(
                    child: Row(
                      crossAxisAlignment: CrossAxisAlignment.stretch,
                      children: List.generate(parts.length, (i) {
                        final (title, desc) = parts[i];
                        return Expanded(
                          child: Container(
                            key: ValueKey('intro_part_card_$i'),
                            margin: EdgeInsets.only(right: i < 2 ? 14 : 0),
                            padding: const EdgeInsets.all(16),
                            decoration: BoxDecoration(
                              color: p.surfaceAlt,
                              borderRadius: BorderRadius.circular(10),
                              border: Border.all(color: p.border),
                            ),
                            child: Column(
                              crossAxisAlignment: CrossAxisAlignment.start,
                              children: [
                                Text(
                                  title,
                                  style: TextStyle(
                                    fontSize: 14,
                                    fontWeight: FontWeight.w700,
                                    color: p.accentDark,
                                  ),
                                ),
                                const SizedBox(height: 8),
                                Text(
                                  desc,
                                  style: TextStyle(
                                    fontSize: 13,
                                    height: 1.5,
                                    color: p.textPrimary,
                                  ),
                                ),
                              ],
                            ),
                          ),
                        );
                      }),
                    ),
                  )
                else
                  Column(
                    children: List.generate(parts.length, (i) {
                      final (title, desc) = parts[i];
                      return Container(
                        width: double.infinity,
                        margin: EdgeInsets.only(bottom: i < 2 ? 10 : 0),
                        padding: const EdgeInsets.all(13),
                        decoration: BoxDecoration(
                          color: p.surfaceAlt,
                          borderRadius: BorderRadius.circular(8),
                          border: Border.all(color: p.border),
                        ),
                        child: Column(
                          crossAxisAlignment: CrossAxisAlignment.start,
                          children: [
                            Text(
                              title,
                              style: TextStyle(
                                fontSize: 13.5,
                                fontWeight: FontWeight.w700,
                                color: p.accentDark,
                              ),
                            ),
                            const SizedBox(height: 4),
                            Text(
                              desc,
                              style: TextStyle(
                                fontSize: 12.5,
                                height: 1.45,
                                color: p.textPrimary,
                              ),
                            ),
                          ],
                        ),
                      );
                    }),
                  ),
              ],
            ),
          ),
        ),
      ),
    );
  }

  Widget _stepRow(
    List<(String, bool, bool)> items, {
    bool compactVertical = false,
  }) {
    final p = CelstColors.of(context);
    return Row(
      children: List.generate(items.length, (i) {
        final (label, active, done) = items[i];
        return Expanded(
          child: Container(
            margin: EdgeInsets.only(right: i < items.length - 1 ? 5 : 0),
            padding: EdgeInsets.symmetric(
              vertical: compactVertical ? 4 : 6,
              horizontal: 2,
            ),
            decoration: BoxDecoration(
              color: active
                  ? CelstColors.bluePrimary
                  : (done ? p.greenBg : p.surface),
              borderRadius: BorderRadius.circular(6),
              border: Border.all(
                color: active
                    ? CelstColors.blueDark
                    : (done ? p.greenBorder : p.border),
              ),
            ),
            child: Text(
              label,
              textAlign: TextAlign.center,
              maxLines: 1,
              overflow: TextOverflow.ellipsis,
              style: TextStyle(
                fontSize: 11.5,
                fontWeight: FontWeight.w700,
                color: active
                    ? Colors.white
                    : (done ? p.greenText : p.textMuted),
              ),
            ),
          ),
        );
      }),
    );
  }

  Widget _buildPartAView(bool desktop) {
    final p = CelstColors.of(context);
    final inListen = _stage == _Stage.aListen;
    final inPrep = _stage == _Stage.aPrep;
    final inListenAgain = _stage == _Stage.aListenAgain;
    final inRecord = _stage == _Stage.aRecord;

    final showVideo = paper.hasPartAVideo &&
        !_partAVideoFallback &&
        (_stage == _Stage.aListen || _stage == _Stage.aRecord);
    final showHiddenAudioVideo = _stage == _Stage.aListenAgain &&
        paper.hasPartAVideo &&
        !_partAVideoFallback &&
        !(paper.audioAssets[paper.partA.modelAudio]?.isNotEmpty ?? false);
    final showSubtitleStage =
        !showVideo && !inListenAgain && !inPrep && paper.hasPartASubtitleTimeline && (_stage == _Stage.aListen || _stage == _Stage.aRecord);

    final segStart = _stage == _Stage.aRecord
        ? paper.effectivePartARecordStartSec
        : paper.effectivePartAListenStartSec;
    final segEnd = _stage == _Stage.aRecord
        ? paper.effectivePartARecordEndSec
        : paper.effectivePartAListenEndSec;

    final desktopWideVideo =
        ExamFlowScreen.isDesktopPartAVideoViewport(MediaQuery.sizeOf(context)) &&
            (showVideo || showSubtitleStage);

    Widget content;
    if (showVideo) {
      final isRecording = _stage == _Stage.aRecord;
      content = Container(
        key: ExamFlowScreen.partAVideoStageKey,
        padding: desktopWideVideo
            ? EdgeInsets.zero
            : EdgeInsets.all(desktop ? 14 : 6),
        decoration: desktopWideVideo
            ? BoxDecoration(
                color: Colors.black,
                borderRadius: BorderRadius.circular(IosRadius.md),
                boxShadow: [
                  BoxShadow(
                    color: Colors.black.withValues(alpha: p.isDark ? 0.42 : 0.16),
                    blurRadius: 24,
                    offset: const Offset(0, 8),
                  ),
                ],
              )
            : BoxDecoration(
                color: p.surface,
                borderRadius: BorderRadius.circular(12),
                border: Border.all(
                  color: isRecording ? p.redBorder : p.border,
                  width: isRecording ? 1.5 : 1,
                ),
              ),
        foregroundDecoration: desktopWideVideo
            ? BoxDecoration(
                borderRadius: BorderRadius.circular(IosRadius.md),
                border: Border.all(
                  color: isRecording ? p.red : p.borderSubtle,
                  width: isRecording ? 2.0 : 1.0,
                ),
              )
            : null,
        child: PartAVideoPlayer(
          videoBytes: paper.partAVideoBytes,
          videoUrl: paper.partA.videoUrl,
          apiBaseUrl: 'https://api.opencelst.cv',
          videoSource: paper.effectivePartAVideoSource,
          externalAudioBytes: paper.audioAssets[paper.partA.modelAudio],
          subtitles: paper.partA.subtitles,
          volume: _volume,
          muted: isRecording,
          playing: !_isPaused && (_stage == _Stage.aListen || _partARecordingStarted),
          pauseListenable: _pausedNotifier,
          playbackRate: _playbackSpeed,
          showSubtitleOverlay: !paper.partA.burnedInSubtitles,
          startSec: segStart,
          endSec: segEnd,
          sourceBvid: paper.partA.sourceBvid,
          sourcePage: paper.partA.sourcePage,
          playToken: _partAVideoToken,
          compact: !desktop,
          borderRadius: desktopWideVideo ? IosRadius.md : IosRadius.lg,
          onPlaybackReady: _onVideoReady,
          onDurationMs: _onVideoDurationMs,
          onPositionMs: _syncVideoPositionMs,
          onCompleted: () {
            if (!mounted || _isPaused) return;
            if (_stage == _Stage.aListen || _stage == _Stage.aRecord) {
              _advanceStage();
            }
          },
          onVideoFailed: _activatePartAFallback,
        ),
      );
    } else if (showSubtitleStage) {
      content = _buildSubtitleTimelineStage(
        desktop,
        muted: _stage == _Stage.aRecord,
        wideVideoStage: desktopWideVideo,
      );
    } else {
      content = Stack(
        alignment: Alignment.center,
        children: [
          if (showHiddenAudioVideo)
            Positioned(
              left: 0,
              top: 0,
              width: 16,
              height: 16,
              child: IgnorePointer(
                child: Opacity(
                  opacity: 0.01,
                  child: PartAVideoPlayer(
                    videoBytes: paper.partAVideoBytes,
                    videoUrl: paper.partA.videoUrl,
                    apiBaseUrl: 'https://api.opencelst.cv',
                    videoSource: paper.effectivePartAVideoSource,
                    externalAudioBytes: paper.audioAssets[paper.partA.modelAudio],
                    subtitles: const [],
                    volume: _volume,
                    muted: false,
                    playing: !_isPaused,
                    pauseListenable: _pausedNotifier,
                    playbackRate: _playbackSpeed,
                    showSubtitleOverlay: false,
                    startSec: paper.effectivePartAListenStartSec,
                    endSec: paper.effectivePartAListenEndSec,
                    sourceBvid: paper.partA.sourceBvid,
                    sourcePage: paper.partA.sourcePage,
                    playToken: _partAVideoToken,
                    onPlaybackReady: _onVideoReady,
                    onDurationMs: _onVideoDurationMs,
                    onPositionMs: _syncVideoPositionMs,
                    onCompleted: () {
                      if (!mounted || _isPaused) return;
                      if (_stage == _Stage.aListenAgain) {
                        _advanceStage();
                      }
                    },
                    onVideoFailed: _activatePartAFallback,
                  ),
                ),
              ),
            ),
          SingleChildScrollView(
            child: Container(
              decoration: BoxDecoration(
                color: p.surface,
                borderRadius: BorderRadius.circular(10),
                border: Border.all(color: p.border),
              ),
              child: ClipRRect(
                borderRadius: BorderRadius.circular(9),
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.stretch,
                  children: [
                    Container(
                      height: 3,
                      color: inRecord ? p.red : p.accent,
                    ),
                    Padding(
                      padding: EdgeInsets.all(desktop ? 36 : 18),
                      child: _buildHighlightedPassage(
                        paper.partA.text,
                        paper.partA.highlightSentence,
                        desktop ? 22 : 17,
                      ),
                    ),
                  ],
                ),
              ),
            ),
          ),
        ],
      );
    }

    final mediaPad =
        desktopWideVideo ? MediaQuery.paddingOf(context) : EdgeInsets.zero;
    final outerPadding = desktopWideVideo
        ? EdgeInsets.fromLTRB(
            16 + mediaPad.left,
            8,
            16 + mediaPad.right,
            8,
          )
        : EdgeInsets.all(desktop ? 24 : 12);
    final stepMaxWidth = desktop ? kDesktopMaxWidth : 600.0;
    final contentMaxWidth =
        desktopWideVideo ? double.infinity : (desktop ? kDesktopMaxWidth : 600.0);

    return Padding(
      padding: outerPadding,
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          Center(
            child: ConstrainedBox(
              constraints: BoxConstraints(maxWidth: stepMaxWidth),
              child: _stepRow(
                [
                  ('听原音', inListen, inPrep || inListenAgain || inRecord),
                  ('准备', inPrep, inListenAgain || inRecord),
                  ('再听一遍', inListenAgain, inRecord),
                  ('朗读', inRecord, false),
                ],
                compactVertical: desktopWideVideo,
              ),
            ),
          ),
          SizedBox(height: desktopWideVideo ? 8 : (desktop ? 16 : 10)),
          Expanded(
            child: Center(
              child: ConstrainedBox(
                constraints: BoxConstraints(maxWidth: contentMaxWidth),
                child: content,
              ),
            ),
          ),
        ],
      ),
    );
  }

  /// 16:9 subtitle-synced stage used when remote Part A video is offline/blocked or unavailable.
  Widget _buildSubtitleTimelineStage(
    bool desktop, {
    required bool muted,
    bool wideVideoStage = false,
  }) {
    final cues = SubtitleCue.normalizeForDisplay(paper.partA.subtitles);
    final activeCue = SubtitleCue.activeTextAt(cues, _subtitleElapsedMs.round());
    final totalMs = cues.isNotEmpty
        ? cues.last.endMs
        : (_totalMs).clamp(1000, 300000);
    final progress = totalMs > 0 ? (_subtitleElapsedMs / totalMs).clamp(0.0, 1.0) : 0.0;
    final bvid = paper.partA.sourceBvid;
    final page = paper.partA.sourcePage;

    final p = CelstColors.of(context);
    final outerRadius = wideVideoStage ? IosRadius.md : 22.0;
    final innerRadius = wideVideoStage ? IosRadius.md : 18.0;
    return Container(
      key: ExamFlowScreen.partAVideoStageKey,
      padding: wideVideoStage ? EdgeInsets.zero : EdgeInsets.all(desktop ? 14 : 6),
      decoration: BoxDecoration(
        color: p.secondaryGroupedBg,
        borderRadius: BorderRadius.circular(outerRadius),
        border: wideVideoStage
            ? null
            : Border.all(
                color: muted ? p.redBorder : p.borderSubtle,
                width: muted ? 1.5 : 0.7,
              ),
      ),
      foregroundDecoration: wideVideoStage
          ? BoxDecoration(
              borderRadius: BorderRadius.circular(outerRadius),
              border: Border.all(
                color: muted ? p.red : p.borderSubtle,
                width: muted ? 2.0 : 1.0,
              ),
            )
          : null,
      child: ClipRRect(
        borderRadius: BorderRadius.circular(innerRadius),
        child: AspectRatio(
          aspectRatio: 16 / 9,
          child: Container(
            decoration: BoxDecoration(
              gradient: LinearGradient(
                begin: Alignment.topLeft,
                end: Alignment.bottomRight,
                colors: [p.indigo, p.accent, p.teal],
              ),
            ),
            child: LayoutBuilder(
              builder: (context, constraints) {
                final hPad = desktop ? 36.0 : 16.0;
                final availWidth = (constraints.maxWidth - hPad * 2)
                    .clamp(120.0, wideVideoStage ? 1680.0 : 1200.0);
                final baseSize = wideVideoStage
                    ? (constraints.maxWidth * 0.024).clamp(18.0, 30.0)
                    : (desktop ? 21.0 : 14.5);
                final displayText =
                    activeCue ?? (muted ? '请跟随字幕自然朗读...' : '准备朗读中...');
                final fittedSize = activeCue != null
                    ? PartAVideoPlayer.fitSubtitleFontSize(
                        text: activeCue,
                        maxWidth: availWidth,
                        baseFontSize: baseSize,
                        height: 1.38,
                      )
                    : baseSize;
                return Stack(
                  fit: StackFit.expand,
                  children: [
                    if (bvid != null && bvid.isNotEmpty)
                      Positioned(
                        top: 10,
                        left: 10,
                        child: Container(
                          padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 4),
                          decoration: BoxDecoration(
                            color: Colors.black.withValues(alpha: 0.45),
                            borderRadius: BorderRadius.circular(999),
                          ),
                          child: Text(
                            'B站参考 $bvid${page != null ? ' P$page' : ''}',
                            style: const TextStyle(
                              fontSize: 10.5,
                              fontWeight: FontWeight.w600,
                              color: Colors.white70,
                            ),
                          ),
                        ),
                      ),
                    Positioned(
                      top: 10,
                      right: 10,
                      child: Container(
                        padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 4),
                        decoration: BoxDecoration(
                          color: muted
                              ? CelstColors.red.withValues(alpha: 0.85)
                              : Colors.black.withValues(alpha: 0.45),
                          borderRadius: BorderRadius.circular(999),
                        ),
                        child: Row(
                          mainAxisSize: MainAxisSize.min,
                          children: [
                            Icon(
                              muted ? Icons.volume_off_rounded : Icons.subtitles_rounded,
                              size: 13,
                              color: Colors.white,
                            ),
                            const SizedBox(width: 4),
                            Text(
                              muted ? '消音跟读' : '字幕同步播放',
                              style: const TextStyle(
                                fontSize: 11,
                                fontWeight: FontWeight.w700,
                                color: Colors.white,
                              ),
                            ),
                          ],
                        ),
                      ),
                    ),
                    Center(
                      child: Padding(
                        padding: EdgeInsets.symmetric(horizontal: hPad),
                        child: Text(
                          displayText,
                          textAlign: TextAlign.center,
                          maxLines: 2,
                          softWrap: true,
                          overflow: TextOverflow.ellipsis,
                          style: TextStyle(
                            color: activeCue != null ? Colors.white : Colors.white60,
                            fontSize: fittedSize,
                            fontWeight: activeCue != null ? FontWeight.w700 : FontWeight.w500,
                            height: 1.38,
                            fontFamily: 'NotoSansSC',
                            fontFamilyFallback: CelstColors.fontFallback,
                          ),
                        ),
                      ),
                    ),
                    Positioned(
                      left: 0,
                      right: 0,
                      bottom: 0,
                      child: LinearProgressIndicator(
                        value: progress,
                        minHeight: 4,
                        backgroundColor: Colors.white24,
                        valueColor: AlwaysStoppedAnimation<Color>(
                          muted ? p.red : p.accent,
                        ),
                      ),
                    ),
                  ],
                );
              },
            ),
          ),
        ),
      ),
    );
  }

  Widget _buildHighlightedPassage(String text, String? hl, double fontSize) {
    // Keep preparation / listen-again passage clean without distracting highlight blocks.
    final p = CelstColors.of(context);
    return Text(
      text,
      style: TextStyle(fontSize: fontSize, height: 1.8, color: p.textPrimary),
    );
  }

  Widget _buildPartBView(bool desktop) {
    final p = CelstColors.of(context);
    final inDialogue = _stage == _Stage.bScenarioPrep ||
        _stage == _Stage.bCountdown321 ||
        _stage == _Stage.bDialogue;
    final inAsk = _stage == _Stage.bAskPrep ||
        _stage == _Stage.bAskRecord ||
        _stage == _Stage.bAskReply1 ||
        _stage == _Stage.bAskReplyGap ||
        _stage == _Stage.bAskReply2;

    final scenarioCard = Container(
      padding: EdgeInsets.all(desktop ? 22 : 14),
      decoration: BoxDecoration(
        color: p.infoBg,
        borderRadius: BorderRadius.circular(IosRadius.sm),
        border: Border.all(color: p.infoBorder),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          if (desktop) ...[
            Text(
              '情景说明',
              style: TextStyle(
                fontSize: 13.5,
                fontWeight: FontWeight.w700,
                color: p.accentDark,
              ),
            ),
            const SizedBox(height: 10),
          ],
          Text(
            paper.partB.scenarioZh,
            style: TextStyle(
              fontSize: desktop ? 15.5 : 13.5,
              height: desktop ? 1.65 : 1.5,
              color: p.textPrimary,
            ),
          ),
          if (paper.partB.vocabHints.isNotEmpty) ...[
            SizedBox(height: desktop ? 14 : 8),
            Text(
              paper.partB.vocabLabel,
              style: TextStyle(
                fontSize: 12,
                fontWeight: FontWeight.w700,
                color: p.accentDark,
              ),
            ),
            const SizedBox(height: 6),
            Wrap(
              spacing: 6,
              runSpacing: 6,
              children: paper.partB.vocabHints
                  .map((v) => Container(
                        padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 4),
                        decoration: BoxDecoration(
                          color: p.surface,
                          borderRadius: BorderRadius.circular(IosRadius.xs),
                          border: Border.all(color: p.infoBorder),
                        ),
                        child: Text(v, style: TextStyle(fontSize: 12.5, color: p.textBody)),
                      ))
                  .toList(),
            ),
          ],
        ],
      ),
    );

    final activePanel = inDialogue
        ? Container(
            padding: EdgeInsets.symmetric(vertical: desktop ? 64 : 42, horizontal: 20),
            decoration: CelstShape.squircleDecoration(
              radius: IosRadius.sm,
              color: p.secondaryGroupedBg,
              side: BorderSide(color: p.separator, width: 0.5),
            ),
            child: Column(
              children: [
                Icon(
                  _stage == _Stage.bScenarioPrep
                      ? Icons.menu_book_rounded
                      : Icons.headphones_rounded,
                  size: 52,
                  color: _stage == _Stage.bScenarioPrep
                      ? p.orange
                      : p.accent,
                ),
                const SizedBox(height: 14),
                Text(
                  _stage == _Stage.bScenarioPrep
                      ? '请阅读情景说明并做好准备'
                      : '请认真听对话',
                  style: TextStyle(
                    fontSize: desktop ? 21 : 17.5,
                    fontWeight: FontWeight.w700,
                    color: _stage == _Stage.bScenarioPrep
                        ? p.orangeText
                        : p.accentDark,
                  ),
                ),
              ],
            ),
          )
        : (inAsk ? _buildSingleAskCard(desktop) : _buildSingleAnsCard(desktop));

    final inAns = !inDialogue && !inAsk;
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        _stepRow([
          ('听对话', inDialogue, !inDialogue),
          ('三问', inAsk, inAns),
          ('五答', inAns, false),
        ]),
        SizedBox(height: desktop ? 20 : 10),
        if (inAns)
          Center(
            child: ConstrainedBox(
              constraints: BoxConstraints(maxWidth: desktop ? 720 : double.infinity),
              child: activePanel,
            ),
          )
        else if (desktop)
          Row(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              Expanded(flex: 4, child: scenarioCard),
              const SizedBox(width: 22),
              Expanded(flex: 6, child: activePanel),
            ],
          )
        else ...[
          scenarioCard,
          const SizedBox(height: 14),
          activePanel,
        ],
      ],
    );
  }

  /// Displays STRICTLY ONE active question at a time during Part B 三问.
  Widget _buildSingleAskCard(bool desktop) {
    final p = CelstColors.of(context);
    final questions = paper.partB.threeQuestions;
    if (questions.isEmpty) return const SizedBox.shrink();
    final safeIdx = _bIndex.clamp(0, questions.length - 1);
    final q = questions[safeIdx];
    final (stateTxt, stateFg, stateBg) = switch (_stage) {
      _Stage.bAskPrep => ('准备时间', p.orangeText, p.orangeBg),
      _Stage.bAskRecord => (
          _micReady ? '提问录音中' : '开启麦克风...',
          _micReady ? p.redText : p.orangeText,
          _micReady ? p.redBg : p.orangeBg,
        ),
      _Stage.bAskReply2 => ('计算机回答（第 2 遍）', p.accentDark, p.infoBg),
      _Stage.bAskReplyGap => ('请准备再听一遍', p.orangeText, p.orangeBg),
      _ => ('计算机回答', p.accentDark, p.infoBg),
    };

    return Container(
      padding: EdgeInsets.all(desktop ? 32 : 16),
      decoration: BoxDecoration(
        color: p.surface,
        borderRadius: BorderRadius.circular(10),
        border: Border.all(color: p.border),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          Row(
            mainAxisAlignment: MainAxisAlignment.center,
            children: List.generate(questions.length, (i) {
              final done = i < safeIdx;
              final active = i == safeIdx;
              return Container(
                margin: const EdgeInsets.symmetric(horizontal: 6),
                width: 30,
                height: 30,
                alignment: Alignment.center,
                decoration: BoxDecoration(
                  shape: BoxShape.circle,
                  color: done
                      ? p.green
                      : (active ? CelstColors.bluePrimary : p.surfaceMuted),
                  border: Border.all(
                    color: done
                        ? p.green
                        : (active ? CelstColors.blueDark : p.border),
                  ),
                ),
                child: done
                    ? const Icon(Icons.check, size: 15, color: Colors.white)
                    : Text(
                        '${i + 1}',
                        style: TextStyle(
                          fontSize: 13,
                          fontWeight: FontWeight.w700,
                          color: active ? Colors.white : p.textMuted,
                        ),
                      ),
              );
            }),
          ),
          SizedBox(height: desktop ? 24 : 18),
          Row(
            children: [
              Text(
                '第 ${safeIdx + 1} / ${questions.length} 问',
                style: TextStyle(
                  fontSize: 13.5,
                  fontWeight: FontWeight.w700,
                  color: p.textMuted,
                ),
              ),
              const SizedBox(width: 8),
              Expanded(
                child: Align(
                  alignment: Alignment.centerRight,
                  child: Container(
                    padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 4),
                    decoration: BoxDecoration(
                      color: stateBg,
                      borderRadius: BorderRadius.circular(999),
                    ),
                    child: Text(
                      stateTxt,
                      maxLines: 1,
                      overflow: TextOverflow.ellipsis,
                      style: TextStyle(fontSize: 12, fontWeight: FontWeight.w700, color: stateFg),
                    ),
                  ),
                ),
              ),
            ],
          ),
          SizedBox(height: desktop ? 20 : 14),
          Text(
            q.promptZh,
            style: TextStyle(
              fontSize: desktop ? 20 : 17,
              height: 1.55,
              fontWeight: FontWeight.w700,
              color: p.textPrimary,
            ),
          ),
        ],
      ),
    );
  }

  /// Displays STRICTLY ONE active item at a time during Part B 五答 (blind listening).
  Widget _buildSingleAnsCard(bool desktop) {
    final p = CelstColors.of(context);
    final answers = paper.partB.fiveAnswers;
    final total = answers.length;
    final safeIdx = total == 0 ? 0 : _bIndex.clamp(0, total - 1);
    final ordIdx = safeIdx.clamp(0, 4);
    final (stateTxt, icon, color) = switch (_stage) {
      _Stage.bAnsLead || _Stage.bAnsLeadGap => (
          '准备提问',
          Icons.headphones_rounded,
          p.accent,
        ),
      _Stage.bAnsListen1 => ('听语音（计算机提问）', Icons.headphones_rounded, p.accent),
      _Stage.bAnsListenGap => ('请准备再听一遍', Icons.schedule_rounded, p.orange),
      _Stage.bAnsListen2 => ('听语音（计算机提问 · 第 2 遍）', Icons.headphones_rounded, p.accent),
      _Stage.bAnsPrep => ('准备作答', Icons.schedule_rounded, p.orange),
      _ => (
          _micReady ? '作答录音中' : '开启麦克风...',
          Icons.mic_rounded,
          _micReady ? p.red : p.orange,
        ),
    };

    return Container(
      padding: EdgeInsets.symmetric(vertical: desktop ? 40 : 28, horizontal: 20),
      decoration: BoxDecoration(
        color: p.surface,
        borderRadius: BorderRadius.circular(10),
        border: Border.all(color: p.border),
      ),
      child: Column(
        children: [
          Wrap(
            spacing: 10,
            alignment: WrapAlignment.center,
            children: List.generate(total, (i) {
              final done = i < safeIdx;
              final active = i == safeIdx;
              return Container(
                width: 32,
                height: 32,
                alignment: Alignment.center,
                decoration: BoxDecoration(
                  shape: BoxShape.circle,
                  color: done
                      ? p.green
                      : (active ? CelstColors.bluePrimary : p.surfaceMuted),
                  border: Border.all(
                    color: done
                        ? p.green
                        : (active ? CelstColors.blueDark : p.border),
                  ),
                ),
                child: done
                    ? const Icon(Icons.check, color: Colors.white, size: 15)
                    : Text(
                        '${i + 1}',
                        style: TextStyle(
                          fontSize: 13,
                          fontWeight: FontWeight.w700,
                          color: active ? Colors.white : p.textMuted,
                        ),
                      ),
              );
            }),
          ),
          SizedBox(height: desktop ? 28 : 22),
          Icon(icon, size: 46, color: color),
          const SizedBox(height: 12),
          Text(
            '第 ${safeIdx + 1} / $total 答',
            style: TextStyle(
              fontSize: 13.5,
              fontWeight: FontWeight.w700,
              color: p.textMuted,
            ),
          ),
          const SizedBox(height: 6),
          Text(
            '现在请准备回答第${_kOrdinalsZh[ordIdx]}个问题。',
            textAlign: TextAlign.center,
            style: TextStyle(
              fontSize: desktop ? 18 : 15.5,
              fontWeight: FontWeight.w700,
              color: p.label,
            ),
          ),
          const SizedBox(height: 4),
          Text(
            'Please get ready to answer the ${_kOrdinalsEn[ordIdx]} question.',
            textAlign: TextAlign.center,
            style: TextStyle(
              fontSize: desktop ? 15 : 13,
              fontWeight: FontWeight.w500,
              color: p.secondaryLabel,
            ),
          ),
          const SizedBox(height: 10),
          Text(
            stateTxt,
            style: TextStyle(
              fontSize: desktop ? 17 : 15,
              fontWeight: FontWeight.w700,
              color: color,
            ),
          ),
        ],
      ),
    );
  }

  /// Minimal ZERO-SCROLL Part C view fitting 100% inside 360x640 mobile portrait
  /// and expanding cleanly on desktop landscape.
  Widget _buildPartCView(bool desktop) {
    final p = CelstColors.of(context);
    final inPrompt = _stage == _Stage.cPromptRead;
    final inListen1 = _stage == _Stage.cListen1 || _stage == _Stage.cListenGap;
    final inListen2 = _stage == _Stage.cListen2;
    final inPrep = _stage == _Stage.cPrep;
    final inRecord = _stage == _Stage.cRecord;

    final synopsisCard = Container(
      decoration: BoxDecoration(
        color: p.infoBg,
        borderRadius: BorderRadius.circular(10),
        border: Border.all(color: p.infoBorder),
      ),
      child: ClipRRect(
        borderRadius: BorderRadius.circular(9),
        child: IntrinsicHeight(
          child: Row(
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              Container(width: 4, color: p.accent),
              Expanded(
                child: Padding(
                  padding: EdgeInsets.all(desktop ? 22 : 12),
                  child: Column(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    mainAxisSize: MainAxisSize.min,
                    children: [
                      Text(
                        '故事梗概',
                        style: TextStyle(
                          fontSize: desktop ? 14 : 12.5,
                          fontWeight: FontWeight.w700,
                          color: p.accentDark,
                        ),
                      ),
                      SizedBox(height: desktop ? 10 : 5),
                      Text(
                        paper.partC.storyHintZh,
                        style: TextStyle(
                          fontSize: desktop ? 17 : 13.5,
                          height: desktop ? 1.65 : 1.45,
                          color: p.textPrimary,
                        ),
                      ),
                    ],
                  ),
                ),
              ),
            ],
          ),
        ),
      ),
    );

    final keywordsCard = Container(
      padding: EdgeInsets.all(desktop ? 22 : 12),
      decoration: BoxDecoration(
        color: p.surface,
        borderRadius: BorderRadius.circular(10),
        border: Border.all(color: p.border),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        mainAxisSize: MainAxisSize.min,
        children: [
          Text(
            '关键词',
            style: TextStyle(
              fontSize: desktop ? 14.5 : 12.5,
              fontWeight: FontWeight.w700,
              color: p.textPrimary,
            ),
          ),
          SizedBox(height: desktop ? 14 : 8),
          Wrap(
            spacing: desktop ? 10 : 6,
            runSpacing: desktop ? 10 : 6,
            children: paper.partC.keywords
                .map(
                  (k) => Container(
                    padding: EdgeInsets.symmetric(
                      horizontal: desktop ? 14 : 9,
                      vertical: desktop ? 9 : 6,
                    ),
                    decoration: BoxDecoration(
                      color: p.surfaceAlt,
                      borderRadius: BorderRadius.circular(6),
                      border: Border.all(color: p.infoBorder),
                    ),
                    child: RichText(
                      text: TextSpan(
                        style: const TextStyle(
                          fontFamily: 'NotoSansSC',
                          fontFamilyFallback: CelstColors.fontFallback,
                        ),
                        children: [
                          TextSpan(
                            text: k.en,
                            style: TextStyle(
                              fontSize: desktop ? 16 : 13.5,
                              fontWeight: FontWeight.w700,
                              color: p.accentDark,
                            ),
                          ),
                          if (k.zh.isNotEmpty)
                            TextSpan(
                              text: '  ${k.zh}',
                              style: TextStyle(
                                fontSize: desktop ? 13 : 11.5,
                                color: p.textMuted,
                              ),
                            ),
                        ],
                      ),
                    ),
                  ),
                )
                .toList(),
          ),
        ],
      ),
    );

    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        _stepRow([
          ('看题', inPrompt, !inPrompt),
          ('第1遍', inListen1, inListen2 || inPrep || inRecord),
          ('第2遍', inListen2, inPrep || inRecord),
          ('准备', inPrep, inRecord),
          ('复述', inRecord, false),
        ]),
        SizedBox(height: desktop ? 20 : 10),
        if (inRecord)
          Expanded(
            child: Center(
              child: Container(
                width: double.infinity,
                constraints: BoxConstraints(maxWidth: desktop ? 560 : double.infinity),
                padding: EdgeInsets.symmetric(
                  vertical: desktop ? 44 : 32,
                  horizontal: desktop ? 28 : 20,
                ),
                decoration: BoxDecoration(
                  color: p.surface,
                  borderRadius: BorderRadius.circular(desktop ? 12 : 10),
                  border: Border.all(color: p.border),
                ),
                child: Column(
                  mainAxisSize: MainAxisSize.min,
                  children: [
                    Icon(
                      Icons.mic_rounded,
                      size: desktop ? 56 : 46,
                      color: _micReady ? p.red : p.orange,
                    ),
                    const SizedBox(height: 16),
                    Text(
                      _micReady ? '正在录音 · 请开始故事复述' : '开启麦克风...',
                      textAlign: TextAlign.center,
                      style: TextStyle(
                        fontSize: desktop ? 20 : 17,
                        fontWeight: FontWeight.w700,
                        color: _micReady ? p.red : p.orange,
                      ),
                    ),
                  ],
                ),
              ),
            ),
          )
        else if (desktop)
          Expanded(
            child: Row(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Expanded(flex: 5, child: synopsisCard),
                const SizedBox(width: 20),
                Expanded(flex: 6, child: keywordsCard),
              ],
            ),
          )
        else ...[
          synopsisCard,
          const SizedBox(height: 10),
          Expanded(
            child: SingleChildScrollView(
              physics: const ClampingScrollPhysics(),
              child: keywordsCard,
            ),
          ),
        ],
      ],
    );
  }

  Widget _buildGradingView() {
    final p = CelstColors.of(context);
    final pct = _gradeTotal > 0 ? (_gradeDone / _gradeTotal).clamp(0.0, 1.0) : 0.0;
    return Center(
      child: Container(
        margin: const EdgeInsets.all(20),
        padding: const EdgeInsets.all(28),
        constraints: const BoxConstraints(maxWidth: 380),
        decoration: BoxDecoration(
          color: p.surface,
          borderRadius: BorderRadius.circular(12),
          border: Border.all(color: p.border),
        ),
        child: Column(
          mainAxisSize: MainAxisSize.min,
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            Center(child: CircularProgressIndicator(color: p.accent)),
            const SizedBox(height: 18),
            Text(
              '正在评分',
              textAlign: TextAlign.center,
              style: TextStyle(fontSize: 17, fontWeight: FontWeight.w700, color: p.accentDark),
            ),
            const SizedBox(height: 12),
            ClipRRect(
              borderRadius: BorderRadius.circular(999),
              child: LinearProgressIndicator(
                value: pct,
                minHeight: 7,
                backgroundColor: p.progressTrack,
                valueColor: AlwaysStoppedAnimation<Color>(p.accent),
              ),
            ),
            const SizedBox(height: 8),
            Text(
              '$_gradeDone / $_gradeTotal',
              textAlign: TextAlign.center,
              style: TextStyle(fontSize: 13, fontWeight: FontWeight.w700, color: p.accentDark),
            ),
            const SizedBox(height: 4),
            Text(
              _gradingHint,
              textAlign: TextAlign.center,
              style: TextStyle(fontSize: 12.5, color: p.textMuted),
            ),
            if (_activeGradingJob != null) ...[
              const SizedBox(height: 16),
              GlassButton(
                variant: GlassButtonVariant.glass,
                onPressed: () {
                  _gradingInBackground = true;
                  widget.onExit();
                },
                child: const Text('后台等待评分'),
              ),
            ],
          ],
        ),
      ),
    );
  }
}
