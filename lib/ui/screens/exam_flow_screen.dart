import 'dart:async';
import 'dart:math' as math;
import 'dart:typed_data';

import 'package:flutter/material.dart';
import 'package:flutter/services.dart';

import '../../core/audio/boosted_audio_player.dart';
import '../../core/audio/dual_track_recorder.dart';
import '../../core/audio/pcm_wav_utils.dart';
import '../../core/models/celst_paper.dart';
import '../../core/models/exam_result.dart';
import '../../core/xfyun/celst_evaluator.dart';
import '../theme/celst_theme.dart';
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
  // Opening intro
  examIntro,
  examIntroGap,
  // Part A
  aIntro,
  aIntroGap,
  aListen,
  aListenGap,
  aPrep,
  aPrepGap,
  aListenAgain,
  aListenAgainGap,
  aRecord,
  aEndGap,
  // Part B
  bIntro,
  bIntroGap,
  bScenarioPrep,
  bCountdown321,
  bDialogue,
  bDialogueGap,
  bAskPrompt,
  bAskPromptGap,
  bAskPrep,
  bAskPrepGap,
  bAskRecord,
  bAskReply,
  bAskNextGap,
  bAnsPrompt,
  bAnsPromptGap,
  bAnsListen1,
  bAnsListenGap,
  bAnsListen2,
  bAnsPrep,
  bAnsRecord,
  bAnsNextGap,
  // Part C
  cIntro,
  cIntroGap,
  cPromptRead,
  cListen1,
  cListenGap,
  cListen2,
  cPrep,
  cPrepGap,
  cRecord,
  // Done
  grading,
}

const int _kGapMs = 5000;
const int _kPartBScenarioPrepMs = 30000;
const int _kPartBCountdownMs = 3000;
const int _kPartCPromptReadMs = 15000;

const String _kPartBAskPromptText =
    'Now please ask the speaker three questions. You have twenty seconds to prepare the question. When you hear a beep, begin to ask the question.';
const String _kPartBAnsPromptText =
    'Now please get ready to answer five questions. You are allowed ten seconds to prepare the answer. When you hear a beep, begin to answer the question.';

/// Full authentic CELST exam flow:
/// Opening Intro -> 5s
///   -> Part A: Intro -> 5s -> Listen (centered video, spinner until loaded, exact duration)
///        -> 5s -> Prep (60s) -> 5s -> Listen Again (text + audio, NO video) -> 5s -> Record (muted video) -> 5s
///   -> Part B: Intro -> 5s -> Scenario Prep (30s silent) -> Big Red 3-2-1 Countdown
///        -> Dialogue (exact audio duration) -> 5s -> Ask Prompt -> 5s
///        -> 3x [20s read question -> 5s prep -> 10s record -> reply -> 5s]
///        -> Answer Prompt -> 5s
///        -> 5x [listen1 -> 5s -> listen2 -> 10s prep -> 10s record -> 5s]
///   -> Part C: Intro -> 5s -> Prompt Read (15s) -> Listen 1 (exact) -> 5s -> Listen 2 (exact)
///        -> Prep (60s) -> 5s -> Record (120s)
///   -> Batch upload & AI grading -> Score report
///
/// Includes top-bar Pause/Resume (pauses audio, video, mic recording, and clock)
/// and Speed Selector (0.8x / 1.0x / 1.2x / 1.5x, applied immediately everywhere).
class ExamFlowScreen extends StatefulWidget {
  final ExamStartConfig config;
  final CelstEvaluator evaluator;
  final ValueChanged<ExamRecord> onFinished;
  final VoidCallback onExit;
  final bool startAtPartC;
  final ExamInitialStage initialStage;

  const ExamFlowScreen({
    super.key,
    required this.config,
    required this.evaluator,
    required this.onFinished,
    required this.onExit,
    this.startAtPartC = false,
    this.initialStage = ExamInitialStage.intro,
  });

  @override
  State<ExamFlowScreen> createState() => _ExamFlowScreenState();
}

class _ExamFlowScreenState extends State<ExamFlowScreen> {
  final BoostedAudioPlayer _player = BoostedAudioPlayer();
  final DualTrackRecorder _recorder = DualTrackRecorder();
  StreamSubscription<double>? _levelSub;
  StreamSubscription<void>? _completeSub;
  Timer? _clockTimer;
  DateTime? _lastClockTick;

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
  bool _isPaused = false;
  double _playbackSpeed = 1.0;
  bool _waitingForMedia = false;
  bool _videoClockActive = false;
  int _totalMs = 10000;
  int _remainMs = 10000;
  bool _waitingBeep = false;

  _Stage _stage = _Stage.examIntro;
  int _bIndex = 0;
  bool _advancing = false;
  int _gradeDone = 0;
  int _gradeTotal = 10;
  String _gradingHint = '正在上传评分...';
  bool _exitDialogOpen = false;
  bool _exiting = false;
  BuildContext? _exitDialogContext;

  // Local audio buffers: uploaded in one batch after the entire exam ends.
  RecordedAudio? _partAAudio;
  final List<RecordedOpenItem> _partBItems = [];
  RecordedOpenItem? _partCItem;

  CelstPaper get paper => widget.config.paper;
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

  bool get _isGapStage =>
      _stage == _Stage.examIntroGap ||
      _stage == _Stage.aIntroGap ||
      _stage == _Stage.aListenGap ||
      _stage == _Stage.aPrepGap ||
      _stage == _Stage.aListenAgainGap ||
      _stage == _Stage.aEndGap ||
      _stage == _Stage.bIntroGap ||
      _stage == _Stage.bDialogueGap ||
      _stage == _Stage.bAskPromptGap ||
      _stage == _Stage.bAskPrepGap ||
      _stage == _Stage.bAskNextGap ||
      _stage == _Stage.bAnsPromptGap ||
      _stage == _Stage.bAnsListenGap ||
      _stage == _Stage.bAnsNextGap ||
      _stage == _Stage.cIntroGap ||
      _stage == _Stage.cListenGap ||
      _stage == _Stage.cPrepGap;

  bool get _isAudioDrivenStage =>
      _stage == _Stage.examIntro ||
      _stage == _Stage.aIntro ||
      (_stage == _Stage.aListen && (!paper.hasPartAVideo || _partAVideoFallback)) ||
      (_stage == _Stage.aListenAgain &&
          ((paper.audioAssets[paper.partA.modelAudio]?.isNotEmpty ?? false) ||
              !paper.hasPartAVideo ||
              _partAVideoFallback)) ||
      _stage == _Stage.bIntro ||
      _stage == _Stage.bDialogue ||
      _stage == _Stage.bAskPrompt ||
      _stage == _Stage.bAskReply ||
      _stage == _Stage.bAnsPrompt ||
      _stage == _Stage.bAnsListen1 ||
      _stage == _Stage.bAnsListen2 ||
      _stage == _Stage.cIntro ||
      _stage == _Stage.cListen1 ||
      _stage == _Stage.cListen2;

  @override
  void initState() {
    super.initState();
    _volume = widget.config.volume;
    _recorder.recordVolume = widget.config.recordVolume;
    _startedAt = DateTime.now();
    _beepWav = generateBeepWav();
    _levelSub = _recorder.levelStream.listen((lvl) {
      if (!mounted || _isPaused) return;
      setState(() {
        _waveLevels.add(lvl);
        if (_waveLevels.length > 48) _waveLevels.removeAt(0);
      });
    });
    _completeSub = _player.onPlayerComplete.listen((_) {
      if (!mounted || _isPaused || _waitingBeep) return;
      if (_isAudioDrivenStage) {
        _advanceStage();
      }
    });

    final start = widget.startAtPartC ? ExamInitialStage.partC : widget.initialStage;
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
      ExamInitialStage.partBAns => _Stage.bAnsListen1,
      ExamInitialStage.partCIntro => _Stage.cIntro,
      ExamInitialStage.partC => _Stage.cPromptRead,
    };
    if (_stage == _Stage.aListen) {
      _totalMs = paper.resolvedPartAListenSec * 1000;
      _remainMs = _totalMs;
      _waitingForMedia = paper.hasPartAVideo;
    } else if (_stage == _Stage.cPromptRead) {
      _totalMs = _kPartCPromptReadMs;
      _remainMs = _kPartCPromptReadMs;
    } else if (_stage == _Stage.bScenarioPrep) {
      _totalMs = _kPartBScenarioPrepMs;
      _remainMs = _kPartBScenarioPrepMs;
    } else if (_stage == _Stage.bCountdown321) {
      _totalMs = _kPartBCountdownMs;
      _remainMs = _kPartBCountdownMs;
    } else if (_stage == _Stage.bAskPrep && paper.partB.threeQuestions.isNotEmpty) {
      _totalMs = paper.partB.threeQuestions.first.prepareSec * 1000;
      _remainMs = _totalMs;
    }
    _enterStage(_stage);
  }

  @override
  void dispose() {
    _stageEpoch += 1;
    _clockTimer?.cancel();
    _subtitleTicker?.cancel();
    _completeSub?.cancel();
    _levelSub?.cancel();
    _recorder.dispose();
    _player.dispose();
    super.dispose();
  }

  void _togglePause() {
    if (_stage == _Stage.grading) return;
    final nextPaused = !_isPaused;
    setState(() {
      _isPaused = nextPaused;
      if (!nextPaused) {
        _lastClockTick = DateTime.now();
        _lastSubtitleTick = DateTime.now();
      }
    });
    if (nextPaused) {
      unawaited(_player.pause());
      if (_isRecordingStage && _recorder.isRecording) {
        unawaited(_recorder.pause());
      }
    } else {
      unawaited(_player.resume());
      if (_isRecordingStage && _recorder.isRecording) {
        unawaited(_recorder.resume());
      }
    }
  }

  void _setPlaybackSpeed(double speed) {
    final clamped = speed.clamp(0.5, 2.0);
    setState(() {
      _playbackSpeed = clamped;
      _lastClockTick = DateTime.now();
      _lastSubtitleTick = DateTime.now();
    });
    unawaited(_player.setPlaybackRate(clamped));
  }

  void _stopClock() {
    _clockTimer?.cancel();
    _clockTimer = null;
    _lastClockTick = null;
  }

  /// Starts a unified virtual-time countdown honoring [_isPaused], [_waitingForMedia],
  /// and [_playbackSpeed].
  void _startVirtualCountdown(
    int durationMs, {
    bool advanceOnZero = true,
    int graceMs = 0,
  }) {
    if (!mounted) return;
    _stopClock();
    _videoClockActive = false;
    final safeTotal = math.max(100, durationMs);
    var graceLeftMs = math.max(0, graceMs);
    final epoch = _stageEpoch;
    _lastClockTick = DateTime.now();
    setState(() {
      _waitingForMedia = false;
      _totalMs = safeTotal;
      _remainMs = safeTotal;
    });
    _clockTimer = Timer.periodic(const Duration(milliseconds: 50), (t) {
      if (!mounted || epoch != _stageEpoch) {
        t.cancel();
        return;
      }
      final now = DateTime.now();
      final prev = _lastClockTick ?? now;
      _lastClockTick = now;
      if (_isPaused || _waitingForMedia) return;

      final virtualDelta = (now.difference(prev).inMilliseconds * _playbackSpeed).round();
      if (virtualDelta <= 0) return;

      if (_remainMs > 0) {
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
        graceLeftMs = math.max(0, graceLeftMs - virtualDelta);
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

  /// Waits [ms] in virtual exam time (respects pause & speed).
  Future<bool> _waitVirtualMs(int ms, int epoch) async {
    var left = ms.toDouble();
    var last = DateTime.now();
    while (left > 0) {
      await Future.delayed(const Duration(milliseconds: 40));
      if (!mounted || epoch != _stageEpoch) return false;
      final now = DateTime.now();
      final dt = now.difference(last).inMilliseconds;
      last = now;
      if (!_isPaused) {
        left -= dt * _playbackSpeed;
      }
    }
    return mounted && epoch == _stageEpoch;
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
      unawaited(
        _playPaperAudio(
          paper.partA.modelAudio,
          epoch,
          fallbackMs: paper.resolvedPartAListenSec * 1000,
        ),
      );
    } else if (_stage == _Stage.aRecord) {
      if (paper.hasPartASubtitleTimeline) {
        _startSubtitleTicker();
      }
      _startVirtualCountdown(
        _remainMs > 1000 ? _remainMs : paper.resolvedPartARecordSec * 1000,
      );
    }
  }

  Future<void> _playBundledAudio(
    String assetPath,
    int epoch, {
    required int fallbackMs,
  }) async {
    setState(() {
      _waitingForMedia = true;
      _totalMs = fallbackMs;
      _remainMs = fallbackMs;
    });
    try {
      var bytes = _bundledAudioCache[assetPath];
      if (bytes == null) {
        bytes = (await rootBundle.load(assetPath)).buffer.asUint8List();
        _bundledAudioCache[assetPath] = bytes;
      }
      if (!mounted || epoch != _stageEpoch) return;
      await _player.setVolume(_volume);
      await _player.setPlaybackRate(_playbackSpeed);
      if (!mounted || epoch != _stageEpoch) return;
      final dur = await _player.playBytes(bytes, mimeType: 'audio/mpeg');
      if (!mounted || epoch != _stageEpoch) return;
      if (_isPaused) {
        await _player.pause();
      }
      final exactMs = (dur != null && dur.inMilliseconds >= 500)
          ? dur.inMilliseconds
          : fallbackMs;
      _startVirtualCountdown(exactMs, graceMs: 1500);
    } catch (_) {
      if (!mounted || epoch != _stageEpoch) return;
      _startVirtualCountdown(fallbackMs);
    }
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
    if (audioUrls.isEmpty) {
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
      await _player.setVolume(_volume);
      await _player.setPlaybackRate(_playbackSpeed);
      if (!mounted || epoch != _stageEpoch) return;
      final dur = await _player.playUrlSegment(
        audioUrls,
        startSec: startSec ?? 0,
        endSec: endSec,
      );
      if (!mounted || epoch != _stageEpoch) return;
      if (_isPaused) {
        await _player.pause();
      }
      final exactMs = (endSec != null && startSec != null && endSec > startSec)
          ? expectedMs
          : ((dur != null && dur.inMilliseconds >= 500) ? dur.inMilliseconds : expectedMs);
      _startVirtualCountdown(exactMs, graceMs: 1500);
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
      await _player.setVolume(_volume);
      await _player.setPlaybackRate(_playbackSpeed);
      if (!mounted || epoch != _stageEpoch) return;
      final mime = key.toLowerCase().endsWith('.wav') ? 'audio/wav' : 'audio/mpeg';
      final dur = await _player.playBytes(bytes, mimeType: mime);
      if (!mounted || epoch != _stageEpoch) return;
      if (_isPaused) {
        await _player.pause();
      }
      final exactMs = (dur != null && dur.inMilliseconds >= 500)
          ? dur.inMilliseconds
          : fallbackMs;
      _startVirtualCountdown(exactMs, graceMs: 1500);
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
    try {
      await _player.setPlaybackRate(_playbackSpeed);
      await _player.setVolume(_volume == 0 ? 0.0 : _volume.clamp(0.7, 1.0));
      if (!mounted || epoch != _stageEpoch) return;
      await _player.playBytes(_beepWav, mimeType: 'audio/wav');
      if (_isPaused) {
        await _player.pause();
      }
      final okWait = await _waitVirtualMs(480, epoch);
      if (!okWait) return;
    } catch (_) {}
    _waitingBeep = false;
    if (!mounted || epoch != _stageEpoch) return;
    var started = await _recorder.start();
    if (!started && mounted && epoch == _stageEpoch) {
      await Future.delayed(const Duration(milliseconds: 200));
      if (!mounted || epoch != _stageEpoch) return;
      started = await _recorder.start();
    }
    if (!mounted || epoch != _stageEpoch) {
      if (started) await _recorder.stop();
      return;
    }
    if (_isPaused && started) {
      await _recorder.pause();
    }
    setState(() => _micReady = started);
    onRecordingStarted?.call();
    if (useVideoClock) {
      _prepareVideoDrivenCountdown(fallbackMs: recordMs);
    } else {
      _startVirtualCountdown(recordMs);
    }
  }

  Future<void> _enterStage(_Stage next) async {
    final epoch = ++_stageEpoch;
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
        await _playBundledAudio('assets/audio/exam_intro.mp3', epoch, fallbackMs: 52700);
      case _Stage.examIntroGap:
      case _Stage.aIntroGap:
      case _Stage.aListenGap:
      case _Stage.aPrepGap:
      case _Stage.aListenAgainGap:
      case _Stage.aEndGap:
      case _Stage.bIntroGap:
      case _Stage.bDialogueGap:
      case _Stage.bAskPromptGap:
      case _Stage.bAskPrepGap:
      case _Stage.bAskNextGap:
      case _Stage.bAnsPromptGap:
      case _Stage.bAnsListenGap:
      case _Stage.bAnsNextGap:
      case _Stage.cIntroGap:
      case _Stage.cListenGap:
      case _Stage.cPrepGap:
        _startVirtualCountdown(_kGapMs);

      // Part A
      case _Stage.aIntro:
        _partAVideoFallback = false;
        await _playBundledAudio('assets/audio/partA_intro.mp3', epoch, fallbackMs: 9200);
      case _Stage.aListen:
        final segMs = paper.resolvedPartAListenSec * 1000;
        if (paper.hasPartAVideo && !_partAVideoFallback) {
          setState(() => _partAVideoToken += 1);
          _prepareVideoDrivenCountdown(fallbackMs: segMs);
        } else {
          if (paper.hasPartASubtitleTimeline) {
            _startSubtitleTicker();
          }
          await _playPaperAudio(paper.partA.modelAudio, epoch, fallbackMs: segMs);
        }
      case _Stage.aPrep:
        if (paper.partB.audioUrls.isNotEmpty) {
          unawaited(_player.prefetchUrls(paper.partB.audioUrls));
        }
        _startVirtualCountdown((paper.partA.prepareSec > 0 ? paper.partA.prepareSec : 60) * 1000);
      case _Stage.aListenAgain:
        final segMs = _measuredPartAVideoMs ?? (paper.resolvedPartAListenSec * 1000);
        final hasLocalModelAudio =
            paper.audioAssets[paper.partA.modelAudio]?.isNotEmpty ?? false;
        if (hasLocalModelAudio) {
          await _playPaperAudio(paper.partA.modelAudio, epoch, fallbackMs: segMs);
        } else if (paper.hasPartAVideo && !_partAVideoFallback) {
          // Hidden audio-only reuse of the cached Part A video stream while showing pure text
          setState(() => _partAVideoToken += 1);
          _prepareVideoDrivenCountdown(fallbackMs: segMs);
        } else {
          _startVirtualCountdown(segMs);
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
        if (useVideo) {
          setState(() => _partAVideoToken += 1);
        }
        await _playBeepAndRecord(
          recMs,
          epoch,
          useVideoClock: useVideo,
          onRecordingStarted: () {
            if (!mounted || epoch != _stageEpoch) return;
            setState(() => _partARecordingStarted = true);
          },
        );
        if (mounted &&
            epoch == _stageEpoch &&
            (!paper.hasPartAVideo || _partAVideoFallback) &&
            paper.hasPartASubtitleTimeline) {
          _startSubtitleTicker();
        }

      // Part B
      case _Stage.bIntro:
        if (paper.partB.audioUrls.isNotEmpty) {
          unawaited(_player.prefetchUrls(paper.partB.audioUrls));
        }
        await _playBundledAudio('assets/audio/partB_intro.mp3', epoch, fallbackMs: 16600);
      case _Stage.bScenarioPrep:
        if (paper.partB.audioUrls.isNotEmpty) {
          unawaited(_player.prefetchUrls(paper.partB.audioUrls));
        }
        _startVirtualCountdown(_kPartBScenarioPrepMs);
      case _Stage.bCountdown321:
        _startVirtualCountdown(_kPartBCountdownMs);
      case _Stage.bDialogue:
        await _playRemoteAudioSegment(
          epoch: epoch,
          assetKey: paper.partB.dialogueAudio,
          audioUrls: paper.partB.audioUrls,
          startSec: paper.partB.dialogueStartSec,
          endSec: paper.partB.dialogueEndSec,
          fallbackMs: 55000,
        );
      case _Stage.bAskPrompt:
        await _playBundledAudio('assets/audio/partB_ask_prompt.mp3', epoch, fallbackMs: 11100);
      case _Stage.bAskPrep:
        final q = paper.partB.threeQuestions[_bIndex];
        _startVirtualCountdown((q.prepareSec > 0 ? q.prepareSec : 20) * 1000);
      case _Stage.bAskRecord:
        final q = paper.partB.threeQuestions[_bIndex];
        await _playBeepAndRecord((q.recordSec > 0 ? q.recordSec : 10) * 1000, epoch);
      case _Stage.bAskReply:
        final askItem = paper.partB.threeQuestions[_bIndex];
        await _playRemoteAudioSegment(
          epoch: epoch,
          assetKey: askItem.computerReplyAudio,
          audioUrls: paper.partB.audioUrls,
          startSec: askItem.replyStartSec,
          endSec: askItem.replyEndSec,
          fallbackMs: 8000,
        );
      case _Stage.bAnsPrompt:
        await _playBundledAudio('assets/audio/partB_ans_prompt.mp3', epoch, fallbackMs: 11400);
      case _Stage.bAnsListen1:
      case _Stage.bAnsListen2:
        final ansItem = paper.partB.fiveAnswers[_bIndex];
        await _playRemoteAudioSegment(
          epoch: epoch,
          assetKey: ansItem.questionAudio,
          audioUrls: paper.partB.audioUrls,
          startSec: ansItem.questionStartSec,
          endSec: ansItem.questionEndSec,
          fallbackMs: 6000,
        );
      case _Stage.bAnsPrep:
        final ansItem = paper.partB.fiveAnswers[_bIndex];
        _startVirtualCountdown((ansItem.prepareSec > 0 ? ansItem.prepareSec : 10) * 1000);
      case _Stage.bAnsRecord:
        final ansItem = paper.partB.fiveAnswers[_bIndex];
        await _playBeepAndRecord((ansItem.recordSec > 0 ? ansItem.recordSec : 10) * 1000, epoch);

      // Part C
      case _Stage.cIntro:
        if (paper.partC.audioUrls.isNotEmpty) {
          unawaited(_player.prefetchUrls(paper.partC.audioUrls));
        }
        await _playBundledAudio('assets/audio/partC_intro.mp3', epoch, fallbackMs: 9900);
      case _Stage.cPromptRead:
        if (paper.partC.audioUrls.isNotEmpty) {
          unawaited(_player.prefetchUrls(paper.partC.audioUrls));
        }
        _startVirtualCountdown(_kPartCPromptReadMs);
      case _Stage.cListen1:
        await _playRemoteAudioSegment(
          epoch: epoch,
          assetKey: paper.partC.storyAudio,
          audioUrls: paper.partC.audioUrls,
          startSec: paper.partC.firstPlayStartSec,
          endSec: paper.partC.firstPlayEndSec,
          fallbackMs: 60000,
        );
      case _Stage.cListen2:
        await _playRemoteAudioSegment(
          epoch: epoch,
          assetKey: paper.partC.storyAudio,
          audioUrls: paper.partC.audioUrls,
          startSec: paper.partC.secondPlayStartSec,
          endSec: paper.partC.secondPlayEndSec,
          fallbackMs: 60000,
        );
      case _Stage.cPrep:
        _startVirtualCountdown((paper.partC.prepareSec > 0 ? paper.partC.prepareSec : 60) * 1000);
      case _Stage.cRecord:
        await _playBeepAndRecord((paper.partC.recordSec > 0 ? paper.partC.recordSec : 120) * 1000, epoch);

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
          await _enterStage(_Stage.examIntroGap);
        case _Stage.examIntroGap:
          await _enterStage(_Stage.aIntro);

        // Part A: Intro -> 5s -> Listen -> 5s -> Prep -> 5s -> ListenAgain -> 5s -> Record -> 5s
        case _Stage.aIntro:
          await _enterStage(_Stage.aIntroGap);
        case _Stage.aIntroGap:
          await _enterStage(_Stage.aListen);
        case _Stage.aListen:
          await _enterStage(_Stage.aListenGap);
        case _Stage.aListenGap:
          await _enterStage(_Stage.aPrep);
        case _Stage.aPrep:
          await _enterStage(_Stage.aPrepGap);
        case _Stage.aPrepGap:
          await _enterStage(_Stage.aListenAgain);
        case _Stage.aListenAgain:
          await _enterStage(_Stage.aListenAgainGap);
        case _Stage.aListenAgainGap:
          await _enterStage(_Stage.aRecord);
        case _Stage.aRecord:
          _partAAudio = await _recorder.stop();
          await _enterStage(_Stage.aEndGap);
        case _Stage.aEndGap:
          await _enterStage(_Stage.bIntro);

        // Part B: Intro -> 5s -> ScenarioPrep(30s) -> 3-2-1 -> Dialogue -> 5s
        // -> AskPrompt -> 5s -> 3x(20s->5s->10s->reply->5s)
        // -> AnsPrompt -> 5s -> 5x(listen1->5s->listen2->10s->10s->5s)
        case _Stage.bIntro:
          await _enterStage(_Stage.bIntroGap);
        case _Stage.bIntroGap:
          await _enterStage(_Stage.bScenarioPrep);
        case _Stage.bScenarioPrep:
          await _enterStage(_Stage.bCountdown321);
        case _Stage.bCountdown321:
          await _enterStage(_Stage.bDialogue);
        case _Stage.bDialogue:
          await _enterStage(_Stage.bDialogueGap);
        case _Stage.bDialogueGap:
          if (paper.partB.threeQuestions.isNotEmpty) {
            await _enterStage(_Stage.bAskPrompt);
          } else if (paper.partB.fiveAnswers.isNotEmpty) {
            await _enterStage(_Stage.bAnsPrompt);
          } else {
            await _enterStage(_Stage.cIntro);
          }
        case _Stage.bAskPrompt:
          await _enterStage(_Stage.bAskPromptGap);
        case _Stage.bAskPromptGap:
          _bIndex = 0;
          await _enterStage(_Stage.bAskPrep);
        case _Stage.bAskPrep:
          await _enterStage(_Stage.bAskPrepGap);
        case _Stage.bAskPrepGap:
          await _enterStage(_Stage.bAskRecord);
        case _Stage.bAskRecord:
          final item = paper.partB.threeQuestions[_bIndex];
          final rec = await _recorder.stop();
          _partBItems.add(RecordedOpenItem(
            label: '三问 第 ${_bIndex + 1} 题',
            taskType: '角色扮演-提问',
            prompt: item.promptZh,
            keyPoints: item.keyPoints,
            fullScore: 2.0,
            referenceAnswer: item.references.join(' / '),
            audio: rec,
          ));
          await _enterStage(_Stage.bAskReply);
        case _Stage.bAskReply:
          await _enterStage(_Stage.bAskNextGap);
        case _Stage.bAskNextGap:
          if (_bIndex + 1 < paper.partB.threeQuestions.length) {
            _bIndex += 1;
            await _enterStage(_Stage.bAskPrep);
          } else if (paper.partB.fiveAnswers.isNotEmpty) {
            _bIndex = 0;
            await _enterStage(_Stage.bAnsPrompt);
          } else {
            await _enterStage(_Stage.cIntro);
          }
        case _Stage.bAnsPrompt:
          await _enterStage(_Stage.bAnsPromptGap);
        case _Stage.bAnsPromptGap:
          _bIndex = 0;
          await _enterStage(_Stage.bAnsListen1);
        case _Stage.bAnsListen1:
          await _enterStage(_Stage.bAnsListenGap);
        case _Stage.bAnsListenGap:
          await _enterStage(_Stage.bAnsListen2);
        case _Stage.bAnsListen2:
          await _enterStage(_Stage.bAnsPrep);
        case _Stage.bAnsPrep:
          await _enterStage(_Stage.bAnsRecord);
        case _Stage.bAnsRecord:
          final item = paper.partB.fiveAnswers[_bIndex];
          final rec = await _recorder.stop();
          _partBItems.add(RecordedOpenItem(
            label: '五答 第 ${_bIndex + 1} 题',
            taskType: '角色扮演-盲听回答',
            prompt: item.questionEn,
            keyPoints: item.keyPoints,
            fullScore: 2.0,
            referenceAnswer: item.references.join(' / '),
            audio: rec,
          ));
          await _enterStage(_Stage.bAnsNextGap);
        case _Stage.bAnsNextGap:
          if (_bIndex + 1 < paper.partB.fiveAnswers.length) {
            _bIndex += 1;
            await _enterStage(_Stage.bAnsListen1);
          } else {
            await _enterStage(_Stage.cIntro);
          }

        // Part C: Intro -> 5s -> PromptRead(15s) -> Listen1 -> 5s -> Listen2 -> Prep(60s) -> 5s -> Record(120s)
        case _Stage.cIntro:
          await _enterStage(_Stage.cIntroGap);
        case _Stage.cIntroGap:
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
          await _enterStage(_Stage.cPrepGap);
        case _Stage.cPrepGap:
          await _enterStage(_Stage.cRecord);
        case _Stage.cRecord:
          final rec = await _recorder.stop();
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
    final record = await widget.evaluator.evaluateFullExamBatch(
      paper: paper,
      bundle: bundle,
      candidateNo: widget.config.candidateNo,
      elapsedMs: elapsedMs,
      onProgress: (done, total, msg) {
        if (!mounted) return;
        setState(() {
          _gradeDone = done;
          _gradeTotal = total;
          _gradingHint = msg;
        });
      },
    );
    if (!mounted || _exiting) return;
    if (_exitDialogOpen) {
      final dlgCtx = _exitDialogContext;
      if (dlgCtx != null && dlgCtx.mounted) {
        Navigator.of(dlgCtx).pop(false);
      }
    }
    widget.onFinished(record);
  }

  Future<void> _stopAllExamMedia() async {
    _stageEpoch += 1;
    _clockTimer?.cancel();
    _clockTimer = null;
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
    try {
      return await showExamExitConfirmDialog(
        context,
        isGrading: _stage == _Stage.grading,
        onDialogContextChanged: (ctx) => _exitDialogContext = ctx,
      );
    } finally {
      _exitDialogOpen = false;
      _exitDialogContext = null;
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
      _Stage.examIntro || _Stage.examIntroGap => 0,
      _Stage.aIntro ||
      _Stage.aIntroGap ||
      _Stage.aListen ||
      _Stage.aListenGap ||
      _Stage.aPrep ||
      _Stage.aPrepGap ||
      _Stage.aListenAgain ||
      _Stage.aListenAgainGap ||
      _Stage.aRecord ||
      _Stage.aEndGap =>
        1,
      _Stage.bIntro ||
      _Stage.bIntroGap ||
      _Stage.bScenarioPrep ||
      _Stage.bCountdown321 ||
      _Stage.bDialogue ||
      _Stage.bDialogueGap ||
      _Stage.bAskPrompt ||
      _Stage.bAskPromptGap ||
      _Stage.bAskPrep ||
      _Stage.bAskPrepGap ||
      _Stage.bAskRecord ||
      _Stage.bAskReply ||
      _Stage.bAskNextGap ||
      _Stage.bAnsPrompt ||
      _Stage.bAnsPromptGap ||
      _Stage.bAnsListen1 ||
      _Stage.bAnsListenGap ||
      _Stage.bAnsListen2 ||
      _Stage.bAnsPrep ||
      _Stage.bAnsRecord ||
      _Stage.bAnsNextGap =>
        2,
      _Stage.cIntro ||
      _Stage.cIntroGap ||
      _Stage.cPromptRead ||
      _Stage.cListen1 ||
      _Stage.cListenGap ||
      _Stage.cListen2 ||
      _Stage.cPrep ||
      _Stage.cPrepGap ||
      _Stage.cRecord =>
        3,
      _Stage.grading => 4,
    };
  }

  String get _headerTitle {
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
              playbackSpeed: _stage == _Stage.grading ? null : _playbackSpeed,
              onPlaybackSpeedChanged: _stage == _Stage.grading ? null : _setPlaybackSpeed,
              isPaused: _stage == _Stage.grading ? null : _isPaused,
              onTogglePause: _stage == _Stage.grading ? null : _togglePause,
              onSkipStep: _stage == _Stage.grading ? null : _advanceStage,
              onVolumeChanged: (v) async {
                setState(() => _volume = v);
                await _player.setVolume(v);
              },
            ),
            Expanded(
              child: _buildStageBody(desktop),
            ),
            if (_stage != _Stage.grading &&
                _stage != _Stage.examIntro &&
                _stage != _Stage.examIntroGap &&
                _stage != _Stage.bCountdown321)
              CelstExamFooter(
                state: fState,
                statusTitle: _isPaused ? '已暂停' : fTitle,
                stageText: fStageText,
                progressRight: '${formatMmSs(elapsedSec)} / ${formatMmSs(_totalSec)}',
                progressPct: _progressPct,
                remainingSec: _remainSec,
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
    switch (_stage) {
      case _Stage.grading:
        return _buildGradingView();
      case _Stage.examIntro:
      case _Stage.examIntroGap:
        return _buildIntroView(desktop);
      case _Stage.aIntro:
      case _Stage.aIntroGap:
        return _buildPartIntroView(
          desktop,
          'Part A: Reading Aloud',
          'In this part, you are required to watch a video clip and read after the speaker in the video.',
        );
      case _Stage.bIntro:
      case _Stage.bIntroGap:
        return _buildPartIntroView(
          desktop,
          'Part B: Role Play',
          'In this part, you are required to act as a role and complete three communicative tasks: listen to a speaker, ask the speaker three questions and then answer five questions from the computer acting as another role.',
        );
      case _Stage.bCountdown321:
        return _buildBigCountdownView();
      case _Stage.bAskPrompt:
      case _Stage.bAskPromptGap:
        return _buildPartIntroView(
          desktop,
          'Part B · Ask Three Questions',
          _kPartBAskPromptText,
        );
      case _Stage.bAnsPrompt:
      case _Stage.bAnsPromptGap:
        return _buildPartIntroView(
          desktop,
          'Part B · Answer Five Questions',
          _kPartBAnsPromptText,
        );
      case _Stage.cIntro:
      case _Stage.cIntroGap:
        return _buildPartIntroView(
          desktop,
          'Part C: Retelling',
          'In this part, you are required to listen to a monologue, and then retell what you have heard in your own words.',
        );
      default:
        if (_partNumber == 1) {
          return Padding(
            padding: EdgeInsets.all(desktop ? 24 : 12),
            child: Center(
              child: ConstrainedBox(
                constraints: BoxConstraints(maxWidth: desktop ? kDesktopMaxWidth : 600),
                child: _buildPartAView(desktop),
              ),
            ),
          );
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
    return switch (_stage) {
      _Stage.examIntro || _Stage.examIntroGap => (ExamFooterState.listen, '开场播报', '考试即将开始'),
      _Stage.aIntro => (ExamFooterState.listen, '题型说明', 'Part A · 题型说明'),
      _Stage.aIntroGap => (ExamFooterState.prep, '过渡', 'Part A · 即将播放原音'),
      _Stage.aListen => (
          ExamFooterState.listen,
          _waitingForMedia ? '加载中' : '听原音',
          'Part A · 听原音',
        ),
      _Stage.aListenGap => (ExamFooterState.prep, '过渡', 'Part A · 即将进入准备'),
      _Stage.aPrep => (ExamFooterState.prep, '准备', 'Part A · 准备'),
      _Stage.aPrepGap => (ExamFooterState.prep, '过渡', 'Part A · 即将再听一遍'),
      _Stage.aListenAgain => (
          ExamFooterState.listen,
          _waitingForMedia ? '加载中' : '再听一遍',
          'Part A · 再听一遍',
        ),
      _Stage.aListenAgainGap => (ExamFooterState.prep, '过渡', 'Part A · 即将开始朗读'),
      _Stage.aRecord => (
          _waitingForMedia
              ? ExamFooterState.prep
              : (_micReady ? ExamFooterState.record : ExamFooterState.prep),
          _waitingForMedia ? '加载中' : (_micReady ? '录音中' : '准备录音'),
          'Part A · 朗读',
        ),
      _Stage.aEndGap => (ExamFooterState.prep, '过渡', '即将进入 Part B'),
      _Stage.bIntro => (ExamFooterState.listen, '题型说明', 'Part B · 题型说明'),
      _Stage.bIntroGap => (ExamFooterState.prep, '过渡', 'Part B · 即将阅读情景'),
      _Stage.bScenarioPrep => (ExamFooterState.prep, '准备', 'Part B · 阅读情景'),
      _Stage.bCountdown321 => (ExamFooterState.prep, '准备', 'Part B · 即将播放对话'),
      _Stage.bDialogue => (
          ExamFooterState.listen,
          _waitingForMedia ? '加载中' : '听对话',
          'Part B · 听对话',
        ),
      _Stage.bDialogueGap => (ExamFooterState.prep, '过渡', 'Part B · 即将提示三问'),
      _Stage.bAskPrompt => (ExamFooterState.listen, '题型提示', 'Part B · 三问说明'),
      _Stage.bAskPromptGap => (ExamFooterState.prep, '过渡', 'Part B · 即将开始三问'),
      _Stage.bAskPrep => (ExamFooterState.prep, '看题目', '三问 ${_bIndex + 1}/$askTotal · 看题目'),
      _Stage.bAskPrepGap => (ExamFooterState.prep, '准备', '三问 ${_bIndex + 1}/$askTotal · 准备'),
      _Stage.bAskRecord => (
          _micReady ? ExamFooterState.record : ExamFooterState.prep,
          _micReady ? '录音中' : '准备录音',
          '三问 ${_bIndex + 1}/$askTotal · 提问',
        ),
      _Stage.bAskReply => (
          ExamFooterState.listen,
          _waitingForMedia ? '加载中' : '电脑答',
          '三问 ${_bIndex + 1}/$askTotal · 听回答',
        ),
      _Stage.bAskNextGap => (ExamFooterState.prep, '过渡', '三问 ${_bIndex + 1}/$askTotal · 准备下一环节'),
      _Stage.bAnsPrompt => (ExamFooterState.listen, '题型提示', 'Part B · 五答说明'),
      _Stage.bAnsPromptGap => (ExamFooterState.prep, '过渡', 'Part B · 即将开始五答'),
      _Stage.bAnsListen1 => (
          ExamFooterState.listen,
          _waitingForMedia ? '加载中' : '听提问',
          '五答 ${_bIndex + 1}/$ansTotal · 第 1 遍',
        ),
      _Stage.bAnsListenGap => (ExamFooterState.prep, '过渡', '五答 ${_bIndex + 1}/$ansTotal · 即将再听一遍'),
      _Stage.bAnsListen2 => (
          ExamFooterState.listen,
          _waitingForMedia ? '加载中' : '听提问',
          '五答 ${_bIndex + 1}/$ansTotal · 第 2 遍',
        ),
      _Stage.bAnsPrep => (ExamFooterState.prep, '准备', '五答 ${_bIndex + 1}/$ansTotal · 准备'),
      _Stage.bAnsRecord => (
          _micReady ? ExamFooterState.record : ExamFooterState.prep,
          _micReady ? '录音中' : '准备录音',
          '五答 ${_bIndex + 1}/$ansTotal · 作答',
        ),
      _Stage.bAnsNextGap => (ExamFooterState.prep, '过渡', '五答 ${_bIndex + 1}/$ansTotal · 准备下一环节'),
      _Stage.cIntro => (ExamFooterState.listen, '题型说明', 'Part C · 题型说明'),
      _Stage.cIntroGap => (ExamFooterState.prep, '过渡', 'Part C · 即将阅读提示词'),
      _Stage.cPromptRead => (ExamFooterState.prep, '看提示词', 'Part C · 看提示词'),
      _Stage.cListen1 => (
          ExamFooterState.listen,
          _waitingForMedia ? '加载中' : '听故事',
          'Part C · 第 1 / 2 遍',
        ),
      _Stage.cListenGap => (ExamFooterState.prep, '过渡', 'Part C · 即将再听一遍'),
      _Stage.cListen2 => (
          ExamFooterState.listen,
          _waitingForMedia ? '加载中' : '听故事',
          'Part C · 第 2 / 2 遍',
        ),
      _Stage.cPrep => (ExamFooterState.prep, '准备', 'Part C · 准备'),
      _Stage.cPrepGap => (ExamFooterState.prep, '过渡', 'Part C · 即将开始复述'),
      _Stage.cRecord => (
          _micReady ? ExamFooterState.record : ExamFooterState.prep,
          _micReady ? '录音中' : '准备录音',
          'Part C · 复述',
        ),
      _Stage.grading => (ExamFooterState.listen, '评卷中', '正在评分'),
    };
  }

  Widget _buildPartIntroView(bool desktop, String heading, String body) {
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
              color: Colors.white,
              borderRadius: BorderRadius.circular(12),
              border: Border.all(color: CelstColors.cardBorder),
            ),
            child: Column(
              mainAxisSize: MainAxisSize.min,
              children: [
                Container(
                  width: 56,
                  height: 56,
                  decoration: const BoxDecoration(
                    color: CelstColors.infoBg,
                    shape: BoxShape.circle,
                  ),
                  child: const Icon(
                    Icons.volume_up_rounded,
                    size: 30,
                    color: CelstColors.bluePrimary,
                  ),
                ),
                const SizedBox(height: 22),
                Text(
                  heading,
                  textAlign: TextAlign.center,
                  style: TextStyle(
                    fontSize: desktop ? 26 : 21,
                    fontWeight: FontWeight.w800,
                    color: CelstColors.blueDark,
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
                    color: CelstColors.textPrimary,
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
              color: Colors.white,
              borderRadius: BorderRadius.circular(12),
              border: Border.all(color: CelstColors.cardBorder),
            ),
            child: Column(
              mainAxisSize: MainAxisSize.min,
              children: [
                Container(
                  width: desktop ? 56 : 48,
                  height: desktop ? 56 : 48,
                  decoration: const BoxDecoration(
                    color: CelstColors.infoBg,
                    shape: BoxShape.circle,
                  ),
                  child: Icon(
                    Icons.volume_up_rounded,
                    size: desktop ? 30 : 26,
                    color: CelstColors.bluePrimary,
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
                    color: CelstColors.blueDark,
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
                    color: CelstColors.textBody,
                  ),
                ),
                SizedBox(height: desktop ? 24 : 16),
                if (desktop)
                  Row(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    children: List.generate(parts.length, (i) {
                      final (title, desc) = parts[i];
                      return Expanded(
                        child: Container(
                          margin: EdgeInsets.only(right: i < 2 ? 14 : 0),
                          padding: const EdgeInsets.all(16),
                          decoration: BoxDecoration(
                            color: const Color(0xFFF8FAFC),
                            borderRadius: BorderRadius.circular(10),
                            border: Border.all(color: CelstColors.cardBorder),
                          ),
                          child: Column(
                            crossAxisAlignment: CrossAxisAlignment.start,
                            children: [
                              Text(
                                title,
                                style: const TextStyle(
                                  fontSize: 14,
                                  fontWeight: FontWeight.w700,
                                  color: CelstColors.blueDark,
                                ),
                              ),
                              const SizedBox(height: 8),
                              Text(
                                desc,
                                style: const TextStyle(
                                  fontSize: 13,
                                  height: 1.5,
                                  color: CelstColors.textPrimary,
                                ),
                              ),
                            ],
                          ),
                        ),
                      );
                    }),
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
                          color: const Color(0xFFF8FAFC),
                          borderRadius: BorderRadius.circular(8),
                          border: Border.all(color: CelstColors.cardBorder),
                        ),
                        child: Column(
                          crossAxisAlignment: CrossAxisAlignment.start,
                          children: [
                            Text(
                              title,
                              style: const TextStyle(
                                fontSize: 13.5,
                                fontWeight: FontWeight.w700,
                                color: CelstColors.blueDark,
                              ),
                            ),
                            const SizedBox(height: 4),
                            Text(
                              desc,
                              style: const TextStyle(
                                fontSize: 12.5,
                                height: 1.45,
                                color: CelstColors.textPrimary,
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

  Widget _stepRow(List<(String, bool, bool)> items) {
    return Row(
      children: List.generate(items.length, (i) {
        final (label, active, done) = items[i];
        return Expanded(
          child: Container(
            margin: EdgeInsets.only(right: i < items.length - 1 ? 5 : 0),
            padding: const EdgeInsets.symmetric(vertical: 6, horizontal: 2),
            decoration: BoxDecoration(
              color: active
                  ? CelstColors.bluePrimary
                  : (done ? CelstColors.greenBg : Colors.white),
              borderRadius: BorderRadius.circular(6),
              border: Border.all(
                color: active
                    ? CelstColors.blueDark
                    : (done ? CelstColors.greenBorder : CelstColors.cardBorder),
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
                    : (done ? CelstColors.greenDark : CelstColors.textMuted),
              ),
            ),
          ),
        );
      }),
    );
  }

  Widget _buildPartAView(bool desktop) {
    final inListen = _stage == _Stage.aListen || _stage == _Stage.aListenGap;
    final inPrep = _stage == _Stage.aPrep || _stage == _Stage.aPrepGap;
    final inListenAgain =
        _stage == _Stage.aListenAgain || _stage == _Stage.aListenAgainGap;
    final inRecord = _stage == _Stage.aRecord || _stage == _Stage.aEndGap;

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

    Widget content;
    if (showVideo) {
      content = Container(
        padding: EdgeInsets.all(desktop ? 14 : 6),
        decoration: BoxDecoration(
          color: Colors.white,
          borderRadius: BorderRadius.circular(12),
          border: Border.all(
            color: _stage == _Stage.aRecord
                ? CelstColors.redBorder
                : CelstColors.cardBorder,
            width: _stage == _Stage.aRecord ? 1.5 : 1,
          ),
        ),
        child: PartAVideoPlayer(
          videoBytes: paper.partAVideoBytes,
          videoUrl: paper.partA.videoUrl,
          videoSource: paper.effectivePartAVideoSource,
          externalAudioBytes: paper.audioAssets[paper.partA.modelAudio],
          subtitles: paper.partA.subtitles,
          volume: _volume,
          muted: _stage == _Stage.aRecord,
          playing: !_isPaused && (_stage == _Stage.aListen || _partARecordingStarted),
          playbackRate: _playbackSpeed,
          showSubtitleOverlay: !paper.partA.burnedInSubtitles,
          startSec: segStart,
          endSec: segEnd,
          sourceBvid: paper.partA.sourceBvid,
          sourcePage: paper.partA.sourcePage,
          playToken: _partAVideoToken,
          compact: !desktop,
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
      );
    } else {
      content = Stack(
        alignment: Alignment.center,
        children: [
          if (showHiddenAudioVideo)
            Positioned(
              left: 0,
              top: 0,
              width: 1,
              height: 1,
              child: IgnorePointer(
                child: Opacity(
                  opacity: 0.0,
                  child: PartAVideoPlayer(
                    videoBytes: paper.partAVideoBytes,
                    videoUrl: paper.partA.videoUrl,
                    videoSource: paper.effectivePartAVideoSource,
                    externalAudioBytes: paper.audioAssets[paper.partA.modelAudio],
                    subtitles: const [],
                    volume: _volume,
                    muted: false,
                    playing: !_isPaused,
                    playbackRate: _playbackSpeed,
                    showSubtitleOverlay: false,
                    startSec: paper.effectivePartAListenStartSec,
                    endSec: paper.effectivePartAListenEndSec,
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
                color: Colors.white,
                borderRadius: BorderRadius.circular(10),
                border: Border.all(color: CelstColors.cardBorder),
              ),
              child: ClipRRect(
                borderRadius: BorderRadius.circular(9),
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.stretch,
                  children: [
                    Container(
                      height: 3,
                      color: inRecord ? CelstColors.red : CelstColors.bluePrimary,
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

    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        _stepRow([
          ('听原音', inListen, inPrep || inListenAgain || inRecord),
          ('准备', inPrep, inListenAgain || inRecord),
          ('再听一遍', inListenAgain, inRecord),
          ('朗读', inRecord, false),
        ]),
        SizedBox(height: desktop ? 16 : 10),
        Expanded(
          child: Center(
            child: content,
          ),
        ),
      ],
    );
  }

  /// 16:9 subtitle-synced stage used when remote Part A video is offline/blocked or unavailable.
  Widget _buildSubtitleTimelineStage(bool desktop, {required bool muted}) {
    final cues = paper.partA.subtitles;
    final activeCue = SubtitleCue.activeTextAt(cues, _subtitleElapsedMs.round());
    final totalMs = cues.isNotEmpty
        ? cues.last.endMs
        : (_totalMs).clamp(1000, 300000);
    final progress = totalMs > 0 ? (_subtitleElapsedMs / totalMs).clamp(0.0, 1.0) : 0.0;
    final bvid = paper.partA.sourceBvid;
    final page = paper.partA.sourcePage;

    return Container(
      padding: EdgeInsets.all(desktop ? 14 : 6),
      decoration: BoxDecoration(
        color: Colors.white,
        borderRadius: BorderRadius.circular(12),
        border: Border.all(
          color: muted ? CelstColors.redBorder : CelstColors.cardBorder,
          width: muted ? 1.5 : 1,
        ),
      ),
      child: ClipRRect(
        borderRadius: BorderRadius.circular(10),
        child: AspectRatio(
          aspectRatio: 16 / 9,
          child: Container(
            decoration: const BoxDecoration(
              gradient: LinearGradient(
                begin: Alignment.topLeft,
                end: Alignment.bottomRight,
                colors: [Color(0xFF0F2942), Color(0xFF1A4369), Color(0xFF12304A)],
              ),
            ),
            child: Stack(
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
                    padding: EdgeInsets.symmetric(horizontal: desktop ? 36 : 16),
                    child: Text(
                      activeCue ?? (muted ? '请跟随字幕自然朗读...' : '准备朗读中...'),
                      textAlign: TextAlign.center,
                      style: TextStyle(
                        color: activeCue != null ? Colors.white : Colors.white60,
                        fontSize: desktop ? 21 : 14.5,
                        fontWeight: activeCue != null ? FontWeight.w700 : FontWeight.w500,
                        height: 1.45,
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
                      muted ? CelstColors.red : const Color(0xFF60A5FA),
                    ),
                  ),
                ),
              ],
            ),
          ),
        ),
      ),
    );
  }

  Widget _buildHighlightedPassage(String text, String? hl, double fontSize) {
    // Keep preparation / listen-again passage clean without distracting highlight blocks.
    return Text(
      text,
      style: TextStyle(fontSize: fontSize, height: 1.8, color: CelstColors.textPrimary),
    );
  }

  Widget _buildPartBView(bool desktop) {
    final inDialogue = _stage == _Stage.bScenarioPrep ||
        _stage == _Stage.bDialogue ||
        _stage == _Stage.bDialogueGap;
    final inAsk = _stage == _Stage.bAskPrep ||
        _stage == _Stage.bAskPrepGap ||
        _stage == _Stage.bAskRecord ||
        _stage == _Stage.bAskReply ||
        _stage == _Stage.bAskNextGap;

    final scenarioCard = Container(
      padding: EdgeInsets.all(desktop ? 22 : 14),
      decoration: BoxDecoration(
        color: CelstColors.infoBg,
        borderRadius: BorderRadius.circular(10),
        border: Border.all(color: CelstColors.infoBorder),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          if (desktop) ...[
            const Text(
              '情景说明',
              style: TextStyle(
                fontSize: 13.5,
                fontWeight: FontWeight.w700,
                color: CelstColors.blueDark,
              ),
            ),
            const SizedBox(height: 10),
          ],
          Text(
            paper.partB.scenarioZh,
            style: TextStyle(
              fontSize: desktop ? 15.5 : 13.5,
              height: desktop ? 1.65 : 1.5,
              color: CelstColors.textPrimary,
            ),
          ),
          if (paper.partB.vocabHints.isNotEmpty) ...[
            SizedBox(height: desktop ? 14 : 8),
            Wrap(
              spacing: 6,
              runSpacing: 6,
              children: paper.partB.vocabHints
                  .map((v) => Container(
                        padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 4),
                        decoration: BoxDecoration(
                          color: Colors.white,
                          borderRadius: BorderRadius.circular(5),
                          border: Border.all(color: const Color(0xFFBFDBFE)),
                        ),
                        child: Text(v, style: const TextStyle(fontSize: 12.5, color: CelstColors.textBody)),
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
            decoration: BoxDecoration(
              color: Colors.white,
              borderRadius: BorderRadius.circular(10),
              border: Border.all(color: CelstColors.cardBorder),
            ),
            child: Column(
              children: [
                Icon(
                  _stage == _Stage.bScenarioPrep
                      ? Icons.menu_book_rounded
                      : Icons.headphones_rounded,
                  size: 52,
                  color: _stage == _Stage.bScenarioPrep
                      ? CelstColors.orange
                      : CelstColors.bluePrimary,
                ),
                const SizedBox(height: 14),
                Text(
                  _stage == _Stage.bScenarioPrep
                      ? '请阅读情景说明并做好准备'
                      : (_stage == _Stage.bDialogueGap
                          ? '对话结束，即将进入提问说明'
                          : '请认真听对话'),
                  style: TextStyle(
                    fontSize: desktop ? 21 : 17.5,
                    fontWeight: FontWeight.w700,
                    color: _stage == _Stage.bScenarioPrep
                        ? CelstColors.orangeDark
                        : CelstColors.blueDark,
                  ),
                ),
              ],
            ),
          )
        : (inAsk ? _buildSingleAskCard(desktop) : _buildSingleAnsCard(desktop));

    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        _stepRow([
          ('听对话', inDialogue, !inDialogue),
          ('三问', inAsk, !inDialogue && !inAsk),
          ('五答', !inDialogue && !inAsk, false),
        ]),
        SizedBox(height: desktop ? 20 : 10),
        if (desktop)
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
    final questions = paper.partB.threeQuestions;
    if (questions.isEmpty) return const SizedBox.shrink();
    final safeIdx = _bIndex.clamp(0, questions.length - 1);
    final q = questions[safeIdx];
    final (stateTxt, stateFg, stateBg) = switch (_stage) {
      _Stage.bAskPrep => ('看题目', CelstColors.orangeDark, CelstColors.orangeBg),
      _Stage.bAskPrepGap => ('准备', CelstColors.orangeDark, CelstColors.orangeBg),
      _Stage.bAskRecord => (
          _micReady ? '提问录音中' : '开启麦克风...',
          _micReady ? CelstColors.red : CelstColors.orangeDark,
          _micReady ? CelstColors.redBg : CelstColors.orangeBg,
        ),
      _ => ('电脑回答', CelstColors.blueDark, CelstColors.infoBg),
    };

    return Container(
      padding: EdgeInsets.all(desktop ? 32 : 20),
      decoration: BoxDecoration(
        color: Colors.white,
        borderRadius: BorderRadius.circular(10),
        border: Border.all(color: CelstColors.cardBorder),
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
                      ? CelstColors.green
                      : (active ? CelstColors.bluePrimary : const Color(0xFFF1F5F9)),
                  border: Border.all(
                    color: done
                        ? CelstColors.green
                        : (active ? CelstColors.blueDark : CelstColors.cardBorder),
                  ),
                ),
                child: done
                    ? const Icon(Icons.check, size: 15, color: Colors.white)
                    : Text(
                        '${i + 1}',
                        style: TextStyle(
                          fontSize: 13,
                          fontWeight: FontWeight.w700,
                          color: active ? Colors.white : CelstColors.textMuted,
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
                style: const TextStyle(
                  fontSize: 13.5,
                  fontWeight: FontWeight.w700,
                  color: CelstColors.textMuted,
                ),
              ),
              const Spacer(),
              Container(
                padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 4),
                decoration: BoxDecoration(
                  color: stateBg,
                  borderRadius: BorderRadius.circular(999),
                ),
                child: Text(
                  stateTxt,
                  style: TextStyle(fontSize: 12, fontWeight: FontWeight.w700, color: stateFg),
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
              color: CelstColors.textPrimary,
            ),
          ),
        ],
      ),
    );
  }

  /// Displays STRICTLY ONE active item at a time during Part B 五答 (blind listening).
  Widget _buildSingleAnsCard(bool desktop) {
    final answers = paper.partB.fiveAnswers;
    final total = answers.length;
    final safeIdx = total == 0 ? 0 : _bIndex.clamp(0, total - 1);
    final (stateTxt, icon, color) = switch (_stage) {
      _Stage.bAnsListen1 => ('听提问（第 1 遍）', Icons.headphones_rounded, CelstColors.bluePrimary),
      _Stage.bAnsListenGap => ('请准备再听一遍', Icons.schedule_rounded, CelstColors.orange),
      _Stage.bAnsListen2 => ('听提问（第 2 遍）', Icons.headphones_rounded, CelstColors.bluePrimary),
      _Stage.bAnsPrep => ('准备作答', Icons.schedule_rounded, CelstColors.orange),
      _Stage.bAnsNextGap => ('即将进入下一题', Icons.schedule_rounded, CelstColors.orange),
      _ => (
          _micReady ? '作答录音中' : '开启麦克风...',
          Icons.mic_rounded,
          _micReady ? CelstColors.red : CelstColors.orange,
        ),
    };

    return Container(
      padding: EdgeInsets.symmetric(vertical: desktop ? 40 : 28, horizontal: 20),
      decoration: BoxDecoration(
        color: Colors.white,
        borderRadius: BorderRadius.circular(10),
        border: Border.all(color: CelstColors.cardBorder),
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
                      ? CelstColors.green
                      : (active ? CelstColors.bluePrimary : const Color(0xFFF1F5F9)),
                  border: Border.all(
                    color: done
                        ? CelstColors.green
                        : (active ? CelstColors.blueDark : CelstColors.cardBorder),
                  ),
                ),
                child: done
                    ? const Icon(Icons.check, color: Colors.white, size: 15)
                    : Text(
                        '${i + 1}',
                        style: TextStyle(
                          fontSize: 13,
                          fontWeight: FontWeight.w700,
                          color: active ? Colors.white : CelstColors.textMuted,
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
            style: const TextStyle(
              fontSize: 13.5,
              fontWeight: FontWeight.w700,
              color: CelstColors.textMuted,
            ),
          ),
          const SizedBox(height: 6),
          Text(
            stateTxt,
            style: TextStyle(
              fontSize: desktop ? 20 : 17.5,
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
    final inPrompt = _stage == _Stage.cPromptRead;
    final inListen1 = _stage == _Stage.cListen1 || _stage == _Stage.cListenGap;
    final inListen2 = _stage == _Stage.cListen2;
    final inPrep = _stage == _Stage.cPrep || _stage == _Stage.cPrepGap;
    final inRecord = _stage == _Stage.cRecord;

    final synopsisCard = Container(
      decoration: BoxDecoration(
        color: CelstColors.infoBg,
        borderRadius: BorderRadius.circular(10),
        border: Border.all(color: CelstColors.infoBorder),
      ),
      child: ClipRRect(
        borderRadius: BorderRadius.circular(9),
        child: IntrinsicHeight(
          child: Row(
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              Container(width: 4, color: CelstColors.blueDark),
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
                          color: CelstColors.blueDark,
                        ),
                      ),
                      SizedBox(height: desktop ? 10 : 5),
                      Text(
                        paper.partC.storyHintZh,
                        style: TextStyle(
                          fontSize: desktop ? 17 : 13.5,
                          height: desktop ? 1.65 : 1.45,
                          color: CelstColors.textPrimary,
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
        color: Colors.white,
        borderRadius: BorderRadius.circular(10),
        border: Border.all(color: CelstColors.cardBorder),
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
              color: CelstColors.textPrimary,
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
                      color: const Color(0xFFF8FAFC),
                      borderRadius: BorderRadius.circular(6),
                      border: Border.all(color: const Color(0xFFBFDBFE)),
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
                              color: CelstColors.blueDark,
                            ),
                          ),
                          if (k.zh.isNotEmpty)
                            TextSpan(
                              text: '  ${k.zh}',
                              style: TextStyle(
                                fontSize: desktop ? 13 : 11.5,
                                color: CelstColors.textMuted,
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
        if (desktop)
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
    final pct = _gradeTotal > 0 ? (_gradeDone / _gradeTotal).clamp(0.0, 1.0) : 0.0;
    return Center(
      child: Container(
        margin: const EdgeInsets.all(20),
        padding: const EdgeInsets.all(28),
        constraints: const BoxConstraints(maxWidth: 380),
        decoration: BoxDecoration(
          color: Colors.white,
          borderRadius: BorderRadius.circular(12),
          border: Border.all(color: CelstColors.cardBorder),
        ),
        child: Column(
          mainAxisSize: MainAxisSize.min,
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            const Center(child: CircularProgressIndicator(color: CelstColors.bluePrimary)),
            const SizedBox(height: 18),
            const Text(
              '正在评分',
              textAlign: TextAlign.center,
              style: TextStyle(fontSize: 17, fontWeight: FontWeight.w700, color: CelstColors.blueDark),
            ),
            const SizedBox(height: 12),
            ClipRRect(
              borderRadius: BorderRadius.circular(999),
              child: LinearProgressIndicator(
                value: pct,
                minHeight: 7,
                backgroundColor: const Color(0xFFE2E8F0),
                valueColor: const AlwaysStoppedAnimation<Color>(CelstColors.bluePrimary),
              ),
            ),
            const SizedBox(height: 8),
            Text(
              '$_gradeDone / $_gradeTotal',
              textAlign: TextAlign.center,
              style: const TextStyle(fontSize: 13, fontWeight: FontWeight.w700, color: CelstColors.blueDark),
            ),
            const SizedBox(height: 4),
            Text(
              _gradingHint,
              textAlign: TextAlign.center,
              style: const TextStyle(fontSize: 12.5, color: CelstColors.textMuted),
            ),
          ],
        ),
      ),
    );
  }
}
