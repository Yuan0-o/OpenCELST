import 'package:flutter/material.dart';

/// Continuous-corner (squircle) and capsule shapes matching modern iOS geometry.
class CelstShape {
  /// Returns a [ContinuousRectangleBorder] approximating an iOS squircle of visual radius [r].
  static ContinuousRectangleBorder squircle(
    double r, {
    BorderSide side = BorderSide.none,
  }) {
    return ContinuousRectangleBorder(
      borderRadius: BorderRadius.circular(r * 2.25),
      side: side,
    );
  }

  /// Returns a full capsule ([StadiumBorder]).
  static StadiumBorder capsule({BorderSide side = BorderSide.none}) {
    return StadiumBorder(side: side);
  }

  /// Helper producing a squircle [ShapeDecoration] without magic corner constants.
  static ShapeDecoration squircleDecoration({
    required double radius,
    Color? color,
    Gradient? gradient,
    BorderSide side = BorderSide.none,
    List<BoxShadow>? shadows,
  }) {
    return ShapeDecoration(
      color: gradient == null ? color : null,
      gradient: gradient,
      shape: squircle(radius, side: side),
      shadows: shadows,
    );
  }
}
