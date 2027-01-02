import 'dart:ui' show FontFeature;

import 'package:flutter/material.dart';

/// Modern iOS (iOS 18 / iOS 26 Liquid Glass) semantic colors, spacing, radius,
/// typography, and frosted glass material tokens.
///
/// All OpenCELST UI surfaces, controls, and landing styles share these tokens.
class IosColors {
  // System accents (light / dark)
  static const Color systemBlueLight = Color(0xFF007AFF);
  static const Color systemBlueDark = Color(0xFF0A84FF);
  static const Color systemGreenLight = Color(0xFF34C759);
  static const Color systemGreenDark = Color(0xFF30D158);
  static const Color systemRedLight = Color(0xFFFF3B30);
  static const Color systemRedDark = Color(0xFFFF453A);
  static const Color systemOrangeLight = Color(0xFFFF9500);
  static const Color systemOrangeDark = Color(0xFFFF9F0A);
  static const Color systemIndigoLight = Color(0xFF5856D6);
  static const Color systemIndigoDark = Color(0xFF5E5CE6);
  static const Color systemPurpleLight = Color(0xFFAF52DE);
  static const Color systemPurpleDark = Color(0xFFBF5AF2);
  static const Color systemTealLight = Color(0xFF30B0C7);
  static const Color systemTealDark = Color(0xFF40C8E0);
  static const Color systemPinkLight = Color(0xFFFF2D55);
  static const Color systemPinkDark = Color(0xFFFF375F);

  // Brand logo accent & deep-sea blue badge tokens (logo / ambient mesh only)
  static const Color brandBlue = Color(0xFF1F72D4);
  static const Color logoBadgeDarkStart = Color(0xFF04132C);
  static const Color logoBadgeDarkMid = Color(0xFF092A5E);
  static const Color logoBadgeDarkEnd = Color(0xFF0E4D8A);
  static const Color logoBadgeLightStart = Color(0xFFF7FBFF);
  static const Color logoBadgeLightMid = Color(0xFFE6F2FF);
  static const Color logoBadgeLightEnd = Color(0xFFD0E7FF);
  static const Color logoBadgeGlowCyan = Color(0xFF56CCF2);
  static const Color logoBadgeGlowRim = Color(0xFF8FD3FF);
  static const Color logoBadgeShadowDeep = Color(0xFF062552);

  // Labels
  static const Color labelLight = Color(0xFF000000);
  static const Color labelDark = Color(0xFFFFFFFF);
  static const Color secondaryLabelLight = Color(0x993C3C43); // rgba(60,60,67,.60)
  static const Color secondaryLabelDark = Color(0x99EBEBF5); // rgba(235,235,245,.60)
  static const Color tertiaryLabelLight = Color(0x4D3C3C43); // rgba(60,60,67,.30)
  static const Color tertiaryLabelDark = Color(0x4DEBEBF5); // rgba(235,235,245,.30)

  // Grouped backgrounds
  static const Color systemGroupedBgLight = Color(0xFFF2F2F7);
  static const Color systemGroupedBgDark = Color(0xFF000000);
  static const Color secondaryGroupedBgLight = Color(0xFFFFFFFF);
  static const Color secondaryGroupedBgDark = Color(0xFF1C1C1E);
  static const Color tertiaryGroupedBgLight = Color(0xFFF2F2F7);
  static const Color tertiaryGroupedBgDark = Color(0xFF2C2C2E);

  // Ambient mesh base bottom stop (dark)
  static const Color ambientDarkEnd = Color(0xFF05070D);

  // Separators & fills
  static const Color separatorLight = Color(0x4A3C3C43); // rgba(60,60,67,.29)
  static const Color separatorDark = Color(0x99545458); // rgba(84,84,88,.60)
  static const Color fillLight = Color(0x33787880); // rgba(120,120,128,.20)
  static const Color fillDark = Color(0x5C787880); // rgba(120,120,128,.36)
  static const Color secondaryFillLight = Color(0x29787880); // rgba(120,120,128,.16)
  static const Color secondaryFillDark = Color(0x52787880); // rgba(120,120,128,.32)
  static const Color tertiaryFillLight = Color(0x1F767680); // rgba(118,118,128,.12)
  static const Color tertiaryFillDark = Color(0x3D767680); // rgba(118,118,128,.24)

  // Accessible text shades on tinted semantic pills
  static const Color greenTextLight = Color(0xFF157F35);
  static const Color greenTextDark = Color(0xFF5CE07B);
  static const Color redTextLight = Color(0xFFC61D14);
  static const Color redTextDark = Color(0xFFFF7A72);
  static const Color orangeTextLight = Color(0xFFB35D00);
  static const Color orangeTextDark = Color(0xFFFFBF5A);
  static const Color accentTextLight = Color(0xFF005EC4);
  static const Color accentTextDark = Color(0xFF5EA8FF);

  // Chrome frosted tints (72%)
  static const Color chromeLight = Color(0xB8F9F9F9);
  static const Color chromeDark = Color(0xB8161618);
  static const Color chromeSolidLight = Color(0xFFF9F9F9);
  static const Color chromeSolidDark = Color(0xFF161618);

  // Control thumb (segmented control / slider)
  static const Color segmentThumbDark = Color(0xFF636366);

  // OpenCELST Premium — Warm Charcoal & Champagne Gold palette
  static const Color premiumCanvasDark = Color(0xFF0B0B0D);
  static const Color premiumCardSurfaceDarkTop = Color(0xFF1B1A1F);
  static const Color premiumCardSurfaceDark = Color(0xFF141417);
  static const Color premiumCardSurfaceDarkBottom = Color(0xFF101013);
  static const Color premiumBrandBadgeDarkStart = Color(0xFF282218);
  static const Color premiumBrandBadgeDarkEnd = Color(0xFF16130E);
  static const Color premiumSecondaryTextDark = Color(0xFF9A9AA0);
  static const Color premiumTertiaryTextDark = Color(0xFF6E6E76);
  static const Color premiumIconBgDark = Color(0x0FFFFFFF); // rgba(255,255,255,0.06)
  static const Color premiumHairlineDark = Color(0x0DFFFFFF); // rgba(255,255,255,0.05)

  static const Color premiumGold = Color(0xFFE5C07B);
  static const Color premiumGoldLight = Color(0xFFF3D9A4);
  static const Color premiumGoldDark = Color(0xFFB88A44);
  static const Color premiumGoldBorderTop = Color(0x59E5C07B); // rgba(229,192,123,0.35)
  static const Color premiumGoldOnText = Color(0xFF1A140A);
  static const Color premiumGoldOnLight = Color(0xFF9A7228);

  static const Color premiumStatusDotDark = Color(0xFF34D399);
  static const Color premiumStatusDotLight = Color(0xFF10B981);

  static const Color premiumCanvasLight = Color(0xFFF9F7F3);
  static const Color premiumCardSurfaceLightTop = Color(0xFFFFFFFF);
  static const Color premiumCardSurfaceLight = Color(0xFFFAF6EE);
  static const Color premiumCardSurfaceLightBottom = Color(0xFFF3ECE0);
  static const Color premiumBrandBadgeLightStart = Color(0xFFF8EED7);
  static const Color premiumBrandBadgeLightEnd = Color(0xFFEDE0BE);
  static const Color premiumSecondaryTextLight = Color(0xFF68655E);
  static const Color premiumTertiaryTextLight = Color(0xFF8E8A82);
  static const Color premiumIconBgLight = Color(0x0F9A7228);
  static const Color premiumHairlineLight = Color(0x14000000);
}

/// 4pt-grid spacing tokens.
class IosSpacing {
  static const double s4 = 4.0;
  static const double s8 = 8.0;
  static const double s12 = 12.0;
  static const double s16 = 16.0;
  static const double s20 = 20.0;
  static const double s24 = 24.0;
  static const double s32 = 32.0;
  static const double s44 = 44.0;
}

/// Continuous-corner (squircle) radius scale.
class IosRadius {
  static const double xs = 8.0;
  static const double sm = 12.0;
  static const double md = 16.0;
  static const double lg = 22.0;
  static const double xl = 28.0;
  static const double capsule = 999.0;
}

/// SF-inspired Dynamic Type default scale with explicit NotoSansSC + NotoSansSymbols
/// font chain so every Text widget (including overlays outside Navigator) never flashes tofu.
class IosText {
  static const String fontFamily = 'NotoSansSC';
  static const List<String> fontFallback = [
    'NotoSansSC',
    'NotoSansSymbols',
    'Apple Color Emoji',
    'Segoe UI Emoji',
    'Noto Color Emoji',
    'Noto Emoji',
    'PingFang SC',
    'Microsoft YaHei UI',
    'Microsoft YaHei',
    'Noto Sans SC',
    'sans-serif',
  ];
  static const List<FontFeature> tabular = [FontFeature.tabularFigures()];

  static TextStyle largeTitle({Color? color, double scale = 1.0}) => TextStyle(
        fontFamily: fontFamily,
        fontFamilyFallback: fontFallback,
        fontSize: 34 * scale,
        height: 41 / 34,
        leadingDistribution: TextLeadingDistribution.even,
        fontWeight: FontWeight.w700,
        letterSpacing: 0.0,
        color: color,
      );

  static TextStyle title1({Color? color, double scale = 1.0}) => TextStyle(
        fontFamily: fontFamily,
        fontFamilyFallback: fontFallback,
        fontSize: 28 * scale,
        height: 34 / 28,
        leadingDistribution: TextLeadingDistribution.even,
        fontWeight: FontWeight.w700,
        letterSpacing: 0.36,
        color: color,
      );

  static TextStyle title2({Color? color, double scale = 1.0}) => TextStyle(
        fontFamily: fontFamily,
        fontFamilyFallback: fontFallback,
        fontSize: 22 * scale,
        height: 28 / 22,
        leadingDistribution: TextLeadingDistribution.even,
        fontWeight: FontWeight.w700,
        letterSpacing: 0.35,
        color: color,
      );

  static TextStyle title3({Color? color, double scale = 1.0}) => TextStyle(
        fontFamily: fontFamily,
        fontFamilyFallback: fontFallback,
        fontSize: 20 * scale,
        height: 25 / 20,
        leadingDistribution: TextLeadingDistribution.even,
        fontWeight: FontWeight.w600,
        letterSpacing: 0.38,
        color: color,
      );

  static TextStyle headline({Color? color, double scale = 1.0}) => TextStyle(
        fontFamily: fontFamily,
        fontFamilyFallback: fontFallback,
        fontSize: 17 * scale,
        height: 22 / 17,
        leadingDistribution: TextLeadingDistribution.even,
        fontWeight: FontWeight.w600,
        letterSpacing: -0.41,
        color: color,
      );

  static TextStyle body({Color? color, double scale = 1.0}) => TextStyle(
        fontFamily: fontFamily,
        fontFamilyFallback: fontFallback,
        fontSize: 17 * scale,
        height: 22 / 17,
        leadingDistribution: TextLeadingDistribution.even,
        fontWeight: FontWeight.w400,
        letterSpacing: -0.41,
        color: color,
      );

  static TextStyle callout({Color? color, double scale = 1.0}) => TextStyle(
        fontFamily: fontFamily,
        fontFamilyFallback: fontFallback,
        fontSize: 16 * scale,
        height: 21 / 16,
        leadingDistribution: TextLeadingDistribution.even,
        fontWeight: FontWeight.w400,
        letterSpacing: -0.32,
        color: color,
      );

  static TextStyle subheadline({Color? color, double scale = 1.0}) => TextStyle(
        fontFamily: fontFamily,
        fontFamilyFallback: fontFallback,
        fontSize: 15 * scale,
        height: 20 / 15,
        leadingDistribution: TextLeadingDistribution.even,
        fontWeight: FontWeight.w400,
        letterSpacing: -0.24,
        color: color,
      );

  static TextStyle footnote({Color? color, double scale = 1.0}) => TextStyle(
        fontFamily: fontFamily,
        fontFamilyFallback: fontFallback,
        fontSize: 13 * scale,
        height: 18 / 13,
        leadingDistribution: TextLeadingDistribution.even,
        fontWeight: FontWeight.w400,
        letterSpacing: -0.08,
        color: color,
      );

  static TextStyle caption1({Color? color, double scale = 1.0}) => TextStyle(
        fontFamily: fontFamily,
        fontFamilyFallback: fontFallback,
        fontSize: 12 * scale,
        height: 16 / 12,
        leadingDistribution: TextLeadingDistribution.even,
        fontWeight: FontWeight.w400,
        letterSpacing: 0.0,
        color: color,
      );

  static TextStyle caption2({Color? color, double scale = 1.0}) => TextStyle(
        fontFamily: fontFamily,
        fontFamilyFallback: fontFallback,
        fontSize: 11 * scale,
        height: 13 / 11,
        leadingDistribution: TextLeadingDistribution.even,
        fontWeight: FontWeight.w400,
        letterSpacing: 0.07,
        color: color,
      );
}

/// Frosted glass thickness hierarchy per `UI-IOS-PLAN.md` §3.5.
enum GlassMaterial { ultraThin, thin, regular, thick, chrome, modal }

/// Controls whether backdrop blur filters are active or degraded for accessibility/perf.
enum GlassQuality { full, reduced }

@immutable
class GlassSpec {
  final double blurSigma;
  final double saturate;
  final Color tintLight;
  final Color tintDark;
  final Color borderLight;
  final Color borderDark;
  final Color sheenLight;
  final Color sheenDark;
  final Color shadowLight;
  final Color shadowDark;

  const GlassSpec({
    required this.blurSigma,
    required this.saturate,
    required this.tintLight,
    required this.tintDark,
    required this.borderLight,
    required this.borderDark,
    required this.sheenLight,
    required this.sheenDark,
    this.shadowLight = const Color(0x14000000), // rgba(0,0,0,.08)
    this.shadowDark = const Color(0x73000000), // rgba(0,0,0,.45)
  });

  Color tint({required bool isDark, bool reduced = false}) {
    final base = isDark ? tintDark : tintLight;
    if (!reduced) return base;
    return base.withValues(alpha: (base.a + 0.20).clamp(0.0, 0.96));
  }

  Color border({required bool isDark}) => isDark ? borderDark : borderLight;

  Color sheen({required bool isDark}) => isDark ? sheenDark : sheenLight;

  Color shadow({required bool isDark}) => isDark ? shadowDark : shadowLight;

  static GlassSpec of(GlassMaterial material) => switch (material) {
        GlassMaterial.ultraThin => const GlassSpec(
            blurSigma: 20,
            saturate: 1.8,
            tintLight: Color(0x59FFFFFF), // 35%
            tintDark: Color(0x591C1C1E), // 35%
            borderLight: Color(0x99FFFFFF), // 60%
            borderDark: Color(0x1FFFFFFF), // 12%
            sheenLight: Color(0x73FFFFFF), // 45%
            sheenDark: Color(0x1AFFFFFF), // 10%
          ),
        GlassMaterial.thin => const GlassSpec(
            blurSigma: 24,
            saturate: 1.8,
            tintLight: Color(0x80FFFFFF), // 50%
            tintDark: Color(0x801C1C1E), // 50%
            borderLight: Color(0x99FFFFFF),
            borderDark: Color(0x1FFFFFFF),
            sheenLight: Color(0x73FFFFFF),
            sheenDark: Color(0x1AFFFFFF),
          ),
        GlassMaterial.regular => const GlassSpec(
            blurSigma: 30,
            saturate: 1.8,
            tintLight: Color(0xA6FFFFFF), // 65%
            tintDark: Color(0x9E1C1C1E), // 62%
            borderLight: Color(0x99FFFFFF),
            borderDark: Color(0x1FFFFFFF),
            sheenLight: Color(0x73FFFFFF),
            sheenDark: Color(0x1AFFFFFF),
          ),
        GlassMaterial.thick => const GlassSpec(
            blurSigma: 38,
            saturate: 1.9,
            tintLight: Color(0xC7FFFFFF), // 78% luminous frosted glass
            tintDark: Color(0xBF1C1C20), // 75%
            borderLight: Color(0xD9FFFFFF),
            borderDark: Color(0x33FFFFFF),
            sheenLight: Color(0x94FFFFFF),
            sheenDark: Color(0x24FFFFFF),
            shadowLight: Color(0x1E000000),
            shadowDark: Color(0x8C000000),
          ),
        GlassMaterial.chrome => const GlassSpec(
            blurSigma: 30,
            saturate: 1.8,
            tintLight: IosColors.chromeLight, // #F9F9F9 72%
            tintDark: IosColors.chromeDark, // #161618 72%
            borderLight: Color(0x99FFFFFF),
            borderDark: Color(0x1FFFFFFF),
            sheenLight: Color(0x59FFFFFF),
            sheenDark: Color(0x14FFFFFF),
          ),
        GlassMaterial.modal => const GlassSpec(
            blurSigma: 44,
            saturate: 1.9,
            tintLight: Color(0xCCFFFFFF), // 80% liquid frosted glass modal
            tintDark: Color(0xC21C1C20), // 76%
            borderLight: Color(0xDBFFFFFF),
            borderDark: Color(0x38FFFFFF),
            sheenLight: Color(0x99FFFFFF),
            sheenDark: Color(0x26FFFFFF),
            shadowLight: Color(0x22000000),
            shadowDark: Color(0x99000000),
          ),
      };
}
