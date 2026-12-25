import 'dart:typed_data';

import 'package:audioplayers/audioplayers.dart';
import 'package:flutter/material.dart';

import '../../core/audio/pcm_wav_utils.dart';
import '../../core/models/celst_paper.dart';
import '../../core/models/exam_result.dart';
import '../theme/celst_theme.dart';
import '../widgets/exam_chrome.dart';

/// Screen 5: CELST Score Report & Word-Level Diagnostic Screen matching 05_score_report.png
class ScoreReportScreen extends StatefulWidget {
  final CelstPaper paper;
  final ExamRecord record;
  final double volume;
  final VoidCallback onRetry;
  final VoidCallback onHome;

  const ScoreReportScreen({
    super.key,
    required this.paper,
    required this.record,
    required this.volume,
    required this.onRetry,
    required this.onHome,
  });

  @override
  State<ScoreReportScreen> createState() => _ScoreReportScreenState();
}

class _ScoreReportScreenState extends State<ScoreReportScreen> {
  final AudioPlayer _player = AudioPlayer();
  int _tabIndex = 0;
  double _volume = 0.74;
  WordEvalResult? _selectedWord;
  String? _toast;

  @override
  void initState() {
    super.initState();
    _volume = widget.volume;
    final badWords = widget.record.partA.words.where((w) => w.isBad || w.isWarning);
    if (badWords.isNotEmpty) {
      _selectedWord = badWords.first;
    } else if (widget.record.partA.words.isNotEmpty) {
      _selectedWord = widget.record.partA.words.first;
    }
  }

  @override
  void dispose() {
    _player.dispose();
    super.dispose();
  }

  Future<void> _playBytes(Uint8List? bytes, String mime, String label) async {
    if (bytes == null || bytes.length <= 44) {
      setState(() => _toast = '$label：暂无可回放音频');
      return;
    }
    try {
      await _player.setVolume(_volume);
      await _player.stop();
      await _player.play(BytesSource(bytes, mimeType: mime));
      setState(() => _toast = '正在播放：$label');
    } catch (e) {
      setState(() => _toast = '播放失败：$e');
    }
  }

  Future<void> _playSelectedWordSlice(WordEvalResult w) async {
    final fullWav = widget.record.partA.recordingWav;
    if (fullWav == null || fullWav.length <= 44) {
      setState(() => _toast = '当前没有可切片的录音数据');
      return;
    }
    final slice = sliceWavBy10msFrames(fullWav, w.begPosFrames, w.endPosFrames);
    await _playBytes(slice, 'audio/wav', '单词 "${w.word}" 片段');
  }

  @override
  Widget build(BuildContext context) {
    final rec = widget.record;
    return Scaffold(
      body: Column(
        children: [
          CelstTopBar(
            modeLabel: '模考诊断报告 · OpenCELST',
            volume: _volume,
            candidateText: '考号：${rec.candidateNo}  |  机位：A-01',
            onVolumeChanged: (v) async {
              setState(() => _volume = v);
              await _player.setVolume(v);
            },
          ),
          CelstStepBar(
            activeIndex: 4,
            metaText: rec.hasDemoScore ? '演示评分结果（配置讯飞 Key 可启用真实打分）' : '考试已完成 · 已生成讯飞 AI 诊断',
            showSkipBadge: false,
          ),
          Expanded(
            child: SingleChildScrollView(
              padding: const EdgeInsets.all(16),
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.stretch,
                children: [
                  _buildHeroBanner(rec),
                  const SizedBox(height: 14),
                  _buildTabs(),
                  const SizedBox(height: 12),
                  if (_toast != null)
                    Padding(
                      padding: const EdgeInsets.only(bottom: 8),
                      child: Text(
                        _toast!,
                        style: const TextStyle(fontSize: 12.5, fontWeight: FontWeight.w600, color: CelstColors.blueDark),
                      ),
                    ),
                  switch (_tabIndex) {
                    0 => _buildPartATab(),
                    1 => _buildPartBTab(),
                    _ => _buildPartCTab(),
                  },
                ],
              ),
            ),
          ),
          _buildCompareFooter(),
        ],
      ),
    );
  }

  Widget _buildHeroBanner(ExamRecord rec) {
    return Container(
      padding: const EdgeInsets.symmetric(horizontal: 22, vertical: 18),
      decoration: BoxDecoration(
        gradient: const LinearGradient(
          colors: [Color(0xFF134E9B), CelstColors.bluePrimary, CelstColors.blueLight],
        ),
        borderRadius: BorderRadius.circular(10),
        boxShadow: [
          BoxShadow(
            color: CelstColors.blueDark.withValues(alpha: 0.22),
            blurRadius: 12,
            offset: const Offset(0, 4),
          ),
        ],
      ),
      child: Wrap(
        spacing: 20,
        runSpacing: 14,
        alignment: WrapAlignment.spaceBetween,
        crossAxisAlignment: WrapCrossAlignment.center,
        children: [
          Row(
            mainAxisSize: MainAxisSize.min,
            children: [
              Container(
                padding: const EdgeInsets.symmetric(horizontal: 20, vertical: 10),
                decoration: BoxDecoration(
                  color: Colors.white.withValues(alpha: 0.16),
                  borderRadius: BorderRadius.circular(8),
                  border: Border.all(color: Colors.white.withValues(alpha: 0.4)),
                ),
                child: Column(
                  children: [
                    const Text('折算高考分（四舍五入）', style: TextStyle(color: Color(0xFFE0F2FE), fontSize: 11.5)),
                    Row(
                      crossAxisAlignment: CrossAxisAlignment.baseline,
                      textBaseline: TextBaseline.alphabetic,
                      children: [
                        Text(
                          '${rec.gaokaoScore20}',
                          style: const TextStyle(color: Colors.white, fontSize: 38, fontWeight: FontWeight.w800),
                        ),
                        const Text(' / 20', style: TextStyle(color: Color(0xFFDBEAFE), fontSize: 18, fontWeight: FontWeight.w600)),
                      ],
                    ),
                  ],
                ),
              ),
              const SizedBox(width: 18),
              Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  Text('${rec.paperTitle} · 诊断成绩单', style: const TextStyle(color: Colors.white, fontSize: 18.5, fontWeight: FontWeight.w700)),
                  const SizedBox(height: 5),
                  Text(
                    '卷面总分：${rec.rawTotal60.toStringAsFixed(1)} / 60.0 分  →  ${rec.rawTotal60.toStringAsFixed(1)} ÷ 3 = ${(rec.rawTotal60 / 3).toStringAsFixed(2)} 计 ${rec.gaokaoScore20} 分',
                    style: const TextStyle(color: Color(0xFFE0F2FE), fontSize: 13),
                  ),
                ],
              ),
            ],
          ),
          Wrap(
            spacing: 10,
            runSpacing: 8,
            children: [
              _miniScoreCard('Part A 模仿朗读', rec.partA.score20.toStringAsFixed(1), '/ 20'),
              _miniScoreCard('Part B 角色扮演', rec.partBScore16.toStringAsFixed(1), '/ 16'),
              _miniScoreCard('Part C 故事复述', rec.partC.score.toStringAsFixed(1), '/ 24'),
            ],
          ),
        ],
      ),
    );
  }

  Widget _miniScoreCard(String label, String val, String den) {
    return Container(
      width: 118,
      padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 10),
      decoration: BoxDecoration(
        color: Colors.white.withValues(alpha: 0.15),
        borderRadius: BorderRadius.circular(8),
        border: Border.all(color: Colors.white.withValues(alpha: 0.28)),
      ),
      child: Column(
        children: [
          Text(label, style: const TextStyle(color: Color(0xFFE0F2FE), fontSize: 11.5)),
          const SizedBox(height: 3),
          RichText(
            text: TextSpan(
              children: [
                TextSpan(text: val, style: const TextStyle(color: Colors.white, fontSize: 20, fontWeight: FontWeight.w700)),
                TextSpan(text: ' $den', style: const TextStyle(color: Color(0xFFDBEAFE), fontSize: 11.5)),
              ],
            ),
          ),
        ],
      ),
    );
  }

  Widget _buildTabs() {
    final labels = [
      'Part A 模仿朗读诊断（20分）',
      'Part B 角色扮演明细（16分）',
      'Part C 故事复述要点与范文（24分）',
    ];
    return Wrap(
      spacing: 6,
      runSpacing: 6,
      children: List.generate(labels.length, (i) {
        final active = _tabIndex == i;
        return ChoiceChip(
          selected: active,
          label: Text(
            labels[i],
            style: TextStyle(
              fontWeight: active ? FontWeight.w700 : FontWeight.w500,
              color: active ? Colors.white : CelstColors.textBody,
            ),
          ),
          selectedColor: CelstColors.bluePrimary,
          backgroundColor: Colors.white,
          onSelected: (_) => setState(() => _tabIndex = i),
        );
      }),
    );
  }

  Widget _buildPartATab() {
    final pa = widget.record.partA;
    final wide = MediaQuery.of(context).size.width >= 960;

    return Container(
      padding: const EdgeInsets.all(20),
      decoration: BoxDecoration(
        color: Colors.white,
        borderRadius: BorderRadius.circular(8),
        border: Border.all(color: CelstColors.cardBorder),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          if (pa.isRejected || pa.exceptInfo != 0)
            Container(
              margin: const EdgeInsets.only(bottom: 12),
              padding: const EdgeInsets.all(10),
              decoration: BoxDecoration(
                color: CelstColors.redBg,
                borderRadius: BorderRadius.circular(6),
                border: Border.all(color: CelstColors.redBorder),
              ),
              child: Text(pa.statusNote, style: const TextStyle(color: CelstColors.redDark, fontWeight: FontWeight.w700)),
            ),
          Container(
            padding: const EdgeInsets.all(14),
            decoration: BoxDecoration(
              color: const Color(0xFFF8FAFC),
              borderRadius: BorderRadius.circular(8),
              border: Border.all(color: const Color(0xFFE2E8F0)),
            ),
            child: Wrap(
              spacing: 24,
              runSpacing: 12,
              children: [
                _dimBar('准确度 Accuracy', pa.accuracy, CelstColors.bluePrimary),
                _dimBar('流利度 Fluency', pa.fluency, CelstColors.green),
                _dimBar('完整度 Integrity', pa.integrity, CelstColors.amber),
              ],
            ),
          ),
          const SizedBox(height: 16),
          const Wrap(
            alignment: WrapAlignment.spaceBetween,
            spacing: 12,
            runSpacing: 6,
            children: [
              Text('逐词发音诊断（点击任意单词查看音素与回放片段）：', style: TextStyle(fontSize: 13.5, fontWeight: FontWeight.w700)),
              Wrap(
                spacing: 12,
                children: [
                  _LegendDot(color: CelstColors.green, label: '优秀 (≥85)'),
                  _LegendDot(color: CelstColors.amber, label: '一般 (60~84)'),
                  _LegendDot(color: CelstColors.red, label: '待纠音 (<60)'),
                  _LegendDot(color: CelstColors.textSubtle, label: '漏读'),
                ],
              ),
            ],
          ),
          const SizedBox(height: 12),
          if (wide)
            Row(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Expanded(child: _buildWordChips(pa.words)),
                const SizedBox(width: 16),
                SizedBox(width: 310, child: _buildWordDetailCard()),
              ],
            )
          else ...[
            _buildWordChips(pa.words),
            const SizedBox(height: 12),
            _buildWordDetailCard(),
          ],
        ],
      ),
    );
  }

  Widget _dimBar(String label, double score, Color color) {
    return SizedBox(
      width: 240,
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Row(
            mainAxisAlignment: MainAxisAlignment.spaceBetween,
            children: [
              Text(label, style: const TextStyle(fontSize: 12.5, fontWeight: FontWeight.w700)),
              Text('${score.toStringAsFixed(1)} / 100', style: TextStyle(fontSize: 12.5, fontWeight: FontWeight.w700, color: color)),
            ],
          ),
          const SizedBox(height: 5),
          ClipRRect(
            borderRadius: BorderRadius.circular(999),
            child: LinearProgressIndicator(
              value: (score / 100).clamp(0.0, 1.0),
              minHeight: 8,
              backgroundColor: const Color(0xFFE2E8F0),
              valueColor: AlwaysStoppedAnimation<Color>(color),
            ),
          ),
        ],
      ),
    );
  }

  Widget _buildWordChips(List<WordEvalResult> words) {
    return Container(
      padding: const EdgeInsets.all(16),
      decoration: BoxDecoration(
        color: Colors.white,
        borderRadius: BorderRadius.circular(8),
        border: Border.all(color: const Color(0xFFDCE5F0)),
      ),
      child: Wrap(
        spacing: 8,
        runSpacing: 10,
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
              padding: const EdgeInsets.symmetric(horizontal: 5, vertical: 2),
              decoration: BoxDecoration(
                color: bg,
                borderRadius: BorderRadius.circular(4),
                border: isSel ? Border.all(color: fg, width: 1.8) : null,
              ),
              child: Text(
                w.word,
                style: TextStyle(
                  fontSize: 19,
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
    if (w == null) {
      return const SizedBox.shrink();
    }
    return Container(
      padding: const EdgeInsets.all(16),
      decoration: BoxDecoration(
        color: Colors.white,
        borderRadius: BorderRadius.circular(10),
        border: Border.all(color: w.isBad ? const Color(0xFFFCA5A5) : CelstColors.cardBorder, width: 1.5),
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
                    fontSize: 21,
                    fontWeight: FontWeight.w700,
                    color: w.isBad ? CelstColors.red : CelstColors.blueDark,
                  ),
                ),
              ),
              Container(
                padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 3),
                decoration: BoxDecoration(
                  color: w.isBad ? CelstColors.redBg : CelstColors.greenBg,
                  borderRadius: BorderRadius.circular(999),
                  border: Border.all(color: w.isBad ? CelstColors.redBorder : CelstColors.greenBorder),
                ),
                child: Text(
                  w.isMissed ? '漏读' : '得分 ${w.score.toStringAsFixed(0)}',
                  style: TextStyle(
                    fontSize: 11.5,
                    fontWeight: FontWeight.w700,
                    color: w.isBad ? CelstColors.red : CelstColors.greenDark,
                  ),
                ),
              ),
            ],
          ),
          const Divider(height: 18),
          if (w.ipaHint.isNotEmpty) ...[
            Text('音标参考：${w.ipaHint}', style: const TextStyle(fontSize: 13, fontWeight: FontWeight.w600)),
            const SizedBox(height: 8),
          ],
          Container(
            padding: const EdgeInsets.all(10),
            decoration: BoxDecoration(
              color: w.isBad ? CelstColors.redBg : const Color(0xFFF8FAFC),
              borderRadius: BorderRadius.circular(6),
            ),
            child: Text(
              w.phonemeNote.isNotEmpty ? w.phonemeNote : '发音正常',
              style: TextStyle(fontSize: 12.5, height: 1.5, color: w.isBad ? CelstColors.redDark : CelstColors.textBody),
            ),
          ),
          const SizedBox(height: 12),
          ElevatedButton.icon(
            onPressed: w.isMissed ? null : () => _playSelectedWordSlice(w),
            style: ElevatedButton.styleFrom(
              backgroundColor: CelstColors.red,
              foregroundColor: Colors.white,
            ),
            icon: const Icon(Icons.play_arrow, size: 18),
            label: Text(
              '回放我读的片段 (${(w.begPosFrames / 100).toStringAsFixed(1)}s)',
              style: const TextStyle(fontSize: 12.5, fontWeight: FontWeight.w700),
            ),
          ),
        ],
      ),
    );
  }

  Widget _buildPartBTab() {
    final qs = widget.record.partBQuestions;
    if (qs.isEmpty) {
      return const Card(child: Padding(padding: EdgeInsets.all(24), child: Text('暂无 Part B 作答记录')));
    }
    return Column(
      children: qs.map((q) => _openQuestionCard(q)).toList(),
    );
  }

  Widget _buildPartCTab() {
    return _openQuestionCard(widget.record.partC);
  }

  Widget _openQuestionCard(OpenQuestionResult q) {
    return Container(
      margin: const EdgeInsets.only(bottom: 12),
      padding: const EdgeInsets.all(18),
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
                child: Text(q.label, style: const TextStyle(fontSize: 15.5, fontWeight: FontWeight.w700, color: CelstColors.blueDark)),
              ),
              Container(
                padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 3),
                decoration: BoxDecoration(
                  color: CelstColors.infoBg,
                  borderRadius: BorderRadius.circular(999),
                  border: Border.all(color: CelstColors.infoBorder),
                ),
                child: Text(
                  '${q.score.toStringAsFixed(1)} / ${q.fullScore.toStringAsFixed(1)} 分',
                  style: const TextStyle(fontSize: 12.5, fontWeight: FontWeight.w700, color: CelstColors.blueDark),
                ),
              ),
            ],
          ),
          const SizedBox(height: 6),
          Text('题目：${q.prompt}', style: const TextStyle(fontSize: 13.5, color: CelstColors.textBody)),
          const SizedBox(height: 8),
          Container(
            width: double.infinity,
            padding: const EdgeInsets.all(10),
            decoration: BoxDecoration(
              color: const Color(0xFFF8FAFC),
              borderRadius: BorderRadius.circular(6),
              border: Border.all(color: const Color(0xFFE2E8F0)),
            ),
            child: Text('我的转写：${q.transcript.isEmpty ? "（未检测到语音）" : q.transcript}', style: const TextStyle(fontSize: 13)),
          ),
          const SizedBox(height: 8),
          if (q.keyPointsHit.isNotEmpty || q.keyPointsMissed.isNotEmpty)
            Wrap(
              spacing: 8,
              runSpacing: 6,
              children: [
                ...q.keyPointsHit.map((kp) => Chip(
                      label: Text('✓ $kp', style: const TextStyle(fontSize: 11.5, color: CelstColors.greenDark)),
                      backgroundColor: CelstColors.greenBg,
                      side: const BorderSide(color: CelstColors.greenBorder),
                      visualDensity: VisualDensity.compact,
                    )),
                ...q.keyPointsMissed.map((kp) => Chip(
                      label: Text('✗ $kp', style: const TextStyle(fontSize: 11.5, color: CelstColors.redDark)),
                      backgroundColor: CelstColors.redBg,
                      side: const BorderSide(color: CelstColors.redBorder),
                      visualDensity: VisualDensity.compact,
                    )),
              ],
            ),
          if (q.feedback.isNotEmpty) ...[
            const SizedBox(height: 6),
            Text('点评建议：${q.feedback}', style: const TextStyle(fontSize: 12.5, color: CelstColors.orangeDark)),
          ],
          if (q.referenceAnswer.isNotEmpty) ...[
            const SizedBox(height: 6),
            Text('参考答案：${q.referenceAnswer}', style: const TextStyle(fontSize: 12.5, color: CelstColors.greenDark, fontWeight: FontWeight.w600)),
          ],
          const SizedBox(height: 8),
          OutlinedButton.icon(
            onPressed: () => _playBytes(q.recordingWav, 'audio/wav', '${q.label} 我的录音'),
            icon: const Icon(Icons.play_arrow, size: 17),
            label: const Text('回放我的录音', style: TextStyle(fontSize: 12.5)),
          ),
        ],
      ),
    );
  }

  Widget _buildCompareFooter() {
    final modelBytes = widget.paper.audioAssets[widget.paper.partA.modelAudio];
    return Container(
      height: 74,
      padding: const EdgeInsets.symmetric(horizontal: 20),
      decoration: const BoxDecoration(
        color: Colors.white,
        border: Border(top: BorderSide(color: CelstColors.stepBarBorder, width: 2)),
      ),
      child: Row(
        children: [
          ElevatedButton.icon(
            onPressed: () => _playBytes(widget.record.partA.recordingWav, 'audio/wav', '我的 Part A 整段录音'),
            style: ElevatedButton.styleFrom(backgroundColor: CelstColors.bluePrimary, foregroundColor: Colors.white),
            icon: const Icon(Icons.play_arrow),
            label: const Text('播放我的整段录音', style: TextStyle(fontWeight: FontWeight.w700)),
          ),
          const SizedBox(width: 12),
          if (MediaQuery.of(context).size.width >= 760)
            OutlinedButton.icon(
              onPressed: () => _playBytes(modelBytes, 'audio/mpeg', '标准原音示范'),
              icon: const Icon(Icons.volume_up),
              label: const Text('播放标准原音对比'),
            ),
          const Spacer(),
          OutlinedButton(onPressed: widget.onRetry, child: const Text('再考一次')),
          const SizedBox(width: 10),
          OutlinedButton(onPressed: widget.onHome, child: const Text('返回首页')),
        ],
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
        Container(width: 10, height: 10, decoration: BoxDecoration(color: color, borderRadius: BorderRadius.circular(2))),
        const SizedBox(width: 4),
        Text(label, style: const TextStyle(fontSize: 12, fontWeight: FontWeight.w600, color: CelstColors.textBody)),
      ],
    );
  }
}
