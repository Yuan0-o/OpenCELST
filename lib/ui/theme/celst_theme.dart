import 'package:flutter/material.dart';
import 'package:flutter/services.dart';

/// Unified maximum content width for desktop widescreen layouts.
const double kDesktopMaxWidth = 1140.0;

/// System bar styling matching the dark-blue [CelstTopBar] and white bottom bars
/// across Android (including API 35+ edge-to-edge) and iOS.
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

  static ThemeData theme() {
    final base = ThemeData(
      useMaterial3: true,
      fontFamily: 'NotoSansSC',
      scaffoldBackgroundColor: canvasBg,
      colorScheme: ColorScheme.fromSeed(
        seedColor: bluePrimary,
        primary: bluePrimary,
        surface: Colors.white,
      ),
      cardTheme: CardThemeData(
        color: Colors.white,
        elevation: 0,
        shape: RoundedRectangleBorder(
          borderRadius: BorderRadius.circular(10),
          side: const BorderSide(color: cardBorder),
        ),
      ),
    );
    return base.copyWith(
      textTheme: base.textTheme.apply(
        fontFamily: 'NotoSansSC',
        fontFamilyFallback: fontFallback,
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
