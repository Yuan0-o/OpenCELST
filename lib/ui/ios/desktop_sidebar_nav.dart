import 'package:flutter/material.dart';

import '../theme/celst_theme.dart';
import '../theme/ios_tokens.dart';
import '../theme/squircle.dart';
import '../widgets/floating_glass_nav_bar.dart';
import 'glass_surface.dart';

/// Collapsible frosted Liquid Glass left sidebar for desktop / tablet-landscape
/// layouts. Starts collapsed (`64px` rail) and smoothly animates to `212px`,
/// pushing sibling content right rather than overlapping it.
class DesktopSidebarNav extends StatelessWidget {
  static const double collapsedWidth = 64.0;
  static const double expandedWidth = 212.0;
  static const Key toggleButtonKey = Key('desktop-sidebar-toggle');
  static const Key brandTitleKey = Key('desktop-sidebar-brand-title');

  final List<FloatingNavItem> items;
  final int currentIndex;
  final ValueChanged<int> onTap;
  final bool expanded;
  final VoidCallback onToggleExpanded;

  const DesktopSidebarNav({
    super.key,
    required this.items,
    required this.currentIndex,
    required this.onTap,
    required this.expanded,
    required this.onToggleExpanded,
  });

  @override
  Widget build(BuildContext context) {
    final p = CelstColors.of(context);
    final width = expanded ? expandedWidth : collapsedWidth;

    return AnimatedContainer(
      duration: const Duration(milliseconds: 240),
      curve: Curves.easeOutCubic,
      width: width,
      child: GlassSurface(
        material: GlassMaterial.chrome,
        shape: const RoundedRectangleBorder(),
        sheen: false,
        elevated: false,
        child: Container(
          decoration: BoxDecoration(
            border: Border(
              right: BorderSide(color: p.separator, width: 0.5),
            ),
          ),
          child: SafeArea(
            right: false,
            child: LayoutBuilder(
              builder: (context, constraints) {
                final showExpanded = expanded && constraints.maxWidth >= 120;
                final toggleButton = MouseRegion(
                  cursor: SystemMouseCursors.click,
                  child: Material(
                    color: Colors.transparent,
                    child: InkWell(
                      key: toggleButtonKey,
                      mouseCursor: SystemMouseCursors.click,
                      onTap: onToggleExpanded,
                      borderRadius: BorderRadius.circular(IosRadius.sm),
                      child: Container(
                        width: 44,
                        height: 44,
                        decoration: CelstShape.squircleDecoration(
                          radius: IosRadius.sm,
                          color: p.fill.withValues(alpha: 0.45),
                        ),
                        child: Icon(
                          expanded
                              ? Icons.menu_open_rounded
                              : Icons.menu_rounded,
                          size: 20,
                          color: p.label,
                        ),
                      ),
                    ),
                  ),
                );
                return Column(
                  crossAxisAlignment: CrossAxisAlignment.stretch,
                  children: [
                    const SizedBox(height: 10),
                    Padding(
                      padding: showExpanded
                          ? const EdgeInsets.fromLTRB(16, 0, 12, 0)
                          : const EdgeInsets.symmetric(horizontal: 10),
                      child: showExpanded
                          ? Row(
                              crossAxisAlignment: CrossAxisAlignment.center,
                              children: [
                                Expanded(
                                  child: Text(
                                    'OpenCELST',
                                    key: brandTitleKey,
                                    maxLines: 1,
                                    overflow: TextOverflow.fade,
                                    softWrap: false,
                                    style: IosText.headline(color: p.label)
                                        .copyWith(
                                      fontWeight: FontWeight.w700,
                                      letterSpacing: -0.3,
                                    ),
                                  ),
                                ),
                                const SizedBox(width: 8),
                                toggleButton,
                              ],
                            )
                          : Align(
                              alignment: Alignment.center,
                              child: toggleButton,
                            ),
                    ),
                    const SizedBox(height: 12),
                    for (var i = 0; i < items.length; i++)
                      _SidebarItemRow(
                        item: items[i],
                        selected: i == currentIndex,
                        expanded: showExpanded,
                        onTap: () => onTap(i),
                      ),
                    const Spacer(),
                  ],
                );
              },
            ),
          ),
        ),
      ),
    );
  }
}

class _SidebarItemRow extends StatelessWidget {
  final FloatingNavItem item;
  final bool selected;
  final bool expanded;
  final VoidCallback onTap;

  const _SidebarItemRow({
    required this.item,
    required this.selected,
    required this.expanded,
    required this.onTap,
  });

  @override
  Widget build(BuildContext context) {
    final p = CelstColors.of(context);
    final fg = selected ? p.accent : p.secondaryLabel;
    final bg = selected
        ? p.accent.withValues(alpha: p.isDark ? 0.22 : 0.14)
        : Colors.transparent;

    return Padding(
      padding: EdgeInsets.symmetric(
        horizontal: expanded ? 10 : 8,
        vertical: 3,
      ),
      child: Tooltip(
        message: expanded ? '' : item.label,
        waitDuration: const Duration(milliseconds: 500),
        child: MouseRegion(
          cursor: SystemMouseCursors.click,
          child: Material(
            color: Colors.transparent,
            child: InkWell(
              key: Key('desktop-sidebar-item-${item.label}'),
              mouseCursor: SystemMouseCursors.click,
              onTap: onTap,
              borderRadius: BorderRadius.circular(IosRadius.md),
              child: AnimatedContainer(
                duration: const Duration(milliseconds: 180),
                height: 44,
                padding: EdgeInsets.symmetric(horizontal: expanded ? 12 : 0),
                decoration: CelstShape.squircleDecoration(
                  radius: IosRadius.md,
                  color: bg,
                ),
                child: Row(
                  mainAxisAlignment: expanded
                      ? MainAxisAlignment.start
                      : MainAxisAlignment.center,
                  children: [
                    Icon(
                      selected ? item.activeIcon : item.icon,
                      size: 21,
                      color: fg,
                    ),
                    if (expanded) ...[
                      const SizedBox(width: 12),
                      Expanded(
                        child: Text(
                          item.label,
                          maxLines: 1,
                          overflow: TextOverflow.fade,
                          softWrap: false,
                          style: IosText.subheadline(color: fg).copyWith(
                            fontWeight:
                                selected ? FontWeight.w700 : FontWeight.w500,
                          ),
                        ),
                      ),
                    ],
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
