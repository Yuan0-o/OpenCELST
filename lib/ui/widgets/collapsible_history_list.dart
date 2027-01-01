import 'package:flutter/material.dart';

import '../../core/history/exam_history_store.dart';
import '../theme/celst_theme.dart';
import '../theme/ios_tokens.dart';
import '../theme/squircle.dart';

/// Groups exam history entries into collapsible sections according to volume:
/// - `< 10` total items: flat list.
/// - `>= 10` items and `< 15` active days: collapsed by day (single-open accordion).
/// - `>= 15` active days and `< 6` active months: collapsed by month.
/// - `>= 6` active months: collapsed by year.
/// Days/months/years with zero entries are never rendered.
class CollapsibleHistoryList extends StatefulWidget {
  final List<ExamHistoryEntry> entries;
  final Widget Function(ExamHistoryEntry entry) itemBuilder;

  const CollapsibleHistoryList({
    super.key,
    required this.entries,
    required this.itemBuilder,
  });

  @override
  State<CollapsibleHistoryList> createState() => _CollapsibleHistoryListState();
}

enum _CollapseMode { flat, byDay, byMonth, byYear }

class _CollapsibleHistoryListState extends State<CollapsibleHistoryList> {
  String? _expandedKey;

  String _dayKey(DateTime dt) {
    final l = dt.toLocal();
    return '${l.year}-${l.month.toString().padLeft(2, '0')}-${l.day.toString().padLeft(2, '0')}';
  }

  String _monthKey(DateTime dt) {
    final l = dt.toLocal();
    return '${l.year}-${l.month.toString().padLeft(2, '0')}';
  }

  String _yearKey(DateTime dt) => '${dt.toLocal().year}';

  String _labelForKey(_CollapseMode mode, String key) {
    return switch (mode) {
      _CollapseMode.byDay => key,
      _CollapseMode.byMonth => '${key.replaceAll('-', ' 年 ')} 月',
      _CollapseMode.byYear => '$key 年',
      _CollapseMode.flat => key,
    };
  }

  _CollapseMode _resolveMode(List<ExamHistoryEntry> items) {
    if (items.length < 10) return _CollapseMode.flat;
    final months = <String>{for (final e in items) _monthKey(e.createdAt)};
    if (months.length >= 6) return _CollapseMode.byYear;
    final days = <String>{for (final e in items) _dayKey(e.createdAt)};
    if (days.length >= 15) return _CollapseMode.byMonth;
    return _CollapseMode.byDay;
  }

  @override
  Widget build(BuildContext context) {
    final items = widget.entries;
    if (items.isEmpty) return const SizedBox.shrink();

    final mode = _resolveMode(items);
    if (mode == _CollapseMode.flat) {
      return Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          for (final e in items) widget.itemBuilder(e),
        ],
      );
    }

    final groups = <String, List<ExamHistoryEntry>>{};
    for (final e in items) {
      final k = switch (mode) {
        _CollapseMode.byDay => _dayKey(e.createdAt),
        _CollapseMode.byMonth => _monthKey(e.createdAt),
        _CollapseMode.byYear => _yearKey(e.createdAt),
        _CollapseMode.flat => '',
      };
      groups.putIfAbsent(k, () => <ExamHistoryEntry>[]).add(e);
    }
    final sortedKeys = groups.keys.toList()..sort((a, b) => b.compareTo(a));
    final p = CelstColors.of(context);

    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        for (final key in sortedKeys) ...[
          Padding(
            padding: const EdgeInsets.only(bottom: 8),
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.stretch,
              children: [
                Material(
                  color: Colors.transparent,
                  child: InkWell(
                    borderRadius: BorderRadius.circular(IosRadius.md),
                    onTap: () {
                      setState(() {
                        _expandedKey = _expandedKey == key ? null : key;
                      });
                    },
                    child: Container(
                      padding: const EdgeInsets.symmetric(
                        horizontal: 14,
                        vertical: 11,
                      ),
                      decoration: CelstShape.squircleDecoration(
                        radius: IosRadius.md,
                        color: p.secondaryGroupedBg,
                        side: BorderSide(color: p.borderSubtle, width: 0.6),
                      ),
                      child: Row(
                        children: [
                          Icon(
                            _expandedKey == key
                                ? Icons.keyboard_arrow_down_rounded
                                : Icons.keyboard_arrow_right_rounded,
                            size: 20,
                            color: p.secondaryLabel,
                          ),
                          const SizedBox(width: 6),
                          Expanded(
                            child: Text(
                              _labelForKey(mode, key),
                              style: IosText.subheadline(color: p.label).copyWith(
                                fontWeight: FontWeight.w700,
                                fontFeatures: IosText.tabular,
                              ),
                            ),
                          ),
                          Container(
                            padding: const EdgeInsets.symmetric(
                              horizontal: 8,
                              vertical: 2,
                            ),
                            decoration: BoxDecoration(
                              color: p.fill,
                              borderRadius:
                                  BorderRadius.circular(IosRadius.capsule),
                            ),
                            child: Text(
                              '${groups[key]!.length}',
                              style: IosText.caption2(color: p.secondaryLabel)
                                  .copyWith(
                                fontWeight: FontWeight.w700,
                                fontFeatures: IosText.tabular,
                              ),
                            ),
                          ),
                        ],
                      ),
                    ),
                  ),
                ),
                AnimatedCrossFade(
                  duration: const Duration(milliseconds: 200),
                  crossFadeState: _expandedKey == key
                      ? CrossFadeState.showSecond
                      : CrossFadeState.showFirst,
                  firstChild: const SizedBox.shrink(),
                  secondChild: Padding(
                    padding: const EdgeInsets.only(top: 8),
                    child: Column(
                      crossAxisAlignment: CrossAxisAlignment.stretch,
                      children: [
                        for (final entry in groups[key]!)
                          widget.itemBuilder(entry),
                      ],
                    ),
                  ),
                ),
              ],
            ),
          ),
        ],
      ],
    );
  }
}
