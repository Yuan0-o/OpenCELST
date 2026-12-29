import 'dart:convert';
import 'dart:js_interop';

import 'package:web/web.dart' as web;

typedef AuthEventCallback = void Function(String type, String userId);

class AppDeepLink {
  final String? tab;
  final String? ticket;
  final bool welcome;

  const AppDeepLink({this.tab, this.ticket, this.welcome = false});
}

bool get isHostedWebApp {
  try {
    final host = web.window.location.hostname.toLowerCase();
    return host == 'app.opencelst.cv' || host.endsWith('.opencelst.cv');
  } catch (_) {
    return false;
  }
}

String? currentWebUrl() {
  try {
    return web.window.location.href;
  } catch (_) {
    return null;
  }
}

AppDeepLink readInitialAppDeepLink() {
  try {
    final uri = Uri.parse(web.window.location.href);
    var tab = uri.queryParameters['tab']?.trim();
    if (tab == null || tab.isEmpty) {
      final path = uri.path.replaceFirst(RegExp(r'/+$'), '');
      if (path == '/issue') {
        tab = 'issue';
      }
    }
    final ticket = uri.queryParameters['ticket']?.trim();
    final welcome = uri.queryParameters['welcome'] == '1';
    return AppDeepLink(
      tab: (tab != null && tab.isNotEmpty) ? tab : null,
      ticket: (ticket != null && ticket.isNotEmpty) ? ticket : null,
      welcome: welcome,
    );
  } catch (_) {
    return const AppDeepLink();
  }
}

void redirectToLogin({
  String? nextUrl,
  bool loggedOut = false,
  bool accountDeleted = false,
  String? sessionInvalidReason,
}) {
  try {
    final base = Uri.parse('https://app.opencelst.cv/login');
    final params = <String, String>{};
    if (accountDeleted) {
      params['deleted'] = '1';
    } else if (sessionInvalidReason != null &&
        sessionInvalidReason.isNotEmpty) {
      params['reason'] = sessionInvalidReason;
    } else if (loggedOut) {
      params['logged_out'] = '1';
    }
    if (nextUrl != null && nextUrl.isNotEmpty) {
      params['next'] = nextUrl;
    } else if (!loggedOut && !accountDeleted) {
      params['next'] = web.window.location.href;
    }
    final target = params.isEmpty
        ? base.toString()
        : base.replace(queryParameters: params).toString();
    web.window.location.replace(target);
  } catch (_) {}
}

void broadcastAuthEvent(String type, {String userId = ''}) {
  try {
    final payload = jsonEncode({
      'type': type,
      'userId': userId,
      'at': DateTime.now().millisecondsSinceEpoch,
    });
    web.window.localStorage.setItem('oc_auth_event', payload);
  } catch (_) {}
  try {
    final bc = web.BroadcastChannel('oc-auth');
    bc.postMessage(
      <String, Object?>{
        'type': type,
        'userId': userId,
        'at': DateTime.now().millisecondsSinceEpoch,
      }.jsify(),
    );
    bc.close();
  } catch (_) {}
}

void Function() listenAuthEvents(AuthEventCallback onEvent) {
  JSFunction? storageListener;
  JSFunction? pageShowListener;
  JSFunction? visibilityListener;
  web.BroadcastChannel? channel;

  try {
    storageListener = ((web.Event event) {
      try {
        if (!event.isA<web.StorageEvent>()) return;
        final se = event as web.StorageEvent;
        if (se.key != 'oc_auth_event') return;
        final raw = se.newValue;
        if (raw == null || raw.isEmpty) return;
        final obj = jsonDecode(raw);
        if (obj is Map) {
          onEvent(
            obj['type']?.toString() ?? '',
            obj['userId']?.toString() ?? '',
          );
        }
      } catch (_) {}
    }).toJS;
    web.window.addEventListener('storage', storageListener);
  } catch (_) {}

  try {
    pageShowListener = ((web.Event event) {
      try {
        if (event.isA<web.PageTransitionEvent>()) {
          final pte = event as web.PageTransitionEvent;
          if (pte.persisted) {
            web.window.location.reload();
          }
        }
      } catch (_) {}
    }).toJS;
    web.window.addEventListener('pageshow', pageShowListener);
  } catch (_) {}

  try {
    visibilityListener = ((web.Event _) {
      try {
        if (!web.document.hidden) {
          onEvent('visibility_resume', '');
        }
      } catch (_) {}
    }).toJS;
    web.document.addEventListener('visibilitychange', visibilityListener);
  } catch (_) {}

  try {
    channel = web.BroadcastChannel('oc-auth');
    channel.onmessage = ((web.MessageEvent event) {
      try {
        final dartVal = event.data.dartify();
        if (dartVal is Map) {
          onEvent(
            dartVal['type']?.toString() ?? '',
            dartVal['userId']?.toString() ?? '',
          );
        }
      } catch (_) {}
    }).toJS;
  } catch (_) {
    channel = null;
  }

  return () {
    final sl = storageListener;
    if (sl != null) {
      try {
        web.window.removeEventListener('storage', sl);
      } catch (_) {}
    }
    final pl = pageShowListener;
    if (pl != null) {
      try {
        web.window.removeEventListener('pageshow', pl);
      } catch (_) {}
    }
    final vl = visibilityListener;
    if (vl != null) {
      try {
        web.document.removeEventListener('visibilitychange', vl);
      } catch (_) {}
    }
    final ch = channel;
    if (ch != null) {
      try {
        ch.close();
      } catch (_) {}
    }
  };
}

void clearWebUserSessionArtifacts() {
  try {
    web.window.localStorage.removeItem('oc-feedback-tickets');
  } catch (_) {}
}

void clearWelcomeQueryParam() {
  try {
    final uri = Uri.parse(web.window.location.href);
    if (!uri.queryParameters.containsKey('welcome')) return;
    final nextParams = Map<String, String>.from(uri.queryParameters)
      ..remove('welcome');
    final nextUri = nextParams.isEmpty
        ? uri.replace(queryParameters: null)
        : uri.replace(queryParameters: nextParams);
    web.window.history.replaceState(null, '', nextUri.toString());
  } catch (_) {}
}
