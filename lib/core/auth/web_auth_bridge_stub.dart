typedef AuthEventCallback = void Function(String type, String userId);

class AppDeepLink {
  final String? tab;
  final String? ticket;
  final bool welcome;

  const AppDeepLink({this.tab, this.ticket, this.welcome = false});
}

bool get isHostedWebApp => false;

String? currentWebUrl() => null;

AppDeepLink readInitialAppDeepLink() => const AppDeepLink();

void redirectToLogin({
  String? nextUrl,
  bool loggedOut = false,
  bool accountDeleted = false,
  String? sessionInvalidReason,
}) {}

void broadcastAuthEvent(String type, {String userId = ''}) {}

void Function() listenAuthEvents(AuthEventCallback onEvent) => () {};

void clearWebUserSessionArtifacts() {}

void clearWelcomeQueryParam() {}
