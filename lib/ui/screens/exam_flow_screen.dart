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

/// Screens 2, 3, 4: Full Guangdong CELST exam flow state machine matching 02/03/04 PNG mockups.
class ExamFlowScreen extends StatefulWidget {
  final ExamStartConfig config;
  final CelstEvaluator evaluator;
  final ValueChanged<ExamRecord> onFinished;
  final VoidCallback onExit;

  const ExamFlowScreen({
    super.key,
    required this.config,
    required this.evaluator,
    required this.onFinished,
    required this.onExit,
  });

  @override
  State<ExamFlowScreen> createState() => _ExamFlowScreenState();
}

class _ExamFlowScreenState extends State<ExamFlowScreen> {
  final AudioPlayer _player = AudioPlayer();
  final DualTrackRecorder _recorder = DualTrackRecorder();
  StreamSubscription<double>? _levelSub;
  Timer? _tickTimer;

  final List<double> _waveLevels = List.filled(40, 0.14, growable: true);
  late final Uint8List _beepWav;
  late final DateTime _startedAt;

  _Stage _stage = _Stage.aListen;
  int _bIndex = 0; // 0..2 for threeQuestions, 0..4 for fiveAnswers
  int _totalSec = 12;
  int _remainSec = 12;
  bool _advancing = false;
  String _gradingHint = '正在汇总并评卷...';

  // Background grading futures so transitions stay snappy
  Future<PartAResult>? _partAFuture;
  final List<Future<OpenQuestionResult>> _partBFutures = [];
  Future<OpenQuestionResult>? _partCFuture;

  CelstPaper get paper => widget.config.paper;
  double _volume = 0.74;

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
        if (_waveLevels.length > 60) _waveLevels.removeAt(0);
      });
    });
    _enterStage(_Stage.aListen);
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

  Future<void> _playBeepAndRecord(int recordSec) async {
    try {
      await _player.setVolume(_volume);
      await _player.stop();
      await _player.play(BytesSource(_beepWav, mimeType: 'audio/wav'));
    } catch (_) {}
    await _recorder.start();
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
        final item = paper.partB.threeQuestions[_bIndex];
        _startCountdown(item.prepareSec);
      case _Stage.bAskRecord:
        final item = paper.partB.threeQuestions[_bIndex];
        await _playBeepAndRecord(item.recordSec);
      case _Stage.bAskReply:
        final item = paper.partB.threeQuestions[_bIndex];
        await _playPaperAudio(item.computerReplyAudio, fallbackSec: 6);
      case _Stage.bAnsListen:
        final item = paper.partB.fiveAnswers[_bIndex];
        await _playPaperAudio(item.questionAudio, fallbackSec: 5);
      case _Stage.bAnsPrep:
        final item = paper.partB.fiveAnswers[_bIndex];
        _startCountdown(item.prepareSec);
      case _Stage.bAnsRecord:
        final item = paper.partB.fiveAnswers[_bIndex];
        await _playBeepAndRecord(item.recordSec);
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
          final rec = await _recorder.stop();
          _partAFuture = widget.evaluator.evaluatePartA(
            partA: paper.partA,
            audio: rec,
          );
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
          _partBFutures.add(widget.evaluator.evaluateOpenQuestion(
            label: '三问 · 第 ${_bIndex + 1} 题',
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
          _partBFutures.add(widget.evaluator.evaluateOpenQuestion(
            label: '五答 · 第 ${_bIndex + 1} 题',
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
          _partCFuture = widget.evaluator.evaluateOpenQuestion(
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
    setState(() => _gradingHint = '正在完成 Part A 模仿朗读评测...');
    final partA = await (_partAFuture ??
        widget.evaluator.evaluatePartA(
          partA: paper.partA,
          audio: RecordedAudio(
            pcmBytes: Uint8List(0),
            wavBytes: wrapPcm16kMonoAsWav(Uint8List(0)),
            durationMs: 0,
          ),
        ));
    if (!mounted) return;
    setState(() => _gradingHint = '正在完成 Part B 角色扮演三问五答评卷...');
    final partBList = await Future.wait(_partBFutures);
    if (!mounted) return;
    setState(() => _gradingHint = '正在完成 Part C 故事复述要点与语法诊断...');
    final partC = await (_partCFuture ??
        widget.evaluator.evaluateOpenQuestion(
          label: 'Part C 故事复述',
          taskType: '故事复述',
          prompt: paper.partC.storyHintZh,
          keyPoints: paper.partC.keyPoints,
          fullScore: paper.partC.fullScore,
          referenceAnswer: paper.partC.sampleAnswer ?? '',
          audio: RecordedAudio(
            pcmBytes: Uint8List(0),
            wavBytes: wrapPcm16kMonoAsWav(Uint8List(0)),
            durationMs: 0,
          ),
        ));

    final elapsedMs = DateTime.now().difference(_startedAt).inMilliseconds;
    final record = ExamRecord(
      id: 'exam-${DateTime.now().millisecondsSinceEpoch}',
      paperId: paper.id,
      paperTitle: paper.title,
      candidateNo: widget.config.candidateNo,
      finishedAt: DateTime.now(),
      elapsedMs: elapsedMs,
      partA: partA,
      partBQuestions: partBList,
      partC: partC,
    );
    if (mounted) widget.onFinished(record);
  }

  int get _stepIndex {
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

  @override
  Widget build(BuildContext context) {
    final (fState, fTitle, fLeft, tLabel) = _footerMeta();
    final elapsed = _totalSec - _remainSec;
    final pct = _totalSec > 0 ? elapsed / _totalSec : 0.0;

    return Scaffold(
      body: Column(
        children: [
          CelstTopBar(
            modeLabel: widget.config.practiceMode ? '练习模拟模式 · OpenCELST' : '全真机考模式 · OpenCELST',
            volume: _volume,
            candidateText: '考号：${widget.config.candidateNo}  |  机位：A-01',
            onVolumeChanged: (v) async {
              setState(() => _volume = v);
              await _player.setVolume(v);
            },
          ),
          CelstStepBar(
            activeIndex: _stepIndex,
            showSkipBadge: widget.config.practiceMode && _stage != _Stage.grading,
          ),
          Expanded(
            child: _stage == _Stage.grading
                ? _buildGradingView()
                : SingleChildScrollView(
                    padding: const EdgeInsets.all(16),
                    child: switch (_stepIndex) {
                      1 => _buildPartAView(),
                      2 => _buildPartBView(),
                      _ => _buildPartCView(),
                    },
                  ),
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
      _Stage.aListen => (ExamFooterState.listen, '听原音', '请仔细观看/聆听示范音频，感受语音语调', '剩余播放时间'),
      _Stage.aPrep => (ExamFooterState.prep, '准备时间', '请小声练习朗读，熟悉生词与意群停顿', '剩余准备时间'),
      _Stage.aRecord => (ExamFooterState.record, '正在录音', '正式朗读进度（请均匀保持正常音量朗读）', '剩余作答时间'),
      _Stage.bDialogue1 => (ExamFooterState.listen, '听对话', '正在播放情景对话录音（第 1 / 2 遍），请在草稿纸记要点', '剩余播放时间'),
      _Stage.bDialogue2 => (ExamFooterState.listen, '听对话', '正在播放情景对话录音（第 2 / 2 遍），补全关键信息', '剩余播放时间'),
      _Stage.bAskPrep => (ExamFooterState.prep, '准备时间', '三问第 ${_bIndex + 1} 题准备（请组织疑问句语序与时态）', '剩余准备时间'),
      _Stage.bAskRecord => (ExamFooterState.record, '正在录音', '请用英语提出第 ${_bIndex + 1} 个问题', '剩余作答时间'),
      _Stage.bAskReply => (ExamFooterState.listen, '电脑回答', '正在播放电脑对第 ${_bIndex + 1} 题的回答（请记下关键信息）', '剩余播放时间'),
      _Stage.bAnsListen => (ExamFooterState.listen, '盲听提问', '五答第 ${_bIndex + 1} 题：请仔细听电脑提问', '剩余播放时间'),
      _Stage.bAnsPrep => (ExamFooterState.prep, '准备时间', '五答第 ${_bIndex + 1} 题准备（建议用完整句子作答）', '剩余准备时间'),
      _Stage.bAnsRecord => (ExamFooterState.record, '正在录音', '请回答五答第 ${_bIndex + 1} 个问题', '剩余作答时间'),
      _Stage.cListen1 => (ExamFooterState.listen, '听故事', '正在播放故事独白（第 1 / 2 遍），主抓人物与主线', '剩余播放时间'),
      _Stage.cListen2 => (ExamFooterState.listen, '听故事', '正在播放故事独白（第 2 / 2 遍），补全时间原因细节', '剩余播放时间'),
      _Stage.cPrep => (ExamFooterState.prep, '准备时间', '请在草稿纸结合关键词梳理故事复述框架', '剩余准备时间'),
      _Stage.cRecord => (ExamFooterState.record, '正在录音', 'Part C 正式复述（讲完可用 "That\'s all. Thank you!" 收尾）', '剩余作答时间'),
      _Stage.grading => (ExamFooterState.listen, '正在评卷', '正在生成全真诊断报告', '剩余时间'),
    };
  }

  Widget _sectionHeader(String title, String badge, String rightHint) {
    return Container(
      padding: const EdgeInsets.symmetric(horizontal: 18, vertical: 11),
      decoration: BoxDecoration(
        color: Colors.white,
        borderRadius: BorderRadius.circular(8),
        border: Border.all(color: CelstColors.cardBorder),
      ),
      child: Wrap(
        alignment: WrapAlignment.spaceBetween,
        crossAxisAlignment: WrapCrossAlignment.center,
        spacing: 10,
        runSpacing: 6,
        children: [
          Row(
            mainAxisSize: MainAxisSize.min,
            children: [
              Text(title, style: const TextStyle(fontSize: 17.5, fontWeight: FontWeight.w700, color: CelstColors.blueDark)),
              const SizedBox(width: 10),
              Container(
                padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 3),
                decoration: BoxDecoration(
                  color: CelstColors.stepBarBg,
                  borderRadius: BorderRadius.circular(4),
                  border: Border.all(color: const Color(0xFFBFDBFE)),
                ),
                child: Text(badge, style: const TextStyle(fontSize: 11.5, fontWeight: FontWeight.w700, color: CelstColors.blueDark)),
              ),
            ],
          ),
          Text(rightHint, style: const TextStyle(fontSize: 12.5, color: CelstColors.textBody)),
        ],
      ),
    );
  }

  Widget _buildPartAView() {
    final wide = MediaQuery.of(context).size.width >= 940;
    final hasMp3 = paper.audioAssets.containsKey(paper.partA.modelAudio);

    final videoBox = Container(
      height: 280,
      decoration: BoxDecoration(
        color: const Color(0xFF0B1220),
        borderRadius: BorderRadius.circular(8),
        border: Border.all(color: const Color(0xFF1E3A8A), width: 2),
      ),
      child: Stack(
        children: [
          Center(
            child: Column(
              mainAxisAlignment: MainAxisAlignment.center,
              children: [
                Container(
                  width: 76,
                  height: 76,
                  decoration: BoxDecoration(
                    shape: BoxShape.circle,
                    color: const Color(0xFF38BDF8).withValues(alpha: 0.16),
                    border: Border.all(color: const Color(0xFF38BDF8), width: 2),
                  ),
                  child: Icon(
                    _stage == _Stage.aRecord ? Icons.mic : Icons.person,
                    color: const Color(0xFFE0F2FE),
                    size: 40,
                  ),
                ),
                const SizedBox(height: 12),
                Text(
                  paper.partA.speakerHint ?? 'Standard English · 约 135 词/分钟',
                  style: const TextStyle(color: Color(0xFF93C5FD), fontWeight: FontWeight.w600, fontSize: 13),
                ),
                const SizedBox(height: 4),
                Text(
                  hasMp3 ? '已载入题库包示范音频' : '当前为内置示范卷（无外置 MP3）',
                  style: const TextStyle(color: Color(0xFF94A3B8), fontSize: 11.5),
                ),
              ],
            ),
          ),
          Positioned(
            top: 12,
            left: 12,
            child: Container(
              padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 3),
              decoration: BoxDecoration(
                color: Colors.black54,
                borderRadius: BorderRadius.circular(4),
                border: Border.all(color: Colors.white24),
              ),
              child: const Text('原声示范播映区 (16:9)', style: TextStyle(color: Colors.white, fontSize: 11.5)),
            ),
          ),
          if (_stage == _Stage.aRecord)
            Positioned(
              top: 12,
              right: 12,
              child: Container(
                padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 3),
                decoration: BoxDecoration(
                  color: CelstColors.red,
                  borderRadius: BorderRadius.circular(4),
                ),
                child: const Text('● 同步录音中', style: TextStyle(color: Colors.white, fontSize: 11.5, fontWeight: FontWeight.w700)),
              ),
            ),
          if ((paper.partA.highlightSentence ?? '').isNotEmpty)
            Positioned(
              left: 16,
              right: 16,
              bottom: 14,
              child: Container(
                padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 6),
                decoration: BoxDecoration(
                  color: Colors.black.withValues(alpha: 0.7),
                  borderRadius: BorderRadius.circular(5),
                ),
                child: Text(
                  paper.partA.highlightSentence!,
                  textAlign: TextAlign.center,
                  style: const TextStyle(color: Colors.white, fontSize: 13.5, fontWeight: FontWeight.w600),
                ),
              ),
            ),
        ],
      ),
    );

    final guideCard = Container(
      height: wide ? 280 : null,
      padding: const EdgeInsets.all(20),
      decoration: BoxDecoration(
        color: Colors.white,
        borderRadius: BorderRadius.circular(8),
        border: Border.all(color: CelstColors.cardBorder),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        mainAxisAlignment: MainAxisAlignment.spaceBetween,
        children: [
          const Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              Text('当前作答指令与流程', style: TextStyle(fontSize: 15, fontWeight: FontWeight.w700)),
              SizedBox(height: 6),
              Text(
                '本大题采用“听原音 → 60秒准备 → 正式朗读”自动推进机制。听到“嘀”声后再开口朗读。',
                style: TextStyle(fontSize: 12.5, color: CelstColors.textMuted, height: 1.5),
              ),
            ],
          ),
          const SizedBox(height: 10),
          _phaseTile('1. 观看原声示范并熟悉意群停顿', _stage == _Stage.aListen, _stage != _Stage.aListen),
          const SizedBox(height: 8),
          _phaseTile('2. 自由练习准备时间（${paper.partA.prepareSec} 秒）', _stage == _Stage.aPrep, _stage == _Stage.aRecord),
          const SizedBox(height: 8),
          _phaseTile('3. “嘀”声后正式模仿朗读录音', _stage == _Stage.aRecord, false, isRecord: true),
        ],
      ),
    );

    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        _sectionHeader(
          paper.partA.title,
          '卷面 ${paper.partA.fullScore.toInt()} 分',
          '请严格模仿原声的语音、语调、重音与意群停顿',
        ),
        const SizedBox(height: 14),
        if (wide)
          Row(
            children: [
              SizedBox(width: 500, child: videoBox),
              const SizedBox(width: 16),
              Expanded(child: guideCard),
            ],
          )
        else ...[
          videoBox,
          const SizedBox(height: 12),
          guideCard,
        ],
        const SizedBox(height: 14),
        Container(
          padding: const EdgeInsets.all(22),
          decoration: BoxDecoration(
            color: Colors.white,
            borderRadius: BorderRadius.circular(8),
            border: const Border(
              top: BorderSide(color: CelstColors.bluePrimary, width: 3),
              left: BorderSide(color: CelstColors.cardBorder),
              right: BorderSide(color: CelstColors.cardBorder),
              bottom: BorderSide(color: CelstColors.cardBorder),
            ),
          ),
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              Row(
                mainAxisAlignment: MainAxisAlignment.spaceBetween,
                children: [
                  const Text('朗读原文', style: TextStyle(fontSize: 13, fontWeight: FontWeight.w700)),
                  Text(
                    '评测模式：read_chapter（百分制折算 20 分）',
                    style: const TextStyle(fontSize: 12, color: CelstColors.textMuted),
                  ),
                ],
              ),
              const Divider(height: 20),
              _buildHighlightedPassage(paper.partA.text, paper.partA.highlightSentence),
            ],
          ),
        ),
      ],
    );
  }

  Widget _buildHighlightedPassage(String text, String? hl) {
    if (hl == null || hl.isEmpty || !text.contains(hl)) {
      return Text(text, style: const TextStyle(fontSize: 20, height: 1.75, color: CelstColors.textPrimary));
    }
    final idx = text.indexOf(hl);
    return RichText(
      text: TextSpan(
        style: const TextStyle(fontSize: 20, height: 1.75, color: CelstColors.textPrimary),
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

  Widget _phaseTile(String label, bool active, bool done, {bool isRecord = false}) {
    final bg = done
        ? CelstColors.greenBg
        : (active ? (isRecord ? CelstColors.redBg : CelstColors.infoBg) : const Color(0xFFF8FAFC));
    final bd = done
        ? CelstColors.greenBorder
        : (active ? (isRecord ? CelstColors.red : CelstColors.bluePrimary) : const Color(0xFFE2E8F0));
    final fg = done
        ? CelstColors.greenDark
        : (active ? (isRecord ? CelstColors.redDark : CelstColors.blueDark) : CelstColors.textMuted);

    return Container(
      padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 9),
      decoration: BoxDecoration(
        color: bg,
        borderRadius: BorderRadius.circular(6),
        border: Border.all(color: bd, width: active ? 1.5 : 1),
      ),
      child: Row(
        children: [
          Expanded(child: Text(label, style: TextStyle(fontSize: 13, color: fg, fontWeight: active ? FontWeight.w700 : FontWeight.w500))),
          Text(done ? '已完成 ✓' : (active ? '● 正在进行' : '等待中'), style: TextStyle(fontSize: 12, color: fg, fontWeight: FontWeight.w700)),
        ],
      ),
    );
  }

  Widget _buildPartBView() {
    final inDialogue = _stage == _Stage.bDialogue1 || _stage == _Stage.bDialogue2;
    final inAsk = _stage == _Stage.bAskPrep || _stage == _Stage.bAskRecord || _stage == _Stage.bAskReply;
    final inAns = _stage == _Stage.bAnsListen || _stage == _Stage.bAnsPrep || _stage == _Stage.bAnsRecord;

    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        _sectionHeader(
          paper.partB.title,
          '卷面 16 分（三问 6 + 五答 10）',
          '按 2023+ 广东新考纲：取消视频，直接听两遍对话录音',
        ),
        const SizedBox(height: 12),
        Container(
          padding: const EdgeInsets.all(16),
          decoration: BoxDecoration(
            color: CelstColors.infoBg,
            borderRadius: BorderRadius.circular(8),
            border: const Border(
              left: BorderSide(color: CelstColors.blueDark, width: 5),
              top: BorderSide(color: CelstColors.infoBorder),
              right: BorderSide(color: CelstColors.infoBorder),
              bottom: BorderSide(color: CelstColors.infoBorder),
            ),
          ),
          child: Row(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              Expanded(
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    const Text('【情景介绍】', style: TextStyle(fontSize: 14, fontWeight: FontWeight.w700, color: CelstColors.blueDark)),
                    const SizedBox(height: 4),
                    Text(paper.partB.scenarioZh, style: const TextStyle(fontSize: 14.5, height: 1.55, color: CelstColors.textPrimary)),
                  ],
                ),
              ),
              if (paper.partB.vocabHints.isNotEmpty) ...[
                const SizedBox(width: 14),
                Container(
                  padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 8),
                  decoration: BoxDecoration(
                    color: Colors.white,
                    borderRadius: BorderRadius.circular(6),
                    border: Border.all(color: const Color(0xFFBFDBFE)),
                  ),
                  child: Column(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    children: [
                      const Text('生词提示：', style: TextStyle(fontSize: 11.5, fontWeight: FontWeight.w700, color: CelstColors.blueDark)),
                      ...paper.partB.vocabHints.map((v) => Text(v, style: const TextStyle(fontSize: 12, color: CelstColors.textBody))),
                    ],
                  ),
                ),
              ],
            ],
          ),
        ),
        const SizedBox(height: 12),
        Row(
          children: [
            Expanded(child: _subPhasePill('1. 听对话录音（2遍）', inDialogue ? (_stage == _Stage.bDialogue1 ? '第 1 / 2 遍' : '第 2 / 2 遍') : '已完成 ✓', inDialogue, !inDialogue)),
            const SizedBox(width: 10),
            Expanded(child: _subPhasePill('2. 三问 Asking', inAsk ? '第 ${_bIndex + 1} / ${paper.partB.threeQuestions.length} 题' : (inAns ? '已完成 ✓' : '待开始'), inAsk, inAns)),
            const SizedBox(width: 10),
            Expanded(child: _subPhasePill('3. 五答（盲听）', inAns ? '第 ${_bIndex + 1} / ${paper.partB.fiveAnswers.length} 题' : '0 / ${paper.partB.fiveAnswers.length}', inAns, false)),
          ],
        ),
        const SizedBox(height: 14),
        if (inDialogue)
          Container(
            padding: const EdgeInsets.all(36),
            decoration: BoxDecoration(
              color: Colors.white,
              borderRadius: BorderRadius.circular(8),
              border: Border.all(color: CelstColors.cardBorder),
            ),
            child: Column(
              children: [
                const Icon(Icons.headphones, size: 54, color: CelstColors.bluePrimary),
                const SizedBox(height: 12),
                Text(
                  _stage == _Stage.bDialogue1 ? '正在播放对话录音（第 1 / 2 遍）' : '正在播放对话录音（第 2 / 2 遍）',
                  style: const TextStyle(fontSize: 18, fontWeight: FontWeight.w700, color: CelstColors.blueDark),
                ),
                const SizedBox(height: 6),
                const Text('请仔细听对话内容并在草稿纸记录时间、地点、数字与原因等要点', style: TextStyle(fontSize: 13.5, color: CelstColors.textMuted)),
              ],
            ),
          )
        else if (inAsk)
          Container(
            padding: const EdgeInsets.all(20),
            decoration: BoxDecoration(
              color: Colors.white,
              borderRadius: BorderRadius.circular(8),
              border: Border.all(color: CelstColors.cardBorder),
            ),
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.stretch,
              children: [
                const Text('三问 · 请根据中文提示用正确的英语疑问句提问', style: TextStyle(fontSize: 15, fontWeight: FontWeight.w700)),
                const SizedBox(height: 12),
                ...List.generate(paper.partB.threeQuestions.length, (i) {
                  final q = paper.partB.threeQuestions[i];
                  final done = i < _bIndex;
                  final active = i == _bIndex;
                  final stateTxt = done
                      ? '已完成'
                      : (!active
                          ? '等待中'
                          : (_stage == _Stage.bAskPrep
                              ? '● 准备中'
                              : (_stage == _Stage.bAskRecord ? '● 提问录音中' : '● 播放电脑回答')));
                  return Container(
                    margin: const EdgeInsets.only(bottom: 10),
                    padding: const EdgeInsets.all(14),
                    decoration: BoxDecoration(
                      color: done ? CelstColors.greenBg : (active ? CelstColors.infoBg : const Color(0xFFF8FAFC)),
                      borderRadius: BorderRadius.circular(8),
                      border: Border.all(
                        color: done ? CelstColors.greenBorder : (active ? CelstColors.bluePrimary : const Color(0xFFDCE5F0)),
                        width: active ? 2 : 1,
                      ),
                    ),
                    child: Row(
                      children: [
                        CircleAvatar(
                          radius: 15,
                          backgroundColor: done ? CelstColors.green : (active ? CelstColors.bluePrimary : const Color(0xFFCBD5E1)),
                          child: done
                              ? const Icon(Icons.check, size: 16, color: Colors.white)
                              : Text('${i + 1}', style: const TextStyle(color: Colors.white, fontWeight: FontWeight.bold)),
                        ),
                        const SizedBox(width: 12),
                        Expanded(
                          child: Text(
                            '${i + 1}. ${q.promptZh}',
                            style: TextStyle(
                              fontSize: 16.5,
                              fontWeight: FontWeight.w700,
                              color: active ? CelstColors.blueDark : CelstColors.textPrimary,
                            ),
                          ),
                        ),
                        Text(
                          stateTxt,
                          style: TextStyle(
                            fontSize: 12.5,
                            fontWeight: FontWeight.w700,
                            color: done ? CelstColors.greenDark : (active ? CelstColors.orangeDark : CelstColors.textMuted),
                          ),
                        ),
                      ],
                    ),
                  );
                }),
              ],
            ),
          )
        else
          Container(
            padding: const EdgeInsets.all(28),
            decoration: BoxDecoration(
              color: Colors.white,
              borderRadius: BorderRadius.circular(8),
              border: Border.all(color: CelstColors.cardBorder),
            ),
            child: Column(
              children: [
                const Text('五答 · 严格还原真考盲听（屏幕不显示电脑问句文字）', style: TextStyle(fontSize: 16, fontWeight: FontWeight.w700, color: CelstColors.blueDark)),
                const SizedBox(height: 16),
                Row(
                  mainAxisAlignment: MainAxisAlignment.center,
                  children: List.generate(paper.partB.fiveAnswers.length, (i) {
                    final done = i < _bIndex;
                    final active = i == _bIndex;
                    return Container(
                      width: 38,
                      height: 38,
                      margin: const EdgeInsets.symmetric(horizontal: 8),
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
                          ? const Icon(Icons.check, color: Colors.white, size: 18)
                          : Text('${i + 1}', style: TextStyle(fontWeight: FontWeight.bold, color: active ? Colors.white : CelstColors.textMuted)),
                    );
                  }),
                ),
                const SizedBox(height: 20),
                Icon(
                  _stage == _Stage.bAnsRecord ? Icons.mic : Icons.headphones,
                  size: 48,
                  color: _stage == _Stage.bAnsRecord ? CelstColors.red : CelstColors.bluePrimary,
                ),
                const SizedBox(height: 10),
                Text(
                  _stage == _Stage.bAnsListen
                      ? '第 ${_bIndex + 1} 题：正在播放电脑提问...'
                      : (_stage == _Stage.bAnsPrep ? '第 ${_bIndex + 1} 题：请思考并用完整句子准备作答' : '第 ${_bIndex + 1} 题：请对着麦克风正式作答'),
                  style: const TextStyle(fontSize: 17, fontWeight: FontWeight.w700),
                ),
              ],
            ),
          ),
      ],
    );
  }

  Widget _subPhasePill(String label, String status, bool active, bool done) {
    final bg = active ? CelstColors.bluePrimary : (done ? CelstColors.greenBg : Colors.white);
    final bd = active ? CelstColors.blueDark : (done ? CelstColors.greenBorder : CelstColors.cardBorder);
    final fg = active ? Colors.white : (done ? CelstColors.greenDark : CelstColors.textMuted);
    return Container(
      padding: const EdgeInsets.symmetric(horizontal: 14, vertical: 10),
      decoration: BoxDecoration(color: bg, borderRadius: BorderRadius.circular(6), border: Border.all(color: bd)),
      child: Row(
        children: [
          Expanded(child: Text(label, overflow: TextOverflow.ellipsis, style: TextStyle(fontSize: 12.5, fontWeight: FontWeight.w700, color: fg))),
          Text(status, style: TextStyle(fontSize: 12, fontWeight: FontWeight.w700, color: fg)),
        ],
      ),
    );
  }

  Widget _buildPartCView() {
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        _sectionHeader(
          paper.partC.title,
          '卷面 ${paper.partC.fullScore.toInt()} 分（全卷分值最高）',
          '梗概与关键词全程常驻屏幕，请用自己的话完整复述故事要点',
        ),
        const SizedBox(height: 14),
        Container(
          padding: const EdgeInsets.all(18),
          decoration: BoxDecoration(
            color: CelstColors.infoBg,
            borderRadius: BorderRadius.circular(8),
            border: const Border(
              left: BorderSide(color: CelstColors.blueDark, width: 5),
              top: BorderSide(color: CelstColors.infoBorder),
              right: BorderSide(color: CelstColors.infoBorder),
              bottom: BorderSide(color: CelstColors.infoBorder),
            ),
          ),
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              const Row(
                mainAxisAlignment: MainAxisAlignment.spaceBetween,
                children: [
                  Text('【故事梗概】', style: TextStyle(fontSize: 15, fontWeight: FontWeight.w700, color: CelstColors.blueDark)),
                  Text('常驻提示 · 复述全程可见', style: TextStyle(fontSize: 12, fontWeight: FontWeight.w600, color: CelstColors.bluePrimary)),
                ],
              ),
              const SizedBox(height: 8),
              Text(paper.partC.storyHintZh, style: const TextStyle(fontSize: 16.5, height: 1.65, color: CelstColors.textPrimary)),
            ],
          ),
        ),
        const SizedBox(height: 14),
        Container(
          padding: const EdgeInsets.all(18),
          decoration: BoxDecoration(
            color: Colors.white,
            borderRadius: BorderRadius.circular(8),
            border: Border.all(color: CelstColors.cardBorder),
          ),
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              Text('【关键词提示】（复述时请尽量覆盖下列 ${paper.partC.keywords.length} 个词汇）', style: const TextStyle(fontSize: 15, fontWeight: FontWeight.w700)),
              const SizedBox(height: 12),
              Wrap(
                spacing: 12,
                runSpacing: 12,
                children: paper.partC.keywords
                    .map(
                      (k) => Container(
                        width: 196,
                        padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 12),
                        decoration: BoxDecoration(
                          color: const Color(0xFFF8FAFC),
                          borderRadius: BorderRadius.circular(8),
                          border: Border.all(color: const Color(0xFFBFDBFE), width: 1.3),
                        ),
                        child: Column(
                          children: [
                            Text(k.en, textAlign: TextAlign.center, style: const TextStyle(fontSize: 17, fontWeight: FontWeight.w700, color: CelstColors.blueDark)),
                            if (k.zh.isNotEmpty) ...[
                              const SizedBox(height: 3),
                              Text(k.zh, style: const TextStyle(fontSize: 12.5, color: CelstColors.textMuted)),
                            ],
                          ],
                        ),
                      ),
                    )
                    .toList(),
              ),
            ],
          ),
        ),
        const SizedBox(height: 14),
        Container(
          padding: const EdgeInsets.all(18),
          decoration: BoxDecoration(
            color: Colors.white,
            borderRadius: BorderRadius.circular(8),
            border: Border.all(color: CelstColors.cardBorder),
          ),
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              const Text('当前环节进度', style: TextStyle(fontSize: 15, fontWeight: FontWeight.w700)),
              const SizedBox(height: 12),
              _phaseTile('1. 听故事独白第 1 遍（抓主线）', _stage == _Stage.cListen1, _stage != _Stage.cListen1),
              const SizedBox(height: 8),
              _phaseTile('2. 听故事独白第 2 遍（补细节）', _stage == _Stage.cListen2, _stage == _Stage.cPrep || _stage == _Stage.cRecord),
              const SizedBox(height: 8),
              _phaseTile('3. 准备时间（${paper.partC.prepareSec} 秒）', _stage == _Stage.cPrep, _stage == _Stage.cRecord),
              const SizedBox(height: 8),
              _phaseTile('4. 正式复述录音（${paper.partC.recordSec} 秒）', _stage == _Stage.cRecord, false, isRecord: true),
            ],
          ),
        ),
      ],
    );
  }

  Widget _buildGradingView() {
    return Center(
      child: Container(
        width: 420,
        padding: const EdgeInsets.all(32),
        decoration: BoxDecoration(
          color: Colors.white,
          borderRadius: BorderRadius.circular(10),
          border: Border.all(color: CelstColors.cardBorder),
        ),
        child: Column(
          mainAxisSize: MainAxisSize.min,
          children: [
            const CircularProgressIndicator(color: CelstColors.bluePrimary),
            const SizedBox(height: 18),
            const Text('正在评卷并生成诊断成绩单', style: TextStyle(fontSize: 18, fontWeight: FontWeight.w700, color: CelstColors.blueDark)),
            const SizedBox(height: 8),
            Text(_gradingHint, textAlign: TextAlign.center, style: const TextStyle(fontSize: 13.5, color: CelstColors.textMuted)),
            const SizedBox(height: 14),
            TextButton(onPressed: widget.onExit, child: const Text('取消并返回首页')),
          ],
        ),
      ),
    );
  }
}
