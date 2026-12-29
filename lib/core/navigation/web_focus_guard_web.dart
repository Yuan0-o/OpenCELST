import 'dart:js_interop';

import 'package:web/web.dart' as web;

typedef FocusLostCallback = void Function();
typedef FocusRegainedCallback = void Function();

abstract class WebFocusGuardHandle {
  void dispose();
}

bool isWebFocusInsideIframe() {
  try {
    if (web.document.hidden || web.document.visibilityState != 'visible') {
      return false;
    }
    return web.document.activeElement?.tagName.toUpperCase() == 'IFRAME';
  } catch (_) {
    return false;
  }
}

class _BrowserWebFocusGuardHandle implements WebFocusGuardHandle {
  final FocusLostCallback _onFocusLost;
  final FocusRegainedCallback _onFocusRegained;

  bool _disposed = false;
  JSFunction? _visibilityListener;
  JSFunction? _blurListener;
  JSFunction? _focusListener;
  JSFunction? _pageHideListener;
  JSFunction? _pageShowListener;

  _BrowserWebFocusGuardHandle({
    required FocusLostCallback onFocusLost,
    required FocusRegainedCallback onFocusRegained,
  })  : _onFocusLost = onFocusLost,
        _onFocusRegained = onFocusRegained {
    try {
      _visibilityListener = ((web.Event _) {
        if (_disposed) return;
        try {
          if (web.document.hidden || web.document.visibilityState != 'visible') {
            _onFocusLost();
          } else {
            _onFocusRegained();
          }
        } catch (_) {}
      }).toJS;
      web.document.addEventListener('visibilitychange', _visibilityListener);
    } catch (_) {}

    try {
      _blurListener = ((web.Event _) {
        if (_disposed) return;
        if (!isWebFocusInsideIframe()) {
          _onFocusLost();
        }
      }).toJS;
      web.window.addEventListener('blur', _blurListener);
    } catch (_) {}

    try {
      _focusListener = ((web.Event _) {
        if (_disposed) return;
        try {
          if (!web.document.hidden &&
              web.document.visibilityState == 'visible') {
            _onFocusRegained();
          }
        } catch (_) {}
      }).toJS;
      web.window.addEventListener('focus', _focusListener);
    } catch (_) {}

    try {
      _pageHideListener = ((web.Event _) {
        if (_disposed) return;
        _onFocusLost();
      }).toJS;
      web.window.addEventListener('pagehide', _pageHideListener);
    } catch (_) {}

    try {
      _pageShowListener = ((web.Event _) {
        if (_disposed) return;
        try {
          if (!web.document.hidden &&
              web.document.visibilityState == 'visible') {
            _onFocusRegained();
          }
        } catch (_) {}
      }).toJS;
      web.window.addEventListener('pageshow', _pageShowListener);
    } catch (_) {}
  }

  @override
  void dispose() {
    if (_disposed) return;
    _disposed = true;

    final vis = _visibilityListener;
    _visibilityListener = null;
    if (vis != null) {
      try {
        web.document.removeEventListener('visibilitychange', vis);
      } catch (_) {}
    }

    final blur = _blurListener;
    _blurListener = null;
    if (blur != null) {
      try {
        web.window.removeEventListener('blur', blur);
      } catch (_) {}
    }

    final focus = _focusListener;
    _focusListener = null;
    if (focus != null) {
      try {
        web.window.removeEventListener('focus', focus);
      } catch (_) {}
    }

    final pageHide = _pageHideListener;
    _pageHideListener = null;
    if (pageHide != null) {
      try {
        web.window.removeEventListener('pagehide', pageHide);
      } catch (_) {}
    }

    final pageShow = _pageShowListener;
    _pageShowListener = null;
    if (pageShow != null) {
      try {
        web.window.removeEventListener('pageshow', pageShow);
      } catch (_) {}
    }
  }
}

WebFocusGuardHandle installWebFocusGuard({
  required FocusLostCallback onFocusLost,
  required FocusRegainedCallback onFocusRegained,
}) {
  return _BrowserWebFocusGuardHandle(
    onFocusLost: onFocusLost,
    onFocusRegained: onFocusRegained,
  );
}
