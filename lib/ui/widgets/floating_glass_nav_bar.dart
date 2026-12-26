import 'dart:math' as math;
import 'dart:ui';

import 'package:flutter/material.dart';

import '../theme/celst_theme.dart';

/// Height of the floating frosted glass navigation pill (excluding safe area & margin).
const double kFloatingNavBarHeight = 64.0;

/// Bottom padding for scrollable bodies so content clears the floating glass nav bar
/// and the system home indicator / gesture bar on all platforms.
double floatingNavBottomClearance(BuildContext context) {
  final bottomInset = MediaQuery.paddingOf(context).bottom;
  final floatGap = isDesktopLandscape(context) ? 16.0 : 12.0;
  return bottomInset + floatGap + kFloatingNavBarHeight + 16.0;
}

class FloatingNavItem {
  final String label;
  final IconData icon;
  final IconData activeIcon;

  const FloatingNavItem({
    required this.label,
    required this.icon,
    required this.activeIcon,
  });
}

/// Liquid frosted glass floating bottom navigation bar with a sliding icy capsule
/// indicator, specular sheen, and full safe-area / cutout clearance.
class FloatingGlassNavBar extends StatelessWidget {
  final int selectedIndex;
  final ValueChanged<int> onSelected;
  final List<FloatingNavItem> items;

  const FloatingGlassNavBar({
    super.key,
    required this.selectedIndex,
    required this.onSelected,
    required this.items,
  });

  @override
  Widget build(BuildContext context) {
    if (items.isEmpty) return const SizedBox.shrink();

    final safePad = MediaQuery.paddingOf(context);
    final desktop = isDesktopLandscape(context);
    final clampedIndex = selectedIndex.clamp(0, items.length - 1);

    final pill = Container(
      height: kFloatingNavBarHeight,
      decoration: BoxDecoration(
        borderRadius: BorderRadius.circular(32),
        boxShadow: [
          BoxShadow(
            color: const Color(0xFF0F2D5C).withValues(alpha: 0.14),
            blurRadius: 28,
            spreadRadius: -4,
            offset: const Offset(0, 10),
          ),
          BoxShadow(
            color: CelstColors.bluePrimary.withValues(alpha: 0.10),
            blurRadius: 12,
            offset: const Offset(0, 2),
          ),
        ],
      ),
      child: ClipRRect(
        borderRadius: BorderRadius.circular(32),
        child: BackdropFilter(
          filter: ImageFilter.blur(sigmaX: 24, sigmaY: 24),
          child: DecoratedBox(
            decoration: BoxDecoration(
              borderRadius: BorderRadius.circular(32),
              gradient: LinearGradient(
                begin: Alignment.topLeft,
                end: Alignment.bottomRight,
                colors: [
                  Colors.white.withValues(alpha: 0.78),
                  const Color(0xFFEDF5FF).withValues(alpha: 0.60),
                  Colors.white.withValues(alpha: 0.74),
                ],
                stops: const [0.0, 0.5, 1.0],
              ),
              border: Border.all(
                color: Colors.white.withValues(alpha: 0.88),
                width: 1.2,
              ),
            ),
            child: Stack(
              children: [
                Positioned(
                  top: 0,
                  left: 20,
                  right: 20,
                  height: 18,
                  child: IgnorePointer(
                    child: DecoratedBox(
                      decoration: BoxDecoration(
                        borderRadius: const BorderRadius.vertical(
                          top: Radius.circular(20),
                        ),
                        gradient: LinearGradient(
                          begin: Alignment.topCenter,
                          end: Alignment.bottomCenter,
                          colors: [
                            Colors.white.withValues(alpha: 0.55),
                            Colors.white.withValues(alpha: 0.0),
                          ],
                        ),
                      ),
                    ),
                  ),
                ),
                Padding(
                  padding: const EdgeInsets.all(5),
                  child: LayoutBuilder(
                    builder: (context, constraints) {
                      final slotWidth = constraints.maxWidth / items.length;
                      return Stack(
                        children: [
                          AnimatedPositioned(
                            duration: const Duration(milliseconds: 280),
                            curve: Curves.easeOutCubic,
                            left: clampedIndex * slotWidth,
                            top: 0,
                            bottom: 0,
                            width: slotWidth,
                            child: IgnorePointer(
                              child: DecoratedBox(
                                decoration: BoxDecoration(
                                  borderRadius: BorderRadius.circular(26),
                                  gradient: LinearGradient(
                                    begin: Alignment.topCenter,
                                    end: Alignment.bottomCenter,
                                    colors: [
                                      CelstColors.blueLight.withValues(alpha: 0.20),
                                      CelstColors.bluePrimary.withValues(alpha: 0.12),
                                    ],
                                  ),
                                  border: Border.all(
                                    color: Colors.white.withValues(alpha: 0.92),
                                    width: 1.0,
                                  ),
                                  boxShadow: [
                                    BoxShadow(
                                      color: CelstColors.bluePrimary.withValues(alpha: 0.16),
                                      blurRadius: 10,
                                      offset: const Offset(0, 2),
                                    ),
                                  ],
                                ),
                              ),
                            ),
                          ),
                          Row(
                            children: List.generate(items.length, (i) {
                              final item = items[i];
                              final selected = i == clampedIndex;
                              final fgColor = selected
                                  ? CelstColors.blueDark
                                  : CelstColors.textMuted;
                              return Expanded(
                                child: Semantics(
                                  button: true,
                                  selected: selected,
                                  label: item.label,
                                  child: GestureDetector(
                                    behavior: HitTestBehavior.opaque,
                                    onTap: () => onSelected(i),
                                    child: Center(
                                      child: Padding(
                                        padding: const EdgeInsets.symmetric(horizontal: 4),
                                        child: Column(
                                          mainAxisSize: MainAxisSize.min,
                                          children: [
                                            AnimatedScale(
                                              scale: selected ? 1.08 : 1.0,
                                              duration: const Duration(milliseconds: 220),
                                              curve: Curves.easeOutCubic,
                                              child: Icon(
                                                selected ? item.activeIcon : item.icon,
                                                size: 21,
                                                color: fgColor,
                                              ),
                                            ),
                                            const SizedBox(height: 2),
                                            Text(
                                              item.label,
                                              maxLines: 1,
                                              overflow: TextOverflow.ellipsis,
                                              style: TextStyle(
                                                fontSize: 11,
                                                height: 1.15,
                                                fontWeight: selected
                                                    ? FontWeight.w700
                                                    : FontWeight.w500,
                                                color: fgColor,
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
                ),
              ],
            ),
          ),
        ),
      ),
    );

    return Padding(
      padding: EdgeInsets.only(
        left: math.max(desktop ? 24.0 : 16.0, safePad.left),
        right: math.max(desktop ? 24.0 : 16.0, safePad.right),
        bottom: safePad.bottom + (desktop ? 16.0 : 12.0),
      ),
      child: Center(
        heightFactor: 1.0,
        child: ConstrainedBox(
          constraints: BoxConstraints(maxWidth: desktop ? 440.0 : 480.0),
          child: pill,
        ),
      ),
    );
  }
}
