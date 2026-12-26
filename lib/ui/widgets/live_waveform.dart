import 'package:flutter/material.dart';

import '../theme/celst_theme.dart';
import '../theme/ios_tokens.dart';

/// Responsive iOS Voice Memos style multi-bar real-time audio level meter
/// supporting intrinsic dimensions inside `IntrinsicHeight` / `Row` / `Expanded`.
class LiveWaveform extends StatelessWidget {
  final List<double> levels;
  final int barCount;
  final double height;
  final bool active;
  final bool isRecording;

  const LiveWaveform({
    super.key,
    required this.levels,
    this.barCount = 24,
    this.height = 28,
    this.active = true,
    this.isRecording = false,
  });

  @override
  Widget build(BuildContext context) {
    final p = CelstColors.of(context);
    final primaryBar = isRecording ? p.red : p.accent;
    return SizedBox(
      width: double.infinity,
      height: height,
      child: CustomPaint(
        painter: _WaveformPainter(
          levels: levels,
          barCount: barCount,
          active: active,
          inactiveColor: p.fill,
          activeColor: primaryBar,
          lowColor: primaryBar.withValues(alpha: 0.42),
          peakColor: p.orange,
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
  final Color peakColor;

  _WaveformPainter({
    required this.levels,
    required this.barCount,
    required this.active,
    required this.inactiveColor,
    required this.activeColor,
    required this.lowColor,
    required this.peakColor,
  });

  @override
  void paint(Canvas canvas, Size size) {
    if (size.width <= 0 || size.height <= 0) return;
    final safeBars = barCount < 6 ? 6 : barCount;
    final step = size.width / safeBars;
    final bw = (step * 0.50).clamp(2.5, 4.5);
    final cy = size.height / 2;

    for (var i = 0; i < safeBars; i++) {
      final srcIdx = levels.length - safeBars + i;
      final raw = (srcIdx >= 0 && srcIdx < levels.length) ? levels[srcIdx] : 0.0;
      final lvl = active ? raw.clamp(0.10, 1.0) : 0.14;
      final h = ((size.height - 2) * lvl).clamp(3.0, size.height - 2);
      final color = !active
          ? inactiveColor
          : (lvl >= 0.80
              ? peakColor
              : (lvl >= 0.20 ? activeColor : lowColor));
      final paint = Paint()..color = color;
      final x = i * step + (step - bw) / 2;
      canvas.drawRRect(
        RRect.fromRectAndRadius(
          Rect.fromLTWH(x, cy - h / 2, bw, h),
          const Radius.circular(IosRadius.capsule),
        ),
        paint,
      );
    }
  }

  @override
  bool shouldRepaint(covariant _WaveformPainter oldDelegate) => true;
}
