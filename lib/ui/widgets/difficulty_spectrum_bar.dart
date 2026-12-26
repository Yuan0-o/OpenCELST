import 'dart:math' as math;

import 'package:flutter/material.dart';

import '../../core/ai/ai_paper_service.dart';
import '../theme/celst_theme.dart';

/// Four-segment horizontal difficulty progress bar inspired by modern AI
/// reasoning-effort selectors, featuring a flowing multi-color gradient
/// tailored to each difficulty tier from left (basic) to right (challenge).
class DifficultySpectrumBar extends StatefulWidget {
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

  static List<Color> _gradientColorsFor(ExamDifficulty d) => switch (d) {
        ExamDifficulty.basic => const [
            Color(0xFF10B981),
            Color(0xFF06B6D4),
            Color(0xFF38BDF8),
            Color(0xFF10B981),
          ],
        ExamDifficulty.standard => const [
            Color(0xFF2563EB),
            Color(0xFF38BDF8),
            Color(0xFF6366F1),
            Color(0xFF2563EB),
          ],
        ExamDifficulty.advanced => const [
            Color(0xFF6366F1),
            Color(0xFFA855F7),
            Color(0xFFEC4899),
            Color(0xFF6366F1),
          ],
        ExamDifficulty.challenge => const [
            Color(0xFF9333EA),
            Color(0xFFEC4899),
            Color(0xFFF97316),
            Color(0xFFEF4444),
            Color(0xFF9333EA),
          ],
      };

  static Color _accentFor(ExamDifficulty d) => switch (d) {
        ExamDifficulty.basic => const Color(0xFF059669),
        ExamDifficulty.standard => const Color(0xFF2563EB),
        ExamDifficulty.advanced => const Color(0xFF9333EA),
        ExamDifficulty.challenge => const Color(0xFFEA580C),
      };

  void _selectAtDx(double dx, double width) {
    if (!widget.enabled || widget.onChanged == null || width <= 0) return;
    final ratio = (dx / width).clamp(0.0, 0.9999);
    final idx = (ratio * ExamDifficulty.values.length).floor();
    final next = ExamDifficulty.values[idx];
    if (next != widget.value) {
      widget.onChanged!(next);
    }
  }

  @override
  Widget build(BuildContext context) {
    const levels = ExamDifficulty.values;
    final p = CelstColors.of(context);
    final selectedIdx = levels.indexOf(widget.value);
    final accent = _accentFor(widget.value);
    final colors = _gradientColorsFor(widget.value);

    return Column(
      mainAxisSize: MainAxisSize.min,
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        LayoutBuilder(
          builder: (context, constraints) {
            final trackWidth = constraints.maxWidth;
            final segWidth = trackWidth / levels.length;
            final fillRatio = (selectedIdx + 1) / levels.length;
            const trackHeight = 16.0;
            const thumbSize = 22.0;
            final thumbCenterX = (trackWidth * fillRatio)
                .clamp(thumbSize / 2, math.max(thumbSize / 2, trackWidth - thumbSize / 2));

            return GestureDetector(
              behavior: HitTestBehavior.opaque,
              onTapDown: widget.enabled
                  ? (d) => _selectAtDx(d.localPosition.dx, trackWidth)
                  : null,
              onHorizontalDragUpdate: widget.enabled
                  ? (d) => _selectAtDx(d.localPosition.dx, trackWidth)
                  : null,
              child: SizedBox(
                height: 30,
                child: AnimatedBuilder(
                  animation: _flowCtrl,
                  builder: (context, _) {
                    final shift = _flowCtrl.value * 2.0;
                    return Stack(
                      alignment: Alignment.centerLeft,
                      clipBehavior: Clip.none,
                      children: [
                        // Base 4-segment track
                        Container(
                          height: trackHeight,
                          decoration: BoxDecoration(
                            color: p.progressTrack,
                            borderRadius: BorderRadius.circular(999),
                            border: Border.all(color: p.border),
                          ),
                        ),
                        // Flowing gradient fill across selected segments
                        AnimatedContainer(
                          duration: const Duration(milliseconds: 260),
                          curve: Curves.easeOutCubic,
                          width: (trackWidth * fillRatio).clamp(trackHeight, trackWidth),
                          height: trackHeight,
                          decoration: BoxDecoration(
                            borderRadius: BorderRadius.circular(999),
                            gradient: LinearGradient(
                              begin: Alignment(-1.0 + shift, 0),
                              end: Alignment(1.0 + shift, 0),
                              tileMode: TileMode.mirror,
                              colors: colors,
                            ),
                            boxShadow: [
                              BoxShadow(
                                color: accent.withValues(alpha: 0.34),
                                blurRadius: 10,
                                offset: const Offset(0, 2),
                              ),
                            ],
                          ),
                        ),
                        // Crisp 4-segment dividers
                        for (var i = 1; i < levels.length; i++)
                          Positioned(
                            left: segWidth * i - 1,
                            child: IgnorePointer(
                              child: Container(
                                width: 2,
                                height: trackHeight,
                                color: (p.isDark ? Colors.black : Colors.white)
                                    .withValues(alpha: p.isDark ? 0.55 : 0.85),
                              ),
                            ),
                          ),
                        // Indicator thumb
                        AnimatedPositioned(
                          duration: const Duration(milliseconds: 240),
                          curve: Curves.easeOutCubic,
                          left: thumbCenterX - thumbSize / 2,
                          child: Container(
                            width: thumbSize,
                            height: thumbSize,
                            decoration: BoxDecoration(
                              shape: BoxShape.circle,
                              color: p.surface,
                              border: Border.all(color: accent, width: 3),
                              boxShadow: [
                                BoxShadow(
                                  color: accent.withValues(alpha: 0.35),
                                  blurRadius: 8,
                                  offset: const Offset(0, 2),
                                ),
                              ],
                            ),
                          ),
                        ),
                      ],
                    );
                  },
                ),
              ),
            );
          },
        ),
        const SizedBox(height: 8),
        Row(
          children: List.generate(levels.length, (i) {
            final d = levels[i];
            final active = i == selectedIdx;
            final tierAccent = _accentFor(d);
            return Expanded(
              child: GestureDetector(
                behavior: HitTestBehavior.opaque,
                onTap: widget.enabled && widget.onChanged != null
                    ? () => widget.onChanged!(d)
                    : null,
                child: Padding(
                  padding: const EdgeInsets.symmetric(vertical: 2),
                  child: Text(
                    d.label,
                    textAlign: TextAlign.center,
                    maxLines: 1,
                    overflow: TextOverflow.ellipsis,
                    style: TextStyle(
                      fontSize: 12,
                      fontWeight: active ? FontWeight.w800 : FontWeight.w500,
                      color: active ? tierAccent : p.textMuted,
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
