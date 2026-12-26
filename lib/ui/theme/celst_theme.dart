import 'package:flutter/material.dart';
import 'package:flutter/services.dart';

/// Unified maximum content width for desktop widescreen layouts.
const double kDesktopMaxWidth = 1140.0;

/// System bar styling matching the dark-blue [CelstTopBar] and themed bottom bars
/// across Android (including API 35+ edge-to-edge) and iOS.
SystemUiOverlayStyle celstSystemUiOverlayStyle(Brightness brightness) {
  final isDark = brightness == Brightness.dark;
  return SystemUiOverlayStyle(
    statusBarColor: Colors.transparent,
    statusBarIconBrightness: Brightness.light,
    statusBarBrightness: Brightness.dark,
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
  statusBarIconBrightness: Brightness.light,
  statusBarBrightness: Brightness.dark,
  systemStatusBarContrastEnforced: false,
  systemNavigationBarColor: Colors.transparent,
  systemNavigationBarIconBrightness: Brightness.dark,
  systemNavigationBarDividerColor: Colors.transparent,
  systemNavigationBarContrastEnforced: false,
);

/// True when running on a desktop/landscape wide screen; false for portrait/mobile screens.
bool isDesktopLandscape(BuildContext context) {
  final size = MediaQuery.sizeOf(context);
  return size.width >= 720 && size.width > size.height;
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
  });

  static const CelstPalette light = CelstPalette(
    isDark: false,
    canvasBg: Color(0xFFF4F7FB),
    surface: Color(0xFFFFFFFF),
    surfaceAlt: Color(0xFFF8FAFC),
    surfaceMuted: Color(0xFFF1F5F9),
    dialogBg: Color(0xFFFFFFFF),
    border: Color(0xFFDCE4EE),
    borderSubtle: Color(0xFFE5ECF4),
    divider: Color(0xFFEEF2F7),
    topBarStart: Color(0xFF1557A8),
    topBarEnd: Color(0xFF1F72D4),
    accent: Color(0xFF1F72D4),
    accentDark: Color(0xFF1557A8),
    accentSoft: Color(0xFFEFF6FF),
    accentBorder: Color(0xFF93C5FD),
    stepBarBg: Color(0xFFEBF2FC),
    stepBarBorder: Color(0xFFCFDDF2),
    infoBg: Color(0xFFEFF6FF),
    infoBorder: Color(0xFF93C5FD),
    progressTrack: Color(0xFFE2E8F0),
    textPrimary: Color(0xFF0F172A),
    textBody: Color(0xFF334155),
    textMuted: Color(0xFF64748B),
    textSubtle: Color(0xFF94A3B8),
    green: Color(0xFF16A34A),
    greenText: Color(0xFF166534),
    greenBg: Color(0xFFF0FDF4),
    greenBorder: Color(0xFF86EFAC),
    red: Color(0xFFDC2626),
    redText: Color(0xFF991B1B),
    redBg: Color(0xFFFEF2F2),
    redBorder: Color(0xFFFECACA),
    orange: Color(0xFFEA580C),
    orangeText: Color(0xFFC2410C),
    orangeBg: Color(0xFFFFF7ED),
    orangeBorder: Color(0xFFFDBA74),
    glassStart: Color(0xC7FFFFFF),
    glassMid: Color(0x99EDF5FF),
    glassEnd: Color(0xBDFFFFFF),
    glassBorder: Color(0xE0FFFFFF),
    glassSheen: Color(0x8CFFFFFF),
    glassPillStart: Color(0x332B85E4),
    glassPillEnd: Color(0x1F1F72D4),
    glassPillBorder: Color(0xEBFFFFFF),
    glassShadow: Color(0x240F2D5C),
    glassActiveFg: Color(0xFF1557A8),
    glassInactiveFg: Color(0xFF64748B),
  );

  static const CelstPalette dark = CelstPalette(
    isDark: true,
    canvasBg: Color(0xFF0B111C),
    surface: Color(0xFF131C2B),
    surfaceAlt: Color(0xFF182336),
    surfaceMuted: Color(0xFF1E2B42),
    dialogBg: Color(0xFF162032),
    border: Color(0xFF243247),
    borderSubtle: Color(0xFF1E2B3E),
    divider: Color(0xFF223047),
    topBarStart: Color(0xFF0D2548),
    topBarEnd: Color(0xFF143A70),
    accent: Color(0xFF4C9AFF),
    accentDark: Color(0xFF93C5FD),
    accentSoft: Color(0xFF172844),
    accentBorder: Color(0xFF2F5B9E),
    stepBarBg: Color(0xFF132036),
    stepBarBorder: Color(0xFF253B5E),
    infoBg: Color(0xFF162640),
    infoBorder: Color(0xFF2E5796),
    progressTrack: Color(0xFF26354C),
    textPrimary: Color(0xFFF1F5F9),
    textBody: Color(0xFFCBD5E1),
    textMuted: Color(0xFF94A3B8),
    textSubtle: Color(0xFF64748B),
    green: Color(0xFF22C55E),
    greenText: Color(0xFF86EFAC),
    greenBg: Color(0xFF0E261B),
    greenBorder: Color(0xFF1E563B),
    red: Color(0xFFEF4444),
    redText: Color(0xFFFCA5A5),
    redBg: Color(0xFF2D1519),
    redBorder: Color(0xFF6B2830),
    orange: Color(0xFFF97316),
    orangeText: Color(0xFFFDBA74),
    orangeBg: Color(0xFF2E1D11),
    orangeBorder: Color(0xFF6E4122),
    glassStart: Color(0xC2131D2E),
    glassMid: Color(0xAD1A2840),
    glassEnd: Color(0xC2131D2E),
    glassBorder: Color(0x33FFFFFF),
    glassSheen: Color(0x1FFFFFFF),
    glassPillStart: Color(0x474C9AFF),
    glassPillEnd: Color(0x2E1F72D4),
    glassPillBorder: Color(0x4D93C5FD),
    glassShadow: Color(0x66000000),
    glassActiveFg: Color(0xFFE0EEFF),
    glassInactiveFg: Color(0xFF94A3B8),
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
    );
  }
}

class CelstColors {
  static const Color blueDark = Color(0xFF1557A8);
  static const Color bluePrimary = Color(0xFF1F72D4);
  static const Color blueLight = Color(0xFF2B85E4);
  static const Color stepBarBg = Color(0xFFEBF2FC);
  static const Color stepBarBorder = Color(0xFFCFDDF2);
  static const Color canvasBg = Color(0xFFF4F7FB);
  static const Color cardBorder = Color(0xFFDCE4EE);
  static const Color infoBg = Color(0xFFEFF6FF);
  static const Color infoBorder = Color(0xFF93C5FD);

  static const Color textPrimary = Color(0xFF0F172A);
  static const Color textBody = Color(0xFF334155);
  static const Color textMuted = Color(0xFF64748B);
  static const Color textSubtle = Color(0xFF94A3B8);

  static const Color green = Color(0xFF16A34A);
  static const Color greenDark = Color(0xFF166534);
  static const Color greenBg = Color(0xFFF0FDF4);
  static const Color greenBorder = Color(0xFF86EFAC);

  static const Color red = Color(0xFFDC2626);
  static const Color redDark = Color(0xFF991B1B);
  static const Color redBg = Color(0xFFFEF2F2);
  static const Color redBorder = Color(0xFFFECACA);

  static const Color orange = Color(0xFFEA580C);
  static const Color orangeDark = Color(0xFFC2410C);
  static const Color orangeBg = Color(0xFFFFF7ED);
  static const Color orangeBorder = Color(0xFFFDBA74);
  static const Color amber = Color(0xFFF59E0B);

  static const List<String> fontFallback = [
    'NotoSansSC',
    'PingFang SC',
    'Microsoft YaHei',
    'Noto Sans SC',
    'sans-serif',
  ];

  static CelstPalette of(BuildContext context) {
    final theme = Theme.of(context);
    return theme.extension<CelstPalette>() ??
        (theme.brightness == Brightness.dark
            ? CelstPalette.dark
            : CelstPalette.light);
  }

  static ThemeData theme() {
    final base = ThemeData(
      useMaterial3: true,
      brightness: Brightness.light,
      fontFamily: 'NotoSansSC',
      scaffoldBackgroundColor: CelstPalette.light.canvasBg,
      dividerColor: CelstPalette.light.divider,
      colorScheme: ColorScheme.fromSeed(
        seedColor: bluePrimary,
        brightness: Brightness.light,
        primary: bluePrimary,
        surface: CelstPalette.light.surface,
      ),
      cardTheme: CardThemeData(
        color: CelstPalette.light.surface,
        elevation: 0,
        shape: RoundedRectangleBorder(
          borderRadius: BorderRadius.circular(10),
          side: BorderSide(color: CelstPalette.light.border),
        ),
      ),
      dialogTheme: DialogThemeData(
        backgroundColor: CelstPalette.light.dialogBg,
        surfaceTintColor: Colors.transparent,
      ),
      bottomSheetTheme: BottomSheetThemeData(
        backgroundColor: CelstPalette.light.dialogBg,
        surfaceTintColor: Colors.transparent,
      ),
      extensions: const [CelstPalette.light],
    );
    return base.copyWith(
      textTheme: base.textTheme.apply(
        fontFamily: 'NotoSansSC',
        fontFamilyFallback: fontFallback,
      ),
    );
  }

  static ThemeData darkTheme() {
    final p = CelstPalette.dark;
    final base = ThemeData(
      useMaterial3: true,
      brightness: Brightness.dark,
      fontFamily: 'NotoSansSC',
      scaffoldBackgroundColor: p.canvasBg,
      dividerColor: p.divider,
      colorScheme: ColorScheme.fromSeed(
        seedColor: bluePrimary,
        brightness: Brightness.dark,
        primary: p.accent,
        surface: p.surface,
        onSurface: p.textPrimary,
      ),
      cardTheme: CardThemeData(
        color: p.surface,
        elevation: 0,
        shape: RoundedRectangleBorder(
          borderRadius: BorderRadius.circular(10),
          side: BorderSide(color: p.border),
        ),
      ),
      dialogTheme: DialogThemeData(
        backgroundColor: p.dialogBg,
        surfaceTintColor: Colors.transparent,
      ),
      bottomSheetTheme: BottomSheetThemeData(
        backgroundColor: p.dialogBg,
        surfaceTintColor: Colors.transparent,
      ),
      extensions: const [CelstPalette.dark],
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
}

String formatMmSs(int seconds) {
  final s = seconds < 0 ? 0 : seconds;
  final m = s ~/ 60;
  final r = s % 60;
  return '${m.toString().padLeft(2, '0')}:${r.toString().padLeft(2, '0')}';
}
