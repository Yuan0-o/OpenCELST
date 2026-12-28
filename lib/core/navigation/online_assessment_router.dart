import 'package:flutter/foundation.dart';

/// Hosts and paths belonging to OpenCELST's online evaluation web app.
///
/// Static asset/media/data URLs on `app.opencelst.cv` (e.g. `/media/...`,
/// `/papers/...`, `.json`, `.mp4`) are excluded so they are never treated as
/// web app navigation.
const Set<String> _legacyAssessmentHosts = {
  'login.opencelst.cv',
  'signup.opencelst.cv',
  'issue.opencelst.cv',
};

const List<String> _staticAssetPrefixes = [
  '/media/',
  '/papers/',
  '/assets/',
  '/fonts/',
  '/canvaskit/',
  '/icons/',
];

const List<String> _staticAssetExtensions = [
  '.json',
  '.js',
  '.css',
  '.png',
  '.jpg',
  '.jpeg',
  '.webp',
  '.gif',
  '.svg',
  '.ico',
  '.mp4',
  '.mp3',
  '.m4a',
  '.wav',
  '.zip',
  '.wasm',
  '.otf',
  '.ttf',
  '.woff',
  '.woff2',
  '.txt',
  '.xml',
  '.map',
  '.bin',
];

bool isOnlineAssessmentUrl(String rawUrl) {
  final uri = Uri.tryParse(rawUrl.trim());
  if (uri == null) return false;
  final scheme = uri.scheme.toLowerCase();
  if (scheme != 'https' && scheme != 'http') return false;

  final host = uri.host.toLowerCase();
  if (_legacyAssessmentHosts.contains(host)) return true;
  if (host != 'app.opencelst.cv') return false;

  final path = uri.path.toLowerCase();
  for (final prefix in _staticAssetPrefixes) {
    if (path.startsWith(prefix)) return false;
  }
  for (final ext in _staticAssetExtensions) {
    if (path.endsWith(ext)) return false;
  }
  return true;
}

enum OnlineAssessmentTarget { home, issue }

({OnlineAssessmentTarget target, String? ticket})
    resolveOnlineAssessmentDestination(String rawUrl) {
  final uri = Uri.tryParse(rawUrl.trim());
  if (uri == null) {
    return (target: OnlineAssessmentTarget.home, ticket: null);
  }

  var effective = uri;
  final host = uri.host.toLowerCase();
  final normPath = uri.path.toLowerCase().replaceFirst(RegExp(r'/+$'), '');
  if (host == 'app.opencelst.cv' &&
      (normPath == '/login' ||
          normPath == '/login/index.html' ||
          normPath == '/signup' ||
          normPath == '/signup/index.html')) {
    final nextRaw = uri.queryParameters['next']?.trim();
    if (nextRaw != null && nextRaw.isNotEmpty && isOnlineAssessmentUrl(nextRaw)) {
      final nextUri = Uri.tryParse(nextRaw);
      if (nextUri != null) {
        effective = nextUri;
      }
    }
  }

  final effHost = effective.host.toLowerCase();
  final effNormPath =
      effective.path.toLowerCase().replaceFirst(RegExp(r'/+$'), '');
  final effTab = effective.queryParameters['tab']?.trim().toLowerCase();
  final ticketRaw = effective.queryParameters['ticket']?.trim();
  final ticket = (ticketRaw != null && ticketRaw.isNotEmpty) ? ticketRaw : null;

  if (effHost == 'issue.opencelst.cv' ||
      effNormPath == '/issue' ||
      effNormPath == '/issue/index.html' ||
      effTab == 'issue') {
    return (target: OnlineAssessmentTarget.issue, ticket: ticket);
  }

  return (target: OnlineAssessmentTarget.home, ticket: null);
}

class OnlineAssessmentReturnEvent {
  final int seq;
  final String url;
  final OnlineAssessmentTarget target;
  final String? ticket;

  const OnlineAssessmentReturnEvent({
    required this.seq,
    required this.url,
    required this.target,
    this.ticket,
  });
}

class OnlineAssessmentRouter extends ChangeNotifier {
  OnlineAssessmentRouter._();

  static final OnlineAssessmentRouter instance = OnlineAssessmentRouter._();

  int _seq = 0;
  OnlineAssessmentReturnEvent? _lastEvent;

  int get seq => _seq;
  OnlineAssessmentReturnEvent? get lastEvent => _lastEvent;

  OnlineAssessmentReturnEvent requestReturn(String rawUrl) {
    final dest = resolveOnlineAssessmentDestination(rawUrl);
    _seq += 1;
    final evt = OnlineAssessmentReturnEvent(
      seq: _seq,
      url: rawUrl.trim(),
      target: dest.target,
      ticket: dest.ticket,
    );
    _lastEvent = evt;
    notifyListeners();
    return evt;
  }

  @visibleForTesting
  void reset() {
    _lastEvent = null;
  }
}
