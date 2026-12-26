import 'package:flutter/material.dart';

import '../theme/celst_theme.dart';
import '../theme/ios_tokens.dart';
import 'glass_button.dart';

/// Descriptor for a single segment inside [CelstSegmentedControl].
class CelstSegment<T> {
  final T value;
  final String label;
  final IconData? icon;

  const CelstSegment({
    required this.value,
    required this.label,
    this.icon,
  });
}

/// iOS-style capsule segmented control with sliding white/graphite thumb.
/// Uses [InkWell] per segment so widget tests querying `InkWell` by label work.
class CelstSegmentedControl<T> extends StatelessWidget {
  final List<CelstSegment<T>> segments;
  final T value;
  final ValueChanged<T>? onChanged;
  final double height;

  const CelstSegmentedControl({
    super.key,
    required this.segments,
    required this.value,
    required this.onChanged,
    this.height = 38.0,
  });

  @override
  Widget build(BuildContext context) {
    if (segments.isEmpty) return const SizedBox.shrink();
    final p = CelstColors.of(context);
    final disableAnim = MediaQuery.maybeDisableAnimationsOf(context) ?? false;
    final activeIdx = segments
        .indexWhere((s) => s.value == value)
        .clamp(0, segments.length - 1);

    return Container(
      height: height,
      padding: const EdgeInsets.all(3),
      decoration: BoxDecoration(
        color: p.fill,
        borderRadius: BorderRadius.circular(IosRadius.capsule),
      ),
      child: LayoutBuilder(
        builder: (context, constraints) {
          final segWidth = constraints.maxWidth / segments.length;
          return Stack(
            children: [
              AnimatedPositioned(
                duration: disableAnim
                    ? Duration.zero
                    : const Duration(milliseconds: 240),
                curve: Curves.easeOutCubic,
                left: activeIdx * segWidth,
                top: 0,
                bottom: 0,
                width: segWidth,
                child: IgnorePointer(
                  child: DecoratedBox(
                    decoration: BoxDecoration(
                      color: p.isDark
                          ? IosColors.segmentThumbDark
                          : Colors.white,
                      borderRadius: BorderRadius.circular(IosRadius.capsule),
                      boxShadow: [
                        BoxShadow(
                          color: Colors.black
                              .withValues(alpha: p.isDark ? 0.32 : 0.12),
                          blurRadius: 6,
                          offset: const Offset(0, 2),
                        ),
                      ],
                    ),
                  ),
                ),
              ),
              Row(
                children: List.generate(segments.length, (i) {
                  final seg = segments[i];
                  final active = i == activeIdx;
                  final fg = active ? p.label : p.secondaryLabel;
                  return Expanded(
                    child: MouseRegion(
                      cursor: onChanged != null
                          ? SystemMouseCursors.click
                          : SystemMouseCursors.basic,
                      child: InkWell(
                        borderRadius: BorderRadius.circular(IosRadius.capsule),
                        onTap: onChanged == null
                            ? null
                            : () {
                                if (seg.value != value) {
                                  triggerIosHaptic(selection: true);
                                  onChanged!(seg.value);
                                }
                              },
                        child: Center(
                          child: Padding(
                            padding: const EdgeInsets.symmetric(horizontal: 6),
                            child: Row(
                              mainAxisSize: MainAxisSize.min,
                              mainAxisAlignment: MainAxisAlignment.center,
                              children: [
                                if (seg.icon != null) ...[
                                  Icon(seg.icon, size: 15, color: fg),
                                  const SizedBox(width: 4),
                                ],
                                Flexible(
                                  child: Text(
                                    seg.label,
                                    maxLines: 1,
                                    overflow: TextOverflow.ellipsis,
                                    style: IosText.footnote(color: fg).copyWith(
                                      fontWeight: active
                                          ? FontWeight.w600
                                          : FontWeight.w500,
                                    ),
                                  ),
                                ),
                              ],
                            ),
                          ),
                        ),
                      ),
                    ),
                  );
                }),
              ),
            ],
          );
        },
      ),
    );
  }
}
