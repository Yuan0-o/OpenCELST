import 'dart:js_interop';

import 'package:web/web.dart' as web;

typedef BackRequestedCallback = void Function();

abstract class WebBackGuardHandle {
  void dispose();
}

const String _kGuardStateMarker = 'opencelst_back_guard';

bool _isGuardState() {
  final state = web.window.history.state;
  return state != null &&
      state.isA<JSString>() &&
      (state as JSString).toDart == _kGuardStateMarker;
}

void _pushGuardState() {
  web.window.history.pushState(
    _kGuardStateMarker.toJS,
    '',
    web.window.location.href,
  );
}

class _BrowserWebBackGuardHandle implements WebBackGuardHandle {
  final BackRequestedCallback _onBackRequested;
  final bool _confirmBeforeUnload;
  bool _disposed = false;
  JSFunction? _popStateListener;
  JSFunction? _beforeUnloadListener;

  _BrowserWebBackGuardHandle({
    required BackRequestedCallback onBackRequested,
    required bool confirmBeforeUnload,
  })  : _onBackRequested = onBackRequested,
        _confirmBeforeUnload = confirmBeforeUnload {
    try {
      if (!_isGuardState()) {
        _pushGuardState();
      }
      _popStateListener = ((web.Event _) {
        if (_disposed) return;
        try {
          if (!_isGuardState()) {
            _pushGuardState();
          }
        } catch (_) {}
        _onBackRequested();
      }).toJS;
      web.window.addEventListener('popstate', _popStateListener);
    } catch (_) {}

    if (_confirmBeforeUnload) {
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
  }

  @override
  void dispose() {
    if (_disposed) return;
    _disposed = true;
    final popListener = _popStateListener;
    _popStateListener = null;
    if (popListener != null) {
      try {
        web.window.removeEventListener('popstate', popListener);
      } catch (_) {}
    }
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
  return _BrowserWebBackGuardHandle(
    onBackRequested: onBackRequested,
    confirmBeforeUnload: confirmBeforeUnload,
  );
}
