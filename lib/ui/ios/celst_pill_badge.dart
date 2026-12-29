import 'package:flutter/material.dart';

import '../theme/ios_tokens.dart';

/// Text helper that enforces matching `NotoSansSC` vertical metrics on single-line
/// labels inside compact capsules, pills, chips, buttons, and rows.
///
/// The bundled `NotoSansSC` fonts already normalize `hhea` and `OS/2` typo metrics
/// to `ascent=900, descent=-160, lineGap=0` (`USE_TYPO_METRICS=true`, midpoint
/// `+370`), so no default Y translation offset is applied.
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

  /// Default optical Y offset for bundled `NotoSansSC` (already metric-centered).
  static double offsetForFontSize(double fontSize) {
    return 0.0;
  }

  @override
  Widget build(BuildContext context) {
    final merged = DefaultTextStyle.of(context).style.merge(style);
    final fs = merged.fontSize ?? 13.0;
    final family = merged.fontFamily ?? IosText.fontFamily;
    final fallback = merged.fontFamilyFallback ?? IosText.fontFallback;
    final dy = opticalDy ?? offsetForFontSize(fs);
    final textWidget = Text(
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
        fontFamily: family,
        fontFamilyFallback: fallback,
        fontSize: fs,
        fontWeight: merged.fontWeight,
        height: 1.0,
        leadingDistribution: TextLeadingDistribution.even,
        forceStrutHeight: true,
      ),
      style: merged.copyWith(
        fontFamily: family,
        fontFamilyFallback: fallback,
        height: 1.0,
        leadingDistribution: TextLeadingDistribution.even,
      ),
    );
    if (dy == 0.0) {
      return textWidget;
    }
    return Transform.translate(
      offset: Offset(0, dy),
      child: textWidget,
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
