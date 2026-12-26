import 'dart:typed_data';

import 'package:flutter/material.dart';

import '../../core/audio/boosted_audio_player.dart';
import '../../core/audio/pcm_wav_utils.dart';
import '../../core/models/celst_paper.dart';
import '../../core/models/exam_result.dart';
import '../../core/xfyun/celst_evaluator.dart';
import '../theme/celst_theme.dart';
import '../widgets/back_navigation_guard.dart';
import '../widgets/exam_chrome.dart';

/// Screen 5: Responsive, overflow-proof score report screen with per-item re-upload retry.
class ScoreReportScreen extends StatefulWidget {
  final CelstPaper paper;
  final ExamRecord record;
  final double volume;
  final CelstEvaluator? evaluator;
  final ValueChanged<ExamRecord>? onRecordUpdated;
  final VoidCallback onRetry;
  final VoidCallback onHome;

  const ScoreReportScreen({
    super.key,
    required this.paper,
    required this.record,
    required this.volume,
    this.evaluator,
    this.onRecordUpdated,
    required this.onRetry,
    required this.onHome,
  });

  @override
  State<ScoreReportScreen> createState() => _ScoreReportScreenState();
}

class _ScoreReportScreenState extends State<ScoreReportScreen> {
  final BoostedAudioPlayer _player = BoostedAudioPlayer();
  int _tabIndex = 0;
  double _volume = 1.0;
  WordEvalResult? _selectedWord;
  String? _toast;
  bool _retrying = false;
  bool _exiting = false;

  Future<void> _retryPartA() async {
    final ev = widget.evaluator;
    final bundle = widget.record.recordingBundle;
    if (ev == null || bundle == null || _retrying) return;
    setState(() {
      _retrying = true;
      _toast = '正在重新上传 Part A 评分...';
    });
    final res = await ev.evaluatePartA(
      partA: widget.paper.partA,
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

  WordEvalResult? _pickDefaultWord(List<WordEvalResult> words) {
    final badWords = words.where((w) => w.isBad || w.isWarning);
    if (badWords.isNotEmpty) return badWords.first;
    if (words.isNotEmpty) return words.first;
    return null;
  }

  @override
  void initState() {
    super.initState();
    _volume = widget.volume;
    _selectedWord = _pickDefaultWord(widget.record.partA.words);
  }

  @override
  void didUpdateWidget(covariant ScoreReportScreen oldWidget) {
    super.didUpdateWidget(oldWidget);
    if (!identical(oldWidget.record.partA.words, widget.record.partA.words)) {
      if (_selectedWord == null || !widget.record.partA.words.contains(_selectedWord)) {
        _selectedWord = _pickDefaultWord(widget.record.partA.words);
      }
    }
  }

  @override
  void dispose() {
    _player.dispose();
    super.dispose();
  }

  Future<void> _playBytes(Uint8List? bytes, String mime, String label) async {
    if (bytes == null || bytes.length <= 44) {
      if (mounted) setState(() => _toast = '$label：暂无可回放音频');
      return;
    }
    try {
      await _player.setVolume(_volume);
      if (!mounted) return;
      await _player.playBytes(bytes, mimeType: mime);
      if (!mounted) return;
      setState(() => _toast = '正在播放：$label');
    } catch (e) {
      if (!mounted) return;
      setState(() => _toast = '播放失败：$e');
    }
  }

  Future<void> _playSelectedWordSlice(WordEvalResult w) async {
    final fullWav = widget.record.partA.recordingWav;
    if (fullWav == null || fullWav.length <= 44) {
      setState(() => _toast = '当前没有可切片的录音数据');
      return;
    }
    if (w.endPosFrames <= w.begPosFrames) {
      setState(() => _toast = '该单词暂无有效时间片段，可点击下方「我的录音」整段回放');
      return;
    }
    final slice = sliceWavBy10msFrames(
      fullWav,
      w.begPosFrames,
      w.endPosFrames,
      padFrames: 12,
    );
    await _playBytes(slice, 'audio/wav', '单词 "${w.word}" 片段');
  }

  Future<void> _exitToHome() async {
    if (!mounted || _exiting) return;
    _exiting = true;
    try {
      await _player.stop();
    } catch (_) {}
    if (!mounted) return;
    widget.onHome();
  }

  @override
  Widget build(BuildContext context) {
    final desktop = isDesktopLandscape(context);
    final compact = !desktop;
    final rec = widget.record;

    return BackNavigationGuard(
      onBackRequested: _exitToHome,
      child: Scaffold(
        body: Column(
          children: [
            CelstTopBar(
              title: '模考诊断成绩单',
              activePart: 4,
              volume: _volume,
              showExit: true,
              onExit: _exitToHome,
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
                      constraints: const BoxConstraints(maxWidth: kDesktopMaxWidth),
                      child: Column(
                        crossAxisAlignment: CrossAxisAlignment.stretch,
                        children: [
                          _buildHeroBanner(rec, compact),
                          const SizedBox(height: 12),
                          _buildTabs(compact),
                          const SizedBox(height: 10),
                          if (_toast != null)
                            Padding(
                              padding: const EdgeInsets.only(bottom: 8),
                              child: Text(
                                _toast!,
                                style: const TextStyle(fontSize: 12, fontWeight: FontWeight.w600, color: CelstColors.blueDark),
                              ),
                            ),
                          switch (_tabIndex) {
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
            _buildCompareFooter(compact),
          ],
        ),
      ),
    );
  }

  Widget _buildHeroBanner(ExamRecord rec, bool compact) {
    final scoreBadge = Container(
      padding: EdgeInsets.symmetric(horizontal: compact ? 14 : 22, vertical: compact ? 8 : 12),
      decoration: BoxDecoration(
        color: Colors.white.withValues(alpha: 0.16),
        borderRadius: BorderRadius.circular(8),
        border: Border.all(color: Colors.white.withValues(alpha: 0.4)),
      ),
      child: Column(
        children: [
          const Text('折算高考分', style: TextStyle(color: Color(0xFFE0F2FE), fontSize: 11.5)),
          Text(
            '${rec.gaokaoScore20} / 20',
            style: TextStyle(color: Colors.white, fontSize: compact ? 26 : 32, fontWeight: FontWeight.w800),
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
          style: TextStyle(color: Colors.white, fontSize: compact ? 14.5 : 18.5, fontWeight: FontWeight.w700),
        ),
        const SizedBox(height: 5),
        Text(
          '卷面 ${rec.rawTotal60.toStringAsFixed(1)} / 60',
          style: const TextStyle(color: Color(0xFFE0F2FE), fontSize: 12.5),
        ),
      ],
    );

    return Container(
      padding: EdgeInsets.all(compact ? 14 : 24),
      decoration: BoxDecoration(
        gradient: const LinearGradient(
          colors: [Color(0xFF134E9B), CelstColors.bluePrimary, CelstColors.blueLight],
        ),
        borderRadius: BorderRadius.circular(10),
      ),
      child: compact
          ? Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Row(
                  children: [
                    scoreBadge,
                    const SizedBox(width: 14),
                    Expanded(child: titleBlock),
                  ],
                ),
                const SizedBox(height: 12),
                Row(
                  children: [
                    Expanded(child: _miniScoreCard('Part A', rec.partA.score20.toStringAsFixed(1), '/20')),
                    const SizedBox(width: 8),
                    Expanded(child: _miniScoreCard('Part B', rec.partBScore16.toStringAsFixed(1), '/16')),
                    const SizedBox(width: 8),
                    Expanded(child: _miniScoreCard('Part C', rec.partC.score.toStringAsFixed(1), '/24')),
                  ],
                ),
              ],
            )
          : Row(
              children: [
                scoreBadge,
                const SizedBox(width: 22),
                Expanded(child: titleBlock),
                const SizedBox(width: 20),
                SizedBox(width: 106, child: _miniScoreCard('Part A', rec.partA.score20.toStringAsFixed(1), '/20')),
                const SizedBox(width: 10),
                SizedBox(width: 106, child: _miniScoreCard('Part B', rec.partBScore16.toStringAsFixed(1), '/16')),
                const SizedBox(width: 10),
                SizedBox(width: 106, child: _miniScoreCard('Part C', rec.partC.score.toStringAsFixed(1), '/24')),
              ],
            ),
    );
  }

  Widget _miniScoreCard(String label, String val, String den) {
    return Container(
      padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 8),
      decoration: BoxDecoration(
        color: Colors.white.withValues(alpha: 0.16),
        borderRadius: BorderRadius.circular(7),
        border: Border.all(color: Colors.white.withValues(alpha: 0.28)),
      ),
      child: Column(
        children: [
          Text(label, style: const TextStyle(color: Color(0xFFE0F2FE), fontSize: 11.5)),
          const SizedBox(height: 2),
          Text(
            '$val$den',
            style: const TextStyle(color: Colors.white, fontSize: 15.5, fontWeight: FontWeight.w700),
          ),
        ],
      ),
    );
  }

  Widget _buildTabs(bool compact) {
    final labels = compact ? ['Part A', 'Part B', 'Part C'] : ['Part A 模仿朗读', 'Part B 角色扮演', 'Part C 故事复述'];
    return Row(
      children: List.generate(labels.length, (i) {
        final active = _tabIndex == i;
        return Expanded(
          child: Padding(
            padding: EdgeInsets.only(right: i < 2 ? 6 : 0),
            child: InkWell(
              onTap: () => setState(() => _tabIndex = i),
              borderRadius: BorderRadius.circular(6),
              child: Container(
                padding: const EdgeInsets.symmetric(vertical: 9),
                alignment: Alignment.center,
                decoration: BoxDecoration(
                  color: active ? CelstColors.bluePrimary : Colors.white,
                  borderRadius: BorderRadius.circular(6),
                  border: Border.all(color: active ? CelstColors.blueDark : CelstColors.cardBorder),
                ),
                child: Text(
                  labels[i],
                  style: TextStyle(
                    fontSize: 13,
                    fontWeight: FontWeight.w700,
                    color: active ? Colors.white : CelstColors.textBody,
                  ),
                ),
              ),
            ),
          ),
        );
      }),
    );
  }

  Widget _buildPartATab(bool compact) {
    final pa = widget.record.partA;
    final wide = isDesktopLandscape(context);

    return Container(
      padding: EdgeInsets.all(compact ? 14 : 18),
      decoration: BoxDecoration(
        color: Colors.white,
        borderRadius: BorderRadius.circular(8),
        border: Border.all(color: CelstColors.cardBorder),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          if (pa.isRejected || pa.exceptInfo != 0 || pa.hasError)
            Container(
              margin: const EdgeInsets.only(bottom: 10),
              padding: const EdgeInsets.all(10),
              decoration: BoxDecoration(
                color: CelstColors.redBg,
                borderRadius: BorderRadius.circular(6),
                border: Border.all(color: CelstColors.redBorder),
              ),
              child: Row(
                children: [
                  Expanded(
                    child: Text(pa.statusNote, style: const TextStyle(color: CelstColors.redDark, fontWeight: FontWeight.w700, fontSize: 12.5)),
                  ),
                  if ((pa.hasError || pa.exceptInfo != 0) &&
                      widget.evaluator != null &&
                      widget.record.recordingBundle != null)
                    TextButton(
                      onPressed: _retrying ? null : _retryPartA,
                      child: const Text('重新评分'),
                    ),
                ],
              ),
            ),
          Row(
            children: [
              Expanded(child: _dimBar('准确度', pa.accuracy, CelstColors.bluePrimary)),
              const SizedBox(width: 10),
              Expanded(child: _dimBar('流利度', pa.fluency, CelstColors.green)),
              const SizedBox(width: 10),
              Expanded(child: _dimBar('完整度', pa.integrity, CelstColors.amber)),
            ],
          ),
          const SizedBox(height: 14),
          const Wrap(
            spacing: 10,
            runSpacing: 4,
            children: [
              _LegendDot(color: CelstColors.green, label: '优秀 (85+)'),
              _LegendDot(color: CelstColors.amber, label: '一般 (60-84)'),
              _LegendDot(color: CelstColors.red, label: '待纠音 (<60)'),
              _LegendDot(color: CelstColors.textSubtle, label: '漏读'),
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
    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        Text(
          '$label ${score.toStringAsFixed(0)}',
          maxLines: 1,
          overflow: TextOverflow.ellipsis,
          style: TextStyle(fontSize: 12, fontWeight: FontWeight.w700, color: color),
        ),
        const SizedBox(height: 4),
        ClipRRect(
          borderRadius: BorderRadius.circular(999),
          child: LinearProgressIndicator(
            value: (score / 100).clamp(0.0, 1.0),
            minHeight: 7,
            backgroundColor: const Color(0xFFE2E8F0),
            valueColor: AlwaysStoppedAnimation<Color>(color),
          ),
        ),
      ],
    );
  }

  Widget _buildWordChips(List<WordEvalResult> words) {
    if (words.isEmpty) {
      return Container(
        padding: const EdgeInsets.all(14),
        decoration: BoxDecoration(
          color: const Color(0xFFF8FAFC),
          borderRadius: BorderRadius.circular(8),
          border: Border.all(color: const Color(0xFFDCE5F0)),
        ),
        child: const Text(
          '暂无逐词评测结果，可点击下方「我的录音」确认录音正常后重新评分',
          style: TextStyle(fontSize: 13, color: CelstColors.textMuted, height: 1.5),
        ),
      );
    }
    return Container(
      padding: const EdgeInsets.all(12),
      decoration: BoxDecoration(
        color: Colors.white,
        borderRadius: BorderRadius.circular(8),
        border: Border.all(color: const Color(0xFFDCE5F0)),
      ),
      child: Wrap(
        spacing: 6,
        runSpacing: 8,
        children: words.map((w) {
          final isSel = _selectedWord == w;
          final fg = w.isMissed
              ? CelstColors.textSubtle
              : (w.isBad ? CelstColors.red : (w.isWarning ? const Color(0xFFB45309) : CelstColors.greenDark));
          final bg = w.isMissed
              ? const Color(0xFFF1F5F9)
              : (w.isBad ? CelstColors.redBg : (w.isWarning ? const Color(0xFFFFFBEB) : Colors.transparent));
          return InkWell(
            onTap: () => setState(() => _selectedWord = w),
            borderRadius: BorderRadius.circular(4),
            child: Container(
              padding: const EdgeInsets.symmetric(horizontal: 4, vertical: 2),
              decoration: BoxDecoration(
                color: bg,
                borderRadius: BorderRadius.circular(4),
                border: isSel ? Border.all(color: fg, width: 1.5) : null,
              ),
              child: Text(
                w.word,
                style: TextStyle(
                  fontSize: 16.5,
                  color: fg,
                  fontWeight: (w.isBad || w.isWarning) ? FontWeight.w700 : FontWeight.w500,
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
    final w = _selectedWord;
    if (w == null) return const SizedBox.shrink();
    return Container(
      padding: const EdgeInsets.all(14),
      decoration: BoxDecoration(
        color: const Color(0xFFF8FAFC),
        borderRadius: BorderRadius.circular(8),
        border: Border.all(color: w.isBad ? const Color(0xFFFCA5A5) : CelstColors.cardBorder),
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
                    color: w.isBad ? CelstColors.red : CelstColors.blueDark,
                  ),
                ),
              ),
              Text(
                w.isMissed ? '漏读' : '${w.score.toStringAsFixed(0)} 分',
                style: TextStyle(
                  fontSize: 12.5,
                  fontWeight: FontWeight.w700,
                  color: w.isBad ? CelstColors.red : CelstColors.greenDark,
                ),
              ),
            ],
          ),
          if (w.ipaHint.isNotEmpty) ...[
            const SizedBox(height: 6),
            Text('读音提示：${w.ipaHint}', style: const TextStyle(fontSize: 12.5, fontWeight: FontWeight.w600)),
          ],
          const SizedBox(height: 6),
          Text(
            w.phonemeNote.isNotEmpty ? w.phonemeNote : '发音正常',
            style: const TextStyle(fontSize: 12, height: 1.45, color: CelstColors.textBody),
          ),
          const SizedBox(height: 10),
          ElevatedButton.icon(
            onPressed: w.isMissed ? null : () => _playSelectedWordSlice(w),
            style: ElevatedButton.styleFrom(backgroundColor: CelstColors.red, foregroundColor: Colors.white),
            icon: const Icon(Icons.play_arrow, size: 17),
            label: Text('回放片段 (${(w.begPosFrames / 100).toStringAsFixed(1)}s)', style: const TextStyle(fontSize: 12.5)),
          ),
        ],
      ),
    );
  }

  Widget _buildPartBTab() {
    final qs = widget.record.partBQuestions;
    if (qs.isEmpty) {
      return const Card(child: Padding(padding: EdgeInsets.all(20), child: Text('暂无 Part B 作答记录')));
    }
    return Column(children: qs.map(_openQuestionCard).toList());
  }

  Widget _buildPartCTab() => _openQuestionCard(widget.record.partC);

  Widget _openQuestionCard(OpenQuestionResult q) {
    return Container(
      margin: const EdgeInsets.only(bottom: 10),
      padding: const EdgeInsets.all(14),
      decoration: BoxDecoration(
        color: Colors.white,
        borderRadius: BorderRadius.circular(8),
        border: Border.all(color: CelstColors.cardBorder),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Row(
            children: [
              Expanded(
                child: Text(q.label, style: const TextStyle(fontSize: 14.5, fontWeight: FontWeight.w700, color: CelstColors.blueDark)),
              ),
              Text(
                '${q.score.toStringAsFixed(1)} / ${q.fullScore.toStringAsFixed(1)}',
                style: const TextStyle(fontSize: 13, fontWeight: FontWeight.w700, color: CelstColors.blueDark),
              ),
            ],
          ),
          const SizedBox(height: 5),
          Text('题目：${q.prompt}', style: const TextStyle(fontSize: 12.5, color: CelstColors.textBody)),
          const SizedBox(height: 6),
          Container(
            width: double.infinity,
            padding: const EdgeInsets.all(8),
            decoration: BoxDecoration(
              color: const Color(0xFFF8FAFC),
              borderRadius: BorderRadius.circular(6),
            ),
            child: Text('转写：${q.transcript.isEmpty ? "（未检测到朗读或有效语音）" : q.transcript}', style: const TextStyle(fontSize: 12.5)),
          ),
          if (q.keyPointsHit.isNotEmpty || q.keyPointsMissed.isNotEmpty) ...[
            const SizedBox(height: 6),
            Wrap(
              spacing: 6,
              runSpacing: 4,
              children: [
                ...q.keyPointsHit.map((kp) => Container(
                      padding: const EdgeInsets.symmetric(horizontal: 7, vertical: 3),
                      decoration: BoxDecoration(color: CelstColors.greenBg, borderRadius: BorderRadius.circular(4), border: Border.all(color: CelstColors.greenBorder)),
                      child: Text('已命中: $kp', style: const TextStyle(fontSize: 11, color: CelstColors.greenDark)),
                    )),
                ...q.keyPointsMissed.map((kp) => Container(
                      padding: const EdgeInsets.symmetric(horizontal: 7, vertical: 3),
                      decoration: BoxDecoration(color: CelstColors.redBg, borderRadius: BorderRadius.circular(4), border: Border.all(color: CelstColors.redBorder)),
                      child: Text('遗漏: $kp', style: const TextStyle(fontSize: 11, color: CelstColors.redDark)),
                    )),
              ],
            ),
          ],
          if (q.referenceAnswer.isNotEmpty) ...[
            const SizedBox(height: 6),
            Text('参考：${q.referenceAnswer}', style: const TextStyle(fontSize: 12, color: CelstColors.greenDark, fontWeight: FontWeight.w600)),
          ],
          if (q.feedback.trim().isNotEmpty && (q.hasError || !q.isDemoScore)) ...[
            const SizedBox(height: 6),
            Builder(builder: (_) {
              final isWarn =
                  q.hasError || (q.transcript.trim().isEmpty && q.score == 0);
              return Container(
                width: double.infinity,
                padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 6),
                decoration: BoxDecoration(
                  color: isWarn ? CelstColors.redBg : CelstColors.infoBg,
                  borderRadius: BorderRadius.circular(6),
                  border: Border.all(
                    color: isWarn ? CelstColors.redBorder : CelstColors.infoBorder,
                  ),
                ),
                child: Text(
                  isWarn ? q.feedback : '点评：${q.feedback}',
                  style: TextStyle(
                    fontSize: 12,
                    height: 1.4,
                    color: isWarn ? CelstColors.redDark : CelstColors.blueDark,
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
                onPressed: () => _playBytes(q.recordingWav, 'audio/wav', '${q.label} 录音'),
                icon: const Icon(Icons.play_arrow, size: 16),
                label: const Text('回放录音', style: TextStyle(fontSize: 12)),
              ),
              if (widget.evaluator != null && widget.record.recordingBundle != null)
                OutlinedButton.icon(
                  onPressed: _retrying ? null : () => _retryOpenItem(q),
                  icon: const Icon(Icons.refresh, size: 16),
                  label: Text(q.hasError ? '重新上传评分' : '重评此题', style: const TextStyle(fontSize: 12)),
                ),
            ],
          ),
        ],
      ),
    );
  }

  Future<void> _playModelAudio() async {
    final modelBytes = widget.paper.audioAssets[widget.paper.partA.modelAudio];
    if (modelBytes == null || modelBytes.length <= 44) {
      setState(() {
        _toast = widget.paper.hasPartAVideo
            ? '真题 Part A 原音为在线视频流，可点「重考」重新观看原声视频'
            : '标准原音：暂无可回放音频';
      });
      return;
    }
    await _playBytes(modelBytes, 'audio/mpeg', '标准原音');
  }

  Widget _buildCompareFooter(bool compact) {
    return Container(
      width: double.infinity,
      decoration: const BoxDecoration(
        color: Colors.white,
        border: Border(top: BorderSide(color: CelstColors.stepBarBorder, width: 1.5)),
      ),
      child: SafeArea(
        top: false,
        child: Padding(
          padding: EdgeInsets.symmetric(horizontal: compact ? 12 : 24, vertical: 12),
          child: compact
              ? Wrap(
                  spacing: 8,
                  runSpacing: 8,
                  alignment: WrapAlignment.spaceBetween,
                  crossAxisAlignment: WrapCrossAlignment.center,
                  children: [
                    Wrap(
                      spacing: 8,
                      runSpacing: 8,
                      children: [
                        ElevatedButton.icon(
                          onPressed: () => _playBytes(widget.record.partA.recordingWav, 'audio/wav', '我的整段录音'),
                          style: ElevatedButton.styleFrom(backgroundColor: CelstColors.bluePrimary, foregroundColor: Colors.white),
                          icon: const Icon(Icons.play_arrow, size: 18),
                          label: const Text('我的录音', style: TextStyle(fontSize: 13)),
                        ),
                        OutlinedButton.icon(
                          onPressed: _playModelAudio,
                          icon: const Icon(Icons.volume_up, size: 17),
                          label: const Text('原音', style: TextStyle(fontSize: 13)),
                        ),
                      ],
                    ),
                    Wrap(
                      spacing: 8,
                      children: [
                        OutlinedButton(onPressed: widget.onRetry, child: const Text('重考', style: TextStyle(fontSize: 13))),
                        OutlinedButton(onPressed: _exitToHome, child: const Text('首页', style: TextStyle(fontSize: 13))),
                      ],
                    ),
                  ],
                )
              : Center(
                  child: ConstrainedBox(
                    constraints: const BoxConstraints(maxWidth: kDesktopMaxWidth),
                    child: Row(
                      mainAxisAlignment: MainAxisAlignment.spaceBetween,
                      children: [
                        Row(
                          children: [
                            ElevatedButton.icon(
                              onPressed: () => _playBytes(widget.record.partA.recordingWav, 'audio/wav', '我的整段录音'),
                              style: ElevatedButton.styleFrom(backgroundColor: CelstColors.bluePrimary, foregroundColor: Colors.white),
                              icon: const Icon(Icons.play_arrow, size: 18),
                              label: const Text('播放我的整段录音', style: TextStyle(fontSize: 13.5)),
                            ),
                            const SizedBox(width: 10),
                            OutlinedButton.icon(
                              onPressed: _playModelAudio,
                              icon: const Icon(Icons.volume_up, size: 17),
                              label: const Text('标准原音对比', style: TextStyle(fontSize: 13.5)),
                            ),
                          ],
                        ),
                        Row(
                          children: [
                            OutlinedButton(onPressed: widget.onRetry, child: const Text('重考', style: TextStyle(fontSize: 13.5))),
                            const SizedBox(width: 10),
                            OutlinedButton(onPressed: _exitToHome, child: const Text('首页', style: TextStyle(fontSize: 13.5))),
                          ],
                        ),
                      ],
                    ),
                  ),
                ),
        ),
      ),
    );
  }
}

class _LegendDot extends StatelessWidget {
  final Color color;
  final String label;
  const _LegendDot({required this.color, required this.label});

  @override
  Widget build(BuildContext context) {
    return Row(
      mainAxisSize: MainAxisSize.min,
      children: [
        Container(width: 9, height: 9, decoration: BoxDecoration(color: color, borderRadius: BorderRadius.circular(2))),
        const SizedBox(width: 4),
        Text(label, style: const TextStyle(fontSize: 11.5, fontWeight: FontWeight.w600, color: CelstColors.textBody)),
      ],
    );
  }
}
