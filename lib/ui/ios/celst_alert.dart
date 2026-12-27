import 'dart:math' as math;

import 'package:flutter/material.dart';

import '../theme/celst_theme.dart';
import '../theme/ios_tokens.dart';
import '../theme/squircle.dart';
import 'glass_surface.dart';

/// Action item rendered inside [CelstAlertDialog]'s iOS hairline-separated action bar.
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

/// Modern iOS frosted-glass alert dialog backed by Flutter's [AlertDialog] so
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
    this.material = GlassMaterial.thick,
    this.scrollable = true,
  });

  @override
  Widget build(BuildContext context) {
    final p = CelstColors.of(context);
    final desktop = isDesktopLandscape(context);
    final screen = MediaQuery.sizeOf(context);
    final preferredWidth = maxWidth ?? (desktop ? 340.0 : 320.0);
    final targetWidth = math.min(
      preferredWidth,
      math.max(260.0, screen.width - 40.0),
    );
    final maxHeight =
        math.max(220.0, screen.height * (scrollable ? 0.78 : 0.88));

    final Widget bodyContent = SingleChildScrollView(
      physics: scrollable ? null : const NeverScrollableScrollPhysics(),
      padding: const EdgeInsets.fromLTRB(20, 20, 20, 16),
      child: Column(
        mainAxisSize: MainAxisSize.min,
        crossAxisAlignment:
            centered ? CrossAxisAlignment.center : CrossAxisAlignment.stretch,
        children: [
          if (title != null)
            DefaultTextStyle.merge(
              textAlign: centered ? TextAlign.center : TextAlign.start,
              style: IosText.headline(color: p.label),
              child: title!,
            ),
          if (title != null && content != null)
            const SizedBox(height: IosSpacing.s12),
          if (content != null)
            DefaultTextStyle.merge(
              textAlign: centered ? TextAlign.center : TextAlign.start,
              style: IosText.footnote(color: p.textBody),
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
                if (actions.isNotEmpty) ...[
                  Divider(height: 0.5, thickness: 0.5, color: p.separator),
                  if (actions.length == 2)
                    IntrinsicHeight(
                      child: Row(
                        children: [
                          Expanded(child: _buildActionButton(p, actions[0])),
                          VerticalDivider(
                            width: 0.5,
                            thickness: 0.5,
                            color: p.separator,
                          ),
                          Expanded(child: _buildActionButton(p, actions[1])),
                        ],
                      ),
                    )
                  else
                    Column(
                      mainAxisSize: MainAxisSize.min,
                      crossAxisAlignment: CrossAxisAlignment.stretch,
                      children: [
                        for (var i = 0; i < actions.length; i++) ...[
                          _buildActionButton(p, actions[i]),
                          if (i < actions.length - 1)
                            Divider(
                              height: 0.5,
                              thickness: 0.5,
                              color: p.separator,
                            ),
                        ],
                      ],
                    ),
                ],
              ],
            ),
          ),
        ),
      ),
    );
  }

  Widget _buildActionButton(CelstPalette p, CelstAlertAction action) {
    final fg = action.isDestructive ? p.red : p.accent;
    return MouseRegion(
      cursor: action.onPressed != null
          ? SystemMouseCursors.click
          : SystemMouseCursors.basic,
      child: InkWell(
        onTap: action.onPressed,
        child: Container(
          constraints: const BoxConstraints(minHeight: IosSpacing.s44),
          alignment: Alignment.center,
          padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 10),
          child: DefaultTextStyle.merge(
            style: IosText.callout(
              color: action.onPressed == null
                  ? fg.withValues(alpha: 0.35)
                  : fg,
            ).copyWith(
              fontWeight:
                  action.isDefault ? FontWeight.w600 : FontWeight.w400,
            ),
            child: action.label,
          ),
        ),
      ),
    );
  }
}
