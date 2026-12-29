import 'dart:ui' show AppExitResponse;

import 'package:flutter/gestures.dart';
import 'package:flutter/material.dart';
import 'package:flutter/services.dart';

import '../../core/navigation/web_back_guard.dart';
import '../ios/ios_ui.dart';

/// Displays an iOS frosted-glass confirmation dialog before exiting an active exam back to Home.
/// Returns `true` if the user confirms exiting, `false` otherwise.
Future<bool> showExamExitConfirmDialog(
  BuildContext context, {
  bool isGrading = false,
  ValueChanged<BuildContext?>? onDialogContextChanged,
}) async {
  try {
    final confirmed = await showDialog<bool>(
      context: context,
      barrierDismissible: true,
      builder: (ctx) {
        onDialogContextChanged?.call(ctx);
        return CelstAlertDialog(
          title: Text(isGrading ? '退出评分？' : '退出考试？'),
          content: Text(
            isGrading
                ? '当前正在上传评分，确定要中断并返回首页吗？'
                : '确定要退出当前考试吗？退出后本次考试进度和未提交录音将不会保留，并返回首页。',
          ),
          actions: [
            CelstAlertAction(
              label: Text(isGrading ? '继续等待' : '继续考试'),
              isDefault: true,
              onPressed: () => Navigator.of(ctx).pop(false),
            ),
            CelstAlertAction(
              label: const Text('退出考试'),
              isDestructive: true,
              isDefault: true,
              onPressed: () => Navigator.of(ctx).pop(true),
            ),
          ],
        );
      },
    );
    return confirmed == true;
  } finally {
    onDialogContextChanged?.call(null);
  }
}

/// Displays a non-dismissible iOS frosted-glass dialog after returning to an
/// exam that was automatically paused when switching apps or browser tabs.
/// Returns `true` to continue the exam, or `false` to exit back to Home.
Future<bool> showExamResumeAfterPauseDialog(
  BuildContext context, {
  ValueChanged<BuildContext?>? onDialogContextChanged,
}) async {
  try {
    final shouldContinue = await showDialog<bool>(
      context: context,
      barrierDismissible: false,
      builder: (ctx) {
        onDialogContextChanged?.call(ctx);
        return PopScope<Object?>(
          canPop: false,
          child: CelstAlertDialog(
            title: const Text('考试已暂停'),
            content: const Text(
              '检测到您切换了应用或页面，考试已自动暂停。是否继续当前考试？退出后本次考试进度和未提交录音将不会保留。',
            ),
            actions: [
              CelstAlertAction(
                label: const Text('退出考试'),
                isDestructive: true,
                onPressed: () => Navigator.of(ctx).pop(false),
              ),
              CelstAlertAction(
                label: const Text('继续考试'),
                isDefault: true,
                onPressed: () => Navigator.of(ctx).pop(true),
              ),
            ],
          ),
        );
      },
    );
    return shouldContinue != false;
  } finally {
    onDialogContextChanged?.call(null);
  }
}

/// Cross-platform back navigation / gesture / shortcut / window-exit guard.
///
/// Intercepts:
/// - Android system back button & predictive back gesture (`PopScope`)
/// - Web browser back button & mobile browser swipe-back (`PopScope` via
///   Flutter Web's `SingleEntryBrowserHistory`) + optional `beforeunload`
///   tab-close prompt
/// - iOS / touch left-edge swipe-back gesture (`GestureDetector`)
/// - Desktop / Web keyboard back shortcuts (`Esc`, `GoBack`, `BrowserBack`,
///   `Alt+Left`, `Cmd+Left`, `Cmd+[`) and mouse back button (`kBackMouseButton`)
/// - Desktop window close request (`AppLifecycleListener.onExitRequested`)
class BackNavigationGuard extends StatefulWidget {
  final Widget child;
  final VoidCallback onBackRequested;
  final bool enabled;
  final bool enableEdgeSwipe;
  final bool enableKeyboardShortcuts;
  final bool enableWebHistoryGuard;
  final bool enableWebBeforeUnload;
  final Future<bool> Function()? onConfirmAppExit;

  const BackNavigationGuard({
    super.key,
    required this.child,
    required this.onBackRequested,
    this.enabled = true,
    this.enableEdgeSwipe = true,
    this.enableKeyboardShortcuts = true,
    this.enableWebHistoryGuard = true,
    this.enableWebBeforeUnload = false,
    this.onConfirmAppExit,
  });

  @override
  State<BackNavigationGuard> createState() => _BackNavigationGuardState();
}

class _BackNavigationGuardState extends State<BackNavigationGuard> {
  bool _keyboardRegistered = false;
  WebBackGuardHandle? _webGuard;
  AppLifecycleListener? _lifecycleListener;

  double _edgeDragDx = 0.0;
  bool _edgeDragTriggered = false;

  @override
  void initState() {
    super.initState();
    _syncHandlers();
  }

  @override
  void didUpdateWidget(covariant BackNavigationGuard oldWidget) {
    super.didUpdateWidget(oldWidget);
    final webChanged =
        oldWidget.enabled != widget.enabled ||
        oldWidget.enableWebHistoryGuard != widget.enableWebHistoryGuard ||
        oldWidget.enableWebBeforeUnload != widget.enableWebBeforeUnload;
    if (webChanged) {
      _webGuard?.dispose();
      _webGuard = null;
    }
    _syncHandlers();
  }

  @override
  void dispose() {
    if (_keyboardRegistered) {
      HardwareKeyboard.instance.removeHandler(_handleKeyEvent);
      _keyboardRegistered = false;
    }
    _webGuard?.dispose();
    _webGuard = null;
    _lifecycleListener?.dispose();
    _lifecycleListener = null;
    super.dispose();
  }

  void _syncHandlers() {
    final wantKeyboard = widget.enabled && widget.enableKeyboardShortcuts;
    if (wantKeyboard && !_keyboardRegistered) {
      HardwareKeyboard.instance.addHandler(_handleKeyEvent);
      _keyboardRegistered = true;
    } else if (!wantKeyboard && _keyboardRegistered) {
      HardwareKeyboard.instance.removeHandler(_handleKeyEvent);
      _keyboardRegistered = false;
    }

    final wantWeb =
        widget.enabled &&
        widget.enableWebHistoryGuard &&
        widget.enableWebBeforeUnload;
    if (wantWeb && _webGuard == null) {
      _webGuard = installWebBackGuard(
        onBackRequested: _triggerBackIfCurrent,
        confirmBeforeUnload: true,
      );
    } else if (!wantWeb && _webGuard != null) {
      _webGuard?.dispose();
      _webGuard = null;
    }

    final wantLifecycle = widget.enabled && widget.onConfirmAppExit != null;
    if (wantLifecycle && _lifecycleListener == null) {
      _lifecycleListener = AppLifecycleListener(
        onExitRequested: _handleAppExitRequested,
      );
    } else if (!wantLifecycle && _lifecycleListener != null) {
      _lifecycleListener?.dispose();
      _lifecycleListener = null;
    }
  }

  bool _isCurrentRoute() {
    if (!mounted || !widget.enabled) return false;
    return ModalRoute.of(context)?.isCurrent ?? true;
  }

  void _triggerBackIfCurrent() {
    if (!_isCurrentRoute()) return;
    widget.onBackRequested();
  }

  bool _handleKeyEvent(KeyEvent event) {
    if (event is! KeyDownEvent) return false;
    if (!_isCurrentRoute()) return false;

    final key = event.logicalKey;
    final kb = HardwareKeyboard.instance;
    final isBackKey =
        key == LogicalKeyboardKey.goBack ||
        key == LogicalKeyboardKey.browserBack ||
        key == LogicalKeyboardKey.escape ||
        (kb.isAltPressed && key == LogicalKeyboardKey.arrowLeft) ||
        (kb.isMetaPressed &&
            (key == LogicalKeyboardKey.arrowLeft ||
                key == LogicalKeyboardKey.bracketLeft));

    if (!isBackKey) return false;
    widget.onBackRequested();
    return true;
  }

  Future<AppExitResponse> _handleAppExitRequested() async {
    final cb = widget.onConfirmAppExit;
    if (!mounted || !widget.enabled || cb == null) {
      return AppExitResponse.exit;
    }
    final allow = await cb();
    return allow ? AppExitResponse.exit : AppExitResponse.cancel;
  }

  void _handlePointerDown(PointerDownEvent event) {
    if (!widget.enabled) return;
    if (event.kind == PointerDeviceKind.mouse &&
        (event.buttons & kBackMouseButton) != 0 &&
        _isCurrentRoute()) {
      widget.onBackRequested();
    }
  }

  void _onEdgeDragStart(DragStartDetails _) {
    _edgeDragDx = 0.0;
    _edgeDragTriggered = false;
  }

  void _onEdgeDragUpdate(DragUpdateDetails details) {
    if (_edgeDragTriggered || !_isCurrentRoute()) return;
    _edgeDragDx += details.delta.dx;
    if (_edgeDragDx >= 56.0) {
      _edgeDragTriggered = true;
      widget.onBackRequested();
    }
  }

  void _onEdgeDragEnd(DragEndDetails details) {
    final velocity = details.primaryVelocity ?? 0.0;
    if (!_edgeDragTriggered &&
        _isCurrentRoute() &&
        velocity >= 320.0 &&
        _edgeDragDx >= 20.0) {
      _edgeDragTriggered = true;
      widget.onBackRequested();
    }
    _edgeDragDx = 0.0;
    _edgeDragTriggered = false;
  }

  void _onEdgeDragCancel() {
    _edgeDragDx = 0.0;
    _edgeDragTriggered = false;
  }

  @override
  Widget build(BuildContext context) {
    final topBarOffset = MediaQuery.paddingOf(context).top + 56.0;
    final guardedChild = (widget.enabled && widget.enableEdgeSwipe)
        ? Stack(
            fit: StackFit.passthrough,
            children: [
              widget.child,
              Positioned(
                left: 0,
                top: topBarOffset,
                bottom: 0,
                width: 24,
                child: GestureDetector(
                  behavior: HitTestBehavior.translucent,
                  excludeFromSemantics: true,
                  onHorizontalDragStart: _onEdgeDragStart,
                  onHorizontalDragUpdate: _onEdgeDragUpdate,
                  onHorizontalDragEnd: _onEdgeDragEnd,
                  onHorizontalDragCancel: _onEdgeDragCancel,
                ),
              ),
            ],
          )
        : widget.child;

    return PopScope<Object?>(
      canPop: !widget.enabled,
      onPopInvokedWithResult: (didPop, _) {
        if (didPop || !widget.enabled) return;
        widget.onBackRequested();
      },
      child: Listener(
        behavior: HitTestBehavior.translucent,
        onPointerDown: _handlePointerDown,
        child: guardedChild,
      ),
    );
  }
}
