import 'package:flutter/material.dart';

import '../theme/celst_theme.dart';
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

/// Unified top hero header card displayed immediately below [CelstTopBar]
/// across all four top-level tabs (`首页`, `板块特训`, `历史成绩`, `账号`).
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

    return Container(
      decoration: BoxDecoration(
        color: p.surface,
        borderRadius: BorderRadius.circular(12),
        border: Border.all(color: p.border),
      ),
      child: ClipRRect(
        borderRadius: BorderRadius.circular(11),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.stretch,
          mainAxisSize: MainAxisSize.min,
          children: [
            Container(height: 4, color: p.accent),
            Padding(
              padding: desktop
                  ? const EdgeInsets.symmetric(horizontal: 24, vertical: 20)
                  : const EdgeInsets.all(18),
              child: Row(
                crossAxisAlignment: CrossAxisAlignment.center,
                children: [
                  Container(
                    width: desktop ? 52 : 48,
                    height: desktop ? 52 : 48,
                    alignment: Alignment.center,
                    decoration: BoxDecoration(
                      color: p.infoBg,
                      shape: BoxShape.circle,
                    ),
                    child: leading ??
                        Icon(
                          icon,
                          size: desktop ? 26 : 24,
                          color: p.accent,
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
                              style: TextStyle(
                                fontSize: desktop ? 22 : 18.5,
                                fontWeight: FontWeight.w800,
                                color: p.textPrimary,
                                letterSpacing: -0.2,
                              ),
                            ),
                            if (badgeText != null && badgeText.isNotEmpty)
                              Container(
                                padding: const EdgeInsets.symmetric(
                                  horizontal: 8,
                                  vertical: 3,
                                ),
                                decoration: BoxDecoration(
                                  color: p.infoBg,
                                  borderRadius: BorderRadius.circular(999),
                                  border: Border.all(color: p.infoBorder),
                                ),
                                child: Text(
                                  badgeText,
                                  style: TextStyle(
                                    fontSize: 11,
                                    fontWeight: FontWeight.w700,
                                    color: p.accentDark,
                                  ),
                                ),
                              ),
                          ],
                        ),
                        const SizedBox(height: 5),
                        Text(
                          subtitle,
                          style: TextStyle(
                            fontSize: desktop ? 14 : 13,
                            height: 1.45,
                            color: p.textMuted,
                          ),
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
            ),
          ],
        ),
      ),
    );
  }
}
