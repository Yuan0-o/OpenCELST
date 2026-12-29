import 'package:flutter/material.dart';

import '../theme/celst_theme.dart';
import '../theme/ios_tokens.dart';
import '../theme/squircle.dart';
import 'glass_surface.dart';

/// iOS inset-grouped list container with optional section header and footer.
class CelstGroupedList extends StatelessWidget {
  final String? header;
  final String? footer;
  final List<Widget> children;
  final double dividerIndent;
  final EdgeInsetsGeometry padding;

  const CelstGroupedList({
    super.key,
    this.header,
    this.footer,
    required this.children,
    this.dividerIndent = 58.0,
    this.padding = EdgeInsets.zero,
  });

  @override
  Widget build(BuildContext context) {
    final p = CelstColors.of(context);
    return Padding(
      padding: padding,
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        mainAxisSize: MainAxisSize.min,
        children: [
          if (header != null && header!.isNotEmpty)
            Padding(
              padding: const EdgeInsets.fromLTRB(
                IosSpacing.s16,
                0,
                IosSpacing.s16,
                IosSpacing.s8,
              ),
              child: Text(
                header!.toUpperCase(),
                style: IosText.footnote(color: p.secondaryLabel)
                    .copyWith(letterSpacing: 0.4),
              ),
            ),
          GlassSurface(
            material: GlassMaterial.regular,
            shape: CelstShape.squircle(
              IosRadius.md,
              side: BorderSide(color: p.borderSubtle, width: 0.6),
            ),
            backdrop: false,
            sheen: false,
            elevated: false,
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.stretch,
              mainAxisSize: MainAxisSize.min,
              children: [
                for (var i = 0; i < children.length; i++) ...[
                  children[i],
                  if (i < children.length - 1)
                    Padding(
                      padding: EdgeInsets.only(left: dividerIndent),
                      child: Divider(
                        height: 0.5,
                        thickness: 0.5,
                        color: p.separator,
                      ),
                    ),
                ],
              ],
            ),
          ),
          if (footer != null && footer!.isNotEmpty)
            Padding(
              padding: const EdgeInsets.fromLTRB(
                IosSpacing.s16,
                IosSpacing.s8,
                IosSpacing.s16,
                0,
              ),
              child: Text(
                footer!,
                style: IosText.footnote(color: p.secondaryLabel),
              ),
            ),
        ],
      ),
    );
  }
}

/// Standard iOS Settings-style row with a 30x30 squircle icon badge, title,
/// optional subtitle/trailing, and optional disclosure chevron.
class CelstGroupedRow extends StatelessWidget {
  final IconData? icon;
  final Color? iconBg;
  final Widget? leading;
  final String title;
  final Color? titleColor;
  final String? subtitle;
  final int? subtitleMaxLines;
  final Widget? trailing;
  final bool showChevron;
  final VoidCallback? onTap;
  final EdgeInsetsGeometry padding;

  const CelstGroupedRow({
    super.key,
    this.icon,
    this.iconBg,
    this.leading,
    required this.title,
    this.titleColor,
    this.subtitle,
    this.subtitleMaxLines,
    this.trailing,
    this.showChevron = false,
    this.onTap,
    this.padding = const EdgeInsets.symmetric(
      horizontal: IosSpacing.s16,
      vertical: IosSpacing.s12,
    ),
  });

  @override
  Widget build(BuildContext context) {
    final p = CelstColors.of(context);
    final bg = iconBg ?? p.accent;
    final rowContent = ConstrainedBox(
      constraints: const BoxConstraints(minHeight: 56),
      child: Padding(
        padding: padding,
        child: Row(
          crossAxisAlignment: CrossAxisAlignment.center,
          children: [
            if (leading != null) ...[
              leading!,
              const SizedBox(width: IosSpacing.s12),
            ] else if (icon != null) ...[
              Container(
                width: 30,
                height: 30,
                alignment: Alignment.center,
                decoration: CelstShape.squircleDecoration(
                  radius: IosRadius.xs,
                  gradient: LinearGradient(
                    begin: Alignment.topCenter,
                    end: Alignment.bottomCenter,
                    colors: [
                      Color.lerp(bg, Colors.white, 0.16) ?? bg,
                      bg,
                    ],
                  ),
                ),
                child: Icon(icon, size: 17, color: Colors.white),
              ),
              const SizedBox(width: IosSpacing.s12),
            ],
            Expanded(
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                mainAxisAlignment: MainAxisAlignment.center,
                mainAxisSize: MainAxisSize.min,
                children: [
                  (subtitle == null || subtitle!.isEmpty)
                      ? Transform.translate(
                          offset: const Offset(0, -0.6),
                          child: Text(
                            title,
                            textHeightBehavior: const TextHeightBehavior(
                              applyHeightToFirstAscent: false,
                              applyHeightToLastDescent: false,
                              leadingDistribution: TextLeadingDistribution.even,
                            ),
                            style: IosText.subheadline(color: titleColor ?? p.label).copyWith(
                              fontWeight: FontWeight.w600,
                              height: 1.1,
                              leadingDistribution: TextLeadingDistribution.even,
                            ),
                          ),
                        )
                      : Text(
                          title,
                          style: IosText.subheadline(color: titleColor ?? p.label)
                              .copyWith(fontWeight: FontWeight.w600),
                        ),
                  if (subtitle != null && subtitle!.isNotEmpty) ...[
                    const SizedBox(height: 2),
                    Text(
                      subtitle!,
                      maxLines: subtitleMaxLines,
                      overflow: subtitleMaxLines != null
                          ? TextOverflow.ellipsis
                          : null,
                      style: IosText.footnote(color: p.secondaryLabel),
                    ),
                  ],
                ],
              ),
            ),
            if (trailing != null) ...[
              const SizedBox(width: IosSpacing.s8),
              trailing!,
            ],
            if (showChevron) ...[
              const SizedBox(width: IosSpacing.s4),
              Icon(
                Icons.chevron_right_rounded,
                size: 20,
                color: p.tertiaryLabel,
              ),
            ],
          ],
        ),
      ),
    );

    if (onTap == null) return rowContent;
    return MouseRegion(
      cursor: SystemMouseCursors.click,
      child: InkWell(
        onTap: onTap,
        child: rowContent,
      ),
    );
  }
}
