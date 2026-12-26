import 'package:flutter/material.dart';

import '../theme/celst_theme.dart';
import '../theme/ios_tokens.dart';
import 'glass_surface.dart';

/// Displays an iOS thick frosted-glass bottom sheet with a top grabber handle.
Future<T?> showCelstSheet<T>({
  required BuildContext context,
  required WidgetBuilder builder,
  bool isScrollControlled = false,
  bool showGrabber = true,
}) {
  return showModalBottomSheet<T>(
    context: context,
    useSafeArea: true,
    isScrollControlled: isScrollControlled,
    backgroundColor: Colors.transparent,
    barrierColor: Colors.black.withValues(alpha: 0.25),
    elevation: 0,
    builder: (ctx) {
      final p = CelstColors.of(ctx);
      return GlassSurface(
        material: GlassMaterial.thick,
        shape: const RoundedRectangleBorder(
          borderRadius: BorderRadius.vertical(
            top: Radius.circular(IosRadius.xl),
          ),
        ),
        child: SafeArea(
          top: false,
          child: Column(
            mainAxisSize: MainAxisSize.min,
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              if (showGrabber) ...[
                const SizedBox(height: IosSpacing.s8),
                Center(
                  child: Container(
                    width: 36,
                    height: 5,
                    decoration: BoxDecoration(
                      color: p.tertiaryLabel,
                      borderRadius: BorderRadius.circular(IosRadius.capsule),
                    ),
                  ),
                ),
                const SizedBox(height: IosSpacing.s8),
              ],
              builder(ctx),
            ],
          ),
        ),
      );
    },
  );
}
