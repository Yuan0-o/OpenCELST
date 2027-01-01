import 'dart:math' as math;

import 'package:flutter/material.dart';

/// Server-driven particle specification enabling arbitrary festival/classic
/// ambient effects without client updates.
class ParticleSpec {
  final String shape; // heart|leaf|raindrop|snowflake|petal|star|lantern|sparkle|confetti|mooncake|clover|pumpkin|bat|egg|maple|bamboo|bubble
  final List<Color> colors;
  final double minSize;
  final double maxSize;
  final double speed;
  final double swayAmp;
  final double swayFreq;
  final double rotationSpeed;
  final double density;
  final double opacity;

  const ParticleSpec({
    required this.shape,
    required this.colors,
    this.minSize = 6.0,
    this.maxSize = 14.0,
    this.speed = 1.0,
    this.swayAmp = 18.0,
    this.swayFreq = 1.2,
    this.rotationSpeed = 0.8,
    this.density = 1.0,
    this.opacity = 0.72,
  });

  static Color _hex(Object? raw, Color fallback) {
    if (raw is! String) return fallback;
    final s = raw.trim().replaceFirst('#', '');
    if (s.length == 6) {
      final v = int.tryParse('FF$s', radix: 16);
      if (v != null) return Color(v);
    } else if (s.length == 8) {
      final v = int.tryParse(s, radix: 16);
      if (v != null) return Color(v);
    }
    return fallback;
  }

  static ParticleSpec? fromJson(Map<String, dynamic>? json, {bool isDark = false}) {
    if (json == null || json.isEmpty) return null;
    final shape = (json['shape'] ?? '').toString().trim().toLowerCase();
    if (shape.isEmpty) return null;
    final rawColors = json['colors'];
    final colors = rawColors is List
        ? rawColors.map((e) => _hex(e, Colors.white)).toList()
        : const <Color>[Colors.white];
    double d(String k, double fallback) {
      final v = json[k];
      return v is num ? v.toDouble() : fallback;
    }

    return ParticleSpec(
      shape: shape,
      colors: colors.isEmpty ? const [Colors.white] : colors,
      minSize: d('minSize', 6.0).clamp(2.0, 36.0),
      maxSize: d('maxSize', 14.0).clamp(4.0, 48.0),
      speed: d('speed', 1.0).clamp(0.15, 5.0),
      swayAmp: d('swayAmp', 18.0).clamp(0.0, 80.0),
      swayFreq: d('swayFreq', 1.2).clamp(0.1, 6.0),
      rotationSpeed: d('rotationSpeed', 0.8).clamp(-5.0, 5.0),
      density: d('density', 1.0).clamp(0.2, 3.0),
      opacity: d(isDark ? 'opacityDark' : 'opacityLight', 0.72).clamp(0.1, 1.0),
    );
  }
}

/// Renders [ParticleSpec] smoothly across portrait and wider landscape screens.
class UniversalParticlePainter extends CustomPainter {
  final ParticleSpec spec;
  final double elapsedSec;

  const UniversalParticlePainter({
    required this.spec,
    required this.elapsedSec,
  });

  double _hash(int seed) {
    final s = math.sin(seed * 12.9898 + 78.233) * 43758.5453;
    return s - s.floorToDouble();
  }

  @override
  void paint(Canvas canvas, Size size) {
    if (size.width <= 0 || size.height <= 0) return;
    // Widen particle count & horizontal distribution on landscape desktop screens.
    final isLandscape = size.width > size.height * 1.15;
    final baseCount = isLandscape ? 38 : 22;
    final count = (baseCount * spec.density).round().clamp(6, 90);
    final spreadX = isLandscape ? size.width * 1.06 : size.width;
    final offsetX = isLandscape ? -size.width * 0.03 : 0.0;
    final paint = Paint()..style = PaintingStyle.fill;

    for (var i = 0; i < count; i++) {
      final h1 = _hash(i * 17 + 3);
      final h2 = _hash(i * 31 + 7);
      final h3 = _hash(i * 47 + 11);
      final h4 = _hash(i * 59 + 19);

      final particleSize = spec.minSize + (spec.maxSize - spec.minSize) * h2;
      final fallSpeed = (28.0 + 36.0 * h3) * spec.speed;
      final wrapH = size.height + particleSize * 4;
      final rawY = (h1 * wrapH + elapsedSec * fallSpeed) % wrapH;
      final y = rawY - particleSize * 2;

      final swayPhase = elapsedSec * spec.swayFreq + h4 * math.pi * 2;
      final xBase = offsetX + h4 * spreadX;
      final x = xBase + math.sin(swayPhase) * spec.swayAmp * (isLandscape ? 1.35 : 1.0);
      final rot = elapsedSec * spec.rotationSpeed * (h3 > 0.5 ? 1 : -1) + h1 * math.pi * 2;
      final color = spec.colors[i % spec.colors.length];
      final alpha = (spec.opacity * (0.55 + 0.45 * h2)).clamp(0.08, 1.0);
      paint.color = color.withValues(alpha: alpha);

      canvas.save();
      canvas.translate(x, y);
      canvas.rotate(rot);
      _drawShape(canvas, spec.shape, particleSize, paint);
      canvas.restore();
    }
  }

  void _drawShape(Canvas canvas, String shape, double r, Paint paint) {
    final half = r * 0.5;
    switch (shape) {
      case 'heart':
        final p = Path()
          ..moveTo(0, half * 0.6)
          ..cubicTo(-half * 1.1, -half * 0.2, -half * 0.8, -half * 1.1, 0, -half * 0.4)
          ..cubicTo(half * 0.8, -half * 1.1, half * 1.1, -half * 0.2, 0, half * 0.6)
          ..close();
        canvas.drawPath(p, paint);
      case 'raindrop':
        final p = Path()
          ..moveTo(0, -r * 0.65)
          ..quadraticBezierTo(half * 0.35, 0, 0, r * 0.65)
          ..quadraticBezierTo(-half * 0.35, 0, 0, -r * 0.65)
          ..close();
        canvas.drawPath(p, paint);
      case 'leaf':
      case 'bamboo':
        final p = Path()
          ..moveTo(0, -r * 0.6)
          ..quadraticBezierTo(r * 0.45, 0, 0, r * 0.6)
          ..quadraticBezierTo(-r * 0.45, 0, 0, -r * 0.6)
          ..close();
        canvas.drawPath(p, paint);
      case 'maple':
        final p = Path();
        for (var k = 0; k < 10; k++) {
          final a = -math.pi / 2 + k * math.pi / 5;
          final rad = k.isEven ? half * 1.05 : half * 0.48;
          final px = math.cos(a) * rad;
          final py = math.sin(a) * rad;
          if (k == 0) {
            p.moveTo(px, py);
          } else {
            p.lineTo(px, py);
          }
        }
        p.close();
        canvas.drawPath(p, paint);
      case 'star':
      case 'sparkle':
        final pts = shape == 'sparkle' ? 4 : 5;
        final p = Path();
        for (var k = 0; k < pts * 2; k++) {
          final a = -math.pi / 2 + k * math.pi / pts;
          final rad = k.isEven ? half : half * (shape == 'sparkle' ? 0.28 : 0.44);
          final px = math.cos(a) * rad;
          final py = math.sin(a) * rad;
          if (k == 0) {
            p.moveTo(px, py);
          } else {
            p.lineTo(px, py);
          }
        }
        p.close();
        canvas.drawPath(p, paint);
      case 'snowflake':
        final stroke = Paint()
          ..color = paint.color
          ..strokeWidth = (r * 0.14).clamp(1.0, 2.6)
          ..strokeCap = StrokeCap.round
          ..style = PaintingStyle.stroke;
        for (var k = 0; k < 6; k++) {
          final a = k * math.pi / 3;
          canvas.drawLine(
            Offset.zero,
            Offset(math.cos(a) * half, math.sin(a) * half),
            stroke,
          );
        }
      case 'petal':
        canvas.drawOval(
          Rect.fromCenter(center: Offset.zero, width: r * 0.65, height: r),
          paint,
        );
      case 'lantern':
        canvas.drawRRect(
          RRect.fromRectAndRadius(
            Rect.fromCenter(center: Offset.zero, width: r * 0.85, height: r),
            Radius.circular(r * 0.35),
          ),
          paint,
        );
      case 'confetti':
        canvas.drawRect(
          Rect.fromCenter(center: Offset.zero, width: r, height: r * 0.45),
          paint,
        );
      case 'pumpkin':
        canvas.drawOval(
          Rect.fromCenter(center: Offset.zero, width: r * 1.15, height: r * 0.85),
          paint,
        );
      case 'bat':
        final p = Path()
          ..moveTo(0, -half * 0.2)
          ..lineTo(-half, -half * 0.55)
          ..lineTo(-half * 0.65, half * 0.35)
          ..lineTo(0, half * 0.15)
          ..lineTo(half * 0.65, half * 0.35)
          ..lineTo(half, -half * 0.55)
          ..close();
        canvas.drawPath(p, paint);
      case 'egg':
        canvas.drawOval(
          Rect.fromCenter(center: Offset.zero, width: r * 0.72, height: r),
          paint,
        );
      case 'clover':
        for (var k = 0; k < 4; k++) {
          final a = k * math.pi / 2;
          canvas.drawCircle(
            Offset(math.cos(a) * half * 0.45, math.sin(a) * half * 0.45),
            half * 0.42,
            paint,
          );
        }
      case 'mooncake':
      case 'bubble':
      default:
        if (shape == 'bubble') {
          final stroke = Paint()
            ..color = paint.color
            ..strokeWidth = 1.2
            ..style = PaintingStyle.stroke;
          canvas.drawCircle(Offset.zero, half, stroke);
        } else {
          canvas.drawCircle(Offset.zero, half, paint);
        }
    }
  }

  @override
  bool shouldRepaint(covariant UniversalParticlePainter oldDelegate) {
    return oldDelegate.elapsedSec != elapsedSec || oldDelegate.spec != spec;
  }
}
