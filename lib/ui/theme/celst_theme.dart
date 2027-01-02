import 'dart:math' as math;

import 'package:flutter/foundation.dart';
import 'package:flutter/gestures.dart';
import 'package:flutter/material.dart';
import 'package:flutter/services.dart';

import 'desktop_layout_mode.dart';
import 'featured_theme.dart';
import 'ios_tokens.dart';
import 'squircle.dart';

/// Unified maximum content width for desktop widescreen layouts.
const double kDesktopMaxWidth = 1140.0;

/// System bar styling matching the frosted [CelstTopBar] and themed bottom bars
/// across Android (including API 35+ edge-to-edge) and iOS.
///
/// Light mode uses dark status bar icons over light chrome glass; dark mode uses
/// light status bar icons over dark chrome glass.
SystemUiOverlayStyle celstSystemUiOverlayStyle(Brightness brightness) {
  final isDark = brightness == Brightness.dark;
  return SystemUiOverlayStyle(
    statusBarColor: Colors.transparent,
    statusBarIconBrightness: isDark ? Brightness.light : Brightness.dark,
    statusBarBrightness: isDark ? Brightness.dark : Brightness.light,
    systemStatusBarContrastEnforced: false,
    systemNavigationBarColor: Colors.transparent,
    systemNavigationBarIconBrightness:
        isDark ? Brightness.light : Brightness.dark,
    systemNavigationBarDividerColor: Colors.transparent,
    systemNavigationBarContrastEnforced: false,
  );
}

/// Default light system bar overlay style kept for backwards compatibility.
const SystemUiOverlayStyle kCelstSystemUiOverlayStyle = SystemUiOverlayStyle(
  statusBarColor: Colors.transparent,
  statusBarIconBrightness: Brightness.dark,
  statusBarBrightness: Brightness.light,
  systemStatusBarContrastEnforced: false,
  systemNavigationBarColor: Colors.transparent,
  systemNavigationBarIconBrightness: Brightness.dark,
  systemNavigationBarDividerColor: Colors.transparent,
  systemNavigationBarContrastEnforced: false,
);

/// True when running on a desktop/landscape wide screen; false for portrait/mobile screens.
bool isDesktopLandscape(BuildContext context) {
  if (DesktopLayoutPreference.isAndroidPlatform) {
    final mode = DesktopLayoutPreference.shared.mode;
    if (mode == DesktopLayoutMode.desktop) return true;
    if (mode == DesktopLayoutMode.mobile) return false;
  }
  final size = MediaQuery.sizeOf(context);
  return size.width >= 720 && size.width > size.height;
}

/// Bouncing scroll physics that strictly clamps overscroll at the top edge
/// while keeping smooth iOS-like bounce at the bottom edge.
class TopClampingBouncingScrollPhysics extends BouncingScrollPhysics {
  const TopClampingBouncingScrollPhysics({super.parent});

  @override
  TopClampingBouncingScrollPhysics applyTo(ScrollPhysics? ancestor) {
    return TopClampingBouncingScrollPhysics(parent: buildParent(ancestor));
  }

  @override
  double applyBoundaryConditions(ScrollMetrics position, double value) {
    if (value < position.pixels && position.pixels <= position.minScrollExtent) {
      return value - position.pixels;
    }
    if (value < position.minScrollExtent && position.minScrollExtent < position.pixels) {
      return value - position.minScrollExtent;
    }
    return super.applyBoundaryConditions(position, value);
  }
}

/// Cross-platform iOS-like bouncing scroll behavior allowing touch/trackpad drag.
/// Mouse pointers use wheel/scrollbar scrolling so clicks with micro-jitter are never stolen.
class CelstScrollBehavior extends MaterialScrollBehavior {
  const CelstScrollBehavior();

  @override
  Set<PointerDeviceKind> get dragDevices => const {
        PointerDeviceKind.touch,
        PointerDeviceKind.trackpad,
        PointerDeviceKind.stylus,
        PointerDeviceKind.invertedStylus,
      };

  @override
  ScrollPhysics getScrollPhysics(BuildContext context) {
    return const BouncingScrollPhysics();
  }

  @override
  Widget buildScrollbar(
    BuildContext context,
    Widget child,
    ScrollableDetails details,
  ) {
    // Never paint a scrollbar on horizontal strips (e.g. capsule filter chips):
    // RawScrollbar applies MediaQuery bottom-inset padding and draws a line
    // right across compact pill rows on mobile/edge-to-edge screens.
    if (axisDirectionToAxis(details.direction) == Axis.horizontal) {
      return child;
    }
    return RawScrollbar(
      controller: details.controller,
      thickness: 3.0,
      radius: const Radius.circular(IosRadius.capsule),
      thumbColor: CelstColors.of(context).tertiaryLabel,
      child: child,
    );
  }
}

@immutable
class CelstPalette extends ThemeExtension<CelstPalette> {
  final bool isDark;
  final Color canvasBg;
  final Color surface;
  final Color surfaceAlt;
  final Color surfaceMuted;
  final Color dialogBg;
  final Color border;
  final Color borderSubtle;
  final Color divider;

  // Modern iOS semantic tokens
  final Color label;
  final Color secondaryLabel;
  final Color tertiaryLabel;
  final Color separator;
  final Color fill;
  final Color secondaryFill;
  final Color tertiaryFill;
  final Color secondaryGroupedBg;
  final Color tertiaryGroupedBg;
  final Color chromeBg;
  final Color chromeBorder;
  final Color indigo;
  final Color purple;
  final Color teal;
  final Color pink;

  final Color topBarStart;
  final Color topBarEnd;
  final Color accent;
  final Color accentDark;
  final Color accentSoft;
  final Color accentBorder;

  final Color stepBarBg;
  final Color stepBarBorder;
  final Color infoBg;
  final Color infoBorder;
  final Color progressTrack;

  final Color textPrimary;
  final Color textBody;
  final Color textMuted;
  final Color textSubtle;

  final Color green;
  final Color greenText;
  final Color greenBg;
  final Color greenBorder;

  final Color red;
  final Color redText;
  final Color redBg;
  final Color redBorder;

  final Color orange;
  final Color orangeText;
  final Color orangeBg;
  final Color orangeBorder;

  final Color glassStart;
  final Color glassMid;
  final Color glassEnd;
  final Color glassBorder;
  final Color glassSheen;
  final Color glassPillStart;
  final Color glassPillEnd;
  final Color glassPillBorder;
  final Color glassShadow;
  final Color glassActiveFg;
  final Color glassInactiveFg;
  final Color? ambientBlob1;
  final Color? ambientBlob2;
  final Color? ambientBlob3;
  final Color? ambientBlob4;
  final String? featuredThemeId;
  final String? featuredThemeMotif;
  final List<String> featuredThemeEffects;
  final bool featuredExplicitEffects;
  final FeaturedFireworksConfig? featuredFireworks;
  final FeaturedBackgroundConfig? featuredBackground;
  final FeaturedParticlesConfig? featuredParticles;
  final Map<String, dynamic>? featuredParticleSpec;
  final List<Map<String, dynamic>> featuredParticleLayers;
  final List<Map<String, dynamic>> featuredCustomCanvas;

  const CelstPalette({
    required this.isDark,
    required this.canvasBg,
    required this.surface,
    required this.surfaceAlt,
    required this.surfaceMuted,
    required this.dialogBg,
    required this.border,
    required this.borderSubtle,
    required this.divider,
    required this.label,
    required this.secondaryLabel,
    required this.tertiaryLabel,
    required this.separator,
    required this.fill,
    required this.secondaryFill,
    required this.tertiaryFill,
    required this.secondaryGroupedBg,
    required this.tertiaryGroupedBg,
    required this.chromeBg,
    required this.chromeBorder,
    required this.indigo,
    required this.purple,
    required this.teal,
    required this.pink,
    required this.topBarStart,
    required this.topBarEnd,
    required this.accent,
    required this.accentDark,
    required this.accentSoft,
    required this.accentBorder,
    required this.stepBarBg,
    required this.stepBarBorder,
    required this.infoBg,
    required this.infoBorder,
    required this.progressTrack,
    required this.textPrimary,
    required this.textBody,
    required this.textMuted,
    required this.textSubtle,
    required this.green,
    required this.greenText,
    required this.greenBg,
    required this.greenBorder,
    required this.red,
    required this.redText,
    required this.redBg,
    required this.redBorder,
    required this.orange,
    required this.orangeText,
    required this.orangeBg,
    required this.orangeBorder,
    required this.glassStart,
    required this.glassMid,
    required this.glassEnd,
    required this.glassBorder,
    required this.glassSheen,
    required this.glassPillStart,
    required this.glassPillEnd,
    required this.glassPillBorder,
    required this.glassShadow,
    required this.glassActiveFg,
    required this.glassInactiveFg,
    this.ambientBlob1,
    this.ambientBlob2,
    this.ambientBlob3,
    this.ambientBlob4,
    this.featuredThemeId,
    this.featuredThemeMotif,
    this.featuredThemeEffects = const [],
    this.featuredExplicitEffects = false,
    this.featuredFireworks,
    this.featuredBackground,
    this.featuredParticles,
    this.featuredParticleSpec,
    this.featuredParticleLayers = const [],
    this.featuredCustomCanvas = const [],
  });

  static const CelstPalette light = CelstPalette(
    isDark: false,
    canvasBg: IosColors.systemGroupedBgLight,
    surface: IosColors.secondaryGroupedBgLight,
    surfaceAlt: Color(0xFFF9F9FB),
    surfaceMuted: IosColors.tertiaryGroupedBgLight,
    dialogBg: Color(0xF5FFFFFF),
    border: Color(0x263C3C43),
    borderSubtle: Color(0x143C3C43),
    divider: IosColors.separatorLight,
    label: IosColors.labelLight,
    secondaryLabel: IosColors.secondaryLabelLight,
    tertiaryLabel: IosColors.tertiaryLabelLight,
    separator: IosColors.separatorLight,
    fill: IosColors.fillLight,
    secondaryFill: IosColors.secondaryFillLight,
    tertiaryFill: IosColors.tertiaryFillLight,
    secondaryGroupedBg: IosColors.secondaryGroupedBgLight,
    tertiaryGroupedBg: IosColors.tertiaryGroupedBgLight,
    chromeBg: IosColors.chromeLight,
    chromeBorder: Color(0x99FFFFFF),
    indigo: IosColors.systemIndigoLight,
    purple: IosColors.systemPurpleLight,
    teal: IosColors.systemTealLight,
    pink: IosColors.systemPinkLight,
    topBarStart: IosColors.chromeLight,
    topBarEnd: IosColors.chromeLight,
    accent: IosColors.systemBlueLight,
    accentDark: IosColors.accentTextLight,
    accentSoft: Color(0x1A007AFF),
    accentBorder: Color(0x52007AFF),
    stepBarBg: Color(0x14007AFF),
    stepBarBorder: Color(0x33007AFF),
    infoBg: Color(0x17007AFF),
    infoBorder: Color(0x47007AFF),
    progressTrack: IosColors.fillLight,
    textPrimary: IosColors.labelLight,
    textBody: Color(0xCC000000),
    textMuted: IosColors.secondaryLabelLight,
    textSubtle: IosColors.tertiaryLabelLight,
    green: IosColors.systemGreenLight,
    greenText: IosColors.greenTextLight,
    greenBg: Color(0x1F34C759),
    greenBorder: Color(0x5934C759),
    red: IosColors.systemRedLight,
    redText: IosColors.redTextLight,
    redBg: Color(0x1FFF3B30),
    redBorder: Color(0x59FF3B30),
    orange: IosColors.systemOrangeLight,
    orangeText: IosColors.orangeTextLight,
    orangeBg: Color(0x1FFF9500),
    orangeBorder: Color(0x59FF9500),
    glassStart: Color(0xC2FFFFFF),
    glassMid: Color(0xA6F7F9FF),
    glassEnd: Color(0xB8FFFFFF),
    glassBorder: Color(0x99FFFFFF),
    glassSheen: Color(0x73FFFFFF),
    glassPillStart: Color(0xCCFFFFFF),
    glassPillEnd: Color(0x99FFFFFF),
    glassPillBorder: Color(0xE6FFFFFF),
    glassShadow: Color(0x1A000000),
    glassActiveFg: IosColors.systemBlueLight,
    glassInactiveFg: IosColors.secondaryLabelLight,
  );

  static const CelstPalette dark = CelstPalette(
    isDark: true,
    canvasBg: IosColors.systemGroupedBgDark,
    surface: IosColors.secondaryGroupedBgDark,
    surfaceAlt: Color(0xFF232326),
    surfaceMuted: IosColors.tertiaryGroupedBgDark,
    dialogBg: Color(0xE61C1C1E),
    border: Color(0x38FFFFFF),
    borderSubtle: Color(0x1FFFFFFF),
    divider: IosColors.separatorDark,
    label: IosColors.labelDark,
    secondaryLabel: IosColors.secondaryLabelDark,
    tertiaryLabel: IosColors.tertiaryLabelDark,
    separator: IosColors.separatorDark,
    fill: IosColors.fillDark,
    secondaryFill: IosColors.secondaryFillDark,
    tertiaryFill: IosColors.tertiaryFillDark,
    secondaryGroupedBg: IosColors.secondaryGroupedBgDark,
    tertiaryGroupedBg: IosColors.tertiaryGroupedBgDark,
    chromeBg: IosColors.chromeDark,
    chromeBorder: Color(0x1FFFFFFF),
    indigo: IosColors.systemIndigoDark,
    purple: IosColors.systemPurpleDark,
    teal: IosColors.systemTealDark,
    pink: IosColors.systemPinkDark,
    topBarStart: IosColors.chromeDark,
    topBarEnd: IosColors.chromeDark,
    accent: IosColors.systemBlueDark,
    accentDark: IosColors.accentTextDark,
    accentSoft: Color(0x2E0A84FF),
    accentBorder: Color(0x660A84FF),
    stepBarBg: Color(0x240A84FF),
    stepBarBorder: Color(0x470A84FF),
    infoBg: Color(0x290A84FF),
    infoBorder: Color(0x5C0A84FF),
    progressTrack: IosColors.fillDark,
    textPrimary: IosColors.labelDark,
    textBody: Color(0xDDEBEBF5),
    textMuted: IosColors.secondaryLabelDark,
    textSubtle: IosColors.tertiaryLabelDark,
    green: IosColors.systemGreenDark,
    greenText: IosColors.greenTextDark,
    greenBg: Color(0x2E30D158),
    greenBorder: Color(0x6130D158),
    red: IosColors.systemRedDark,
    redText: IosColors.redTextDark,
    redBg: Color(0x2EFF453A),
    redBorder: Color(0x61FF453A),
    orange: IosColors.systemOrangeDark,
    orangeText: IosColors.orangeTextDark,
    orangeBg: Color(0x2EFF9F0A),
    orangeBorder: Color(0x61FF9F0A),
    glassStart: Color(0xB81C1C1E),
    glassMid: Color(0xA6222226),
    glassEnd: Color(0xB818181A),
    glassBorder: Color(0x1FFFFFFF),
    glassSheen: Color(0x1AFFFFFF),
    glassPillStart: Color(0x38FFFFFF),
    glassPillEnd: Color(0x24FFFFFF),
    glassPillBorder: Color(0x33FFFFFF),
    glassShadow: Color(0x73000000),
    glassActiveFg: IosColors.systemBlueDark,
    glassInactiveFg: IosColors.secondaryLabelDark,
  );

  @override
  CelstPalette copyWith({
    bool? isDark,
    Color? canvasBg,
    Color? surface,
    Color? surfaceAlt,
    Color? surfaceMuted,
    Color? dialogBg,
    Color? border,
    Color? borderSubtle,
    Color? divider,
    Color? label,
    Color? secondaryLabel,
    Color? tertiaryLabel,
    Color? separator,
    Color? fill,
    Color? secondaryFill,
    Color? tertiaryFill,
    Color? secondaryGroupedBg,
    Color? tertiaryGroupedBg,
    Color? chromeBg,
    Color? chromeBorder,
    Color? indigo,
    Color? purple,
    Color? teal,
    Color? pink,
    Color? topBarStart,
    Color? topBarEnd,
    Color? accent,
    Color? accentDark,
    Color? accentSoft,
    Color? accentBorder,
    Color? stepBarBg,
    Color? stepBarBorder,
    Color? infoBg,
    Color? infoBorder,
    Color? progressTrack,
    Color? textPrimary,
    Color? textBody,
    Color? textMuted,
    Color? textSubtle,
    Color? green,
    Color? greenText,
    Color? greenBg,
    Color? greenBorder,
    Color? red,
    Color? redText,
    Color? redBg,
    Color? redBorder,
    Color? orange,
    Color? orangeText,
    Color? orangeBg,
    Color? orangeBorder,
    Color? glassStart,
    Color? glassMid,
    Color? glassEnd,
    Color? glassBorder,
    Color? glassSheen,
    Color? glassPillStart,
    Color? glassPillEnd,
    Color? glassPillBorder,
    Color? glassShadow,
    Color? glassActiveFg,
    Color? glassInactiveFg,
    Color? ambientBlob1,
    Color? ambientBlob2,
    Color? ambientBlob3,
    Color? ambientBlob4,
    String? featuredThemeId,
    String? featuredThemeMotif,
    List<String>? featuredThemeEffects,
    bool? featuredExplicitEffects,
    FeaturedFireworksConfig? featuredFireworks,
    FeaturedBackgroundConfig? featuredBackground,
    FeaturedParticlesConfig? featuredParticles,
    Map<String, dynamic>? featuredParticleSpec,
    List<Map<String, dynamic>>? featuredParticleLayers,
    List<Map<String, dynamic>>? featuredCustomCanvas,
  }) {
    return CelstPalette(
      isDark: isDark ?? this.isDark,
      canvasBg: canvasBg ?? this.canvasBg,
      surface: surface ?? this.surface,
      surfaceAlt: surfaceAlt ?? this.surfaceAlt,
      surfaceMuted: surfaceMuted ?? this.surfaceMuted,
      dialogBg: dialogBg ?? this.dialogBg,
      border: border ?? this.border,
      borderSubtle: borderSubtle ?? this.borderSubtle,
      divider: divider ?? this.divider,
      label: label ?? this.label,
      secondaryLabel: secondaryLabel ?? this.secondaryLabel,
      tertiaryLabel: tertiaryLabel ?? this.tertiaryLabel,
      separator: separator ?? this.separator,
      fill: fill ?? this.fill,
      secondaryFill: secondaryFill ?? this.secondaryFill,
      tertiaryFill: tertiaryFill ?? this.tertiaryFill,
      secondaryGroupedBg: secondaryGroupedBg ?? this.secondaryGroupedBg,
      tertiaryGroupedBg: tertiaryGroupedBg ?? this.tertiaryGroupedBg,
      chromeBg: chromeBg ?? this.chromeBg,
      chromeBorder: chromeBorder ?? this.chromeBorder,
      indigo: indigo ?? this.indigo,
      purple: purple ?? this.purple,
      teal: teal ?? this.teal,
      pink: pink ?? this.pink,
      topBarStart: topBarStart ?? this.topBarStart,
      topBarEnd: topBarEnd ?? this.topBarEnd,
      accent: accent ?? this.accent,
      accentDark: accentDark ?? this.accentDark,
      accentSoft: accentSoft ?? this.accentSoft,
      accentBorder: accentBorder ?? this.accentBorder,
      stepBarBg: stepBarBg ?? this.stepBarBg,
      stepBarBorder: stepBarBorder ?? this.stepBarBorder,
      infoBg: infoBg ?? this.infoBg,
      infoBorder: infoBorder ?? this.infoBorder,
      progressTrack: progressTrack ?? this.progressTrack,
      textPrimary: textPrimary ?? this.textPrimary,
      textBody: textBody ?? this.textBody,
      textMuted: textMuted ?? this.textMuted,
      textSubtle: textSubtle ?? this.textSubtle,
      green: green ?? this.green,
      greenText: greenText ?? this.greenText,
      greenBg: greenBg ?? this.greenBg,
      greenBorder: greenBorder ?? this.greenBorder,
      red: red ?? this.red,
      redText: redText ?? this.redText,
      redBg: redBg ?? this.redBg,
      redBorder: redBorder ?? this.redBorder,
      orange: orange ?? this.orange,
      orangeText: orangeText ?? this.orangeText,
      orangeBg: orangeBg ?? this.orangeBg,
      orangeBorder: orangeBorder ?? this.orangeBorder,
      glassStart: glassStart ?? this.glassStart,
      glassMid: glassMid ?? this.glassMid,
      glassEnd: glassEnd ?? this.glassEnd,
      glassBorder: glassBorder ?? this.glassBorder,
      glassSheen: glassSheen ?? this.glassSheen,
      glassPillStart: glassPillStart ?? this.glassPillStart,
      glassPillEnd: glassPillEnd ?? this.glassPillEnd,
      glassPillBorder: glassPillBorder ?? this.glassPillBorder,
      glassShadow: glassShadow ?? this.glassShadow,
      glassActiveFg: glassActiveFg ?? this.glassActiveFg,
      glassInactiveFg: glassInactiveFg ?? this.glassInactiveFg,
      ambientBlob1: ambientBlob1 ?? this.ambientBlob1,
      ambientBlob2: ambientBlob2 ?? this.ambientBlob2,
      ambientBlob3: ambientBlob3 ?? this.ambientBlob3,
      ambientBlob4: ambientBlob4 ?? this.ambientBlob4,
      featuredThemeId: featuredThemeId ?? this.featuredThemeId,
      featuredThemeMotif: featuredThemeMotif ?? this.featuredThemeMotif,
      featuredThemeEffects: featuredThemeEffects ?? this.featuredThemeEffects,
      featuredExplicitEffects:
          featuredExplicitEffects ?? this.featuredExplicitEffects,
      featuredFireworks: featuredFireworks ?? this.featuredFireworks,
      featuredBackground: featuredBackground ?? this.featuredBackground,
      featuredParticles: featuredParticles ?? this.featuredParticles,
      featuredParticleSpec: featuredParticleSpec ?? this.featuredParticleSpec,
      featuredParticleLayers:
          featuredParticleLayers ?? this.featuredParticleLayers,
      featuredCustomCanvas: featuredCustomCanvas ?? this.featuredCustomCanvas,
    );
  }

  @override
  CelstPalette lerp(covariant ThemeExtension<CelstPalette>? other, double t) {
    if (other is! CelstPalette) return this;
    Color l(Color a, Color b) => Color.lerp(a, b, t) ?? a;
    return CelstPalette(
      isDark: t < 0.5 ? isDark : other.isDark,
      canvasBg: l(canvasBg, other.canvasBg),
      surface: l(surface, other.surface),
      surfaceAlt: l(surfaceAlt, other.surfaceAlt),
      surfaceMuted: l(surfaceMuted, other.surfaceMuted),
      dialogBg: l(dialogBg, other.dialogBg),
      border: l(border, other.border),
      borderSubtle: l(borderSubtle, other.borderSubtle),
      divider: l(divider, other.divider),
      label: l(label, other.label),
      secondaryLabel: l(secondaryLabel, other.secondaryLabel),
      tertiaryLabel: l(tertiaryLabel, other.tertiaryLabel),
      separator: l(separator, other.separator),
      fill: l(fill, other.fill),
      secondaryFill: l(secondaryFill, other.secondaryFill),
      tertiaryFill: l(tertiaryFill, other.tertiaryFill),
      secondaryGroupedBg: l(secondaryGroupedBg, other.secondaryGroupedBg),
      tertiaryGroupedBg: l(tertiaryGroupedBg, other.tertiaryGroupedBg),
      chromeBg: l(chromeBg, other.chromeBg),
      chromeBorder: l(chromeBorder, other.chromeBorder),
      indigo: l(indigo, other.indigo),
      purple: l(purple, other.purple),
      teal: l(teal, other.teal),
      pink: l(pink, other.pink),
      topBarStart: l(topBarStart, other.topBarStart),
      topBarEnd: l(topBarEnd, other.topBarEnd),
      accent: l(accent, other.accent),
      accentDark: l(accentDark, other.accentDark),
      accentSoft: l(accentSoft, other.accentSoft),
      accentBorder: l(accentBorder, other.accentBorder),
      stepBarBg: l(stepBarBg, other.stepBarBg),
      stepBarBorder: l(stepBarBorder, other.stepBarBorder),
      infoBg: l(infoBg, other.infoBg),
      infoBorder: l(infoBorder, other.infoBorder),
      progressTrack: l(progressTrack, other.progressTrack),
      textPrimary: l(textPrimary, other.textPrimary),
      textBody: l(textBody, other.textBody),
      textMuted: l(textMuted, other.textMuted),
      textSubtle: l(textSubtle, other.textSubtle),
      green: l(green, other.green),
      greenText: l(greenText, other.greenText),
      greenBg: l(greenBg, other.greenBg),
      greenBorder: l(greenBorder, other.greenBorder),
      red: l(red, other.red),
      redText: l(redText, other.redText),
      redBg: l(redBg, other.redBg),
      redBorder: l(redBorder, other.redBorder),
      orange: l(orange, other.orange),
      orangeText: l(orangeText, other.orangeText),
      orangeBg: l(orangeBg, other.orangeBg),
      orangeBorder: l(orangeBorder, other.orangeBorder),
      glassStart: l(glassStart, other.glassStart),
      glassMid: l(glassMid, other.glassMid),
      glassEnd: l(glassEnd, other.glassEnd),
      glassBorder: l(glassBorder, other.glassBorder),
      glassSheen: l(glassSheen, other.glassSheen),
      glassPillStart: l(glassPillStart, other.glassPillStart),
      glassPillEnd: l(glassPillEnd, other.glassPillEnd),
      glassPillBorder: l(glassPillBorder, other.glassPillBorder),
      glassShadow: l(glassShadow, other.glassShadow),
      glassActiveFg: l(glassActiveFg, other.glassActiveFg),
      glassInactiveFg: l(glassInactiveFg, other.glassInactiveFg),
      ambientBlob1: (ambientBlob1 == null && other.ambientBlob1 == null)
          ? null
          : Color.lerp(
              ambientBlob1 ?? accent,
              other.ambientBlob1 ?? other.accent,
              t,
            ),
      ambientBlob2: (ambientBlob2 == null && other.ambientBlob2 == null)
          ? null
          : Color.lerp(
              ambientBlob2 ?? indigo,
              other.ambientBlob2 ?? other.indigo,
              t,
            ),
      ambientBlob3: (ambientBlob3 == null && other.ambientBlob3 == null)
          ? null
          : Color.lerp(
              ambientBlob3 ?? teal,
              other.ambientBlob3 ?? other.teal,
              t,
            ),
      ambientBlob4: (ambientBlob4 == null && other.ambientBlob4 == null)
          ? null
          : Color.lerp(
              ambientBlob4 ?? (isDark ? IosColors.brandBlue : pink),
              other.ambientBlob4 ??
                  (other.isDark ? IosColors.brandBlue : other.pink),
              t,
            ),
      featuredThemeId: t < 0.5 ? featuredThemeId : other.featuredThemeId,
      featuredThemeMotif: t < 0.5 ? featuredThemeMotif : other.featuredThemeMotif,
      featuredThemeEffects: t < 0.5 ? featuredThemeEffects : other.featuredThemeEffects,
      featuredExplicitEffects:
          t < 0.5 ? featuredExplicitEffects : other.featuredExplicitEffects,
      featuredFireworks: t < 0.5 ? featuredFireworks : other.featuredFireworks,
      featuredBackground:
          t < 0.5 ? featuredBackground : other.featuredBackground,
      featuredParticles: t < 0.5 ? featuredParticles : other.featuredParticles,
      featuredParticleSpec:
          t < 0.5 ? featuredParticleSpec : other.featuredParticleSpec,
      featuredParticleLayers:
          t < 0.5 ? featuredParticleLayers : other.featuredParticleLayers,
      featuredCustomCanvas:
          t < 0.5 ? featuredCustomCanvas : other.featuredCustomCanvas,
    );
  }
}

class CelstColors {
  static const Color blueDark = IosColors.accentTextLight;
  static const Color bluePrimary = IosColors.systemBlueLight;
  static const Color blueLight = Color(0xFF2E93FF);
  static const Color stepBarBg = Color(0x14007AFF);
  static const Color stepBarBorder = Color(0x33007AFF);
  static const Color canvasBg = IosColors.systemGroupedBgLight;
  static const Color cardBorder = Color(0x263C3C43);
  static const Color infoBg = Color(0x17007AFF);
  static const Color infoBorder = Color(0x47007AFF);

  static const Color textPrimary = IosColors.labelLight;
  static const Color textBody = Color(0xCC000000);
  static const Color textMuted = IosColors.secondaryLabelLight;
  static const Color textSubtle = IosColors.tertiaryLabelLight;

  static const Color green = IosColors.systemGreenLight;
  static const Color greenDark = IosColors.greenTextLight;
  static const Color greenBg = Color(0x1F34C759);
  static const Color greenBorder = Color(0x5934C759);

  static const Color red = IosColors.systemRedLight;
  static const Color redDark = IosColors.redTextLight;
  static const Color redBg = Color(0x1FFF3B30);
  static const Color redBorder = Color(0x59FF3B30);

  static const Color orange = IosColors.systemOrangeLight;
  static const Color orangeDark = IosColors.orangeTextLight;
  static const Color orangeBg = Color(0x1FFF9500);
  static const Color orangeBorder = Color(0x59FF9500);
  static const Color amber = Color(0xFFFFCC00);

  static const List<String> fontFallback = IosText.fontFallback;

  static CelstPalette of(BuildContext context) {
    final theme = Theme.of(context);
    return theme.extension<CelstPalette>() ??
        (theme.brightness == Brightness.dark
            ? CelstPalette.dark
            : CelstPalette.light);
  }

  static ThemeData _buildTheme(CelstPalette p) {
    final brightness = p.isDark ? Brightness.dark : Brightness.light;
    final baseColorScheme = ColorScheme.fromSeed(
      seedColor: p.accent,
      brightness: brightness,
      primary: p.accent,
      surface: p.surface,
      onSurface: p.label,
    );

    const buttonTextStyle = TextStyle(
      fontFamily: IosText.fontFamily,
      fontFamilyFallback: IosText.fontFallback,
      fontSize: 15,
      height: 1.0,
      leadingDistribution: TextLeadingDistribution.even,
      fontWeight: FontWeight.w600,
      letterSpacing: -0.2,
    );

    final filledBtnStyle = ButtonStyle(
      elevation: const WidgetStatePropertyAll(0),
      alignment: Alignment.center,
      tapTargetSize: MaterialTapTargetSize.shrinkWrap,
      visualDensity: VisualDensity.standard,
      minimumSize: const WidgetStatePropertyAll(Size(44, 44)),
      padding: const WidgetStatePropertyAll(
        EdgeInsets.symmetric(horizontal: 20, vertical: 0),
      ),
      shape: const WidgetStatePropertyAll(StadiumBorder()),
      foregroundColor: WidgetStateProperty.resolveWith((states) {
        if (states.contains(WidgetState.disabled)) {
          return Colors.white.withValues(alpha: 0.65);
        }
        return Colors.white;
      }),
      backgroundColor: const WidgetStatePropertyAll(Colors.transparent),
      overlayColor: WidgetStateProperty.resolveWith((states) {
        if (states.contains(WidgetState.pressed)) {
          return Colors.white.withValues(alpha: 0.16);
        }
        if (states.contains(WidgetState.hovered)) {
          return Colors.white.withValues(alpha: 0.08);
        }
        return Colors.transparent;
      }),
      textStyle: const WidgetStatePropertyAll(buttonTextStyle),
      backgroundBuilder: (context, states, child) {
        final disabled = states.contains(WidgetState.disabled);
        final pressed = states.contains(WidgetState.pressed);
        final hovered = states.contains(WidgetState.hovered);
        final baseBg = Color.lerp(
              p.accent,
              Colors.white,
              hovered && !pressed ? 0.10 : 0.0,
            ) ??
            p.accent;
        final topBg = Color.lerp(baseBg, Colors.white, pressed ? 0.04 : 0.14) ??
            baseBg;
        return Opacity(
          opacity: disabled ? 0.40 : 1.0,
          child: DecoratedBox(
            decoration: ShapeDecoration(
              shape: const StadiumBorder(),
              gradient: LinearGradient(
                begin: Alignment.topCenter,
                end: Alignment.bottomCenter,
                colors: [topBg, baseBg],
              ),
              shadows: disabled
                  ? null
                  : [
                      BoxShadow(
                        color: p.accent.withValues(alpha: p.isDark ? 0.42 : 0.34),
                        blurRadius: pressed ? 10 : 18,
                        offset: Offset(0, pressed ? 4 : 8),
                      ),
                    ],
            ),
            child: Stack(
              fit: StackFit.passthrough,
              alignment: Alignment.center,
              children: [
                Positioned(
                  top: 0,
                  left: 10,
                  right: 10,
                  height: 18,
                  child: IgnorePointer(
                    child: DecoratedBox(
                      decoration: ShapeDecoration(
                        shape: const StadiumBorder(),
                        gradient: LinearGradient(
                          begin: Alignment.topCenter,
                          end: Alignment.bottomCenter,
                          colors: [
                            Colors.white.withValues(alpha: pressed ? 0.25 : 0.36),
                            Colors.white.withValues(alpha: 0.0),
                          ],
                        ),
                      ),
                    ),
                  ),
                ),
                if (child != null)
                  DefaultTextHeightBehavior(
                    textHeightBehavior: const TextHeightBehavior(
                      applyHeightToFirstAscent: false,
                      applyHeightToLastDescent: false,
                      leadingDistribution: TextLeadingDistribution.even,
                    ),
                    child: child,
                  ),
              ],
            ),
          ),
        );
      },
    );

    final glassBtnStyle = ButtonStyle(
      elevation: const WidgetStatePropertyAll(0),
      alignment: Alignment.center,
      tapTargetSize: MaterialTapTargetSize.shrinkWrap,
      visualDensity: VisualDensity.standard,
      minimumSize: const WidgetStatePropertyAll(Size(44, 44)),
      padding: const WidgetStatePropertyAll(
        EdgeInsets.symmetric(horizontal: 18, vertical: 0),
      ),
      shape: const WidgetStatePropertyAll(StadiumBorder()),
      foregroundColor: WidgetStateProperty.resolveWith((states) {
        if (states.contains(WidgetState.disabled)) {
          return p.accent.withValues(alpha: 0.40);
        }
        return p.accent;
      }),
      backgroundColor: const WidgetStatePropertyAll(Colors.transparent),
      side: WidgetStatePropertyAll(
        BorderSide(
          color: p.isDark ? const Color(0x2EFFFFFF) : const Color(0x38007AFF),
          width: 0.8,
        ),
      ),
      overlayColor: WidgetStateProperty.resolveWith((states) {
        if (states.contains(WidgetState.pressed)) {
          return p.accent.withValues(alpha: 0.12);
        }
        if (states.contains(WidgetState.hovered)) {
          return p.accent.withValues(alpha: 0.06);
        }
        return Colors.transparent;
      }),
      textStyle: const WidgetStatePropertyAll(buttonTextStyle),
      backgroundBuilder: (context, states, child) {
        final spec = GlassSpec.of(GlassMaterial.thin);
        return DecoratedBox(
          decoration: ShapeDecoration(
            color: spec.tint(isDark: p.isDark),
            shape: StadiumBorder(
              side: BorderSide(color: spec.border(isDark: p.isDark), width: 0.7),
            ),
          ),
          child: DefaultTextHeightBehavior(
            textHeightBehavior: const TextHeightBehavior(
              applyHeightToFirstAscent: false,
              applyHeightToLastDescent: false,
              leadingDistribution: TextLeadingDistribution.even,
            ),
            child: child ?? const SizedBox.shrink(),
          ),
        );
      },
    );

    final plainBtnStyle = ButtonStyle(
      alignment: Alignment.center,
      tapTargetSize: MaterialTapTargetSize.shrinkWrap,
      visualDensity: VisualDensity.standard,
      minimumSize: const WidgetStatePropertyAll(Size(44, 44)),
      padding: const WidgetStatePropertyAll(
        EdgeInsets.symmetric(horizontal: 14, vertical: 0),
      ),
      shape: const WidgetStatePropertyAll(StadiumBorder()),
      foregroundColor: WidgetStateProperty.resolveWith((states) {
        if (states.contains(WidgetState.disabled)) {
          return p.accent.withValues(alpha: 0.35);
        }
        if (states.contains(WidgetState.pressed)) {
          return p.accent.withValues(alpha: 0.45);
        }
        return p.accent;
      }),
      overlayColor: const WidgetStatePropertyAll(Colors.transparent),
      textStyle: WidgetStatePropertyAll(
        buttonTextStyle.copyWith(fontWeight: FontWeight.w500),
      ),
    );

    final base = ThemeData(
      useMaterial3: true,
      brightness: brightness,
      fontFamily: 'NotoSansSC',
      scaffoldBackgroundColor: Colors.transparent,
      canvasColor: p.canvasBg,
      dividerColor: p.separator,
      splashFactory: NoSplash.splashFactory,
      highlightColor: Colors.transparent,
      colorScheme: baseColorScheme,
      pageTransitionsTheme: const PageTransitionsTheme(
        builders: {
          TargetPlatform.android: _CelstIosPageTransitionsBuilder(),
          TargetPlatform.iOS: _CelstIosPageTransitionsBuilder(),
          TargetPlatform.macOS: _CelstIosPageTransitionsBuilder(),
          TargetPlatform.windows: _CelstIosPageTransitionsBuilder(),
          TargetPlatform.linux: _CelstIosPageTransitionsBuilder(),
          TargetPlatform.fuchsia: _CelstIosPageTransitionsBuilder(),
        },
      ),
      cardTheme: CardThemeData(
        color: p.surface,
        elevation: 0,
        shape: CelstShape.squircle(
          IosRadius.lg,
          side: BorderSide(color: p.borderSubtle, width: 0.7),
        ),
      ),
      elevatedButtonTheme: ElevatedButtonThemeData(style: filledBtnStyle),
      filledButtonTheme: FilledButtonThemeData(style: filledBtnStyle),
      outlinedButtonTheme: OutlinedButtonThemeData(style: glassBtnStyle),
      textButtonTheme: TextButtonThemeData(style: plainBtnStyle),
      chipTheme: ChipThemeData(
        backgroundColor: p.fill,
        selectedColor: p.accent,
        disabledColor: p.tertiaryFill,
        checkmarkColor: Colors.white,
        showCheckmark: false,
        padding: EdgeInsets.zero,
        labelPadding: const EdgeInsets.symmetric(horizontal: 12, vertical: 4),
        side: BorderSide.none,
        shape: const StadiumBorder(),
        labelStyle: IosText.footnote(color: p.label).copyWith(
          fontWeight: FontWeight.w600,
          height: 1.0,
          leadingDistribution: TextLeadingDistribution.even,
          fontFeatures: IosText.tabular,
        ),
        secondaryLabelStyle: IosText.footnote(color: Colors.white).copyWith(
          fontWeight: FontWeight.w600,
          height: 1.0,
          leadingDistribution: TextLeadingDistribution.even,
          fontFeatures: IosText.tabular,
        ),
      ),
      sliderTheme: SliderThemeData(
        trackHeight: 4,
        activeTrackColor: p.accent,
        inactiveTrackColor: p.fill,
        thumbColor: Colors.white,
        overlayColor: p.accent.withValues(alpha: 0.12),
        thumbShape: const RoundSliderThumbShape(
          enabledThumbRadius: 12,
          elevation: 3,
          pressedElevation: 5,
        ),
        showValueIndicator: ShowValueIndicator.never,
      ),
      progressIndicatorTheme: ProgressIndicatorThemeData(
        color: p.accent,
        linearTrackColor: p.fill,
        linearMinHeight: 5,
        borderRadius: BorderRadius.circular(IosRadius.capsule),
        strokeCap: StrokeCap.round,
      ),
      dialogTheme: DialogThemeData(
        backgroundColor: p.dialogBg,
        surfaceTintColor: Colors.transparent,
        elevation: 0,
        shape: CelstShape.squircle(IosRadius.xl),
      ),
      bottomSheetTheme: BottomSheetThemeData(
        backgroundColor: p.dialogBg,
        surfaceTintColor: Colors.transparent,
        elevation: 0,
        shape: const RoundedRectangleBorder(
          borderRadius: BorderRadius.vertical(top: Radius.circular(IosRadius.xl)),
        ),
      ),
      popupMenuTheme: PopupMenuThemeData(
        color: GlassSpec.of(GlassMaterial.thick).tint(isDark: p.isDark),
        surfaceTintColor: Colors.transparent,
        elevation: 12,
        shadowColor: GlassSpec.of(GlassMaterial.thick).shadow(isDark: p.isDark),
        shape: CelstShape.squircle(
          14,
          side: BorderSide(
            color: GlassSpec.of(GlassMaterial.thick).border(isDark: p.isDark),
            width: 0.7,
          ),
        ),
      ),
      extensions: [p],
    );

    return base.copyWith(
      textTheme: base.textTheme.apply(
        fontFamily: 'NotoSansSC',
        fontFamilyFallback: fontFallback,
        bodyColor: p.textBody,
        displayColor: p.textPrimary,
      ),
    );
  }

  static CelstPalette _applyFeatured(
    CelstPalette base,
    FeaturedThemeConfig? featured,
  ) {
    if (featured == null) return base;
    final c = base.isDark ? featured.dark : featured.light;
    return base.copyWith(
      accent: c.accent,
      accentDark: c.accentDark,
      accentSoft: c.accentSoft,
      accentBorder: c.accentBorder,
      canvasBg: c.canvasBg,
      ambientBlob1: c.blob1,
      ambientBlob2: c.blob2,
      ambientBlob3: c.blob3,
      ambientBlob4: c.blob4,
      featuredThemeId: featured.id,
      featuredThemeMotif: featured.motif,
      featuredThemeEffects: featured.effects,
      featuredExplicitEffects: featured.hasExplicitEffects,
      featuredFireworks: featured.fireworks,
      featuredBackground: featured.background,
      featuredParticles: featured.particles,
      featuredParticleSpec: featured.particleSpec,
      featuredParticleLayers: featured.particleLayers,
      featuredCustomCanvas: featured.customCanvas,
    );
  }

  static ThemeData theme({FeaturedThemeConfig? featuredTheme}) =>
      _buildTheme(_applyFeatured(CelstPalette.light, featuredTheme));

  static ThemeData darkTheme({FeaturedThemeConfig? featuredTheme}) =>
      _buildTheme(_applyFeatured(CelstPalette.dark, featuredTheme));
}

String formatMmSs(int seconds) {
  final s = seconds < 0 ? 0 : seconds;
  final m = s ~/ 60;
  final r = s % 60;
  return '${m.toString().padLeft(2, '0')}:${r.toString().padLeft(2, '0')}';
}

/// Overlapping cross-fade curves for top-level app route switches so outgoing
/// and incoming screens never dip to zero opacity simultaneously.
const Duration kCelstRouteSwitchDuration = Duration(milliseconds: 200);
const Curve kCelstRouteSwitchInCurve = Curves.easeOutCubic;
const Curve kCelstRouteSwitchOutCurve = Curves.easeInCubic;

/// Coordinates browser-initiated pop transitions on Web so
/// `SingleEntryBrowserHistory`'s native exit/re-enter cycle never plays a
/// second 300ms slide-out animation on top of the browser's own back transition.
class CelstPageTransitionCoordinator {
  CelstPageTransitionCoordinator._();

  static bool _browserPopPending = false;
  static int _browserPopGeneration = 0;

  @visibleForTesting
  static bool? debugForceWebOverride;

  static bool get _isWebActive => debugForceWebOverride ?? kIsWeb;

  static bool get isBrowserPopPending => _isWebActive && _browserPopPending;

  /// Marks that the current `didPopRoute()` event originated from the browser
  /// (Back button or edge swipe-back) on Web. Cleared automatically after the
  /// current frame so blocked `PopScope` routes never affect later in-app pops.
  static void markBrowserPopPending() {
    if (!_isWebActive) return;
    _browserPopPending = true;
    final gen = ++_browserPopGeneration;
    WidgetsBinding.instance.addPostFrameCallback((_) {
      if (_browserPopGeneration == gen) {
        _browserPopPending = false;
      }
    });
    WidgetsBinding.instance.scheduleFrame();
  }

  /// Consumes the pending Web browser-pop flag for a single [CelstPageRoute].
  static bool consumeBrowserPopForPageRoute() {
    if (!isBrowserPopPending) return false;
    _browserPopPending = false;
    return true;
  }

  @visibleForTesting
  static void resetForTest() {
    _browserPopPending = false;
    _browserPopGeneration = 0;
    debugForceWebOverride = null;
  }
}

/// Observes `didPopRoute()` before `_WidgetsAppState` handles it.
///
/// Must wrap [MaterialApp] (not inside `MaterialApp.builder`) because
/// `WidgetsBinding.handlePopRoute()` iterates `_observers` in FIFO registration
/// order and short-circuits on the first observer returning `true`. Returning
/// `false` lets `WidgetsApp.didPopRoute()` -> `Navigator.maybePop()` ->
/// `PopScope` proceed natively while recording the browser-pop hint on Web.
class CelstWebPopRouteObserver extends StatefulWidget {
  final Widget child;

  const CelstWebPopRouteObserver({
    super.key,
    required this.child,
  });

  @override
  State<CelstWebPopRouteObserver> createState() =>
      _CelstWebPopRouteObserverState();
}

class _CelstWebPopRouteObserverState extends State<CelstWebPopRouteObserver>
    with WidgetsBindingObserver {
  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addObserver(this);
  }

  @override
  void dispose() {
    WidgetsBinding.instance.removeObserver(this);
    super.dispose();
  }

  @override
  Future<bool> didPopRoute() {
    CelstPageTransitionCoordinator.markBrowserPopPending();
    return SynchronousFuture<bool>(false);
  }

  @override
  Widget build(BuildContext context) => widget.child;
}

/// [MaterialPageRoute] that completes immediately on Web browser-initiated pops
/// so the browser's native back animation is never followed by a second Flutter
/// reverse slide-out.
class CelstPageRoute<T> extends MaterialPageRoute<T> {
  CelstPageRoute({
    required super.builder,
    super.settings,
    super.maintainState = true,
    super.fullscreenDialog = false,
  });

  bool _snapImmediateReverse = false;

  @override
  Duration get reverseTransitionDuration =>
      _snapImmediateReverse ? Duration.zero : super.reverseTransitionDuration;

  @override
  bool didPop(T? result) {
    final snapImmediate =
        CelstPageTransitionCoordinator.consumeBrowserPopForPageRoute();
    if (snapImmediate && controller != null) {
      _snapImmediateReverse = true;
      controller!.reverseDuration = Duration.zero;
      controller!.reset();
    }
    return super.didPop(result);
  }
}

/// Lightweight iOS-style slide + parallax page transition compatible with
/// Flutter 3.50+ without importing deprecated/split Cupertino transition classes.
class _CelstIosPageTransitionsBuilder extends PageTransitionsBuilder {
  const _CelstIosPageTransitionsBuilder();

  @override
  Widget buildTransitions<T>(
    PageRoute<T> route,
    BuildContext context,
    Animation<double> animation,
    Animation<double> secondaryAnimation,
    Widget child,
  ) {
    if (MediaQuery.maybeDisableAnimationsOf(context) ?? false) {
      return child;
    }
    return _CelstIosPageTransition(
      animation: animation,
      secondaryAnimation: secondaryAnimation,
      child: child,
    );
  }
}

class _CelstIosPageTransition extends StatefulWidget {
  final Animation<double> animation;
  final Animation<double> secondaryAnimation;
  final Widget child;

  const _CelstIosPageTransition({
    required this.animation,
    required this.secondaryAnimation,
    required this.child,
  });

  @override
  State<_CelstIosPageTransition> createState() =>
      _CelstIosPageTransitionState();
}

class _CelstIosPageTransitionState extends State<_CelstIosPageTransition> {
  static final Animatable<Offset> _primaryTween = Tween<Offset>(
    begin: const Offset(1.0, 0.0),
    end: Offset.zero,
  );
  static final Animatable<Offset> _secondaryTween = Tween<Offset>(
    begin: Offset.zero,
    end: const Offset(-0.28, 0.0),
  );
  static const Animation<Offset> _zeroOffsetAnimation =
      AlwaysStoppedAnimation<Offset>(Offset.zero);
  static const Animation<Offset> _offscreenRightAnimation =
      AlwaysStoppedAnimation<Offset>(Offset(1.0, 0.0));

  late CurvedAnimation _primaryCurve;
  late CurvedAnimation _secondaryCurve;
  late Animation<Offset> _primaryPosition;
  late Animation<Offset> _secondaryPosition;
  bool _suppressPrimaryReverse = false;
  bool _suppressSecondaryReverse = false;

  void _handlePrimaryStatus(AnimationStatus status) {
    final shouldSuppress = status == AnimationStatus.reverse &&
        CelstPageTransitionCoordinator.isBrowserPopPending;
    if (shouldSuppress && !_suppressPrimaryReverse) {
      if (!mounted) return;
      setState(() => _suppressPrimaryReverse = true);
    } else if (status != AnimationStatus.reverse && _suppressPrimaryReverse) {
      if (!mounted) return;
      setState(() => _suppressPrimaryReverse = false);
    }
  }

  void _handleSecondaryStatus(AnimationStatus status) {
    final shouldSuppress = status == AnimationStatus.reverse &&
        CelstPageTransitionCoordinator.isBrowserPopPending;
    if (shouldSuppress && !_suppressSecondaryReverse) {
      if (!mounted) return;
      setState(() => _suppressSecondaryReverse = true);
    } else if (status != AnimationStatus.reverse && _suppressSecondaryReverse) {
      if (!mounted) return;
      setState(() => _suppressSecondaryReverse = false);
    }
  }

  void _attachPrimary() {
    _primaryCurve = CurvedAnimation(
      parent: widget.animation,
      curve: Curves.linearToEaseOut,
      reverseCurve: Curves.easeInToLinear,
    );
    _primaryPosition = _primaryTween.animate(_primaryCurve);
    widget.animation.addStatusListener(_handlePrimaryStatus);
  }

  void _attachSecondary() {
    _secondaryCurve = CurvedAnimation(
      parent: widget.secondaryAnimation,
      curve: Curves.linearToEaseOut,
      reverseCurve: Curves.easeInToLinear,
    );
    _secondaryPosition = _secondaryTween.animate(_secondaryCurve);
    widget.secondaryAnimation.addStatusListener(_handleSecondaryStatus);
  }

  @override
  void initState() {
    super.initState();
    _attachPrimary();
    _attachSecondary();
  }

  @override
  void didUpdateWidget(covariant _CelstIosPageTransition oldWidget) {
    super.didUpdateWidget(oldWidget);
    if (oldWidget.animation != widget.animation) {
      oldWidget.animation.removeStatusListener(_handlePrimaryStatus);
      _primaryCurve.dispose();
      _suppressPrimaryReverse = false;
      _attachPrimary();
    }
    if (oldWidget.secondaryAnimation != widget.secondaryAnimation) {
      oldWidget.secondaryAnimation.removeStatusListener(_handleSecondaryStatus);
      _secondaryCurve.dispose();
      _suppressSecondaryReverse = false;
      _attachSecondary();
    }
  }

  @override
  void dispose() {
    widget.animation.removeStatusListener(_handlePrimaryStatus);
    widget.secondaryAnimation.removeStatusListener(_handleSecondaryStatus);
    _primaryCurve.dispose();
    _secondaryCurve.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    final sliding = SlideTransition(
      position: _suppressSecondaryReverse
          ? _zeroOffsetAnimation
          : _secondaryPosition,
      child: SlideTransition(
        position: _suppressPrimaryReverse
            ? _offscreenRightAnimation
            : _primaryPosition,
        child: widget.child,
      ),
    );
    return AnimatedBuilder(
      animation: _secondaryCurve,
      child: sliding,
      builder: (ctx, c) {
        final progress = _suppressSecondaryReverse
            ? 0.0
            : _secondaryCurve.value.clamp(0.0, 1.0);
        final active = progress > 0.0;
        final visibleFraction = (1.0 - progress).clamp(0.0, 1.0);
        final palette = active ? CelstColors.of(ctx) : null;
        return ClipRect(
          clipBehavior: active ? Clip.hardEdge : Clip.none,
          clipper: active ? _CelstTransitionSplitClipper(visibleFraction) : null,
          child: CustomPaint(
            foregroundPainter: palette != null
                ? _CelstTransitionEdgeShadowPainter(
                    visibleFraction: visibleFraction,
                    progress: progress,
                    isDark: palette.isDark,
                  )
                : null,
            child: c,
          ),
        );
      },
    );
  }
}

class _CelstTransitionSplitClipper extends CustomClipper<Rect> {
  final double visibleFraction;

  const _CelstTransitionSplitClipper(this.visibleFraction);

  @override
  Rect getClip(Size size) {
    return Rect.fromLTRB(0.0, 0.0, size.width * visibleFraction, size.height);
  }

  @override
  bool shouldReclip(covariant _CelstTransitionSplitClipper oldClipper) {
    return oldClipper.visibleFraction != visibleFraction;
  }
}

class _CelstTransitionEdgeShadowPainter extends CustomPainter {
  final double visibleFraction;
  final double progress;
  final bool isDark;

  const _CelstTransitionEdgeShadowPainter({
    required this.visibleFraction,
    required this.progress,
    required this.isDark,
  });

  @override
  void paint(Canvas canvas, Size size) {
    final splitX = size.width * visibleFraction;
    if (splitX <= 0.0) return;

    final scrimAlpha = (isDark ? 0.14 : 0.05) * progress;
    if (scrimAlpha > 0.001) {
      canvas.drawRect(
        Rect.fromLTRB(0.0, 0.0, splitX, size.height),
        Paint()..color = Colors.black.withValues(alpha: scrimAlpha),
      );
    }

    final shadowAlpha = (isDark ? 0.30 : 0.12) * math.sin(math.pi * progress);
    if (shadowAlpha > 0.001) {
      final shadowStart = math.max(0.0, splitX - 20.0);
      final shadowRect = Rect.fromLTRB(shadowStart, 0.0, splitX, size.height);
      canvas.drawRect(
        shadowRect,
        Paint()
          ..shader = LinearGradient(
            begin: Alignment.centerLeft,
            end: Alignment.centerRight,
            colors: [
              Colors.transparent,
              Colors.black.withValues(alpha: shadowAlpha),
            ],
          ).createShader(shadowRect),
      );
    }
  }

  @override
  bool shouldRepaint(covariant _CelstTransitionEdgeShadowPainter oldDelegate) {
    return oldDelegate.visibleFraction != visibleFraction ||
        oldDelegate.progress != progress ||
        oldDelegate.isDark != isDark;
  }
}
