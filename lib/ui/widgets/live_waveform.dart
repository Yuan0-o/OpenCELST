import 'package:flutter/material.dart';

import '../theme/celst_theme.dart';

/// Multi-bar real-time audio level meter matching the exam mockup design.
class LiveWaveform extends StatelessWidget {
  final List<double> levels;
  final int barCount;
  final double height;
  final bool active;

  const LiveWaveform({
    super.key,
    required this.levels,
    this.barCount = 34,
    this.height = 32,
    this.active = true,
  });

  @override
  Widget build(BuildContext context) {
    return SizedBox(
      height: height,
      child: CustomPaint(
        size: Size(double.infinity, height),
        painter: _WaveformPainter(
          levels: levels,
          barCount: barCount,
          active: active,
        ),
      ),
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
    final bw = (size.width / barCount) * 0.56;
    final step = size.width / barCount;
    final cy = size.height / 2;

    for (var i = 0; i < barCount; i++) {
      final srcIdx = levels.length - barCount + i;
      final lvl = (active && srcIdx >= 0 && srcIdx < levels.length)
          ? levels[srcIdx].clamp(0.08, 1.0)
          : 0.12;
      final h = (size.height - 2) * lvl;
      final color = !active
          ? const Color(0xFFCBD5E1)
          : (lvl >= 0.78 ? CelstColors.amber : CelstColors.green);
      final paint = Paint()..color = color;
      final x = i * step + (step - bw) / 2;
      final rect = RRect.fromRectAndRadius(
        Rect.fromLTWH(x, cy - h / 2, bw, h),
        const Radius.circular(2),
      );
      canvas.drawRRect(rect, paint);
    }
  }

  @override
  bool shouldRepaint(covariant _WaveformPainter oldDelegate) => true;
}
