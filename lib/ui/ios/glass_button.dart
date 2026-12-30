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
      child: TweenAnimationBuilder<double>(
        tween: Tween<double>(
          end: (_pressed && widget.enabled && !disableAnim) ? 0.96 : 1.0,
        ),
        duration: disableAnim
            ? Duration.zero
            : const Duration(milliseconds: 220),
        curve: Curves.easeOutBack,
        child: widget.child,
        builder: (context, value, child) {
          return Transform.scale(
            scale: value,
            alignment: Alignment.center,
            transformHitTests: false,
            child: child,
          );
        },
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
      child: child,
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
                        child: c,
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

/// Modern iOS Liquid Glass capsule refresh button with a visible spinning
/// progress ring while [loading] is true.
class CelstRefreshPillButton extends StatelessWidget {
  final Key? buttonKey;
  final Key? spinnerKey;
  final Key? progressRingKey;
  final String label;
  final bool loading;
  final double turns;
  final VoidCallback? onTap;
  final VoidCallback? onSpinEnd;

  const CelstRefreshPillButton({
    super.key,
    this.buttonKey,
    this.spinnerKey,
    this.progressRingKey,
    this.label = '换一批',
    required this.loading,
    required this.turns,
    required this.onTap,
    this.onSpinEnd,
  });

  @override
  Widget build(BuildContext context) {
    final p = CelstColors.of(context);
    final disableAnim = MediaQuery.maybeDisableAnimationsOf(context) ?? false;
    return Semantics(
      button: true,
      label: label,
      enabled: !loading,
      child: MouseRegion(
        cursor: loading ? SystemMouseCursors.basic : SystemMouseCursors.click,
        child: PressableScale(
          enabled: !loading,
          haptic: false,
          child: GestureDetector(
            key: buttonKey,
            behavior: HitTestBehavior.opaque,
            onTap: loading ? null : onTap,
            child: ConstrainedBox(
              constraints: const BoxConstraints(
                minHeight: IosSpacing.s44,
                minWidth: IosSpacing.s44,
              ),
              child: Center(
                widthFactor: 1.0,
                heightFactor: 1.0,
                child: AnimatedContainer(
                  duration: disableAnim
                      ? Duration.zero
                      : const Duration(milliseconds: 200),
                  padding: const EdgeInsets.symmetric(
                    horizontal: IosSpacing.s12,
                    vertical: 6,
                  ),
                  decoration: BoxDecoration(
                    borderRadius: BorderRadius.circular(IosRadius.capsule),
                    color: loading
                        ? p.accent.withValues(alpha: p.isDark ? 0.24 : 0.14)
                        : p.accentSoft,
                    border: Border.all(
                      color: p.accent.withValues(alpha: loading ? 0.55 : 0.22),
                      width: 0.75,
                    ),
                    boxShadow: loading
                        ? [
                            BoxShadow(
                              color: p.accent.withValues(
                                alpha: p.isDark ? 0.24 : 0.16,
                              ),
                              blurRadius: 10,
                              offset: const Offset(0, 2),
                            ),
                          ]
                        : null,
                  ),
                  child: Row(
                    mainAxisSize: MainAxisSize.min,
                    children: [
                      SizedBox(
                        width: 16,
                        height: 16,
                        child: AnimatedRotation(
                          key: spinnerKey,
                          turns: turns,
                          duration: disableAnim
                              ? Duration.zero
                              : const Duration(milliseconds: 600),
                          curve: loading ? Curves.linear : Curves.easeOutCubic,
                          onEnd: () {
                            if (!disableAnim && loading) {
                              onSpinEnd?.call();
                            }
                          },
                          child: loading
                              ? CircularProgressIndicator(
                                  key: progressRingKey,
                                  value: 0.72,
                                  strokeWidth: 2.1,
                                  strokeCap: StrokeCap.round,
                                  color: p.accent,
                                  backgroundColor:
                                      p.accent.withValues(alpha: 0.20),
                                )
                              : Icon(
                                  Icons.refresh_rounded,
                                  size: 16,
                                  color: p.accent,
                                ),
                        ),
                      ),
                      const SizedBox(width: 6),
                      DefaultTextHeightBehavior(
                        textHeightBehavior: const TextHeightBehavior(
                          applyHeightToFirstAscent: false,
                          applyHeightToLastDescent: false,
                          leadingDistribution: TextLeadingDistribution.even,
                        ),
                        child: Text(
                          label,
                          style: IosText.caption1(color: p.accent).copyWith(
                            fontWeight: FontWeight.w600,
                          ),
                        ),
                      ),
                    ],
                  ),
                ),
              ),
            ),
          ),
        ),
      ),
    );
  }
}
