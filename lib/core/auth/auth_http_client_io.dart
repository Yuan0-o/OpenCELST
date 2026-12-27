import 'package:http/http.dart' as http;

/// Returns a standard IO HTTP client on native platforms.
http.Client createAuthHttpClient() => http.Client();
