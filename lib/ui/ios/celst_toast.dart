import 'dart:async';

import 'package:flutter/material.dart';

import '../theme/celst_theme.dart';
import '../theme/ios_tokens.dart';
import '../theme/squircle.dart';
import 'glass_surface.dart';

class _ToastEntry {
  final int id;
  final String message;
  final IconData? icon;
  final Color? accentColor;
  final Duration duration;
  final String? actionLabel;
  final VoidCallback? onAction;
  Timer? timer;

  _ToastEntry({
    required this.id,
    required this.message,
    this.icon,
    this.accentColor,
    required this.duration,
    this.actionLabel,
    this.onAction,
  });
}

/// Global LIFO stacked bottom Liquid Glass toast.
///
/// - A new toast immediately covers the previous one (no sequential queueing wait).
/// - Each toast expires independently on its own timer.
/// - Swiping the topmost toast downward dismisses it and reveals the underlying
///   active toast immediately if it has not yet expired.
class CelstToast {
  static int _nextId = 0;
  static final List<_ToastEntry> _stack = [];
  static OverlayEntry? _overlayEntry;
  static OverlayState? _overlayState;
  static final ValueNotifier<int> _revision = ValueNotifier<int>(0);

  static void show(
    BuildContext context,
    String message, {
    IconData? icon,
    Color? accentColor,
    Duration duration = const Duration(milliseconds: 3500),
    String? actionLabel,
    VoidCallback? onAction,
  }) {
    final text = message.trim();
    if (text.isEmpty) return;

    final overlay = Overlay.maybeOf(context, rootOverlay: true);
    if (overlay == null) {
      ScaffoldMessenger.maybeOf(context)?.showSnackBar(
        SnackBar(
          content: Text(text),
          duration: duration,
          action: (actionLabel != null && onAction != null)
              ? SnackBarAction(label: actionLabel, onPressed: onAction)
              : null,
        ),
      );
      return;
    }

    final entry = _ToastEntry(
      id: ++_nextId,
      message: text,
      icon: icon,
      accentColor: accentColor,
      duration: duration,
      actionLabel: actionLabel,
      onAction: onAction,
    );
    entry.timer = Timer(duration, () => _removeById(entry.id));
    _stack.add(entry);
    _attachOrUpdate(overlay);
  }

  static void hideCurrent([BuildContext? context]) {
    if (_stack.isEmpty) return;
    final top = _stack.removeLast();
    top.timer?.cancel();
    if (_stack.isEmpty) {
      _detach();
    } else {
      _revision.value++;
    }
  }

  static void clearAll() {
    for (final e in _stack) {
      e.timer?.cancel();
    }
    _stack.clear();
    _detach();
  }

  static void _removeById(int id) {
    final idx = _stack.indexWhere((e) => e.id == id);
    if (idx < 0) return;
    final removed = _stack.removeAt(idx);
    removed.timer?.cancel();
    if (_stack.isEmpty) {
      _detach();
    } else {
      _revision.value++;
    }
  }

  static void _attachOrUpdate(OverlayState overlay) {
    if (_overlayEntry != null && _overlayState != overlay) {
      _detach();
    }
    if (_overlayEntry == null) {
      _overlayState = overlay;
      late final OverlayEntry createdEntry;
      createdEntry = OverlayEntry(
        builder: (_) => _CelstToastOverlay(
          revision: _revision,
          stack: _stack,
          onDismissTop: () => hideCurrent(),
          onDisposed: () => _handleOverlayDisposed(createdEntry),
        ),
      );
      _overlayEntry = createdEntry;
      overlay.insert(createdEntry);
    }
    _revision.value++;
  }

  static void _handleOverlayDisposed(OverlayEntry? entry) {
    if (entry != _overlayEntry) return;
    for (final e in _stack) {
      e.timer?.cancel();
    }
    _stack.clear();
    _overlayEntry = null;
    _overlayState = null;
  }

  static void _detach() {
    try {
      _overlayEntry?.remove();
    } catch (_) {}
    _overlayEntry = null;
    _overlayState = null;
  }
}

class _CelstToastOverlay extends StatefulWidget {
  final ValueNotifier<int> revision;
  final List<_ToastEntry> stack;
  final VoidCallback onDismissTop;
  final VoidCallback onDisposed;

  const _CelstToastOverlay({
    required this.revision,
    required this.stack,
    required this.onDismissTop,
    required this.onDisposed,
  });

  @override
  State<_CelstToastOverlay> createState() => _CelstToastOverlayState();
}

class _CelstToastOverlayState extends State<_CelstToastOverlay> {
  double _dragOffsetY = 0;

  @override
  void dispose() {
    widget.onDisposed();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    return ValueListenableBuilder<int>(
      valueListenable: widget.revision,
      builder: (ctx, _, __) {
        if (widget.stack.isEmpty) return const SizedBox.shrink();
        final top = widget.stack.last;
        final hasUnder = widget.stack.length > 1;
        final p = CelstColors.of(ctx);
        final bottomInset = MediaQuery.paddingOf(ctx).bottom;
        final bottomPad = bottomInset + 84.0;

        return Positioned(
          left: IosSpacing.s16,
          right: IosSpacing.s16,
          bottom: bottomPad,
          child: Center(
            child: ConstrainedBox(
              constraints: const BoxConstraints(maxWidth: 460),
              child: Stack(
                clipBehavior: Clip.none,
                alignment: Alignment.bottomCenter,
                children: [
                  if (hasUnder)
                    Positioned(
                      left: 10,
                      right: 10,
                      bottom: -6,
                      child: Opacity(
                        opacity: 0.72,
                        child: GlassSurface(
                          material: GlassMaterial.thin,
                          shape: CelstShape.squircle(IosRadius.lg),
                          padding: const EdgeInsets.symmetric(
                            horizontal: IosSpacing.s16,
                            vertical: IosSpacing.s12,
                          ),
                          child: Text(
                            widget.stack[widget.stack.length - 2].message,
                            maxLines: 1,
                            overflow: TextOverflow.ellipsis,
                            style: IosText.footnote(color: p.secondaryLabel),
                          ),
                        ),
                      ),
                    ),
                  Transform.translate(
                    offset: Offset(0, _dragOffsetY),
                    child: GestureDetector(
                      onVerticalDragUpdate: (d) {
                        if (d.delta.dy > 0 || _dragOffsetY > 0) {
                          setState(() {
                            _dragOffsetY = (_dragOffsetY + d.delta.dy).clamp(0.0, 120.0);
                          });
                        }
                      },
                      onVerticalDragEnd: (d) {
                        final shouldDismiss =
                            _dragOffsetY > 36 || (d.primaryVelocity ?? 0) > 280;
                        setState(() => _dragOffsetY = 0);
                        if (shouldDismiss) {
                          widget.onDismissTop();
                        }
                      },
                      onVerticalDragCancel: () {
                        setState(() => _dragOffsetY = 0);
                      },
                      child: Material(
                        color: Colors.transparent,
                        child: GlassSurface(
                          key: ValueKey('celst-toast-${top.id}'),
                          material: GlassMaterial.thick,
                          shape: CelstShape.squircle(IosRadius.lg),
                          padding: const EdgeInsets.symmetric(
                            horizontal: IosSpacing.s16,
                            vertical: IosSpacing.s12,
                          ),
                          elevated: true,
                          child: Row(
                            mainAxisSize: MainAxisSize.min,
                            children: [
                              if (top.icon != null) ...[
                                Icon(
                                  top.icon,
                                  size: 18,
                                  color: top.accentColor ?? p.accent,
                                ),
                                const SizedBox(width: IosSpacing.s8),
                              ],
                              Flexible(
                                child: Text(
                                  top.message,
                                  maxLines: 3,
                                  overflow: TextOverflow.ellipsis,
                                  style: IosText.subheadline(color: p.label).copyWith(
                                    fontWeight: FontWeight.w500,
                                    height: 1.35,
                                  ),
                                ),
                              ),
                              if (top.actionLabel != null &&
                                  top.actionLabel!.trim().isNotEmpty &&
                                  top.onAction != null) ...[
                                const SizedBox(width: IosSpacing.s12),
                                GestureDetector(
                                  key: ValueKey('celst-toast-action-${top.id}'),
                                  behavior: HitTestBehavior.opaque,
                                  onTap: () {
                                    final cb = top.onAction;
                                    CelstToast._removeById(top.id);
                                    cb?.call();
                                  },
                                  child: ConstrainedBox(
                                    constraints: const BoxConstraints(
                                      minHeight: 44,
                                      minWidth: 44,
                                    ),
                                    child: Center(
                                      widthFactor: 1.0,
                                      heightFactor: 1.0,
                                      child: Container(
                                        padding: const EdgeInsets.symmetric(
                                          horizontal: IosSpacing.s12,
                                          vertical: 5,
                                        ),
                                        decoration: BoxDecoration(
                                          color: p.accentSoft,
                                          borderRadius: BorderRadius.circular(
                                            IosRadius.capsule,
                                          ),
                                          border: Border.all(
                                            color: p.accentBorder,
                                            width: 0.6,
                                          ),
                                        ),
                                        child: Text(
                                          top.actionLabel!.trim(),
                                          style: IosText.subheadline(
                                            color: p.accent,
                                          ).copyWith(
                                            fontWeight: FontWeight.w600,
                                            height: 1.0,
                                          ),
                                        ),
                                      ),
                                    ),
                                  ),
                                ),
                              ],
                              if (hasUnder) ...[
                                const SizedBox(width: IosSpacing.s8),
                                Container(
                                  padding: const EdgeInsets.symmetric(
                                    horizontal: 6,
                                    vertical: 2,
                                  ),
                                  decoration: BoxDecoration(
                                    color: p.accent.withValues(alpha: 0.14),
                                    borderRadius: BorderRadius.circular(999),
                                  ),
                                  child: Text(
                                    '+${widget.stack.length - 1}',
                                    style: IosText.caption2(color: p.accent).copyWith(
                                      fontWeight: FontWeight.w700,
                                      fontFeatures: IosText.tabular,
                                    ),
                                  ),
                                ),
                              ],
                            ],
                          ),
                        ),
                      ),
                    ),
                  ),
                ],
              ),
            ),
          ),
        );
      },
    );
  }
}
