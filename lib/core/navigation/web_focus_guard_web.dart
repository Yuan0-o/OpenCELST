import 'dart:js_interop';

import 'package:web/web.dart' as web;

typedef FocusLostCallback = void Function();
typedef FocusRegainedCallback = void Function();

abstract class WebFocusGuardHandle {
  void dispose();
}

bool isWebDocumentHidden() {
  try {
    return web.document.hidden || web.document.visibilityState != 'visible';
  } catch (_) {
    return false;
  }
}

bool isWebFocusInsideIframe() {
  try {
    if (isWebDocumentHidden()) {
      return false;
    }
    return web.document.activeElement?.tagName.toUpperCase() == 'IFRAME';
  } catch (_) {
    return false;
  }
}

bool isWebDocumentHiddenOrUnfocused() {
  try {
    if (isWebDocumentHidden()) {
      return true;
    }
    return !web.document.hasFocus() && !isWebFocusInsideIframe();
  } catch (_) {
    return false;
  }
}

class _BrowserWebFocusGuardHandle implements WebFocusGuardHandle {
  final FocusLostCallback _onFocusLost;
  final FocusRegainedCallback _onFocusRegained;
  final FocusLostCallback? _onTransientFocusLost;

  bool _disposed = false;
  JSFunction? _visibilityListener;
  JSFunction? _blurListener;
  JSFunction? _focusListener;
  JSFunction? _pageHideListener;
  JSFunction? _pageShowListener;
  JSFunction? _freezeListener;
  JSFunction? _resumeListener;
  JSFunction? _pointerDownListener;
  JSFunction? _touchStartListener;

  _BrowserWebFocusGuardHandle({
    required FocusLostCallback onFocusLost,
    required FocusRegainedCallback onFocusRegained,
    FocusLostCallback? onTransientFocusLost,
  })  : _onFocusLost = onFocusLost,
        _onFocusRegained = onFocusRegained,
        _onTransientFocusLost = onTransientFocusLost {
    try {
      _visibilityListener = ((web.Event _) {
        if (_disposed) return;
        try {
          if (isWebDocumentHidden()) {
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
        if (isWebFocusInsideIframe()) return;
        // Window blur with the document still visible is transient focus
        // loss (closing a desktop ad/notification popup, clicking another
        // window briefly), not backgrounding. A hidden document is real
        // backgrounding and also fires visibilitychange.
        if (isWebDocumentHidden()) {
          _onFocusLost();
        } else {
          (_onTransientFocusLost ?? _onFocusLost)();
        }
      }).toJS;
      web.window.addEventListener('blur', _blurListener);
    } catch (_) {}

    try {
      _focusListener = ((web.Event _) {
        if (_disposed) return;
        try {
          if (!isWebDocumentHidden()) {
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
          if (!isWebDocumentHidden()) {
            _onFocusRegained();
          }
        } catch (_) {}
      }).toJS;
      web.window.addEventListener('pageshow', _pageShowListener);
    } catch (_) {}

    try {
      _freezeListener = ((web.Event _) {
        if (_disposed) return;
        _onFocusLost();
      }).toJS;
      web.document.addEventListener('freeze', _freezeListener);
    } catch (_) {}

    try {
      _resumeListener = ((web.Event _) {
        if (_disposed) return;
        try {
          if (!isWebDocumentHidden()) {
            _onFocusRegained();
          }
        } catch (_) {}
      }).toJS;
      web.document.addEventListener('resume', _resumeListener);
    } catch (_) {}

    final recoveryOpts =
        web.AddEventListenerOptions(capture: true, passive: true);
    try {
      _pointerDownListener = ((web.Event _) {
        if (_disposed) return;
        if (!isWebDocumentHidden()) {
          _onFocusRegained();
        }
      }).toJS;
      web.document.addEventListener(
        'pointerdown',
        _pointerDownListener,
        recoveryOpts,
      );
    } catch (_) {}

    try {
      _touchStartListener = ((web.Event _) {
        if (_disposed) return;
        if (!isWebDocumentHidden()) {
          _onFocusRegained();
        }
      }).toJS;
      web.document.addEventListener(
        'touchstart',
        _touchStartListener,
        recoveryOpts,
      );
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

    final freeze = _freezeListener;
    _freezeListener = null;
    if (freeze != null) {
      try {
        web.document.removeEventListener('freeze', freeze);
      } catch (_) {}
    }

    final resume = _resumeListener;
    _resumeListener = null;
    if (resume != null) {
      try {
        web.document.removeEventListener('resume', resume);
      } catch (_) {}
    }

    final recoveryOpts =
        web.EventListenerOptions(capture: true);
    final pointerDown = _pointerDownListener;
    _pointerDownListener = null;
    if (pointerDown != null) {
      try {
        web.document.removeEventListener(
          'pointerdown',
          pointerDown,
          recoveryOpts,
        );
      } catch (_) {}
    }

    final touchStart = _touchStartListener;
    _touchStartListener = null;
    if (touchStart != null) {
      try {
        web.document.removeEventListener(
          'touchstart',
          touchStart,
          recoveryOpts,
        );
      } catch (_) {}
    }
  }
}

/// [onFocusLost] fires for real backgrounding (document hidden, pagehide,
/// freeze). [onTransientFocusLost], when provided, receives mere window
/// blur while the document stays visible so callers can apply a grace
/// period instead of treating it as backgrounding. Without it, blur falls
/// back to [onFocusLost] for backwards compatibility.
WebFocusGuardHandle installWebFocusGuard({
  required FocusLostCallback onFocusLost,
  required FocusRegainedCallback onFocusRegained,
  FocusLostCallback? onTransientFocusLost,
}) {
  return _BrowserWebFocusGuardHandle(
    onFocusLost: onFocusLost,
    onFocusRegained: onFocusRegained,
    onTransientFocusLost: onTransientFocusLost,
  );
}
