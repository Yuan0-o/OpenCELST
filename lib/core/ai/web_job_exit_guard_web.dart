import 'dart:convert';
import 'dart:js_interop';

import 'package:web/web.dart' as web;

abstract class WebJobExitGuardHandle {
  void updateJobId(String jobId);
  void dispose();
}

/// Sends an immediate cancel beacon to the VPS when the user closes, refreshes,
/// or navigates away from the web page (`pagehide` / `unload`).
///
/// Intentionally does NOT listen to `visibilitychange`, so switching apps or
/// placing the browser in the background will not abort an active generation.
class _BrowserWebJobExitGuardHandle implements WebJobExitGuardHandle {
  final String cancelUrl;
  final String paperId;
  final String accessToken;

  String _jobId = '';
  bool _fired = false;
  bool _disposed = false;
  JSFunction? _pageHideListener;
  JSFunction? _unloadListener;

  _BrowserWebJobExitGuardHandle({
    required this.cancelUrl,
    required this.paperId,
    required String? accessToken,
  }) : accessToken = (accessToken ?? '').trim() {
    void onExit(web.Event _) {
      if (_disposed || _fired) return;
      _fired = true;
      _sendCancelBeacon();
    }

    try {
      _pageHideListener = onExit.toJS;
      _unloadListener = onExit.toJS;
      web.window.addEventListener('pagehide', _pageHideListener);
      web.window.addEventListener('unload', _unloadListener);
    } catch (_) {}
  }

  void _sendCancelBeacon() {
    final map = <String, String>{
      if (_jobId.isNotEmpty) 'job_id': _jobId,
      if (paperId.isNotEmpty) 'paper_id': paperId,
      if (accessToken.isNotEmpty) 'access_token': accessToken,
    };
    if (map.isEmpty) return;
    final payload = jsonEncode(map);
    try {
      final blob = web.Blob(
        <JSAny>[payload.toJS].toJS,
        web.BlobPropertyBag(type: 'text/plain;charset=UTF-8'),
      );
      web.window.navigator.sendBeacon(cancelUrl, blob);
    } catch (_) {}
    try {
      web.window.fetch(
        cancelUrl.toJS,
        web.RequestInit(
          method: 'POST',
          body: payload.toJS,
          keepalive: true,
          mode: 'cors',
        ),
      );
    } catch (_) {}
  }

  @override
  void updateJobId(String jobId) {
    final trimmed = jobId.trim();
    if (trimmed.isNotEmpty) {
      _jobId = trimmed;
    }
  }

  @override
  void dispose() {
    if (_disposed) return;
    _disposed = true;
    final ph = _pageHideListener;
    final ul = _unloadListener;
    _pageHideListener = null;
    _unloadListener = null;
    if (ph != null) {
      try {
        web.window.removeEventListener('pagehide', ph);
      } catch (_) {}
    }
    if (ul != null) {
      try {
        web.window.removeEventListener('unload', ul);
      } catch (_) {}
    }
  }
}

WebJobExitGuardHandle installWebJobExitGuard({
  required String cancelUrl,
  required String paperId,
  String? accessToken,
}) {
  return _BrowserWebJobExitGuardHandle(
    cancelUrl: cancelUrl,
    paperId: paperId,
    accessToken: accessToken,
  );
}
