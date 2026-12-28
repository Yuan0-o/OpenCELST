import 'dart:math' as math;

import 'package:flutter/material.dart';
import 'package:flutter/scheduler.dart';

import '../theme/celst_theme.dart';
import '../theme/ios_tokens.dart';

/// Soft iOS mesh/blob ambient gradient background with subtle anti-banding noise.
///
/// Uses a continuous monotonic [Ticker] accumulating real elapsed seconds so
/// organic drift and seasonal New Year lantern animations never repeat
/// mechanically. Stays completely static on exam/recording/report flows when
/// [animate] is false or `MediaQuery.disableAnimations` is true.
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
  late final Ticker _ticker;
  final ValueNotifier<double> _elapsed = ValueNotifier<double>(0.0);
  Duration _lastTick = Duration.zero;
  bool _running = false;

  @override
  void initState() {
    super.initState();
    _ticker = createTicker(_onTick);
  }

  void _onTick(Duration elapsed) {
    if (_lastTick == Duration.zero) {
      _lastTick = elapsed;
      return;
    }
    final dt = (elapsed - _lastTick).inMicroseconds / 1000000.0;
    _lastTick = elapsed;
    if (dt > 0 && dt < 0.5) {
      _elapsed.value += dt;
    }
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
    if (shouldRun && !_running) {
      _running = true;
      _lastTick = Duration.zero;
      _ticker.start();
    } else if (!shouldRun && _running) {
      _running = false;
      _ticker.stop();
      _lastTick = Duration.zero;
    }
  }

  @override
  void dispose() {
    _ticker.dispose();
    _elapsed.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    final p = CelstColors.of(context);
    final isNewYear = p.featuredThemeId != null &&
        p.featuredThemeId!.contains('new_year');
    return Stack(
      fit: StackFit.expand,
      children: [
        RepaintBoundary(
          child: ValueListenableBuilder<double>(
            valueListenable: _elapsed,
            builder: (context, elapsedSec, _) {
              return CustomPaint(
                painter: _AmbientMeshPainter(
                  elapsedSec: elapsedSec,
                  isDark: p.isDark,
                  baseBg: p.canvasBg,
                  blue: p.ambientBlob1 ?? p.accent,
                  indigo: p.ambientBlob2 ?? p.indigo,
                  teal: p.ambientBlob3 ?? p.teal,
                  accent4: p.ambientBlob4 ??
                      (p.isDark ? IosColors.brandBlue : p.pink),
                  isNewYear: isNewYear,
                  crimsonBase: p.isDark
                      ? IosColors.systemRedDark
                      : IosColors.systemRedLight,
                  amberBase: p.isDark
                      ? IosColors.systemOrangeDark
                      : IosColors.systemOrangeLight,
                  accentBase: p.accent,
                ),
                isComplex: true,
                willChange: _running,
              );
            },
          ),
        ),
        widget.child,
      ],
    );
  }
}

class _HangingLanternSpec {
  final double fx;
  final double cordLen;
  final double scale;
  final double phase;
  final double freq;

  const _HangingLanternSpec({
    required this.fx,
    required this.cordLen,
    required this.scale,
    required this.phase,
    required this.freq,
  });
}

class _SkyLanternSpec {
  final double fx;
  final double speed;
  final double scale;
  final double phase;
  final double driftAmp;
  final double driftFreq;
  final double startOffset;

  const _SkyLanternSpec({
    required this.fx,
    required this.speed,
    required this.scale,
    required this.phase,
    required this.driftAmp,
    required this.driftFreq,
    required this.startOffset,
  });
}

class _EmberSpec {
  final double fx;
  final double speed;
  final double radius;
  final double phase;
  final double driftAmp;
  final double driftFreq;
  final double flickerFreq;
  final double startOffset;

  const _EmberSpec({
    required this.fx,
    required this.speed,
    required this.radius,
    required this.phase,
    required this.driftAmp,
    required this.driftFreq,
    required this.flickerFreq,
    required this.startOffset,
  });
}

const double _kPhi = 1.6180339;
const double _kSqrt5 = 2.2360679;

double _organicWave(double t, double freqBase, double phase) {
  return math.sin(t * freqBase + phase) * 0.52 +
      math.sin(t * freqBase * _kPhi + phase * 1.7 + 1.3) * 0.30 +
      math.sin(t * freqBase * _kSqrt5 + phase * 2.3 + 2.9) * 0.18;
}

double _organicGlow(double t, double freqBase, double phase) {
  return (0.5 + 0.5 * _organicWave(t, freqBase, phase)).clamp(0.0, 1.0);
}

const List<_HangingLanternSpec> _kHangingLanterns = [
  _HangingLanternSpec(fx: 0.055, cordLen: 46, scale: 1.06, phase: 0.3, freq: 0.58),
  _HangingLanternSpec(fx: 0.155, cordLen: 22, scale: 0.66, phase: 1.9, freq: 0.72),
  _HangingLanternSpec(fx: 0.835, cordLen: 26, scale: 0.74, phase: 3.4, freq: 0.64),
  _HangingLanternSpec(fx: 0.912, cordLen: 68, scale: 0.88, phase: 4.8, freq: 0.51),
  _HangingLanternSpec(fx: 0.962, cordLen: 36, scale: 1.16, phase: 2.5, freq: 0.46),
];

const List<_SkyLanternSpec> _kSkyLanterns = [
  _SkyLanternSpec(fx: 0.075, speed: 12.6, scale: 0.92, phase: 0.4, driftAmp: 22, driftFreq: 0.27, startOffset: 0.12),
  _SkyLanternSpec(fx: 0.195, speed: 17.8, scale: 0.68, phase: 2.1, driftAmp: 18, driftFreq: 0.33, startOffset: 0.61),
  _SkyLanternSpec(fx: 0.790, speed: 10.8, scale: 0.76, phase: 3.7, driftAmp: 20, driftFreq: 0.24, startOffset: 0.34),
  _SkyLanternSpec(fx: 0.895, speed: 21.4, scale: 1.02, phase: 5.1, driftAmp: 26, driftFreq: 0.31, startOffset: 0.82),
  _SkyLanternSpec(fx: 0.955, speed: 14.9, scale: 0.70, phase: 1.2, driftAmp: 16, driftFreq: 0.37, startOffset: 0.49),
];

const List<_EmberSpec> _kEmbers = [
  _EmberSpec(fx: 0.04, speed: 18, radius: 2.2, phase: 0.2, driftAmp: 12, driftFreq: 0.45, flickerFreq: 1.9, startOffset: 0.08),
  _EmberSpec(fx: 0.09, speed: 28, radius: 3.4, phase: 1.1, driftAmp: 16, driftFreq: 0.38, flickerFreq: 2.3, startOffset: 0.44),
  _EmberSpec(fx: 0.14, speed: 15, radius: 1.9, phase: 2.4, driftAmp: 10, driftFreq: 0.52, flickerFreq: 1.5, startOffset: 0.77),
  _EmberSpec(fx: 0.18, speed: 34, radius: 2.8, phase: 3.3, driftAmp: 19, driftFreq: 0.41, flickerFreq: 2.7, startOffset: 0.21),
  _EmberSpec(fx: 0.25, speed: 22, radius: 3.8, phase: 4.5, driftAmp: 14, driftFreq: 0.34, flickerFreq: 1.7, startOffset: 0.63),
  _EmberSpec(fx: 0.32, speed: 16, radius: 1.7, phase: 5.2, driftAmp: 9, driftFreq: 0.49, flickerFreq: 2.1, startOffset: 0.91),
  _EmberSpec(fx: 0.41, speed: 26, radius: 2.4, phase: 0.8, driftAmp: 13, driftFreq: 0.36, flickerFreq: 1.8, startOffset: 0.36),
  _EmberSpec(fx: 0.52, speed: 19, radius: 2.0, phase: 1.7, driftAmp: 11, driftFreq: 0.43, flickerFreq: 2.4, startOffset: 0.72),
  _EmberSpec(fx: 0.64, speed: 31, radius: 3.1, phase: 2.9, driftAmp: 15, driftFreq: 0.39, flickerFreq: 1.6, startOffset: 0.15),
  _EmberSpec(fx: 0.71, speed: 17, radius: 2.3, phase: 3.8, driftAmp: 12, driftFreq: 0.47, flickerFreq: 2.6, startOffset: 0.55),
  _EmberSpec(fx: 0.77, speed: 25, radius: 4.1, phase: 4.2, driftAmp: 18, driftFreq: 0.31, flickerFreq: 1.4, startOffset: 0.86),
  _EmberSpec(fx: 0.83, speed: 20, radius: 2.6, phase: 5.6, driftAmp: 14, driftFreq: 0.44, flickerFreq: 2.2, startOffset: 0.29),
  _EmberSpec(fx: 0.88, speed: 36, radius: 3.2, phase: 0.5, driftAmp: 20, driftFreq: 0.37, flickerFreq: 2.8, startOffset: 0.68),
  _EmberSpec(fx: 0.92, speed: 14, radius: 1.8, phase: 1.4, driftAmp: 10, driftFreq: 0.53, flickerFreq: 1.9, startOffset: 0.04),
  _EmberSpec(fx: 0.95, speed: 29, radius: 3.6, phase: 2.7, driftAmp: 17, driftFreq: 0.40, flickerFreq: 2.5, startOffset: 0.48),
  _EmberSpec(fx: 0.98, speed: 23, radius: 2.1, phase: 3.5, driftAmp: 11, driftFreq: 0.46, flickerFreq: 2.0, startOffset: 0.83),
];

class _AmbientMeshPainter extends CustomPainter {
  final double elapsedSec;
  final bool isDark;
  final Color baseBg;
  final Color blue;
  final Color indigo;
  final Color teal;
  final Color accent4;
  final bool isNewYear;
  final Color crimsonBase;
  final Color amberBase;
  final Color accentBase;

  const _AmbientMeshPainter({
    required this.elapsedSec,
    required this.isDark,
    required this.baseBg,
    required this.blue,
    required this.indigo,
    required this.teal,
    required this.accent4,
    required this.isNewYear,
    required this.crimsonBase,
    required this.amberBase,
    required this.accentBase,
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
    final dx1 = _organicWave(elapsedSec, 0.11, 0.2) * size.width * 0.06;
    final dy1 = _organicWave(elapsedSec, 0.095, 1.8) * size.height * 0.05;
    final dx2 = _organicWave(elapsedSec, 0.088, 3.1) * size.width * 0.07;
    final dy2 = _organicWave(elapsedSec, 0.104, 4.4) * size.height * 0.06;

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

    if (isNewYear) {
      _paintNewYearLanterns(canvas, size, elapsedSec, isDark);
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

  void _paintNewYearLanterns(
    Canvas canvas,
    Size size,
    double t,
    bool dark,
  ) {
    final warmCore = Color.lerp(amberBase, Colors.white, dark ? 0.68 : 0.76)!;
    final warmGold = Color.lerp(amberBase, Colors.white, dark ? 0.26 : 0.34)!;
    final silkEdge = Color.lerp(accentBase, crimsonBase, 0.55)!;
    final deepCrimson = Color.lerp(crimsonBase, Colors.black, dark ? 0.22 : 0.14)!;
    final capGoldLight = Color.lerp(amberBase, Colors.white, 0.48)!;
    final capGoldDark = Color.lerp(amberBase, deepCrimson, 0.38)!;

    final viewportScale = (size.width / 1080.0).clamp(0.62, 1.06);

    // 1. 16 floating golden bokeh embers
    for (final ember in _kEmbers) {
      final span = size.height + 60.0;
      final rawY = (ember.startOffset * span + t * ember.speed) % span;
      final y = size.height + 30.0 - rawY;
      final drift = _organicWave(t, ember.driftFreq, ember.phase) * ember.driftAmp;
      final x = ember.fx * size.width + drift;
      final flicker = _organicGlow(t, ember.flickerFreq, ember.phase + 0.7);
      final r = ember.radius * (0.78 + flicker * 0.36);
      final alpha = dark
          ? (0.28 + flicker * 0.44)
          : (0.16 + flicker * 0.28);

      final haloShader = RadialGradient(
        colors: [
          warmCore.withValues(alpha: alpha),
          warmGold.withValues(alpha: alpha * 0.45),
          warmGold.withValues(alpha: 0.0),
        ],
        stops: const [0.0, 0.42, 1.0],
      ).createShader(Rect.fromCircle(center: Offset(x, y), radius: r * 3.2));
      canvas.drawCircle(
        Offset(x, y),
        r * 3.2,
        Paint()..shader = haloShader,
      );
      canvas.drawCircle(
        Offset(x, y),
        r * 0.55,
        Paint()..color = warmCore.withValues(alpha: (alpha * 1.15).clamp(0.0, 0.92)),
      );
    }

    // 2. 5 rising translucent glowing sky lanterns (孔明灯)
    for (final spec in _kSkyLanterns) {
      final span = size.height + 160.0;
      final rawY = (spec.startOffset * span + t * spec.speed) % span;
      final cy = size.height + 80.0 - rawY;

      double xAt(double time) =>
          spec.fx * size.width +
          _organicWave(time, spec.driftFreq, spec.phase) * spec.driftAmp;

      final cx = xAt(t);
      final dxDt = (xAt(t + 0.05) - xAt(t - 0.05)) / 0.10;
      final tilt = (dxDt * 0.011).clamp(-0.22, 0.22);
      final glowPulse = _organicGlow(t, spec.driftFreq * 3.2, spec.phase + 1.4);
      final s = spec.scale * viewportScale;
      final w = 30.0 * s;
      final h = 38.0 * s;

      // Soft vertical fade near top/bottom edges
      final edgeFade = ((cy + 50.0) / 110.0).clamp(0.0, 1.0) *
          ((size.height + 50.0 - cy) / 110.0).clamp(0.0, 1.0);
      final intensity = (0.72 + glowPulse * 0.28) * edgeFade;
      if (intensity <= 0.01) continue;

      canvas.save();
      canvas.translate(cx, cy);
      canvas.rotate(tilt);

      // Multi-stop radial ambient halo
      final haloR = math.max(w, h) * 2.1;
      final haloAlpha = (dark ? 0.26 : 0.13) * intensity;
      final haloShader = RadialGradient(
        colors: [
          warmGold.withValues(alpha: haloAlpha),
          silkEdge.withValues(alpha: haloAlpha * 0.42),
          silkEdge.withValues(alpha: 0.0),
        ],
        stops: const [0.0, 0.45, 1.0],
      ).createShader(Rect.fromCircle(center: Offset(0, h * 0.08), radius: haloR));
      canvas.drawCircle(Offset(0, h * 0.08), haloR, Paint()..shader = haloShader);

      // Translucent lantern dome shape
      final bodyPath = Path()
        ..moveTo(-w * 0.30, h * 0.48)
        ..cubicTo(-w * 0.56, h * 0.12, -w * 0.62, -h * 0.30, -w * 0.28, -h * 0.48)
        ..quadraticBezierTo(0, -h * 0.56, w * 0.28, -h * 0.48)
        ..cubicTo(w * 0.62, -h * 0.30, w * 0.56, h * 0.12, w * 0.30, h * 0.48)
        ..close();

      final bodyAlpha = (dark ? 0.72 : 0.48) * intensity;
      final bodyRect = Rect.fromCenter(center: Offset.zero, width: w * 1.25, height: h * 1.15);
      final bodyShader = RadialGradient(
        center: const Alignment(0.0, 0.42),
        radius: 0.95,
        colors: [
          warmCore.withValues(alpha: (bodyAlpha * 1.08).clamp(0.0, 0.95)),
          warmGold.withValues(alpha: bodyAlpha * 0.92),
          silkEdge.withValues(alpha: bodyAlpha * 0.62),
        ],
        stops: const [0.0, 0.42, 1.0],
      ).createShader(bodyRect);
      canvas.drawPath(bodyPath, Paint()..shader = bodyShader);

      // Delicate silk outline + inner curved rib
      final ribPaint = Paint()
        ..color = warmCore.withValues(alpha: (dark ? 0.24 : 0.18) * intensity)
        ..style = PaintingStyle.stroke
        ..strokeWidth = 0.7 * s;
      canvas.drawPath(bodyPath, ribPaint);
      canvas.drawLine(
        Offset(0, -h * 0.50),
        Offset(0, h * 0.46),
        ribPaint..color = warmGold.withValues(alpha: (dark ? 0.18 : 0.14) * intensity),
      );

      // Glowing candle base aperture
      canvas.drawOval(
        Rect.fromCenter(center: Offset(0, h * 0.47), width: w * 0.58, height: 5.5 * s),
        Paint()
          ..color = warmCore.withValues(alpha: (dark ? 0.78 : 0.52) * intensity),
      );
      canvas.drawCircle(
        Offset(0, h * 0.38),
        4.2 * s * (0.85 + glowPulse * 0.25),
        Paint()..color = warmCore.withValues(alpha: (dark ? 0.90 : 0.62) * intensity),
      );

      canvas.restore();
    }

    // 3. 5 hanging glowing translucent palace lanterns
    for (final spec in _kHangingLanterns) {
      final anchorX = spec.fx * size.width;
      final s = spec.scale * viewportScale;
      final cordLen = spec.cordLen * viewportScale;
      final rx = 25.0 * s;
      final ry = 20.0 * s;
      final sway = _organicWave(t, spec.freq, spec.phase) * 0.095;
      final tasselLag =
          _organicWave(t - 0.35, spec.freq * 1.18, spec.phase + 0.45) * 0.19 -
              sway * 0.45;
      final glowPulse = _organicGlow(t, spec.freq * 1.45, spec.phase + 1.1);

      canvas.save();
      canvas.translate(anchorX, -4.0);
      canvas.rotate(sway);

      // Thin gilded hanging cord
      canvas.drawLine(
        Offset.zero,
        Offset(0, cordLen),
        Paint()
          ..color = capGoldLight.withValues(alpha: dark ? 0.62 : 0.48)
          ..strokeWidth = 1.2 * s
          ..strokeCap = StrokeCap.round,
      );

      final centerY = cordLen + ry + 3.5 * s;

      // Multi-stop radial glow halo
      final haloR = rx * (2.65 + glowPulse * 0.35);
      final haloAlpha = (dark ? 0.30 : 0.15) * (0.76 + glowPulse * 0.24);
      final haloShader = RadialGradient(
        colors: [
          warmGold.withValues(alpha: haloAlpha),
          silkEdge.withValues(alpha: haloAlpha * 0.45),
          silkEdge.withValues(alpha: 0.0),
        ],
        stops: const [0.0, 0.42, 1.0],
      ).createShader(Rect.fromCircle(center: Offset(0, centerY), radius: haloR));
      canvas.drawCircle(Offset(0, centerY), haloR, Paint()..shader = haloShader);

      final bodyRect = Rect.fromCenter(
        center: Offset(0, centerY),
        width: rx * 2,
        height: ry * 2,
      );

      // Translucent silk-glass oblate body
      final bodyAlpha = (dark ? 0.80 : 0.56) * (0.86 + glowPulse * 0.14);
      final bodyShader = RadialGradient(
        center: const Alignment(0.0, -0.06),
        radius: 0.92,
        colors: [
          warmCore.withValues(alpha: (bodyAlpha * 1.06).clamp(0.0, 0.96)),
          warmGold.withValues(alpha: bodyAlpha * 0.88),
          silkEdge.withValues(alpha: bodyAlpha * 0.84),
          deepCrimson.withValues(alpha: bodyAlpha * 0.72),
        ],
        stops: const [0.0, 0.34, 0.74, 1.0],
      ).createShader(bodyRect);
      canvas.drawOval(bodyRect, Paint()..shader = bodyShader);

      // Delicate curved vertical ribs
      final ribPaint = Paint()
        ..color = capGoldLight.withValues(alpha: dark ? 0.28 : 0.20)
        ..style = PaintingStyle.stroke
        ..strokeWidth = 0.75 * s;
      for (final factor in const [-0.66, -0.34, 0.0, 0.34, 0.66]) {
        if (factor == 0.0) {
          canvas.drawLine(
            Offset(0, centerY - ry + 1.5 * s),
            Offset(0, centerY + ry - 1.5 * s),
            ribPaint,
          );
        } else {
          final ribRect = Rect.fromCenter(
            center: Offset(0, centerY),
            width: rx * 2 * factor.abs(),
            height: ry * 2 * 0.98,
          );
          canvas.drawArc(
            ribRect,
            factor < 0 ? math.pi * 0.5 : -math.pi * 0.5,
            math.pi,
            false,
            ribPaint,
          );
        }
      }

      // Subtle top-left glass specular highlight
      canvas.save();
      canvas.translate(-rx * 0.38, centerY - ry * 0.34);
      canvas.rotate(-0.55);
      canvas.drawOval(
        Rect.fromCenter(center: Offset.zero, width: rx * 0.44, height: ry * 0.20),
        Paint()..color = Colors.white.withValues(alpha: dark ? 0.24 : 0.36),
      );
      canvas.restore();

      // Rim outline
      canvas.drawOval(
        bodyRect,
        Paint()
          ..color = warmGold.withValues(alpha: dark ? 0.34 : 0.24)
          ..style = PaintingStyle.stroke
          ..strokeWidth = 0.8 * s,
      );

      // Gilded top & bottom caps
      final capW = rx * 0.76;
      final capH = 5.2 * s;
      final capShader = LinearGradient(
        begin: Alignment.centerLeft,
        end: Alignment.centerRight,
        colors: [capGoldDark, capGoldLight, capGoldDark],
        stops: const [0.0, 0.5, 1.0],
      ).createShader(Rect.fromCenter(center: Offset(0, centerY), width: capW, height: capH));
      final capPaint = Paint()..shader = capShader;
      final topCap = RRect.fromRectAndRadius(
        Rect.fromCenter(center: Offset(0, centerY - ry + 0.5 * s), width: capW, height: capH),
        Radius.circular(2.0 * s),
      );
      final bottomCap = RRect.fromRectAndRadius(
        Rect.fromCenter(center: Offset(0, centerY + ry - 0.5 * s), width: capW, height: capH),
        Radius.circular(2.0 * s),
      );
      canvas.drawRRect(topCap, capPaint);
      canvas.drawRRect(bottomCap, capPaint);

      // Phase-lagged multi-strand swaying tassels
      canvas.save();
      canvas.translate(0, centerY + ry + capH * 0.45);
      canvas.rotate(tasselLag);

      // Knot bead
      canvas.drawCircle(
        Offset(0, 2.2 * s),
        2.6 * s,
        Paint()..color = capGoldLight.withValues(alpha: dark ? 0.88 : 0.70),
      );

      final tasselLen = 24.0 * s;
      for (var i = -2; i <= 2; i++) {
        final strandPhase = spec.phase + i * 0.28;
        final tipDrift =
            _organicWave(t - 0.42 - i.abs() * 0.06, spec.freq * 1.4, strandPhase) *
                2.6 *
                s;
        final startX = i * 1.6 * s;
        final endX = i * 2.5 * s + tipDrift;
        final strandPath = Path()
          ..moveTo(startX, 3.8 * s)
          ..quadraticBezierTo(
            (startX + endX) * 0.5,
            tasselLen * 0.55,
            endX,
            tasselLen - i.abs() * 1.4 * s,
          );
        canvas.drawPath(
          strandPath,
          Paint()
            ..color = (i.isEven ? silkEdge : capGoldLight)
                .withValues(alpha: dark ? 0.72 : 0.50)
            ..style = PaintingStyle.stroke
            ..strokeWidth = 1.15 * s
            ..strokeCap = StrokeCap.round,
        );
      }

      canvas.restore();
      canvas.restore();
    }
  }

  @override
  bool shouldRepaint(covariant _AmbientMeshPainter oldDelegate) {
    return oldDelegate.elapsedSec != elapsedSec ||
        oldDelegate.isDark != isDark ||
        oldDelegate.baseBg != baseBg ||
        oldDelegate.blue != blue ||
        oldDelegate.indigo != indigo ||
        oldDelegate.teal != teal ||
        oldDelegate.accent4 != accent4 ||
        oldDelegate.isNewYear != isNewYear ||
        oldDelegate.crimsonBase != crimsonBase ||
        oldDelegate.amberBase != amberBase ||
        oldDelegate.accentBase != accentBase;
  }
}
