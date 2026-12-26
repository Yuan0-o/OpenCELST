import 'package:flutter/material.dart';

import '../ios/ios_ui.dart';
import '../theme/celst_theme.dart';
import '../theme/ios_tokens.dart';
import '../theme/squircle.dart';
import 'floating_glass_nav_bar.dart';

/// Shared scroll padding for all four top-level tabs so the topmost hero card
/// starts at the exact same offset below [CelstTopBar] on every platform.
EdgeInsets celstTabScrollPadding(BuildContext context) {
  final desktop = isDesktopLandscape(context);
  return EdgeInsets.fromLTRB(
    desktop ? 24 : 16,
    desktop ? 20 : 16,
    desktop ? 24 : 16,
    floatingNavBottomClearance(context),
  );
}

/// Shared maximum content width for all four top-level tabs.
double celstTabMaxWidth(BuildContext context) {
  return isDesktopLandscape(context) ? kDesktopMaxWidth : 520.0;
}

/// Modern iOS frosted-glass top hero header card displayed immediately below
/// [CelstTopBar] across all four top-level tabs (`首页`, `板块特训`, `历史成绩`, `账号`).
class CelstTabHeroCard extends StatelessWidget {
  final IconData? icon;
  final Widget? leading;
  final String title;
  final String? badge;
  final String subtitle;
  final Widget? trailing;

  const CelstTabHeroCard({
    super.key,
    this.icon,
    this.leading,
    required this.title,
    this.badge,
    required this.subtitle,
    this.trailing,
  }) : assert(
          (icon != null) != (leading != null),
          'Provide exactly one of icon or leading.',
        );

  @override
  Widget build(BuildContext context) {
    final desktop = isDesktopLandscape(context);
    final p = CelstColors.of(context);
    final badgeText = badge;
    final iconBoxSize = desktop ? 52.0 : 48.0;

    return GlassSurface(
      material: GlassMaterial.regular,
      shape: CelstShape.squircle(
        IosRadius.lg,
        side: BorderSide(
          color: GlassSpec.of(GlassMaterial.regular).border(isDark: p.isDark),
          width: 0.8,
        ),
      ),
      glow: p.accent.withValues(alpha: p.isDark ? 0.22 : 0.14),
      backdrop: false,
      padding: desktop
          ? const EdgeInsets.symmetric(horizontal: 24, vertical: 20)
          : const EdgeInsets.all(18),
      child: Row(
        crossAxisAlignment: CrossAxisAlignment.center,
        children: [
          Container(
            width: iconBoxSize,
            height: iconBoxSize,
            alignment: Alignment.center,
            decoration: leading != null
                ? CelstShape.squircleDecoration(
                    radius: 14,
                    color: p.isDark
                        ? IosColors.secondaryGroupedBgDark
                        : Colors.white,
                    side: BorderSide(color: p.borderSubtle, width: 0.6),
                  )
                : CelstShape.squircleDecoration(
                    radius: 14,
                    gradient: LinearGradient(
                      begin: Alignment.topLeft,
                      end: Alignment.bottomRight,
                      colors: [p.accent, p.indigo],
                    ),
                    shadows: [
                      BoxShadow(
                        color: p.accent.withValues(alpha: 0.30),
                        blurRadius: 12,
                        offset: const Offset(0, 4),
                      ),
                    ],
                  ),
            child: leading ??
                Icon(
                  icon,
                  size: desktop ? 26 : 24,
                  color: Colors.white,
                ),
          ),
          SizedBox(width: desktop ? 16 : 14),
          Expanded(
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              mainAxisSize: MainAxisSize.min,
              children: [
                Wrap(
                  spacing: 8,
                  runSpacing: 6,
                  crossAxisAlignment: WrapCrossAlignment.center,
                  children: [
                    Text(
                      title,
                      style: (desktop
                              ? IosText.title2(color: p.label)
                              : IosText.title3(color: p.label))
                          .copyWith(fontWeight: FontWeight.w700),
                    ),
                    if (badgeText != null && badgeText.isNotEmpty)
                      Container(
                        padding: const EdgeInsets.symmetric(
                          horizontal: 9,
                          vertical: 3,
                        ),
                        decoration: BoxDecoration(
                          color: p.accentSoft,
                          borderRadius:
                              BorderRadius.circular(IosRadius.capsule),
                          border: Border.all(
                            color: p.accentBorder,
                            width: 0.6,
                          ),
                        ),
                        child: Text(
                          badgeText,
                          style: IosText.caption2(color: p.accentDark)
                              .copyWith(fontWeight: FontWeight.w600),
                        ),
                      ),
                  ],
                ),
                const SizedBox(height: 4),
                Text(
                  subtitle,
                  style: (desktop
                          ? IosText.subheadline(color: p.secondaryLabel)
                          : IosText.footnote(color: p.secondaryLabel))
                      .copyWith(height: 1.4),
                ),
              ],
            ),
          ),
          if (trailing != null) ...[
            const SizedBox(width: 16),
            trailing!,
          ],
        ],
      ),
    );
  }
}
