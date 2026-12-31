typedef FocusLostCallback = void Function();
typedef FocusRegainedCallback = void Function();

abstract class WebFocusGuardHandle {
  void dispose();
}

class _NoopWebFocusGuardHandle implements WebFocusGuardHandle {
  const _NoopWebFocusGuardHandle();

  @override
  void dispose() {}
}

/// [onFocusLost] fires for real backgrounding (document hidden, pagehide,
/// freeze). [onTransientFocusLost], when provided, receives mere window
/// blur (e.g. closing a desktop ad/notification popup steals focus while
/// the document stays visible) so callers can apply a grace period instead
/// of treating it as backgrounding. Without it, blur falls back to
/// [onFocusLost] for backwards compatibility.
WebFocusGuardHandle installWebFocusGuard({
  required FocusLostCallback onFocusLost,
  required FocusRegainedCallback onFocusRegained,
  FocusLostCallback? onTransientFocusLost,
}) {
  return const _NoopWebFocusGuardHandle();
}

bool isWebFocusInsideIframe() => false;

bool isWebDocumentHidden() => false;

bool isWebDocumentHiddenOrUnfocused() => false;
