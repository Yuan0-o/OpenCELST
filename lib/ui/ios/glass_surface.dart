import 'dart:ui' show ColorFilter, ImageFilter;

import 'package:flutter/material.dart';

import '../theme/celst_theme.dart';
import '../theme/ios_tokens.dart';
import '../theme/squircle.dart';
import '../theme/theme_controller.dart';

/// Builds a 4x5 color matrix increasing saturation by [factor].
/// `factor = 1.0` leaves colors unchanged; `1.8` matches iOS Liquid Glass vibrancy.
ColorFilter buildSaturationFilter(double factor) {
  final inv = 1.0 - factor;
  const r = 0.2126;
  const g = 0.7152;
  const b = 0.0722;
  final rr = inv * r;
  final rg = inv * g;
  final rb = inv * b;
  return ColorFilter.matrix(<double>[
    rr + factor, rg, rb, 0, 0,
    rr, rg + factor, rb, 0, 0,
    rr, rg, rb + factor, 0, 0,
    0, 0, 0, 1, 0,
  ]);
}

/// Composed iOS glass filter: Gaussian blur + saturation boost.
ImageFilter buildGlassImageFilter({
  required double sigma,
  double saturate = 1.8,
}) {
  return ImageFilter.compose(
    outer: ImageFilter.blur(sigmaX: sigma, sigmaY: sigma),
    inner: buildSaturationFilter(saturate),
  );
}

/// Reusable frosted glass surface following the iOS 18/26 material ladder.
///
/// Use `backdrop: false` for cards inside scrolling lists so the total number
/// of simultaneous `BackdropFilter` passes stays small and smooth on all devices.
class GlassSurface extends StatelessWidget {
  final Widget child;
  final GlassMaterial material;
  final ShapeBorder? shape;
  final Color? glow;
  final bool sheen;
  final bool backdrop;
  final EdgeInsetsGeometry? padding;
  final BorderSide? borderSide;
  final bool elevated;

  const GlassSurface({
    super.key,
    required this.child,
    this.material = GlassMaterial.regular,
    this.shape,
    this.glow,
    this.sheen = true,
    this.backdrop = true,
    this.padding,
    this.borderSide,
    this.elevated = true,
  });

  @override
  Widget build(BuildContext context) {
    final p = CelstColors.of(context);
    final isDark = p.isDark;
    final spec = GlassSpec.of(material);
    final quality = ThemeControllerScope.maybeOf(context)
            ?.effectiveGlassQuality(context) ??
        GlassQuality.full;
    final useBackdrop = backdrop && quality == GlassQuality.full;
    final reducedTint = !useBackdrop || quality == GlassQuality.reduced;

    final defaultBorder = borderSide ??
        BorderSide(
          color: spec.border(isDark: isDark),
          width: 0.75,
        );
    final ShapeBorder resolvedShape;
    if (shape == null) {
      resolvedShape = CelstShape.squircle(IosRadius.lg, side: defaultBorder);
    } else if (shape is ContinuousRectangleBorder &&
        (shape as ContinuousRectangleBorder).side == BorderSide.none) {
      final s = shape as ContinuousRectangleBorder;
      resolvedShape = s.copyWith(side: defaultBorder);
    } else if (shape is RoundedRectangleBorder &&
        (shape as RoundedRectangleBorder).side == BorderSide.none) {
      final s = shape as RoundedRectangleBorder;
      resolvedShape = s.copyWith(side: defaultBorder);
    } else {
      resolvedShape = shape!;
    }

    final shadows = <BoxShadow>[
      if (elevated) ...[
        BoxShadow(
          color: Colors.black.withValues(alpha: isDark ? 0.36 : 0.06),
          blurRadius: 10,
          spreadRadius: -2,
          offset: const Offset(0, 3),
        ),
        BoxShadow(
          color: spec.shadow(isDark: isDark),
          blurRadius: 34,
          spreadRadius: -6,
          offset: const Offset(0, 14),
        ),
      ],
      if (glow != null)
        BoxShadow(
          color: glow!,
          blurRadius: 28,
          spreadRadius: -4,
          offset: const Offset(0, 10),
        ),
    ];

    Widget content = padding != null
        ? Padding(padding: padding!, child: child)
        : child;

    if (sheen) {
      content = Stack(
        fit: StackFit.passthrough,
        children: [
          Positioned(
            top: 0,
            left: 0,
            right: 0,
            height: 52,
            child: IgnorePointer(
              child: DecoratedBox(
                decoration: BoxDecoration(
                  gradient: LinearGradient(
                    begin: Alignment.topCenter,
                    end: Alignment.bottomCenter,
                    colors: [
                      spec.sheen(isDark: isDark),
                      spec.sheen(isDark: isDark).withValues(alpha: 0.0),
                    ],
                  ),
                ),
              ),
            ),
          ),
          Positioned(
            top: 0,
            left: 14,
            right: 14,
            height: 1,
            child: IgnorePointer(
              child: DecoratedBox(
                decoration: BoxDecoration(
                  gradient: LinearGradient(
                    begin: Alignment.centerLeft,
                    end: Alignment.centerRight,
                    colors: [
                      Colors.white.withValues(alpha: 0.0),
                      Colors.white.withValues(alpha: isDark ? 0.34 : 0.85),
                      Colors.white.withValues(alpha: 0.0),
                    ],
                  ),
                ),
              ),
            ),
          ),
          content,
        ],
      );
    }

    final tinted = DecoratedBox(
      decoration: ShapeDecoration(
        color: spec.tint(isDark: isDark, reduced: reducedTint),
        shape: resolvedShape,
      ),
      child: content,
    );

    final clipped = ClipPath(
      clipper: ShapeBorderClipper(shape: resolvedShape),
      child: useBackdrop
          ? BackdropFilter(
              filter: buildGlassImageFilter(
                sigma: spec.blurSigma,
                saturate: spec.saturate,
              ),
              child: tinted,
            )
          : tinted,
    );

    if (shadows.isEmpty) return clipped;
    return DecoratedBox(
      decoration: ShapeDecoration(
        shape: resolvedShape,
        shadows: shadows,
      ),
      child: clipped,
    );
  }
}
