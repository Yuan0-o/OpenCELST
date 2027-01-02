import 'dart:async';
import 'dart:math' as math;
import 'dart:typed_data';

import 'package:flutter/material.dart';

import '../../core/audio/boosted_audio_player.dart';
import '../../core/audio/dual_track_recorder.dart';
import '../../core/audio/pcm_wav_utils.dart';
import '../../core/models/celst_paper.dart';
import '../../core/models/exam_result.dart';
import '../../core/xfyun/celst_evaluator.dart';
import '../ios/ios_ui.dart';
import '../theme/celst_theme.dart';
import '../theme/ios_tokens.dart';
import '../theme/squircle.dart';
import '../widgets/back_navigation_guard.dart';
import '../widgets/exam_chrome.dart';

/// Screen 5: Responsive, overflow-proof score report screen with unified
/// pause/resume/seek playback and in-place per-question redo recording.
class ScoreReportScreen extends StatefulWidget {
  final CelstPaper? paper;
  final ExamRecord record;
  final double volume;
  final CelstEvaluator? evaluator;
  final ValueChanged<ExamRecord>? onRecordUpdated;
  final VoidCallback? onRetry;
  final VoidCallback onHome;
  final bool isHistoryDetail;
  final String? titleOverride;

  const ScoreReportScreen({
    super.key,
    required this.paper,
    required this.record,
    required this.volume,
    this.evaluator,
    this.onRecordUpdated,
    this.onRetry,
    required this.onHome,
    this.isHistoryDetail = false,
    this.titleOverride,
  });

  @override
  State<ScoreReportScreen> createState() => _ScoreReportScreenState();
}

class _ScoreReportScreenState extends State<ScoreReportScreen> {
  final BoostedAudioPlayer _player = BoostedAudioPlayer();
  final DualTrackRecorder _recorder = DualTrackRecorder();

  StreamSubscription<Duration>? _posSub;
  StreamSubscription<void>? _completeSub;
  StreamSubscription<double>? _levelSub;
  Timer? _recordTimer;

  int _tabIndex = 0;
  double _volume = 1.0;
  WordEvalResult? _selectedWord;
  String? _toast;
  bool _retrying = false;
  bool _exiting = false;

  // Unified playback state (supports pause/resume + seek slider across Part A/B/C)
  String? _activeAudioKey;
  bool _isPlaying = false;
  bool _isPaused = false;
  Duration _playPosition = Duration.zero;
  Duration _playDuration = Duration.zero;
  double? _scrubbingMs;

  // In-place redo recording state
  String? _redoKey;
  bool _redoRecording = false;
  bool _redoGrading = false;
  int _redoElapsedSec = 0;
  int _redoLimitSec = 60;
  double _redoLevel = 0.0;

  CelstPaper? get _paper => widget.paper;

  @override
  void initState() {
    super.initState();
    _volume = widget.volume;
    _selectedWord = _pickDefaultWord(widget.record.partA.words);
    _tabIndex = switch (widget.record.section) {
      ExamSection.partB => 1,
      ExamSection.partC => 2,
      _ => 0,
    };
    _posSub = _player.onPositionChanged.listen((pos) {
      if (!mounted || _activeAudioKey == null || _scrubbingMs != null) return;
      final d = _player.currentDuration;
      setState(() {
        _playPosition = pos;
        if (d != null && d > Duration.zero) {
          _playDuration = d;
        }
      });
    });
    _completeSub = _player.onPlayerComplete.listen((_) {
      if (!mounted) return;
      setState(() {
        _isPlaying = false;
        _isPaused = false;
        _playPosition = Duration.zero;
      });
    });
    _levelSub = _recorder.levelStream.listen((lv) {
      if (!mounted || !_redoRecording) return;
      setState(() => _redoLevel = lv.clamp(0.0, 1.0));
    });
  }

  @override
  void didUpdateWidget(covariant ScoreReportScreen oldWidget) {
    super.didUpdateWidget(oldWidget);
    if (!identical(oldWidget.record.partA.words, widget.record.partA.words)) {
      if (_selectedWord == null ||
          !widget.record.partA.words.contains(_selectedWord)) {
        _selectedWord = _pickDefaultWord(widget.record.partA.words);
      }
    }
  }

  @override
  void dispose() {
    _recordTimer?.cancel();
    _posSub?.cancel();
    _completeSub?.cancel();
    _levelSub?.cancel();
    unawaited(_recorder.dispose());
    unawaited(_player.dispose());
    super.dispose();
  }

  WordEvalResult? _pickDefaultWord(List<WordEvalResult> words) {
    final badWords = words.where((w) => w.isBad || w.isWarning);
    if (badWords.isNotEmpty) return badWords.first;
    if (words.isNotEmpty) return words.first;
    return null;
  }

  Duration _estimateWavDuration(Uint8List bytes) {
    if (bytes.length <= 44) return Duration.zero;
    final pcmBytes = bytes.length - 44;
    // Standard CELST recordings are 16kHz, 16-bit mono = 32000 bytes/sec
    final ms = (pcmBytes * 1000) ~/ 32000;
    return Duration(milliseconds: ms < 100 ? 100 : ms);
  }

  String _formatDuration(Duration d) {
    final totalSec = d.inSeconds < 0 ? 0 : d.inSeconds;
    final mm = (totalSec ~/ 60).toString().padLeft(2, '0');
    final ss = (totalSec % 60).toString().padLeft(2, '0');
    return '$mm:$ss';
  }

  Future<void> _stopPlayback() async {
    try {
      await _player.stop();
    } catch (_) {}
    if (!mounted) return;
    setState(() {
      _activeAudioKey = null;
      _isPlaying = false;
      _isPaused = false;
      _playPosition = Duration.zero;
      _playDuration = Duration.zero;
      _scrubbingMs = null;
    });
  }

  Future<void> _togglePlayBytes({
    required String key,
    required Uint8List? bytes,
    required String mime,
    required String label,
  }) async {
    if (_redoRecording) {
      await _cancelRedo();
    }
    if (_activeAudioKey == key && (_isPlaying || _isPaused)) {
      if (_isPlaying && !_isPaused) {
        await _player.pause();
        if (!mounted) return;
        setState(() {
          _isPlaying = false;
          _isPaused = true;
        });
        return;
      }
      if (_isPaused) {
        await _player.resume();
        if (!mounted) return;
        setState(() {
          _isPlaying = true;
          _isPaused = false;
        });
        return;
      }
    }
    if (bytes == null || bytes.length <= 44) {
      if (mounted) setState(() => _toast = '$label：暂无可回放音频');
      return;
    }
    try {
      await _player.setVolume(_volume);
      if (!mounted) return;
      final est = mime == 'audio/wav' ? _estimateWavDuration(bytes) : Duration.zero;
      setState(() {
        _activeAudioKey = key;
        _isPlaying = true;
        _isPaused = false;
        _playPosition = Duration.zero;
        _playDuration = est;
        _scrubbingMs = null;
        _toast = null;
      });
      final dur = await _player.playBytes(bytes, mimeType: mime);
      if (!mounted || _activeAudioKey != key) return;
      if (dur != null && dur > Duration.zero) {
        setState(() => _playDuration = dur);
      }
    } catch (e) {
      if (!mounted) return;
      setState(() {
        _isPlaying = false;
        _isPaused = false;
        _toast = '播放失败：$e';
      });
    }
  }

  Future<void> _togglePlayPartAModel() async {
    const key = 'partA_model';
    if (_redoRecording) {
      await _cancelRedo();
    }
    if (_activeAudioKey == key && (_isPlaying || _isPaused)) {
      if (_isPlaying && !_isPaused) {
        await _player.pause();
        if (!mounted) return;
        setState(() {
          _isPlaying = false;
          _isPaused = true;
        });
        return;
      }
      if (_isPaused) {
        await _player.resume();
        if (!mounted) return;
        setState(() {
          _isPlaying = true;
          _isPaused = false;
        });
        return;
      }
    }

    final paper = _paper;
    final modelBytes = paper?.audioAssets[paper.partA.modelAudio];
    if (modelBytes != null && modelBytes.length > 44) {
      await _togglePlayBytes(
        key: key,
        bytes: modelBytes,
        mime: 'audio/mpeg',
        label: '标准原音',
      );
      return;
    }

    final pid = (paper?.id ?? widget.record.paperId).trim();
    if (pid.isEmpty) {
      if (mounted) setState(() => _toast = '标准原音：暂无可回放音频');
      return;
    }
    final url =
        'https://api.opencelst.cv/api/media/paper-audio/${Uri.encodeComponent(pid)}/partA';
    try {
      await _player.setVolume(_volume);
      if (!mounted) return;
      setState(() {
        _activeAudioKey = key;
        _isPlaying = true;
        _isPaused = false;
        _playPosition = Duration.zero;
        _playDuration = Duration.zero;
        _scrubbingMs = null;
        _toast = null;
      });
      final dur = await _player.playUrlSegment([url]);
      if (!mounted || _activeAudioKey != key) return;
      if (dur == null) {
        setState(() {
          _isPlaying = false;
          _isPaused = false;
          _activeAudioKey = null;
          _toast = '标准原音：暂不可用';
        });
        return;
      }
      if (dur > Duration.zero) {
        setState(() => _playDuration = dur);
      }
    } catch (e) {
      if (!mounted) return;
      setState(() {
        _isPlaying = false;
        _isPaused = false;
        _activeAudioKey = null;
        _toast = '标准原音播放失败：$e';
      });
    }
  }

  Future<void> _seekTo(double targetMs) async {
    final dur = _playDuration.inMilliseconds;
    final clamped = dur > 0 ? targetMs.clamp(0.0, dur.toDouble()) : 0.0;
    await _player.seek(Duration(milliseconds: clamped.round()));
    if (!mounted) return;
    setState(() {
      _playPosition = Duration(milliseconds: clamped.round());
      _scrubbingMs = null;
    });
  }

  Future<void> _playSelectedWordSlice(WordEvalResult w) async {
    final fullWav = widget.record.partA.recordingWav;
    if (fullWav == null || fullWav.length <= 44) {
      setState(() => _toast = '当前没有可切片的录音数据');
      return;
    }
    if (w.endPosFrames <= w.begPosFrames) {
      setState(() => _toast = '该单词暂无有效时间片段');
      return;
    }
    final slice = sliceWavBy10msFrames(
      fullWav,
      w.begPosFrames,
      w.endPosFrames,
      padFrames: 12,
    );
    await _togglePlayBytes(
      key: 'word_${w.word}_${w.begPosFrames}',
      bytes: slice,
      mime: 'audio/wav',
      label: '单词 "${w.word}"',
    );
  }

  Future<void> _retryPartA() async {
    final ev = widget.evaluator;
    final bundle = widget.record.recordingBundle;
    final paper = _paper;
    if (ev == null || bundle == null || paper == null || _retrying) return;
    setState(() {
      _retrying = true;
      _toast = '正在重新上传 Part A 评分...';
    });
    final res = await ev.evaluatePartA(
      partA: paper.partA,
      audio: bundle.partAAudio,
    );
    if (!mounted) return;
    final updated = widget.record.copyWith(partA: res);
    widget.onRecordUpdated?.call(updated);
    setState(() {
      _retrying = false;
      _toast = res.hasError ? 'Part A 重试仍失败，录音已保留' : 'Part A 评分已更新';
    });
  }

  Future<void> _retryOpenItem(OpenQuestionResult q) async {
    final ev = widget.evaluator;
    final bundle = widget.record.recordingBundle;
    if (ev == null || bundle == null || _retrying) return;
    setState(() {
      _retrying = true;
      _toast = '正在重新上传 ${q.label} 评分...';
    });
    if (q.label == bundle.partCItem.label) {
      final res = await ev.evaluateOpenQuestion(
        label: bundle.partCItem.label,
        taskType: bundle.partCItem.taskType,
        prompt: bundle.partCItem.prompt,
        keyPoints: bundle.partCItem.keyPoints,
        fullScore: bundle.partCItem.fullScore,
        referenceAnswer: bundle.partCItem.referenceAnswer,
        audio: bundle.partCItem.audio,
      );
      if (!mounted) return;
      widget.onRecordUpdated?.call(widget.record.copyWith(partC: res));
      setState(() {
        _retrying = false;
        _toast = res.hasError ? 'Part C 重试仍失败' : 'Part C 评分已更新';
      });
      return;
    }
    final idx = bundle.partBItems.indexWhere((it) => it.label == q.label);
    if (idx != -1) {
      final it = bundle.partBItems[idx];
      final res = await ev.evaluateOpenQuestion(
        label: it.label,
        taskType: it.taskType,
        prompt: it.prompt,
        keyPoints: it.keyPoints,
        fullScore: it.fullScore,
        referenceAnswer: it.referenceAnswer,
        audio: it.audio,
      );
      if (!mounted) return;
      final list = List<OpenQuestionResult>.from(widget.record.partBQuestions);
      if (idx < list.length) list[idx] = res;
      widget.onRecordUpdated?.call(widget.record.copyWith(partBQuestions: list));
      setState(() {
        _retrying = false;
        _toast = res.hasError ? '${it.label} 重试仍失败' : '${it.label} 评分已更新';
      });
      return;
    }
    if (mounted) setState(() => _retrying = false);
  }

  int _resolveRedoLimitSec(String key, OpenQuestionResult? openQ) {
    final paper = _paper;
    if (key == 'partA') {
      return (paper?.partA.recordSec ?? 60).clamp(15, 180);
    }
    if (openQ == null) return 30;
    if (key == widget.record.partC.label) {
      return (paper?.partC.recordSec ?? 120).clamp(30, 180);
    }
    final idx = widget.record.partBQuestions.indexWhere((e) => e.label == key);
    if (paper != null && idx >= 0) {
      final q3 = paper.partB.threeQuestions;
      if (idx < q3.length) {
        return q3[idx].recordSec.clamp(5, 60);
      }
      final aIdx = idx - q3.length;
      if (aIdx >= 0 && aIdx < paper.partB.fiveAnswers.length) {
        return paper.partB.fiveAnswers[aIdx].recordSec.clamp(5, 60);
      }
    }
    return 15;
  }

  RecordedOpenItem? _resolveOpenItemMeta(OpenQuestionResult q) {
    final bundle = widget.record.recordingBundle;
    if (bundle != null) {
      if (bundle.partCItem.label == q.label) return bundle.partCItem;
      for (final it in bundle.partBItems) {
        if (it.label == q.label) return it;
      }
    }
    final paper = _paper;
    if (paper != null) {
      if (q.label == widget.record.partC.label) {
        return RecordedOpenItem(
          label: q.label,
          taskType: 'retell',
          prompt: paper.partC.storyHintZh.isNotEmpty
              ? paper.partC.storyHintZh
              : q.prompt,
          keyPoints: paper.partC.keyPoints.isNotEmpty
              ? paper.partC.keyPoints
              : q.keyPointsMissed,
          fullScore: q.fullScore,
          referenceAnswer: (paper.partC.sampleAnswer ?? '').isNotEmpty
              ? paper.partC.sampleAnswer!
              : q.referenceAnswer,
          audio: RecordedAudio(
            pcmBytes: Uint8List(0),
            wavBytes: Uint8List(0),
            durationMs: 0,
          ),
        );
      }
      final idx = widget.record.partBQuestions.indexWhere((e) => e.label == q.label);
      if (idx >= 0 && idx < paper.partB.threeQuestions.length) {
        final tq = paper.partB.threeQuestions[idx];
        return RecordedOpenItem(
          label: q.label,
          taskType: '角色扮演-提问',
          prompt: tq.promptZh,
          keyPoints: tq.keyPoints,
          fullScore: q.fullScore,
          referenceAnswer:
              tq.references.isNotEmpty ? tq.references.first : q.referenceAnswer,
          audio: RecordedAudio(
            pcmBytes: Uint8List(0),
            wavBytes: Uint8List(0),
            durationMs: 0,
          ),
        );
      }
      final aIdx = idx - paper.partB.threeQuestions.length;
      if (aIdx >= 0 && aIdx < paper.partB.fiveAnswers.length) {
        final fa = paper.partB.fiveAnswers[aIdx];
        return RecordedOpenItem(
          label: q.label,
          taskType: '角色扮演-盲听回答',
          prompt: fa.questionEn,
          keyPoints: fa.keyPoints,
          fullScore: q.fullScore,
          referenceAnswer:
              fa.references.isNotEmpty ? fa.references.first : q.referenceAnswer,
          audio: RecordedAudio(
            pcmBytes: Uint8List(0),
            wavBytes: Uint8List(0),
            durationMs: 0,
          ),
        );
      }
    }
    return RecordedOpenItem(
      label: q.label,
      taskType: q.label == widget.record.partC.label ? '故事复述' : '角色扮演-盲听回答',
      prompt: q.prompt,
      keyPoints: [...q.keyPointsHit, ...q.keyPointsMissed],
      fullScore: q.fullScore,
      referenceAnswer: q.referenceAnswer,
      audio: RecordedAudio(
        pcmBytes: Uint8List(0),
        wavBytes: Uint8List(0),
        durationMs: 0,
      ),
    );
  }

  Future<void> _startRedo({
    required String key,
    OpenQuestionResult? openQ,
  }) async {
    if (widget.evaluator == null || _redoGrading || _retrying) return;
    await _stopPlayback();
    if (_redoRecording) {
      await _cancelRedo();
    }
    final limit = _resolveRedoLimitSec(key, openQ);
    final ok = await _recorder.start();
    if (!mounted) return;
    if (!ok) {
      setState(() => _toast = '无法开启麦克风，请检查权限设置');
      return;
    }
    setState(() {
      _redoKey = key;
      _redoRecording = true;
      _redoElapsedSec = 0;
      _redoLimitSec = limit;
      _redoLevel = 0.0;
      _toast = null;
    });
    _recordTimer?.cancel();
    _recordTimer = Timer.periodic(const Duration(seconds: 1), (t) {
      if (!mounted || !_redoRecording) {
        t.cancel();
        return;
      }
      final next = _redoElapsedSec + 1;
      if (next >= _redoLimitSec) {
        t.cancel();
        unawaited(_finishRedoAndGrade(key: key, openQ: openQ));
      } else {
        setState(() => _redoElapsedSec = next);
      }
    });
  }

  Future<void> _cancelRedo() async {
    _recordTimer?.cancel();
    _recordTimer = null;
    try {
      await _recorder.stop();
    } catch (_) {}
    if (!mounted) return;
    setState(() {
      _redoKey = null;
      _redoRecording = false;
      _redoElapsedSec = 0;
      _redoLevel = 0.0;
    });
  }

  Future<void> _finishRedoAndGrade({
    required String key,
    OpenQuestionResult? openQ,
  }) async {
    if (!_redoRecording || _redoGrading) return;
    final ev = widget.evaluator;
    if (ev == null) return;
    _recordTimer?.cancel();
    _recordTimer = null;
    setState(() {
      _redoRecording = false;
      _redoGrading = true;
      _redoLevel = 0.0;
      _toast = '正在评分...';
    });
    final audio = await _recorder.stop();
    if (!mounted) return;

    final bundle = widget.record.recordingBundle;
    if (key == 'partA') {
      final partAData = _paper?.partA;
      if (partAData == null) {
        setState(() {
          _redoGrading = false;
          _redoKey = null;
          _toast = '缺少题目原稿，无法重评 Part A';
        });
        return;
      }
      final res = await ev.evaluatePartA(partA: partAData, audio: audio);
      if (!mounted) return;
      final nextBundle = bundle != null
          ? ExamRecordingBundle(
              partAAudio: audio,
              partBItems: bundle.partBItems,
              partCItem: bundle.partCItem,
            )
          : null;
      final updated = widget.record.copyWith(
        partA: res,
        recordingBundle: nextBundle,
      );
      widget.onRecordUpdated?.call(updated);
      setState(() {
        _redoGrading = false;
        _redoKey = null;
        _selectedWord = _pickDefaultWord(res.words);
        _toast = res.hasError ? 'Part A 评分失败，请重试' : 'Part A 成绩已更新';
      });
      return;
    }

    if (openQ == null) {
      setState(() {
        _redoGrading = false;
        _redoKey = null;
      });
      return;
    }

    final meta = _resolveOpenItemMeta(openQ)!;
    final res = await ev.evaluateOpenQuestion(
      label: meta.label,
      taskType: meta.taskType,
      prompt: meta.prompt,
      keyPoints: meta.keyPoints,
      fullScore: meta.fullScore,
      referenceAnswer: meta.referenceAnswer,
      audio: audio,
    );
    if (!mounted) return;

    final updatedItem = RecordedOpenItem(
      label: meta.label,
      taskType: meta.taskType,
      prompt: meta.prompt,
      keyPoints: meta.keyPoints,
      fullScore: meta.fullScore,
      referenceAnswer: meta.referenceAnswer,
      audio: audio,
    );

    if (key == widget.record.partC.label) {
      final nextBundle = bundle != null
          ? ExamRecordingBundle(
              partAAudio: bundle.partAAudio,
              partBItems: bundle.partBItems,
              partCItem: updatedItem,
            )
          : null;
      final updated = widget.record.copyWith(
        partC: res,
        recordingBundle: nextBundle,
      );
      widget.onRecordUpdated?.call(updated);
      setState(() {
        _redoGrading = false;
        _redoKey = null;
        _toast = res.hasError ? 'Part C 评分失败，请重试' : 'Part C 成绩已更新';
      });
      return;
    }

    final bIdx = widget.record.partBQuestions.indexWhere((e) => e.label == key);
    if (bIdx != -1) {
      final list = List<OpenQuestionResult>.from(widget.record.partBQuestions);
      list[bIdx] = res;
      ExamRecordingBundle? nextBundle;
      if (bundle != null) {
        final bItems = List<RecordedOpenItem>.from(bundle.partBItems);
        final bi = bItems.indexWhere((e) => e.label == key);
        if (bi != -1) {
          bItems[bi] = updatedItem;
        }
        nextBundle = ExamRecordingBundle(
          partAAudio: bundle.partAAudio,
          partBItems: bItems,
          partCItem: bundle.partCItem,
        );
      }
      final updated = widget.record.copyWith(
        partBQuestions: list,
        recordingBundle: nextBundle,
      );
      widget.onRecordUpdated?.call(updated);
      setState(() {
        _redoGrading = false;
        _redoKey = null;
        _toast = res.hasError ? '$key 评分失败，请重试' : '$key 成绩已更新';
      });
      return;
    }

    setState(() {
      _redoGrading = false;
      _redoKey = null;
    });
  }

  Future<void> _exitToHome() async {
    if (!mounted || _exiting) return;
    _exiting = true;
    try {
      await _player.stop();
      if (_redoRecording) await _recorder.stop();
    } catch (_) {}
    if (!mounted) return;
    widget.onHome();
  }

  @override
  Widget build(BuildContext context) {
    final desktop = isDesktopLandscape(context);
    final compact = !desktop;
    final rec = widget.record;
    final isSection = rec.isSectionTraining;

    final title = widget.titleOverride ??
        (isSection ? '${rec.section.label} · 诊断报告' : '模考诊断成绩单');

    return BackNavigationGuard(
      onBackRequested: _exitToHome,
      child: Scaffold(
        body: Column(
          children: [
            CelstTopBar(
              title: title,
              activePart: 4,
              volume: _volume,
              showExit: true,
              onExit: _exitToHome,
              showVolumeControl: true,
              onVolumeChanged: (v) async {
                setState(() => _volume = v);
                await _player.setVolume(v);
              },
            ),
            Expanded(
              child: SafeArea(
                top: false,
                bottom: false,
                child: SingleChildScrollView(
                  padding: EdgeInsets.all(compact ? 12 : 24),
                  child: Center(
                    child: ConstrainedBox(
                      constraints:
                          const BoxConstraints(maxWidth: kDesktopMaxWidth),
                      child: Column(
                        crossAxisAlignment: CrossAxisAlignment.stretch,
                        children: [
                          _buildHeroBanner(rec, compact),
                          const SizedBox(height: 12),
                          if (!isSection) ...[
                            _buildTabs(compact),
                            const SizedBox(height: 10),
                          ],
                          if (_toast != null)
                            Padding(
                              padding: const EdgeInsets.only(bottom: 8),
                              child: Text(
                                _toast!,
                                style: TextStyle(
                                  fontSize: 12,
                                  fontWeight: FontWeight.w600,
                                  color: CelstColors.of(context).accentDark,
                                ),
                              ),
                            ),
                          switch (isSection
                              ? switch (rec.section) {
                                  ExamSection.partB => 1,
                                  ExamSection.partC => 2,
                                  _ => 0,
                                }
                              : _tabIndex) {
                            0 => _buildPartATab(compact),
                            1 => _buildPartBTab(),
                            _ => _buildPartCTab(),
                          },
                        ],
                      ),
                    ),
                  ),
                ),
              ),
            ),
            if (!widget.isHistoryDetail || widget.onRetry != null)
              _buildFooter(compact),
          ],
        ),
      ),
    );
  }

  Widget _buildPlaybackSlider(String key) {
    final p = CelstColors.of(context);
    if (_activeAudioKey != key) return const SizedBox.shrink();
    final totalMs = _playDuration.inMilliseconds > 0
        ? _playDuration.inMilliseconds.toDouble()
        : 1000.0;
    final curMs =
        (_scrubbingMs ?? _playPosition.inMilliseconds.toDouble()).clamp(0.0, totalMs);
    return Padding(
      padding: const EdgeInsets.only(top: 6),
      child: Row(
        children: [
          Text(
            _formatDuration(Duration(milliseconds: curMs.round())),
            style: IosText.caption2(color: p.secondaryLabel).copyWith(
              fontFeatures: IosText.tabular,
              fontWeight: FontWeight.w600,
            ),
          ),
          Expanded(
            child: Slider(
              value: curMs,
              min: 0.0,
              max: totalMs,
              onChanged: (v) {
                setState(() => _scrubbingMs = v);
              },
              onChangeEnd: (v) {
                unawaited(_seekTo(v));
              },
            ),
          ),
          Text(
            _formatDuration(_playDuration),
            style: IosText.caption2(color: p.secondaryLabel).copyWith(
              fontFeatures: IosText.tabular,
              fontWeight: FontWeight.w600,
            ),
          ),
        ],
      ),
    );
  }

  Widget _buildRedoRecordingBar({
    required String key,
    OpenQuestionResult? openQ,
  }) {
    if (_redoKey != key) return const SizedBox.shrink();
    final p = CelstColors.of(context);
    if (_redoGrading) {
      return Container(
        margin: const EdgeInsets.only(top: 8),
        padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 10),
        decoration: CelstShape.squircleDecoration(
          radius: IosRadius.sm,
          color: p.fill.withValues(alpha: 0.6),
        ),
        child: Row(
          children: [
            const SizedBox(
              width: 16,
              height: 16,
              child: CircularProgressIndicator(strokeWidth: 2),
            ),
            const SizedBox(width: 10),
            Text(
              '正在评分...',
              style: IosText.footnote(color: p.label)
                  .copyWith(fontWeight: FontWeight.w600),
            ),
          ],
        ),
      );
    }
    if (!_redoRecording) return const SizedBox.shrink();
    final remaining = (_redoLimitSec - _redoElapsedSec).clamp(0, _redoLimitSec);
    return Container(
      margin: const EdgeInsets.only(top: 8),
      padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 10),
      decoration: CelstShape.squircleDecoration(
        radius: IosRadius.sm,
        color: p.red.withValues(alpha: p.isDark ? 0.18 : 0.08),
        side: BorderSide(color: p.red.withValues(alpha: 0.35), width: 0.8),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          Row(
            children: [
              Container(
                width: 8,
                height: 8,
                decoration: BoxDecoration(color: p.red, shape: BoxShape.circle),
              ),
              const SizedBox(width: 8),
              Text(
                '${_formatDuration(Duration(seconds: _redoElapsedSec))} / ${_formatDuration(Duration(seconds: _redoLimitSec))}',
                style: IosText.subheadline(color: p.redText).copyWith(
                  fontWeight: FontWeight.w700,
                  fontFeatures: IosText.tabular,
                ),
              ),
              const SizedBox(width: 10),
              Expanded(
                child: ClipRRect(
                  borderRadius: BorderRadius.circular(999),
                  child: LinearProgressIndicator(
                    value: _redoLevel,
                    minHeight: 6,
                    backgroundColor: p.fill,
                    valueColor: AlwaysStoppedAnimation<Color>(p.red),
                  ),
                ),
              ),
              const SizedBox(width: 10),
              Text(
                '${remaining}s',
                style: IosText.caption2(color: p.secondaryLabel)
                    .copyWith(fontFeatures: IosText.tabular),
              ),
            ],
          ),
          const SizedBox(height: 8),
          Row(
            mainAxisAlignment: MainAxisAlignment.end,
            children: [
              TextButton(
                onPressed: _cancelRedo,
                child: const Text('取消'),
              ),
              const SizedBox(width: 8),
              ElevatedButton.icon(
                onPressed: () =>
                    unawaited(_finishRedoAndGrade(key: key, openQ: openQ)),
                icon: const Icon(Icons.stop_rounded, size: 16),
                label: const Text('完成并评分', style: TextStyle(fontSize: 12.5)),
              ),
            ],
          ),
        ],
      ),
    );
  }

  Widget _buildHeroBanner(ExamRecord rec, bool compact) {
    final p = CelstColors.of(context);
    final ringSize = compact ? 92.0 : 112.0;

    if (rec.isSectionTraining) {
      final secColor = switch (rec.section) {
        ExamSection.partA => p.green,
        ExamSection.partB => p.indigo,
        ExamSection.partC => p.orange,
        ExamSection.full => p.accent,
      };
      final ratio = rec.normalizedRatio;
      final scoreText = rec.effectiveScore.toStringAsFixed(1);
      final fullText = rec.effectiveFullScore.toStringAsFixed(0);
      return GlassSurface(
        material: GlassMaterial.regular,
        shape: CelstShape.squircle(
          IosRadius.lg,
          side: BorderSide(color: p.borderSubtle, width: 0.7),
        ),
        glow: secColor.withValues(alpha: p.isDark ? 0.22 : 0.12),
        backdrop: false,
        padding: EdgeInsets.all(compact ? 16 : 24),
        child: Row(
          children: [
            SizedBox(
              width: ringSize,
              height: ringSize,
              child: Stack(
                alignment: Alignment.center,
                children: [
                  CustomPaint(
                    size: Size(ringSize, ringSize),
                    painter: _ActivityRingsPainter(
                      overallRatio: ratio,
                      partARatio: ratio,
                      partBRatio: 0,
                      partCRatio: 0,
                      trackColor: p.fill,
                      mainColor: secColor,
                      partAColor: secColor.withValues(alpha: 0.35),
                      partBColor: Colors.transparent,
                      partCColor: Colors.transparent,
                    ),
                  ),
                  Column(
                    mainAxisSize: MainAxisSize.min,
                    children: [
                      Text(
                        '$scoreText / $fullText',
                        style: TextStyle(
                          color: p.label,
                          fontSize: compact ? 14 : 16,
                          fontWeight: FontWeight.w700,
                          fontFeatures: IosText.tabular,
                        ),
                      ),
                      Text(
                        '${(ratio * 100).round()}%',
                        style: IosText.caption2(color: secColor).copyWith(
                          fontWeight: FontWeight.w700,
                          fontFeatures: IosText.tabular,
                        ),
                      ),
                    ],
                  ),
                ],
              ),
            ),
            SizedBox(width: compact ? 16 : 24),
            Expanded(
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  Container(
                    padding:
                        const EdgeInsets.symmetric(horizontal: 9, vertical: 3),
                    decoration: BoxDecoration(
                      color: secColor.withValues(alpha: 0.14),
                      borderRadius: BorderRadius.circular(IosRadius.capsule),
                    ),
                    child: Text(
                      '板块特训',
                      style: IosText.caption2(color: secColor).copyWith(
                        fontWeight: FontWeight.w700,
                      ),
                    ),
                  ),
                  const SizedBox(height: 6),
                  Text(
                    rec.paperTitle,
                    maxLines: 2,
                    overflow: TextOverflow.ellipsis,
                    style: (compact
                            ? IosText.headline(color: p.label)
                            : IosText.title3(color: p.label))
                        .copyWith(fontWeight: FontWeight.w700),
                  ),
                  const SizedBox(height: 4),
                  Text(
                    rec.section.label,
                    style: IosText.footnote(color: p.secondaryLabel),
                  ),
                ],
              ),
            ),
          ],
        ),
      );
    }

    final scoreRings = SizedBox(
      width: ringSize,
      height: ringSize,
      child: Stack(
        alignment: Alignment.center,
        children: [
          CustomPaint(
            size: Size(ringSize, ringSize),
            painter: _ActivityRingsPainter(
              overallRatio: (rec.gaokaoScore20 / 20.0).clamp(0.0, 1.0),
              partARatio: (rec.partA.score20 / 20.0).clamp(0.0, 1.0),
              partBRatio: (rec.partBScore16 / 16.0).clamp(0.0, 1.0),
              partCRatio: (rec.partC.score / 24.0).clamp(0.0, 1.0),
              trackColor: p.fill,
              mainColor: p.accent,
              partAColor: p.green,
              partBColor: p.indigo,
              partCColor: p.orange,
            ),
          ),
          Column(
            mainAxisSize: MainAxisSize.min,
            children: [
              Text(
                '${rec.gaokaoScore20} / 20',
                style: TextStyle(
                  color: p.label,
                  fontSize: compact ? 15 : 18,
                  fontWeight: FontWeight.w700,
                  fontFeatures: IosText.tabular,
                ),
              ),
              Text(
                '折算分',
                style: IosText.caption2(color: p.secondaryLabel),
              ),
            ],
          ),
        ],
      ),
    );

    final titleBlock = Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        Text(
          rec.paperTitle,
          maxLines: 2,
          overflow: TextOverflow.ellipsis,
          style: (compact
                  ? IosText.headline(color: p.label)
                  : IosText.title3(color: p.label))
              .copyWith(fontWeight: FontWeight.w700),
        ),
        const SizedBox(height: 5),
        Text(
          '卷面 ${rec.rawTotal60.toStringAsFixed(1)} / 60',
          style: IosText.subheadline(color: p.secondaryLabel).copyWith(
            fontWeight: FontWeight.w600,
            fontFeatures: IosText.tabular,
          ),
        ),
      ],
    );

    return GlassSurface(
      material: GlassMaterial.regular,
      shape: CelstShape.squircle(
        IosRadius.lg,
        side: BorderSide(color: p.borderSubtle, width: 0.7),
      ),
      glow: p.accent.withValues(alpha: p.isDark ? 0.22 : 0.12),
      backdrop: false,
      padding: EdgeInsets.all(compact ? 16 : 24),
      child: compact
          ? Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Row(
                  children: [
                    scoreRings,
                    const SizedBox(width: 16),
                    Expanded(child: titleBlock),
                  ],
                ),
                const SizedBox(height: 14),
                Row(
                  children: [
                    Expanded(
                      child: _miniScoreCard(
                        'Part A',
                        rec.partA.score20.toStringAsFixed(1),
                        '/20',
                        p.green,
                      ),
                    ),
                    const SizedBox(width: 8),
                    Expanded(
                      child: _miniScoreCard(
                        'Part B',
                        rec.partBScore16.toStringAsFixed(1),
                        '/16',
                        p.indigo,
                      ),
                    ),
                    const SizedBox(width: 8),
                    Expanded(
                      child: _miniScoreCard(
                        'Part C',
                        rec.partC.score.toStringAsFixed(1),
                        '/24',
                        p.orange,
                      ),
                    ),
                  ],
                ),
              ],
            )
          : Row(
              children: [
                scoreRings,
                const SizedBox(width: 24),
                Expanded(child: titleBlock),
                const SizedBox(width: 20),
                SizedBox(
                  width: 108,
                  child: _miniScoreCard(
                    'Part A',
                    rec.partA.score20.toStringAsFixed(1),
                    '/20',
                    p.green,
                  ),
                ),
                const SizedBox(width: 10),
                SizedBox(
                  width: 108,
                  child: _miniScoreCard(
                    'Part B',
                    rec.partBScore16.toStringAsFixed(1),
                    '/16',
                    p.indigo,
                  ),
                ),
                const SizedBox(width: 10),
                SizedBox(
                  width: 108,
                  child: _miniScoreCard(
                    'Part C',
                    rec.partC.score.toStringAsFixed(1),
                    '/24',
                    p.orange,
                  ),
                ),
              ],
            ),
    );
  }

  Widget _miniScoreCard(String label, String val, String den, Color dotColor) {
    final p = CelstColors.of(context);
    return Container(
      padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 9),
      decoration: CelstShape.squircleDecoration(
        radius: IosRadius.sm,
        color: p.fill.withValues(alpha: 0.55),
      ),
      child: Column(
        children: [
          Row(
            mainAxisSize: MainAxisSize.min,
            children: [
              Container(
                width: 7,
                height: 7,
                decoration: BoxDecoration(
                  color: dotColor,
                  shape: BoxShape.circle,
                ),
              ),
              const SizedBox(width: 4),
              Text(
                label,
                style: IosText.caption2(color: p.secondaryLabel)
                    .copyWith(fontWeight: FontWeight.w600),
              ),
            ],
          ),
          const SizedBox(height: 3),
          Text(
            '$val$den',
            style: IosText.subheadline(color: p.label).copyWith(
              fontWeight: FontWeight.w700,
              fontFeatures: IosText.tabular,
            ),
          ),
        ],
      ),
    );
  }

  Widget _buildTabs(bool compact) {
    final labels = compact
        ? const ['Part A', 'Part B', 'Part C']
        : const ['Part A 模仿朗读', 'Part B 角色扮演', 'Part C 故事复述'];
    return CelstSegmentedControl<int>(
      value: _tabIndex,
      height: 40,
      onChanged: (i) => setState(() => _tabIndex = i),
      segments: [
        for (var i = 0; i < labels.length; i++)
          CelstSegment(value: i, label: labels[i]),
      ],
    );
  }

  Widget _buildPartATab(bool compact) {
    final p = CelstColors.of(context);
    final pa = widget.record.partA;
    final wide = isDesktopLandscape(context);
    final isMyPlaying = _activeAudioKey == 'partA' && _isPlaying && !_isPaused;
    final isModelPlaying =
        _activeAudioKey == 'partA_model' && _isPlaying && !_isPaused;

    return GlassSurface(
      material: GlassMaterial.regular,
      shape: CelstShape.squircle(
        IosRadius.lg,
        side: BorderSide(color: p.borderSubtle, width: 0.7),
      ),
      backdrop: false,
      sheen: false,
      elevated: false,
      padding: EdgeInsets.all(compact ? 14 : 18),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          if (pa.isRejected || pa.exceptInfo != 0 || pa.hasError)
            Container(
              margin: const EdgeInsets.only(bottom: 10),
              padding: const EdgeInsets.all(10),
              decoration: BoxDecoration(
                color: p.redBg,
                borderRadius: BorderRadius.circular(6),
                border: Border.all(color: p.redBorder),
              ),
              child: Row(
                children: [
                  Expanded(
                    child: Text(
                      pa.statusNote,
                      style: TextStyle(
                        color: p.redText,
                        fontWeight: FontWeight.w700,
                        fontSize: 12.5,
                      ),
                    ),
                  ),
                  if ((pa.hasError || pa.exceptInfo != 0) &&
                      widget.evaluator != null &&
                      widget.record.recordingBundle != null &&
                      _paper != null)
                    TextButton(
                      onPressed: _retrying ? null : _retryPartA,
                      child: const Text('重新评分'),
                    ),
                ],
              ),
            ),
          Row(
            children: [
              Expanded(child: _dimBar('准确度', pa.accuracy, p.accent)),
              const SizedBox(width: 10),
              Expanded(child: _dimBar('流利度', pa.fluency, p.green)),
              const SizedBox(width: 10),
              Expanded(child: _dimBar('完整度', pa.integrity, CelstColors.amber)),
            ],
          ),
          const SizedBox(height: 12),
          Wrap(
            spacing: 8,
            runSpacing: 6,
            children: [
              OutlinedButton.icon(
                onPressed: () => _togglePlayBytes(
                  key: 'partA',
                  bytes: pa.recordingWav,
                  mime: 'audio/wav',
                  label: 'Part A 录音',
                ),
                icon: Icon(
                  isMyPlaying ? Icons.pause_rounded : Icons.play_arrow_rounded,
                  size: 16,
                ),
                label: Text(
                  isMyPlaying ? '暂停播放' : '回放录音',
                  style: const TextStyle(fontSize: 12),
                ),
              ),
              OutlinedButton.icon(
                onPressed: _togglePlayPartAModel,
                icon: Icon(
                  isModelPlaying
                      ? Icons.pause_rounded
                      : Icons.volume_up_rounded,
                  size: 16,
                ),
                label: Text(
                  isModelPlaying ? '暂停原音' : '标准原音',
                  style: const TextStyle(fontSize: 12),
                ),
              ),
              if (widget.evaluator != null && _paper != null)
                OutlinedButton.icon(
                  onPressed: (_retrying || _redoGrading || _redoRecording)
                      ? null
                      : () => unawaited(_startRedo(key: 'partA')),
                  icon: const Icon(Icons.mic_rounded, size: 16),
                  label: const Text('重做此题', style: TextStyle(fontSize: 12)),
                ),
            ],
          ),
          _buildPlaybackSlider('partA'),
          _buildPlaybackSlider('partA_model'),
          _buildRedoRecordingBar(key: 'partA'),
          const SizedBox(height: 12),
          Wrap(
            spacing: 10,
            runSpacing: 4,
            children: [
              _LegendDot(color: p.green, label: '优秀 (85+)'),
              const _LegendDot(color: CelstColors.amber, label: '一般 (60-84)'),
              _LegendDot(color: p.red, label: '待纠音 (<60)'),
              _LegendDot(color: p.textSubtle, label: '漏读'),
            ],
          ),
          const SizedBox(height: 10),
          if (wide)
            Row(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Expanded(child: _buildWordChips(pa.words)),
                const SizedBox(width: 14),
                SizedBox(width: 280, child: _buildWordDetailCard()),
              ],
            )
          else ...[
            _buildWordChips(pa.words),
            const SizedBox(height: 10),
            _buildWordDetailCard(),
          ],
        ],
      ),
    );
  }

  Widget _dimBar(String label, double score, Color color) {
    final p = CelstColors.of(context);
    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        Text(
          '$label ${score.toStringAsFixed(0)}',
          maxLines: 1,
          overflow: TextOverflow.ellipsis,
          style: TextStyle(
            fontSize: 12,
            fontWeight: FontWeight.w700,
            color: color,
          ),
        ),
        const SizedBox(height: 4),
        ClipRRect(
          borderRadius: BorderRadius.circular(999),
          child: LinearProgressIndicator(
            value: (score / 100).clamp(0.0, 1.0),
            minHeight: 7,
            backgroundColor: p.progressTrack,
            valueColor: AlwaysStoppedAnimation<Color>(color),
          ),
        ),
      ],
    );
  }

  Widget _buildWordChips(List<WordEvalResult> words) {
    final p = CelstColors.of(context);
    if (words.isEmpty) {
      return Container(
        padding: const EdgeInsets.all(14),
        decoration: BoxDecoration(
          color: p.surfaceAlt,
          borderRadius: BorderRadius.circular(8),
          border: Border.all(color: p.border),
        ),
        child: Text(
          '暂无逐词评测结果',
          style: TextStyle(fontSize: 13, color: p.textMuted, height: 1.5),
        ),
      );
    }
    final warnFg = p.orangeText;
    final warnBg = p.orange.withValues(alpha: 0.18);
    return Container(
      padding: const EdgeInsets.all(14),
      decoration: CelstShape.squircleDecoration(
        radius: IosRadius.md,
        color: p.secondaryGroupedBg,
        side: BorderSide(color: p.borderSubtle, width: 0.6),
      ),
      child: Wrap(
        spacing: 6,
        runSpacing: 8,
        children: words.map((w) {
          final isSel = _selectedWord == w;
          final fg = w.isMissed
              ? p.secondaryLabel
              : (w.isBad ? p.redText : (w.isWarning ? warnFg : p.greenText));
          final bg = w.isMissed
              ? p.fill
              : (w.isBad
                  ? p.red.withValues(alpha: 0.18)
                  : (w.isWarning ? warnBg : p.green.withValues(alpha: 0.16)));
          return InkWell(
            onTap: () => setState(() => _selectedWord = w),
            borderRadius: BorderRadius.circular(IosRadius.xs),
            child: Container(
              padding: const EdgeInsets.symmetric(horizontal: 6, vertical: 3),
              decoration: BoxDecoration(
                color: bg,
                borderRadius: BorderRadius.circular(IosRadius.xs),
                border: isSel ? Border.all(color: fg, width: 1.5) : null,
              ),
              child: Text(
                w.word,
                style: TextStyle(
                  fontSize: 16.5,
                  color: fg,
                  fontWeight: (w.isBad || w.isWarning)
                      ? FontWeight.w700
                      : FontWeight.w500,
                  decoration: w.isMissed ? TextDecoration.lineThrough : null,
                ),
              ),
            ),
          );
        }).toList(),
      ),
    );
  }

  Widget _buildWordDetailCard() {
    final p = CelstColors.of(context);
    final w = _selectedWord;
    if (w == null) return const SizedBox.shrink();
    return Container(
      padding: const EdgeInsets.all(14),
      decoration: BoxDecoration(
        color: p.surfaceAlt,
        borderRadius: BorderRadius.circular(8),
        border: Border.all(color: w.isBad ? p.redBorder : p.border),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          Row(
            children: [
              Expanded(
                child: Text(
                  w.word,
                  style: TextStyle(
                    fontSize: 18,
                    fontWeight: FontWeight.w700,
                    color: w.isBad ? p.red : p.accentDark,
                  ),
                ),
              ),
              Text(
                w.isMissed ? '漏读' : '${w.score.toStringAsFixed(0)} 分',
                style: TextStyle(
                  fontSize: 12.5,
                  fontWeight: FontWeight.w700,
                  color: w.isBad ? p.red : p.greenText,
                ),
              ),
            ],
          ),
          if (w.ipaHint.isNotEmpty) ...[
            const SizedBox(height: 6),
            Text(
              '读音提示：${w.ipaHint}',
              style: TextStyle(
                fontSize: 12.5,
                fontWeight: FontWeight.w600,
                color: p.textPrimary,
              ),
            ),
          ],
          const SizedBox(height: 6),
          Text(
            w.phonemeNote.isNotEmpty ? w.phonemeNote : '发音正常',
            style: TextStyle(fontSize: 12, height: 1.45, color: p.textBody),
          ),
          const SizedBox(height: 10),
          GlassButton(
            onPressed: w.isMissed ? null : () => _playSelectedWordSlice(w),
            tintColor: p.red,
            size: GlassButtonSize.medium,
            child: Row(
              mainAxisSize: MainAxisSize.min,
              children: [
                const Icon(Icons.play_arrow_rounded, size: 18),
                const SizedBox(width: 4),
                Text(
                  '回放片段 (${(w.begPosFrames / 100).toStringAsFixed(1)}s)',
                  style: const TextStyle(fontSize: 13),
                ),
              ],
            ),
          ),
        ],
      ),
    );
  }

  Widget _buildPartBTab() {
    final qs = widget.record.partBQuestions;
    if (qs.isEmpty) {
      return const Card(
        child: Padding(
          padding: EdgeInsets.all(20),
          child: Text('暂无 Part B 作答记录'),
        ),
      );
    }
    return Column(children: qs.map(_openQuestionCard).toList());
  }

  Widget _buildPartCTab() => _openQuestionCard(widget.record.partC);

  Widget _openQuestionCard(OpenQuestionResult q) {
    final p = CelstColors.of(context);
    final isPlayingThis =
        _activeAudioKey == q.label && _isPlaying && !_isPaused;
    return Container(
      margin: const EdgeInsets.only(bottom: 10),
      padding: const EdgeInsets.all(14),
      decoration: BoxDecoration(
        color: p.surface,
        borderRadius: BorderRadius.circular(8),
        border: Border.all(color: p.border),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Row(
            children: [
              Expanded(
                child: Text(
                  q.label,
                  style: TextStyle(
                    fontSize: 14.5,
                    fontWeight: FontWeight.w700,
                    color: p.accentDark,
                  ),
                ),
              ),
              Text(
                '${q.score.toStringAsFixed(1)} / ${q.fullScore.toStringAsFixed(1)}',
                style: TextStyle(
                  fontSize: 13,
                  fontWeight: FontWeight.w700,
                  color: p.accentDark,
                  fontFeatures: IosText.tabular,
                ),
              ),
            ],
          ),
          const SizedBox(height: 5),
          Text(
            '题目：${q.prompt}',
            style: TextStyle(fontSize: 12.5, color: p.textBody),
          ),
          const SizedBox(height: 6),
          Container(
            width: double.infinity,
            padding: const EdgeInsets.all(8),
            decoration: BoxDecoration(
              color: p.surfaceAlt,
              borderRadius: BorderRadius.circular(6),
            ),
            child: Text(
              '转写：${q.transcript.isEmpty ? "（未检测到朗读或有效语音）" : q.transcript}',
              style: TextStyle(fontSize: 12.5, color: p.textPrimary),
            ),
          ),
          if (q.keyPointsHit.isNotEmpty || q.keyPointsMissed.isNotEmpty) ...[
            const SizedBox(height: 6),
            Wrap(
              spacing: 6,
              runSpacing: 4,
              children: [
                ...q.keyPointsHit.map((kp) => Container(
                      padding: const EdgeInsets.symmetric(
                          horizontal: 7, vertical: 3),
                      decoration: BoxDecoration(
                        color: p.greenBg,
                        borderRadius: BorderRadius.circular(4),
                        border: Border.all(color: p.greenBorder),
                      ),
                      child: Text(
                        '已命中: $kp',
                        style: TextStyle(fontSize: 11, color: p.greenText),
                      ),
                    )),
                ...q.keyPointsMissed.map((kp) => Container(
                      padding: const EdgeInsets.symmetric(
                          horizontal: 7, vertical: 3),
                      decoration: BoxDecoration(
                        color: p.redBg,
                        borderRadius: BorderRadius.circular(4),
                        border: Border.all(color: p.redBorder),
                      ),
                      child: Text(
                        '遗漏: $kp',
                        style: TextStyle(fontSize: 11, color: p.redText),
                      ),
                    )),
              ],
            ),
          ],
          if (q.referenceAnswer.isNotEmpty) ...[
            const SizedBox(height: 6),
            Text(
              '参考：${q.referenceAnswer}',
              style: TextStyle(
                fontSize: 12,
                color: p.greenText,
                fontWeight: FontWeight.w600,
              ),
            ),
          ],
          if (q.feedback.trim().isNotEmpty) ...[
            const SizedBox(height: 6),
            Builder(builder: (_) {
              final isWarn =
                  q.hasError || (q.transcript.trim().isEmpty && q.score == 0);
              return Container(
                width: double.infinity,
                padding:
                    const EdgeInsets.symmetric(horizontal: 8, vertical: 6),
                decoration: BoxDecoration(
                  color: isWarn ? p.redBg : p.infoBg,
                  borderRadius: BorderRadius.circular(6),
                  border: Border.all(
                    color: isWarn ? p.redBorder : p.infoBorder,
                  ),
                ),
                child: Text(
                  isWarn ? q.feedback : '点评：${q.feedback}',
                  style: TextStyle(
                    fontSize: 12,
                    height: 1.4,
                    color: isWarn ? p.redText : p.accentDark,
                    fontWeight: isWarn ? FontWeight.w600 : FontWeight.w500,
                  ),
                ),
              );
            }),
          ],
          const SizedBox(height: 8),
          Wrap(
            spacing: 8,
            runSpacing: 6,
            children: [
              OutlinedButton.icon(
                onPressed: () => _togglePlayBytes(
                  key: q.label,
                  bytes: q.recordingWav,
                  mime: 'audio/wav',
                  label: '${q.label} 录音',
                ),
                icon: Icon(
                  isPlayingThis
                      ? Icons.pause_rounded
                      : Icons.play_arrow_rounded,
                  size: 16,
                ),
                label: Text(
                  isPlayingThis ? '暂停播放' : '回放录音',
                  style: const TextStyle(fontSize: 12),
                ),
              ),
              if (widget.evaluator != null)
                OutlinedButton.icon(
                  onPressed: (_retrying || _redoGrading || _redoRecording)
                      ? null
                      : () => unawaited(_startRedo(key: q.label, openQ: q)),
                  icon: const Icon(Icons.mic_rounded, size: 16),
                  label: const Text('重做此题', style: TextStyle(fontSize: 12)),
                ),
              if (q.hasError &&
                  widget.evaluator != null &&
                  widget.record.recordingBundle != null)
                OutlinedButton.icon(
                  onPressed: _retrying ? null : () => _retryOpenItem(q),
                  icon: const Icon(Icons.refresh, size: 16),
                  label: const Text('重新上传评分', style: TextStyle(fontSize: 12)),
                ),
            ],
          ),
          _buildPlaybackSlider(q.label),
          _buildRedoRecordingBar(key: q.label, openQ: q),
        ],
      ),
    );
  }

  Widget _buildFooter(bool compact) {
    final p = CelstColors.of(context);
    return GlassSurface(
      material: GlassMaterial.chrome,
      shape: const RoundedRectangleBorder(),
      sheen: false,
      elevated: false,
      child: Container(
        width: double.infinity,
        decoration: BoxDecoration(
          border: Border(top: BorderSide(color: p.separator, width: 0.5)),
        ),
        child: SafeArea(
          top: false,
          child: Padding(
            padding: EdgeInsets.symmetric(
              horizontal: compact ? 12 : 24,
              vertical: 12,
            ),
            child: Center(
              child: ConstrainedBox(
                constraints:
                    const BoxConstraints(maxWidth: kDesktopMaxWidth),
                child: Row(
                  mainAxisAlignment: MainAxisAlignment.end,
                  children: [
                    if (widget.onRetry != null) ...[
                      OutlinedButton(
                        onPressed: widget.onRetry,
                        child: Text(
                          '重考',
                          style: TextStyle(fontSize: compact ? 13 : 13.5),
                        ),
                      ),
                      const SizedBox(width: 10),
                    ],
                    OutlinedButton(
                      onPressed: _exitToHome,
                      child: Text(
                        widget.isHistoryDetail ? '返回' : '首页',
                        style: TextStyle(fontSize: compact ? 13 : 13.5),
                      ),
                    ),
                  ],
                ),
              ),
            ),
          ),
        ),
      ),
    );
  }
}

class _ActivityRingsPainter extends CustomPainter {
  final double overallRatio;
  final double partARatio;
  final double partBRatio;
  final double partCRatio;
  final Color trackColor;
  final Color mainColor;
  final Color partAColor;
  final Color partBColor;
  final Color partCColor;

  const _ActivityRingsPainter({
    required this.overallRatio,
    required this.partARatio,
    required this.partBRatio,
    required this.partCRatio,
    required this.trackColor,
    required this.mainColor,
    required this.partAColor,
    required this.partBColor,
    required this.partCColor,
  });

  void _drawRing(
    Canvas canvas,
    Offset center,
    double radius,
    double strokeWidth,
    double ratio,
    Color color,
  ) {
    final trackPaint = Paint()
      ..style = PaintingStyle.stroke
      ..strokeWidth = strokeWidth
      ..strokeCap = StrokeCap.round
      ..color = trackColor;
    canvas.drawCircle(center, radius, trackPaint);

    final sweep = (ratio.clamp(0.0, 1.0)) * math.pi * 2;
    if (sweep <= 0.01) return;
    final paint = Paint()
      ..style = PaintingStyle.stroke
      ..strokeWidth = strokeWidth
      ..strokeCap = StrokeCap.round
      ..color = color;
    canvas.drawArc(
      Rect.fromCircle(center: center, radius: radius),
      -math.pi / 2,
      sweep,
      false,
      paint,
    );
  }

  @override
  void paint(Canvas canvas, Size size) {
    final center = Offset(size.width / 2, size.height / 2);
    final outer = math.min(size.width, size.height) / 2 - 4;
    _drawRing(canvas, center, outer, 6.0, overallRatio, mainColor);
    _drawRing(canvas, center, outer - 8.5, 3.0, partARatio, partAColor);
    _drawRing(canvas, center, outer - 13.0, 3.0, partBRatio, partBColor);
    _drawRing(canvas, center, outer - 17.5, 3.0, partCRatio, partCColor);
  }

  @override
  bool shouldRepaint(covariant _ActivityRingsPainter oldDelegate) {
    return oldDelegate.overallRatio != overallRatio ||
        oldDelegate.partARatio != partARatio ||
        oldDelegate.partBRatio != partBRatio ||
        oldDelegate.partCRatio != partCRatio ||
        oldDelegate.trackColor != trackColor;
  }
}

class _LegendDot extends StatelessWidget {
  final Color color;
  final String label;
  const _LegendDot({required this.color, required this.label});

  @override
  Widget build(BuildContext context) {
    final p = CelstColors.of(context);
    return Row(
      mainAxisSize: MainAxisSize.min,
      children: [
        Container(
          width: 9,
          height: 9,
          decoration: BoxDecoration(
            color: color,
            borderRadius: BorderRadius.circular(2),
          ),
        ),
        const SizedBox(width: 4),
        Text(
          label,
          style: TextStyle(
            fontSize: 11.5,
            fontWeight: FontWeight.w600,
            color: p.textBody,
          ),
        ),
      ],
    );
  }
}
