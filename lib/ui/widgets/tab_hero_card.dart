import 'package:flutter/material.dart';

import '../theme/celst_theme.dart';
import '../theme/ios_tokens.dart';
import '../theme/squircle.dart';
import 'floating_glass_nav_bar.dart';

/// Shared scroll padding for all four top-level tabs so the topmost large title
/// header starts at the exact same raised offset below the status bar on every platform.
EdgeInsets celstTabScrollPadding(BuildContext context) {
  final desktop = isDesktopLandscape(context);
  final safeTop = MediaQuery.paddingOf(context).top;
  return EdgeInsets.fromLTRB(
    desktop ? 24 : 16,
    safeTop + (desktop ? 35.2 : 28.8),
    desktop ? 24 : 16,
    floatingNavBottomClearance(context),
  );
}

/// Shared maximum content width for all four top-level tabs.
double celstTabMaxWidth(BuildContext context) {
  return isDesktopLandscape(context) ? kDesktopMaxWidth : 520.0;
}

/// Modern iOS Large Title header rendered directly over the ambient background
/// across all four top-level tabs (`首页`, `板块特训`, `历史成绩`, `账号`).
///
/// Preserves the `CelstTabHeroCard` class name and identical outer geometry across
/// all four tabs while avoiding duplicated glass cards and top-bar title echoes.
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
  });

  @override
  Widget build(BuildContext context) {
    final desktop = isDesktopLandscape(context);
    final p = CelstColors.of(context);
    final badgeText = badge;
    final titleStyle = desktop
        ? IosText.largeTitle(color: p.label)
        : IosText.title1(color: p.label).copyWith(fontSize: 30, height: 36 / 30);

    return Padding(
      padding: desktop
          ? const EdgeInsets.symmetric(horizontal: 4, vertical: 8)
          : const EdgeInsets.symmetric(horizontal: 2, vertical: 6),
      child: ConstrainedBox(
        constraints: BoxConstraints(minHeight: desktop ? 68 : 60),
        child: Row(
          crossAxisAlignment: CrossAxisAlignment.center,
          children: [
            Expanded(
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                mainAxisSize: MainAxisSize.min,
                children: [
                  Row(
                    crossAxisAlignment: CrossAxisAlignment.center,
                    children: [
                      if (leading != null) ...[
                        Container(
                          width: 34,
                          height: 34,
                          padding: const EdgeInsets.all(3),
                          alignment: Alignment.center,
                          decoration: CelstShape.squircleDecoration(
                            radius: 9,
                            color: p.isDark
                                ? IosColors.secondaryGroupedBgDark
                                : Colors.white,
                            side: BorderSide(color: p.borderSubtle, width: 0.6),
                          ),
                          child: leading,
                        ),
                        const SizedBox(width: 10),
                      ],
                      Flexible(
                        child: Text(
                          title,
                          maxLines: 1,
                          overflow: TextOverflow.ellipsis,
                          style: titleStyle,
                        ),
                      ),
                      if (badgeText != null && badgeText.isNotEmpty) ...[
                        const SizedBox(width: 10),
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
                    ],
                  ),
                  const SizedBox(height: 4),
                  Text(
                    subtitle,
                    maxLines: 2,
                    overflow: TextOverflow.ellipsis,
                    style: (desktop
                            ? IosText.subheadline(color: p.secondaryLabel)
                            : IosText.footnote(color: p.secondaryLabel))
                        .copyWith(height: 1.35),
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
    );
  }
}
