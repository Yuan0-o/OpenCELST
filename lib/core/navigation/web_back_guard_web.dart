import 'dart:js_interop';

import 'package:web/web.dart' as web;

typedef BackRequestedCallback = void Function();

abstract class WebBackGuardHandle {
  void dispose();
}

/// Manages browser `beforeunload` tab-close protection on Web.
///
/// Browser Back buttons and mobile-browser swipe-back gestures are intentionally
/// NOT intercepted via custom `window.history.pushState` / `popstate` listeners:
/// `MaterialApp` enables Flutter Web's `SingleEntryBrowserHistory`, which keeps
/// `[origin, flutter]` history entries and dispatches `popRoute` -> `PopScope`
/// natively. Pushing a custom entry on top of `{flutter: true}` causes a Back
/// press to land on `{flutter: true}` and trigger `pushRoute("/")` instead of
/// `popRoute`, which covers the active exam screen and suppresses the dialog.
class _NoopWebBackGuardHandle implements WebBackGuardHandle {
  const _NoopWebBackGuardHandle();

  @override
  void dispose() {}
}

class _BrowserWebBackGuardHandle implements WebBackGuardHandle {
  bool _disposed = false;
  JSFunction? _beforeUnloadListener;

  _BrowserWebBackGuardHandle() {
    try {
      _beforeUnloadListener = ((web.Event event) {
        if (_disposed) return;
        event.preventDefault();
        try {
          if (event.isA<web.BeforeUnloadEvent>()) {
            (event as web.BeforeUnloadEvent).returnValue = '';
          }
        } catch (_) {}
      }).toJS;
      web.window.addEventListener('beforeunload', _beforeUnloadListener);
    } catch (_) {}
  }

  @override
  void dispose() {
    if (_disposed) return;
    _disposed = true;
    final unloadListener = _beforeUnloadListener;
    _beforeUnloadListener = null;
    if (unloadListener != null) {
      try {
        web.window.removeEventListener('beforeunload', unloadListener);
      } catch (_) {}
    }
  }
}

WebBackGuardHandle installWebBackGuard({
  required BackRequestedCallback onBackRequested,
  bool confirmBeforeUnload = false,
}) {
  if (!confirmBeforeUnload) {
    return const _NoopWebBackGuardHandle();
  }
  return _BrowserWebBackGuardHandle();
}
