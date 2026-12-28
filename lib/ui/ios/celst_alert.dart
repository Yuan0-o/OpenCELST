import 'dart:math' as math;

import 'package:flutter/material.dart';

import '../theme/celst_theme.dart';
import '../theme/ios_tokens.dart';
import '../theme/squircle.dart';
import 'glass_button.dart';
import 'glass_surface.dart';

/// Shared modern iOS frosted-glass [InputDecoration] for dialogs & forms.
InputDecoration celstGlassInputDecoration(
  CelstPalette p, {
  String? labelText,
  String? hintText,
  String? counterText,
  Widget? prefixIcon,
  Widget? suffixIcon,
}) {
  final borderSide = BorderSide(
    color: p.isDark ? const Color(0x28FFFFFF) : const Color(0x223C3C43),
    width: 0.8,
  );
  return InputDecoration(
    labelText: labelText,
    hintText: hintText,
    counterText: counterText,
    prefixIcon: prefixIcon,
    suffixIcon: suffixIcon,
    filled: true,
    fillColor: p.isDark
        ? Colors.white.withValues(alpha: 0.08)
        : Colors.white.withValues(alpha: 0.65),
    labelStyle: IosText.footnote(color: p.secondaryLabel),
    hintStyle: IosText.subheadline(color: p.tertiaryLabel),
    contentPadding: const EdgeInsets.symmetric(horizontal: 14, vertical: 12),
    border: OutlineInputBorder(
      borderRadius: BorderRadius.circular(IosRadius.sm),
      borderSide: borderSide,
    ),
    enabledBorder: OutlineInputBorder(
      borderRadius: BorderRadius.circular(IosRadius.sm),
      borderSide: borderSide,
    ),
    focusedBorder: OutlineInputBorder(
      borderRadius: BorderRadius.circular(IosRadius.sm),
      borderSide: BorderSide(color: p.accent, width: 1.4),
    ),
    disabledBorder: OutlineInputBorder(
      borderRadius: BorderRadius.circular(IosRadius.sm),
      borderSide: BorderSide(color: p.borderSubtle, width: 0.6),
    ),
  );
}

/// Action item rendered inside [CelstAlertDialog]'s iOS Liquid Glass pill action bar.
class CelstAlertAction {
  final Widget label;
  final VoidCallback? onPressed;
  final bool isDefault;
  final bool isDestructive;

  const CelstAlertAction({
    required this.label,
    required this.onPressed,
    this.isDefault = false,
    this.isDestructive = false,
  });
}

/// Modern iOS 26 Liquid Glass alert dialog backed by Flutter's [AlertDialog] so
/// existing `find.byType(AlertDialog)` widget tests continue to pass unchanged.
///
/// Uses a tight width constraint (`min(maxWidth, screenWidth - 40)`) so dialog
/// width never jumps when dynamic content changes (e.g. difficulty selection).
class CelstAlertDialog extends StatelessWidget {
  final Widget? title;
  final Widget? content;
  final List<CelstAlertAction> actions;
  final double? maxWidth;
  final bool centered;
  final GlassMaterial material;
  final bool scrollable;

  const CelstAlertDialog({
    super.key,
    this.title,
    this.content,
    this.actions = const [],
    this.maxWidth,
    this.centered = true,
    this.material = GlassMaterial.modal,
    this.scrollable = true,
  });

  @override
  Widget build(BuildContext context) {
    final p = CelstColors.of(context);
    final desktop = isDesktopLandscape(context);
    final screen = MediaQuery.sizeOf(context);
    final preferredWidth = maxWidth ?? (desktop ? 360.0 : 332.0);
    final targetWidth = math.min(
      preferredWidth,
      math.max(268.0, screen.width - 40.0),
    );
    final maxHeight =
        math.max(220.0, screen.height * (scrollable ? 0.80 : 0.88));

    final Widget bodyContent = SingleChildScrollView(
      physics: scrollable ? null : const NeverScrollableScrollPhysics(),
      padding: EdgeInsets.fromLTRB(
        22,
        22,
        22,
        actions.isEmpty ? 22 : 16,
      ),
      child: Column(
        mainAxisSize: MainAxisSize.min,
        crossAxisAlignment:
            centered ? CrossAxisAlignment.center : CrossAxisAlignment.stretch,
        children: [
          if (title != null)
            DefaultTextStyle.merge(
              textAlign: centered ? TextAlign.center : TextAlign.start,
              style: IosText.headline(color: p.label).copyWith(
                fontSize: 18,
                fontWeight: FontWeight.w700,
              ),
              child: title!,
            ),
          if (title != null && content != null)
            const SizedBox(height: IosSpacing.s12),
          if (content != null)
            DefaultTextStyle.merge(
              textAlign: centered ? TextAlign.center : TextAlign.start,
              style: IosText.footnote(color: p.textBody).copyWith(height: 1.45),
              child: content!,
            ),
        ],
      ),
    );

    return AlertDialog(
      backgroundColor: Colors.transparent,
      surfaceTintColor: Colors.transparent,
      elevation: 0,
      contentPadding: EdgeInsets.zero,
      insetPadding: const EdgeInsets.symmetric(horizontal: 20, vertical: 24),
      content: SizedBox(
        width: targetWidth,
        child: ConstrainedBox(
          constraints: BoxConstraints(maxHeight: maxHeight),
          child: GlassSurface(
            material: material,
            shape: CelstShape.squircle(IosRadius.xl),
            sheen: true,
            elevated: true,
            child: Column(
              mainAxisSize: MainAxisSize.min,
              crossAxisAlignment: CrossAxisAlignment.stretch,
              children: [
                Flexible(
                  child: scrollable
                      ? bodyContent
                      : ScrollConfiguration(
                          behavior: ScrollConfiguration.of(context)
                              .copyWith(scrollbars: false),
                          child: bodyContent,
                        ),
                ),
                if (actions.isNotEmpty)
                  Padding(
                    padding: const EdgeInsets.fromLTRB(16, 4, 16, 16),
                    child: actions.length == 2
                        ? Row(
                            children: [
                              Expanded(child: _buildPillAction(p, actions[0])),
                              const SizedBox(width: 10),
                              Expanded(child: _buildPillAction(p, actions[1])),
                            ],
                          )
                        : Column(
                            mainAxisSize: MainAxisSize.min,
                            crossAxisAlignment: CrossAxisAlignment.stretch,
                            children: [
                              for (var i = 0; i < actions.length; i++) ...[
                                _buildPillAction(p, actions[i]),
                                if (i < actions.length - 1)
                                  const SizedBox(height: 8),
                              ],
                            ],
                          ),
                  ),
              ],
            ),
          ),
        ),
      ),
    );
  }

  Widget _buildPillAction(CelstPalette p, CelstAlertAction action) {
    final enabled = action.onPressed != null;
    final isPrimaryFill = action.isDefault && !action.isDestructive;
    final isDangerFill = action.isDefault && action.isDestructive;
    final isDangerTint = !action.isDefault && action.isDestructive;

    final Color fg;
    final Decoration decoration;
    final List<BoxShadow>? shadows;

    if (isPrimaryFill || isDangerFill) {
      final base = isDangerFill ? p.red : p.accent;
      final top = Color.lerp(base, Colors.white, 0.16) ?? base;
      fg = Colors.white;
      shadows = enabled
          ? [
              BoxShadow(
                color: base.withValues(alpha: p.isDark ? 0.42 : 0.30),
                blurRadius: 14,
                offset: const Offset(0, 6),
              ),
            ]
          : null;
      decoration = ShapeDecoration(
        shape: const StadiumBorder(),
        gradient: LinearGradient(
          begin: Alignment.topCenter,
          end: Alignment.bottomCenter,
          colors: [top, base],
        ),
        shadows: shadows,
      );
    } else if (isDangerTint) {
      fg = p.red;
      decoration = ShapeDecoration(
        color: p.red.withValues(alpha: p.isDark ? 0.18 : 0.11),
        shape: StadiumBorder(
          side: BorderSide(
            color: p.red.withValues(alpha: p.isDark ? 0.36 : 0.24),
            width: 0.75,
          ),
        ),
      );
    } else {
      fg = p.label;
      decoration = ShapeDecoration(
        color: p.isDark
            ? Colors.white.withValues(alpha: 0.11)
            : const Color(0x1F787880),
        shape: StadiumBorder(
          side: BorderSide(
            color: p.isDark
                ? Colors.white.withValues(alpha: 0.16)
                : Colors.white.withValues(alpha: 0.75),
            width: 0.75,
          ),
        ),
      );
    }

    return PressableScale(
      enabled: enabled,
      child: Opacity(
        opacity: enabled ? 1.0 : 0.42,
        child: Material(
          color: Colors.transparent,
          shape: const StadiumBorder(),
          clipBehavior: Clip.antiAlias,
          child: Ink(
            decoration: decoration,
            child: InkWell(
              customBorder: const StadiumBorder(),
              onTap: action.onPressed,
              splashFactory: NoSplash.splashFactory,
              highlightColor: Colors.transparent,
              hoverColor: isPrimaryFill || isDangerFill
                  ? Colors.white.withValues(alpha: 0.10)
                  : p.fill.withValues(alpha: 0.30),
              child: SizedBox(
                height: IosSpacing.s44,
                child: Stack(
                  alignment: Alignment.center,
                  children: [
                    if (isPrimaryFill || isDangerFill)
                      Positioned(
                        top: 0,
                        left: 12,
                        right: 12,
                        height: 16,
                        child: IgnorePointer(
                          child: DecoratedBox(
                            decoration: ShapeDecoration(
                              shape: const StadiumBorder(),
                              gradient: LinearGradient(
                                begin: Alignment.topCenter,
                                end: Alignment.bottomCenter,
                                colors: [
                                  Colors.white.withValues(alpha: 0.34),
                                  Colors.white.withValues(alpha: 0.0),
                                ],
                              ),
                            ),
                          ),
                        ),
                      ),
                    Padding(
                      padding: const EdgeInsets.symmetric(horizontal: 14),
                      child: Center(
                        child: DefaultTextHeightBehavior(
                          textHeightBehavior: const TextHeightBehavior(
                            applyHeightToFirstAscent: false,
                            applyHeightToLastDescent: false,
                            leadingDistribution: TextLeadingDistribution.even,
                          ),
                          child: Transform.translate(
                            offset: const Offset(0, -0.7),
                            child: DefaultTextStyle.merge(
                              textAlign: TextAlign.center,
                              maxLines: 1,
                              overflow: TextOverflow.ellipsis,
                              style: IosText.subheadline(color: fg).copyWith(
                                fontWeight: (isPrimaryFill ||
                                        isDangerFill ||
                                        isDangerTint)
                                    ? FontWeight.w600
                                    : FontWeight.w500,
                                height: 1.0,
                                leadingDistribution:
                                    TextLeadingDistribution.even,
                              ),
                              child: action.label,
                            ),
                          ),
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
    );
  }
}
