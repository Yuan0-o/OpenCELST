import 'dart:math' as math;

import 'package:flutter/material.dart';

import '../ios/ios_ui.dart';
import '../theme/celst_theme.dart';
import '../theme/desktop_perf.dart';
import '../theme/ios_tokens.dart';

/// Height of the floating frosted glass navigation pill (excluding safe area & margin).
const double kFloatingNavBarHeight = 64.0;

/// Bottom distance from screen bottom to the floating capsule (1.15x base clearance).
double floatingNavBottomOffset(BuildContext context) {
  final bottomInset = MediaQuery.paddingOf(context).bottom;
  final baseGap = isDesktopLandscape(context) ? 16.0 : 12.0;
  return (bottomInset + baseGap) * 1.15;
}

/// Bottom padding for scrollable bodies so content clears the floating glass nav bar
/// and the system home indicator / gesture bar on all platforms.
double floatingNavBottomClearance(BuildContext context) {
  return floatingNavBottomOffset(context) + kFloatingNavBarHeight + 16.0;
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

/// iOS 26 Liquid Glass floating bottom navigation bar with a frosted chrome pill,
/// sliding liquid droplet capsule indicator, and full safe-area clearance.
///
/// Invariant: contains exactly one [BackdropFilter] and one [MouseRegion] per item (4) slots.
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
    final p = CelstColors.of(context);
    final spec = GlassSpec.of(GlassMaterial.chrome);
    final clampedIndex = selectedIndex.clamp(0, items.length - 1);
    final disableAnim = MediaQuery.maybeDisableAnimationsOf(context) ?? false;

    final pill = Container(
      height: kFloatingNavBarHeight,
      decoration: BoxDecoration(
        borderRadius: BorderRadius.circular(32),
        boxShadow: [
          BoxShadow(
            color: spec.shadow(isDark: p.isDark),
            blurRadius: 28,
            spreadRadius: -4,
            offset: const Offset(0, 10),
          ),
          BoxShadow(
            color: p.accent.withValues(alpha: p.isDark ? 0.14 : 0.08),
            blurRadius: 16,
            offset: const Offset(0, 2),
          ),
        ],
      ),
      child: ClipRRect(
        borderRadius: BorderRadius.circular(32),
        child: BackdropFilter(
          enabled: !isLowEffectsDesktop,
          filter: buildGlassImageFilter(
            sigma: spec.blurSigma,
            saturate: spec.saturate,
          ),
          child: DecoratedBox(
            decoration: BoxDecoration(
              borderRadius: BorderRadius.circular(32),
              color: spec.tint(isDark: p.isDark),
              border: Border.all(
                color: spec.border(isDark: p.isDark),
                width: 0.9,
              ),
            ),
            child: Stack(
              children: [
                Positioned(
                  top: 0,
                  left: 20,
                  right: 20,
                  height: 20,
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
                            spec.sheen(isDark: p.isDark),
                            spec.sheen(isDark: p.isDark).withValues(alpha: 0.0),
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
                            duration: disableAnim
                                ? Duration.zero
                                : const Duration(milliseconds: 300),
                            curve: Curves.easeOutCubic,
                            left: clampedIndex * slotWidth,
                            top: 0,
                            bottom: 0,
                            width: slotWidth,
                            child: IgnorePointer(
                              child: DecoratedBox(
                                decoration: BoxDecoration(
                                  borderRadius: BorderRadius.circular(27),
                                  gradient: LinearGradient(
                                    begin: Alignment.topCenter,
                                    end: Alignment.bottomCenter,
                                    colors: [
                                      p.glassPillStart,
                                      p.glassPillEnd,
                                    ],
                                  ),
                                  border: Border.all(
                                    color: p.glassPillBorder,
                                    width: 0.7,
                                  ),
                                  boxShadow: [
                                    BoxShadow(
                                      color: Colors.black.withValues(
                                        alpha: p.isDark ? 0.28 : 0.08,
                                      ),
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
                              return Expanded(
                                child: _FloatingNavSlot(
                                  item: item,
                                  selected: selected,
                                  palette: p,
                                  onTap: () {
                                    if (!selected) {
                                      triggerIosHaptic(selection: true);
                                    }
                                    onSelected(i);
                                  },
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
        bottom: floatingNavBottomOffset(context),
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

class _FloatingNavSlot extends StatefulWidget {
  final FloatingNavItem item;
  final bool selected;
  final CelstPalette palette;
  final VoidCallback onTap;

  const _FloatingNavSlot({
    required this.item,
    required this.selected,
    required this.palette,
    required this.onTap,
  });

  @override
  State<_FloatingNavSlot> createState() => _FloatingNavSlotState();
}

class _FloatingNavSlotState extends State<_FloatingNavSlot> {
  bool _hovered = false;

  @override
  Widget build(BuildContext context) {
    final p = widget.palette;
    final selected = widget.selected;
    final fgColor = selected ? p.accent : p.secondaryLabel;
    final showHover = _hovered && !selected;

    return Semantics(
      button: true,
      selected: selected,
      label: widget.item.label,
      child: MouseRegion(
        cursor: SystemMouseCursors.click,
        onEnter: (_) {
          if (!_hovered) setState(() => _hovered = true);
        },
        onExit: (_) {
          if (_hovered) setState(() => _hovered = false);
        },
        child: GestureDetector(
          behavior: HitTestBehavior.opaque,
          onTap: widget.onTap,
          child: AnimatedContainer(
            duration: const Duration(milliseconds: 160),
            curve: Curves.easeOutCubic,
            decoration: BoxDecoration(
              borderRadius: BorderRadius.circular(27),
              color: showHover
                  ? p.accent.withValues(alpha: p.isDark ? 0.12 : 0.06)
                  : Colors.transparent,
            ),
            child: Center(
              child: Padding(
                padding: const EdgeInsets.symmetric(horizontal: 4),
                child: Column(
                  mainAxisSize: MainAxisSize.min,
                  children: [
                    AnimatedScale(
                      scale: selected ? 1.06 : 1.0,
                      duration: const Duration(milliseconds: 220),
                      curve: Curves.easeOutBack,
                      child: Icon(
                        selected ? widget.item.activeIcon : widget.item.icon,
                        size: 21,
                        color: fgColor,
                      ),
                    ),
                    const SizedBox(height: 2),
                    Text(
                      widget.item.label,
                      maxLines: 1,
                      overflow: TextOverflow.ellipsis,
                      style: IosText.caption2(color: fgColor).copyWith(
                        height: 1.15,
                        fontWeight:
                            selected ? FontWeight.w600 : FontWeight.w500,
                      ),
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
