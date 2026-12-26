import 'package:flutter/material.dart';

import '../theme/celst_theme.dart';

/// Responsive multi-bar real-time audio level meter that supports intrinsic dimensions
/// (safe inside IntrinsicHeight / Row / Expanded) on both mobile and desktop layouts.
class LiveWaveform extends StatelessWidget {
  final List<double> levels;
  final int barCount;
  final double height;
  final bool active;

  const LiveWaveform({
    super.key,
    required this.levels,
    this.barCount = 24,
    this.height = 28,
    this.active = true,
  });

  @override
  Widget build(BuildContext context) {
    final p = CelstColors.of(context);
    return SizedBox(
      width: double.infinity,
      height: height,
      child: CustomPaint(
        painter: _WaveformPainter(
          levels: levels,
          barCount: barCount,
          active: active,
          inactiveColor: p.isDark
              ? const Color(0xFF334155)
              : const Color(0xFFCBD5E1),
          activeColor: p.green,
          lowColor: p.isDark
              ? const Color(0xFF166534)
              : const Color(0xFF86EFAC),
        ),
      ),
    );
  }
}

class _WaveformPainter extends CustomPainter {
  final List<double> levels;
  final int barCount;
  final bool active;
  final Color inactiveColor;
  final Color activeColor;
  final Color lowColor;

  _WaveformPainter({
    required this.levels,
    required this.barCount,
    required this.active,
    required this.inactiveColor,
    required this.activeColor,
    required this.lowColor,
  });

  @override
  void paint(Canvas canvas, Size size) {
    if (size.width <= 0 || size.height <= 0) return;
    final safeBars = barCount < 6 ? 6 : barCount;
    final step = size.width / safeBars;
    final bw = (step * 0.58).clamp(2.0, 6.0);
    final cy = size.height / 2;

    for (var i = 0; i < safeBars; i++) {
      final srcIdx = levels.length - safeBars + i;
      final raw = (srcIdx >= 0 && srcIdx < levels.length) ? levels[srcIdx] : 0.0;
      final lvl = active ? raw.clamp(0.10, 1.0) : 0.14;
      final h = ((size.height - 2) * lvl).clamp(3.0, size.height - 2);
      final color = !active
          ? inactiveColor
          : (lvl >= 0.78
              ? CelstColors.amber
              : (lvl >= 0.18 ? activeColor : lowColor));
      final paint = Paint()..color = color;
      final x = i * step + (step - bw) / 2;
      canvas.drawRRect(
        RRect.fromRectAndRadius(
          Rect.fromLTWH(x, cy - h / 2, bw, h),
          const Radius.circular(2),
        ),
        paint,
      );
    }
  }

  @override
  bool shouldRepaint(covariant _WaveformPainter oldDelegate) => true;
}
