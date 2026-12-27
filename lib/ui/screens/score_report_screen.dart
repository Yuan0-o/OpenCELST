import 'dart:math' as math;
import 'dart:typed_data';

import 'package:flutter/material.dart';

import '../../core/audio/boosted_audio_player.dart';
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
    _tabIndex = switch (widget.record.section) {
      ExamSection.partB => 1,
      ExamSection.partC => 2,
      _ => 0,
    };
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
    final isSection = rec.isSectionTraining;

    return BackNavigationGuard(
      onBackRequested: _exitToHome,
      child: Scaffold(
        body: Column(
          children: [
            CelstTopBar(
              title: isSection ? '${rec.section.label} · 诊断报告' : '模考诊断成绩单',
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
                      constraints: const BoxConstraints(maxWidth: kDesktopMaxWidth),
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
                                style: TextStyle(fontSize: 12, fontWeight: FontWeight.w600, color: CelstColors.of(context).accentDark),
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
            _buildCompareFooter(compact),
          ],
        ),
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
                    padding: const EdgeInsets.symmetric(horizontal: 9, vertical: 3),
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
                    child: Text(pa.statusNote, style: TextStyle(color: p.redText, fontWeight: FontWeight.w700, fontSize: 12.5)),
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
              Expanded(child: _dimBar('准确度', pa.accuracy, p.accent)),
              const SizedBox(width: 10),
              Expanded(child: _dimBar('流利度', pa.fluency, p.green)),
              const SizedBox(width: 10),
              Expanded(child: _dimBar('完整度', pa.integrity, CelstColors.amber)),
            ],
          ),
          const SizedBox(height: 14),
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
          style: TextStyle(fontSize: 12, fontWeight: FontWeight.w700, color: color),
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
          '暂无逐词评测结果，可点击下方「我的录音」确认录音正常后重新评分',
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
                  : (w.isWarning
                      ? warnBg
                      : p.green.withValues(alpha: 0.16)));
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
            Text('读音提示：${w.ipaHint}', style: TextStyle(fontSize: 12.5, fontWeight: FontWeight.w600, color: p.textPrimary)),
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
      return const Card(child: Padding(padding: EdgeInsets.all(20), child: Text('暂无 Part B 作答记录')));
    }
    return Column(children: qs.map(_openQuestionCard).toList());
  }

  Widget _buildPartCTab() => _openQuestionCard(widget.record.partC);

  Widget _openQuestionCard(OpenQuestionResult q) {
    final p = CelstColors.of(context);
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
                child: Text(q.label, style: TextStyle(fontSize: 14.5, fontWeight: FontWeight.w700, color: p.accentDark)),
              ),
              Text(
                '${q.score.toStringAsFixed(1)} / ${q.fullScore.toStringAsFixed(1)}',
                style: TextStyle(fontSize: 13, fontWeight: FontWeight.w700, color: p.accentDark),
              ),
            ],
          ),
          const SizedBox(height: 5),
          Text('题目：${q.prompt}', style: TextStyle(fontSize: 12.5, color: p.textBody)),
          const SizedBox(height: 6),
          Container(
            width: double.infinity,
            padding: const EdgeInsets.all(8),
            decoration: BoxDecoration(
              color: p.surfaceAlt,
              borderRadius: BorderRadius.circular(6),
            ),
            child: Text('转写：${q.transcript.isEmpty ? "（未检测到朗读或有效语音）" : q.transcript}', style: TextStyle(fontSize: 12.5, color: p.textPrimary)),
          ),
          if (q.keyPointsHit.isNotEmpty || q.keyPointsMissed.isNotEmpty) ...[
            const SizedBox(height: 6),
            Wrap(
              spacing: 6,
              runSpacing: 4,
              children: [
                ...q.keyPointsHit.map((kp) => Container(
                      padding: const EdgeInsets.symmetric(horizontal: 7, vertical: 3),
                      decoration: BoxDecoration(color: p.greenBg, borderRadius: BorderRadius.circular(4), border: Border.all(color: p.greenBorder)),
                      child: Text('已命中: $kp', style: TextStyle(fontSize: 11, color: p.greenText)),
                    )),
                ...q.keyPointsMissed.map((kp) => Container(
                      padding: const EdgeInsets.symmetric(horizontal: 7, vertical: 3),
                      decoration: BoxDecoration(color: p.redBg, borderRadius: BorderRadius.circular(4), border: Border.all(color: p.redBorder)),
                      child: Text('遗漏: $kp', style: TextStyle(fontSize: 11, color: p.redText)),
                    )),
              ],
            ),
          ],
          if (q.referenceAnswer.isNotEmpty) ...[
            const SizedBox(height: 6),
            Text('参考：${q.referenceAnswer}', style: TextStyle(fontSize: 12, color: p.greenText, fontWeight: FontWeight.w600)),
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
            padding:
                EdgeInsets.symmetric(horizontal: compact ? 12 : 24, vertical: 12),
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
                            onPressed: () => _playBytes(
                              widget.record.partA.recordingWav,
                              'audio/wav',
                              '我的整段录音',
                            ),
                            icon: const Icon(Icons.play_arrow_rounded, size: 18),
                            label: const Text('我的录音',
                                style: TextStyle(fontSize: 13)),
                          ),
                          OutlinedButton.icon(
                            onPressed: _playModelAudio,
                            icon: const Icon(Icons.volume_up_rounded, size: 17),
                            label:
                                const Text('原音', style: TextStyle(fontSize: 13)),
                          ),
                        ],
                      ),
                      Wrap(
                        spacing: 8,
                        children: [
                          OutlinedButton(
                            onPressed: widget.onRetry,
                            child: const Text('重考',
                                style: TextStyle(fontSize: 13)),
                          ),
                          OutlinedButton(
                            onPressed: _exitToHome,
                            child: const Text('首页',
                                style: TextStyle(fontSize: 13)),
                          ),
                        ],
                      ),
                    ],
                  )
                : Center(
                    child: ConstrainedBox(
                      constraints:
                          const BoxConstraints(maxWidth: kDesktopMaxWidth),
                      child: Row(
                        mainAxisAlignment: MainAxisAlignment.spaceBetween,
                        children: [
                          Row(
                            children: [
                              ElevatedButton.icon(
                                onPressed: () => _playBytes(
                                  widget.record.partA.recordingWav,
                                  'audio/wav',
                                  '我的整段录音',
                                ),
                                icon: const Icon(Icons.play_arrow_rounded,
                                    size: 18),
                                label: const Text('播放我的整段录音',
                                    style: TextStyle(fontSize: 13.5)),
                              ),
                              const SizedBox(width: 10),
                              OutlinedButton.icon(
                                onPressed: _playModelAudio,
                                icon: const Icon(Icons.volume_up_rounded,
                                    size: 17),
                                label: const Text('标准原音对比',
                                    style: TextStyle(fontSize: 13.5)),
                              ),
                            ],
                          ),
                          Row(
                            children: [
                              OutlinedButton(
                                onPressed: widget.onRetry,
                                child: const Text('重考',
                                    style: TextStyle(fontSize: 13.5)),
                              ),
                              const SizedBox(width: 10),
                              OutlinedButton(
                                onPressed: _exitToHome,
                                child: const Text('首页',
                                    style: TextStyle(fontSize: 13.5)),
                              ),
                            ],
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
        Container(width: 9, height: 9, decoration: BoxDecoration(color: color, borderRadius: BorderRadius.circular(2))),
        const SizedBox(width: 4),
        Text(label, style: TextStyle(fontSize: 11.5, fontWeight: FontWeight.w600, color: p.textBody)),
      ],
    );
  }
}
