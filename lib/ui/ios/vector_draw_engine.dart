import 'dart:convert';
import 'dart:math' as math;

import 'package:flutter/material.dart';

/// Parses an SVG path `d` string supporting M/m, L/l, H/h, V/v, C/c, S/s,
/// Q/q, T/t, A/a, Z/z, implicit repeated coordinates, adjacent negative signs,
/// compact arc flags, and scientific notation. Malformed input degrades safely.
Path parseSvgPathData(String d) {
  final path = Path();
  if (d.trim().isEmpty) return path;
  try {
    final tokens = _SvgPathTokenizer(d);
    String? cmd;
    double curX = 0, curY = 0;
    double startX = 0, startY = 0;
    double lastCtrlX = 0, lastCtrlY = 0;
    String? prevCmd;

    while (!tokens.isDone) {
      final nextCmd = tokens.peekCommand();
      if (nextCmd != null) {
        cmd = tokens.readCommand();
      } else if (cmd == null) {
        break;
      }

      switch (cmd) {
        case 'M':
        case 'm':
          final x = tokens.readNumber();
          final y = tokens.readNumber();
          if (x == null || y == null) return path;
          if (cmd == 'm') {
            curX += x;
            curY += y;
          } else {
            curX = x;
            curY = y;
          }
          path.moveTo(curX, curY);
          startX = curX;
          startY = curY;
          prevCmd = cmd;
          // Implicit repeats after M/m behave as L/l.
          cmd = cmd == 'm' ? 'l' : 'L';
        case 'L':
        case 'l':
          final x = tokens.readNumber();
          final y = tokens.readNumber();
          if (x == null || y == null) return path;
          if (cmd == 'l') {
            curX += x;
            curY += y;
          } else {
            curX = x;
            curY = y;
          }
          path.lineTo(curX, curY);
          prevCmd = cmd;
        case 'H':
        case 'h':
          final x = tokens.readNumber();
          if (x == null) return path;
          curX = cmd == 'h' ? curX + x : x;
          path.lineTo(curX, curY);
          prevCmd = cmd;
        case 'V':
        case 'v':
          final y = tokens.readNumber();
          if (y == null) return path;
          curY = cmd == 'v' ? curY + y : y;
          path.lineTo(curX, curY);
          prevCmd = cmd;
        case 'C':
        case 'c':
          final x1 = tokens.readNumber();
          final y1 = tokens.readNumber();
          final x2 = tokens.readNumber();
          final y2 = tokens.readNumber();
          final x = tokens.readNumber();
          final y = tokens.readNumber();
          if (x1 == null ||
              y1 == null ||
              x2 == null ||
              y2 == null ||
              x == null ||
              y == null) {
            return path;
          }
          final rel = cmd == 'c';
          final ax1 = rel ? curX + x1 : x1;
          final ay1 = rel ? curY + y1 : y1;
          final ax2 = rel ? curX + x2 : x2;
          final ay2 = rel ? curY + y2 : y2;
          final ax = rel ? curX + x : x;
          final ay = rel ? curY + y : y;
          path.cubicTo(ax1, ay1, ax2, ay2, ax, ay);
          lastCtrlX = ax2;
          lastCtrlY = ay2;
          curX = ax;
          curY = ay;
          prevCmd = cmd;
        case 'S':
        case 's':
          final x2 = tokens.readNumber();
          final y2 = tokens.readNumber();
          final x = tokens.readNumber();
          final y = tokens.readNumber();
          if (x2 == null || y2 == null || x == null || y == null) return path;
          final rel = cmd == 's';
          final isSmooth =
              prevCmd == 'C' || prevCmd == 'c' || prevCmd == 'S' || prevCmd == 's';
          final ax1 = isSmooth ? 2 * curX - lastCtrlX : curX;
          final ay1 = isSmooth ? 2 * curY - lastCtrlY : curY;
          final ax2 = rel ? curX + x2 : x2;
          final ay2 = rel ? curY + y2 : y2;
          final ax = rel ? curX + x : x;
          final ay = rel ? curY + y : y;
          path.cubicTo(ax1, ay1, ax2, ay2, ax, ay);
          lastCtrlX = ax2;
          lastCtrlY = ay2;
          curX = ax;
          curY = ay;
          prevCmd = cmd;
        case 'Q':
        case 'q':
          final x1 = tokens.readNumber();
          final y1 = tokens.readNumber();
          final x = tokens.readNumber();
          final y = tokens.readNumber();
          if (x1 == null || y1 == null || x == null || y == null) return path;
          final rel = cmd == 'q';
          final ax1 = rel ? curX + x1 : x1;
          final ay1 = rel ? curY + y1 : y1;
          final ax = rel ? curX + x : x;
          final ay = rel ? curY + y : y;
          path.quadraticBezierTo(ax1, ay1, ax, ay);
          lastCtrlX = ax1;
          lastCtrlY = ay1;
          curX = ax;
          curY = ay;
          prevCmd = cmd;
        case 'T':
        case 't':
          final x = tokens.readNumber();
          final y = tokens.readNumber();
          if (x == null || y == null) return path;
          final rel = cmd == 't';
          final isSmooth =
              prevCmd == 'Q' || prevCmd == 'q' || prevCmd == 'T' || prevCmd == 't';
          final ax1 = isSmooth ? 2 * curX - lastCtrlX : curX;
          final ay1 = isSmooth ? 2 * curY - lastCtrlY : curY;
          final ax = rel ? curX + x : x;
          final ay = rel ? curY + y : y;
          path.quadraticBezierTo(ax1, ay1, ax, ay);
          lastCtrlX = ax1;
          lastCtrlY = ay1;
          curX = ax;
          curY = ay;
          prevCmd = cmd;
        case 'A':
        case 'a':
          final rx = tokens.readNumber();
          final ry = tokens.readNumber();
          final xAxisRot = tokens.readNumber();
          final largeArcFlag = tokens.readFlag();
          final sweepFlag = tokens.readFlag();
          final x = tokens.readNumber();
          final y = tokens.readNumber();
          if (rx == null ||
              ry == null ||
              xAxisRot == null ||
              largeArcFlag == null ||
              sweepFlag == null ||
              x == null ||
              y == null) {
            return path;
          }
          final rel = cmd == 'a';
          final ax = rel ? curX + x : x;
          final ay = rel ? curY + y : y;
          if (rx.abs() < 1e-6 || ry.abs() < 1e-6) {
            path.lineTo(ax, ay);
          } else {
            path.arcToPoint(
              Offset(ax, ay),
              radius: Radius.elliptical(rx.abs(), ry.abs()),
              rotation: xAxisRot,
              largeArc: largeArcFlag,
              clockwise: sweepFlag,
            );
          }
          curX = ax;
          curY = ay;
          prevCmd = cmd;
        case 'Z':
        case 'z':
          path.close();
          curX = startX;
          curY = startY;
          prevCmd = cmd;
          cmd = null;
        default:
          return path;
      }
    }
  } catch (_) {
    // Malformed path degrades safely to whatever was parsed cleanly.
  }
  return path;
}

class _SvgPathTokenizer {
  final String _s;
  int _i = 0;

  _SvgPathTokenizer(this._s);

  void _skipWs() {
    while (_i < _s.length) {
      final c = _s.codeUnitAt(_i);
      if (c == 0x20 || c == 0x09 || c == 0x0A || c == 0x0D || c == 0x2C) {
        _i++;
      } else {
        break;
      }
    }
  }

  bool get isDone {
    _skipWs();
    return _i >= _s.length;
  }

  static bool _isCmdChar(int c) =>
      (c >= 0x41 && c <= 0x5A) || (c >= 0x61 && c <= 0x7A);

  String? peekCommand() {
    _skipWs();
    if (_i >= _s.length) return null;
    final c = _s.codeUnitAt(_i);
    if (_isCmdChar(c) && c != 0x45 && c != 0x65) {
      return _s[_i];
    }
    return null;
  }

  String readCommand() {
    _skipWs();
    return _s[_i++];
  }

  bool? readFlag() {
    _skipWs();
    if (_i >= _s.length) return null;
    final c = _s[_i];
    if (c == '0') {
      _i++;
      return false;
    }
    if (c == '1') {
      _i++;
      return true;
    }
    return null;
  }

  double? readNumber() {
    _skipWs();
    if (_i >= _s.length) return null;
    final start = _i;
    if (_s[_i] == '+' || _s[_i] == '-') _i++;
    var hasDot = false;
    var hasDigits = false;
    while (_i < _s.length) {
      final c = _s.codeUnitAt(_i);
      if (c >= 0x30 && c <= 0x39) {
        hasDigits = true;
        _i++;
      } else if (c == 0x2E && !hasDot) {
        hasDot = true;
        _i++;
      } else {
        break;
      }
    }
    if (!hasDigits) return null;
    if (_i < _s.length && (_s[_i] == 'e' || _s[_i] == 'E')) {
      final expSave = _i;
      _i++;
      if (_i < _s.length && (_s[_i] == '+' || _s[_i] == '-')) _i++;
      var expDigits = false;
      while (_i < _s.length) {
        final c = _s.codeUnitAt(_i);
        if (c >= 0x30 && c <= 0x39) {
          expDigits = true;
          _i++;
        } else {
          break;
        }
      }
      if (!expDigits) _i = expSave;
    }
    final val = double.tryParse(_s.substring(start, _i));
    return (val != null && val.isFinite) ? val : null;
  }
}

class _VectorColorToken {
  final Color? color;
  final bool useParticle;
  final bool isNone;

  const _VectorColorToken._({
    this.color,
    this.useParticle = false,
    this.isNone = false,
  });

  static const _VectorColorToken none = _VectorColorToken._(isNone: true);
  static const _VectorColorToken particle = _VectorColorToken._(useParticle: true);

  static _VectorColorToken parse(
    Object? raw, {
    required _VectorColorToken fallback,
  }) {
    if (raw == null) return fallback;
    if (raw is! String) return fallback;
    final s = raw.trim();
    if (s.isEmpty) return fallback;
    final lower = s.toLowerCase();
    if (lower == 'none' || lower == 'transparent') return none;
    if (lower == r'$particle' || lower == 'particle') return particle;
    final hex = s.replaceFirst('#', '');
    if (hex.length == 6) {
      final v = int.tryParse('FF$hex', radix: 16);
      if (v != null) return _VectorColorToken._(color: Color(v));
    } else if (hex.length == 8) {
      final v = int.tryParse(hex, radix: 16);
      if (v != null) return _VectorColorToken._(color: Color(v));
    }
    return fallback;
  }

  Color? resolve(Color particleColor, double alphaMultiplier) {
    if (isNone) return null;
    final base = useParticle ? particleColor : color!;
    final nextAlpha = (base.a * alphaMultiplier).clamp(0.0, 1.0);
    return base.withValues(alpha: nextAlpha);
  }
}

class VectorGradientSpec {
  final bool isRadial;
  final List<_VectorColorToken> colors;
  final List<double>? stops;
  final Offset from;
  final Offset to;
  final Offset center;
  final double radius;

  const VectorGradientSpec({
    required this.isRadial,
    required this.colors,
    this.stops,
    this.from = const Offset(-0.5, -0.5),
    this.to = const Offset(0.5, 0.5),
    this.center = Offset.zero,
    this.radius = 0.5,
  });

  static VectorGradientSpec? fromJson(Object? raw) {
    if (raw is! Map) return null;
    final rawColors = raw['colors'];
    if (rawColors is! List || rawColors.length < 2) return null;
    final colors = <_VectorColorToken>[];
    for (final c in rawColors.take(8)) {
      final tok = _VectorColorToken.parse(c, fallback: _VectorColorToken.none);
      if (!tok.isNone) colors.add(tok);
    }
    if (colors.length < 2) return null;
    List<double>? stops;
    final rawStops = raw['stops'];
    if (rawStops is List && rawStops.length == colors.length) {
      stops = rawStops
          .map((e) => e is num ? e.toDouble().clamp(0.0, 1.0) : 0.0)
          .toList(growable: false);
    }
    Offset pt(Object? v, Offset fallback) {
      if (v is List && v.length >= 2 && v[0] is num && v[1] is num) {
        return Offset((v[0] as num).toDouble(), (v[1] as num).toDouble());
      }
      return fallback;
    }

    final isRadial = (raw['type'] ?? '').toString().trim().toLowerCase() == 'radial';
    final radRaw = raw['radius'];
    return VectorGradientSpec(
      isRadial: isRadial,
      colors: colors,
      stops: stops,
      from: pt(raw['from'], const Offset(-0.5, -0.5)),
      to: pt(raw['to'], const Offset(0.5, 0.5)),
      center: pt(raw['center'], Offset.zero),
      radius: radRaw is num ? radRaw.toDouble().clamp(0.01, 100.0) : 0.5,
    );
  }

  Shader buildShader(Rect viewBox, Color particleColor, double alphaMultiplier) {
    final resolvedColors = colors
        .map((c) => c.resolve(particleColor, alphaMultiplier) ?? Colors.transparent)
        .toList(growable: false);
    if (isRadial) {
      final r = radius * math.max(viewBox.width, viewBox.height);
      final c = Offset(
        viewBox.center.dx + center.dx * viewBox.width,
        viewBox.center.dy + center.dy * viewBox.height,
      );
      return RadialGradient(colors: resolvedColors, stops: stops).createShader(
        Rect.fromCircle(center: c, radius: math.max(0.001, r)),
      );
    }
    return LinearGradient(
      colors: resolvedColors,
      stops: stops,
      begin: Alignment(from.dx.clamp(-2.0, 2.0) * 2, from.dy.clamp(-2.0, 2.0) * 2),
      end: Alignment(to.dx.clamp(-2.0, 2.0) * 2, to.dy.clamp(-2.0, 2.0) * 2),
    ).createShader(viewBox);
  }
}

class _TextPainterCache {
  static const int _maxEntries = 64;
  static final Map<String, TextPainter> _cache = <String, TextPainter>{};

  static TextPainter get({
    required String text,
    required double fontSize,
    required FontWeight fontWeight,
    required Color color,
  }) {
    final bucketSize = (fontSize * 10).round() / 10.0;
    final key = '$text|$bucketSize|${fontWeight.value}|${color.toARGB32()}';
    final hit = _cache[key];
    if (hit != null) return hit;
    if (_cache.length >= _maxEntries) {
      _cache.remove(_cache.keys.first);
    }
    final tp = TextPainter(
      text: TextSpan(
        text: text,
        style: TextStyle(
          fontSize: bucketSize,
          fontWeight: fontWeight,
          color: color,
          height: 1.0,
        ),
      ),
      textDirection: TextDirection.ltr,
      maxLines: 1,
    )..layout();
    _cache[key] = tp;
    return tp;
  }
}

class VectorDrawCommand {
  final String type;
  final Path? path;
  final Rect? rect;
  final RRect? rrect;
  final Offset? p1;
  final Offset? p2;
  final double? startRad;
  final double? sweepRad;
  final bool useCenter;
  final String? text;
  final double? fontSize;
  final FontWeight fontWeight;
  final _VectorColorToken fill;
  final _VectorColorToken stroke;
  final double strokeWidth;
  final StrokeCap strokeCap;
  final StrokeJoin strokeJoin;
  final double opacity;
  final double rotateRad;
  final VectorGradientSpec? gradient;

  const VectorDrawCommand({
    required this.type,
    this.path,
    this.rect,
    this.rrect,
    this.p1,
    this.p2,
    this.startRad,
    this.sweepRad,
    this.useCenter = false,
    this.text,
    this.fontSize,
    this.fontWeight = FontWeight.w600,
    this.fill = _VectorColorToken.particle,
    this.stroke = _VectorColorToken.none,
    this.strokeWidth = 0.08,
    this.strokeCap = StrokeCap.round,
    this.strokeJoin = StrokeJoin.round,
    this.opacity = 1.0,
    this.rotateRad = 0.0,
    this.gradient,
  });

  static double _num(Map raw, String key, double fallback) {
    final v = raw[key];
    return (v is num && v.isFinite) ? v.toDouble() : fallback;
  }

  static StrokeCap _cap(Object? raw) => switch ((raw ?? '').toString().toLowerCase()) {
        'butt' => StrokeCap.butt,
        'square' => StrokeCap.square,
        _ => StrokeCap.round,
      };

  static StrokeJoin _join(Object? raw) => switch ((raw ?? '').toString().toLowerCase()) {
        'miter' => StrokeJoin.miter,
        'bevel' => StrokeJoin.bevel,
        _ => StrokeJoin.round,
      };

  static FontWeight _weight(Object? raw) => switch ((raw ?? '').toString().toLowerCase()) {
        'bold' || 'w700' => FontWeight.w700,
        'heavy' || 'w800' => FontWeight.w800,
        'normal' || 'w400' => FontWeight.w400,
        'medium' || 'w500' => FontWeight.w500,
        _ => FontWeight.w600,
      };

  static VectorDrawCommand? fromJson(Object? rawObj) {
    if (rawObj is! Map) return null;
    final type = (rawObj['type'] ?? '').toString().trim().toLowerCase();
    final stroke = _VectorColorToken.parse(
      rawObj['stroke'],
      fallback: type == 'line' || type == 'polyline'
          ? _VectorColorToken.particle
          : _VectorColorToken.none,
    );
    final fill = _VectorColorToken.parse(
      rawObj['fill'],
      fallback: (type == 'line' || type == 'polyline' || !stroke.isNone && !rawObj.containsKey('fill'))
          ? _VectorColorToken.none
          : _VectorColorToken.particle,
    );
    final strokeWidth = _num(rawObj, 'strokeWidth', 0.08).clamp(0.0, 500.0);
    final opacity = _num(rawObj, 'opacity', 1.0).clamp(0.0, 1.0);
    final rotateRad = _num(rawObj, 'rotateDeg', 0.0) * math.pi / 180.0;
    final gradient = VectorGradientSpec.fromJson(rawObj['gradient']);

    Path? path;
    Rect? rect;
    RRect? rrect;
    Offset? p1;
    Offset? p2;
    double? startRad;
    double? sweepRad;
    bool useCenter = false;
    String? text;
    double? fontSize;

    switch (type) {
      case 'path':
        final d = (rawObj['d'] ?? '').toString().trim();
        if (d.isEmpty) return null;
        path = parseSvgPathData(d.length > 4096 ? d.substring(0, 4096) : d);
      case 'polygon':
      case 'polyline':
        final rawPts = rawObj['points'];
        if (rawPts is! List) return null;
        final pts = <Offset>[];
        for (final pt in rawPts.take(256)) {
          if (pt is List && pt.length >= 2 && pt[0] is num && pt[1] is num) {
            pts.add(Offset((pt[0] as num).toDouble(), (pt[1] as num).toDouble()));
          } else if (pt is Map && pt['x'] is num && pt['y'] is num) {
            pts.add(Offset((pt['x'] as num).toDouble(), (pt['y'] as num).toDouble()));
          }
        }
        if (pts.length < 2) return null;
        final p = Path()..moveTo(pts.first.dx, pts.first.dy);
        for (var i = 1; i < pts.length; i++) {
          p.lineTo(pts[i].dx, pts[i].dy);
        }
        if (type == 'polygon') p.close();
        path = p;
      case 'circle':
        final cx = _num(rawObj, 'cx', 0.0);
        final cy = _num(rawObj, 'cy', 0.0);
        final r = _num(rawObj, 'r', 0.5).clamp(0.0001, 10000.0);
        rect = Rect.fromCircle(center: Offset(cx, cy), radius: r);
      case 'oval':
        final cx = _num(rawObj, 'cx', 0.0);
        final cy = _num(rawObj, 'cy', 0.0);
        final rx = _num(rawObj, 'rx', 0.5).clamp(0.0001, 10000.0);
        final ry = _num(rawObj, 'ry', 0.5).clamp(0.0001, 10000.0);
        rect = Rect.fromCenter(center: Offset(cx, cy), width: rx * 2, height: ry * 2);
      case 'rect':
        rect = Rect.fromLTWH(
          _num(rawObj, 'x', -0.5),
          _num(rawObj, 'y', -0.5),
          _num(rawObj, 'w', 1.0).clamp(0.0001, 10000.0),
          _num(rawObj, 'h', 1.0).clamp(0.0001, 10000.0),
        );
      case 'rrect':
        final rc = Rect.fromLTWH(
          _num(rawObj, 'x', -0.5),
          _num(rawObj, 'y', -0.5),
          _num(rawObj, 'w', 1.0).clamp(0.0001, 10000.0),
          _num(rawObj, 'h', 1.0).clamp(0.0001, 10000.0),
        );
        final rx = _num(rawObj, 'rx', 0.1).clamp(0.0, 10000.0);
        final ry = _num(rawObj, 'ry', rx).clamp(0.0, 10000.0);
        rrect = RRect.fromRectXY(rc, rx, ry);
      case 'line':
        p1 = Offset(_num(rawObj, 'x1', -0.5), _num(rawObj, 'y1', 0.0));
        p2 = Offset(_num(rawObj, 'x2', 0.5), _num(rawObj, 'y2', 0.0));
      case 'arc':
        final cx = _num(rawObj, 'cx', 0.0);
        final cy = _num(rawObj, 'cy', 0.0);
        final rx = _num(rawObj, 'rx', 0.5).clamp(0.0001, 10000.0);
        final ry = _num(rawObj, 'ry', 0.5).clamp(0.0001, 10000.0);
        rect = Rect.fromCenter(center: Offset(cx, cy), width: rx * 2, height: ry * 2);
        startRad = _num(rawObj, 'startDeg', 0.0) * math.pi / 180.0;
        sweepRad = _num(rawObj, 'sweepDeg', 180.0).clamp(-360.0, 360.0) * math.pi / 180.0;
        useCenter = rawObj['useCenter'] == true;
      case 'text':
        final t = (rawObj['text'] ?? '').toString();
        if (t.isEmpty) return null;
        text = t.length > 16 ? t.substring(0, 16) : t;
        p1 = Offset(_num(rawObj, 'x', 0.0), _num(rawObj, 'y', 0.0));
        fontSize = _num(rawObj, 'fontSize', 1.0).clamp(0.05, 5000.0);
      default:
        return null;
    }

    return VectorDrawCommand(
      type: type,
      path: path,
      rect: rect,
      rrect: rrect,
      p1: p1,
      p2: p2,
      startRad: startRad,
      sweepRad: sweepRad,
      useCenter: useCenter,
      text: text,
      fontSize: fontSize,
      fontWeight: _weight(rawObj['fontWeight']),
      fill: fill,
      stroke: stroke,
      strokeWidth: strokeWidth,
      strokeCap: _cap(rawObj['strokeCap']),
      strokeJoin: _join(rawObj['strokeJoin']),
      opacity: opacity,
      rotateRad: rotateRad,
      gradient: gradient,
    );
  }

  void paint(
    Canvas canvas,
    Rect viewBox, {
    required Color particleColor,
    required double alphaMultiplier,
    required double strokeScaleCompensation,
  }) {
    final effectiveAlpha = (alphaMultiplier * opacity).clamp(0.0, 1.0);
    if (effectiveAlpha <= 0.001) return;

    if (rotateRad != 0.0) {
      canvas.save();
      canvas.translate(viewBox.center.dx, viewBox.center.dy);
      canvas.rotate(rotateRad);
      canvas.translate(-viewBox.center.dx, -viewBox.center.dy);
    }

    if (type == 'text' && text != null && fontSize != null && p1 != null) {
      final col = fill.resolve(particleColor, effectiveAlpha) ??
          particleColor.withValues(alpha: effectiveAlpha);
      // Scale text slightly larger and scale down so sub-pixel viewBoxes remain crisp.
      const upsample = 24.0;
      final tp = _TextPainterCache.get(
        text: text!,
        fontSize: fontSize! * upsample,
        fontWeight: fontWeight,
        color: col,
      );
      canvas.save();
      canvas.translate(p1!.dx, p1!.dy);
      canvas.scale(1.0 / upsample, 1.0 / upsample);
      tp.paint(canvas, Offset(-tp.width * 0.5, -tp.height * 0.5));
      canvas.restore();
      if (rotateRad != 0.0) canvas.restore();
      return;
    }

    final fillColor = fill.resolve(particleColor, effectiveAlpha);
    Paint? fillPaint;
    if (gradient != null) {
      fillPaint = Paint()
        ..style = PaintingStyle.fill
        ..shader = gradient!.buildShader(viewBox, particleColor, effectiveAlpha);
    } else if (fillColor != null) {
      fillPaint = Paint()
        ..style = PaintingStyle.fill
        ..color = fillColor;
    }

    final strokeColor = stroke.resolve(particleColor, effectiveAlpha);
    Paint? strokePaint;
    if (strokeColor != null && strokeWidth > 0) {
      strokePaint = Paint()
        ..style = PaintingStyle.stroke
        ..color = strokeColor
        ..strokeWidth = strokeWidth.clamp(0.001, 500.0)
        ..strokeCap = strokeCap
        ..strokeJoin = strokeJoin;
    }

    switch (type) {
      case 'path':
      case 'polygon':
      case 'polyline':
        if (path != null) {
          if (fillPaint != null && type != 'polyline') {
            canvas.drawPath(path!, fillPaint);
          }
          if (strokePaint != null) {
            canvas.drawPath(path!, strokePaint);
          }
        }
      case 'circle':
      case 'oval':
        if (rect != null) {
          if (fillPaint != null) canvas.drawOval(rect!, fillPaint);
          if (strokePaint != null) canvas.drawOval(rect!, strokePaint);
        }
      case 'rect':
        if (rect != null) {
          if (fillPaint != null) canvas.drawRect(rect!, fillPaint);
          if (strokePaint != null) canvas.drawRect(rect!, strokePaint);
        }
      case 'rrect':
        if (rrect != null) {
          if (fillPaint != null) canvas.drawRRect(rrect!, fillPaint);
          if (strokePaint != null) canvas.drawRRect(rrect!, strokePaint);
        }
      case 'line':
        if (p1 != null && p2 != null && strokePaint != null) {
          canvas.drawLine(p1!, p2!, strokePaint);
        }
      case 'arc':
        if (rect != null && startRad != null && sweepRad != null) {
          if (fillPaint != null && useCenter) {
            canvas.drawArc(rect!, startRad!, sweepRad!, true, fillPaint);
          }
          if (strokePaint != null) {
            canvas.drawArc(rect!, startRad!, sweepRad!, useCenter, strokePaint);
          }
        }
    }

    if (rotateRad != 0.0) {
      canvas.restore();
    }
  }
}

class VectorDrawProgram {
  final Rect viewBox;
  final List<VectorDrawCommand> commands;
  final String _fingerprint;

  const VectorDrawProgram({
    required this.viewBox,
    required this.commands,
    required String fingerprint,
  }) : _fingerprint = fingerprint;

  static VectorDrawProgram? fromJson(Map<String, dynamic>? raw) {
    if (raw == null || raw.isEmpty) return null;
    List<dynamic>? rawCmds = raw['commands'] is List ? raw['commands'] as List<dynamic> : null;
    if (rawCmds == null) {
      final svg = raw['svgPath'] ?? raw['d'];
      if (svg is String && svg.trim().isNotEmpty) {
        rawCmds = [
          {'type': 'path', 'd': svg.trim(), 'fill': r'$particle'},
        ];
      }
    }
    if (rawCmds == null || rawCmds.isEmpty) return null;
    final cmds = <VectorDrawCommand>[];
    for (final c in rawCmds.take(48)) {
      final parsed = VectorDrawCommand.fromJson(c);
      if (parsed != null) cmds.add(parsed);
    }
    if (cmds.isEmpty) return null;

    var vb = const Rect.fromLTWH(-1, -1, 2, 2);
    final rawVb = raw['viewBox'];
    if (rawVb is List && rawVb.length == 4 && rawVb.every((e) => e is num)) {
      final x = (rawVb[0] as num).toDouble();
      final y = (rawVb[1] as num).toDouble();
      final w = (rawVb[2] as num).toDouble();
      final h = (rawVb[3] as num).toDouble();
      if (w > 0 && h > 0) vb = Rect.fromLTWH(x, y, w, h);
    } else if (rawVb is String) {
      final parts = rawVb
          .replaceAll(',', ' ')
          .split(RegExp(r'\s+'))
          .where((e) => e.isNotEmpty)
          .toList();
      if (parts.length == 4) {
        final vals = parts.map(double.tryParse).toList();
        if (vals.every((e) => e != null && e.isFinite) &&
            vals[2]! > 0 &&
            vals[3]! > 0) {
          vb = Rect.fromLTWH(vals[0]!, vals[1]!, vals[2]!, vals[3]!);
        }
      }
    }

    String fp;
    try {
      fp = jsonEncode(raw);
    } catch (_) {
      fp = raw.toString();
    }
    return VectorDrawProgram(
      viewBox: vb,
      commands: List.unmodifiable(cmds),
      fingerprint: fp,
    );
  }

  /// Renders the program centered on origin scaled uniformly into `[-radius, radius]`.
  void paint(
    Canvas canvas,
    double radius, {
    required Color particleColor,
    double alphaMultiplier = 1.0,
  }) {
    if (radius <= 0 || commands.isEmpty) return;
    final maxDim = math.max(viewBox.width, viewBox.height);
    if (maxDim <= 0) return;
    final scale = (radius * 2.0) / maxDim;
    canvas.save();
    canvas.scale(scale, scale);
    canvas.translate(-viewBox.center.dx, -viewBox.center.dy);
    for (final cmd in commands) {
      cmd.paint(
        canvas,
        viewBox,
        particleColor: particleColor,
        alphaMultiplier: alphaMultiplier,
        strokeScaleCompensation: scale,
      );
    }
    canvas.restore();
  }

  @override
  bool operator ==(Object other) {
    if (identical(this, other)) return true;
    return other is VectorDrawProgram && other._fingerprint == _fingerprint;
  }

  @override
  int get hashCode => _fingerprint.hashCode;
}

class CustomCanvasItem {
  final double x;
  final double y;
  final double size;
  final bool sizeInPx;
  final String brightness; // all | light | dark
  final double opacityLight;
  final double opacityDark;
  final double swayAmp;
  final double swayFreq;
  final double bobAmp;
  final double bobFreq;
  final double rotateSpeed;
  final double rotateDeg;
  final double pulseAmp;
  final double pulseFreq;
  final Color baseColor;
  final VectorDrawProgram draw;

  const CustomCanvasItem({
    required this.x,
    required this.y,
    required this.size,
    required this.sizeInPx,
    required this.brightness,
    required this.opacityLight,
    required this.opacityDark,
    required this.swayAmp,
    required this.swayFreq,
    required this.bobAmp,
    required this.bobFreq,
    required this.rotateSpeed,
    required this.rotateDeg,
    required this.pulseAmp,
    required this.pulseFreq,
    required this.baseColor,
    required this.draw,
  });

  static double _num(Map raw, String k, double fallback) {
    final v = raw[k];
    return (v is num && v.isFinite) ? v.toDouble() : fallback;
  }

  static Color _hexColor(Object? raw, Color fallback) {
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

  static CustomCanvasItem? fromJson(Map<String, dynamic>? raw) {
    if (raw == null || raw.isEmpty) return null;
    final drawMap = raw['draw'] is Map<String, dynamic>
        ? raw['draw'] as Map<String, dynamic>
        : (raw['draw'] is Map
            ? Map<String, dynamic>.from(raw['draw'] as Map)
            : raw);
    final program = VectorDrawProgram.fromJson(drawMap);
    if (program == null) return null;
    final brightnessRaw = (raw['brightness'] ?? 'all').toString().trim().toLowerCase();
    final brightness =
        (brightnessRaw == 'light' || brightnessRaw == 'dark') ? brightnessRaw : 'all';
    final sizeInPx = (raw['sizeMode'] ?? '').toString().trim().toLowerCase() == 'px';
    return CustomCanvasItem(
      x: _num(raw, 'x', 0.5).clamp(-0.5, 1.5),
      y: _num(raw, 'y', 0.5).clamp(-0.5, 1.5),
      size: _num(raw, 'size', 0.16).clamp(0.01, sizeInPx ? 2000.0 : 1.5),
      sizeInPx: sizeInPx,
      brightness: brightness,
      opacityLight: _num(raw, 'opacityLight', 0.72).clamp(0.0, 1.0),
      opacityDark: _num(raw, 'opacityDark', 0.80).clamp(0.0, 1.0),
      swayAmp: _num(raw, 'swayAmp', 0.0).clamp(0.0, 120.0),
      swayFreq: _num(raw, 'swayFreq', 0.6).clamp(0.0, 6.0),
      bobAmp: _num(raw, 'bobAmp', 0.0).clamp(0.0, 120.0),
      bobFreq: _num(raw, 'bobFreq', 0.5).clamp(0.0, 6.0),
      rotateSpeed: _num(raw, 'rotateSpeed', 0.0).clamp(-5.0, 5.0),
      rotateDeg: _num(raw, 'rotateDeg', 0.0).clamp(-3600.0, 3600.0),
      pulseAmp: _num(raw, 'pulseAmp', 0.0).clamp(0.0, 0.45),
      pulseFreq: _num(raw, 'pulseFreq', 0.8).clamp(0.0, 6.0),
      baseColor: _hexColor(raw['baseColor'], const Color(0xFFFFFFFF)),
      draw: program,
    );
  }

  @override
  bool operator ==(Object other) {
    if (identical(this, other)) return true;
    return other is CustomCanvasItem &&
        other.x == x &&
        other.y == y &&
        other.size == size &&
        other.sizeInPx == sizeInPx &&
        other.brightness == brightness &&
        other.opacityLight == opacityLight &&
        other.opacityDark == opacityDark &&
        other.swayAmp == swayAmp &&
        other.swayFreq == swayFreq &&
        other.bobAmp == bobAmp &&
        other.bobFreq == bobFreq &&
        other.rotateSpeed == rotateSpeed &&
        other.rotateDeg == rotateDeg &&
        other.pulseAmp == pulseAmp &&
        other.pulseFreq == pulseFreq &&
        other.baseColor == baseColor &&
        other.draw == draw;
  }

  @override
  int get hashCode => Object.hash(
        x,
        y,
        size,
        sizeInPx,
        brightness,
        opacityLight,
        opacityDark,
        swayAmp,
        swayFreq,
        bobAmp,
        bobFreq,
        rotateSpeed,
        rotateDeg,
        pulseAmp,
        pulseFreq,
        baseColor,
        draw,
      );
}

class CustomScenePainter extends CustomPainter {
  final List<CustomCanvasItem> items;
  final double elapsedSec;
  final bool isDark;

  const CustomScenePainter({
    required this.items,
    required this.elapsedSec,
    required this.isDark,
  });

  @override
  void paint(Canvas canvas, Size size) {
    if (size.width <= 0 || size.height <= 0 || items.isEmpty) return;
    final minSide = math.min(size.width, size.height);
    for (var i = 0; i < items.length; i++) {
      final item = items[i];
      if (item.brightness == 'light' && isDark) continue;
      if (item.brightness == 'dark' && !isDark) continue;
      final alpha = isDark ? item.opacityDark : item.opacityLight;
      if (alpha <= 0.001) continue;

      final phase = i * 1.17;
      final dx = item.swayAmp * math.sin(elapsedSec * item.swayFreq + phase);
      final dy = item.bobAmp * math.cos(elapsedSec * item.bobFreq + phase);
      final pulse = item.pulseAmp > 0
          ? 1.0 + item.pulseAmp * math.sin(elapsedSec * item.pulseFreq + phase)
          : 1.0;
      final diameter = (item.sizeInPx ? item.size : minSide * item.size) * pulse;
      final rot = item.rotateDeg * math.pi / 180.0 + elapsedSec * item.rotateSpeed;

      canvas.save();
      canvas.translate(size.width * item.x + dx, size.height * item.y + dy);
      if (rot != 0.0) canvas.rotate(rot);
      item.draw.paint(
        canvas,
        diameter * 0.5,
        particleColor: item.baseColor,
        alphaMultiplier: alpha,
      );
      canvas.restore();
    }
  }

  @override
  bool shouldRepaint(covariant CustomScenePainter oldDelegate) {
    if (oldDelegate.elapsedSec != elapsedSec || oldDelegate.isDark != isDark) {
      return true;
    }
    if (oldDelegate.items.length != items.length) return true;
    for (var i = 0; i < items.length; i++) {
      if (oldDelegate.items[i] != items[i]) return true;
    }
    return false;
  }
}
