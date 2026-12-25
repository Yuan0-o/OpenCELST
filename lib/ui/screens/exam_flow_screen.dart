import 'dart:async';
import 'dart:typed_data';

import 'package:audioplayers/audioplayers.dart';
import 'package:flutter/material.dart';

import '../../core/audio/dual_track_recorder.dart';
import '../../core/audio/pcm_wav_utils.dart';
import '../../core/models/celst_paper.dart';
import '../../core/models/exam_result.dart';
import '../../core/xfyun/celst_evaluator.dart';
import '../theme/celst_theme.dart';
import '../widgets/exam_chrome.dart';
import 'login_test_screen.dart';

enum _Stage {
  // Part A
  aListen,
  aPrep,
  aRecord,
  // Part B
  bDialogue1,
  bDialogue2,
  bAskPrep,
  bAskRecord,
  bAskReply,
  bAnsListen,
  bAnsPrep,
  bAnsRecord,
  // Part C
  cListen1,
  cListen2,
  cPrep,
  cRecord,
  // Done
  grading,
}

/// Screens 2, 3, 4: Clean, distraction-free CELST exam flow.
/// Part C is explicitly laid out to fit ALL info (steps + synopsis + all keywords + footer) on a 360x640 phone screen!
class ExamFlowScreen extends StatefulWidget {
  final ExamStartConfig config;
  final CelstEvaluator evaluator;
  final ValueChanged<ExamRecord> onFinished;
  final VoidCallback onExit;
  final bool startAtPartC;

  const ExamFlowScreen({
    super.key,
    required this.config,
    required this.evaluator,
    required this.onFinished,
    required this.onExit,
    this.startAtPartC = false,
  });

  @override
  State<ExamFlowScreen> createState() => _ExamFlowScreenState();
}

class _ExamFlowScreenState extends State<ExamFlowScreen> {
  final AudioPlayer _player = AudioPlayer();
  final DualTrackRecorder _recorder = DualTrackRecorder();
  StreamSubscription<double>? _levelSub;
  Timer? _tickTimer;

  final List<double> _waveLevels = List.filled(36, 0.12, growable: true);
  late final Uint8List _beepWav;
  late final DateTime _startedAt;

  _Stage _stage = _Stage.aListen;
  int _bIndex = 0;
  int _totalSec = 12;
  int _remainSec = 12;
  bool _advancing = false;
  int _gradeDone = 0;
  int _gradeTotal = 10;
  String _gradingHint = '正在汇总全部录音...';

  // Local audio buffers: ZERO uploads happen during the exam; everything uploads in one batch at the end!
  RecordedAudio? _partAAudio;
  final List<RecordedOpenItem> _partBItems = [];
  RecordedOpenItem? _partCItem;

  CelstPaper get paper => widget.config.paper;
  double _volume = 1.0;

  @override
  void initState() {
    super.initState();
    _volume = widget.config.volume;
    _startedAt = DateTime.now();
    _beepWav = generateBeepWav();
    _levelSub = _recorder.levelStream.listen((lvl) {
      if (!mounted) return;
      setState(() {
        _waveLevels.add(lvl);
        if (_waveLevels.length > 48) _waveLevels.removeAt(0);
      });
    });
    _stage = widget.startAtPartC ? _Stage.cListen1 : _Stage.aListen;
    _enterStage(_stage);
  }

  @override
  void dispose() {
    _tickTimer?.cancel();
    _levelSub?.cancel();
    _recorder.dispose();
    _player.dispose();
    super.dispose();
  }

  Future<void> _playPaperAudio(String key, {int fallbackSec = 8}) async {
    final bytes = paper.audioAssets[key];
    if (bytes == null || bytes.isEmpty) {
      _startCountdown(fallbackSec);
      return;
    }
    try {
      await _player.setVolume(_volume);
      await _player.stop();
      final mime = key.toLowerCase().endsWith('.wav') ? 'audio/wav' : 'audio/mpeg';
      await _player.play(BytesSource(bytes, mimeType: mime));
      final dur = await _player.getDuration();
      final sec = (dur?.inSeconds ?? fallbackSec).clamp(3, 180);
      _startCountdown(sec);
    } catch (_) {
      _startCountdown(fallbackSec);
    }
  }

  void _startCountdown(int seconds) {
    _tickTimer?.cancel();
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
        t.cancel();
        setState(() => _remainSec = 0);
        _advanceStage();
      } else {
        setState(() => _remainSec -= 1);
      }
    });
  }

  /// Plays the loud beep at FULL volume (1.0) and waits 500ms BEFORE opening the mic
  /// so mobile devices never route/duck the beep into the quiet earpiece or cut it off.
  Future<void> _playBeepAndRecord(int recordSec) async {
    final expectedStage = _stage;
    try {
      await _player.setVolume(1.0);
      await _player.stop();
      await _player.play(BytesSource(_beepWav, mimeType: 'audio/wav'));
      await Future.delayed(const Duration(milliseconds: 500));
    } catch (_) {}
    if (!mounted || _stage != expectedStage) return;
    await _recorder.start();
    if (!mounted || _stage != expectedStage) return;
    _startCountdown(recordSec);
  }

  Future<void> _enterStage(_Stage next) async {
    _tickTimer?.cancel();
    await _player.stop();
    if (!mounted) return;
    setState(() => _stage = next);

    switch (next) {
      case _Stage.aListen:
        await _playPaperAudio(paper.partA.modelAudio, fallbackSec: 12);
      case _Stage.aPrep:
        _startCountdown(paper.partA.prepareSec);
      case _Stage.aRecord:
        await _playBeepAndRecord(paper.partA.recordSec);
      case _Stage.bDialogue1:
      case _Stage.bDialogue2:
        await _playPaperAudio(paper.partB.dialogueAudio, fallbackSec: 10);
      case _Stage.bAskPrep:
        _startCountdown(paper.partB.threeQuestions[_bIndex].prepareSec);
      case _Stage.bAskRecord:
        await _playBeepAndRecord(paper.partB.threeQuestions[_bIndex].recordSec);
      case _Stage.bAskReply:
        await _playPaperAudio(
          paper.partB.threeQuestions[_bIndex].computerReplyAudio,
          fallbackSec: 6,
        );
      case _Stage.bAnsListen:
        await _playPaperAudio(
          paper.partB.fiveAnswers[_bIndex].questionAudio,
          fallbackSec: 5,
        );
      case _Stage.bAnsPrep:
        _startCountdown(paper.partB.fiveAnswers[_bIndex].prepareSec);
      case _Stage.bAnsRecord:
        await _playBeepAndRecord(paper.partB.fiveAnswers[_bIndex].recordSec);
      case _Stage.cListen1:
      case _Stage.cListen2:
        await _playPaperAudio(paper.partC.storyAudio, fallbackSec: 12);
      case _Stage.cPrep:
        _startCountdown(paper.partC.prepareSec);
      case _Stage.cRecord:
        await _playBeepAndRecord(paper.partC.recordSec);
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
        case _Stage.aListen:
          await _enterStage(_Stage.aPrep);
        case _Stage.aPrep:
          await _enterStage(_Stage.aRecord);
        case _Stage.aRecord:
          _partAAudio = await _recorder.stop();
          await _enterStage(_Stage.bDialogue1);
        case _Stage.bDialogue1:
          await _enterStage(_Stage.bDialogue2);
        case _Stage.bDialogue2:
          _bIndex = 0;
          if (paper.partB.threeQuestions.isNotEmpty) {
            await _enterStage(_Stage.bAskPrep);
          } else if (paper.partB.fiveAnswers.isNotEmpty) {
            await _enterStage(_Stage.bAnsListen);
          } else {
            await _enterStage(_Stage.cListen1);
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
            referenceAnswer: item.references.isNotEmpty ? item.references.first : '',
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
              await _enterStage(_Stage.cListen1);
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
            referenceAnswer: item.references.isNotEmpty ? item.references.first : '',
            audio: rec,
          ));
          if (_bIndex + 1 < paper.partB.fiveAnswers.length) {
            _bIndex += 1;
            await _enterStage(_Stage.bAnsListen);
          } else {
            await _enterStage(_Stage.cListen1);
          }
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
      _gradingHint = '全部录音已完成，正在统一上传至讯飞评分...';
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
      _Stage.aListen || _Stage.aPrep || _Stage.aRecord => 1,
      _Stage.bDialogue1 ||
      _Stage.bDialogue2 ||
      _Stage.bAskPrep ||
      _Stage.bAskRecord ||
      _Stage.bAskReply ||
      _Stage.bAnsListen ||
      _Stage.bAnsPrep ||
      _Stage.bAnsRecord =>
        2,
      _Stage.cListen1 || _Stage.cListen2 || _Stage.cPrep || _Stage.cRecord => 3,
      _Stage.grading => 4,
    };
  }

  String get _headerTitle {
    return switch (_partNumber) {
      1 => 'Part A 模仿朗读 (20分)',
      2 => 'Part B 角色扮演 (16分)',
      3 => 'Part C 故事复述 (24分)',
      _ => '正在评卷',
    };
  }

  @override
  Widget build(BuildContext context) {
    final compact = MediaQuery.of(context).size.width < 720;
    final (fState, fTitle, fLeft, tLabel) = _footerMeta();
    final elapsed = _totalSec - _remainSec;
    final pct = _totalSec > 0 ? elapsed / _totalSec : 0.0;

    return Scaffold(
      body: Column(
        children: [
          CelstTopBar(
            title: _headerTitle,
            activePart: _partNumber,
            volume: _volume,
            showExit: true,
            onExit: widget.onExit,
            onVolumeChanged: (v) async {
              setState(() => _volume = v);
              await _player.setVolume(v);
            },
          ),
          Expanded(
            child: _stage == _Stage.grading
                ? _buildGradingView()
                : (_partNumber == 3
                    // Part C uses non-scrolling tight layout so ALL info fits inside 360x640 mobile viewport!
                    ? Padding(
                        padding: EdgeInsets.all(compact ? 10 : 20),
                        child: Center(
                          child: ConstrainedBox(
                            constraints: const BoxConstraints(maxWidth: 880),
                            child: _buildPartCView(compact),
                          ),
                        ),
                      )
                    : SingleChildScrollView(
                        padding: EdgeInsets.all(compact ? 12 : 20),
                        child: Center(
                          child: ConstrainedBox(
                            constraints: const BoxConstraints(maxWidth: 880),
                            child: _partNumber == 1
                                ? _buildPartAView(compact)
                                : _buildPartBView(compact),
                          ),
                        ),
                      )),
          ),
          if (_stage != _Stage.grading)
            CelstExamFooter(
              state: fState,
              statusTitle: fTitle,
              progressLeft: fLeft,
              progressRight: '${formatMmSs(elapsed)} / ${formatMmSs(_totalSec)}',
              progressPct: pct,
              timerLabel: tLabel,
              remainingSec: _remainSec,
              waveLevels: _waveLevels,
              showSkipButton: widget.config.practiceMode,
              onSkip: _advanceStage,
            ),
        ],
      ),
    );
  }

  (ExamFooterState, String, String, String) _footerMeta() {
    return switch (_stage) {
      _Stage.aListen => (ExamFooterState.listen, '听原音', '聆听示范音频，注意语音语调', '剩余时间'),
      _Stage.aPrep => (ExamFooterState.prep, '准备', '自由熟悉短文与断句', '剩余时间'),
      _Stage.aRecord => (ExamFooterState.record, '录音中', '请均匀保持正常音量朗读', '剩余时间'),
      _Stage.bDialogue1 => (ExamFooterState.listen, '听对话', '第 1 / 2 遍，请记录要点', '剩余时间'),
      _Stage.bDialogue2 => (ExamFooterState.listen, '听对话', '第 2 / 2 遍，补全细节', '剩余时间'),
      _Stage.bAskPrep => (ExamFooterState.prep, '准备', '三问第 ${_bIndex + 1} 题准备', '剩余时间'),
      _Stage.bAskRecord => (ExamFooterState.record, '录音中', '请用英语提问', '剩余时间'),
      _Stage.bAskReply => (ExamFooterState.listen, '电脑答', '请听并记下关键信息', '剩余时间'),
      _Stage.bAnsListen => (ExamFooterState.listen, '盲听', '五答第 ${_bIndex + 1} 题听提问', '剩余时间'),
      _Stage.bAnsPrep => (ExamFooterState.prep, '准备', '准备完整句子作答', '剩余时间'),
      _Stage.bAnsRecord => (ExamFooterState.record, '录音中', '请回答第 ${_bIndex + 1} 题', '剩余时间'),
      _Stage.cListen1 => (ExamFooterState.listen, '听故事', '第 1 / 2 遍', '剩余时间'),
      _Stage.cListen2 => (ExamFooterState.listen, '听故事', '第 2 / 2 遍', '剩余时间'),
      _Stage.cPrep => (ExamFooterState.prep, '准备', '梳理复述要点', '剩余时间'),
      _Stage.cRecord => (ExamFooterState.record, '录音中', '请复述故事要点', '剩余时间'),
      _Stage.grading => (ExamFooterState.listen, '评卷中', '正在汇总', '剩余时间'),
    };
  }

  Widget _stepRow(List<(String, bool, bool)> items) {
    return Row(
      children: List.generate(items.length, (i) {
        final (label, active, done) = items[i];
        return Expanded(
          child: Container(
            margin: EdgeInsets.only(right: i < items.length - 1 ? 6 : 0),
            padding: const EdgeInsets.symmetric(vertical: 5, horizontal: 4),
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

  Widget _buildPartAView(bool compact) {
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        _stepRow([
          ('1 听原音', _stage == _Stage.aListen, _stage != _Stage.aListen),
          ('2 准备', _stage == _Stage.aPrep, _stage == _Stage.aRecord),
          ('3 朗读录音', _stage == _Stage.aRecord, false),
        ]),
        const SizedBox(height: 12),
        Container(
          decoration: BoxDecoration(
            color: Colors.white,
            borderRadius: BorderRadius.circular(8),
            border: Border.all(color: CelstColors.cardBorder),
          ),
          child: ClipRRect(
            borderRadius: BorderRadius.circular(7),
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.stretch,
              children: [
                Container(height: 3, color: CelstColors.bluePrimary),
                Padding(
                  padding: EdgeInsets.all(compact ? 16 : 26),
                  child: Column(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    children: [
                      Text(
                        _stage == _Stage.aListen
                            ? '正在播放示范音频，请专注看短文模仿语调'
                            : (_stage == _Stage.aPrep
                                ? '请抓紧时间小声练读一遍'
                                : '请清晰朗读下方全文（听到「滴」声后开口）'),
                        style: TextStyle(
                          fontSize: compact ? 12.5 : 13.5,
                          fontWeight: FontWeight.w600,
                          color: _stage == _Stage.aRecord ? CelstColors.red : CelstColors.blueDark,
                        ),
                      ),
                      const Divider(height: 20),
                      _buildHighlightedPassage(
                        paper.partA.text,
                        paper.partA.highlightSentence,
                        compact ? 17.5 : 21,
                      ),
                    ],
                  ),
                ),
              ],
            ),
          ),
        ),
      ],
    );
  }

  Widget _buildHighlightedPassage(String text, String? hl, double fontSize) {
    if (hl == null || hl.isEmpty || !text.contains(hl)) {
      return Text(text, style: TextStyle(fontSize: fontSize, height: 1.75, color: CelstColors.textPrimary));
    }
    final idx = text.indexOf(hl);
    return RichText(
      text: TextSpan(
        style: TextStyle(
          fontSize: fontSize,
          height: 1.75,
          color: CelstColors.textPrimary,
          fontFamily: 'NotoSansSC',
          fontFamilyFallback: CelstColors.fontFallback,
        ),
        children: [
          TextSpan(text: text.substring(0, idx)),
          TextSpan(
            text: hl,
            style: const TextStyle(
              backgroundColor: Color(0xFFDBEAFE),
              fontWeight: FontWeight.w700,
              decoration: TextDecoration.underline,
              decorationColor: CelstColors.blueDark,
            ),
          ),
          TextSpan(text: text.substring(idx + hl.length)),
        ],
      ),
    );
  }

  Widget _buildPartBView(bool compact) {
    final inDialogue = _stage == _Stage.bDialogue1 || _stage == _Stage.bDialogue2;
    final inAsk = _stage == _Stage.bAskPrep || _stage == _Stage.bAskRecord || _stage == _Stage.bAskReply;
    final inAns = _stage == _Stage.bAnsListen || _stage == _Stage.bAnsPrep || _stage == _Stage.bAnsRecord;

    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        _stepRow([
          ('1 听对话', inDialogue, !inDialogue),
          ('2 三问', inAsk, inAns),
          ('3 五答盲听', inAns, false),
        ]),
        const SizedBox(height: 10),
        Container(
          padding: EdgeInsets.all(compact ? 12 : 14),
          decoration: BoxDecoration(
            color: CelstColors.infoBg,
            borderRadius: BorderRadius.circular(8),
            border: Border.all(color: CelstColors.infoBorder),
          ),
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              Text(
                paper.partB.scenarioZh,
                style: TextStyle(fontSize: compact ? 13 : 14, height: 1.45, color: CelstColors.textPrimary),
              ),
              if (paper.partB.vocabHints.isNotEmpty) ...[
                const SizedBox(height: 6),
                Wrap(
                  spacing: 6,
                  runSpacing: 4,
                  children: paper.partB.vocabHints
                      .map((v) => Container(
                            padding: const EdgeInsets.symmetric(horizontal: 7, vertical: 2),
                            decoration: BoxDecoration(
                              color: Colors.white,
                              borderRadius: BorderRadius.circular(4),
                              border: Border.all(color: const Color(0xFFBFDBFE)),
                            ),
                            child: Text(v, style: const TextStyle(fontSize: 11.5, color: CelstColors.textBody)),
                          ))
                      .toList(),
                ),
              ],
            ],
          ),
        ),
        const SizedBox(height: 12),
        if (inDialogue)
          Container(
            padding: const EdgeInsets.symmetric(vertical: 34, horizontal: 16),
            decoration: BoxDecoration(
              color: Colors.white,
              borderRadius: BorderRadius.circular(8),
              border: Border.all(color: CelstColors.cardBorder),
            ),
            child: Column(
              children: [
                const Icon(Icons.headphones, size: 46, color: CelstColors.bluePrimary),
                const SizedBox(height: 10),
                Text(
                  _stage == _Stage.bDialogue1 ? '正在播放对话（第 1 / 2 遍）' : '正在播放对话（第 2 / 2 遍）',
                  style: const TextStyle(fontSize: 16.5, fontWeight: FontWeight.w700, color: CelstColors.blueDark),
                ),
                const SizedBox(height: 6),
                const Text('请在草稿纸记下关键时间、地点与原因', style: TextStyle(fontSize: 12.5, color: CelstColors.textMuted)),
              ],
            ),
          )
        else if (inAsk)
          Column(
            children: List.generate(paper.partB.threeQuestions.length, (i) {
              final q = paper.partB.threeQuestions[i];
              final done = i < _bIndex;
              final active = i == _bIndex;
              final stateTxt = done
                  ? '已完成'
                  : (!active
                      ? '等待'
                      : (_stage == _Stage.bAskPrep
                          ? '准备中'
                          : (_stage == _Stage.bAskRecord ? '提问录音中' : '电脑回答')));
              return Container(
                margin: const EdgeInsets.only(bottom: 8),
                padding: EdgeInsets.all(compact ? 12 : 14),
                decoration: BoxDecoration(
                  color: done ? CelstColors.greenBg : (active ? CelstColors.infoBg : Colors.white),
                  borderRadius: BorderRadius.circular(8),
                  border: Border.all(
                    color: done ? CelstColors.greenBorder : (active ? CelstColors.bluePrimary : CelstColors.cardBorder),
                    width: active ? 1.8 : 1,
                  ),
                ),
                child: Row(
                  children: [
                    CircleAvatar(
                      radius: 13,
                      backgroundColor: done ? CelstColors.green : (active ? CelstColors.bluePrimary : const Color(0xFFCBD5E1)),
                      child: done
                          ? const Icon(Icons.check, size: 14, color: Colors.white)
                          : Text('${i + 1}', style: const TextStyle(color: Colors.white, fontSize: 12, fontWeight: FontWeight.bold)),
                    ),
                    const SizedBox(width: 10),
                    Expanded(
                      child: Text(
                        q.promptZh,
                        style: TextStyle(
                          fontSize: compact ? 14.5 : 16,
                          fontWeight: FontWeight.w700,
                          color: active ? CelstColors.blueDark : CelstColors.textPrimary,
                        ),
                      ),
                    ),
                    const SizedBox(width: 6),
                    Text(
                      stateTxt,
                      style: TextStyle(
                        fontSize: 11.5,
                        fontWeight: FontWeight.w700,
                        color: done ? CelstColors.greenDark : (active ? CelstColors.orangeDark : CelstColors.textMuted),
                      ),
                    ),
                  ],
                ),
              );
            }),
          )
        else
          Container(
            padding: const EdgeInsets.symmetric(vertical: 26, horizontal: 16),
            decoration: BoxDecoration(
              color: Colors.white,
              borderRadius: BorderRadius.circular(8),
              border: Border.all(color: CelstColors.cardBorder),
            ),
            child: Column(
              children: [
                const Text('五答 · 盲听（屏幕不显示问句）', style: TextStyle(fontSize: 15, fontWeight: FontWeight.w700, color: CelstColors.blueDark)),
                const SizedBox(height: 14),
                Wrap(
                  spacing: 10,
                  alignment: WrapAlignment.center,
                  children: List.generate(paper.partB.fiveAnswers.length, (i) {
                    final done = i < _bIndex;
                    final active = i == _bIndex;
                    return Container(
                      width: 34,
                      height: 34,
                      alignment: Alignment.center,
                      decoration: BoxDecoration(
                        shape: BoxShape.circle,
                        color: done ? CelstColors.green : (active ? CelstColors.bluePrimary : Colors.white),
                        border: Border.all(
                          color: done ? CelstColors.green : (active ? CelstColors.blueDark : const Color(0xFFCBD5E1)),
                          width: 2,
                        ),
                      ),
                      child: done
                          ? const Icon(Icons.check, color: Colors.white, size: 16)
                          : Text('${i + 1}', style: TextStyle(fontWeight: FontWeight.bold, color: active ? Colors.white : CelstColors.textMuted)),
                    );
                  }),
                ),
                const SizedBox(height: 16),
                Icon(
                  _stage == _Stage.bAnsRecord ? Icons.mic : Icons.headphones,
                  size: 40,
                  color: _stage == _Stage.bAnsRecord ? CelstColors.red : CelstColors.bluePrimary,
                ),
                const SizedBox(height: 8),
                Text(
                  _stage == _Stage.bAnsListen
                      ? '第 ${_bIndex + 1} 题：正在播放提问'
                      : (_stage == _Stage.bAnsPrep ? '第 ${_bIndex + 1} 题：请思考作答' : '第 ${_bIndex + 1} 题：请开口作答'),
                  style: const TextStyle(fontSize: 15.5, fontWeight: FontWeight.w700),
                ),
              ],
            ),
          ),
      ],
    );
  }

  /// Compact, ZERO-SCROLL Part C view designed so ALL info (steps + synopsis + all keywords)
  /// fits comfortably inside a 360x640 phone screen!
  Widget _buildPartCView(bool compact) {
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        _stepRow([
          ('听第1遍', _stage == _Stage.cListen1, _stage != _Stage.cListen1),
          ('听第2遍', _stage == _Stage.cListen2, _stage == _Stage.cPrep || _stage == _Stage.cRecord),
          ('准备', _stage == _Stage.cPrep, _stage == _Stage.cRecord),
          ('复述', _stage == _Stage.cRecord, false),
        ]),
        SizedBox(height: compact ? 8 : 14),
        Container(
          decoration: BoxDecoration(
            color: CelstColors.infoBg,
            borderRadius: BorderRadius.circular(8),
            border: Border.all(color: CelstColors.infoBorder),
          ),
          child: ClipRRect(
            borderRadius: BorderRadius.circular(7),
            child: IntrinsicHeight(
              child: Row(
                crossAxisAlignment: CrossAxisAlignment.stretch,
                children: [
                  Container(width: 4, color: CelstColors.blueDark),
                  Expanded(
                    child: Padding(
                      padding: EdgeInsets.all(compact ? 11 : 18),
                      child: Column(
                        crossAxisAlignment: CrossAxisAlignment.start,
                        mainAxisSize: MainAxisSize.min,
                        children: [
                          Text(
                            '故事梗概',
                            style: TextStyle(
                              fontSize: compact ? 12.5 : 14,
                              fontWeight: FontWeight.w700,
                              color: CelstColors.blueDark,
                            ),
                          ),
                          SizedBox(height: compact ? 4 : 6),
                          Text(
                            paper.partC.storyHintZh,
                            style: TextStyle(
                              fontSize: compact ? 13.5 : 16,
                              height: compact ? 1.4 : 1.6,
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
        ),
        SizedBox(height: compact ? 8 : 14),
        Expanded(
          child: Container(
            padding: EdgeInsets.all(compact ? 11 : 18),
            decoration: BoxDecoration(
              color: Colors.white,
              borderRadius: BorderRadius.circular(8),
              border: Border.all(color: CelstColors.cardBorder),
            ),
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Text(
                  '关键词提示（${paper.partC.keywords.length} 个）',
                  style: TextStyle(
                    fontSize: compact ? 12.5 : 14.5,
                    fontWeight: FontWeight.w700,
                    color: CelstColors.textPrimary,
                  ),
                ),
                SizedBox(height: compact ? 8 : 12),
                Wrap(
                  spacing: compact ? 6 : 12,
                  runSpacing: compact ? 6 : 10,
                  children: paper.partC.keywords
                      .map(
                        (k) => Container(
                          padding: EdgeInsets.symmetric(
                            horizontal: compact ? 9 : 14,
                            vertical: compact ? 6 : 10,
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
                                    fontSize: compact ? 13.5 : 16,
                                    fontWeight: FontWeight.w700,
                                    color: CelstColors.blueDark,
                                  ),
                                ),
                                if (k.zh.isNotEmpty)
                                  TextSpan(
                                    text: '  ${k.zh}',
                                    style: TextStyle(
                                      fontSize: compact ? 11.5 : 13,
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
                const Spacer(),
                Text(
                  _stage == _Stage.cRecord
                      ? '提示：请用自己的话串联上述关键词，说完可用 "That\'s all. Thank you!" 收尾'
                      : (_stage == _Stage.cPrep
                          ? '提示：可在草稿纸快速写下连接词 First / Then / However / Finally'
                          : '提示：梗概与关键词将全程保留在屏幕内'),
                  style: TextStyle(
                    fontSize: compact ? 11.5 : 12.5,
                    color: _stage == _Stage.cRecord ? CelstColors.redDark : CelstColors.textMuted,
                  ),
                ),
              ],
            ),
          ),
        ),
      ],
    );
  }

  Widget _buildGradingView() {
    final pct = _gradeTotal > 0 ? (_gradeDone / _gradeTotal).clamp(0.0, 1.0) : 0.0;
    return Center(
      child: Container(
        margin: const EdgeInsets.all(20),
        padding: const EdgeInsets.all(26),
        constraints: const BoxConstraints(maxWidth: 400),
        decoration: BoxDecoration(
          color: Colors.white,
          borderRadius: BorderRadius.circular(10),
          border: Border.all(color: CelstColors.cardBorder),
        ),
        child: Column(
          mainAxisSize: MainAxisSize.min,
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            const Center(child: CircularProgressIndicator(color: CelstColors.bluePrimary)),
            const SizedBox(height: 16),
            const Text(
              '全部录音完成，正在统一上传评分',
              textAlign: TextAlign.center,
              style: TextStyle(fontSize: 16.5, fontWeight: FontWeight.w700, color: CelstColors.blueDark),
            ),
            const SizedBox(height: 12),
            ClipRRect(
              borderRadius: BorderRadius.circular(999),
              child: LinearProgressIndicator(
                value: pct,
                minHeight: 8,
                backgroundColor: const Color(0xFFE2E8F0),
                valueColor: const AlwaysStoppedAnimation<Color>(CelstColors.bluePrimary),
              ),
            ),
            const SizedBox(height: 8),
            Text(
              '已完成 $_gradeDone / $_gradeTotal 项',
              textAlign: TextAlign.center,
              style: const TextStyle(fontSize: 12.5, fontWeight: FontWeight.w700, color: CelstColors.blueDark),
            ),
            const SizedBox(height: 6),
            Text(
              _gradingHint,
              textAlign: TextAlign.center,
              style: const TextStyle(fontSize: 12.5, color: CelstColors.textMuted),
            ),
            const SizedBox(height: 10),
            TextButton(onPressed: widget.onExit, child: const Text('返回首页')),
          ],
        ),
      ),
    );
  }
}
