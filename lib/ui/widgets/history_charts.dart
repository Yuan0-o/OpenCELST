import 'dart:math' as math;

import 'package:flutter/material.dart';

import '../../core/history/exam_history_store.dart';
import '../../core/models/exam_result.dart';
import '../ios/ios_ui.dart';
import '../theme/celst_theme.dart';
import '../theme/ios_tokens.dart';
import '../theme/squircle.dart';

/// Smooth line chart showing overall score trend (percentage or converted /20)
/// and optional 3-section comparison curves.
class ScoreTrendChart extends StatefulWidget {
  final List<ExamHistoryEntry> entries;
  final bool compact;
  final VoidCallback? onPickDateRange;
  final bool hasDateFilter;

  const ScoreTrendChart({
    super.key,
    required this.entries,
    this.compact = false,
    this.onPickDateRange,
    this.hasDateFilter = false,
  });

  @override
  State<ScoreTrendChart> createState() => _ScoreTrendChartState();
}

class _ScoreTrendChartState extends State<ScoreTrendChart> {
  int _mode = 0; // 0: 综合得分率  1: 三板块对比
  int? _selectedIdx;

  List<ExamHistoryEntry> get _chronological {
    final sorted = List<ExamHistoryEntry>.from(widget.entries)
      ..sort((a, b) => a.createdAt.compareTo(b.createdAt));
    return sorted;
  }

  String _shortDate(DateTime dt) =>
      '${dt.month.toString().padLeft(2, '0')}/${dt.day.toString().padLeft(2, '0')}';

  @override
  Widget build(BuildContext context) {
    final p = CelstColors.of(context);
    final items = _chronological;
    final hasAnyFull = items.any((e) => e.section == ExamSection.full);
    final clampedIdx = (_selectedIdx != null && _selectedIdx! < items.length)
        ? _selectedIdx!
        : (items.isNotEmpty ? items.length - 1 : null);

    return GlassSurface(
      material: GlassMaterial.regular,
      shape: CelstShape.squircle(
        IosRadius.lg,
        side: BorderSide(color: p.borderSubtle, width: 0.6),
      ),
      backdrop: false,
      sheen: false,
      elevated: false,
      padding: EdgeInsets.all(widget.compact ? 14 : 18),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          Row(
            children: [
              Icon(Icons.show_chart_rounded, size: 18, color: p.accent),
              const SizedBox(width: 6),
              Expanded(
                child: Row(
                  mainAxisSize: MainAxisSize.min,
                  children: [
                    Flexible(
                      child: Text(
                        '成绩趋势曲线',
                        maxLines: 1,
                        overflow: TextOverflow.ellipsis,
                        style: IosText.headline(color: p.label),
                      ),
                    ),
                    if (widget.onPickDateRange != null)
                      IconButton(
                        tooltip: '筛选日期范围',
                        padding: const EdgeInsets.all(6),
                        constraints: const BoxConstraints(minWidth: 32, minHeight: 32),
                        hoverColor: Colors.transparent,
                        focusColor: Colors.transparent,
                        highlightColor: Colors.transparent,
                        splashColor: Colors.transparent,
                        onPressed: widget.onPickDateRange,
                        icon: Icon(
                          Icons.calendar_month_rounded,
                          size: 18,
                          color: p.isDark ? Colors.white : p.secondaryLabel,
                        ),
                      ),
                  ],
                ),
              ),
              if (hasAnyFull)
                SizedBox(
                  width: 146,
                  child: CelstSegmentedControl<int>(
                    value: _mode,
                    height: 30,
                    onChanged: (v) => setState(() => _mode = v),
                    segments: const [
                      CelstSegment(value: 0, label: '总趋势'),
                      CelstSegment(value: 1, label: '分板块'),
                    ],
                  ),
                ),
            ],
          ),
          if (items.isNotEmpty && clampedIdx != null) ...[
            const SizedBox(height: 10),
            Builder(builder: (_) {
              final cur = items[clampedIdx];
              final scoreLabel = cur.section == ExamSection.full
                  ? '${cur.score20.toStringAsFixed(0)}/20（${cur.percent.toStringAsFixed(0)}%）'
                  : '${cur.effectiveScore.toStringAsFixed(1)}/${cur.effectiveFullScore.toStringAsFixed(0)}（${cur.percent.toStringAsFixed(0)}%）';
              return Container(
                padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 8),
                decoration: CelstShape.squircleDecoration(
                  radius: IosRadius.sm,
                  color: p.tertiaryFill,
                ),
                child: Row(
                  children: [
                    Text(
                      _shortDate(cur.createdAt),
                      style: IosText.caption1(color: p.secondaryLabel).copyWith(
                        fontFeatures: IosText.tabular,
                        fontWeight: FontWeight.w600,
                      ),
                    ),
                    const SizedBox(width: 8),
                    Expanded(
                      child: Text(
                        cur.paperTitle,
                        maxLines: 1,
                        overflow: TextOverflow.ellipsis,
                        style: IosText.caption1(color: p.label).copyWith(
                          fontWeight: FontWeight.w500,
                        ),
                      ),
                    ),
                    const SizedBox(width: 8),
                    Text(
                      scoreLabel,
                      style: IosText.caption1(color: p.accentDark).copyWith(
                        fontWeight: FontWeight.w700,
                        fontFeatures: IosText.tabular,
                      ),
                    ),
                  ],
                ),
              );
            }),
          ],
          const SizedBox(height: 12),
          SizedBox(
            height: widget.compact ? 176 : 206,
            child: items.isEmpty
                ? Center(
                    child: Text(
                      '完成练习后自动绘制成绩曲线',
                      style: IosText.footnote(color: p.secondaryLabel),
                    ),
                  )
                : LayoutBuilder(
                    builder: (ctx, box) {
                      return GestureDetector(
                        behavior: HitTestBehavior.opaque,
                        onTapDown: (d) {
                          if (items.length <= 1) return;
                          const padL = 34.0;
                          const padR = 12.0;
                          final w = math.max(1.0, box.maxWidth - padL - padR);
                          final rel = ((d.localPosition.dx - padL) / w).clamp(0.0, 1.0);
                          final idx = (rel * (items.length - 1)).round();
                          setState(() => _selectedIdx = idx);
                        },
                        child: CustomPaint(
                          size: Size(box.maxWidth, box.maxHeight),
                          painter: _TrendLinePainter(
                            entries: items,
                            showSections: _mode == 1 && hasAnyFull,
                            selectedIndex: clampedIdx,
                            accent: p.accent,
                            partAColor: p.green,
                            partBColor: p.indigo,
                            partCColor: p.orange,
                            gridColor: p.separator,
                            labelColor: p.secondaryLabel,
                            surfaceColor: p.secondaryGroupedBg,
                          ),
                        ),
                      );
                    },
                  ),
          ),
          if (_mode == 1 && hasAnyFull) ...[
            const SizedBox(height: 8),
            Wrap(
              spacing: 14,
              runSpacing: 6,
              alignment: WrapAlignment.center,
              children: [
                _LegendItem(color: p.green, label: 'Part A 朗读'),
                _LegendItem(color: p.indigo, label: 'Part B 角色扮演'),
                _LegendItem(color: p.orange, label: 'Part C 复述'),
              ],
            ),
          ],
        ],
      ),
    );
  }
}

class _TrendLinePainter extends CustomPainter {
  final List<ExamHistoryEntry> entries;
  final bool showSections;
  final int? selectedIndex;
  final Color accent;
  final Color partAColor;
  final Color partBColor;
  final Color partCColor;
  final Color gridColor;
  final Color labelColor;
  final Color surfaceColor;

  const _TrendLinePainter({
    required this.entries,
    required this.showSections,
    required this.selectedIndex,
    required this.accent,
    required this.partAColor,
    required this.partBColor,
    required this.partCColor,
    required this.gridColor,
    required this.labelColor,
    required this.surfaceColor,
  });

  @override
  void paint(Canvas canvas, Size size) {
    const padL = 34.0;
    const padR = 12.0;
    const padT = 12.0;
    const padB = 22.0;
    final chartW = math.max(10.0, size.width - padL - padR);
    final chartH = math.max(10.0, size.height - padT - padB);

    final gridPaint = Paint()
      ..color = gridColor.withValues(alpha: 0.45)
      ..strokeWidth = 0.7;

    // Horizontal reference lines: 0%, 60%, 80%, 100%
    for (final pct in const [0.0, 0.6, 0.85, 1.0]) {
      final y = padT + chartH * (1.0 - pct);
      if (pct == 0.6) {
        _drawDashedLine(canvas, Offset(padL, y), Offset(padL + chartW, y),
            gridPaint..color = gridColor.withValues(alpha: 0.7));
      } else {
        canvas.drawLine(Offset(padL, y), Offset(padL + chartW, y),
            gridPaint..color = gridColor.withValues(alpha: 0.35));
      }
      final tp = TextPainter(
        text: TextSpan(
          text: '${(pct * 100).round()}',
          style: TextStyle(
            fontSize: 10,
            color: labelColor,
            fontFamily: 'NotoSansSC',
            fontFeatures: IosText.tabular,
          ),
        ),
        textDirection: TextDirection.ltr,
      )..layout();
      tp.paint(canvas, Offset(padL - tp.width - 6, y - tp.height / 2));
    }

    if (entries.isEmpty) return;

    double xFor(int i) => entries.length == 1
        ? padL + chartW / 2
        : padL + chartW * (i / (entries.length - 1));

    double yForRatio(double r) => padT + chartH * (1.0 - r.clamp(0.0, 1.0));

    // X-axis date labels (start, middle, end)
    final labelIdxs = <int>{0, entries.length - 1};
    if (entries.length >= 4) labelIdxs.add(entries.length ~/ 2);
    for (final idx in labelIdxs) {
      final dt = entries[idx].createdAt;
      final label = '${dt.month}/${dt.day}';
      final tp = TextPainter(
        text: TextSpan(
          text: label,
          style: TextStyle(
            fontSize: 10,
            color: labelColor,
            fontFamily: 'NotoSansSC',
            fontFeatures: IosText.tabular,
          ),
        ),
        textDirection: TextDirection.ltr,
      )..layout();
      final x = (xFor(idx) - tp.width / 2).clamp(padL, size.width - tp.width);
      tp.paint(canvas, Offset(x, padT + chartH + 6));
    }

    if (showSections) {
      _drawSeries(
        canvas,
        entries
            .asMap()
            .entries
            .where((e) => e.value.section == ExamSection.full || e.value.section == ExamSection.partA)
            .map((e) => Offset(xFor(e.key), yForRatio(e.value.partA / 20.0)))
            .toList(),
        partAColor,
        fill: false,
      );
      _drawSeries(
        canvas,
        entries
            .asMap()
            .entries
            .where((e) => e.value.section == ExamSection.full || e.value.section == ExamSection.partB)
            .map((e) => Offset(xFor(e.key), yForRatio(e.value.partB / 16.0)))
            .toList(),
        partBColor,
        fill: false,
      );
      _drawSeries(
        canvas,
        entries
            .asMap()
            .entries
            .where((e) => e.value.section == ExamSection.full || e.value.section == ExamSection.partC)
            .map((e) => Offset(xFor(e.key), yForRatio(e.value.partC / 24.0)))
            .toList(),
        partCColor,
        fill: false,
      );
      return;
    }

    final pts = <Offset>[
      for (var i = 0; i < entries.length; i++)
        Offset(xFor(i), yForRatio(entries[i].ratio)),
    ];

    if (selectedIndex != null && selectedIndex! < pts.length) {
      final sx = pts[selectedIndex!].dx;
      _drawDashedLine(
        canvas,
        Offset(sx, padT),
        Offset(sx, padT + chartH),
        Paint()
          ..color = accent.withValues(alpha: 0.45)
          ..strokeWidth = 1.0,
      );
    }

    _drawSeries(canvas, pts, accent, fill: true, bottomY: padT + chartH);

    // Draw dots
    for (var i = 0; i < pts.length; i++) {
      final isSel = i == selectedIndex;
      canvas.drawCircle(
        pts[i],
        isSel ? 5.5 : 3.2,
        Paint()..color = isSel ? accent : surfaceColor,
      );
      canvas.drawCircle(
        pts[i],
        isSel ? 5.5 : 3.2,
        Paint()
          ..color = accent
          ..style = PaintingStyle.stroke
          ..strokeWidth = isSel ? 2.2 : 1.6,
      );
      if (isSel) {
        canvas.drawCircle(pts[i], 2.2, Paint()..color = surfaceColor);
      }
    }
  }

  void _drawSeries(
    Canvas canvas,
    List<Offset> pts,
    Color color, {
    required bool fill,
    double bottomY = 0,
  }) {
    if (pts.isEmpty) return;
    if (pts.length == 1) {
      canvas.drawCircle(pts.first, 5, Paint()..color = color);
      return;
    }
    final path = Path()..moveTo(pts.first.dx, pts.first.dy);
    for (var i = 0; i < pts.length - 1; i++) {
      final p0 = pts[i];
      final p1 = pts[i + 1];
      final cx = (p0.dx + p1.dx) / 2;
      path.cubicTo(cx, p0.dy, cx, p1.dy, p1.dx, p1.dy);
    }
    if (fill) {
      final fillPath = Path.from(path)
        ..lineTo(pts.last.dx, bottomY)
        ..lineTo(pts.first.dx, bottomY)
        ..close();
      final shader = LinearGradient(
        begin: Alignment.topCenter,
        end: Alignment.bottomCenter,
        colors: [
          color.withValues(alpha: 0.28),
          color.withValues(alpha: 0.02),
        ],
      ).createShader(Rect.fromLTRB(pts.first.dx, 0, pts.last.dx, bottomY));
      canvas.drawPath(fillPath, Paint()..shader = shader);
    }
    canvas.drawPath(
      path,
      Paint()
        ..color = color
        ..style = PaintingStyle.stroke
        ..strokeWidth = fill ? 2.5 : 2.0
        ..strokeCap = StrokeCap.round
        ..strokeJoin = StrokeJoin.round,
    );
  }

  void _drawDashedLine(Canvas canvas, Offset a, Offset b, Paint paint) {
    final total = (b - a).distance;
    const dash = 4.0;
    const gap = 3.5;
    final dir = (b - a) / (total == 0 ? 1 : total);
    var dist = 0.0;
    while (dist < total) {
      final end = math.min(total, dist + dash);
      canvas.drawLine(a + dir * dist, a + dir * end, paint);
      dist += dash + gap;
    }
  }

  @override
  bool shouldRepaint(covariant _TrendLinePainter old) =>
      old.entries != entries ||
      old.showSections != showSections ||
      old.selectedIndex != selectedIndex ||
      old.accent != accent;
}

/// Donut pie chart switching between score tier distribution and practice type mix.
class ScoreDistributionPieChart extends StatefulWidget {
  final HistorySummaryStats stats;
  final bool compact;
  final VoidCallback? onPickDateRange;
  final bool hasDateFilter;

  const ScoreDistributionPieChart({
    super.key,
    required this.stats,
    this.compact = false,
    this.onPickDateRange,
    this.hasDateFilter = false,
  });

  @override
  State<ScoreDistributionPieChart> createState() =>
      _ScoreDistributionPieChartState();
}

class _ScoreDistributionPieChartState extends State<ScoreDistributionPieChart> {
  int _mode = 0; // 0: 成绩等级  1: 练习类型

  @override
  Widget build(BuildContext context) {
    final p = CelstColors.of(context);
    final stats = widget.stats;
    final slices = _mode == 0
        ? <_PieSlice>[
            _PieSlice(
              label: '优秀 (85%+)',
              count: stats.tierCounts[ScoreTier.excellent] ?? 0,
              color: p.green,
            ),
            _PieSlice(
              label: '良好 (70–84%)',
              count: stats.tierCounts[ScoreTier.good] ?? 0,
              color: p.accent,
            ),
            _PieSlice(
              label: '及格 (60–69%)',
              count: stats.tierCounts[ScoreTier.pass] ?? 0,
              color: p.orange,
            ),
            _PieSlice(
              label: '待提升 (<60%)',
              count: stats.tierCounts[ScoreTier.improve] ?? 0,
              color: p.red,
            ),
          ]
        : <_PieSlice>[
            _PieSlice(label: '全真模考', count: stats.fullCount, color: p.accent),
            _PieSlice(label: 'Part A', count: stats.partACount, color: p.green),
            _PieSlice(label: 'Part B', count: stats.partBCount, color: p.indigo),
            _PieSlice(label: 'Part C', count: stats.partCCount, color: p.orange),
          ];
    final total = slices.fold<int>(0, (s, e) => s + e.count);
    final chartSize = widget.compact ? 124.0 : 140.0;

    final donut = SizedBox(
      width: chartSize,
      height: chartSize,
      child: Stack(
        alignment: Alignment.center,
        children: [
          CustomPaint(
            size: Size(chartSize, chartSize),
            painter: _DonutPiePainter(
              slices: slices,
              total: total,
              trackColor: p.fill,
            ),
          ),
          Column(
            mainAxisSize: MainAxisSize.min,
            children: [
              Text(
                '$total',
                style: IosText.title2(color: p.label).copyWith(
                  fontWeight: FontWeight.w700,
                  fontFeatures: IosText.tabular,
                ),
              ),
              Text(
                '总次数',
                style: IosText.caption2(color: p.secondaryLabel),
              ),
            ],
          ),
        ],
      ),
    );

    final legend = Table(
      defaultVerticalAlignment: TableCellVerticalAlignment.middle,
      columnWidths: const {
        0: FlexColumnWidth(),
        1: IntrinsicColumnWidth(),
        2: FixedColumnWidth(8),
        3: IntrinsicColumnWidth(),
      },
      children: [
        for (final s in slices)
          TableRow(
            children: [
              Padding(
                padding: const EdgeInsets.fromLTRB(0, 4, 8, 4),
                child: Row(
                  children: [
                    Container(
                      width: 9,
                      height: 9,
                      decoration: BoxDecoration(
                        color: s.color,
                        shape: BoxShape.circle,
                      ),
                    ),
                    const SizedBox(width: 8),
                    Expanded(
                      child: Text(
                        s.label,
                        maxLines: 1,
                        overflow: TextOverflow.ellipsis,
                        style: IosText.caption1(color: p.label),
                      ),
                    ),
                  ],
                ),
              ),
              Padding(
                padding: const EdgeInsets.symmetric(vertical: 4),
                child: Text(
                  '${s.count} 次',
                  maxLines: 1,
                  softWrap: false,
                  textAlign: TextAlign.right,
                  style: IosText.caption1(color: p.secondaryLabel).copyWith(
                    fontFeatures: IosText.tabular,
                  ),
                ),
              ),
              const SizedBox(width: 8),
              Padding(
                padding: const EdgeInsets.symmetric(vertical: 4),
                child: Text(
                  total > 0 ? '${(s.count * 100 / total).round()}%' : '0%',
                  maxLines: 1,
                  softWrap: false,
                  textAlign: TextAlign.right,
                  style: IosText.caption1(color: p.label).copyWith(
                    fontWeight: FontWeight.w600,
                    fontFeatures: IosText.tabular,
                  ),
                ),
              ),
            ],
          ),
      ],
    );

    return GlassSurface(
      material: GlassMaterial.regular,
      shape: CelstShape.squircle(
        IosRadius.lg,
        side: BorderSide(color: p.borderSubtle, width: 0.6),
      ),
      backdrop: false,
      sheen: false,
      elevated: false,
      padding: EdgeInsets.all(widget.compact ? 14 : 18),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          Row(
            children: [
              Icon(Icons.pie_chart_rounded, size: 18, color: p.teal),
              const SizedBox(width: 6),
              Expanded(
                child: Row(
                  mainAxisSize: MainAxisSize.min,
                  children: [
                    Flexible(
                      child: Text(
                        '分布饼图',
                        maxLines: 1,
                        overflow: TextOverflow.ellipsis,
                        style: IosText.headline(color: p.label),
                      ),
                    ),
                    if (widget.onPickDateRange != null)
                      IconButton(
                        tooltip: '筛选日期范围',
                        padding: const EdgeInsets.all(6),
                        constraints: const BoxConstraints(minWidth: 32, minHeight: 32),
                        hoverColor: Colors.transparent,
                        focusColor: Colors.transparent,
                        highlightColor: Colors.transparent,
                        splashColor: Colors.transparent,
                        onPressed: widget.onPickDateRange,
                        icon: Icon(
                          Icons.calendar_month_rounded,
                          size: 18,
                          color: p.isDark ? Colors.white : p.secondaryLabel,
                        ),
                      ),
                  ],
                ),
              ),
              SizedBox(
                width: 146,
                child: CelstSegmentedControl<int>(
                  value: _mode,
                  height: 30,
                  onChanged: (v) => setState(() => _mode = v),
                  segments: const [
                    CelstSegment(value: 0, label: '等级'),
                    CelstSegment(value: 1, label: '板块'),
                  ],
                ),
              ),
            ],
          ),
          const SizedBox(height: 16),
          Row(
            children: [
              donut,
              SizedBox(width: widget.compact ? 14 : 20),
              Expanded(child: legend),
            ],
          ),
        ],
      ),
    );
  }
}

class _PieSlice {
  final String label;
  final int count;
  final Color color;

  const _PieSlice({
    required this.label,
    required this.count,
    required this.color,
  });
}

class _DonutPiePainter extends CustomPainter {
  final List<_PieSlice> slices;
  final int total;
  final Color trackColor;

  const _DonutPiePainter({
    required this.slices,
    required this.total,
    required this.trackColor,
  });

  @override
  void paint(Canvas canvas, Size size) {
    final center = Offset(size.width / 2, size.height / 2);
    const stroke = 16.0;
    final radius = (math.min(size.width, size.height) - stroke) / 2;
    final rect = Rect.fromCircle(center: center, radius: radius);

    canvas.drawArc(
      rect,
      0,
      math.pi * 2,
      false,
      Paint()
        ..color = trackColor
        ..style = PaintingStyle.stroke
        ..strokeWidth = stroke,
    );

    if (total <= 0) return;
    final nonZero = slices.where((s) => s.count > 0).toList();
    final gap = nonZero.length > 1 ? 0.06 : 0.0;
    var startAngle = -math.pi / 2;
    for (final s in nonZero) {
      final sweep = (s.count / total) * math.pi * 2;
      final drawSweep = math.max(0.02, sweep - gap);
      canvas.drawArc(
        rect,
        startAngle + gap / 2,
        drawSweep,
        false,
        Paint()
          ..color = s.color
          ..style = PaintingStyle.stroke
          ..strokeWidth = stroke
          ..strokeCap = StrokeCap.round,
      );
      startAngle += sweep;
    }
  }

  @override
  bool shouldRepaint(covariant _DonutPiePainter old) =>
      old.total != total || old.slices != slices || old.trackColor != trackColor;
}

/// Three-section mastery diagnostic bars with quick jump to weakest section training.
class SectionMasteryBars extends StatelessWidget {
  final HistorySummaryStats stats;
  final ValueChanged<ExamSection>? onTrainSection;

  const SectionMasteryBars({
    super.key,
    required this.stats,
    this.onTrainSection,
  });

  @override
  Widget build(BuildContext context) {
    final p = CelstColors.of(context);
    final rows = <(ExamSection, String, double?, Color)>[
      (ExamSection.partA, 'Part A · 模仿朗读', stats.avgPartARatio, p.green),
      (ExamSection.partB, 'Part B · 角色扮演', stats.avgPartBRatio, p.indigo),
      (ExamSection.partC, 'Part C · 故事复述', stats.avgPartCRatio, p.orange),
    ];

    return GlassSurface(
      material: GlassMaterial.regular,
      shape: CelstShape.squircle(
        IosRadius.lg,
        side: BorderSide(color: p.borderSubtle, width: 0.6),
      ),
      backdrop: false,
      sheen: false,
      elevated: false,
      padding: const EdgeInsets.all(16),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          Row(
            children: [
              Icon(Icons.insights_rounded, size: 18, color: p.indigo),
              const SizedBox(width: 6),
              Text('板块能力诊断', style: IosText.headline(color: p.label)),
              const Spacer(),
              if (stats.weakestSection != null && onTrainSection != null)
                TextButton(
                  onPressed: () => onTrainSection!(stats.weakestSection!),
                  child: Text('去特训 ${stats.weakestSection!.shortLabel}'),
                ),
            ],
          ),
          const SizedBox(height: 10),
          for (var i = 0; i < rows.length; i++) ...[
            Builder(builder: (_) {
              final (sec, label, ratio, color) = rows[i];
              final isWeak = stats.weakestSection == sec && ratio != null;
              return Column(
                crossAxisAlignment: CrossAxisAlignment.stretch,
                children: [
                  Row(
                    children: [
                      Text(
                        label,
                        style: IosText.footnote(color: p.label)
                            .copyWith(fontWeight: FontWeight.w600),
                      ),
                      if (isWeak) ...[
                        const SizedBox(width: 6),
                        Container(
                          padding: const EdgeInsets.symmetric(
                            horizontal: 6,
                            vertical: 1.5,
                          ),
                          decoration: BoxDecoration(
                            color: p.orangeBg,
                            borderRadius: BorderRadius.circular(IosRadius.capsule),
                          ),
                          child: Text(
                            '重点提升',
                            style: IosText.caption2(color: p.orangeText)
                                .copyWith(fontWeight: FontWeight.w600),
                          ),
                        ),
                      ],
                      const Spacer(),
                      Text(
                        ratio == null ? '暂无数据' : '${(ratio * 100).round()}%',
                        style: IosText.footnote(
                          color: ratio == null ? p.tertiaryLabel : color,
                        ).copyWith(
                          fontWeight: FontWeight.w700,
                          fontFeatures: IosText.tabular,
                        ),
                      ),
                    ],
                  ),
                  const SizedBox(height: 6),
                  ClipRRect(
                    borderRadius: BorderRadius.circular(IosRadius.capsule),
                    child: LinearProgressIndicator(
                      value: (ratio ?? 0.0).clamp(0.0, 1.0),
                      minHeight: 8,
                      backgroundColor: p.fill,
                      valueColor: AlwaysStoppedAnimation<Color>(color),
                    ),
                  ),
                ],
              );
            }),
            if (i < rows.length - 1) const SizedBox(height: 12),
          ],
        ],
      ),
    );
  }
}

class _LegendItem extends StatelessWidget {
  final Color color;
  final String label;

  const _LegendItem({required this.color, required this.label});

  @override
  Widget build(BuildContext context) {
    final p = CelstColors.of(context);
    return Row(
      mainAxisSize: MainAxisSize.min,
      children: [
        Container(
          width: 8,
          height: 8,
          decoration: BoxDecoration(color: color, shape: BoxShape.circle),
        ),
        const SizedBox(width: 5),
        Text(label, style: IosText.caption2(color: p.secondaryLabel)),
      ],
    );
  }
}
