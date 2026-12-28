import 'dart:math' as math;

import 'package:flutter/material.dart';

import '../theme/celst_theme.dart';
import '../theme/ios_tokens.dart';

/// Soft iOS mesh/blob ambient gradient background with subtle anti-banding noise.
///
/// Animates slowly (28s cycle) only on non-exam screens when [animate] is true
/// and `MediaQuery.disableAnimations` is false. Exam/recording/report flows
/// pass `animate: false` for distraction-free stability and low CPU usage.
class CelstAmbientBackground extends StatefulWidget {
  final Widget child;
  final bool animate;

  const CelstAmbientBackground({
    super.key,
    required this.child,
    this.animate = true,
  });

  @override
  State<CelstAmbientBackground> createState() => _CelstAmbientBackgroundState();
}

class _CelstAmbientBackgroundState extends State<CelstAmbientBackground>
    with SingleTickerProviderStateMixin {
  late final AnimationController _ctrl;

  @override
  void initState() {
    super.initState();
    _ctrl = AnimationController(
      vsync: this,
      duration: const Duration(seconds: 28),
    );
  }

  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    _syncAnimation();
  }

  @override
  void didUpdateWidget(covariant CelstAmbientBackground oldWidget) {
    super.didUpdateWidget(oldWidget);
    if (oldWidget.animate != widget.animate) {
      _syncAnimation();
    }
  }

  void _syncAnimation() {
    final disableAnim = MediaQuery.maybeDisableAnimationsOf(context) ?? false;
    final shouldRun = widget.animate && !disableAnim;
    if (shouldRun && !_ctrl.isAnimating) {
      _ctrl.repeat(reverse: true);
    } else if (!shouldRun && _ctrl.isAnimating) {
      _ctrl.stop();
    }
  }

  @override
  void dispose() {
    _ctrl.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    final p = CelstColors.of(context);
    return Stack(
      fit: StackFit.expand,
      children: [
        RepaintBoundary(
          child: AnimatedBuilder(
            animation: _ctrl,
            builder: (context, _) {
              return CustomPaint(
                painter: _AmbientMeshPainter(
                  t: _ctrl.value,
                  isDark: p.isDark,
                  baseBg: p.canvasBg,
                  blue: p.ambientBlob1 ?? p.accent,
                  indigo: p.ambientBlob2 ?? p.indigo,
                  teal: p.ambientBlob3 ?? p.teal,
                  accent4: p.ambientBlob4 ?? (p.isDark ? IosColors.brandBlue : p.pink),
                ),
                isComplex: true,
                willChange: widget.animate && _ctrl.isAnimating,
              );
            },
          ),
        ),
        widget.child,
      ],
    );
  }
}

class _AmbientMeshPainter extends CustomPainter {
  final double t;
  final bool isDark;
  final Color baseBg;
  final Color blue;
  final Color indigo;
  final Color teal;
  final Color accent4;

  const _AmbientMeshPainter({
    required this.t,
    required this.isDark,
    required this.baseBg,
    required this.blue,
    required this.indigo,
    required this.teal,
    required this.accent4,
  });

  @override
  void paint(Canvas canvas, Size size) {
    final rect = Offset.zero & size;
    if (isDark) {
      canvas.drawRect(
        rect,
        Paint()
          ..shader = const LinearGradient(
            begin: Alignment.topCenter,
            end: Alignment.bottomCenter,
            colors: [IosColors.systemGroupedBgDark, IosColors.ambientDarkEnd],
          ).createShader(rect),
      );
    } else {
      canvas.drawRect(rect, Paint()..color = baseBg);
    }

    final longest = math.max(size.width, size.height);
    final phase = t * math.pi * 2;
    final dx1 = math.sin(phase) * size.width * 0.06;
    final dy1 = math.cos(phase) * size.height * 0.05;
    final dx2 = math.cos(phase * 0.8 + 1.1) * size.width * 0.07;
    final dy2 = math.sin(phase * 0.9 + 0.6) * size.height * 0.06;

    void drawBlob(Offset center, double radius, Color color, double alpha) {
      final shader = RadialGradient(
        colors: [
          color.withValues(alpha: alpha),
          color.withValues(alpha: alpha * 0.35),
          color.withValues(alpha: 0.0),
        ],
        stops: const [0.0, 0.45, 1.0],
      ).createShader(Rect.fromCircle(center: center, radius: radius));
      canvas.drawCircle(center, radius, Paint()..shader = shader);
    }

    if (isDark) {
      drawBlob(
        Offset(size.width * 0.18 + dx1, size.height * 0.14 + dy1),
        longest * 0.56,
        blue,
        0.28,
      );
      drawBlob(
        Offset(size.width * 0.86 + dx2, size.height * 0.22 - dy1),
        longest * 0.52,
        indigo,
        0.22,
      );
      drawBlob(
        Offset(size.width * 0.26 - dx2, size.height * 0.84 + dy2),
        longest * 0.50,
        teal,
        0.14,
      );
      drawBlob(
        Offset(size.width * 0.80 - dx1, size.height * 0.78 - dy2),
        longest * 0.48,
        accent4,
        0.18,
      );
    } else {
      drawBlob(
        Offset(size.width * 0.16 + dx1, size.height * 0.12 + dy1),
        longest * 0.58,
        blue,
        0.22,
      );
      drawBlob(
        Offset(size.width * 0.86 + dx2, size.height * 0.20 - dy1),
        longest * 0.52,
        indigo,
        0.16,
      );
      drawBlob(
        Offset(size.width * 0.24 - dx2, size.height * 0.86 + dy2),
        longest * 0.52,
        teal,
        0.14,
      );
      drawBlob(
        Offset(size.width * 0.82 - dx1, size.height * 0.76 - dy2),
        longest * 0.42,
        accent4,
        0.08,
      );
    }

    // Subtle deterministic anti-banding grain dots (very low opacity).
    final dotPaint = Paint()
      ..color = (isDark ? Colors.white : Colors.black).withValues(alpha: 0.018);
    final step = math.max(18.0, longest / 64.0);
    var seed = 1337;
    for (var y = 0.0; y < size.height; y += step) {
      for (var x = 0.0; x < size.width; x += step) {
        seed = (seed * 1664525 + 1013904223) & 0x7fffffff;
        final ox = ((seed % 100) / 100.0) * step;
        final oy = (((seed >> 7) % 100) / 100.0) * step;
        canvas.drawRect(Rect.fromLTWH(x + ox, y + oy, 1.2, 1.2), dotPaint);
      }
    }
  }

  @override
  bool shouldRepaint(covariant _AmbientMeshPainter oldDelegate) {
    return oldDelegate.t != t ||
        oldDelegate.isDark != isDark ||
        oldDelegate.baseBg != baseBg ||
        oldDelegate.blue != blue ||
        oldDelegate.indigo != indigo ||
        oldDelegate.teal != teal ||
        oldDelegate.accent4 != accent4;
  }
}
