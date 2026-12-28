import 'package:flutter/material.dart';

import '../theme/ios_tokens.dart';

/// Text helper that compensates for NotoSansSC's upward ascent metric bias
/// (`hhea=900/-160, OS/2 win=1160/288`) so Latin and CJK labels sit optically
/// dead-center inside compact capsules, pills, chips, buttons, and single-line rows.
class CelstOpticalText extends StatelessWidget {
  final String text;
  final TextStyle? style;
  final TextAlign? textAlign;
  final int? maxLines;
  final TextOverflow? overflow;
  final double? opticalDy;

  const CelstOpticalText(
    this.text, {
    super.key,
    this.style,
    this.textAlign,
    this.maxLines,
    this.overflow,
    this.opticalDy,
  });

  /// Recommended optical Y offset for a given font size in `NotoSansSC`.
  static double offsetForFontSize(double fontSize) {
    return -(fontSize * 0.055).clamp(0.5, 1.4);
  }

  @override
  Widget build(BuildContext context) {
    final effective = style ?? DefaultTextStyle.of(context).style;
    final fs = effective.fontSize ?? 13.0;
    final dy = opticalDy ?? offsetForFontSize(fs);
    return Transform.translate(
      offset: Offset(0, dy),
      child: Text(
        text,
        textAlign: textAlign,
        maxLines: maxLines,
        overflow: overflow,
        textHeightBehavior: const TextHeightBehavior(
          applyHeightToFirstAscent: false,
          applyHeightToLastDescent: false,
          leadingDistribution: TextLeadingDistribution.even,
        ),
        strutStyle: StrutStyle(
          fontSize: fs,
          height: 1.0,
          forceStrutHeight: true,
        ),
        style: effective.copyWith(
          height: 1.0,
          leadingDistribution: TextLeadingDistribution.even,
        ),
      ),
    );
  }
}

/// Capsule pill badge with guaranteed optical vertical centering for `NotoSansSC`.
class CelstPillBadge extends StatelessWidget {
  final String label;
  final Color color;
  final Color? backgroundColor;
  final Color? borderColor;
  final double borderWidth;
  final EdgeInsetsGeometry padding;
  final double fontSize;
  final FontWeight fontWeight;
  final bool tabular;
  final Widget? leading;
  final double? minHeight;

  const CelstPillBadge({
    super.key,
    required this.label,
    required this.color,
    this.backgroundColor,
    this.borderColor,
    this.borderWidth = 0.6,
    this.padding = const EdgeInsets.symmetric(horizontal: 8, vertical: 3),
    this.fontSize = 11,
    this.fontWeight = FontWeight.w700,
    this.tabular = true,
    this.leading,
    this.minHeight,
  });

  @override
  Widget build(BuildContext context) {
    final content = CelstOpticalText(
      label,
      textAlign: TextAlign.center,
      maxLines: 1,
      style: IosText.caption2(color: color).copyWith(
        fontSize: fontSize,
        fontWeight: fontWeight,
        fontFeatures: tabular ? IosText.tabular : null,
      ),
    );

    return Container(
      constraints: minHeight != null ? BoxConstraints(minHeight: minHeight!) : null,
      alignment: Alignment.center,
      padding: padding,
      decoration: BoxDecoration(
        color: backgroundColor ?? color.withValues(alpha: 0.14),
        borderRadius: BorderRadius.circular(IosRadius.capsule),
        border: borderColor != null
            ? Border.all(color: borderColor!, width: borderWidth)
            : null,
      ),
      child: leading == null
          ? content
          : Row(
              mainAxisSize: MainAxisSize.min,
              crossAxisAlignment: CrossAxisAlignment.center,
              children: [
                leading!,
                const SizedBox(width: 3),
                content,
              ],
            ),
    );
  }
}
