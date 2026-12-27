import 'package:http/browser_client.dart';
import 'package:http/http.dart' as http;

/// Returns a BrowserClient with `withCredentials = true` so cross-subdomain
/// HttpOnly `oc_session` cookies are included on every Web API request.
http.Client createAuthHttpClient() => BrowserClient()..withCredentials = true;
