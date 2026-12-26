import 'dart:async';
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
import '../widgets/exam_chrome.dart';
import '../widgets/part_a_video_player.dart';
import 'home_screen.dart';

enum ExamInitialStage {
  intro,
  partAIntro,
  partA,
  partBIntro,
  partBAsk,
  partBAns,
  partCIntro,
  partC,
}

enum _Stage {
  // Opening intro
  examIntro,
  // Part A
  aIntro,
  aListen,
  aPrep,
  aRecord,
  // Part B
  bIntro,
  bDialogue1,
  bDialogue2,
  bAskPrep,
  bAskRecord,
  bAskReply,
  bAnsListen,
  bAnsPrep,
  bAnsRecord,
  // Part C
  cIntro,
  cListen1,
  cListen2,
  cPrep,
  cRecord,
  // Done
  grading,
}

/// Minimalist CELST exam flow:
/// Opening Intro ("Welcome to the English Listening and Speaking Test.")
///   -> Part A (Reading Aloud)
///   -> Part B (Dialogue 2x -> 三问 one-by-one -> 五答 one-by-one blind)
///   -> Part C (Retelling, fits 360x640 with zero scrolling)
///   -> Batch upload & grading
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
  Timer? _tickTimer;

  final List<double> _waveLevels = List.filled(36, 0.12, growable: true);
  late final Uint8List _beepWav;
  late final DateTime _startedAt;
  final Map<String, Uint8List> _bundledAudioCache = {};
  int _partAVideoToken = 0;
  int? _measuredPartAVideoSec;
  int _stageEpoch = 0;
  bool _partARecordingStarted = false;
  bool _micReady = false;
  bool _partAVideoFallback = false;
  Timer? _subtitleTicker;
  int _subtitleElapsedMs = 0;
  DateTime? _subtitleStartAt;

  _Stage _stage = _Stage.examIntro;
  int _bIndex = 0;
  int _totalSec = 10;
  int _remainSec = 10;
  bool _advancing = false;
  int _gradeDone = 0;
  int _gradeTotal = 10;
  String _gradingHint = '正在上传评分...';

  // Local audio buffers: uploaded in one batch after the entire exam ends.
  RecordedAudio? _partAAudio;
  final List<RecordedOpenItem> _partBItems = [];
  RecordedOpenItem? _partCItem;

  CelstPaper get paper => widget.config.paper;
  double _volume = 1.0;

  @override
  void initState() {
    super.initState();
    _volume = widget.config.volume;
    _recorder.recordVolume = widget.config.recordVolume;
    _startedAt = DateTime.now();
    _beepWav = generateBeepWav();
    _levelSub = _recorder.levelStream.listen((lvl) {
      if (!mounted) return;
      setState(() {
        _waveLevels.add(lvl);
        if (_waveLevels.length > 48) _waveLevels.removeAt(0);
      });
    });
    _completeSub = _player.onPlayerComplete.listen((_) {
      if (!mounted) return;
      if (_stage == _Stage.examIntro ||
          _stage == _Stage.aIntro ||
          _stage == _Stage.bIntro ||
          _stage == _Stage.cIntro ||
          (_stage == _Stage.aListen && (!paper.hasPartAVideo || _partAVideoFallback))) {
        _advanceStage();
      }
    });

    final start = widget.startAtPartC ? ExamInitialStage.partC : widget.initialStage;
    _stage = switch (start) {
      ExamInitialStage.intro => _Stage.examIntro,
      ExamInitialStage.partAIntro => _Stage.aIntro,
      ExamInitialStage.partA => _Stage.aListen,
      ExamInitialStage.partBIntro => _Stage.bIntro,
      ExamInitialStage.partBAsk => _Stage.bAskPrep,
      ExamInitialStage.partBAns => _Stage.bAnsListen,
      ExamInitialStage.partCIntro => _Stage.cIntro,
      ExamInitialStage.partC => _Stage.cListen1,
    };
    if (_stage == _Stage.aListen) {
      _totalSec = paper.resolvedPartAListenSec;
      _remainSec = _totalSec;
    } else if (_stage == _Stage.cListen1) {
      _totalSec = 60;
      _remainSec = 60;
    } else if (_stage == _Stage.cRecord) {
      _totalSec = paper.partC.recordSec > 0 ? paper.partC.recordSec : 120;
      _remainSec = _totalSec;
    }
    _enterStage(_stage);
  }

  @override
  void dispose() {
    _stageEpoch += 1;
    _tickTimer?.cancel();
    _subtitleTicker?.cancel();
    _completeSub?.cancel();
    _levelSub?.cancel();
    _recorder.dispose();
    _player.dispose();
    super.dispose();
  }

  int _durationToSeconds(Duration? dur, int fallbackSec) {
    if (dur == null || dur.inMilliseconds < 1000) return fallbackSec;
    return (dur.inMilliseconds / 1000.0).ceil();
  }

  void _startSubtitleTicker() {
    _subtitleTicker?.cancel();
    _subtitleStartAt = DateTime.now();
    _subtitleElapsedMs = 0;
    _subtitleTicker = Timer.periodic(const Duration(milliseconds: 100), (t) {
      if (!mounted) {
        t.cancel();
        return;
      }
      final start = _subtitleStartAt;
      if (start == null) return;
      final elapsed = DateTime.now().difference(start).inMilliseconds;
      if ((elapsed - _subtitleElapsedMs).abs() >= 80) {
        setState(() => _subtitleElapsedMs = elapsed);
      }
    });
  }

  void _stopSubtitleTicker() {
    _subtitleTicker?.cancel();
    _subtitleTicker = null;
    _subtitleStartAt = null;
    _subtitleElapsedMs = 0;
  }

  void _activatePartAFallback() {
    if (!mounted || _partAVideoFallback) return;
    final epoch = _stageEpoch;
    setState(() => _partAVideoFallback = true);
    if (_stage == _Stage.aListen) {
      if (paper.hasPartASubtitleTimeline) {
        _startSubtitleTicker();
      }
      unawaited(
        _playPaperAudio(
          paper.partA.modelAudio,
          epoch,
          fallbackSec: paper.resolvedPartAListenSec,
        ),
      );
    } else if (_stage == _Stage.aRecord) {
      if (paper.hasPartASubtitleTimeline) {
        _startSubtitleTicker();
      }
      _startCountdown(_remainSec > 0 ? _remainSec : paper.resolvedPartARecordSec);
    }
  }

  Future<void> _playBundledAudio(
    String assetPath,
    int epoch, {
    required int fallbackSec,
  }) async {
    try {
      var bytes = _bundledAudioCache[assetPath];
      if (bytes == null) {
        bytes = (await rootBundle.load(assetPath)).buffer.asUint8List();
        _bundledAudioCache[assetPath] = bytes;
      }
      if (!mounted || epoch != _stageEpoch) return;
      await _player.setVolume(_volume);
      if (!mounted || epoch != _stageEpoch) return;
      final dur = await _player.playBytes(bytes, mimeType: 'audio/mpeg');
      if (!mounted || epoch != _stageEpoch) return;
      final sec = _durationToSeconds(dur, fallbackSec).clamp(4, 90);
      _startCountdown(sec);
    } catch (_) {
      if (!mounted || epoch != _stageEpoch) return;
      _startCountdown(fallbackSec);
    }
  }

  Future<void> _playRemoteAudioSegment({
    required int epoch,
    required String assetKey,
    required List<String> audioUrls,
    double? startSec,
    double? endSec,
    required int fallbackSec,
    int? minSec,
  }) async {
    final bytes = paper.audioAssets[assetKey];
    if (bytes != null && bytes.isNotEmpty) {
      await _playPaperAudio(assetKey, epoch, fallbackSec: fallbackSec, minSec: minSec);
      return;
    }
    if (audioUrls.isEmpty) {
      if (!mounted || epoch != _stageEpoch) return;
      _startCountdown(fallbackSec);
      return;
    }
    final expectedSec = (endSec != null && startSec != null && endSec > startSec)
        ? (endSec - startSec).ceil()
        : fallbackSec;
    try {
      await _player.setVolume(_volume);
      if (!mounted || epoch != _stageEpoch) return;
      final dur = await _player.playUrlSegment(
        audioUrls,
        startSec: startSec ?? 0,
        endSec: endSec,
      );
      if (!mounted || epoch != _stageEpoch) return;
      final sec = (endSec != null && startSec != null && endSec > startSec)
          ? expectedSec
          : _durationToSeconds(dur, expectedSec);
      _startCountdown(sec.clamp(minSec ?? 3, 240));
    } catch (_) {
      if (!mounted || epoch != _stageEpoch) return;
      _startCountdown(expectedSec.clamp(minSec ?? 3, 240));
    }
  }

  Future<void> _playPaperAudio(
    String key,
    int epoch, {
    int fallbackSec = 8,
    int? minSec,
  }) async {
    final bytes = paper.audioAssets[key];
    if (bytes == null || bytes.isEmpty) {
      if (!mounted || epoch != _stageEpoch) return;
      _startCountdown(fallbackSec);
      return;
    }
    try {
      await _player.setVolume(_volume);
      if (!mounted || epoch != _stageEpoch) return;
      final mime = key.toLowerCase().endsWith('.wav') ? 'audio/wav' : 'audio/mpeg';
      final dur = await _player.playBytes(bytes, mimeType: mime);
      if (!mounted || epoch != _stageEpoch) return;
      final sec = _durationToSeconds(dur, fallbackSec).clamp(minSec ?? 3, 180);
      _startCountdown(sec, graceExtraSec: _stage == _Stage.aListen ? 3 : 0);
    } catch (_) {
      if (!mounted || epoch != _stageEpoch) return;
      _startCountdown(fallbackSec);
    }
  }

  void _startCountdown(int seconds, {int graceExtraSec = 0}) {
    if (!mounted) return;
    _tickTimer?.cancel();
    var graceLeft = graceExtraSec < 0 ? 0 : graceExtraSec;
    setState(() {
      _totalSec = seconds < 1 ? 1 : seconds;
      _remainSec = _totalSec;
    });
    _tickTimer = Timer.periodic(const Duration(seconds: 1), (t) {
      if (!mounted) {
        t.cancel();
        return;
      }
      if (_remainSec <= 1) {
        if (_remainSec > 0) setState(() => _remainSec = 0);
        if (graceLeft > 0) {
          graceLeft -= 1;
          return;
        }
        t.cancel();
        _advanceStage();
      } else {
        setState(() => _remainSec -= 1);
      }
    });
  }

  /// Displays [totalSec] immediately and keeps a safety-only timeout so video playback
  /// advances from `onCompleted` instead of being cut off early by a wall-clock ticker.
  void _startPlaybackDrivenCountdown(int totalSec, {int safetyExtraSec = 25}) {
    if (!mounted) return;
    _tickTimer?.cancel();
    final safeTotal = totalSec < 1 ? 1 : totalSec;
    final epoch = _stageEpoch;
    setState(() {
      _totalSec = safeTotal;
      _remainSec = safeTotal;
    });
    _tickTimer = Timer(Duration(seconds: safeTotal + safetyExtraSec), () {
      if (!mounted || epoch != _stageEpoch) return;
      _advanceStage();
    });
  }

  void _syncPlaybackRemaining(int relativePosMs) {
    if (!mounted) return;
    if (_stage != _Stage.aListen && _stage != _Stage.aRecord) return;
    final next = ((_totalSec * 1000 - relativePosMs) / 1000.0).ceil().clamp(0, _totalSec);
    if (next != _remainSec) {
      setState(() => _remainSec = next);
    }
  }

  /// Plays loud dual-harmonic beep at full volume BEFORE opening mic so mobile OS routing
  /// never ducks the cue into the quiet earpiece.
  Future<void> _playBeepAndRecord(
    int recordSec,
    int epoch, {
    VoidCallback? onRecordingStarted,
    bool usePlaybackDrivenTimer = false,
  }) async {
    try {
      await _player.setVolume(_volume == 0 ? 0.0 : _volume.clamp(0.7, 1.0));
      if (!mounted || epoch != _stageEpoch) return;
      await _player.playBytes(_beepWav, mimeType: 'audio/wav');
      await Future.delayed(const Duration(milliseconds: 480));
    } catch (_) {}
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
    setState(() => _micReady = started);
    onRecordingStarted?.call();
    if (usePlaybackDrivenTimer) {
      _startPlaybackDrivenCountdown(recordSec);
    } else {
      _startCountdown(recordSec);
    }
  }

  Future<void> _enterStage(_Stage next) async {
    final epoch = ++_stageEpoch;
    _tickTimer?.cancel();
    _stopSubtitleTicker();
    await _player.stop();
    if (!mounted || epoch != _stageEpoch) return;
    setState(() {
      _stage = next;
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
        await _playBundledAudio('assets/audio/exam_intro.mp3', epoch, fallbackSec: 59);
      case _Stage.aIntro:
        _partAVideoFallback = false;
        await _playBundledAudio('assets/audio/partA_intro.mp3', epoch, fallbackSec: 8);
      case _Stage.aListen:
        final segSec = paper.resolvedPartAListenSec;
        if (paper.hasPartAVideo && !_partAVideoFallback) {
          setState(() => _partAVideoToken += 1);
          _startPlaybackDrivenCountdown(segSec);
        } else {
          if (paper.hasPartASubtitleTimeline) {
            _startSubtitleTicker();
          }
          await _playPaperAudio(paper.partA.modelAudio, epoch, fallbackSec: segSec);
        }
      case _Stage.aPrep:
        if (paper.partB.audioUrls.isNotEmpty) {
          unawaited(_player.prefetchUrls(paper.partB.audioUrls));
        }
        _startCountdown(paper.partA.prepareSec);
      case _Stage.aRecord:
        final hasRecWindow = paper.effectivePartARecordStartSec != null &&
            paper.effectivePartARecordEndSec != null &&
            paper.effectivePartARecordEndSec! > paper.effectivePartARecordStartSec!;
        final recSec = hasRecWindow
            ? paper.resolvedPartARecordSec
            : (_measuredPartAVideoSec ?? paper.resolvedPartARecordSec);
        final useVideo = paper.hasPartAVideo && !_partAVideoFallback;
        if (useVideo) {
          setState(() => _partAVideoToken += 1);
        }
        await _playBeepAndRecord(
          recSec,
          epoch,
          usePlaybackDrivenTimer: useVideo,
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
      case _Stage.bIntro:
        if (paper.partB.audioUrls.isNotEmpty) {
          unawaited(_player.prefetchUrls(paper.partB.audioUrls));
        }
        await _playBundledAudio('assets/audio/partB_intro.mp3', epoch, fallbackSec: 16);
      case _Stage.bDialogue1:
      case _Stage.bDialogue2:
        await _playRemoteAudioSegment(
          epoch: epoch,
          assetKey: paper.partB.dialogueAudio,
          audioUrls: paper.partB.audioUrls,
          startSec: paper.partB.dialogueStartSec,
          endSec: paper.partB.dialogueEndSec,
          fallbackSec: 10,
        );
      case _Stage.bAskPrep:
        _startCountdown(paper.partB.threeQuestions[_bIndex].prepareSec);
      case _Stage.bAskRecord:
        await _playBeepAndRecord(paper.partB.threeQuestions[_bIndex].recordSec, epoch);
      case _Stage.bAskReply:
        final askItem = paper.partB.threeQuestions[_bIndex];
        await _playRemoteAudioSegment(
          epoch: epoch,
          assetKey: askItem.computerReplyAudio,
          audioUrls: paper.partB.audioUrls,
          startSec: askItem.replyStartSec,
          endSec: askItem.replyEndSec,
          fallbackSec: 6,
        );
      case _Stage.bAnsListen:
        final ansItem = paper.partB.fiveAnswers[_bIndex];
        await _playRemoteAudioSegment(
          epoch: epoch,
          assetKey: ansItem.questionAudio,
          audioUrls: paper.partB.audioUrls,
          startSec: ansItem.questionStartSec,
          endSec: ansItem.questionEndSec,
          fallbackSec: 5,
        );
      case _Stage.bAnsPrep:
        _startCountdown(paper.partB.fiveAnswers[_bIndex].prepareSec);
      case _Stage.bAnsRecord:
        await _playBeepAndRecord(paper.partB.fiveAnswers[_bIndex].recordSec, epoch);
      case _Stage.cIntro:
        if (paper.partC.audioUrls.isNotEmpty) {
          unawaited(_player.prefetchUrls(paper.partC.audioUrls));
        }
        await _playBundledAudio('assets/audio/partC_intro.mp3', epoch, fallbackSec: 10);
      case _Stage.cListen1:
        await _playRemoteAudioSegment(
          epoch: epoch,
          assetKey: paper.partC.storyAudio,
          audioUrls: paper.partC.audioUrls,
          startSec: paper.partC.firstPlayStartSec,
          endSec: paper.partC.firstPlayEndSec,
          fallbackSec: 60,
          minSec: 60,
        );
      case _Stage.cListen2:
        await _playRemoteAudioSegment(
          epoch: epoch,
          assetKey: paper.partC.storyAudio,
          audioUrls: paper.partC.audioUrls,
          startSec: paper.partC.secondPlayStartSec,
          endSec: paper.partC.secondPlayEndSec,
          fallbackSec: 60,
          minSec: 60,
        );
      case _Stage.cPrep:
        _startCountdown(paper.partC.prepareSec);
      case _Stage.cRecord:
        await _playBeepAndRecord(paper.partC.recordSec > 0 ? paper.partC.recordSec : 120, epoch);
      case _Stage.grading:
        await _finishAndGradeAll();
    }
  }

  Future<void> _advanceStage() async {
    if (_advancing) return;
    _advancing = true;
    _tickTimer?.cancel();
    try {
      switch (_stage) {
        case _Stage.examIntro:
          await _enterStage(_Stage.aIntro);
        case _Stage.aIntro:
          await _enterStage(_Stage.aListen);
        case _Stage.aListen:
          await _enterStage(_Stage.aPrep);
        case _Stage.aPrep:
          await _enterStage(_Stage.aRecord);
        case _Stage.aRecord:
          _partAAudio = await _recorder.stop();
          await _enterStage(_Stage.bIntro);
        case _Stage.bIntro:
          await _enterStage(_Stage.bDialogue1);
        case _Stage.bDialogue1:
          if (paper.partB.dialoguePlayCount <= 1) {
            _bIndex = 0;
            if (paper.partB.threeQuestions.isNotEmpty) {
              await _enterStage(_Stage.bAskPrep);
            } else if (paper.partB.fiveAnswers.isNotEmpty) {
              await _enterStage(_Stage.bAnsListen);
            } else {
              await _enterStage(_Stage.cIntro);
            }
          } else {
            await _enterStage(_Stage.bDialogue2);
          }
        case _Stage.bDialogue2:
          _bIndex = 0;
          if (paper.partB.threeQuestions.isNotEmpty) {
            await _enterStage(_Stage.bAskPrep);
          } else if (paper.partB.fiveAnswers.isNotEmpty) {
            await _enterStage(_Stage.bAnsListen);
          } else {
            await _enterStage(_Stage.cIntro);
          }
        case _Stage.bAskPrep:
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
          if (_bIndex + 1 < paper.partB.threeQuestions.length) {
            _bIndex += 1;
            await _enterStage(_Stage.bAskPrep);
          } else {
            _bIndex = 0;
            if (paper.partB.fiveAnswers.isNotEmpty) {
              await _enterStage(_Stage.bAnsListen);
            } else {
              await _enterStage(_Stage.cIntro);
            }
          }
        case _Stage.bAnsListen:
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
          if (_bIndex + 1 < paper.partB.fiveAnswers.length) {
            _bIndex += 1;
            await _enterStage(_Stage.bAnsListen);
          } else {
            await _enterStage(_Stage.cIntro);
          }
        case _Stage.cIntro:
          await _enterStage(_Stage.cListen1);
        case _Stage.cListen1:
          await _enterStage(_Stage.cListen2);
        case _Stage.cListen2:
          await _enterStage(_Stage.cPrep);
        case _Stage.cPrep:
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
    if (mounted) widget.onFinished(record);
  }

  int get _partNumber {
    return switch (_stage) {
      _Stage.examIntro => 0,
      _Stage.aIntro || _Stage.aListen || _Stage.aPrep || _Stage.aRecord => 1,
      _Stage.bIntro ||
      _Stage.bDialogue1 ||
      _Stage.bDialogue2 ||
      _Stage.bAskPrep ||
      _Stage.bAskRecord ||
      _Stage.bAskReply ||
      _Stage.bAnsListen ||
      _Stage.bAnsPrep ||
      _Stage.bAnsRecord =>
        2,
      _Stage.cIntro ||
      _Stage.cListen1 ||
      _Stage.cListen2 ||
      _Stage.cPrep ||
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
    final elapsed = _totalSec - _remainSec;
    final pct = _totalSec > 0 ? elapsed / _totalSec : 0.0;
    final showFooter = _stage != _Stage.grading && _stage != _Stage.examIntro;

    return Scaffold(
      body: Column(
        children: [
          CelstTopBar(
            title: _headerTitle,
            activePart: _partNumber,
            volume: _volume,
            showExit: true,
            onExit: widget.onExit,
            onSkipStep: _stage == _Stage.grading ? null : _advanceStage,
            onVolumeChanged: (v) async {
              setState(() => _volume = v);
              await _player.setVolume(v);
            },
          ),
          Expanded(
            child: SafeArea(
              top: false,
              bottom: !showFooter,
              child: switch (_stage) {
                _Stage.grading => _buildGradingView(),
                _Stage.examIntro => _buildIntroView(desktop),
                _Stage.aIntro => _buildPartIntroView(
                    desktop,
                    'Part A: Reading Aloud',
                    'In this part, you are required to watch a video clip and read after the speaker in the video.',
                  ),
                _Stage.bIntro => _buildPartIntroView(
                    desktop,
                    'Part B: Role Play',
                    'In this part, you are required to act as a role and complete three communicative tasks: listen to a speaker, ask the speaker three questions and then answer five questions from the computer acting as another role.',
                  ),
                _Stage.cIntro => _buildPartIntroView(
                    desktop,
                    'Part C: Retelling',
                    'In this part, you are required to listen to a monologue, and then retell what you have heard in your own words.',
                  ),
                _ => _partNumber == 3
                    ? Padding(
                        padding: EdgeInsets.all(desktop ? 24 : 10),
                        child: Center(
                          child: ConstrainedBox(
                            constraints: BoxConstraints(maxWidth: desktop ? kDesktopMaxWidth : 600),
                            child: _buildPartCView(desktop),
                          ),
                        ),
                      )
                    : SingleChildScrollView(
                        padding: EdgeInsets.all(desktop ? 28 : 14),
                        child: Center(
                          child: ConstrainedBox(
                            constraints: BoxConstraints(maxWidth: desktop ? kDesktopMaxWidth : 600),
                            child: _partNumber == 1
                                ? _buildPartAView(desktop)
                                : _buildPartBView(desktop),
                          ),
                        ),
                      ),
              },
            ),
          ),
          if (showFooter)
            CelstExamFooter(
              state: fState,
              statusTitle: fTitle,
              stageText: fStageText,
              progressRight: '${formatMmSs(elapsed)} / ${formatMmSs(_totalSec)}',
              progressPct: pct,
              remainingSec: _remainSec,
              waveLevels: _waveLevels,
            ),
        ],
      ),
    );
  }

  (ExamFooterState, String, String) _footerMeta() {
    final askTotal = paper.partB.threeQuestions.length;
    final ansTotal = paper.partB.fiveAnswers.length;
    return switch (_stage) {
      _Stage.examIntro => (ExamFooterState.listen, '开场播报', '考试即将开始'),
      _Stage.aIntro => (ExamFooterState.listen, '题型说明', 'Part A · 题型说明'),
      _Stage.aListen => (ExamFooterState.listen, '听原音', 'Part A · 听原音'),
      _Stage.aPrep => (ExamFooterState.prep, '准备', 'Part A · 准备'),
      _Stage.aRecord => (
          _micReady ? ExamFooterState.record : ExamFooterState.prep,
          _micReady ? '录音中' : '准备录音',
          'Part A · 朗读',
        ),
      _Stage.bIntro => (ExamFooterState.listen, '题型说明', 'Part B · 题型说明'),
      _Stage.bDialogue1 => (
          ExamFooterState.listen,
          '听对话',
          paper.partB.dialoguePlayCount <= 1 ? 'Part B · 听对话' : 'Part B · 第 1 / 2 遍',
        ),
      _Stage.bDialogue2 => (ExamFooterState.listen, '听对话', 'Part B · 第 2 / 2 遍'),
      _Stage.bAskPrep => (ExamFooterState.prep, '准备', '三问 ${_bIndex + 1}/$askTotal · 准备'),
      _Stage.bAskRecord => (
          _micReady ? ExamFooterState.record : ExamFooterState.prep,
          _micReady ? '录音中' : '准备录音',
          '三问 ${_bIndex + 1}/$askTotal · 提问',
        ),
      _Stage.bAskReply => (ExamFooterState.listen, '电脑答', '三问 ${_bIndex + 1}/$askTotal · 听回答'),
      _Stage.bAnsListen => (ExamFooterState.listen, '听提问', '五答 ${_bIndex + 1}/$ansTotal · 听提问'),
      _Stage.bAnsPrep => (ExamFooterState.prep, '准备', '五答 ${_bIndex + 1}/$ansTotal · 准备'),
      _Stage.bAnsRecord => (
          _micReady ? ExamFooterState.record : ExamFooterState.prep,
          _micReady ? '录音中' : '准备录音',
          '五答 ${_bIndex + 1}/$ansTotal · 作答',
        ),
      _Stage.cIntro => (ExamFooterState.listen, '题型说明', 'Part C · 题型说明'),
      _Stage.cListen1 => (ExamFooterState.listen, '听故事', 'Part C · 第 1 / 2 遍'),
      _Stage.cListen2 => (ExamFooterState.listen, '听故事', 'Part C · 第 2 / 2 遍'),
      _Stage.cPrep => (ExamFooterState.prep, '准备', 'Part C · 准备'),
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
            margin: EdgeInsets.only(right: i < items.length - 1 ? 6 : 0),
            padding: const EdgeInsets.symmetric(vertical: 6, horizontal: 4),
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
                fontSize: 12,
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
    final inListenOrRec = _stage == _Stage.aListen || _stage == _Stage.aRecord;
    final showVideo = paper.hasPartAVideo && !_partAVideoFallback && inListenOrRec;
    final showSubtitleStage =
        !showVideo && paper.hasPartASubtitleTimeline && inListenOrRec;
    final segStart = _stage == _Stage.aRecord
        ? paper.effectivePartARecordStartSec
        : paper.effectivePartAListenStartSec;
    final segEnd = _stage == _Stage.aRecord
        ? paper.effectivePartARecordEndSec
        : paper.effectivePartAListenEndSec;

    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        _stepRow([
          ('听原音', _stage == _Stage.aListen, _stage != _Stage.aListen),
          ('准备', _stage == _Stage.aPrep, _stage == _Stage.aRecord),
          ('朗读', _stage == _Stage.aRecord, false),
        ]),
        SizedBox(height: desktop ? 18 : 12),
        if (showVideo)
          Container(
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
              playing: _stage == _Stage.aListen || _partARecordingStarted,
              showSubtitleOverlay: !paper.partA.burnedInSubtitles,
              startSec: segStart,
              endSec: segEnd,
              sourceBvid: paper.partA.sourceBvid,
              sourcePage: paper.partA.sourcePage,
              playToken: _partAVideoToken,
              compact: !desktop,
              onDurationSeconds: (sec) {
                if (!mounted || _stage != _Stage.aListen) return;
                final clamped = sec.clamp(15, 180);
                _measuredPartAVideoSec = clamped;
                _startPlaybackDrivenCountdown(clamped);
              },
              onPositionMs: _syncPlaybackRemaining,
              onCompleted: () {
                if (!mounted) return;
                if (_stage == _Stage.aListen) {
                  _advanceStage();
                } else if (_stage == _Stage.aRecord) {
                  final epoch = _stageEpoch;
                  Future.delayed(const Duration(milliseconds: 700), () {
                    if (!mounted || _stage != _Stage.aRecord || epoch != _stageEpoch) {
                      return;
                    }
                    _advanceStage();
                  });
                }
              },
              onVideoFailed: _activatePartAFallback,
            ),
          )
        else if (showSubtitleStage)
          _buildSubtitleTimelineStage(
            desktop,
            muted: _stage == _Stage.aRecord,
          )
        else
          Container(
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
                    color: _stage == _Stage.aRecord ? CelstColors.red : CelstColors.bluePrimary,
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
      ],
    );
  }

  /// 16:9 subtitle-synced stage used when remote Part A video is offline/blocked or unavailable.
  Widget _buildSubtitleTimelineStage(bool desktop, {required bool muted}) {
    final cues = paper.partA.subtitles;
    final activeCue = SubtitleCue.activeTextAt(cues, _subtitleElapsedMs);
    final totalMs = cues.isNotEmpty
        ? cues.last.endMs
        : (_totalSec * 1000).clamp(1000, 300000);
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
    // Keep preparation passage clean without distracting auto-highlighted blue blocks.
    return Text(
      text,
      style: TextStyle(fontSize: fontSize, height: 1.8, color: CelstColors.textPrimary),
    );
  }

  Widget _buildPartBView(bool desktop) {
    final inDialogue = _stage == _Stage.bDialogue1 || _stage == _Stage.bDialogue2;
    final inAsk = _stage == _Stage.bAskPrep || _stage == _Stage.bAskRecord || _stage == _Stage.bAskReply;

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
                const Icon(Icons.headphones_rounded, size: 52, color: CelstColors.bluePrimary),
                const SizedBox(height: 14),
                Text(
                  paper.partB.dialoguePlayCount <= 1
                      ? '请认真听对话'
                      : (_stage == _Stage.bDialogue1 ? '对话第 1 / 2 遍' : '对话第 2 / 2 遍'),
                  style: TextStyle(
                    fontSize: desktop ? 21 : 17.5,
                    fontWeight: FontWeight.w700,
                    color: CelstColors.blueDark,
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
      _Stage.bAskPrep => ('准备中', CelstColors.orangeDark, CelstColors.orangeBg),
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
      _Stage.bAnsListen => ('听提问', Icons.headphones_rounded, CelstColors.bluePrimary),
      _Stage.bAnsPrep => ('准备', Icons.schedule_rounded, CelstColors.orange),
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
          ('第1遍', _stage == _Stage.cListen1, _stage != _Stage.cListen1),
          ('第2遍', _stage == _Stage.cListen2, _stage == _Stage.cPrep || _stage == _Stage.cRecord),
          ('准备', _stage == _Stage.cPrep, _stage == _Stage.cRecord),
          ('复述', _stage == _Stage.cRecord, false),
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
