import 'package:flutter/material.dart';

import '../../core/ai/ai_paper_service.dart';
import '../ios/glass_button.dart';
import '../theme/celst_theme.dart';
import '../theme/ios_tokens.dart';

/// Four-tier iOS difficulty slider with a slim 6pt track, 4 centered tick dots,
/// and a 28pt white circular thumb centered directly above the active tier label.
///
/// Deliberately avoids [LayoutBuilder] so it stays safe inside [AlertDialog]'s
/// intrinsic width measurement.
class DifficultySpectrumBar extends StatefulWidget {
  static const Key thumbKey = Key('difficulty-spectrum-thumb');

  final ExamDifficulty value;
  final ValueChanged<ExamDifficulty>? onChanged;
  final bool enabled;

  const DifficultySpectrumBar({
    super.key,
    required this.value,
    required this.onChanged,
    this.enabled = true,
  });

  @override
  State<DifficultySpectrumBar> createState() => _DifficultySpectrumBarState();
}

class _DifficultySpectrumBarState extends State<DifficultySpectrumBar>
    with SingleTickerProviderStateMixin {
  late final AnimationController _flowCtrl;
  final GlobalKey _trackKey = GlobalKey();

  @override
  void initState() {
    super.initState();
    _flowCtrl = AnimationController(
      vsync: this,
      duration: const Duration(milliseconds: 2600),
    )..repeat();
  }

  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    final disableAnim = MediaQuery.maybeDisableAnimationsOf(context) ?? false;
    if (disableAnim && _flowCtrl.isAnimating) {
      _flowCtrl.stop();
    } else if (!disableAnim && !_flowCtrl.isAnimating) {
      _flowCtrl.repeat();
    }
  }

  @override
  void dispose() {
    _flowCtrl.dispose();
    super.dispose();
  }

  static List<Color> _gradientColorsFor(CelstPalette p, ExamDifficulty d) =>
      switch (d) {
        ExamDifficulty.basic => [p.green, p.teal, p.accent, p.green],
        ExamDifficulty.standard => [p.accent, p.teal, p.indigo, p.accent],
        ExamDifficulty.advanced => [p.indigo, p.pink, p.orange, p.indigo],
        ExamDifficulty.challenge => [
            p.indigo,
            p.pink,
            p.orange,
            p.red,
            p.indigo,
          ],
      };

  static Color _accentFor(CelstPalette p, ExamDifficulty d) => switch (d) {
        ExamDifficulty.basic => p.green,
        ExamDifficulty.standard => p.accent,
        ExamDifficulty.advanced => p.indigo,
        ExamDifficulty.challenge => p.red,
      };

  void _selectAtDx(double dx, double width) {
    if (!widget.enabled || widget.onChanged == null || width <= 0) return;
    final n = ExamDifficulty.values.length;
    final ratio = (dx / width).clamp(0.0, 1.0);
    // Snap to nearest tier center (i + 0.5) / n
    final idx = (ratio * n - 0.5).round().clamp(0, n - 1);
    final next = ExamDifficulty.values[idx];
    if (next != widget.value) {
      triggerIosHaptic(selection: true);
      widget.onChanged!(next);
    }
  }

  @override
  Widget build(BuildContext context) {
    const levels = ExamDifficulty.values;
    final p = CelstColors.of(context);
    final selectedIdx = levels.indexOf(widget.value);
    final accent = _accentFor(p, widget.value);
    final colors = _gradientColorsFor(p, widget.value);
    final disableAnim = MediaQuery.maybeDisableAnimationsOf(context) ?? false;
    final targetCenterRatio = (selectedIdx + 0.5) / levels.length;

    const trackHeight = 6.0;
    const thumbSize = 28.0;

    return Column(
      mainAxisSize: MainAxisSize.min,
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        GestureDetector(
          behavior: HitTestBehavior.opaque,
          onTapDown: widget.enabled
              ? (d) {
                  final box = _trackKey.currentContext?.findRenderObject()
                      as RenderBox?;
                  _selectAtDx(d.localPosition.dx, box?.size.width ?? 0);
                }
              : null,
          onHorizontalDragUpdate: widget.enabled
              ? (d) {
                  final box = _trackKey.currentContext?.findRenderObject()
                      as RenderBox?;
                  _selectAtDx(d.localPosition.dx, box?.size.width ?? 0);
                }
              : null,
          child: SizedBox(
            key: _trackKey,
            height: IosSpacing.s44,
            child: TweenAnimationBuilder<double>(
              tween: Tween<double>(end: targetCenterRatio),
              duration: disableAnim
                  ? Duration.zero
                  : const Duration(milliseconds: 240),
              curve: Curves.easeOutCubic,
              builder: (context, centerRatio, _) {
                return AnimatedBuilder(
                  animation: _flowCtrl,
                  builder: (context, _) {
                    final shift = _flowCtrl.value * 2.0;
                    return Stack(
                      alignment: Alignment.centerLeft,
                      clipBehavior: Clip.none,
                      children: [
                        // Full-width slim capsule track
                        Container(
                          height: trackHeight,
                          decoration: BoxDecoration(
                            color: p.fill,
                            borderRadius:
                                BorderRadius.circular(IosRadius.capsule),
                          ),
                        ),
                        // Active gradient fill extending from left edge to thumb center
                        FractionallySizedBox(
                          widthFactor: centerRatio.clamp(0.01, 1.0),
                          child: Container(
                            height: trackHeight,
                            decoration: BoxDecoration(
                              borderRadius:
                                  BorderRadius.circular(IosRadius.capsule),
                              gradient: LinearGradient(
                                begin: Alignment(-1.0 + shift, 0),
                                end: Alignment(1.0 + shift, 0),
                                tileMode: TileMode.mirror,
                                colors: colors,
                              ),
                            ),
                          ),
                        ),
                        // Four subtle tick dots aligned with each tier center (i + 0.5) / n
                        IgnorePointer(
                          child: Row(
                            children: List.generate(levels.length, (i) {
                              final filled = i <= selectedIdx;
                              return Expanded(
                                child: Center(
                                  child: Container(
                                    width: 4,
                                    height: 4,
                                    decoration: BoxDecoration(
                                      shape: BoxShape.circle,
                                      color: filled
                                          ? Colors.white.withValues(alpha: 0.72)
                                          : p.tertiaryLabel,
                                    ),
                                  ),
                                ),
                              );
                            }),
                          ),
                        ),
                        // 28pt white circular thumb centered at x = centerRatio * W
                        // Using a zero-width anchor at the right edge of FractionallySizedBox
                        // guarantees 0px error against the centered label Row below.
                        FractionallySizedBox(
                          widthFactor: centerRatio.clamp(0.01, 1.0),
                          child: Align(
                            alignment: Alignment.centerRight,
                            child: SizedBox(
                              width: 0,
                              height: thumbSize,
                              child: OverflowBox(
                                minWidth: thumbSize,
                                maxWidth: thumbSize,
                                minHeight: thumbSize,
                                maxHeight: thumbSize,
                                alignment: Alignment.center,
                                child: Container(
                                  key: DifficultySpectrumBar.thumbKey,
                                  width: thumbSize,
                                  height: thumbSize,
                                  decoration: BoxDecoration(
                                    shape: BoxShape.circle,
                                    color: Colors.white,
                                    border: Border.all(
                                      color: p.separator.withValues(alpha: 0.45),
                                      width: 0.5,
                                    ),
                                    boxShadow: [
                                      BoxShadow(
                                        color:
                                            Colors.black.withValues(alpha: 0.18),
                                        blurRadius: 6,
                                        offset: const Offset(0, 2),
                                      ),
                                      BoxShadow(
                                        color: accent.withValues(alpha: 0.16),
                                        blurRadius: 8,
                                        offset: const Offset(0, 2),
                                      ),
                                    ],
                                  ),
                                ),
                              ),
                            ),
                          ),
                        ),
                      ],
                    );
                  },
                );
              },
            ),
          ),
        ),
        const SizedBox(height: IosSpacing.s4),
        Row(
          children: List.generate(levels.length, (i) {
            final d = levels[i];
            final active = i == selectedIdx;
            final tierAccent = _accentFor(p, d);
            return Expanded(
              child: GestureDetector(
                behavior: HitTestBehavior.opaque,
                onTap: widget.enabled && widget.onChanged != null
                    ? () {
                        triggerIosHaptic(selection: true);
                        widget.onChanged!(d);
                      }
                    : null,
                child: Padding(
                  padding: const EdgeInsets.symmetric(vertical: 4),
                  child: Text(
                    d.label,
                    textAlign: TextAlign.center,
                    maxLines: 1,
                    overflow: TextOverflow.ellipsis,
                    style: IosText.caption1(
                      color: active ? tierAccent : p.secondaryLabel,
                    ).copyWith(
                      fontWeight: active ? FontWeight.w700 : FontWeight.w500,
                    ),
                  ),
                ),
              ),
            );
          }),
        ),
      ],
    );
  }
}
