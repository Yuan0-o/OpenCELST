import 'dart:math' as math;

import 'package:flutter/foundation.dart';
import 'package:flutter/material.dart';

import 'vector_draw_engine.dart';

/// Server-driven particle specification enabling arbitrary festival/classic
/// ambient effects without client updates.
class ParticleSpec {
  final String shape; // zongzi|heart|leaf|raindrop|snowflake|petal|star|lantern|sparkle|confetti|mooncake|clover|pumpkin|bat|egg|maple|bamboo|bubble|custom
  final List<Color> colors;
  final double minSize;
  final double maxSize;
  final double speed;
  final double swayAmp;
  final double swayFreq;
  final double rotationSpeed;
  final double density;
  final double opacity;
  final VectorDrawProgram? customDraw;
  final String direction; // down|up|left|right|float
  final double wind;
  final double scalePulse;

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
    this.customDraw,
    this.direction = 'down',
    this.wind = 0.0,
    this.scalePulse = 0.0,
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
    final rawDraw = json['customDraw'];
    Map<String, dynamic>? drawMap;
    if (rawDraw is Map<String, dynamic>) {
      drawMap = rawDraw;
    } else if (rawDraw is Map) {
      drawMap = Map<String, dynamic>.from(rawDraw);
    } else if (json['svgPath'] is String || json['d'] is String) {
      drawMap = json;
    }
    final customDraw = VectorDrawProgram.fromJson(drawMap);

    final rawShape = (json['shape'] ?? '').toString().trim().toLowerCase();
    final shape = rawShape.isNotEmpty
        ? rawShape
        : (customDraw != null ? 'custom' : '');
    if (shape.isEmpty) return null;

    final rawColors = json['colors'];
    final colors = rawColors is List
        ? rawColors.map((e) => _hex(e, Colors.white)).toList()
        : const <Color>[Colors.white];
    double d(String k, double fallback) {
      final v = json[k];
      return (v is num && v.isFinite) ? v.toDouble() : fallback;
    }

    final dirRaw = (json['direction'] ?? 'down').toString().trim().toLowerCase();
    final direction = const {'down', 'up', 'left', 'right', 'float'}.contains(dirRaw)
        ? dirRaw
        : 'down';

    return ParticleSpec(
      shape: shape,
      colors: colors.isEmpty ? const [Colors.white] : colors,
      minSize: d('minSize', 6.0).clamp(2.0, 48.0),
      maxSize: d('maxSize', 14.0).clamp(4.0, 64.0),
      speed: d('speed', 1.0).clamp(0.15, 5.0),
      swayAmp: d('swayAmp', 18.0).clamp(0.0, 80.0),
      swayFreq: d('swayFreq', 1.2).clamp(0.1, 6.0),
      rotationSpeed: d('rotationSpeed', 0.8).clamp(-5.0, 5.0),
      density: d('density', 1.0).clamp(0.2, 3.0),
      opacity: d(isDark ? 'opacityDark' : 'opacityLight', 0.72).clamp(0.1, 1.0),
      customDraw: customDraw,
      direction: direction,
      wind: d('wind', 0.0).clamp(-80.0, 80.0),
      scalePulse: d('scalePulse', 0.0).clamp(0.0, 0.45),
    );
  }

  @override
  bool operator ==(Object other) {
    if (identical(this, other)) return true;
    return other is ParticleSpec &&
        other.shape == shape &&
        listEquals(other.colors, colors) &&
        other.minSize == minSize &&
        other.maxSize == maxSize &&
        other.speed == speed &&
        other.swayAmp == swayAmp &&
        other.swayFreq == swayFreq &&
        other.rotationSpeed == rotationSpeed &&
        other.density == density &&
        other.opacity == opacity &&
        other.customDraw == customDraw &&
        other.direction == direction &&
        other.wind == wind &&
        other.scalePulse == scalePulse;
  }

  @override
  int get hashCode => Object.hash(
        shape,
        Object.hashAll(colors),
        minSize,
        maxSize,
        speed,
        swayAmp,
        swayFreq,
        rotationSpeed,
        density,
        opacity,
        customDraw,
        direction,
        wind,
        scalePulse,
      );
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

      final baseSize = spec.minSize + (spec.maxSize - spec.minSize) * h2;
      final pulse = spec.scalePulse > 0
          ? 1.0 + spec.scalePulse * math.sin(elapsedSec * 2.1 + h1 * math.pi * 2)
          : 1.0;
      final particleSize = baseSize * pulse;
      final moveSpeed = (28.0 + 36.0 * h3) * spec.speed;
      final swayPhase = elapsedSec * spec.swayFreq + h4 * math.pi * 2;
      final sway = math.sin(swayPhase) * spec.swayAmp * (isLandscape ? 1.35 : 1.0);

      final wrapW = size.width + particleSize * 4;
      final wrapH = size.height + particleSize * 4;
      double x;
      double y;
      switch (spec.direction) {
        case 'up':
          final rawY = (h1 * wrapH - elapsedSec * moveSpeed) % wrapH;
          y = (rawY < 0 ? rawY + wrapH : rawY) - particleSize * 2;
          final rawX = (offsetX + h4 * spreadX + elapsedSec * spec.wind + sway) % wrapW;
          x = (rawX < 0 ? rawX + wrapW : rawX) - particleSize * 2;
        case 'left':
          final rawX = (h4 * wrapW - elapsedSec * moveSpeed) % wrapW;
          x = (rawX < 0 ? rawX + wrapW : rawX) - particleSize * 2;
          y = h1 * size.height + sway + (elapsedSec * spec.wind * 0.25) % size.height;
        case 'right':
          final rawX = (h4 * wrapW + elapsedSec * moveSpeed) % wrapW;
          x = rawX - particleSize * 2;
          y = h1 * size.height + sway + (elapsedSec * spec.wind * 0.25) % size.height;
        case 'float':
          x = offsetX + h4 * spreadX + sway;
          y = h1 * size.height +
              math.cos(elapsedSec * spec.swayFreq * 0.8 + h3 * math.pi * 2) *
                  (spec.swayAmp * 0.85);
        case 'down':
        default:
          final rawY = (h1 * wrapH + elapsedSec * moveSpeed) % wrapH;
          y = rawY - particleSize * 2;
          if (spec.wind != 0.0) {
            final rawX = (offsetX + h4 * spreadX + elapsedSec * spec.wind + sway) % wrapW;
            x = (rawX < 0 ? rawX + wrapW : rawX) - particleSize * 2;
          } else {
            x = offsetX + h4 * spreadX + sway;
          }
      }

      final rot = elapsedSec * spec.rotationSpeed * (h3 > 0.5 ? 1 : -1) + h1 * math.pi * 2;
      final color = spec.colors[i % spec.colors.length];
      final alpha = (spec.opacity * (0.55 + 0.45 * h2)).clamp(0.08, 1.0);
      paint.color = color.withValues(alpha: alpha);

      canvas.save();
      canvas.translate(x, y);
      canvas.rotate(rot);
      if (spec.customDraw != null) {
        spec.customDraw!.paint(
          canvas,
          particleSize * 0.5,
          particleColor: color,
          alphaMultiplier: alpha,
        );
      } else {
        _drawShape(canvas, spec.shape, particleSize, paint, color, alpha);
      }
      canvas.restore();
    }
  }

  void _drawShape(
    Canvas canvas,
    String shape,
    double r,
    Paint paint,
    Color baseColor,
    double alpha,
  ) {
    final half = r * 0.5;
    switch (shape) {
      case 'zongzi':
        _drawZongzi(canvas, r, paint, baseColor, alpha);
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

  /// Draws a plump triangular bamboo-leaf zongzi with leaf fold shading and
  /// golden cotton string wraps + center knot for Dragon Boat Festival.
  void _drawZongzi(
    Canvas canvas,
    double r,
    Paint paint,
    Color baseColor,
    double alpha,
  ) {
    final s = r * 0.52;
    // Softly rounded triangular dumpling body.
    final body = Path()
      ..moveTo(0, -s * 0.96)
      ..cubicTo(s * 0.34, -s * 0.88, s * 0.96, s * 0.12, s * 0.92, s * 0.58)
      ..cubicTo(s * 0.88, s * 0.92, s * 0.24, s * 0.86, 0, s * 0.84)
      ..cubicTo(-s * 0.24, s * 0.86, -s * 0.88, s * 0.92, -s * 0.92, s * 0.58)
      ..cubicTo(-s * 0.96, s * 0.12, -s * 0.34, -s * 0.88, 0, -s * 0.96)
      ..close();
    canvas.drawPath(body, paint);

    // Subtle right-side darker leaf fold for 3D wrapped depth.
    final darkLeaf = Color.lerp(baseColor, const Color(0xFF064E3B), 0.38)!
        .withValues(alpha: (alpha * 0.58).clamp(0.0, 1.0));
    final foldRight = Path()
      ..moveTo(0, -s * 0.92)
      ..cubicTo(s * 0.18, -s * 0.22, s * 0.18, s * 0.38, s * 0.10, s * 0.82)
      ..cubicTo(s * 0.42, s * 0.84, s * 0.88, s * 0.88, s * 0.91, s * 0.56)
      ..cubicTo(s * 0.94, s * 0.12, s * 0.32, -s * 0.82, 0, -s * 0.92)
      ..close();
    canvas.drawPath(foldRight, Paint()..color = darkLeaf);

    // Soft left highlight leaf sheen.
    final sheenLeaf = Color.lerp(baseColor, const Color(0xFFECFDF5), 0.30)!
        .withValues(alpha: (alpha * 0.42).clamp(0.0, 1.0));
    final sheen = Path()
      ..moveTo(-s * 0.08, -s * 0.72)
      ..quadraticBezierTo(-s * 0.52, -s * 0.06, -s * 0.62, s * 0.44)
      ..quadraticBezierTo(-s * 0.34, s * 0.24, -s * 0.06, -s * 0.18)
      ..close();
    canvas.drawPath(sheen, Paint()..color = sheenLeaf);

    // Fine bamboo leaf seam/vein stroke.
    final vein = Paint()
      ..color = const Color(0xFF065F46).withValues(alpha: (alpha * 0.5).clamp(0.0, 1.0))
      ..style = PaintingStyle.stroke
      ..strokeWidth = (r * 0.045).clamp(0.6, 1.6)
      ..strokeCap = StrokeCap.round;
    canvas.drawLine(Offset(0, -s * 0.90), Offset(s * 0.06, s * 0.80), vein);

    // Golden-cream cotton string wraps crossing the body.
    final stringLight = Paint()
      ..color = const Color(0xFFFDE68A).withValues(alpha: (alpha * 0.92).clamp(0.0, 1.0))
      ..style = PaintingStyle.stroke
      ..strokeWidth = (r * 0.075).clamp(0.9, 2.4)
      ..strokeCap = StrokeCap.round;
    final stringAccent = Paint()
      ..color = const Color(0xFFF59E0B).withValues(alpha: (alpha * 0.78).clamp(0.0, 1.0))
      ..style = PaintingStyle.stroke
      ..strokeWidth = (r * 0.032).clamp(0.5, 1.2)
      ..strokeCap = StrokeCap.round;

    final strapH = Path()
      ..moveTo(-s * 0.62, s * 0.16)
      ..quadraticBezierTo(0, s * 0.34, s * 0.62, s * 0.14);
    final strapD1 = Path()
      ..moveTo(-s * 0.40, -s * 0.26)
      ..quadraticBezierTo(-s * 0.02, s * 0.20, s * 0.36, s * 0.78);
    final strapD2 = Path()
      ..moveTo(s * 0.40, -s * 0.26)
      ..quadraticBezierTo(s * 0.02, s * 0.20, -s * 0.36, s * 0.78);

    canvas.drawPath(strapH, stringLight);
    canvas.drawPath(strapD1, stringLight);
    canvas.drawPath(strapD2, stringLight);
    canvas.drawPath(strapH, stringAccent);

    // Tiny center knot.
    canvas.drawCircle(
      Offset(0, s * 0.22),
      (r * 0.08).clamp(1.0, 2.6),
      Paint()
        ..color = const Color(0xFFFDE68A).withValues(alpha: (alpha * 0.95).clamp(0.0, 1.0))
        ..style = PaintingStyle.fill,
    );
    canvas.drawCircle(
      Offset(0, s * 0.22),
      (r * 0.042).clamp(0.6, 1.4),
      Paint()
        ..color = const Color(0xFFD97706).withValues(alpha: (alpha * 0.85).clamp(0.0, 1.0))
        ..style = PaintingStyle.fill,
    );
  }

  @override
  bool shouldRepaint(covariant UniversalParticlePainter oldDelegate) {
    return oldDelegate.elapsedSec != elapsedSec || oldDelegate.spec != spec;
  }
}
