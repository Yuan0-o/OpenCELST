import 'dart:async';
import 'dart:convert';

import 'package:crypto/crypto.dart';
import 'package:flutter/foundation.dart';
import 'package:flutter/painting.dart';
import 'package:http/http.dart' as http;
import 'package:shared_preferences/shared_preferences.dart';

import '../app_version.dart';
import '../fonts/glyph_guard.dart';
import '../models/exam_result.dart';
import 'account_models.dart';
import 'auth_http_client.dart';
import 'pro_plans_models.dart';
import 'web_auth_bridge.dart';

enum AuthStatus { checking, authenticated, unauthenticated }

class GraphicCaptchaChallenge {
  final String token;
  final Uint8List imageBytes;
  final int expiresIn;
  final int length;

  const GraphicCaptchaChallenge({
    required this.token,
    required this.imageBytes,
    this.expiresIn = 300,
    this.length = 4,
  });

  factory GraphicCaptchaChallenge.fromJson(Map<String, dynamic> json) {
    final rawB64 = (json['image_b64'] ?? '').toString().trim();
    final bytes = rawB64.isNotEmpty ? base64Decode(rawB64) : Uint8List(0);
    return GraphicCaptchaChallenge(
      token: (json['captcha_token'] ?? '').toString(),
      imageBytes: bytes,
      expiresIn: (json['expires_in'] as num?)?.toInt() ?? 300,
      length: (json['length'] as num?)?.toInt() ?? 4,
    );
  }
}

class HumanVerifyChallenge {
  final String hvToken;
  final double targetRatio;
  final double tolerance;
  final int minMs;
  final int expiresIn;
  final String purpose;

  const HumanVerifyChallenge({
    required this.hvToken,
    required this.targetRatio,
    this.tolerance = 0.065,
    this.minMs = 180,
    this.expiresIn = 300,
    this.purpose = 'login',
  });

  static HumanVerifyChallenge? maybeFromJson(dynamic raw) {
    if (raw is! Map) return null;
    final m = Map<String, dynamic>.from(raw);
    final token = (m['hv_token'] ?? '').toString().trim();
    if (token.isEmpty) return null;
    return HumanVerifyChallenge(
      hvToken: token,
      targetRatio: (m['target_ratio'] as num?)?.toDouble() ?? 0.72,
      tolerance: (m['tolerance'] as num?)?.toDouble() ?? 0.065,
      minMs: (m['min_ms'] as num?)?.toInt() ?? 180,
      expiresIn: (m['expires_in'] as num?)?.toInt() ?? 300,
      purpose: (m['purpose'] ?? 'login').toString(),
    );
  }
}

class HumanVerifyResult {
  final String humanToken;
  final int expiresIn;
  final String purpose;

  const HumanVerifyResult({
    required this.humanToken,
    this.expiresIn = 300,
    this.purpose = 'login',
  });

  factory HumanVerifyResult.fromJson(Map<String, dynamic> json) {
    return HumanVerifyResult(
      humanToken: (json['human_token'] ?? '').toString(),
      expiresIn: (json['expires_in'] as num?)?.toInt() ?? 300,
      purpose: (json['purpose'] ?? 'login').toString(),
    );
  }
}

class AuthRiskStatus {
  final String scene;
  final bool requireHumanVerify;
  final bool requireGraphicCaptcha;
  final int riskScore;
  final String riskLevel;
  final List<String> riskReasons;
  final String? riskSummary;
  final HumanVerifyChallenge? humanChallenge;

  const AuthRiskStatus({
    required this.scene,
    required this.requireHumanVerify,
    this.requireGraphicCaptcha = false,
    this.riskScore = 0,
    this.riskLevel = 'low',
    this.riskReasons = const [],
    this.riskSummary,
    this.humanChallenge,
  });

  factory AuthRiskStatus.fromJson(Map<String, dynamic> json) {
    final rawReasons = json['risk_reasons'];
    final reasons = rawReasons is List
        ? rawReasons.map((e) => e.toString()).toList(growable: false)
        : const <String>[];
    final summaryRaw = (json['risk_summary'] ?? '').toString().trim();
    return AuthRiskStatus(
      scene: (json['scene'] ?? 'login').toString(),
      requireHumanVerify: json['require_human_verify'] == true,
      requireGraphicCaptcha: json['require_graphic_captcha'] == true,
      riskScore: (json['risk_score'] as num?)?.toInt() ?? 0,
      riskLevel: (json['risk_level'] ?? 'low').toString(),
      riskReasons: reasons,
      riskSummary: summaryRaw.isNotEmpty ? summaryRaw : null,
      humanChallenge: HumanVerifyChallenge.maybeFromJson(json['human_challenge']),
    );
  }
}

class AuthApiException implements Exception {
  final String message;
  final int statusCode;
  final int? availableAt;
  final String? code;
  final String? field;
  final int? retryAfter;
  final bool requireHumanVerify;
  final List<String> riskReasons;
  final String? riskSummary;
  final HumanVerifyChallenge? humanChallenge;
  final HumanVerifyChallenge? nextChallenge;

  const AuthApiException(
    this.message, {
    this.statusCode = 400,
    this.availableAt,
    this.code,
    this.field,
    this.retryAfter,
    this.requireHumanVerify = false,
    this.riskReasons = const [],
    this.riskSummary,
    this.humanChallenge,
    this.nextChallenge,
  });

  bool get isCaptchaError =>
      code == 'captcha_invalid' ||
      code == 'captcha_required' ||
      field == 'captcha';

  @override
  String toString() => message;
}

class AuthController extends ChangeNotifier {
  static const String defaultApiBaseUrl = 'https://api.opencelst.cv';
  static const String clientAppVersion = kAppVersion;
  static const String _nativeTokenKey = 'oc_native_session_token_v1';
  static const String _cachedUserKey = 'oc_cached_user_account_v1';
  static const String _cachedProPlansKey = 'oc_pro_plans_config_v1';
  static const int emailCodeResendCooldownSec = 60;

  static String currentClientPlatform() {
    if (kIsWeb) return 'web';
    return switch (defaultTargetPlatform) {
      TargetPlatform.android => 'android',
      TargetPlatform.iOS => 'ios',
      TargetPlatform.windows => 'windows',
      TargetPlatform.macOS => 'macos',
      TargetPlatform.linux => 'linux',
      TargetPlatform.fuchsia => 'fuchsia',
    };
  }

  static String _uaPlatformLabel(String platform) => switch (platform) {
        'android' => 'Android',
        'ios' => 'iOS',
        'windows' => 'Windows',
        'macos' => 'MacOS',
        'linux' => 'Linux',
        'fuchsia' => 'Fuchsia',
        _ => platform,
      };

  final String Function()? _apiBaseUrlProvider;
  final http.Client _client;

  AuthStatus _status = AuthStatus.checking;
  UserAccount? _user;
  ProPlansConfig _proPlansConfig = ProPlansConfig.fallback();
  Uint8List? _avatarBytes;
  String? _avatarBytesUrl;
  int _avatarRevision = 0;
  String? _nativeToken;
  int _sessionGeneration = 0;
  final Map<String, DateTime> _emailCodeCooldownUntil = {};
  final Map<String, String> _lastCooldownEmailByPurpose = {};
  bool _pendingLogoutRisk = false;
  String? _pendingLogoutRiskSummary;
  String? _pendingSessionInvalidMessage;
  String? _pendingSessionInvalidCode;
  DateTime? _lastSessionVerifyAt;
  bool _verifyingSession = false;
  bool _handlingUnauthorized = false;
  bool _pendingWelcomeOnboarding = false;
  String? _lastCaptchaProof;
  void Function()? _cancelWebListener;
  bool _disposed = false;

  /// Consumes whether a newly registered user should see the welcome screen.
  bool consumePendingWelcome() {
    final flag = _pendingWelcomeOnboarding;
    _pendingWelcomeOnboarding = false;
    return flag;
  }

  /// Last signed graphic CAPTCHA proof obtained (e.g. during send-code).
  String? get lastCaptchaProof => _lastCaptchaProof;

  void clearLastCaptchaProof() {
    _lastCaptchaProof = null;
  }

  Future<bool> hasSeenWelcome(String userId) async {
    try {
      final prefs = await SharedPreferences.getInstance();
      return prefs.getBool('oc_welcome_seen_$userId') == true;
    } catch (_) {
      return false;
    }
  }

  Future<void> markWelcomeSeen(String userId) async {
    try {
      final prefs = await SharedPreferences.getInstance();
      await prefs.setBool('oc_welcome_seen_$userId', true);
    } catch (_) {}
  }

  /// Consumes whether the immediately preceding logout flagged human verification.
  ({bool required, String? summary}) consumePendingLogoutRisk() {
    final res = (
      required: _pendingLogoutRisk,
      summary: _pendingLogoutRiskSummary,
    );
    _pendingLogoutRisk = false;
    _pendingLogoutRiskSummary = null;
    return res;
  }

  /// Consumes the reason/message if the previous session was invalidated server-side.
  ({String? message, String? code}) consumePendingSessionInvalidNotice() {
    final res = (
      message: _pendingSessionInvalidMessage,
      code: _pendingSessionInvalidCode,
    );
    _pendingSessionInvalidMessage = null;
    _pendingSessionInvalidCode = null;
    return res;
  }

  static String? _defaultSessionInvalidMessage(String? code) => switch (code) {
        'session_revoked_banned' =>
          '账号已被封禁，所有设备已退出登录。如有异议请发送邮件至 support@opencelst.cv 并附上你的用户 ID 申请人工审核',
        'session_revoked_password_reset' =>
          '账号密码已重置，当前设备的旧登录态已自动失效，请使用新密码重新登录',
        'session_revoked_password_change' =>
          '账号密码已在其他设备修改，当前设备的旧登录态已自动失效，请使用新密码重新登录',
        _ => null,
      };

  static String? _webReasonForInvalidCode(
    String? code, {
    String? message,
  }) =>
      switch (code) {
        'session_revoked_banned' => 'account_banned',
        'session_revoked_password_reset' => 'password_reset',
        'session_revoked_password_change' => 'password_change',
        _ => (message != null && message.trim().isNotEmpty)
            ? 'session_expired'
            : null,
      };

  AuthController({
    String Function()? apiBaseUrlProvider,
    http.Client? client,
  })  : _apiBaseUrlProvider = apiBaseUrlProvider,
        _client = client ?? createAuthHttpClient();

  AuthStatus get status => _status;
  UserAccount? get user => _user;
  ProPlansConfig get proPlansConfig => _proPlansConfig;
  Uint8List? get avatarBytes => _avatarBytes;
  int get avatarRevision => _avatarRevision;
  int get sessionGeneration => _sessionGeneration;
  bool get isAuthenticated =>
      _status == AuthStatus.authenticated && _user != null;

  /// Normalizes server-returned avatar URLs so Web/native clients never hit
  /// relative paths, http:// mixed-content URLs, or stale localhost origins.
  String? resolveAvatarUrl(String? rawUrl) {
    final trimmed = rawUrl?.trim() ?? '';
    if (trimmed.isEmpty) return null;
    final apiUri = Uri.tryParse(apiBaseUrl);
    if (trimmed.startsWith('/')) {
      return '$apiBaseUrl$trimmed';
    }
    final parsed = Uri.tryParse(trimmed);
    if (parsed == null || !parsed.hasScheme) return null;
    final hostLower = parsed.host.toLowerCase();
    if (parsed.scheme == 'http' &&
        (hostLower == 'opencelst.cv' || hostLower.endsWith('.opencelst.cv'))) {
      return parsed.replace(scheme: 'https').toString();
    }
    if (apiUri != null &&
        apiUri.hasScheme &&
        (hostLower == '127.0.0.1' || hostLower == 'localhost')) {
      final apiHost = apiUri.host.toLowerCase();
      if (apiHost != '127.0.0.1' && apiHost != 'localhost') {
        return Uri(
          scheme: apiUri.scheme,
          userInfo: parsed.userInfo.isEmpty ? null : parsed.userInfo,
          host: apiUri.host,
          port: apiUri.hasPort ? apiUri.port : null,
          path: parsed.path,
          query: parsed.hasQuery ? parsed.query : null,
          fragment: parsed.hasFragment ? parsed.fragment : null,
        ).toString();
      }
    }
    return parsed.toString();
  }

  static bool _looksLikeImageBytes(Uint8List bytes) {
    if (bytes.length < 12) return false;
    // PNG
    if (bytes[0] == 0x89 &&
        bytes[1] == 0x50 &&
        bytes[2] == 0x4E &&
        bytes[3] == 0x47) {
      return true;
    }
    // JPEG
    if (bytes[0] == 0xFF && bytes[1] == 0xD8 && bytes[2] == 0xFF) {
      return true;
    }
    // WebP (RIFF....WEBP)
    if (bytes[0] == 0x52 &&
        bytes[1] == 0x49 &&
        bytes[2] == 0x46 &&
        bytes[3] == 0x46 &&
        bytes[8] == 0x57 &&
        bytes[9] == 0x45 &&
        bytes[10] == 0x42 &&
        bytes[11] == 0x50) {
      return true;
    }
    return false;
  }

  void _clearAvatarCache() {
    _avatarBytes = null;
    _avatarBytesUrl = null;
  }

  Future<void> _prefetchAvatarBytes(String? rawUrl) async {
    final resolved = resolveAvatarUrl(rawUrl);
    if (resolved == null) {
      if (_avatarBytes != null || _avatarBytesUrl != null) {
        _clearAvatarCache();
        _safeNotify();
      }
      return;
    }
    if (_avatarBytesUrl == resolved && _avatarBytes != null) return;
    final uri = Uri.tryParse(resolved);
    if (uri == null) return;
    try {
      final resp = await _client
          .get(uri, headers: _headers())
          .timeout(const Duration(seconds: 15));
      if (_disposed) return;
      final currentResolved = resolveAvatarUrl(_user?.avatarUrl);
      if (currentResolved != resolved) return;
      if (resp.statusCode == 200 && _looksLikeImageBytes(resp.bodyBytes)) {
        _avatarBytes = resp.bodyBytes;
        _avatarBytesUrl = resolved;
        _safeNotify();
      }
    } catch (_) {}
  }

  String get apiBaseUrl {
    final raw = _apiBaseUrlProvider?.call().trim() ?? '';
    if (raw.isEmpty) return defaultApiBaseUrl;
    final parsed = Uri.tryParse(raw);
    if (parsed == null ||
        (parsed.scheme != 'http' && parsed.scheme != 'https') ||
        parsed.host.isEmpty) {
      return defaultApiBaseUrl;
    }
    var normalized = raw.replaceAll(RegExp(r'/+$'), '');
    if (normalized.toLowerCase().endsWith('/api')) {
      normalized = normalized.substring(0, normalized.length - 4);
    }
    return normalized.isNotEmpty ? normalized : defaultApiBaseUrl;
  }

  String? get activeToken => _nativeToken;

  Uri _uri(String path, [Map<String, String>? query]) {
    final base = Uri.parse('$apiBaseUrl$path');
    if (query == null || query.isEmpty) return base;
    return base.replace(queryParameters: query);
  }

  Map<String, String> _headers({bool jsonBody = false}) {
    final h = <String, String>{};
    if (jsonBody) h['Content-Type'] = 'application/json';
    if (!kIsWeb) {
      final platform = currentClientPlatform();
      h['User-Agent'] =
          'OpenCELST/$clientAppVersion (${_uaPlatformLabel(platform)})';
      h['X-OpenCELST-Platform'] = platform;
      if (_nativeToken != null && _nativeToken!.isNotEmpty) {
        h['Authorization'] = 'Bearer $_nativeToken';
      }
    }
    return h;
  }

  void _safeNotify() {
    if (!_disposed) notifyListeners();
  }

  Future<void> initialize() async {
    _cancelWebListener ??= listenAuthEvents((type, userId) {
      if (_disposed) return;
      if (type == 'logout') {
        unawaited(_handleForcedUnauth(loggedOut: true));
      } else if (type == 'password_reset') {
        unawaited(
          _handleForcedUnauth(
            loggedOut: false,
            invalidReasonCode: 'session_revoked_password_reset',
          ),
        );
      } else if (type == 'visibility_resume') {
        if (isAuthenticated) {
          unawaited(
            verifySessionIfNeeded(minInterval: const Duration(seconds: 5)),
          );
        }
      } else if (type == 'login' &&
          _user != null &&
          userId.isNotEmpty &&
          userId != _user!.userId) {
        unawaited(_handleForcedUnauth(loggedOut: false));
      }
    });

    try {
      final prefs = await SharedPreferences.getInstance();
      final cachedPlansRaw = prefs.getString(_cachedProPlansKey);
      if (cachedPlansRaw != null && cachedPlansRaw.isNotEmpty) {
        try {
          final decodedPlans = jsonDecode(cachedPlansRaw);
          if (decodedPlans is Map) {
            _proPlansConfig = ProPlansConfig.fromJson(
              Map<String, dynamic>.from(decodedPlans),
            );
          }
        } catch (_) {}
      }
      final cachedRaw = prefs.getString(_cachedUserKey);
      if (!kIsWeb) {
        _nativeToken = prefs.getString(_nativeTokenKey);
        if (_nativeToken != null &&
            _nativeToken!.isNotEmpty &&
            cachedRaw != null &&
            cachedRaw.isNotEmpty) {
          final decoded = jsonDecode(cachedRaw);
          if (decoded is Map) {
            _user = UserAccount.fromJson(Map<String, dynamic>.from(decoded));
            _status = AuthStatus.authenticated;
            _safeNotify();
          }
        }
      } else if (cachedRaw != null && cachedRaw.isNotEmpty) {
        final decoded = jsonDecode(cachedRaw);
        if (decoded is Map) {
          _user = UserAccount.fromJson(Map<String, dynamic>.from(decoded));
        }
      }
    } catch (_) {}
    if (!kIsWeb && (_nativeToken == null || _nativeToken!.isEmpty)) {
      _status = AuthStatus.unauthenticated;
      _user = null;
      _safeNotify();
      return;
    }

    await refreshMe(redirectOnUnauth: isHostedWebApp);
  }

  Future<void> _persistCachedUser(UserAccount? user) async {
    try {
      final prefs = await SharedPreferences.getInstance();
      if (user == null) {
        await prefs.remove(_cachedUserKey);
      } else {
        await prefs.setString(_cachedUserKey, jsonEncode(user.toJson()));
      }
    } catch (_) {}
  }

  Future<void> _persistNativeToken(String? token) async {
    _nativeToken = (token != null && token.isNotEmpty) ? token : null;
    if (kIsWeb) return;
    try {
      final prefs = await SharedPreferences.getInstance();
      if (_nativeToken == null) {
        await prefs.remove(_nativeTokenKey);
        await prefs.remove(_cachedUserKey);
      } else {
        await prefs.setString(_nativeTokenKey, _nativeToken!);
      }
    } catch (_) {}
  }

  Future<void> _handleForcedUnauth({
    bool loggedOut = false,
    String? invalidReasonCode,
    String? invalidReasonMessage,
    bool redirect = true,
  }) async {
    final wasAuthenticated =
        _user != null || (_nativeToken != null && _nativeToken!.isNotEmpty);
    final cleanCode = invalidReasonCode?.trim();
    final effectiveCode =
        (cleanCode != null && cleanCode.isNotEmpty) ? cleanCode : null;
    final cleanMsg = invalidReasonMessage?.trim();
    final effectiveMsg = (cleanMsg != null && cleanMsg.isNotEmpty)
        ? cleanMsg
        : _defaultSessionInvalidMessage(effectiveCode);
    if (!loggedOut && (wasAuthenticated || effectiveCode != null)) {
      _pendingSessionInvalidCode = effectiveCode;
      _pendingSessionInvalidMessage = effectiveMsg;
    }
    await _persistNativeToken(null);
    unawaited(_persistCachedUser(null));
    clearWebUserSessionArtifacts();
    _clearAvatarCache();
    _user = null;
    _status = AuthStatus.unauthenticated;
    _lastSessionVerifyAt = null;
    _sessionGeneration++;
    _safeNotify();
    if (redirect && isHostedWebApp) {
      redirectToLogin(
        loggedOut: loggedOut,
        sessionInvalidReason: loggedOut
            ? null
            : _webReasonForInvalidCode(
                effectiveCode,
                message: effectiveMsg,
              ),
      );
    }
  }

  Future<void> handleUnauthorizedResponse({
    String? message,
    String? code,
  }) async {
    if (_disposed || !isAuthenticated || _handlingUnauthorized) return;
    _handlingUnauthorized = true;
    try {
      await _handleForcedUnauth(
        loggedOut: false,
        invalidReasonCode: code,
        invalidReasonMessage: message,
      );
    } finally {
      _handlingUnauthorized = false;
    }
  }

  Future<bool> verifySessionIfNeeded({
    Duration minInterval = const Duration(seconds: 15),
  }) async {
    if (_disposed || !isAuthenticated || _verifyingSession) {
      return isAuthenticated;
    }
    final last = _lastSessionVerifyAt;
    if (last != null && DateTime.now().difference(last) < minInterval) {
      return true;
    }
    _verifyingSession = true;
    _lastSessionVerifyAt = DateTime.now();
    try {
      return await refreshMe(redirectOnUnauth: isHostedWebApp);
    } finally {
      _verifyingSession = false;
    }
  }

  Future<Map<String, dynamic>> _request(
    String method,
    String path, {
    Map<String, dynamic>? body,
    Map<String, String>? query,
    bool authFailureLogsOut = true,
  }) async {
    final uri = _uri(path, query);
    final headers = _headers(jsonBody: body != null);
    late http.Response resp;
    try {
      final encoded = body != null ? jsonEncode(body) : null;
      resp = await switch (method) {
        'GET' => _client.get(uri, headers: headers),
        'POST' => _client.post(uri, headers: headers, body: encoded),
        'DELETE' => _client.delete(uri, headers: headers),
        _ => throw AuthApiException('不支持的请求方法: $method'),
      }
          .timeout(const Duration(seconds: 20));
    } catch (_) {
      throw const AuthApiException('网络连接失败，请检查网络后重试', statusCode: 0);
    }

    Map<String, dynamic> data = {};
    try {
      final decoded = jsonDecode(utf8.decode(resp.bodyBytes));
      if (decoded is Map<String, dynamic>) {
        data = decoded;
      } else if (decoded is Map) {
        data = Map<String, dynamic>.from(decoded);
      }
    } catch (_) {}

    if (resp.statusCode == 401 && authFailureLogsOut) {
      final rawCode = data['code']?.toString().trim();
      final errCode = (rawCode != null && rawCode.isNotEmpty) ? rawCode : null;
      final errMsg =
          (data['error'] ?? data['detail'] ?? '登录已过期，请重新登录').toString();
      await _handleForcedUnauth(
        loggedOut: false,
        invalidReasonCode: errCode,
        invalidReasonMessage: errMsg,
      );
      throw AuthApiException(
        errMsg,
        statusCode: 401,
        code: errCode,
      );
    }

    if (resp.statusCode < 200 || resp.statusCode >= 300 || data['ok'] == false) {
      final rawErr = (data['error'] ?? data['detail'] ?? '').toString().trim();
      final fallbackMsg = switch (resp.statusCode) {
        409 => '用户名或邮箱已被占用，请更换后重试',
        502 || 503 || 504 => '服务响应异常，请稍后重试',
        _ => '请求失败（${resp.statusCode}）',
      };
      final rawReasons = data['risk_reasons'];
      final riskReasons = rawReasons is List
          ? rawReasons.map((e) => e.toString()).toList(growable: false)
          : const <String>[];
      final summaryRaw = (data['risk_summary'] ?? '').toString().trim();
      throw AuthApiException(
        rawErr.isNotEmpty ? rawErr : fallbackMsg,
        statusCode: resp.statusCode,
        availableAt: (data['available_at'] as num?)?.toInt(),
        code: data['code']?.toString(),
        field: data['field']?.toString(),
        retryAfter: (data['retry_after'] as num?)?.toInt(),
        requireHumanVerify: data['require_human_verify'] == true,
        riskReasons: riskReasons,
        riskSummary: summaryRaw.isNotEmpty ? summaryRaw : null,
        humanChallenge:
            HumanVerifyChallenge.maybeFromJson(data['human_challenge']),
        nextChallenge:
            HumanVerifyChallenge.maybeFromJson(data['next_challenge']),
      );
    }
    return data;
  }

  Future<bool> refreshMe({bool redirectOnUnauth = false}) async {
    final wasAuthenticated = _user != null;
    for (var attempt = 0; attempt < 2; attempt++) {
      try {
        final data = await _request(
          'GET',
          '/api/auth/me',
          authFailureLogsOut: false,
        );
        final rawUser = data['user'];
        if (rawUser is Map) {
          final nextUser =
              UserAccount.fromJson(Map<String, dynamic>.from(rawUser));
          await GlyphGuard.ensureUserAccount(nextUser);
          if (_user?.userId != nextUser.userId ||
              resolveAvatarUrl(nextUser.avatarUrl) != _avatarBytesUrl) {
            _clearAvatarCache();
          }
          _user = nextUser;
          _status = AuthStatus.authenticated;
          _lastSessionVerifyAt = DateTime.now();
          unawaited(_persistCachedUser(nextUser));
          _safeNotify();
          unawaited(_prefetchAvatarBytes(nextUser.avatarUrl));
          return true;
        }
        break;
      } on AuthApiException catch (e) {
        if (e.statusCode == 401) {
          final isRevoked =
              e.code != null && e.code!.startsWith('session_revoked_');
          if (wasAuthenticated || isRevoked) {
            await _handleForcedUnauth(
              loggedOut: false,
              invalidReasonCode: e.code,
              invalidReasonMessage: e.message,
              redirect: redirectOnUnauth || (wasAuthenticated && isHostedWebApp),
            );
          } else {
            await _persistNativeToken(null);
            unawaited(_persistCachedUser(null));
            _clearAvatarCache();
            _user = null;
            _status = AuthStatus.unauthenticated;
            _lastSessionVerifyAt = null;
            _sessionGeneration++;
            _safeNotify();
            if (redirectOnUnauth) redirectToLogin();
          }
          return false;
        }
        // Transient server restart (5xx) or offline (0): preserve session!
        if (attempt == 0) {
          await Future<void>.delayed(const Duration(milliseconds: 500));
          continue;
        }
        if (_user != null) {
          _status = AuthStatus.authenticated;
          _safeNotify();
          return true;
        }
      } catch (_) {
        if (attempt == 0) {
          await Future<void>.delayed(const Duration(milliseconds: 500));
          continue;
        }
        if (_user != null) {
          _status = AuthStatus.authenticated;
          _safeNotify();
          return true;
        }
      }
    }
    if (_user != null) {
      _status = AuthStatus.authenticated;
      _safeNotify();
      return true;
    }
    _clearAvatarCache();
    _user = null;
    _status = AuthStatus.unauthenticated;
    _safeNotify();
    if (redirectOnUnauth) redirectToLogin();
    return false;
  }

  static int _leadingZeroBits(List<int> bytes) {
    var count = 0;
    for (final b in bytes) {
      if (b == 0) {
        count += 8;
      } else {
        for (var bit = 7; bit >= 0; bit--) {
          if (((b >> bit) & 1) == 1) return count;
          count++;
        }
      }
    }
    return count;
  }

  static Future<String> solveChallenge(String challenge, int difficulty) async {
    var nonce = 0;
    while (true) {
      final cand = nonce.toString();
      final digest = sha256.convert(utf8.encode('$challenge:$cand'));
      if (_leadingZeroBits(digest.bytes) >= difficulty) {
        return cand;
      }
      nonce++;
      if ((nonce & 1023) == 0) {
        await Future<void>.delayed(Duration.zero);
      }
    }
  }

  Future<T> _retryTransientGet<T>(
    Future<T> Function() fn, {
    int attempts = 3,
    Duration? perAttemptTimeout,
  }) async {
    Object? lastErr;
    for (var i = 0; i < attempts; i++) {
      try {
        final fut = fn();
        return perAttemptTimeout != null
            ? await fut.timeout(perAttemptTimeout)
            : await fut;
      } catch (e) {
        lastErr = e;
        if (e is AuthApiException && e.statusCode >= 400 && e.statusCode < 500) {
          rethrow;
        }
        if (_disposed) rethrow;
        if (i + 1 < attempts) {
          await Future<void>.delayed(Duration(milliseconds: 350 * (i + 1)));
          if (_disposed) rethrow;
        }
      }
    }
    throw lastErr!;
  }

  Future<GraphicCaptchaChallenge> fetchGraphicCaptcha({
    required bool isDark,
  }) async {
    final data = await _retryTransientGet(
      () => _request(
        'GET',
        '/api/auth/captcha',
        query: {'theme': isDark ? 'dark' : 'light'},
        authFailureLogsOut: false,
      ),
      attempts: 3,
      perAttemptTimeout: const Duration(seconds: 8),
    );
    return GraphicCaptchaChallenge.fromJson(data);
  }

  Future<HumanVerifyChallenge> fetchHumanVerifyChallenge({
    required String purpose,
  }) async {
    final data = await _retryTransientGet(
      () => _request(
        'GET',
        '/api/auth/human-verify/challenge',
        query: {'purpose': purpose},
        authFailureLogsOut: false,
      ),
      attempts: 3,
      perAttemptTimeout: const Duration(seconds: 8),
    );
    final ch = HumanVerifyChallenge.maybeFromJson(data);
    if (ch == null) {
      throw const AuthApiException('人机验证加载失败，请稍后重试');
    }
    return ch;
  }

  Future<HumanVerifyResult> verifyHumanSlider({
    required String hvToken,
    required double position,
    required int durationMs,
    required List<List<num>> trail,
    String? purpose,
  }) async {
    final data = await _request(
      'POST',
      '/api/auth/human-verify/verify',
      body: {
        'hv_token': hvToken,
        if (purpose != null && purpose.isNotEmpty) 'purpose': purpose,
        'position': position,
        'duration_ms': durationMs,
        'trail': trail,
      },
      authFailureLogsOut: false,
    );
    return HumanVerifyResult.fromJson(data);
  }

  Future<AuthRiskStatus> fetchRiskStatus({String scene = 'login'}) async {
    final data = await _retryTransientGet(
      () => _request(
        'GET',
        '/api/auth/risk-status',
        query: {'scene': scene},
        authFailureLogsOut: false,
      ),
      attempts: 2,
      perAttemptTimeout: const Duration(seconds: 6),
    );
    return AuthRiskStatus.fromJson(data);
  }

  Future<UserAccount> login(
    String identifier,
    String password, {
    String? captchaToken,
    String? captchaCode,
    String? humanToken,
    String? turnstileToken,
  }) async {
    final data = await _request(
      'POST',
      '/api/auth/login',
      body: {
        'identifier': identifier.trim(),
        'password': password,
        if (captchaToken != null && captchaToken.trim().isNotEmpty)
          'captcha_token': captchaToken.trim(),
        if (captchaCode != null && captchaCode.trim().isNotEmpty)
          'captcha_code': captchaCode.trim().toUpperCase(),
        if (humanToken != null && humanToken.trim().isNotEmpty)
          'human_token': humanToken.trim(),
        if (turnstileToken != null && turnstileToken.trim().isNotEmpty)
          'turnstile': turnstileToken.trim(),
      },
      authFailureLogsOut: false,
    );
    final token = data['token']?.toString();
    await _persistNativeToken(token);
    final user = UserAccount.fromJson(
      Map<String, dynamic>.from(data['user'] as Map),
    );
    await GlyphGuard.ensureUserAccount(user);
    _clearAvatarCache();
    _user = user;
    _status = AuthStatus.authenticated;
    _sessionGeneration++;
    unawaited(_persistCachedUser(user));
    broadcastAuthEvent('login', userId: user.userId);
    _safeNotify();
    unawaited(_prefetchAvatarBytes(user.avatarUrl));
    return user;
  }

  Future<UserAccount> loginWithEmailCode({
    required String email,
    required String code,
    String? captchaToken,
    String? captchaCode,
    String? humanToken,
    String? turnstileToken,
  }) async {
    final data = await _request(
      'POST',
      '/api/auth/login-email-code',
      body: {
        'email': email.trim(),
        'code': code.trim(),
        if (captchaToken != null && captchaToken.trim().isNotEmpty)
          'captcha_token': captchaToken.trim(),
        if (captchaCode != null && captchaCode.trim().isNotEmpty)
          'captcha_code': captchaCode.trim().toUpperCase(),
        if (humanToken != null && humanToken.trim().isNotEmpty)
          'human_token': humanToken.trim(),
        if (turnstileToken != null && turnstileToken.trim().isNotEmpty)
          'turnstile': turnstileToken.trim(),
      },
      authFailureLogsOut: false,
    );
    final token = data['token']?.toString();
    await _persistNativeToken(token);
    final user = UserAccount.fromJson(
      Map<String, dynamic>.from(data['user'] as Map),
    );
    await GlyphGuard.ensureUserAccount(user);
    _clearAvatarCache();
    _user = user;
    _status = AuthStatus.authenticated;
    _sessionGeneration++;
    unawaited(_persistCachedUser(user));
    broadcastAuthEvent('login', userId: user.userId);
    _safeNotify();
    unawaited(_prefetchAvatarBytes(user.avatarUrl));
    return user;
  }

  static const Set<String> _noCooldownErrorCodes = {
    'email_taken',
    'username_and_email_taken',
    'email_already_bound_self',
    'email_blacklisted',
  };

  String _cooldownKey(String purpose, String? email) {
    final norm = email?.trim().toLowerCase() ?? '';
    return '$purpose|$norm';
  }

  int emailCodeCooldownRemaining(
    String purpose, {
    String? email,
    DateTime? now,
  }) {
    final String key;
    if (email != null) {
      final norm = email.trim().toLowerCase();
      if (norm.isEmpty) return 0;
      key = '$purpose|$norm';
    } else {
      final lastEmail = _lastCooldownEmailByPurpose[purpose];
      if (lastEmail == null) return 0;
      key = '$purpose|$lastEmail';
    }
    final until = _emailCodeCooldownUntil[key];
    if (until == null) return 0;
    final current = now ?? DateTime.now();
    final diffMs = until.difference(current).inMilliseconds;
    if (diffMs <= 0) {
      _emailCodeCooldownUntil.remove(key);
      if (email == null || _lastCooldownEmailByPurpose[purpose] == email.trim().toLowerCase()) {
        _lastCooldownEmailByPurpose.remove(purpose);
      }
      return 0;
    }
    return (diffMs + 999) ~/ 1000;
  }

  void _recordEmailCodeCooldown(
    String purpose,
    int seconds, {
    String? email,
    DateTime? now,
  }) {
    if (seconds <= 0) return;
    final norm = email?.trim().toLowerCase() ?? '';
    final current = now ?? DateTime.now();
    _emailCodeCooldownUntil[_cooldownKey(purpose, norm)] =
        current.add(Duration(seconds: seconds));
    _lastCooldownEmailByPurpose[purpose] = norm;
  }

  void _clearEmailCodeCooldown(String purpose, {String? email}) {
    if (email != null) {
      final norm = email.trim().toLowerCase();
      _emailCodeCooldownUntil.remove('$purpose|$norm');
      if (_lastCooldownEmailByPurpose[purpose] == norm) {
        _lastCooldownEmailByPurpose.remove(purpose);
      }
      return;
    }
    final prefix = '$purpose|';
    _emailCodeCooldownUntil.removeWhere((k, _) => k.startsWith(prefix));
    _lastCooldownEmailByPurpose.remove(purpose);
  }

  void _clearAllEmailCodeCooldowns() {
    _emailCodeCooldownUntil.clear();
    _lastCooldownEmailByPurpose.clear();
  }

  Future<String?> verifyGraphicCaptcha({
    required String captchaToken,
    required String captchaCode,
    String purpose = 'register',
  }) async {
    final data = await _request(
      'POST',
      '/api/auth/captcha/verify',
      body: {
        'captcha_token': captchaToken.trim(),
        'captcha_code': captchaCode.trim().toUpperCase(),
        'purpose': purpose,
      },
      authFailureLogsOut: false,
    );
    final proof = data['captcha_proof']?.toString();
    if (proof != null && proof.isNotEmpty) {
      _lastCaptchaProof = proof;
    }
    return proof;
  }

  Future<int> sendEmailCode({
    required String email,
    required String purpose,
    String? username,
    String? captchaToken,
    String? captchaCode,
    String? captchaProof,
    String? humanToken,
    String? turnstileToken,
  }) async {
    try {
      final data = await _request(
        'POST',
        '/api/auth/email/send-code',
        body: {
          'email': email.trim(),
          'purpose': purpose,
          'client_platform': currentClientPlatform(),
          if (username != null && username.trim().isNotEmpty)
            'username': username.trim(),
          if (captchaToken != null && captchaToken.trim().isNotEmpty)
            'captcha_token': captchaToken.trim(),
          if (captchaCode != null && captchaCode.trim().isNotEmpty)
            'captcha_code': captchaCode.trim().toUpperCase(),
          if (captchaProof != null && captchaProof.trim().isNotEmpty)
            'captcha_proof': captchaProof.trim(),
          if (humanToken != null && humanToken.trim().isNotEmpty)
            'human_token': humanToken.trim(),
          if (turnstileToken != null && turnstileToken.trim().isNotEmpty)
            'turnstile': turnstileToken.trim(),
        },
        authFailureLogsOut:
            purpose == 'bind_account' ||
            purpose == 'change_email' ||
            purpose == 'unbind_email' ||
            purpose == 'delete_account',
      );
      final returnedProof = data['captcha_proof']?.toString();
      if (returnedProof != null && returnedProof.isNotEmpty) {
        _lastCaptchaProof = returnedProof;
      }
      final rawCooldown = (data['resend_cooldown'] as num?)?.toInt();
      final cooldown = (rawCooldown != null && rawCooldown > 0)
          ? rawCooldown
          : emailCodeResendCooldownSec;
      _recordEmailCodeCooldown(purpose, cooldown, email: email);
      return cooldown;
    } on AuthApiException catch (e) {
      final skipCooldown = e.statusCode == 409 ||
          e.statusCode == 403 ||
          (e.code != null && _noCooldownErrorCodes.contains(e.code));
      if (skipCooldown) {
        _clearEmailCodeCooldown(purpose, email: email);
      } else if (e.statusCode == 429 &&
          e.retryAfter != null &&
          e.retryAfter! > 0) {
        _recordEmailCodeCooldown(purpose, e.retryAfter!, email: email);
      }
      rethrow;
    }
  }

  Future<UserAccount> register({
    required String username,
    required String password,
    String? email,
    String? emailCode,
    String? inviteCode,
    String? captchaToken,
    String? captchaCode,
    String? captchaProof,
    String? humanToken,
    String? turnstileToken,
  }) async {
    final chData = await _request(
      'GET',
      '/api/auth/challenge',
      authFailureLogsOut: false,
    );
    final challenge = chData['challenge']?.toString() ?? '';
    final difficulty = (chData['difficulty'] as num?)?.toInt() ?? 16;
    if (challenge.isEmpty) {
      throw const AuthApiException('安全校验获取失败，请稍后重试');
    }
    final nonce = await solveChallenge(challenge, difficulty);
    final effectiveProof =
        (captchaProof != null && captchaProof.trim().isNotEmpty)
            ? captchaProof.trim()
            : (_lastCaptchaProof ?? '');
    final data = await _request(
      'POST',
      '/api/auth/register',
      body: {
        'username': username.trim(),
        'password': password,
        if (email != null && email.trim().isNotEmpty) 'email': email.trim(),
        if (emailCode != null && emailCode.trim().isNotEmpty)
          'email_code': emailCode.trim(),
        if (inviteCode != null && inviteCode.trim().isNotEmpty)
          'invite_code': inviteCode.trim(),
        if (captchaToken != null && captchaToken.trim().isNotEmpty)
          'captcha_token': captchaToken.trim(),
        if (captchaCode != null && captchaCode.trim().isNotEmpty)
          'captcha_code': captchaCode.trim().toUpperCase(),
        if (effectiveProof.isNotEmpty) 'captcha_proof': effectiveProof,
        if (humanToken != null && humanToken.trim().isNotEmpty)
          'human_token': humanToken.trim(),
        if (turnstileToken != null && turnstileToken.trim().isNotEmpty)
          'turnstile': turnstileToken.trim(),
        'challenge': challenge,
        'nonce': nonce,
      },
      authFailureLogsOut: false,
    );
    _lastCaptchaProof = null;
    _clearEmailCodeCooldown('bind_signup');
    final token = data['token']?.toString();
    await _persistNativeToken(token);
    final user = UserAccount.fromJson(
      Map<String, dynamic>.from(data['user'] as Map),
    );
    await GlyphGuard.ensureUserAccount(user);
    _clearAvatarCache();
    _user = user;
    _status = AuthStatus.authenticated;
    _pendingWelcomeOnboarding = true;
    _sessionGeneration++;
    unawaited(_persistCachedUser(user));
    broadcastAuthEvent('login', userId: user.userId);
    _safeNotify();
    unawaited(_prefetchAvatarBytes(user.avatarUrl));
    return user;
  }

  Future<void> resetPassword({
    required String email,
    required String code,
    required String newPassword,
    String? captchaToken,
    String? captchaCode,
    String? humanToken,
    String? turnstileToken,
  }) async {
    await _request(
      'POST',
      '/api/auth/password-reset',
      body: {
        'email': email.trim(),
        'code': code.trim(),
        'new_password': newPassword,
        if (captchaToken != null && captchaToken.trim().isNotEmpty)
          'captcha_token': captchaToken.trim(),
        if (captchaCode != null && captchaCode.trim().isNotEmpty)
          'captcha_code': captchaCode.trim().toUpperCase(),
        if (humanToken != null && humanToken.trim().isNotEmpty)
          'human_token': humanToken.trim(),
        if (turnstileToken != null && turnstileToken.trim().isNotEmpty)
          'turnstile': turnstileToken.trim(),
      },
      authFailureLogsOut: false,
    );
    broadcastAuthEvent('password_reset');
    if (_user != null || (_nativeToken != null && _nativeToken!.isNotEmpty)) {
      await _handleForcedUnauth(loggedOut: true);
    }
  }

  Future<UserAccount> bindEmail({
    required String email,
    required String code,
  }) async {
    final data = await _request(
      'POST',
      '/api/account/email/bind',
      body: {'email': email.trim(), 'code': code.trim()},
    );
    final user = UserAccount.fromJson(
      Map<String, dynamic>.from(data['user'] as Map),
    );
    _clearEmailCodeCooldown('bind_account');
    _clearEmailCodeCooldown('change_email');
    _user = user;
    unawaited(_persistCachedUser(user));
    _safeNotify();
    return user;
  }

  Future<UserAccount> unbindEmail({
    required String code,
  }) async {
    final data = await _request(
      'POST',
      '/api/account/email/unbind',
      body: {'code': code.trim()},
    );
    final user = UserAccount.fromJson(
      Map<String, dynamic>.from(data['user'] as Map),
    );
    _clearEmailCodeCooldown('unbind_email');
    _user = user;
    unawaited(_persistCachedUser(user));
    _safeNotify();
    return user;
  }

  Future<UserAccount> updateUsername(String newUsername) async {
    final data = await _request(
      'POST',
      '/api/account/username',
      body: {'username': newUsername.trim()},
    );
    final user = UserAccount.fromJson(
      Map<String, dynamic>.from(data['user'] as Map),
    );
    await GlyphGuard.ensureUserAccount(user);
    _user = user;
    unawaited(_persistCachedUser(user));
    _safeNotify();
    return user;
  }

  Future<UserAccount> changePassword({
    required String currentPassword,
    required String newPassword,
    String? humanToken,
    String? turnstileToken,
  }) async {
    final data = await _request(
      'POST',
      '/api/account/password',
      body: {
        'current_password': currentPassword,
        'new_password': newPassword,
        if (humanToken != null && humanToken.trim().isNotEmpty)
          'human_token': humanToken.trim(),
        if (turnstileToken != null && turnstileToken.trim().isNotEmpty)
          'turnstile': turnstileToken.trim(),
      },
    );
    final token = data['token']?.toString();
    if (token != null && token.isNotEmpty) {
      await _persistNativeToken(token);
    }
    final user = UserAccount.fromJson(
      Map<String, dynamic>.from(data['user'] as Map),
    );
    _clearEmailCodeCooldown('bind_account');
    _clearEmailCodeCooldown('change_email');
    _user = user;
    unawaited(_persistCachedUser(user));
    _safeNotify();
    return user;
  }

  Future<InviteSummary> applyInviteCode(String code) async {
    final data = await _request(
      'POST',
      '/api/account/invites/apply',
      body: {'code': code.trim()},
    );
    final rawUser = data['user'];
    if (rawUser is Map) {
      final user = UserAccount.fromJson(Map<String, dynamic>.from(rawUser));
      _user = user;
      unawaited(_persistCachedUser(user));
      _safeNotify();
    }
    final rawInvites = data['invites'];
    if (rawInvites is Map) {
      return InviteSummary.fromJson(Map<String, dynamic>.from(rawInvites));
    }
    return const InviteSummary();
  }

  Future<UserAccount> uploadAvatar(Uint8List bytes) async {
    final data = await _request(
      'POST',
      '/api/account/avatar',
      body: {'data_b64': base64Encode(bytes)},
    );
    final user = UserAccount.fromJson(
      Map<String, dynamic>.from(data['user'] as Map),
    );
    _clearEmailCodeCooldown('bind_account');
    _clearEmailCodeCooldown('change_email');
    _user = user;
    _avatarRevision += 1;
    try {
      PaintingBinding.instance.imageCache.clear();
      PaintingBinding.instance.imageCache.clearLiveImages();
    } catch (_) {}
    if (_looksLikeImageBytes(bytes)) {
      _avatarBytes = bytes;
      _avatarBytesUrl = resolveAvatarUrl(user.avatarUrl);
    } else {
      _clearAvatarCache();
    }
    unawaited(_persistCachedUser(user));
    _safeNotify();
    return user;
  }

  Future<UserAccount> removeAvatar() async {
    final data = await _request('DELETE', '/api/account/avatar');
    final user = UserAccount.fromJson(
      Map<String, dynamic>.from(data['user'] as Map),
    );
    _clearAvatarCache();
    _avatarRevision += 1;
    try {
      PaintingBinding.instance.imageCache.clear();
    } catch (_) {}
    _user = user;
    unawaited(_persistCachedUser(user));
    _safeNotify();
    return user;
  }

  Future<void> logout() async {
    _pendingLogoutRisk = false;
    _pendingLogoutRiskSummary = null;
    try {
      final data = await _request(
        'POST',
        '/api/auth/logout',
        authFailureLogsOut: false,
      );
      if (data['require_human_verify'] == true) {
        _pendingLogoutRisk = true;
        final rawSum = (data['risk_summary'] ?? '').toString().trim();
        _pendingLogoutRiskSummary = rawSum.isNotEmpty ? rawSum : null;
      }
    } catch (_) {}
    await _persistNativeToken(null);
    clearWebUserSessionArtifacts();
    _clearAvatarCache();
    _clearAllEmailCodeCooldowns();
    _user = null;
    _status = AuthStatus.unauthenticated;
    _sessionGeneration++;
    broadcastAuthEvent('logout');
    _safeNotify();
    if (isHostedWebApp) {
      redirectToLogin(loggedOut: true);
    }
  }

  Future<void> deleteAccount({
    required String password,
    String? emailCode,
  }) async {
    final deletedUid = _user?.userId;
    await _request(
      'POST',
      '/api/account/delete',
      body: {
        'password': password,
        if (emailCode != null && emailCode.trim().isNotEmpty)
          'email_code': emailCode.trim(),
      },
    );
    if (deletedUid != null && deletedUid.isNotEmpty) {
      try {
        final prefs = await SharedPreferences.getInstance();
        await prefs.remove('oc_exam_history_v1_$deletedUid');
      } catch (_) {}
    }
    _clearAllEmailCodeCooldowns();
    await _persistNativeToken(null);
    clearWebUserSessionArtifacts();
    _clearAvatarCache();
    _user = null;
    _status = AuthStatus.unauthenticated;
    _sessionGeneration++;
    broadcastAuthEvent('logout');
    _safeNotify();
    if (isHostedWebApp) {
      redirectToLogin(accountDeleted: true);
    }
  }

  // ---- 应用内 Issue 工单（登录鉴权，无需查看密钥）----

  Future<List<FeedbackTicketSummary>> listIssues() async {
    final data = await _request('GET', '/api/community/feedback');
    final raw = data['items'];
    if (raw is! List) return const [];
    return raw
        .whereType<Map>()
        .map((e) => FeedbackTicketSummary.fromJson(Map<String, dynamic>.from(e)))
        .toList();
  }

  Future<String> createIssue({
    required String category,
    required String title,
    required String body,
    String paper = '',
    String device = '',
  }) async {
    final data = await _request(
      'POST',
      '/api/community/feedback',
      body: {
        'category': category,
        'title': title.trim(),
        'body': body.trim(),
        'paper': paper.trim(),
        'device': device.trim(),
      },
    );
    return (data['ticket'] ?? '').toString();
  }

  Future<FeedbackThread> getIssueThread(
    String ticket, {
    bool refresh = false,
  }) async {
    final data = await _request(
      'GET',
      '/api/community/feedback/$ticket',
      query: refresh ? const {'refresh': 'true'} : null,
    );
    return FeedbackThread.fromJson(data);
  }

  Future<FeedbackThread> replyIssue(String ticket, String text) async {
    final data = await _request(
      'POST',
      '/api/community/feedback/$ticket/reply',
      body: {'text': text.trim()},
    );
    return FeedbackThread.fromJson(data);
  }

  Future<List<FeedbackThread>> exportIssues() async {
    final data = await _request('GET', '/api/community/feedback/export');
    final raw = data['items'];
    if (raw is! List) return const [];
    return raw
        .whereType<Map>()
        .map((e) => FeedbackThread.fromJson(Map<String, dynamic>.from(e)))
        .toList();
  }

  Future<int> clearIssues() async {
    final data = await _request('DELETE', '/api/community/feedback');
    return (data['deleted'] as num?)?.toInt() ?? 0;
  }

  Future<void> deleteIssue(String ticket) async {
    await _request('DELETE', '/api/community/feedback/$ticket');
  }

  Future<InviteSummary> fetchInvites() async {
    final data = await _request('GET', '/api/account/invites');
    return InviteSummary.fromJson(data);
  }

  Future<AppReleaseInfo> checkLatestRelease({
    String channel = kAppReleaseChannel,
    bool force = true,
  }) async {
    final data = await _request(
      'GET',
      '/api/community/release',
      query: {
        'channel': normalizeReleaseChannel(channel),
        if (force) 'force': '1',
      },
      authFailureLogsOut: false,
    );
    return AppReleaseInfo.fromJson(data);
  }

  // ---- Pro 会员兑换与模考配额 ----

  /// Fetches live backend-configurable Pro membership plans with cache-busting.
  ///
  /// Never throws or mutates auth state; falls back to cached/default config on
  /// network errors or unexpected payloads so the UI remains usable offline.
  Future<ProPlansConfig> fetchProPlans() async {
    try {
      final resp = await _client
          .get(
            _uri(
              '/api/pro/plans',
              {'_t': DateTime.now().millisecondsSinceEpoch.toString()},
            ),
            headers: const {'Cache-Control': 'no-cache'},
          )
          .timeout(const Duration(seconds: 8));
      if (_disposed || resp.statusCode != 200) {
        return _proPlansConfig;
      }
      final decoded = jsonDecode(utf8.decode(resp.bodyBytes));
      if (decoded is! Map) {
        return _proPlansConfig;
      }
      final next = ProPlansConfig.tryFromResponse(
        Map<String, dynamic>.from(decoded),
      );
      if (next == null) {
        return _proPlansConfig;
      }
      unawaited(GlyphGuard.ensure(next.glyphSampleText).catchError((_) {}));
      final prevJson = jsonEncode(_proPlansConfig.toJson());
      final nextJson = jsonEncode(next.toJson());
      _proPlansConfig = next;
      if (prevJson != nextJson) {
        _safeNotify();
      }
      try {
        final prefs = await SharedPreferences.getInstance();
        await prefs.setString(_cachedProPlansKey, nextJson);
      } catch (_) {}
    } catch (_) {}
    return _proPlansConfig;
  }

  Future<
      ({
        UserAccount user,
        int durationDays,
        int? proExpiresAt,
        bool stacked,
        int? previousExpiresAt,
      })> redeemProCode(String code) async {
    final data = await _request(
      'POST',
      '/api/account/pro/redeem',
      body: {'code': code.trim()},
    );
    final user = UserAccount.fromJson(
      Map<String, dynamic>.from(data['user'] as Map),
    );
    _clearEmailCodeCooldown('bind_account');
    _clearEmailCodeCooldown('change_email');
    _user = user;
    unawaited(_persistCachedUser(user));
    _safeNotify();
    return (
      user: user,
      durationDays: (data['duration_days'] as num?)?.toInt() ?? 0,
      proExpiresAt: (data['pro_expires_at'] as num?)?.toInt(),
      stacked: data['stacked'] == true,
      previousExpiresAt: (data['previous_expires_at'] as num?)?.toInt(),
    );
  }

  Future<UserAccount> startExamAttempt(
    String paperId, {
    bool consume = true,
  }) async {
    final data = await _request(
      'POST',
      '/api/account/exam/start',
      body: {
        'paper_id': paperId.trim(),
        'consume': consume,
      },
    ).timeout(const Duration(seconds: 8));
    final user = UserAccount.fromJson(
      Map<String, dynamic>.from(data['user'] as Map),
    );
    _clearEmailCodeCooldown('bind_account');
    _clearEmailCodeCooldown('change_email');
    _user = user;
    unawaited(_persistCachedUser(user));
    _safeNotify();
    return user;
  }

  // ---- 用户隔离历史成绩 ----

  Future<({List<Map<String, dynamic>> records, List<String> deletedIds})>
      fetchExamHistoryBundle({int limit = 200}) async {
    if (!isAuthenticated) {
      return (records: const <Map<String, dynamic>>[], deletedIds: const <String>[]);
    }
    final data = await _request(
      'GET',
      '/api/account/history',
      query: {'limit': '$limit'},
    );
    final raw = data['records'];
    final records = raw is List
        ? raw
            .whereType<Map>()
            .map((e) => Map<String, dynamic>.from(e))
            .toList()
        : const <Map<String, dynamic>>[];
    final rawDel = data['deleted_ids'];
    final deletedIds = rawDel is List
        ? rawDel.map((e) => e.toString().trim()).where((e) => e.isNotEmpty).toList()
        : const <String>[];
    return (records: records, deletedIds: deletedIds);
  }

  Future<List<Map<String, dynamic>>> fetchExamHistory({int limit = 200}) async {
    final bundle = await fetchExamHistoryBundle(limit: limit);
    return bundle.records;
  }

  Future<bool> saveExamHistoryPayload(Map<String, dynamic> payload) async {
    if (!isAuthenticated) return false;
    try {
      await _request(
        'POST',
        '/api/account/history',
        body: payload,
      );
      return true;
    } catch (_) {
      return false;
    }
  }

  Future<bool> deleteExamHistory(String recordId) async {
    if (!isAuthenticated) return false;
    try {
      await _request('DELETE', '/api/account/history/${Uri.encodeComponent(recordId)}');
      return true;
    } catch (_) {
      return false;
    }
  }

  Future<void> saveExamHistory(ExamRecord record, String paperId, String paperTitle) async {
    if (!isAuthenticated) return;
    await saveExamHistoryPayload({
      'id': record.id.isNotEmpty
          ? record.id
          : '${_user!.userId}-${record.finishedAt.millisecondsSinceEpoch}',
      'paper_id': paperId,
      'paper_title': paperTitle,
      'score_20': record.gaokaoScore20,
      'score_60': record.rawTotal60,
      'part_a': record.partA.score20,
      'part_b': record.partBScore16,
      'part_c': record.partC.score,
      'details': {
        'section': record.section.code,
        'elapsed_ms': record.elapsedMs,
        'part_a_acc': record.partA.accuracy,
        'part_a_flu': record.partA.fluency,
        'part_a_int': record.partA.integrity,
      },
      'created_at': record.finishedAt.toUtc().toIso8601String(),
    });
  }

  @override
  void dispose() {
    _disposed = true;
    _cancelWebListener?.call();
    _cancelWebListener = null;
    _client.close();
    super.dispose();
  }
}
