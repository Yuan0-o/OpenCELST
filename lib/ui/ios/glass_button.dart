import 'package:flutter/foundation.dart';
import 'package:flutter/material.dart';
import 'package:flutter/services.dart';

import '../theme/celst_theme.dart';
import '../theme/ios_tokens.dart';

/// Triggers lightweight haptic feedback on mobile platforms only.
void triggerIosHaptic({bool selection = false, bool medium = false}) {
  if (kIsWeb) return;
  if (defaultTargetPlatform != TargetPlatform.android &&
      defaultTargetPlatform != TargetPlatform.iOS) {
    return;
  }
  try {
    if (selection) {
      HapticFeedback.selectionClick();
    } else if (medium) {
      HapticFeedback.mediumImpact();
    } else {
      HapticFeedback.lightImpact();
    }
  } catch (_) {}
}

/// Springy press scale wrapper (0.96 bounce-back) for primary iOS CTAs.
class PressableScale extends StatefulWidget {
  final Widget child;
  final bool enabled;
  final bool haptic;

  const PressableScale({
    super.key,
    required this.child,
    this.enabled = true,
    this.haptic = true,
  });

  @override
  State<PressableScale> createState() => _PressableScaleState();
}

class _PressableScaleState extends State<PressableScale> {
  bool _pressed = false;

  void _setPressed(bool next) {
    if (_pressed == next) return;
    setState(() => _pressed = next);
  }

  @override
  Widget build(BuildContext context) {
    final disableAnim = MediaQuery.maybeDisableAnimationsOf(context) ?? false;
    return Listener(
      onPointerDown: widget.enabled
          ? (_) {
              _setPressed(true);
              if (widget.haptic) triggerIosHaptic();
            }
          : null,
      onPointerUp: (_) => _setPressed(false),
      onPointerCancel: (_) => _setPressed(false),
      child: AnimatedScale(
        scale: (_pressed && widget.enabled && !disableAnim) ? 0.96 : 1.0,
        duration: const Duration(milliseconds: 220),
        curve: Curves.easeOutBack,
        child: widget.child,
      ),
    );
  }
}

enum GlassButtonVariant { filled, glass, plain }

enum GlassButtonSize { small, medium, large }

/// Capsule Liquid Glass button that delegates to [ElevatedButton],
/// [OutlinedButton], or [TextButton] so existing finder-based tests stay intact.
class GlassButton extends StatelessWidget {
  final VoidCallback? onPressed;
  final Widget child;
  final GlassButtonVariant variant;
  final GlassButtonSize size;
  final Color? tintColor;
  final bool haptic;

  const GlassButton({
    super.key,
    required this.onPressed,
    required this.child,
    this.variant = GlassButtonVariant.filled,
    this.size = GlassButtonSize.medium,
    this.tintColor,
    this.haptic = true,
  });

  double get _height => switch (size) {
        GlassButtonSize.small => 34,
        GlassButtonSize.medium => IosSpacing.s44,
        GlassButtonSize.large => 50,
      };

  @override
  Widget build(BuildContext context) {
    final p = CelstColors.of(context);
    final accent = tintColor ?? p.accent;
    final hPad = size == GlassButtonSize.small ? 14.0 : 20.0;
    final centeredChild = DefaultTextHeightBehavior(
      textHeightBehavior: const TextHeightBehavior(
        applyHeightToFirstAscent: false,
        applyHeightToLastDescent: false,
        leadingDistribution: TextLeadingDistribution.even,
      ),
      child: Transform.translate(
        offset: const Offset(0, -0.6),
        child: child,
      ),
    );
    final button = switch (variant) {
      GlassButtonVariant.filled => ElevatedButton(
          onPressed: onPressed,
          style: tintColor == null
              ? ElevatedButton.styleFrom(
                  alignment: Alignment.center,
                  tapTargetSize: MaterialTapTargetSize.shrinkWrap,
                  minimumSize: Size(44, _height),
                  padding: EdgeInsets.symmetric(horizontal: hPad, vertical: 0),
                )
              : ElevatedButton.styleFrom(
                  alignment: Alignment.center,
                  tapTargetSize: MaterialTapTargetSize.shrinkWrap,
                  minimumSize: Size(44, _height),
                  padding: EdgeInsets.symmetric(horizontal: hPad, vertical: 0),
                  backgroundColor: accent,
                  foregroundColor: Colors.white,
                ).copyWith(
                  backgroundBuilder: (ctx, states, c) {
                    final disabled = states.contains(WidgetState.disabled);
                    final pressed = states.contains(WidgetState.pressed);
                    final top = Color.lerp(
                          accent,
                          Colors.white,
                          pressed ? 0.04 : 0.14,
                        ) ??
                        accent;
                    return Opacity(
                      opacity: disabled ? 0.40 : 1.0,
                      child: DecoratedBox(
                        decoration: ShapeDecoration(
                          shape: const StadiumBorder(),
                          gradient: LinearGradient(
                            begin: Alignment.topCenter,
                            end: Alignment.bottomCenter,
                            colors: [top, accent],
                          ),
                          shadows: disabled
                              ? null
                              : [
                                  BoxShadow(
                                    color: accent.withValues(alpha: 0.35),
                                    blurRadius: pressed ? 10 : 18,
                                    offset: Offset(0, pressed ? 4 : 8),
                                  ),
                                ],
                        ),
                        child: Center(
                          widthFactor: 1.0,
                          heightFactor: 1.0,
                          child: c,
                        ),
                      ),
                    );
                  },
                ),
          child: centeredChild,
        ),
      GlassButtonVariant.glass => OutlinedButton(
          onPressed: onPressed,
          style: OutlinedButton.styleFrom(
            alignment: Alignment.center,
            tapTargetSize: MaterialTapTargetSize.shrinkWrap,
            minimumSize: Size(44, _height),
            padding: EdgeInsets.symmetric(horizontal: hPad, vertical: 0),
            foregroundColor: accent,
          ),
          child: centeredChild,
        ),
      GlassButtonVariant.plain => TextButton(
          onPressed: onPressed,
          style: TextButton.styleFrom(
            alignment: Alignment.center,
            tapTargetSize: MaterialTapTargetSize.shrinkWrap,
            minimumSize: Size(44, _height),
            padding: EdgeInsets.symmetric(horizontal: hPad, vertical: 0),
            foregroundColor: accent,
          ),
          child: centeredChild,
        ),
    };

    return PressableScale(
      enabled: onPressed != null,
      haptic: haptic,
      child: button,
    );
  }
}
