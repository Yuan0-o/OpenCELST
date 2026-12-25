import 'package:flutter/material.dart';

import '../theme/celst_theme.dart';

/// Responsive multi-bar real-time audio level meter using LayoutBuilder so it always has
/// explicit non-zero size on both narrow mobile screens and wide desktops.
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
    return LayoutBuilder(
      builder: (context, constraints) {
        final w = constraints.hasBoundedWidth && constraints.maxWidth > 20
            ? constraints.maxWidth
            : 140.0;
        return SizedBox(
          width: w,
          height: height,
          child: CustomPaint(
            size: Size(w, height),
            painter: _WaveformPainter(
              levels: levels,
              barCount: barCount,
              active: active,
            ),
          ),
        );
      },
    );
  }
}

class _WaveformPainter extends CustomPainter {
  final List<double> levels;
  final int barCount;
  final bool active;

  _WaveformPainter({
    required this.levels,
    required this.barCount,
    required this.active,
  });

  @override
  void paint(Canvas canvas, Size size) {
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
          ? const Color(0xFFCBD5E1)
          : (lvl >= 0.78
              ? CelstColors.amber
              : (lvl >= 0.18 ? CelstColors.green : const Color(0xFF86EFAC)));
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
