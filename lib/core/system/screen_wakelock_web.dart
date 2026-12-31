import 'dart:async';
import 'dart:js_interop';

import 'package:web/web.dart' as web;

extension type _JsWakeLockSentinel(JSObject _) implements JSObject {
  external bool get released;
  external JSPromise<JSAny?> release();
  external void addEventListener(JSString type, JSFunction listener);
  external void removeEventListener(JSString type, JSFunction listener);
}

extension type _JsWakeLock(JSObject _) implements JSObject {
  external JSPromise<_JsWakeLockSentinel> request(JSString type);
}

extension _JsNavigatorWakeLock on web.Navigator {
  @JS('wakeLock')
  external _JsWakeLock? get ocWakeLock;
}

/// Web Screen Wake Lock API implementation with visibilitychange, release & gesture recovery.
class ScreenWakelock {
  const ScreenWakelock._();

  static int _refCount = 0;
  static _JsWakeLockSentinel? _sentinel;
  static JSFunction? _sentinelReleaseHandler;
  static bool _requestInFlight = false;
  static bool _listenersAttached = false;
  static JSFunction? _visibilityHandler;
  static JSFunction? _pointerHandler;

  static int get activeCount => _refCount;

  static Future<void> acquire() async {
    _refCount += 1;
    _attachListeners();
    await setEnabled(true);
  }

  static Future<void> release() async {
    if (_refCount <= 0) {
      _refCount = 0;
      return;
    }
    _refCount -= 1;
    if (_refCount == 0) {
      _detachListeners();
      await setEnabled(false);
    }
  }

  static Future<void> reassert() async {
    if (_refCount > 0) {
      await _requestSentinel();
    }
  }

  static Future<void> setEnabled(bool enabled) async {
    if (enabled) {
      await _requestSentinel();
    } else {
      await _releaseSentinel();
    }
  }

  static void _detachSentinelListener(_JsWakeLockSentinel? target) {
    final handler = _sentinelReleaseHandler;
    _sentinelReleaseHandler = null;
    if (target == null || handler == null) return;
    try {
      target.removeEventListener('release'.toJS, handler);
    } catch (_) {}
  }

  static Future<void> _requestSentinel() async {
    if (_requestInFlight || _refCount <= 0) return;
    try {
      final current = _sentinel;
      if (current != null && !current.released) {
        return;
      }
    } catch (_) {
      _detachSentinelListener(_sentinel);
      _sentinel = null;
    }
    _JsWakeLock? wakeLock;
    try {
      wakeLock = web.window.navigator.ocWakeLock;
    } catch (_) {
      return;
    }
    if (wakeLock == null) return;
    _requestInFlight = true;
    try {
      final acquired = await wakeLock.request('screen'.toJS).toDart;
      if (_refCount <= 0) {
        try {
          await acquired.release().toDart;
        } catch (_) {}
        return;
      }
      _detachSentinelListener(_sentinel);
      _sentinel = acquired;
      final onRelease = ((web.Event _) {
        if (!identical(_sentinel, acquired)) return;
        _detachSentinelListener(acquired);
        _sentinel = null;
        try {
          if (_refCount > 0 && web.document.visibilityState == 'visible') {
            unawaited(_requestSentinel());
          }
        } catch (_) {}
      }).toJS;
      _sentinelReleaseHandler = onRelease;
      try {
        acquired.addEventListener('release'.toJS, onRelease);
      } catch (_) {
        _sentinelReleaseHandler = null;
      }
    } catch (_) {
      // Ignore permission/visibility/browser-support rejections cleanly.
    } finally {
      _requestInFlight = false;
    }
  }

  static Future<void> _releaseSentinel() async {
    final current = _sentinel;
    _detachSentinelListener(current);
    _sentinel = null;
    if (current == null) return;
    try {
      if (!current.released) {
        await current.release().toDart;
      }
    } catch (_) {}
  }

  static void _attachListeners() {
    if (_listenersAttached) return;
    _listenersAttached = true;
    _visibilityHandler = ((web.Event _) {
      try {
        if (_refCount > 0 && web.document.visibilityState == 'visible') {
          unawaited(_requestSentinel());
        }
      } catch (_) {}
    }).toJS;
    _pointerHandler = ((web.Event _) {
      try {
        if (_refCount > 0 && (_sentinel == null || _sentinel!.released)) {
          unawaited(_requestSentinel());
        }
      } catch (_) {}
    }).toJS;
    try {
      web.document.addEventListener('visibilitychange', _visibilityHandler);
      web.document.addEventListener('pointerdown', _pointerHandler);
      web.document.addEventListener('touchstart', _pointerHandler);
      web.document.addEventListener('keydown', _pointerHandler);
    } catch (_) {}
  }

  static void _detachListeners() {
    if (!_listenersAttached) return;
    _listenersAttached = false;
    try {
      if (_visibilityHandler != null) {
        web.document.removeEventListener('visibilitychange', _visibilityHandler);
      }
      if (_pointerHandler != null) {
        web.document.removeEventListener('pointerdown', _pointerHandler);
        web.document.removeEventListener('touchstart', _pointerHandler);
        web.document.removeEventListener('keydown', _pointerHandler);
      }
    } catch (_) {}
    _visibilityHandler = null;
    _pointerHandler = null;
  }

  static void resetForTest() {
    _refCount = 0;
    _detachListeners();
    _detachSentinelListener(_sentinel);
    _sentinel = null;
    _requestInFlight = false;
  }
}
