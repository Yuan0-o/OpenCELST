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

WebFocusGuardHandle installWebFocusGuard({
  required FocusLostCallback onFocusLost,
  required FocusRegainedCallback onFocusRegained,
}) {
  return const _NoopWebFocusGuardHandle();
}

bool isWebFocusInsideIframe() => false;

bool isWebDocumentHidden() => false;

bool isWebDocumentHiddenOrUnfocused() => false;
