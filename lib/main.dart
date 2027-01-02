import 'dart:async';
import 'dart:convert';

import 'package:flutter/foundation.dart';
import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:media_kit/media_kit.dart';

import 'core/ai/ai_paper_service.dart';
import 'core/ai/assistant_chat_controller.dart';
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
import 'core/navigation/web_focus_guard.dart';
import 'core/network/cf_ip_accelerator.dart';
import 'core/notifications/local_notification_service.dart';
import 'core/papers/paper_repository.dart';
import 'core/storage/portable_storage.dart';
import 'core/update/app_update_manager.dart';
import 'core/update/app_update_types.dart';
import 'core/update/external_url_opener.dart';
import 'core/video/mpv_env.dart';
import 'core/xfyun/background_grading_manager.dart';
import 'core/xfyun/celst_evaluator.dart';
import 'core/xfyun/xf_spark_grader.dart';
import 'ui/ios/ios_ui.dart';
import 'ui/screens/auth_gate_screen.dart';
import 'ui/screens/exam_flow_screen.dart';
import 'ui/screens/home_screen.dart';
import 'ui/screens/pro_membership_page.dart';
import 'ui/screens/score_report_screen.dart';
import 'ui/screens/sound_check_screen.dart';
import 'ui/screens/welcome_onboarding_screen.dart';
import 'ui/theme/celst_theme.dart';
import 'ui/theme/desktop_layout_mode.dart';
import 'ui/theme/ios_tokens.dart';
import 'ui/theme/theme_controller.dart';
import 'ui/widgets/ai_paper_ready_dialog.dart';
import 'ui/widgets/app_update_dialog.dart';
import 'ui/widgets/server_announcement_dialog.dart';

Future<void> main() async {
  WidgetsFlutterBinding.ensureInitialized();
  try {
    initializePortableStorage();
  } catch (_) {}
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
    await CfIpAccelerator.shared.initialize();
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
  final AppUpdateManager? updateManager;
  final AiPaperService? aiPaperService;
  final BackgroundPaperJobManager? backgroundJobManager;
  final AuthController? authController;
  final Future<String?> Function()? initialNotificationPayloadLoader;
  final void Function(void Function(String payload)? handler)?
      notificationTapRegistrar;
  final Duration readyPromptResumeGraceDuration;

  const OpenCelstApp({
    super.key,
    this.announcementService,
    this.updateManager,
    this.aiPaperService,
    this.backgroundJobManager,
    this.authController,
    this.initialNotificationPayloadLoader,
    this.notificationTapRegistrar,
    this.readyPromptResumeGraceDuration = const Duration(milliseconds: 350),
  });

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
  late final AppUpdateManager _updateManager =
      widget.updateManager ?? AppUpdateManager();
  late final bool _ownsUpdateManager = widget.updateManager == null;
  final AssistantStore _assistantStore = AssistantStore();
  AssistantConversation? _activeAssistantConversation;
  late final AssistantChatController _assistantController =
      AssistantChatController(
    store: _assistantStore,
    authController: _authController,
    historyStore: _historyStore,
  );
  final ValueNotifier<String?> _notificationPayloadNotifier =
      ValueNotifier<String?>(null);
  late final AiPaperService _aiPaperService =
      widget.aiPaperService ?? AiPaperService(_keyPool);
  late final BackgroundPaperJobManager _backgroundJobManager =
      widget.backgroundJobManager ??
          BackgroundPaperJobManager(service: _aiPaperService);
  late final bool _ownsBackgroundJobManager =
      widget.backgroundJobManager == null;
  late final AuthController _authController = widget.authController ??
      AuthController(
        apiBaseUrlProvider: () => _aiPaperService.config.apiBaseUrl,
      );
  late final bool _ownsAuthController = widget.authController == null;
  late final ExamHistoryStore _historyStore = ExamHistoryStore(
    authController: _authController,
  );
  late final AppDeepLink _deepLink = readInitialAppDeepLink();
  bool _deepLinkConsumed = false;
  bool _startingExam = false;
  bool _micPermissionTriggered = false;
  int _lastSeenSessionGen = -1;
  HomeTab _returnTab = HomeTab.home;
  ExamSection? _returnSectionDetail;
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
  bool get _isInActiveExam =>
      _route == _AppRoute.soundCheck || _route == _AppRoute.exam;
  ExamStartConfig? _activeConfig;
  ExamRecord? _lastRecord;
  bool _showWelcome = false;
  bool _welcomeCheckedForGen = false;
  ServerAnnouncement? _pendingAnnouncement;
  bool _announcementFetching = false;
  bool _announcementDialogShowing = false;
  DateTime? _lastAnnouncementCheckAt;
  bool _updateCheckStarted = false;
  bool _updateDialogShowing = false;
  bool _pendingUpdatePrompt = false;
  bool _pendingNotificationUpdateDialog = false;
  bool _isAppForeground = true;
  bool _initialNotificationChecked = false;
  WebFocusGuardHandle? _webFocusGuard;
  Timer? _resumeReadyPromptTimer;
  Timer? _deferredStartupTimer;
  final List<VoidCallback> _deferredStartupWork = <VoidCallback>[];
  bool _readyPaperDialogShowing = false;
  ReadyAiPaperPrompt? _showingReadyPaperPrompt;
  BuildContext? _readyPaperDialogContext;
  Timer? _sessionWatchdogTimer;

  void _startSessionWatchdog() {
    if (_sessionWatchdogTimer != null) return;
    _sessionWatchdogTimer = Timer.periodic(
      const Duration(seconds: 30),
      (_) {
        if (!mounted || !_authController.isAuthenticated) return;
        unawaited(
          _authController.verifySessionIfNeeded(
            minInterval: const Duration(seconds: 25),
          ),
        );
      },
    );
  }

  void _stopSessionWatchdog() {
    _sessionWatchdogTimer?.cancel();
    _sessionWatchdogTimer = null;
  }

  /// Defers non-essential startup work (CF preferred-IP probing, update
  /// check, extended-font preload) until a few seconds after launch so it
  /// does not compete with first-frame rendering and the user's first
  /// clicks — most visible on a fresh Windows install, where the new
  /// binaries are also being scanned. Announcement, theme and auth stay
  /// immediate.
  void _queueDeferredStartupWork(VoidCallback work) {
    if (_isInTestBinding) {
      work();
      return;
    }
    _deferredStartupWork.add(work);
    _deferredStartupTimer ??= Timer(const Duration(seconds: 3), () {
      _deferredStartupTimer = null;
      final pending = List<VoidCallback>.of(_deferredStartupWork);
      _deferredStartupWork.clear();
      if (!mounted) return;
      for (final task in pending) {
        task();
      }
    });
  }

  bool get _isInTestBinding => WidgetsBinding.instance.runtimeType
      .toString()
      .contains('TestWidgetsFlutterBinding');

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addObserver(this);
    final initLifecycle = WidgetsBinding.instance.lifecycleState;
    _isAppForeground = !isWebDocumentHiddenOrUnfocused() &&
        (initLifecycle == null || initLifecycle == AppLifecycleState.resumed);
    _webFocusGuard = installWebFocusGuard(
      onFocusLost: _handleAppBackgrounded,
      onFocusRegained: () => _handleAppForegrounded(triggerSync: true),
    );
    _queueDeferredStartupWork(GlyphGuard.scheduleIdlePreload);
    _aiPaperService.setAuthTokenProvider(() => _authController.activeToken);
    _announcementService.setAuthTokenProvider(() => _authController.activeToken);
    _announcementService.setAuthStateProviders(
      isAuthenticatedProvider: () => _authController.isAuthenticated,
      userIdProvider: () => _authController.user?.userId,
    );
    _assistantStore.attachCloudSync(
      apiBaseUrlProvider: () => _authController.apiBaseUrl,
      authTokenProvider: () => _authController.activeToken,
      isAuthenticatedProvider: () => _authController.isAuthenticated,
    );
    _aiPaperService.setUnauthorizedHandler(
      _authController.handleUnauthorizedResponse,
    );
    _backgroundJobManager.onJobSettled = () {
      if (_authController.user != null) {
        unawaited(_authController.refreshMe());
      }
    };
    _backgroundJobManager.onRemoteJobAcknowledged = (jobId) {
      if (_showingReadyPaperPrompt?.jobId == jobId) {
        final dCtx = _readyPaperDialogContext;
        if (dCtx != null && dCtx.mounted) {
          Navigator.of(dCtx).pop(false);
        }
      }
    };
    BackgroundGradingManager.shared.configure(
      apiBaseUrl: _authController.apiBaseUrl,
      authTokenProvider: () => _authController.activeToken,
    );
    BackgroundGradingManager.shared.onGradingReady = _handleBackgroundGradingReady;
    _backgroundJobManager.addListener(_onBackgroundJobsChanged);
    _authController.addListener(_onAuthChanged);
    final registerTap =
        widget.notificationTapRegistrar ?? setLocalNotificationTapHandler;
    registerTap(_handleNotificationPayload);
    final loadInitial = widget.initialNotificationPayloadLoader ??
        consumeInitialNotificationPayload;
    unawaited(
      loadInitial().then((p) {
        if (p != null && p.isNotEmpty) {
          _handleNotificationPayload(p);
        }
      }).whenComplete(() {
        _initialNotificationChecked = true;
        if (mounted) {
          _maybeShowPendingReadyPaperDialog();
        }
      }),
    );
    Future.wait([
      _keyPool.loadPersistedState(),
      _aiPaperService.loadConfig(),
      _themeController.load(),
      DesktopLayoutPreference.shared.load(),
      _updateManager.initialize(),
    ]).then((_) async {
      final apiBase = _authController.apiBaseUrl;
      if (apiBase.isNotEmpty) {
        final inTestBinding = _isInTestBinding;
        unawaited(
          _themeController.refreshFeaturedTheme(
            apiBase,
            maxAttempts: inTestBinding ? 1 : 3,
          ),
        );
        unawaited(_checkServerAnnouncement(apiBase, force: true));
        if (!kIsWeb) {
          _queueDeferredStartupWork(() {
            if (!inTestBinding) {
              unawaited(
                CfIpAccelerator.shared.warmupIfNeeded(apiBaseUrl: apiBase),
              );
            }
            unawaited(_checkAppUpdateOnStartup());
          });
        }
      }
      if (widget.authController != null && _authController.isAuthenticated) {
        _onAuthChanged();
        return;
      }
      await _authController.initialize();
      if (mounted) setState(() {});
    });
  }

  void _handleAppBackgrounded() {
    _isAppForeground = false;
    _resumeReadyPromptTimer?.cancel();
    _resumeReadyPromptTimer = null;
  }

  void _handleAppForegrounded({bool triggerSync = false}) {
    if (_isAppForeground) return;
    _isAppForeground = true;
    if (triggerSync && _authController.user != null) {
      unawaited(_backgroundJobManager.syncNow());
      unawaited(_assistantStore.syncFromServer());
    }
    _resumeReadyPromptTimer?.cancel();
    final grace = widget.readyPromptResumeGraceDuration;
    if (grace <= Duration.zero) {
      _resumeReadyPromptTimer = null;
      _maybeShowPendingReadyPaperDialog();
      return;
    }
    _resumeReadyPromptTimer = Timer(grace, () {
      _resumeReadyPromptTimer = null;
      if (mounted) {
        _maybeShowPendingReadyPaperDialog();
      }
    });
  }

  void _handleNotificationPayload(String payload) {
    final trimmed = payload.trim();
    if (trimmed.isEmpty) return;
    if (trimmed == kAppUpdateReadyPayload ||
        trimmed == kAppUpdateProgressPayload) {
      if (!mounted) return;
      if (_isInActiveExam) {
        _pendingNotificationUpdateDialog = true;
        return;
      }
      final ctx = _navigatorKey.currentContext;
      if (ctx == null || !ctx.mounted) {
        _pendingNotificationUpdateDialog = true;
        WidgetsBinding.instance.addPostFrameCallback((_) {
          if (!mounted || !_pendingNotificationUpdateDialog) return;
          if (_isInActiveExam) return;
          _pendingNotificationUpdateDialog = false;
          _openPendingUpdateDialogNow();
        });
        return;
      }
      _pendingNotificationUpdateDialog = false;
      _openPendingUpdateDialogNow();
      return;
    }
    try {
      final decoded = jsonDecode(trimmed);
      if (decoded is Map && decoded['type']?.toString() == 'paper_ready') {
        final jobId = (decoded['jobId'] ?? '').toString().trim();
        final paperId = (decoded['paperId'] ?? '').toString().trim();
        _resumeReadyPromptTimer?.cancel();
        _resumeReadyPromptTimer = null;
        _backgroundJobManager.markPromptHandled(
          jobId: jobId,
          paperId: paperId,
        );
        final dialogCtx = _readyPaperDialogContext;
        if (_readyPaperDialogShowing &&
            _showingReadyPaperPrompt?.matches(jobId: jobId, paperId: paperId) ==
                true &&
            dialogCtx != null &&
            dialogCtx.mounted) {
          Navigator.of(dialogCtx).pop(false);
        }
        _navigatorKey.currentState?.popUntil((r) => r.isFirst);
      }
    } catch (_) {}
    _notificationPayloadNotifier.value = trimmed;
    if (mounted && _route != _AppRoute.home) {
      setState(() {
        _route = _AppRoute.home;
        _returnTab = HomeTab.home;
      });
    }
  }

  void _flushPendingNotificationUpdateDialogIfReady() {
    if (!_pendingNotificationUpdateDialog || _isInActiveExam || !mounted) {
      return;
    }
    _pendingNotificationUpdateDialog = false;
    WidgetsBinding.instance.addPostFrameCallback((_) {
      if (mounted && !_isInActiveExam) {
        _openPendingUpdateDialogNow();
      }
    });
  }

  @override
  void didChangeAppLifecycleState(AppLifecycleState state) {
    _assistantController.setAppLifecycleState(state);
    _updateManager.setAppLifecycleState(state);
    if (state == AppLifecycleState.resumed) {
      _handleAppForegrounded(triggerSync: false);
      _flushPendingNotificationUpdateDialogIfReady();
      if (_authController.isAuthenticated) {
        unawaited(
          _authController.verifySessionIfNeeded(
            minInterval: const Duration(seconds: 3),
          ),
        );
      }
      if (_authController.user != null) {
        unawaited(_backgroundJobManager.syncNow());
      }
      final apiBase = _authController.apiBaseUrl;
      if (apiBase.isNotEmpty) {
        if (!kIsWeb && !_isInTestBinding) {
          unawaited(
            CfIpAccelerator.shared.warmupIfNeeded(apiBaseUrl: apiBase),
          );
        }
        unawaited(_themeController.refreshFeaturedThemeIfStale(apiBase));
      }
      if (_route == _AppRoute.home) {
        unawaited(_checkServerAnnouncement(apiBase));
      }
    } else if (state == AppLifecycleState.inactive ||
        state == AppLifecycleState.paused ||
        state == AppLifecycleState.hidden ||
        state == AppLifecycleState.detached) {
      _handleAppBackgrounded();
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
    // System announcements are only shown to signed-in users, on the home
    // screen right after entering the app; never on the auth gate.
    return mounted &&
        _authController.isAuthenticated &&
        _pendingAnnouncement != null &&
        !_announcementDialogShowing &&
        _route == _AppRoute.home &&
        !_showWelcome &&
        _authController.status != AuthStatus.checking;
  }

  void _maybeShowPendingAnnouncement() {
    if (!_canShowAnnouncementNow()) return;
    _announcementDialogShowing = true;
    WidgetsBinding.instance.addPostFrameCallback((_) async {
      final ctx = _navigatorKey.currentContext;
      if (!mounted ||
          !_authController.isAuthenticated ||
          _pendingAnnouncement == null ||
          _route != _AppRoute.home ||
          _showWelcome ||
          _authController.status == AuthStatus.checking ||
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
        _maybeShowPendingUpdateDialog();
        _maybeShowPendingReadyPaperDialog();
      }
    });
  }

  Future<void> _checkAppUpdateOnStartup() async {
    if (kIsWeb || _updateCheckStarted || !_updateManager.autoUpdateEnabled) {
      return;
    }
    _updateCheckStarted = true;
    final info = await _updateManager.checkForUpdates(
      authController: _authController,
      force: false,
      isStartupAutoCheck: true,
    );
    if (!mounted || info == null) return;
    final id = info.promptIdentity;
    if (_updateManager.hasHandledStartupPrompt(id)) return;
    _pendingUpdatePrompt = true;
    _maybeShowPendingUpdateDialog();
  }

  bool _canShowUpdateDialogNow() {
    return mounted &&
        !kIsWeb &&
        _pendingUpdatePrompt &&
        !_updateDialogShowing &&
        !_announcementDialogShowing &&
        _pendingAnnouncement == null &&
        _route == _AppRoute.home &&
        !_showWelcome &&
        _authController.status != AuthStatus.checking;
  }

  void _openPendingUpdateDialogNow() {
    final ctx = _navigatorKey.currentContext;
    if (!mounted ||
        _updateDialogShowing ||
        _updateManager.isDialogOpen ||
        ctx == null ||
        !ctx.mounted) {
      return;
    }
    _updateDialogShowing = true;
    showAppUpdateDialog(
      ctx,
      manager: _updateManager,
      onOpenExternalUrl: (url) async {
        final ok = await openExternalUrl(url);
        if (!ok && ctx.mounted) {
          await Clipboard.setData(ClipboardData(text: url));
          CelstToast.show(ctx, '已复制链接，请在浏览器中打开：$url');
        }
      },
      onCopyUrl: (url) async {
        await Clipboard.setData(ClipboardData(text: url));
        if (ctx.mounted) {
          CelstToast.show(ctx, '已复制下载链接');
        }
      },
      canAutoInstallNow: () => mounted && !_isInActiveExam,
    ).whenComplete(() {
      _updateDialogShowing = false;
      _maybeShowPendingReadyPaperDialog();
    });
  }

  void _maybeShowPendingUpdateDialog() {
    if (!_canShowUpdateDialogNow()) return;
    final info = _updateManager.availableRelease;
    if (info == null) {
      _pendingUpdatePrompt = false;
      return;
    }
    _updateDialogShowing = true;
    WidgetsBinding.instance.addPostFrameCallback((_) {
      final ctx = _navigatorKey.currentContext;
      if (!mounted ||
          !_pendingUpdatePrompt ||
          _announcementDialogShowing ||
          _pendingAnnouncement != null ||
          _route != _AppRoute.home ||
          _showWelcome ||
          _authController.status == AuthStatus.checking ||
          ctx == null ||
          !ctx.mounted) {
        _updateDialogShowing = false;
        return;
      }
      _pendingUpdatePrompt = false;
      _updateManager.markStartupPromptHandled(info.promptIdentity);
      showAppUpdateDialog(
        ctx,
        manager: _updateManager,
        onOpenExternalUrl: (url) async {
          final ok = await openExternalUrl(url);
          if (!ok && ctx.mounted) {
            await Clipboard.setData(ClipboardData(text: url));
            CelstToast.show(ctx, '已复制链接，请在浏览器中打开：$url');
          }
        },
        onCopyUrl: (url) async {
          await Clipboard.setData(ClipboardData(text: url));
          if (ctx.mounted) {
            CelstToast.show(ctx, '已复制下载链接');
          }
        },
        canAutoInstallNow: () => mounted && !_isInActiveExam,
      ).whenComplete(() {
        _updateDialogShowing = false;
        _maybeShowPendingReadyPaperDialog();
      });
    });
  }

  void _onBackgroundJobsChanged() {
    _maybeShowPendingReadyPaperDialog();
    _maybeShowPendingFailureDialog();
  }

  bool _canShowReadyPaperPromptNow() {
    return mounted &&
        _initialNotificationChecked &&
        _isAppForeground &&
        _resumeReadyPromptTimer == null &&
        _backgroundJobManager.pendingReadyPrompt != null &&
        !_backgroundJobManager.hasOpenGenerationDialog &&
        !_readyPaperDialogShowing &&
        !_announcementDialogShowing &&
        _pendingAnnouncement == null &&
        !_updateDialogShowing &&
        !_pendingUpdatePrompt &&
        !_isInActiveExam &&
        _route == _AppRoute.home &&
        !_showWelcome &&
        _authController.status == AuthStatus.authenticated &&
        _authController.user != null;
  }

  void _maybeShowPendingReadyPaperDialog() {
    if (!_canShowReadyPaperPromptNow()) return;
    _readyPaperDialogShowing = true;
    WidgetsBinding.instance.addPostFrameCallback((_) async {
      final ctx = _navigatorKey.currentContext;
      if (!_canShowReadyPaperPromptNowIgnoreShowing() ||
          ctx == null ||
          !ctx.mounted) {
        _readyPaperDialogShowing = false;
        return;
      }
      final prompt = _backgroundJobManager.takeNextPendingReadyPrompt(
        ackRemote: false,
      );
      if (prompt == null) {
        _readyPaperDialogShowing = false;
        return;
      }
      _showingReadyPaperPrompt = prompt;
      bool? enter;
      try {
        enter = await showAiPaperReadyDialog(
          ctx,
          paper: prompt.paper,
          section: prompt.examSection,
          onDialogContext: (dCtx) => _readyPaperDialogContext = dCtx,
        );
      } finally {
        _backgroundJobManager.markPromptHandled(
          jobId: prompt.jobId,
          paperId: prompt.paper.id,
        );
        _showingReadyPaperPrompt = null;
        _readyPaperDialogContext = null;
        _readyPaperDialogShowing = false;
      }
      if (enter == true && mounted) {
        await _enterReadyPaper(prompt);
      } else if (_backgroundJobManager.pendingReadyPrompt != null) {
        _maybeShowPendingReadyPaperDialog();
      } else if (_backgroundJobManager.pendingFailurePrompt != null) {
        _maybeShowPendingFailureDialog();
      }
    });
  }

  void _maybeShowPendingFailureDialog() {
    if (!mounted ||
        !_isAppForeground ||
        _readyPaperDialogShowing ||
        _isInActiveExam ||
        _route != _AppRoute.home) {
      return;
    }
    final fail = _backgroundJobManager.pendingFailurePrompt;
    if (fail == null) return;
    _readyPaperDialogShowing = true;
    WidgetsBinding.instance.addPostFrameCallback((_) async {
      final ctx = _navigatorKey.currentContext;
      if (ctx == null || !ctx.mounted) {
        _readyPaperDialogShowing = false;
        return;
      }
      final prompt = _backgroundJobManager.takeNextPendingFailurePrompt();
      if (prompt == null) {
        _readyPaperDialogShowing = false;
        return;
      }
      try {
        await showDialog<void>(
          context: ctx,
          builder: (dCtx) {
            final p = CelstColors.of(dCtx);
            return CelstAlertDialog(
              title: Text('生成未完成', style: IosText.headline(color: p.label)),
              content: Text(
                prompt.message,
                textAlign: TextAlign.center,
                style: IosText.subheadline(color: p.secondaryLabel),
              ),
              actions: [
                CelstAlertAction(
                  label: const Text('知道了'),
                  isDefault: true,
                  onPressed: () => Navigator.of(dCtx).pop(),
                ),
              ],
            );
          },
        );
      } finally {
        _readyPaperDialogShowing = false;
      }
    });
  }

  void _handleBackgroundGradingReady(BackgroundGradingJob job) {
    final rec = job.completedRecord;
    if (!mounted || rec == null || _isInActiveExam) return;
    WidgetsBinding.instance.addPostFrameCallback((_) async {
      final ctx = _navigatorKey.currentContext;
      if (ctx == null || !ctx.mounted || _isInActiveExam) return;
      final viewNow = await showDialog<bool>(
        context: ctx,
        builder: (dCtx) {
          final p = CelstColors.of(dCtx);
          return CelstAlertDialog(
            title: Text('评分完成', style: IosText.headline(color: p.label)),
            content: Text(
              '「${job.paperTitle}」已完成评分，是否立即进入查看详细成绩？',
              textAlign: TextAlign.center,
              style: IosText.subheadline(color: p.secondaryLabel),
            ),
            actions: [
              CelstAlertAction(
                label: const Text('暂不查看'),
                onPressed: () => Navigator.of(dCtx).pop(false),
              ),
              CelstAlertAction(
                label: const Text('进入查看'),
                isDefault: true,
                onPressed: () => Navigator.of(dCtx).pop(true),
              ),
            ],
          );
        },
      );
      if (viewNow == true && mounted) {
        await BackgroundGradingManager.shared.acknowledge(job.ticketId);
        await _historyStore.recordExam(rec);
        _navigatorKey.currentState?.push(
          MaterialPageRoute<void>(
            builder: (rCtx) => ScoreReportScreen(
              paper: job.paper,
              record: rec,
              volume: 1.0,
              onHome: () => Navigator.of(rCtx).pop(),
              onRecordUpdated: (updated) {
                unawaited(_historyStore.recordExam(updated));
              },
            ),
          ),
        );
      }
    });
  }

  bool _canShowReadyPaperPromptNowIgnoreShowing() {
    return mounted &&
        _initialNotificationChecked &&
        _isAppForeground &&
        _resumeReadyPromptTimer == null &&
        _backgroundJobManager.pendingReadyPrompt != null &&
        !_backgroundJobManager.hasOpenGenerationDialog &&
        !_announcementDialogShowing &&
        _pendingAnnouncement == null &&
        !_updateDialogShowing &&
        !_pendingUpdatePrompt &&
        !_isInActiveExam &&
        _route == _AppRoute.home &&
        !_showWelcome &&
        _authController.status == AuthStatus.authenticated &&
        _authController.user != null;
  }

  Future<void> _enterReadyPaper(ReadyAiPaperPrompt prompt) async {
    final paper = prompt.paper;
    final section = prompt.examSection;
    final user = _authController.user;
    if (section.isSectionTraining) {
      if (user != null && !user.isProActive && !user.hasDailyExamRemaining) {
        final nav = _navigatorKey.currentState;
        if (nav != null && nav.mounted) {
          final upgraded = await pushProMembershipPage(
            nav,
            _authController,
            reasonMessage:
                '非 Premium 账号每天最多进行 2 次模考，今日次数已用完，升级 Premium 享无限次练习。',
          );
          if (!upgraded || !mounted) return;
        } else {
          return;
        }
      }
      unlockAudioOnUserGesture();
      final ok = await _consumeExamStartOrPrompt(paper);
      if (ok && mounted) {
        _activeConfig = ExamStartConfig(
          candidateNo: user?.userId ?? '202700010088',
          candidateName: user?.username ?? '考生',
          practiceMode: true,
          strictExamMode: false,
          volume: 1.0,
          recordVolume: 0.85,
          paper: paper,
          section: section,
        );
        _navigatorKey.currentState?.popUntil((r) => r.isFirst);
        setState(() => _route = _AppRoute.exam);
      }
      return;
    }

    if (user != null && !user.isProActive && !user.hasDailyExamRemaining) {
      final nav = _navigatorKey.currentState;
      if (nav != null && nav.mounted) {
        final upgraded = await pushProMembershipPage(
          nav,
          _authController,
          reasonMessage:
              '非 Premium 账号每天最多进行 2 次模考，今日次数已用完，升级 Premium 享无限次模考。',
        );
        if (!upgraded || !mounted) return;
      } else {
        return;
      }
    }
    final ctx = _navigatorKey.currentContext;
    if (ctx == null || !ctx.mounted) return;
    final strictMode = await showExamModeChoiceDialog(ctx);
    if (strictMode == null || !mounted) return;
    unlockAudioOnUserGesture();
    _returnTab = HomeTab.home;
    _navigatorKey.currentState?.popUntil((r) => r.isFirst);
    setState(() {
      _activeConfig = ExamStartConfig(
        candidateNo: user?.userId ?? '202700010088',
        candidateName: user?.username ?? '考生',
        practiceMode: !strictMode,
        strictExamMode: strictMode,
        volume: 1.0,
        recordVolume: 0.85,
        paper: paper,
        section: ExamSection.full,
      );
      _route = _AppRoute.soundCheck;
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
        unawaited(_assistantController.bindUser(uid));
        _backgroundJobManager.startWatching();
        _startSessionWatchdog();
        if (_authController.apiBaseUrl.isNotEmpty) {
          unawaited(
            _checkServerAnnouncement(_authController.apiBaseUrl, force: true),
          );
        }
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
        _pendingAnnouncement = null;
        _activeAssistantConversation = null;
        _assistantController.stopAllForLogout();
        _stopSessionWatchdog();
        _backgroundJobManager.stopAndClear();
        _historyStore.clearInMemory();
        _assistantStore.clearInMemory();
      }
    }
    if (_authController.apiBaseUrl.isNotEmpty) {
      unawaited(
        _themeController.refreshFeaturedThemeIfStale(
          _authController.apiBaseUrl,
        ),
      );
    }
    _maybeShowPendingAnnouncement();
    _maybeShowPendingUpdateDialog();
    _maybeShowPendingReadyPaperDialog();
    if (mounted) setState(() {});
  }

  @override
  void dispose() {
    WidgetsBinding.instance.removeObserver(this);
    _resumeReadyPromptTimer?.cancel();
    _resumeReadyPromptTimer = null;
    _deferredStartupTimer?.cancel();
    _deferredStartupTimer = null;
    _deferredStartupWork.clear();
    _webFocusGuard?.dispose();
    _webFocusGuard = null;
    _stopSessionWatchdog();
    final registerTap =
        widget.notificationTapRegistrar ?? setLocalNotificationTapHandler;
    registerTap(null);
    _notificationPayloadNotifier.dispose();
    _authController.removeListener(_onAuthChanged);
    _backgroundJobManager.removeListener(_onBackgroundJobsChanged);
    _backgroundJobManager.onJobSettled = null;
    _backgroundJobManager.onRemoteJobAcknowledged = null;
    if (BackgroundGradingManager.shared.onGradingReady == _handleBackgroundGradingReady) {
      BackgroundGradingManager.shared.onGradingReady = null;
    }
    if (_ownsBackgroundJobManager) {
      _backgroundJobManager.dispose();
    } else {
      _backgroundJobManager.stopWatching();
    }
    _assistantController.dispose();
    _assistantStore.dispose();
    _historyStore.dispose();
    if (_ownsAuthController) {
      _authController.dispose();
    }
    _themeController.dispose();
    if (_ownsUpdateManager) {
      _updateManager.dispose();
    }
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
        final nav = _navigatorKey.currentState;
        if (nav != null && nav.mounted) {
          final upgraded = await pushProMembershipPage(
            nav,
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
    return CelstWebPopRouteObserver(
      child: AnimatedBuilder(
        animation: Listenable.merge([
          _themeController,
          DesktopLayoutPreference.shared,
        ]),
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
            _maybeShowPendingUpdateDialog();
            _maybeShowPendingReadyPaperDialog();
          },
        ),
      );
    }

    return KeyedSubtree(
      key: ValueKey('session-${user.userId}-${_authController.sessionGeneration}'),
      child: AnimatedSwitcher(
        duration: kCelstRouteSwitchDuration,
        switchInCurve: kCelstRouteSwitchInCurve,
        switchOutCurve: kCelstRouteSwitchOutCurve,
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
                updateManager: _updateManager,
                assistantStore: _assistantStore,
                assistantController: _assistantController,
                initialAssistantConversation: _activeAssistantConversation,
                onAssistantConversationChanged: (c) =>
                    _activeAssistantConversation = c,
                notificationPayloadNotifier: _notificationPayloadNotifier,
                handleReadyPaperPrompt: false,
                initialTab: shouldOpenIssue ? HomeTab.account : _returnTab,
                openIssueOnStart: shouldOpenIssue,
                initialIssueTicket: shouldOpenIssue ? _deepLink.ticket : null,
                initialSectionDetail: _returnSectionDetail,
                onTrackReturnSection: (sec) => _returnSectionDetail = sec,
                onTrackReturnTab: (tab) => _returnTab = tab,
                onEnterExamDirect: (cfg) async {
                  // Keep SectionTrainingDetailPage visible with its spinner until
                  // exam-start confirmation succeeds; only pop and switch on ok.
                  final ok = await _consumeExamStartOrPrompt(cfg.paper);
                  if (ok && mounted) {
                    _returnSectionDetail =
                        cfg.section.isSectionTraining ? cfg.section : null;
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
                          _returnSectionDetail = cfg.section;
                          _activeConfig = cfg;
                          _navigatorKey.currentState?.popUntil((r) => r.isFirst);
                          setState(() => _route = _AppRoute.exam);
                        }
                      }),
                    );
                    return;
                  }
                  _returnTab = HomeTab.home;
                  _returnSectionDetail = null;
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
                onBack: () {
                  setState(() => _route = _AppRoute.home);
                  _flushPendingNotificationUpdateDialogIfReady();
                  _maybeShowPendingReadyPaperDialog();
                },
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
                  unawaited(
                    _historyStore.recordExam(
                      record,
                      updateExistingForPaper: true,
                    ),
                  );
                  setState(() {
                    _lastRecord = record;
                    _route = _AppRoute.report;
                  });
                },
                onExit: () {
                  setState(() => _route = _AppRoute.home);
                  _flushPendingNotificationUpdateDialogIfReady();
                  _maybeShowPendingReadyPaperDialog();
                },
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
                onHome: () {
                  setState(() => _route = _AppRoute.home);
                  _flushPendingNotificationUpdateDialogIfReady();
                  _maybeShowPendingReadyPaperDialog();
                },
              ),
          },
        ),
      ),
    );
  }
}
