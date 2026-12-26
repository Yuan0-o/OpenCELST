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
class CelstAlertDialog extends StatelessWidget {
  final Widget? title;
  final Widget? content;
  final List<CelstAlertAction> actions;
  final double? maxWidth;
  final bool centered;

  const CelstAlertDialog({
    super.key,
    this.title,
    this.content,
    this.actions = const [],
    this.maxWidth,
    this.centered = true,
  });

  @override
  Widget build(BuildContext context) {
    final p = CelstColors.of(context);
    final desktop = isDesktopLandscape(context);
    final width = maxWidth ?? (desktop ? 340.0 : 300.0);

    return AlertDialog(
      backgroundColor: Colors.transparent,
      surfaceTintColor: Colors.transparent,
      elevation: 0,
      contentPadding: EdgeInsets.zero,
      insetPadding: const EdgeInsets.symmetric(horizontal: 20, vertical: 24),
      content: ConstrainedBox(
        constraints: BoxConstraints(maxWidth: width, minWidth: 260),
        child: GlassSurface(
          material: GlassMaterial.thick,
          shape: CelstShape.squircle(IosRadius.xl),
          child: Column(
            mainAxisSize: MainAxisSize.min,
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              Flexible(
                child: SingleChildScrollView(
                  padding: const EdgeInsets.fromLTRB(20, 20, 20, 16),
                  child: Column(
                    mainAxisSize: MainAxisSize.min,
                    crossAxisAlignment: centered
                        ? CrossAxisAlignment.center
                        : CrossAxisAlignment.stretch,
                    children: [
                      if (title != null)
                        DefaultTextStyle.merge(
                          textAlign: centered ? TextAlign.center : TextAlign.start,
                          style: IosText.headline(color: p.label),
                          child: title!,
                        ),
                      if (title != null && content != null)
                        const SizedBox(height: IosSpacing.s8),
                      if (content != null)
                        DefaultTextStyle.merge(
                          textAlign: centered ? TextAlign.center : TextAlign.start,
                          style: IosText.footnote(color: p.textBody),
                          child: content!,
                        ),
                    ],
                  ),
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
