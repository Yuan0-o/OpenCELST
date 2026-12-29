import 'dart:async';

import 'package:flutter/foundation.dart';
import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:media_kit/media_kit.dart';

import 'core/ai/ai_paper_service.dart';
import 'core/ai/assistant_store.dart';
import 'core/ai/background_paper_job_manager.dart';
import 'core/ai/openai_compat_client.dart';
import 'core/announcement/announcement_service.dart';
import 'core/audio/boosted_audio_player.dart';
import 'core/audio/mic_permission.dart';
import 'core/auth/auth_controller.dart';
import 'core/auth/web_auth_bridge.dart';
import 'core/auth/xf_key_pool.dart';
import 'core/fonts/glyph_guard.dart';
import 'core/history/exam_history_store.dart';
import 'core/models/celst_paper.dart';
import 'core/models/exam_result.dart';
import 'core/notifications/local_notification_service.dart';
import 'core/papers/paper_repository.dart';
import 'core/video/mpv_env.dart';
import 'core/xfyun/celst_evaluator.dart';
import 'core/xfyun/xf_spark_grader.dart';
import 'ui/ios/ios_ui.dart';
import 'ui/screens/auth_gate_screen.dart';
import 'ui/screens/exam_flow_screen.dart';
import 'ui/screens/home_screen.dart';
import 'ui/screens/score_report_screen.dart';
import 'ui/screens/sound_check_screen.dart';
import 'ui/screens/welcome_onboarding_screen.dart';
import 'ui/theme/celst_theme.dart';
import 'ui/theme/theme_controller.dart';
import 'ui/widgets/pro_redeem_dialog.dart';
import 'ui/widgets/server_announcement_dialog.dart';

Future<void> main() async {
  WidgetsFlutterBinding.ensureInitialized();
  if (kReleaseMode) {
    debugPrint = (String? message, {int? wrapWidth}) {};
  }
  try {
    if (!kIsWeb &&
        (defaultTargetPlatform == TargetPlatform.android ||
            defaultTargetPlatform == TargetPlatform.iOS)) {
      SystemChrome.setEnabledSystemUIMode(SystemUiMode.edgeToEdge);
    }
    final initialBrightness =
        WidgetsBinding.instance.platformDispatcher.platformBrightness;
    SystemChrome.setSystemUIOverlayStyle(
      celstSystemUiOverlayStyle(initialBrightness),
    );
  } catch (_) {}
  try {
    configureGlobalAudioContext();
  } catch (_) {}
  try {
    MediaKit.ensureInitialized(libmpv: resolveBundledLibmpvPath());
  } catch (_) {}
  await GlyphGuard.preloadCoreFonts();
  runApp(const OpenCelstApp());
}

class OpenCelstApp extends StatefulWidget {
  final AnnouncementService? announcementService;

  const OpenCelstApp({super.key, this.announcementService});

  @override
  State<OpenCelstApp> createState() => _OpenCelstAppState();
}

enum _AppRoute { home, soundCheck, exam, report }

class _OpenCelstAppState extends State<OpenCelstApp>
    with WidgetsBindingObserver {
  final GlobalKey<NavigatorState> _navigatorKey = GlobalKey<NavigatorState>();
  final XfKeyPool _keyPool = XfKeyPool();
  final PaperRepository _paperRepo = PaperRepository();
  final ThemeController _themeController = ThemeController();
  late final AnnouncementService _announcementService =
      widget.announcementService ?? AnnouncementService();
  final AssistantStore _assistantStore = AssistantStore();
  AssistantConversation? _activeAssistantConversation;
  final ValueNotifier<String?> _notificationPayloadNotifier =
      ValueNotifier<String?>(null);
  late final AiPaperService _aiPaperService = AiPaperService(_keyPool);
  late final BackgroundPaperJobManager _backgroundJobManager =
      BackgroundPaperJobManager(service: _aiPaperService);
  late final AuthController _authController = AuthController(
    apiBaseUrlProvider: () => _aiPaperService.config.apiBaseUrl,
  );
  late final ExamHistoryStore _historyStore = ExamHistoryStore(
    authController: _authController,
  );
  late final AppDeepLink _deepLink = readInitialAppDeepLink();
  bool _deepLinkConsumed = false;
  bool _startingExam = false;
  bool _micPermissionTriggered = false;
  int _lastSeenSessionGen = -1;
  HomeTab _returnTab = HomeTab.home;
  late final CelstEvaluator _evaluator = CelstEvaluator(
    _keyPool,
    openAiClientProvider: () {
      final cfg = _aiPaperService.config;
      if (!cfg.hasOpenAiCompat) return null;
      return OpenAiCompatClient(
        baseUrl: cfg.llmBaseUrl,
        apiKey: cfg.llmApiKey,
        model: cfg.effectiveLlmModel,
      );
    },
    sparkGraderProvider: () {
      final cfg = _aiPaperService.config;
      if (!cfg.hasSpark) return null;
      return XfSparkGrader(
        apiKey: cfg.sparkApiKey,
        baseUrl: cfg.effectiveSparkBaseUrl,
        model: cfg.effectiveSparkModel,
      );
    },
    backendBaseUrlProvider: () => _aiPaperService.config.apiBaseUrl,
    backendTokenProvider: () => _aiPaperService.config.apiToken,
    authTokenProvider: () => _authController.activeToken,
  );

  _AppRoute _route = _AppRoute.home;
  ExamStartConfig? _activeConfig;
  ExamRecord? _lastRecord;
  bool _showWelcome = false;
  bool _welcomeCheckedForGen = false;
  ServerAnnouncement? _pendingAnnouncement;
  bool _announcementFetching = false;
  bool _announcementDialogShowing = false;
  DateTime? _lastAnnouncementCheckAt;

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addObserver(this);
    GlyphGuard.scheduleIdlePreload();
    _aiPaperService.setAuthTokenProvider(() => _authController.activeToken);
    _authController.addListener(_onAuthChanged);
    setLocalNotificationTapHandler(_handleNotificationPayload);
    unawaited(
      consumeInitialNotificationPayload().then((p) {
        if (p != null && p.isNotEmpty) {
          _handleNotificationPayload(p);
        }
      }),
    );
    Future.wait([
      _keyPool.loadPersistedState(),
      _aiPaperService.loadConfig(),
      _themeController.load(),
    ]).then((_) async {
      final apiBase = _authController.apiBaseUrl;
      if (apiBase.isNotEmpty) {
        unawaited(_themeController.refreshFeaturedTheme(apiBase));
        unawaited(_checkServerAnnouncement(apiBase, force: true));
      }
      await _authController.initialize();
      if (mounted) setState(() {});
    });
  }

  void _handleNotificationPayload(String payload) {
    if (payload.trim().isEmpty) return;
    _notificationPayloadNotifier.value = payload.trim();
    if (mounted && _route != _AppRoute.home) {
      setState(() {
        _route = _AppRoute.home;
        _returnTab = HomeTab.home;
      });
    }
  }

  @override
  void didChangeAppLifecycleState(AppLifecycleState state) {
    if (state == AppLifecycleState.resumed) {
      if (_authController.user != null) {
        unawaited(_backgroundJobManager.syncNow());
      }
      final apiBase = _authController.apiBaseUrl;
      if (apiBase.isNotEmpty) {
        unawaited(_themeController.refreshFeaturedThemeIfStale(apiBase));
      }
      if (_route == _AppRoute.home) {
        unawaited(_checkServerAnnouncement(apiBase));
      }
    }
  }

  Future<void> _checkServerAnnouncement(
    String apiBase, {
    bool force = false,
  }) async {
    if (apiBase.trim().isEmpty ||
        _announcementFetching ||
        _announcementDialogShowing) {
      return;
    }
    final last = _lastAnnouncementCheckAt;
    if (!force &&
        last != null &&
        DateTime.now().difference(last) < const Duration(seconds: 60)) {
      return;
    }
    _announcementFetching = true;
    _lastAnnouncementCheckAt = DateTime.now();
    try {
      final ann = await _announcementService.fetchPendingAnnouncement(apiBase);
      if (!mounted) return;
      if (ann == null) {
        _pendingAnnouncement = null;
        return;
      }
      await GlyphGuard.ensure('${ann.title}\n${ann.content}');
      if (!mounted) return;
      _pendingAnnouncement = ann;
      _maybeShowPendingAnnouncement();
    } finally {
      _announcementFetching = false;
    }
  }

  bool _canShowAnnouncementNow() {
    return mounted &&
        _pendingAnnouncement != null &&
        !_announcementDialogShowing &&
        _route == _AppRoute.home &&
        !_showWelcome &&
        _authController.status != AuthStatus.checking &&
        (!isHostedWebApp ||
            (_authController.status == AuthStatus.authenticated &&
                _authController.user != null));
  }

  void _maybeShowPendingAnnouncement() {
    if (!_canShowAnnouncementNow()) return;
    _announcementDialogShowing = true;
    WidgetsBinding.instance.addPostFrameCallback((_) async {
      final ctx = _navigatorKey.currentContext;
      if (!mounted ||
          _pendingAnnouncement == null ||
          _route != _AppRoute.home ||
          _showWelcome ||
          _authController.status == AuthStatus.checking ||
          (isHostedWebApp &&
              (_authController.status != AuthStatus.authenticated ||
                  _authController.user == null)) ||
          ctx == null ||
          !ctx.mounted) {
        _announcementDialogShowing = false;
        return;
      }
      final ann = _pendingAnnouncement!;
      try {
        if (!ann.isActiveAt(_announcementService.now()) ||
            await _announcementService.shouldSuppress(ann.ackKey)) {
          if (_pendingAnnouncement?.ackKey == ann.ackKey) {
            _pendingAnnouncement = null;
          }
          return;
        }
        if (!ctx.mounted) return;
        final action = await showServerAnnouncementDialog(ctx, ann);
        if (action == ServerAnnouncementAction.hideToday) {
          await _announcementService.hideForToday(ann.ackKey);
          if (_pendingAnnouncement?.ackKey == ann.ackKey) {
            _pendingAnnouncement = null;
          }
        } else if (action == ServerAnnouncementAction.dismissOnce) {
          _announcementService.dismissForSession(ann.ackKey);
          if (_pendingAnnouncement?.ackKey == ann.ackKey) {
            _pendingAnnouncement = null;
          }
        }
      } finally {
        _announcementDialogShowing = false;
      }
    });
  }
  void _onAuthChanged() {
    if (_authController.sessionGeneration != _lastSeenSessionGen) {
      _lastSeenSessionGen = _authController.sessionGeneration;
      _activeConfig = null;
      _lastRecord = null;
      _route = _AppRoute.home;
      _welcomeCheckedForGen = false;
      if (_authController.consumePendingWelcome()) {
        _showWelcome = true;
        _welcomeCheckedForGen = true;
      } else {
        _showWelcome = false;
      }
      final uid = _authController.user?.userId;
      if (uid != null && uid.isNotEmpty) {
        unawaited(_historyStore.bindUser(uid, syncRemote: true));
        _backgroundJobManager.startWatching();
        if (!_micPermissionTriggered) {
          _micPermissionTriggered = true;
          WidgetsBinding.instance.addPostFrameCallback((_) {
            if (!mounted) return;
            unawaited(requestMicPermissionOnceOnFirstEntry());
          });
        }
        if (!_showWelcome && !_welcomeCheckedForGen && _deepLink.welcome) {
          _welcomeCheckedForGen = true;
          unawaited(
            _authController.hasSeenWelcome(uid).then((seen) {
              if (!mounted) return;
              if (!seen) {
                setState(() => _showWelcome = true);
              } else {
                clearWelcomeQueryParam();
              }
            }),
          );
        }
      } else {
        _activeAssistantConversation = null;
        _backgroundJobManager.stopAndClear();
        _historyStore.clearInMemory();
      }
    }
    _maybeShowPendingAnnouncement();
    if (mounted) setState(() {});
  }

  @override
  void dispose() {
    WidgetsBinding.instance.removeObserver(this);
    setLocalNotificationTapHandler(null);
    _notificationPayloadNotifier.dispose();
    _authController.removeListener(_onAuthChanged);
    _backgroundJobManager.dispose();
    _historyStore.dispose();
    _authController.dispose();
    _themeController.dispose();
    super.dispose();
  }

  Future<bool> _consumeExamStartOrPrompt(CelstPaper paper) async {
    if (_startingExam) return false;
    _startingExam = true;
    try {
      await _authController.startExamAttempt(paper.id, consume: true);
      return true;
    } on AuthApiException catch (e) {
      if (e.statusCode == 403) {
        final ctx = _navigatorKey.currentContext;
        if (ctx != null && ctx.mounted) {
          final upgraded = await showProRedeemDialog(
            ctx,
            _authController,
            reasonMessage: e.message,
          );
          if (upgraded) {
            try {
              await _authController.startExamAttempt(paper.id, consume: true);
              return true;
            } catch (_) {
              return false;
            }
          }
        }
        return false;
      }
      if (e.statusCode == 0 && _authController.user?.isProActive == true) {
        return true;
      }
      final ctx = _navigatorKey.currentContext;
      if (ctx != null && ctx.mounted) {
        CelstToast.show(ctx, e.message);
      }
      return false;
    } finally {
      _startingExam = false;
    }
  }

  @override
  Widget build(BuildContext context) {
    return AnimatedBuilder(
      animation: _themeController,
      builder: (context, _) => MaterialApp(
        navigatorKey: _navigatorKey,
        title: 'OpenCELST · 广东省普通高考英语听说模拟考试',
        debugShowCheckedModeBanner: false,
        theme: CelstColors.theme(
          featuredTheme: _themeController.activeFeaturedTheme,
        ),
        darkTheme: CelstColors.darkTheme(
          featuredTheme: _themeController.activeFeaturedTheme,
        ),
        themeMode: _themeController.mode,
        builder: (context, child) {
          final brightness = Theme.of(context).brightness;
          _themeController.syncPlatformChrome(brightness);
          final animateBg = _route == _AppRoute.home;
          return AnnotatedRegion<SystemUiOverlayStyle>(
            value: celstSystemUiOverlayStyle(brightness),
            child: DefaultTextHeightBehavior(
              textHeightBehavior: const TextHeightBehavior(
                applyHeightToFirstAscent: false,
                applyHeightToLastDescent: false,
                leadingDistribution: TextLeadingDistribution.even,
              ),
              child: ThemeControllerScope(
                controller: _themeController,
                child: ScrollConfiguration(
                  behavior: const CelstScrollBehavior(),
                  child: CelstAmbientBackground(
                    animate: animateBg,
                    child: child ?? const SizedBox.shrink(),
                  ),
                ),
              ),
            ),
          );
        },
        home: _buildRootContent(),
      ),
    );
  }

  Widget _buildRootContent() {
    final authStatus = _authController.status;
    final user = _authController.user;
    if (authStatus == AuthStatus.checking) {
      return const Scaffold(
        backgroundColor: Colors.transparent,
        body: Center(child: CircularProgressIndicator()),
      );
    }
    if (authStatus != AuthStatus.authenticated || user == null) {
      if (isHostedWebApp) {
        return const Scaffold(
          backgroundColor: Colors.transparent,
          body: Center(child: CircularProgressIndicator()),
        );
      }
      return KeyedSubtree(
        key: ValueKey('auth-gate-${_authController.sessionGeneration}'),
        child: AuthGateScreen(authController: _authController),
      );
    }

    final shouldOpenIssue = !_deepLinkConsumed && _deepLink.tab == 'issue';
    if (shouldOpenIssue) {
      _deepLinkConsumed = true;
    }
    if (_showWelcome) {
      return KeyedSubtree(
        key: ValueKey('welcome-${user.userId}-${_authController.sessionGeneration}'),
        child: WelcomeOnboardingScreen(
          username: user.username,
          onContinue: () {
            clearWelcomeQueryParam();
            unawaited(_authController.markWelcomeSeen(user.userId));
            setState(() => _showWelcome = false);
            _maybeShowPendingAnnouncement();
          },
        ),
      );
    }

    return KeyedSubtree(
      key: ValueKey('session-${user.userId}-${_authController.sessionGeneration}'),
      child: AnimatedSwitcher(
        duration: const Duration(milliseconds: 220),
        switchInCurve: const Interval(0.45, 1.0, curve: Curves.easeOutCubic),
        switchOutCurve: const Interval(0.0, 0.45, curve: Curves.easeOutCubic),
        transitionBuilder: (child, anim) {
          return FadeTransition(opacity: anim, child: child);
        },
        child: KeyedSubtree(
          key: ValueKey(_route),
          child: switch (_route) {
            _AppRoute.home => HomeScreen(
                keyPool: _keyPool,
                paperRepository: _paperRepo,
                aiPaperService: _aiPaperService,
                backgroundJobManager: _backgroundJobManager,
                authController: _authController,
                historyStore: _historyStore,
                assistantStore: _assistantStore,
                initialAssistantConversation: _activeAssistantConversation,
                onAssistantConversationChanged: (c) =>
                    _activeAssistantConversation = c,
                notificationPayloadNotifier: _notificationPayloadNotifier,
                initialTab: shouldOpenIssue ? HomeTab.account : _returnTab,
                openIssueOnStart: shouldOpenIssue,
                initialIssueTicket: shouldOpenIssue ? _deepLink.ticket : null,
                onTrackReturnTab: (tab) => _returnTab = tab,
                onEnterExamDirect: (cfg) async {
                  // Keep SectionTrainingDetailPage visible with its spinner until
                  // exam-start confirmation succeeds; only pop and switch on ok.
                  final ok = await _consumeExamStartOrPrompt(cfg.paper);
                  if (ok && mounted) {
                    _activeConfig = cfg;
                    _navigatorKey.currentState?.popUntil((r) => r.isFirst);
                    setState(() => _route = _AppRoute.exam);
                  }
                  return ok;
                },
                onEnterSoundCheck: (cfg) {
                  if (cfg.section.isSectionTraining) {
                    unawaited(
                      _consumeExamStartOrPrompt(cfg.paper).then((ok) {
                        if (ok && mounted) {
                          _activeConfig = cfg;
                          _navigatorKey.currentState?.popUntil((r) => r.isFirst);
                          setState(() => _route = _AppRoute.exam);
                        }
                      }),
                    );
                    return;
                  }
                  _returnTab = HomeTab.home;
                  _navigatorKey.currentState?.popUntil((r) => r.isFirst);
                  setState(() {
                    _activeConfig = cfg;
                    _route = _AppRoute.soundCheck;
                  });
                },
              ),
            _AppRoute.soundCheck => SoundCheckScreen(
                initialVolume: _activeConfig!.volume,
                initialRecordVolume: _activeConfig!.recordVolume,
                onVolumeChanged: (v) {
                  _activeConfig = _activeConfig!.copyWith(volume: v);
                },
                onRecordVolumeChanged: (rv) {
                  _activeConfig = _activeConfig!.copyWith(recordVolume: rv);
                },
                onBack: () => setState(() => _route = _AppRoute.home),
                onConfirmed: (vol, recVol) {
                  final nextCfg = _activeConfig!.copyWith(
                    volume: vol,
                    recordVolume: recVol,
                  );
                  _activeConfig = nextCfg;
                  unawaited(
                    _consumeExamStartOrPrompt(nextCfg.paper).then((ok) {
                      if (ok && mounted) {
                        setState(() => _route = _AppRoute.exam);
                      }
                    }),
                  );
                },
              ),
            _AppRoute.exam => ExamFlowScreen(
                config: _activeConfig!,
                evaluator: _evaluator,
                onFinished: (record) {
                  unawaited(_historyStore.recordExam(record));
                  setState(() {
                    _lastRecord = record;
                    _route = _AppRoute.report;
                  });
                },
                onExit: () => setState(() => _route = _AppRoute.home),
              ),
            _AppRoute.report => ScoreReportScreen(
                paper: _activeConfig!.paper,
                record: _lastRecord!,
                volume: _activeConfig!.volume,
                evaluator: _evaluator,
                onRecordUpdated: (updated) {
                  unawaited(_historyStore.recordExam(updated));
                  setState(() => _lastRecord = updated);
                },
                onRetry: () {
                  final paper = _activeConfig?.paper;
                  if (paper == null) return;
                  unawaited(
                    _consumeExamStartOrPrompt(paper).then((ok) {
                      if (ok && mounted) {
                        setState(() => _route = _AppRoute.exam);
                      }
                    }),
                  );
                },
                onHome: () => setState(() => _route = _AppRoute.home),
              ),
          },
        ),
      ),
    );
  }
}
