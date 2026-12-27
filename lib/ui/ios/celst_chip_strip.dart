import 'package:flutter/material.dart';

import '../theme/celst_theme.dart';
import '../theme/ios_tokens.dart';
import 'glass_button.dart';

/// Item model for [CelstChipStrip].
class CelstChipItem {
  final String id;
  final String label;

  const CelstChipItem({
    required this.id,
    required this.label,
  });
}

/// iOS-styled horizontal capsule filter strip with edge-to-edge bleed,
/// dynamic edge fade masks, stable chip widths, and auto-scroll-into-view.
///
/// Uses [ChoiceChip] internally to preserve widget test finder compatibility.
class CelstChipStrip extends StatefulWidget {
  final List<CelstChipItem> items;
  final String selectedId;
  final ValueChanged<String> onSelected;
  final double horizontalPadding;
  final bool compact;

  const CelstChipStrip({
    super.key,
    required this.items,
    required this.selectedId,
    required this.onSelected,
    this.horizontalPadding = IosSpacing.s16,
    this.compact = false,
  });

  @override
  State<CelstChipStrip> createState() => _CelstChipStripState();
}

class _CelstChipStripState extends State<CelstChipStrip> {
  final ScrollController _scrollCtrl = ScrollController();
  final Map<String, GlobalKey> _itemKeys = {};
  bool _canScrollLeft = false;
  bool _canScrollRight = false;

  @override
  void initState() {
    super.initState();
    _scrollCtrl.addListener(_syncFadeEdges);
    WidgetsBinding.instance.addPostFrameCallback((_) {
      _syncFadeEdges();
      _ensureSelectedVisible(animate: false);
    });
  }

  @override
  void didUpdateWidget(covariant CelstChipStrip oldWidget) {
    super.didUpdateWidget(oldWidget);
    final validIds = widget.items.map((e) => e.id).toSet();
    _itemKeys.removeWhere((k, _) => !validIds.contains(k));
    if (oldWidget.selectedId != widget.selectedId ||
        oldWidget.items.length != widget.items.length) {
      WidgetsBinding.instance.addPostFrameCallback((_) {
        _syncFadeEdges();
        _ensureSelectedVisible(animate: oldWidget.selectedId != widget.selectedId);
      });
    }
  }

  @override
  void dispose() {
    _scrollCtrl
      ..removeListener(_syncFadeEdges)
      ..dispose();
    super.dispose();
  }

  GlobalKey _keyFor(String id) => _itemKeys.putIfAbsent(id, GlobalKey.new);

  void _syncFadeEdges() {
    if (!mounted || !_scrollCtrl.hasClients) return;
    final pos = _scrollCtrl.position;
    if (!pos.hasContentDimensions) return;
    final left = pos.extentBefore > 1.5;
    final right = pos.extentAfter > 1.5;
    if (left != _canScrollLeft || right != _canScrollRight) {
      setState(() {
        _canScrollLeft = left;
        _canScrollRight = right;
      });
    }
  }

  void _ensureSelectedVisible({required bool animate}) {
    if (!mounted) return;
    final ctx = _itemKeys[widget.selectedId]?.currentContext;
    if (ctx == null) return;
    final disableAnim = MediaQuery.maybeDisableAnimationsOf(context) ?? false;
    try {
      Scrollable.ensureVisible(
        ctx,
        alignment: 0.5,
        duration: (!animate || disableAnim)
            ? Duration.zero
            : const Duration(milliseconds: 260),
        curve: Curves.easeOutCubic,
      );
    } catch (_) {}
  }

  @override
  Widget build(BuildContext context) {
    final p = CelstColors.of(context);
    final labelStyle = widget.compact
        ? IosText.caption1()
        : IosText.footnote();

    Widget scroller = NotificationListener<ScrollMetricsNotification>(
      onNotification: (_) {
        _syncFadeEdges();
        return false;
      },
      child: SingleChildScrollView(
        controller: _scrollCtrl,
        scrollDirection: Axis.horizontal,
        padding: EdgeInsets.symmetric(
          horizontal: widget.horizontalPadding,
          vertical: 6,
        ),
        child: Row(
          mainAxisSize: MainAxisSize.min,
          children: List.generate(widget.items.length, (i) {
            final item = widget.items[i];
            final selected = item.id == widget.selectedId;
            return Padding(
              key: _keyFor(item.id),
              padding: EdgeInsets.only(
                right: i < widget.items.length - 1 ? IosSpacing.s8 : 0,
              ),
              child: PressableScale(
                child: DecoratedBox(
                  decoration: selected
                      ? ShapeDecoration(
                          shape: const StadiumBorder(),
                          shadows: [
                            BoxShadow(
                              color: p.accent.withValues(
                                alpha: p.isDark ? 0.34 : 0.24,
                              ),
                              blurRadius: 10,
                              offset: const Offset(0, 3),
                            ),
                          ],
                        )
                      : const BoxDecoration(),
                  child: ChoiceChip(
                    label: Text(
                      item.label,
                      style: labelStyle.copyWith(
                        fontWeight: FontWeight.w600,
                        color: selected ? Colors.white : p.label,
                        fontFeatures: IosText.tabular,
                      ),
                    ),
                    selected: selected,
                    showCheckmark: false,
                    materialTapTargetSize: MaterialTapTargetSize.padded,
                    visualDensity: const VisualDensity(vertical: -2),
                    labelPadding: const EdgeInsets.symmetric(
                      horizontal: IosSpacing.s12,
                      vertical: 0,
                    ),
                    padding: EdgeInsets.zero,
                    selectedColor: p.accent,
                    backgroundColor: p.fill,
                    side: BorderSide.none,
                    shape: const StadiumBorder(),
                    onSelected: (sel) {
                      if (sel && !selected) {
                        triggerIosHaptic(selection: true);
                        widget.onSelected(item.id);
                      }
                    },
                  ),
                ),
              ),
            );
          }),
        ),
      ),
    );

    if (_canScrollLeft || _canScrollRight) {
      scroller = ShaderMask(
        blendMode: BlendMode.dstIn,
        shaderCallback: (bounds) {
          final w = bounds.width;
          final fadeFrac = w > 0 ? (16.0 / w).clamp(0.02, 0.12) : 0.05;
          final stops = <double>[
            0.0,
            _canScrollLeft ? fadeFrac : 0.0,
            _canScrollRight ? (1.0 - fadeFrac) : 1.0,
            1.0,
          ];
          final colors = <Color>[
            _canScrollLeft ? Colors.transparent : Colors.white,
            Colors.white,
            Colors.white,
            _canScrollRight ? Colors.transparent : Colors.white,
          ];
          return LinearGradient(
            begin: Alignment.centerLeft,
            end: Alignment.centerRight,
            stops: stops,
            colors: colors,
          ).createShader(bounds);
        },
        child: scroller,
      );
    }

    return SizedBox(
      height: 44,
      child: scroller,
    );
  }
}
