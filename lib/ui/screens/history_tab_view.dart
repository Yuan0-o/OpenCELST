import 'dart:async';
import 'dart:math' as math;

import 'package:flutter/material.dart';

import '../../core/history/exam_history_store.dart';
import '../../core/models/exam_result.dart';
import '../ios/ios_ui.dart';
import '../theme/celst_theme.dart';
import '../theme/ios_tokens.dart';
import '../theme/squircle.dart';
import '../widgets/collapsible_history_list.dart';
import '../widgets/history_charts.dart';
import '../widgets/tab_hero_card.dart';
import 'score_report_screen.dart';
import 'section_training_tab_view.dart';

/// Full History & Analytics tab (历史成绩):
/// - Filterable KPI summary cards
/// - Interactive score trend curve + donut pie chart
/// - 3-section mastery diagnostic with quick jump to weakest section training
/// - Persistent practice history list with detail sheet & delete confirmation
class HistoryTabView extends StatefulWidget {
  final ExamHistoryStore historyStore;
  final ScrollController? scrollController;
  final VoidCallback? onGoHome;
  final ValueChanged<ExamSection>? onTrainSection;
  final ValueChanged<ExamHistoryEntry>? onRedoEntry;
  final bool isActive;
  final int activationSeq;

  const HistoryTabView({
    super.key,
    required this.historyStore,
    this.scrollController,
    this.onGoHome,
    this.onTrainSection,
    this.onRedoEntry,
    this.isActive = true,
    this.activationSeq = 0,
  });

  @override
  State<HistoryTabView> createState() => _HistoryTabViewState();
}

class _HistoryTabViewState extends State<HistoryTabView> {
  static const Duration _kUndoDuration = Duration(seconds: 3);
  final Map<String, Timer> _pendingDeleteTimers = {};
  final Map<String, Timer> _pendingArchiveTimers = {};
  DateTimeRange? _trendRange;
  DateTimeRange? _pieRange;

  List<ExamHistoryEntry> _applyDateRange(
    List<ExamHistoryEntry> items,
    DateTimeRange? range,
  ) {
    if (range == null) return items;
    final start = DateTime(
      range.start.year,
      range.start.month,
      range.start.day,
    );
    final end = DateTime(
      range.end.year,
      range.end.month,
      range.end.day,
      23,
      59,
      59,
      999,
    );
    return items
        .where((e) => !e.createdAt.isBefore(start) && !e.createdAt.isAfter(end))
        .toList();
  }

  Future<void> _pickDateRange({required bool forTrend}) async {
    final current = forTrend ? _trendRange : _pieRange;
    final now = DateTime.now();
    var draftStart = current?.start ?? now.subtract(const Duration(days: 30));
    var draftEnd = current?.end ?? now;
    final result = await showDialog<({bool reset, DateTimeRange? range})>(
      context: context,
      builder: (ctx) {
        final p = CelstColors.of(ctx);
        String fmt(DateTime d) =>
            '${d.year}-${d.month.toString().padLeft(2, '0')}-${d.day.toString().padLeft(2, '0')}';
        return StatefulBuilder(
          builder: (ctx, setLocal) => CelstAlertDialog(
            title: Text(
              forTrend ? '趋势日期范围' : '饼图日期范围',
              style: IosText.headline(color: p.label),
            ),
            content: Column(
              mainAxisSize: MainAxisSize.min,
              children: [
                ListTile(
                  dense: true,
                  contentPadding: EdgeInsets.zero,
                  title: Text('起始日期', style: IosText.footnote(color: p.secondaryLabel)),
                  trailing: Text(
                    fmt(draftStart),
                    style: IosText.subheadline(color: p.accent)
                        .copyWith(fontFeatures: IosText.tabular),
                  ),
                  onTap: () async {
                    final picked = await showDatePicker(
                      context: ctx,
                      initialDate: draftStart,
                      firstDate: DateTime(2020),
                      lastDate: draftEnd.isAfter(now) ? draftEnd : now,
                    );
                    if (picked != null) {
                      setLocal(() => draftStart = picked);
                    }
                  },
                ),
                ListTile(
                  dense: true,
                  contentPadding: EdgeInsets.zero,
                  title: Text('结束日期', style: IosText.footnote(color: p.secondaryLabel)),
                  trailing: Text(
                    fmt(draftEnd),
                    style: IosText.subheadline(color: p.accent)
                        .copyWith(fontFeatures: IosText.tabular),
                  ),
                  onTap: () async {
                    final picked = await showDatePicker(
                      context: ctx,
                      initialDate: draftEnd,
                      firstDate: draftStart,
                      lastDate: now.add(const Duration(days: 365)),
                    );
                    if (picked != null) {
                      setLocal(() => draftEnd = picked);
                    }
                  },
                ),
              ],
            ),
            actions: [
              CelstAlertAction(
                label: const Text('恢复默认'),
                onPressed: () =>
                    Navigator.of(ctx).pop((reset: true, range: null)),
              ),
              CelstAlertAction(
                label: const Text('确定'),
                isDefault: true,
                onPressed: () => Navigator.of(ctx).pop((
                  reset: false,
                  range: DateTimeRange(start: draftStart, end: draftEnd),
                )),
              ),
            ],
          ),
        );
      },
    );
    if (result == null || !mounted) return;
    setState(() {
      if (forTrend) {
        _trendRange = result.reset ? null : result.range;
      } else {
        _pieRange = result.reset ? null : result.range;
      }
    });
  }

  void _openFullReportFromHistory(ExamHistoryEntry entry) {
    Navigator.of(context).push(
      MaterialPageRoute<void>(
        builder: (reportCtx) => ScoreReportScreen(
          paper: null,
          record: entry.toExamRecord(),
          volume: 1.0,
          isHistoryDetail: true,
          titleOverride: entry.paperTitle,
          onHome: () => Navigator.of(reportCtx).pop(),
          onRecordUpdated: (updated) {
            unawaited(widget.historyStore.recordExam(updated));
          },
        ),
      ),
    );
  }
  final Set<String> _committedRemoteDeletes = {};
  String _filterKey = 'all';

  @override
  void dispose() {
    final pendingIds = _pendingDeleteTimers.keys.toList();
    for (final timer in _pendingDeleteTimers.values) {
      timer.cancel();
    }
    _pendingDeleteTimers.clear();
    for (final id in pendingIds) {
      _committedRemoteDeletes.add(id);
      unawaited(widget.historyStore.commitRemoteDelete(id));
    }
    final pendingArchiveIds = _pendingArchiveTimers.keys.toList();
    for (final timer in _pendingArchiveTimers.values) {
      timer.cancel();
    }
    _pendingArchiveTimers.clear();
    for (final id in pendingArchiveIds) {
      unawaited(widget.historyStore.commitRemoteArchive(id, true));
    }
    super.dispose();
  }

  @override
  void initState() {
    super.initState();
    if (widget.isActive) {
      unawaited(widget.historyStore.syncFromServer());
    }
  }

  @override
  void didUpdateWidget(covariant HistoryTabView oldWidget) {
    super.didUpdateWidget(oldWidget);
    final becameActive = widget.isActive && !oldWidget.isActive;
    final seqChanged =
        widget.isActive && widget.activationSeq != oldWidget.activationSeq;
    if (becameActive || seqChanged) {
      unawaited(widget.historyStore.syncFromServer());
    }
  }

  ExamSection? get _activeFilter => switch (_filterKey) {
        'full' => ExamSection.full,
        'part_a' => ExamSection.partA,
        'part_b' => ExamSection.partB,
        'part_c' => ExamSection.partC,
        _ => null,
      };

  String _formatDateTime(DateTime dt) {
    final l = dt.toLocal();
    return '${l.year}-${l.month.toString().padLeft(2, '0')}-${l.day.toString().padLeft(2, '0')} '
        '${l.hour.toString().padLeft(2, '0')}:${l.minute.toString().padLeft(2, '0')}';
  }

  String _formatTotalMinutes(int elapsedMs) {
    final mins = (elapsedMs / 60000.0).round();
    if (mins <= 0) return '0 分钟';
    if (mins < 60) return '$mins 分钟';
    final h = mins ~/ 60;
    final m = mins % 60;
    return m == 0 ? '$h 小时' : '$h 时 $m 分';
  }

  Color _sectionColor(ExamSection sec, CelstPalette p) => switch (sec) {
        ExamSection.full => p.accent,
        ExamSection.partA => p.green,
        ExamSection.partB => p.indigo,
        ExamSection.partC => p.orange,
      };

  Color _tierColor(ScoreTier tier, CelstPalette p) => switch (tier) {
        ScoreTier.excellent => p.green,
        ScoreTier.good => p.accent,
        ScoreTier.pass => p.orange,
        ScoreTier.improve => p.red,
      };

  Future<void> _confirmDelete(ExamHistoryEntry entry) async {
    final ok = await showDialog<bool>(
      context: context,
      builder: (ctx) {
        final p = CelstColors.of(ctx);
        return CelstAlertDialog(
          title: Text('删除记录？', style: IosText.headline(color: p.label)),
          content: Text(
            '确认删除「${entry.paperTitle}」的历史成绩记录？删除后无法恢复。',
            textAlign: TextAlign.center,
            style: IosText.footnote(color: p.secondaryLabel),
          ),
          actions: [
            CelstAlertAction(
              label: const Text('取消'),
              onPressed: () => Navigator.of(ctx).pop(false),
            ),
            CelstAlertAction(
              label: const Text('删除'),
              isDestructive: true,
              isDefault: true,
              onPressed: () => Navigator.of(ctx).pop(true),
            ),
          ],
        );
      },
    );
    if (ok == true) {
      await widget.historyStore.deleteEntry(entry.id);
    }
  }

  void _archiveEntryWithUndo(ExamHistoryEntry entry) {
    final p = CelstColors.of(context);
    _pendingArchiveTimers.remove(entry.id)?.cancel();
    triggerIosHaptic(selection: true);
    // Archive locally right away; defer remote sync until undo expires so undone archive never hits server.
    unawaited(widget.historyStore.setArchived(entry.id, true, syncRemote: false));
    _pendingArchiveTimers[entry.id] = Timer(_kUndoDuration, () {
      _pendingArchiveTimers.remove(entry.id);
      unawaited(widget.historyStore.commitRemoteArchive(entry.id, true));
    });
    CelstToast.show(
      context,
      '已归档「${entry.paperTitle}」',
      icon: Icons.archive_outlined,
      accentColor: p.indigo,
      duration: _kUndoDuration,
      actionLabel: '撤销',
      onAction: () {
        _pendingArchiveTimers.remove(entry.id)?.cancel();
        triggerIosHaptic(selection: true);
        unawaited(
          widget.historyStore.setArchived(entry.id, false, syncRemote: false),
        );
      },
    );
  }

  void _deleteEntryWithUndo(ExamHistoryEntry entry) {
    final p = CelstColors.of(context);
    _pendingDeleteTimers.remove(entry.id)?.cancel();
    _committedRemoteDeletes.remove(entry.id);
    triggerIosHaptic(selection: true);
    unawaited(widget.historyStore.deleteEntry(entry.id, syncRemote: false));
    _pendingDeleteTimers[entry.id] = Timer(_kUndoDuration, () {
      _pendingDeleteTimers.remove(entry.id);
      _committedRemoteDeletes.add(entry.id);
      unawaited(widget.historyStore.commitRemoteDelete(entry.id));
    });
    CelstToast.show(
      context,
      '已删除「${entry.paperTitle}」',
      icon: Icons.delete_outline_rounded,
      accentColor: p.red,
      duration: _kUndoDuration,
      actionLabel: '撤销',
      onAction: () {
        _pendingDeleteTimers.remove(entry.id)?.cancel();
        final committed = _committedRemoteDeletes.remove(entry.id);
        triggerIosHaptic(selection: true);
        unawaited(
          widget.historyStore.restoreEntry(entry, syncRemote: committed),
        );
      },
    );
  }

  Future<void> _showEntryActions(ExamHistoryEntry entry) async {
    final p = CelstColors.of(context);
    await showCelstSheet<void>(
      context: context,
      builder: (ctx) => SafeArea(
        child: Padding(
          padding: const EdgeInsets.fromLTRB(16, 4, 16, 16),
          child: Column(
            mainAxisSize: MainAxisSize.min,
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              Text(
                entry.paperTitle,
                maxLines: 1,
                overflow: TextOverflow.ellipsis,
                textAlign: TextAlign.center,
                style: IosText.headline(color: p.label),
              ),
              const SizedBox(height: 12),
              CelstGroupedList(
                children: [
                  if (widget.onRedoEntry != null)
                    CelstGroupedRow(
                      icon: Icons.replay_rounded,
                      iconBg: p.accent,
                      title: '重做此卷',
                      onTap: () {
                        Navigator.of(ctx).pop();
                        widget.onRedoEntry?.call(entry);
                      },
                    ),
                  CelstGroupedRow(
                    icon: Icons.archive_outlined,
                    iconBg: p.indigo,
                    title: '归档',
                    onTap: () {
                      Navigator.of(ctx).pop();
                      _archiveEntryWithUndo(entry);
                    },
                  ),
                  CelstGroupedRow(
                    icon: Icons.delete_outline_rounded,
                    iconBg: p.red,
                    title: '删除',
                    onTap: () {
                      Navigator.of(ctx).pop();
                      _confirmDelete(entry);
                    },
                  ),
                ],
              ),
            ],
          ),
        ),
      ),
    );
  }

  Future<void> _openEntryDetailSheet(ExamHistoryEntry entry) async {
    await showCelstSheet<void>(
      context: context,
      isScrollControlled: true,
      builder: (ctx) {
        final p = CelstColors.of(ctx);
        final secColor = _sectionColor(entry.section, p);
        final tierColor = _tierColor(entry.tier, p);
        final maxH = math.min(600.0, MediaQuery.sizeOf(ctx).height * 0.80);

        return SizedBox(
          height: maxH,
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              Padding(
                padding: const EdgeInsets.fromLTRB(20, 4, 12, 8),
                child: Row(
                  children: [
                    Container(
                      padding: const EdgeInsets.symmetric(
                        horizontal: 8,
                        vertical: 3,
                      ),
                      decoration: BoxDecoration(
                        color: secColor.withValues(alpha: 0.14),
                        borderRadius: BorderRadius.circular(IosRadius.capsule),
                      ),
                      child: Text(
                        entry.section.shortLabel,
                        style: IosText.caption2(color: secColor).copyWith(
                          fontWeight: FontWeight.w700,
                        ),
                      ),
                    ),
                    const SizedBox(width: 8),
                    Expanded(
                      child: Text(
                        entry.paperTitle,
                        maxLines: 1,
                        overflow: TextOverflow.ellipsis,
                        style: IosText.headline(color: p.label),
                      ),
                    ),
                    if (widget.onRedoEntry != null)
                      IconButton(
                        tooltip: '重做此卷',
                        onPressed: () {
                          Navigator.of(ctx).pop();
                          widget.onRedoEntry?.call(entry);
                        },
                        icon: Icon(Icons.replay_rounded, color: p.accent),
                      ),
                    IconButton(
                      tooltip: '查看详细报告',
                      onPressed: () {
                        Navigator.of(ctx).pop();
                        _openFullReportFromHistory(entry);
                      },
                      icon: Icon(Icons.info_outline_rounded, color: p.accent),
                    ),
                    IconButton(
                      tooltip: '删除记录',
                      onPressed: () async {
                        Navigator.of(ctx).pop();
                        await _confirmDelete(entry);
                      },
                      icon: Icon(Icons.delete_outline_rounded, color: p.red),
                    ),
                    IconButton(
                      tooltip: '关闭',
                      onPressed: () => Navigator.of(ctx).pop(),
                      icon: Icon(Icons.close_rounded, color: p.secondaryLabel),
                    ),
                  ],
                ),
              ),
              Expanded(
                child: SingleChildScrollView(
                  padding: const EdgeInsets.fromLTRB(16, 4, 16, 24),
                  child: Column(
                    crossAxisAlignment: CrossAxisAlignment.stretch,
                    children: [
                      if (entry.attemptScores.isNotEmpty) ...[
                        Wrap(
                          spacing: 6,
                          runSpacing: 6,
                          children: [
                            for (var i = 0; i < entry.attemptScores.length; i++)
                              CelstPillBadge(
                                label: '第${i + 1}次 ${entry.attemptScores[i].toStringAsFixed(1)}',
                                color: p.secondaryLabel,
                                backgroundColor: p.tertiaryFill,
                              ),
                            CelstPillBadge(
                              label: '最新 ${entry.effectiveScore.toStringAsFixed(1)}',
                              color: p.accentDark,
                              backgroundColor: p.accentSoft,
                            ),
                          ],
                        ),
                        const SizedBox(height: 10),
                      ],
                      Container(
                        padding: const EdgeInsets.all(16),
                        decoration: CelstShape.squircleDecoration(
                          radius: IosRadius.md,
                          color: p.tertiaryFill,
                        ),
                        child: Row(
                          children: [
                            Expanded(
                              child: Column(
                                crossAxisAlignment: CrossAxisAlignment.start,
                                children: [
                                  Text(
                                    entry.section == ExamSection.full
                                        ? '${entry.score20.toStringAsFixed(0)} / 20'
                                        : '${entry.effectiveScore.toStringAsFixed(1)} / ${entry.effectiveFullScore.toStringAsFixed(0)}',
                                    style: IosText.largeTitle(color: p.label)
                                        .copyWith(fontFeatures: IosText.tabular),
                                  ),
                                  const SizedBox(height: 2),
                                  Text(
                                    entry.section == ExamSection.full
                                        ? '卷面 ${entry.score60.toStringAsFixed(1)} / 60 · 得分率 ${entry.percent.round()}%'
                                        : '${entry.section.label} · 得分率 ${entry.percent.round()}%',
                                    style: IosText.caption1(color: p.secondaryLabel)
                                        .copyWith(fontFeatures: IosText.tabular),
                                  ),
                                  const SizedBox(height: 4),
                                  Text(
                                    _formatDateTime(entry.createdAt),
                                    style: IosText.caption2(color: p.tertiaryLabel)
                                        .copyWith(fontFeatures: IosText.tabular),
                                  ),
                                ],
                              ),
                            ),
                            Container(
                              padding: const EdgeInsets.symmetric(
                                horizontal: 10,
                                vertical: 5,
                              ),
                              decoration: BoxDecoration(
                                color: tierColor.withValues(alpha: 0.14),
                                borderRadius:
                                    BorderRadius.circular(IosRadius.capsule),
                              ),
                              child: Text(
                                entry.tier.label,
                                style: IosText.caption1(color: tierColor)
                                    .copyWith(fontWeight: FontWeight.w700),
                              ),
                            ),
                          ],
                        ),
                      ),
                      const SizedBox(height: 12),
                      if (entry.section == ExamSection.full) ...[
                        Row(
                          children: [
                            Expanded(
                              child: _detailMiniScore(
                                p,
                                'Part A',
                                '${entry.partA.toStringAsFixed(1)}/20',
                                p.green,
                              ),
                            ),
                            const SizedBox(width: 8),
                            Expanded(
                              child: _detailMiniScore(
                                p,
                                'Part B',
                                '${entry.partB.toStringAsFixed(1)}/16',
                                p.indigo,
                              ),
                            ),
                            const SizedBox(width: 8),
                            Expanded(
                              child: _detailMiniScore(
                                p,
                                'Part C',
                                '${entry.partC.toStringAsFixed(1)}/24',
                                p.orange,
                              ),
                            ),
                          ],
                        ),
                        const SizedBox(height: 12),
                      ],
                      if (entry.partAAccuracy > 0 ||
                          entry.partAFluency > 0 ||
                          entry.partAIntegrity > 0) ...[
                        Text(
                          'Part A 三维评分',
                          style: IosText.subheadline(color: p.label)
                              .copyWith(fontWeight: FontWeight.w600),
                        ),
                        const SizedBox(height: 8),
                        Row(
                          children: [
                            Expanded(
                              child: _detailMiniScore(
                                p,
                                '准确度',
                                entry.partAAccuracy.toStringAsFixed(0),
                                p.accent,
                              ),
                            ),
                            const SizedBox(width: 8),
                            Expanded(
                              child: _detailMiniScore(
                                p,
                                '流利度',
                                entry.partAFluency.toStringAsFixed(0),
                                p.green,
                              ),
                            ),
                            const SizedBox(width: 8),
                            Expanded(
                              child: _detailMiniScore(
                                p,
                                '完整度',
                                entry.partAIntegrity.toStringAsFixed(0),
                                p.orange,
                              ),
                            ),
                          ],
                        ),
                        const SizedBox(height: 14),
                      ],
                      if (entry.partBItems.isNotEmpty) ...[
                        Text(
                          'Part B 答题明细',
                          style: IosText.subheadline(color: p.label)
                              .copyWith(fontWeight: FontWeight.w600),
                        ),
                        const SizedBox(height: 8),
                        for (final q in entry.partBItems) ...[
                          _questionSnapshotCard(p, q),
                          const SizedBox(height: 8),
                        ],
                      ],
                      if (entry.partCItem != null) ...[
                        Text(
                          'Part C 复述诊断',
                          style: IosText.subheadline(color: p.label)
                              .copyWith(fontWeight: FontWeight.w600),
                        ),
                        const SizedBox(height: 8),
                        _questionSnapshotCard(p, entry.partCItem!),
                      ],
                    ],
                  ),
                ),
              ),
            ],
          ),
        );
      },
    );
  }

  Widget _detailMiniScore(
    CelstPalette p,
    String label,
    String value,
    Color color,
  ) {
    return Container(
      padding: const EdgeInsets.symmetric(vertical: 10, horizontal: 8),
      decoration: CelstShape.squircleDecoration(
        radius: IosRadius.sm,
        color: color.withValues(alpha: p.isDark ? 0.16 : 0.08),
      ),
      child: Column(
        children: [
          Text(label, style: IosText.caption2(color: p.secondaryLabel)),
          const SizedBox(height: 3),
          Text(
            value,
            style: IosText.subheadline(color: color).copyWith(
              fontWeight: FontWeight.w700,
              fontFeatures: IosText.tabular,
            ),
          ),
        ],
      ),
    );
  }

  Widget _questionSnapshotCard(CelstPalette p, HistoryQuestionSnapshot q) {
    return Container(
      padding: const EdgeInsets.all(12),
      decoration: CelstShape.squircleDecoration(
        radius: IosRadius.sm,
        color: p.secondaryGroupedBg,
        side: BorderSide(color: p.borderSubtle, width: 0.6),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Row(
            children: [
              Expanded(
                child: Text(
                  q.label,
                  style: IosText.footnote(color: p.label)
                      .copyWith(fontWeight: FontWeight.w600),
                ),
              ),
              Text(
                '${q.score.toStringAsFixed(1)} / ${q.fullScore.toStringAsFixed(0)}',
                style: IosText.caption1(color: p.accentDark).copyWith(
                  fontWeight: FontWeight.w700,
                  fontFeatures: IosText.tabular,
                ),
              ),
            ],
          ),
          if (q.transcript.trim().isNotEmpty) ...[
            const SizedBox(height: 6),
            Text(
              '转写：${q.transcript}',
              style: IosText.caption1(color: p.secondaryLabel),
            ),
          ],
          if (q.feedback.trim().isNotEmpty) ...[
            const SizedBox(height: 4),
            Text(
              '点评：${q.feedback}',
              style: IosText.caption1(color: p.label),
            ),
          ],
        ],
      ),
    );
  }

  Widget _buildKpiGrid(
    CelstPalette p,
    HistorySummaryStats stats, {
    required bool desktop,
  }) {
    final trendPositive = stats.trendDeltaPercent >= 0;
    final trendStr = stats.totalCount < 2
        ? '持平'
        : '${trendPositive ? '+' : ''}${stats.trendDeltaPercent.toStringAsFixed(0)}%';
    final cards = [
      _KpiItem(
        label: '练习总次数',
        value: '${stats.totalCount}',
        sub: '全卷 ${stats.fullCount} · 特训 ${stats.totalCount - stats.fullCount}',
        icon: Icons.check_circle_outline_rounded,
        color: p.accent,
      ),
      _KpiItem(
        label: '历史最高',
        value: stats.bestFullScore20 > 0
            ? '${stats.bestFullScore20.toStringAsFixed(0)} / 20'
            : '${stats.bestPercent.round()}%',
        sub: '最高得分率 ${stats.bestPercent.round()}%',
        icon: Icons.emoji_events_outlined,
        color: p.orange,
      ),
      _KpiItem(
        label: '近 5 次均分',
        value: '${stats.recentAvgPercent.round()}%',
        sub: '趋势 $trendStr',
        icon: trendPositive
            ? Icons.trending_up_rounded
            : Icons.trending_down_rounded,
        color: trendPositive ? p.green : p.red,
      ),
      _KpiItem(
        label: '累计时长',
        value: _formatTotalMinutes(stats.totalElapsedMs),
        sub: '连续 ${stats.streakDays} 天',
        icon: Icons.local_fire_department_outlined,
        color: p.indigo,
      ),
    ];

    if (desktop) {
      return Row(
        children: [
          for (var i = 0; i < cards.length; i++) ...[
            Expanded(child: _kpiCard(p, cards[i])),
            if (i < cards.length - 1) const SizedBox(width: 12),
          ],
        ],
      );
    }

    return Column(
      children: [
        Row(
          children: [
            Expanded(child: _kpiCard(p, cards[0])),
            const SizedBox(width: 10),
            Expanded(child: _kpiCard(p, cards[1])),
          ],
        ),
        const SizedBox(height: 10),
        Row(
          children: [
            Expanded(child: _kpiCard(p, cards[2])),
            const SizedBox(width: 10),
            Expanded(child: _kpiCard(p, cards[3])),
          ],
        ),
      ],
    );
  }

  Widget _kpiCard(CelstPalette p, _KpiItem item) {
    return GlassSurface(
      material: GlassMaterial.regular,
      shape: CelstShape.squircle(
        IosRadius.md,
        side: BorderSide(color: p.borderSubtle, width: 0.6),
      ),
      backdrop: false,
      sheen: false,
      elevated: false,
      padding: const EdgeInsets.all(14),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Row(
            children: [
              Icon(item.icon, size: 15, color: item.color),
              const SizedBox(width: 5),
              Expanded(
                child: Text(
                  item.label,
                  maxLines: 1,
                  overflow: TextOverflow.ellipsis,
                  style: IosText.caption1(color: p.secondaryLabel),
                ),
              ),
            ],
          ),
          const SizedBox(height: 6),
          Text(
            item.value,
            maxLines: 1,
            overflow: TextOverflow.ellipsis,
            style: IosText.title2(color: p.label).copyWith(
              fontWeight: FontWeight.w700,
              fontFeatures: IosText.tabular,
            ),
          ),
          const SizedBox(height: 2),
          Text(
            item.sub,
            maxLines: 1,
            overflow: TextOverflow.ellipsis,
            style: IosText.caption2(color: p.tertiaryLabel).copyWith(
              fontFeatures: IosText.tabular,
            ),
          ),
        ],
      ),
    );
  }

  Future<void> _openSectionTrainingPicker() async {
    final onTrain = widget.onTrainSection;
    if (onTrain == null) return;
    final chosen = await showSectionTrainingPickerSheet(context);
    if (chosen != null && mounted) {
      onTrain(chosen);
    }
  }

  Widget _buildEmptyState(CelstPalette p) {
    return GlassSurface(
      material: GlassMaterial.regular,
      shape: CelstShape.squircle(
        IosRadius.lg,
        side: BorderSide(color: p.borderSubtle, width: 0.6),
      ),
      backdrop: false,
      sheen: false,
      elevated: false,
      padding: const EdgeInsets.symmetric(horizontal: 24, vertical: 34),
      child: Column(
        children: [
          Container(
            width: 56,
            height: 56,
            alignment: Alignment.center,
            decoration: CelstShape.squircleDecoration(
              radius: IosRadius.md,
              color: p.teal.withValues(alpha: 0.14),
            ),
            child: Icon(Icons.insert_chart_outlined_rounded,
                size: 30, color: p.teal),
          ),
          const SizedBox(height: 14),
          Text('暂无练习记录', style: IosText.headline(color: p.label)),
          const SizedBox(height: 18),
          Wrap(
            spacing: 10,
            runSpacing: 10,
            alignment: WrapAlignment.center,
            children: [
              if (widget.onGoHome != null)
                SizedBox(
                  height: IosSpacing.s44,
                  child: PressableScale(
                    child: ElevatedButton.icon(
                      onPressed: widget.onGoHome,
                      icon: const Icon(Icons.mic_none_rounded, size: 18),
                      label: const CelstOpticalText('前往首页模考'),
                    ),
                  ),
                ),
              if (widget.onTrainSection != null)
                SizedBox(
                  height: IosSpacing.s44,
                  child: PressableScale(
                    child: ElevatedButton.icon(
                      onPressed: _openSectionTrainingPicker,
                      icon: const Icon(Icons.layers_rounded, size: 18),
                      label: const CelstOpticalText('前往板块特训'),
                    ),
                  ),
                ),
            ],
          ),
        ],
      ),
    );
  }

  @override
  Widget build(BuildContext context) {
    final p = CelstColors.of(context);
    final desktop = isDesktopLandscape(context);

    return AnimatedBuilder(
      animation: widget.historyStore,
      builder: (context, _) {
        final allEntries = widget.historyStore.activeEntries;
        final filtered = widget.historyStore.filteredBy(_activeFilter);
        final allStats = HistorySummaryStats.compute(allEntries);
        final filteredStats = HistorySummaryStats.compute(filtered);
        final trendEntries = _applyDateRange(filtered, _trendRange);
        final pieStats = HistorySummaryStats.compute(
          _applyDateRange(allEntries, _pieRange),
        );

        return ScrollConfiguration(
          behavior: ScrollConfiguration.of(context).copyWith(scrollbars: false),
          child: SingleChildScrollView(
            controller: widget.scrollController,
            physics: const TopClampingBouncingScrollPhysics(),
            padding: celstTabScrollPadding(context),
            child: Align(
              alignment: Alignment.topCenter,
              child: ConstrainedBox(
                constraints: BoxConstraints(maxWidth: celstTabMaxWidth(context)),
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.stretch,
                  children: [
                    CelstTabHeroCard(
                      leading: CelstTabHeroBadge.icon(
                        icon: Icons.bar_chart_rounded,
                        gradientColors: [p.teal, p.green],
                      ),
                      title: '历史成绩',
                      subtitle: widget.historyStore.syncing
                          ? '正在同步云端成绩...'
                          : (allEntries.isEmpty
                              ? ''
                              : '已记录 ${allEntries.length} 次练习 · 最高得分率 ${allStats.bestPercent.round()}%'),
                    ),
                    SizedBox(height: desktop ? 14 : 10),
                    if (allEntries.isEmpty)
                      _buildEmptyState(p)
                    else ...[
                      CelstChipStrip(
                        items: [
                          CelstChipItem(id: 'all', label: '全部 (${allEntries.length})'),
                          CelstChipItem(id: 'full', label: '全真模考 (${allStats.fullCount})'),
                          CelstChipItem(id: 'part_a', label: 'Part A (${allStats.partACount})'),
                          CelstChipItem(id: 'part_b', label: 'Part B (${allStats.partBCount})'),
                          CelstChipItem(id: 'part_c', label: 'Part C (${allStats.partCCount})'),
                        ],
                        selectedId: _filterKey,
                        horizontalPadding: 0,
                        compact: true,
                        onSelected: (k) => setState(() => _filterKey = k),
                      ),
                      const SizedBox(height: 12),
                      _buildKpiGrid(p, filteredStats, desktop: desktop),
                      const SizedBox(height: 14),
                      if (desktop)
                        IntrinsicHeight(
                          child: Row(
                            crossAxisAlignment: CrossAxisAlignment.stretch,
                            children: [
                              Expanded(
                                flex: 7,
                                child: ScoreTrendChart(
                                  entries: trendEntries,
                                  onPickDateRange: () =>
                                      unawaited(_pickDateRange(forTrend: true)),
                                  hasDateFilter: _trendRange != null,
                                ),
                              ),
                              const SizedBox(width: 14),
                              Expanded(
                                flex: 5,
                                child: ScoreDistributionPieChart(
                                  stats: pieStats,
                                  onPickDateRange: () =>
                                      unawaited(_pickDateRange(forTrend: false)),
                                  hasDateFilter: _pieRange != null,
                                ),
                              ),
                            ],
                          ),
                        )
                      else ...[
                        ScoreTrendChart(
                          entries: trendEntries,
                          compact: true,
                          onPickDateRange: () =>
                              unawaited(_pickDateRange(forTrend: true)),
                          hasDateFilter: _trendRange != null,
                        ),
                        const SizedBox(height: 12),
                        ScoreDistributionPieChart(
                          stats: pieStats,
                          compact: true,
                          onPickDateRange: () =>
                              unawaited(_pickDateRange(forTrend: false)),
                          hasDateFilter: _pieRange != null,
                        ),
                      ],
                      const SizedBox(height: 14),
                      SectionMasteryBars(
                        stats: allStats,
                        onTrainSection: widget.onTrainSection,
                      ),
                      const SizedBox(height: 14),
                      const SizedBox(height: 14),
                      Padding(
                        padding: const EdgeInsets.only(left: 4, bottom: 8),
                        child: Text(
                          '做题历史 (${filtered.length})',
                          style: IosText.caption1(color: p.secondaryLabel),
                        ),
                      ),
                      if (filtered.isEmpty)
                        GlassSurface(
                          backdrop: false,
                          shape: CelstShape.squircle(IosRadius.md),
                          padding: const EdgeInsets.all(18),
                          child: Text(
                            '当前筛选下暂无记录',
                            textAlign: TextAlign.center,
                            style: IosText.subheadline(color: p.secondaryLabel),
                          ),
                        )
                      else
                        CollapsibleHistoryList(
                          entries: filtered,
                          itemBuilder: (entry) {
                            final secColor = _sectionColor(entry.section, p);
                            final tierColor = _tierColor(entry.tier, p);
                            final scoreText = entry.section == ExamSection.full
                                ? '${entry.score20.toStringAsFixed(0)}/20'
                                : '${entry.effectiveScore.toStringAsFixed(1)}/${entry.effectiveFullScore.toStringAsFixed(0)}';
                            return Padding(
                            padding: const EdgeInsets.only(bottom: 10),
                            child: Dismissible(
                              key: ValueKey('history-entry-${entry.id}'),
                              direction: DismissDirection.horizontal,
                              background: Container(
                                alignment: Alignment.centerLeft,
                                padding: const EdgeInsets.symmetric(
                                  horizontal: IosSpacing.s20,
                                ),
                                decoration: CelstShape.squircleDecoration(
                                  radius: IosRadius.md,
                                  color: p.red,
                                ),
                                child: Row(
                                  mainAxisSize: MainAxisSize.min,
                                  children: [
                                    const Icon(
                                      Icons.delete_outline_rounded,
                                      size: 20,
                                      color: Colors.white,
                                    ),
                                    const SizedBox(width: 6),
                                    Text(
                                      '删除',
                                      style: IosText.subheadline(
                                        color: Colors.white,
                                      ).copyWith(fontWeight: FontWeight.w600),
                                    ),
                                  ],
                                ),
                              ),
                              secondaryBackground: Container(
                                alignment: Alignment.centerRight,
                                padding: const EdgeInsets.symmetric(
                                  horizontal: IosSpacing.s20,
                                ),
                                decoration: CelstShape.squircleDecoration(
                                  radius: IosRadius.md,
                                  color: p.indigo,
                                ),
                                child: Row(
                                  mainAxisSize: MainAxisSize.min,
                                  children: [
                                    Text(
                                      '归档',
                                      style: IosText.subheadline(
                                        color: Colors.white,
                                      ).copyWith(fontWeight: FontWeight.w600),
                                    ),
                                    const SizedBox(width: 6),
                                    const Icon(
                                      Icons.archive_outlined,
                                      size: 20,
                                      color: Colors.white,
                                    ),
                                  ],
                                ),
                              ),
                              onDismissed: (direction) {
                                if (direction == DismissDirection.endToStart) {
                                  _archiveEntryWithUndo(entry);
                                } else if (direction ==
                                    DismissDirection.startToEnd) {
                                  _deleteEntryWithUndo(entry);
                                }
                              },
                              child: GestureDetector(
                                onTap: () => _openEntryDetailSheet(entry),
                                onLongPress: () => _showEntryActions(entry),
                                child: GlassSurface(
                                  backdrop: false,
                                  shape: CelstShape.squircle(IosRadius.md),
                                  padding: const EdgeInsets.all(14),
                                  child: Row(
                                    children: [
                                      Container(
                                        width: 40,
                                        height: 40,
                                        alignment: Alignment.center,
                                        decoration: CelstShape.squircleDecoration(
                                          radius: IosRadius.sm,
                                          color: secColor.withValues(
                                            alpha: p.isDark ? 0.24 : 0.14,
                                          ),
                                        ),
                                        child: Icon(
                                          switch (entry.section) {
                                            ExamSection.full =>
                                              Icons.assignment_turned_in_rounded,
                                            ExamSection.partA =>
                                              Icons.record_voice_over_rounded,
                                            ExamSection.partB => Icons.forum_rounded,
                                            ExamSection.partC =>
                                              Icons.auto_stories_rounded,
                                          },
                                          size: 20,
                                          color: secColor,
                                        ),
                                      ),
                                      const SizedBox(width: 12),
                                      Expanded(
                                        child: Column(
                                          crossAxisAlignment:
                                              CrossAxisAlignment.start,
                                          children: [
                                            Text(
                                              entry.paperTitle,
                                              maxLines: 1,
                                              overflow: TextOverflow.ellipsis,
                                              style: IosText.subheadline(
                                                color: p.label,
                                              ).copyWith(
                                                fontWeight: FontWeight.w600,
                                              ),
                                            ),
                                            const SizedBox(height: 4),
                                            Wrap(
                                              spacing: 6,
                                              runSpacing: 4,
                                              crossAxisAlignment:
                                                  WrapCrossAlignment.center,
                                              children: [
                                                Container(
                                                  padding:
                                                      const EdgeInsets.symmetric(
                                                    horizontal: 6,
                                                    vertical: 2,
                                                  ),
                                                  decoration: BoxDecoration(
                                                    color: p.tertiaryFill,
                                                    borderRadius:
                                                        BorderRadius.circular(
                                                      IosRadius.xs,
                                                    ),
                                                  ),
                                                  child: Text(
                                                    entry.displaySourceLabel,
                                                    style: IosText.caption2(
                                                      color: p.secondaryLabel,
                                                    ).copyWith(height: 1.0),
                                                  ),
                                                ),
                                                Text(
                                                  '${entry.section.shortLabel} · ${_formatDateTime(entry.createdAt)}',
                                                  style: IosText.caption2(
                                                    color: p.secondaryLabel,
                                                  ),
                                                ),
                                              ],
                                            ),
                                            const SizedBox(height: 3),
                                            Text(
                                              'A:${entry.partA.toStringAsFixed(1)}  B:${entry.partB.toStringAsFixed(1)}  C:${entry.partC.toStringAsFixed(1)}  卷面:${entry.score60.toStringAsFixed(1)}/60',
                                              style: IosText.caption2(
                                                color: p.tertiaryLabel,
                                              ).copyWith(
                                                fontFeatures: IosText.tabular,
                                              ),
                                            ),
                                          ],
                                        ),
                                      ),
                                      const SizedBox(width: 8),
                                      Column(
                                        mainAxisSize: MainAxisSize.min,
                                        crossAxisAlignment:
                                            CrossAxisAlignment.end,
                                        children: [
                                          Text(
                                            scoreText,
                                            style: IosText.subheadline(
                                              color: p.label,
                                            ).copyWith(
                                              fontWeight: FontWeight.w700,
                                              fontFeatures: IosText.tabular,
                                            ),
                                          ),
                                          const SizedBox(height: 2),
                                          Text(
                                            entry.tier.label,
                                            style: IosText.caption2(
                                              color: tierColor,
                                            ).copyWith(
                                              fontWeight: FontWeight.w600,
                                            ),
                                          ),
                                        ],
                                      ),
                                    ],
                                  ),
                                ),
                              ),
                            ),
                          );
                        },
                      ),
                    ],
                    if (widget.historyStore.lastError != null) ...[
                      const SizedBox(height: 10),
                      Text(
                        widget.historyStore.lastError!,
                        textAlign: TextAlign.center,
                        style: IosText.caption1(color: p.secondaryLabel),
                      ),
                    ],
                  ],
                ),
              ),
            ),
          ),
        );
      },
    );
  }
}

class _KpiItem {
  final String label;
  final String value;
  final String sub;
  final IconData icon;
  final Color color;

  const _KpiItem({
    required this.label,
    required this.value,
    required this.sub,
    required this.icon,
    required this.color,
  });
}
